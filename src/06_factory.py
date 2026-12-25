"""Hands-free, resumable multi-novel orchestrator for LoreLock's Sonnet-Anchored Hybrid pipeline."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import inspect
import json
import os
import re
import shutil
import statistics
import subprocess
import sys

_ORIG_SUBPROCESS_RUN = subprocess.run
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))
import app_paths
import lang_profiles
import llm_client

PASS1_WORKER_MODEL = "claude-haiku-5-5"
PASS1_ANCHOR_MODEL = "claude-sonnet-5-5"
PASS1_ANCHOR_BATCH_SIZE = 50
PASS1_BATCH_SIZE = 25
PASS2_MODEL = "claude-haiku-5-5"
PASS2_BATCH_CHUNK_SIZE = 2000
DEFAULT_BUDGET_CAP_USD = 95.0

RECAP_COVERAGE_MIN_PCT = 95.0
WATCH_POLL_INTERVAL_SECONDS = 30.0
WATCH_MIN_FILE_AGE_SECONDS = 2.0

TEMP_SUFFIXES = (".part", ".tmp", ".crdownload", ".partial", ".download")

PASS1_ROLE_TOKENS_RE = re.compile(
    r"Tokens\s+\[(?P<role>[^:\]]+):\s*(?P<model>[^\]]+)\]:\s*"
    r"input=(?P<in>\d+),\s*output=(?P<out>\d+),\s*thought=(?P<thought>\d+)"
)
PASS1_TOTAL_TOKENS_RE = re.compile(
    r"^Tokens:\s*input=(?P<in>\d+),\s*output=(?P<out>\d+),\s*thought=(?P<thought>\d+)",
    re.MULTILINE,
)
PASS1_EST_COST_RE = re.compile(
    r"Estimated cost:\s*\$(?P<cost>\d+(?:\.\d+)?)\s*USD"
    r"(?:\s*\(provider=(?P<provider>[a-zA-Z0-9_-]+)"
    r"(?:,\s*service_tier=(?P<tier>[a-zA-Z0-9_-]+))?\))?"
)

PASS2_QA_RE = re.compile(
    r"QA results:\s*passed_first_try=(?P<passed>\d+),\s*"
    r"auto_healed=(?P<healed>\d+),\s*flagged=(?P<flagged>\d+)"
)
PASS2_TOKENS_RE = re.compile(
    r"Tokens:\s*input=(?P<in>\d+),\s*output=(?P<out>\d+),\s*thought=(?P<thought>\d+)"
    r"(?:,\s*cached_input=(?P<cached>\d+))?"
    r"(?:,\s*cache_write_input=(?P<cache_write>\d+))?"
)
PASS2_COST_RE = re.compile(
    r"Estimated cost:\s*\$(?P<cost>\d+(?:\.\d+)?)\s*USD"
)
PASS2_RUN_COST_RE = re.compile(
    r"This run cost:\s*\$(?P<cost>[0-9]+(?:\.[0-9]+)?)\s*USD"
)

AUDIT_RATIO_RE = re.compile(
    r"Completeness ratio:\s*median=(?P<median>[\d.]+),\s*min=(?P<min>[\d.]+),\s*"
    r"max=(?P<max>[\d.]+)\s*\(low\s*<\s*[\d.]+:\s*(?P<low>\d+)\)"
    r"(?:\s*\|\s*severe\s*<\s*[\d.]+:\s*(?P<severe>\d+))?"
)
AUDIT_HANZI_RE = re.compile(
    r"Leftover Hanzi:\s*(?P<chapters>\d+)\s*chapter\(s\),\s*(?P<chars>\d+)\s*char\(s\)"
)
AUDIT_HEADERS_RE = re.compile(
    r"Missing\s+'## Chapter N:'\s*headers:\s*(?P<count>\d+)"
)
AUDIT_REFUSAL_RE = re.compile(
    r"Refusal/summary hits:\s*(?P<refusals>\d+)\s*\|\s*AI-chatter hits:\s*(?P<chatter>\d+)"
)
AUDIT_PARA_DEFICIT_RE = re.compile(
    r"Paragraph deficits[^:]*:\s*(?P<count>\d+)"
)
AUDIT_TRUNCATED_RE = re.compile(
    r"Truncated endings:\s*(?P<count>\d+)"
)
AUDIT_GLITCHES_RE = re.compile(
    r"Formatting glitches:\s*mid-body headers=(?P<mid>\d+),\s*doubled titles=(?P<doubled>\d+),\s*"
    r"untitled=(?P<untitled>\d+),\s*full-width brackets=(?P<brackets>\d+),\s*duplicate paragraphs=(?P<dup>\d+)"
)
AUDIT_PROMO_RE = re.compile(
    r"Trailing promo/author-note hits:\s*(?P<count>\d+)"
)
AUDIT_SEAM_RE = re.compile(
    r"Healed paragraph-seam outliers:\s*(?P<count>\d+)"
)
AUDIT_IDIOM_RE = re.compile(
    r"Literal idiom calques:\s*(?P<count>\d+)"
)


def build_parser() -> argparse.ArgumentParser:
    """Create and configure the CLI argument parser for the LoreLock factory."""
    parser = argparse.ArgumentParser(
        description="Hands-free, resumable multi-novel orchestrator for LoreLock."
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=Path("catalog.json"),
        help='Path to catalog JSON file (default: "catalog.json").',
    )
    parser.add_argument(
        "--inbox",
        type=Path,
        default=Path("raw/_inbox"),
        help='Drop folder scanned for incoming .txt novels (default: "raw/_inbox").',
    )
    parser.add_argument(
        "--library-dir",
        type=Path,
        default=Path("library"),
        help='Destination folder for finished EPUB files (default: "library").',
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=Path("work/factory_state.json"),
        help='Persistent factory state JSON path (default: "work/factory_state.json").',
    )
    parser.add_argument(
        "--budget-cap",
        type=float,
        default=DEFAULT_BUDGET_CAP_USD,
        help=f"Cumulative USD budget cap across books (default: {DEFAULT_BUDGET_CAP_USD:.1f}).",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        default=False,
        help="Poll --inbox every 30s for new .txt files instead of exiting after one pass.",
    )
    parser.add_argument(
        "--slug",
        type=str,
        default=None,
        help="Optional book slug to process exclusively.",
    )
    parser.add_argument(
        "--max-pass2-workers",
        type=int,
        default=2,
        help="Max concurrent Pass 2 translation/audit/report workers (default: 2).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Validate inbox matching, folder creation plan, and resume state without calling any LLM.",
    )
    parser.add_argument(
        "--pass2-provider",
        type=str,
        choices=list(llm_client.PROVIDERS),
        default="anthropic",
        help='LLM provider for Pass 2 translation (default: "anthropic").',
    )
    parser.add_argument(
        "--pass2-model",
        type=str,
        default=None,
        help=f'Model name for Pass 2 translation (defaults by provider; e.g. "{PASS2_MODEL}" for anthropic).',
    )
    parser.add_argument(
        "--service-tier",
        type=str,
        choices=["standard", "flex"],
        default="standard",
        help='Service tier for Pass 2 synchronous translation/healing: "standard" (default) or "flex".',
    )
    parser.add_argument(
        "--subtext-scout",
        action="store_true",
        default=False,
        help="Enable pre-Pass-2 Subtext Scout scan for puns, memes, and cultural allusions.",
    )
    parser.add_argument(
        "--scout-provider",
        type=str,
        default="deepseek",
        help='Provider backend for --subtext-scout (default: "deepseek").',
    )
    parser.add_argument(
        "--literary-escalation",
        action="store_true",
        default=False,
        help="Enable surgical transcreation pass for couplets, verses, and scout-flagged puns.",
    )
    parser.add_argument(
        "--escalation-provider",
        type=str,
        default="anthropic",
        help='Provider backend for --literary-escalation (default: "anthropic").',
    )
    parser.add_argument(
        "--tl-notes",
        action="store_true",
        default=False,
        help="Enable structured pop-up translator's notes in translated.json / EPUB 3.",
    )
    parser.add_argument(
        "--auto-cover",
        action="store_true",
        default=False,
        help="Auto-generate work/<slug>/cover.png before EPUB export if no cover exists.",
    )
    parser.add_argument(
        "--source-lang",
        type=lang_profiles.normalize_source_lang,
        choices=["auto", *lang_profiles.SUPPORTED_SOURCE_LANGS],
        default="auto",
        help='Source novel language: "auto" (default) or any supported source code.',
    )
    parser.add_argument(
        "--target-lang",
        type=lang_profiles.normalize_target_lang,
        choices=list(lang_profiles.SUPPORTED_TARGET_LANGS),
        default="en",
        help='Target translation language (default: "en").',
    )
    parser.add_argument(
        "--style-guidance",
        type=str,
        default="",
        help="Optional custom prose style or tone instructions forwarded to 03_translate.py.",
    )
    parser.add_argument(
        "--lookahead-pct",
        type=float,
        default=10.0,
        help="Percentage of the next chapter to include as read-only Pass 2 lookahead (0-25, default: 10; 0 disables).",
    )
    parser.add_argument(
        "--max-cost",
        type=float,
        default=None,
        help="Optional per-run Pass 2 USD spend cap forwarded to 03_translate.py.",
    )
    return parser


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text atomically via a temporary file and retry-safe os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        app_paths.replace_file_with_retry(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _atomic_write_json(path: Path, data: Any) -> None:
    """Write UTF-8 JSON atomically via a temporary file and os.replace."""
    _atomic_write_text(
        path, json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    )


def _append_log(log_path: Path, text: str) -> None:
    """Append UTF-8 text safely to a per-book factory log."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def load_catalog(path: Path) -> list[dict[str, str]]:
    """Load the book catalog JSON; return an empty list if missing."""
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("books"), list):
        items = raw["books"]
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"Catalog JSON must be a list of book objects: {path}")

    catalog: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        entry = {
            "slug": str(item.get("slug", "")).strip(),
            "zh_title": str(item.get("zh_title", "")).strip(),
            "en_title": str(item.get("en_title", "")).strip(),
            "author": str(item.get("author", "")).strip(),
            "genre": str(item.get("genre", "")).strip(),
            "book_id": str(item.get("book_id", "")).strip(),
        }
        raw_lang = str(item.get("source_lang", "")).strip()
        if raw_lang:
            entry["source_lang"] = lang_profiles.normalize_source_lang(raw_lang)
        raw_tlang = str(item.get("target_lang", "")).strip()
        if raw_tlang:
            entry["target_lang"] = lang_profiles.normalize_target_lang(raw_tlang)
        catalog.append(entry)
    return catalog


def is_inbox_file_ready(path: Path, min_age_seconds: float = 0.0) -> bool:
    """Return True if path is a completed, unlocked, non-empty .txt file ready for ingestion."""
    if not path.is_file():
        return False

    name_lower = path.name.lower()
    if path.name.startswith(".") or path.name.startswith("~"):
        return False
    if path.suffix.lower() != ".txt":
        return False
    if any(marker in name_lower for marker in TEMP_SUFFIXES):
        return False

    try:
        stat = path.stat()
    except OSError:
        return False

    if stat.st_size <= 0:
        return False
    if min_age_seconds > 0 and (time.time() - stat.st_mtime) < min_age_seconds:
        return False

    try:
        with path.open("r+b"):
            pass
    except OSError:
        return False

    return True


def derive_safe_slug(raw_title: str) -> str:
    """Derive a safe lowercase ASCII directory/file slug from an arbitrary title."""
    ascii_slug = re.sub(r"[^a-z0-9]+", "_", raw_title.lower()).strip("_")
    if len(ascii_slug) >= 2:
        return ascii_slug[:48].rstrip("_")
    digest = hashlib.sha1(raw_title.encode("utf-8")).hexdigest()[:8]
    return f"novel_{digest}"


def _parse_title_author_stem(stem: str) -> tuple[str, str]:
    """Split 'Title - Author' filenames into (title, author) when present."""
    cleaned = stem.strip()
    if " - " in cleaned:
        title_part, author_part = cleaned.rsplit(" - ", 1)
        if title_part.strip() and author_part.strip():
            return title_part.strip(), author_part.strip()
    return cleaned, ""


