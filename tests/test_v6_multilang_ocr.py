"""Unit tests for Track C: Any-to-Any Language Profiles, RTL Export, Illustrations & OCR Import."""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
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


import exporters  # noqa: E402
import lang_profiles  # noqa: E402
import ocr_import  # noqa: E402
import qa_utils  # noqa: E402
from server.store import PathTraversalError  # noqa: E402

tr = _load_src_module("lorelock_v6_translate", "03_translate.py")
ep = _load_src_module("lorelock_v6_export_epub", "04_export_epub.py")

# Minimal valid 1x1 PNG bytes for illustration and OCR tests
TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class TestAnyToAnyLanguageProfiles(unittest.TestCase):
    def test_target_languages_registry_and_helpers(self) -> None:
        expected_targets = {
            "en", "es", "fr", "de", "pt", "it", "ar", "ru", "id", "vi", "zh", "ja", "ko"
        }
        self.assertTrue(expected_targets.issubset(set(lang_profiles.SUPPORTED_TARGET_LANGS)))
        self.assertEqual(lang_profiles.normalize_target_lang(None), "en")
        self.assertEqual(lang_profiles.normalize_target_lang(""), "en")
        self.assertEqual(lang_profiles.normalize_target_lang("spanish"), "es")
        self.assertEqual(lang_profiles.normalize_target_lang("Arabic"), "ar")
        self.assertEqual(lang_profiles.normalize_target_lang("japanese"), "ja")
        with self.assertRaises(ValueError):
            lang_profiles.normalize_target_lang("klingon")

        es_prof = lang_profiles.get_target_language_profile("es")
        self.assertEqual(es_prof.code, "es")
        self.assertFalse(es_prof.rtl)
        self.assertEqual(es_prof.chapter_word, "Capítulo")
        self.assertEqual(es_prof.word_count_mode, "words")
        self.assertTrue(es_prof.default_edge_voice.startswith("es-"))

        ar_prof = lang_profiles.get_target_language_profile("ar")
        self.assertEqual(ar_prof.code, "ar")
        self.assertTrue(ar_prof.rtl)
        self.assertEqual(ar_prof.chapter_word, "الفصل")

        ja_prof = lang_profiles.get_target_language_profile("ja")
        self.assertEqual(ja_prof.word_count_mode, "cjk_chars")
        self.assertFalse(ja_prof.rtl)

        target_list = lang_profiles.list_target_languages()
        source_list = lang_profiles.list_source_languages()
        self.assertGreaterEqual(len(target_list), 13)
        self.assertGreaterEqual(len(source_list), 13)
        self.assertTrue(any(item["code"] == "ar" and item["rtl"] is True for item in target_list))
        self.assertTrue(any(item["code"] == "fr" for item in source_list))

    def test_european_and_script_source_profiles_and_detection(self) -> None:
        for code in ("en", "es", "fr", "de", "pt", "it", "ru", "ar", "id", "vi"):
            prof = lang_profiles.get_language_profile(code)
            self.assertEqual(prof.code, code)

        # Latin leak_char_re never matches so translated words aren't flagged as leaks
        for latin_code in ("en", "es", "fr", "de", "pt", "it", "id", "vi"):
            self.assertEqual(
                lang_profiles.find_leaked_source_chars("Hello world café déjà vu", latin_code),
                [],
            )

        # Russian and Arabic leak detection catches leftover Cyrillic / Arabic chars
        self.assertEqual(
            lang_profiles.find_leaked_source_chars("He said Привет to Ivan.", "ru"),
            list("Привет"),
        )
        self.assertEqual(
            lang_profiles.find_leaked_source_chars("She read كتاب yesterday.", "ar"),
            list("كتاب"),
        )

        # Chapter header regex matches localized headings case-insensitively
        es_prof = lang_profiles.get_language_profile("es")
        self.assertIsNotNone(es_prof.chapter_header_re.match("Capítulo 12: El Bosque"))
        self.assertIsNotNone(es_prof.chapter_header_re.match("chapitre 3 - La Nuit"))
        self.assertIsNotNone(es_prof.chapter_header_re.match("Kapitel 4: Der Anfang"))
        self.assertIsNotNone(es_prof.chapter_header_re.match("Глава 5: Начало"))
        self.assertIsNotNone(es_prof.chapter_header_re.match("الفصل 2: البداية"))
        self.assertIsNotNone(es_prof.chapter_header_re.match("Bab 7: Awal"))
        self.assertIsNotNone(es_prof.chapter_header_re.match("Chương 8: Khởi đầu"))

        # Language detection stays compatible with short Latin fallback -> 'zh'
        self.assertEqual(lang_profiles.detect_source_language("Hello world"), "zh")
        self.assertEqual(
            lang_profiles.detect_source_language(
                "El joven guerrero caminó por el bosque oscuro mientras la luna brillaba sobre las montañas."
            ),
            "es",
        )
        self.assertEqual(
            lang_profiles.detect_source_language(
                "Le jeune guerrier marchait dans la forêt sombre tandis que la lune brillait dans le ciel."
            ),
            "fr",
        )
        self.assertEqual(
            lang_profiles.detect_source_language(
                "Der junge Krieger ging durch den dunklen Wald und er sah über die Berge."
            ),
            "de",
        )
        self.assertEqual(
            lang_profiles.detect_source_language(
                "Молодой воин шёл через тёмный лес под светом полной луны."
            ),
            "ru",
        )
        self.assertEqual(
            lang_profiles.detect_source_language(
                "سار المحارب الشاب في الغابة المظلمة تحت ضوء القمر الساطع."
            ),
            "ar",
        )


