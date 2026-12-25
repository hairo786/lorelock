"""Pure-Python EPUB 3 exporter for translated LoreLock chapters."""

import argparse
import html
import json
import os
import re
import struct
import sys
import threading
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
try:
    import app_paths
except ImportError:
    from src import app_paths
import lang_profiles
import qa_utils

XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
CHAPTER_HEADING_RE = re.compile(r"^##\s+(.+)$")
SYSTEM_LINE_RE = re.compile(r"^\[[^\[\]]+\]$")
SCENE_BREAK_RE = re.compile(r"^(?:\.{3,}|…+|\*{3,}|-{3,}|—{2,})$")
BOLD_RE = re.compile(r"\*\*(?!\s)([^\*\n]+?)(?<!\s)\*\*")
ITALIC_RE = re.compile(r"(?<!\*)\*(?!\s)([^\*\n]+?)(?<!\s)\*(?!\*)")
INLINE_TL_RE = re.compile(r"\[TL:\s*([^\[\]]+?)\s*\]", re.IGNORECASE)
TL_PLACEHOLDER_RE = re.compile(r"\x00TLREF(\d+)\x00")
VALID_XML_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]*$")
COVER_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
ILLUSTRATION_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

BOOK_CSS = """body {
  font-family: Georgia, "Times New Roman", serif;
  line-height: 1.65;
  margin: 1.2em auto;
  padding: 0 0.8em;
  max-width: 38em;
  color: inherit;
}

h1.chapter-title, h1.toc-title {
  font-size: 1.45em;
  line-height: 1.3;
  margin: 0.4em 0 1.2em;
  padding-bottom: 0.4em;
  border-bottom: 1px solid #d0d7de;
}

p {
  margin: 0 0 0.9em;
  text-indent: 0;
}

.system-box {
  background-color: rgba(127, 127, 127, 0.12);
  border-left: 3px solid #4a6fa5;
  padding: 0.7em 0.95em;
  margin: 1.05em 0;
  font-family: "Courier New", Consolas, monospace;
  font-size: 0.92em;
  line-height: 1.45;
  border-radius: 2px;
  color: inherit;
}

.system-box p {
  margin: 0.25em 0;
}

hr.scene-break {
  border: none;
  border-top: 1px solid #8c959f;
  width: 35%;
  margin: 1.5em auto;
}

nav#toc ol, nav#landmarks ol {
  padding-left: 1.4em;
  line-height: 1.8;
}

nav#toc a, nav#landmarks a {
  text-decoration: none;
  color: #1f4e8c;
}

a.tl-ref {
  font-size: 0.78em;
  vertical-align: super;
  text-decoration: none;
  color: #1f4e8c;
  margin-left: 0.12em;
}

section.tl-notes {
  margin-top: 2em;
  padding-top: 0.8em;
  border-top: 1px solid #d0d7de;
  font-size: 0.9em;
  color: inherit;
  opacity: 0.88;
}

aside.tl-note {
  margin: 0.45em 0;
}

aside.tl-note p {
  margin: 0;
}

figure.chapter-illustration {
  margin: 1.2em auto;
  text-align: center;
}

figure.chapter-illustration img {
  max-width: 100%;
  height: auto;
  border-radius: 4px;
}

figure.chapter-illustration figcaption {
  font-size: 0.85em;
  color: inherit;
  opacity: 0.82;
  margin-top: 0.4em;
}

@media (prefers-color-scheme: dark) {
  body {
    color: inherit;
    background-color: transparent;
  }

  h1.chapter-title, h1.toc-title {
    border-bottom-color: rgba(255, 255, 255, 0.24);
  }

  .system-box {
    background-color: rgba(255, 255, 255, 0.08);
    border-color: #7aa7e0;
    color: inherit;
  }

  hr.scene-break {
    border-top-color: rgba(255, 255, 255, 0.35);
  }

  nav#toc a, nav#landmarks a, a.tl-ref {
    color: #7cb7ff;
  }

  section.tl-notes {
    border-top-color: rgba(255, 255, 255, 0.24);
    color: inherit;
  }

  figure.chapter-illustration figcaption {
    color: inherit;
  }
}
"""

RTL_CSS = """
html[dir="rtl"], body[dir="rtl"] {
  direction: rtl;
  text-align: right;
}
nav#toc ol {
  padding-left: 0;
  padding-right: 1.4em;
}
.system-box {
  border-left: none;
  border-right: 3px solid #4a6fa5;
}
"""


