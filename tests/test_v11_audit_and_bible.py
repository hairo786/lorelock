"""Unit and API tests for v1.1 audit guardrails and Story Bible strict/reference toggle."""

from __future__ import annotations

import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

audit_mod = importlib.import_module("05_audit")
import qa_utils  # noqa: E402
from server import bible_api  # noqa: E402


def _make_distinct_prose(seed: str, word_count: int = 120) -> str:
    words = [f"{seed}{i}" for i in range(word_count)]
    return " ".join(words) + "."


class TestFillerDensity(unittest.TestCase):
    """Verify translationese filler detection and reporting."""

    def test_count_translationese_fillers_variants_and_header_exclusion(self) -> None:
        text = (
            "## Chapter 1: After All\n\n"
            "After all, he couldn't help but laugh. She couldn’t help sighing too. "
            "It seemed obvious, and seemingly everyone nodded his head while the "
            "captain nodded her head and shrugged his shoulders before she shrugged her shoulder."
        )
        counts = qa_utils.count_translationese_fillers(text)
        self.assertEqual(counts["after all"], 1)
        self.assertEqual(counts["couldn't help"], 2)
        self.assertEqual(counts["it seemed / seemingly"], 2)
        self.assertEqual(counts["nodded his/her head"], 2)
        self.assertEqual(counts["shrugged his/her shoulders"], 2)

    def test_audit_translations_filler_density_is_non_critical(self) -> None:
        doc = {
            "chapters": [
                {
                    "index": 1,
                    "hanzi_count": 10,
                    "translation": "## Chapter 1: One\n\nAfter all, she nodded her head and smiled quietly in the room.",
                },
                {
                    "index": 2,
                    "hanzi_count": 10,
                    "translation": "## Chapter 2: Two\n\nSeemingly calm, he shrugged his shoulders and waited outside.",
                },
            ]
        }
        report = audit_mod.audit_translations(doc)
        self.assertFalse(report["has_critical"])
        fd = report["filler_density"]
        self.assertEqual(fd["total"], 4)
        self.assertAlmostEqual(fd["per_100_chapters"], 200.0)
        self.assertEqual(fd["breakdown"]["after all"], 1)
        self.assertEqual(fd["breakdown"]["nodded his/her head"], 1)
        self.assertEqual(fd["breakdown"]["it seemed / seemingly"], 1)
        self.assertEqual(fd["breakdown"]["shrugged his/her shoulders"], 1)
        self.assertEqual(fd["breakdown"]["couldn't help"], 0)

        formatted = audit_mod.format_audit_report(report)
        self.assertIn("Filler density: 4 total (200.0 / 100 chapters)", formatted)


class TestAdjacentDuplicateChapters(unittest.TestCase):
    """Verify 5-gram Jaccard similarity detection for consecutive chapters."""

    def test_short_chapters_under_100_words_are_ignored(self) -> None:
        short_body = " ".join(f"word{i}" for i in range(60)) + "."
        sim = qa_utils.shingle_jaccard_similarity(short_body, short_body)
        self.assertEqual(sim, 0.0)

        doc = {
            "chapters": [
                {"index": 1, "hanzi_count": 40, "translation": f"## Chapter 1: A\n\n{short_body}"},
                {"index": 2, "hanzi_count": 40, "translation": f"## Chapter 2: B\n\n{short_body}"},
            ]
        }
        report = audit_mod.audit_translations(doc)
        self.assertEqual(report["adjacent_duplicate_chapters"], [])

    def test_consecutive_near_duplicates_flagged_and_has_critical_unchanged(self) -> None:
        shared = _make_distinct_prose("alpha", 130)
        slightly_edited = shared.replace(" alpha5 ", " beta5 ").replace(" alpha20 ", " beta20 ")
        distinct = _make_distinct_prose("gamma", 130)

        doc = {
            "chapters": [
                {"index": 1, "hanzi_count": 100, "translation": f"## Chapter 1: Start\n\n{shared}"},
                {"index": 2, "hanzi_count": 100, "translation": f"## Chapter 2: Repeated\n\n{slightly_edited}"},
                {"index": 3, "hanzi_count": 100, "translation": f"## Chapter 3: Fresh\n\n{distinct}"},
            ]
        }
        report = audit_mod.audit_translations(doc)
        self.assertFalse(report["has_critical"])
        dupes = report["adjacent_duplicate_chapters"]
        self.assertEqual(len(dupes), 1)
        self.assertEqual(dupes[0]["index"], 2)
        self.assertEqual(dupes[0]["prev_index"], 1)
        self.assertGreaterEqual(dupes[0]["similarity"], 0.75)

        formatted = audit_mod.format_audit_report(report)
        self.assertIn("Adjacent duplicate chapters: 1", formatted)
        self.assertIn("Ch 2~Ch 1", formatted)


