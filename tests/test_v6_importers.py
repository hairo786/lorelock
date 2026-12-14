"""Unit tests for LoreLock v6.0 Track B: multi-format importers, feeds, and browser clipper."""

from __future__ import annotations

import email.mime.multipart
import email.mime.text
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import acquirer  # noqa: E402
import importers  # noqa: E402
from server.store import InvalidSlugError, PathTraversalError  # noqa: E402


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    """Build an in-memory ZIP archive from `{arcname: raw_bytes}`."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, data in entries.items():
            zf.writestr(arcname, data)
    return buf.getvalue()


def _make_synthetic_docx_bytes(
    *,
    title: str = "Azure Sword Chronicles",
    author: str = "Ink Feather",
    extra_entries: dict[str, bytes] | None = None,
) -> bytes:
    """Create a minimal valid `.docx` archive with core metadata and Heading1/Heading2 chapters."""
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{author}</dc:creator>"
        "</cp:coreProperties>"
    ).encode("utf-8")

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:pPr><w:pStyle w:val=\"Heading1\"/></w:pPr>"
        "<w:r><w:t>第一章 初遇</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>少年站在山门之前，目光坚定。</w:t></w:r></w:p>"
        "<w:p><w:pPr><w:pStyle w:val=\"Heading2\"/></w:pPr>"
        "<w:r><w:t>第二章 问道</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>风雪夜归，剑意凛然。</w:t></w:r></w:p>"
        "<w:sectPr/>"
        "</w:body>"
        "</w:document>"
    ).encode("utf-8")

    entries = {
        "[Content_Types].xml": b'<?xml version="1.0" encoding="UTF-8"?><Types/>',
        "docProps/core.xml": core_xml,
        "word/document.xml": document_xml,
    }
    if extra_entries:
        entries.update(extra_entries)
    return _make_zip_bytes(entries)


def _make_illustrated_epub_bytes(*, evil_img_src: str = "") -> bytes:
    """Create a synthetic EPUB with a cover image (excluded) and chapter illustrations."""
    img1_src = evil_img_src or "../images/ch1_scene.png"
    ch1_html = (
        "<html><body>"
        "<h1>第一章 初入仙途</h1>"
        "<p>青云峰上云雾缭绕。</p>"
        f'<img src="{img1_src}" alt="Cloud Peak Gate"/>'
        "</body></html>"
    )
    ch2_html = (
        "<html><body>"
        "<h1>第二章 古剑出鞘</h1>"
        "<p>剑光破空。</p>"
        '<img src="../images/ch2_blade.jpg" alt="Ancient Sword"/>'
        '<img src="../images/cover.jpg" alt="Cover"/>'
        "</body></html>"
    )
    opf_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<meta name="cover" content="cover-img"/>'
        "</metadata>"
        "<manifest>"
        '<item id="ch1" href="text/ch1.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="ch2" href="text/ch2.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="cover-img" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>'
        '<item id="ill1" href="images/ch1_scene.png" media-type="image/png"/>'
        '<item id="ill2" href="images/ch2_blade.jpg" media-type="image/jpeg"/>'
        "</manifest>"
        "<spine>"
        '<itemref idref="ch1"/>'
        '<itemref idref="ch2"/>'
        "</spine>"
        "</package>"
    )
    container_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles>"
        "</container>"
    )
    return _make_zip_bytes(
        {
            "mimetype": b"application/epub+zip",
            "META-INF/container.xml": container_xml.encode("utf-8"),
            "OEBPS/content.opf": opf_xml.encode("utf-8"),
            "OEBPS/text/ch1.xhtml": ch1_html.encode("utf-8"),
            "OEBPS/text/ch2.xhtml": ch2_html.encode("utf-8"),
            "OEBPS/images/cover.jpg": b"\xff\xd8\xff\xe0COVER_BYTES",
            "OEBPS/images/ch1_scene.png": b"\x89PNG\r\n\x1a\nSCENE_PNG",
            "OEBPS/images/ch2_blade.jpg": b"\xff\xd8\xff\xe0BLADE_JPG",
        }
    )


class TestDocumentImporters(unittest.TestCase):
    """Tests for DOCX, HTML, MHTML, PDF, CBZ, and EPUB illustration extractors."""

    def test_extract_docx_bytes_and_zip_slip_blocking(self) -> None:
        docx_bytes = _make_synthetic_docx_bytes()
        parsed = importers.extract_docx_bytes(docx_bytes)
        self.assertEqual(parsed["format"], "docx")
        self.assertEqual(parsed["title"], "Azure Sword Chronicles")
        self.assertEqual(parsed["author"], "Ink Feather")
        self.assertEqual(parsed["chapters_detected"], 2)
        self.assertIn("# 第一章 初遇", parsed["text"])
        self.assertIn("## 第二章 问道", parsed["text"])
        self.assertIn("少年站在山门之前，目光坚定。", parsed["text"])

        evil_docx = _make_synthetic_docx_bytes(extra_entries={"../../evil.txt": b"boom"})
        with self.assertRaises(PathTraversalError):
            importers.extract_docx_bytes(evil_docx)

    def test_extract_html_and_mhtml_bytes(self) -> None:
        html_doc = (
            "<!DOCTYPE html><html><head>"
            "<title>Mist Valley</title>"
            '<meta name="author" content="Cloud Writer"/>'
            "<style>.hidden{display:none;}</style>"
            "<script>console.log('ad');</script>"
            "</head><body>"
            "<nav>Home | Index | Login</nav>"
            "<aside>Recommended Ads</aside>"
            "<article>"
            "<h1>第一章 雾谷</h1>"
            "<p>晨雾散尽，古道浮现。</p>"
            "<p>林风迈步向前。</p>"
            "</article>"
            "<footer>Site Footer Navigation</footer>"
            "</body></html>"
        ).encode("utf-8")

        res_html = importers.extract_html_bytes(html_doc, filename="chapter.html")
        self.assertEqual(res_html["format"], "html")
        self.assertEqual(res_html["title"], "Mist Valley")
        self.assertEqual(res_html["author"], "Cloud Writer")
        self.assertIn("第一章 雾谷", res_html["text"])
        self.assertIn("晨雾散尽，古道浮现。", res_html["text"])
        self.assertNotIn("Home | Index", res_html["text"])
        self.assertNotIn("Recommended Ads", res_html["text"])
        self.assertNotIn("Site Footer Navigation", res_html["text"])
        self.assertNotIn("console.log", res_html["text"])

        # Build synthetic MHTML multipart/related payload
        msg = email.mime.multipart.MIMEMultipart("related")
        msg["Subject"] = "Saved Web Chapter"
        msg["MIME-Version"] = "1.0"
        part_html = email.mime.text.MIMEText(html_doc.decode("utf-8"), "html", "utf-8")
        msg.attach(part_html)
        mhtml_bytes = msg.as_bytes()

        res_mhtml = importers.extract_html_bytes(mhtml_bytes, filename="saved.mhtml")
        self.assertEqual(res_mhtml["format"], "mhtml")
        self.assertEqual(res_mhtml["title"], "Mist Valley")
        self.assertIn("林风迈步向前。", res_mhtml["text"])

    def test_extract_pdf_bytes_missing_parser_and_mocked_pypdf(self) -> None:
        scanned_pdf = b"%PDF-1.4\n1 0 obj << /Subtype /Image >> endobj\n%%EOF"
        with patch.dict(sys.modules, {"pypdf": None, "fitz": None}):
            with self.assertRaises(RuntimeError) as ctx:
                importers.extract_pdf_bytes(scanned_pdf)
            err_msg = str(ctx.exception)
            self.assertIn("pip install pypdf", err_msg)
            self.assertIn("Vision OCR", err_msg)

        # Mocked pypdf extraction works cleanly when available
        fake_page = MagicMock()
        fake_page.extract_text.return_value = "第一章 雪夜\n长剑鸣响。"
        fake_reader = MagicMock()
        fake_reader.pages = [fake_page]
        fake_reader.metadata = SimpleNamespace(title="Snow Night", author="Frost")
        fake_pypdf = SimpleNamespace(PdfReader=MagicMock(return_value=fake_reader))

        with patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            parsed = importers.extract_pdf_bytes(b"%PDF-1.4\n%%EOF")
        self.assertEqual(parsed["format"], "pdf")
        self.assertEqual(parsed["title"], "Snow Night")
        self.assertEqual(parsed["author"], "Frost")
        self.assertIn("第一章 雪夜", parsed["text"])

    def test_extract_cbz_images_natural_sort_and_zip_slip(self) -> None:
        cbz_bytes = _make_zip_bytes(
            {
                "__MACOSX/._page_1.png": b"junk",
                ".DS_Store": b"junk",
                "vol1/page_10.webp": b"WEBP10",
                "vol1/page_2.jpg": b"JPG2",
                "vol1/page_1.png": b"PNG1",
                "notes.txt": b"not an image",
            }
        )
        pages = importers.extract_cbz_images(cbz_bytes)
        self.assertEqual(
            [p["filename"] for p in pages],
            ["vol1/page_1.png", "vol1/page_2.jpg", "vol1/page_10.webp"],
        )
        self.assertEqual(
            [p["mime_type"] for p in pages],
            ["image/png", "image/jpeg", "image/webp"],
        )
        self.assertEqual(pages[0]["data"], b"PNG1")

        evil_cbz = _make_zip_bytes({"../escape.png": b"PNG"})
        with self.assertRaises(PathTraversalError):
            importers.extract_cbz_images(evil_cbz)

    def test_extract_epub_illustrations_and_zip_slip(self) -> None:
        epub_bytes = _make_illustrated_epub_bytes()
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "illustrations"
            items = importers.extract_epub_illustrations(epub_bytes, out_dir)
            self.assertEqual(len(items), 2)
            self.assertEqual(
                items[0],
                {
                    "chapter_index": 1,
                    "filename": "ch1_scene.png",
                    "alt": "Cloud Peak Gate",
                    "mime_type": "image/png",
                },
            )
            self.assertEqual(
                items[1],
                {
                    "chapter_index": 2,
                    "filename": "ch2_blade.jpg",
                    "alt": "Ancient Sword",
                    "mime_type": "image/jpeg",
                },
            )
            self.assertTrue((out_dir / "ch1_scene.png").is_file())
            self.assertTrue((out_dir / "ch2_blade.jpg").is_file())
            self.assertFalse((out_dir / "cover.jpg").exists())
            manifest_path = out_dir / "illustrations_manifest.json"
            self.assertTrue(manifest_path.is_file())
            manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(len(manifest_data["illustrations"]), 2)

            # Traversal inside <img src="..."> must be rejected
            evil_epub = _make_illustrated_epub_bytes(evil_img_src="../../../etc/passwd.png")
            with self.assertRaises(PathTraversalError):
                importers.extract_epub_illustrations(evil_epub, Path(tmpdir) / "evil_out")


class TestFeedImporters(unittest.TestCase):
    """Tests for RSS 2.0, Atom 1.0, OPDS parsing, and clipped chapter appending."""

    def test_parse_rss_atom_opds(self) -> None:
        rss_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
            "<channel>"
            "<title>Cloud Novel RSS</title>"
            "<managingEditor>Author A</managingEditor>"
            "<item>"
            "<title>Chapter 1: Dawn</title>"
            "<link>/ch/1</link>"
            "<pubDate>Mon, 01 Jan 2026 00:00:00 GMT</pubDate>"
            "<content:encoded><![CDATA[<p>Sun rises over the valley.</p>]]></content:encoded>"
            "</item>"
            "</channel>"
            "</rss>"
        ).encode("utf-8")

        parsed_rss = importers.parse_feed_xml(rss_xml, base_url="https://example.com/feed.xml")
        self.assertEqual(parsed_rss["feed_type"], "rss")
        self.assertEqual(parsed_rss["title"], "Cloud Novel RSS")
        self.assertEqual(parsed_rss["author"], "Author A")
        self.assertEqual(len(parsed_rss["entries"]), 1)
        self.assertEqual(parsed_rss["entries"][0]["url"], "https://example.com/ch/1")
        self.assertIn("Sun rises over the valley.", parsed_rss["entries"][0]["content_text"])

        atom_xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            "<title>Atom Tales</title>"
            "<author><name>Author B</name></author>"
            "<entry>"
            "<title>Episode 1</title>"
            '<link rel="alternate" href="https://example.com/ep1"/>'
            "<published>2026-02-01T12:00:00Z</published>"
            '<content type="html">&lt;p&gt;Wind blows softly.&lt;/p&gt;</content>'
            "</entry>"
            "</feed>"
        ).encode("utf-8")

        parsed_atom = importers.parse_feed_xml(atom_xml)
        self.assertEqual(parsed_atom["feed_type"], "atom")
        self.assertEqual(parsed_atom["author"], "Author B")
        self.assertEqual(parsed_atom["entries"][0]["content_text"], "Wind blows softly.")

        opds_xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opds="http://opds-spec.org/2010/catalog">'
            "<title>Public Domain OPDS</title>"
            "<author><name>Curator</name></author>"
            "<entry>"
            "<title>Journey West</title>"
            '<link rel="http://opds-spec.org/acquisition/open-access" type="application/epub+zip" href="/books/west.epub"/>'
            "<summary>Classic tale.</summary>"
            "<updated>2026-03-01T00:00:00Z</updated>"
            "</entry>"
            "</feed>"
        ).encode("utf-8")

        parsed_opds = importers.parse_feed_xml(opds_xml, base_url="https://opds.example.org/catalog.xml")
        self.assertEqual(parsed_opds["feed_type"], "opds")
        self.assertEqual(parsed_opds["entries"][0]["url"], "https://opds.example.org/books/west.epub")
        self.assertEqual(parsed_opds["entries"][0]["content_text"], "Classic tale.")

    def test_append_clipped_chapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            res1 = importers.append_clipped_chapter(
                root,
                slug="clipped_tale",
                title="第一章 初逢",
                text="青山绿水，少年独行。",
                url="https://example.org/ch/1",
                book_title="Clipped Tale",
                author="Web Author",
            )
            self.assertEqual(res1["slug"], "clipped_tale")
            self.assertEqual(res1["chapter_count"], 1)
            self.assertTrue(res1["created_book"])
            raw_file = Path(res1["raw_path"])
            self.assertTrue(raw_file.is_file())
            self.assertNotIn("https://example.org", raw_file.read_text(encoding="utf-8"))

            res2 = importers.append_clipped_chapter(
                root,
                slug="clipped_tale",
                title="第二章 再遇",
                text="暮色苍茫，剑声忽起。",
            )
            self.assertFalse(res2["created_book"])
            self.assertEqual(res2["chapter_count"], 2)
            full_text = raw_file.read_text(encoding="utf-8")
            self.assertIn("第一章 初逢", full_text)
            self.assertIn("第二章 再遇", full_text)

            with self.assertRaises(InvalidSlugError):
                importers.append_clipped_chapter(
                    root, slug="../bad", title="Ch 1", text="Hello"
                )


class TestAcquirerV6Integration(unittest.TestCase):
    """Tests for acquirer preview_import and import_to_catalog routing v6 formats."""

    def test_acquirer_preview_and_import_docx_html_and_illustrated_epub(self) -> None:
        self.assertIn(".docx", acquirer.SUPPORTED_IMPORT_EXTENSIONS)
        self.assertIn(".html", acquirer.SUPPORTED_IMPORT_EXTENSIONS)
        self.assertIn(".mhtml", acquirer.SUPPORTED_IMPORT_EXTENSIONS)
        self.assertIn(".pdf", acquirer.SUPPORTED_IMPORT_EXTENSIONS)
        self.assertIn(".cbz", acquirer.SUPPORTED_IMPORT_EXTENSIONS)

        docx_bytes = _make_synthetic_docx_bytes()
        docx_preview = acquirer.preview_import("azure_sword.docx", docx_bytes)
        self.assertEqual(docx_preview["source_format"], "docx")
        self.assertEqual(docx_preview["chapters_detected"], 2)
        self.assertEqual(docx_preview["sample_titles"], ["第一章 初遇", "第二章 问道"])

        html_bytes = (
            "<html><head><title>Sea Gate</title></head><body>"
            "<nav>Menu</nav>"
            "<h1>第一章 海门</h1><p>潮声拍岸。</p>"
            "</body></html>"
        ).encode("utf-8")
        html_preview = acquirer.preview_import("sea_gate.html", html_bytes)
        self.assertEqual(html_preview["source_format"], "html")
        self.assertEqual(html_preview["chapters_detected"], 1)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            docx_imp = acquirer.import_to_catalog(
                root, "azure_sword.docx", docx_bytes, slug="azure_docx"
            )
            self.assertEqual(docx_imp["slug"], "azure_docx")
            self.assertEqual(docx_imp["chapters_detected"], 2)
            self.assertTrue((root / "raw" / "azure_docx" / "azure_docx.txt").is_file())

            epub_bytes = _make_illustrated_epub_bytes()
            epub_imp = acquirer.import_to_catalog(
                root, "illustrated.epub", epub_bytes, slug="illus_book"
            )
            self.assertEqual(epub_imp["illustrations_count"], 2)
            ills_dir = root / "work" / "illus_book" / "illustrations"
            self.assertTrue((ills_dir / "ch1_scene.png").is_file())
            self.assertTrue((ills_dir / "ch2_blade.jpg").is_file())
            self.assertTrue((ills_dir / "illustrations_manifest.json").is_file())


if __name__ == "__main__":
    unittest.main()