def build_parser() -> argparse.ArgumentParser:
    """Create and configure the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Export translated LoreLock JSON into a valid EPUB 3 archive."
    )
    parser.add_argument(
        "--in-json",
        type=Path,
        default=Path("work/translated.json"),
        help='Path to translated JSON input (default: "work/translated.json").',
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("work/book.epub"),
        help='Path to output EPUB file (default: "work/book.epub").',
    )
    parser.add_argument(
        "--title",
        type=str,
        default=None,
        help="Book title for EPUB metadata and TOC (default: derived from output filename).",
    )
    parser.add_argument(
        "--author",
        type=str,
        default="Unknown",
        help='Author name for EPUB metadata (default: "Unknown").',
    )
    parser.add_argument(
        "--cover",
        type=Path,
        default=None,
        help="Optional path to cover image (.jpg, .jpeg, or .png) to embed in the EPUB.",
    )
    parser.add_argument(
        "--description",
        type=str,
        default=None,
        help="Optional book synopsis/description for <dc:description> metadata.",
    )
    parser.add_argument(
        "--tags",
        type=str,
        default=None,
        help="Optional comma-separated genres/subjects for <dc:subject> metadata.",
    )
    parser.add_argument(
        "--target-lang",
        type=str,
        default=None,
        help="Target language code (defaults to translated.json metadata or 'en').",
    )
    parser.add_argument(
        "--illustrations-dir",
        type=Path,
        default=None,
        help="Optional directory containing illustrations_manifest.json and chapter images.",
    )
    return parser


def strip_xml_control_chars(text: Any) -> str:
    """Strip XML 1.0 illegal control characters from any text value."""
    if text is None:
        return ""
    return XML_ILLEGAL_CTRL_RE.sub("", str(text))


def _strip_ctrl_preserving_tl_refs(text: str, preserve_refs: bool) -> str:
    """Strip XML control chars while keeping internal TL footnote placeholders intact."""
    if not preserve_refs:
        return strip_xml_control_chars(text)
    parts = TL_PLACEHOLDER_RE.split(text)
    cleaned: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 0:
            cleaned.append(strip_xml_control_chars(part))
        else:
            cleaned.append(f"\x00TLREF{part}\x00")
    return "".join(cleaned)


def _format_inline_emphasis_line(line: str) -> str:
    """Parse ***bold+italic***, **bold**, and *italic* on a single escaped line into balanced XML."""
    if "*" not in line:
        return line

    nodes: list[dict[str, Any]] = []
    n = len(line)
    i = 0
    while i < n:
        if line[i] == "*":
            start = i
            while i < n and line[i] == "*":
                i += 1
            run_len = i - start
            prev_ch = line[start - 1] if start > 0 else ""
            next_ch = line[i] if i < n else ""
            nodes.append(
                {
                    "kind": "delim",
                    "count": run_len,
                    "can_open": bool(next_ch) and not next_ch.isspace(),
                    "can_close": bool(prev_ch) and not prev_ch.isspace(),
                    "open_tags": [],
                    "close_tags": [],
                }
            )
        else:
            start = i
            while i < n and line[i] != "*":
                i += 1
            nodes.append({"kind": "text", "val": line[start:i]})

    active_openers: list[int] = []

    for idx, node in enumerate(nodes):
        if node["kind"] != "delim":
            continue

        while node["count"] > 0 and node["can_close"] and active_openers:
            closer_count = node["count"]
            opener_pos: int | None = None

            if closer_count >= 2 and closer_count % 2 == 0:
                for k in range(len(active_openers) - 1, -1, -1):
                    cand = nodes[active_openers[k]]
                    if cand["count"] >= 2:
                        opener_pos = k
                        break
            elif closer_count == 1:
                for k in range(len(active_openers) - 1, -1, -1):
                    cand = nodes[active_openers[k]]
                    if cand["count"] % 2 == 1:
                        opener_pos = k
                        break

            if opener_pos is None:
                opener_pos = len(active_openers) - 1

            opener_idx = active_openers[opener_pos]
            opener = nodes[opener_idx]

            # Choose tag width so ***x*** becomes <strong><em>x</em></strong>
            # and every matched pair strictly nests inside prior outer pairs.
            if opener["count"] >= 3 and closer_count >= 3 and (opener["count"] % 2 == 1) and (closer_count % 2 == 1):
                use = 1
            elif opener["count"] >= 2 and closer_count >= 2:
                use = 2
            else:
                use = 1

            tag = "strong" if use == 2 else "em"
            opener["open_tags"].insert(0, f"<{tag}>")
            node["close_tags"].append(f"</{tag}>")
            opener["count"] -= use
            node["count"] -= use

            # Deactivate any unmatched openers strictly between opener_idx and idx
            # to preserve strict nesting (impossible to emit overlapping tags).
            if opener["count"] == 0:
                opener["can_open"] = False
                del active_openers[opener_pos:]
            else:
                del active_openers[opener_pos + 1 :]

        if node["count"] > 0 and node["can_open"]:
            active_openers.append(idx)

    out: list[str] = []
    for node in nodes:
        if node["kind"] == "text":
            out.append(node["val"])
        else:
            if node["close_tags"]:
                out.append("".join(node["close_tags"]))
            if node["count"] > 0:
                out.append("*" * node["count"])
            if node["open_tags"]:
                out.append("".join(node["open_tags"]))
    return "".join(out)


def format_inline_emphasis(escaped_text: str) -> str:
    """Convert ***bold+italic***, **bold**, and *italic* on XML-escaped text without overlap."""
    if "*" not in escaped_text:
        return escaped_text
    if "\n" not in escaped_text:
        return _format_inline_emphasis_line(escaped_text)
    return "\n".join(
        _format_inline_emphasis_line(line) for line in escaped_text.split("\n")
    )


def _format_inline_markup(
    text: str, footnotes: list[dict[str, str]] | None = None
) -> str:
    """Strip XML control chars, escape XML, parse balanced emphasis, and expand TL refs."""
    cleaned = _strip_ctrl_preserving_tl_refs(text, preserve_refs=bool(footnotes))
    escaped = html.escape(cleaned, quote=False)
    formatted = format_inline_emphasis(escaped)
    if footnotes:
        def _replace_ref(match: re.Match[str]) -> str:
            idx = int(match.group(1))
            if 0 <= idx < len(footnotes):
                fn = footnotes[idx]
                fn_id = html.escape(strip_xml_control_chars(fn["id"]), quote=True)
                fn_num = html.escape(strip_xml_control_chars(fn["num"]), quote=False)
                return f'<a epub:type="noteref" href="#{fn_id}" class="tl-ref">[{fn_num}]</a>'
            return ""

        formatted = TL_PLACEHOLDER_RE.sub(_replace_ref, formatted)
    return strip_xml_control_chars(formatted)


def _is_system_line(line: str) -> bool:
    """Return True if a trimmed line is a standalone [System]-style bracket block."""
    stripped = line.strip()
    if INLINE_TL_RE.match(stripped):
        return False
    return bool(SYSTEM_LINE_RE.match(stripped))


def _prepare_chapter_footnotes(
    body: str,
    structured_notes: Any = None,
) -> tuple[str, list[dict[str, str]]]:
    """Replace inline [TL: ...] markers and anchor structured tl_notes with placeholders."""
    footnotes: list[dict[str, str]] = []
    reserved_ids: set[str] = set()
    if isinstance(structured_notes, list):
        for item in structured_notes:
            if isinstance(item, dict):
                raw_id = str(item.get("id", "")).strip()
                if raw_id and VALID_XML_ID_RE.match(raw_id):
                    reserved_ids.add(raw_id)
    used_ids: set[str] = set()

    def _alloc_id(preferred: str = "") -> tuple[str, str]:
        num = str(len(footnotes) + 1)
        cand = preferred.strip()
        if cand and VALID_XML_ID_RE.match(cand) and cand not in used_ids:
            fn_id = cand
        else:
            suffix = len(footnotes) + 1
            fn_id = f"fn-{suffix}"
            while fn_id in used_ids or (not cand and fn_id in reserved_ids):
                suffix += 1
                fn_id = f"fn-{suffix}"
        used_ids.add(fn_id)
        return fn_id, num

    def _sub_inline(match: re.Match[str]) -> str:
        note_text = strip_xml_control_chars(match.group(1)).strip()
        if not note_text:
            return ""
        fn_id, num = _alloc_id()
        token_idx = len(footnotes)
        footnotes.append({"id": fn_id, "num": num, "note": note_text})
        return f"\x00TLREF{token_idx}\x00"

    working_body = INLINE_TL_RE.sub(_sub_inline, strip_xml_control_chars(body))

    if isinstance(structured_notes, list):
        for item in structured_notes:
            if not isinstance(item, dict):
                continue
            note_text = strip_xml_control_chars(item.get("note", "")).strip()
            if not note_text:
                continue
            fn_id, num = _alloc_id(strip_xml_control_chars(item.get("id", "")))
            token_idx = len(footnotes)
            footnotes.append({"id": fn_id, "num": num, "note": note_text})
            placeholder = f"\x00TLREF{token_idx}\x00"

            anchor = strip_xml_control_chars(item.get("anchor_text", "")).strip()
            inserted = False
            if anchor:
                anchor_pat = re.compile(re.escape(anchor), re.IGNORECASE)
                m = anchor_pat.search(working_body)
                if m:
                    pos = m.end()
                    working_body = (
                        working_body[:pos] + placeholder + working_body[pos:]
                    )
                    inserted = True
            if not inserted:
                if working_body.strip():
                    working_body = working_body.rstrip() + placeholder
                else:
                    working_body = placeholder

    return working_body, footnotes


def _render_footnotes_section(footnotes: list[dict[str, str]]) -> str:
    """Render EPUB 3 pop-up <aside epub:type='footnote'> blocks for a chapter."""
    if not footnotes:
        return ""
    lines = ['    <section class="tl-notes" epub:type="footnotes">']
    for fn in footnotes:
        fn_id = html.escape(strip_xml_control_chars(fn["id"]), quote=True)
        fn_num = html.escape(strip_xml_control_chars(fn["num"]), quote=False)
        fn_note = html.escape(strip_xml_control_chars(fn["note"]), quote=False)
        lines.append(
            f'      <aside epub:type="footnote" id="{fn_id}" class="tl-note">'
            f"<p>[{fn_num}] {fn_note}</p></aside>"
        )
    lines.append("    </section>")
    return "\n".join(lines)


def resolve_target_lang_from_data(
    raw_data: Any,
    explicit_target_lang: str | None = None,
) -> str:
    """Resolve target language from explicit argument, translated.json metadata, or 'en'."""
    if explicit_target_lang is not None and str(explicit_target_lang).strip():
        return lang_profiles.normalize_target_lang(explicit_target_lang)
    if isinstance(raw_data, dict):
        meta = raw_data.get("metadata")
        if isinstance(meta, dict) and str(meta.get("target_lang") or "").strip():
            return lang_profiles.normalize_target_lang(str(meta["target_lang"]))
        chapters = raw_data.get("chapters")
        if isinstance(chapters, list):
            for ch in chapters:
                if isinstance(ch, dict) and str(ch.get("target_lang") or "").strip():
                    return lang_profiles.normalize_target_lang(str(ch["target_lang"]))
    return "en"


def load_illustrations_manifest(
    illustrations_dir: Path | None,
    translated_json_path: Path,
) -> dict[int, list[dict[str, Any]]]:
    """Load chapter-keyed illustrations from illustrations_manifest.json if present."""
    cand_dir = (
        Path(illustrations_dir)
        if illustrations_dir is not None
        else (translated_json_path.parent / "illustrations")
    )
    manifest_path = cand_dir / "illustrations_manifest.json"
    if not cand_dir.is_dir() or not manifest_path.is_file():
        return {}

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    cand_resolved = cand_dir.resolve()
    raw_items: list[tuple[int, dict[str, Any]]] = []

    if isinstance(data, list):
        for entry in data:
            if isinstance(entry, dict):
                ch_val = entry.get("chapter_index", entry.get("chapter", entry.get("index", 1)))
                try:
                    raw_items.append((int(ch_val), entry))
                except (TypeError, ValueError):
                    continue
    elif isinstance(data, dict):
        seq = None
        for key in ("illustrations", "pages", "items"):
            if isinstance(data.get(key), list):
                seq = data[key]
                break
        if seq is not None:
            for entry in seq:
                if isinstance(entry, dict):
                    ch_val = entry.get("chapter_index", entry.get("chapter", entry.get("index", 1)))
                    try:
                        raw_items.append((int(ch_val), entry))
                    except (TypeError, ValueError):
                        continue
        else:
            for k, val in data.items():
                m_ch = re.search(r"(\d+)", str(k))
                if not m_ch:
                    continue
                ch_idx = int(m_ch.group(1))
                val_list = val if isinstance(val, list) else [val]
                for item in val_list:
                    if isinstance(item, str):
                        raw_items.append((ch_idx, {"filename": item}))
                    elif isinstance(item, dict):
                        raw_items.append((ch_idx, item))

    by_chapter: dict[int, list[dict[str, Any]]] = {}
    for ch_idx, entry in raw_items:
        rel_file = str(
            entry.get("filename")
            or entry.get("file")
            or entry.get("image")
            or entry.get("path")
            or ""
        ).strip()
        if not rel_file or "\x00" in rel_file:
            continue
        try:
            img_path = (cand_dir / rel_file).resolve()
        except (OSError, ValueError):
            continue
        if not img_path.is_relative_to(cand_resolved) or not img_path.is_file():
            continue
        ext = img_path.suffix.lower()
        media_type = ILLUSTRATION_MEDIA_TYPES.get(ext)
        if not media_type:
            continue
        caption = str(entry.get("caption") or entry.get("alt") or "").strip()
        by_chapter.setdefault(ch_idx, []).append(
            {
                "chapter_index": ch_idx,
                "filename": img_path.name,
                "path": img_path,
                "media_type": media_type,
                "caption": caption,
                "alt": str(entry.get("alt") or "").strip(),
            }
        )
    return by_chapter


def _extract_heading_and_body(
    chapter: dict[str, Any],
    *,
    target_lang: str = "en",
) -> tuple[str, str]:
    """Extract sanitized chapter title and body text from a translated chapter record."""
    index = chapter.get("index", "")
    source_title = strip_xml_control_chars(chapter.get("source_title", "")).strip()
    raw = (
        strip_xml_control_chars(chapter.get("translation", ""))
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    if raw:
        try:
            idx_num = int(index) if str(index).strip() != "" else 0
        except (TypeError, ValueError):
            idx_num = 0
        raw = strip_xml_control_chars(
            qa_utils.sanitize_chapter_markdown(
                raw, idx_num, source_title, target_lang=resolved_target
            )
        )
    lines = raw.split("\n") if raw else []
    if lines:
        match = CHAPTER_HEADING_RE.match(lines[0].strip())
        if match:
            heading = strip_xml_control_chars(match.group(1)).strip()
            body = strip_xml_control_chars("\n".join(lines[1:])).strip()
            return heading, body

    ch_word = target_profile.chapter_word
    fallback_title = f"{ch_word} {index}: {source_title}" if source_title else f"{ch_word} {index}"
    return strip_xml_control_chars(fallback_title), raw


def _render_body_html(
    body: str, footnotes: list[dict[str, str]] | None = None
) -> str:
    """Convert chapter Markdown body into clean XHTML blocks."""
    if not body.strip():
        return "    <p></p>"

    blocks = [blk.strip() for blk in re.split(r"\n\s*\n+", body.strip()) if blk.strip()]
    rendered: list[str] = []
    pending_system_lines: list[str] = []

    def _flush_system_box() -> None:
        if not pending_system_lines:
            return
        rendered.append('    <div class="system-box">')
        for sys_line in pending_system_lines:
            rendered.append(
                f"      <p>{_format_inline_markup(sys_line, footnotes)}</p>"
            )
        rendered.append("    </div>")
        pending_system_lines.clear()

    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if lines and all(_is_system_line(line) for line in lines):
            pending_system_lines.extend(lines)
            continue

        _flush_system_box()

        if len(lines) == 1 and SCENE_BREAK_RE.match(lines[0]):
            rendered.append('    <hr class="scene-break" />')
            continue

        # Handle mixed blocks where normal prose and system bracket lines sit adjacent
        # without an empty line between them.
        if any(_is_system_line(line) for line in lines):
            prose_group: list[str] = []
            for line in lines:
                if _is_system_line(line):
                    if prose_group:
                        joined = "<br />\n      ".join(
                            _format_inline_markup(item, footnotes)
                            for item in prose_group
                        )
                        rendered.append(f"    <p>{joined}</p>")
                        prose_group.clear()
                    pending_system_lines.append(line)
                else:
                    _flush_system_box()
                    prose_group.append(line)
            _flush_system_box()
            if prose_group:
                joined = "<br />\n      ".join(
                    _format_inline_markup(item, footnotes) for item in prose_group
                )
                rendered.append(f"    <p>{joined}</p>")
            continue

        joined = "<br />\n      ".join(
            _format_inline_markup(line, footnotes) for line in lines
        )
        rendered.append(f"    <p>{joined}</p>")

    _flush_system_box()
    return "\n".join(rendered)


def _encode_rel_href(rel_path: str) -> str:
    """Percent-encode each segment of a relative EPUB path."""
    return "/".join(urllib.parse.quote(seg, safe="") for seg in rel_path.split("/"))


def _render_epub_illustrations(illustrations: list[dict[str, Any]] | None) -> str:
    """Render chapter illustration <figure> elements for EPUB XHTML."""
    if not illustrations:
        return ""
    blocks: list[str] = []
    for item in illustrations:
        raw_href = str(item["href"])
        encoded_href = raw_href if item.get("href_encoded") else _encode_rel_href(raw_href)
        href = html.escape(f"../{encoded_href}", quote=True)
        caption = strip_xml_control_chars(item.get("caption") or "").strip()
        alt_fallback = strip_xml_control_chars(item.get("filename") or "Illustration")
        alt_text = html.escape(caption or alt_fallback, quote=True)
        cap_html = (
            f"<figcaption>{html.escape(caption, quote=False)}</figcaption>"
            if caption
            else ""
        )
        blocks.append(
            f'    <figure class="chapter-illustration">'
            f'<img src="{href}" alt="{alt_text}" />{cap_html}</figure>'
        )
    return "\n".join(blocks)


def _verify_xhtml_well_formed(xhtml: str, *, label: str = "chapter") -> None:
    """Validate that a generated XHTML document parses as well-formed XML."""
    try:
        ET.fromstring(xhtml.encode("utf-8"))
    except ET.ParseError as exc:
        raise ValueError(f"Generated malformed XHTML for {label}: {exc}") from exc


def format_chapter_xhtml(
    chapter: dict[str, Any],
    *,
    target_lang: str = "en",
    illustrations: list[dict[str, Any]] | None = None,
) -> tuple[str, str]:
    """Build a valid XHTML 1.1 / EPUB 3 document for a single chapter."""
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    dir_attr = ' dir="rtl"' if target_profile.rtl else ""
    body_dir_attr = ' dir="rtl"' if target_profile.rtl else ""
    esc_lang = html.escape(resolved_target, quote=True)

    heading, body = _extract_heading_and_body(chapter, target_lang=resolved_target)
    escaped_heading = html.escape(heading, quote=False)
    body_with_refs, footnotes = _prepare_chapter_footnotes(
        body, chapter.get("tl_notes")
    )
    body_html = _render_body_html(body_with_refs, footnotes)
    illustrations_html = _render_epub_illustrations(illustrations)
    illustrations_block = f"{illustrations_html}\n" if illustrations_html else ""
    footnotes_html = _render_footnotes_section(footnotes)
    footnotes_block = f"\n{footnotes_html}" if footnotes_html else ""

    xhtml = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_lang}" lang="{esc_lang}"{dir_attr}>
  <head>
    <meta charset="utf-8" />
    <title>{escaped_heading}</title>
    <link rel="stylesheet" type="text/css" href="../styles/book.css" />
  </head>
  <body{body_dir_attr}>
    <h1 class="chapter-title">{escaped_heading}</h1>
{illustrations_block}{body_html}{footnotes_block}
  </body>
</html>
"""
    _verify_xhtml_well_formed(xhtml, label=f"chapter {chapter.get('index', '?')}")
    return heading, xhtml


