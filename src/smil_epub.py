"""Synchronized EPUB 3 Read-Along exporter with SMIL 3.0 Media Overlays."""

from __future__ import annotations

import html
import json
import os
import re
import struct
import threading
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import app_paths
except ImportError:
    from src import app_paths

try:
    import audiobook
except ImportError:
    from src import audiobook

try:
    import lang_profiles
except ImportError:
    from src import lang_profiles

XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*$")
_SYSTEM_LINE_RE = re.compile(r"^\s*\[[^\[\]]+\]\s*$")
_SCENE_BREAK_RE = re.compile(
    r"^\s*(?:\*{3,}|\*\s+\*\s+\*|-{3,}|-\s+-\s+-|_{3,}|\.{3,}|…+|—{2,}|~{3,})\s*$"
)
_INLINE_TL_RE = re.compile(r"\[TL:\s*[^\[\]]*?\]", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\[\]]+)\]\([^\)\s]+\)")
_COVER_MEDIA_TYPES: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}

READ_ALONG_CSS = """body {
  font-family: Georgia, "Times New Roman", serif;
  line-height: 1.7;
  margin: 1.2em auto;
  padding: 0 0.85em;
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

.-epub-media-overlay-active {
  background: rgba(212, 168, 83, 0.28);
  border-radius: 3px;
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

  nav#toc a, nav#landmarks a {
    color: #7cb7ff;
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


def strip_xml_control_chars(text: Any) -> str:
    """Strip XML 1.0 illegal control characters from any value."""
    if text is None:
        return ""
    return XML_ILLEGAL_CTRL_RE.sub("", str(text))


def format_smil_clock(seconds: float) -> str:
    """Format non-negative seconds as EPUB 3 SMIL full clock value `HH:MM:SS.mmm`."""
    try:
        val = float(seconds)
    except (TypeError, ValueError):
        val = 0.0
    if val != val or val < 0.0:  # NaN or negative guard
        val = 0.0
    total_ms = max(0, int(round(val * 1000.0)))
    ms = total_ms % 1000
    total_sec = total_ms // 1000
    sec = total_sec % 60
    total_min = total_sec // 60
    minutes = total_min % 60
    hours = total_min // 60
    return f"{hours:02d}:{minutes:02d}:{sec:02d}.{ms:03d}"


def _format_inline_emphasis_line(line: str) -> str:
    """Parse ***bold+italic***, **bold**, and *italic* on XML-escaped text into balanced XML."""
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

            if (
                opener["count"] >= 3
                and closer_count >= 3
                and (opener["count"] % 2 == 1)
                and (closer_count % 2 == 1)
            ):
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


def _format_inline_xhtml(text: str) -> str:
    """Strip control chars, XML-escape, and apply balanced inline emphasis."""
    cleaned = strip_xml_control_chars(text)
    cleaned = _INLINE_TL_RE.sub("", cleaned)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
    escaped = html.escape(cleaned, quote=False)
    return _format_inline_emphasis_line(escaped)


def _find_chapter_audio(work_book_dir: Path, chapter_index: int) -> Path | None:
    """Locate `audio/ch_XXXX.mp3` or `audio/chapter_XXXX.mp3` if present."""
    audio_dir = Path(work_book_dir) / "audio"
    for name in (f"ch_{chapter_index:04d}.mp3", f"chapter_{chapter_index:04d}.mp3"):
        cand = audio_dir / name
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def _extract_heading_and_body(chapter: dict[str, Any], chapter_index: int) -> tuple[str, str]:
    """Extract clean chapter heading and markdown body from a chapter dict."""
    raw = strip_xml_control_chars(
        chapter.get("translation") or chapter.get("text") or ""
    )
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = normalized.split("\n") if normalized else []

    heading = ""
    body_lines = lines
    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        m = _HEADING_RE.match(line)
        if m:
            heading = strip_xml_control_chars(m.group(1)).strip()
            body_lines = lines[idx + 1 :]
        break

    if not heading:
        fallback = str(
            chapter.get("title")
            or chapter.get("en_title")
            or chapter.get("source_title")
            or f"Chapter {chapter_index}"
        ).strip()
        heading = strip_xml_control_chars(fallback) or f"Chapter {chapter_index}"

    clean_heading = re.sub(r"\s+", " ", audiobook._strip_inline_markdown(heading)).strip()
    if not clean_heading:
        clean_heading = f"Chapter {chapter_index}"
    body = "\n".join(body_lines).strip()
    return clean_heading, body


def _load_translated_chapters(work_book_dir: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load and index-sort translated chapters and top-level metadata from `translated.json`."""
    translated_path = Path(work_book_dir) / "translated.json"
    if not translated_path.is_file():
        raise FileNotFoundError(f"Translated JSON not found: {translated_path}")
    raw = json.loads(translated_path.read_text(encoding="utf-8"))
    meta: dict[str, Any] = {}
    if isinstance(raw, dict):
        chapters = raw.get("chapters", [])
        if isinstance(raw.get("metadata"), dict):
            meta = dict(raw["metadata"])
    elif isinstance(raw, list):
        chapters = raw
    else:
        raise ValueError(f"Unsupported translated JSON structure: {translated_path}")
    if not isinstance(chapters, list) or not chapters:
        raise ValueError(f"No translated chapters found in: {translated_path}")
    sorted_chapters = sorted(
        (ch for ch in chapters if isinstance(ch, dict)),
        key=lambda ch: int(ch.get("index", 0)),
    )
    return sorted_chapters, meta