def match_filename_to_catalog(
    filename: str, catalog: list[dict[str, str]]
) -> dict[str, str]:
    """Match an inbox .txt filename to catalog metadata or build an unlisted fallback."""
    stem = Path(filename).stem.strip()
    raw_title, parsed_author = _parse_title_author_stem(stem)
    stem_slug_norm = stem.lower().replace("-", "_")

    def _from_entry(entry: dict[str, str]) -> dict[str, str]:
        author = entry.get("author", "").strip() or parsed_author or "Unknown"
        zh_title = entry.get("zh_title", "").strip() or raw_title
        en_title = entry.get("en_title", "").strip() or zh_title
        out = {
            "slug": entry["slug"],
            "zh_title": zh_title,
            "en_title": en_title,
            "author": author,
            "genre": entry.get("genre", "").strip() or "Unknown",
            "book_id": entry.get("book_id", "").strip(),
        }
        if entry.get("source_lang"):
            out["source_lang"] = entry["source_lang"]
        return out

    by_title_len = sorted(
        catalog, key=lambda item: len(item.get("zh_title", "")), reverse=True
    )

    # 1. Exact/substring full Chinese title match (longest title first prevents prefix shadowing).
    for entry in by_title_len:
        zh = entry.get("zh_title", "").strip()
        if zh and zh in stem:
            return _from_entry(entry)

    # 2. Prefix before full-width/ASCII colon (e.g., 游戏入侵, 高武, 冰河末日).
    prefix_candidates: list[tuple[int, dict[str, str]]] = []
    for entry in catalog:
        zh = entry.get("zh_title", "").strip()
        if "：" in zh or ":" in zh:
            prefix = re.split(r"[：:]", zh, maxsplit=1)[0].strip()
            if len(prefix) >= 2:
                prefix_candidates.append((len(prefix), entry))
    for _, entry in sorted(prefix_candidates, key=lambda pair: pair[0], reverse=True):
        prefix = re.split(r"[：:]", entry["zh_title"].strip(), maxsplit=1)[0].strip()
        if prefix in stem:
            return _from_entry(entry)

    # 3. Slug match (e.g., ten_days_ultimatum.txt or ten-days-ultimatum.txt).
    for entry in sorted(catalog, key=lambda item: len(item.get("slug", "")), reverse=True):
        slug = entry.get("slug", "").strip().lower()
        if slug and slug in stem_slug_norm:
            return _from_entry(entry)

    # 4. Unlisted fallback.
    fallback_title = raw_title or stem or "untitled_novel"
    return {
        "slug": derive_safe_slug(fallback_title),
        "zh_title": fallback_title,
        "en_title": fallback_title,
        "author": parsed_author or "Unknown",
        "genre": "Unknown",
        "book_id": "",
    }


def stage_inbox_files(
    inbox_dir: Path,
    raw_dir: Path,
    work_dir: Path,
    catalog: list[dict[str, str]],
    *,
    target_slug: str | None = None,
    dry_run: bool = False,
    min_age_seconds: float = 0.0,
) -> list[dict[str, Any]]:
    """Scan inbox for ready .txt files, match against catalog, and stage to raw/<slug>/."""
    if not inbox_dir.is_dir():
        return []

    actions: list[dict[str, Any]] = []
    for candidate in sorted(inbox_dir.iterdir(), key=lambda p: p.name.lower()):
        if not is_inbox_file_ready(candidate, min_age_seconds=min_age_seconds):
            continue

        meta = match_filename_to_catalog(candidate.name, catalog)
        slug = meta["slug"]
        if target_slug and slug != target_slug:
            continue

        dest_raw_dir = raw_dir / slug
        dest_work_dir = work_dir / slug
        dest_txt = dest_raw_dir / f"{slug}.txt"

        if dest_txt.exists():
            actions.append(
                {
                    "status": "skipped_exists",
                    "source": str(candidate),
                    "dest": str(dest_txt),
                    "meta": meta,
                }
            )
            continue

        if not dry_run:
            dest_raw_dir.mkdir(parents=True, exist_ok=True)
            dest_work_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(candidate), str(dest_txt))

        actions.append(
            {
                "status": "planned" if dry_run else "moved",
                "source": str(candidate),
                "dest": str(dest_txt),
                "meta": meta,
            }
        )
    return actions


def _find_book_raw_txt(book_raw_dir: Path, slug: str) -> Path | None:
    """Locate the primary .txt file inside raw/<slug>/."""
    preferred = book_raw_dir / f"{slug}.txt"
    if preferred.is_file():
        return preferred
    txt_files = sorted(
        (p for p in book_raw_dir.iterdir() if p.is_file() and p.suffix.lower() == ".txt"),
        key=lambda p: p.name.lower(),
    )
    return txt_files[0] if txt_files else None


def discover_ready_books(
    raw_dir: Path,
    catalog: list[dict[str, str]],
    state: dict[str, Any],
    *,
    target_slug: str | None = None,
) -> list[dict[str, Any]]:
    """Discover all staged books under raw/<slug>/ and merge catalog/state metadata."""
    if not raw_dir.is_dir():
        return []

    catalog_by_slug = {
        entry["slug"]: entry for entry in catalog if entry.get("slug")
    }
    books_state = state.get("books", {})
    discovered: list[dict[str, Any]] = []

    for subdir in sorted(raw_dir.iterdir(), key=lambda p: p.name.lower()):
        if not subdir.is_dir():
            continue
        slug = subdir.name
        if slug == "_inbox" or slug.startswith(".") or slug.startswith("_"):
            continue
        if target_slug and slug != target_slug:
            continue

        raw_txt = _find_book_raw_txt(subdir, slug)
        if raw_txt is None:
            continue

        cat_entry = catalog_by_slug.get(slug, {})
        prev_book = books_state.get(slug, {})
        prev_meta = prev_book.get("meta", {}) if isinstance(prev_book, dict) else {}

        zh_title = (
            cat_entry.get("zh_title")
            or prev_meta.get("zh_title")
            or raw_txt.stem
        )
        en_title = (
            cat_entry.get("en_title")
            or prev_meta.get("en_title")
            or zh_title
        )
        author = (
            cat_entry.get("author")
            or prev_meta.get("author")
            or "Unknown"
        )
        genre = cat_entry.get("genre") or prev_meta.get("genre") or "Unknown"
        book_id = cat_entry.get("book_id") or prev_meta.get("book_id") or ""
        source_lang = (
            cat_entry.get("source_lang") or prev_meta.get("source_lang") or ""
        )
        target_lang = (
            cat_entry.get("target_lang") or prev_meta.get("target_lang") or ""
        )

        book_meta: dict[str, str] = {
            "slug": slug,
            "zh_title": zh_title,
            "en_title": en_title,
            "author": author,
            "genre": genre,
            "book_id": book_id,
        }
        if source_lang:
            book_meta["source_lang"] = source_lang
        if target_lang:
            book_meta["target_lang"] = target_lang

        discovered.append(
            {
                "slug": slug,
                "raw_txt": raw_txt,
                "meta": book_meta,
            }
        )
    return discovered


def load_factory_state(state_file: Path, budget_cap: float) -> dict[str, Any]:
    """Load persisted factory state JSON or initialize a fresh state dict."""
    if state_file.is_file():
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("books", {})
                data["budget_cap_usd"] = float(budget_cap)
                return data
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "version": 1,
        "updated_at": _utc_now_iso(),
        "budget_cap_usd": float(budget_cap),
        "cumulative_spend_usd": 0.0,
        "books": {},
    }


def _recompute_cumulative_spend(state: dict[str, Any]) -> float:
    """Sum total USD spend across all books stored in factory state."""
    total = 0.0
    for book_rec in state.get("books", {}).values():
        if not isinstance(book_rec, dict):
            continue
        costs = book_rec.get("costs", {})
        if isinstance(costs, dict):
            total += float(costs.get("total_usd", 0.0) or 0.0)
    total = round(total, 6)
    state["cumulative_spend_usd"] = total
    return total


def _default_book_record(meta: dict[str, str]) -> dict[str, Any]:
    """Build an initial per-book state dictionary."""
    return {
        "meta": dict(meta),
        "status": "QUEUED",
        "stages_completed": [],
        "chapters_count": 0,
        "english_words": 0,
        "pass1_qa": {},
        "pass2_qa": {},
        "audit": {},
        "costs": {
            "pass1_anchor_usd": 0.0,
            "pass1_worker_usd": 0.0,
            "pass1_usd": 0.0,
            "pass2_usd": 0.0,
            "total_usd": 0.0,
            "pass1_tokens": {},
            "pass2_tokens": {},
        },
        "error": "",
        "updated_at": _utc_now_iso(),
    }


def _compute_anthropic_sync_usd(
    model: str, in_tok: int, out_tok: int, thought_tok: int
) -> float:
    """Compute synchronous USD cost for a Claude 5.5 model from token counts."""
    rates = llm_client.get_anthropic_pricing(model)
    return round(
        (in_tok / 1_000_000.0) * rates["input"]
        + ((out_tok + thought_tok) / 1_000_000.0) * rates["output"],
        6,
    )


def _infer_pass1_provider(model: str, explicit_provider: str | None = None) -> str:
    """Infer Pass 1 provider from explicit metadata or model identifier."""
    if explicit_provider:
        return explicit_provider.strip().lower()
    lower = (model or "").strip().lower()
    if any(tok in lower for tok in ("claude", "haiku", "sonnet", "opus")):
        return "anthropic"
    if "/" in lower:
        return "openrouter"
    if "deepseek" in lower:
        return "deepseek"
    if "gemini" in lower:
        return "gemini"
    if lower.startswith(("gpt-", "gpt5", "gpt4", "o1", "o3", "o4")) or "openai" in lower:
        return "openai"
    return "anthropic"


def _compute_pass1_role_usd(
    model: str,
    in_tok: int,
    out_tok: int,
    thought_tok: int,
    *,
    provider: str | None = None,
    service_tier: str = "standard",
) -> float:
    """Compute Pass 1 USD cost using provider-aware pricing (0.0 for local)."""
    resolved_provider = _infer_pass1_provider(model, provider)
    if resolved_provider == "local":
        return 0.0
    if resolved_provider == "deepseek":
        # DeepSeek completion_tokens (output) already includes reasoning_tokens (thought).
        return round(
            (in_tok / 1_000_000.0) * llm_client.DEEPSEEK_INPUT_COST_PER_M
            + (out_tok / 1_000_000.0) * llm_client.DEEPSEEK_OUTPUT_COST_PER_M,
            6,
        )
    if resolved_provider == "openai":
        return round(
            llm_client.estimate_openai_cost(
                model,
                {"input": in_tok, "output": out_tok, "thought": thought_tok},
            ),
            6,
        )
    if resolved_provider == "openrouter":
        return round(
            llm_client.estimate_openrouter_cost(
                model,
                {"input": in_tok, "output": out_tok, "thought": thought_tok},
            ),
            6,
        )
    if resolved_provider == "gemini":
        in_rate, out_rate = llm_client.get_gemini_pricing(model)
        mult = 0.5 if service_tier == "flex" else 1.0
        return round(
            mult
            * (
                (in_tok / 1_000_000.0) * in_rate
                + ((out_tok + thought_tok) / 1_000_000.0) * out_rate
            ),
            6,
        )
    return _compute_anthropic_sync_usd(model, in_tok, out_tok, thought_tok)


