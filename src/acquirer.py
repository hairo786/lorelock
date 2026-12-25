"""Multi-format novel acquisition and catalog registration for LoreLock v6.0."""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import posixpath
import re
import sys
import threading
import urllib.parse
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from defusedxml import DefusedXmlException
import defusedxml.ElementTree as ET

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import importers  # noqa: E402
import lang_profiles  # noqa: E402
from server.store import (  # noqa: E402
    PathTraversalError,
    atomic_write_json,
    atomic_write_text,
    resolve_contained_path,
    validate_slug,
)

SUPPORTED_IMPORT_EXTENSIONS: tuple[str, ...] = (
    ".txt",
    ".epub",
    ".zip",
    ".md",
    ".docx",
    ".html",
    ".htm",
    ".mhtml",
    ".pdf",
    ".cbz",
)

_MAX_EXTRACTED_BYTES = 200 * 1024 * 1024  # 200 MiB zip-bomb guard
_FALLBACK_HANZI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_MD_HEADING_RE = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]+")
_HTML_EXTENSIONS = (".xhtml", ".html", ".htm")
_SKIP_TAGS = frozenset({"head", "script", "style", "noscript", "svg", "rt", "rp"})
_BLOCK_TAGS = frozenset(
    {
        "p",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "div",
        "section",
        "article",
        "blockquote",
        "li",
        "tr",
        "pre",
    }
)
_CATALOG_LOCK = threading.Lock()


def _import_src_module(name: str) -> Any:
    """Import a sibling module from `src/` cleanly."""
    if str(_SRC_DIR) not in sys.path:
        sys.path.insert(0, str(_SRC_DIR))
    return importlib.import_module(name)


_natural_sort_key = importers.natural_sort_key
_normalize_zip_member_path = importers.normalize_zip_member_path
_is_ignored_archive_path = importers.is_ignored_archive_path
_validate_zip_archive = importers.validate_zip_archive
_read_zip_member_bytes = importers.read_zip_member_bytes


def _decode_bytes_with_ingest(
    raw_bytes: bytes, ingest_mod: Any, *, source_lang: str = "auto"
) -> tuple[str, str]:
    """Decode bytes handling UTF-16 BOMs and delegating language-aware decoding to `01_ingest`."""
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw_bytes.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass
    return ingest_mod.decode_raw_bytes(raw_bytes, source_lang=source_lang)


