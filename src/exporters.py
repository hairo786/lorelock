"""Multi-format exporters for LoreLock Studio: Standalone HTML5, Bilingual HTML/MD, and EPUB 3."""

from __future__ import annotations

import base64
import html
import importlib
import json
import os
import re
import shutil
import sys
import threading
import uuid
from itertools import zip_longest
from pathlib import Path
from typing import Any

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

try:
    import app_paths
except ImportError:
    from src import app_paths
try:
    from bilingual_epub import align_paragraphs
except ImportError:
    from src.bilingual_epub import align_paragraphs
import cover_generator
import lang_profiles
import qa_utils

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

_RTL_LANG_CODES = frozenset({"ar", "he", "iw", "fa", "ur", "ps", "sd", "yi", "ug"})
_COVER_EXTENSIONS = (".png", ".jpg", ".jpeg")
_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _normalize_lang_code(raw: Any, *, default: str, for_source: bool = False) -> str:
    """Normalize a language code/alias cleanly, tolerating extended ISO codes like he/fa/ur."""
    text = str(raw or "").strip()
    if not text:
        return default
    try:
        if for_source:
            norm = lang_profiles.normalize_source_lang(text)
            if norm and norm != "auto":
                return norm
        else:
            return lang_profiles.normalize_target_lang(text)
    except ValueError:
        pass
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "", text).lower().replace("_", "-")
    if not cleaned or cleaned == "auto":
        return default
    return cleaned


def _is_rtl_lang(lang_code: str) -> bool:
    """Return True for RTL target/source languages (ar, he, fa, ur, etc.)."""
    primary = (lang_code or "").strip().lower().replace("_", "-").split("-")[0]
    if primary in _RTL_LANG_CODES:
        return True
    try:
        return bool(lang_profiles.get_target_language_profile(primary).rtl)
    except ValueError:
        return False


def _lang_badge_label(lang_code: str) -> str:
    """Return an uppercase short language label (e.g. 'ZH', 'JA', 'KO', 'EN', 'AR')."""
    primary = (lang_code or "en").strip().replace("_", "-").split("-")[0]
    return (primary or "EN").upper()


def _safe_profile_target_lang(lang_code: str) -> str:
    """Return a target_lang accepted by lang_profiles (falling back to 'en' for extended codes)."""
    try:
        return lang_profiles.normalize_target_lang(lang_code)
    except ValueError:
        return "en"


def _resolve_target_lang(raw_payload: Any, explicit_target_lang: str | None = None) -> str:
    """Resolve target language from explicit arg, translated.json metadata, or chapter entries."""
    if explicit_target_lang is not None and str(explicit_target_lang).strip():
        return _normalize_lang_code(explicit_target_lang, default="en")
    if isinstance(raw_payload, dict):
        meta = raw_payload.get("metadata")
        if isinstance(meta, dict) and str(meta.get("target_lang") or "").strip():
            return _normalize_lang_code(meta.get("target_lang"), default="en")
        chapters = raw_payload.get("chapters")
        if isinstance(chapters, list):
            for ch in chapters:
                if isinstance(ch, dict) and str(ch.get("target_lang") or "").strip():
                    return _normalize_lang_code(ch.get("target_lang"), default="en")
    elif isinstance(raw_payload, list):
        for ch in raw_payload:
            if isinstance(ch, dict) and str(ch.get("target_lang") or "").strip():
                return _normalize_lang_code(ch.get("target_lang"), default="en")
    return "en"