def load_chapter_timings(work_book_dir: Path, chapter_index: int) -> dict[str, Any] | None:
    """Load `audio/timings/ch_{idx:04d}.json`, or synthesize proportional timings from MP3 on the fly."""
    book_dir = Path(work_book_dir)
    timing_path = book_dir / "audio" / "timings" / f"ch_{int(chapter_index):04d}.json"
    if timing_path.is_file():
        try:
            data = json.loads(timing_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("sentences"), list):
                return data
        except (OSError, json.JSONDecodeError):
            pass

    audio_path = _find_chapter_audio(book_dir, int(chapter_index))
    if audio_path is None:
        return None

    duration_sec = audiobook.probe_duration_ms(audio_path) / 1000.0
    chapter_text = ""
    translated_path = book_dir / "translated.json"
    if translated_path.is_file():
        try:
            chapters, _ = _load_translated_chapters(book_dir)
            for pos, ch in enumerate(chapters, start=1):
                idx = int(ch.get("index") or pos)
                if idx == int(chapter_index):
                    heading, body = _extract_heading_and_body(ch, idx)
                    chapter_text = body or heading
                    break
        except (OSError, ValueError, json.JSONDecodeError):
            chapter_text = ""

    if not chapter_text.strip():
        chapter_text = f"Chapter {int(chapter_index)}."

    return audiobook.build_chapter_timing_manifest(
        int(chapter_index),
        chapter_text,
        duration_sec,
    )