class TestTargetQAAndTranslatorPrompts(unittest.TestCase):
    def test_count_target_words_and_localized_headers(self) -> None:
        self.assertEqual(qa_utils.count_target_words("One two three's four.", "en"), 4)
        self.assertEqual(qa_utils.count_target_words("El corazón del héroe cayó.", "es"), 5)
        self.assertEqual(qa_utils.count_target_words("ذهب البطل إلى القلعة القديمة.", "ar"), 5)
        self.assertEqual(qa_utils.count_target_words("Привет мир герой!", "ru"), 3)
        self.assertEqual(qa_utils.count_target_words("林风走进了古老的神殿。", "zh"), 10)
        self.assertEqual(qa_utils.count_target_words("彼は森を歩いた。", "ja"), 7)

        # Localized headers pass QA without missing-header errors
        es_prose = "## Capítulo 1: El Despertar\n\n" + ("palabra " * 25) + "fin."
        self.assertEqual(
            qa_utils.detect_critical_defects(es_prose, 100, source_lang="en", target_lang="es"),
            [],
        )
        ar_prose = "## الفصل 1: الصحوة\n\n" + ("كلمة " * 25) + "نهاية."
        self.assertEqual(
            qa_utils.detect_critical_defects(ar_prose, 100, source_lang="ja", target_lang="ar"),
            [],
        )
        fr_sanitized = qa_utils.sanitize_chapter_markdown(
            "Il ouvrit les yeux.", 3, "Chapitre 3 L'Éveil", source_lang="en", target_lang="fr"
        )
        self.assertTrue(fr_sanitized.startswith("## Chapitre 3: L'Éveil\n\n"))

    def test_build_system_instruction_and_cli_target_lang(self) -> None:
        self.assertEqual(tr.build_system_instruction("zh", "en"), tr.SYSTEM_INSTRUCTION)

        en_to_es = tr.build_system_instruction("en", "es")
        self.assertIn("English-to-Spanish", en_to_es)
        self.assertIn("## Capítulo {index}: {Translated Title}", en_to_es)
        self.assertIn(lang_profiles.get_target_language_profile("es").style_guidance, en_to_es)

        ja_to_ar = tr.build_system_instruction("ja", "ar")
        self.assertIn("Japanese-to-Arabic", ja_to_ar)
        self.assertIn("## الفصل {index}: {Translated Title}", ja_to_ar)
        self.assertIn(lang_profiles.get_target_language_profile("ar").style_guidance, ja_to_ar)

        # CLI main records target_lang in translated.json metadata
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            chapters_path = root / "chapters.json"
            bible_path = root / "bible.json"
            out_json = root / "translated.json"
            out_md = root / "translated.md"
            chapters_path.write_text(
                json.dumps(
                    [
                        {
                            "index": 1,
                            "title": "Chapter 1: Dawn",
                            "text": "The young knight stepped into the misty valley before sunrise.",
                            "hanzi_count": 50,
                            "source_char_count": 50,
                            "source_lang": "en",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            bible_path.write_text(
                json.dumps(
                    {
                        "world_profile": {
                            "genre": "Fantasy",
                            "tone": "Epic",
                            "naming_rules": "Keep names",
                        },
                        "characters": [],
                        "hierarchies": [],
                        "lore_entries": [],
                        "chapter_recaps": [],
                    }
                ),
                encoding="utf-8",
            )

            def fake_call_model(prompt, thinking_level, **kwargs):
                _ = (prompt, thinking_level, kwargs)
                return (
                    "## Capítulo 1: Amanecer\n\nEl joven caballero entró en el valle brumoso antes del alba.",
                    (40, 20, 0, 0, 0),
                )

            with patch.object(tr.llm_client, "validate_provider_env", return_value=None), patch.object(
                tr, "_call_translation_model", side_effect=fake_call_model
            ):
                rc = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-json",
                        str(out_json),
                        "--out-md",
                        str(out_md),
                        "--provider",
                        "local",
                        "--source-lang",
                        "en",
                        "--target-lang",
                        "es",
                        "--no-resume",
                    ]
                )
            self.assertEqual(rc, 0)
            saved = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved["metadata"]["source_lang"], "en")
            self.assertEqual(saved["metadata"]["target_lang"], "es")
            self.assertEqual(saved["chapters"][0]["target_lang"], "es")
            self.assertTrue(saved["chapters"][0]["translation"].startswith("## Capítulo 1:"))


class TestRTLExportAndIllustrations(unittest.TestCase):
    def test_rtl_epub_and_html5_with_embedded_illustrations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            book_dir = Path(tmpdir) / "work" / "desert_tale"
            ill_dir = book_dir / "illustrations"
            ill_dir.mkdir(parents=True)
            img1 = ill_dir / "page_0001.png"
            img1.write_bytes(TINY_PNG_BYTES)
            (ill_dir / "illustrations_manifest.json").write_text(
                json.dumps(
                    {
                        "pages": [
                            {
                                "chapter_index": 1,
                                "filename": "page_0001.png",
                                "caption": "Scene Illustration 1",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            translated_json = book_dir / "translated.json"
            translated_json.write_text(
                json.dumps(
                    {
                        "metadata": {"source_lang": "ja", "target_lang": "ar"},
                        "chapters": [
                            {
                                "index": 1,
                                "source_title": "第1話 砂漠の旅",
                                "target_lang": "ar",
                                "translation": "## الفصل 1: رحلة الصحراء\n\nسار البطل عبر الرمال الذهبية.",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            out_epub = book_dir / "desert_tale.epub"
            summary = ep.export_epub(
                in_json=translated_json,
                out_epub=out_epub,
                title="رحلة الصحراء",
                author="كاتب",
            )
            self.assertEqual(summary["target_lang"], "ar")
            self.assertTrue(summary["rtl"])
            self.assertEqual(summary["illustration_count"], 1)

            with zipfile.ZipFile(out_epub, "r") as zf:
                names = zf.namelist()
                self.assertIn("OEBPS/images/page_0001.png", names)
                self.assertEqual(zf.read("OEBPS/images/page_0001.png"), TINY_PNG_BYTES)

                opf = zf.read("OEBPS/content.opf").decode("utf-8")
                ET.fromstring(opf)
                self.assertIn("<dc:language>ar</dc:language>", opf)
                self.assertIn('page-progression-direction="rtl"', opf)
                self.assertIn('href="images/page_0001.png"', opf)

                css = zf.read("OEBPS/styles/book.css").decode("utf-8")
                self.assertIn("direction: rtl;", css)
                self.assertIn("text-align: right;", css)

                nav = zf.read("OEBPS/nav.xhtml").decode("utf-8")
                self.assertIn('dir="rtl"', nav)
                self.assertIn('lang="ar"', nav)

                ch1 = zf.read("OEBPS/chapters/chapter_0001.xhtml").decode("utf-8")
                self.assertIn('dir="rtl"', ch1)
                self.assertIn('lang="ar"', ch1)
                self.assertIn('<figure class="chapter-illustration">', ch1)
                self.assertIn('src="../images/page_0001.png"', ch1)

            out_html = book_dir / "desert_tale.html"
            exporters.export_standalone_html(
                translated_json,
                out_html,
                title="رحلة الصحراء",
                author="كاتب",
            )
            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn('<html lang="ar" dir="rtl"', html_text)
            self.assertIn("direction: rtl;", html_text)
            self.assertIn("text-align: right;", html_text)
            self.assertIn('<figure class="chapter-illustration">', html_text)
            expected_b64 = base64.b64encode(TINY_PNG_BYTES).decode("ascii")
            self.assertIn(f"data:image/png;base64,{expected_b64}", html_text)


class TestOCRImport(unittest.TestCase):
    def test_ocr_image_bytes_all_providers_and_modes(self) -> None:
        # 1. Mocked Gemini (novel_page)
        fake_gemini_resp = SimpleNamespace(
            text="第一章 启程\n林风推开了石门。",
            usage_metadata=SimpleNamespace(
                prompt_token_count=100, candidates_token_count=20, thoughts_token_count=0
            ),
        )
        fake_gemini_client = SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kw: fake_gemini_resp)
        )
        res_gem = ocr_import.ocr_image_bytes(
            TINY_PNG_BYTES,
            provider="gemini",
            mode="novel_page",
            client_override=fake_gemini_client,
        )
        self.assertEqual(res_gem["provider"], "gemini")
        self.assertEqual(res_gem["source_lang"], "zh")
        self.assertIn("林风推开了石门", res_gem["text"])

        # 2. Mocked Anthropic (manga_panel)
        fake_ant_resp = SimpleNamespace(
            content=[{"type": "text", "text": "[Panel 1]\nHero: \"Watch out!\"\n[SFX: BOOM]"}],
            usage={"input_tokens": 50, "output_tokens": 15},
        )
        fake_ant_client = SimpleNamespace(
            messages=SimpleNamespace(create=lambda **_kw: fake_ant_resp)
        )
        res_ant = ocr_import.ocr_image_bytes(
            TINY_PNG_BYTES,
            provider="anthropic",
            mode="manga_panel",
            source_lang="en",
            client_override=fake_ant_client,
        )
        self.assertEqual(res_ant["mode"], "manga_panel")
        self.assertIn("[Panel 1]", res_ant["text"])

        # 3. Mocked OpenAI / local Vision
        fake_oai_resp = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Hola mundo desde OCR."))],
            usage={"prompt_tokens": 30, "completion_tokens": 10},
        )
        fake_oai_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_kw: fake_oai_resp))
        )
        res_oai = ocr_import.ocr_image_bytes(
            TINY_PNG_BYTES,
            provider="openai",
            source_lang="es",
            client_override=fake_oai_client,
        )
        self.assertEqual(res_oai["text"], "Hola mundo desde OCR.")
        self.assertEqual(res_oai["source_lang"], "es")

        # 4. Mocked Tesseract CLI
        with patch.object(
            ocr_import.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="第1話 目覚め\n森の中だった。", stderr=""),
        ) as mock_run:
            res_tess = ocr_import.ocr_image_bytes(
                TINY_PNG_BYTES,
                provider="tesseract",
                source_lang="ja",
            )
        self.assertEqual(res_tess["provider"], "tesseract")
        self.assertEqual(res_tess["source_lang"], "ja")
        self.assertIn("森の中だった", res_tess["text"])
        cmd_used = mock_run.call_args[0][0]
        self.assertEqual(cmd_used[0], "tesseract")
        self.assertIn("jpn", cmd_used)

    def test_ocr_archive_to_book_cbz_directory_and_zip_slip_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cbz_path = root / "manga_vol1.cbz"
            with zipfile.ZipFile(cbz_path, "w") as zf:
                zf.writestr("page_10.png", TINY_PNG_BYTES)
                zf.writestr("page_2.png", TINY_PNG_BYTES)
                zf.writestr("page_1.png", TINY_PNG_BYTES)

            call_count = 0

            def fake_generate_content(**_kwargs):
                nonlocal call_count
                call_count += 1
                return SimpleNamespace(
                    text=f"[Panel {call_count}] 第{call_count}話 テスト台詞。",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=10, candidates_token_count=5, thoughts_token_count=0
                    ),
                )

            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=fake_generate_content)
            )
            summary = ocr_import.ocr_archive_to_book(
                cbz_path,
                root,
                slug="manga_demo",
                source_lang="ja",
                provider="gemini",
                mode="manga_panel",
                save_illustrations=True,
                en_title="Manga Demo",
                author="Mangaka",
                client_override=fake_client,
            )

            self.assertEqual(summary["slug"], "manga_demo")
            self.assertEqual(summary["page_count"], 3)
            self.assertEqual(summary["source_lang"], "ja")

            raw_txt = (root / "raw" / "manga_demo" / "manga_demo.txt").read_text(encoding="utf-8")
            self.assertIn("[Panel 1]", raw_txt)
            self.assertIn("[Panel 3]", raw_txt)

            ill_dir = root / "work" / "manga_demo" / "illustrations"
            manifest = json.loads((ill_dir / "illustrations_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["pages"]), 3)
            # Natural sort order: page_1.png -> page_2.png -> page_10.png
            self.assertEqual(
                [p["source_name"] for p in manifest["pages"]],
                ["page_1.png", "page_2.png", "page_10.png"],
            )
            self.assertTrue((ill_dir / "page_0001.png").is_file())
            self.assertTrue((ill_dir / "page_0003.png").is_file())

            catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
            self.assertEqual(catalog[0]["slug"], "manga_demo")
            self.assertEqual(catalog[0]["source_lang"], "ja")

            # Zip-slip traversal inside CBZ must be blocked
            evil_cbz = root / "evil.cbz"
            with zipfile.ZipFile(evil_cbz, "w") as zf:
                zf.writestr("../../outside.png", TINY_PNG_BYTES)
            with self.assertRaises(PathTraversalError):
                ocr_import.ocr_archive_to_book(
                    evil_cbz,
                    root,
                    slug="evil_book",
                    provider="gemini",
                    client_override=fake_client,
                )


if __name__ == "__main__":
    unittest.main()
