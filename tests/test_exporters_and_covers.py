"""Unit tests for src/cover_generator.py and src/exporters.py."""

from __future__ import annotations

import base64
import json
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import cover_generator
import exporters

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _read_png_ihdr(png_bytes: bytes) -> tuple[int, int, int, int]:
    """Parse PNG signature and IHDR chunk, returning (width, height, bit_depth, color_type)."""
    assert png_bytes[:8] == PNG_SIGNATURE
    ihdr_len = struct.unpack("!I", png_bytes[8:12])[0]
    ihdr_tag = png_bytes[12:16]
    assert ihdr_tag == b"IHDR"
    assert ihdr_len == 13
    ihdr_data = png_bytes[16 : 16 + 13]
    width, height, bit_depth, color_type, _comp, _filt, _inter = struct.unpack(
        "!IIBBBBB", ihdr_data
    )
    return width, height, bit_depth, color_type


def _write_sample_translated_and_chapters(
    work_book_dir: Path,
    *,
    mismatch_paragraphs: bool = False,
) -> tuple[Path, Path]:
    chapters = [
        {
            "index": 1,
            "title": "第1章 启程",
            "text": "林默推开古庙大门。\n\n系统提示：觉醒成功。\n\n夜风吹过长阶。"
            if not mismatch_paragraphs
            else "第一段。\n\n第二段。\n\n第三段多余中文段落。",
            "hanzi_count": 30,
        },
        {
            "index": 2,
            "title": "第2章 暗潮",
            "text": "他握紧手中的长剑。\n\n远处传来钟声。",
            "hanzi_count": 20,
        },
    ]
    translated = {
        "metadata": {"english_words": 60},
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 启程",
                "translation": (
                    "## Chapter 1: Departure\n\n"
                    "Lin Mo pushed open the **ancient** temple gate [TL: Traditional mountain gate].\n\n"
                    "[System Notice: Awakening Complete]\n\n"
                    "Night wind swept across the stone steps."
                    if not mismatch_paragraphs
                    else "## Chapter 1: Departure\n\nFirst English paragraph.\n\nSecond English paragraph."
                ),
                "tl_notes": [
                    {
                        "id": "note-temple",
                        "anchor_text": "temple gate",
                        "note": "Refers to the mountain archway of the sect.",
                    }
                ],
                "english_word_count": 35,
            },
            {
                "index": 2,
                "source_title": "第2章 暗潮",
                "translation": (
                    "## Chapter 2: Undertow\n\n"
                    "He tightened his grip on the *longsword*.\n\n"
                    "A distant bell tolled across the valley."
                ),
                "english_word_count": 25,
            },
        ],
    }
    work_book_dir.mkdir(parents=True, exist_ok=True)
    chapters_path = work_book_dir / "chapters.json"
    translated_path = work_book_dir / "translated.json"
    chapters_path.write_text(
        json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    translated_path.write_text(
        json.dumps(translated, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return translated_path, chapters_path


class TestCoverGenerator(unittest.TestCase):
    """Tests for pure-Python PNG cover generation."""

    def test_generate_cover_png_themes_and_default_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Test default 900x1350 on one theme, and fast custom dimensions across themes
            default_out = root / "cover_auto_full.png"
            res_full = cover_generator.generate_cover_png(
                default_out,
                title="Celestial Path",
                author="Lin Mo",
                genre="Death Game Thriller",
                zh_title="苍穹问道",
                theme="auto",
            )
            self.assertEqual(res_full, default_out)
            raw_full = default_out.read_bytes()
            self.assertTrue(raw_full.startswith(PNG_SIGNATURE))
            w, h, depth, ctype = _read_png_ihdr(raw_full)
            self.assertEqual((w, h, depth, ctype), (900, 1350, 8, 2))

            for theme in ("auto", "xianxia", "urban", "horror", "romance"):
                with self.subTest(theme=theme):
                    out = root / f"cover_{theme}.png"
                    cover_generator.generate_cover_png(
                        out,
                        title="Chronicles of the Jade Pavilion",
                        author="Author Name",
                        genre="Xianxia",
                        zh_title="玉楼记",
                        theme=theme,
                        width=300,
                        height=450,
                    )
                    data = out.read_bytes()
                    self.assertTrue(data.startswith(PNG_SIGNATURE))
                    tw, th, tdepth, tctype = _read_png_ihdr(data)
                    self.assertEqual((tw, th, tdepth, tctype), (300, 450, 8, 2))
                    self.assertIn(b"IEND", data[-16:])

    def test_generate_cover_png_decompresses_idat_and_rejects_tiny_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "small.png"
            cover_generator.generate_cover_png(
                out, title="Test", width=120, height=180, theme="scifi"
            )
            data = out.read_bytes()
            # Walk chunks to locate IDAT and verify zlib decompression matches scanline size
            pos = 8
            idat_payload = bytearray()
            while pos < len(data):
                length = struct.unpack("!I", data[pos : pos + 4])[0]
                tag = data[pos + 4 : pos + 8]
                payload = data[pos + 8 : pos + 8 + length]
                if tag == b"IDAT":
                    idat_payload.extend(payload)
                pos += 12 + length
            raw_scanlines = zlib.decompress(bytes(idat_payload))
            self.assertEqual(len(raw_scanlines), 180 * (1 + 120 * 3))

            with self.assertRaises(ValueError):
                cover_generator.generate_cover_png(
                    root / "invalid.png", title="Too Small", width=32, height=32
                )


class TestExporters(unittest.TestCase):
    """Tests for Standalone HTML5, Bilingual HTML/MD, and EPUB 3 exporters."""

    def test_export_standalone_html_features(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = root / "work" / "jade_blade"
            translated_path, _ = _write_sample_translated_and_chapters(book_dir)
            cover_path = cover_generator.generate_cover_png(
                book_dir / "cover.png",
                title="Jade Blade",
                author="Chen Mu",
                genre="Xianxia",
                width=180,
                height=270,
            )
            out_html = book_dir / "jade_blade.html"
            res = exporters.export_standalone_html(
                translated_path,
                out_html,
                title="Jade Blade",
                author="Chen Mu",
                genre="Xianxia",
                description="A cultivator walks into an ancient temple.",
                cover_path=cover_path,
            )
            self.assertEqual(res, out_html)
            html_text = out_html.read_text(encoding="utf-8")

            self.assertIn("<!DOCTYPE html>", html_text)
            self.assertIn("Jade Blade", html_text)
            self.assertIn("by Chen Mu", html_text)

            # Inline base64 cover embedded
            expected_b64 = base64.b64encode(cover_path.read_bytes()).decode("ascii")
            self.assertIn(f"data:image/png;base64,{expected_b64}", html_text)

            # TOC links
            self.assertIn('href="#chapter-1-1"', html_text)
            self.assertIn('href="#chapter-2-2"', html_text)

            # [System] box markup
            self.assertIn('<div class="system-box"', html_text)
            self.assertIn("[System Notice: Awakening Complete]", html_text)

            # Dark / Sepia / Light theme controls
            self.assertIn('data-theme="dark"', html_text)
            self.assertIn('data-theme="sepia"', html_text)
            self.assertIn('data-theme="light"', html_text)

            # Pop-up TL notes from both inline [TL: ...] and structured tl_notes
            self.assertIn('id="tl-popover"', html_text)
            self.assertIn('class="tl-ref"', html_text)
            self.assertIn("Traditional mountain gate", html_text)
            self.assertIn("Refers to the mountain archway of the sect.", html_text)
            self.assertNotIn("[TL:", html_text)

    def test_export_bilingual_html_and_md_aligned_and_mismatched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Exact 1:1 alignment
            aligned_dir = root / "aligned"
            tr_ok, ch_ok = _write_sample_translated_and_chapters(
                aligned_dir, mismatch_paragraphs=False
            )
            bi_html_ok = aligned_dir / "bilingual.html"
            bi_md_ok = aligned_dir / "bilingual.md"

            exporters.export_bilingual_html(
                tr_ok, ch_ok, bi_html_ok, title="Jade Blade", author="Chen Mu"
            )
            exporters.export_bilingual_md(
                tr_ok, ch_ok, bi_md_ok, title="Jade Blade", author="Chen Mu"
            )

            html_ok = bi_html_ok.read_text(encoding="utf-8")
            self.assertIn("Aligned 1:1 (3 paragraphs)", html_ok)
            self.assertIn("林默推开古庙大门。", html_ok)
            self.assertIn("Lin Mo pushed open the", html_ok)

            md_ok = bi_md_ok.read_text(encoding="utf-8")
            self.assertIn("# Jade Blade", md_ok)
            self.assertIn("*by Chen Mu*", md_ok)
            self.assertIn("> 林默推开古庙大门。", md_ok)
            self.assertIn("Lin Mo pushed open the", md_ok)

            # 2. Mismatched paragraph counts (3 ZH vs 2 EN in Chapter 1)
            diff_dir = root / "mismatch"
            tr_diff, ch_diff = _write_sample_translated_and_chapters(
                diff_dir, mismatch_paragraphs=True
            )
            bi_html_diff = diff_dir / "bilingual_diff.html"
            bi_md_diff = diff_dir / "bilingual_diff.md"

            exporters.export_bilingual_html(
                tr_diff, ch_diff, bi_html_diff, title="Mismatch Book", author="Tester"
            )
            exporters.export_bilingual_md(
                tr_diff, ch_diff, bi_md_diff, title="Mismatch Book", author="Tester"
            )

            html_diff = bi_html_diff.read_text(encoding="utf-8")
            self.assertIn("Paragraph count differs (ZH 3 / EN 2)", html_diff)
            # Gale-Church length-weighted DP merges the two short ZH paragraphs cleanly against EN para 1
            self.assertIn("第一段。", html_diff)
            self.assertIn("第二段。", html_diff)
            self.assertIn("第三段多余中文段落。", html_diff)
            self.assertIn("First English paragraph.", html_diff)
            self.assertIn("Second English paragraph.", html_diff)

            md_diff = bi_md_diff.read_text(encoding="utf-8")
            self.assertIn("> 第三段多余中文段落。", md_diff)
            self.assertIn("Second English paragraph.", md_diff)

    def test_export_epub_for_book_with_auto_cover_and_library_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "jade_blade"
            work_book_dir = root / "work" / slug
            library_dir = root / "library"
            _write_sample_translated_and_chapters(work_book_dir)

            meta = {
                "slug": slug,
                "en_title": "Jade Blade",
                "zh_title": "玉刃传",
                "author": "Chen Mu",
                "genre": "Xianxia",
            }
            lib_epub = exporters.export_epub_for_book(
                work_book_dir, library_dir, meta, auto_cover=True
            )

            work_epub = work_book_dir / f"{slug}.epub"
            generated_cover = work_book_dir / "cover.png"
            self.assertEqual(lib_epub.resolve(), (library_dir / f"{slug}.epub").resolve())
            self.assertTrue(work_epub.is_file())
            self.assertTrue(lib_epub.is_file())
            self.assertTrue(generated_cover.is_file())

            with zipfile.ZipFile(lib_epub, "r") as zf:
                names = zf.namelist()
                self.assertEqual(names[0], "mimetype")
                self.assertEqual(zf.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
                self.assertEqual(zf.read("mimetype"), b"application/epub+zip")
                self.assertIn("META-INF/container.xml", names)
                self.assertIn("OEBPS/content.opf", names)
                self.assertIn("OEBPS/nav.xhtml", names)
                self.assertIn("OEBPS/images/cover.png", names)
                self.assertEqual(
                    zf.read("OEBPS/images/cover.png"), generated_cover.read_bytes()
                )
                opf_xml = zf.read("OEBPS/content.opf").decode("utf-8")
                ET.fromstring(opf_xml)
                self.assertIn('id="cover-image"', opf_xml)
                self.assertIn("Jade Blade", opf_xml)

    def test_export_epub_for_book_rejects_bad_slug(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                exporters.export_epub_for_book(
                    root / "work" / "bad",
                    root / "library",
                    {"slug": "../escape"},
                )


if __name__ == "__main__":
    unittest.main()
