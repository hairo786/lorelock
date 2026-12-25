"""Comprehensive Sprint 2 (v1.4.0) unit tests for EPUB 3 compliance, Unicode covers, and Audiobook mastering/reliability."""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.parse
import wave
import xml.etree.ElementTree as ET
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _load_src_module(name: str, filename: str):
    path = SRC_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


import app_paths  # noqa: E402
import audiobook  # noqa: E402
import audiobook_cast  # noqa: E402
import cover_generator  # noqa: E402
import exporters  # noqa: E402
from server import opds  # noqa: E402

ep = _load_src_module("lorelock_v140_export_epub", "04_export_epub.py")

TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _write_tone_wav(wav_path: Path, *, duration_sec: float = 0.4, freq: float = 440.0, sample_rate: int = 22050) -> None:
    """Write a short non-silent 16-bit mono sine-wave WAV for live FFmpeg loudnorm tests."""
    n_frames = max(1, int(round(duration_sec * sample_rate)))
    samples = bytearray()
    for i in range(n_frames):
        val = int(12000 * math.sin(2.0 * math.pi * freq * (i / sample_rate)))
        samples.extend(struct.pack("<h", val))
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(samples))


class TestEpub3ComplianceAndDarkMode(unittest.TestCase):
    """Tests for EPUB 3 XML sanitization, balanced inline parser, dark mode CSS, SVG cover, landmarks/NCX, and atomic writes."""

    def test_xml_control_chars_stripped_across_epub(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_json = root / "translated.json"
            out_epub = root / "clean.epub"
            payload = {
                "metadata": {"target_lang": "en"},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第1章\x00\x07",
                        "translation": (
                            "## Chapter 1: Clean\x0bTitle\x1f\n\n"
                            "Hello\x00world\x07 with \x0bform\x0cfeed and \x1besc\x7f!\n\n"
                            "Inline note [TL: Note\x00with\x08ctrl]."
                        ),
                        "tl_notes": [
                            {
                                "id": "fn-1",
                                "anchor_text": "Hello",
                                "note": "Structured\x07note\x1f",
                            }
                        ],
                    }
                ],
            }
            in_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            ep.export_epub(
                in_json=in_json,
                out_epub=out_epub,
                title="Title\x00With\x07Ctrl",
                author="Author\x0bName\x7f",
                description="Desc\x0cText\x1e",
                tags="Xianxia\x07, Action\x00",
            )

            with zipfile.ZipFile(out_epub, "r") as zf:
                for name in zf.namelist():
                    if name.endswith((".xml", ".xhtml", ".opf", ".ncx")):
                        raw = zf.read(name).decode("utf-8")
                        self.assertIsNone(ep.XML_ILLEGAL_CTRL_RE.search(raw), f"Illegal control char in {name}")
                        ET.fromstring(raw)
                ch1 = zf.read("OEBPS/chapters/chapter_0001.xhtml").decode("utf-8")
                self.assertIn("CleanTitle", ch1)
                self.assertIn("world with formfeed and esc!", ch1)
                self.assertIn('<a epub:type="noteref" href="#fn-1" class="tl-ref">[2]</a>', ch1)
                self.assertIn("Notewithctrl", ch1)
                self.assertIn("Structurednote", ch1)

    def test_balanced_inline_emphasis_parser_never_produces_overlapping_xml(self) -> None:
        cases = [
            ("*italic*", "<em>italic</em>"),
            ("**bold**", "<strong>bold</strong>"),
            ("***bold and italic***", "<strong><em>bold and italic</em></strong>"),
            ("**bold *and italic* here**", "<strong>bold <em>and italic</em> here</strong>"),
            ("*italic **and bold** here*", "<em>italic <strong>and bold</strong> here</em>"),
            ("***a** b*", "<em><strong>a</strong> b</em>"),
            ("***a* b**", "<strong><em>a</em> b</strong>"),
            ("**a *b***", "<strong>a <em>b</em></strong>"),
            ("*a **b***", "<em>a <strong>b</strong></em>"),
            ("**a***b*", "<strong>a</strong><em>b</em>"),
            ("2 * 3 * 4", "2 * 3 * 4"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                out = ep._format_inline_markup(raw)
                self.assertEqual(out, expected)
                ET.fromstring(f"<p>{out}</p>")

        # Overlapping/pathological inputs MUST ALWAYS produce strictly valid balanced XML
        torture_inputs = [
            "**a *b** c*",
            "*a **b* c**",
            "**unclosed *inner*",
            "*unclosed **inner**",
            "***a *b** c***",
            "****",
            "** * ** * **",
            "*a & <b** c>*",
            "***x\x00y*** and **p *q** r*",
        ]
        for raw in torture_inputs:
            with self.subTest(torture=raw):
                out = ep._format_inline_markup(raw)
                ET.fromstring(f"<p>{out}</p>")

    def test_dark_mode_css_svg_cover_landmarks_ncx_and_encoded_illustrations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ill_dir = root / "illustrations"
            ill_dir.mkdir(parents=True)
            special_name = "scene 1 #art & 100%.png"
            (ill_dir / special_name).write_bytes(TINY_PNG_BYTES)
            (ill_dir / "illustrations_manifest.json").write_text(
                json.dumps(
                    {
                        "pages": [
                            {
                                "chapter_index": 1,
                                "filename": special_name,
                                "caption": "Scene #1 & Art",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            cover_path = root / "cover.png"
            cover_path.write_bytes(TINY_PNG_BYTES)

            in_json = root / "translated.json"
            in_json.write_text(
                json.dumps(
                    {
                        "metadata": {"target_lang": "en"},
                        "chapters": [
                            {
                                "index": 1,
                                "translation": "## Chapter 1: ***First*** Dawn\n\n**a *b** c*",
                            },
                            {
                                "index": 2,
                                "translation": "## Chapter 2: Second Night\n\nQuiet stars.",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out_epub = root / "book.epub"
            ep.export_epub(
                in_json=in_json,
                out_epub=out_epub,
                title="Dark Mode Novel",
                author="Tester",
                cover=cover_path,
                illustrations_dir=ill_dir,
            )

            expected_encoded = urllib.parse.quote(special_name, safe="")
            with zipfile.ZipFile(out_epub, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("OEBPS/toc.ncx", names)
                self.assertIn("OEBPS/cover.xhtml", names)
                self.assertIn(f"OEBPS/images/{special_name}", names)

                # Every XML/XHTML/OPF/NCX parses cleanly
                for name in names:
                    if name.endswith((".xml", ".xhtml", ".opf", ".ncx")):
                        ET.fromstring(zf.read(name).decode("utf-8"))

                # Dark mode CSS: no forced #1f2328, uses color: inherit and prefers-color-scheme: dark
                css = zf.read("OEBPS/styles/book.css").decode("utf-8")
                self.assertNotIn("#1f2328", css)
                self.assertIn("color: inherit;", css)
                self.assertIn("@media (prefers-color-scheme: dark)", css)

                # Full-bleed SVG cover wrapper (uses actual PNG dimensions: TINY_PNG_BYTES is 1x1)
                cover_xhtml = zf.read("OEBPS/cover.xhtml").decode("utf-8")
                self.assertIn('<svg xmlns="http://www.w3.org/2000/svg" version="1.1"', cover_xhtml)
                self.assertIn('viewBox="0 0 1 1"', cover_xhtml)
                self.assertIn('preserveAspectRatio="xMidYMid meet"', cover_xhtml)
                self.assertIn(
                    '<image width="1" height="1" preserveAspectRatio="xMidYMid meet" href="images/cover.png" />',
                    cover_xhtml,
                )

                # Landmarks nav in nav.xhtml
                nav_xhtml = zf.read("OEBPS/nav.xhtml").decode("utf-8")
                self.assertIn('epub:type="landmarks"', nav_xhtml)
                self.assertIn('epub:type="cover" href="cover.xhtml"', nav_xhtml)
                self.assertIn('epub:type="toc" href="nav.xhtml"', nav_xhtml)
                self.assertIn('epub:type="bodymatter" href="chapters/chapter_0001.xhtml"', nav_xhtml)

                # EPUB 2 toc.ncx fallback and OPF spine toc="ncx"
                ncx = zf.read("OEBPS/toc.ncx").decode("utf-8")
                ncx_root = ET.fromstring(ncx)
                ns = {"ncx": "http://www.daisy.org/z3986/2005/ncx/"}
                nav_points = ncx_root.findall(".//ncx:navPoint", ns)
                self.assertEqual(len(nav_points), 2)
                self.assertEqual(
                    nav_points[0].find("ncx:content", ns).attrib["src"],
                    "chapters/chapter_0001.xhtml",
                )

                opf = zf.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn('id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"', opf)
                self.assertIn('<spine toc="ncx">', opf)
                self.assertIn('id="cover-page" href="cover.xhtml" media-type="application/xhtml+xml" properties="svg"', opf)
                self.assertIn(f'href="images/{expected_encoded}"', opf)

                ch1 = zf.read("OEBPS/chapters/chapter_0001.xhtml").decode("utf-8")
                self.assertIn(f'src="../images/{expected_encoded}"', ch1)

    def test_atomic_epub_write_preserves_existing_file_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_json = root / "translated.json"
            out_epub = root / "existing.epub"
            out_epub.write_bytes(b"ORIGINAL_VALID_EPUB_CONTENT")
            in_json.write_text(
                json.dumps({"chapters": [{"index": 1, "translation": "## Chapter 1\n\nBody."}]}),
                encoding="utf-8",
            )

            with mock.patch.object(ep, "_build_content_opf", side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    ep.export_epub(in_json=in_json, out_epub=out_epub, title="Fail Test")

            # Existing file untouched, no leftover .tmp.* files
            self.assertEqual(out_epub.read_bytes(), b"ORIGINAL_VALID_EPUB_CONTENT")
            leftovers = list(root.glob("existing.epub.tmp.*"))
            self.assertEqual(leftovers, [])

            # Successful write calls app_paths.replace_file_with_retry
            with mock.patch.object(
                app_paths, "replace_file_with_retry", wraps=app_paths.replace_file_with_retry
            ) as spy_replace:
                ep.export_epub(in_json=in_json, out_epub=out_epub, title="Atomic Test")
            self.assertEqual(spy_replace.call_count, 1)
            self.assertTrue(zipfile.is_zipfile(out_epub))

    def test_exporters_dynamic_source_target_lang_and_rtl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for src_lang, tgt_lang, expected_rtl, expected_src_badge, expected_tgt_badge in [
                ("ja", "ar", True, "JA", "AR"),
                ("ko", "he", True, "KO", "HE"),
                ("ja", "fa", True, "JA", "FA"),
                ("zh", "ur", True, "ZH", "UR"),
                ("ko", "fr", False, "KO", "FR"),
            ]:
                with self.subTest(src=src_lang, tgt=tgt_lang):
                    case_dir = root / f"{src_lang}_{tgt_lang}"
                    case_dir.mkdir(parents=True)
                    ch_path = case_dir / "chapters.json"
                    tr_path = case_dir / "translated.json"
                    ch_path.write_text(
                        json.dumps(
                            {
                                "metadata": {"source_lang": src_lang},
                                "chapters": [
                                    {
                                        "index": 1,
                                        "title": "第1話",
                                        "text": "第一段。\n\n第二段。\n\n第三段。",
                                    }
                                ],
                            },
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )
                    tr_path.write_text(
                        json.dumps(
                            {
                                "metadata": {"source_lang": src_lang, "target_lang": tgt_lang},
                                "chapters": [
                                    {
                                        "index": 1,
                                        "source_title": "第1話",
                                        "translation": "## Chapter 1: Test\n\n***Bold italic*** para 1.\n\nPara 2.",
                                    }
                                ],
                            },
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )

                    bi_out = case_dir / "bilingual.html"
                    exporters.export_bilingual_html(
                        tr_path, ch_path, bi_out, title="Multilang Test", author="Auth"
                    )
                    bi_html = bi_out.read_text(encoding="utf-8")
                    self.assertIn(f'<html lang="{tgt_lang}"', bi_html)
                    if expected_rtl:
                        self.assertIn('dir="rtl"', bi_html)
                    else:
                        self.assertNotIn('<html lang="fr" dir="rtl"', bi_html)
                    self.assertIn(
                        f"Paragraph count differs ({expected_src_badge} 3 / {expected_tgt_badge} 2)",
                        bi_html,
                    )

                    standalone_out = case_dir / "standalone.html"
                    exporters.export_standalone_html(
                        tr_path, standalone_out, title="Standalone Test", author="Auth"
                    )
                    st_html = standalone_out.read_text(encoding="utf-8")
                    self.assertIn(f'<html lang="{tgt_lang}"', st_html)
                    self.assertIn("<strong><em>Bold italic</em></strong>", st_html)
                    if expected_rtl:
                        self.assertIn('dir="rtl"', st_html)

    def test_opds_uses_actual_book_target_lang(self) -> None:
        books = [
            {
                "slug": "ar_book",
                "en_title": "Desert Legend",
                "target_lang": "ar",
                "artifacts": {"has_epub": True},
            },
            {
                "slug": "es_book",
                "meta": {"en_title": "Leyenda", "target_lang": "es"},
                "artifacts": {"has_epub": True},
            },
            {
                "slug": "default_en_book",
                "en_title": "Default Book",
                "artifacts": {"has_epub": True},
            },
        ]
        xml_str = opds.render_opds_acquisition(
            "http://127.0.0.1:8765",
            books,
            feed_id="urn:lorelock:opds:all",
            title="All Books",
            self_href="/opds/all",
        )
        root = ET.fromstring(xml_str)
        atom_ns = "http://www.w3.org/2005/Atom"
        dc_ns = "http://purl.org/dc/terms/"
        langs = [
            entry.findtext(f"{{{dc_ns}}}language")
            for entry in root.findall(f"{{{atom_ns}}}entry")
        ]
        self.assertEqual(langs, ["ar", "es", "en"])


class TestUnicodeCoverGenerator(unittest.TestCase):
    """Tests for Pillow Unicode cover font discovery, rendering, and pure-Python fallback."""

    def test_find_unicode_font_script_routing_and_platform_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_fonts = Path(tmp)
            (fake_fonts / "georgia.ttf").write_bytes(b"ttf")
            (fake_fonts / "georgiab.ttf").write_bytes(b"ttf")
            (fake_fonts / "msyh.ttc").write_bytes(b"ttc")
            (fake_fonts / "msyhbd.ttc").write_bytes(b"ttc")
            (fake_fonts / "malgun.ttf").write_bytes(b"ttf")
            (fake_fonts / "malgunbd.ttf").write_bytes(b"ttf")
            (fake_fonts / "meiryo.ttc").write_bytes(b"ttc")
            (fake_fonts / "segoeui.ttf").write_bytes(b"ttf")

            self.assertEqual(
                cover_generator._find_unicode_font("苍穹问道", bold=True, font_dirs=[fake_fonts]).name,
                "msyhbd.ttc",
            )
            self.assertEqual(
                cover_generator._find_unicode_font("나 혼자만 레벨업", bold=True, font_dirs=[fake_fonts]).name,
                "malgunbd.ttf",
            )
            self.assertEqual(
                cover_generator._find_unicode_font("異世界の剣士", bold=False, font_dirs=[fake_fonts]).name,
                "meiryo.ttc",
            )
            self.assertEqual(
                cover_generator._find_unicode_font("رحلة الصحراء", bold=False, font_dirs=[fake_fonts]).name,
                "segoeui.ttf",
            )
            self.assertEqual(
                cover_generator._find_unicode_font("Épopée & Война", bold=True, font_dirs=[fake_fonts]).name,
                "georgiab.ttf",
            )

    def test_wrap_unicode_text_handles_cjk_and_accented(self) -> None:
        lines = cover_generator._wrap_unicode_text(
            "苍穹问道之九霄神域传说",
            measure_width=lambda s: len(s) * 20,
            max_width=100,
            max_lines=4,
        )
        self.assertGreaterEqual(len(lines), 2)
        self.assertTrue(all("-" not in ln for ln in lines))
        self.assertEqual("".join(lines), "苍穹问道之九霄神域传说")

    def test_pillow_unicode_cover_preserves_unicode_and_falls_back_cleanly(self) -> None:
        drawn_texts: list[str] = []

        class FakeFont:
            def __init__(self, path: str, size: int) -> None:
                self.path = path
                self.size = size

            def getbbox(self, text: str):
                return (0, 0, max(1, len(text) * max(6, self.size // 2)), max(8, self.size))

        class FakeImage:
            def __init__(self, size: tuple[int, int], data: bytes) -> None:
                self.size = size
                self._data = bytes(data)

            def tobytes(self) -> bytes:
                return self._data

        class FakeDraw:
            def __init__(self, img: FakeImage) -> None:
                self.img = img

            def textbbox(self, xy, text: str, font: FakeFont):
                return font.getbbox(text)

            def text(self, xy, text: str, font: FakeFont, fill=None) -> None:
                drawn_texts.append(text)

        fake_image_mod = types.SimpleNamespace(
            frombytes=lambda mode, size, data: FakeImage(size, data)
        )
        fake_draw_mod = types.SimpleNamespace(Draw=lambda img: FakeDraw(img))
        fake_font_mod = types.SimpleNamespace(truetype=lambda path, size: FakeFont(path, size))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_font_file = root / "msyhbd.ttc"
            fake_font_file.write_bytes(b"fake-font")
            out_png = root / "unicode_cover.png"

            with (
                mock.patch.object(
                    cover_generator,
                    "_import_pillow",
                    return_value=(fake_image_mod, fake_draw_mod, fake_font_mod),
                ),
                mock.patch.object(
                    cover_generator, "_find_unicode_font", return_value=fake_font_file
                ),
            ):
                cover_generator.generate_cover_png(
                    out_png,
                    title="Épopée 苍穹 Война الصحراء",
                    author="爱潜水的乌贼",
                    genre="Фэнтези",
                    zh_title="苍穹",
                    width=240,
                    height=360,
                )

            raw = out_png.read_bytes()
            self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))
            joined = "\n".join(drawn_texts)
            self.assertIn("Épopée", joined)
            self.assertIn("苍穹", joined)
            self.assertIn("Война", joined)
            self.assertIn("الصحراء", joined)
            self.assertIn("by 爱潜水的乌贼", joined)

            # Fallback works seamlessly when Pillow is absent
            fallback_png = root / "fallback_cover.png"
            with mock.patch.object(cover_generator, "_import_pillow", return_value=None):
                cover_generator.generate_cover_png(
                    fallback_png,
                    title="Pure Python Fallback",
                    author="Tester",
                    width=180,
                    height=270,
                )
            self.assertTrue(fallback_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))


class TestAudiobookReliabilitySecurityAndMastering(unittest.TestCase):
    """Tests for TTS retries, subprocess timeouts, security validation, segment caching, loudnorm, amix normalize=0, and pitch."""

    def test_call_with_tts_retry_handles_transient_and_fails_fast_on_400(self) -> None:
        import requests

        attempts = {"n": 0}

        def flaky() -> str:
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise audiobook._TransientTTSError("HTTP 429 rate limited", status_code=429)
            if attempts["n"] == 2:
                raise requests.ConnectionError("transient drop")
            if attempts["n"] == 3:
                raise TimeoutError("socket timeout")
            if attempts["n"] == 4:
                raise OSError("temporary network reset")
            return "ok"

        sleeps: list[float] = []
        with mock.patch.object(audiobook.time, "sleep", side_effect=sleeps.append):
            result = audiobook._call_with_tts_retry(flaky, max_retries=4)
        self.assertEqual(result, "ok")
        self.assertEqual(attempts["n"], 5)
        self.assertEqual(len(sleeps), 4)
        # Verify exponential growth (base delays 1, 2, 4, 8 + small jitter)
        self.assertLess(sleeps[0], sleeps[2])

        # Non-transient error (e.g. HTTP 401/400 RuntimeError or ValueError) must NOT retry
        bad_calls = {"n": 0}

        def bad_request() -> str:
            bad_calls["n"] += 1
            raise RuntimeError("ElevenLabs TTS error 401: Unauthorized")

        with mock.patch.object(audiobook.time, "sleep") as mock_sleep:
            with self.assertRaises(RuntimeError):
                audiobook._call_with_tts_retry(bad_request, max_retries=4)
        self.assertEqual(bad_calls["n"], 1)
        mock_sleep.assert_not_called()

    def test_cloud_tts_backends_retry_transient_failures(self) -> None:
        fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00OK_MP3"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) Edge TTS retries transient ConnectionError
            edge_calls = {"n": 0}

            class FlakyEdgeCommunicate:
                def __init__(self, text: str, *, voice: str, rate: str, pitch: str = "+0Hz"):
                    self.text = text

                async def save(self, path: str) -> None:
                    edge_calls["n"] += 1
                    if edge_calls["n"] == 1:
                        raise ConnectionError("edge ws reset")
                    Path(path).write_bytes(fake_mp3)

            with (
                mock.patch.dict(sys.modules, {"edge_tts": types.SimpleNamespace(Communicate=FlakyEdgeCommunicate)}),
                mock.patch.object(audiobook.time, "sleep"),
            ):
                audiobook.synthesize_chapter_mp3("Retry edge.", tmp_dir / "edge_r.mp3", backend="edge")
            self.assertEqual(edge_calls["n"], 2)

            # 2) OpenAI TTS retries transient 503
            oa_calls = {"n": 0}

            class FakeOpenAI:
                def __init__(self, api_key: str) -> None:
                    self.audio = types.SimpleNamespace(
                        speech=types.SimpleNamespace(create=self._create)
                    )

                def _create(self, **kwargs):
                    oa_calls["n"] += 1
                    if oa_calls["n"] == 1:
                        err = RuntimeError("Service unavailable")
                        err.status_code = 503  # type: ignore[attr-defined]
                        raise err
                    return types.SimpleNamespace(content=fake_mp3)

            with (
                mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test-oa"}),
                mock.patch.dict(sys.modules, {"openai": types.SimpleNamespace(OpenAI=FakeOpenAI)}),
                mock.patch.object(audiobook.time, "sleep"),
            ):
                audiobook.synthesize_chapter_mp3("Retry openai.", tmp_dir / "oa_r.mp3", backend="openai")
            self.assertEqual(oa_calls["n"], 2)

            # 3) Kokoro HTTP & openai_compat retry transient 502/429
            resp_502 = mock.Mock(status_code=502, text="bad gateway", headers={}, content=b"")
            resp_200 = mock.Mock(status_code=200, text="", headers={}, content=fake_mp3)

            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "KOKORO_BASE_URL": "http://127.0.0.1:8880",
                        "CUSTOM_TTS_BASE_URL": "http://127.0.0.1:8881",
                    },
                ),
                mock.patch.object(audiobook, "find_ffmpeg", return_value="ffmpeg"),
                mock.patch("requests.post", side_effect=[resp_502, resp_200, resp_502, resp_200]) as mock_post,
                mock.patch.object(audiobook.time, "sleep"),
            ):
                audiobook.synthesize_chapter_mp3("Retry kokoro.", tmp_dir / "k_r.mp3", backend="kokoro")
                audiobook.synthesize_chapter_mp3("Retry compat.", tmp_dir / "c_r.mp3", backend="openai_compat")
            self.assertEqual(mock_post.call_count, 4)

    def test_security_elevenlabs_url_encoding_piper_traversal_and_concat_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) ElevenLabs URL-encodes voice ID and retries transient 429/503
            fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00OK"
            resp_429 = mock.Mock(status_code=429, text="rate limit", headers={}, content=b"")
            resp_200 = mock.Mock(status_code=200, text="", headers={}, content=fake_mp3)

            with (
                mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}),
                mock.patch("requests.post", side_effect=[resp_429, resp_200]) as mock_post,
                mock.patch.object(audiobook.time, "sleep"),
            ):
                out_el = tmp_dir / "el.mp3"
                audiobook.synthesize_chapter_mp3(
                    "Test retry and encoding.",
                    out_el,
                    backend="elevenlabs",
                    voice="../../admin?foo=bar",
                )
            self.assertEqual(mock_post.call_count, 2)
            called_url = mock_post.call_args[0][0]
            self.assertEqual(
                called_url,
                "https://api.elevenlabs.io/v1/text-to-speech/..%2F..%2Fadmin%3Ffoo%3Dbar",
            )

            # 2) Piper voice validation rejects path traversal and shell chars
            for bad_voice in ("../evil", "..\\evil", "..", "a/b", "voice;rm -rf", "bad voice"):
                with self.subTest(bad_voice=bad_voice):
                    with self.assertRaises(ValueError):
                        audiobook.synthesize_chapter_mp3(
                            "Test", tmp_dir / "p.mp3", backend="piper", voice=bad_voice
                        )
            self.assertEqual(
                audiobook._validate_piper_voice("en_US-lessac-medium"),
                "en_US-lessac-medium",
            )

            # 3) _escape_concat_path rejects \n and \r injection
            with self.assertRaises(ValueError):
                audiobook._escape_concat_path(Path("seg.mp3\nfile '/etc/passwd'"))
            with self.assertRaises(ValueError):
                audiobook._escape_concat_path(Path("seg.mp3\rfile '/etc/passwd'"))

    def test_subprocess_timeouts_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            wav_file = tmp_dir / "sample.wav"
            audiobook._write_silence_wav(wav_file, duration_sec=0.2)

            seen_timeouts: list[tuple[str, object]] = []

            def fake_run(cmd, **kwargs):
                exe = str(cmd[0]).lower()
                seen_timeouts.append((exe, kwargs.get("timeout")))
                if "ffprobe" in exe:
                    return mock.Mock(returncode=0, stdout="0.5\n", stderr="")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch.object(audiobook, "find_ffmpeg", return_value="ffmpeg"),
                mock.patch.object(audiobook, "find_ffprobe", return_value="ffprobe"),
                mock.patch("subprocess.run", side_effect=fake_run),
            ):
                audiobook._run_ffmpeg(["-version"], error_context="version check")
                dur = audiobook.probe_duration_ms(wav_file)

            self.assertEqual(dur, 500)
            self.assertEqual(seen_timeouts[0], ("ffmpeg", 300))
            self.assertEqual(seen_timeouts[1], ("ffprobe", 30))

            # ffprobe timeout falls back cleanly to WAV header duration
            with (
                mock.patch.object(audiobook, "find_ffprobe", return_value="ffprobe"),
                mock.patch(
                    "subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd=["ffprobe"], timeout=30),
                ),
            ):
                fallback_dur = audiobook.probe_duration_ms(wav_file)
            self.assertGreaterEqual(fallback_dur, 180)

    def test_edge_and_sapi_pitch_wiring(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            captured_edge: list[dict] = []

            class FakeCommunicate:
                def __init__(self, text: str, *, voice: str, rate: str, pitch: str = "+0Hz"):
                    captured_edge.append({"text": text, "voice": voice, "rate": rate, "pitch": pitch})

                async def save(self, path: str) -> None:
                    Path(path).write_bytes(b"ID3FAKE")

            fake_edge_mod = types.SimpleNamespace(Communicate=FakeCommunicate)
            with mock.patch.dict(sys.modules, {"edge_tts": fake_edge_mod}):
                audiobook.synthesize_chapter_mp3(
                    "System prompt.",
                    tmp_dir / "edge.mp3",
                    backend="edge",
                    voice="en-US-SteffanNeural",
                    rate="+5%",
                    pitch="-2Hz",
                )
            self.assertEqual(len(captured_edge), 1)
            self.assertEqual(captured_edge[0]["pitch"], "-2Hz")
            self.assertEqual(captured_edge[0]["rate"], "+5%")

            # SAPI receives LORELOCK_SAPI_PITCH env + timeout=300
            captured_sapi: dict = {}

            def fake_sapi_run(cmd, **kwargs):
                captured_sapi["env"] = kwargs.get("env", {})
                captured_sapi["timeout"] = kwargs.get("timeout")
                captured_sapi["cmd"] = cmd
                out_wav = Path(captured_sapi["env"]["LORELOCK_SAPI_OUT"])
                audiobook._write_silence_wav(out_wav, duration_sec=0.1)
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch.object(sys, "platform", "win32"),
                mock.patch.object(audiobook, "find_ffmpeg", return_value="ffmpeg"),
                mock.patch("subprocess.run", side_effect=fake_sapi_run),
                mock.patch.object(audiobook, "_transcode_to_mp3", side_effect=lambda src, dst, **kw: dst.write_bytes(b"MP3")),
            ):
                audiobook.synthesize_chapter_mp3(
                    "Hello SAPI.",
                    tmp_dir / "sapi.mp3",
                    backend="sapi",
                    pitch="-4Hz",
                )
            self.assertEqual(captured_sapi["env"]["LORELOCK_SAPI_PITCH"], "-4Hz")
            self.assertEqual(captured_sapi["timeout"], 300)
            self.assertIn("SpeakSsml", " ".join(captured_sapi["cmd"]))

    def test_resumable_multivoice_segment_cache_and_force_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "resume-mv"
            book_dir = root / "work" / slug
            book_dir.mkdir(parents=True)
            (book_dir / "story_bible.json").write_text(
                json.dumps(
                    {
                        "characters": [
                            {"en": "Lin Mo", "gender": "male"},
                            {"en": "Su Yan", "gender": "female"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (book_dir / "translated.json").write_text(
                json.dumps(
                    {
                        "metadata": {"en_title": "Resume Test"},
                        "chapters": [
                            {
                                "index": 1,
                                "translation": (
                                    "## Chapter 1: Storm\n\n"
                                    'Lin Mo said, "First line."\n\n'
                                    '"Second line," Su Yan replied.\n\n'
                                    '"Third line."'
                                ),
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            synthesized_texts: list[str] = []
            fail_once = {"triggered": False}

            def flaky_synth(text: str, out_mp3: Path, **kwargs) -> Path:
                synthesized_texts.append(text)
                if "Second line" in text and not fail_once["triggered"]:
                    fail_once["triggered"] = True
                    raise RuntimeError("Simulated mid-chapter crash")
                out_mp3.parent.mkdir(parents=True, exist_ok=True)
                audiobook._write_silence_wav(out_mp3, duration_sec=0.1)
                return out_mp3

            with mock.patch.object(audiobook, "synthesize_chapter_mp3", side_effect=flaky_synth):
                with self.assertRaises(RuntimeError):
                    with redirect_stdout(io.StringIO()):
                        audiobook.export_audiobook(
                            root_dir=root,
                            slug=slug,
                            backend="edge",
                            fmt="mp3_zip",
                            multi_voice=True,
                        )

            seg_dir = book_dir / "audio" / "segments" / "ch_0001"
            self.assertTrue(seg_dir.is_dir())
            cached_before_resume = list(seg_dir.glob("seg_*.mp3"))
            self.assertGreaterEqual(len(cached_before_resume), 2)
            first_run_count = len(synthesized_texts)

            # Drop a stale dummy segment file to verify only --force removes stale segments
            stale_file = seg_dir / "seg_stale_old.mp3"
            stale_file.write_bytes(b"STALE")

            # Resume without --force: skips already-cached segments!
            synthesized_texts.clear()
            with mock.patch.object(audiobook, "synthesize_chapter_mp3", side_effect=flaky_synth):
                with redirect_stdout(io.StringIO()):
                    audiobook.export_audiobook(
                        root_dir=root,
                        slug=slug,
                        backend="edge",
                        fmt="mp3_zip",
                        multi_voice=True,
                    )
            self.assertNotIn("Chapter 1: Storm", synthesized_texts)
            self.assertNotIn("First line.", synthesized_texts)
            self.assertIn("Second line,", synthesized_texts)
            self.assertTrue(stale_file.is_file())
            self.assertGreater(first_run_count, 0)

            # Re-run with force=True cleans up stale segments and re-synthesizes all
            synthesized_texts.clear()
            with mock.patch.object(audiobook, "synthesize_chapter_mp3", side_effect=flaky_synth):
                with redirect_stdout(io.StringIO()):
                    audiobook.export_audiobook(
                        root_dir=root,
                        slug=slug,
                        backend="edge",
                        fmt="mp3_zip",
                        multi_voice=True,
                        force=True,
                    )
            self.assertFalse(stale_file.exists())
            self.assertIn("Chapter 1: Storm", synthesized_texts)
            self.assertIn("First line.", synthesized_texts)
            self.assertIn("Second line,", synthesized_texts)

    def test_chapter_hash_includes_model_bitrate_and_ambient_mtime(self) -> None:
        h_base = audiobook._compute_chapter_hash(
            "openai", "onyx", "+0%", "Hello", model="tts-1", bitrate="96k", ambient_mtime_ns=100
        )
        h_model = audiobook._compute_chapter_hash(
            "openai", "onyx", "+0%", "Hello", model="tts-1-hd", bitrate="96k", ambient_mtime_ns=100
        )
        h_bitrate = audiobook._compute_chapter_hash(
            "openai", "onyx", "+0%", "Hello", model="tts-1", bitrate="192k", ambient_mtime_ns=100
        )
        h_mtime = audiobook._compute_chapter_hash(
            "openai", "onyx", "+0%", "Hello", model="tts-1", bitrate="96k", ambient_mtime_ns=200
        )
        self.assertEqual(len({h_base, h_model, h_bitrate, h_mtime}), 4)

    def test_loudnorm_concat_flags_cli_and_amix_normalize_zero(self) -> None:
        # 1) CLI --no-loudnorm flag
        parser = audiobook.build_parser()
        args_default = parser.parse_args(["--slug", "demo"])
        self.assertFalse(args_default.no_loudnorm)
        args_no = parser.parse_args(["--slug", "demo", "--no-loudnorm"])
        self.assertTrue(args_no.no_loudnorm)

        # 2) _concat_audio_segments passes loudnorm + uniform -ar 44100 -ac 2 -c:a libmp3lame (never -c copy)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            seg1 = tmp_dir / "seg_1.mp3"
            seg2 = tmp_dir / "seg_2.mp3"
            _write_tone_wav(seg1, duration_sec=0.35, freq=440.0)
            _write_tone_wav(seg2, duration_sec=0.35, freq=660.0)
            out_loud = tmp_dir / "out_loud.mp3"
            out_plain = tmp_dir / "out_plain.mp3"

            recorded_cmds: list[list[str]] = []

            def spy_ffmpeg(args: list[str], *, error_context: str, timeout: int | float = 300) -> None:
                recorded_cmds.append(list(args))
                Path(args[-1]).write_bytes(b"FAKE_MP3")

            with (
                mock.patch.object(audiobook, "find_ffmpeg", return_value="ffmpeg"),
                mock.patch.object(audiobook, "_run_ffmpeg", side_effect=spy_ffmpeg),
            ):
                audiobook._concat_audio_segments([seg1, seg2], out_loud, loudnorm=True)
                audiobook._concat_audio_segments([seg1, seg2], out_plain, loudnorm=False)

            loud_joined = " ".join(recorded_cmds[0])
            self.assertIn("loudnorm=I=-16:TP=-1.5:LRA=11", loud_joined)
            self.assertIn("-ar 44100 -ac 2 -c:a libmp3lame", loud_joined)
            self.assertNotIn("-c copy", loud_joined)

            plain_joined = " ".join(recorded_cmds[1])
            self.assertNotIn("loudnorm=", plain_joined)
            self.assertIn("-ar 44100 -ac 2 -c:a libmp3lame", plain_joined)
            self.assertNotIn("-c copy", plain_joined)

            # Live FFmpeg E2E check with real non-silent audio if ffmpeg is installed
            if audiobook.find_ffmpeg():
                real_out = tmp_dir / "real_loudnorm.mp3"
                audiobook._concat_audio_segments([seg1, seg2], real_out, loudnorm=True)
                self.assertTrue(real_out.is_file())
                self.assertGreater(real_out.stat().st_size, 0)

        # 3) build_ambient_mix_command includes normalize=0 and aresample=44100,aformat=channel_layouts=stereo
        cmd_amb = audiobook_cast.build_ambient_mix_command(
            "ffmpeg", Path("voice.mp3"), Path("out.mp3"), ambient_audio=Path("rain.mp3"), intro_chime=False
        )
        amb_joined = " ".join(cmd_amb)
        self.assertIn("amix=inputs=2:duration=first:dropout_transition=2:normalize=0", amb_joined)
        self.assertIn("[0:a]aresample=44100,aformat=channel_layouts=stereo[voice]", amb_joined)
        self.assertIn("aresample=44100,aformat=channel_layouts=stereo[amb]", amb_joined)

        cmd_both = audiobook_cast.build_ambient_mix_command(
            "ffmpeg", Path("voice.mp3"), Path("out.mp3"), ambient_audio=Path("rain.mp3"), intro_chime=True
        )
        self.assertIn("amix=inputs=2:duration=first:dropout_transition=2:normalize=0", " ".join(cmd_both))


class TestAudiobookCastSpeakerUpgrades(unittest.TestCase):
    """Tests for single quotes, 『...』, LitRPG system brackets, cross-paragraph turn tracking, per-chunk retries, and fingerprint invalidation."""

    CHARACTERS = [
        {"zh": "林墨", "en": "Lin Mo", "aliases": ["Young Master Lin"], "gender": "male", "role": "Protagonist"},
        {"zh": "苏妍", "en": "Su Yan", "aliases": ["Sister Su"], "gender": "female", "role": "Heroine"},
        {"zh": "陈长老", "en": "Elder Chen", "aliases": [], "gender": "male", "role": "Mentor"},
    ]

    def test_single_quotes_contractions_and_double_corner_brackets(self) -> None:
        chapter = (
            "He didn't know it's Lin Mo's sword, and the elders' hall was silent.\n\n"
            "'Don't move, it's a trap,' Lin Mo whispered.\n\n"
            "『Hold the formation!』 Su Yan shouted.\n\n"
            "‘We won’t retreat,’ Elder Chen replied."
        )
        segs = audiobook_cast.parse_chapter_script(chapter, characters=self.CHARACTERS)

        # First paragraph has contractions/possessives ONLY -> pure narration, zero false dialogue!
        self.assertEqual(segs[0]["kind"], "narration")
        self.assertIn("didn't know it's Lin Mo's sword", segs[0]["text"])

        dialogue = [(s["speaker"], s["text"]) for s in segs if s["kind"] == "dialogue"]
        self.assertEqual(
            dialogue,
            [
                ("Lin Mo", "Don't move, it's a trap,"),
                ("Su Yan", "Hold the formation!"),
                ("Elder Chen", "We won’t retreat,"),
            ],
        )

    def test_litrpg_system_brackets_recognized(self) -> None:
        chapter = (
            "[System] Welcome, challenger.\n\n"
            "[Quest] Defeat the Iron Golem\n\n"
            "[Skill Acquired: Void Step]\n\n"
            "[Status] HP: 120/120\n\n"
            "[Notification] Secret realm unlocked.\n\n"
            "[Alert] Ambush detected!\n\n"
            "[Level Up] You reached Level 5!"
        )
        segs = audiobook_cast.parse_chapter_script(chapter, characters=self.CHARACTERS)
        self.assertEqual(len(segs), 7)
        self.assertTrue(all(s["kind"] == "system" and s["speaker"] == "system" for s in segs))

    def test_cross_paragraph_turn_tracking_for_pronouns_and_alternation(self) -> None:
        chapter = (
            'Lin Mo stepped forward and said, "Are you ready?"\n\n'
            '"Always," Su Yan replied.\n\n'
            '"Wait—did you hear that?" she whispered.\n\n'
            '"Stay behind me," he muttered.\n\n'
            '"Too late, look up!"\n\n'
            '"Brace yourself!"'
        )
        segs = audiobook_cast.parse_chapter_script(chapter, characters=self.CHARACTERS)
        dialogue = [(s["speaker"], s["text"]) for s in segs if s["kind"] == "dialogue"]
        self.assertEqual(
            dialogue,
            [
                ("Lin Mo", "Are you ready?"),
                ("Su Yan", "Always,"),
                # Su Yan speaks twice in a row via cross-paragraph 'she whispered' (not wrongly flipped to Lin Mo!)
                ("Su Yan", "Wait—did you hear that?"),
                # Lin Mo resolved via cross-paragraph 'he muttered'
                ("Lin Mo", "Stay behind me,"),
                # Unattributed alternating dialogue picks up from last 2 speakers
                ("Su Yan", "Too late, look up!"),
                ("Lin Mo", "Brace yourself!"),
            ],
        )

    def test_tag_dialogue_with_llm_per_chunk_retry_and_partial_fallback(self) -> None:
        segments = [
            {"kind": "dialogue", "speaker": "narrator", "text": "Chunk 1 line"},
            {"kind": "dialogue", "speaker": "narrator", "text": "Chunk 2 line"},
        ]

        # 1) Transient failure on chunk 1 succeeds on retry
        retry_state = {"c1": 0}

        def retry_caller(**kwargs):
            targets = kwargs["target_indices"]
            if targets == [0]:
                retry_state["c1"] += 1
                if retry_state["c1"] == 1:
                    raise RuntimeError("429 transient")
                return audiobook_cast.DialogueTagBatch(
                    tags=[audiobook_cast.DialogueTagItem(segment_index=0, speaker="Lin Mo")]
                )
            return audiobook_cast.DialogueTagBatch(
                tags=[audiobook_cast.DialogueTagItem(segment_index=1, speaker="Su Yan")]
            )

        out_retried = audiobook_cast.tag_dialogue_with_llm(
            segments,
            characters=self.CHARACTERS,
            chunk_size=1,
            max_chunk_retries=2,
            retry_base_delay=0.0,
            llm_caller=retry_caller,
        )
        self.assertEqual(out_retried[0]["speaker"], "Lin Mo")
        self.assertEqual(out_retried[0]["attribution"], "llm")
        self.assertEqual(out_retried[1]["speaker"], "Su Yan")
        self.assertEqual(out_retried[1]["attribution"], "llm")

        # 2) Persistent failure on chunk 1 does NOT abort tagging chunk 2
        def partial_fail_caller(**kwargs):
            targets = kwargs["target_indices"]
            if targets == [0]:
                raise RuntimeError("Permanent chunk 1 outage")
            return audiobook_cast.DialogueTagBatch(
                tags=[audiobook_cast.DialogueTagItem(segment_index=1, speaker="Su Yan")]
            )

        out_partial = audiobook_cast.tag_dialogue_with_llm(
            segments,
            characters=self.CHARACTERS,
            chunk_size=1,
            max_chunk_retries=1,
            retry_base_delay=0.0,
            strict=False,
            llm_caller=partial_fail_caller,
        )
        self.assertEqual(out_partial[0]["attribution"], "heuristic")
        self.assertEqual(out_partial[1]["speaker"], "Su Yan")
        self.assertEqual(out_partial[1]["attribution"], "llm")

    def test_script_cache_fingerprint_invalidates_on_aliases_gender_role_edits(self) -> None:
        base_chars = [
            {"zh": "林墨", "en": "Lin Mo", "aliases": ["Xiao Lin"], "gender": "male", "role": "Hero"}
        ]
        fp_base = audiobook_cast._script_cache_fingerprint(
            "Chapter text", base_chars, "anthropic", "claude-haiku-5-5", False
        )
        fp_alias = audiobook_cast._script_cache_fingerprint(
            "Chapter text",
            [{"zh": "林墨", "en": "Lin Mo", "aliases": ["Xiao Lin", "Elder Lin"], "gender": "male", "role": "Hero"}],
            "anthropic",
            "claude-haiku-5-5",
            False,
        )
        fp_gender = audiobook_cast._script_cache_fingerprint(
            "Chapter text",
            [{"zh": "林墨", "en": "Lin Mo", "aliases": ["Xiao Lin"], "gender": "female", "role": "Hero"}],
            "anthropic",
            "claude-haiku-5-5",
            False,
        )
        fp_role = audiobook_cast._script_cache_fingerprint(
            "Chapter text",
            [{"zh": "林墨", "en": "Lin Mo", "aliases": ["Xiao Lin"], "gender": "male", "role": "Villain"}],
            "anthropic",
            "claude-haiku-5-5",
            False,
        )
        self.assertEqual(len({fp_base, fp_alias, fp_gender, fp_role}), 4)


if __name__ == "__main__":
    unittest.main()
