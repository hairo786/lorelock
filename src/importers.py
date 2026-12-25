"""Legal multi-format document importers and Atom/OPDS/RSS XML parsers for LoreLock."""

from __future__ import annotations

import email
import email.policy
import importlib
import io
import json
import posixpath
import re
import sys
import threading
import urllib.parse
import xml.etree.ElementTree as _StdET
import zipfile
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from defusedxml import DefusedXmlException
import defusedxml.ElementTree as ET

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import lang_profiles  # noqa: E402
from server.store import (  # noqa: E402
    PathTraversalError,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    resolve_contained_path,
    validate_slug,
)

MAX_EXTRACTED_BYTES = 200 * 1024 * 1024  # 200 MiB zip-bomb guard
MAX_ILLUSTRATION_BYTES = 15 * 1024 * 1024  # 15 MiB per extracted illustration
_HTML_EXTENSIONS = (".xhtml", ".html", ".htm")
_ILLUSTRATION_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
_IMAGE_MIME_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}
_CBZ_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_HTML_STRIP_TAGS = frozenset({"nav", "script", "style", "footer", "aside", "noscript", "head", "svg"})
_HTML_BLOCK_TAGS = frozenset(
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
_EN_CHAPTER_HEADER_RE = re.compile(
    r"^(?:#{1,6}[ \t]+)?(?:chapter|ch\.?|part|book|volume|vol\.?|episode|ep\.?|prologue|epilogue)\b.*$",
    re.IGNORECASE,
)
_META_CHARSET_RE = re.compile(
    r"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9._-]+)""",
    re.IGNORECASE,
)
_PDF_TEXT_STREAM_RE = re.compile(rb"\bBT\b.*?\b(?:Tj|TJ)\b.*?\bET\b", re.DOTALL)
_PDF_IMAGE_MARKER_RE = re.compile(rb"/Subtype\s*/Image\b")
_PDF_FLATE_MARKER_RE = re.compile(rb"/FlateDecode\b")

_CLIP_LOCK = threading.Lock()
_CATALOG_LOCK = threading.Lock()


def _import_src_module(name: str) -> Any:
    """Import a sibling module from `src/` cleanly."""
    if str(_SRC_DIR) not in sys.path:
        sys.path.insert(0, str(_SRC_DIR))
    return importlib.import_module(name)


def natural_sort_key(value: str) -> list[tuple[int, int | str]]:
    """Build a type-safe natural sort key splitting numeric runs from text."""
    parts = re.split(r"(\d+)", value.lower())
    key: list[tuple[int, int | str]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return key


def normalize_newlines(text: str) -> str:
    """Normalize CRLF/CR line endings to LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def xml_localname(tag: str) -> str:
    """Return local XML element name without namespace URI, lowercased."""
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def normalize_zip_member_path(member_name: str) -> str:
    """Validate and normalize an archive member path, blocking zip-slip traversal."""
    if "\x00" in member_name:
        raise PathTraversalError(f"Null byte in archive member path: {member_name!r}")
    slash_norm = member_name.replace("\\", "/").strip()
    if not slash_norm:
        raise PathTraversalError("Empty archive member path.")
    if slash_norm.startswith("/") or re.match(r"^[A-Za-z]:", slash_norm):
        raise PathTraversalError(f"Absolute archive member path blocked: {member_name!r}")

    raw_parts = [p for p in slash_norm.split("/") if p not in ("", ".")]
    if any(part == ".." for part in raw_parts):
        raise PathTraversalError(f"Zip-slip traversal path blocked: {member_name!r}")

    normalized = posixpath.normpath("/".join(raw_parts)) if raw_parts else ""
    if normalized.startswith("..") or normalized.startswith("/"):
        raise PathTraversalError(f"Zip-slip traversal path blocked: {member_name!r}")
    return normalized


def resolve_relative_zip_path(base_dir: str, rel_href: str) -> str:
    """Resolve a relative href inside a ZIP archive against `base_dir` while blocking root escapes."""
    if "\x00" in rel_href:
        raise PathTraversalError(f"Null byte in archive relative path: {rel_href!r}")
    slash_norm = rel_href.replace("\\", "/").strip()
    if not slash_norm:
        raise PathTraversalError("Empty archive relative path.")
    if slash_norm.startswith("/") or re.match(r"^[A-Za-z]:", slash_norm):
        raise PathTraversalError(f"Absolute archive path blocked: {rel_href!r}")

    stack = [p for p in base_dir.replace("\\", "/").split("/") if p not in ("", ".")]
    for part in slash_norm.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not stack:
                raise PathTraversalError(f"Zip-slip traversal path blocked: {rel_href!r}")
            stack.pop()
        else:
            stack.append(part)

    if not stack:
        raise PathTraversalError(f"Archive path resolves outside root: {rel_href!r}")
    return "/".join(stack)


def is_ignored_archive_path(norm_path: str) -> bool:
    """Return True for macOS resource forks, hidden files, or empty paths."""
    if not norm_path or norm_path == ".":
        return True
    for part in norm_path.split("/"):
        if part == "__MACOSX" or part.startswith(".") or part.startswith("~"):
            return True
    return False


def validate_zip_archive(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """Validate all archive members against zip-slip, symlinks, and zip bombs."""
    total_uncompressed = 0
    lookup: dict[str, zipfile.ZipInfo] = {}
    for info in zf.infolist():
        if info.is_dir():
            normalize_zip_member_path(info.filename.rstrip("/\\") or "dir")
            continue
        unix_mode = (info.external_attr >> 16) & 0o170000
        if unix_mode == 0o120000:
            raise PathTraversalError(f"Symlink entry blocked in archive: {info.filename!r}")

        norm = normalize_zip_member_path(info.filename)
        total_uncompressed += max(0, int(info.file_size))
        if total_uncompressed > MAX_EXTRACTED_BYTES:
            raise ValueError("Archive uncompressed size exceeds safety limit.")
        lookup[norm] = info
    return lookup


def read_zip_member_bytes(
    zf: zipfile.ZipFile,
    lookup: dict[str, zipfile.ZipInfo],
    norm_path: str,
) -> bytes | None:
    """Read an archive member safely by exact or case-insensitive normalized path."""
    info = lookup.get(norm_path)
    if info is None:
        target_lower = norm_path.lower()
        for key, candidate in lookup.items():
            if key.lower() == target_lower:
                info = candidate
                break
    if info is None:
        return None
    data = zf.read(info)
    if len(data) > MAX_EXTRACTED_BYTES:
        raise ValueError(f"Archive member exceeds safety limit: {norm_path!r}")
    return data


def _open_zip_validated(data: bytes, label: str) -> tuple[zipfile.ZipFile, dict[str, zipfile.ZipInfo]]:
    """Validate non-empty archive bytes and return an open ZipFile and safe member lookup."""
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise ValueError(f"{label} bytes cannot be empty.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(bytes(data)), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid {label} archive: {exc}") from exc
    try:
        lookup = validate_zip_archive(zf)
    except Exception:
        zf.close()
        raise
    return zf, lookup


def _decode_bytes_smart(raw_bytes: bytes, declared_charset: str | None = None) -> str:
    """Decode HTML/XML bytes cleanly using BOM, declared charset, UTF-8, or `01_ingest` fallback."""
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw_bytes.decode("utf-16")
        except UnicodeDecodeError:
            pass

    if declared_charset:
        try:
            return raw_bytes.decode(declared_charset)
        except (LookupError, UnicodeDecodeError):
            pass

    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass

    head_latin1 = raw_bytes[:2048].decode("latin-1", errors="ignore")
    meta_match = _META_CHARSET_RE.search(head_latin1)
    if meta_match:
        hint = meta_match.group(1).strip()
        try:
            return raw_bytes.decode(hint)
        except (LookupError, UnicodeDecodeError):
            pass

    try:
        ingest_mod = _import_src_module("01_ingest")
        decoded, _ = ingest_mod.decode_raw_bytes(raw_bytes, source_lang="auto")
        return decoded
    except Exception:
        return raw_bytes.decode("utf-8", errors="replace")


def _extract_docx_paragraph_text(para_elem: _StdET.Element) -> tuple[str, str]:
    """Extract normalized text and paragraph style ID from a `<w:p>` element."""
    style_val = ""
    chunks: list[str] = []

    def _walk_para(node: _StdET.Element) -> None:
        nonlocal style_val
        lname = xml_localname(node.tag)
        if lname == "ppr":
            for child in node.iter():
                if xml_localname(child.tag) == "pstyle":
                    for attr_k, attr_v in child.attrib.items():
                        if xml_localname(attr_k) == "val":
                            style_val = (attr_v or "").strip()
                            break
            return
        if lname in ("bookmarkstart", "bookmarkend", "prooferr", "del"):
            return
        if lname == "t":
            if node.text:
                chunks.append(node.text)
            return
        if lname in ("br", "cr"):
            chunks.append("\n")
            return
        if lname == "tab":
            chunks.append("\t")
            return
        for child in node:
            _walk_para(child)

    _walk_para(para_elem)
    text = "".join(chunks).strip()
    return text, style_val


def extract_docx_bytes(data: bytes) -> dict[str, Any]:
    """Parse a `.docx` archive with stdlib `zipfile` + `defusedxml` into clean chapter text."""
    zf, lookup = _open_zip_validated(data, "DOCX")
    with zf:
        doc_bytes = read_zip_member_bytes(zf, lookup, "word/document.xml")
        if doc_bytes is None:
            raise ValueError("DOCX archive is missing word/document.xml.")
        try:
            doc_root = ET.fromstring(doc_bytes)
        except (ET.ParseError, DefusedXmlException) as exc:
            raise ValueError(f"Invalid word/document.xml in DOCX: {exc}") from exc

        title = ""
        author = ""
        core_bytes = read_zip_member_bytes(zf, lookup, "docProps/core.xml")
        if core_bytes:
            try:
                core_root = ET.fromstring(core_bytes)
                for elem in core_root.iter():
                    lname = xml_localname(elem.tag)
                    val = (elem.text or "").strip()
                    if lname == "title" and val and not title:
                        title = val
                    elif lname == "creator" and val and not author:
                        author = val
            except (ET.ParseError, DefusedXmlException):
                pass

    body_elem: _StdET.Element | None = None
    for elem in doc_root.iter():
        if xml_localname(elem.tag) == "body":
            body_elem = elem
            break
    root_for_paras = body_elem if body_elem is not None else doc_root

    paragraphs: list[str] = []
    heading_chapters = 0

    def _collect_paragraphs(node: _StdET.Element) -> None:
        nonlocal heading_chapters
        for child in node:
            lname = xml_localname(child.tag)
            if lname == "p":
                p_text, style_val = _extract_docx_paragraph_text(child)
                if not p_text:
                    continue
                norm_style = re.sub(r"[\s_-]+", "", style_val.lower())
                if norm_style == "heading1":
                    paragraphs.append(f"# {p_text}")
                    heading_chapters += 1
                elif norm_style == "heading2":
                    paragraphs.append(f"## {p_text}")
                    heading_chapters += 1
                else:
                    paragraphs.append(p_text)
            elif lname in ("sectpr",):
                continue
            else:
                _collect_paragraphs(child)

    _collect_paragraphs(root_for_paras)
    full_text = "\n\n".join(paragraphs).strip()
    if not full_text:
        raise ValueError("DOCX archive yielded no readable text.")

    chapters_detected = heading_chapters
    if chapters_detected == 0:
        detected_lang = lang_profiles.detect_source_language(full_text)
        profile = lang_profiles.get_language_profile(detected_lang)
        for line in full_text.split("\n"):
            stripped = line.strip()
            if stripped and len(stripped) <= 100 and (
                profile.chapter_header_re.match(stripped)
                or _EN_CHAPTER_HEADER_RE.match(stripped)
            ):
                chapters_detected += 1

    return {
        "title": title,
        "author": author,
        "text": full_text + "\n",
        "chapters_detected": chapters_detected,
        "format": "docx",
    }


def _extract_soup_prose(soup: BeautifulSoup) -> str:
    """Strip boilerplate tags from BeautifulSoup DOM and extract paragraph-preserved text."""
    for bad in soup.find_all(list(_HTML_STRIP_TAGS)):
        bad.decompose()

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
                chunks.append(re.sub(r"[ \t\r\n]+", " ", raw))
            return
        if not isinstance(node, Tag):
            return

        tag_name = (node.name or "").lower()
        if tag_name in _HTML_STRIP_TAGS:
            return
        if tag_name == "br":
            chunks.append("\n")
            return

        is_block = tag_name in _HTML_BLOCK_TAGS
        if is_block:
            chunks.append("\n\n")
        child_pre = in_pre or (tag_name == "pre")
        for child in node.children:
            _walk(child, in_pre=child_pre)
        if is_block:
            chunks.append("\n\n")

    _walk(root)
    joined = "".join(chunks)
    lines = [line.strip() for line in normalize_newlines(joined).split("\n")]
    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return collapsed.strip()


def _is_mhtml_payload(data: bytes, filename: str) -> bool:
    """Detect whether raw bytes represent an MHTML MIME multipart archive."""
    ext = Path(filename or "").suffix.lower()
    if ext in (".mhtml", ".mht"):
        return True
    head = data[:2048].decode("latin-1", errors="ignore").lower()
    return ("mime-version:" in head and "multipart/" in head) or (
        "content-type:" in head and "multipart/related" in head
    )


def extract_html_bytes(data: bytes, *, filename: str = "") -> dict[str, Any]:
    """Extract clean title, author, and prose from `.html`, `.htm`, `.xhtml`, or `.mhtml` bytes."""
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise ValueError("HTML/MHTML bytes cannot be empty.")

    payload = bytes(data)
    is_mhtml = _is_mhtml_payload(payload, filename)
    fmt = "mhtml" if is_mhtml else "html"
    mime_subject = ""
    mime_author = ""

    if is_mhtml:
        msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(payload)
        mime_subject = str(msg.get("Subject") or "").strip()
        mime_author = str(msg.get("From") or "").strip()
        html_bytes: bytes | None = None
        html_charset: str | None = None
        parts = list(msg.walk()) if msg.is_multipart() else [msg]
        for part in parts:
            ctype = (part.get_content_type() or "").lower()
            if ctype in ("text/html", "application/xhtml+xml"):
                raw_part = part.get_payload(decode=True)
                if raw_part:
                    html_bytes = raw_part
                    html_charset = part.get_content_charset()
                    break
        if not html_bytes:
            raise ValueError("MHTML archive contains no HTML part.")
        html_text = _decode_bytes_smart(html_bytes, declared_charset=html_charset)
    else:
        html_text = _decode_bytes_smart(payload)

    soup = BeautifulSoup(html_text, "html.parser")

    title = ""
    if soup.title and soup.title.string:
        title = soup.title.get_text(" ", strip=True)
    if not title:
        og_title = soup.find("meta", attrs={"property": re.compile(r"^og:title$", re.I)})
        if og_title and og_title.get("content"):
            title = str(og_title["content"]).strip()
    if not title and mime_subject:
        title = mime_subject

    author = ""
    for attr_key in ("name", "property"):
        meta_author = soup.find(
            "meta",
            attrs={attr_key: re.compile(r"^(author|article:author|dc\.creator)$", re.I)},
        )
        if meta_author and meta_author.get("content"):
            author = str(meta_author["content"]).strip()
            break
    if not author and mime_author:
        author = mime_author

    prose = _extract_soup_prose(soup)
    if not prose:
        raise ValueError(f"Extracted {fmt.upper()} text is empty.")

    if not title:
        h1 = soup.find("h1")
        if h1:
            title = h1.get_text(" ", strip=True)

    return {
        "title": title,
        "author": author,
        "text": prose + "\n",
        "format": fmt,
    }


def extract_pdf_bytes(data: bytes) -> dict[str, Any]:
    """Extract text from a text-based PDF via `pypdf` or `fitz`, or guide user to install/OCR."""
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise ValueError("PDF bytes cannot be empty.")

    payload = bytes(data)
    if b"%PDF-" not in payload[:1024]:
        raise ValueError("Invalid PDF file: missing %PDF- header.")

    try:
        import pypdf  # type: ignore[import-not-found]
    except ImportError:
        pypdf = None

    if pypdf is not None:
        reader = pypdf.PdfReader(io.BytesIO(payload))
        pages_text = [(page.extract_text() or "").strip() for page in reader.pages]
        joined = "\n\n".join(p for p in pages_text if p).strip()
        meta = getattr(reader, "metadata", None) or {}
        title = str(getattr(meta, "title", None) or meta.get("/Title", "") or "").strip()
        author = str(getattr(meta, "author", None) or meta.get("/Author", "") or "").strip()
        if not joined:
            raise RuntimeError(
                "PDF contains no extractable text (likely scanned/image-only pages). "
                "Use LoreLock's Vision OCR importer for scanned PDFs."
            )
        return {
            "title": title,
            "author": author,
            "text": normalize_newlines(joined) + "\n",
            "pages": len(reader.pages),
            "format": "pdf",
        }

    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        fitz = None

    if fitz is not None:
        doc = fitz.open(stream=payload, filetype="pdf")
        try:
            pages_text = [(page.get_text("text") or "").strip() for page in doc]
            joined = "\n\n".join(p for p in pages_text if p).strip()
            meta = getattr(doc, "metadata", None) or {}
            title = str(meta.get("title") or "").strip()
            author = str(meta.get("author") or "").strip()
            page_count = len(doc)
        finally:
            doc.close()
        if not joined:
            raise RuntimeError(
                "PDF contains no extractable text (likely scanned/image-only pages). "
                "Use LoreLock's Vision OCR importer for scanned PDFs."
            )
        return {
            "title": title,
            "author": author,
            "text": normalize_newlines(joined) + "\n",
            "pages": page_count,
            "format": "pdf",
        }

    has_uncompressed_text = bool(_PDF_TEXT_STREAM_RE.search(payload))
    has_image_objects = bool(_PDF_IMAGE_MARKER_RE.search(payload))
    has_compressed_streams = bool(_PDF_FLATE_MARKER_RE.search(payload))

    if has_image_objects and not has_uncompressed_text and not has_compressed_streams:
        detail = "Detected image-only PDF pages without text streams."
    elif has_uncompressed_text or has_compressed_streams:
        detail = "Detected PDF content streams, but no PDF parser library is installed."
    else:
        detail = "No PDF parser library (`pypdf` or `PyMuPDF`) is installed."

    raise RuntimeError(
        f"Cannot parse PDF: {detail} Run `pip install pypdf` for text-based PDFs, "
        "or use LoreLock's Vision OCR importer for scanned PDFs."
    )


def extract_cbz_images(data: bytes) -> list[dict[str, Any]]:
    """Extract natural-sorted image pages from a `.cbz`/image `.zip` archive safely."""
    zf, lookup = _open_zip_validated(data, "CBZ")
    with zf:
        candidates = [
            norm_path
            for norm_path in lookup
            if not is_ignored_archive_path(norm_path)
            and posixpath.splitext(norm_path)[1].lower() in _CBZ_IMAGE_EXTENSIONS
        ]
        ordered = sorted(candidates, key=natural_sort_key)
        images: list[dict[str, Any]] = []
        for norm_path in ordered:
            img_bytes = read_zip_member_bytes(zf, lookup, norm_path)
            if not img_bytes:
                continue
            ext = posixpath.splitext(norm_path)[1].lower()
            images.append(
                {
                    "filename": norm_path,
                    "mime_type": _IMAGE_MIME_TYPES[ext],
                    "data": img_bytes,
                }
            )
        return images


def _parse_epub_opf_info(
    zf: zipfile.ZipFile,
    lookup: dict[str, zipfile.ZipInfo],
) -> tuple[list[str], dict[str, str], set[str]]:
    """Return `(spine_html_paths, image_mime_map, cover_paths)` from an EPUB's OPF."""
    container_bytes = read_zip_member_bytes(zf, lookup, "META-INF/container.xml")
    if container_bytes is None:
        return [], {}, set()
    try:
        container_root = ET.fromstring(container_bytes)
    except (ET.ParseError, DefusedXmlException):
        return [], {}, set()

    opf_raw_path = ""
    for elem in container_root.iter():
        if xml_localname(elem.tag) == "rootfile":
            candidate = (elem.attrib.get("full-path") or "").strip()
            if candidate:
                opf_raw_path = candidate
                break
    if not opf_raw_path:
        return [], {}, set()

    opf_path = normalize_zip_member_path(opf_raw_path)
    opf_bytes = read_zip_member_bytes(zf, lookup, opf_path)
    if opf_bytes is None:
        return [], {}, set()
    try:
        opf_root = ET.fromstring(opf_bytes)
    except (ET.ParseError, DefusedXmlException):
        return [], {}, set()

    meta_cover_id = ""
    for elem in opf_root.iter():
        if xml_localname(elem.tag) == "meta":
            if (elem.attrib.get("name") or "").strip().lower() == "cover":
                meta_cover_id = (elem.attrib.get("content") or "").strip()
                if meta_cover_id:
                    break

    opf_dir = posixpath.dirname(opf_path)
    manifest: dict[str, tuple[str, str, set[str]]] = {}
    image_mimes: dict[str, str] = {}
    cover_paths: set[str] = set()

    for elem in opf_root.iter():
        if xml_localname(elem.tag) == "item":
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
                resolve_relative_zip_path(opf_dir, href_no_frag)
                if opf_dir
                else normalize_zip_member_path(href_no_frag)
            )
            manifest[item_id] = (resolved, media_type, props)

            ext = posixpath.splitext(resolved)[1].lower()
            if media_type.startswith("image/") or ext in _IMAGE_MIME_TYPES:
                image_mimes[resolved] = media_type or _IMAGE_MIME_TYPES.get(ext, "application/octet-stream")
                stem_lower = posixpath.splitext(posixpath.basename(resolved))[0].lower()
                if (
                    "cover-image" in props
                    or (meta_cover_id and item_id == meta_cover_id)
                    or item_id.lower() in ("cover", "cover-image", "cover_image")
                    or stem_lower in ("cover", "cover-image", "cover_image")
                ):
                    cover_paths.add(resolved)

    spine_paths: list[str] = []
    nav_fallback_paths: list[str] = []
    seen: set[str] = set()
    for elem in opf_root.iter():
        if xml_localname(elem.tag) == "itemref":
            idref = (elem.attrib.get("idref") or "").strip()
            if not idref or idref not in manifest:
                continue
            resolved_path, media_type, props = manifest[idref]
            ext = posixpath.splitext(resolved_path)[1].lower()
            is_html = media_type in ("application/xhtml+xml", "text/html") or ext in _HTML_EXTENSIONS
            if not is_html or resolved_path in seen:
                continue
            seen.add(resolved_path)
            if "nav" in props:
                nav_fallback_paths.append(resolved_path)
            else:
                spine_paths.append(resolved_path)

    return (spine_paths or nav_fallback_paths), image_mimes, cover_paths


def _lookup_zip_member_info(
    lookup: dict[str, zipfile.ZipInfo],
    norm_path: str,
) -> zipfile.ZipInfo | None:
    """Locate ZipInfo by exact or case-insensitive normalized archive path."""
    info = lookup.get(norm_path)
    if info is not None:
        return info
    target_lower = norm_path.lower()
    for key, candidate in lookup.items():
        if key.lower() == target_lower:
            return candidate
    return None


def extract_epub_illustrations(
    epub_bytes: bytes,
    out_dir: Path,
    *,
    write_empty_manifest: bool = True,
    max_image_bytes: int = MAX_ILLUSTRATION_BYTES,
) -> list[dict[str, Any]]:
    """Extract non-cover chapter illustrations (`<img>` and SVG `<image>`) from EPUB spine HTML files."""
    zf, lookup = _open_zip_validated(epub_bytes, "EPUB")
    out_path = Path(out_dir).resolve()
    size_limit = max(1, int(max_image_bytes))
    results: list[dict[str, Any]] = []

    with zf:
        spine_paths, image_mimes, cover_paths = _parse_epub_opf_info(zf, lookup)
        if not spine_paths:
            candidates = [
                norm_path
                for norm_path in lookup
                if not is_ignored_archive_path(norm_path)
                and posixpath.splitext(norm_path)[1].lower() in _HTML_EXTENSIONS
            ]
            spine_paths = sorted(candidates, key=natural_sort_key)

        written_by_src: dict[str, str] = {}
        used_filenames: set[str] = set()

        for chapter_idx, html_path in enumerate(spine_paths, start=1):
            html_bytes = read_zip_member_bytes(zf, lookup, html_path)
            if not html_bytes:
                continue
            html_dir = posixpath.dirname(html_path)
            soup = BeautifulSoup(_decode_bytes_smart(html_bytes), "html.parser")

            for img_tag in soup.find_all(["img", "image"]):
                tag_name = (img_tag.name or "").lower()
                if tag_name == "img":
                    raw_src = str(img_tag.get("src") or "").strip()
                else:
                    raw_src = str(
                        img_tag.get("href")
                        or img_tag.get("xlink:href")
                        or next(
                            (
                                v
                                for k, v in img_tag.attrs.items()
                                if isinstance(k, str) and k.lower().endswith(":href") and v
                            ),
                            "",
                        )
                        or ""
                    ).strip()
                if not raw_src:
                    continue
                lower_src = raw_src.lower()
                if lower_src.startswith(("data:", "http://", "https://", "#")):
                    continue

                clean_src = urllib.parse.unquote(raw_src.split("#", 1)[0].split("?", 1)[0]).strip()
                if not clean_src:
                    continue

                resolved_img = (
                    resolve_relative_zip_path(html_dir, clean_src)
                    if html_dir
                    else normalize_zip_member_path(clean_src)
                )
                if resolved_img in cover_paths:
                    continue
                stem_lower = posixpath.splitext(posixpath.basename(resolved_img))[0].lower()
                if stem_lower in ("cover", "cover-image", "cover_image"):
                    continue

                ext = posixpath.splitext(resolved_img)[1].lower()
                if ext not in _ILLUSTRATION_IMAGE_EXTENSIONS:
                    continue
                mime_type = _IMAGE_MIME_TYPES.get(ext, "") or image_mimes.get(resolved_img, "")
                if not mime_type:
                    continue

                member_info = _lookup_zip_member_info(lookup, resolved_img)
                if member_info is None:
                    continue
                if int(member_info.file_size) > size_limit:
                    continue

                img_bytes = read_zip_member_bytes(zf, lookup, resolved_img)
                if not img_bytes or len(img_bytes) > size_limit:
                    continue

                if resolved_img in written_by_src:
                    saved_name = written_by_src[resolved_img]
                else:
                    raw_base = Path(posixpath.basename(resolved_img)).name
                    base_name = raw_base if raw_base and raw_base not in (".", "..") else f"ch{chapter_idx}_img{ext}"
                    candidate_name = base_name
                    counter = 2
                    while candidate_name in used_filenames:
                        stem = Path(base_name).stem
                        sfx = Path(base_name).suffix
                        candidate_name = f"{stem}_{counter}{sfx}"
                        counter += 1
                    used_filenames.add(candidate_name)
                    target_file = resolve_contained_path(out_path, candidate_name)
                    out_path.mkdir(parents=True, exist_ok=True)
                    atomic_write_bytes(target_file, img_bytes)
                    written_by_src[resolved_img] = candidate_name
                    saved_name = candidate_name

                alt_text = str(
                    img_tag.get("alt")
                    or img_tag.get("aria-label")
                    or img_tag.get("title")
                    or ""
                ).strip()
                results.append(
                    {
                        "chapter_index": chapter_idx,
                        "filename": saved_name,
                        "alt": alt_text,
                        "mime_type": mime_type,
                    }
                )

    if results or write_empty_manifest:
        out_path.mkdir(parents=True, exist_ok=True)
        manifest_path = resolve_contained_path(out_path, "illustrations_manifest.json")
        atomic_write_json(manifest_path, {"version": 1, "illustrations": results})

    return results


def _html_to_clean_text(raw_html: str) -> str:
    """Convert feed entry HTML/XHTML fragment into clean paragraph-preserved plain text."""
    if not raw_html.strip():
        return ""
    if "<" not in raw_html and ">" not in raw_html:
        return normalize_newlines(raw_html).strip()
    soup = BeautifulSoup(raw_html, "html.parser")
    return _extract_soup_prose(soup)


def _child_by_localname(parent: _StdET.Element, name: str) -> _StdET.Element | None:
    """Return the first direct child element matching `name` (case-insensitive localname)."""
    target = name.lower()
    for child in parent:
        if xml_localname(child.tag) == target:
            return child
    return None


def _children_by_localname(parent: _StdET.Element, name: str) -> list[_StdET.Element]:
    """Return all direct child elements matching `name` (case-insensitive localname)."""
    target = name.lower()
    return [child for child in parent if xml_localname(child.tag) == target]


def _atom_element_html(elem: _StdET.Element | None) -> str:
    """Extract HTML/text payload from an Atom `<content>` or `<summary>` element."""
    if elem is None:
        return ""
    ctype = (elem.attrib.get("type") or "").strip().lower()
    if ctype == "xhtml" or len(elem) > 0:
        inner = "".join(_StdET.tostring(child, encoding="unicode") for child in elem)
        return inner.strip() or (elem.text or "").strip()
    return (elem.text or "").strip()


def _detect_atom_or_opds(root: _StdET.Element, xml_bytes: bytes) -> str:
    """Distinguish OPDS catalogs from standard Atom 1.0 feeds."""
    head_text = xml_bytes[:4096].decode("utf-8", errors="ignore").lower()
    if "opds-spec.org" in head_text or "profile=opds-catalog" in head_text or "xmlns:opds" in head_text:
        return "opds"
    for elem in root.iter():
        if xml_localname(elem.tag) == "link":
            rel = (elem.attrib.get("rel") or "").lower()
            ltype = (elem.attrib.get("type") or "").lower()
            if "opds-spec.org" in rel or "opds-catalog" in ltype or ltype == "application/epub+zip":
                return "opds"
    return "atom"


def _resolve_feed_url(href: str, base_url: str) -> str:
    """Resolve relative feed links against `base_url` when provided."""
    cleaned = (href or "").strip()
    if not cleaned:
        return ""
    if base_url:
        return urllib.parse.urljoin(base_url, cleaned)
    return cleaned


def parse_feed_xml(xml_bytes: bytes, *, base_url: str = "") -> dict[str, Any]:
    """Parse public RSS 2.0, Atom 1.0, or OPDS XML feeds via `defusedxml.ElementTree`."""
    if not isinstance(xml_bytes, (bytes, bytearray)) or len(xml_bytes) == 0:
        raise ValueError("Feed XML bytes cannot be empty.")

    payload = bytes(xml_bytes)
    try:
        root = ET.fromstring(payload)
    except (ET.ParseError, DefusedXmlException) as exc:
        raise ValueError(f"Invalid feed XML: {exc}") from exc

    root_name = xml_localname(root.tag)
    entries: list[dict[str, Any]] = []

    if root_name in ("rss", "rdf"):
        found_channel = _child_by_localname(root, "channel")
        channel = found_channel if found_channel is not None else root
        title_el = _child_by_localname(channel, "title")
        feed_title = (title_el.text or "").strip() if title_el is not None else ""

        author = ""
        for key in ("managingeditor", "creator", "author"):
            auth_el = _child_by_localname(channel, key)
            if auth_el is not None and (auth_el.text or "").strip():
                author = (auth_el.text or "").strip()
                break

        items = _children_by_localname(channel, "item")
        if not items and root_name == "rdf":
            items = _children_by_localname(root, "item")

        for idx, item in enumerate(items, start=1):
            t_el = _child_by_localname(item, "title")
            l_el = _child_by_localname(item, "link")
            g_el = _child_by_localname(item, "guid")
            link_href = (l_el.text or "").strip() if l_el is not None else ""
            if not link_href and g_el is not None:
                if (g_el.attrib.get("isPermaLink") or "true").lower() == "true":
                    link_href = (g_el.text or "").strip()

            enc_el = _child_by_localname(item, "encoded")
            desc_el = _child_by_localname(item, "description")
            content_html = ""
            if enc_el is not None and (enc_el.text or "").strip():
                content_html = (enc_el.text or "").strip()
            elif desc_el is not None and (desc_el.text or "").strip():
                content_html = (desc_el.text or "").strip()

            pub_el = _child_by_localname(item, "pubdate")
            if pub_el is None:
                pub_el = _child_by_localname(item, "date")
            published = (pub_el.text or "").strip() if pub_el is not None else ""

            entries.append(
                {
                    "index": idx,
                    "title": (t_el.text or "").strip() if t_el is not None else "",
                    "url": _resolve_feed_url(link_href, base_url),
                    "content_html": content_html,
                    "content_text": _html_to_clean_text(content_html),
                    "published": published,
                }
            )

        return {
            "feed_type": "rss",
            "title": feed_title,
            "author": author,
            "entries": entries,
        }

    if root_name == "feed":
        feed_type = _detect_atom_or_opds(root, payload)
        title_el = _child_by_localname(root, "title")
        feed_title = (title_el.text or "").strip() if title_el is not None else ""

        author = ""
        auth_el = _child_by_localname(root, "author")
        if auth_el is not None:
            name_el = _child_by_localname(auth_el, "name")
            author = ((name_el.text if name_el is not None else auth_el.text) or "").strip()

        for idx, entry in enumerate(_children_by_localname(root, "entry"), start=1):
            t_el = _child_by_localname(entry, "title")
            links = _children_by_localname(entry, "link")
            chosen_href = ""
            for link in links:
                rel = (link.attrib.get("rel") or "").strip().lower()
                href = (link.attrib.get("href") or "").strip()
                if not href:
                    continue
                if feed_type == "opds" and "acquisition" in rel:
                    chosen_href = href
                    break
                if rel in ("", "alternate") and not chosen_href:
                    chosen_href = href
            if not chosen_href:
                for link in links:
                    href = (link.attrib.get("href") or "").strip()
                    if href:
                        chosen_href = href
                        break

            content_el = _child_by_localname(entry, "content")
            summary_el = _child_by_localname(entry, "summary")
            content_html = _atom_element_html(content_el) or _atom_element_html(summary_el)

            pub_el = _child_by_localname(entry, "published")
            if pub_el is None:
                pub_el = _child_by_localname(entry, "updated")
            published = (pub_el.text or "").strip() if pub_el is not None else ""

            entries.append(
                {
                    "index": idx,
                    "title": (t_el.text or "").strip() if t_el is not None else "",
                    "url": _resolve_feed_url(chosen_href, base_url),
                    "content_html": content_html,
                    "content_text": _html_to_clean_text(content_html),
                    "published": published,
                }
            )

        return {
            "feed_type": feed_type,
            "title": feed_title,
            "author": author,
            "entries": entries,
        }

    raise ValueError(f"Unsupported XML feed root element <{root_name}>.")


def _load_catalog_list(catalog_path: Path) -> list[dict[str, Any]]:
    """Read `catalog.json` entries as a normalized list while preserving extra metadata keys."""
    if not catalog_path.is_file():
        return []
    raw = json.loads(catalog_path.read_text(encoding="utf-8"))
    items = raw.get("books", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_slug = str(item.get("slug", "")).strip()
        if not item_slug:
            continue
        entry: dict[str, Any] = dict(item)
        entry.update(
            {
                "slug": item_slug,
                "zh_title": str(item.get("zh_title", "")).strip(),
                "en_title": str(item.get("en_title", "")).strip(),
                "author": str(item.get("author", "")).strip(),
                "genre": str(item.get("genre", "")).strip(),
                "book_id": str(item.get("book_id", "")).strip(),
            }
        )
        raw_lang = str(item.get("source_lang", "")).strip()
        if raw_lang:
            entry["source_lang"] = lang_profiles.normalize_source_lang(raw_lang)
        elif "source_lang" in entry:
            del entry["source_lang"]
        entries.append(entry)
    return entries


def _count_chapters_in_text(text: str, source_lang: str) -> int:
    """Count detected CJK or English chapter headings in accumulated raw text."""
    normalized_lang = lang_profiles.normalize_source_lang(source_lang)
    resolved_lang = (
        lang_profiles.detect_source_language(text)
        if normalized_lang == "auto"
        else normalized_lang
    )
    profile = lang_profiles.get_language_profile(resolved_lang)
    count = 0
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped and len(stripped) <= 100 and profile.chapter_header_re.match(stripped):
            count += 1
    if count > 0:
        return count

    for line in text.split("\n"):
        stripped = line.strip()
        if stripped and len(stripped) <= 100 and _EN_CHAPTER_HEADER_RE.match(stripped):
            count += 1
    return max(1, count)


def append_clipped_chapter(
    root_dir: Path,
    *,
    slug: str,
    title: str,
    text: str,
    url: str = "",
    book_title: str = "",
    author: str = "Unknown",
    source_lang: str = "auto",
    workspace_id: str = "default",
) -> dict[str, Any]:
    """Append a legally clipped chapter to `raw/<slug>/<slug>.txt` and register catalog if new."""
    del url  # Retained in API signature for caller provenance without polluting raw novel prose.
    valid_slug = validate_slug(slug)
    clean_text = normalize_newlines(str(text or "")).strip()
    if not clean_text:
        raise ValueError("Clipped chapter text cannot be empty.")
    clean_title = str(title or "").strip()

    first_line = clean_text.split("\n", 1)[0].strip()
    if clean_title and not first_line.startswith(clean_title):
        chapter_block = f"{clean_title}\n\n{clean_text}"
    else:
        chapter_block = clean_text

    root_path = Path(root_dir).resolve()
    catalog_path = resolve_contained_path(root_path, "catalog.json")
    raw_root = resolve_contained_path(root_path, "raw")
    book_raw_dir = resolve_contained_path(raw_root, valid_slug)
    raw_path = resolve_contained_path(book_raw_dir, f"{valid_slug}.txt")
    work_root = resolve_contained_path(root_path, "work")
    book_work_dir = resolve_contained_path(work_root, valid_slug)

    with _CLIP_LOCK:
        book_raw_dir.mkdir(parents=True, exist_ok=True)
        book_work_dir.mkdir(parents=True, exist_ok=True)
        existing = raw_path.read_text(encoding="utf-8").strip() if raw_path.is_file() else ""
        updated_text = f"{existing}\n\n{chapter_block}\n" if existing else f"{chapter_block}\n"
        atomic_write_text(raw_path, updated_text, backup=raw_path.exists())

    normalized_lang = lang_profiles.normalize_source_lang(source_lang)
    resolved_lang = (
        lang_profiles.detect_source_language(updated_text)
        if normalized_lang == "auto"
        else normalized_lang
    )
    chapter_count = _count_chapters_in_text(updated_text, resolved_lang)

    with _CATALOG_LOCK:
        entries = _load_catalog_list(catalog_path)
        created_book = not any(item["slug"] == valid_slug for item in entries)
        if created_book:
            resolved_title = (book_title or clean_title or valid_slug).strip()
            new_entry: dict[str, str] = {
                "slug": valid_slug,
                "zh_title": resolved_title,
                "en_title": resolved_title,
                "author": (author or "").strip() or "Unknown",
                "genre": "Unknown",
                "book_id": "",
                "workspace_id": str(workspace_id or "default").strip().lower() or "default",
            }
            if resolved_lang in lang_profiles.SUPPORTED_SOURCE_LANGS:
                new_entry["source_lang"] = resolved_lang
            entries.append(new_entry)
            atomic_write_json(catalog_path, entries, backup=catalog_path.is_file())

    return {
        "slug": valid_slug,
        "chapter_count": chapter_count,
        "raw_path": str(raw_path),
        "created_book": created_book,
    }
