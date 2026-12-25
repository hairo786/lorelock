"""Search & Replace preview and atomic apply tools for translated chapters."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

_SRC_DIR = Path(__file__).resolve().parent.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import qa_utils

try:
    from .store import (
        atomic_write_json,
        atomic_write_text,
        resolve_contained_path,
        validate_slug,
    )
except ImportError:
    from store import (  # type: ignore[no-redef]
        atomic_write_json,
        atomic_write_text,
        resolve_contained_path,
        validate_slug,
    )

_MAX_SNIPPET_LINE_CHARS = 320
_SNIPPET_CONTEXT_RADIUS = 120


def _compile_search_pattern(
    find_text: str,
    *,
    case_sensitive: bool = True,
    whole_word: bool = False,
    use_regex: bool = False,
) -> re.Pattern[str]:
    """Validate and compile the search pattern for literal or regex matching."""
    if not isinstance(find_text, str) or not find_text:
        raise ValueError("find_text must be a non-empty string.")

    flags = 0 if case_sensitive else re.IGNORECASE

    if use_regex:
        if len(find_text) > 512:
            raise ValueError("Regular expression exceeds maximum length of 512 characters.")
        if (
            re.search(r"\([^)]*[+*][^)]*\)\s*(?:[+*]|\{\d+,\d*\})", find_text)
            or re.search(r"\([^)]*\{\d+,\d*\}[^)]*\)\s*(?:[+*]|\{\d+,\d*\})", find_text)
            or re.search(r"\([^)]*\|[^)]*\)\s*(?:[+*]|\{\d+,\d*\})", find_text)
            or re.search(r"\(\([^)]*\)[+*?]\)[+*]", find_text)
            or re.search(r"\\[1-9]\s*(?:[+*]|\{\d+,\d*\})", find_text)
        ):
            raise ValueError(
                "Nested quantifiers, quantified alternations, or quantified backreferences in regular expression are disallowed (ReDoS protection)."
            )
        try:
            compiled = re.compile(find_text, flags)
        except re.error as exc:
            raise ValueError(f"Invalid regular expression: {exc}") from exc
        if whole_word:
            try:
                compiled = re.compile(rf"(?<!\w)(?:{find_text})(?!\w)", flags)
            except re.error as exc:
                raise ValueError(
                    f"Invalid regular expression with whole_word boundary: {exc}"
                ) from exc
        return compiled

    escaped = re.escape(find_text)
    if whole_word:
        prefix = r"\b" if (find_text[0].isalnum() or find_text[0] == "_") else ""
        suffix = r"\b" if (find_text[-1].isalnum() or find_text[-1] == "_") else ""
        escaped = f"{prefix}{escaped}{suffix}"
    return re.compile(escaped, flags)


def _load_translated_payload(
    translated_path: Path,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load `translated.json` returning `(full_payload, sorted_chapters)`."""
    if not translated_path.is_file():
        raise FileNotFoundError(f"Translated JSON not found: {translated_path}")
    raw = json.loads(translated_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        chapters = [ch for ch in (raw.get("chapters") or []) if isinstance(ch, dict)]
        payload = dict(raw)
    elif isinstance(raw, list):
        chapters = [ch for ch in raw if isinstance(ch, dict)]
        payload = {"metadata": {}, "chapters": chapters}
    else:
        raise ValueError(f"Unsupported translated JSON structure: {translated_path}")

    chapters.sort(key=lambda ch: int(ch.get("index", 0)))
    payload["chapters"] = chapters
    if not isinstance(payload.get("metadata"), dict):
        payload["metadata"] = {}
    return payload, chapters


def _load_raw_hanzi_map(chapters_path: Path) -> dict[int, int]:
    """Load optional `chapters.json` to look up Hanzi counts when missing."""
    if not chapters_path.is_file():
        return {}
    try:
        raw = json.loads(chapters_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    items = raw.get("chapters", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return {}
    out: dict[int, int] = {}
    for ch in items:
        if not isinstance(ch, dict) or "index" not in ch:
            continue
        idx = int(ch["index"])
        hc = int(ch.get("hanzi_count") or 0)
        if hc <= 0:
            hc = len(qa_utils.HANZI_RE.findall(str(ch.get("text", ""))))
        out[idx] = hc
    return out


def _extract_chapter_title(ch: dict[str, Any], idx: int) -> str:
    """Extract the English heading title or fall back to source title / index label."""
    translation = str(ch.get("translation", ""))
    for line in translation.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = qa_utils.CHAPTER_HEADER_PARTS_RE.match(stripped)
        if match:
            title = (match.group(3) or "").strip()
            if title:
                return title
        break
    source_title = str(ch.get("source_title", "")).strip()
    return source_title or f"Chapter {idx}"


def _validate_chapter_range(
    start_chapter: int | None, end_chapter: int | None
) -> tuple[int | None, int | None]:
    """Normalize and validate optional inclusive chapter range bounds."""
    start = int(start_chapter) if start_chapter is not None else None
    end = int(end_chapter) if end_chapter is not None else None
    if start is not None and end is not None and start > end:
        raise ValueError("start_chapter cannot be greater than end_chapter.")
    return start, end


def _chapter_in_range(idx: int, start: int | None, end: int | None) -> bool:
    """Return True if `idx` falls within optional `[start, end]` bounds."""
    if start is not None and idx < start:
        return False
    if end is not None and idx > end:
        return False
    return True


def _build_replacement_fn(
    replace_text: str, use_regex: bool
) -> Callable[[re.Match[str]], str]:
    """Return a safe match-to-replacement callable for literal or regex mode."""
    if not use_regex:
        return lambda _m: replace_text

    def _regex_replace(match: re.Match[str]) -> str:
        try:
            return match.expand(replace_text)
        except re.error as exc:
            raise ValueError(f"Invalid replacement template: {exc}") from exc

    return _regex_replace


def _build_match_snippets(
    text: str,
    matches: list[re.Match[str]],
    repl_fn: Callable[[re.Match[str]], str],
    limit: int,
) -> list[dict[str, str]]:
    """Build line-context `before` / `after` snippets for matches up to `limit`."""
    if limit <= 0 or not matches:
        return []

    snippets: list[dict[str, str]] = []
    i = 0
    total = len(matches)

    while i < total and len(snippets) < limit:
        first = matches[i]
        line_start = text.rfind("\n", 0, first.start()) + 1
        line_end = text.find("\n", first.end())
        if line_end == -1:
            line_end = len(text)

        win_start = line_start
        win_end = line_end

        if (win_end - win_start) > _MAX_SNIPPET_LINE_CHARS:
            win_start = max(line_start, first.start() - _SNIPPET_CONTEXT_RADIUS)
            win_end = min(line_end, first.end() + _SNIPPET_CONTEXT_RADIUS)

        j = i + 1
        while j < total and matches[j].start() >= win_start and matches[j].end() <= win_end:
            j += 1

        prefix_ellipsis = "..." if win_start > line_start else ""
        suffix_ellipsis = "..." if win_end < line_end else ""

        before_parts: list[str] = [prefix_ellipsis]
        after_parts: list[str] = [prefix_ellipsis]
        cursor = win_start
        for m in matches[i:j]:
            unchanged = text[cursor : m.start()]
            before_parts.append(unchanged)
            before_parts.append(m.group(0))
            after_parts.append(unchanged)
            after_parts.append(repl_fn(m))
            cursor = m.end()

        tail = text[cursor:win_end]
        before_parts.append(tail)
        before_parts.append(suffix_ellipsis)
        after_parts.append(tail)
        after_parts.append(suffix_ellipsis)

        snippets.append(
            {
                "before": "".join(before_parts),
                "after": "".join(after_parts),
            }
        )
        i = j

    return snippets


def _count_body_words_and_ratio(translation: str, hanzi_count: int) -> tuple[int, float]:
    """Recompute English word count and completeness ratio using `qa_utils`."""
    count_words_fn = getattr(qa_utils, "count_words", None)
    if callable(count_words_fn):
        lines = qa_utils.normalize_raw_text(translation).split("\n")
        body = (
            "\n".join(lines[1:]).strip()
            if lines and lines[0].lstrip().startswith("## ")
            else "\n".join(lines).strip()
        )
        words = int(count_words_fn(body))
        ratio = round(words / hanzi_count, 4) if hanzi_count > 0 else 1.0
        return words, ratio
    return qa_utils.compute_body_words_and_ratio(translation, hanzi_count)


def preview_replace(
    work_dir: Path,
    slug: str,
    *,
    find_text: str,
    replace_text: str,
    case_sensitive: bool = True,
    whole_word: bool = False,
    use_regex: bool = False,
    start_chapter: int | None = None,
    end_chapter: int | None = None,
    max_previews: int = 100,
) -> dict[str, Any]:
    """Dry-run Search & Replace across `work/<slug>/translated.json` without modifying files."""
    if not isinstance(replace_text, str):
        raise ValueError("replace_text must be a string.")

    valid_slug = validate_slug(slug)
    book_dir = resolve_contained_path(Path(work_dir), valid_slug)
    translated_path = resolve_contained_path(book_dir, "translated.json")
    start_idx, end_idx = _validate_chapter_range(start_chapter, end_chapter)
    pattern = _compile_search_pattern(
        find_text,
        case_sensitive=case_sensitive,
        whole_word=whole_word,
        use_regex=use_regex,
    )
    repl_fn = _build_replacement_fn(replace_text, use_regex)
    max_snips = max(0, int(max_previews))

    _, chapters = _load_translated_payload(translated_path)

    total_matches = 0
    chapters_matched = 0
    remaining_snips = max_snips
    matched_chapters: list[dict[str, Any]] = []

    for ch in chapters:
        idx = int(ch.get("index", 0))
        if not _chapter_in_range(idx, start_idx, end_idx):
            continue

        text = str(ch.get("translation", ""))
        found = list(pattern.finditer(text))
        count = len(found)
        if count == 0:
            continue

        total_matches += count
        chapters_matched += 1
        snippets = _build_match_snippets(text, found, repl_fn, remaining_snips)
        remaining_snips = max(0, remaining_snips - len(snippets))

        matched_chapters.append(
            {
                "index": idx,
                "title": _extract_chapter_title(ch, idx),
                "count": count,
                "snippets": snippets,
            }
        )

    return {
        "slug": valid_slug,
        "find_text": find_text,
        "replace_text": replace_text,
        "total_matches": total_matches,
        "chapters_matched": chapters_matched,
        "matches": matched_chapters,
    }


def apply_replace(
    work_dir: Path,
    slug: str,
    *,
    find_text: str,
    replace_text: str,
    case_sensitive: bool = True,
    whole_word: bool = False,
    use_regex: bool = False,
    start_chapter: int | None = None,
    end_chapter: int | None = None,
) -> dict[str, Any]:
    """Apply Search & Replace atomically to `translated.json` (with `.bak`) and `translated.md`."""
    if not isinstance(replace_text, str):
        raise ValueError("replace_text must be a string.")

    valid_slug = validate_slug(slug)
    book_dir = resolve_contained_path(Path(work_dir), valid_slug)
    translated_path = resolve_contained_path(book_dir, "translated.json")
    translated_md_path = resolve_contained_path(book_dir, "translated.md")
    chapters_path = resolve_contained_path(book_dir, "chapters.json")

    start_idx, end_idx = _validate_chapter_range(start_chapter, end_chapter)
    pattern = _compile_search_pattern(
        find_text,
        case_sensitive=case_sensitive,
        whole_word=whole_word,
        use_regex=use_regex,
    )
    repl_fn = _build_replacement_fn(replace_text, use_regex)

    payload, chapters = _load_translated_payload(translated_path)
    raw_hanzi_map = _load_raw_hanzi_map(chapters_path)

    chapters_updated = 0
    total_replacements = 0

    for ch in chapters:
        idx = int(ch.get("index", 0))
        if not _chapter_in_range(idx, start_idx, end_idx):
            continue

        old_text = str(ch.get("translation", ""))
        new_text, num_subs = pattern.subn(repl_fn, old_text)
        if num_subs <= 0:
            continue

        chapters_updated += 1
        total_replacements += num_subs
        ch["translation"] = new_text

        hanzi_count = int(ch.get("hanzi_count") or raw_hanzi_map.get(idx, 0) or 0)
        word_count, ratio = _count_body_words_and_ratio(new_text, hanzi_count)
        if hanzi_count > 0:
            ch["hanzi_count"] = hanzi_count
        ch["english_word_count"] = word_count
        ch["completeness_ratio"] = ratio

    backup_path = ""
    if total_replacements > 0:
        payload["chapters"] = chapters
        atomic_write_json(translated_path, payload, backup=True)
        backup_path = str(translated_path.with_name(translated_path.name + ".bak"))

        sorted_chapters = sorted(chapters, key=lambda item: int(item.get("index", 0)))
        md_content = (
            "\n\n---\n\n".join(
                str(item.get("translation", "")) for item in sorted_chapters
            )
            + "\n"
            if sorted_chapters
            else ""
        )
        atomic_write_text(translated_md_path, md_content)

    return {
        "slug": valid_slug,
        "chapters_updated": chapters_updated,
        "total_replacements": total_replacements,
        "backup_path": backup_path,
    }