def _render_chapter_xhtml(
    chapter: dict[str, Any],
    chapter_index: int,
    *,
    target_lang: str = "en",
) -> tuple[str, str, list[dict[str, str]]]:
    """Render chapter XHTML with deterministic `<p id="pN"><span id="sM">...</span></p>` IDs."""
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    dir_attr = ' dir="rtl"' if target_profile.rtl else ""
    esc_lang = html.escape(resolved_target, quote=True)

    heading, body = _extract_heading_and_body(chapter, chapter_index)
    escaped_heading = html.escape(strip_xml_control_chars(heading), quote=False)

    blocks = [blk.strip() for blk in re.split(r"\n\s*\n+", body) if blk.strip()] if body else []
    rendered_blocks: list[str] = []
    sentences_meta: list[dict[str, str]] = []
    p_counter = 0
    s_counter = 0
    pending_system: list[str] = []

    def _emit_paragraph(raw_para: str, *, indent: str = "    ") -> None:
        nonlocal p_counter, s_counter
        cleaned = _INLINE_TL_RE.sub("", strip_xml_control_chars(raw_para))
        cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
        cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
        cleaned = re.sub(r"^>\s*", "", cleaned).strip()
        if not cleaned:
            return
        sub_h = _HEADING_RE.match(cleaned)
        if sub_h:
            cleaned = sub_h.group(1).strip()
        sents = audiobook._split_paragraph_sentences(cleaned)
        if not sents:
            return

        span_html_parts: list[str] = []
        p_id = f"p{p_counter + 1}"
        for sent in sents:
            formatted = _format_inline_xhtml(sent)
            if not formatted:
                continue
            s_counter += 1
            s_id = f"s{s_counter}"
            span_html_parts.append(f'<span id="{s_id}">{formatted}</span>')
            plain = audiobook._strip_inline_markdown(sent).strip() or sent.strip()
            sentences_meta.append(
                {
                    "id": s_id,
                    "paragraph_id": p_id,
                    "plain_text": plain,
                }
            )
        if span_html_parts:
            p_counter += 1
            rendered_blocks.append(f'{indent}<p id="{p_id}">{" ".join(span_html_parts)}</p>')

    def _flush_system_box() -> None:
        if not pending_system:
            return
        rendered_blocks.append('    <div class="system-box">')
        for sys_line in pending_system:
            _emit_paragraph(sys_line, indent="      ")
        rendered_blocks.append("    </div>")
        pending_system.clear()

    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        if len(lines) == 1 and _SCENE_BREAK_RE.match(lines[0]):
            _flush_system_box()
            rendered_blocks.append('    <hr class="scene-break" />')
            continue

        def _is_sys(line: str) -> bool:
            if _INLINE_TL_RE.match(line.strip()):
                return False
            return bool(_SYSTEM_LINE_RE.match(line.strip()))

        if all(_is_sys(ln) for ln in lines):
            pending_system.extend(lines)
            continue

        _flush_system_box()
        if any(_is_sys(ln) for ln in lines):
            prose_buf: list[str] = []
            for ln in lines:
                if _is_sys(ln):
                    if prose_buf:
                        _emit_paragraph(" ".join(prose_buf))
                        prose_buf.clear()
                    pending_system.append(ln)
                else:
                    _flush_system_box()
                    prose_buf.append(ln)
            _flush_system_box()
            if prose_buf:
                _emit_paragraph(" ".join(prose_buf))
        else:
            _emit_paragraph(" ".join(lines))

    _flush_system_box()

    if not sentences_meta:
        _emit_paragraph(heading)

    body_html = "\n".join(rendered_blocks) if rendered_blocks else '    <p id="p1"><span id="s1"></span></p>'
    xhtml = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_lang}" lang="{esc_lang}"{dir_attr}>
  <head>
    <meta charset="utf-8" />
    <title>{escaped_heading}</title>
    <link rel="stylesheet" type="text/css" href="../styles/book.css" />
  </head>
  <body{dir_attr}>
    <h1 id="h1" class="chapter-title">{escaped_heading}</h1>
{body_html}
  </body>
