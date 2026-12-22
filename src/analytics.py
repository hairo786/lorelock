"""Workspace analytics, character co-occurrence heatmaps, and global search for LoreLock."""

from __future__ import annotations

import csv
import io
import json
import re
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
CHAPTER_HEADER_PARTS_RE = re.compile(
    r"^(##\s+Chapter\s+(\d+))(?:\s*[:：—–\-]\s*(.*)|\s*)$",
    re.IGNORECASE,
)

VALID_SEARCH_SCOPES = ("all", "bible", "translations", "raw")
FAILED_BOOK_STATUSES = ("FAILED", "PASS1_QA_FAILED")

ANALYTICS_CSV_FIELDS = (
    "slug",
    "title",
    "zh_title",
    "genre",
    "status",
    "chapters_count",
    "english_words",
    "pass_rate_pct",
    "audit_status",
    "pass1_usd",
    "pass2_usd",
    "total_usd",
    "cost_per_100k_words",
    "cost_per_chapter",
)

_MAX_CACHE_ENTRIES = 64
_CACHE_LOCK = threading.RLock()
_CHAR_ANALYTICS_CACHE: dict[
    tuple[str, int, int, str, int, int, int],
    tuple[int, list[dict[str, Any]], list[frozenset[int]]],
] = {}
_TRANSLATED_METRICS_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_CHAPTERS_COUNT_CACHE: dict[str, tuple[int, int, int]] = {}


def _validate_slug(slug: str) -> str:
    """Validate and return a safe book slug matching `^[a-z0-9][a-z0-9_-]{0,63}$`."""
    if not isinstance(slug, str):
        raise ValueError("Slug must be a string.")
    cleaned = slug.strip()
    if not SLUG_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid slug {slug!r}: must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
        )
    return cleaned


def _resolve_contained(base_dir: Path, *parts: str) -> Path:
    """Resolve `base_dir / parts` and verify it stays strictly inside `base_dir`."""
    base_resolved = base_dir.resolve()
    candidate = base_resolved.joinpath(*parts).resolve()
    if candidate == base_resolved or not candidate.is_relative_to(base_resolved):
        raise ValueError(
            f"Resolved path {candidate} escapes allowed directory {base_resolved}."
        )
    return candidate


def _read_json_utf8(path: Path) -> Any:
    """Read and parse a UTF-8 JSON file."""
    return json.loads(path.read_text(encoding="utf-8"))