def parse_pass1_usage_and_cost(
    output: str,
    *,
    provider: str | None = None,
) -> dict[str, Any]:
    """Parse Pass 1 token and estimated-cost lines with provider-aware USD calculation."""
    anchor_tokens = {"input": 0, "output": 0, "thought": 0}
    worker_tokens = {"input": 0, "output": 0, "thought": 0}
    anchor_usd = 0.0
    worker_usd = 0.0
    anchor_model = ""
    worker_model = ""
    matched_role_line = False

    est_match = PASS1_EST_COST_RE.search(output)
    reported_cost: float | None = float(est_match.group("cost")) if est_match else None
    detected_provider = (
        (est_match.group("provider") if est_match else None) or provider or ""
    ).strip().lower() or None
    detected_tier = (
        (est_match.group("tier") if est_match else None) or "standard"
    ).strip().lower()

    for match in PASS1_ROLE_TOKENS_RE.finditer(output):
        matched_role_line = True
        role = match.group("role").strip().lower()
        model = match.group("model").strip()
        u_in = int(match.group("in"))
        u_out = int(match.group("out"))
        u_thought = int(match.group("thought"))
        cost = _compute_pass1_role_usd(
            model,
            u_in,
            u_out,
            u_thought,
            provider=detected_provider,
            service_tier=detected_tier,
        )

        if "anchor" in role:
            anchor_model = model
            anchor_tokens["input"] += u_in
            anchor_tokens["output"] += u_out
            anchor_tokens["thought"] += u_thought
            anchor_usd += cost
        else:
            worker_model = model
            worker_tokens["input"] += u_in
            worker_tokens["output"] += u_out
            worker_tokens["thought"] += u_thought
            worker_usd += cost

    if not matched_role_line:
        total_match = PASS1_TOTAL_TOKENS_RE.search(output)
        if total_match:
            u_in = int(total_match.group("in"))
            u_out = int(total_match.group("out"))
            u_thought = int(total_match.group("thought"))
            worker_tokens = {"input": u_in, "output": u_out, "thought": u_thought}
            if reported_cost is not None:
                worker_usd = 0.0 if detected_provider == "local" else reported_cost
            else:
                eff_provider = detected_provider or "anthropic"
                fallback_model = (
                    PASS1_WORKER_MODEL
                    if eff_provider == "anthropic"
                    else llm_client.resolve_model(eff_provider, None)
                )
                worker_model = worker_model or fallback_model
                worker_usd = _compute_pass1_role_usd(
                    fallback_model,
                    u_in,
                    u_out,
                    u_thought,
                    provider=eff_provider,
                    service_tier=detected_tier,
                )
        elif reported_cost is not None:
            worker_usd = 0.0 if detected_provider == "local" else reported_cost
    elif reported_cost is not None:
        if detected_provider == "local":
            anchor_usd = 0.0
            worker_usd = 0.0
        elif anchor_usd > 0.0 and worker_usd == 0.0:
            anchor_usd = reported_cost
        elif worker_usd > 0.0 and anchor_usd == 0.0:
            worker_usd = reported_cost
        elif (anchor_usd + worker_usd) > 0.0:
            est_sum = anchor_usd + worker_usd
            anchor_usd = round(reported_cost * (anchor_usd / est_sum), 6)
            worker_usd = round(max(0.0, reported_cost - anchor_usd), 6)
        else:
            worker_usd = reported_cost

    anchor_usd = round(anchor_usd, 6)
    worker_usd = round(worker_usd, 6)
    return {
        "pass1_anchor_usd": anchor_usd,
        "pass1_worker_usd": worker_usd,
        "pass1_usd": round(anchor_usd + worker_usd, 6),
        "provider": detected_provider or "",
        "models": {
            "anchor": anchor_model,
            "worker": worker_model,
        },
        "tokens": {
            "anchor": anchor_tokens,
            "worker": worker_tokens,
        },
    }


def parse_pass2_output_and_json(
    output: str, translated_json_path: Path
) -> dict[str, Any]:
    """Extract Pass 2 QA scorecard, token breakdown, word count, and USD cost."""
    qa_summary = {"passed_first_try": 0, "auto_healed": 0, "flagged": 0}
    tokens: dict[str, int] = {"input": 0, "output": 0, "thought": 0}
    pass2_usd = 0.0
    run_cost_usd: float | None = None
    english_words = 0
    ratio_median = 0.0
    ratio_min = 0.0
    total_chapters = 0
    pass2_provider = ""
    pass2_model = ""
    pass2_batch_mode: bool | None = None

    qa_match = PASS2_QA_RE.search(output)
    if qa_match:
        qa_summary = {
            "passed_first_try": int(qa_match.group("passed")),
            "auto_healed": int(qa_match.group("healed")),
            "flagged": int(qa_match.group("flagged")),
        }

    tok_match = PASS2_TOKENS_RE.search(output)
    if tok_match:
        tokens = {
            "input": int(tok_match.group("in")),
            "output": int(tok_match.group("out")),
            "thought": int(tok_match.group("thought")),
        }
        if tok_match.group("cached") is not None:
            tokens["cached_input"] = int(tok_match.group("cached"))
        if tok_match.group("cache_write") is not None:
            tokens["cache_write_input"] = int(tok_match.group("cache_write"))

    cost_match = PASS2_COST_RE.search(output)
    if cost_match:
        pass2_usd = float(cost_match.group("cost"))
    run_cost_match = PASS2_RUN_COST_RE.search(output)
    if run_cost_match:
        run_cost_usd = round(float(run_cost_match.group("cost")), 6)

    if translated_json_path.is_file():
        payload = json.loads(translated_json_path.read_text(encoding="utf-8"))
        meta = payload.get("metadata", {})
        chapters = payload.get("chapters", [])
        total_chapters = len(chapters)

        if isinstance(meta.get("qa_summary"), dict) and not qa_match:
            qa_summary = {
                "passed_first_try": int(meta["qa_summary"].get("passed_first_try", 0)),
                "auto_healed": int(meta["qa_summary"].get("auto_healed", 0)),
                "flagged": int(meta["qa_summary"].get("flagged", 0)),
            }
        if isinstance(meta.get("tokens"), dict) and not tok_match:
            tokens = {k: int(v) for k, v in meta["tokens"].items()}
        if "estimated_cost_usd" in meta and not cost_match:
            pass2_usd = float(meta.get("estimated_cost_usd", 0.0) or 0.0)
        if meta.get("provider"):
            pass2_provider = str(meta["provider"]).strip()
        if meta.get("model"):
            pass2_model = str(meta["model"]).strip()
        if "batch_mode" in meta:
            pass2_batch_mode = bool(meta["batch_mode"])

        meta_words = int(meta.get("english_words") or 0)
        summed_words = 0
        ratios: list[float] = []
        for ch in chapters:
            summed_words += int(
                ch.get("english_word_count") or ch.get("word_count") or 0
            )
            if ch.get("completeness_ratio") is not None:
                ratios.append(float(ch["completeness_ratio"]))
        english_words = meta_words if meta_words > 0 else summed_words
        if ratios:
            ratio_median = round(statistics.median(ratios), 4)
            ratio_min = round(min(ratios), 4)

    total_assessed = (
        qa_summary["passed_first_try"]
        + qa_summary["auto_healed"]
        + qa_summary["flagged"]
    )
    passed_clean = qa_summary["passed_first_try"] + qa_summary["auto_healed"]
    pass_rate_pct = (
        round((passed_clean / total_assessed) * 100.0, 2)
        if total_assessed > 0
        else 0.0
    )

    return {
        "total_chapters": total_chapters or total_assessed,
        "english_words": english_words,
        "qa_summary": qa_summary,
        "pass_rate_pct": pass_rate_pct,
        "ratio_median": ratio_median,
        "ratio_min": ratio_min,
        "tokens": tokens,
        "pass2_usd": round(pass2_usd, 6),
        "run_cost_usd": run_cost_usd,
        "provider": pass2_provider,
        "model": pass2_model,
        "batch_mode": pass2_batch_mode,
    }


def parse_audit_output(output: str, exit_code: int) -> dict[str, Any]:
    """Parse 05_audit.py stdout metrics and return structured audit status."""
    low_ratio_chapters = 0
    severe_low_ratio_chapters = 0
    ratio_median = 0.0
    ratio_min = 0.0
    hanzi_leak_chapters = 0
    hanzi_leaked_chars = 0
    missing_headers = 0
    refusal_hits = 0
    ai_chatter_hits = 0
    paragraph_deficits = 0
    truncated_endings = 0
    formatting_glitches_total = 0
    formatting_glitches: dict[str, int] = {
        "mid_body_headers": 0,
        "doubled_titles": 0,
        "untitled": 0,
        "fullwidth_brackets": 0,
        "duplicate_paragraphs": 0,
    }
    trailing_promo_hits = 0
    seam_outliers = 0
    literal_idiom_calques = 0

    if m := AUDIT_RATIO_RE.search(output):
        ratio_median = float(m.group("median"))
        ratio_min = float(m.group("min"))
        low_ratio_chapters = int(m.group("low"))
        if m.group("severe") is not None:
            severe_low_ratio_chapters = int(m.group("severe"))
    if m := AUDIT_HANZI_RE.search(output):
        hanzi_leak_chapters = int(m.group("chapters"))
        hanzi_leaked_chars = int(m.group("chars"))
    if m := AUDIT_HEADERS_RE.search(output):
        missing_headers = int(m.group("count"))
    if m := AUDIT_REFUSAL_RE.search(output):
        refusal_hits = int(m.group("refusals"))
        ai_chatter_hits = int(m.group("chatter"))
    if m := AUDIT_PARA_DEFICIT_RE.search(output):
        paragraph_deficits = int(m.group("count"))
    if m := AUDIT_TRUNCATED_RE.search(output):
        truncated_endings = int(m.group("count"))
    if m := AUDIT_GLITCHES_RE.search(output):
        formatting_glitches = {
            "mid_body_headers": int(m.group("mid")),
            "doubled_titles": int(m.group("doubled")),
            "untitled": int(m.group("untitled")),
            "fullwidth_brackets": int(m.group("brackets")),
            "duplicate_paragraphs": int(m.group("dup")),
        }
        formatting_glitches_total = sum(formatting_glitches.values())
    if m := AUDIT_PROMO_RE.search(output):
        trailing_promo_hits = int(m.group("count"))
    if m := AUDIT_SEAM_RE.search(output):
        seam_outliers = int(m.group("count"))
    if m := AUDIT_IDIOM_RE.search(output):
        literal_idiom_calques = int(m.group("count"))

    critical_issues = (
        low_ratio_chapters
        + hanzi_leak_chapters
        + missing_headers
        + refusal_hits
        + ai_chatter_hits
        + paragraph_deficits
        + truncated_endings
    )
    status = "PASS" if (exit_code == 0 and critical_issues == 0) else "FAIL"

    return {
        "status": status,
        "exit_code": int(exit_code),
        "critical_issues": critical_issues,
        "low_ratio_chapters": low_ratio_chapters,
        "severe_low_ratio_chapters": severe_low_ratio_chapters,
        "ratio_median": ratio_median,
        "ratio_min": ratio_min,
        "hanzi_leak_chapters": hanzi_leak_chapters,
        "hanzi_leaked_chars": hanzi_leaked_chars,
        "missing_headers": missing_headers,
        "refusal_hits": refusal_hits,
        "ai_chatter_hits": ai_chatter_hits,
        "paragraph_deficits": paragraph_deficits,
        "truncated_endings": truncated_endings,
        "formatting_glitches_total": formatting_glitches_total,
        "formatting_glitches": formatting_glitches,
        "trailing_promo_hits": trailing_promo_hits,
        "seam_outliers": seam_outliers,
        "literal_idiom_calques": literal_idiom_calques,
    }


def evaluate_pass1_qa(bible_path: Path, chapters_path: Path) -> dict[str, Any]:
    """Run the pure-Python Pass 1 Story Bible QA gate against extracted chapters."""
    chapters = json.loads(chapters_path.read_text(encoding="utf-8"))
    bible = json.loads(bible_path.read_text(encoding="utf-8"))

    chapter_indices = {int(ch["index"]) for ch in chapters if "index" in ch}
    chapters_total = len(chapter_indices)
    covered_indices = {
        int(recap["index"])
        for recap in bible.get("chapter_recaps", [])
        if "index" in recap
        and int(recap["index"]) in chapter_indices
        and str(recap.get("recap", "")).strip()
    }
    recap_coverage_pct = (
        round((len(covered_indices) / chapters_total) * 100.0, 2)
        if chapters_total > 0
        else 0.0
    )

    characters = bible.get("characters", [])
    hierarchies = bible.get("hierarchies", [])
    lore_entries = bible.get("lore_entries", [])

    character_count = len(characters)
    hierarchy_count = len(hierarchies)
    tier_count = sum(len(ladder.get("tiers", [])) for ladder in hierarchies)
    lore_count = len(lore_entries)

    one_char_lore_count = sum(
        1 for entry in lore_entries if len(str(entry.get("zh", "")).strip()) <= 1
    )
    one_char_alias_count = sum(
        1
        for char in characters
        for alias in char.get("aliases", [])
        if len(str(alias).strip()) <= 1
    )
    one_char_total = one_char_lore_count + one_char_alias_count

    wordy_lore_count = sum(
        1
        for entry in lore_entries
        if len(str(entry.get("en", "")).strip().split()) >= 4
    )

    hard_failures: list[str] = []
    if recap_coverage_pct < RECAP_COVERAGE_MIN_PCT:
        hard_failures.append(
            f"Recap coverage {recap_coverage_pct:.2f}% < {RECAP_COVERAGE_MIN_PCT:.0f}% "
            f"({len(covered_indices)}/{chapters_total})"
        )
    if character_count == 0:
        hard_failures.append("Extracted characters count is 0")
    if one_char_total > 0:
        hard_failures.append(
            f"Found {one_char_total} 1-char lore/alias entries "
            f"(lore={one_char_lore_count}, aliases={one_char_alias_count})"
        )

    warnings: list[str] = []
    if RECAP_COVERAGE_MIN_PCT <= recap_coverage_pct < 100.0:
        warnings.append(
            f"Partial recap coverage: {recap_coverage_pct:.2f}% ({len(covered_indices)}/{chapters_total})"
        )
    if wordy_lore_count > 0:
        warnings.append(f"{wordy_lore_count} wordy lore entry/entries (>=4 words in English)")
    if hierarchy_count == 0:
        warnings.append("No hierarchy ladders extracted (0)")
    if lore_count == 0:
        warnings.append("No lore entries extracted (0)")

    passed = len(hard_failures) == 0
    return {
        "passed": passed,
        "status": "PASS1_QA_PASSED" if passed else "PASS1_QA_FAILED",
        "chapters_total": chapters_total,
        "covered_recaps": len(covered_indices),
        "recap_coverage_pct": recap_coverage_pct,
        "character_count": character_count,
        "hierarchy_count": hierarchy_count,
        "tier_count": tier_count,
        "lore_count": lore_count,
        "one_char_lore_count": one_char_lore_count,
        "one_char_alias_count": one_char_alias_count,
        "one_char_total": one_char_total,
        "wordy_lore_count": wordy_lore_count,
        "hard_failures": hard_failures,
        "warnings": warnings,
    }


