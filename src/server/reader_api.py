"""Domain API for chapter listing, bilingual inspection, manual edits, and book auditing."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import sys
import threading
import uuid
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

_SRC_DIR = Path(__file__).resolve().parent.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import app_paths
import qa_utils

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
AUDIT_CACHE_FILENAME = "_audit_cache.json"
AUDIT_OVERRIDES_FILENAME = "_audit_overrides.json"
AUDIT_CACHE_VERSION = 5
_AUDIT_CACHE_LOCK = threading.RLock()
_AUDIT_MEM_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
_BOOK_CACHE_LOCK = threading.RLock()
_BOOK_CACHE_MAX_ENTRIES = 6
_TRANSLATED_BOOK_CACHE: OrderedDict[str, tuple[tuple[int, int], dict[str, Any]]] = OrderedDict()
_RAW_BOOK_CACHE: OrderedDict[str, tuple[tuple[int, int], dict[int, str]]] = OrderedDict()


def _stat_sig(path: Path) -> list[int] | None:
    """Return `[mtime_ns, size]` if `path` exists as a file, else None."""
    if not path.is_file():
        return None
    try:
        st = path.stat()
        return [int(st.st_mtime_ns), int(st.st_size)]
    except OSError:
        return None


def _audit_fingerprint(
    translated_path: Path,
    chapters_path: Path,
    bible_path: Path,
    overrides_path: Path | None = None,
) -> list[Any]:
    """Build cache key fingerprint covering translated, raw chapters, Story Bible, and overrides."""
    return [
        AUDIT_CACHE_VERSION,
        _stat_sig(translated_path),
        _stat_sig(chapters_path),
        _stat_sig(bible_path),
        _stat_sig(overrides_path) if overrides_path is not None else None,
    ]


def _validate_book_dir(work_dir: Path, slug: str) -> Path:
    """Validate slug format and ensure resolved path stays strictly inside work_dir."""
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise ValueError(f"Invalid book slug: {slug!r}")
    base_resolved = work_dir.resolve()
    book_dir = (work_dir / slug).resolve()
    if not book_dir.is_relative_to(base_resolved) or book_dir == base_resolved:
        raise ValueError(f"Path traversal detected for slug: {slug!r}")
    return book_dir


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text atomically via temporary file and retry-safe os.replace."""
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


