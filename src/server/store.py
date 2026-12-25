"""Thread-safe workspace store for LoreLock Studio metadata, files, settings, and caching."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import sys
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from app_paths import get_src_dir, get_web_dir, replace_file_with_retry  # noqa: E402
import secret_store  # noqa: E402

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
DEFAULT_WORKSPACE_ID = "default"
DEFAULT_BUDGET_CAP_USD = 95.0
DEFAULT_LOOKAHEAD_PCT = 10.0
MIN_LOOKAHEAD_PCT = 0.0
MAX_LOOKAHEAD_PCT = 25.0
ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")

VALID_PROVIDERS = ("gemini", "anthropic", "deepseek", "openrouter", "local")
VALID_SERVICE_TIERS = ("standard", "flex")
PROVIDER_ENV_KEYS: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "local": "LOCAL_API_KEY",
}
ALL_API_KEY_ENV_MAP: dict[str, str] = {
    **PROVIDER_ENV_KEYS,
    "openai": "OPENAI_API_KEY",
}
EXTRA_ENV_KEYS = ("LOCAL_BASE_URL", "DEEPSEEK_BASE_URL", "OPENROUTER_BASE_URL", "OPENAI_API_KEY")
CALQUES_FILES: dict[str, str] = {
    "zh": "calques.json",
    "ja": "calques_ja.json",
    "ko": "calques_ko.json",
}
COVER_EXTENSIONS = (".png", ".jpg", ".jpeg")


class InvalidSlugError(ValueError):
    """Raised when a book slug fails format validation."""


class PathTraversalError(ValueError):
    """Raised when a resolved path escapes its allowed root directory."""


class ConflictError(ValueError):
    """Raised when creating an entity that already exists."""


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_slug(slug: str) -> str:
    """Validate and return a safe book slug matching `^[a-z0-9][a-z0-9_-]{0,63}$`."""
    if not isinstance(slug, str):
        raise InvalidSlugError("Slug must be a string.")
    cleaned = slug.strip()
    if not SLUG_RE.match(cleaned):
        raise InvalidSlugError(
            f"Invalid slug {slug!r}: must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
        )
    return cleaned


def validate_workspace_id(workspace_id: str | None) -> str:
    """Validate and normalize a tenant workspace identifier, defaulting to `'default'`."""
    if workspace_id is None:
        return DEFAULT_WORKSPACE_ID
    cleaned = str(workspace_id).strip().lower()
    if not cleaned:
        return DEFAULT_WORKSPACE_ID
    if not WORKSPACE_ID_RE.match(cleaned):
        raise ValueError(
            f"Invalid workspace_id {workspace_id!r}: must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
        )
    return cleaned


def resolve_contained_path(base_dir: Path, *parts: str) -> Path:
    """Resolve `base_dir / parts` and guarantee containment inside `base_dir`."""
    base_resolved = base_dir.resolve()
    candidate = base_resolved.joinpath(*parts).resolve()
    if candidate != base_resolved and not candidate.is_relative_to(base_resolved):
        raise PathTraversalError(
            f"Resolved path {candidate} escapes allowed directory {base_resolved}."
        )
    return candidate


def mask_secret(value: str | None) -> str:
    """Mask an API key or secret so only first 4 and last 4 characters are visible."""
    if not value:
        return ""
    stripped = value.strip()
    if not stripped:
        return ""
    if len(stripped) <= 8:
        return "****"
    return f"{stripped[:4]}...{stripped[-4:]}"


def _looks_like_masked_secret(candidate: str, current: str | None) -> bool:
    """Return True when an incoming key value appears to be an unchanged masked placeholder."""
    stripped = candidate.strip()
    if not stripped:
        return True
    if stripped == "****" or set(stripped) <= {"*"}:
        return True
    if current and stripped == mask_secret(current):
        return True
    return False


def _create_backup(path: Path) -> None:
    """Create a `.bak` sibling copy before overwriting an existing file."""
    if path.is_file():
        bak_path = path.with_name(path.name + ".bak")
        shutil.copy2(path, bak_path)


def atomic_write_bytes(
    path: Path,
    data: bytes,
    *,
    backup: bool = False,
    mode: int | None = None,
) -> None:
    """Atomically write bytes to `path` via a temp file + `os.replace` (optional POSIX `mode`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup:
        _create_backup(path)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        if mode is not None and os.name != "nt":
            fd = os.open(
                str(tmp_path),
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                mode,
            )
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        else:
            with tmp_path.open("wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        replace_file_with_retry(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def atomic_write_text(
    path: Path,
    content: str,
    *,
    backup: bool = False,
    mode: int | None = None,
) -> None:
    """Atomically write UTF-8 text to `path` via temp file + `os.replace`."""
    atomic_write_bytes(path, content.encode("utf-8"), backup=backup, mode=mode)


def atomic_write_json(
    path: Path,
    data: Any,
    *,
    backup: bool = False,
    mode: int | None = None,
) -> None:
    """Atomically write pretty-printed UTF-8 JSON to `path`."""
    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, serialized, backup=backup, mode=mode)


def _format_env_value(value: str) -> str:
    """Format an environment variable value for `.env`, quoting only if needed."""
    cleaned = value.replace("\r", "").replace("\n", "").strip()
    if any(ch.isspace() or ch in ('"', "'", "#") for ch in cleaned):
        escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return cleaned


