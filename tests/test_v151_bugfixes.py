"""Regression tests for Phase A (v1.5.1) verified bug fixes across pipeline, exports, and scheduler."""

from __future__ import annotations

import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


class TestV151BugFixes(unittest.TestCase):
    def test_series_tm_creates_valid_story_bible_for_pass1_resume_and_merges_tiers(self) -> None:
        series_tm = importlib.import_module("series_tm")
        sb_mod = importlib.import_module("02_story_bible")

        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "work"
            book1 = work_dir / "book_one"
            book1.mkdir(parents=True)
            book1_bible = {
                "world_profile": {
                    "genre": "Xianxia",
                    "tone": "Epic",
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
                        "address_notes": "",
                    }
                ],
                "hierarchies": [
                    {
                        "name": "Realms",
                        "tiers": [
                            {"order": 1, "zh": "炼气", "en": "Qi Condensation"},
                            {"order": 2, "zh": "筑基", "en": "Foundation"},
                        ],
                    }
                ],
                "lore_entries": [],
                "relationships": [
                    {
                        "source": "Master Li",
                        "target": "Lin Fan",
                        "relation": "Mentor",
                        "address_form": "Disciple",
                        "register": "formal",
                        "chapter": 1,
                    }
                ],
                "chapter_recaps": [],
            }
            (book1 / "story_bible.json").write_text(json.dumps(book1_bible), encoding="utf-8")

            series = series_tm.upsert_series(work_dir, name="Azure Saga", books=["book_one", "book_two"])
            series_tm.sync_book_to_series(work_dir, series["id"], "book_one")
            series_tm.apply_series_to_book(work_dir, series["id"], "book_two")

            book2_bible_path = work_dir / "book_two" / "story_bible.json"
            parsed = sb_mod.StoryBible.model_validate_json(book2_bible_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed.characters[0].en, "Lin Fan")
            self.assertTrue(parsed.world_profile.genre)

            # Sequel discovers tier 3 on the same ladder + case-variant duplicate relationship
            book2_raw = json.loads(book2_bible_path.read_text(encoding="utf-8"))
            book2_raw["hierarchies"][0]["tiers"].append({"order": 3, "zh": "金丹", "en": "Golden Core"})
            book2_raw["relationships"].append(
                {
                    "source": "master li",
                    "target": "lin fan",
                    "relation": "mentor",
                    "address_form": "Disciple",
                    "register": "formal",
                    "chapter": 2,
                }
            )
            book2_bible_path.write_text(json.dumps(book2_raw), encoding="utf-8")

            series_tm.sync_book_to_series(work_dir, series["id"], "book_two")
            updated = series_tm.get_series(work_dir, series["id"])
            tiers = updated["shared_glossary"]["hierarchies"][0]["tiers"]
            self.assertEqual(len(tiers), 3)
            self.assertEqual(tiers[2]["en"], "Golden Core")
            self.assertEqual(len(updated["shared_glossary"]["relationships"]), 1)

    def test_llm_judge_heuristic_filler_scoring_actually_triggers(self) -> None:
        judge = importlib.import_module("llm_judge")
        filler_heavy = (
            "He couldn't help but sigh. She couldn't help but laugh. "
            "In other words, he let out a breath of cold air. "
            "She couldn't help but nod. He couldn't help but frown. "
            "At this moment, he couldn't help but gasp. "
            "At this moment, she couldn't help but shiver. "
            "At this moment, they couldn't help but freeze."
        )
        res = judge.judge_chapter_translation(
            "他忍不住叹气。",
            filler_heavy,
            bible={},
            provider="heuristic",
            source_lang="zh",
            target_lang="en",
        )
        self.assertLess(res["scores"]["natural_flow"], 5)

        # Same source and target language should not flag untranslated source leaks
        same_lang = judge.judge_chapter_translation(
            "Lin Mo walked up the stone steps.",
            "Lin Mo walked up the stone steps.",
            bible={},
            provider="heuristic",
            source_lang="en",
            target_lang="en",
        )
        self.assertEqual(same_lang["scores"]["subtext_fidelity"], 5)

    def test_story_bible_prompts_request_v15_fields(self) -> None:
        sb_mod = importlib.import_module("02_story_bible")
        for text in (
            sb_mod.SYSTEM_INSTRUCTION,
            sb_mod.DELTA_SYSTEM_INSTRUCTION,
            sb_mod.build_system_instruction("ja", "en"),
            sb_mod.build_delta_system_instruction("ko", "en"),
        ):
            self.assertIn("relationships", text)
            self.assertIn("evolution_notes", text)
            self.assertIn("first_appearance_chapter", text)
            self.assertIn("pronunciation", text)

    def test_windows_scheduler_frozen_xml_and_no_dead_track_command(self) -> None:
        ws = importlib.import_module("windows_scheduler")
        app_paths = importlib.import_module("app_paths")

        with mock.patch.object(app_paths, "is_frozen", return_value=True):
            tracker_xml = ws.build_tracker_task_xml(REPO_ROOT, interval_minutes=30)
            self.assertIn("--internal-cli factory", tracker_xml)
            self.assertNotIn("--check", tracker_xml)

            server_xml = ws.build_logon_server_task_xml(REPO_ROOT, host="127.0.0.1", port=8765)
            self.assertIn("--internal-cli serve", server_xml)
            self.assertNotIn("-m src.cli", server_xml)

        overview = ws.get_scheduler_overview(REPO_ROOT, runner=lambda *a, **k: mock.Mock(returncode=1, stdout="", stderr=""))
        self.assertNotIn("track run-once", overview["cron_snippet"])
        self.assertNotIn("track run-once", overview["systemd_snippet"])
        self.assertIn("-m src.cli factory", overview["cron_snippet"])

    def test_audiobook_intro_chime_offsets_timings_and_qwen3_in_cast_pools(self) -> None:
        ab = importlib.import_module("audiobook")
        cast = importlib.import_module("audiobook_cast")

        manifest = ab.build_chapter_timing_manifest(
            1,
            "Chapter 1. First sentence here. Second sentence here.",
            10.35,
            intro_offset_sec=0.35,
        )
        self.assertGreaterEqual(manifest["sentences"][0]["start_sec"], 0.35)
        self.assertIn("qwen3_tts", cast.VOICE_POOLS)
        self.assertIn("openai", cast.DEFAULT_TAGGER_MODELS)

    def test_smil_heading_and_sentence_start_alignment(self) -> None:
        smil = importlib.import_module("smil_epub")
        raw_timings = {
            "duration_sec": 8.0,
            "sentences": [
                {"id": "s0", "text": "Chapter 1: Dawn", "start_sec": 0.0, "end_sec": 2.0},
                {"id": "s1", "text": "First body sentence.", "start_sec": 2.0, "end_sec": 5.0},
                {"id": "s2", "text": "Second body sentence.", "start_sec": 5.0, "end_sec": 8.0},
            ],
        }
        sentences_meta = [
            {"id": "s1", "plain_text": "First body sentence."},
            {"id": "s2", "plain_text": "Second body sentence."},
        ]
        clips, _total = smil._align_sentence_clips(sentences_meta, raw_timings, 8.0)
        by_id = {c["span_id"]: c for c in clips}
        self.assertIn("h1", by_id)
        self.assertEqual(by_id["h1"]["start_sec"], 0.0)
        self.assertEqual(by_id["h1"]["end_sec"], 2.0)
        self.assertEqual(by_id["s1"]["start_sec"], 2.0)

    def test_translate_style_guidance_and_resumed_batch_cost(self) -> None:
        t_mod = importlib.import_module("03_translate")
        checkpoints = importlib.import_module("translate.checkpoints")

        parser = t_mod.build_parser()
        args = parser.parse_args(["--style-guidance", "Wuxia dry humor", "--batch-cache-ttl", "5m"])
        self.assertEqual(args.style_guidance, "Wuxia dry humor")
        self.assertEqual(args.batch_cache_ttl, "5m")
        self.assertIsNone(args.escalation_model)
        self.assertIsNone(args.fallback_model)

        # Resumed batch chapter preserves batch_tokens pricing (not 2x sync rate)
        batch_rec = {
            "index": 2,
            "qa_status": "passed_first_try",
            "tokens": {"input": 10000, "output": 2000, "thought": 0, "cached_input": 0, "cache_write_input": 0},
            "batch_tokens": {"input": 10000, "output": 2000, "thought": 0, "cached_input": 0, "cache_write_input": 0},
        }
        sync_cost = checkpoints._compute_provider_tokens_cost(
            {"input": 10000, "output": 2000, "thought": 0, "cached_input": 0, "cache_write_input": 0},
            provider="anthropic",
            model="claude-sonnet-5-5",
        )
        run_summary = checkpoints._compute_partial_run_summary(
            [2],
            {2: batch_rec},
            set(),
            {},
            provider="anthropic",
            model="claude-sonnet-5-5",
            service_tier="standard",
        )
        self.assertAlmostEqual(run_summary["cost_usd"], sync_cost * 0.5, places=6)


if __name__ == "__main__":
    unittest.main()