def _safe_int(value: Any, default: int = 0) -> int:
    """Convert a value to int safely, returning `default` on failure."""
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Convert a value to float safely, returning `default` on failure."""
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _extract_en_chapter_title(translation: str) -> str:
    """Extract subtitle from an opening `## Chapter N: Title` markdown heading."""
    for line in (translation or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = CHAPTER_HEADER_PARTS_RE.match(stripped)
        if match:
            return (match.group(3) or "").strip()
        break
    return ""


def _load_catalog(root_dir: Path) -> dict[str, dict[str, str]]:
    """Load `catalog.json` indexed by validated slug."""
    catalog_path = root_dir / "catalog.json"
    if not catalog_path.is_file():
        return {}
    try:
        raw = _read_json_utf8(catalog_path)
    except (OSError, json.JSONDecodeError):
        return {}

    items = raw.get("books", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return {}

    by_slug: dict[str, dict[str, str]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug", "")).strip()
        if not SLUG_RE.fullmatch(slug):
            continue
        by_slug[slug] = {
            "slug": slug,
            "zh_title": str(item.get("zh_title", "")).strip(),
            "en_title": str(item.get("en_title", "")).strip(),
            "author": str(item.get("author", "")).strip(),
            "genre": str(item.get("genre", "")).strip(),
            "book_id": str(item.get("book_id", "")).strip(),
        }
    return by_slug


def _load_factory_state(work_dir: Path) -> dict[str, Any]:
    """Load `work/factory_state.json` safely."""
    state_path = work_dir / "factory_state.json"
    if not state_path.is_file():
        return {"books": {}}
    try:
        data = _read_json_utf8(state_path)
    except (OSError, json.JSONDecodeError):
        return {"books": {}}
    if not isinstance(data, dict):
        return {"books": {}}
    if not isinstance(data.get("books"), dict):
        data["books"] = {}
    return data


def _collect_slugs(
    root_dir: Path,
    catalog_by_slug: dict[str, dict[str, str]],
    state_books: dict[str, Any],
) -> list[str]:
    """Collect sorted valid slugs across catalog, factory state, raw/, work/, and library/."""
    slugs: set[str] = set(catalog_by_slug.keys())

    for key in state_books:
        if isinstance(key, str) and SLUG_RE.fullmatch(key):
            slugs.add(key)

    for folder in (root_dir / "raw", root_dir / "work"):
        if folder.is_dir():
            for child in folder.iterdir():
                if child.is_dir() and SLUG_RE.fullmatch(child.name):
                    slugs.add(child.name)

    library_dir = root_dir / "library"
    if library_dir.is_dir():
        for child in library_dir.iterdir():
            if (
                child.is_file()
                and child.suffix.lower() == ".epub"
                and SLUG_RE.fullmatch(child.stem)
            ):
                slugs.add(child.stem)

    return sorted(slugs)


def _cached_chapters_count(chapters_path: Path) -> int:
    """Return cached chapter count from `chapters.json` keyed by `(path, mtime_ns, size)`."""
    if not chapters_path.is_file():
        return 0
    try:
        st = chapters_path.stat()
    except OSError:
        return 0

    key = str(chapters_path)
    with _CACHE_LOCK:
        cached = _CHAPTERS_COUNT_CACHE.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]

    try:
        raw = _read_json_utf8(chapters_path)
    except (OSError, json.JSONDecodeError):
        return 0

    items = raw.get("chapters", []) if isinstance(raw, dict) else raw
    count = len(items) if isinstance(items, list) else 0
    with _CACHE_LOCK:
        if len(_CHAPTERS_COUNT_CACHE) >= _MAX_CACHE_ENTRIES:
            _CHAPTERS_COUNT_CACHE.clear()
        _CHAPTERS_COUNT_CACHE[key] = (st.st_mtime_ns, st.st_size, count)
    return count


def _count_translation_words(chapter: dict[str, Any]) -> int:
    """Return English word count for a translated chapter dict."""
    explicit = _safe_int(
        chapter.get("english_word_count") or chapter.get("word_count"), 0
    )
    if explicit > 0:
        return explicit
    text = str(chapter.get("translation", "") or "")
    if not text.strip():
        return 0
    lines = text.splitlines()
    body = (
        "\n".join(lines[1:])
        if lines and lines[0].lstrip().startswith("## ")
        else text
    )
    return len(WORD_RE.findall(body))


def _cached_translated_metrics(translated_path: Path) -> dict[str, Any] | None:
    """Scan and cache word, chapter, QA, and cost metrics from `translated.json`."""
    if not translated_path.is_file():
        return None
    try:
        st = translated_path.stat()
    except OSError:
        return None

    key = str(translated_path)
    with _CACHE_LOCK:
        cached = _TRANSLATED_METRICS_CACHE.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return dict(cached[2])

    try:
        raw = _read_json_utf8(translated_path)
    except (OSError, json.JSONDecodeError):
        return None

    if isinstance(raw, dict):
        chapters = [ch for ch in (raw.get("chapters") or []) if isinstance(ch, dict)]
        meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    elif isinstance(raw, list):
        chapters = [ch for ch in raw if isinstance(ch, dict)]
        meta = {}
    else:
        return None

    words = sum(_count_translation_words(ch) for ch in chapters)
    qa_meta = meta.get("qa_summary") if isinstance(meta.get("qa_summary"), dict) else {}
    if qa_meta:
        passed_first = _safe_int(qa_meta.get("passed_first_try"), 0)
        auto_healed = _safe_int(qa_meta.get("auto_healed"), 0)
        flagged = _safe_int(qa_meta.get("flagged"), 0)
    else:
        passed_first = sum(
            1 for ch in chapters if ch.get("qa_status") == "passed_first_try"
        )
        auto_healed = sum(
            1 for ch in chapters if ch.get("qa_status") == "auto_healed"
        )
        flagged = sum(1 for ch in chapters if ch.get("qa_status") == "flagged")

    metrics = {
        "chapters_count": len(chapters),
        "english_words": words,
        "qa_summary": {
            "passed_first_try": passed_first,
            "auto_healed": auto_healed,
            "flagged": flagged,
        },
        "estimated_cost_usd": _safe_float(meta.get("estimated_cost_usd"), 0.0),
    }

    with _CACHE_LOCK:
        if len(_TRANSLATED_METRICS_CACHE) >= _MAX_CACHE_ENTRIES:
            _TRANSLATED_METRICS_CACHE.clear()
        _TRANSLATED_METRICS_CACHE[key] = (st.st_mtime_ns, st.st_size, metrics)
    return dict(metrics)


def _derive_book_status(root_dir: Path, work_book_dir: Path, slug: str) -> str:
    """Infer book status from on-disk artifacts when absent from `factory_state.json`."""
    has_translated = (work_book_dir / "translated.json").is_file()
    has_epub = (root_dir / "library" / f"{slug}.epub").is_file() or (
        work_book_dir / f"{slug}.epub"
    ).is_file()
    if has_epub and has_translated:
        return "COMPLETED"
    if has_translated:
        return "PASS2_DONE"
    if (work_book_dir / "story_bible.json").is_file():
        return "PASS1_DONE"
    if (work_book_dir / "chapters.json").is_file():
        return "INGESTED"
    raw_book_dir = _resolve_contained(root_dir / "raw", slug)
    if raw_book_dir.is_dir() and any(
        p.is_file() and p.suffix.lower() == ".txt" for p in raw_book_dir.iterdir()
    ):
        return "QUEUED"
    return "CATALOGED"


def get_factory_analytics(
    root_dir: Path,
    *,
    allowed_slugs: set[str] | None = None,
) -> dict[str, Any]:
    """Compute factory-wide book, QA, cost, and per-genre analytics."""
    root = Path(root_dir).resolve()
    work_root = root / "work"

    catalog_by_slug = _load_catalog(root)
    state = _load_factory_state(work_root)
    state_books = state.get("books") if isinstance(state.get("books"), dict) else {}
    slugs = _collect_slugs(root, catalog_by_slug, state_books)
    if allowed_slugs is not None:
        slugs = [s for s in slugs if s in allowed_slugs]

    books_out: list[dict[str, Any]] = []
    qa_totals = {"passed_first_try": 0, "auto_healed": 0, "flagged": 0}
    genre_acc: dict[str, dict[str, Any]] = {}

    for slug in slugs:
        cat = catalog_by_slug.get(slug, {})
        rec = state_books.get(slug) if isinstance(state_books.get(slug), dict) else {}
        rec_meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}

        work_book_dir = _resolve_contained(work_root, slug)
        translated_path = _resolve_contained(work_book_dir, "translated.json")
        chapters_path = _resolve_contained(work_book_dir, "chapters.json")

        zh_title = (
            cat.get("zh_title") or str(rec_meta.get("zh_title", "")).strip() or slug
        )
        title = (
            cat.get("en_title")
            or str(rec_meta.get("en_title", "")).strip()
            or zh_title
        )
        genre = cat.get("genre") or str(rec_meta.get("genre", "")).strip() or "Unknown"

        status = str(rec.get("status", "")).strip()
        if not status:
            status = _derive_book_status(root, work_book_dir, slug)

        chapters_count = _safe_int(rec.get("chapters_count"), 0)
        english_words = _safe_int(rec.get("english_words"), 0)

        pass2_qa = rec.get("pass2_qa") if isinstance(rec.get("pass2_qa"), dict) else {}
        qa_sum = (
            pass2_qa.get("qa_summary")
            if isinstance(pass2_qa.get("qa_summary"), dict)
            else {}
        )

        translated_metrics: dict[str, Any] | None = None
        if (english_words == 0 or not qa_sum) and translated_path.is_file():
            translated_metrics = _cached_translated_metrics(translated_path)

        if english_words == 0 and isinstance(translated_metrics, dict):
            english_words = _safe_int(translated_metrics.get("english_words"), 0)
            if chapters_count <= 0:
                chapters_count = _safe_int(translated_metrics.get("chapters_count"), 0)
            disk_qa = translated_metrics.get("qa_summary") or {}
            if any(_safe_int(disk_qa.get(k), 0) > 0 for k in qa_totals):
                qa_sum = disk_qa

        if not qa_sum and isinstance(translated_metrics, dict):
            qa_sum = translated_metrics.get("qa_summary") or {}

        if chapters_count <= 0 and chapters_path.is_file():
            chapters_count = _cached_chapters_count(chapters_path)

        passed_first = _safe_int(qa_sum.get("passed_first_try"), 0)
        auto_healed = _safe_int(qa_sum.get("auto_healed"), 0)
        flagged = _safe_int(qa_sum.get("flagged"), 0)
        qa_totals["passed_first_try"] += passed_first
        qa_totals["auto_healed"] += auto_healed
        qa_totals["flagged"] += flagged

        assessed = passed_first + auto_healed + flagged
        if assessed > 0:
            pass_rate_pct = round(((passed_first + auto_healed) / assessed) * 100.0, 2)
        else:
            pass_rate_pct = round(_safe_float(pass2_qa.get("pass_rate_pct"), 0.0), 2)

        audit_rec = rec.get("audit") if isinstance(rec.get("audit"), dict) else {}
        audit_status = str(audit_rec.get("status") or "").strip().upper() or "N/A"

        costs = rec.get("costs") if isinstance(rec.get("costs"), dict) else {}
        pass1_usd = round(_safe_float(costs.get("pass1_usd"), 0.0), 6)
        pass2_usd = round(_safe_float(costs.get("pass2_usd"), 0.0), 6)
        if pass2_usd == 0.0 and isinstance(translated_metrics, dict):
            pass2_usd = round(
                _safe_float(translated_metrics.get("estimated_cost_usd"), 0.0), 6
            )
        total_usd = round(_safe_float(costs.get("total_usd"), 0.0), 6)
        if total_usd == 0.0 and (pass1_usd > 0.0 or pass2_usd > 0.0):
            total_usd = round(pass1_usd + pass2_usd, 6)

        cost_per_100k_words = (
            round((total_usd / english_words) * 100_000.0, 4)
            if english_words > 0
            else 0.0
        )
        cost_per_chapter = (
            round(total_usd / chapters_count, 4) if chapters_count > 0 else 0.0
        )

        books_out.append(
            {
                "slug": slug,
                "title": title,
                "zh_title": zh_title,
                "genre": genre,
                "status": status,
                "chapters_count": chapters_count,
                "english_words": english_words,
                "pass_rate_pct": pass_rate_pct,
                "audit_status": audit_status,
                "pass1_usd": pass1_usd,
                "pass2_usd": pass2_usd,
                "total_usd": total_usd,
                "cost_per_100k_words": cost_per_100k_words,
                "cost_per_chapter": cost_per_chapter,
            }
        )

        g_entry = genre_acc.setdefault(
            genre,
            {
                "genre": genre,
                "books": 0,
                "chapters": 0,
                "english_words": 0,
                "total_usd": 0.0,
                "_pass_rates": [],
            },
        )
        g_entry["books"] += 1
        g_entry["chapters"] += chapters_count
        g_entry["english_words"] += english_words
        g_entry["total_usd"] = round(g_entry["total_usd"] + total_usd, 6)
        if assessed > 0:
            g_entry["_pass_rates"].append(pass_rate_pct)

    books_out.sort(key=lambda b: b["slug"])

    by_genre: list[dict[str, Any]] = []
    for g_entry in genre_acc.values():
        rates = g_entry.pop("_pass_rates")
        avg_pass_rate = round(sum(rates) / len(rates), 2) if rates else 0.0
        g_entry["avg_pass_rate"] = avg_pass_rate
        by_genre.append(g_entry)
    by_genre.sort(
        key=lambda g: (-g["total_usd"], -g["english_words"], g["genre"].lower())
    )

    total_books = len(books_out)
    completed = sum(1 for b in books_out if b["status"] == "COMPLETED")
    failed = sum(1 for b in books_out if b["status"] in FAILED_BOOK_STATUSES)
    other = total_books - completed - failed
    total_chapters = sum(b["chapters_count"] for b in books_out)
    total_english_words = sum(b["english_words"] for b in books_out)
    pass1_total_usd = round(sum(b["pass1_usd"] for b in books_out), 6)
    pass2_total_usd = round(sum(b["pass2_usd"] for b in books_out), 6)
    total_spend_usd = round(sum(b["total_usd"] for b in books_out), 6)

    avg_cost_per_100k_words = (
        round((total_spend_usd / total_english_words) * 100_000.0, 4)
        if total_english_words > 0
        else 0.0
    )
    avg_cost_per_chapter = (
        round(total_spend_usd / total_chapters, 4) if total_chapters > 0 else 0.0
    )
    audit_pass_count = sum(1 for b in books_out if b["audit_status"] == "PASS")
    audit_fail_count = sum(1 for b in books_out if b["audit_status"] == "FAIL")

    return {
        "totals": {
            "books": total_books,
            "completed": completed,
            "failed": failed,
            "other": other,
            "total_chapters": total_chapters,
            "total_english_words": total_english_words,
            "total_spend_usd": total_spend_usd,
            "pass1_usd": pass1_total_usd,
            "pass2_usd": pass2_total_usd,
            "avg_cost_per_100k_words": avg_cost_per_100k_words,
            "avg_cost_per_chapter": avg_cost_per_chapter,
            "audit_pass_count": audit_pass_count,
            "audit_fail_count": audit_fail_count,
        },
        "qa_distribution": qa_totals,
        "by_genre": by_genre,
        "books": books_out,
    }


def _neutralize_csv_cell(value: Any) -> Any:
    """Prefix leading spreadsheet formula trigger characters to prevent CSV formula injection."""
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return value


def export_analytics_csv(
    root_dir: Path,
    *,
    allowed_slugs: set[str] | None = None,
) -> str:
    """Render per-book analytics from `get_factory_analytics` as an RFC 4180 CSV string."""
    analytics = get_factory_analytics(root_dir, allowed_slugs=allowed_slugs)
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(
        buf,
        fieldnames=list(ANALYTICS_CSV_FIELDS),
        extrasaction="ignore",
        lineterminator="\r\n",
    )
    writer.writeheader()
    safe_rows = [
        {k: _neutralize_csv_cell(v) for k, v in row.items()}
        for row in analytics["books"]
    ]
    writer.writerows(safe_rows)
    return buf.getvalue()


def _load_chapters_list(chapters_path: Path) -> list[dict[str, Any]]:
    """Load and index-sort chapter records from `chapters.json`."""
    raw = _read_json_utf8(chapters_path)
    items = raw.get("chapters", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    chapters = [ch for ch in items if isinstance(ch, dict)]
    chapters.sort(
        key=lambda ch: _safe_int(ch.get("index"), 0)
    )
    return chapters


def get_book_character_analytics(
    work_dir: Path, slug: str, *, bins: int = 20, top_n: int = 20
) -> dict[str, Any]:
    """Compute character mention counts, progression heatmaps, and co-occurrence edges."""
    valid_slug = _validate_slug(slug)
    work_root = Path(work_dir).resolve()
    book_dir = _resolve_contained(work_root, valid_slug)

    bible_path = _resolve_contained(book_dir, "story_bible.json")
    chapters_path = _resolve_contained(book_dir, "chapters.json")

    if not bible_path.is_file():
        raise FileNotFoundError(f"Story Bible not found for slug {valid_slug!r}: {bible_path}")
    if not chapters_path.is_file():
        raise FileNotFoundError(f"Chapters JSON not found for slug {valid_slug!r}: {chapters_path}")

    safe_bins = max(1, min(50, int(bins)))
    safe_top_n = max(1, int(top_n))

    bible_stat = bible_path.stat()
    chapters_stat = chapters_path.stat()
    cache_key = (
        str(bible_path),
        bible_stat.st_mtime_ns,
        bible_stat.st_size,
        str(chapters_path),
        chapters_stat.st_mtime_ns,
        chapters_stat.st_size,
        safe_bins,
    )

    cached_entry: tuple[int, list[dict[str, Any]], list[frozenset[int]]] | None = None
    with _CACHE_LOCK:
        cached_entry = _CHAR_ANALYTICS_CACHE.get(cache_key)

    if cached_entry is None:
        bible = _read_json_utf8(bible_path)
        if not isinstance(bible, dict):
            bible = {}
        chapters = _load_chapters_list(chapters_path)
        chapters_total = len(chapters)

        raw_chars = bible.get("characters") or []
        char_defs: list[dict[str, Any]] = []
        term_to_indices: dict[str, list[int]] = defaultdict(list)

        for entry in raw_chars:
            if not isinstance(entry, dict):
                continue
            zh = str(entry.get("zh", "")).strip()
            en = str(entry.get("en", "")).strip()
            if not zh and not en:
                continue
            aliases = [
                str(a).strip()
                for a in (entry.get("aliases") or [])
                if isinstance(a, str) and a.strip()
            ]
            idx = len(char_defs)
            char_defs.append(
                {
                    "zh": zh,
                    "en": en or zh,
                    "role": str(entry.get("role", "")).strip(),
                    "gender": str(entry.get("gender", "unknown")).strip() or "unknown",
                    "aliases": aliases,
                }
            )
            seen_terms: set[str] = set()
            for term in (zh, *aliases):
                if term and term not in seen_terms:
                    seen_terms.add(term)
                    term_to_indices[term].append(idx)

        num_chars = len(char_defs)
        mentions = [0] * num_chars
        first_chapter: list[int | None] = [None] * num_chars
        last_chapter: list[int | None] = [None] * num_chars
        heatmaps = [[0] * safe_bins for _ in range(num_chars)]
        chapter_sets: list[set[int]] = [set() for _ in range(num_chars)]

        if term_to_indices and chapters_total > 0:
            sorted_terms = sorted(term_to_indices.keys(), key=len, reverse=True)
            pattern = re.compile("|".join(re.escape(t) for t in sorted_terms))

            for pos, ch in enumerate(chapters):
                ch_index = _safe_int(ch.get("index"), pos + 1)
                text = str(ch.get("text", "") or "")
                if not text:
                    continue
                bin_idx = min(safe_bins - 1, (pos * safe_bins) // chapters_total)
                ch_counts: dict[int, int] = {}

                for match in pattern.finditer(text):
                    for char_idx in term_to_indices[match.group(0)]:
                        ch_counts[char_idx] = ch_counts.get(char_idx, 0) + 1

                for char_idx, count in ch_counts.items():
                    mentions[char_idx] += count
                    heatmaps[char_idx][bin_idx] += count
                    chapter_sets[char_idx].add(ch_index)
                    if first_chapter[char_idx] is None or ch_index < first_chapter[char_idx]:
                        first_chapter[char_idx] = ch_index
                    if last_chapter[char_idx] is None or ch_index > last_chapter[char_idx]:
                        last_chapter[char_idx] = ch_index

        order = sorted(
            range(num_chars),
            key=lambda i: (-mentions[i], -len(chapter_sets[i]), char_defs[i]["en"].lower()),
        )

        sorted_records: list[dict[str, Any]] = []
        sorted_sets: list[frozenset[int]] = []
        for i in order:
            cdef = char_defs[i]
            cset = frozenset(chapter_sets[i])
            sorted_records.append(
                {
                    "zh": cdef["zh"],
                    "en": cdef["en"],
                    "role": cdef["role"],
                    "gender": cdef["gender"],
                    "aliases": list(cdef["aliases"]),
                    "mentions": mentions[i],
                    "chapters_present": len(cset),
                    "first_chapter": first_chapter[i],
                    "last_chapter": last_chapter[i],
                    "heatmap": heatmaps[i],
                }
            )
            sorted_sets.append(cset)

        with _CACHE_LOCK:
            if len(_CHAR_ANALYTICS_CACHE) >= _MAX_CACHE_ENTRIES:
                _CHAR_ANALYTICS_CACHE.clear()
            _CHAR_ANALYTICS_CACHE[cache_key] = (
                chapters_total,
                sorted_records,
                sorted_sets,
            )
        cached_entry = (chapters_total, sorted_records, sorted_sets)

    chapters_total, sorted_records, sorted_sets = cached_entry
    top_chars = [
        {**rec, "aliases": list(rec["aliases"]), "heatmap": list(rec["heatmap"])}
        for rec in sorted_records[:safe_top_n]
    ]
    top_sets = sorted_sets[:safe_top_n]

    cooccurrences: list[dict[str, Any]] = []
    for i in range(len(top_chars)):
        if not top_sets[i]:
            continue
        for j in range(i + 1, len(top_chars)):
            if not top_sets[j]:
                continue
            shared = len(top_sets[i] & top_sets[j])
            if shared > 0:
                cooccurrences.append(
                    {
                        "source_zh": top_chars[i]["zh"],
                        "source_en": top_chars[i]["en"],
                        "target_zh": top_chars[j]["zh"],
                        "target_en": top_chars[j]["en"],
                        "shared_chapters": shared,
                    }
                )

    cooccurrences.sort(
        key=lambda e: (
            -e["shared_chapters"],
            e["source_en"].lower(),
            e["target_en"].lower(),
        )
    )

    return {
        "slug": valid_slug,
        "chapters_total": chapters_total,
        "bins": safe_bins,
        "characters": top_chars,
        "cooccurrences": cooccurrences[:40],
    }


def _make_snippet(text: str, query_lower: str, radius: int = 65) -> str:
    """Build a compact single-line excerpt centered around the first match."""
    collapsed = " ".join((text or "").split())
    if not collapsed:
        return ""
    pos = collapsed.lower().find(query_lower)
    if pos < 0:
        return collapsed[: radius * 2] + ("..." if len(collapsed) > radius * 2 else "")
    start = max(0, pos - radius)
    end = min(len(collapsed), pos + len(query_lower) + radius)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(collapsed) else ""
    return f"{prefix}{collapsed[start:end]}{suffix}"


def _book_title_map(root_dir: Path) -> dict[str, str]:
    """Build slug -> English display title mapping from `catalog.json` and `factory_state.json`."""
    titles: dict[str, str] = {}
    catalog = _load_catalog(root_dir)
    for slug, cat in catalog.items():
        titles[slug] = cat.get("en_title") or cat.get("zh_title") or slug

    state = _load_factory_state(root_dir / "work")
    for slug, rec in (state.get("books") or {}).items():
        if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug) or not isinstance(rec, dict):
            continue
        if slug in titles and titles[slug] != slug:
            continue
        meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}
        titles[slug] = (
            str(meta.get("en_title", "")).strip()
            or str(meta.get("zh_title", "")).strip()
            or slug
        )
    return titles


def _may_contain_query(raw_text: str, query_lower: str) -> bool:
    """Fast pre-filter before `json.loads` when ASCII JSON has no unicode escapes."""
    if query_lower.isascii() and "\\u" not in raw_text:
        return query_lower in raw_text.lower()
    return True


def _search_bible_file(
    bible_path: Path,
    slug: str,
    book_title: str,
    query_lower: str,
    results: list[dict[str, Any]],
    limit: int,
) -> None:
    """Search a book's `story_bible.json` across characters, hierarchies, lore, and recaps."""
    if not bible_path.is_file() or len(results) >= limit:
        return
    try:
        raw_text = bible_path.read_text(encoding="utf-8")
        if not _may_contain_query(raw_text, query_lower):
            return
        bible = json.loads(raw_text)
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(bible, dict):
        return

    route = f"#/bible/{slug}"

    for char in bible.get("characters") or []:
        if len(results) >= limit:
            return
        if not isinstance(char, dict):
            continue
        zh = str(char.get("zh", "")).strip()
        en = str(char.get("en", "")).strip()
        aliases = [str(a).strip() for a in (char.get("aliases") or []) if a]
        role = str(char.get("role", "")).strip()
        searchable = " | ".join(part for part in (en, zh, *aliases, role) if part)
        if query_lower in searchable.lower():
            label = f"Character: {en} ({zh})" if en and zh else f"Character: {en or zh}"
            results.append(
                {
                    "kind": "character",
                    "slug": slug,
                    "title": book_title,
                    "chapter_index": None,
                    "label": label,
                    "snippet": _make_snippet(searchable, query_lower),
                    "route": route,
                }
            )

    for hier in bible.get("hierarchies") or []:
        if len(results) >= limit:
            return
        if not isinstance(hier, dict):
            continue
        name = str(hier.get("name", "")).strip()
        tier_parts: list[str] = []
        for tier in hier.get("tiers") or []:
            if isinstance(tier, dict):
                t_en = str(tier.get("en", "")).strip()
                t_zh = str(tier.get("zh", "")).strip()
                if t_en or t_zh:
                    tier_parts.append(f"{t_en} ({t_zh})" if t_en and t_zh else (t_en or t_zh))
        searchable = f"{name}: " + ", ".join(tier_parts) if tier_parts else name
        if query_lower in searchable.lower():
            results.append(
                {
                    "kind": "hierarchy",
                    "slug": slug,
                    "title": book_title,
                    "chapter_index": None,
                    "label": f"Hierarchy: {name or 'Power Ladder'}",
                    "snippet": _make_snippet(searchable, query_lower),
                    "route": route,
                }
            )

    for lore in bible.get("lore_entries") or []:
        if len(results) >= limit:
            return
        if not isinstance(lore, dict):
            continue
        topic = str(lore.get("topic", "")).strip()
        zh = str(lore.get("zh", "")).strip()
        en = str(lore.get("en", "")).strip()
        usage_note = str(lore.get("usage_note", "")).strip()
        searchable = " | ".join(part for part in (en, zh, topic, usage_note) if part)
        if query_lower in searchable.lower():
            prefix = f"Lore ({topic})" if topic else "Lore"
            label = f"{prefix}: {en} ({zh})" if en and zh else f"{prefix}: {en or zh}"
            results.append(
                {
                    "kind": "lore",
                    "slug": slug,
                    "title": book_title,
                    "chapter_index": None,
                    "label": label,
                    "snippet": _make_snippet(searchable, query_lower),
                    "route": route,
                }
            )

    for recap_entry in bible.get("chapter_recaps") or []:
        if len(results) >= limit:
            return
        if not isinstance(recap_entry, dict):
            continue
        ch_idx = _safe_int(recap_entry.get("index"), 0)
        recap_text = str(recap_entry.get("recap", "")).strip()
        if recap_text and query_lower in recap_text.lower():
            results.append(
                {
                    "kind": "recap",
                    "slug": slug,
                    "title": book_title,
                    "chapter_index": ch_idx if ch_idx > 0 else None,
                    "label": f"Chapter {ch_idx} Recap" if ch_idx > 0 else "Chapter Recap",
                    "snippet": _make_snippet(recap_text, query_lower),
                    "route": route,
                }
            )