</html>
"""
    return heading, xhtml, sentences_meta


def _align_sentence_clips(
    sentences_meta: list[dict[str, str]],
    timings: dict[str, Any] | None,
    fallback_duration_sec: float,
) -> tuple[list[dict[str, Any]], float]:
    """Align XHTML sentence spans (`s1..sM`) with timing manifest timestamps without dangling IDs."""
    timing_dur = 0.0
    raw_t_sents: list[dict[str, Any]] = []
    if isinstance(timings, dict):
        try:
            timing_dur = max(0.0, float(timings.get("duration_sec") or 0.0))
        except (TypeError, ValueError):
            timing_dur = 0.0
        maybe = timings.get("sentences")
        if isinstance(maybe, list):
            raw_t_sents = [s for s in maybe if isinstance(s, dict)]

    total_dur = timing_dur if timing_dur > 0.0 else max(0.0, float(fallback_duration_sec or 0.0))
    total_rounded = round(total_dur, 3)

    if not sentences_meta:
        return [], total_rounded

    m_count = len(sentences_meta)
    clips: list[dict[str, Any]] = []

    if len(raw_t_sents) == m_count:
        prev_end = 0.0
        for idx, (meta, t_item) in enumerate(zip(sentences_meta, raw_t_sents)):
            try:
                start_v = max(prev_end, float(t_item.get("start_sec", prev_end)))
            except (TypeError, ValueError):
                start_v = prev_end
            try:
                end_v = max(start_v, float(t_item.get("end_sec", start_v)))
            except (TypeError, ValueError):
                end_v = start_v
            if idx == m_count - 1 and total_rounded > 0.0:
                end_v = max(start_v, total_rounded)
            clips.append(
                {
                    "span_id": meta["id"],
                    "start_sec": round(start_v, 3),
                    "end_sec": round(end_v, 3),
                }
            )
            prev_end = round(end_v, 3)
        if clips and total_rounded <= 0.0:
            total_rounded = clips[-1]["end_sec"]
        return clips, total_rounded

    if len(raw_t_sents) == m_count + 1:
        # Common case: timings included the spoken chapter title as entry 0, followed by exact body sentences.
        heading_item = raw_t_sents[0]
        try:
            h_start = max(0.0, float(heading_item.get("start_sec", 0.0)))
        except (TypeError, ValueError):
            h_start = 0.0
        try:
            h_end = max(h_start, float(heading_item.get("end_sec", h_start)))
        except (TypeError, ValueError):
            h_end = h_start
        clips.append(
            {
                "span_id": "h1",
                "start_sec": round(h_start, 3),
                "end_sec": round(h_end, 3),
            }
        )
        prev_end = round(h_end, 3)
        for idx, (meta, t_item) in enumerate(zip(sentences_meta, raw_t_sents[1:])):
            try:
                start_v = max(prev_end, float(t_item.get("start_sec", prev_end)))
            except (TypeError, ValueError):
                start_v = prev_end
            try:
                end_v = max(start_v, float(t_item.get("end_sec", start_v)))
            except (TypeError, ValueError):
                end_v = start_v
            if idx == m_count - 1 and total_rounded > 0.0:
                end_v = max(start_v, total_rounded)
            clips.append(
                {
                    "span_id": meta["id"],
                    "start_sec": round(start_v, 3),
                    "end_sec": round(end_v, 3),
                }
            )
            prev_end = round(end_v, 3)
        if clips and total_rounded <= 0.0:
            total_rounded = clips[-1]["end_sec"]
        return clips, total_rounded

    # General fallback: distribute total chapter audio duration proportionally by character length.
    weights = [max(1, len(re.sub(r"\s+", "", item["plain_text"]))) for item in sentences_meta]
    w_sum = sum(weights) or 1
    cursor_exact = 0.0
    prev_end = 0.0
    for idx, (meta, w) in enumerate(zip(sentences_meta, weights)):
        seg_dur = total_dur * (w / w_sum)
        cursor_exact += seg_dur
        if idx == m_count - 1:
            end_v = total_rounded
        else:
            end_v = min(total_rounded, max(prev_end, round(cursor_exact, 3)))
        clips.append(
            {
                "span_id": meta["id"],
                "start_sec": prev_end,
                "end_sec": end_v,
            }
        )
        prev_end = end_v
    return clips, total_rounded


def _build_smil_xml(
    *,
    text_href: str,
    audio_href: str,
    clips: list[dict[str, Any]],
) -> str:
    """Build a valid EPUB 3 SMIL 3.0 Media Overlay XML document."""
    esc_text_href = html.escape(strip_xml_control_chars(text_href), quote=True)
    esc_audio_href = html.escape(strip_xml_control_chars(audio_href), quote=True)
    par_lines: list[str] = []
    for pos, clip in enumerate(clips, start=1):
        span_id = html.escape(strip_xml_control_chars(clip["span_id"]), quote=True)
        begin_clock = format_smil_clock(clip["start_sec"])
        end_clock = format_smil_clock(clip["end_sec"])
        par_lines.append(
            f'      <par id="par{pos}">\n'
            f'        <text src="{esc_text_href}#{span_id}"/>\n'
            f'        <audio src="{esc_audio_href}" clipBegin="{begin_clock}" clipEnd="{end_clock}"/>\n'
            f"      </par>"
        )
    pars_block = "\n".join(par_lines)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<smil xmlns="http://www.w3.org/ns/SMIL" '
        'xmlns:epub="http://www.idpf.org/2007/ops" version="3.0">\n'
        "  <body>\n"
        f'    <seq id="seq1" epub:textref="{esc_text_href}">\n'
        f"{pars_block}\n"
        "    </seq>\n"
        "  </body>\n"
        "</smil>\n"
    )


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
    if (
        len(image_bytes) >= 24
        and image_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        and image_bytes[12:16] == b"IHDR"
    ):
        w, h = struct.unpack(">II", image_bytes[16:24])
        if w > 0 and h > 0:
            return int(w), int(h)
        return default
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
            if marker in (0xD9, 0xDA):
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
    """Build OEBPS/cover.xhtml using full-bleed SVG cover wrapper."""
    esc_lang = html.escape(lang_profiles.normalize_target_lang(target_lang), quote=True)
    esc_title = html.escape(strip_xml_control_chars(title), quote=False)
    esc_href = html.escape(strip_xml_control_chars(cover_href), quote=True)
    w, h = _parse_image_dimensions(cover_bytes)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_lang}" lang="{esc_lang}">
  <head>
    <meta charset="utf-8" />
    <title>{esc_title} - Cover</title>
    <style type="text/css">
      @page {{ margin: 0; padding: 0; }}
      html, body {{ margin: 0; padding: 0; width: 100%; height: 100%; }}
      svg {{ display: block; width: 100%; height: 100%; }}
    </style>
  </head>
  <body epub:type="cover">
    <svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="100%" height="100%" viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMid meet">
      <image width="{w}" height="{h}" preserveAspectRatio="xMidYMid meet" href="{esc_href}" />
    </svg>
  </body>
</html>
"""


