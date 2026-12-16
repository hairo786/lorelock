"""Offline unit tests for LoreLock v1.1 prose craft, lookahead, prompt inspector, and OpenRouter hooks."""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _load_translate_module():
    mod_name = "lorelock_translate_v11"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    path = SRC / "03_translate.py"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


tr = _load_translate_module()
llm = tr.llm_client


def _sample_bible() -> dict:
    return {
        "world_profile": {
            "genre": "Xuanhuan",
            "tone": "Dramatic",
            "naming_rules": "Keep surnames before given names.",
        },
        "characters": [
            {
                "zh": "林凡",
                "en": "Lin Fan",
                "gender": "male",
                "aliases": ["小凡"],
                "role": "Protagonist",
                "speech_style": "Direct",
                "address_notes": "Called Junior Brother by elders",
            },
            {
                "zh": "老王",
                "en": "Old Wang",
                "gender": "male",
                "aliases": [],
                "role": "Shopkeeper",
                "speech_style": "Casual",
                "address_notes": "Informal",
                "strict": False,
            },
        ],
        "hierarchies": [
            {
                "name": "Cultivation",
                "tiers": [
                    {"order": 1, "zh": "炼气", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基", "en": "Foundation Establishment", "strict": False},
                ],
            }
        ],
        "lore_entries": [
            {
                "zh": "神国",
                "en": "Divine Kingdom",
                "topic": "realm",
                "usage_note": "Main sacred realm",
            },
            {
                "zh": "金色",
                "en": "gold",
                "topic": "color",
                "usage_note": "Standard color gloss unless compound",
                "strict": False,
            },
        ],
        "chapter_recaps": [
            {"index": 1, "recap": "Lin Fan awakened his meridian in the courtyard."},
        ],
    }


class TestProseCraftInstructions(unittest.TestCase):
    def test_filler_pruning_rule_under_zero_omission(self) -> None:
        for instr in (tr.SYSTEM_INSTRUCTION, tr.CONTINUATION_SYSTEM_INSTRUCTION):
            zero_pos = instr.find("Zero omissions")
            cadence_pos = instr.find("Natural cadence")
            self.assertNotEqual(zero_pos, -1)
            self.assertNotEqual(cadence_pos, -1)
            self.assertGreater(cadence_pos, zero_pos)
            # Immediately follows zero-omission rule (next numbered item)
            between = instr[zero_pos:cadence_pos]
            self.assertEqual(between.count("\n"), 1)

            for token in (
                "never drop sentences, plot beats, or paragraphs",
                "毕竟",
                "似乎",
                "不禁",
                "忍不住",
                "点了点头",
                "nodded",
                "耸了耸肩",
                "shrugged",
                "摇了摇头",
            ):
                self.assertIn(token, instr)

    def test_compound_word_escape_hatch_in_instructions(self) -> None:
        for instr in (tr.SYSTEM_INSTRUCTION, tr.CONTINUATION_SYSTEM_INSTRUCTION):
            self.assertIn("[reference]", instr)
            self.assertIn("白金色", instr)
            self.assertIn("platinum", instr)
            self.assertIn("金色", instr)
            self.assertIn("gold", instr)
            self.assertIn("never for preference or variety", instr)


class TestStrictFalseGlossaryEntries(unittest.TestCase):
    def test_match_bible_entries_respects_strict_flag(self) -> None:
        bible = _sample_bible()
        source_blob = "林凡与老王在神国修炼炼气和筑基，看着金色光芒。"
        matched = tr.match_bible_entries(source_blob, bible)

        char_zhs = [c["zh"] for c in matched["characters"]]
        self.assertEqual(char_zhs, ["林凡", "老王"])

        lore_zhs = [e["zh"] for e in matched["lore_entries"]]
        self.assertEqual(lore_zhs, ["神国", "金色"])

        self.assertEqual(len(matched["hierarchies"]), 1)
        tier_zhs = [t["zh"] for t in matched["hierarchies"][0]["tiers"]]
        self.assertEqual(tier_zhs, ["炼气", "筑基"])

        req = matched["required_glossary"]
        # Strict entries included
        self.assertIn(("林凡", "Lin Fan"), req)
        self.assertIn(("炼气", "Qi Condensation"), req)
        self.assertIn(("神国", "Divine Kingdom"), req)
        # strict: false entries excluded from required_glossary
        self.assertNotIn(("老王", "Old Wang"), req)
        self.assertNotIn(("筑基", "Foundation Establishment"), req)
        self.assertNotIn(("金色", "gold"), req)

    def test_strict_false_annotated_with_reference_in_prompt_and_cache(self) -> None:
        bible = _sample_bible()
        ch = {
            "index": 2,
            "title": "第二章 启程",
            "text": "林凡与老王走进神国，他正在炼气与筑基之间徘徊，手中闪烁金色光辉。",
        }
        ctx = tr.build_chapter_context(ch, bible, {1: "Previous recap."})
        prompt = tr.build_translation_prompt(ch, ctx)

        self.assertIn("- 林凡 -> Lin Fan | gender: male", prompt)
        self.assertIn("- 老王 -> Old Wang [reference] | gender: male", prompt)
        self.assertIn("1. 炼气 = Qi Condensation -> 2. 筑基 = Foundation Establishment [reference]", prompt)
        self.assertIn("- 神国 -> Divine Kingdom [realm]:", prompt)
        self.assertIn("- 金色 -> gold [reference] [color]:", prompt)

        cache_prefix = tr.build_book_cache_prefix(bible)
        self.assertIn("- 老王 -> Old Wang [reference]", cache_prefix)
        self.assertIn("2. 筑基=Foundation Establishment [reference]", cache_prefix)
        self.assertIn("- 金色 -> gold [reference] [color]", cache_prefix)

    def test_strict_false_never_triggers_hard_qa_failure(self) -> None:
        bible = _sample_bible()
        ch = {
            "index": 2,
            "title": "第二章",
            "text": "林凡和老王在神国中看到了白金色与金色光。",
        }
        ctx = tr.build_chapter_context(ch, bible, {})
        # Translation uses platinum instead of "gold" for 金色, and Elder Wang instead of Old Wang.
        # Only strict terms (林凡 -> Lin Fan, 神国 -> Divine Kingdom) are enforced.
        translated = (
            "## Chapter 2: Departure\n\n"
            "Lin Fan and Elder Wang stood inside the Divine Kingdom beneath platinum light."
        )
        issues, _wc, _ratio = tr.run_qa_checks(
            translated,
            hanzi_count=20,
            required_glossary=ctx["required_glossary"],
            raw_text=ch["text"],
            raw_title=ch["title"],
        )
        self.assertEqual(issues, [])


class TestLookaheadContext(unittest.TestCase):
    def test_extract_lookahead_preview_normalization_and_limits(self) -> None:
        self.assertIsNone(tr.extract_lookahead_preview(None))
        self.assertIsNone(tr.extract_lookahead_preview({}))
        self.assertIsNone(tr.extract_lookahead_preview({"text": "   \n\t  "}))
        self.assertIsNone(tr.extract_lookahead_preview({"text": "Hello"}, max_chars=0))

        ch = {"index": 3, "text": "\n\n  第一段   内容在这里。\n\n  第二段接着发生。  "}
        preview = tr.extract_lookahead_preview(ch, max_chars=16)
        self.assertIsNotNone(preview)
        assert preview is not None
        self.assertEqual(preview, "第一段 内容在这里。 第二段接着")
        self.assertLessEqual(len(preview), 16)

    def test_build_chapter_context_and_prompt_render_lookahead(self) -> None:
        bible = _sample_bible()
        ch = {"index": 2, "title": "第二章", "text": "林凡推开门。"}
        next_ch = {"index": 3, "title": "第三章", "text": "门后是一片漆黑的森林。"}
        preview = tr.extract_lookahead_preview(next_ch)

        ctx_with = tr.build_chapter_context(
            ch, bible, {1: "Recap 1"}, next_chapter_preview=preview
        )
        self.assertEqual(ctx_with["next_chapter_preview"], "门后是一片漆黑的森林。")
        prompt_with = tr.build_translation_prompt(ch, ctx_with)
        self.assertIn("=== NEXT CHAPTER OPENING (READ-ONLY CONTEXT — DO NOT TRANSLATE) ===", prompt_with)
        self.assertIn("门后是一片漆黑的森林。", prompt_with)
        self.assertIn("do NOT translate or summarize", prompt_with)

        ctx_without = tr.build_chapter_context(ch, bible, {1: "Recap 1"})
        self.assertIsNone(ctx_without["next_chapter_preview"])
        prompt_without = tr.build_translation_prompt(ch, ctx_without)
        self.assertNotIn("NEXT CHAPTER OPENING", prompt_without)

    def test_translate_chapter_wires_next_chapter_by_index(self) -> None:
        bible = _sample_bible()
        ch1 = {"index": 1, "title": "第一章", "text": "林凡来到神国。", "hanzi_count": 7}
        ch2 = {"index": 2, "title": "第二章", "text": "林凡继续前行，夜色渐深。", "hanzi_count": 11}
        seen_prompts: list[str] = []

        def fake_call(prompt, _level, **_kwargs):
            seen_prompts.append(prompt)
            return "## Chapter 1: Arrival\n\nLin Fan arrived at the Divine Kingdom.", (10, 12, 0, 0, 0)

        with patch.object(tr, "_call_translation_model", side_effect=fake_call):
            res = tr.translate_chapter(
                ch1,
                bible,
                {},
                max_retries=1,
                next_chapter_by_index={1: ch2},
            )
        self.assertEqual(res["qa_status"], "passed_first_try")
        self.assertEqual(len(seen_prompts), 1)
        self.assertIn("NEXT CHAPTER OPENING (READ-ONLY CONTEXT — DO NOT TRANSLATE)", seen_prompts[0])
        self.assertIn("林凡继续前行，夜色渐深。", seen_prompts[0])

    def test_translate_chapter_chunked_uses_next_chunk_then_next_chapter(self) -> None:
        bible = _sample_bible()
        p1 = "第一部分开头。" + ("林凡修炼。" * 6)
        p2 = "第二部分开头。" + ("神国威严。" * 6)
        p3 = "第三部分开头。" + ("林凡破境。" * 6)
        mega_ch = {
            "index": 1,
            "title": "第一章",
            "text": f"{p1}\n\n{p2}\n\n{p3}",
            "hanzi_count": 150,
        }
        next_ch = {"index": 2, "title": "第二章", "text": "下一章开篇的预告文字。"}
        ctx = tr.build_chapter_context(mega_ch, bible, {})
        seen_prompts: list[str] = []

        def fake_call(prompt, _level, **_kwargs):
            seen_prompts.append(prompt)
            if len(seen_prompts) == 1:
                return "## Chapter 1: Mega\n\nLin Fan cultivated.", (10, 10, 0, 0, 0)
            if len(seen_prompts) == 2:
                return "The Divine Kingdom stood majestic.", (10, 10, 0, 0, 0)
            return "Lin Fan broke through.", (10, 10, 0, 0, 0)

        with patch.object(tr, "_call_translation_model", side_effect=fake_call):
            stitched, _toks, _fb = tr.translate_chapter_chunked(
                chapter=mega_ch,
                context=ctx,
                model=tr.MODEL,
                thinking_level=tr.types.ThinkingLevel.LOW,
                target_hanzi=45,
                min_chunks=3,
                bible=bible,
                next_chapter_by_index={1: next_ch},
            )

        self.assertIn("## Chapter 1: Mega", stitched)
        self.assertEqual(len(seen_prompts), 3)
        # Chunk 1 sees Chunk 2 opening, NOT next chapter
        self.assertIn("第二部分开头。", seen_prompts[0])
        self.assertNotIn("下一章开篇的预告文字。", seen_prompts[0])
        # Chunk 2 sees Chunk 3 opening, NOT next chapter
        self.assertIn("第三部分开头。", seen_prompts[1])
        self.assertNotIn("下一章开篇的预告文字。", seen_prompts[1])
        # Chunk 3 (final chunk) sees next chapter opening
        self.assertIn("下一章开篇的预告文字。", seen_prompts[2])

    def test_batch_builders_and_lookahead_cli_flag(self) -> None:
        bible = _sample_bible()
        ch1 = {"index": 1, "title": "第一章", "text": "林凡踏入神国。"}
        ch2 = {"index": 2, "title": "第二章", "text": "黎明将至，林凡睁开双眼。"}
        next_map = tr.build_next_chapter_map([ch1, ch2])
        self.assertEqual(list(next_map.keys()), [1])

        gem_entries = tr.build_batch_jsonl_entries(
            [ch1, ch2], bible, {}, next_chapter_by_index=next_map
        )
        gem_p1 = gem_entries[0]["request"]["contents"][0]["parts"][0]["text"]
        gem_p2 = gem_entries[1]["request"]["contents"][0]["parts"][0]["text"]
        self.assertIn("黎明将至，林凡睁开双眼。", gem_p1)
        self.assertNotIn("NEXT CHAPTER OPENING", gem_p2)

        ant_reqs = tr.build_anthropic_batch_requests(
            [ch1, ch2],
            bible,
            {},
            model="claude-sonnet-5-5",
            next_chapter_by_index=next_map,
            prompt_cache=False,
        )
        ant_p1 = ant_reqs[0]["params"]["messages"][0]["content"]
        ant_p2 = ant_reqs[1]["params"]["messages"][0]["content"]
        self.assertIn("黎明将至，林凡睁开双眼。", ant_p1)
        self.assertNotIn("NEXT CHAPTER OPENING", ant_p2)

        parser = tr.build_parser()
        self.assertTrue(parser.parse_args([]).lookahead)
        self.assertFalse(parser.parse_args(["--no-lookahead"]).lookahead)
        self.assertTrue(parser.parse_args(["--lookahead"]).lookahead)

    def test_main_wires_no_lookahead_flag(self) -> None:
        bible = _sample_bible()
        chapters = [
            {"index": 1, "title": "第一章", "text": "林凡进入神国。", "hanzi_count": 7},
            {"index": 2, "title": "第二章", "text": "这是第二章预告。", "hanzi_count": 8},
        ]
        seen_lookahead_args: list[object] = []

        def fake_translate(chapter, _bible, _recaps, _max_retries, *_args, **kwargs):
            seen_lookahead_args.append((int(chapter["index"]), kwargs.get("next_chapter_by_index")))
            return {
                "index": int(chapter["index"]),
                "source_title": chapter["title"],
                "hanzi_count": chapter["hanzi_count"],
                "english_word_count": 10,
                "completeness_ratio": 1.2,
                "qa_status": "passed_first_try",
                "initial_qa_issues": [],
                "qa_issues": [],
                "retries": 0,
                "matched_context": {},
                "tokens": {"input": 10, "output": 10, "thought": 0},
                "translation": f"## Chapter {chapter['index']}: Ok\n\nLin Fan entered the Divine Kingdom.",
            }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ch_path = tmp_dir / "chapters.json"
            b_path = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"
            ch_path.write_text(json.dumps(chapters, ensure_ascii=False), encoding="utf-8")
            b_path.write_text(json.dumps(bible, ensure_ascii=False), encoding="utf-8")

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr, "translate_chapter", side_effect=fake_translate),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc1 = tr.main([
                    "--chapters", str(ch_path),
                    "--bible", str(b_path),
                    "--out-md", str(out_md),
                    "--out-json", str(out_json),
                    "--no-resume",
                ])
                self.assertEqual(rc1, 0)
                self.assertTrue(all(nb is not None and 1 in nb for _idx, nb in seen_lookahead_args))

                seen_lookahead_args.clear()
                rc2 = tr.main([
                    "--chapters", str(ch_path),
                    "--bible", str(b_path),
                    "--out-md", str(out_md),
                    "--out-json", str(out_json),
                    "--no-resume",
                    "--no-lookahead",
                ])
                self.assertEqual(rc2, 0)
                self.assertTrue(all(nb is None for _idx, nb in seen_lookahead_args))


