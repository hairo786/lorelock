"""OPDS 1.2 Atom XML catalog and OpenSearch renderer for LoreLock Studio."""

from __future__ import annotations

import re
import socket
import urllib.parse
from collections import Counter
from datetime import datetime, timezone
from typing import Any
from xml.sax.saxutils import escape, quoteattr

_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean_xml(value: Any) -> str:
    """Strip XML 1.0 illegal control characters before XML escaping."""
    return _XML_CTRL_RE.sub("", str(value or ""))


def _xml_escape(value: Any) -> str:
    return escape(_clean_xml(value))


def _xml_quoteattr(value: Any) -> str:
    return quoteattr(_clean_xml(value))

OPDS_NAV_MIME = "application/atom+xml;profile=opds-catalog;kind=navigation"
OPDS_ACQ_MIME = "application/atom+xml;profile=opds-catalog;kind=acquisition"
OPENSEARCH_MIME = "application/opensearchdescription+xml"
EPUB_MIME = "application/epub+zip"


def _utc_now_iso() -> str:
    """Return an RFC-3339 / ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _abs_url(base_url: str, path: str) -> str:
    """Join `base_url` and `path` cleanly without double slashes."""
    base = (base_url or "").strip().rstrip("/")
    clean_path = path if path.startswith("/") else f"/{path}"
    return f"{base}{clean_path}" if base else clean_path


def get_lan_ip() -> str:
    """Best-effort local LAN IPv4 address via UDP connect (no packets sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.5)
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and ip != "0.0.0.0":
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def _is_epub_book(book: dict[str, Any]) -> bool:
    """Return True if the book has an EPUB artifact or omits the artifacts dict."""
    artifacts = book.get("artifacts")
    if isinstance(artifacts, dict) and "has_epub" in artifacts:
        return bool(artifacts.get("has_epub"))
    return True