def _resolve_source_lang(
    raw_translated: Any,
    raw_chapters: Any = None,
    explicit_source_lang: str | None = None,
    sample_text: str = "",
) -> str:
    """Resolve source language from explicit arg, metadata, chapter entries, or text detection."""
    if explicit_source_lang is not None and str(explicit_source_lang).strip():
        cand = str(explicit_source_lang).strip().lower()
        if cand != "auto":
            return _normalize_lang_code(cand, default="zh", for_source=True)

    for payload in (raw_translated, raw_chapters):
        if isinstance(payload, dict):
            meta = payload.get("metadata")
            if isinstance(meta, dict):
                val = str(meta.get("source_lang") or "").strip()
                if val and val.lower() != "auto":
                    return _normalize_lang_code(val, default="zh", for_source=True)
            items = payload.get("chapters")
        elif isinstance(payload, list):
            items = payload
        else:
            items = None
        if isinstance(items, list):
            for ch in items:
                if isinstance(ch, dict):
                    val = str(ch.get("source_lang") or "").strip()
                    if val and val.lower() != "auto":
                        return _normalize_lang_code(val, default="zh", for_source=True)

    if sample_text and sample_text.strip():
        try:
            detected = lang_profiles.detect_source_language(sample_text)
            if detected:
                return detected
        except Exception:
            pass
    return "zh"


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text atomically via a unique temp file and retry-safe replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(
        f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
    )
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        app_paths.replace_file_with_retry(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _load_translated_payload(translated_json_path: Path) -> tuple[Any, list[dict[str, Any]]]:
    """Load raw translated.json payload and sorted chapter records."""
    if not translated_json_path.is_file():
        raise FileNotFoundError(f"Translated JSON not found: {translated_json_path}")
    raw = json.loads(translated_json_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        chapters = raw.get("chapters", [])
    elif isinstance(raw, list):
        chapters = raw
    else:
        raise ValueError(f"Unsupported translated JSON structure: {translated_json_path}")
    if not isinstance(chapters, list):
        raise ValueError(f"Expected chapters list in: {translated_json_path}")
    sorted_chapters = sorted(
        (ch for ch in chapters if isinstance(ch, dict)),
        key=lambda ch: int(ch.get("index", 0)),
    )
    return raw, sorted_chapters


def _load_translated_chapters(translated_json_path: Path) -> list[dict[str, Any]]:
    """Load and sort chapter records from translated.json."""
    _, chapters = _load_translated_payload(translated_json_path)
    return chapters


def _load_raw_chapters_payload(
    chapters_json_path: Path,
) -> tuple[Any, dict[int, dict[str, Any]]]:
    """Load raw chapters JSON payload and map chapters by integer index."""
    if not chapters_json_path.is_file():
        raise FileNotFoundError(f"Chapters JSON not found: {chapters_json_path}")
    raw = json.loads(chapters_json_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("chapters", [])
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"Unsupported chapters JSON structure: {chapters_json_path}")
    by_index: dict[int, dict[str, Any]] = {}
    for ch in items:
        if isinstance(ch, dict) and "index" in ch:
            by_index[int(ch["index"])] = ch
    return raw, by_index


def _load_raw_chapters_by_index(chapters_json_path: Path) -> dict[int, dict[str, Any]]:
    """Load raw chapters keyed by integer chapter index."""
    _, by_index = _load_raw_chapters_payload(chapters_json_path)
    return by_index


def _format_html5_inline(
    text: str,
    footnotes: list[dict[str, str]],
    epub_mod: Any,
    chapter_prefix: str,
) -> str:
    """Escape HTML, apply balanced bold/italic markup, and emit interactive footnote buttons."""
    strip_fn = getattr(epub_mod, "_strip_ctrl_preserving_tl_refs", None)
    cleaned = strip_fn(text, bool(footnotes)) if callable(strip_fn) else text
    escaped = html.escape(cleaned, quote=False)
    emph_fn = getattr(epub_mod, "format_inline_emphasis", None)
    if callable(emph_fn):
        formatted = emph_fn(escaped)
    else:
        formatted = epub_mod.BOLD_RE.sub(r"<strong>\1</strong>", escaped)
        formatted = epub_mod.ITALIC_RE.sub(r"<em>\1</em>", formatted)
    if footnotes:
        def _replace_ref(match: re.Match[str]) -> str:
            idx = int(match.group(1))
            if 0 <= idx < len(footnotes):
                fn = footnotes[idx]
                dom_id = html.escape(f"{chapter_prefix}-{fn['id']}", quote=True)
                fn_num = html.escape(fn["num"], quote=False)
                fn_note = html.escape(fn["note"], quote=True)
                return (
                    f'<button type="button" class="tl-ref" data-target="{dom_id}" '
                    f'data-note="{fn_note}" aria-expanded="false">[{fn_num}]</button>'
                )
            return ""

        formatted = epub_mod.TL_PLACEHOLDER_RE.sub(_replace_ref, formatted)
    return formatted


def _render_html5_body(
    body: str,
    footnotes: list[dict[str, str]],
    epub_mod: Any,
    chapter_prefix: str,
) -> str:
    """Render chapter body blocks into semantic HTML5 paragraphs, system boxes, and scene breaks."""
    if not body.strip():
        return "<p></p>"

    blocks = [blk.strip() for blk in re.split(r"\n\s*\n+", body.strip()) if blk.strip()]
    rendered: list[str] = []
    pending_system: list[str] = []

    def _flush_system() -> None:
        if not pending_system:
            return
        rendered.append('<div class="system-box" role="note" aria-label="System Notice">')
        for sys_line in pending_system:
            rendered.append(
                f"  <p>{_format_html5_inline(sys_line, footnotes, epub_mod, chapter_prefix)}</p>"
            )
        rendered.append("</div>")
        pending_system.clear()

    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if lines and all(epub_mod._is_system_line(line) for line in lines):
            pending_system.extend(lines)
            continue

        _flush_system()

        if len(lines) == 1 and epub_mod.SCENE_BREAK_RE.match(lines[0]):
            rendered.append('<hr class="scene-break" />')
            continue

        if any(epub_mod._is_system_line(line) for line in lines):
            prose_group: list[str] = []
            for line in lines:
                if epub_mod._is_system_line(line):
                    if prose_group:
                        joined = "<br />\n  ".join(
                            _format_html5_inline(item, footnotes, epub_mod, chapter_prefix)
                            for item in prose_group
                        )
                        rendered.append(f"<p>{joined}</p>")
                        prose_group.clear()
                    pending_system.append(line)
                else:
                    _flush_system()
                    prose_group.append(line)
            _flush_system()
            if prose_group:
                joined = "<br />\n  ".join(
                    _format_html5_inline(item, footnotes, epub_mod, chapter_prefix)
                    for item in prose_group
                )
                rendered.append(f"<p>{joined}</p>")
            continue

        joined = "<br />\n  ".join(
            _format_html5_inline(line, footnotes, epub_mod, chapter_prefix) for line in lines
        )
        rendered.append(f"<p>{joined}</p>")

    _flush_system()
    return "\n".join(rendered)


def export_standalone_html(
    translated_json_path: Path,
    out_html_path: Path,
    *,
    title: str,
    author: str = "Unknown",
    genre: str = "",
    description: str = "",
    cover_path: Path | None = None,
    target_lang: str | None = None,
    illustrations_dir: Path | None = None,
) -> Path:
    """Export a self-contained offline HTML5 novel reader with themes, TOC, footnotes, and bookmarks."""
    epub_mod = importlib.import_module("04_export_epub")
    raw_payload, chapters = _load_translated_payload(translated_json_path)
    resolved_target = _resolve_target_lang(raw_payload, target_lang)
    target_rtl = _is_rtl_lang(resolved_target)
    profile_target = _safe_profile_target_lang(resolved_target)
    illustrations_by_chapter = epub_mod.load_illustrations_manifest(
        illustrations_dir, translated_json_path
    )

    resolved_title = (title or "").strip() or "Untitled Novel"
    resolved_author = (author or "").strip() or "Unknown"
    resolved_genre = (genre or "").strip()
    resolved_desc = (description or "").strip()

    cover_data_uri = ""
    if cover_path is not None and cover_path.is_file():
        mime = _MIME_BY_EXT.get(cover_path.suffix.lower())
        if mime:
            encoded = base64.b64encode(cover_path.read_bytes()).decode("ascii")
            cover_data_uri = f"data:{mime};base64,{encoded}"

    toc_items: list[str] = []
    article_blocks: list[str] = []

    for pos, ch in enumerate(chapters, start=1):
        ch_idx = int(ch.get("index", pos))
        ch_dom_id = f"chapter-{ch_idx}-{pos}"
        heading, body = epub_mod._extract_heading_and_body(
            ch, target_lang=profile_target
        )
        body_with_refs, footnotes = epub_mod._prepare_chapter_footnotes(
            body, ch.get("tl_notes")
        )
        body_html = _render_html5_body(body_with_refs, footnotes, epub_mod, ch_dom_id)

        ill_blocks: list[str] = []
        for ill in illustrations_by_chapter.get(ch_idx, []):
            img_path: Path = ill["path"]
            mime = ill["media_type"]
            b64_img = base64.b64encode(img_path.read_bytes()).decode("ascii")
            caption = str(ill.get("caption") or "").strip()
            alt_text = html.escape(caption or ill["filename"], quote=True)
            cap_html = (
                f"<figcaption>{html.escape(caption, quote=False)}</figcaption>"
                if caption
                else ""
            )
            ill_blocks.append(
                f'<figure class="chapter-illustration">'
                f'<img src="data:{mime};base64,{b64_img}" alt="{alt_text}" />'
                f"{cap_html}</figure>"
            )
        illustrations_html = ("\n".join(ill_blocks) + "\n") if ill_blocks else ""

        notes_html = ""
        if footnotes:
            note_rows = []
            for fn in footnotes:
                dom_id = html.escape(f"{ch_dom_id}-{fn['id']}", quote=True)
                fn_num = html.escape(fn["num"], quote=False)
                fn_note = html.escape(fn["note"], quote=False)
                note_rows.append(
                    f'<aside id="{dom_id}" class="tl-note"><strong>[{fn_num}]</strong> {fn_note}</aside>'
                )
            notes_html = (
                '<details class="tl-notes-panel" open>'
                f"<summary>Translator Notes ({len(footnotes)})</summary>"
                + "\n".join(note_rows)
                + "</details>"
            )

        esc_heading = html.escape(heading, quote=False)
        toc_items.append(
            f'<li><a href="#{ch_dom_id}" data-ch="{ch_dom_id}">{esc_heading}</a></li>'
        )
        article_blocks.append(
            f'<article class="chapter" id="{ch_dom_id}" data-title="{html.escape(heading, quote=True)}">\n'
            f'<h2 class="chapter-title">{esc_heading}</h2>\n'
            f"{illustrations_html}"
            f"{body_html}\n"
            f"{notes_html}\n"
            "</article>"
        )

    cover_html = (
        f'<img class="hero-cover" src="{cover_data_uri}" alt="{html.escape(resolved_title, quote=True)} cover" />'
        if cover_data_uri
        else ""
    )
    genre_html = (
        f'<div class="hero-genre">{html.escape(resolved_genre, quote=False)}</div>'
        if resolved_genre
        else ""
    )
    desc_html = (
        f'<p class="hero-desc">{html.escape(resolved_desc, quote=False)}</p>'
        if resolved_desc
        else ""
    )

    storage_key = "lorelock_reader_" + re.sub(r"[^a-z0-9]+", "_", resolved_title.lower()).strip("_")
    dir_attr = ' dir="rtl"' if target_rtl else ""
    esc_lang = html.escape(resolved_target, quote=True)
    rtl_css = (
        """
    html[dir="rtl"] body,
    html[dir="rtl"] main.reader,
    html[dir="rtl"] article.chapter {
      direction: rtl;
      text-align: right;
    }
    html[dir="rtl"] aside#toc-sidebar {
      border-right: none;
      border-left: 1px solid var(--border);
    }
    html[dir="rtl"] .system-box {
      border-left: none;
      border-right: 3px solid var(--sys-border);
    }"""
        if target_rtl
        else ""
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="{esc_lang}"{dir_attr} data-theme="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(resolved_title, quote=False)} — LoreLock Reader</title>
  <style>
    :root {{
      --bg: #12151c;
      --surface: #1a1f2b;
      --surface-2: #222938;
      --text: #e6e8ee;
      --muted: #9aa4b8;
      --accent: #e0b35a;
      --border: #2c3446;
      --sys-bg: #182234;
      --sys-border: #4e88d6;
      --font-size: 18px;
    }}
    html[data-theme="sepia"] {{
      --bg: #f4ecd8;
      --surface: #ebe0c6;
      --surface-2: #e2d4b4;
      --text: #3b2f22;
      --muted: #72614d;
      --accent: #9b5218;
      --border: #d4c4a2;
      --sys-bg: #e7dac0;
      --sys-border: #8a5a2b;
    }}
    html[data-theme="light"] {{
      --bg: #fafafa;
      --surface: #ffffff;
      --surface-2: #f1f3f6;
      --text: #1c2026;
      --muted: #5d6675;
      --accent: #1d5bbf;
      --border: #dde2ea;
      --sys-bg: #eef3fa;
      --sys-border: #2c68c4;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: Georgia, "Palatino Linotype", "Book Antiqua", serif;
      line-height: 1.75;
    }}
    #progress-bar {{
      position: fixed;
      top: 0; left: 0;
      height: 3px;
      width: 0%;
      background: var(--accent);
      z-index: 100;
      transition: width 0.1s linear;
    }}
    header.topbar {{
      position: sticky;
      top: 0;
      z-index: 50;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      padding: 0.6rem 1rem;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.6rem;
      font-family: system-ui, -apple-system, Segoe UI, sans-serif;
      font-size: 14px;
    }}
    .topbar-group {{ display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }}
    .btn {{
      background: var(--surface-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.35rem 0.7rem;
      cursor: pointer;
      font-size: 13px;
    }}
    .btn:hover {{ border-color: var(--accent); }}
    .btn.active {{ border-color: var(--accent); color: var(--accent); font-weight: 600; }}
    .layout {{
      display: flex;
      min-height: calc(100vh - 52px);
    }}
    aside#toc-sidebar {{
      width: 300px;
      flex-shrink: 0;
      background: var(--surface);
      border-right: 1px solid var(--border);
      padding: 1rem;
      max-height: calc(100vh - 52px);
      overflow-y: auto;
      position: sticky;
      top: 52px;
      font-family: system-ui, -apple-system, Segoe UI, sans-serif;
      font-size: 14px;
    }}
    body.toc-collapsed aside#toc-sidebar {{ display: none; }}
    #toc-sidebar h3 {{ margin: 0 0 0.75rem; font-size: 0.95rem; color: var(--accent); }}
    #toc-sidebar ol {{ margin: 0; padding-left: 1.2rem; }}
    #toc-sidebar li {{ margin: 0.35rem 0; }}
    #toc-sidebar a {{ color: var(--muted); text-decoration: none; }}
    #toc-sidebar a:hover, #toc-sidebar a.active {{ color: var(--accent); }}
    main.reader {{
      flex: 1;
      max-width: 780px;
      margin: 0 auto;
      padding: 2rem 1.4rem 5rem;
      font-size: var(--font-size);
    }}
    .hero {{
      display: flex;
      flex-wrap: wrap;
      gap: 1.5rem;
      align-items: center;
      padding-bottom: 2rem;
      margin-bottom: 2.5rem;
      border-bottom: 1px solid var(--border);
    }}
    .hero-cover {{
      width: 170px;
      border-radius: 8px;
      border: 1px solid var(--border);
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    }}
    .hero-meta {{ flex: 1; min-width: 220px; }}
    .hero-genre {{
      display: inline-block;
      font-family: system-ui, sans-serif;
      font-size: 0.75rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--accent);
      margin-bottom: 0.4rem;
    }}
    .hero h1 {{ margin: 0 0 0.35rem; font-size: 1.9rem; line-height: 1.25; }}
    .hero-author {{ color: var(--muted); font-style: italic; margin-bottom: 0.8rem; }}
    .hero-desc {{ font-size: 0.95rem; color: var(--muted); margin: 0; }}
    article.chapter {{ margin-bottom: 4rem; padding-bottom: 2.5rem; border-bottom: 1px solid var(--border); }}
    h2.chapter-title {{
      font-size: 1.45em;
      line-height: 1.3;
      color: var(--accent);
      margin: 0 0 1.4rem;
    }}
    article.chapter p {{ margin: 0 0 1.05em; }}
    .system-box {{
      background: var(--sys-bg);
      border-left: 3px solid var(--sys-border);
      padding: 0.75rem 1rem;
      margin: 1.2em 0;
      border-radius: 4px;
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: 0.88em;
      line-height: 1.5;
    }}
    .system-box p {{ margin: 0.25em 0; }}
    hr.scene-break {{
      border: none;
      border-top: 1px solid var(--border);
      width: 36%;
      margin: 1.8em auto;
    }}
    button.tl-ref {{
      background: none;
      border: none;
      color: var(--accent);
      cursor: pointer;
      font-size: 0.75em;
      vertical-align: super;
      padding: 0 2px;
      font-weight: 600;
    }}
    .tl-popover {{
      display: none;
      position: fixed;
      bottom: 1.2rem;
      right: 1.2rem;
      max-width: 380px;
      background: var(--surface);
      border: 1px solid var(--accent);
      border-radius: 8px;
      padding: 0.85rem 1rem;
      box-shadow: 0 12px 30px rgba(0,0,0,0.4);
      z-index: 90;
      font-family: system-ui, sans-serif;
      font-size: 14px;
    }}
    .tl-popover.open {{ display: block; }}
    .tl-notes-panel {{
      margin-top: 2rem;
      padding: 0.85rem 1rem;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 6px;
      font-family: system-ui, sans-serif;
      font-size: 0.85rem;
    }}
    .tl-notes-panel summary {{ cursor: pointer; font-weight: 600; color: var(--accent); }}
    .tl-note {{ margin-top: 0.55rem; color: var(--muted); }}
    .tl-note.highlight {{ color: var(--text); }}
    figure.chapter-illustration {{
      margin: 1.4rem auto;
      text-align: center;
    }}
    figure.chapter-illustration img {{
      max-width: 100%;
      height: auto;
      border-radius: 6px;
      border: 1px solid var(--border);
    }}
    figure.chapter-illustration figcaption {{
      margin-top: 0.45rem;
      font-size: 0.85rem;
      color: var(--muted);
    }}{rtl_css}
    @media (max-width: 860px) {{
      aside#toc-sidebar {{ position: fixed; left: 0; top: 52px; bottom: 0; z-index: 40; }}
    }}
  </style>