def run_stage_subprocess(
    cmd: list[str], log_path: Path, stage_name: str
) -> tuple[int, str]:
    """Invoke a pipeline stage script via subprocess, streaming live progress and logging output."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"

    _append_log(
        log_path,
        f"\n[{_utc_now_iso()}] === STAGE {stage_name} ===\nCMD: {' '.join(cmd)}\n",
    )
    if subprocess.run is not _ORIG_SUBPROCESS_RUN:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            **app_paths.subprocess_no_window_kwargs(),
        )
        output = proc.stdout or ""
        _append_log(log_path, output)
        if output and not output.endswith("\n"):
            _append_log(log_path, "\n")
        _append_log(
            log_path,
            f"[{_utc_now_iso()}] === STAGE {stage_name} EXIT={proc.returncode} ===\n",
        )
        return int(proc.returncode), output

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
        **app_paths.subprocess_no_window_kwargs(),
    )
    collected: list[str] = []
    if proc.stdout is not None:
        try:
            for line in proc.stdout:
                collected.append(line)
                _append_log(log_path, line)
                stripped = line.lstrip()
                if stage_name == "REPAIR" or stripped.startswith(
                    (
                        "[Progress ",
                        "[Chunk ",
                        "[Repair Critical]",
                        "[Repair Surgery]",
                        "[API Retry ",
                        "[Batch ",
                        "Batch ",
                        "This run",
                    )
                ):
                    try:
                        print(line, end="", flush=True)
                    except OSError:
                        pass
        finally:
            proc.stdout.close()
    returncode = int(proc.wait())
    output = "".join(collected)
    if output and not output.endswith("\n"):
        _append_log(log_path, "\n")
    _append_log(
        log_path,
        f"[{_utc_now_iso()}] === STAGE {stage_name} EXIT={returncode} ===\n",
    )
    return returncode, output


def _is_valid_chapters_json(path: Path) -> tuple[bool, int]:
    """Check if chapters.json exists and contains a non-empty list of chapter objects."""
    if not path.is_file():
        return False, 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list) and len(data) > 0:
            return True, len(data)
    except (OSError, json.JSONDecodeError):
        pass
    return False, 0


def _is_story_bible_complete(bible_path: Path, chapters_path: Path) -> bool:
    """Return True if story_bible.json exists and covers every chapter index with non-empty recaps."""
    if not bible_path.is_file() or not chapters_path.is_file():
        return False
    try:
        chapters = json.loads(chapters_path.read_text(encoding="utf-8"))
        bible = json.loads(bible_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(chapters, list) or not chapters or not isinstance(bible, dict):
        return False
    chapter_indices = {int(ch["index"]) for ch in chapters if "index" in ch}
    covered = {
        int(r["index"])
        for r in bible.get("chapter_recaps", [])
        if "index" in r and str(r.get("recap", "")).strip()
    }
    return bool(chapter_indices) and chapter_indices <= covered


def _is_translation_complete(
    translated_json_path: Path,
    translated_md_path: Path,
    work_epub_path: Path,
    chapters_path: Path,
) -> bool:
    """Return True when translated outputs + EPUB exist and cover all chapters with 0 flagged."""
    if (
        not translated_json_path.is_file()
        or not translated_md_path.is_file()
        or not work_epub_path.is_file()
        or not chapters_path.is_file()
    ):
        return False
    try:
        chapters = json.loads(chapters_path.read_text(encoding="utf-8"))
        payload = json.loads(translated_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    chapter_indices = {int(ch["index"]) for ch in chapters if "index" in ch}
    translated_chapters = payload.get("chapters", [])
    translated_indices = {
        int(ch["index"]) for ch in translated_chapters if "index" in ch
    }
    flagged = int(
        payload.get("metadata", {}).get("qa_summary", {}).get("flagged", 0) or 0
    )
    return bool(chapter_indices) and chapter_indices <= translated_indices and flagged == 0


def render_book_report(
    *,
    book_rec: dict[str, Any],
    work_book_dir: Path,
    library_epub_path: Path,
) -> str:
    """Render the per-book REPORT.md summary string."""
    meta = book_rec["meta"]
    p1 = book_rec.get("pass1_qa") or {}
    p2 = book_rec.get("pass2_qa") or {}
    audit = book_rec.get("audit") or {}
    costs = book_rec.get("costs") or {}
    qa_sum = p2.get("qa_summary") or {}
    p1_toks = costs.get("pass1_tokens") or {}
    anchor_toks = p1_toks.get("anchor") or {}
    worker_toks = p1_toks.get("worker") or {}
    p2_toks = costs.get("pass2_tokens") or {}

    warnings_list = p1.get("warnings") or []
    warnings_text = ", ".join(warnings_list) if warnings_list else "None"

    p1_provider = str(costs.get("pass1_provider") or "").strip()
    p1_anchor_model = str(costs.get("pass1_anchor_model") or "").strip()
    p1_worker_model = str(costs.get("pass1_worker_model") or "").strip()
    if not p1_anchor_model:
        p1_anchor_model = (
            PASS1_ANCHOR_MODEL
            if not p1_provider or p1_provider == "anthropic"
            else llm_client.resolve_model(p1_provider, None)
        )
    if not p1_worker_model:
        p1_worker_model = (
            PASS1_WORKER_MODEL
            if not p1_provider or p1_provider == "anthropic"
            else llm_client.resolve_model(p1_provider, None)
        )
    p2_provider = str(costs.get("pass2_provider") or p2.get("provider") or "").strip()
    p2_model = str(costs.get("pass2_model") or p2.get("model") or "").strip()
    p2_batch_mode = costs.get("pass2_batch_mode")
    if p2_batch_mode is None:
        p2_batch_mode = p2.get("batch_mode")
    if (not p2_model or not p2_provider) and (work_book_dir / "translated.json").is_file():
        try:
            tr_meta = json.loads(
                (work_book_dir / "translated.json").read_text(encoding="utf-8")
            ).get("metadata") or {}
            if not p2_provider and tr_meta.get("provider"):
                p2_provider = str(tr_meta["provider"]).strip()
            if not p2_model and tr_meta.get("model"):
                p2_model = str(tr_meta["model"]).strip()
            if p2_batch_mode is None and "batch_mode" in tr_meta:
                p2_batch_mode = bool(tr_meta["batch_mode"])
        except Exception:
            pass
    if not p2_model:
        p2_model = (
            PASS2_MODEL
            if not p2_provider or p2_provider == "anthropic"
            else llm_client.resolve_model(p2_provider, None)
        )
    p2_mode_label = "Batch" if p2_batch_mode is not False else "Live"
    p1_anchor_label = f"{p1_provider}: {p1_anchor_model}" if p1_provider else p1_anchor_model
    p1_worker_label = f"{p1_provider}: {p1_worker_model}" if p1_provider else p1_worker_model
    p2_label = f"{p2_provider}: {p2_model}" if p2_provider else p2_model

    lines = [
        f"# LoreLock Report: {meta.get('en_title', meta['slug'])}",
        "",
        "## Book Metadata",
        f"- **Slug:** `{meta['slug']}`",
        f"- **Chinese Title:** {meta.get('zh_title', '')}",
        f"- **English Title:** {meta.get('en_title', '')}",
        f"- **Author:** {meta.get('author', 'Unknown')}",
        f"- **Genre:** {meta.get('genre', 'Unknown')}",
        f"- **Book ID:** {meta.get('book_id') or 'N/A'}",
        f"- **Chapters:** {book_rec.get('chapters_count', 0)}",
        f"- **Total English Words:** {book_rec.get('english_words', 0):,}",
        "",
        "## Pass 1 Story Bible & QA Gate",
        f"- **Gate Status:** {p1.get('status', 'N/A')}",
        f"- **Recap Coverage:** {p1.get('recap_coverage_pct', 0.0):.2f}% ({p1.get('covered_recaps', 0)}/{p1.get('chapters_total', 0)})",
        f"- **Characters:** {p1.get('character_count', 0)}",
        f"- **Hierarchies:** {p1.get('hierarchy_count', 0)} ({p1.get('tier_count', 0)} tiers)",
        f"- **Lore Entries:** {p1.get('lore_count', 0)}",
        f"- **1-Char Lore/Alias Traps:** {p1.get('one_char_total', 0)} (lore={p1.get('one_char_lore_count', 0)}, aliases={p1.get('one_char_alias_count', 0)})",
        f"- **Wordy Lore (>=4 words):** {p1.get('wordy_lore_count', 0)}",
        f"- **Warnings:** {warnings_text}",
        "",
        "## Pass 2 Translation QA Scorecard",
        f"- **Passed First Try:** {qa_sum.get('passed_first_try', 0)}",
        f"- **Auto-Healed:** {qa_sum.get('auto_healed', 0)}",
        f"- **Flagged:** {qa_sum.get('flagged', 0)}",
        f"- **Clean Pass Rate:** {p2.get('pass_rate_pct', 0.0):.2f}%",
        f"- **Completeness Ratio (Median / Min):** {p2.get('ratio_median', 0.0):.3f} / {p2.get('ratio_min', 0.0):.3f}",
        "",
        "## Post-Run Audit (`05_audit.py`)",
        f"- **Audit Status:** {audit.get('status', 'N/A')} (exit_code={audit.get('exit_code', 'N/A')})",
        f"- **Critical Issues:** {audit.get('critical_issues', 0)}",
        f"- **Hanzi Leaks:** {audit.get('hanzi_leak_chapters', 0)} chapter(s), {audit.get('hanzi_leaked_chars', 0)} char(s)",
        f"- **Refusal/Summary Hits:** {audit.get('refusal_hits', 0)}",
        f"- **Missing Headers:** {audit.get('missing_headers', 0)}",
        (
            f"- **Low Completeness Chapters (<0.58 / <0.38 severe):** "
            f"{audit.get('low_ratio_chapters', 0)} ({audit.get('severe_low_ratio_chapters', 0)} severe)"
        ),
        (
            f"- **Paragraph Deficits / Truncated Endings / Formatting Glitches:** "
            f"{audit.get('paragraph_deficits', 0)} / {audit.get('truncated_endings', 0)} / "
            f"{audit.get('formatting_glitches_total', 0)}"
        ),
        f"- **AI Chatter / Trailing Promos / Seam Outliers / Literal Calques:** "
        f"{audit.get('ai_chatter_hits', 0)} / {audit.get('trailing_promo_hits', 0)} / "
        f"{audit.get('seam_outliers', 0)} / {audit.get('literal_idiom_calques', 0)}",
        "",
        "## Token & USD Cost Breakdown",
        (
            f"- **Pass 1 Anchor (`{p1_anchor_label}`):** "
            f"in={anchor_toks.get('input', 0):,}, out={anchor_toks.get('output', 0):,}, "
            f"thought={anchor_toks.get('thought', 0):,} — **${costs.get('pass1_anchor_usd', 0.0):.4f} USD**"
        ),
        (
            f"- **Pass 1 Worker (`{p1_worker_label}`):** "
            f"in={worker_toks.get('input', 0):,}, out={worker_toks.get('output', 0):,}, "
            f"thought={worker_toks.get('thought', 0):,} — **${costs.get('pass1_worker_usd', 0.0):.4f} USD**"
        ),
        f"- **Pass 1 Total:** **${costs.get('pass1_usd', 0.0):.4f} USD**",
        (
            f"- **Pass 2 {p2_mode_label} (`{p2_label}`):** "
            f"in={p2_toks.get('input', 0):,}, out={p2_toks.get('output', 0):,}, "
            f"cached={p2_toks.get('cached_input', 0):,}, cache_write={p2_toks.get('cache_write_input', 0):,} "
            f"— **${costs.get('pass2_usd', 0.0):.4f} USD**"
        ),
        f"- **Total Book Cost:** **${costs.get('total_usd', 0.0):.4f} USD**",
        "",
        "## Output Files",
        f"- **Library EPUB:** `{library_epub_path.as_posix()}`",
        f"- **Translated Markdown:** `{(work_book_dir / 'translated.md').as_posix()}`",
        f"- **Translated JSON:** `{(work_book_dir / 'translated.json').as_posix()}`",
        f"- **Story Bible JSON:** `{(work_book_dir / 'story_bible.json').as_posix()}`",
        f"- **Factory Log:** `{(work_book_dir / 'factory.log').as_posix()}`",
        "",
    ]
    return "\n".join(lines)


def render_dashboard(state: dict[str, Any]) -> str:
    """Render work/FACTORY_DASHBOARD.md from the current factory state."""
    budget_cap = float(state.get("budget_cap_usd", DEFAULT_BUDGET_CAP_USD) or DEFAULT_BUDGET_CAP_USD)
    cumulative = float(state.get("cumulative_spend_usd", 0.0) or 0.0)
    remaining = max(0.0, budget_cap - cumulative)

    lines = [
        "# LoreLock Factory Dashboard",
        "",
        f"- **Last Updated:** {state.get('updated_at', _utc_now_iso())}",
        f"- **Books Tracked:** {len(state.get('books', {}))}",
        f"- **Cumulative Spend:** ${cumulative:.4f} USD",
        f"- **Budget Cap:** ${budget_cap:.2f} USD",
        f"- **Remaining Budget:** ${remaining:.4f} USD",
        "",
        "| Slug | Title | Status | Chapters | QA Pass Rate | Audit | Pass 1 USD | Pass 2 USD | Total USD |",
        "| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: |",
    ]

    for slug in sorted(state.get("books", {}).keys()):
        rec = state["books"][slug]
        meta = rec.get("meta", {})
        title = str(meta.get("en_title") or meta.get("zh_title") or slug).replace("|", "/")
        status = rec.get("status", "UNKNOWN")
        chapters = int(rec.get("chapters_count", 0) or 0)
        pass_rate = rec.get("pass2_qa", {}).get("pass_rate_pct")
        qa_str = f"{pass_rate:.1f}%" if pass_rate is not None and rec.get("pass2_qa") else "-"
        audit_status = rec.get("audit", {}).get("status", "-")
        costs = rec.get("costs", {})
        p1_usd = float(costs.get("pass1_usd", 0.0) or 0.0)
        p2_usd = float(costs.get("pass2_usd", 0.0) or 0.0)
        tot_usd = float(costs.get("total_usd", 0.0) or 0.0)
        lines.append(
            f"| `{slug}` | {title} | {status} | {chapters} | {qa_str} | {audit_status} | "
            f"${p1_usd:.4f} | ${p2_usd:.4f} | ${tot_usd:.4f} |"
        )

    lines.append("")
    return "\n".join(lines)


class FactoryCoordinator:
    """Thread-safe state, budget, and pipeline coordinator for LoreLock factory runs."""

    def __init__(
        self,
        *,
        catalog: list[dict[str, str]],
        inbox_dir: Path,
        raw_dir: Path,
        work_dir: Path,
        library_dir: Path,
        state_file: Path,
        budget_cap: float,
        max_pass2_workers: int,
        pass2_provider: str = "anthropic",
        pass2_model: str | None = None,
        pass1_provider: str | None = None,
        service_tier: str = "standard",
        subtext_scout: bool = False,
        scout_provider: str = "deepseek",
        literary_escalation: bool = False,
        escalation_provider: str = "anthropic",
        tl_notes: bool = False,
        auto_cover: bool = False,
        source_lang: str = "auto",
        target_lang: str = "en",
        style_guidance: str = "",
        lookahead_pct: float = 10.0,
        max_cost: float | None = None,
    ) -> None:
        self.catalog = catalog
        self.inbox_dir = inbox_dir
        self.raw_dir = raw_dir
        self.work_dir = work_dir
        self.library_dir = library_dir
        self.state_file = state_file
        self.dashboard_path = work_dir / "FACTORY_DASHBOARD.md"
        self.budget_cap = float(budget_cap)
        self.max_pass2_workers = max(1, int(max_pass2_workers))
        self.pass2_provider = str(pass2_provider or "anthropic")
        if pass2_model:
            self.pass2_model = str(pass2_model)
        elif self.pass2_provider == "anthropic":
            self.pass2_model = PASS2_MODEL
        else:
            self.pass2_model = llm_client.resolve_model(self.pass2_provider, None)
        self.pass1_provider = str(pass1_provider or self.pass2_provider)
        self.service_tier = str(service_tier or "standard")
        self.subtext_scout = bool(subtext_scout)
        self.scout_provider = str(scout_provider or "deepseek")
        self.literary_escalation = bool(literary_escalation)
        self.escalation_provider = str(escalation_provider or "anthropic")
        self.tl_notes = bool(tl_notes)
        self.auto_cover = bool(auto_cover)
        self.source_lang = lang_profiles.normalize_source_lang(source_lang)
        self.target_lang = lang_profiles.normalize_target_lang(target_lang)
        self.style_guidance = str(style_guidance or "").strip()
        raw_pct = float(lookahead_pct)
        if not (0.0 <= raw_pct <= 25.0):
            raise ValueError(f"lookahead_pct must be between 0 and 25 (got {raw_pct}).")
        self.lookahead_pct = raw_pct
        if max_cost is not None:
            if float(max_cost) <= 0:
                raise ValueError(f"max_cost must be > 0 (got {max_cost}).")
            self.max_cost: float | None = float(max_cost)
        else:
            self.max_cost = None
        self._lock = threading.Lock()
        self.state = load_factory_state(state_file, self.budget_cap)

    def _resolve_book_source_lang(
        self, meta: dict[str, str], chapters_path: Path | None = None
    ) -> str:
        """Resolve explicit coordinator/catalog/chapters source_lang, or '' if auto."""
        if self.source_lang != "auto":
            return self.source_lang
        meta_lang = str(meta.get("source_lang") or "").strip()
        if meta_lang:
            norm = lang_profiles.normalize_source_lang(meta_lang)
            if norm != "auto":
                return norm
        if chapters_path is not None and chapters_path.is_file():
            try:
                chapters_data = json.loads(chapters_path.read_text(encoding="utf-8"))
                if isinstance(chapters_data, list):
                    for ch in chapters_data:
                        if isinstance(ch, dict) and ch.get("source_lang"):
                            norm = lang_profiles.normalize_source_lang(str(ch["source_lang"]))
                            if norm != "auto":
                                return norm
            except Exception:
                pass
        return ""

    def _resolve_book_target_lang(self, meta: dict[str, str]) -> str:
        """Resolve effective target_lang from coordinator flag or catalog metadata."""
        if self.target_lang != "en":
            return self.target_lang
        meta_tlang = str(meta.get("target_lang") or "").strip()
        if meta_tlang:
            return lang_profiles.normalize_target_lang(meta_tlang)
        return "en"

    def _resolve_book_cover(
        self,
        slug: str,
        meta: dict[str, str],
        work_book_dir: Path,
        log_path: Path,
    ) -> Path | None:
        """Return existing cover.png or generate one via cover_generator when auto_cover is enabled."""
        cover_path = work_book_dir / "cover.png"
        if cover_path.is_file():
            return cover_path
        if not self.auto_cover:
            return None
        try:
            cover_gen = importlib.import_module("cover_generator")
            fn = getattr(cover_gen, "generate_cover_png", None)
            if not callable(fn):
                return None
            sig = inspect.signature(fn)
            candidates: dict[str, Any] = {
                "out_path": cover_path,
                "output_path": cover_path,
                "path": cover_path,
                "out": cover_path,
                "title": meta.get("en_title") or meta.get("zh_title") or slug,
                "en_title": meta.get("en_title") or meta.get("zh_title") or slug,
                "zh_title": meta.get("zh_title") or "",
                "author": meta.get("author") or "Unknown",
                "genre": meta.get("genre") or "",
                "slug": slug,
                "theme": "auto",
            }
            accepts_varkw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in sig.parameters.values()
            )
            if accepts_varkw:
                kwargs = {
                    "out_path": cover_path,
                    "title": candidates["title"],
                    "zh_title": candidates["zh_title"],
                    "author": candidates["author"],
                    "genre": candidates["genre"],
                    "theme": "auto",
                }
            else:
                kwargs = {
                    pname: candidates[pname]
                    for pname in sig.parameters
                    if pname in candidates
                }
            result = fn(**kwargs)
            if not cover_path.is_file() and isinstance(result, (str, Path)):
                res_path = Path(result)
                if res_path.is_file():
                    return res_path
            if cover_path.is_file():
                _append_log(
                    log_path,
                    f"[{_utc_now_iso()}] Generated auto-cover: {cover_path}\n",
                )
                return cover_path
        except Exception as exc:
            _append_log(
                log_path,
                f"[{_utc_now_iso()}] WARN: auto-cover generation skipped: {exc}\n",
            )
        return None

    def _persist_locked(self) -> None:
        """Recompute cumulative spend and atomically save state + dashboard (caller holds lock)."""
        _recompute_cumulative_spend(self.state)
        self.state["budget_cap_usd"] = self.budget_cap
        self.state["updated_at"] = _utc_now_iso()
        _atomic_write_json(self.state_file, self.state)
        _atomic_write_text(self.dashboard_path, render_dashboard(self.state))

    def ensure_book_record(self, meta: dict[str, str]) -> dict[str, Any]:
        """Ensure book entry exists in state and return a snapshot."""
        with self._lock:
            books = self.state.setdefault("books", {})
            slug = meta["slug"]
            if slug not in books or not isinstance(books[slug], dict):
                books[slug] = _default_book_record(meta)
            else:
                books[slug]["meta"] = dict(meta)
            self._persist_locked()
            return json.loads(json.dumps(books[slug]))

    def update_book(self, slug: str, updater: Any) -> float:
        """Apply an atomic mutation to a book's state record and return cumulative spend."""
        with self._lock:
            if self.state_file.is_file():
                try:
                    disk_doc = json.loads(self.state_file.read_text(encoding="utf-8"))
                    disk_books = disk_doc.get("books") if isinstance(disk_doc, dict) else None
                    if isinstance(disk_books, dict):
                        cur_books = self.state.setdefault("books", {})
                        for other_slug, other_rec in disk_books.items():
                            if other_slug != slug and isinstance(other_rec, dict):
                                cur_books[other_slug] = other_rec
                except (OSError, json.JSONDecodeError):
                    pass
            rec = self.state["books"][slug]
            updater(rec)
            costs = rec.setdefault("costs", {})
            p1_usd = float(costs.get("pass1_usd", 0.0) or 0.0)
            p2_usd = float(costs.get("pass2_usd", 0.0) or 0.0)
            costs["total_usd"] = round(p1_usd + p2_usd, 6)
            rec["updated_at"] = _utc_now_iso()
            self._persist_locked()
            return float(self.state["cumulative_spend_usd"])

    def is_budget_exceeded(self) -> tuple[bool, float]:
        """Return (exceeded, cumulative_spend_usd) under lock."""
        with self._lock:
            spend = _recompute_cumulative_spend(self.state)
            return spend >= self.budget_cap, spend

    def mark_budget_paused(self, slug: str, meta: dict[str, str] | None = None) -> None:
        """Mark a queued book as BUDGET_PAUSED."""
        with self._lock:
            books = self.state.setdefault("books", {})
            if slug not in books and meta is not None:
                books[slug] = _default_book_record(meta)
            if slug in books:
                books[slug]["status"] = "BUDGET_PAUSED"
                books[slug]["updated_at"] = _utc_now_iso()
                self._persist_locked()

    def run_pass1_stages(self, book: dict[str, Any]) -> bool:
        """Execute INGEST -> PASS1 -> PASS1_QA for one book. Return True if ready for Pass 2."""
        slug = book["slug"]
        meta = book["meta"]
        raw_txt: Path = book["raw_txt"]
        work_book_dir = self.work_dir / slug
        work_book_dir.mkdir(parents=True, exist_ok=True)
        log_path = work_book_dir / "factory.log"

        chapters_path = work_book_dir / "chapters.json"
        bible_path = work_book_dir / "story_bible.json"
        rec = self.ensure_book_record(meta)
        completed_stages = set(rec.get("stages_completed") or [])

        # Stage 1: INGEST
        chapters_ok, chapter_count = _is_valid_chapters_json(chapters_path)
        if chapters_ok and "INGEST" in completed_stages:
            _append_log(log_path, f"[{_utc_now_iso()}] Stage INGEST: resumed ({chapter_count} chapters).\n")
        elif chapters_ok:
            _append_log(log_path, f"[{_utc_now_iso()}] Stage INGEST: existing chapters.json valid ({chapter_count} chapters), skipping.\n")
            def _mark_ingest(r: dict[str, Any]) -> None:
                if "INGEST" not in r["stages_completed"]:
                    r["stages_completed"].append("INGEST")
                r["chapters_count"] = chapter_count
                r["status"] = "INGESTED"
            self.update_book(slug, _mark_ingest)
        else:
            self.update_book(slug, lambda r: r.__setitem__("status", "INGESTING"))
            ingest_cmd = app_paths.build_python_script_cmd(
                "01_ingest.py",
                [
                    str(raw_txt),
                    "--slice",
                    "all",
                    "--out",
                    str(chapters_path),
                ],
                src_dir=_SRC_DIR,
            )
            effective_ingest_lang = self._resolve_book_source_lang(meta)
            if effective_ingest_lang:
                ingest_cmd.extend(["--source-lang", effective_ingest_lang])
            code, _ = run_stage_subprocess(ingest_cmd, log_path, "INGEST")
            chapters_ok, chapter_count = _is_valid_chapters_json(chapters_path)
            if code != 0 or not chapters_ok:
                def _fail_ingest(r: dict[str, Any]) -> None:
                    r["status"] = "FAILED"
                    r["error"] = f"INGEST failed (exit={code})"
                self.update_book(slug, _fail_ingest)
                return False

            def _done_ingest(r: dict[str, Any]) -> None:
                if "INGEST" not in r["stages_completed"]:
                    r["stages_completed"].append("INGEST")
                r["chapters_count"] = chapter_count
                r["status"] = "INGESTED"
            self.update_book(slug, _done_ingest)

        # Stage 2: PASS1
        bible_complete = _is_story_bible_complete(bible_path, chapters_path)
        ran_pass1 = False
        if bible_complete and ("PASS1" in completed_stages or bible_path.is_file()):
            _append_log(log_path, f"[{_utc_now_iso()}] Stage PASS1: story_bible.json complete, skipping.\n")
            def _mark_pass1_resume(r: dict[str, Any]) -> None:
                if "PASS1" not in r["stages_completed"]:
                    r["stages_completed"].append("PASS1")
            self.update_book(slug, _mark_pass1_resume)
        else:
            exceeded, spend = self.is_budget_exceeded()
            if exceeded:
                _append_log(
                    log_path,
                    f"[{_utc_now_iso()}] Budget cap reached (${spend:.4f} >= ${self.budget_cap:.2f}); pausing before PASS1.\n",
                )
                self.mark_budget_paused(slug)
                return False

            self.update_book(slug, lambda r: r.__setitem__("status", "PASS1_RUNNING"))
            p1_provider = self.pass1_provider
            if p1_provider == "anthropic":
                p1_model_args = [
                    "--provider",
                    "anthropic",
                    "--model",
                    PASS1_WORKER_MODEL,
                    "--anchor-model",
                    PASS1_ANCHOR_MODEL,
                ]
            else:
                p1_model_args = [
                    "--provider",
                    p1_provider,
                    "--model",
                    llm_client.resolve_model(p1_provider, None),
                ]
            p1_batch_size = 5 if p1_provider == "local" else PASS1_BATCH_SIZE
            pass1_cmd = app_paths.build_python_script_cmd(
                "02_story_bible.py",
                [
                    *p1_model_args,
                    "--chapters",
                    str(chapters_path),
                    "--out",
                    str(bible_path),
                    "--anchor-batch-size",
                    str(PASS1_ANCHOR_BATCH_SIZE),
                    "--batch-size",
                    str(p1_batch_size),
                    "--resume",
                ],
                src_dir=_SRC_DIR,
            )
            effective_p1_lang = self._resolve_book_source_lang(meta, chapters_path)
            if effective_p1_lang:
                pass1_cmd.extend(["--source-lang", effective_p1_lang])
            effective_target_lang = self._resolve_book_target_lang(meta)
            if effective_target_lang != "en":
                pass1_cmd.extend(["--target-lang", effective_target_lang])
            code, output = run_stage_subprocess(pass1_cmd, log_path, "PASS1")
            pass1_usage = parse_pass1_usage_and_cost(output, provider=p1_provider)

            def _save_pass1(r: dict[str, Any]) -> None:
                c = r["costs"]
                c["pass1_provider"] = p1_provider
                p1_models = pass1_usage.get("models") or {}
                c["pass1_anchor_model"] = (
                    p1_models.get("anchor")
                    or (
                        PASS1_ANCHOR_MODEL
                        if p1_provider == "anthropic"
                        else llm_client.resolve_model(p1_provider, None)
                    )
                )
                c["pass1_worker_model"] = (
                    p1_models.get("worker")
                    or (
                        PASS1_WORKER_MODEL
                        if p1_provider == "anthropic"
                        else llm_client.resolve_model(p1_provider, None)
                    )
                )
                c["pass1_anchor_usd"] = round(
                    float(c.get("pass1_anchor_usd", 0.0)) + pass1_usage["pass1_anchor_usd"], 6
                )
                c["pass1_worker_usd"] = round(
                    float(c.get("pass1_worker_usd", 0.0)) + pass1_usage["pass1_worker_usd"], 6
                )
                c["pass1_usd"] = round(c["pass1_anchor_usd"] + c["pass1_worker_usd"], 6)
                c["pass1_tokens"] = pass1_usage["tokens"]
                if code == 0 and bible_path.is_file():
                    if "PASS1" not in r["stages_completed"]:
                        r["stages_completed"].append("PASS1")
                    r["status"] = "PASS1_DONE"
                else:
                    r["status"] = "FAILED"
                    r["error"] = f"PASS1 failed (exit={code})"
            self.update_book(slug, _save_pass1)
            if code != 0 or not bible_path.is_file():
                return False
            ran_pass1 = True

        # Stage 3: PASS1_QA (always re-evaluate pure-Python gate so manual Story Bible fixes recover)
        qa_metrics = evaluate_pass1_qa(bible_path, chapters_path)
        _append_log(
            log_path,
            f"[{_utc_now_iso()}] Stage PASS1_QA: {qa_metrics['status']} | "
            f"recap_cov={qa_metrics['recap_coverage_pct']:.2f}% | "
            f"chars={qa_metrics['character_count']} | "
            f"hierarchies={qa_metrics['hierarchy_count']} ({qa_metrics['tier_count']} tiers) | "
            f"lore={qa_metrics['lore_count']} | "
            f"1char={qa_metrics['one_char_total']} | "
            f"wordy={qa_metrics['wordy_lore_count']}\n",
        )
        for warning in qa_metrics["warnings"]:
            _append_log(log_path, f"  WARN: {warning}\n")
        for failure in qa_metrics["hard_failures"]:
            _append_log(log_path, f"  FAIL: {failure}\n")

        def _save_pass1_qa(r: dict[str, Any]) -> None:
            r["pass1_qa"] = qa_metrics
            if "PASS1_QA" not in r["stages_completed"]:
                r["stages_completed"].append("PASS1_QA")
            r["status"] = qa_metrics["status"]
            if not qa_metrics["passed"]:
                r["error"] = "; ".join(qa_metrics["hard_failures"])
            else:
                r["error"] = ""
        self.update_book(slug, _save_pass1_qa)
        return bool(qa_metrics["passed"])

    def run_pass2_audit_report(self, book: dict[str, Any]) -> None:
        """Execute PASS2 -> AUDIT -> REPORT for one book (safe to run in worker threads)."""
        slug = book["slug"]
        meta = book["meta"]
        work_book_dir = self.work_dir / slug
        log_path = work_book_dir / "factory.log"

        chapters_path = work_book_dir / "chapters.json"
        bible_path = work_book_dir / "story_bible.json"
        translated_md_path = work_book_dir / "translated.md"
        translated_json_path = work_book_dir / "translated.json"
        work_epub_path = work_book_dir / f"{slug}.epub"
        library_epub_path = self.library_dir / f"{slug}.epub"

        with self._lock:
            rec_snapshot = json.loads(json.dumps(self.state["books"][slug]))
        completed_stages = set(rec_snapshot.get("stages_completed") or [])

        # Stage 4: PASS2
        translation_ready = _is_translation_complete(
            translated_json_path, translated_md_path, work_epub_path, chapters_path
        )
        if translation_ready and ("PASS2" in completed_stages or translated_json_path.is_file()):
            _append_log(log_path, f"[{_utc_now_iso()}] Stage PASS2: outputs complete, skipping.\n")
            self.library_dir.mkdir(parents=True, exist_ok=True)
            if not library_epub_path.is_file() and work_epub_path.is_file():
                shutil.copy2(work_epub_path, library_epub_path)
            pass2_info = parse_pass2_output_and_json("", translated_json_path)
            def _mark_pass2_skip(r: dict[str, Any]) -> None:
                if "PASS2" not in r["stages_completed"]:
                    r["stages_completed"].append("PASS2")
                r["english_words"] = pass2_info["english_words"]
                r["pass2_qa"] = pass2_info
                r["costs"]["pass2_provider"] = pass2_info.get("provider") or self.pass2_provider
                r["costs"]["pass2_model"] = pass2_info.get("model") or self.pass2_model
                if pass2_info.get("batch_mode") is not None:
                    r["costs"]["pass2_batch_mode"] = bool(pass2_info["batch_mode"])
                if float(r["costs"].get("pass2_usd", 0.0) or 0.0) == 0.0:
                    r["costs"]["pass2_usd"] = pass2_info["pass2_usd"]
                    r["costs"]["pass2_tokens"] = pass2_info["tokens"]
            self.update_book(slug, _mark_pass2_skip)
        else:
            exceeded, spend = self.is_budget_exceeded()
            if exceeded:
                _append_log(
                    log_path,
                    f"[{_utc_now_iso()}] Budget cap reached (${spend:.4f} >= ${self.budget_cap:.2f}); pausing before PASS2.\n",
                )
                self.mark_budget_paused(slug)
                return

            self.update_book(slug, lambda r: r.__setitem__("status", "PASS2_RUNNING"))
            pass2_cmd = app_paths.build_python_script_cmd(
                "03_translate.py",
                [
                    "--provider",
                    self.pass2_provider,
                    "--model",
                    self.pass2_model,
                    "--chapters",
                    str(chapters_path),
                    "--bible",
                    str(bible_path),
                    "--out-md",
                    str(translated_md_path),
                    "--out-json",
                    str(translated_json_path),
                ],
                src_dir=_SRC_DIR,
            )
            if self.pass2_provider in ("gemini", "anthropic"):
                pass2_cmd.extend(
                    [
                        "--batch",
                        "--batch-chunk-size",
                        str(PASS2_BATCH_CHUNK_SIZE),
                    ]
                )
            if self.service_tier == "flex":
                pass2_cmd.extend(["--service-tier", "flex"])
            if self.subtext_scout:
                pass2_cmd.extend(
                    ["--subtext-scout", "--scout-provider", self.scout_provider]
                )
            if self.literary_escalation:
                pass2_cmd.extend(
                    [
                        "--literary-escalation",
                        "--escalation-provider",
                        self.escalation_provider,
                    ]
                )
            if self.tl_notes:
                pass2_cmd.append("--tl-notes")
            if self.lookahead_pct != 10.0:
                pass2_cmd.extend(["--lookahead-pct", f"{self.lookahead_pct:g}"])
            if self.max_cost is not None:
                pass2_cmd.extend(["--max-cost", f"{self.max_cost:g}"])
            effective_p2_lang = self._resolve_book_source_lang(meta, chapters_path)
            if effective_p2_lang:
                pass2_cmd.extend(["--source-lang", effective_p2_lang])
            effective_target_lang = self._resolve_book_target_lang(meta)
            if effective_target_lang != "en":
                pass2_cmd.extend(["--target-lang", effective_target_lang])
            if self.style_guidance:
                pass2_cmd.extend(["--style-guidance", self.style_guidance])
            pass2_cmd.extend(
                [
                    "--out-epub",
                    str(work_epub_path),
                    "--title",
                    meta.get("en_title") or meta["slug"],
                    "--author",
                    meta.get("author") or "Unknown",
                ]
            )
            genre_tags = str(meta.get("genre") or "").strip()
            if genre_tags and genre_tags.lower() != "unknown":
                pass2_cmd.extend(["--tags", genre_tags])
            cover_path = self._resolve_book_cover(
                slug, meta, work_book_dir, log_path
            )
            if cover_path is not None:
                pass2_cmd.extend(["--cover", str(cover_path)])
            code, output = run_stage_subprocess(pass2_cmd, log_path, "PASS2")
            pass2_info = parse_pass2_output_and_json(output, translated_json_path)

            if code != 0 or not translated_json_path.is_file():
                def _fail_pass2(r: dict[str, Any]) -> None:
                    r["status"] = "FAILED"
                    r["error"] = f"PASS2 failed (exit={code})"
                    r["pass2_qa"] = pass2_info
                    r["costs"]["pass2_provider"] = pass2_info.get("provider") or self.pass2_provider
                    r["costs"]["pass2_model"] = pass2_info.get("model") or self.pass2_model
                    if pass2_info.get("batch_mode") is not None:
                        r["costs"]["pass2_batch_mode"] = bool(pass2_info["batch_mode"])
                    r["costs"]["pass2_usd"] = pass2_info["pass2_usd"]
                    r["costs"]["pass2_tokens"] = pass2_info["tokens"]
                self.update_book(slug, _fail_pass2)
                return

            budget_paused = False
            try:
                tr_doc = json.loads(translated_json_path.read_text(encoding="utf-8"))
                if isinstance(tr_doc, dict):
                    tr_meta = tr_doc.get("metadata") or {}
                    if isinstance(tr_meta, dict) and tr_meta.get("budget_paused") is True:
                        budget_paused = True
            except Exception:
                budget_paused = False

            if budget_paused:
                _append_log(
                    log_path,
                    f"[{_utc_now_iso()}] [PASS2] Paused at --max-cost spending cap; resume anytime to finish remaining chapters.\n",
                )
                def _pause_pass2(r: dict[str, Any]) -> None:
                    r["english_words"] = pass2_info["english_words"]
                    r["pass2_qa"] = pass2_info
                    r["costs"]["pass2_provider"] = pass2_info.get("provider") or self.pass2_provider
                    r["costs"]["pass2_model"] = pass2_info.get("model") or self.pass2_model
                    if pass2_info.get("batch_mode") is not None:
                        r["costs"]["pass2_batch_mode"] = bool(pass2_info["batch_mode"])
                    r["costs"]["pass2_usd"] = pass2_info["pass2_usd"]
                    r["costs"]["pass2_tokens"] = pass2_info["tokens"]
                    r["status"] = "BUDGET_PAUSED"
                self.update_book(slug, _pause_pass2)
                return

            self.library_dir.mkdir(parents=True, exist_ok=True)
            if work_epub_path.is_file():
                shutil.copy2(work_epub_path, library_epub_path)

            def _save_pass2(r: dict[str, Any]) -> None:
                if "PASS2" not in r["stages_completed"]:
                    r["stages_completed"].append("PASS2")
                r["english_words"] = pass2_info["english_words"]
                r["pass2_qa"] = pass2_info
                r["costs"]["pass2_provider"] = pass2_info.get("provider") or self.pass2_provider
                r["costs"]["pass2_model"] = pass2_info.get("model") or self.pass2_model
                if pass2_info.get("batch_mode") is not None:
                    r["costs"]["pass2_batch_mode"] = bool(pass2_info["batch_mode"])
                else:
                    r["costs"]["pass2_batch_mode"] = self.pass2_provider in ("gemini", "anthropic")
                r["costs"]["pass2_usd"] = pass2_info["pass2_usd"]
                r["costs"]["pass2_tokens"] = pass2_info["tokens"]
                r["status"] = "PASS2_DONE"
            self.update_book(slug, _save_pass2)

        # Stage 5: AUDIT (non-fatal if critical issues exist; never crashes other books)
        if "AUDIT" in completed_stages and rec_snapshot.get("audit"):
            _append_log(log_path, f"[{_utc_now_iso()}] Stage AUDIT: already recorded, skipping.\n")
        else:
            audit_cmd = app_paths.build_python_script_cmd(
                "05_audit.py",
                [
                    "--in-json",
                    str(translated_json_path),
                    "--chapters",
                    str(chapters_path),
                    "--fail-on-critical",
                ],
                src_dir=_SRC_DIR,
            )
            if bible_path.is_file():
                audit_cmd.extend(["--bible", str(bible_path)])
            effective_audit_lang = self._resolve_book_source_lang(meta, chapters_path)
            if effective_audit_lang:
                audit_cmd.extend(["--source-lang", effective_audit_lang])
            effective_audit_target = self._resolve_book_target_lang(meta)
            if effective_audit_target != "en":
                audit_cmd.extend(["--target-lang", effective_audit_target])
            audit_code, audit_output = run_stage_subprocess(audit_cmd, log_path, "AUDIT")
            audit_metrics = parse_audit_output(audit_output, audit_code)

            def _save_audit(r: dict[str, Any]) -> None:
                r["audit"] = audit_metrics
                if "AUDIT" not in r["stages_completed"]:
                    r["stages_completed"].append("AUDIT")
                r["status"] = "AUDIT_DONE"
            self.update_book(slug, _save_audit)

        # Stage 6: REPORT
        report_path = work_book_dir / "REPORT.md"
        with self._lock:
            latest_rec = json.loads(json.dumps(self.state["books"][slug]))
        report_md = render_book_report(
            book_rec=latest_rec,
            work_book_dir=work_book_dir,
            library_epub_path=library_epub_path,
        )
        _atomic_write_text(report_path, report_md)

        def _finish_book(r: dict[str, Any]) -> None:
            if "REPORT" not in r["stages_completed"]:
                r["stages_completed"].append("REPORT")
            r["status"] = "COMPLETED"
            r["error"] = ""
        self.update_book(slug, _finish_book)
        _append_log(log_path, f"[{_utc_now_iso()}] Stage REPORT written: {report_path}\n")

    def repair_book(
        self,
        slug: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        service_tier: str | None = None,
    ) -> dict[str, Any]:
        """Run 03_translate.py --repair-critical, re-export EPUB, re-audit, and update state & REPORT.md."""
        work_book_dir = self.work_dir / slug
        log_path = work_book_dir / "factory.log"
        chapters_path = work_book_dir / "chapters.json"
        bible_path = work_book_dir / "story_bible.json"
        translated_md_path = work_book_dir / "translated.md"
        translated_json_path = work_book_dir / "translated.json"
        work_epub_path = work_book_dir / f"{slug}.epub"
        library_epub_path = self.library_dir / f"{slug}.epub"

        with self._lock:
            existing_rec = self.state.get("books", {}).get(slug, {})
            existing_meta = (
                existing_rec.get("meta") if isinstance(existing_rec, dict) else None
            )
        if isinstance(existing_meta, dict) and existing_meta.get("slug"):
            meta = dict(existing_meta)
        else:
            cat_entry = next((c for c in self.catalog if c.get("slug") == slug), {})
            meta = {
                "slug": slug,
                "zh_title": cat_entry.get("zh_title") or slug,
                "en_title": cat_entry.get("en_title") or slug,
                "author": cat_entry.get("author") or "Unknown",
                "genre": cat_entry.get("genre") or "Unknown",
                "book_id": cat_entry.get("book_id") or "",
            }

        self.ensure_book_record(meta)

        missing = [
            p.name
            for p in (chapters_path, bible_path, translated_json_path)
            if not p.is_file()
        ]
        if missing:
            err = f"Missing required artifacts for repair: {', '.join(missing)}"
            self.update_book(
                slug,
                lambda r: (
                    r.__setitem__("status", "FAILED"),
                    r.__setitem__("error", err),
                ),
            )
            return {"slug": slug, "ok": False, "status": "FAILED", "error": err}

        eff_provider = provider or self.pass2_provider
        if model:
            eff_model = model
        elif eff_provider == self.pass2_provider:
            eff_model = self.pass2_model
        else:
            eff_model = llm_client.resolve_model(eff_provider, None)
        eff_tier = service_tier or self.service_tier

        self.update_book(slug, lambda r: r.__setitem__("status", "REPAIRING"))

        repair_cmd = app_paths.build_python_script_cmd(
            "03_translate.py",
            [
                "--provider",
                eff_provider,
                "--model",
                eff_model,
                "--chapters",
                str(chapters_path),
                "--bible",
                str(bible_path),
                "--out-md",
                str(translated_md_path),
                "--out-json",
                str(translated_json_path),
                "--repair-critical",
            ],
            src_dir=_SRC_DIR,
        )
        if eff_tier == "flex":
            repair_cmd.extend(["--service-tier", "flex"])
        if self.tl_notes:
            repair_cmd.append("--tl-notes")
        if self.lookahead_pct != 10.0:
            repair_cmd.extend(["--lookahead-pct", f"{self.lookahead_pct:g}"])
        effective_repair_lang = self._resolve_book_source_lang(meta, chapters_path)
        if effective_repair_lang:
            repair_cmd.extend(["--source-lang", effective_repair_lang])
        effective_repair_target = self._resolve_book_target_lang(meta)
        if effective_repair_target != "en":
            repair_cmd.extend(["--target-lang", effective_repair_target])
        if self.style_guidance:
            repair_cmd.extend(["--style-guidance", self.style_guidance])

        print(
            f"[1/3] Repairing critical chapters for '{slug}' using {eff_provider} ({eff_model})...",
            flush=True,
        )
        repair_code, repair_output = run_stage_subprocess(
            repair_cmd, log_path, "REPAIR"
        )
        pass2_info = parse_pass2_output_and_json(repair_output, translated_json_path)

        if repair_code != 0:
            def _fail_repair(r: dict[str, Any]) -> None:
                r["status"] = "FAILED"
                r["error"] = f"REPAIR failed (exit={repair_code})"
                r["pass2_qa"] = pass2_info
                r["english_words"] = pass2_info["english_words"]
                prev_pass2_usd = float(r["costs"].get("pass2_usd", 0.0) or 0.0)
                if pass2_info.get("run_cost_usd") is not None and prev_pass2_usd > 0.0:
                    r["costs"]["pass2_usd"] = round(
                        prev_pass2_usd + float(pass2_info["run_cost_usd"]), 6
                    )
                else:
                    r["costs"]["pass2_usd"] = max(prev_pass2_usd, pass2_info["pass2_usd"])
                r["costs"]["pass2_tokens"] = pass2_info["tokens"]

            self.update_book(slug, _fail_repair)
            return {
                "slug": slug,
                "ok": False,
                "status": "FAILED",
                "error": f"REPAIR failed (exit={repair_code})",
                "pass2_qa": pass2_info,
            }

        export_cmd = app_paths.build_python_script_cmd(
            "04_export_epub.py",
            [
                "--in-json",
                str(translated_json_path),
                "--out",
                str(work_epub_path),
                "--title",
                meta.get("en_title") or slug,
                "--author",
                meta.get("author") or "Unknown",
            ],
            src_dir=_SRC_DIR,
        )
        genre_tags = str(meta.get("genre") or "").strip()
        if genre_tags and genre_tags.lower() != "unknown":
            export_cmd.extend(["--tags", genre_tags])
        if effective_repair_target != "en":
            export_cmd.extend(["--target-lang", effective_repair_target])
        cover_path = self._resolve_book_cover(slug, meta, work_book_dir, log_path)
        if cover_path is not None:
            export_cmd.extend(["--cover", str(cover_path)])

        print(f"[2/3] Re-exporting EPUB for '{slug}'...", flush=True)
        export_code, _ = run_stage_subprocess(export_cmd, log_path, "EXPORT_EPUB")
        if export_code != 0 or not work_epub_path.is_file():
            err = f"EPUB re-export failed (exit={export_code})"
            self.update_book(
                slug,
                lambda r: (
                    r.__setitem__("status", "FAILED"),
                    r.__setitem__("error", err),
                ),
            )
            return {"slug": slug, "ok": False, "status": "FAILED", "error": err}

        self.library_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(work_epub_path, library_epub_path)

        audit_cmd = app_paths.build_python_script_cmd(
            "05_audit.py",
            [
                "--in-json",
                str(translated_json_path),
                "--chapters",
                str(chapters_path),
                "--fail-on-critical",
            ],
            src_dir=_SRC_DIR,
        )
        if bible_path.is_file():
            audit_cmd.extend(["--bible", str(bible_path)])
        if effective_repair_lang:
            audit_cmd.extend(["--source-lang", effective_repair_lang])
        if effective_repair_target != "en":
            audit_cmd.extend(["--target-lang", effective_repair_target])
        print(f"[3/3] Re-auditing '{slug}'...", flush=True)
        audit_code, audit_output = run_stage_subprocess(audit_cmd, log_path, "AUDIT")
        audit_metrics = parse_audit_output(audit_output, audit_code)

        def _save_repair_state(r: dict[str, Any]) -> None:
            r["chapters_count"] = pass2_info["total_chapters"] or r.get(
                "chapters_count", 0
            )
            r["english_words"] = pass2_info["english_words"]
            r["pass2_qa"] = pass2_info
            r["audit"] = audit_metrics
            prev_pass2_usd = float(r["costs"].get("pass2_usd", 0.0) or 0.0)
            if pass2_info.get("run_cost_usd") is not None and prev_pass2_usd > 0.0:
                r["costs"]["pass2_usd"] = round(
                    prev_pass2_usd + float(pass2_info["run_cost_usd"]), 6
                )
            else:
                r["costs"]["pass2_usd"] = max(prev_pass2_usd, pass2_info["pass2_usd"])
            r["costs"]["pass2_provider"] = pass2_info.get("provider") or eff_provider
            r["costs"]["pass2_model"] = pass2_info.get("model") or eff_model
            if pass2_info.get("batch_mode") is not None:
                r["costs"]["pass2_batch_mode"] = bool(pass2_info["batch_mode"])
            r["costs"]["pass2_tokens"] = pass2_info["tokens"]
            for stg in ("PASS2", "AUDIT", "REPORT"):
                if stg not in r["stages_completed"]:
                    r["stages_completed"].append(stg)
            r["status"] = "COMPLETED"
            r["error"] = ""

        self.update_book(slug, _save_repair_state)

        report_path = work_book_dir / "REPORT.md"
        with self._lock:
            latest_rec = json.loads(json.dumps(self.state["books"][slug]))
        report_md = render_book_report(
            book_rec=latest_rec,
            work_book_dir=work_book_dir,
            library_epub_path=library_epub_path,
        )
        _atomic_write_text(report_path, report_md)
        _append_log(
            log_path,
            f"[{_utc_now_iso()}] Stage REPAIR completed; REPORT updated: {report_path}\n",
        )

        return {
            "slug": slug,
            "ok": True,
            "status": "COMPLETED",
            "pass2_qa": pass2_info,
            "audit": audit_metrics,
            "epub_path": str(library_epub_path),
            "report_path": str(report_path),
        }