def _build_container_xml() -> str:
    """Build META-INF/container.xml pointing to OEBPS/content.opf."""
    return """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml" />
  </rootfiles>
</container>
"""


def _parse_image_dimensions(
    image_bytes: bytes | None,
    default: tuple[int, int] = (1200, 1800),
) -> tuple[int, int]:
    """Parse `(width, height)` from PNG or JPEG header bytes using stdlib `struct`."""
    if not image_bytes:
        return default
    # PNG signature + IHDR chunk (width, height at bytes 16..24)
    if (
        len(image_bytes) >= 24
        and image_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        and image_bytes[12:16] == b"IHDR"
    ):
        w, h = struct.unpack(">II", image_bytes[16:24])
        if w > 0 and h > 0:
            return int(w), int(h)
        return default
    # JPEG SOI marker followed by SOF0..SOF15 segments
    if len(image_bytes) >= 4 and image_bytes[:2] == b"\xff\xd8":
        pos = 2
        n = len(image_bytes)
        sof_markers = {
            0xC0, 0xC1, 0xC2, 0xC3,
            0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB,
            0xCD, 0xCE, 0xCF,
        }
        while pos < n:
            if image_bytes[pos] != 0xFF:
                pos += 1
                continue
            while pos < n and image_bytes[pos] == 0xFF:
                pos += 1
            if pos >= n:
                break
            marker = image_bytes[pos]
            pos += 1
            if marker in (0xD9, 0xDA):  # EOI or SOS
                break
            if marker == 0x01 or (0xD0 <= marker <= 0xD8):
                continue
            if pos + 2 > n:
                break
            seg_len = struct.unpack(">H", image_bytes[pos : pos + 2])[0]
            if seg_len < 2 or pos + seg_len > n:
                break
            if marker in sof_markers and seg_len >= 7:
                h, w = struct.unpack(">HH", image_bytes[pos + 3 : pos + 7])
                if w > 0 and h > 0:
                    return int(w), int(h)
                break
            pos += seg_len
    return default


