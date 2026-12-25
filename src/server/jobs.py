"""Subprocess & background job runner with thread-safe log ring buffers and SSE fan-out."""

from __future__ import annotations

import importlib
import inspect
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from app_paths import (  # noqa: E402
    build_cli_cmd,
    build_python_script_cmd,
    get_bundle_dir,
    get_src_dir,
    is_frozen,
    subprocess_no_window_kwargs,
)
import secret_store  # noqa: E402
from .store import (
    ConflictError,
    WorkspaceStore,
    atomic_write_json,
    resolve_contained_path,
    validate_slug,
)

VALID_JOB_TYPES = (
    "ingest",
    "bible",
    "translate",
    "repair",
    "repair_batch",
    "audit",
    "export",
    "audiobook",
    "factory",
    "smoke",
)
TERMINAL_STATUSES = ("completed", "failed", "cancelled")
MAX_MEMORY_LOG_LINES = 2000
MAX_PERSISTED_LOG_LINES = 500
MAX_PERSISTED_JOBS = 200


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _callable_accepts(fn: Any, name: str) -> bool:
    """Return True if callable `fn` accepts keyword parameter `name` or `**kwargs`."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == name:
            return True
    return False


def _bind_supported_kwargs(fn: Any, candidates: dict[str, Any]) -> dict[str, Any]:
    """Filter `candidates` down to parameters accepted by `fn`."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return {}
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        return {k: v for k, v in candidates.items() if v is not None}
    return {
        k: v
        for k, v in candidates.items()
        if k in sig.parameters and v is not None
    }


@dataclass
class JobRecord:
    """Runtime representation of a studio job."""

    job_id: str
    job_type: str
    slug: str | None
    options: dict[str, Any]
    status: str = "queued"
    command: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=_utc_now_iso)
    started_at: str | None = None
    finished_at: str | None = None
    exit_code: int | None = None
    error: str = ""
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=MAX_MEMORY_LOG_LINES))
    subscribers: list[queue.Queue[dict[str, Any]]] = field(default_factory=list)
    proc: subprocess.Popen[str] | None = None
    cancel_requested: bool = False

    def to_summary(self, *, include_logs: bool = False, log_limit: int = 200) -> dict[str, Any]:
        """Serialize job metadata (and optional tail logs) to a JSON-safe dict."""
        log_list = list(self.logs)
        data: dict[str, Any] = {
            "job_id": self.job_id,
            "job_type": self.job_type,
            "slug": self.slug,
            "options": self.options,
            "status": self.status,
            "command": self.command,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "exit_code": self.exit_code,
            "error": self.error,
            "log_count": len(log_list),
        }
        if include_logs:
            data["logs"] = log_list[-log_limit:] if log_limit > 0 else []
        return data