def _describe_dry_run_plan(
    *,
    inbox_actions: list[dict[str, Any]],
    ready_books: list[dict[str, Any]],
    state: dict[str, Any],
    work_dir: Path,
    raw_dir: Path,
    library_dir: Path,
) -> None:
    """Print deterministic dry-run diagnostics without mutating files or calling LLMs."""
    print("=== LoreLock Factory Dry Run ===")
    print(f"Inbox actions ({len(inbox_actions)}):")
    for act in inbox_actions:
        meta = act["meta"]
        print(
            f"  - [{act['status']}] {act['source']} -> {act['dest']} "
            f"(slug={meta['slug']}, title={meta['en_title']}, author={meta['author']})"
        )

    print(f"Staged books in {raw_dir} ({len(ready_books)}):")
    books_state = state.get("books", {})
    for book in ready_books:
        slug = book["slug"]
        work_book_dir = work_dir / slug
        chapters_ok, ch_count = _is_valid_chapters_json(work_book_dir / "chapters.json")
        bible_ok = _is_story_bible_complete(
            work_book_dir / "story_bible.json", work_book_dir / "chapters.json"
        )
        trans_ok = _is_translation_complete(
            work_book_dir / "translated.json",
            work_book_dir / "translated.md",
            work_book_dir / f"{slug}.epub",
            work_book_dir / "chapters.json",
        )
        prev_status = books_state.get(slug, {}).get("status", "NEW")
        print(
            f"  - {slug}: status={prev_status} | ingest={'skip' if chapters_ok else 'run'} ({ch_count} ch) | "
            f"pass1={'skip' if bible_ok else 'run'} | pass2={'skip' if trans_ok else 'run'} | "
            f"epub={library_dir / f'{slug}.epub'}"
        )