class TestPromptInspectorAndCliDump(unittest.TestCase):
    def test_build_chapter_prompt_preview(self) -> None:
        bible = _sample_bible()
        ch2 = {"index": 2, "title": "第二章 进发", "text": "林凡与老王在神国中炼气，岂有此理！"}
        ch3 = {"index": 3, "title": "第三章", "text": "风声骤起，林凡拔剑。"}
        preview = tr.build_chapter_prompt_preview(
            ch2,
            bible,
            {1: "Lin Fan woke up."},
            next_chapter=ch3,
            calques={"岂有此理": 'render naturally like "outrageous!"'},
            scout_notes=[{"term_zh": "神国", "suggested_en": "Divine Kingdom", "explanation": "Lore"}],
        )
        self.assertEqual(preview["system_instruction"], tr.SYSTEM_INSTRUCTION)
        self.assertIn("=== PREVIOUS CHAPTER RECAP (Chapter 1) ===", preview["user_prompt"])
        self.assertIn("=== NEXT CHAPTER OPENING (READ-ONLY CONTEXT — DO NOT TRANSLATE) ===", preview["user_prompt"])
        self.assertIn("风声骤起，林凡拔剑。", preview["user_prompt"])
        stats = preview["stats"]
        self.assertEqual(stats["characters"], 2)
        self.assertEqual(stats["hierarchies"], 1)
        self.assertEqual(stats["lore_entries"], 1)
        self.assertEqual(stats["calques"], 1)
        self.assertEqual(stats["scout_notes"], 1)
        self.assertTrue(stats["has_prev_recap"])
        self.assertTrue(stats["has_next_lookahead"])
        self.assertGreater(stats["approx_tokens"], 0)

    def test_cli_dump_prompt_zero_api_keys_and_zero_calls(self) -> None:
        bible = _sample_bible()
        chapters = [
            {"index": 1, "title": "第一章", "text": "林凡修炼。", "hanzi_count": 5},
            {"index": 2, "title": "第二章", "text": "林凡进入神国。", "hanzi_count": 7},
            {"index": 3, "title": "第三章", "text": "这是第三章开篇。", "hanzi_count": 8},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ch_path = tmp_dir / "chapters.json"
            b_path = tmp_dir / "story_bible.json"
            out_json = tmp_dir / "translated.json"
            ch_path.write_text(json.dumps(chapters, ensure_ascii=False), encoding="utf-8")
            b_path.write_text(json.dumps(bible, ensure_ascii=False), encoding="utf-8")

            stdout_buf = io.StringIO()
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(tr, "call_gemini_with_backoff", side_effect=AssertionError("Must not call API")),
                patch.object(tr, "translate_chapter", side_effect=AssertionError("Must not translate")),
                contextlib.redirect_stdout(stdout_buf),
            ):
                rc = tr.main([
                    "--chapters", str(ch_path),
                    "--bible", str(b_path),
                    "--out-json", str(out_json),
                    "--dump-prompt", "2",
                ])
            self.assertEqual(rc, 0)
            out = stdout_buf.getvalue()
            self.assertIn("=== SYSTEM INSTRUCTION ===", out)
            self.assertIn("=== USER PROMPT ===", out)
            self.assertIn("Natural cadence", out)
            self.assertIn("林凡进入神国。", out)
            self.assertIn("这是第三章开篇。", out)

            # Respects --no-lookahead
            stdout_no_lh = io.StringIO()
            with (
                patch.dict(os.environ, {}, clear=True),
                contextlib.redirect_stdout(stdout_no_lh),
            ):
                rc_no_lh = tr.main([
                    "--chapters", str(ch_path),
                    "--bible", str(b_path),
                    "--out-json", str(out_json),
                    "--no-lookahead",
                    "--dump-prompt", "2",
                ])
            self.assertEqual(rc_no_lh, 0)
            self.assertNotIn("这是第三章开篇。", stdout_no_lh.getvalue())

            # Missing chapter index exits 1 cleanly
            err_buf = io.StringIO()
            with (
                patch.dict(os.environ, {}, clear=True),
                contextlib.redirect_stderr(err_buf),
            ):
                rc_missing = tr.main([
                    "--chapters", str(ch_path),
                    "--bible", str(b_path),
                    "--out-json", str(out_json),
                    "--dump-prompt", "99",
                ])
            self.assertEqual(rc_missing, 1)
            self.assertIn("Chapter index 99 not found", err_buf.getvalue())