def _search_translations_file(
    translated_path: Path,
    slug: str,
    book_title: str,
    query_lower: str,
    results: list[dict[str, Any]],
    limit: int,
) -> None:
    """Search a book's `translated.json` across English chapter titles and prose."""
    if not translated_path.is_file() or len(results) >= limit:
        return
    try:
        raw_text = translated_path.read_text(encoding="utf-8")
        if not _may_contain_query(raw_text, query_lower):
            return
        raw = json.loads(raw_text)
    except (OSError, json.JSONDecodeError):
        return

    chapters = raw.get("chapters", []) if isinstance(raw, dict) else raw
    if not isinstance(chapters, list):
        return

    for pos, ch in enumerate(chapters):
        if len(results) >= limit:
            return
        if not isinstance(ch, dict):
            continue
        ch_idx = _safe_int(ch.get("index"), pos + 1)
        translation = str(ch.get("translation", "") or "")
        en_title = _extract_en_chapter_title(translation)
        if query_lower in en_title.lower() or query_lower in translation.lower():
            label = f"Chapter {ch_idx}: {en_title}" if en_title else f"Chapter {ch_idx}"
            snippet_source = en_title if query_lower in en_title.lower() else translation
            results.append(
                {
                    "kind": "translation",
                    "slug": slug,
                    "title": book_title,
                    "chapter_index": ch_idx,
                    "label": label,
                    "snippet": _make_snippet(snippet_source, query_lower),
                    "route": f"#/reader/{slug}/{ch_idx}",
                }
            )


