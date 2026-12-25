"""Phase C (v1.6.0) upgrade regression tests: caching dedup, 2026 models, temporal continuity, multi-lang, DP alignment, Chatterbox/parallel TTS."""

from __future__ import annotations

import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


class TestV160Upgrades(unittest.TestCase):
    def test_gemini_prompt_caching_and_deduplicated_user_prompt(self) -> None:
        t_mod = importlib.import_module("03_translate")
        prompts = importlib.import_module("translate.prompts")
        self.assertIn("gemini", t_mod.PROMPT_CACHE_PROVIDERS)

        bible = {
            "world_profile": {
                "genre": "Xianxia",
                "tone": "Atmospheric",
                "naming_rules": "Pinyin names",
                "discovered_topics": ["cultivation"],
            },
            "characters": [
                {
                    "zh": "林凡",
                    "en": "Lin Fan",
                    "aliases": [],
                    "gender": "male",
                    "role": "Protagonist",
                    "address_notes": "Junior Brother",
                    "speech_style": "calm",
                    "first_appearance_chapter": 1,
                    "evolution_notes": [
                        {"chapter": 2, "note": "Awakened meridian"},
                        {"chapter": 200, "note": "Ascended to Immortal Realm"},
                    ],
                },
                {
                    "zh": "墨长老",
                    "en": "Elder Mo",
                    "aliases": [],
                    "gender": "male",
                    "role": "Elder",
                    "address_notes": "Elder",
                    "first_appearance_chapter": 1,
                },
            ],
            "hierarchies": [
                {
                    "name": "Realms",
                    "tiers": [
                        {"order": 1, "zh": "炼气", "en": "Qi Condensation"},
                        {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                    ],
                }
            ],
            "lore_entries": [
                {
                    "topic": "sects",
                    "zh": "青云宗",
                    "en": "Azure Cloud Sect",
                    "usage_note": "Righteous mountain sect",
                }
            ],
            "relationships": [
                {
                    "source": "林凡",
                    "target": "墨长老",
                    "relation": "disciple_to_master",
                    "address_form": "Master Mo",
                    "register": "respectful",
                    "chapter": 1,
                },
                {
                    "source": "林凡",
                    "target": "墨长老",
                    "relation": "sworn_enemies",
                    "address_form": "Old Demon Mo",
                    "register": "hostile",
                    "chapter": 200,
                },
            ],
            "translation_memory": [
                {"source": "青云剑诀", "target": "Azure Cloud Sword Art", "note": "signature technique"}
            ],
        }
        chapter = {
            "index": 10,
            "title": "第10章 试剑",
            "text": "林凡向墨长老施礼，在青云宗演武场施展炼气期的青云剑诀。",
        }
        recaps = {
            7: "Ch 7 summary.",
            8: "Ch 8 summary.",
            9: "Ch 9 summary.",
        }
        ctx = prompts.build_chapter_context(chapter, bible, recaps)
        prefix = prompts.build_book_cache_prefix(bible)

        full_prompt = prompts.build_translation_prompt(chapter, ctx)
        dedup_prompt = prompts.build_translation_prompt(chapter, ctx, cached_prefix=prefix)

        self.assertIn("provided in cached system prefix", dedup_prompt)
        self.assertLess(len(dedup_prompt), len(full_prompt))
        # Temporal filtering: Ch 10 sees Ch 1 relationship & Ch 2 evolution, NOT Ch 200 spoilers!
        self.assertIn("Master Mo", dedup_prompt)
        self.assertNotIn("Old Demon Mo", dedup_prompt)
        self.assertIn("Awakened meridian", dedup_prompt)
        self.assertNotIn("Ascended to Immortal Realm", dedup_prompt)
        # Rolling 3-chapter recap window & Series TM phrase injection
        self.assertIn("Ch 7 summary.", dedup_prompt)
        self.assertIn("Ch 8 summary.", dedup_prompt)
        self.assertIn("Ch 9 summary.", dedup_prompt)
        self.assertIn("Azure Cloud Sword Art", dedup_prompt)

        # At Ch 250, Ch 200 relationship & evolution supersede Ch 1!
        ch250 = dict(chapter, index=250)
        ctx250 = prompts.build_chapter_context(ch250, bible, recaps)
        prompt250 = prompts.build_translation_prompt(ch250, ctx250)
        self.assertIn("Old Demon Mo", prompt250)
        self.assertNotIn("Master Mo", prompt250)
        self.assertIn("Ascended to Immortal Realm", prompt250)

    def test_2026_frontier_model_pricing_catalog(self) -> None:
        llm = importlib.import_module("llm_client")
        self.assertEqual(llm.get_gemini_pricing("gemini-4-hydrogen"), (1.50, 7.50))
        self.assertEqual(llm.get_gemini_pricing("gemini-4-neon"), (3.00, 15.00))
        self.assertEqual(llm.get_gemini_pricing("gemini-4-carbon"), (4.00, 20.00))
        self.assertEqual(llm.get_gemini_pricing("gemini-3.1-flash-lite"), (0.25, 1.50))

        self.assertEqual(llm.OPENAI_PRICING["gpt-6-luna"]["input"], 0.10)
        self.assertEqual(llm.OPENAI_PRICING["gpt-6.1-terra"]["output"], 2.50)
        self.assertEqual(llm.OPENAI_PRICING["gpt-6.2-sol"]["output"], 10.00)
        self.assertEqual(llm.OPENAI_PRICING["gpt-6.3-astra"]["output"], 40.00)

        self.assertEqual(llm.ANTHROPIC_PRICING["claude-fable-5-2"]["output"], 40.00)
        self.assertEqual(llm.get_deepseek_pricing("deepseek-v4-pro", off_peak=False)["output"], 3.96)
        self.assertEqual(llm.get_deepseek_pricing("deepseek-v4-pro", off_peak=True)["output"], 1.98)

    def test_multilang_completeness_latin_leaks_encoding_and_inline_tl_notes(self) -> None:
        lp = importlib.import_module("lang_profiles")
        qa = importlib.import_module("qa_utils")
        ingest = importlib.import_module("01_ingest")
        lit = importlib.import_module("translate.literary")

        # Target-aware completeness ratio
        self.assertGreater(lp.get_completeness_min_ratio("en", "zh"), lp.get_completeness_min_ratio("en", "en"))
        self.assertLess(lp.get_completeness_min_ratio("zh", "de"), lp.get_completeness_min_ratio("zh", "en"))

        # 8+ consecutive Latin words flagged when translating en -> zh, short names ignored
        leaked = qa.find_untranslated_source_chars(
            "林凡走上台阶。This entire English sentence was accidentally left untranslated in the chapter output.",
            source_lang="en",
            target_lang="zh",
        )
        self.assertTrue(len(leaked) > 0)
        clean_zh = qa.find_untranslated_source_chars("林凡打开MP3听音乐。", source_lang="en", target_lang="zh")
        self.assertEqual(clean_zh, [])

        # UTF-16 & CP1251 auto-decoding
        ru_sample = "Глава 1. Начало пути.\n\nИван открыл старую дверь и шагнул во двор."
        decoded_ru, enc_ru = ingest.decode_raw_bytes(ru_sample.encode("cp1251"), source_lang="auto")
        self.assertIn("Иван открыл", decoded_ru)
        self.assertEqual(enc_ru, "cp1251")

        decoded_u16, enc_u16 = ingest.decode_raw_bytes("Chapter 1\n\nHello world.".encode("utf-16"), source_lang="auto")
        self.assertIn("Hello world", decoded_u16)
        self.assertTrue(enc_u16.startswith("utf-16"))

        # Inline [TL: ...] extraction works without subtext scout
        cleaned, notes = lit.build_chapter_tl_notes(
            "He bowed deeply [TL: kowtow — ritual kneeling bow of deep respect] before the altar.",
            scout_notes=None,
            enable_tl_notes=True,
        )
        self.assertNotIn("[TL:", cleaned)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["anchor_text"], "kowtow")
        self.assertIn("ritual kneeling bow", notes[0]["note"])

    def test_gale_church_alignment_and_chatterbox_ssrf_and_parallel_tts(self) -> None:
        bi = importlib.import_module("bilingual_epub")
        ab = importlib.import_module("audiobook")
        cast = importlib.import_module("audiobook_cast")

        # 2-1 alignment keeps remaining paragraphs synchronized
        src = ["Short A.", "Short B.", "This is a much longer final paragraph with lots of detail."]
        tgt = ["Combined translation of A and B.", "This is the matching long final paragraph with lots of detail."]
        pairs = bi.align_paragraphs(src, tgt)
        self.assertEqual(len(pairs), 2)
        self.assertIn("Short A.", pairs[0][0])
        self.assertIn("Short B.", pairs[0][0])
        self.assertIn("longer final paragraph", pairs[1][0])

        # Chatterbox backend & SSRF protection
        self.assertIn("chatterbox", ab.SUPPORTED_BACKENDS)
        self.assertIn("chatterbox", cast.VOICE_POOLS)
        with self.assertRaises(ValueError):
            ab._validate_tts_base_url("http://169.254.169.254/latest/meta-data/")
        with self.assertRaises(ValueError):
            ab._validate_tts_base_url("file:///etc/passwd")

    def test_version_parity_across_all_packaging_files(self) -> None:
        import _version

        ver = _version.__version__
        self.assertIn(f'version = "{ver}"', (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn(f'$Version = "{ver}"', (REPO_ROOT / "scripts" / "build_windows.ps1").read_text(encoding="utf-8"))
        self.assertIn(f'#define MyAppVersion "{ver}"', (REPO_ROOT / "scripts" / "LoreLockStudio.iss").read_text(encoding="utf-8"))
        self.assertIn(f"PackageVersion: {ver}", (REPO_ROOT / "packaging" / "winget" / "hairo786.LoreLockStudio.yaml").read_text(encoding="utf-8"))
        self.assertIn(f'"version": "{ver}"', (REPO_ROOT / "web" / "manifest.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