class WorkspaceStore:
    """Manages catalog, factory state, book files, calques, and provider `.env` settings."""

    def __init__(self, root_dir: Path | str) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.src_dir = get_src_dir(self.root_dir)
        self.raw_dir = self.root_dir / "raw"
        self.inbox_dir = self.raw_dir / "_inbox"
        self.work_dir = self.root_dir / "work"
        self.library_dir = self.root_dir / "library"
        self.web_dir = get_web_dir(self.root_dir)
        self.catalog_path = self.root_dir / "catalog.json"
        self.calques_path = self.root_dir / "calques.json"
        self.env_path = self.root_dir / ".env"
        self.factory_state_path = self.work_dir / "factory_state.json"
        self.studio_settings_path = self.work_dir / "_studio_settings.json"
        self.workspaces_path = self.work_dir / "_workspaces.json"
        self.metrics_cache_path = self.work_dir / "_metrics_cache.json"

        self._lock = threading.RLock()
        self._file_metric_cache: OrderedDict[str, tuple[int, int, Any]] = OrderedDict()
        self._metrics_cache_loaded = False
        self._metrics_cache_dirty = False

        if str(self.src_dir) not in sys.path:
            sys.path.insert(0, str(self.src_dir))

    def _import_src_module(self, name: str) -> Any:
        """Import a module from `src/` using `importlib`."""
        if str(self.src_dir) not in sys.path:
            sys.path.insert(0, str(self.src_dir))
        return importlib.import_module(name)

    def raw_book_dir(self, slug: str) -> Path:
        """Return validated, contained `raw/<slug>` path."""
        valid = validate_slug(slug)
        return resolve_contained_path(self.raw_dir, valid)

    def work_book_dir(self, slug: str) -> Path:
        """Return validated, contained `work/<slug>` path."""
        valid = validate_slug(slug)
        return resolve_contained_path(self.work_dir, valid)

    def library_epub_path(self, slug: str) -> Path:
        """Return validated, contained `library/<slug>.epub` path."""
        valid = validate_slug(slug)
        return resolve_contained_path(self.library_dir, f"{valid}.epub")

    def find_raw_txt(self, slug: str) -> Path | None:
        """Return the primary `.txt` file inside `raw/<slug>/` if present."""
        valid = validate_slug(slug)
        book_raw = resolve_contained_path(self.raw_dir, valid)
        if not book_raw.is_dir():
            return None
        preferred = book_raw / f"{valid}.txt"
        if preferred.is_file():
            return preferred
        txt_names: list[str] = []
        try:
            with os.scandir(book_raw) as it:
                for entry in it:
                    if entry.name.lower().endswith(".txt") and entry.is_file():
                        txt_names.append(entry.name)
        except OSError:
            return None
        if not txt_names:
            return None
        txt_names.sort(key=str.lower)
        return book_raw / txt_names[0]

    def find_cover_file(self, slug: str) -> Path | None:
        """Return existing cover image (`cover.png`, `cover.jpg`, or `cover.jpeg`) in `work/<slug>/`."""
        book_work = self.work_book_dir(slug)
        if not book_work.is_dir():
            return None
        for ext in COVER_EXTENSIONS:
            candidate = resolve_contained_path(book_work, f"cover{ext}")
            if candidate.is_file():
                return candidate
        return None

    def find_epub_file(self, slug: str) -> Path | None:
        """Return `library/<slug>.epub` if present, else `work/<slug>/<slug>.epub`."""
        lib_epub = self.library_epub_path(slug)
        if lib_epub.is_file():
            return lib_epub
        work_epub = resolve_contained_path(self.work_book_dir(slug), f"{validate_slug(slug)}.epub")
        if work_epub.is_file():
            return work_epub
        return None

    def _ensure_metrics_cache_loaded_unlocked(self) -> None:
        """Load persisted `_metrics_cache.json` once (caller must hold `self._lock`)."""
        if self._metrics_cache_loaded:
            return
        self._metrics_cache_loaded = True
        if not self.metrics_cache_path.is_file():
            return
        try:
            raw = json.loads(self.metrics_cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict) or raw.get("version") != 1:
            return
        entries = raw.get("entries")
        if not isinstance(entries, dict):
            return
        for key, item in entries.items():
            if (
                isinstance(key, str)
                and isinstance(item, list)
                and len(item) == 3
                and isinstance(item[0], int)
                and isinstance(item[1], int)
            ):
                self._file_metric_cache[key] = (item[0], item[1], item[2])

    def _flush_metrics_cache_unlocked(self) -> None:
        """Persist `_metrics_cache.json` atomically when dirty (caller must hold `self._lock`)."""
        if not self._metrics_cache_dirty or not self.work_dir.is_dir():
            return
        payload = {
            "version": 1,
            "entries": {
                key: [val[0], val[1], val[2]]
                for key, val in self._file_metric_cache.items()
            },
        }
        try:
            serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            atomic_write_text(self.metrics_cache_path, serialized, backup=False)
            self._metrics_cache_dirty = False
        except OSError:
            pass

    def _cached_json_metrics(
        self,
        path: Path,
        kind: str,
        *,
        stat_result: os.stat_result | None = None,
        flush_disk: bool = True,
    ) -> Any:
        """Read and cache compact JSON metrics keyed by `(path, mtime_ns, size)`."""
        if stat_result is not None:
            st = stat_result
        else:
            if not path.is_file():
                return None
            try:
                st = path.stat()
            except OSError:
                return None

        cache_key = f"{kind}:{path}"
        with self._lock:
            self._ensure_metrics_cache_loaded_unlocked()
            cached = self._file_metric_cache.get(cache_key)
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                self._file_metric_cache.move_to_end(cache_key)
                return cached[2]

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

        value: Any = None
        if kind == "translated_metrics" and isinstance(raw, dict):
            chapters = raw.get("chapters") or []
            meta = raw.get("metadata") or {}
            words = 0
            for ch in chapters:
                if isinstance(ch, dict):
                    words += int(ch.get("english_word_count") or ch.get("word_count") or 0)
            value = {
                "chapters_count": len(chapters) if isinstance(chapters, list) else 0,
                "english_words": words,
                "qa_summary": meta.get("qa_summary") if isinstance(meta, dict) else {},
                "estimated_cost_usd": float(meta.get("estimated_cost_usd", 0.0) or 0.0)
                if isinstance(meta, dict)
                else 0.0,
            }
        elif kind == "chapters_count" and isinstance(raw, list):
            value = len(raw)

        with self._lock:
            self._file_metric_cache[cache_key] = (st.st_mtime_ns, st.st_size, value)
            self._file_metric_cache.move_to_end(cache_key)
            while len(self._file_metric_cache) > 500:
                self._file_metric_cache.popitem(last=False)
            self._metrics_cache_dirty = True
            if flush_disk:
                self._flush_metrics_cache_unlocked()
        return value

    def _load_factory_state(self) -> dict[str, Any]:
        """Load `work/factory_state.json` safely."""
        if not self.factory_state_path.is_file():
            return {
                "version": 1,
                "updated_at": _utc_now_iso(),
                "budget_cap_usd": DEFAULT_BUDGET_CAP_USD,
                "cumulative_spend_usd": 0.0,
                "books": {},
            }
        try:
            data = json.loads(self.factory_state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("books", {})
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {
            "version": 1,
            "updated_at": _utc_now_iso(),
            "budget_cap_usd": DEFAULT_BUDGET_CAP_USD,
            "cumulative_spend_usd": 0.0,
            "books": {},
        }

    def _load_studio_settings(self) -> dict[str, Any]:
        """Load `work/_studio_settings.json`, falling back to `factory_state.json` budget."""
        state = self._load_factory_state()
        defaults: dict[str, Any] = {
            "budget_cap_usd": float(state.get("budget_cap_usd", DEFAULT_BUDGET_CAP_USD) or DEFAULT_BUDGET_CAP_USD),
            "default_provider": "anthropic",
            "default_service_tier": "standard",
            "lookahead_pct": DEFAULT_LOOKAHEAD_PCT,
        }
        if not self.studio_settings_path.is_file():
            return defaults
        try:
            loaded = json.loads(self.studio_settings_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                if "budget_cap_usd" in loaded and loaded["budget_cap_usd"] is not None:
                    defaults["budget_cap_usd"] = float(loaded["budget_cap_usd"])
                if loaded.get("default_provider") in VALID_PROVIDERS:
                    defaults["default_provider"] = str(loaded["default_provider"])
                if loaded.get("default_service_tier") in VALID_SERVICE_TIERS:
                    defaults["default_service_tier"] = str(loaded["default_service_tier"])
                if "lookahead_pct" in loaded and loaded["lookahead_pct"] is not None:
                    pct = float(loaded["lookahead_pct"])
                    defaults["lookahead_pct"] = max(
                        MIN_LOOKAHEAD_PCT, min(MAX_LOOKAHEAD_PCT, pct)
                    )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
        return defaults

    def _load_workspaces_doc_unlocked(self) -> dict[str, dict[str, Any]]:
        """Load persisted workspace definitions keyed by ID."""
        default_entry = {
            "id": DEFAULT_WORKSPACE_ID,
            "name": "Default Workspace",
            "description": "Shared default workspace",
            "is_default": True,
        }
        items: dict[str, dict[str, Any]] = {DEFAULT_WORKSPACE_ID: default_entry}
        if not self.workspaces_path.is_file():
            return items
        try:
            raw = json.loads(self.workspaces_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return items
        raw_list = raw.get("workspaces", []) if isinstance(raw, dict) else raw
        if not isinstance(raw_list, list):
            return items
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            try:
                ws_id = validate_workspace_id(entry.get("id"))
            except ValueError:
                continue
            items[ws_id] = {
                "id": ws_id,
                "name": str(entry.get("name") or ws_id).strip() or ws_id,
                "description": str(entry.get("description") or "").strip(),
                "is_default": ws_id == DEFAULT_WORKSPACE_ID,
            }
        return items

    def _save_workspaces_doc_unlocked(self, items: dict[str, dict[str, Any]]) -> None:
        ordered = [items[DEFAULT_WORKSPACE_ID]] + [
            items[k] for k in sorted(items) if k != DEFAULT_WORKSPACE_ID
        ]
        self.work_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.workspaces_path, {"version": 1, "workspaces": ordered}, backup=False)

    def list_workspaces(self, *, allowed_workspaces: set[str] | None = None) -> list[dict[str, Any]]:
        """Return workspace definitions with live book counts, optionally filtered to `allowed_workspaces`."""
        with self._lock:
            ws_map = self._load_workspaces_doc_unlocked()
            catalog = self.list_catalog()
            counts: dict[str, int] = {}
            for entry in catalog:
                ws_id = str(entry.get("workspace_id") or DEFAULT_WORKSPACE_ID)
                counts[ws_id] = counts.get(ws_id, 0) + 1
                if ws_id not in ws_map:
                    ws_map[ws_id] = {
                        "id": ws_id,
                        "name": ws_id,
                        "description": "",
                        "is_default": ws_id == DEFAULT_WORKSPACE_ID,
                    }

            result: list[dict[str, Any]] = []
            ordered_ids = [DEFAULT_WORKSPACE_ID] + sorted(k for k in ws_map if k != DEFAULT_WORKSPACE_ID)
            for ws_id in ordered_ids:
                if allowed_workspaces is not None and ws_id not in allowed_workspaces:
                    continue
                rec = dict(ws_map[ws_id])
                rec["book_count"] = counts.get(ws_id, 0)
                result.append(rec)
            return result

    def create_workspace(
        self,
        workspace_id: str,
        *,
        name: str = "",
        description: str = "",
    ) -> dict[str, Any]:
        """Create a new workspace/tenant group in `work/_workspaces.json`."""
        raw_id = str(workspace_id or "").strip().lower()
        if not raw_id:
            raise ValueError("workspace_id is required.")
        ws_id = validate_workspace_id(raw_id)
        clean_name = str(name or "").strip() or ws_id
        clean_desc = str(description or "").strip()

        with self._lock:
            ws_map = self._load_workspaces_doc_unlocked()
            if ws_id in ws_map:
                raise ConflictError(f"Workspace {ws_id!r} already exists.")
            record = {
                "id": ws_id,
                "name": clean_name,
                "description": clean_desc,
                "is_default": False,
            }
            ws_map[ws_id] = record
            self._save_workspaces_doc_unlocked(ws_map)
            return {**record, "book_count": 0}

    def delete_workspace(self, workspace_id: str) -> dict[str, Any]:
        """Delete a non-default workspace and reassign its catalog books to `'default'`."""
        ws_id = validate_workspace_id(workspace_id)
        if ws_id == DEFAULT_WORKSPACE_ID:
            raise ValueError("Cannot delete the default workspace.")

        with self._lock:
            ws_map = self._load_workspaces_doc_unlocked()
            existed = ws_id in ws_map
            if existed:
                ws_map.pop(ws_id, None)
                self._save_workspaces_doc_unlocked(ws_map)

            entries = self.list_catalog()
            reassigned = 0
            updated_entries: list[dict[str, str]] = []
            for entry in entries:
                item = dict(entry)
                if item.get("workspace_id", DEFAULT_WORKSPACE_ID) == ws_id:
                    item["workspace_id"] = DEFAULT_WORKSPACE_ID
                    reassigned += 1
                updated_entries.append(item)

            if not existed and reassigned == 0:
                raise FileNotFoundError(f"Workspace {ws_id!r} not found.")
            if reassigned > 0:
                self._save_catalog(updated_entries)

            return {"deleted": ws_id, "reassigned_books": reassigned}

    def get_book_workspace(self, slug: str) -> str:
        """Resolve the workspace ID owning `slug` (defaults to `'default'`)."""
        valid = validate_slug(slug)
        with self._lock:
            for entry in self.list_catalog():
                if entry["slug"] == valid:
                    return str(entry.get("workspace_id") or DEFAULT_WORKSPACE_ID)
            meta_path = resolve_contained_path(self.work_book_dir(valid), "meta.json")
            if meta_path.is_file():
                try:
                    raw = json.loads(meta_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and raw.get("workspace_id"):
                        return validate_workspace_id(str(raw["workspace_id"]))
                except (OSError, ValueError, json.JSONDecodeError):
                    pass
            return DEFAULT_WORKSPACE_ID

    def list_accessible_slugs(self, allowed_workspaces: set[str] | None) -> set[str] | None:
        """Return set of book slugs belonging to `allowed_workspaces`, or None when unrestricted."""
        if allowed_workspaces is None:
            return None
        catalog = self.list_catalog()
        cat_ws = {e["slug"]: str(e.get("workspace_id") or DEFAULT_WORKSPACE_ID) for e in catalog}
        state = self._load_factory_state()
        all_slugs = self._collect_book_slugs(catalog, state)
        return {
            s
            for s in all_slugs
            if cat_ws.get(s, DEFAULT_WORKSPACE_ID) in allowed_workspaces
        }

    def list_catalog(
        self,
        *,
        workspaces: set[str] | list[str] | tuple[str, ...] | str | None = None,
    ) -> list[dict[str, str]]:
        """Read `catalog.json` entries as a normalized list of dicts."""
        allowed: set[str] | None = None
        if workspaces is not None:
            if isinstance(workspaces, str):
                allowed = {validate_workspace_id(workspaces)}
            else:
                allowed = {validate_workspace_id(w) for w in workspaces}

        with self._lock:
            if not self.catalog_path.is_file():
                return []
            raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
            items = raw.get("books", []) if isinstance(raw, dict) else raw
            if not isinstance(items, list):
                return []
            entries: list[dict[str, str]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                slug = str(item.get("slug", "")).strip()
                if not slug:
                    continue
                try:
                    ws_id = validate_workspace_id(item.get("workspace_id") or item.get("workspace"))
                except ValueError:
                    ws_id = DEFAULT_WORKSPACE_ID
                if allowed is not None and ws_id not in allowed:
                    continue
                entry = {
                    "slug": slug,
                    "zh_title": str(item.get("zh_title", "")).strip(),
                    "en_title": str(item.get("en_title", "")).strip(),
                    "author": str(item.get("author", "")).strip(),
                    "genre": str(item.get("genre", "")).strip(),
                    "book_id": str(item.get("book_id", "")).strip(),
                    "workspace_id": ws_id,
                }
                src_lang = str(item.get("source_lang", "")).strip().lower()
                if src_lang:
                    entry["source_lang"] = src_lang
                entries.append(entry)
            return entries

    def _save_catalog(self, entries: list[dict[str, str]]) -> None:
        """Persist `catalog.json` atomically with `.bak` backup."""
        atomic_write_json(self.catalog_path, entries, backup=True)

    def add_catalog_entry(self, payload: dict[str, Any]) -> dict[str, str]:
        """Add a new book entry to `catalog.json`."""
        if not isinstance(payload, dict):
            raise ValueError("Catalog entry payload must be a JSON object.")

        zh_title = str(payload.get("zh_title", "")).strip()
        en_title = str(payload.get("en_title", "")).strip()
        raw_slug = str(payload.get("slug", "")).strip()

        if not raw_slug:
            factory_mod = self._import_src_module("06_factory")
            seed = en_title or zh_title
            if not seed:
                raise ValueError("Either 'slug', 'en_title', or 'zh_title' is required.")
            raw_slug = factory_mod.derive_safe_slug(seed)

        slug = validate_slug(raw_slug)
        ws_id = validate_workspace_id(payload.get("workspace_id") or payload.get("workspace"))
        entry: dict[str, str] = {
            "slug": slug,
            "zh_title": zh_title or en_title or slug,
            "en_title": en_title or zh_title or slug,
            "author": str(payload.get("author", "")).strip() or "Unknown",
            "genre": str(payload.get("genre", "")).strip() or "Unknown",
            "book_id": str(payload.get("book_id", "")).strip(),
            "workspace_id": ws_id,
        }
        src_lang = str(payload.get("source_lang", "")).strip().lower()
        if src_lang in ("zh", "ja", "ko"):
            entry["source_lang"] = src_lang

        with self._lock:
            entries = self.list_catalog()
            if any(item["slug"] == slug for item in entries):
                raise ConflictError(f"Catalog entry already exists for slug {slug!r}.")
            entries.append(entry)
            self._save_catalog(entries)
        return entry

    def update_catalog_entry(self, slug: str, payload: dict[str, Any]) -> dict[str, str]:
        """Update an existing catalog entry in `catalog.json`."""
        valid = validate_slug(slug)
        if not isinstance(payload, dict):
            raise ValueError("Catalog update payload must be a JSON object.")

        with self._lock:
            entries = self.list_catalog()
            target_idx = next((i for i, item in enumerate(entries) if item["slug"] == valid), None)
            if target_idx is None:
                raise FileNotFoundError(f"Catalog entry not found for slug {valid!r}.")

            current = dict(entries[target_idx])
            for field in ("zh_title", "en_title", "author", "genre", "book_id", "source_lang"):
                if field in payload and payload[field] is not None:
                    current[field] = str(payload[field]).strip()
            if "workspace_id" in payload and payload["workspace_id"] is not None:
                current["workspace_id"] = validate_workspace_id(str(payload["workspace_id"]))
            elif "workspace" in payload and payload["workspace"] is not None:
                current["workspace_id"] = validate_workspace_id(str(payload["workspace"]))
            entries[target_idx] = current
            self._save_catalog(entries)
        return current

    def delete_catalog_entry(self, slug: str) -> dict[str, str]:
        """Delete a catalog entry from `catalog.json`."""
        valid = validate_slug(slug)
        with self._lock:
            entries = self.list_catalog()
            remaining = [item for item in entries if item["slug"] != valid]
            if len(remaining) == len(entries):
                raise FileNotFoundError(f"Catalog entry not found for slug {valid!r}.")
            self._save_catalog(remaining)
        return {"deleted": valid}

    def delete_book(self, slug: str) -> dict[str, Any]:
        """Delete a book completely from catalog, factory state, raw/, work/, and library/."""
        valid = validate_slug(slug)
        with self._lock:
            entries = self.list_catalog()
            in_catalog = any(item["slug"] == valid for item in entries)
            state = self._load_factory_state()
            books_map = state.get("books") if isinstance(state.get("books"), dict) else {}
            in_state = valid in books_map

            book_work = self.work_book_dir(valid)
            book_raw = self.raw_book_dir(valid)
            loose_raw = resolve_contained_path(self.raw_dir, f"{valid}.txt")
            export_names = (
                f"{valid}.epub",
                f"{valid}_bilingual.epub",
                f"{valid}_read_along.epub",
                f"{valid}.html",
                f"{valid}_bilingual.html",
                f"{valid}_bilingual.md",
                f"{valid}_anki.tsv",
                f"{valid}.m4b",
                f"{valid}_mp3.zip",
            )
            export_paths = [
                (fname, resolve_contained_path(self.library_dir, fname))
                for fname in export_names
            ]
            has_exports = any(p.is_file() for _, p in export_paths)

            if (
                not in_catalog
                and not in_state
                and not book_work.exists()
                and not book_raw.exists()
                and not loose_raw.is_file()
                and not has_exports
            ):
                raise FileNotFoundError(f"Book not found: {valid!r}.")

            removed: list[str] = []
            if in_catalog:
                self._save_catalog([item for item in entries if item["slug"] != valid])
                removed.append("catalog")

            if in_state:
                del books_map[valid]
                state["updated_at"] = _utc_now_iso()
                atomic_write_json(self.factory_state_path, state, backup=False)
                removed.append("factory_state")

            if book_work.exists():
                shutil.rmtree(book_work)
                removed.append("work_dir")

            if book_raw.exists():
                shutil.rmtree(book_raw)
                removed.append("raw_dir")

            if loose_raw.is_file():
                loose_raw.unlink()
                removed.append(f"raw/{valid}.txt")

            for fname, exp_path in export_paths:
                if exp_path.is_file():
                    exp_path.unlink()
                    removed.append(f"library/{fname}")

            self._ensure_metrics_cache_loaded_unlocked()
            work_prefix = str(book_work)
            raw_prefix = str(book_raw)
            stale_cache_keys = [
                k
                for k in self._file_metric_cache
                if work_prefix in k or raw_prefix in k
            ]
            for k in stale_cache_keys:
                self._file_metric_cache.pop(k, None)
            if stale_cache_keys:
                self._metrics_cache_dirty = True
                self._flush_metrics_cache_unlocked()

        return {"deleted": valid, "removed": removed}

    def reconcile_interrupted_books(
        self,
        *,
        slugs: set[str] | None = None,
        active_slugs: set[str] | None = None,
    ) -> list[str]:
        """Reset transient/interrupted statuses (`REPAIRING`, `RUNNING`, etc.) when no job owns them."""
        transient_statuses = {
            "REPAIRING",
            "RUNNING",
            "IN_PROGRESS",
            "INGESTING",
            "PASS1_RUNNING",
            "PASS2_RUNNING",
        }
        reconciled: list[str] = []
        with self._lock:
            if not self.factory_state_path.is_file():
                return []
            state = self._load_factory_state()
            books_map = state.get("books")
            if not isinstance(books_map, dict):
                return []

            now = _utc_now_iso()
            for book_slug, rec in books_map.items():
                if not isinstance(rec, dict) or not SLUG_RE.match(str(book_slug)):
                    continue
                if slugs is not None and book_slug not in slugs:
                    continue
                if active_slugs is not None and book_slug in active_slugs:
                    continue

                cur = str(rec.get("status", "")).upper()
                if cur not in transient_statuses:
                    continue

                audit = rec.get("audit") if isinstance(rec.get("audit"), dict) else {}
                audit_status = str(audit.get("status", "")).upper()
                crit = int(audit.get("critical_issues", 0) or 0)

                if cur == "REPAIRING":
                    new_status = "COMPLETED" if (audit_status == "PASS" and crit == 0) else "FAILED"
                elif audit_status == "FAIL" or crit > 0 or rec.get("error"):
                    new_status = "FAILED"
                else:
                    book_work = self.work_book_dir(book_slug)
                    if (book_work / "translated.json").is_file():
                        new_status = (
                            "COMPLETED"
                            if self.find_epub_file(book_slug) is not None
                            else "PASS2_DONE"
                        )
                    elif (book_work / "story_bible.json").is_file():
                        new_status = "PASS1_DONE"
                    elif (book_work / "chapters.json").is_file():
                        new_status = "INGESTED"
                    else:
                        new_status = "QUEUED"

                rec["status"] = new_status
                rec["updated_at"] = now
                reconciled.append(book_slug)

            if reconciled:
                state["updated_at"] = now
                atomic_write_json(self.factory_state_path, state, backup=False)

        return reconciled

    def save_inbox_upload(
        self,
        filename: str,
        data_bytes: bytes,
        *,
        slug: str | None = None,
        overwrite: bool = True,
    ) -> dict[str, Any]:
        """Validate and stage an uploaded `.txt` novel into `raw/<slug>/<slug>.txt`."""
        if not data_bytes:
            raise ValueError("Uploaded file is empty.")

        clean_name = Path(filename or "").name.strip()
        if not clean_name:
            raise ValueError("Upload filename is required.")
        if Path(clean_name).suffix.lower() != ".txt":
            raise ValueError("Only .txt novel files are supported for inbox upload.")

        catalog = self.list_catalog()
        factory_mod = self._import_src_module("06_factory")

        if slug is not None and str(slug).strip():
            resolved_slug = validate_slug(str(slug).strip())
            cat_map = {item["slug"]: item for item in catalog}
            meta = dict(cat_map.get(resolved_slug, {}))
            if not meta:
                matched = factory_mod.match_filename_to_catalog(clean_name, catalog)
                meta = {
                    "slug": resolved_slug,
                    "zh_title": matched.get("zh_title") or Path(clean_name).stem,
                    "en_title": matched.get("en_title") or Path(clean_name).stem,
                    "author": matched.get("author") or "Unknown",
                    "genre": matched.get("genre") or "Unknown",
                    "book_id": matched.get("book_id") or "",
                }
        else:
            meta = factory_mod.match_filename_to_catalog(clean_name, catalog)
            resolved_slug = validate_slug(meta["slug"])

        dest_raw_dir = self.raw_book_dir(resolved_slug)
        dest_work_dir = self.work_book_dir(resolved_slug)
        dest_txt = resolve_contained_path(dest_raw_dir, f"{resolved_slug}.txt")

        if dest_txt.exists() and not overwrite:
            raise ConflictError(f"Raw novel already exists for slug {resolved_slug!r}.")

        dest_raw_dir.mkdir(parents=True, exist_ok=True)
        dest_work_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(dest_txt, data_bytes, backup=dest_txt.exists())

        return {
            "slug": resolved_slug,
            "filename": clean_name,
            "raw_path": str(dest_txt.relative_to(self.root_dir)).replace("\\", "/"),
            "size_bytes": len(data_bytes),
            "meta": meta,
            "staged": True,
        }

    def _collect_book_slugs(
        self, catalog: list[dict[str, str]], state: dict[str, Any]
    ) -> list[str]:
        """Collect sorted valid slugs across catalog, factory state, raw/, work/, and library/."""
        slugs: set[str] = set()

        for entry in catalog:
            s = entry.get("slug", "")
            if SLUG_RE.match(s):
                slugs.add(s)

        for s in (state.get("books") or {}).keys():
            if isinstance(s, str) and SLUG_RE.match(s):
                slugs.add(s)

        for folder in (self.raw_dir, self.work_dir):
            if folder.is_dir():
                try:
                    with os.scandir(folder) as it:
                        for child in it:
                            if SLUG_RE.match(child.name) and child.is_dir():
                                slugs.add(child.name)
                except OSError:
                    pass

        if self.library_dir.is_dir():
            try:
                with os.scandir(self.library_dir) as it:
                    for child in it:
                        name = child.name
                        if name.lower().endswith(".epub"):
                            stem = name[:-5]
                            if SLUG_RE.match(stem) and child.is_file():
                                slugs.add(stem)
            except OSError:
                pass

        return sorted(slugs)

    def count_books(self, *, allowed_workspaces: set[str] | None = None) -> int:
        """Return total visible books count without parsing per-book JSON artifacts."""
        catalog = self.list_catalog()
        state = self._load_factory_state()
        slugs = self._collect_book_slugs(catalog, state)
        if allowed_workspaces is None:
            return len(slugs)
        cat_ws = {
            e["slug"]: str(e.get("workspace_id") or DEFAULT_WORKSPACE_ID)
            for e in catalog
        }
        return sum(
            1 for s in slugs if cat_ws.get(s, DEFAULT_WORKSPACE_ID) in allowed_workspaces
        )

    def _build_book_summary(
        self,
        slug: str,
        catalog_by_slug: dict[str, dict[str, str]],
        state_books: dict[str, Any],
        *,
        lib_epub_slugs: set[str] | None = None,
        raw_dir_slugs: set[str] | None = None,
        defer_metrics_flush: bool = False,
    ) -> dict[str, Any]:
        """Merge catalog, factory state, and on-disk files into one normalized book record."""
        if not isinstance(slug, str) or not SLUG_RE.match(slug):
            slug = validate_slug(slug)
        work_dir = self.work_dir / slug
        if work_dir.parent != self.work_dir:
            raise PathTraversalError(f"Invalid work directory for slug: {slug!r}")

        cat = catalog_by_slug.get(slug, {})
        rec = state_books.get(slug) if isinstance(state_books.get(slug), dict) else {}
        rec_meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}

        work_files: dict[str, os.DirEntry[str]] = {}
        if work_dir.is_dir():
            try:
                with os.scandir(work_dir) as it:
                    for entry in it:
                        if entry.is_file():
                            work_files[entry.name.lower()] = entry
            except OSError:
                work_files = {}

        if raw_dir_slugs is not None and slug not in raw_dir_slugs:
            has_raw = False
        else:
            has_raw = self.find_raw_txt(slug) is not None

        chapters_entry = work_files.get("chapters.json")
        translated_entry = work_files.get("translated.json")
        has_chapters = chapters_entry is not None
        has_bible = "story_bible.json" in work_files
        has_translated = translated_entry is not None
        has_translated_md = "translated.md" in work_files
        has_report = "report.md" in work_files
        has_log = "factory.log" in work_files
        has_cover = any(f"cover{ext}" in work_files for ext in COVER_EXTENSIONS)
        if lib_epub_slugs is not None:
            has_epub = (slug in lib_epub_slugs) or (f"{slug}.epub" in work_files)
        else:
            has_epub = self.find_epub_file(slug) is not None

        zh_title = cat.get("zh_title") or str(rec_meta.get("zh_title", "")).strip() or slug
        en_title = cat.get("en_title") or str(rec_meta.get("en_title", "")).strip() or zh_title
        author = cat.get("author") or str(rec_meta.get("author", "")).strip() or "Unknown"
        genre = cat.get("genre") or str(rec_meta.get("genre", "")).strip() or "Unknown"
        book_id = cat.get("book_id") or str(rec_meta.get("book_id", "")).strip()
        workspace_id = cat.get("workspace_id") or str(rec_meta.get("workspace_id", "")).strip() or DEFAULT_WORKSPACE_ID

        chapters_count = int(rec.get("chapters_count", 0) or 0)
        if chapters_count <= 0 and chapters_entry is not None:
            try:
                ch_stat = chapters_entry.stat()
            except OSError:
                ch_stat = None
            cached_ch = self._cached_json_metrics(
                work_dir / chapters_entry.name,
                "chapters_count",
                stat_result=ch_stat,
                flush_disk=not defer_metrics_flush,
            )
            if isinstance(cached_ch, int):
                chapters_count = cached_ch

        costs = rec.get("costs") if isinstance(rec.get("costs"), dict) else {}
        pass1_usd = float(costs.get("pass1_usd", 0.0) or 0.0)
        pass2_usd = float(costs.get("pass2_usd", 0.0) or 0.0)
        total_usd = float(costs.get("total_usd", 0.0) or 0.0)
        english_words = int(rec.get("english_words", 0) or 0)
        pass2_qa = dict(rec.get("pass2_qa") or {})

        needs_translated_metrics = has_translated and (
            english_words <= 0
            or chapters_count <= 0
            or (pass2_usd == 0.0 and total_usd == 0.0)
            or not pass2_qa
        )
        translated_metrics: dict[str, Any] | None = None
        if needs_translated_metrics and translated_entry is not None:
            try:
                tr_stat = translated_entry.stat()
            except OSError:
                tr_stat = None
            translated_metrics = self._cached_json_metrics(
                work_dir / translated_entry.name,
                "translated_metrics",
                stat_result=tr_stat,
                flush_disk=not defer_metrics_flush,
            )
        if isinstance(translated_metrics, dict):
            if english_words <= 0:
                english_words = int(translated_metrics.get("english_words", 0) or 0)
            if chapters_count <= 0:
                chapters_count = int(translated_metrics.get("chapters_count", 0) or 0)

        status = str(rec.get("status", "")).strip()
        if not status:
            if has_epub and has_translated:
                status = "COMPLETED"
            elif has_translated:
                status = "PASS2_DONE"
            elif has_bible:
                status = "PASS1_DONE"
            elif has_chapters:
                status = "INGESTED"
            elif has_raw:
                status = "QUEUED"
            else:
                status = "CATALOGED"

        stages_completed = list(rec.get("stages_completed") or [])
        if not stages_completed:
            if has_chapters:
                stages_completed.append("INGEST")
            if has_bible:
                stages_completed.append("PASS1")
            if has_translated:
                stages_completed.append("PASS2")
            if has_report:
                stages_completed.append("REPORT")

        if pass2_usd == 0.0 and isinstance(translated_metrics, dict):
            pass2_usd = float(translated_metrics.get("estimated_cost_usd", 0.0) or 0.0)
        if total_usd == 0.0 and (pass1_usd > 0.0 or pass2_usd > 0.0):
            total_usd = round(pass1_usd + pass2_usd, 6)

        if not pass2_qa and isinstance(translated_metrics, dict) and translated_metrics.get("qa_summary"):
            qa_sum = translated_metrics["qa_summary"]
            passed = int(qa_sum.get("passed_first_try", 0) or 0) + int(qa_sum.get("auto_healed", 0) or 0)
            flagged = int(qa_sum.get("flagged", 0) or 0)
            total_assessed = passed + flagged
            pass2_qa = {
                "total_chapters": chapters_count or total_assessed,
                "english_words": english_words,
                "qa_summary": qa_sum,
                "pass_rate_pct": round((passed / total_assessed) * 100.0, 2) if total_assessed > 0 else 0.0,
            }

        return {
            "slug": slug,
            "workspace_id": workspace_id,
            "meta": {
                "slug": slug,
                "zh_title": zh_title,
                "en_title": en_title,
                "author": author,
                "genre": genre,
                "book_id": book_id,
                "workspace_id": workspace_id,
            },
            "status": status,
            "stages_completed": stages_completed,
            "chapters_count": chapters_count,
            "english_words": english_words,
            "pass1_qa": rec.get("pass1_qa") or {},
            "pass2_qa": pass2_qa,
            "audit": rec.get("audit") or {},
            "costs": {
                "pass1_anchor_usd": float(costs.get("pass1_anchor_usd", 0.0) or 0.0),
                "pass1_worker_usd": float(costs.get("pass1_worker_usd", 0.0) or 0.0),
                "pass1_usd": pass1_usd,
                "pass2_usd": pass2_usd,
                "total_usd": total_usd,
                "pass1_tokens": costs.get("pass1_tokens") or {},
                "pass2_tokens": costs.get("pass2_tokens") or {},
            },
            "error": str(rec.get("error", "") or ""),
            "updated_at": str(rec.get("updated_at", "") or ""),
            "in_catalog": slug in catalog_by_slug,
            "artifacts": {
                "has_raw": has_raw,
                "has_chapters": has_chapters,
                "has_bible": has_bible,
                "has_translated": has_translated,
                "has_translated_md": has_translated_md,
                "has_epub": has_epub,
                "has_cover": has_cover,
                "has_report": has_report,
                "has_log": has_log,
            },
        }

    def get_dashboard(
        self,
        *,
        allowed_workspaces: set[str] | None = None,
    ) -> dict[str, Any]:
        """Build the aggregated dashboard payload across catalog, factory state, and disk."""
        catalog = self.list_catalog()
        catalog_by_slug = {entry["slug"]: entry for entry in catalog}
        state = self._load_factory_state()
        settings = self._load_studio_settings()
        state_books = state.get("books") if isinstance(state.get("books"), dict) else {}

        lib_epub_slugs: set[str] = set()
        if self.library_dir.is_dir():
            try:
                with os.scandir(self.library_dir) as it:
                    for child in it:
                        name = child.name
                        if name.lower().endswith(".epub"):
                            stem = name[:-5]
                            if SLUG_RE.match(stem) and child.is_file():
                                lib_epub_slugs.add(stem)
            except OSError:
                pass

        raw_dir_slugs: set[str] = set()
        if self.raw_dir.is_dir():
            try:
                with os.scandir(self.raw_dir) as it:
                    for child in it:
                        if SLUG_RE.match(child.name) and child.is_dir():
                            raw_dir_slugs.add(child.name)
            except OSError:
                pass

        slugs = self._collect_book_slugs(catalog, state)
        books = [
            self._build_book_summary(
                s,
                catalog_by_slug,
                state_books,
                lib_epub_slugs=lib_epub_slugs,
                raw_dir_slugs=raw_dir_slugs,
                defer_metrics_flush=True,
            )
            for s in slugs
        ]
        with self._lock:
            self._flush_metrics_cache_unlocked()
        if allowed_workspaces is not None:
            books = [b for b in books if b.get("workspace_id", DEFAULT_WORKSPACE_ID) in allowed_workspaces]

        budget_cap = float(settings.get("budget_cap_usd", DEFAULT_BUDGET_CAP_USD))
        cumulative_spend = round(
            sum(float(b["costs"].get("total_usd", 0.0) or 0.0) for b in books), 6
        )
        if allowed_workspaces is None and cumulative_spend == 0.0 and state.get("cumulative_spend_usd"):
            cumulative_spend = round(float(state.get("cumulative_spend_usd", 0.0) or 0.0), 6)
        remaining = round(max(0.0, budget_cap - cumulative_spend), 6)

        completed = sum(1 for b in books if b["status"] == "COMPLETED")
        failed = sum(1 for b in books if b["status"] in ("FAILED", "PASS1_QA_FAILED"))
        in_progress = sum(
            1
            for b in books
            if b["status"]
            not in ("COMPLETED", "FAILED", "PASS1_QA_FAILED", "QUEUED", "CATALOGED", "BUDGET_PAUSED")
        )
        total_chapters = sum(int(b.get("chapters_count", 0) or 0) for b in books)
        total_english_words = sum(int(b.get("english_words", 0) or 0) for b in books)
        epub_count = sum(1 for b in books if b["artifacts"]["has_epub"])

        inbox_files: list[str] = []
        if self.inbox_dir.is_dir():
            inbox_files = sorted(
                p.name
                for p in self.inbox_dir.iterdir()
                if p.is_file() and p.suffix.lower() == ".txt" and not p.name.startswith(".")
            )

        return {
            "budget_cap_usd": budget_cap,
            "cumulative_spend_usd": cumulative_spend,
            "remaining_usd": remaining,
            "updated_at": state.get("updated_at") or _utc_now_iso(),
            "totals": {
                "books": len(books),
                "completed": completed,
                "failed": failed,
                "in_progress": in_progress,
                "total_chapters": total_chapters,
                "total_english_words": total_english_words,
                "epub_count": epub_count,
            },
            "inbox_files": inbox_files,
            "books": books,
        }

    def get_book_detail(self, slug: str) -> dict[str, Any]:
        """Return detailed book record, artifact paths, bible/report previews, and downloads."""
        valid = validate_slug(slug)
        catalog = self.list_catalog()
        catalog_by_slug = {entry["slug"]: entry for entry in catalog}
        state = self._load_factory_state()
        state_books = state.get("books") if isinstance(state.get("books"), dict) else {}

        known_slugs = set(self._collect_book_slugs(catalog, state))
        if valid not in known_slugs:
            raise FileNotFoundError(f"Book not found: {valid!r}")

        summary = self._build_book_summary(valid, catalog_by_slug, state_books)
        work_dir = self.work_book_dir(valid)
        raw_txt = self.find_raw_txt(valid)

        bible_summary: dict[str, Any] | None = None
        bible_path = resolve_contained_path(work_dir, "story_bible.json")
        if bible_path.is_file():
            try:
                bible = json.loads(bible_path.read_text(encoding="utf-8"))
                if isinstance(bible, dict):
                    bible_summary = {
                        "world_profile": bible.get("world_profile") or {},
                        "character_count": len(bible.get("characters") or []),
                        "hierarchy_count": len(bible.get("hierarchies") or []),
                        "lore_count": len(bible.get("lore_entries") or []),
                        "recap_count": len(bible.get("chapter_recaps") or []),
                    }
            except (OSError, json.JSONDecodeError):
                bible_summary = None

        report_md: str | None = None
        report_path = resolve_contained_path(work_dir, "REPORT.md")
        if report_path.is_file():
            try:
                report_md = report_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                report_md = None

        available_downloads: list[str] = []
        for fmt in ("epub", "md", "html", "bilingual_html", "bilingual_md", "json", "bible", "m4b", "mp3_zip"):
            if self.resolve_download_path(valid, fmt) is not None:
                available_downloads.append(fmt)

        raw_info: dict[str, Any] | None = None
        if raw_txt is not None:
            try:
                raw_info = {
                    "filename": raw_txt.name,
                    "path": str(raw_txt.relative_to(self.root_dir)).replace("\\", "/"),
                    "size_bytes": raw_txt.stat().st_size,
                }
            except OSError:
                raw_info = None

        summary["raw"] = raw_info
        summary["bible_summary"] = bible_summary
        summary["report_md"] = report_md
        summary["available_downloads"] = available_downloads
        summary["cover_url"] = f"/api/books/{valid}/cover"
        return summary

    def resolve_download_path(self, slug: str, fmt: str) -> tuple[Path, str] | None:
        """Resolve `(file_path, download_filename)` for a supported download format."""
        valid = validate_slug(slug)
        work_dir = self.work_book_dir(valid)
        clean_fmt = fmt.strip().lower()

        if clean_fmt == "epub":
            epub = self.find_epub_file(valid)
            return (epub, f"{valid}.epub") if epub else None
        if clean_fmt == "md":
            p = resolve_contained_path(work_dir, "translated.md")
            return (p, f"{valid}.md") if p.is_file() else None
        if clean_fmt == "json":
            p = resolve_contained_path(work_dir, "translated.json")
            return (p, f"{valid}_translated.json") if p.is_file() else None
        if clean_fmt == "bible":
            p = resolve_contained_path(work_dir, "story_bible.json")
            return (p, f"{valid}_story_bible.json") if p.is_file() else None
        if clean_fmt == "html":
            for name in (f"{valid}.html", "translated.html", "reader.html"):
                p = resolve_contained_path(work_dir, name)
                if p.is_file():
                    return p, f"{valid}.html"
            return None
        if clean_fmt == "bilingual_html":
            for name in (f"{valid}_bilingual.html", "bilingual.html"):
                p = resolve_contained_path(work_dir, name)
                if p.is_file():
                    return p, f"{valid}_bilingual.html"
            return None
        if clean_fmt == "bilingual_md":
            for name in (f"{valid}_bilingual.md", "bilingual.md"):
                p = resolve_contained_path(work_dir, name)
                if p.is_file():
                    return p, f"{valid}_bilingual.md"
            return None
        if clean_fmt == "m4b":
            lib_m4b = resolve_contained_path(self.library_dir, f"{valid}.m4b")
            if lib_m4b.is_file():
                return lib_m4b, f"{valid}.m4b"
            work_m4b = resolve_contained_path(work_dir, f"{valid}.m4b")
            return (work_m4b, f"{valid}.m4b") if work_m4b.is_file() else None
        if clean_fmt == "mp3_zip":
            p = resolve_contained_path(work_dir, f"{valid}_mp3.zip")
            return (p, f"{valid}_mp3.zip") if p.is_file() else None
        raise ValueError(f"Unsupported download format: {fmt!r}")

    def get_book_log(self, slug: str, *, lines: int = 200) -> dict[str, Any]:
        """Return the tail of `work/<slug>/factory.log` safely."""
        valid = validate_slug(slug)
        work_dir = self.work_book_dir(valid)
        log_path = resolve_contained_path(work_dir, "factory.log")
        limit = max(1, min(5000, int(lines)))

        if not log_path.is_file():
            return {
                "slug": valid,
                "exists": False,
                "total_lines": 0,
                "lines": [],
                "text": "",
            }

        all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = all_lines[-limit:]
        return {
            "slug": valid,
            "exists": True,
            "total_lines": len(all_lines),
            "lines": tail,
            "text": "\n".join(tail),
        }

    def _calques_path_for_lang(self, lang: str = "zh") -> Path:
        clean = str(lang or "zh").strip().lower()
        if clean in ("auto", "cn", "zh-cn", "zh-tw"):
            clean = "zh"
        elif clean == "jp":
            clean = "ja"
        elif clean == "kr":
            clean = "ko"
        fname = CALQUES_FILES.get(clean)
        if not fname:
            raise ValueError(f"Unsupported calques language: {lang!r}. Expected zh, ja, or ko.")
        return resolve_contained_path(self.root_dir, fname)

    def get_calques(self, lang: str = "zh") -> dict[str, Any]:
        """Load language-specific calques (`calques.json`, `calques_ja.json`, `calques_ko.json`)."""
        target_path = self._calques_path_for_lang(lang)
        clean_lang = next((k for k, v in CALQUES_FILES.items() if v == target_path.name), "zh")
        with self._lock:
            if not target_path.is_file():
                return {"lang": clean_lang, "calques": {}, "count": 0}
            raw = json.loads(target_path.read_text(encoding="utf-8"))
            mapping: dict[str, str] = {}
            if isinstance(raw, dict):
                for k, v in raw.items():
                    term = str(k).strip()
                    guide = str(v).strip()
                    if term and guide:
                        mapping[term] = guide
            elif isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict):
                        term = str(item.get("zh") or item.get("term") or "").strip()
                        guide = str(item.get("guidance") or item.get("en") or "").strip()
                        if term and guide:
                            mapping[term] = guide
            return {"lang": clean_lang, "calques": mapping, "count": len(mapping)}

    def save_calques(self, payload: Any, lang: str = "zh") -> dict[str, Any]:
        """Validate and persist language-specific calques atomically with a `.bak` backup."""
        target_path = self._calques_path_for_lang(lang)
        clean_lang = next((k for k, v in CALQUES_FILES.items() if v == target_path.name), "zh")
        raw_map = payload.get("calques") if isinstance(payload, dict) and "calques" in payload else payload
        cleaned: dict[str, str] = {}

        if isinstance(raw_map, dict):
            for k, v in raw_map.items():
                term = str(k).strip()
                guide = str(v).strip()
                if not term or not guide:
                    raise ValueError("Calque entries require non-empty source term and guidance.")
                cleaned[term] = guide
        elif isinstance(raw_map, list):
            for item in raw_map:
                if not isinstance(item, dict):
                    raise ValueError("Calque list items must be objects.")
                term = str(item.get("zh") or item.get("term") or "").strip()
                guide = str(item.get("guidance") or item.get("en") or "").strip()
                if not term or not guide:
                    raise ValueError("Calque entries require non-empty source term and guidance.")
                cleaned[term] = guide
        else:
            raise ValueError("Calques payload must be a JSON object mapping source term -> guidance.")

        with self._lock:
            atomic_write_json(target_path, cleaned, backup=True)
        return {"lang": clean_lang, "calques": cleaned, "count": len(cleaned)}

    def _read_env_map(self) -> dict[str, str]:
        """Read vault secrets + `.env` values merged with `os.environ` without leaking plaintext."""
        vault_vals = secret_store.load_secrets(self.root_dir, auto_migrate=True)
        file_vals: dict[str, str] = {}
        if self.env_path.is_file():
            for k, v in dotenv_values(self.env_path).items():
                if k and v is not None:
                    file_vals[k] = str(v)

        merged: dict[str, str] = {}
        for key in (*PROVIDER_ENV_KEYS.values(), *EXTRA_ENV_KEYS):
            val = vault_vals.get(key)
            if val is None or not str(val).strip():
                val = file_vals.get(key)
            if val is None or not str(val).strip():
                val = os.environ.get(key, "")
            merged[key] = str(val or "").strip()
        return merged

    def get_provider_settings(self) -> dict[str, Any]:
        """Return masked provider credentials, defaults, and studio budget settings."""
        llm_mod = self._import_src_module("llm_client")
        env_map = self._read_env_map()
        studio = self._load_studio_settings()

        providers_info: dict[str, dict[str, Any]] = {}
        for provider in VALID_PROVIDERS:
            env_key = PROVIDER_ENV_KEYS[provider]
            raw_val = env_map.get(env_key, "")
            info: dict[str, Any] = {
                "env_var": env_key,
                "configured": bool(raw_val) if provider != "local" else True,
                "has_key": bool(raw_val),
                "masked_key": mask_secret(raw_val),
                "default_model": llm_mod.DEFAULT_MODELS.get(provider, ""),
            }
            if provider == "local":
                info["base_url"] = env_map.get("LOCAL_BASE_URL") or llm_mod.DEFAULT_BASE_URLS.get("local", "")
            elif provider == "deepseek":
                info["base_url"] = env_map.get("DEEPSEEK_BASE_URL") or llm_mod.DEFAULT_BASE_URLS.get("deepseek", "")
            elif provider == "openrouter":
                info["base_url"] = env_map.get("OPENROUTER_BASE_URL") or llm_mod.DEFAULT_BASE_URLS.get("openrouter", "")
            providers_info[provider] = info

        openai_key = env_map.get("OPENAI_API_KEY", "")
        providers_info["openai"] = {
            "env_var": "OPENAI_API_KEY",
            "configured": bool(openai_key),
            "has_key": bool(openai_key),
            "masked_key": mask_secret(openai_key),
            "default_model": "gpt-4o-mini-tts",
            "role": "tts",
        }

        return {
            "providers": providers_info,
            "budget_cap_usd": studio["budget_cap_usd"],
            "default_provider": studio["default_provider"],
            "default_service_tier": studio["default_service_tier"],
            "lookahead_pct": studio["lookahead_pct"],
            "secret_storage": {
                "backend": secret_store.get_backend_name(),
                "encrypted": secret_store.is_encrypted_backend(),
            },
        }

    def delete_provider_key(self, provider: str) -> dict[str, Any]:
        """Remove a provider's stored API key from the encrypted vault and environment."""
        clean = str(provider or "").strip().lower()
        if clean not in ALL_API_KEY_ENV_MAP:
            raise ValueError(f"Unknown provider: {provider!r}")
        env_key = ALL_API_KEY_ENV_MAP[clean]
        with self._lock:
            secret_store.delete_secret(self.root_dir, env_key)
            os.environ.pop(env_key, None)
        return self.get_provider_settings()

    def update_provider_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Update encrypted API secrets, `.env` non-secret keys, and `work/_studio_settings.json`."""
        if not isinstance(payload, dict):
            raise ValueError("Settings payload must be a JSON object.")

        with self._lock:
            current_env = self._read_env_map()
            updates: dict[str, str] = {}
            cleared_keys: set[str] = set()

            def _consider(env_key: str, raw_val: Any) -> None:
                if raw_val is None:
                    return
                val = str(raw_val).strip()
                if not val:
                    return
                if env_key.endswith("_API_KEY") and _looks_like_masked_secret(
                    val, current_env.get(env_key)
                ):
                    return
                if env_key.endswith("_BASE_URL"):
                    from .security import validate_outbound_base_url

                    val = validate_outbound_base_url(
                        val, allow_private=(env_key == "LOCAL_BASE_URL")
                    )
                updates[env_key] = val

            providers_block = payload.get("providers")
            if isinstance(providers_block, dict):
                for provider, env_key in ALL_API_KEY_ENV_MAP.items():
                    pdata = providers_block.get(provider)
                    if isinstance(pdata, dict):
                        if pdata.get("clear") is True:
                            cleared_keys.add(env_key)
                        else:
                            _consider(env_key, pdata.get("api_key"))
                        if provider == "local" and "base_url" in pdata:
                            _consider("LOCAL_BASE_URL", pdata.get("base_url"))
                        if provider == "deepseek" and "base_url" in pdata:
                            _consider("DEEPSEEK_BASE_URL", pdata.get("base_url"))
                        if provider == "openrouter" and "base_url" in pdata:
                            _consider("OPENROUTER_BASE_URL", pdata.get("base_url"))
                    elif isinstance(pdata, str):
                        _consider(env_key, pdata)

            raw_clear_keys = payload.get("clear_keys")
            if isinstance(raw_clear_keys, list):
                for item in raw_clear_keys:
                    k_name = str(item or "").strip()
                    if k_name in secret_store.API_SECRET_KEYS:
                        cleared_keys.add(k_name)

            keys_block = payload.get("keys")
            if isinstance(keys_block, dict):
                for env_key in (*ALL_API_KEY_ENV_MAP.values(), *EXTRA_ENV_KEYS):
                    if env_key in keys_block:
                        _consider(env_key, keys_block[env_key])

            for env_key in (*ALL_API_KEY_ENV_MAP.values(), *EXTRA_ENV_KEYS):
                if env_key in payload:
                    _consider(env_key, payload[env_key])

            secret_key_set = set(secret_store.API_SECRET_KEYS)
            secret_updates: dict[str, str | None] = {
                k: v for k, v in updates.items() if k in secret_key_set
            }
            env_updates = {k: v for k, v in updates.items() if k not in secret_key_set}

            for cleared in cleared_keys:
                secret_updates[cleared] = None
                os.environ.pop(cleared, None)

            if secret_updates:
                secret_store.set_secrets(self.root_dir, secret_updates)
                for k, v in secret_updates.items():
                    if v:
                        os.environ[k] = v

            if env_updates:
                self._update_env_file_preserving_comments(env_updates)
                for k, v in env_updates.items():
                    os.environ[k] = v

            studio = self._load_studio_settings()
            studio_changed = False
            if "budget_cap_usd" in payload and payload["budget_cap_usd"] is not None:
                cap = float(payload["budget_cap_usd"])
                if cap < 0:
                    raise ValueError("budget_cap_usd must be >= 0.")
                studio["budget_cap_usd"] = cap
                studio_changed = True
            if "default_provider" in payload and payload["default_provider"] is not None:
                prov = str(payload["default_provider"]).strip()
                if prov not in VALID_PROVIDERS:
                    raise ValueError(f"Invalid default_provider: {prov!r}")
                studio["default_provider"] = prov
                studio_changed = True
            if "default_service_tier" in payload and payload["default_service_tier"] is not None:
                tier = str(payload["default_service_tier"]).strip()
                if tier not in VALID_SERVICE_TIERS:
                    raise ValueError(f"Invalid default_service_tier: {tier!r}")
                studio["default_service_tier"] = tier
                studio_changed = True
            if "lookahead_pct" in payload and payload["lookahead_pct"] is not None:
                pct = float(payload["lookahead_pct"])
                if not (MIN_LOOKAHEAD_PCT <= pct <= MAX_LOOKAHEAD_PCT):
                    raise ValueError(
                        f"lookahead_pct must be between {MIN_LOOKAHEAD_PCT:g} and {MAX_LOOKAHEAD_PCT:g}."
                    )
                studio["lookahead_pct"] = pct
                studio_changed = True

            if studio_changed or not self.studio_settings_path.is_file():
                atomic_write_json(self.studio_settings_path, studio, backup=False)

        return self.get_provider_settings()

    def _update_env_file_preserving_comments(self, updates: dict[str, str]) -> None:
        """Update specific keys in `.env` while keeping comments, blank lines, and other vars."""
        existing_lines: list[str] = []
        if self.env_path.is_file():
            existing_lines = self.env_path.read_text(encoding="utf-8").splitlines()

        remaining = dict(updates)
        new_lines: list[str] = []
        for line in existing_lines:
            match = ENV_LINE_RE.match(line)
            if match:
                key = match.group(1)
                if key in remaining:
                    prefix = "export " if line.lstrip().startswith("export ") else ""
                    new_lines.append(f"{prefix}{key}={_format_env_value(remaining.pop(key))}")
                    continue
            new_lines.append(line)

        for key, val in remaining.items():
            new_lines.append(f"{key}={_format_env_value(val)}")

        content = "\n".join(new_lines).rstrip("\n") + "\n"
        atomic_write_text(self.env_path, content, backup=False)