</head>
<body>
  <div id="progress-bar"></div>
  <header class="topbar">
    <div class="topbar-group">
      <button type="button" class="btn" id="toggle-toc">TOC</button>
      <strong>{html.escape(resolved_title, quote=False)}</strong>
    </div>
    <div class="topbar-group">
      <button type="button" class="btn theme-btn" data-theme="dark">Dark</button>
      <button type="button" class="btn theme-btn" data-theme="sepia">Sepia</button>
      <button type="button" class="btn theme-btn" data-theme="light">Light</button>
      <label style="display:flex;align-items:center;gap:0.35rem;">
        Size <input type="range" id="font-slider" min="14" max="24" value="18" />
      </label>
      <button type="button" class="btn" id="save-bookmark">Bookmark</button>
      <button type="button" class="btn" id="resume-bookmark">Resume</button>
    </div>
  </header>
  <div class="layout">
    <aside id="toc-sidebar">
      <h3>Chapters ({len(chapters)})</h3>
      <ol>{"".join(toc_items)}</ol>
    </aside>
    <main class="reader">
      <section class="hero">
        {cover_html}
        <div class="hero-meta">
          {genre_html}
          <h1>{html.escape(resolved_title, quote=False)}</h1>
          <div class="hero-author">by {html.escape(resolved_author, quote=False)}</div>
          {desc_html}
        </div>
      </section>
      {"".join(article_blocks)}
    </main>
  </div>
  <div id="tl-popover" class="tl-popover" role="dialog" aria-live="polite">
    <div id="tl-popover-body"></div>
    <div style="margin-top:0.5rem;text-align:right;">
      <button type="button" class="btn" id="tl-popover-close">Close</button>
    </div>
  </div>
  <script>
    (function() {{
      const KEY = {json.dumps(storage_key)};
      const root = document.documentElement;
      const body = document.body;
      const slider = document.getElementById("font-slider");
      const progressBar = document.getElementById("progress-bar");
      const popover = document.getElementById("tl-popover");
      const popoverBody = document.getElementById("tl-popover-body");

      function loadState() {{
        try {{ return JSON.parse(localStorage.getItem(KEY) || "{{}}"); }} catch {{ return {{}}; }}
      }}
      function saveState(patch) {{
        try {{
          const next = Object.assign(loadState(), patch);
          localStorage.setItem(KEY, JSON.stringify(next));
        }} catch {{}}
      }}

      const st = loadState();
      if (st.theme) setTheme(st.theme, false);
      if (st.fontSize) setFontSize(st.fontSize, false);
      if (st.tocCollapsed) body.classList.add("toc-collapsed");

      function setTheme(theme, persist = true) {{
        root.setAttribute("data-theme", theme);
        document.querySelectorAll(".theme-btn").forEach(b => {{
          b.classList.toggle("active", b.dataset.theme === theme);
        }});
        if (persist) saveState({{ theme }});
      }}
      function setFontSize(px, persist = true) {{
        const val = Math.max(14, Math.min(24, Number(px) || 18));
        root.style.setProperty("--font-size", val + "px");
        slider.value = String(val);
        if (persist) saveState({{ fontSize: val }});
      }}

      document.querySelectorAll(".theme-btn").forEach(btn => {{
        btn.addEventListener("click", () => setTheme(btn.dataset.theme));
      }});
      slider.addEventListener("input", () => setFontSize(slider.value));
      document.getElementById("toggle-toc").addEventListener("click", () => {{
        body.classList.toggle("toc-collapsed");
        saveState({{ tocCollapsed: body.classList.contains("toc-collapsed") }});
      }});

      document.getElementById("save-bookmark").addEventListener("click", () => {{
        saveState({{ scrollY: window.scrollY, savedAt: new Date().toISOString() }});
        const btn = document.getElementById("save-bookmark");
        btn.textContent = "Saved!";
        setTimeout(() => {{ btn.textContent = "Bookmark"; }}, 1200);
      }});
      document.getElementById("resume-bookmark").addEventListener("click", () => {{
        const cur = loadState();
        if (typeof cur.scrollY === "number") {{
          window.scrollTo({{ top: cur.scrollY, behavior: "smooth" }});
        }}
      }});

      document.addEventListener("click", (ev) => {{
        const ref = ev.target.closest("button.tl-ref");
        if (ref) {{
          const noteText = ref.dataset.note || "";
          const targetId = ref.dataset.target || "";
          popoverBody.textContent = ref.textContent + " " + noteText;
          popover.classList.add("open");
          document.querySelectorAll(".tl-note.highlight").forEach(n => n.classList.remove("highlight"));
          const aside = targetId ? document.getElementById(targetId) : null;
          if (aside) aside.classList.add("highlight");
          return;
        }}
      }});
      document.getElementById("tl-popover-close").addEventListener("click", () => {{
        popover.classList.remove("open");
      }});

      let scrollTimer = null;
      window.addEventListener("scroll", () => {{
        const docH = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
        const pct = Math.min(100, Math.max(0, (window.scrollY / docH) * 100));
        progressBar.style.width = pct.toFixed(2) + "%";
        clearTimeout(scrollTimer);
        scrollTimer = setTimeout(() => saveState({{ scrollY: window.scrollY }}), 400);
      }}, {{ passive: true }});
    }})();
  </script>