def _build_cover_xhtml(
    title: str,
    cover_href: str,
    *,
    target_lang: str = "en",
    cover_bytes: bytes | None = None,
) -> str:
    """Build OEBPS/cover.xhtml using Kindle/Kobo/Apple Books full-bleed SVG cover wrapper."""
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    esc_lang = html.escape(resolved_target, quote=True)
    escaped_title = html.escape(strip_xml_control_chars(title), quote=False)
    escaped_href = html.escape(cover_href, quote=True)
    w, h = _parse_image_dimensions(cover_bytes)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_lang}" lang="{esc_lang}">
  <head>
    <meta charset="utf-8" />
    <title>{escaped_title} - Cover</title>
    <style type="text/css">
      @page {{ margin: 0; padding: 0; }}
      html, body {{ margin: 0; padding: 0; width: 100%; height: 100%; }}
      svg {{ display: block; width: 100%; height: 100%; }}
    </style>
  </head>
  <body epub:type="cover">
    <svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="100%" height="100%" viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMid meet">
      <image width="{w}" height="{h}" preserveAspectRatio="xMidYMid meet" href="{escaped_href}" />
    </svg>
  </body>
</html>
"""


def _build_nav_xhtml(
    title: str,
    chapter_entries: list[dict[str, str]],
    *,
    target_lang: str = "en",
    has_cover: bool = False,
) -> str:
    """Build OEBPS/nav.xhtml with clickable EPUB 3 Table of Contents and Landmarks."""
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    dir_attr = ' dir="rtl"' if target_profile.rtl else ""
    esc_lang = html.escape(resolved_target, quote=True)
    escaped_title = html.escape(strip_xml_control_chars(title), quote=False)
    items = "\n".join(
        f'        <li><a href="{html.escape(entry["href"], quote=True)}">'
        f'{html.escape(strip_xml_control_chars(entry["title"]), quote=False)}</a></li>'
        for entry in chapter_entries
    )
    landmark_items: list[str] = []
    if has_cover:
        landmark_items.append('        <li><a epub:type="cover" href="cover.xhtml">Cover</a></li>')
    landmark_items.append('        <li><a epub:type="toc" href="nav.xhtml">Table of Contents</a></li>')
    if chapter_entries:
        first_href = html.escape(chapter_entries[0]["href"], quote=True)
        landmark_items.append(
            f'        <li><a epub:type="bodymatter" href="{first_href}">Start Reading</a></li>'
        )
    landmarks_block = "\n".join(landmark_items)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_lang}" lang="{esc_lang}"{dir_attr}>
  <head>
    <meta charset="utf-8" />
    <title>{escaped_title} - Table of Contents</title>
    <link rel="stylesheet" type="text/css" href="styles/book.css" />
  </head>
  <body{dir_attr}>
    <nav epub:type="toc" id="toc">
      <h1 class="toc-title">{escaped_title}</h1>
      <ol>
{items}
      </ol>
    </nav>
    <nav epub:type="landmarks" id="landmarks" hidden="hidden">
      <h2>Guide</h2>
      <ol>
{landmarks_block}
      </ol>
    </nav>
  </body>
</html>
"""