def _atomic_write_json_with_bak(path: Path, data: Any) -> None:
    """Create a .bak backup of existing JSON and write updated UTF-8 JSON atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        bak_path = path.with_name(path.name + ".bak")
        shutil.copy2(path, bak_path)
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _load_translated_payload(translated_json_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load translated.json returning (full_payload_dict, sorted_chapters_list)."""
    raw = json.loads(translated_json_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        chapters = [ch for ch in (raw.get("chapters") or []) if isinstance(ch, dict)]
        payload = dict(raw)
    elif isinstance(raw, list):
        chapters = [ch for ch in raw if isinstance(ch, dict)]
        payload = {"metadata": {}, "chapters": chapters}
    else:
        raise ValueError(f"Unsupported translated JSON structure: {translated_json_path}")

    chapters.sort(key=lambda ch: int(ch.get("index", 0)))
    payload["chapters"] = chapters
    if not isinstance(payload.get("metadata"), dict):
        payload["metadata"] = {}
    return payload, chapters


def _load_raw_chapters(chapters_json_path: Path) -> list[dict[str, Any]] | None:
    """Load optional chapters.json list if present."""
    if not chapters_json_path.is_file():
        return None
    raw = json.loads(chapters_json_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("chapters", [])
    elif isinstance(raw, list):
        items = raw
    else:
        return None
    return [ch for ch in items if isinstance(ch, dict)]


def _extract_en_title(translation: str) -> str:
    """Extract English chapter subtitle from opening '## Chapter N: Title' header."""
    for line in (translation or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m = qa_utils.CHAPTER_HEADER_PARTS_RE.match(stripped)
        if m:
            return (m.group(3) or "").strip()
        break
    return ""


def _compute_qa_counts(chapters: list[dict[str, Any]]) -> dict[str, int]:
    """Count chapters across QA statuses."""
    passed_first = sum(1 for ch in chapters if ch.get("qa_status") == "passed_first_try")
    auto_healed = sum(1 for ch in chapters if ch.get("qa_status") == "auto_healed")
    flagged = sum(1 for ch in chapters if ch.get("qa_status") == "flagged")
    return {
        "all": len(chapters),
        "passed_first_try": passed_first,
        "auto_healed": auto_healed,
        "flagged": flagged,
    }


def _build_chapter_summary(ch: dict[str, Any]) -> tuple[dict[str, Any], tuple[str, str, str]]:
    """Build a list_chapters summary dict and pre-lowercased search metadata."""
    idx_int = int(ch.get("index", 0))
    source_title = str(ch.get("source_title", ""))
    tr_text = str(ch.get("translation", ""))
    en_title = _extract_en_title(tr_text)
    qa_issues = ch.get("qa_issues") or []
    tl_notes = ch.get("tl_notes") or []
    summary = {
        "index": idx_int,
        "source_title": source_title,
        "en_title": en_title,
        "hanzi_count": int(ch.get("hanzi_count") or 0),
        "english_word_count": int(ch.get("english_word_count") or 0),
        "completeness_ratio": float(ch.get("completeness_ratio") or 0.0),
        "qa_status": str(ch.get("qa_status") or "unknown"),
        "qa_issues_count": len(qa_issues),
        "retries": int(ch.get("retries") or 0),
        "has_tl_notes": bool(tl_notes),
        "has_escalation": bool(ch.get("escalation")),
    }
    search_meta = (str(idx_int).lower(), source_title.lower(), en_title.lower())
    return summary, search_meta


def _get_cached_translated_book(translated_path: Path) -> dict[str, Any]:
    """Load and cache sorted translated chapters, index map, QA counts, and summaries."""
    try:
        st = translated_path.stat()
    except OSError as exc:
        raise FileNotFoundError(f"Translated JSON not found: {translated_path}") from exc

    sig = (int(st.st_mtime_ns), int(st.st_size))
    cache_key = str(translated_path)
    with _BOOK_CACHE_LOCK:
        cached = _TRANSLATED_BOOK_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            _TRANSLATED_BOOK_CACHE.move_to_end(cache_key)
            return cached[1]

    payload, chapters = _load_translated_payload(translated_path)
    indices: list[int] = []
    pos_by_index: dict[int, int] = {}
    summaries: list[dict[str, Any]] = []
    search_meta: list[tuple[str, str, str]] = []
    for pos, ch in enumerate(chapters):
        idx_int = int(ch.get("index", 0))
        indices.append(idx_int)
        pos_by_index[idx_int] = pos
        summary, s_meta = _build_chapter_summary(ch)
        summaries.append(summary)
        search_meta.append(s_meta)

    entry: dict[str, Any] = {
        "metadata": payload.get("metadata") or {},
        "chapters": chapters,
        "indices": indices,
        "pos_by_index": pos_by_index,
        "qa_counts": _compute_qa_counts(chapters),
        "summaries": summaries,
        "search_meta": search_meta,
    }
    with _BOOK_CACHE_LOCK:
        _TRANSLATED_BOOK_CACHE[cache_key] = (sig, entry)
        _TRANSLATED_BOOK_CACHE.move_to_end(cache_key)
        while len(_TRANSLATED_BOOK_CACHE) > _BOOK_CACHE_MAX_ENTRIES:
            _TRANSLATED_BOOK_CACHE.popitem(last=False)
    return entry


def _get_cached_raw_book(chapters_json_path: Path) -> dict[int, str]:
    """Load and cache raw chapter texts mapped by chapter index."""
    if not chapters_json_path.is_file():
        return {}
    try:
        st = chapters_json_path.stat()
    except OSError:
        return {}

    sig = (int(st.st_mtime_ns), int(st.st_size))
    cache_key = str(chapters_json_path)
    with _BOOK_CACHE_LOCK:
        cached = _RAW_BOOK_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            _RAW_BOOK_CACHE.move_to_end(cache_key)
            return cached[1]

    raw_chapters = _load_raw_chapters(chapters_json_path)
    raw_by_index: dict[int, str] = {}
    if raw_chapters:
        for raw_ch in raw_chapters:
            raw_by_index[int(raw_ch.get("index", -1))] = str(raw_ch.get("text", ""))

    with _BOOK_CACHE_LOCK:
        _RAW_BOOK_CACHE[cache_key] = (sig, raw_by_index)
        _RAW_BOOK_CACHE.move_to_end(cache_key)
        while len(_RAW_BOOK_CACHE) > _BOOK_CACHE_MAX_ENTRIES:
            _RAW_BOOK_CACHE.popitem(last=False)
    return raw_by_index


def invalidate_book_cache(work_dir: Path, slug: str) -> None:
    """Evict cached translated, raw, and audit entries for `slug`."""
    book_dir = _validate_book_dir(work_dir, slug)
    tr_key = str(book_dir / "translated.json")
    raw_key = str(book_dir / "chapters.json")
    with _BOOK_CACHE_LOCK:
        _TRANSLATED_BOOK_CACHE.pop(tr_key, None)
        _RAW_BOOK_CACHE.pop(raw_key, None)
    invalidate_audit_cache(work_dir, slug)


def list_chapters(
    work_dir: Path,
    slug: str,
    *,
    page: int = 1,
    page_size: int = 50,
    status: str | None = None,
    search: str | None = None,
) -> dict[str, Any]:
    """List translated chapters with pagination, QA status filtering, and text search."""
    book_dir = _validate_book_dir(work_dir, slug)
    translated_path = book_dir / "translated.json"
    safe_page = max(1, int(page))
    safe_size = max(1, int(page_size))

    if not translated_path.is_file():
        chapters_path = book_dir / "chapters.json"
        if chapters_path.is_file():
            raw_chapters = _load_raw_chapters(chapters_path)
            raw_summaries = [
                {
                    "index": int(ch.get("index", idx_pos)),
                    "source_title": str(ch.get("title") or ""),
                    "en_title": str(ch.get("title") or f"Chapter {ch.get('index', idx_pos)}"),
                    "hanzi_count": int(ch.get("hanzi_count") or ch.get("source_char_count") or 0),
                    "english_word_count": 0,
                    "completeness_ratio": 0.0,
                    "qa_status": "untranslated",
                    "qa_issues": [],
                    "qa_issue_count": 0,
                }
                for idx_pos, ch in enumerate(raw_chapters, start=1)
                if isinstance(ch, dict)
            ]
            if status and status.strip().lower() not in ("", "all", "untranslated"):
                raw_summaries = []
            if search and search.strip():
                q = search.strip().lower()
                raw_summaries = [
                    s
                    for s in raw_summaries
                    if q in str(s["index"]) or q in s["source_title"].lower()
                ]
            total = len(raw_summaries)
            start = (safe_page - 1) * safe_size
            return {
                "slug": slug,
                "total": total,
                "page": safe_page,
                "page_size": safe_size,
                "counts": {
                    "all": total,
                    "passed_first_try": 0,
                    "auto_healed": 0,
                    "flagged": 0,
                    "untranslated": total,
                },
                "chapters": raw_summaries[start : start + safe_size],
            }
        return {
            "slug": slug,
            "total": 0,
            "page": safe_page,
            "page_size": safe_size,
            "counts": {
                "all": 0,
                "passed_first_try": 0,
                "auto_healed": 0,
                "flagged": 0,
            },
            "chapters": [],
        }

    cached = _get_cached_translated_book(translated_path)
    chapters = cached["chapters"]
    summaries = cached["summaries"]
    search_meta = cached["search_meta"]
    counts = dict(cached["qa_counts"])

    filtered_positions = list(range(len(chapters)))
    if status and status.strip().lower() not in ("", "all"):
        target_status = status.strip()
        filtered_positions = [
            i for i in filtered_positions if summaries[i]["qa_status"] == target_status
        ]

    if search and search.strip():
        q = search.strip().lower()
        matched: list[int] = []
        for i in filtered_positions:
            idx_lower, src_lower, en_lower = search_meta[i]
            if q in idx_lower or q in src_lower or q in en_lower:
                matched.append(i)
            elif q in str(chapters[i].get("translation", "")).lower():
                matched.append(i)
        filtered_positions = matched

    total = len(filtered_positions)
    start = (safe_page - 1) * safe_size
    page_positions = filtered_positions[start : start + safe_size]

    return {
        "slug": slug,
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "counts": counts,
        "chapters": [dict(summaries[i]) for i in page_positions],
    }


def get_chapter(work_dir: Path, slug: str, index: int) -> dict[str, Any]:
    """Fetch full bilingual chapter detail including raw Chinese text, translation, QA, and context."""
    book_dir = _validate_book_dir(work_dir, slug)
    translated_path = book_dir / "translated.json"
    if not translated_path.is_file():
        raise FileNotFoundError(f"Translated JSON not found: {translated_path}")

    cached = _get_cached_translated_book(translated_path)
    chapters = cached["chapters"]
    indices = cached["indices"]
    pos_by_index = cached["pos_by_index"]
    idx_int = int(index)

    pos = pos_by_index.get(idx_int)
    if pos is None:
        raise KeyError(f"Chapter {idx_int} not found in {translated_path}")

    ch = chapters[pos]
    prev_index = indices[pos - 1] if pos > 0 else None
    next_index = indices[pos + 1] if pos + 1 < len(indices) else None

    raw_by_index = _get_cached_raw_book(book_dir / "chapters.json")
    raw_text = raw_by_index.get(idx_int, "")

    return {
        "slug": slug,
        "index": idx_int,
        "total_chapters": len(chapters),
        "prev_index": prev_index,
        "next_index": next_index,
        "source_title": str(ch.get("source_title", "")),
        "raw_text": raw_text,
        "translation": str(ch.get("translation", "")),
        "tl_notes": list(ch.get("tl_notes") or []),
        "hanzi_count": int(ch.get("hanzi_count") or 0),
        "english_word_count": int(ch.get("english_word_count") or 0),
        "completeness_ratio": float(ch.get("completeness_ratio") or 0.0),
        "qa_status": str(ch.get("qa_status") or "unknown"),
        "qa_issues": list(ch.get("qa_issues") or []),
        "initial_qa_issues": list(ch.get("initial_qa_issues") or []),
        "retries": int(ch.get("retries") or 0),
        "matched_context": dict(ch.get("matched_context") or {}),
        "escalation": ch.get("escalation"),
    }


_READER_WRITE_LOCK = threading.RLock()


def update_chapter_translation(
    work_dir: Path,
    slug: str,
    index: int,
    translation: str,
    tl_notes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Sanitize edited chapter translation, recompute QA metrics, save translated.json (.bak) + translated.md."""
    with _READER_WRITE_LOCK:
        return _update_chapter_translation_locked(
            work_dir, slug, index, translation, tl_notes=tl_notes
        )


def _update_chapter_translation_locked(
    work_dir: Path,
    slug: str,
    index: int,
    translation: str,
    tl_notes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    book_dir = _validate_book_dir(work_dir, slug)
    translated_path = book_dir / "translated.json"
    if not translated_path.is_file():
        raise FileNotFoundError(f"Translated JSON not found: {translated_path}")

    payload, chapters = _load_translated_payload(translated_path)
    idx_int = int(index)
    target_pos = next(
        (i for i, ch in enumerate(chapters) if int(ch.get("index", 0)) == idx_int), None
    )
    if target_pos is None:
        raise KeyError(f"Chapter {idx_int} not found in {translated_path}")

    ch = dict(chapters[target_pos])
    source_title = str(ch.get("source_title", ""))

    raw_by_index = _get_cached_raw_book(book_dir / "chapters.json")
    raw_text: str | None = raw_by_index.get(idx_int)

    hanzi_count = int(ch.get("hanzi_count") or 0)
    if hanzi_count <= 0 and raw_text is not None:
        hanzi_count = len(qa_utils.HANZI_RE.findall(raw_text))

    sanitized = qa_utils.sanitize_chapter_markdown(
        translation,
        idx_int,
        source_title,
        raw_text=raw_text,
        hanzi_count=hanzi_count,
    )
    word_count, ratio = qa_utils.compute_body_words_and_ratio(sanitized, hanzi_count)
    qa_issues = qa_utils.detect_critical_defects(
        sanitized,
        hanzi_count,
        raw_text=raw_text,
        ratio_override=ratio,
    )

    prev_status = str(ch.get("qa_status") or "")
    retries = int(ch.get("retries") or 0)
    if qa_issues:
        new_status = "flagged"
    elif retries > 0 or prev_status in ("auto_healed", "flagged"):
        new_status = "auto_healed"
    else:
        new_status = "passed_first_try"

    ch["hanzi_count"] = hanzi_count
    ch["translation"] = sanitized
    ch["english_word_count"] = word_count
    ch["completeness_ratio"] = ratio
    ch["qa_issues"] = qa_issues
    ch["qa_status"] = new_status
    if tl_notes is not None:
        ch["tl_notes"] = list(tl_notes)

    chapters[target_pos] = ch
    counts = _compute_qa_counts(chapters)
    qa_summary = {
        "passed_first_try": counts["passed_first_try"],
        "auto_healed": counts["auto_healed"],
        "flagged": counts["flagged"],
    }
    payload["chapters"] = chapters
    payload["metadata"]["total_chapters"] = len(chapters)
    payload["metadata"]["qa_summary"] = qa_summary

    _atomic_write_json_with_bak(translated_path, payload)
    invalidate_book_cache(work_dir, slug)

    md_content = (
        "\n\n---\n\n".join(str(item.get("translation", "")) for item in chapters) + "\n"
        if chapters
        else ""
    )
    _atomic_write_text(book_dir / "translated.md", md_content)

    return {
        "saved": True,
        "chapter": ch,
        "qa_summary": qa_summary,
    }


def run_book_audit(
    work_dir: Path, slug: str, *, force_refresh: bool = False
) -> dict[str, Any]:
    """Run 05_audit.audit_translations and format_audit_report with mtime/size caching."""
    book_dir = _validate_book_dir(work_dir, slug)
    translated_path = book_dir / "translated.json"
    if not translated_path.is_file():
        raise FileNotFoundError(f"Translated JSON not found: {translated_path}")

    chapters_path = book_dir / "chapters.json"
    bible_path = book_dir / "story_bible.json"
    overrides_path = book_dir / AUDIT_OVERRIDES_FILENAME
    fp = _audit_fingerprint(translated_path, chapters_path, bible_path, overrides_path)
    fp_tuple = tuple(tuple(x) if isinstance(x, list) else x for x in fp)
    cache_key = str(book_dir)
    cache_path = book_dir / AUDIT_CACHE_FILENAME

    if not force_refresh:
        with _AUDIT_CACHE_LOCK:
            mem_entry = _AUDIT_MEM_CACHE.get(cache_key)
            if mem_entry is not None and mem_entry[0] == fp_tuple:
                return mem_entry[1]
        if cache_path.is_file():
            try:
                cached_doc = json.loads(cache_path.read_text(encoding="utf-8"))
                if (
                    isinstance(cached_doc, dict)
                    and cached_doc.get("fingerprint") == fp
                    and isinstance(cached_doc.get("result"), dict)
                ):
                    result = cached_doc["result"]
                    with _AUDIT_CACHE_LOCK:
                        _AUDIT_MEM_CACHE[cache_key] = (fp_tuple, result)
                    return result
            except (OSError, json.JSONDecodeError):
                pass

    translated_data, chapters = _load_translated_payload(translated_path)
    raw_chapters = _load_raw_chapters(chapters_path)
    bible = (
        json.loads(bible_path.read_text(encoding="utf-8"))
        if bible_path.is_file()
        else None
    )

    audit_mod = importlib.import_module("05_audit")
    all_ov = audit_mod.load_all_audit_overrides(book_dir)
    report = audit_mod.audit_translations(
        translated_data,
        raw_chapters=raw_chapters,
        bible=bible,
        accepted_hanzi_chapters=all_ov["hanzi"],
        accepted_truncated_chapters=all_ov["truncated"],
    )
    translated_by_index = {
        int(ch["index"]): ch for ch in chapters if "index" in ch
    }
    raw_by_index = (
        {int(ch["index"]): ch for ch in raw_chapters if "index" in ch}
        if raw_chapters
        else None
    )
    report_text = audit_mod.format_audit_report(
        report,
        translated_by_index=translated_by_index,
        raw_by_index=raw_by_index,
    )
    result = {
        "slug": slug,
        "report": report,
        "report_text": report_text,
        "overrides": {
            "accepted_hanzi_chapters": sorted(all_ov["hanzi"]),
            "accepted_truncated_chapters": sorted(all_ov["truncated"]),
        },
    }
    with _AUDIT_CACHE_LOCK:
        _AUDIT_MEM_CACHE[cache_key] = (fp_tuple, result)
    try:
        tmp_cache = cache_path.with_name(f".{cache_path.name}.tmp.{uuid.uuid4().hex[:6]}")
        tmp_cache.write_text(
            json.dumps({"fingerprint": fp, "result": result}, ensure_ascii=False),
            encoding="utf-8",
        )
        app_paths.replace_file_with_retry(tmp_cache, cache_path)
    except OSError:
        pass
    _sync_audit_to_factory_state(work_dir, slug, report)
    return result


def _sync_audit_to_factory_state(work_dir: Path, slug: str, report: dict[str, Any]) -> None:
    """Persist refreshed audit verdict and status into `work/factory_state.json` when changed."""
    state_path = Path(work_dir) / "factory_state.json"
    if not state_path.is_file():
        return
    has_critical = bool(report.get("has_critical"))
    critical_count = (
        len(report.get("hanzi_leak_chapters") or [])
        + len(report.get("refusal_hits") or [])
        + len(report.get("ai_chatter_hits") or [])
        + len(report.get("missing_header_chapters") or [])
        + len(report.get("low_ratio_chapters") or [])
        + len(report.get("paragraph_deficit_chapters") or [])
        + len(report.get("truncated_endings") or [])
    )
    new_audit_status = "FAIL" if has_critical else "PASS"
    try:
        state_doc = json.loads(state_path.read_text(encoding="utf-8"))
        books_map = state_doc.get("books") if isinstance(state_doc, dict) else None
        if not (isinstance(books_map, dict) and isinstance(books_map.get(slug), dict)):
            return
        book_rec = books_map[slug]
        audit_entry = book_rec.get("audit")
        if not isinstance(audit_entry, dict):
            audit_entry = {}
            book_rec["audit"] = audit_entry

        changed = (
            audit_entry.get("status") != new_audit_status
            or int(audit_entry.get("critical_issues") or 0) != critical_count
        )
        audit_entry["status"] = new_audit_status
        audit_entry["critical_issues"] = critical_count

        cur_status = str(book_rec.get("status") or "").upper()
        if not has_critical and cur_status == "FAILED":
            book_rec["status"] = "COMPLETED"
            book_rec["error"] = ""
            changed = True
        elif has_critical and cur_status == "COMPLETED":
            book_rec["status"] = "FAILED"
            changed = True

        if changed:
            _atomic_write_text(
                state_path,
                json.dumps(state_doc, ensure_ascii=False, indent=2) + "\n",
            )
    except (OSError, json.JSONDecodeError):
        pass


def invalidate_audit_cache(work_dir: Path, slug: str) -> None:
    """Evict the in-memory audit cache entry for `slug` if present."""
    key = str(_validate_book_dir(work_dir, slug))
    with _AUDIT_CACHE_LOCK:
        _AUDIT_MEM_CACHE.pop(key, None)


def set_audit_overrides_bulk(
    work_dir: Path,
    slug: str,
    chapter_indices: Iterable[int],
    accepted: bool,
    *,
    kind: str = "hanzi",
    reason: str = "",
) -> dict[str, Any]:
    """Accept or undo per-chapter audit overrides (`hanzi` or `truncated`) in bulk."""
    clean_kind = str(kind or "hanzi").strip().lower()
    if clean_kind not in ("hanzi", "truncated"):
        raise ValueError("kind must be 'hanzi' or 'truncated'.")
    book_dir = _validate_book_dir(work_dir, slug)

    cleaned_indices: list[int] = []
    seen_indices: set[int] = set()
    for raw_idx in chapter_indices:
        if isinstance(raw_idx, bool):
            raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")
        try:
            idx_int = int(raw_idx)
        except (TypeError, ValueError) as exc:
            raise ValueError("chapter_indices must be a non-empty list of integers >= 1.") from exc
        if idx_int < 1:
            raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")
        if idx_int not in seen_indices:
            seen_indices.add(idx_int)
            cleaned_indices.append(idx_int)
    if not cleaned_indices:
        raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")

    overrides_path = book_dir / AUDIT_OVERRIDES_FILENAME
    existing_notes: dict[str, str] = {}
    sets_by_kind: dict[str, set[int]] = {"hanzi": set(), "truncated": set()}
    if overrides_path.is_file():
        try:
            raw = json.loads(overrides_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for dest_key, field in (
                    ("hanzi", "accepted_hanzi_chapters"),
                    ("truncated", "accepted_truncated_chapters"),
                ):
                    for item in raw.get(field) or []:
                        try:
                            val = int(item)
                            if val > 0:
                                sets_by_kind[dest_key].add(val)
                        except (TypeError, ValueError):
                            continue
                raw_notes = raw.get("notes")
                if isinstance(raw_notes, dict):
                    existing_notes = {
                        str(k): str(v) for k, v in raw_notes.items() if str(k).strip()
                    }
        except (OSError, json.JSONDecodeError):
            pass

    default_reason = "intentional_ending" if clean_kind == "truncated" else "wordplay"
    clean_reason = str(reason or default_reason).strip() or default_reason
    for idx_int in sorted(cleaned_indices):
        note_key = str(idx_int) if clean_kind == "hanzi" else f"truncated:{idx_int}"
        if accepted:
            sets_by_kind[clean_kind].add(idx_int)
            existing_notes[note_key] = clean_reason
        else:
            sets_by_kind[clean_kind].discard(idx_int)
            existing_notes.pop(note_key, None)

    overrides_payload = {
        "version": 1,
        "accepted_hanzi_chapters": sorted(sets_by_kind["hanzi"]),
        "accepted_truncated_chapters": sorted(sets_by_kind["truncated"]),
        "notes": existing_notes,
    }
    _atomic_write_text(
        overrides_path, json.dumps(overrides_payload, ensure_ascii=False, indent=2) + "\n"
    )

    return run_book_audit(work_dir, slug, force_refresh=True)


def set_audit_override(
    work_dir: Path,
    slug: str,
    chapter_index: int,
    accepted: bool,
    *,
    kind: str = "hanzi",
    reason: str = "",
) -> dict[str, Any]:
    """Accept or undo a per-chapter audit override (`hanzi` or `truncated`) and refresh audit."""
    idx_int = int(chapter_index)
    if idx_int < 1:
        raise ValueError("chapter_index must be >= 1.")
    return set_audit_overrides_bulk(
        work_dir,
        slug,
        [idx_int],
        accepted,
        kind=kind,
        reason=reason,
    )


def set_hanzi_override(
    work_dir: Path,
    slug: str,
    chapter_index: int,
    accepted: bool,
    *,
    reason: str = "wordplay",
) -> dict[str, Any]:
    """Accept or undo a per-chapter Hanzi wordplay override and refresh audit + factory state."""
    return set_audit_override(
        work_dir,
        slug,
        chapter_index,
        accepted,
        kind="hanzi",
        reason=reason,
    )