def _normalize_newlines(text: str) -> str:
    """Normalize CRLF/CR line endings to LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _clean_markdown_text(text: str) -> str:
    """Normalize Markdown text so chapter headers are clean plain lines."""
    normalized = _normalize_newlines(text)
    return _MD_HEADING_RE.sub("", normalized).strip()


def _extract_html_text(html_text: str) -> str:
    """Extract clean paragraph-preserved text from EPUB XHTML/HTML using BeautifulSoup."""
    soup = BeautifulSoup(html_text, "html.parser")
    root = soup.body if soup.body is not None else soup

    chunks: list[str] = []

    def _walk(node: Any, in_pre: bool = False) -> None:
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            raw = str(node)
            if in_pre:
                chunks.append(raw)
            else:
                collapsed = re.sub(r"[ \t\r\n]+", " ", raw)
                chunks.append(collapsed)
            return
        if not isinstance(node, Tag):
            return

        tag_name = (node.name or "").lower()
        if tag_name in _SKIP_TAGS:
            return
        if tag_name == "br":
            chunks.append("\n")
            return

        is_block = tag_name in _BLOCK_TAGS
        if is_block:
            chunks.append("\n\n")
        child_pre = in_pre or (tag_name == "pre")
        for child in node.children:
            _walk(child, in_pre=child_pre)
        if is_block:
            chunks.append("\n\n")

    _walk(root)
    joined = "".join(chunks)
    lines = [line.strip() for line in _normalize_newlines(joined).split("\n")]
    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return collapsed.strip()


def _xml_localname(tag: str) -> str:
    """Return local XML element name without namespace URI."""
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _resolve_epub_spine_paths(
    zf: zipfile.ZipFile,
    lookup: dict[str, zipfile.ZipInfo],
) -> list[str]:
    """Parse `META-INF/container.xml` + OPF `<manifest>`/`<spine>` into safe member paths."""
    container_bytes = _read_zip_member_bytes(zf, lookup, "META-INF/container.xml")
    if container_bytes is None:
        return []

    try:
        container_root = ET.fromstring(container_bytes)
    except (ET.ParseError, DefusedXmlException):
        return []

    opf_raw_path = ""
    for elem in container_root.iter():
        if _xml_localname(elem.tag) == "rootfile":
            candidate = (elem.attrib.get("full-path") or "").strip()
            if candidate:
                opf_raw_path = candidate
                break
    if not opf_raw_path:
        return []

    opf_path = _normalize_zip_member_path(opf_raw_path)
    opf_bytes = _read_zip_member_bytes(zf, lookup, opf_path)
    if opf_bytes is None:
        return []

    try:
        opf_root = ET.fromstring(opf_bytes)
    except (ET.ParseError, DefusedXmlException):
        return []

    opf_dir = posixpath.dirname(opf_path)
    manifest: dict[str, tuple[str, str, set[str]]] = {}

    for elem in opf_root.iter():
        if _xml_localname(elem.tag) == "item":
            item_id = (elem.attrib.get("id") or "").strip()
            href = (elem.attrib.get("href") or "").strip()
            media_type = (elem.attrib.get("media-type") or "").strip().lower()
            props = set((elem.attrib.get("properties") or "").strip().lower().split())
            if not item_id or not href:
                continue
            href_no_frag = urllib.parse.unquote(href.split("#", 1)[0]).strip()
            if not href_no_frag:
                continue
            resolved = (
                importers.resolve_relative_zip_path(opf_dir, href_no_frag)
                if opf_dir
                else _normalize_zip_member_path(href_no_frag)
            )
            manifest[item_id] = (resolved, media_type, props)

    spine_paths: list[str] = []
    nav_fallback_paths: list[str] = []
    seen: set[str] = set()

    for elem in opf_root.iter():
        if _xml_localname(elem.tag) == "itemref":
            idref = (elem.attrib.get("idref") or "").strip()
            if not idref or idref not in manifest:
                continue
            resolved_path, media_type, props = manifest[idref]
            ext = posixpath.splitext(resolved_path)[1].lower()
            is_html = media_type in ("application/xhtml+xml", "text/html") or ext in _HTML_EXTENSIONS
            if not is_html:
                continue
            if resolved_path in seen:
                continue
            seen.add(resolved_path)
            if "nav" in props:
                nav_fallback_paths.append(resolved_path)
            else:
                spine_paths.append(resolved_path)

    return spine_paths or nav_fallback_paths


def _extract_epub_text(
    raw_bytes: bytes, ingest_mod: Any, *, source_lang: str = "auto"
) -> tuple[str, str]:
    """Extract ordered readable chapter text from an EPUB archive."""
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid EPUB archive: {exc}") from exc

    with zf_ctx as zf:
        lookup = _validate_zip_archive(zf)
        ordered_paths = _resolve_epub_spine_paths(zf, lookup)

        if not ordered_paths:
            candidates = [
                norm_path
                for norm_path in lookup
                if not _is_ignored_archive_path(norm_path)
                and posixpath.splitext(norm_path)[1].lower() in _HTML_EXTENSIONS
            ]
            ordered_paths = sorted(candidates, key=_natural_sort_key)

        if not ordered_paths:
            raise ValueError("No readable XHTML/HTML chapter entries found inside EPUB.")

        sections: list[str] = []
        encodings: Counter[str] = Counter()
        for member_path in ordered_paths:
            entry_bytes = _read_zip_member_bytes(zf, lookup, member_path)
            if not entry_bytes:
                continue
            decoded, enc = _decode_bytes_with_ingest(
                entry_bytes, ingest_mod, source_lang=source_lang
            )
            encodings[enc] += 1
            extracted = _extract_html_text(decoded)
            if extracted:
                sections.append(extracted)

        if not sections:
            raise ValueError("EPUB archive yielded no readable text.")

        primary_encoding = encodings.most_common(1)[0][0] if encodings else "utf-8"
        return "\n\n".join(sections).strip() + "\n", primary_encoding


def _extract_zip_text(
    raw_bytes: bytes, ingest_mod: Any, *, source_lang: str = "auto"
) -> tuple[str, str]:
    """Extract and naturally join `.txt`/`.md` chapter files from a ZIP archive."""
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid ZIP archive: {exc}") from exc

    with zf_ctx as zf:
        lookup = _validate_zip_archive(zf)
        candidates = [
            norm_path
            for norm_path in lookup
            if not _is_ignored_archive_path(norm_path)
            and posixpath.splitext(norm_path)[1].lower() in (".txt", ".md")
        ]
        ordered_paths = sorted(candidates, key=_natural_sort_key)
        if not ordered_paths:
            raise ValueError("No .txt or .md files found inside ZIP archive.")

        sections: list[str] = []
        encodings: Counter[str] = Counter()
        for member_path in ordered_paths:
            entry_bytes = _read_zip_member_bytes(zf, lookup, member_path)
            if not entry_bytes:
                continue
            decoded, enc = _decode_bytes_with_ingest(
                entry_bytes, ingest_mod, source_lang=source_lang
            )
            encodings[enc] += 1
            ext = posixpath.splitext(member_path)[1].lower()
            cleaned = (
                _clean_markdown_text(decoded)
                if ext == ".md"
                else _normalize_newlines(decoded).strip()
            )
            if cleaned:
                sections.append(cleaned)

        if not sections:
            raise ValueError("ZIP archive yielded no readable text.")

        primary_encoding = encodings.most_common(1)[0][0] if encodings else "utf-8"
        return "\n\n".join(sections).strip() + "\n", primary_encoding


def _analyze_extracted_text(
    text: str, ingest_mod: Any, *, source_lang: str = "auto"
) -> tuple[int, int, list[str], str]:
    """Detect language, count chapters, total source chars, and up to 10 sample chapter titles."""
    normalized_lang = lang_profiles.normalize_source_lang(source_lang)
    resolved_lang = (
        lang_profiles.detect_source_language(text)
        if normalized_lang == "auto"
        else normalized_lang
    )
    profile = lang_profiles.get_language_profile(resolved_lang)
    chapter_re = (
        getattr(ingest_mod, "CHAPTER_HEADER_RE", profile.chapter_header_re)
        if resolved_lang == "zh"
        else profile.chapter_header_re
    )

    chapters_detected = 0
    sample_titles: list[str] = []
    if chapter_re is not None:
        for line in text.split("\n"):
            stripped = line.strip()
            if stripped and len(stripped) <= 100 and chapter_re.match(stripped):
                chapters_detected += 1
                if len(sample_titles) < 10:
                    sample_titles.append(stripped)

    total_source_chars = lang_profiles.count_source_chars(text, resolved_lang)
    return chapters_detected, total_source_chars, sample_titles, resolved_lang


def extract_source_text(
    filename: str, raw_bytes: bytes, *, source_lang: str = "auto"
) -> dict[str, Any]:
    """Extract normalized UTF-8 novel text and chapter metrics from supported document formats."""
    if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) == 0:
        raise ValueError("Source file bytes cannot be empty.")

    normalized_lang = lang_profiles.normalize_source_lang(source_lang)
    clean_name = Path(filename or "").name.strip()
    ext = Path(clean_name).suffix.lower()
    if ext not in SUPPORTED_IMPORT_EXTENSIONS:
        raise ValueError(
            f"Unsupported import extension {ext!r}. Supported: {', '.join(SUPPORTED_IMPORT_EXTENSIONS)}"
        )

    ingest_mod = _import_src_module("01_ingest")
    payload = bytes(raw_bytes)
    source_format = ext.lstrip(".")
    extracted_title = ""
    extracted_author = ""
    heading_fallback_count = 0
    heading_fallback_titles: list[str] = []

    if ext == ".txt":
        decoded, encoding = _decode_bytes_with_ingest(
            payload, ingest_mod, source_lang=normalized_lang
        )
        text = _normalize_newlines(decoded).strip()
        if text:
            text += "\n"
    elif ext == ".md":
        decoded, encoding = _decode_bytes_with_ingest(
            payload, ingest_mod, source_lang=normalized_lang
        )
        cleaned = _clean_markdown_text(decoded)
        text = (cleaned + "\n") if cleaned else ""
    elif ext == ".epub":
        text, encoding = _extract_epub_text(
            payload, ingest_mod, source_lang=normalized_lang
        )
    elif ext == ".zip":
        text, encoding = _extract_zip_text(
            payload, ingest_mod, source_lang=normalized_lang
        )
    elif ext == ".docx":
        docx_res = importers.extract_docx_bytes(payload)
        raw_docx_text = str(docx_res.get("text") or "")
        for line in raw_docx_text.splitlines():
            stripped = line.strip()
            if _MD_HEADING_RE.match(stripped) and len(heading_fallback_titles) < 10:
                heading_fallback_titles.append(_MD_HEADING_RE.sub("", stripped).strip())
        heading_fallback_count = int(docx_res.get("chapters_detected") or 0)
        cleaned = _clean_markdown_text(raw_docx_text)
        text = (cleaned + "\n") if cleaned else ""
        encoding = "utf-8"
        extracted_title = str(docx_res.get("title") or "").strip()
        extracted_author = str(docx_res.get("author") or "").strip()
    elif ext in (".html", ".htm", ".mhtml"):
        html_res = importers.extract_html_bytes(payload, filename=clean_name)
        cleaned_html = _normalize_newlines(str(html_res.get("text") or "")).strip()
        text = (cleaned_html + "\n") if cleaned_html else ""
        encoding = "utf-8"
        source_format = str(html_res.get("format") or source_format)
        extracted_title = str(html_res.get("title") or "").strip()
        extracted_author = str(html_res.get("author") or "").strip()
    elif ext == ".pdf":
        pdf_res = importers.extract_pdf_bytes(payload)
        cleaned_pdf = _normalize_newlines(str(pdf_res.get("text") or "")).strip()
        text = (cleaned_pdf + "\n") if cleaned_pdf else ""
        encoding = "utf-8"
        extracted_title = str(pdf_res.get("title") or "").strip()
        extracted_author = str(pdf_res.get("author") or "").strip()
    else:  # .cbz
        images = importers.extract_cbz_images(payload)
        raise ValueError(
            f"CBZ archive contains {len(images)} image page(s) and requires Vision OCR "
            "or `importers.extract_cbz_images` rather than plain-text extraction."
        )

    if not text.strip():
        raise ValueError(f"Extracted text is empty for {clean_name or filename!r}.")

    chapters_detected, total_source_chars, sample_titles, resolved_lang = (
        _analyze_extracted_text(text, ingest_mod, source_lang=normalized_lang)
    )
    if chapters_detected == 0 and heading_fallback_count > 0:
        chapters_detected = heading_fallback_count
        if not sample_titles and heading_fallback_titles:
            sample_titles = heading_fallback_titles

    result: dict[str, Any] = {
        "text": text,
        "encoding": encoding,
        "source_lang": resolved_lang,
        "chapters_detected": chapters_detected,
        "total_hanzi": total_source_chars,
        "source_char_count": total_source_chars,
        "sample_titles": sample_titles,
        "source_format": source_format,
    }
    if extracted_title:
        result["extracted_title"] = extracted_title
    if extracted_author:
        result["extracted_author"] = extracted_author
    return result


def preview_source(
    filename: str, raw_bytes: bytes, *, source_lang: str = "auto"
) -> dict[str, Any]:
    """Dry-run extraction preview returning metadata and excerpt without writing files."""
    extracted = extract_source_text(filename, raw_bytes, source_lang=source_lang)
    clean_name = Path(filename or "").name.strip() or filename
    preview: dict[str, Any] = {
        "filename": clean_name,
        "source_format": extracted["source_format"],
        "encoding": extracted["encoding"],
        "source_lang": extracted["source_lang"],
        "chapters_detected": extracted["chapters_detected"],
        "total_hanzi": extracted["total_hanzi"],
        "source_char_count": extracted["source_char_count"],
        "sample_titles": extracted["sample_titles"],
        "preview_excerpt": extracted["text"].strip()[:1000],
    }
    if extracted.get("extracted_title"):
        preview["title"] = extracted["extracted_title"]
    if extracted.get("extracted_author"):
        preview["author"] = extracted["extracted_author"]
    return preview


preview_import = preview_source


def _derive_slug_fallback(seed: str) -> str:
    """Derive a safe lowercase ASCII slug matching `^[a-z0-9][a-z0-9_-]{0,63}$`."""
    try:
        factory_mod = _import_src_module("06_factory")
        fn = getattr(factory_mod, "derive_safe_slug", None)
        if callable(fn):
            candidate = str(fn(seed)).strip()
            return validate_slug(candidate)
    except Exception:
        pass

    ascii_slug = re.sub(r"[^a-z0-9]+", "_", seed.lower()).strip("_")
    if len(ascii_slug) >= 2:
        return validate_slug(ascii_slug[:48].rstrip("_"))
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8]
    return validate_slug(f"novel_{digest}")


def _load_catalog_entries(catalog_path: Path) -> list[dict[str, str]]:
    """Load normalized entries from `catalog.json` if present."""
    if not catalog_path.is_file():
        return []
    raw = json.loads(catalog_path.read_text(encoding="utf-8"))
    items = raw.get("books", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []

    entries: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_slug = str(item.get("slug", "")).strip()
        if not item_slug:
            continue
        entry = {
            "slug": item_slug,
            "zh_title": str(item.get("zh_title", "")).strip(),
            "en_title": str(item.get("en_title", "")).strip(),
            "author": str(item.get("author", "")).strip(),
            "genre": str(item.get("genre", "")).strip(),
            "book_id": str(item.get("book_id", "")).strip(),
        }
        raw_lang = str(item.get("source_lang", "")).strip()
        if raw_lang:
            entry["source_lang"] = lang_profiles.normalize_source_lang(raw_lang)
        raw_ws = str(item.get("workspace_id") or item.get("workspace") or "").strip().lower()
        if raw_ws:
            entry["workspace_id"] = raw_ws
        entries.append(entry)
    return entries


def _upsert_catalog_entry(
    catalog_path: Path,
    *,
    slug: str,
    zh_title: str,
    en_title: str,
    author: str,
    genre: str,
    source_lang: str = "",
    workspace_id: str = "default",
) -> dict[str, str]:
    """Add or update a book entry in `catalog.json` atomically with `.bak` backup."""
    clean_lang = (
        lang_profiles.normalize_source_lang(source_lang)
        if str(source_lang or "").strip()
        else ""
    )
    if clean_lang == "auto":
        clean_lang = ""
    clean_ws = str(workspace_id or "default").strip().lower() or "default"

    with _CATALOG_LOCK:
        entries = _load_catalog_entries(catalog_path)
        idx = next((i for i, item in enumerate(entries) if item["slug"] == slug), None)

        if idx is not None:
            current = dict(entries[idx])
            if zh_title.strip():
                current["zh_title"] = zh_title.strip()
            if en_title.strip():
                current["en_title"] = en_title.strip()
            if author.strip() and (author.strip() != "Unknown" or not current.get("author")):
                current["author"] = author.strip()
            if genre.strip():
                current["genre"] = genre.strip()
            if clean_lang:
                current["source_lang"] = clean_lang
            if clean_ws and (clean_ws != "default" or not current.get("workspace_id")):
                current["workspace_id"] = clean_ws
            entries[idx] = current
            saved_entry = current
        else:
            clean_zh = zh_title.strip() or en_title.strip() or slug
            clean_en = en_title.strip() or zh_title.strip() or slug
            saved_entry = {
                "slug": slug,
                "zh_title": clean_zh,
                "en_title": clean_en,
                "author": author.strip() or "Unknown",
                "genre": genre.strip() or "Unknown",
                "book_id": "",
                "workspace_id": clean_ws,
            }
            if clean_lang:
                saved_entry["source_lang"] = clean_lang
            entries.append(saved_entry)

        atomic_write_json(catalog_path, entries, backup=True)
        return dict(saved_entry)


def import_novel_source(
    *,
    root_dir: Path,
    filename: str,
    raw_bytes: bytes,
    slug: str | None = None,
    en_title: str = "",
    zh_title: str = "",
    author: str = "Unknown",
    genre: str = "",
    register_catalog: bool = True,
    source_lang: str = "auto",
    workspace_id: str = "default",
) -> dict[str, Any]:
    """Extract novel text, validate/derive slug, write `raw/<slug>/<slug>.txt`, and optionally register catalog."""
    root_path = Path(root_dir).resolve()
    catalog_path = resolve_contained_path(root_path, "catalog.json")
    clean_name = Path(filename or "").name.strip() or "novel.txt"
    stem = Path(clean_name).stem.strip()

    extracted = extract_source_text(clean_name, raw_bytes, source_lang=source_lang)
    effective_lang = extracted["source_lang"]

    resolved_zh = zh_title.strip()
    resolved_en = en_title.strip()
    resolved_author = author.strip() or "Unknown"
    if resolved_author == "Unknown" and extracted.get("extracted_author"):
        resolved_author = str(extracted["extracted_author"]).strip()
    resolved_genre = genre.strip()

    if slug is not None and str(slug).strip():
        resolved_slug = validate_slug(str(slug).strip())
        if not resolved_en and not resolved_zh and extracted.get("extracted_title"):
            resolved_en = str(extracted["extracted_title"]).strip()
    else:
        matched_from_catalog: dict[str, str] | None = None
        if not resolved_en and not resolved_zh and catalog_path.is_file():
            try:
                catalog_entries = _load_catalog_entries(catalog_path)
                factory_mod = _import_src_module("06_factory")
                matched = factory_mod.match_filename_to_catalog(clean_name, catalog_entries)
                catalog_slugs = {item["slug"] for item in catalog_entries}
                if matched.get("slug") in catalog_slugs:
                    matched_from_catalog = matched
            except Exception:
                matched_from_catalog = None

        if matched_from_catalog is not None:
            resolved_slug = validate_slug(matched_from_catalog["slug"])
            resolved_zh = resolved_zh or matched_from_catalog.get("zh_title", "").strip()
            resolved_en = resolved_en or matched_from_catalog.get("en_title", "").strip()
            if resolved_author == "Unknown" and matched_from_catalog.get("author"):
                resolved_author = matched_from_catalog["author"].strip()
            if not resolved_genre and matched_from_catalog.get("genre"):
                resolved_genre = matched_from_catalog["genre"].strip()
        else:
            if not resolved_en and not resolved_zh and extracted.get("extracted_title"):
                resolved_en = str(extracted["extracted_title"]).strip()
            seed = resolved_en or resolved_zh or stem or "untitled_novel"
            resolved_slug = _derive_slug_fallback(seed)

    raw_root = resolve_contained_path(root_path, "raw")
    book_raw_dir = resolve_contained_path(raw_root, resolved_slug)
    raw_path = resolve_contained_path(book_raw_dir, f"{resolved_slug}.txt")
    book_raw_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(raw_path, extracted["text"], backup=raw_path.exists())

    work_root = resolve_contained_path(root_path, "work")
    book_work_dir = resolve_contained_path(work_root, resolved_slug)
    book_work_dir.mkdir(parents=True, exist_ok=True)

    illustrations: list[dict[str, Any]] = []
    illustrations_dir = resolve_contained_path(book_work_dir, "illustrations")
    if Path(clean_name).suffix.lower() == ".epub":
        illustrations = importers.extract_epub_illustrations(
            bytes(raw_bytes),
            illustrations_dir,
            write_empty_manifest=False,
        )

    catalog_entry: dict[str, str] | None = None
    if register_catalog:
        catalog_entry = _upsert_catalog_entry(
            catalog_path,
            slug=resolved_slug,
            zh_title=resolved_zh or stem or resolved_slug,
            en_title=resolved_en or resolved_zh or stem or resolved_slug,
            author=resolved_author,
            genre=resolved_genre,
            source_lang=effective_lang,
            workspace_id=workspace_id,
        )

    result: dict[str, Any] = {
        "slug": resolved_slug,
        "raw_path": str(raw_path),
        "source_lang": effective_lang,
        "chapters_detected": extracted["chapters_detected"],
        "total_hanzi": extracted["total_hanzi"],
        "source_char_count": extracted["source_char_count"],
        "sample_titles": extracted["sample_titles"],
        "source_format": extracted["source_format"],
        "catalog_entry": catalog_entry,
    }
    if illustrations:
        result["illustrations_count"] = len(illustrations)
        result["illustrations_dir"] = str(illustrations_dir)
        result["illustrations_manifest"] = str(
            resolve_contained_path(illustrations_dir, "illustrations_manifest.json")
        )
    return result


def import_to_catalog(
    root_dir: Path,
    filename: str,
    raw_bytes: bytes,
    *,
    slug: str | None = None,
    en_title: str = "",
    zh_title: str = "",
    author: str = "Unknown",
    genre: str = "",
    register_catalog: bool = True,
    source_lang: str = "auto",
    workspace_id: str = "default",
) -> dict[str, Any]:
    """Alias for `import_novel_source` supporting positional or keyword arguments."""
    return import_novel_source(
        root_dir=root_dir,
        filename=filename,
        raw_bytes=raw_bytes,
        slug=slug,
        en_title=en_title,
        zh_title=zh_title,
        author=author,
        genre=genre,
        register_catalog=register_catalog,
        source_lang=source_lang,
        workspace_id=workspace_id,
    )


def import_pasted_text(
    *,
    root_dir: Path,
    text: str,
    slug: str | None = None,
    en_title: str = "",
    zh_title: str = "",
    author: str = "Unknown",
    genre: str = "",
    register_catalog: bool = True,
    source_lang: str = "auto",
    workspace_id: str = "default",
) -> dict[str, Any]:
    """Import raw pasted novel text directly into `raw/<slug>/<slug>.txt`."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Pasted text cannot be empty.")
    return import_novel_source(
        root_dir=root_dir,
        filename="pasted.txt",
        raw_bytes=text.encode("utf-8"),
        slug=slug,
        en_title=en_title,
        zh_title=zh_title,
        author=author,
        genre=genre,
        register_catalog=register_catalog,
        source_lang=source_lang,
        workspace_id=workspace_id,
    )