def _build_toc_ncx(
    book_id: str,
    title: str,
    author: str,
    chapter_entries: list[dict[str, str]],
) -> str:
    """Build OEBPS/toc.ncx for EPUB 2 / legacy Kindle and Kobo compatibility."""
    escaped_uid = html.escape(strip_xml_control_chars(book_id), quote=True)
    escaped_title = html.escape(strip_xml_control_chars(title), quote=False)
    escaped_author = html.escape(strip_xml_control_chars(author), quote=False)
    nav_points: list[str] = []
    for play_order, entry in enumerate(chapter_entries, start=1):
        ch_title = html.escape(strip_xml_control_chars(entry["title"]), quote=False)
        ch_href = html.escape(entry["href"], quote=True)
        nav_points.append(
            f'    <navPoint id="navPoint-{play_order}" playOrder="{play_order}">\n'
            f"      <navLabel>\n"
            f"        <text>{ch_title}</text>\n"
            f"      </navLabel>\n"
            f'      <content src="{ch_href}" />\n'
            f"    </navPoint>"
        )
    nav_map_block = "\n".join(nav_points)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head>
    <meta name="dtb:uid" content="{escaped_uid}" />
    <meta name="dtb:depth" content="1" />
    <meta name="dtb:totalPageCount" content="0" />
    <meta name="dtb:maxPageNumber" content="0" />
  </head>
  <docTitle>
    <text>{escaped_title}</text>
  </docTitle>
  <docAuthor>
    <text>{escaped_author}</text>
  </docAuthor>
  <navMap>
{nav_map_block}
  </navMap>