def _reap_done_futures(
    active_futures: dict[Future[None], str],
    coordinator: FactoryCoordinator,
) -> None:
    """Collect finished Pass 2 futures and mark unexpected exceptions per-book."""
    done = [fut for fut in active_futures if fut.done()]
    for fut in done:
        slug = active_futures.pop(fut)
        try:
            fut.result()
        except Exception as exc:
            def _mark_exc(r: dict[str, Any]) -> None:
                r["status"] = "FAILED"
                r["error"] = str(exc)
            coordinator.update_book(slug, _mark_exc)


def run_factory(
    args: argparse.Namespace,
    *,
    poll_interval: float = WATCH_POLL_INTERVAL_SECONDS,
    max_watch_cycles: int | None = None,
) -> int:
    """Run one-shot or watch-mode multi-novel orchestration."""
    catalog = load_catalog(args.catalog)
    inbox_dir: Path = args.inbox
    raw_dir = inbox_dir.parent if inbox_dir.name == "_inbox" else Path("raw")
    work_dir = args.state_file.parent
    library_dir: Path = args.library_dir

    if args.dry_run:
        state = load_factory_state(args.state_file, args.budget_cap)
        inbox_actions = stage_inbox_files(
            inbox_dir,
            raw_dir,
            work_dir,
            catalog,
            target_slug=args.slug,
            dry_run=True,
            min_age_seconds=0.0,
        )
        ready_books = discover_ready_books(
            raw_dir, catalog, state, target_slug=args.slug
        )
        _describe_dry_run_plan(
            inbox_actions=inbox_actions,
            ready_books=ready_books,
            state=state,
            work_dir=work_dir,
            raw_dir=raw_dir,
            library_dir=library_dir,
        )
        return 0

    coordinator = FactoryCoordinator(
        catalog=catalog,
        inbox_dir=inbox_dir,
        raw_dir=raw_dir,
        work_dir=work_dir,
        library_dir=library_dir,
        state_file=args.state_file,
        budget_cap=args.budget_cap,
        max_pass2_workers=args.max_pass2_workers,
        pass2_provider=getattr(args, "pass2_provider", "anthropic"),
        pass2_model=getattr(args, "pass2_model", None),
        service_tier=getattr(args, "service_tier", "standard"),
        subtext_scout=getattr(args, "subtext_scout", False),
        scout_provider=getattr(args, "scout_provider", "deepseek"),
        literary_escalation=getattr(args, "literary_escalation", False),
        escalation_provider=getattr(args, "escalation_provider", "anthropic"),
        tl_notes=getattr(args, "tl_notes", False),
        auto_cover=getattr(args, "auto_cover", False),
        source_lang=getattr(args, "source_lang", "auto"),
        target_lang=getattr(args, "target_lang", "en"),
        style_guidance=getattr(args, "style_guidance", ""),
        lookahead_pct=getattr(args, "lookahead_pct", 10.0),
        max_cost=getattr(args, "max_cost", None),
    )

    cycles = 0
    try:
        while True:
            cycles += 1
            min_age = WATCH_MIN_FILE_AGE_SECONDS if args.watch else 0.0
            staged = stage_inbox_files(
                inbox_dir,
                raw_dir,
                work_dir,
                catalog,
                target_slug=args.slug,
                dry_run=False,
                min_age_seconds=min_age,
            )
            for item in staged:
                if item["status"] == "moved":
                    print(
                        f"Staged from inbox: {item['source']} -> {item['dest']} "
                        f"[{item['meta']['slug']}]"
                    )

            ready_books = discover_ready_books(
                raw_dir, catalog, coordinator.state, target_slug=args.slug
            )

            budget_stopped = False
            with ThreadPoolExecutor(max_workers=coordinator.max_pass2_workers) as executor:
                active_futures: dict[Future[None], str] = {}
                for idx, book in enumerate(ready_books):
                    _reap_done_futures(active_futures, coordinator)
                    slug = book["slug"]
                    with coordinator._lock:
                        existing_rec = coordinator.state["books"].get(slug, {})
                        existing_status = existing_rec.get("status")
                    if (
                        existing_status == "COMPLETED"
                        and (work_dir / slug / "REPORT.md").is_file()
                        and _is_translation_complete(
                            work_dir / slug / "translated.json",
                            work_dir / slug / "translated.md",
                            work_dir / slug / f"{slug}.epub",
                            work_dir / slug / "chapters.json",
                        )
                    ):
                        if not (library_dir / f"{slug}.epub").is_file() and (
                            work_dir / slug / f"{slug}.epub"
                        ).is_file():
                            library_dir.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(
                                work_dir / slug / f"{slug}.epub",
                                library_dir / f"{slug}.epub",
                            )
                        continue

                    if existing_status == "PASS1_QA_FAILED":
                        recheck_bible = work_dir / slug / "story_bible.json"
                        recheck_chapters = work_dir / slug / "chapters.json"
                        recheck_passed = False
                        if recheck_bible.is_file() and recheck_chapters.is_file():
                            try:
                                recheck_passed = bool(
                                    evaluate_pass1_qa(
                                        recheck_bible, recheck_chapters
                                    ).get("passed")
                                )
                            except Exception:
                                recheck_passed = False
                        if not recheck_passed:
                            continue

                    exceeded, spend = coordinator.is_budget_exceeded()
                    if exceeded:
                        print(
                            f"Budget cap reached (${spend:.4f} >= ${coordinator.budget_cap:.2f}); "
                            "pausing remaining queued books."
                        )
                        for rem in ready_books[idx:]:
                            coordinator.mark_budget_paused(rem["slug"], rem["meta"])
                        budget_stopped = True
                        break

                    ready_for_pass2 = coordinator.run_pass1_stages(book)
                    if not ready_for_pass2:
                        continue

                    while len(active_futures) >= coordinator.max_pass2_workers:
                        done_set, _ = wait(
                            active_futures.keys(), return_when=FIRST_COMPLETED
                        )
                        for finished in done_set:
                            finished_slug = active_futures.pop(finished)
                            try:
                                finished.result()
                            except Exception as exc:
                                def _mark_worker_err(r: dict[str, Any]) -> None:
                                    r["status"] = "FAILED"
                                    r["error"] = str(exc)
                                coordinator.update_book(finished_slug, _mark_worker_err)

                    exceeded_after_wait, spend_after_wait = coordinator.is_budget_exceeded()
                    if exceeded_after_wait:
                        print(
                            f"Budget cap reached (${spend_after_wait:.4f} >= ${coordinator.budget_cap:.2f}); "
                            "pausing remaining queued books."
                        )
                        for rem in ready_books[idx:]:
                            coordinator.mark_budget_paused(rem["slug"], rem["meta"])
                        budget_stopped = True
                        break

                    fut = executor.submit(coordinator.run_pass2_audit_report, book)
                    active_futures[fut] = slug

                if active_futures:
                    wait(active_futures.keys())
                    _reap_done_futures(active_futures, coordinator)

            if budget_stopped or not args.watch:
                break
            if max_watch_cycles is not None and cycles >= max_watch_cycles:
                break
            time.sleep(poll_interval)
    except KeyboardInterrupt:
        print("Factory watch interrupted by user; exiting cleanly.")

    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for the LoreLock multi-novel factory orchestrator."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_pass2_workers < 1:
        print("FAIL: --max-pass2-workers must be >= 1.", file=sys.stderr)
        return 1
    if args.budget_cap < 0:
        print("FAIL: --budget-cap must be >= 0.", file=sys.stderr)
        return 1
    if getattr(args, "max_cost", None) is not None and float(args.max_cost) <= 0:
        print("FAIL: --max-cost must be > 0.", file=sys.stderr)
        return 1
    return run_factory(args)


if __name__ == "__main__":
    raise SystemExit(main())