def _extract_book_fields(book: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize book metadata fields from dashboard summary or flat dicts."""
    if not isinstance(book, dict):
        return None
    meta = book.get("meta") if isinstance(book.get("meta"), dict) else {}
    slug = str(book.get("slug") or meta.get("slug") or "").strip()
    if not slug:
        return None

    zh_title = str(meta.get("zh_title") or book.get("zh_title") or "").strip()
    en_title = (
        str(
            meta.get("en_title")
            or book.get("en_title")
            or book.get("title")
            or zh_title
            or slug
        ).strip()
        or slug
    )
    author = str(meta.get("author") or book.get("author") or "Unknown").strip() or "Unknown"
    genre = str(meta.get("genre") or book.get("genre") or "Unknown").strip() or "Unknown"
    target_lang = (
        str(
            meta.get("target_lang")
            or book.get("target_lang")
            or meta.get("language")
            or book.get("language")
            or "en"
        ).strip()
        or "en"
    )
    updated_at = str(book.get("updated_at") or "").strip() or _utc_now_iso()

    custom_summary = str(
        book.get("summary") or book.get("description") or meta.get("description") or ""
    ).strip()
    if custom_summary:
        summary = custom_summary
    else:
        parts: list[str] = []
        if zh_title and zh_title != en_title:
            parts.append(zh_title)
        if genre:
            parts.append(genre)
        chapters_count = int(book.get("chapters_count") or 0)
        if chapters_count > 0:
            parts.append(f"{chapters_count} chapters")
        english_words = int(book.get("english_words") or 0)
        if english_words > 0:
            parts.append(f"{english_words:,} words")
        summary = " • ".join(parts) if parts else f"Translated novel: {en_title}"

    return {
        "slug": slug,
        "en_title": en_title,
        "zh_title": zh_title,
        "author": author,
        "genre": genre,
        "target_lang": target_lang,
        "summary": summary,
        "updated_at": updated_at,
    }


def _feed_header(
    base_url: str,
    *,
    feed_id: str,
    title: str,
    self_href: str,
    self_mime: str,
    updated: str,
    include_up: bool = False,
) -> list[str]:
    """Build standard OPDS 1.2 Atom XML feed header lines."""
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:dc="http://purl.org/dc/terms/" '
        'xmlns:opds="http://opds-spec.org/2010/catalog">',
        f"  <id>{_xml_escape(feed_id)}</id>",
        f"  <title>{_xml_escape(title)}</title>",
        f"  <updated>{_xml_escape(updated)}</updated>",
        "  <author><name>LoreLock Studio</name></author>",
        f'  <link rel="self" href={_xml_quoteattr(_abs_url(base_url, self_href))} type={_xml_quoteattr(self_mime)}/>',
        f'  <link rel="start" href={_xml_quoteattr(_abs_url(base_url, "/opds"))} type={_xml_quoteattr(OPDS_NAV_MIME)}/>',
    ]
    if include_up:
        lines.append(
            f'  <link rel="up" href={_xml_quoteattr(_abs_url(base_url, "/opds"))} type={_xml_quoteattr(OPDS_NAV_MIME)}/>'
        )
    lines.append(
        f'  <link rel="search" href={_xml_quoteattr(_abs_url(base_url, "/opds/search.xml"))} '
        f'type={_xml_quoteattr(OPENSEARCH_MIME)} title="Search LoreLock Library"/>'
    )
    return lines


def render_opds_root(base_url: str, books: list[dict[str, Any]]) -> str:
    """Render the root OPDS 1.2 navigation feed linking to /opds/all, /opds/genres, and OpenSearch."""
    now_iso = _utc_now_iso()
    epub_books = [b for b in books if isinstance(b, dict) and _is_epub_book(b)]
    genres = {
        (
            str((b.get("meta") or {}).get("genre") or b.get("genre") or "Unknown").strip()
            or "Unknown"
        )
        for b in epub_books
    }

    lines = _feed_header(
        base_url,
        feed_id="urn:lorelock:opds:root",
        title="LoreLock Library",
        self_href="/opds",
        self_mime=OPDS_NAV_MIME,
        updated=now_iso,
        include_up=False,
    )

    lines.extend(
        [
            "  <entry>",
            "    <id>urn:lorelock:opds:all</id>",
            f"    <title>{escape(f'All Books ({len(epub_books)})')}</title>",
            f"    <updated>{escape(now_iso)}</updated>",
            f'    <content type="text">{escape(f"Browse all {len(epub_books)} translated EPUBs in LoreLock.")}</content>',
            f'    <link rel="subsection" href={quoteattr(_abs_url(base_url, "/opds/all"))} type={quoteattr(OPDS_ACQ_MIME)}/>',
            "  </entry>",
            "  <entry>",
            "    <id>urn:lorelock:opds:genres</id>",
            f"    <title>{escape(f'By Genre ({len(genres)})')}</title>",
            f"    <updated>{escape(now_iso)}</updated>",
            f'    <content type="text">{escape("Browse translated books grouped by genre.")}</content>',
            f'    <link rel="subsection" href={quoteattr(_abs_url(base_url, "/opds/genres"))} type={quoteattr(OPDS_NAV_MIME)}/>',
            "  </entry>",
            "</feed>",
        ]
    )
    return "\n".join(lines) + "\n"


def render_opds_acquisition(
    base_url: str,
    books: list[dict[str, Any]],
    *,
    feed_id: str,
    title: str,
    self_href: str,
) -> str:
    """Render an OPDS 1.2 Atom acquisition feed for EPUB books."""
    now_iso = _utc_now_iso()
    lines = _feed_header(
        base_url,
        feed_id=feed_id,
        title=title,
        self_href=self_href,
        self_mime=OPDS_ACQ_MIME,
        updated=now_iso,
        include_up=True,
    )

    for raw_book in books:
        if not isinstance(raw_book, dict) or not _is_epub_book(raw_book):
            continue
        info = _extract_book_fields(raw_book)
        if info is None:
            continue

        slug_enc = urllib.parse.quote(info["slug"], safe="")
        epub_href = _abs_url(base_url, f"/api/books/{slug_enc}/download/epub")
        cover_href = _abs_url(base_url, f"/api/books/{slug_enc}/cover")
        raw_cover_path = str(
            (raw_book.get("files") or {}).get("cover")
            or raw_book.get("cover_path")
            or ""
        ).lower()
        cover_mime = "image/jpeg" if raw_cover_path.endswith((".jpg", ".jpeg")) else "image/png"

        lines.extend(
            [
                "  <entry>",
                f"    <id>{_xml_escape('urn:lorelock:book:' + info['slug'])}</id>",
                f"    <title>{_xml_escape(info['en_title'])}</title>",
                f"    <updated>{_xml_escape(info['updated_at'])}</updated>",
                f"    <author><name>{_xml_escape(info['author'])}</name></author>",
                f"    <dc:language>{_xml_escape(info['target_lang'])}</dc:language>",
                f'    <category term={_xml_quoteattr(info["genre"])} label={_xml_quoteattr(info["genre"])}/>',
                f'    <summary type="text">{_xml_escape(info["summary"])}</summary>',
                f'    <link rel="http://opds-spec.org/acquisition" type={_xml_quoteattr(EPUB_MIME)} href={_xml_quoteattr(epub_href)}/>',
                f'    <link rel="http://opds-spec.org/image" type={_xml_quoteattr(cover_mime)} href={_xml_quoteattr(cover_href)}/>',
                f'    <link rel="http://opds-spec.org/image/thumbnail" type={_xml_quoteattr(cover_mime)} href={_xml_quoteattr(cover_href)}/>',
                "  </entry>",
            ]
        )

    lines.append("</feed>")
    return "\n".join(lines) + "\n"


def render_opds_genres(base_url: str, books: list[dict[str, Any]]) -> str:
    """Render an OPDS 1.2 navigation feed grouping EPUB books by genre."""
    now_iso = _utc_now_iso()
    counts: Counter[str] = Counter()
    for raw_book in books:
        if not isinstance(raw_book, dict) or not _is_epub_book(raw_book):
            continue
        info = _extract_book_fields(raw_book)
        if info is None:
            continue
        counts[info["genre"]] += 1

    lines = _feed_header(
        base_url,
        feed_id="urn:lorelock:opds:genres",
        title="Genres — LoreLock Library",
        self_href="/opds/genres",
        self_mime=OPDS_NAV_MIME,
        updated=now_iso,
        include_up=True,
    )

    for genre in sorted(counts.keys(), key=str.casefold):
        count = counts[genre]
        genre_encoded = urllib.parse.quote(genre, safe="")
        href = _abs_url(base_url, f"/opds/genres/{genre_encoded}")
        label = f"{genre} ({count})"
        desc = f"{count} translated book{'s' if count != 1 else ''} in {genre}."
        lines.extend(
            [
                "  <entry>",
                f"    <id>{_xml_escape('urn:lorelock:opds:genre:' + genre_encoded)}</id>",
                f"    <title>{_xml_escape(label)}</title>",
                f"    <updated>{escape(now_iso)}</updated>",
                f'    <content type="text">{escape(desc)}</content>',
                f'    <link rel="subsection" href={quoteattr(href)} type={quoteattr(OPDS_ACQ_MIME)}/>',
                "  </entry>",
            ]
        )

    lines.append("</feed>")
    return "\n".join(lines) + "\n"


def render_opensearch_xml(base_url: str) -> str:
    """Render an OpenSearch 1.1 description XML pointing to /opds/search?q={searchTerms}."""
    template_url = _abs_url(base_url, "/opds/search") + "?q={searchTerms}"
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">',
        "  <ShortName>LoreLock</ShortName>",
        "  <Description>Search translated novels in the LoreLock library</Description>",
        "  <InputEncoding>UTF-8</InputEncoding>",
        "  <OutputEncoding>UTF-8</OutputEncoding>",
        f"  <Url type={quoteattr(OPDS_ACQ_MIME)} template={quoteattr(template_url)}/>",
        "</OpenSearchDescription>",
    ]
    return "\n".join(lines) + "\n"