</ncx>
"""


def _parse_tags(tags: str | list[str] | None) -> list[str]:
    """Parse comma-separated or list tags into unique, trimmed non-empty strings."""
    if tags is None:
        return []
    raw_items = tags.split(",") if isinstance(tags, str) else tags
    parsed: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        cleaned = strip_xml_control_chars(item).strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            parsed.append(cleaned)
    return parsed


def _build_content_opf(
    book_id: str,
    title: str,
    author: str,
    modified_iso: str,
    chapter_entries: list[dict[str, str]],
    *,
    cover_href: str | None = None,
    cover_media_type: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    target_lang: str = "en",
    illustration_items: list[dict[str, str]] | None = None,
) -> str:
    """Build OEBPS/content.opf package document for EPUB 3 with EPUB 2 NCX fallback."""
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    esc_lang = html.escape(resolved_target, quote=False)
    esc_lang_attr = html.escape(resolved_target, quote=True)
    escaped_title = html.escape(strip_xml_control_chars(title), quote=False)
    escaped_author = html.escape(strip_xml_control_chars(author), quote=False)
    clean_book_id = strip_xml_control_chars(book_id)

    metadata_lines = [
        f'    <dc:identifier id="bookid">{html.escape(clean_book_id, quote=False)}</dc:identifier>',
        f"    <dc:title>{escaped_title}</dc:title>",
        f"    <dc:creator>{escaped_author}</dc:creator>",
        f"    <dc:language>{esc_lang}</dc:language>",
    ]
    clean_desc = strip_xml_control_chars(description).strip() if description else ""
    if clean_desc:
        metadata_lines.append(
            f"    <dc:description>{html.escape(clean_desc, quote=False)}</dc:description>"
        )
    for tag in tags or []:
        clean_tag = strip_xml_control_chars(tag).strip()
        if clean_tag:
            metadata_lines.append(
                f"    <dc:subject>{html.escape(clean_tag, quote=False)}</dc:subject>"
            )
    metadata_lines.append(
        f'    <meta property="dcterms:modified">{modified_iso}</meta>'
    )
    if cover_href:
        metadata_lines.append('    <meta name="cover" content="cover-image" />')
    metadata_block = "\n".join(metadata_lines)

    manifest_items = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav" />',
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml" />',
        '    <item id="css" href="styles/book.css" media-type="text/css" />',
    ]
    if cover_href and cover_media_type:
        manifest_items.append(
            '    <item id="cover-page" href="cover.xhtml" media-type="application/xhtml+xml" properties="svg" />'
        )
        manifest_items.append(
            f'    <item id="cover-image" href="{html.escape(cover_href, quote=True)}" '
            f'media-type="{html.escape(cover_media_type, quote=True)}" properties="cover-image" />'
        )
    for img_item in illustration_items or []:
        manifest_items.append(
            f'    <item id="{html.escape(img_item["id"], quote=True)}" '
            f'href="{html.escape(img_item["href"], quote=True)}" '
            f'media-type="{html.escape(img_item["media_type"], quote=True)}" />'
        )
    spine_items = (
        ['    <itemref idref="cover-page" />', '    <itemref idref="nav" />']
        if (cover_href and cover_media_type)
        else ['    <itemref idref="nav" />']
    )

    for entry in chapter_entries:
        item_id = html.escape(entry["id"], quote=True)
        href = html.escape(entry["href"], quote=True)
        manifest_items.append(
            f'    <item id="{item_id}" href="{href}" media-type="application/xhtml+xml" />'
        )
        spine_items.append(f'    <itemref idref="{item_id}" />')

    manifest_block = "\n".join(manifest_items)
    spine_block = "\n".join(spine_items)
    spine_dir_attr = ' page-progression-direction="rtl"' if target_profile.rtl else ""

    return f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{esc_lang_attr}">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
{metadata_block}
  </metadata>
  <manifest>
{manifest_block}
  </manifest>
  <spine toc="ncx"{spine_dir_attr}>
{spine_block}
  </spine>
</package>
"""