def _search_raw_file(
    chapters_path: Path,
    slug: str,
    book_title: str,
    query_lower: str,
    results: list[dict[str, Any]],
    limit: int,
) -> None:
    """Search a book's `chapters.json` across Chinese chapter titles and raw text."""
    if not chapters_path.is_file() or len(results) >= limit:
        return
    try:
        raw_text = chapters_path.read_text(encoding="utf-8")
        if not _may_contain_query(raw_text, query_lower):
            return
        raw = json.loads(raw_text)
    except (OSError, json.JSONDecodeError):
        return

    chapters = raw.get("chapters", []) if isinstance(raw, dict) else raw
    if not isinstance(chapters, list):
        return

    for pos, ch in enumerate(chapters):
        if len(results) >= limit:
            return
        if not isinstance(ch, dict):
            continue
        ch_idx = _safe_int(ch.get("index"), pos + 1)
        ch_title = str(ch.get("title", "") or "").strip()
        ch_body = str(ch.get("text", "") or "")
        if query_lower in ch_title.lower() or query_lower in ch_body.lower():
            label = f"Chapter {ch_idx}: {ch_title}" if ch_title else f"Chapter {ch_idx}"
            snippet_source = ch_title if query_lower in ch_title.lower() else ch_body
            results.append(
                {
                    "kind": "raw",
                    "slug": slug,
                    "title": book_title,
                    "chapter_index": ch_idx,
                    "label": label,
                    "snippet": _make_snippet(snippet_source, query_lower),
                    "route": f"#/reader/{slug}/{ch_idx}",
                }
            )


