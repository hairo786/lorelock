"""Offline tests for Same-Language Editorial Polish / MTL-Rescue Mode (en -> en)."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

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


import prompt_profiles  # noqa: E402
import qa_utils  # noqa: E402

sb = _load_src_module("lorelock_polish_sb", "02_story_bible.py")
tr = _load_src_module("lorelock_polish_tr", "03_translate.py")


class TestEnglishPolishMode(unittest.TestCase):
    """Tests for Story Bible, Translation, QA, and Profile support for en -> en polish."""

    def test_story_bible_english_prompts(self) -> None:
        sys_inst = sb.build_system_instruction("en")
        self.assertIn("developmental and continuity editor", sys_inst)
        self.assertIn("Nine Heavens Sword Art", sys_inst)
        self.assertNotIn("SSSランクスキル", sys_inst)
        self.assertNotIn("SSS급 특성", sys_inst)

        delta_inst = sb.build_delta_system_instruction("en")
        self.assertIn("drifted spellings", delta_inst)
        self.assertIn("Nine Heavens Sword Art", delta_inst)

        collision_inst = sb.build_collision_instruction("en")
        self.assertIn("continuity editor resolving terminology collisions", collision_inst)

        lint_inst = sb.build_lint_system_instruction("en")
        self.assertIn("conservative editorial rules", lint_inst)

        recap_backfill = sb.build_recap_backfill_instruction("en")
        self.assertIn("developmental editor", recap_backfill)

        single_recap = sb.build_single_recap_instruction("en")
        self.assertIn("developmental editor", single_recap)

    def test_translate_same_language_polish_prompts(self) -> None:
        main_inst = tr.build_system_instruction("en", "en")
        self.assertIn("polishing an existing English translation or rough machine translation (MTL)", main_inst)
        self.assertIn("Repair MTL pronoun swaps", main_inst)
        self.assertIn("## Chapter {index}: {Polished Title}", main_inst)
        self.assertNotIn("zero English characters left behind", main_inst)

        cont_inst = tr.build_continuation_system_instruction("en", "en")
        self.assertIn("polishing an existing continuation segment", cont_inst)
        self.assertNotIn("zero English characters left behind", cont_inst)

        surg_inst = tr.build_paragraph_surgery_system_instruction("en", "en")
        self.assertIn("Paragraph Surgery on a polished chapter", surg_inst)
        self.assertNotIn("Zero leftover English characters", surg_inst)

        scout_inst = tr.build_subtext_scout_system_instruction("en")
        self.assertIn("MTL-rescue editor", scout_inst)
        self.assertIn("pronoun swaps", scout_inst)

        esc_inst = tr.build_literary_escalation_system_instruction("en", "en")
        self.assertIn("literary line editor", esc_inst)

    def test_qa_utils_polish_sanitization_and_defects(self) -> None:
        raw_draft = (
            "Here is the polished chapter:\n"
            "## Chapter 1: Return to the Sect\n\n"
            "Lin Feng stepped onto the stone courtyard as cold wind swept past his sleeves. "
            "He gripped the Nine Heavens Sword tightly and watched the elder descend from the pavilion.\n\n"
            "\"You arrived earlier than expected,\" the elder said calmly, folding his hands behind his back."
        )
        cleaned = qa_utils.sanitize_chapter_markdown(raw_draft, 1, source_lang="en", target_lang="en")
        self.assertTrue(cleaned.startswith("## Chapter 1: Return to the Sect"))
        self.assertNotIn("Here is the polished chapter", cleaned)

        raw_source = (
            "Lin Feng stepped onto courtyard as cold wind blew his sleeves. "
            "He held Nine Heavens Sword and looked at elder coming down from pavilion.\n\n"
            "\"You came early,\" elder said calmly with hands behind back."
        )
        defects = qa_utils.detect_critical_defects(
            cleaned,
            len(raw_source),
            raw_text=raw_source,
            source_lang="en",
            target_lang="en",
        )
        self.assertEqual(defects, [])

        # Ensure structural defects are still caught in en -> en mode
        truncated = cleaned.rstrip(".")
        trunc_defects = qa_utils.detect_critical_defects(
            truncated + " and then he",
            250,
            raw_text=raw_source,
            source_lang="en",
            target_lang="en",
        )
        self.assertTrue(any("Truncated ending" in d for d in trunc_defects))

    def test_mtl_polish_builtin_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profiles = prompt_profiles.list_profiles(Path(tmp))
        by_id = {p["id"]: p for p in profiles}
        self.assertIn("mtl_polish", by_id)
        mtl = by_id["mtl_polish"]
        self.assertTrue(mtl["builtin"])
        self.assertEqual(mtl["name"], "English Polish & MTL Rescue")
        self.assertTrue(mtl["paragraph_surgery"])
        self.assertIn("MTL", mtl["style_guidance"])


if __name__ == "__main__":
    unittest.main()