def _build_nav_xhtml(
    title: str,
    chapter_entries: list[dict[str, Any]],
    *,
    target_lang: str = "en",
    has_cover: bool = False,
) -> str:
    """Build OEBPS/nav.xhtml with EPUB 3 Table of Contents and Landmarks."""
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    dir_attr = ' dir="rtl"' if target_profile.rtl else ""
    esc_lang = html.escape(resolved_target, quote=True)
    esc_title = html.escape(strip_xml_control_chars(title), quote=False)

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
    <title>{esc_title} - Table of Contents</title>
    <link rel="stylesheet" type="text/css" href="styles/book.css" />
  </head>
  <body{dir_attr}>
    <nav epub:type="toc" id="toc">
      <h1 class="toc-title">{esc_title}</h1>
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
    chapter_entries: list[dict[str, Any]],
) -> str:
    """Build OEBPS/toc.ncx for legacy reader compatibility."""
    esc_uid = html.escape(strip_xml_control_chars(book_id), quote=True)
    esc_title = html.escape(strip_xml_control_chars(title), quote=False)
    esc_author = html.escape(strip_xml_control_chars(author), quote=False)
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
    <meta name="dtb:uid" content="{esc_uid}" />
    <meta name="dtb:depth" content="1" />
    <meta name="dtb:totalPageCount" content="0" />
    <meta name="dtb:maxPageNumber" content="0" />
  </head>
  <docTitle>
    <text>{esc_title}</text>
  </docTitle>
  <docAuthor>
    <text>{esc_author}</text>
  </docAuthor>
  <navMap>
{nav_map_block}
  </navMap>