def global_search(
    root_dir: Path,
    query: str,
    *,
    scope: str = "all",
    slug: str | None = None,
    limit: int = 50,
    allowed_slugs: set[str] | None = None,
) -> dict[str, Any]:
    """Search case-insensitively across Story Bibles, translated chapters, and raw chapters."""
    if scope not in VALID_SEARCH_SCOPES:
        raise ValueError(
            f"Invalid search scope {scope!r}: expected one of {VALID_SEARCH_SCOPES}."
        )

    root = Path(root_dir).resolve()
    work_root = root / "work"

    target_slug: str | None = None
    if slug is not None:
        target_slug = _validate_slug(slug)
        _resolve_contained(work_root, target_slug)

    safe_limit = max(1, min(500, int(limit)))
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return {
            "query": query,
            "scope": scope,
            "total": 0,
            "results": [],
        }

    query_lower = cleaned_query.lower()
    titles_by_slug = _book_title_map(root)

    if target_slug is not None:
        if allowed_slugs is not None and target_slug not in allowed_slugs:
            slugs = []
        else:
            slugs = [target_slug] if (work_root / target_slug).is_dir() else []
    elif work_root.is_dir():
        slugs = sorted(
            child.name
            for child in work_root.iterdir()
            if child.is_dir()
            and SLUG_RE.fullmatch(child.name)
            and (allowed_slugs is None or child.name in allowed_slugs)
        )
    else:
        slugs = []

    results: list[dict[str, Any]] = []

    if scope in ("all", "bible"):
        for book_slug in slugs:
            if len(results) >= safe_limit:
                break
            book_dir = _resolve_contained(work_root, book_slug)
            _search_bible_file(
                _resolve_contained(book_dir, "story_bible.json"),
                book_slug,
                titles_by_slug.get(book_slug, book_slug),
                query_lower,
                results,
                safe_limit,
            )

    if scope in ("all", "translations"):
        for book_slug in slugs:
            if len(results) >= safe_limit:
                break
            book_dir = _resolve_contained(work_root, book_slug)
            _search_translations_file(
                _resolve_contained(book_dir, "translated.json"),
                book_slug,
                titles_by_slug.get(book_slug, book_slug),
                query_lower,
                results,
                safe_limit,
            )

    if scope in ("all", "raw"):
        for book_slug in slugs:
            if len(results) >= safe_limit:
                break
            book_dir = _resolve_contained(work_root, book_slug)
            _search_raw_file(
                _resolve_contained(book_dir, "chapters.json"),
                book_slug,
                titles_by_slug.get(book_slug, book_slug),
                query_lower,
                results,
                safe_limit,
            )

    return {
        "query": query,
        "scope": scope,
        "total": len(results),
        "results": results,
    }