</body>
</html>
"""
    _atomic_write_text(out_html_path, html_doc)
    return out_html_path


def _extract_en_body_paragraphs(
    chapter: dict[str, Any],
    epub_mod: Any,
    *,
    target_lang: str = "en",
) -> tuple[str, list[str]]:
    """Extract sanitized target-language chapter heading and list of body paragraphs."""
    heading, body = epub_mod._extract_heading_and_body(
        chapter, target_lang=_safe_profile_target_lang(target_lang)
    )
    return heading, qa_utils.split_paragraphs(body)


def export_bilingual_html(
    translated_json_path: Path,
    chapters_json_path: Path,
    out_html_path: Path,
    *,
    title: str,
    author: str = "Unknown",
    source_lang: str | None = None,
    target_lang: str | None = None,
) -> Path:
    """Export a self-contained side-by-side source + target paragraph-aligned HTML viewer."""
    epub_mod = importlib.import_module("04_export_epub")
    raw_translated, translated = _load_translated_payload(translated_json_path)
    raw_chapters_payload, raw_by_idx = _load_raw_chapters_payload(chapters_json_path)

    sample_src = ""
    for ch in translated:
        idx = int(ch.get("index", 0))
        raw_ch = raw_by_idx.get(idx, {})
        cand = str(raw_ch.get("text") or "").strip()
        if cand:
            sample_src = cand[:2000]
            break

    resolved_source = _resolve_source_lang(
        raw_translated, raw_chapters_payload, source_lang, sample_text=sample_src
    )
    resolved_target = _resolve_target_lang(raw_translated, target_lang)
    source_rtl = _is_rtl_lang(resolved_source)
    target_rtl = _is_rtl_lang(resolved_target)
    src_label = _lang_badge_label(resolved_source)
    tgt_label = _lang_badge_label(resolved_target)
    esc_source_lang = html.escape(resolved_source, quote=True)
    esc_target_lang = html.escape(resolved_target, quote=True)
    html_dir_attr = ' dir="rtl"' if target_rtl else ""
    src_col_dir = ' dir="rtl"' if source_rtl else (' dir="ltr"' if target_rtl else "")
    tgt_col_dir = ' dir="rtl"' if target_rtl else ""

    resolved_title = (title or "").strip() or "Untitled Novel"
    resolved_author = (author or "").strip() or "Unknown"

    option_tags: list[str] = []
    chapter_sections: list[str] = []

    for pos, ch in enumerate(translated, start=1):
        idx = int(ch.get("index", pos))
        raw_ch = raw_by_idx.get(idx, {})
        src_title = str(ch.get("source_title") or raw_ch.get("title") or "").strip()
        src_text = str(raw_ch.get("text", ""))
        src_paras = qa_utils.split_paragraphs(src_text)

        tgt_heading, tgt_paras = _extract_en_body_paragraphs(
            ch, epub_mod, target_lang=resolved_target
        )
        aligned_exact = len(src_paras) == len(tgt_paras)
        badge_cls = "badge-ok" if aligned_exact else "badge-warn"
        badge_text = (
            f"Aligned 1:1 ({len(tgt_paras)} paragraphs)"
            if aligned_exact
            else f"Paragraph count differs ({src_label} {len(src_paras)} / {tgt_label} {len(tgt_paras)})"
        )

        rows_html: list[str] = []
        for src_p, tgt_p in align_paragraphs(src_paras, tgt_paras):
            src_cell = (
                "".join(
                    f'<p class="zh-p">{html.escape(part, quote=False)}</p>'
                    for part in src_p.split("\n\n")
                    if part.strip()
                )
                if src_p
                else '<p class="empty-p">—</p>'
            )
            tgt_cell = (
                "".join(
                    f'<p class="en-p">{html.escape(part, quote=False)}</p>'
                    for part in tgt_p.split("\n\n")
                    if part.strip()
                )
                if tgt_p
                else '<p class="empty-p">—</p>'
            )
            rows_html.append(
                f'<div class="bi-row">'
                f'<div class="bi-col bi-zh" lang="{esc_source_lang}"{src_col_dir}>{src_cell}</div>'
                f'<div class="bi-col bi-en" lang="{esc_target_lang}"{tgt_col_dir}>{tgt_cell}</div>'
                f"</div>"
            )

        ch_id = f"bi-ch-{idx}"
        label = f"Ch {idx}: {tgt_heading}" if tgt_heading else f"Chapter {idx}"
        option_tags.append(
            f'<option value="{pos - 1}">{html.escape(label, quote=False)}</option>'
        )
        hidden_attr = "" if pos == 1 else " hidden"
        chapter_sections.append(
            f'<section class="bi-chapter" id="{ch_id}" data-pos="{pos - 1}"{hidden_attr}>\n'
            f'  <div class="bi-ch-head">\n'
            f'    <div><h2>{html.escape(tgt_heading, quote=False)}</h2>'
            f'<div class="bi-zh-title" lang="{esc_source_lang}"{src_col_dir}>'
            f'{html.escape(src_title, quote=False)}</div></div>\n'
            f'    <span class="badge {badge_cls}">{html.escape(badge_text, quote=False)}</span>\n'
            f'  </div>\n'
            f'  <div class="bi-col-headers">'
            f'<div class="bi-col-label">{html.escape(src_label, quote=False)}</div>'
            f'<div class="bi-col-label">{html.escape(tgt_label, quote=False)}</div>'
            f"</div>\n"
            f'  {"".join(rows_html)}\n'
            f"</section>"
        )

    html_doc = f"""<!DOCTYPE html>