</ncx>
"""


def _build_content_opf(
    *,
    book_id: str,
    title: str,
    author: str,
    modified_iso: str,
    chapter_entries: list[dict[str, Any]],
    total_audio_sec: float,
    target_lang: str = "en",
    cover_href: str | None = None,
    cover_media_type: str | None = None,
) -> str:
    """Build OEBPS/content.opf with EPUB 3 SMIL Media Overlay metadata and manifest wiring."""
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    esc_lang = html.escape(resolved_target, quote=False)
    esc_lang_attr = html.escape(resolved_target, quote=True)
    esc_title = html.escape(strip_xml_control_chars(title), quote=False)
    esc_author = html.escape(strip_xml_control_chars(author), quote=False)
    esc_uid = html.escape(strip_xml_control_chars(book_id), quote=False)

    metadata_lines = [
        f'    <dc:identifier id="bookid">{esc_uid}</dc:identifier>',
        f"    <dc:title>{esc_title}</dc:title>",
        f"    <dc:creator>{esc_author}</dc:creator>",
        f"    <dc:language>{esc_lang}</dc:language>",
        f'    <meta property="dcterms:modified">{modified_iso}</meta>',
    ]
    if cover_href:
        metadata_lines.append('    <meta name="cover" content="cover-image" />')

    synced_entries = [e for e in chapter_entries if e.get("smil_id")]
    if synced_entries:
        for entry in synced_entries:
            smil_id = html.escape(str(entry["smil_id"]), quote=True)
            dur_clock = format_smil_clock(float(entry.get("duration_sec") or 0.0))
            metadata_lines.append(
                f'    <meta property="media:duration" refines="#{smil_id}">{dur_clock}</meta>'
            )
        metadata_lines.append(
            f'    <meta property="media:duration">{format_smil_clock(total_audio_sec)}</meta>'
        )
        metadata_lines.append(
            '    <meta property="media:active-class">-epub-media-overlay-active</meta>'
        )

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

    spine_items = (
        ['    <itemref idref="cover-page" />', '    <itemref idref="nav" />']
        if (cover_href and cover_media_type)
        else ['    <itemref idref="nav" />']
    )

    for entry in chapter_entries:
        item_id = html.escape(str(entry["id"]), quote=True)
        href = html.escape(str(entry["href"]), quote=True)
        smil_id = str(entry.get("smil_id") or "")
        if smil_id:
            esc_smil_id = html.escape(smil_id, quote=True)
            esc_smil_href = html.escape(str(entry["smil_href"]), quote=True)
            esc_audio_id = html.escape(str(entry["audio_id"]), quote=True)
            esc_audio_href = html.escape(str(entry["audio_href"]), quote=True)
            manifest_items.append(
                f'    <item id="{item_id}" href="{href}" '
                f'media-type="application/xhtml+xml" media-overlay="{esc_smil_id}" />'
            )
            manifest_items.append(
                f'    <item id="{esc_smil_id}" href="{esc_smil_href}" '
                f'media-type="application/smil+xml" />'
            )
            manifest_items.append(
                f'    <item id="{esc_audio_id}" href="{esc_audio_href}" '
                f'media-type="audio/mpeg" />'
            )
        else:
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


def _resolve_cover(
    work_book_dir: Path, cover_path: Path | None
) -> tuple[str | None, str | None, bytes | None]:
    """Resolve explicit or auto-discovered cover image bytes and EPUB href."""
    chosen: Path | None = None
    if cover_path is not None:
        cand = Path(cover_path)
        if not cand.is_file():
            raise FileNotFoundError(f"Cover image not found: {cand}")
        chosen = cand
    else:
        for ext in (".png", ".jpg", ".jpeg"):
            cand = Path(work_book_dir) / f"cover{ext}"
            if cand.is_file():
                chosen = cand
                break
    if chosen is None:
        return None, None, None
    ext = chosen.suffix.lower()
    media_type = _COVER_MEDIA_TYPES.get(ext)
    if not media_type:
        raise ValueError(
            f"Unsupported cover image format {ext!r}; expected .jpg, .jpeg, or .png."
        )
    return f"images/cover{ext}", media_type, chosen.read_bytes()


def export_read_along_epub(
    work_book_dir: Path,
    out_epub: Path,
    *,
    title: str = "",
    author: str = "Unknown",
    target_lang: str = "en",
    cover_path: Path | None = None,
) -> dict[str, Any]:
    """Build a synchronized EPUB 3 Read-Along archive with SMIL 3.0 Media Overlays."""
    book_dir = Path(work_book_dir)
    chapters, tr_meta = _load_translated_chapters(book_dir)

    meta_json: dict[str, Any] = {}
    meta_path = book_dir / "meta.json"
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta_json = loaded
        except (OSError, json.JSONDecodeError):
            pass

    resolved_title = strip_xml_control_chars(
        (title or "").strip()
        or str(meta_json.get("en_title") or meta_json.get("title") or "").strip()
        or str(tr_meta.get("en_title") or tr_meta.get("title") or "").strip()
        or Path(out_epub).stem.replace("_", " ").replace("-", " ").strip().title()
        or book_dir.name
    ).strip() or "Untitled Read-Along"

    raw_author = (author or "").strip()
    if not raw_author or raw_author == "Unknown":
        meta_author = str(
            meta_json.get("author") or tr_meta.get("author") or ""
        ).strip()
        raw_author = meta_author or raw_author or "Unknown"
    resolved_author = strip_xml_control_chars(raw_author).strip() or "Unknown"

    raw_lang = (target_lang or "").strip() or str(tr_meta.get("target_lang") or "en").strip() or "en"
    resolved_target = lang_profiles.normalize_target_lang(raw_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)

    cover_href, cover_media_type, cover_bytes = _resolve_cover(book_dir, cover_path)

    book_id = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_DNS, f'{resolved_title}:{resolved_author}:smil')}"
    modified_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    css_text = READ_ALONG_CSS + (RTL_CSS if target_profile.rtl else "")

    out_path = Path(out_epub)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_epub = out_path.with_name(
        f"{out_path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
    )

    chapter_entries: list[dict[str, Any]] = []
    xml_docs_to_validate: list[tuple[str, str]] = []
    total_audio_sec = 0.0
    synced_count = 0
    used_indices: set[int] = set()

    try:
        with zipfile.ZipFile(tmp_epub, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            mimetype_info = zipfile.ZipInfo("mimetype")
            mimetype_info.compress_type = zipfile.ZIP_STORED
            zf.writestr(mimetype_info, b"application/epub+zip")

            container_xml = _build_container_xml()
            xml_docs_to_validate.append(("META-INF/container.xml", container_xml))
            zf.writestr("META-INF/container.xml", container_xml.encode("utf-8"))

            zf.writestr("OEBPS/styles/book.css", css_text.encode("utf-8"))

            if cover_href and cover_bytes is not None:
                zf.writestr(f"OEBPS/{cover_href}", cover_bytes)
                cover_xhtml = _build_cover_xhtml(
                    resolved_title,
                    cover_href,
                    target_lang=resolved_target,
                    cover_bytes=cover_bytes,
                )
                xml_docs_to_validate.append(("OEBPS/cover.xhtml", cover_xhtml))
                zf.writestr("OEBPS/cover.xhtml", cover_xhtml.encode("utf-8"))

            for pos, chapter in enumerate(chapters, start=1):
                raw_idx = int(chapter.get("index") or pos)
                file_idx = raw_idx if raw_idx not in used_indices else pos
                while file_idx in used_indices:
                    file_idx += 1
                used_indices.add(file_idx)

                ch_stem = f"ch_{file_idx:04d}"
                xhtml_rel = f"text/{ch_stem}.xhtml"
                xhtml_archive = f"OEBPS/{xhtml_rel}"

                heading, xhtml_text, sentences_meta = _render_chapter_xhtml(
                    chapter, raw_idx, target_lang=resolved_target
                )
                xml_docs_to_validate.append((xhtml_archive, xhtml_text))
                zf.writestr(xhtml_archive, xhtml_text.encode("utf-8"))

                entry: dict[str, Any] = {
                    "index": raw_idx,
                    "id": ch_stem,
                    "href": xhtml_rel,
                    "title": heading,
                    "smil_id": "",
                    "smil_href": "",
                    "audio_id": "",
                    "audio_href": "",
                    "duration_sec": 0.0,
                }

                audio_file = _find_chapter_audio(book_dir, raw_idx)
                if audio_file is not None:
                    timings = load_chapter_timings(book_dir, raw_idx)
                    fallback_sec = audiobook.probe_duration_ms(audio_file) / 1000.0
                    clips, ch_dur_sec = _align_sentence_clips(
                        sentences_meta, timings, fallback_sec
                    )
                    if clips:
                        smil_id = f"smil_{ch_stem}"
                        smil_rel = f"smil/{ch_stem}.smil"
                        audio_id = f"audio_{ch_stem}"
                        audio_rel = f"audio/{ch_stem}.mp3"

                        smil_xml = _build_smil_xml(
                            text_href=f"../{xhtml_rel}",
                            audio_href=f"../{audio_rel}",
                            clips=clips,
                        )
                        xml_docs_to_validate.append((f"OEBPS/{smil_rel}", smil_xml))
                        zf.writestr(f"OEBPS/{smil_rel}", smil_xml.encode("utf-8"))

                        audio_info = zipfile.ZipInfo(f"OEBPS/{audio_rel}")
                        audio_info.compress_type = zipfile.ZIP_STORED
                        zf.writestr(audio_info, audio_file.read_bytes())

                        entry["smil_id"] = smil_id
                        entry["smil_href"] = smil_rel
                        entry["audio_id"] = audio_id
                        entry["audio_href"] = audio_rel
                        entry["duration_sec"] = ch_dur_sec
                        total_audio_sec += ch_dur_sec
                        synced_count += 1

                chapter_entries.append(entry)

            nav_xhtml = _build_nav_xhtml(
                resolved_title,
                chapter_entries,
                target_lang=resolved_target,
                has_cover=bool(cover_href),
            )
            xml_docs_to_validate.append(("OEBPS/nav.xhtml", nav_xhtml))
            zf.writestr("OEBPS/nav.xhtml", nav_xhtml.encode("utf-8"))

            toc_ncx = _build_toc_ncx(
                book_id=book_id,
                title=resolved_title,
                author=resolved_author,
                chapter_entries=chapter_entries,
            )
            xml_docs_to_validate.append(("OEBPS/toc.ncx", toc_ncx))
            zf.writestr("OEBPS/toc.ncx", toc_ncx.encode("utf-8"))

            content_opf = _build_content_opf(
                book_id=book_id,
                title=resolved_title,
                author=resolved_author,
                modified_iso=modified_iso,
                chapter_entries=chapter_entries,
                total_audio_sec=total_audio_sec,
                target_lang=resolved_target,
                cover_href=cover_href,
                cover_media_type=cover_media_type,
            )
            xml_docs_to_validate.append(("OEBPS/content.opf", content_opf))
            zf.writestr("OEBPS/content.opf", content_opf.encode("utf-8"))

        # Validate every generated XML / XHTML / SMIL / OPF / NCX document before committing atomically.
        for doc_name, doc_content in xml_docs_to_validate:
            try:
                ET.fromstring(doc_content)
            except ET.ParseError as exc:
                raise ValueError(
                    f"Generated invalid XML in Read-Along EPUB member {doc_name}: {exc}"
                ) from exc

        app_paths.replace_file_with_retry(tmp_epub, out_path)
    finally:
        if tmp_epub.exists():
            try:
                tmp_epub.unlink()
            except OSError:
                pass

    return {
        "out": str(out_path),
        "title": resolved_title,
        "author": resolved_author,
        "target_lang": resolved_target,
        "chapter_count": len(chapter_entries),
        "synced_chapters": synced_count,
        "text_only_chapters": len(chapter_entries) - synced_count,
        "total_duration_sec": round(total_audio_sec, 3),
        "total_duration_clock": format_smil_clock(total_audio_sec),
        "has_cover": bool(cover_href),
    }