def _chapter_fingerprint(text: str) -> str:
    """Compute a whitespace-insensitive prefix hash for duplicate chapter detection."""
    compact = re.sub(r"\s+", "", str(text or "")).lower()[:240]
    return hashlib.sha1(compact.encode("utf-8")).hexdigest()


def _norm_chapter_title(title: str) -> str:
    """Normalize a chapter heading for duplicate title comparisons."""
    return re.sub(r"\s+", " ", str(title or "").strip()).lower()


def append_chapters_to_book(
    *,
    root_dir: Path,
    slug: str,
    filename: str = "append.txt",
    raw_bytes: bytes | None = None,
    text: str | None = None,
    source_lang: str = "auto",
    skip_duplicates: bool = True,
) -> dict[str, Any]:
    """Append new chapters to an existing book's `raw/<slug>/<slug>.txt` and `chapters.json`."""
    valid_slug = validate_slug(str(slug or "").strip())
    root_path = Path(root_dir).resolve()
    raw_book_dir = resolve_contained_path(resolve_contained_path(root_path, "raw"), valid_slug)
    work_book_dir = resolve_contained_path(resolve_contained_path(root_path, "work"), valid_slug)
    catalog_path = resolve_contained_path(root_path, "catalog.json")

    in_catalog = False
    catalog_lang = ""
    if catalog_path.is_file():
        for entry in _load_catalog_entries(catalog_path):
            if entry["slug"] == valid_slug:
                in_catalog = True
                catalog_lang = str(entry.get("source_lang") or "").strip()
                break

    if not raw_book_dir.exists() and not work_book_dir.exists() and not in_catalog:
        raise FileNotFoundError(f"Book not found: {valid_slug!r}")

    if raw_bytes is not None:
        payload_bytes = bytes(raw_bytes)
    elif text is not None:
        payload_bytes = str(text).encode("utf-8")
    else:
        raise ValueError("Provide either `raw_bytes` or `text` to append chapters.")

    if not payload_bytes.strip():
        raise ValueError("Appended chapter content cannot be empty.")

    raw_book_dir.mkdir(parents=True, exist_ok=True)
    work_book_dir.mkdir(parents=True, exist_ok=True)
    raw_path = resolve_contained_path(raw_book_dir, f"{valid_slug}.txt")
    chapters_path = resolve_contained_path(work_book_dir, "chapters.json")

    ingest_mod = _import_src_module("01_ingest")

    existing_chapters: list[dict[str, Any]] = []
    if chapters_path.is_file():
        raw_existing = json.loads(chapters_path.read_text(encoding="utf-8"))
        if isinstance(raw_existing, list):
            existing_chapters = [dict(ch) for ch in raw_existing if isinstance(ch, dict)]
    elif raw_path.is_file():
        existing_raw_text, _enc = _decode_bytes_with_ingest(
            raw_path.read_bytes(), ingest_mod, source_lang=catalog_lang or "auto"
        )
        existing_cleaned = ingest_mod.clean_text(
            existing_raw_text, source_lang=catalog_lang or "auto"
        )
        existing_chapters = ingest_mod.split_chapters(
            existing_cleaned,
            source_lang=catalog_lang or "auto",
        )

    effective_lang = str(source_lang or "auto").strip() or "auto"
    if effective_lang == "auto":
        for ch in existing_chapters:
            ch_lang = str(ch.get("source_lang") or "").strip()
            if ch_lang and ch_lang != "auto":
                effective_lang = ch_lang
                break
        if effective_lang == "auto" and catalog_lang and catalog_lang != "auto":
            effective_lang = catalog_lang

    clean_name = Path(filename or "append.txt").name.strip() or "append.txt"
    extracted = extract_source_text(clean_name, payload_bytes, source_lang=effective_lang)
    detected_lang = str(extracted.get("source_lang") or effective_lang or "zh")
    if detected_lang == "auto":
        detected_lang = "zh"

    cleaned_incoming = ingest_mod.clean_text(extracted["text"], source_lang=detected_lang)
    candidates = ingest_mod.split_chapters(
        cleaned_incoming,
        min_hanzi=1,
        source_lang=detected_lang,
    )
    if not candidates:
        body_text = cleaned_incoming.strip()
        if not body_text:
            raise ValueError("No readable chapter content found in appended input.")
        char_count = (
            ingest_mod.count_hanzi(body_text)
            if detected_lang == "zh"
            else lang_profiles.count_source_chars(body_text, detected_lang)
        )
        fallback_title = (
            Path(clean_name).stem.strip()
            if Path(clean_name).stem.strip() not in ("", "append", "pasted", "pasted_novel")
            else f"Chapter {max((int(c.get('index') or 0) for c in existing_chapters), default=0) + 1}"
        )
        candidates = [
            {
                "index": 1,
                "title": fallback_title,
                "text": body_text,
                "hanzi_count": char_count,
                "source_char_count": char_count,
                "source_lang": detected_lang,
            }
        ]

    existing_fps: set[str] = set()
    existing_title_lens: dict[str, list[int]] = {}
    for ch in existing_chapters:
        body = str(ch.get("text") or "")
        existing_fps.add(_chapter_fingerprint(body))
        norm_t = _norm_chapter_title(str(ch.get("title") or ""))
        if norm_t:
            compact_len = len(re.sub(r"\s+", "", body))
            existing_title_lens.setdefault(norm_t, []).append(compact_len)

    next_index = max((int(c.get("index") or 0) for c in existing_chapters), default=0) + 1
    new_chapters: list[dict[str, Any]] = []
    skipped_duplicates = 0

    for cand in candidates:
        body = str(cand.get("text") or "").strip()
        title = str(cand.get("title") or "").strip() or f"Chapter {next_index}"
        fp = _chapter_fingerprint(body)
        norm_t = _norm_chapter_title(title)
        compact_len = len(re.sub(r"\s+", "", body))

        is_dup = False
        if skip_duplicates:
            if fp in existing_fps:
                is_dup = True
            elif norm_t and norm_t in existing_title_lens:
                for prev_len in existing_title_lens[norm_t]:
                    if prev_len == compact_len or (
                        max(prev_len, compact_len) > 0
                        and abs(prev_len - compact_len) / max(prev_len, compact_len) <= 0.05
                    ):
                        is_dup = True
                        break
        if is_dup:
            skipped_duplicates += 1
            continue

        existing_fps.add(fp)
        if norm_t:
            existing_title_lens.setdefault(norm_t, []).append(compact_len)

        char_count = int(
            cand.get("source_char_count")
            or cand.get("hanzi_count")
            or (
                ingest_mod.count_hanzi(body)
                if detected_lang == "zh"
                else lang_profiles.count_source_chars(body, detected_lang)
            )
        )
        new_chapters.append(
            {
                "index": next_index,
                "title": title,
                "text": body,
                "hanzi_count": char_count,
                "source_char_count": char_count,
                "source_lang": str(cand.get("source_lang") or detected_lang),
            }
        )
        next_index += 1

    merged_chapters = list(existing_chapters) + new_chapters
    if new_chapters:
        appended_raw_blocks = "\n\n".join(
            f"{ch['title']}\n\n{ch['text']}" for ch in new_chapters
        )
        if raw_path.is_file():
            prev_decoded, _prev_enc = _decode_bytes_with_ingest(
                raw_path.read_bytes(),
                ingest_mod,
                source_lang=detected_lang,
            )
            prev_raw = _normalize_newlines(prev_decoded).rstrip()
            updated_raw = f"{prev_raw}\n\n{appended_raw_blocks}\n" if prev_raw else f"{appended_raw_blocks}\n"
        else:
            existing_raw_blocks = "\n\n".join(
                f"{ch.get('title', '')}\n\n{ch.get('text', '')}".strip()
                for ch in existing_chapters
                if str(ch.get("text") or "").strip()
            )
            updated_raw = (
                f"{existing_raw_blocks}\n\n{appended_raw_blocks}\n"
                if existing_raw_blocks
                else f"{appended_raw_blocks}\n"
            )
        atomic_write_text(raw_path, updated_raw, backup=raw_path.exists())
        atomic_write_json(chapters_path, merged_chapters, backup=chapters_path.is_file())

    return {
        "slug": valid_slug,
        "existing_chapters": len(existing_chapters),
        "added_chapters": len(new_chapters),
        "skipped_duplicates": skipped_duplicates,
        "total_chapters": len(merged_chapters),
        "start_index": new_chapters[0]["index"] if new_chapters else None,
        "end_index": new_chapters[-1]["index"] if new_chapters else None,
        "source_lang": detected_lang,
        "sample_titles": [ch["title"] for ch in new_chapters[:5]],
    }