<html lang="{esc_target_lang}"{html_dir_attr} data-source-lang="{esc_source_lang}" data-target-lang="{esc_target_lang}" data-theme="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(resolved_title, quote=False)} — Bilingual Viewer</title>
  <style>
    :root {{
      --bg: #11141a;
      --surface: #191e28;
      --surface-2: #222938;
      --text: #e6e9f0;
      --muted: #98a2b6;
      --accent: #e0b35a;
      --border: #2b3344;
      --ok: #38b37e;
      --warn: #d89b3c;
    }}
    html[data-theme="sepia"] {{
      --bg: #f4ecd8; --surface: #ebe0c6; --surface-2: #e2d4b4;
      --text: #3b2f22; --muted: #72614d; --accent: #9b5218; --border: #d4c4a2;
    }}
    html[data-theme="light"] {{
      --bg: #f8f9fb; --surface: #ffffff; --surface-2: #eef1f6;
      --text: #1c2026; --muted: #5d6675; --accent: #1d5bbf; --border: #dce2ec;
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: var(--bg); color: var(--text); font-family: system-ui, -apple-system, sans-serif; }}
    header.toolbar {{
      position: sticky; top: 0; z-index: 30;
      background: var(--surface); border-bottom: 1px solid var(--border);
      padding: 0.65rem 1rem;
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.6rem;
    }}
    .toolbar-group {{ display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }}
    .btn, select {{
      background: var(--surface-2); color: var(--text); border: 1px solid var(--border);
      border-radius: 6px; padding: 0.35rem 0.65rem; font-size: 13px; cursor: pointer;
    }}
    select {{ max-width: 320px; }}
    .btn.active {{ border-color: var(--accent); color: var(--accent); font-weight: 600; }}
    main {{ max-width: 1320px; margin: 0 auto; padding: 1.4rem 1rem 4rem; }}
    .book-banner {{ margin-bottom: 1.2rem; }}
    .book-banner h1 {{ margin: 0; font-size: 1.5rem; }}
    .book-banner .author {{ color: var(--muted); font-size: 0.92rem; }}
    .bi-ch-head {{
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start;
      gap: 0.75rem; padding: 0.9rem 1rem; background: var(--surface);
      border: 1px solid var(--border); border-radius: 8px; margin-bottom: 0.85rem;
    }}
    .bi-ch-head h2 {{ margin: 0 0 0.2rem; font-size: 1.2rem; color: var(--accent); }}
    .bi-zh-title {{ color: var(--muted); font-size: 0.92rem; }}
    .badge {{
      font-size: 12px; padding: 0.25rem 0.6rem; border-radius: 999px;
      border: 1px solid var(--border); background: var(--surface-2);
    }}
    .badge-ok {{ color: var(--ok); border-color: var(--ok); }}
    .badge-warn {{ color: var(--warn); border-color: var(--warn); }}
    .bi-col-headers {{
      display: grid; grid-template-columns: 1fr 1fr; gap: 1rem;
      padding: 0.25rem 0.25rem 0.45rem; border-bottom: 1px solid var(--border);
      font-size: 12px; font-weight: 600; letter-spacing: 0.06em; color: var(--muted);
    }}
    .bi-row {{
      display: grid; grid-template-columns: 1fr 1fr; gap: 1rem;
      border-bottom: 1px solid var(--border); padding: 0.75rem 0.25rem;
    }}
    .bi-col p {{ margin: 0; line-height: 1.72; font-size: 16px; }}
    .bi-zh p {{ font-family: "Noto Serif SC", "Noto Serif JP", "Noto Serif KR", "Microsoft YaHei", "Malgun Gothic", Georgia, serif; }}
    .bi-en p {{ font-family: Georgia, "Segoe UI", serif; }}
    .bi-col[dir="rtl"], .bi-zh-title[dir="rtl"] {{ direction: rtl; text-align: right; }}
    .bi-col[dir="ltr"], .bi-zh-title[dir="ltr"] {{ direction: ltr; text-align: left; }}
    html[dir="rtl"] body {{ direction: rtl; text-align: right; }}
    .empty-p {{ color: var(--muted); text-align: center; }}
    @media (max-width: 780px) {{
      .bi-row, .bi-col-headers {{ grid-template-columns: 1fr; gap: 0.45rem; }}
    }}
  </style>