class TestOpenRouterCompatibilityHooks(unittest.TestCase):
    def test_openrouter_in_scout_and_escalation_providers(self) -> None:
        self.assertIn("openrouter", tr.SCOUT_PROVIDERS)
        self.assertIn("openrouter", tr.ESCALATION_PROVIDERS)
        parser = tr.build_parser()
        args = parser.parse_args([
            "--scout-provider", "openrouter",
            "--escalation-provider", "openrouter",
        ])
        self.assertEqual(args.scout_provider, "openrouter")
        self.assertEqual(args.escalation_provider, "openrouter")

    def test_openrouter_cost_fallback_and_estimator_hook(self) -> None:
        toks = {"input": 1_000_000, "output": 1_000_000, "thought": 500_000}

        # Fallback pricing: $0.50/M input + $1.50/M (output + thought) = 0.50 + 2.25 = 2.75
        with patch.object(llm, "estimate_openrouter_cost", None, create=True):
            unit_cost = tr._compute_provider_tokens_cost(toks, "openrouter", "some/model")
            self.assertAlmostEqual(unit_cost, 2.75, places=6)
            total_cost = tr._compute_cost_usd(
                [{"tokens": toks}], provider="openrouter", model="some/model"
            )
            self.assertAlmostEqual(total_cost, 2.75, places=6)

        # Custom estimator hook on llm_client
        seen_calls: list[tuple[str | None, dict]] = []

        def fake_estimator(model, usage):
            seen_calls.append((model, usage))
            return 0.42

        with patch.object(llm, "estimate_openrouter_cost", side_effect=fake_estimator, create=True):
            hook_unit = tr._compute_provider_tokens_cost(
                toks, "openrouter", "anthropic/claude-haiku-4.5"
            )
            self.assertAlmostEqual(hook_unit, 0.42, places=6)
            hook_total = tr._compute_cost_usd(
                [{"tokens": toks}],
                provider="openrouter",
                model="anthropic/claude-haiku-4.5",
            )
            self.assertAlmostEqual(hook_total, 0.42, places=6)
            self.assertEqual(len(seen_calls), 2)
            self.assertEqual(seen_calls[0][0], "anthropic/claude-haiku-4.5")
            self.assertEqual(seen_calls[0][1]["input"], 1_000_000)