class JobManager:
    """Thread-safe subprocess and background task manager for LoreLock Studio."""

    def __init__(
        self,
        root_dir: Path | str,
        *,
        store: WorkspaceStore | None = None,
    ) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.src_dir = get_src_dir(self.root_dir)
        self.work_dir = self.root_dir / "work"
        self.raw_dir = self.root_dir / "raw"
        self.library_dir = self.root_dir / "library"
        self.jobs_file = self.work_dir / "_studio_jobs.json"
        self.store = store or WorkspaceStore(self.root_dir)

        self._lock = threading.RLock()
        self._persist_lock = threading.Lock()
        self._jobs: dict[str, JobRecord] = {}
        self._parser_flags_cache: dict[str, set[str]] = {}
        self._secret_cache_key: tuple[int, tuple[str, ...]] | None = None
        self._secret_cache_values: list[str] = []

        if str(self.src_dir) not in sys.path:
            sys.path.insert(0, str(self.src_dir))

        self._load_persisted_jobs()

    def _load_persisted_jobs(self) -> None:
        """Load previous job summaries from `work/_studio_jobs.json`."""
        if not self.jobs_file.is_file():
            return
        try:
            raw = json.loads(self.jobs_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        items = raw.get("jobs", []) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return

        changed = False
        for item in items:
            if not isinstance(item, dict) or not item.get("job_id"):
                continue
            status = str(item.get("status", "failed"))
            error = str(item.get("error", "") or "")
            finished_at = item.get("finished_at")
            if status not in TERMINAL_STATUSES:
                status = "failed"
                error = error or "Interrupted by server restart."
                finished_at = finished_at or _utc_now_iso()
                changed = True

            logs_deque: deque[str] = deque(maxlen=MAX_MEMORY_LOG_LINES)
            for line in item.get("logs") or []:
                logs_deque.append(str(line))

            rec = JobRecord(
                job_id=str(item["job_id"]),
                job_type=str(item.get("job_type", "unknown")),
                slug=item.get("slug"),
                options=dict(item.get("options") or {}),
                status=status,
                command=[str(c) for c in (item.get("command") or [])],
                created_at=str(item.get("created_at") or _utc_now_iso()),
                started_at=item.get("started_at"),
                finished_at=finished_at,
                exit_code=item.get("exit_code"),
                error=error,
                logs=logs_deque,
            )
            self._jobs[rec.job_id] = rec

        if changed:
            self._persist_jobs()

    def _persist_jobs(self) -> None:
        """Atomically persist recent job summaries (last 500 log lines each)."""
        with self._lock:
            ordered = sorted(
                self._jobs.values(),
                key=lambda j: j.created_at,
                reverse=True,
            )[:MAX_PERSISTED_JOBS]
            payload = {
                "version": 1,
                "updated_at": _utc_now_iso(),
                "jobs": [
                    j.to_summary(include_logs=True, log_limit=MAX_PERSISTED_LOG_LINES)
                    for j in ordered
                ],
            }
        with self._persist_lock:
            atomic_write_json(self.jobs_file, payload, backup=False)

    def _get_script_flags(self, module_name: str, script_path: Path) -> set[str]:
        """Inspect a CLI script's `build_parser()` to discover supported `--flag` options."""
        with self._lock:
            if module_name in self._parser_flags_cache:
                return self._parser_flags_cache[module_name]

        flags: set[str] = set()
        try:
            mod = importlib.import_module(module_name)
            build_parser = getattr(mod, "build_parser", None)
            if callable(build_parser):
                parser = build_parser()
                flags = set(getattr(parser, "_option_string_actions", {}).keys())
        except Exception:
            flags = set()

        if not flags and script_path.is_file():
            try:
                text = script_path.read_text(encoding="utf-8", errors="replace")
                import re

                flags = set(re.findall(r"--[a-z0-9-]+", text))
            except OSError:
                flags = set()

        with self._lock:
            self._parser_flags_cache[module_name] = flags
        return flags

    def _build_subprocess_env(self) -> dict[str, str]:
        """Build a UTF-8 clean environment dict overlayed with `.env` keys."""
        env = dict(os.environ)
        env_path = self.root_dir / ".env"
        if env_path.is_file():
            try:
                for key, val in dotenv_values(env_path).items():
                    if key and val is not None and str(val).strip():
                        env[key] = str(val)
            except Exception:
                pass
        try:
            for key, val in secret_store.load_secrets(self.root_dir, auto_migrate=True).items():
                if key and val:
                    env[key] = val
        except Exception:
            pass
        if not is_frozen():
            bundle_str = str(get_bundle_dir())
            existing_pp = env.get("PYTHONPATH", "")
            pp_parts = [p for p in existing_pp.split(os.pathsep) if p] if existing_pp else []
            if bundle_str not in pp_parts:
                env["PYTHONPATH"] = (
                    f"{bundle_str}{os.pathsep}{existing_pp}" if existing_pp else bundle_str
                )
        env["LORELOCK_DATA_DIR"] = str(self.root_dir)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        return env

    def _active_secret_values(self) -> list[str]:
        """Collect non-empty API secret values from process env and vault (cached by vault mtime)."""
        env_vals = tuple(
            os.environ.get(key, "").strip() for key in secret_store.API_SECRET_KEYS
        )
        vault_path = secret_store.vault_path_for(self.root_dir)
        try:
            vault_mtime_ns = vault_path.stat().st_mtime_ns if vault_path.is_file() else -1
        except OSError:
            vault_mtime_ns = -1

        cache_key = (vault_mtime_ns, env_vals)
        with self._lock:
            if self._secret_cache_key == cache_key:
                return list(self._secret_cache_values)

        values: list[str] = [v for v in env_vals if v]
        try:
            vault = secret_store.load_secrets(self.root_dir, auto_migrate=False)
            for val in vault.values():
                if val:
                    values.append(val)
        except Exception:
            pass

        with self._lock:
            self._secret_cache_key = cache_key
            self._secret_cache_values = list(values)
        return values

    def _validate_contained_option_path(self, raw_path: Any, *, field_name: str) -> str | None:
        """Ensure optional filesystem path arguments stay inside `self.root_dir` and reject UNC paths."""
        if raw_path is None or str(raw_path).strip() == "":
            return None
        cleaned = str(raw_path).strip()
        if cleaned.startswith("\\\\") or cleaned.startswith("//"):
            raise ValueError(f"UNC/network paths are not allowed for {field_name!r}.")
        candidate = Path(cleaned)
        if not candidate.is_absolute():
            candidate = self.root_dir / candidate
        resolved = candidate.resolve()
        root_resolved = self.root_dir.resolve()
        if resolved != root_resolved and not resolved.is_relative_to(root_resolved):
            raise ValueError(
                f"Option {field_name!r} path must remain inside the LoreLock workspace root."
            )
        return str(resolved)

    def _append_log_and_broadcast(self, job: JobRecord, line: str) -> None:
        """Append one log line to ring buffer (redacting secrets) and fan out to SSE subscribers."""
        clean_line = secret_store.redact_secrets(
            line.rstrip("\r\n"),
            self._active_secret_values(),
        )
        event = {"event": "log", "data": {"line": clean_line}}
        with self._lock:
            job.logs.append(clean_line)
            subs = list(job.subscribers)
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except queue.Empty:
                    pass

    def _broadcast_status(self, job: JobRecord) -> None:
        """Fan out current job status event to all SSE subscribers."""
        event = {
            "event": "status",
            "data": {
                "job_id": job.job_id,
                "status": job.status,
                "exit_code": job.exit_code,
                "error": job.error,
            },
        }
        with self._lock:
            subs = list(job.subscribers)
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except queue.Empty:
                    pass

    def _lookup_book_meta(self, slug: str) -> dict[str, str]:
        """Look up metadata for `slug` from catalog or factory state."""
        for entry in self.store.list_catalog():
            if entry["slug"] == slug:
                return entry
        try:
            detail = self.store.get_book_detail(slug)
            return dict(detail.get("meta") or {})
        except Exception:
            return {"slug": slug, "en_title": slug, "author": "Unknown", "genre": "Unknown"}

    def _require_slug(self, slug: str | None, job_type: str) -> str:
        """Validate that a required `slug` is present and well-formed."""
        if not slug or not str(slug).strip():
            raise ValueError(f"Job type {job_type!r} requires a valid 'slug'.")
        return validate_slug(str(slug).strip())

    def _build_command(
        self, job_type: str, slug: str | None, options: dict[str, Any]
    ) -> list[str]:
        """Construct the validated subprocess command list for `job_type`."""
        if job_type == "ingest":
            valid_slug = self._require_slug(slug, job_type)
            script = self.src_dir / "01_ingest.py"
            flags = self._get_script_flags("01_ingest", script)

            raw_opt = options.get("raw_file")
            if raw_opt:
                raw_txt = resolve_contained_path(self.raw_dir, str(raw_opt))
            else:
                raw_txt = self.store.find_raw_txt(valid_slug)
            if raw_txt is None or not raw_txt.is_file():
                raise FileNotFoundError(f"Raw .txt file not found for slug {valid_slug!r}.")

            out_chapters = resolve_contained_path(self.store.work_book_dir(valid_slug), "chapters.json")
            out_chapters.parent.mkdir(parents=True, exist_ok=True)
            slice_spec = str(options.get("slice") or "all").strip()
            cmd = build_python_script_cmd(
                script.name,
                [
                    str(raw_txt),
                    "--slice",
                    slice_spec,
                    "--out",
                    str(out_chapters),
                ],
                src_dir=self.src_dir,
            )
            if options.get("no_strip_notes") and "--no-strip-notes" in flags:
                cmd.append("--no-strip-notes")
            self._append_opt(cmd, "--source-lang", options.get("source_lang"), flags)
            return cmd

        if job_type == "bible":
            valid_slug = self._require_slug(slug, job_type)
            script = self.src_dir / "02_story_bible.py"
            flags = self._get_script_flags("02_story_bible", script)
            work_dir = self.store.work_book_dir(valid_slug)
            chapters_path = resolve_contained_path(work_dir, "chapters.json")
            if not chapters_path.is_file():
                raise FileNotFoundError(f"chapters.json not found for slug {valid_slug!r}. Run ingest first.")
            bible_path = resolve_contained_path(work_dir, "story_bible.json")

            cmd = build_python_script_cmd(
                script.name,
                [
                    "--chapters",
                    str(chapters_path),
                    "--out",
                    str(bible_path),
                ],
                src_dir=self.src_dir,
            )
            self._append_opt(cmd, "--provider", options.get("provider"), flags)
            self._append_opt(cmd, "--model", options.get("model"), flags)
            self._append_opt(cmd, "--anchor-model", options.get("anchor_model"), flags)
            self._append_opt(cmd, "--batch-size", options.get("batch_size"), flags)
            self._append_opt(cmd, "--anchor-batch-size", options.get("anchor_batch_size"), flags)
            self._append_opt(cmd, "--base-url", options.get("base_url"), flags)

            thinking = options.get("thinking") or options.get("delta_thinking")
            if thinking:
                self._append_opt(cmd, "--delta-thinking", str(thinking).upper(), flags)

            self._append_opt(cmd, "--service-tier", options.get("service_tier"), flags)

            if "resume" in options:
                if options["resume"] and "--resume" in flags:
                    cmd.append("--resume")
                elif not options["resume"] and "--no-resume" in flags:
                    cmd.append("--no-resume")
            elif "--resume" in flags:
                cmd.append("--resume")

            if "lint" in options and not options["lint"] and "--no-lint" in flags:
                cmd.append("--no-lint")
            if "parallel_recaps" in options:
                if options["parallel_recaps"] and "--parallel-recaps" in flags:
                    cmd.append("--parallel-recaps")
                elif not options["parallel_recaps"] and "--no-parallel-recaps" in flags:
                    cmd.append("--no-parallel-recaps")
            self._append_opt(cmd, "--source-lang", options.get("source_lang"), flags)
            self._append_opt(cmd, "--target-lang", options.get("target_lang"), flags)
            self._append_opt(cmd, "--glossary-pack", options.get("glossary_pack"), flags)
            safe_seed = self._validate_contained_option_path(
                options.get("seed_glossary"), field_name="seed_glossary"
            )
            self._append_opt(cmd, "--seed-glossary", safe_seed, flags)
            return cmd

        if job_type == "repair":
            valid_slug = self._require_slug(slug, job_type)
            work_dir = self.store.work_book_dir(valid_slug)
            chapters_path = resolve_contained_path(work_dir, "chapters.json")
            bible_path = resolve_contained_path(work_dir, "story_bible.json")
            out_json = resolve_contained_path(work_dir, "translated.json")

            if not chapters_path.is_file():
                raise FileNotFoundError(f"chapters.json not found for slug {valid_slug!r}.")
            if not bible_path.is_file():
                raise FileNotFoundError(f"story_bible.json not found for slug {valid_slug!r}.")
            if not out_json.is_file():
                raise FileNotFoundError(f"translated.json not found for slug {valid_slug!r}.")

            cmd = build_cli_cmd(["repair", "--slug", valid_slug])
            eff_provider = options.get("provider") or self.store._load_studio_settings().get(
                "default_provider"
            )
            if eff_provider:
                cmd.extend(["--provider", str(eff_provider)])
            if options.get("model"):
                cmd.extend(["--model", str(options["model"])])
            if options.get("service_tier") in ("standard", "flex"):
                cmd.extend(["--service-tier", str(options["service_tier"])])
            if options.get("auto_cover", True):
                cmd.append("--auto-cover")
            return cmd

        if job_type == "translate":
            valid_slug = self._require_slug(slug, job_type)
            script = self.src_dir / "03_translate.py"
            flags = self._get_script_flags("03_translate", script)
            work_dir = self.store.work_book_dir(valid_slug)
            chapters_path = resolve_contained_path(work_dir, "chapters.json")
            bible_path = resolve_contained_path(work_dir, "story_bible.json")
            out_md = resolve_contained_path(work_dir, "translated.md")
            out_json = resolve_contained_path(work_dir, "translated.json")

            if not chapters_path.is_file():
                raise FileNotFoundError(f"chapters.json not found for slug {valid_slug!r}.")
            if not bible_path.is_file():
                raise FileNotFoundError(f"story_bible.json not found for slug {valid_slug!r}.")

            cmd = build_python_script_cmd(
                script.name,
                [
                    "--chapters",
                    str(chapters_path),
                    "--bible",
                    str(bible_path),
                    "--out-md",
                    str(out_md),
                    "--out-json",
                    str(out_json),
                ],
                src_dir=self.src_dir,
            )
            self._append_opt(cmd, "--provider", options.get("provider"), flags)
            self._append_opt(cmd, "--model", options.get("model"), flags)
            self._append_opt(cmd, "--heal-model", options.get("heal_model"), flags)
            self._append_opt(cmd, "--base-url", options.get("base_url"), flags)
            self._append_opt(cmd, "--workers", options.get("workers"), flags)
            self._append_opt(cmd, "--max-retries", options.get("max_retries"), flags)
            self._append_opt(cmd, "--service-tier", options.get("service_tier"), flags)
            self._append_opt(cmd, "--batch-chunk-size", options.get("batch_chunk_size"), flags)
            raw_max_cost = options.get("max_cost")
            if raw_max_cost not in (None, ""):
                try:
                    max_cost_val = float(raw_max_cost)
                except (TypeError, ValueError):
                    max_cost_val = 0.0
                if max_cost_val > 0:
                    self._append_opt(cmd, "--max-cost", f"{max_cost_val:g}", flags)

            if options.get("batch") and "--batch" in flags:
                cmd.append("--batch")

            if "paragraph_surgery" in options:
                if options["paragraph_surgery"] and "--paragraph-surgery" in flags:
                    cmd.append("--paragraph-surgery")
                elif not options["paragraph_surgery"] and "--no-paragraph-surgery" in flags:
                    cmd.append("--no-paragraph-surgery")

            if options.get("subtext_scout") and "--subtext-scout" in flags:
                cmd.append("--subtext-scout")
            self._append_opt(cmd, "--scout-provider", options.get("scout_provider"), flags)
            self._append_opt(cmd, "--scout-model", options.get("scout_model"), flags)

            if options.get("literary_escalation") and "--literary-escalation" in flags:
                cmd.append("--literary-escalation")
            self._append_opt(cmd, "--escalation-provider", options.get("escalation_provider"), flags)
            self._append_opt(cmd, "--escalation-model", options.get("escalation_model"), flags)

            if options.get("tl_notes") and "--tl-notes" in flags:
                cmd.append("--tl-notes")

            profile_opt = options.get("profile") or options.get("style_profile")
            style_guidance = options.get("style_guidance")
            if profile_opt:
                if "--profile" in flags:
                    self._append_opt(cmd, "--profile", profile_opt, flags)
                elif "--style-profile" in flags:
                    self._append_opt(cmd, "--style-profile", profile_opt, flags)
                elif "--style-guidance" in flags and not style_guidance:
                    try:
                        pp_mod = importlib.import_module("prompt_profiles")
                        for fn_name in ("get_profile", "load_profile", "resolve_profile"):
                            fn = getattr(pp_mod, fn_name, None)
                            if callable(fn):
                                prof = fn(self.work_dir, str(profile_opt))
                                if isinstance(prof, dict) and prof.get("style_guidance"):
                                    style_guidance = str(prof["style_guidance"])
                                break
                    except Exception:
                        pass
            if style_guidance:
                if "--style-guidance" in flags:
                    self._append_opt(cmd, "--style-guidance", style_guidance, flags)
                elif "--style" in flags:
                    self._append_opt(cmd, "--style", style_guidance, flags)

            if options.get("repair_critical"):
                if "--repair-critical" in flags:
                    cmd.append("--repair-critical")
            elif "resume" in options:
                if options["resume"] and "--resume" in flags:
                    cmd.append("--resume")
                elif not options["resume"] and "--no-resume" in flags:
                    cmd.append("--no-resume")

            meta = self._lookup_book_meta(valid_slug)
            out_epub_opt = options.get("out_epub")
            should_export_epub = bool(out_epub_opt)
            if should_export_epub:
                if isinstance(out_epub_opt, str) and out_epub_opt.strip():
                    epub_path = resolve_contained_path(self.work_dir, out_epub_opt.strip())
                else:
                    epub_path = resolve_contained_path(work_dir, f"{valid_slug}.epub")
                cmd.extend(["--out-epub", str(epub_path)])
                title = options.get("title") or meta.get("en_title") or valid_slug
                author = options.get("author") or meta.get("author") or "Unknown"
                tags = options.get("tags") or meta.get("genre")
                self._append_opt(cmd, "--title", title, flags)
                self._append_opt(cmd, "--author", author, flags)
                self._append_opt(cmd, "--tags", tags, flags)
                self._append_opt(cmd, "--description", options.get("description"), flags)
                cover_path = self.store.find_cover_file(valid_slug)
                if cover_path is not None:
                    self._append_opt(cmd, "--cover", str(cover_path), flags)

            self._append_opt(cmd, "--source-lang", options.get("source_lang"), flags)
            self._append_opt(cmd, "--target-lang", options.get("target_lang"), flags)
            safe_calques = self._validate_contained_option_path(
                options.get("calques"), field_name="calques"
            )
            self._append_opt(cmd, "--calques", safe_calques, flags)
            if "lookahead_pct" in options and options.get("lookahead_pct") is not None:
                self._append_opt(cmd, "--lookahead-pct", options.get("lookahead_pct"), flags)
            return cmd

        if job_type == "audit":
            valid_slug = self._require_slug(slug, job_type)
            script = self.src_dir / "05_audit.py"
            flags = self._get_script_flags("05_audit", script)
            work_dir = self.store.work_book_dir(valid_slug)
            translated_json = resolve_contained_path(work_dir, "translated.json")
            if not translated_json.is_file():
                raise FileNotFoundError(f"translated.json not found for slug {valid_slug!r}.")

            cmd = build_python_script_cmd(
                script.name,
                [
                    "--in-json",
                    str(translated_json),
                ],
                src_dir=self.src_dir,
            )
            chapters_path = resolve_contained_path(work_dir, "chapters.json")
            bible_path = resolve_contained_path(work_dir, "story_bible.json")
            if chapters_path.is_file():
                cmd.extend(["--chapters", str(chapters_path)])
            if bible_path.is_file():
                cmd.extend(["--bible", str(bible_path)])
            if options.get("fail_on_critical") and "--fail-on-critical" in flags:
                cmd.append("--fail-on-critical")
            self._append_opt(cmd, "--sample", options.get("sample"), flags)
            self._append_opt(cmd, "--source-lang", options.get("source_lang"), flags)
            return cmd

        if job_type == "factory":
            script = self.src_dir / "06_factory.py"
            flags = self._get_script_flags("06_factory", script)
            cmd = build_python_script_cmd(
                script.name,
                [
                    "--catalog",
                    str(self.root_dir / "catalog.json"),
                    "--inbox",
                    str(self.raw_dir / "_inbox"),
                    "--library-dir",
                    str(self.library_dir),
                    "--state-file",
                    str(self.work_dir / "factory_state.json"),
                ],
                src_dir=self.src_dir,
            )
            if slug and str(slug).strip():
                valid_slug = validate_slug(str(slug).strip())
                cmd.extend(["--slug", valid_slug])
            self._append_opt(cmd, "--budget-cap", options.get("budget_cap"), flags)
            self._append_opt(
                cmd,
                "--max-pass2-workers",
                options.get("max_pass2_workers") or options.get("workers"),
                flags,
            )
            if options.get("dry_run") and "--dry-run" in flags:
                cmd.append("--dry-run")
            self._append_opt(
                cmd,
                "--pass2-provider",
                options.get("pass2_provider") or options.get("provider"),
                flags,
            )
            self._append_opt(
                cmd,
                "--pass2-model",
                options.get("pass2_model") or options.get("model"),
                flags,
            )
            self._append_opt(cmd, "--service-tier", options.get("service_tier"), flags)
            if options.get("subtext_scout") and "--subtext-scout" in flags:
                cmd.append("--subtext-scout")
                self._append_opt(cmd, "--scout-provider", options.get("scout_provider"), flags)
            if options.get("literary_escalation") and "--literary-escalation" in flags:
                cmd.append("--literary-escalation")
                self._append_opt(
                    cmd, "--escalation-provider", options.get("escalation_provider"), flags
                )
            if options.get("tl_notes") and "--tl-notes" in flags:
                cmd.append("--tl-notes")

            profile_opt = options.get("profile") or options.get("style_profile")
            style_guidance = options.get("style_guidance")
            if profile_opt:
                if "--profile" in flags:
                    self._append_opt(cmd, "--profile", profile_opt, flags)
                elif "--style-profile" in flags:
                    self._append_opt(cmd, "--style-profile", profile_opt, flags)
                elif "--style-guidance" in flags and not style_guidance:
                    try:
                        pp_mod = importlib.import_module("prompt_profiles")
                        for fn_name in ("get_profile", "load_profile", "resolve_profile"):
                            fn = getattr(pp_mod, fn_name, None)
                            if callable(fn):
                                prof = fn(self.work_dir, str(profile_opt))
                                if isinstance(prof, dict) and prof.get("style_guidance"):
                                    style_guidance = str(prof["style_guidance"])
                                break
                    except Exception:
                        pass
            if style_guidance:
                if "--style-guidance" in flags:
                    self._append_opt(cmd, "--style-guidance", style_guidance, flags)
                elif "--style" in flags:
                    self._append_opt(cmd, "--style", style_guidance, flags)
            if options.get("auto_cover", True) and "--auto-cover" in flags:
                cmd.append("--auto-cover")
            self._append_opt(cmd, "--source-lang", options.get("source_lang"), flags)
            self._append_opt(cmd, "--target-lang", options.get("target_lang"), flags)
            if "lookahead_pct" in options and options.get("lookahead_pct") is not None:
                self._append_opt(cmd, "--lookahead-pct", options.get("lookahead_pct"), flags)
            raw_max_cost = options.get("max_cost")
            if raw_max_cost not in (None, ""):
                try:
                    max_cost_val = float(raw_max_cost)
                except (TypeError, ValueError):
                    max_cost_val = 0.0
                if max_cost_val > 0:
                    self._append_opt(cmd, "--max-cost", f"{max_cost_val:g}", flags)
            return cmd

        if job_type == "audiobook":
            valid_slug = self._require_slug(slug, job_type)
            script = self.src_dir / "audiobook.py"
            if not is_frozen() and not script.is_file():
                raise FileNotFoundError(f"Audiobook script not found: {script}")
            work_dir = self.store.work_book_dir(valid_slug)
            translated_json = resolve_contained_path(work_dir, "translated.json")
            if not translated_json.is_file():
                raise FileNotFoundError(f"translated.json not found for slug {valid_slug!r}.")
            flags = self._get_script_flags("audiobook", script)
            cmd = build_python_script_cmd(
                script.name,
                [
                    "--slug",
                    valid_slug,
                    "--root",
                    str(self.root_dir),
                ],
                src_dir=self.src_dir,
            )
            if isinstance(options.get("voice_cast"), dict):
                try:
                    cast_mod = importlib.import_module("audiobook_cast")
                    cast_mod.save_voice_cast(work_dir, options["voice_cast"])
                except Exception:
                    pass
            self._append_opt(cmd, "--backend", options.get("backend"), flags)
            self._append_opt(cmd, "--voice", options.get("voice"), flags)
            self._append_opt(cmd, "--model", options.get("model"), flags)
            self._append_opt(cmd, "--format", options.get("format") or options.get("fmt"), flags)
            self._append_opt(cmd, "--chapters", options.get("chapters"), flags)
            self._append_opt(cmd, "--rate", options.get("rate"), flags)
            self._append_opt(cmd, "--bitrate", options.get("bitrate"), flags)
            self._append_opt(cmd, "--workers", options.get("workers"), flags)
            if options.get("force") and "--force" in flags:
                cmd.append("--force")
            if options.get("multi_voice") and "--multi-voice" in flags:
                cmd.append("--multi-voice")
            if options.get("llm_dialogue_tagger") and "--llm-dialogue-tagger" in flags:
                cmd.append("--llm-dialogue-tagger")
            self._append_opt(cmd, "--tagger-provider", options.get("tagger_provider"), flags)
            self._append_opt(cmd, "--tagger-model", options.get("tagger_model"), flags)
            safe_ambient = self._validate_contained_option_path(
                options.get("ambient_audio"), field_name="ambient_audio"
            )
            self._append_opt(cmd, "--ambient-audio", safe_ambient, flags)
            self._append_opt(cmd, "--ambient-volume", options.get("ambient_volume"), flags)
            if options.get("intro_chime") and "--intro-chime" in flags:
                cmd.append("--intro-chime")
            if (options.get("no_loudnorm") or options.get("loudnorm") is False) and "--no-loudnorm" in flags:
                cmd.append("--no-loudnorm")
            self._append_opt(cmd, "--instructions", options.get("instructions"), flags)
            return cmd

        if job_type == "smoke":
            script = self.src_dir / "00_smoke_test.py"
            flags = self._get_script_flags("00_smoke_test", script)
            cmd = build_python_script_cmd(script.name, src_dir=self.src_dir)
            self._append_opt(cmd, "--provider", options.get("provider"), flags)
            self._append_opt(cmd, "--model", options.get("model"), flags)
            return cmd

        raise ValueError(f"Unsupported job_type: {job_type!r}")

    @staticmethod
    def _append_opt(cmd: list[str], flag: str, value: Any, supported_flags: set[str]) -> None:
        """Append `--flag value` when `value` is set and `flag` is accepted by the script."""
        if value is None or value == "":
            return
        if supported_flags and flag not in supported_flags:
            return
        cmd.extend([flag, str(value)])

    def run_export_formats(self, slug: str, options: dict[str, Any]) -> dict[str, Any]:
        """Run export formats (`epub`, `html`, `bilingual_html`, `bilingual_md`) synchronously."""
        valid_slug = validate_slug(slug)
        work_dir = self.store.work_book_dir(valid_slug)
        translated_json = resolve_contained_path(work_dir, "translated.json")
        if not translated_json.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {valid_slug!r}.")

        chapters_path = resolve_contained_path(work_dir, "chapters.json")
        meta = self._lookup_book_meta(valid_slug)
        title = str(options.get("title") or meta.get("en_title") or valid_slug).strip()
        author = str(options.get("author") or meta.get("author") or "Unknown").strip()
        genre = str(options.get("genre") or meta.get("genre") or "Unknown").strip()
        description = options.get("description")
        tags = options.get("tags") or (genre if genre and genre != "Unknown" else None)

        cover_path = self.store.find_cover_file(valid_slug)
        target_lang = options.get("target_lang")
        illustrations_dir = work_dir / "illustrations"
        ill_arg = illustrations_dir if illustrations_dir.is_dir() else None
        if cover_path is None and options.get("auto_cover", True):
            cover_path = self._generate_cover(
                valid_slug,
                title=title,
                author=author,
                genre=genre,
                zh_title=str(meta.get("zh_title") or ""),
            )

        formats = options.get("formats") or ["epub"]
        if isinstance(formats, str):
            formats = [formats]
        if not isinstance(formats, list) or not formats:
            raise ValueError("'formats' must be a non-empty list of export formats.")

        exporters_mod: Any = None
        try:
            exporters_mod = importlib.import_module("exporters")
        except ImportError:
            exporters_mod = None

        results: dict[str, str] = {}
        for raw_fmt in formats:
            fmt = str(raw_fmt).strip().lower()
            if fmt == "epub":
                if exporters_mod is not None and callable(
                    getattr(exporters_mod, "export_epub_for_book", None)
                ):
                    book_meta = {
                        **meta,
                        "slug": valid_slug,
                        "en_title": title,
                        "author": author,
                        "genre": genre if genre != "Unknown" else meta.get("genre", ""),
                    }
                    lib_epub = exporters_mod.export_epub_for_book(
                        work_dir,
                        self.library_dir,
                        book_meta,
                        auto_cover=bool(options.get("auto_cover", True)),
                        description=description,
                        target_lang=target_lang,
                        illustrations_dir=ill_arg,
                    )
                    results["epub"] = str(lib_epub.relative_to(self.root_dir)).replace("\\", "/")
                else:
                    out_epub = resolve_contained_path(work_dir, f"{valid_slug}.epub")
                    epub_mod = importlib.import_module("04_export_epub")
                    epub_mod.export_epub(
                        in_json=translated_json,
                        out_epub=out_epub,
                        title=title,
                        author=author,
                        cover=cover_path,
                        description=description,
                        tags=tags,
                        target_lang=target_lang,
                        illustrations_dir=ill_arg,
                    )
                    self.library_dir.mkdir(parents=True, exist_ok=True)
                    lib_epub = self.store.library_epub_path(valid_slug)
                    shutil.copy2(out_epub, lib_epub)
                    results["epub"] = str(lib_epub.relative_to(self.root_dir)).replace("\\", "/")

            elif fmt == "html":
                if exporters_mod is None or not callable(
                    getattr(exporters_mod, "export_standalone_html", None)
                ):
                    raise RuntimeError("src/exporters.py export_standalone_html is unavailable.")
                out_path = resolve_contained_path(work_dir, f"{valid_slug}.html")
                exporters_mod.export_standalone_html(
                    translated_json,
                    out_path,
                    title=title,
                    author=author,
                    genre="" if genre == "Unknown" else genre,
                    description=str(description or ""),
                    cover_path=cover_path,
                    target_lang=target_lang,
                    illustrations_dir=ill_arg,
                )
                results["html"] = str(out_path.relative_to(self.root_dir)).replace("\\", "/")

            elif fmt == "bilingual_html":
                if exporters_mod is None or not callable(
                    getattr(exporters_mod, "export_bilingual_html", None)
                ):
                    raise RuntimeError("src/exporters.py export_bilingual_html is unavailable.")
                if not chapters_path.is_file():
                    raise FileNotFoundError(f"chapters.json required for bilingual export: {valid_slug!r}")
                out_path = resolve_contained_path(work_dir, f"{valid_slug}_bilingual.html")
                exporters_mod.export_bilingual_html(
                    translated_json,
                    chapters_path,
                    out_path,
                    title=title,
                    author=author,
                )
                results["bilingual_html"] = str(out_path.relative_to(self.root_dir)).replace("\\", "/")

            elif fmt == "bilingual_md":
                if exporters_mod is None or not callable(
                    getattr(exporters_mod, "export_bilingual_md", None)
                ):
                    raise RuntimeError("src/exporters.py export_bilingual_md is unavailable.")
                if not chapters_path.is_file():
                    raise FileNotFoundError(f"chapters.json required for bilingual export: {valid_slug!r}")
                out_path = resolve_contained_path(work_dir, f"{valid_slug}_bilingual.md")
                exporters_mod.export_bilingual_md(
                    translated_json,
                    chapters_path,
                    out_path,
                    title=title,
                    author=author,
                )
                results["bilingual_md"] = str(out_path.relative_to(self.root_dir)).replace("\\", "/")
            else:
                raise ValueError(f"Unsupported export format: {fmt!r}")

        return {"slug": valid_slug, "exported": results}

    def _generate_cover(
        self,
        slug: str,
        *,
        title: str,
        author: str,
        genre: str,
        zh_title: str = "",
        theme: str = "auto",
    ) -> Path:
        """Generate `work/<slug>/cover.png` using `src/cover_generator.py`."""
        cover_mod = importlib.import_module("cover_generator")
        fn = getattr(cover_mod, "generate_cover_png", None)
        if not callable(fn):
            raise RuntimeError("generate_cover_png not found in src/cover_generator.py.")
        work_dir = self.store.work_book_dir(slug)
        work_dir.mkdir(parents=True, exist_ok=True)
        out_path = resolve_contained_path(work_dir, "cover.png")

        kwargs = _bind_supported_kwargs(
            fn,
            {
                "output_path": out_path,
                "out_path": out_path,
                "title": title,
                "author": author,
                "genre": genre,
                "zh_title": zh_title,
                "theme": theme,
                "slug": slug,
            },
        )
        res = fn(**kwargs)
        if isinstance(res, (bytes, bytearray)) and not out_path.is_file():
            out_path.write_bytes(bytes(res))
        return out_path

    def start_job(
        self,
        job_type: str,
        slug: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate, enqueue, and launch a background job."""
        clean_type = str(job_type or "").strip().lower()
        if clean_type not in VALID_JOB_TYPES:
            raise ValueError(
                f"Invalid job_type {job_type!r}. Must be one of: {', '.join(VALID_JOB_TYPES)}"
            )
        opts = dict(options or {})
        valid_slug = validate_slug(str(slug).strip()) if slug and str(slug).strip() else None

        command: list[str] = []
        if clean_type == "export":
            valid_slug = self._require_slug(valid_slug, clean_type)
            command = ["internal:export", valid_slug]
        elif clean_type == "repair_batch":
            raw_slugs = opts.get("slugs")
            if isinstance(raw_slugs, str):
                raw_list = [s.strip() for s in raw_slugs.split(",") if s.strip()]
            elif isinstance(raw_slugs, list):
                raw_list = [str(s).strip() for s in raw_slugs if str(s).strip()]
            else:
                raw_list = []
            if not raw_list:
                raise ValueError("Job type 'repair_batch' requires a non-empty 'slugs' list.")
            validated_slugs = [validate_slug(s) for s in raw_list]
            opts["slugs"] = validated_slugs
            command = ["internal:repair_batch", *validated_slugs]
        else:
            command = self._build_command(clean_type, valid_slug, opts)

        with self._lock:
            if clean_type == "factory" and not valid_slug and self.active_job_count() > 0:
                raise ConflictError(
                    "Cannot start a full-workspace factory job while another job is active."
                )
            if valid_slug and self.has_active_job_for_slug(valid_slug):
                raise ConflictError(
                    f"Another job is already queued or running for book {valid_slug!r}."
                )
            if clean_type == "repair_batch":
                for s in opts.get("slugs") or []:
                    if self.has_active_job_for_slug(str(s)):
                        raise ConflictError(
                            f"Another job is already queued or running for book {s!r}."
                        )
            job = JobRecord(
                job_id=uuid.uuid4().hex[:12],
                job_type=clean_type,
                slug=valid_slug,
                options=opts,
                status="queued",
                command=command,
            )
            self._jobs[job.job_id] = job
        self._persist_jobs()

        if clean_type == "export":
            thread = threading.Thread(
                target=self._run_export_thread,
                args=(job,),
                name=f"lorelock-job-{job.job_id}",
                daemon=True,
            )
        elif clean_type == "repair_batch":
            thread = threading.Thread(
                target=self._run_repair_batch_thread,
                args=(job,),
                name=f"lorelock-job-{job.job_id}",
                daemon=True,
            )
        else:
            thread = threading.Thread(
                target=self._run_subprocess_thread,
                args=(job,),
                name=f"lorelock-job-{job.job_id}",
                daemon=True,
            )
        thread.start()
        return job.to_summary(include_logs=False)

    def _run_export_thread(self, job: JobRecord) -> None:
        """Execute an in-process export job and emit logs/status."""
        job.status = "running"
        job.started_at = _utc_now_iso()
        self._broadcast_status(job)
        self._append_log_and_broadcast(
            job, f"[{job.started_at}] Exporting {job.slug} formats={job.options.get('formats', ['epub'])}"
        )
        try:
            result = self.run_export_formats(job.slug or "", job.options)
            for fmt, rel in result.get("exported", {}).items():
                self._append_log_and_broadcast(job, f"Exported {fmt}: {rel}")
            job.exit_code = 0
            job.status = "cancelled" if job.cancel_requested else "completed"
        except Exception as exc:
            job.exit_code = 1
            job.error = str(exc)
            job.status = "cancelled" if job.cancel_requested else "failed"
            self._append_log_and_broadcast(job, f"ERROR: {exc}")
        finally:
            job.finished_at = _utc_now_iso()
            self._broadcast_status(job)
            self._persist_jobs()

    def _run_subprocess_thread(self, job: JobRecord) -> None:
        """Spawn and stream a pipeline subprocess until completion or cancellation."""
        job.started_at = _utc_now_iso()
        env = self._build_subprocess_env()
        self._append_log_and_broadcast(
            job, f"[{job.started_at}] $ {' '.join(job.command)}"
        )

        popen_extra = dict(subprocess_no_window_kwargs())
        if os.name != "nt":
            popen_extra["start_new_session"] = True
        try:
            proc = subprocess.Popen(
                job.command,
                cwd=str(self.root_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **popen_extra,
            )
        except Exception as exc:
            job.status = "failed"
            job.exit_code = -1
            job.error = f"Failed to launch subprocess: {exc}"
            job.finished_at = _utc_now_iso()
            self._append_log_and_broadcast(job, f"ERROR: {job.error}")
            self._broadcast_status(job)
            self._persist_jobs()
            return

        with self._lock:
            job.proc = proc
            if job.cancel_requested:
                try:
                    proc.terminate()
                except OSError:
                    pass
            else:
                job.status = "running"
        self._broadcast_status(job)
        self._persist_jobs()

        try:
            if proc.stdout is not None:
                for line in iter(proc.stdout.readline, ""):
                    if not line:
                        break
                    self._append_log_and_broadcast(job, line)
                proc.stdout.close()
            rc = proc.wait()
        except Exception as exc:
            rc = -1
            job.error = str(exc)
            self._append_log_and_broadcast(job, f"ERROR: {exc}")

        with self._lock:
            job.proc = None
            job.exit_code = rc
            job.finished_at = _utc_now_iso()
            if job.cancel_requested:
                job.status = "cancelled"
            elif rc == 0:
                job.status = "completed"
            else:
                job.status = "failed"
                if not job.error:
                    job.error = f"Process exited with code {rc}"

        if job.status == "completed" and job.slug and job.job_type in ("translate", "repair"):
            work_epub = resolve_contained_path(
                self.store.work_book_dir(job.slug), f"{job.slug}.epub"
            )
            if work_epub.is_file():
                try:
                    self.library_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(work_epub, self.store.library_epub_path(job.slug))
                except OSError:
                    pass

        if job.status in ("cancelled", "failed") and job.slug:
            try:
                self.store.reconcile_interrupted_books(
                    slugs={job.slug},
                    active_slugs=self._active_slugs(),
                )
            except Exception:
                pass

        self._append_log_and_broadcast(
            job, f"[{job.finished_at}] Job {job.status} (exit_code={job.exit_code})"
        )
        self._broadcast_status(job)
        self._persist_jobs()

    def _run_repair_batch_thread(self, job: JobRecord) -> None:
        """Sequentially repair multiple books via `python -m src.cli repair --slug <slug>`."""
        slugs = [str(s) for s in (job.options.get("slugs") or [])]
        with self._lock:
            job.status = "running"
            job.started_at = _utc_now_iso()
        self._broadcast_status(job)
        self._persist_jobs()

        env = self._build_subprocess_env()
        failed_slugs: list[str] = []
        succeeded = 0
        total = len(slugs)

        eff_provider = job.options.get("provider") or self.store._load_studio_settings().get(
            "default_provider"
        )
        for idx, book_slug in enumerate(slugs, start=1):
            if job.cancel_requested:
                break
            cmd = build_cli_cmd(["repair", "--slug", book_slug])
            if eff_provider:
                cmd.extend(["--provider", str(eff_provider)])
            if job.options.get("model"):
                cmd.extend(["--model", str(job.options["model"])])
            if job.options.get("service_tier"):
                cmd.extend(["--service-tier", str(job.options["service_tier"])])
            if job.options.get("auto_cover", True):
                cmd.append("--auto-cover")

            self._append_log_and_broadcast(
                job, f"=== [{idx}/{total}] Repairing {book_slug} ==="
            )
            self._append_log_and_broadcast(job, f"$ {' '.join(cmd)}")

            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.root_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                    **subprocess_no_window_kwargs(),
                )
            except Exception as exc:
                failed_slugs.append(book_slug)
                self._append_log_and_broadcast(job, f"ERROR launching repair for {book_slug}: {exc}")
                continue

            with self._lock:
                job.proc = proc
                if job.cancel_requested:
                    try:
                        proc.terminate()
                    except OSError:
                        pass

            try:
                if proc.stdout is not None:
                    for line in iter(proc.stdout.readline, ""):
                        if not line:
                            break
                        self._append_log_and_broadcast(job, line)
                    proc.stdout.close()
                rc = proc.wait()
            except Exception as exc:
                rc = -1
                self._append_log_and_broadcast(job, f"ERROR repairing {book_slug}: {exc}")

            with self._lock:
                job.proc = None

            if rc == 0:
                succeeded += 1
            else:
                failed_slugs.append(book_slug)
                self._append_log_and_broadcast(
                    job, f"Repair failed for {book_slug} (exit_code={rc})"
                )

        with self._lock:
            job.proc = None
            job.finished_at = _utc_now_iso()
            if job.cancel_requested:
                job.status = "cancelled"
                job.exit_code = -1
            elif not failed_slugs:
                job.status = "completed"
                job.exit_code = 0
            else:
                job.status = "failed"
                job.exit_code = 1
                job.error = f"Failed books: {', '.join(failed_slugs)}"

        if job.status in ("cancelled", "failed") and slugs:
            try:
                self.store.reconcile_interrupted_books(
                    slugs=set(slugs),
                    active_slugs=self._active_slugs(),
                )
            except Exception:
                pass

        self._append_log_and_broadcast(
            job,
            f"[{job.finished_at}] Batch repair {job.status}: {succeeded}/{total} succeeded",
        )
        self._broadcast_status(job)
        self._persist_jobs()

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        """Terminate a running/queued job cleanly and mark it cancelled."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise FileNotFoundError(f"Job not found: {job_id!r}")
            if job.status in TERMINAL_STATUSES:
                return job.to_summary(include_logs=False)
            job.cancel_requested = True
            proc = job.proc

        self._append_log_and_broadcast(job, f"[{_utc_now_iso()}] Cancellation requested...")
        if proc is not None and proc.poll() is None:
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True,
                        check=False,
                        timeout=5,
                        **subprocess_no_window_kwargs(),
                    )
                except Exception:
                    pass
            if proc.poll() is None:
                if os.name != "nt":
                    try:
                        import signal as _sig

                        os.killpg(os.getpgid(proc.pid), _sig.SIGTERM)
                    except (OSError, ProcessLookupError, AttributeError):
                        pass
                try:
                    proc.terminate()
                    try:
                        proc.wait(timeout=4.0)
                    except subprocess.TimeoutExpired:
                        if os.name != "nt":
                            try:
                                import signal as _sig

                                os.killpg(os.getpgid(proc.pid), _sig.SIGKILL)
                            except (OSError, ProcessLookupError, AttributeError):
                                pass
                        proc.kill()
                        proc.wait(timeout=2.0)
                except OSError:
                    pass
        else:
            with self._lock:
                if job.status not in TERMINAL_STATUSES:
                    job.status = "cancelled"
                    job.finished_at = _utc_now_iso()
            self._broadcast_status(job)
            self._persist_jobs()

        return self.get_job(job_id, include_logs=False)

    def active_job_count(self) -> int:
        """Return the number of queued or running jobs."""
        with self._lock:
            return sum(
                1 for job in self._jobs.values() if job.status not in TERMINAL_STATUSES
            )

    def cancel_all_active(self) -> int:
        """Cancel all queued or running jobs cleanly; return count cancelled."""
        with self._lock:
            active_ids = [
                job.job_id
                for job in self._jobs.values()
                if job.status not in TERMINAL_STATUSES
            ]
        cancelled = 0
        for job_id in active_ids:
            try:
                self.cancel_job(job_id)
                cancelled += 1
            except Exception:
                pass
        return cancelled

    def list_jobs(
        self,
        *,
        slug: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return recent job summaries sorted newest-first."""
        with self._lock:
            jobs = sorted(
                self._jobs.values(),
                key=lambda j: j.created_at,
                reverse=True,
            )
            filtered: list[dict[str, Any]] = []
            for job in jobs:
                if slug and job.slug != slug:
                    continue
                if status and job.status != status:
                    continue
                filtered.append(job.to_summary(include_logs=False))
                if len(filtered) >= max(1, limit):
                    break
            return filtered

    def clear_history(
        self,
        *,
        status: str | None = None,
        allowed_slugs: set[str] | None = None,
    ) -> dict[str, Any]:
        """Remove finished jobs (`completed`, `failed`, `cancelled`) and persist the updated history."""
        target_status = str(status).strip().lower() if status else None
        if target_status == "all":
            target_status = None
        removed = 0
        with self._lock:
            to_remove: list[str] = []
            for job_id, job in self._jobs.items():
                if job.status not in TERMINAL_STATUSES:
                    continue
                if target_status and job.status != target_status:
                    continue
                if allowed_slugs is not None and job.slug and job.slug not in allowed_slugs:
                    continue
                to_remove.append(job_id)
            for job_id in to_remove:
                del self._jobs[job_id]
            removed = len(to_remove)
            remaining = len(self._jobs)
        if removed > 0:
            self._persist_jobs()
        return {"cleared": removed, "remaining": remaining}

    def get_job(
        self, job_id: str, *, include_logs: bool = True, log_limit: int = 500
    ) -> dict[str, Any]:
        """Return a single job summary (with optional log tail)."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise FileNotFoundError(f"Job not found: {job_id!r}")
            return job.to_summary(include_logs=include_logs, log_limit=log_limit)

    def subscribe(self, job_id: str) -> queue.Queue[dict[str, Any]]:
        """Subscribe to live SSE log/status events for `job_id`, seeded with buffered logs."""
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=4096)
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise FileNotFoundError(f"Job not found: {job_id!r}")
            for line in job.logs:
                try:
                    q.put_nowait({"event": "log", "data": {"line": line}})
                except queue.Full:
                    break
            q.put_nowait(
                {
                    "event": "status",
                    "data": {
                        "job_id": job.job_id,
                        "status": job.status,
                        "exit_code": job.exit_code,
                        "error": job.error,
                    },
                }
            )
            if job.status not in TERMINAL_STATUSES:
                job.subscribers.append(q)
        return q

    def unsubscribe(self, job_id: str, q: queue.Queue[dict[str, Any]]) -> None:
        """Remove an SSE subscriber queue from `job_id`."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and q in job.subscribers:
                job.subscribers.remove(q)

    def _active_slugs(self) -> set[str]:
        """Collect all book slugs currently targeted by queued or running jobs."""
        active: set[str] = set()
        with self._lock:
            for j in self._jobs.values():
                if j.status not in ("queued", "running"):
                    continue
                if j.slug:
                    active.add(j.slug)
                if j.job_type == "repair_batch":
                    for item in j.options.get("slugs") or []:
                        cleaned = str(item or "").strip()
                        if cleaned:
                            active.add(cleaned)
        return active

    def has_active_job_for_slug(self, slug: str) -> bool:
        """Return True when a queued/running job targets `slug` (or runs the full factory)."""
        with self._lock:
            for j in self._jobs.values():
                if j.status not in ("queued", "running"):
                    continue
                if j.job_type == "factory":
                    return True
                if j.slug == slug:
                    return True
                if j.job_type == "repair_batch" and slug in [
                    str(s).strip() for s in (j.options.get("slugs") or [])
                ]:
                    return True
        return False

    def active_count(self) -> int:
        """Return the number of currently queued or running jobs."""
        return self.active_job_count()