</head>
<body>
  <header class="toolbar">
    <div class="toolbar-group">
      <button type="button" class="btn" id="prev-ch">Prev</button>
      <select id="ch-select" aria-label="Select Chapter">{"".join(option_tags)}</select>
      <button type="button" class="btn" id="next-ch">Next</button>
      <button type="button" class="btn" id="toggle-all">Show All</button>
    </div>
    <div class="toolbar-group">
      <button type="button" class="btn theme-btn active" data-theme="dark">Dark</button>
      <button type="button" class="btn theme-btn" data-theme="sepia">Sepia</button>
      <button type="button" class="btn theme-btn" data-theme="light">Light</button>
    </div>
  </header>
  <main>
    <div class="book-banner">
      <h1>{html.escape(resolved_title, quote=False)}</h1>
      <div class="author">by {html.escape(resolved_author, quote=False)}</div>
    </div>
    {"".join(chapter_sections)}
  </main>
  <script>
    (function() {{
      const sections = Array.from(document.querySelectorAll("section.bi-chapter"));
      const sel = document.getElementById("ch-select");
      const toggleAllBtn = document.getElementById("toggle-all");
      let activeIdx = 0;
      let showAll = false;

      function render() {{
        sections.forEach((sec, i) => {{
          sec.hidden = !showAll && i !== activeIdx;
        }});
        if (sel.options.length > activeIdx) sel.selectedIndex = activeIdx;
      }}

      sel.addEventListener("change", () => {{
        activeIdx = Number(sel.value) || 0;
        showAll = false;
        toggleAllBtn.classList.remove("active");
        render();
        window.scrollTo({{ top: 0 }});
      }});
      document.getElementById("prev-ch").addEventListener("click", () => {{
        if (activeIdx > 0) {{ activeIdx--; showAll = false; render(); window.scrollTo({{ top: 0 }}); }}
      }});
      document.getElementById("next-ch").addEventListener("click", () => {{
        if (activeIdx < sections.length - 1) {{ activeIdx++; showAll = false; render(); window.scrollTo({{ top: 0 }}); }}
      }});
      toggleAllBtn.addEventListener("click", () => {{
        showAll = !showAll;
        toggleAllBtn.classList.toggle("active", showAll);
        render();
      }});
      document.querySelectorAll(".theme-btn").forEach(btn => {{
        btn.addEventListener("click", () => {{
          document.documentElement.setAttribute("data-theme", btn.dataset.theme);
          document.querySelectorAll(".theme-btn").forEach(b => b.classList.toggle("active", b === btn));
        }});
      }});
    }})();
  </script>