def _resolve_title(title: str | None, out_epub: Path) -> str:
    """Determine the book title from explicit --title or output filename."""
    if title and title.strip():
        return title.strip()
    stem = out_epub.stem.replace("_", " ").replace("-", " ").strip()
    return stem.title() if stem else "Untitled Novel"


def export_epub(
    in_json: Path,
    out_epub: Path,
    title: str | None = None,
    author: str = "Unknown",
    cover: Path | str | None = None,
    description: str | None = None,
    tags: str | list[str] | None = None,
    target_lang: str | None = None,
    illustrations_dir: Path | None = None,
) -> dict[str, Any]:
    """Read translated JSON and write a valid EPUB 3 archive."""
    if not in_json.is_file():
        raise FileNotFoundError(f"Translated JSON file not found: {in_json}")

    cover_path: Path | None = None
    cover_media_type: str | None = None
    cover_href: str | None = None
    cover_bytes: bytes | None = None
    if cover is not None and str(cover).strip():
        cover_path = Path(cover)
        if not cover_path.is_file():
            raise FileNotFoundError(f"Cover image file not found: {cover_path}")
        ext = cover_path.suffix.lower()
        if ext not in COVER_MEDIA_TYPES:
            raise ValueError(
                f"Unsupported cover image format {ext!r}; expected .jpg, .jpeg, or .png"
            )
        cover_media_type = COVER_MEDIA_TYPES[ext]
        cover_href = f"images/cover{ext}"
        cover_bytes = cover_path.read_bytes()

    resolved_tags = _parse_tags(tags)
    clean_desc = strip_xml_control_chars(description).strip() if description else ""
    resolved_description = clean_desc or None

    raw_data = json.loads(in_json.read_text(encoding="utf-8"))
    if isinstance(raw_data, dict):
        chapters = raw_data.get("chapters", [])
    elif isinstance(raw_data, list):
        chapters = raw_data
    else:
        raise ValueError(f"Unsupported translated JSON structure in: {in_json}")

    if not isinstance(chapters, list) or not chapters:
        raise ValueError(f"No translated chapters found in: {in_json}")

    resolved_target = resolve_target_lang_from_data(raw_data, target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    illustrations_by_chapter = load_illustrations_manifest(illustrations_dir, in_json)

    sorted_chapters = sorted(chapters, key=lambda ch: int(ch.get("index", 0)))
    resolved_title = strip_xml_control_chars(_resolve_title(title, out_epub)).strip() or "Untitled Novel"
    resolved_author = strip_xml_control_chars(author).strip() or "Unknown"
    book_id = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_DNS, f'{resolved_title}:{resolved_author}')}"
    modified_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    out_epub = Path(out_epub)
    out_epub.parent.mkdir(parents=True, exist_ok=True)
    tmp_epub = out_epub.with_name(
        f"{out_epub.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
    )

    chapter_entries: list[dict[str, str]] = []
    used_filenames: set[str] = set()
    used_image_archive_paths: set[str] = {cover_href} if cover_href else set()
    written_image_paths: dict[Path, dict[str, str]] = {}
    illustration_items: list[dict[str, str]] = []

    css_text = BOOK_CSS + (RTL_CSS if target_profile.rtl else "")

    try:
        with zipfile.ZipFile(tmp_epub, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            # EPUB spec requires `mimetype` to be the very first entry and uncompressed (STORED).
            mimetype_info = zipfile.ZipInfo("mimetype")
            mimetype_info.compress_type = zipfile.ZIP_STORED
            zf.writestr(mimetype_info, b"application/epub+zip")

            zf.writestr("META-INF/container.xml", _build_container_xml().encode("utf-8"))
            zf.writestr("OEBPS/styles/book.css", css_text.encode("utf-8"))
            if cover_href and cover_bytes is not None:
                zf.writestr(f"OEBPS/{cover_href}", cover_bytes)
                zf.writestr(
                    "OEBPS/cover.xhtml",
                    _build_cover_xhtml(
                        resolved_title,
                        cover_href,
                        target_lang=resolved_target,
                        cover_bytes=cover_bytes,
                    ).encode("utf-8"),
                )

            for pos, chapter in enumerate(sorted_chapters, start=1):
                idx = int(chapter.get("index", pos))
                filename = f"chapter_{idx:04d}.xhtml"
                if filename in used_filenames:
                    filename = f"chapter_{idx:04d}_{pos:04d}.xhtml"
                used_filenames.add(filename)

                ch_illustrations: list[dict[str, Any]] = []
                for ill_pos, raw_ill in enumerate(illustrations_by_chapter.get(idx, []), start=1):
                    img_path: Path = raw_ill["path"]
                    if img_path in written_image_paths:
                        cached = written_image_paths[img_path]
                        ch_illustrations.append(
                            {**raw_ill, "href": cached["href"], "href_encoded": True}
                        )
                        continue

                    base_name = strip_xml_control_chars(img_path.name)
                    candidate_name = base_name
                    candidate_archive = f"images/{candidate_name}"
                    if candidate_archive in used_image_archive_paths:
                        candidate_name = f"ch{idx:04d}_{ill_pos:02d}_{base_name}"
                        candidate_archive = f"images/{candidate_name}"
                    while candidate_archive in used_image_archive_paths:
                        candidate_name = f"{len(illustration_items) + 1:04d}_{base_name}"
                        candidate_archive = f"images/{candidate_name}"
                    used_image_archive_paths.add(candidate_archive)

                    encoded_href = f"images/{urllib.parse.quote(candidate_name, safe='')}"
                    img_id = f"img_{len(illustration_items) + 1:04d}"
                    img_record = {
                        "id": img_id,
                        "href": encoded_href,
                        "media_type": raw_ill["media_type"],
                    }
                    written_image_paths[img_path] = img_record
                    illustration_items.append(img_record)
                    zf.writestr(f"OEBPS/{candidate_archive}", img_path.read_bytes())
                    ch_illustrations.append(
                        {**raw_ill, "href": encoded_href, "href_encoded": True}
                    )

                heading, xhtml = format_chapter_xhtml(
                    chapter,
                    target_lang=resolved_target,
                    illustrations=ch_illustrations or None,
                )
                zf.writestr(f"OEBPS/chapters/{filename}", xhtml.encode("utf-8"))
                chapter_entries.append(
                    {
                        "id": f"ch_{pos:04d}",
                        "href": f"chapters/{filename}",
                        "title": heading,
                    }
                )

            zf.writestr(
                "OEBPS/nav.xhtml",
                _build_nav_xhtml(
                    resolved_title,
                    chapter_entries,
                    target_lang=resolved_target,
                    has_cover=bool(cover_href),
                ).encode("utf-8"),
            )
            zf.writestr(
                "OEBPS/toc.ncx",
                _build_toc_ncx(
                    book_id=book_id,
                    title=resolved_title,
                    author=resolved_author,
                    chapter_entries=chapter_entries,
                ).encode("utf-8"),
            )
            zf.writestr(
                "OEBPS/content.opf",
                _build_content_opf(
                    book_id=book_id,
                    title=resolved_title,
                    author=resolved_author,
                    modified_iso=modified_iso,
                    chapter_entries=chapter_entries,
                    cover_href=cover_href,
                    cover_media_type=cover_media_type,
                    description=resolved_description,
                    tags=resolved_tags,
                    target_lang=resolved_target,
                    illustration_items=illustration_items,
                ).encode("utf-8"),
            )

        app_paths.replace_file_with_retry(tmp_epub, out_epub)
    finally:
        if tmp_epub.exists():
            try:
                tmp_epub.unlink()
            except OSError:
                pass

    return {
        "out": str(out_epub),
        "title": resolved_title,
        "author": resolved_author,
        "chapter_count": len(chapter_entries),
        "has_cover": bool(cover_href),
        "tags": resolved_tags,
        "target_lang": resolved_target,
        "rtl": target_profile.rtl,
        "illustration_count": len(illustration_items),
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for EPUB 3 export."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    args = build_parser().parse_args(argv)
    try:
        summary = export_epub(
            in_json=args.in_json,
            out_epub=args.out,
            title=args.title,
            author=args.author,
            cover=args.cover,
            description=args.description,
            tags=args.tags,
            target_lang=getattr(args, "target_lang", None),
            illustrations_dir=getattr(args, "illustrations_dir", None),
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    print(
        f"Exported EPUB 3: {summary['out']} "
        f"(title={summary['title']!r}, author={summary['author']!r}, "
        f"chapters={summary['chapter_count']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