class TestStrayScriptGuard(unittest.TestCase):
    """Verify third-language stray script detection across source/target combinations."""

    def test_detects_cyrillic_hangul_and_kana_on_latin_targets(self) -> None:
        sample = "He heard Привет, saw 안녕하세요, and read こんにちは カタカナ."
        zh_en = qa_utils.find_stray_scripts(sample, source_lang="zh", target_lang="en")
        self.assertEqual(zh_en, {"cyrillic": 6, "hangul": 5, "kana": 9})

        zh_es = qa_utils.find_stray_scripts(sample, source_lang="zh", target_lang="es")
        self.assertEqual(zh_es, {"cyrillic": 6, "hangul": 5, "kana": 9})

        # Hangul ignored when source is ko; Kana ignored when source is ja; Cyrillic ignored when source is ru
        ko_en = qa_utils.find_stray_scripts(sample, source_lang="ko", target_lang="en")
        self.assertEqual(ko_en, {"cyrillic": 6, "kana": 9})

        ja_en = qa_utils.find_stray_scripts(sample, source_lang="ja", target_lang="en")
        self.assertEqual(ja_en, {"cyrillic": 6, "hangul": 5})

        ru_en = qa_utils.find_stray_scripts(sample, source_lang="ru", target_lang="en")
        self.assertEqual(ru_en, {"hangul": 5, "kana": 9})

        # Non-Latin targets are skipped
        self.assertEqual(
            qa_utils.find_stray_scripts(sample, source_lang="zh", target_lang="ja"),
            {},
        )
        self.assertEqual(
            qa_utils.find_stray_scripts(sample, source_lang="zh", target_lang="ru"),
            {},
        )

    def test_audit_translations_reports_stray_scripts(self) -> None:
        clean_prose = _make_distinct_prose("clean", 30)
        doc = {
            "chapters": [
                {"index": 1, "hanzi_count": 20, "translation": f"## Chapter 1: Clean\n\n{clean_prose}"},
                {
                    "index": 2,
                    "hanzi_count": 20,
                    "translation": f"## Chapter 2: Mixed\n\n{clean_prose} Привет カタカナ",
                },
            ]
        }
        report = audit_mod.audit_translations(doc)
        self.assertFalse(report["has_critical"])
        self.assertEqual(
            report["stray_script_chapters"],
            [{"index": 2, "scripts": {"cyrillic": 6, "kana": 4}}],
        )
        formatted = audit_mod.format_audit_report(report)
        self.assertIn("Stray third-language script chapters: 1", formatted)
        self.assertIn("Ch 2 (cyrillic:6, kana:4)", formatted)


class TestStoryBibleStrictSchemaAndUI(unittest.TestCase):
    """Verify strict: bool = True defaults, persistence, and UI hooks."""

    def test_backwards_compatibility_and_strict_false_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp)
            slug = "strict_demo"
            book_dir = work_dir / slug
            book_dir.mkdir(parents=True, exist_ok=True)

            legacy_bible = {
                "world_profile": {
                    "genre": "Xianxia",
                    "tone": "Crisp",
                    "naming_rules": "Natural",
                    "discovered_topics": ["realm"],
                },
                "characters": [
                    {"zh": "林尘", "en": "Lin Chen", "aliases": [], "gender": "male"},
                ],
                "hierarchies": [
                    {
                        "name": "Realms",
                        "tiers": [{"order": 1, "zh": "炼气", "en": "Qi Refining"}],
                    }
                ],
                "lore_entries": [
                    {"topic": "realm", "zh": "灵石", "en": "Spirit Stone", "usage_note": ""},
                ],
                "chapter_recaps": [{"index": 1, "recap": "Lin Chen started."}],
            }
            (book_dir / "story_bible.json").write_text(
                json.dumps(legacy_bible, ensure_ascii=False), encoding="utf-8"
            )

            # Save whole bible through validation: legacy entries default strict=True
            save_res = bible_api.save_bible(work_dir, slug, legacy_bible)
            self.assertTrue(save_res["saved"])
            loaded = bible_api.get_bible(work_dir, slug)["bible"]
            self.assertTrue(loaded["characters"][0]["strict"])
            self.assertTrue(loaded["hierarchies"][0]["tiers"][0]["strict"])
            self.assertTrue(loaded["lore_entries"][0]["strict"])

            # Upsert with strict=False persists properly across characters, lore, hierarchies
            char_res = bible_api.upsert_character(
                work_dir,
                slug,
                {"zh": "老王", "en": "Old Wang", "strict": False},
            )
            self.assertFalse(char_res["character"]["strict"])

            lore_res = bible_api.upsert_lore(
                work_dir,
                slug,
                {"topic": "slang", "zh": "菜鸟", "en": "rookie", "strict": False},
            )
            self.assertFalse(lore_res["lore_entry"]["strict"])

            hier_res = bible_api.upsert_hierarchy(
                work_dir,
                slug,
                {
                    "name": "Realms",
                    "tiers": [
                        {"order": 1, "zh": "炼气", "en": "Qi Refining", "strict": True},
                        {"order": 2, "zh": "筑基", "en": "Foundation", "strict": False},
                    ],
                },
                original_name="Realms",
            )
            self.assertTrue(hier_res["hierarchy"]["tiers"][0]["strict"])
            self.assertFalse(hier_res["hierarchy"]["tiers"][1]["strict"])

            reloaded = bible_api.get_bible(work_dir, slug)["bible"]
            chars_by_zh = {c["zh"]: c for c in reloaded["characters"]}
            lore_by_zh = {l["zh"]: l for l in reloaded["lore_entries"]}
            self.assertTrue(chars_by_zh["林尘"]["strict"])
            self.assertFalse(chars_by_zh["老王"]["strict"])
            self.assertTrue(lore_by_zh["灵石"]["strict"])
            self.assertFalse(lore_by_zh["菜鸟"]["strict"])

    def test_ui_views_contain_expected_controls(self) -> None:
        audit_js = (_REPO_ROOT / "web" / "js" / "views" / "audit.js").read_text(encoding="utf-8")
        for token in ("filler_density", "adjacent_duplicate_chapters", "stray_script_chapters"):
            self.assertIn(token, audit_js)

        bible_js = (_REPO_ROOT / "web" / "js" / "views" / "bible.js").read_text(encoding="utf-8")
        for token in ("bb-m-char-strict", "bb-m-lore-strict", "Reference"):
            self.assertIn(token, bible_js)


if __name__ == "__main__":
    unittest.main()