</body>
</html>
"""
    _atomic_write_text(out_html_path, html_doc)
    return out_html_path


def export_bilingual_md(
    translated_json_path: Path,
    chapters_json_path: Path,
    out_md_path: Path,
    *,
    title: str,
    author: str = "Unknown",
    source_lang: str | None = None,
    target_lang: str | None = None,
) -> Path:
    """Export clean paragraph-interleaved source + target Markdown."""
    epub_mod = importlib.import_module("04_export_epub")
    raw_translated, translated = _load_translated_payload(translated_json_path)
    raw_by_idx = _load_raw_chapters_by_index(chapters_json_path)
    resolved_target = _resolve_target_lang(raw_translated, target_lang)

    resolved_title = (title or "").strip() or "Untitled Novel"
    resolved_author = (author or "").strip() or "Unknown"

    parts: list[str] = [
        f"# {resolved_title}\n\n*by {resolved_author}*\n",
    ]

    for pos, ch in enumerate(translated, start=1):
        idx = int(ch.get("index", pos))
        raw_ch = raw_by_idx.get(idx, {})
        src_title = str(ch.get("source_title") or raw_ch.get("title") or "").strip()
        src_paras = qa_utils.split_paragraphs(str(raw_ch.get("text", "")))
        tgt_heading, tgt_paras = _extract_en_body_paragraphs(
            ch, epub_mod, target_lang=resolved_target
        )

        header_line = f"## {tgt_heading}"
        if src_title:
            header_line += f"\n\n*{src_title}*"
        ch_lines: list[str] = [header_line]

        for src_p, tgt_p in align_paragraphs(src_paras, tgt_paras):
            if src_p:
                quoted_src = "\n".join(
                    f"> {ln}" if ln else ">" for ln in src_p.splitlines()
                )
                ch_lines.append(quoted_src)
            if tgt_p:
                ch_lines.append(tgt_p)

        parts.append("\n\n".join(ch_lines))

    content = "\n\n---\n\n".join(parts) + "\n"
    _atomic_write_text(out_md_path, content)
    return out_md_path


def export_epub_for_book(
    work_book_dir: Path,
    library_dir: Path,
    meta: dict[str, Any],
    *,
    auto_cover: bool = True,
    description: str | None = None,
    target_lang: str | None = None,
    illustrations_dir: Path | None = None,
) -> Path:
    """Build work/<slug>/<slug>.epub (generating cover.png if needed) and copy to library/<slug>.epub."""
    slug = str(meta.get("slug") or work_book_dir.name).strip()
    if not SLUG_RE.fullmatch(slug):
        raise ValueError(f"Invalid book slug: {slug!r}")

    library_resolved = library_dir.resolve()
    library_epub_path = (library_dir / f"{slug}.epub").resolve()
    if not library_epub_path.is_relative_to(library_resolved):
        raise ValueError(f"Path traversal detected for library EPUB: {slug!r}")

    translated_json_path = work_book_dir / "translated.json"
    if not translated_json_path.is_file():
        raise FileNotFoundError(f"Translated JSON not found: {translated_json_path}")

    title = str(meta.get("en_title") or meta.get("title") or slug).strip() or slug
    author = str(meta.get("author") or "Unknown").strip() or "Unknown"
    genre = str(meta.get("genre") or "").strip()
    zh_title = str(meta.get("zh_title") or "").strip()
    resolved_description = (
        description if description is not None else meta.get("description")
    )

    cover_path: Path | None = None
    for ext in _COVER_EXTENSIONS:
        candidate = work_book_dir / f"cover{ext}"
        if candidate.is_file():
            cover_path = candidate
            break

    if cover_path is None and auto_cover:
        cover_path = cover_generator.generate_cover_png(
            work_book_dir / "cover.png",
            title=title,
            author=author,
            genre=genre,
            zh_title=zh_title,
        )

    epub_mod = importlib.import_module("04_export_epub")
    work_epub_path = work_book_dir / f"{slug}.epub"
    epub_mod.export_epub(
        in_json=translated_json_path,
        out_epub=work_epub_path,
        title=title,
        author=author,
        cover=cover_path,
        description=resolved_description,
        tags=genre or None,
        target_lang=target_lang if target_lang is not None else meta.get("target_lang"),
        illustrations_dir=illustrations_dir,
    )

    library_dir.mkdir(parents=True, exist_ok=True)
    tmp_lib_epub = library_epub_path.with_name(
        f"{library_epub_path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
    )
    try:
        shutil.copy2(work_epub_path, tmp_lib_epub)
        app_paths.replace_file_with_retry(tmp_lib_epub, library_epub_path)
    finally:
        if tmp_lib_epub.exists():
            try:
                tmp_lib_epub.unlink()
            except OSError:
                pass
    return library_epub_path