class TestPercentageLookahead(unittest.TestCase):
    def test_percentage_scaling_floor_ceiling_and_zero_disable(self) -> None:
        # Short chapter (~500 chars) -> 10% is 50 chars, raised to 120-char floor
        short_ch = {"index": 2, "text": "他推开石门。" * 100}  # 600 chars
        short_prev = tr.extract_lookahead_preview(short_ch, lookahead_pct=10.0)
        self.assertIsNotNone(short_prev)
        assert short_prev is not None
        self.assertGreaterEqual(len(short_prev), 100)
        self.assertLessEqual(len(short_prev), 120)

        # Standard chapter (~3,200 chars) -> 10% ~ 320 chars
        std_ch = {"index": 2, "text": "风吹过青石阶。" * 450}  # 3,150 chars
        std_prev = tr.extract_lookahead_preview(std_ch, lookahead_pct=10.0)
        self.assertIsNotNone(std_prev)
        assert std_prev is not None
        self.assertGreaterEqual(len(std_prev), 250)
        self.assertLessEqual(len(std_prev), 320)

        # Long chapter (~8,000 chars) -> 10% ~ 800 chars
        long_ch = {"index": 2, "text": "长夜漫漫，星光微弱。" * 800}  # 8,000 chars
        long_prev = tr.extract_lookahead_preview(long_ch, lookahead_pct=10.0)
        self.assertIsNotNone(long_prev)
        assert long_prev is not None
        self.assertGreaterEqual(len(long_prev), 700)
        self.assertLessEqual(len(long_prev), 800)

        # Huge chapter (~30,000 chars) -> 10% is 3,000, capped at 2,000 chars
        huge_ch = {"index": 2, "text": "剑气纵横三万里。" * 3750}  # 30,000 chars
        huge_prev = tr.extract_lookahead_preview(huge_ch, lookahead_pct=10.0)
        self.assertIsNotNone(huge_prev)
        assert huge_prev is not None
        self.assertLessEqual(len(huge_prev), tr.LOOKAHEAD_MAX_CHARS)
        self.assertGreaterEqual(len(huge_prev), 1800)

        # 0% disables lookahead completely
        self.assertIsNone(tr.extract_lookahead_preview(long_ch, lookahead_pct=0.0))

    def test_clean_sentence_and_paragraph_boundary_snapping(self) -> None:
        # English prose should snap cleanly at sentence/word boundaries without cutting mid-word
        sentences = [
            "The ancient gate creaked open into the misty courtyard.",
            "Lanterns swayed gently along the weathered stone corridor.",
            "Every disciple bowed before the silent grandmaster.",
            "Shadows stretched across the frostbitten tiles below.",
        ]
        # Build ~1,600 chars so 15% budget is ~240 chars (falls inside later sentences)
        en_text = (" ".join(sentences) + "\n\n") * 7
        prev = tr.extract_lookahead_preview({"text": en_text}, lookahead_pct=15.0)
        self.assertIsNotNone(prev)
        assert prev is not None
        # Should end cleanly on a sentence boundary or complete word (not 'corri' or 'disci')
        self.assertTrue(
            prev.endswith((".", "!", "?", "corridor.", "courtyard.")) or not prev[-1].isalpha() or " " in prev
        )
        self.assertTrue(prev.endswith((".", "!", "?")))

    def test_cli_lookahead_pct_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            ch_path = tmp / "chapters.json"
            b_path = tmp / "bible.json"
            out_json = tmp / "translated.json"
            long_body = "这是第三章开篇内容。" * 400  # 3,600 chars
            chapters = [
                {"index": 1, "title": "第1章", "text": "林凡进入神国。"},
                {"index": 2, "title": "第2章", "text": long_body},
            ]
            bible = {
                "world_profile": {"genre": "Xianxia", "tone": "Crisp", "naming_rules": "Pinyin"},
                "characters": [],
                "hierarchies": [],
                "lore_entries": [],
                "chapter_recaps": [],
            }
            ch_path.write_text(json.dumps(chapters, ensure_ascii=False), encoding="utf-8")
            b_path.write_text(json.dumps(bible, ensure_ascii=False), encoding="utf-8")

            # --lookahead-pct 20 produces a larger preview than --lookahead-pct 5
            out_20 = io.StringIO()
            out_5 = io.StringIO()
            with patch.dict(os.environ, {}, clear=True):
                with contextlib.redirect_stdout(out_20):
                    rc20 = tr.main([
                        "--chapters", str(ch_path),
                        "--bible", str(b_path),
                        "--out-json", str(out_json),
                        "--lookahead-pct", "20",
                        "--dump-prompt", "1",
                    ])
                with contextlib.redirect_stdout(out_5):
                    rc5 = tr.main([
                        "--chapters", str(ch_path),
                        "--bible", str(b_path),
                        "--out-json", str(out_json),
                        "--lookahead-pct", "5",
                        "--dump-prompt", "1",
                    ])
            self.assertEqual(rc20, 0)
            self.assertEqual(rc5, 0)
            self.assertGreater(len(out_20.getvalue()), len(out_5.getvalue()))

            # --lookahead-pct 0 disables lookahead
            out_0 = io.StringIO()
            with patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(out_0):
                rc0 = tr.main([
                    "--chapters", str(ch_path),
                    "--bible", str(b_path),
                    "--out-json", str(out_json),
                    "--lookahead-pct", "0",
                    "--dump-prompt", "1",
                ])
            self.assertEqual(rc0, 0)
            self.assertNotIn("NEXT CHAPTER OPENING", out_0.getvalue())

            # Out-of-range --lookahead-pct 50 exits 1
            err_bad = io.StringIO()
            with patch.dict(os.environ, {}, clear=True), contextlib.redirect_stderr(err_bad):
                rc_bad = tr.main([
                    "--chapters", str(ch_path),
                    "--bible", str(b_path),
                    "--out-json", str(out_json),
                    "--lookahead-pct", "50",
                    "--dump-prompt", "1",
                ])
            self.assertEqual(rc_bad, 1)
            self.assertIn("--lookahead-pct", err_bad.getvalue())


if __name__ == "__main__":
    unittest.main()
