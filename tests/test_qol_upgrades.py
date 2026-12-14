"""Tests for DeepSeek timeouts/retries, live repair progress, Hanzi overrides, and frontend QoL hooks."""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

audit_mod = importlib.import_module("05_audit")
factory_mod = importlib.import_module("06_factory")
translate_mod = importlib.import_module("03_translate")
import llm_client  # noqa: E402
from server import reader_api  # noqa: E402
from server.app import LoreLockServer  # noqa: E402
from server.jobs import JobRecord  # noqa: E402


class TestQolUpgrades(unittest.TestCase):
    """Verify timeout/retry, progress streaming, wordplay overrides, and UI QoL hooks."""

    def test_resolve_openai_timeout_and_get_openai_client(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LORELOCK_OPENAI_TIMEOUT_SECONDS", None)
            ds_t = llm_client.resolve_openai_timeout("deepseek")
            loc_t = llm_client.resolve_openai_timeout("local")
            ds_read = getattr(ds_t, "read", ds_t)
            ds_conn = getattr(ds_t, "connect", ds_t)
            loc_read = getattr(loc_t, "read", loc_t)
            self.assertEqual(float(ds_read), llm_client.DEEPSEEK_REQUEST_TIMEOUT_SECONDS)
            if llm_client.httpx is not None:
                self.assertEqual(float(ds_conn), llm_client.OPENAI_CONNECT_TIMEOUT_SECONDS)
            else:
                self.assertEqual(float(ds_t), llm_client.DEEPSEEK_REQUEST_TIMEOUT_SECONDS)
            self.assertEqual(float(loc_read), llm_client.LOCAL_REQUEST_TIMEOUT_SECONDS)

        with mock.patch.dict(
            os.environ, {"LORELOCK_OPENAI_TIMEOUT_SECONDS": "42"}, clear=False
        ):
            ov_t = llm_client.resolve_openai_timeout("deepseek")
            self.assertEqual(float(getattr(ov_t, "read", ov_t)), 42.0)

        with mock.patch.object(
            llm_client, "OpenAI", return_value=mock.Mock()
        ) as openai_cls, mock.patch.object(
            llm_client._thread_local, "openai_clients", {}, create=True
        ), mock.patch.dict(
            os.environ, {"DEEPSEEK_API_KEY": "sk-test-placeholder"}, clear=False
        ):
            llm_client.get_openai_client("deepseek")
            openai_cls.assert_called_once()
            _, kwargs = openai_cls.call_args
            self.assertEqual(kwargs["max_retries"], llm_client.OPENAI_SDK_MAX_RETRIES)
            self.assertEqual(
                float(getattr(kwargs["timeout"], "read", kwargs["timeout"])),
                llm_client.DEEPSEEK_REQUEST_TIMEOUT_SECONDS,
            )

    def test_create_chat_completion_with_backoff_logs_retries(self) -> None:
        fake_client = mock.Mock()
        fake_resp = object()
        fake_client.chat.completions.create.side_effect = [
            TimeoutError("socket timed out"),
            fake_resp,
        ]
        buf = io.StringIO()
        with mock.patch.object(llm_client.time, "sleep") as sleep_mock, contextlib.redirect_stdout(
            buf
        ):
            out = llm_client._create_chat_completion_with_backoff(
                fake_client, model="deepseek-flash", messages=[]
            )
        self.assertIs(out, fake_resp)
        sleep_mock.assert_called_once()
        self.assertIn("[API Retry 1/", buf.getvalue())
        self.assertIn("TimeoutError", buf.getvalue())
        self.assertIn("deepseek-flash", buf.getvalue())

    def test_wordplay_puzzle_rule_only_on_leftover_char_feedback(self) -> None:
        chapter = {"index": 12, "title": "第12章 字谜", "text": "他说士字和仕字。"}
        ctx = {
            "world_profile": {
                "genre": "Suspense",
                "tone": "tense",
                "naming_rules": "pinyin",
            },
            "prev_recap": "",
            "characters": [],
            "hierarchies": [],
            "lore_entries": [],
        }

        normal_prompt = translate_mod.build_translation_prompt(chapter, ctx, qa_feedback=None)
        self.assertNotIn("WORDPLAY / CHARACTER PUZZLE RULE", normal_prompt)

        other_retry_prompt = translate_mod.build_translation_prompt(
            chapter, ctx, qa_feedback=["Truncated ending detected"]
        )
        self.assertNotIn("WORDPLAY / CHARACTER PUZZLE RULE", other_retry_prompt)

        hanzi_retry_prompt = translate_mod.build_translation_prompt(
            chapter,
            ctx,
            qa_feedback=["Leftover Hanzi detected (2 chars, e.g. '士仕')"],
        )
        self.assertIn("WORDPLAY / CHARACTER PUZZLE RULE", hanzi_retry_prompt)

        surgery_prompt = translate_mod.build_paragraph_surgery_prompt(
            chapter,
            ctx,
            ["## Chapter 12: Puzzle", "He pointed at 士 and 仕."],
            [1],
            ["他说士字和仕字。"],
            ["Leftover Hanzi detected (2 chars, e.g. '士仕')"],
        )
        self.assertIn("WORDPLAY / CHARACTER PUZZLE RULE", surgery_prompt)

    def test_run_stage_subprocess_streams_progress_and_writes_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "factory.log"
            cmd = [
                sys.executable,
                "-c",
                (
                    "import sys\n"
                    "print('[Repair Critical] Sanitized 0 chapter(s); re-translating 2 critical chapter(s)...', flush=True)\n"
                    "print('[Progress 1/2] Chapter 10: passed_first_try (retries=0, words=500, issues=0)', flush=True)\n"
                ),
            ]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc, output = factory_mod.run_stage_subprocess(cmd, log_path, "REPAIR")
            self.assertEqual(rc, 0)
            self.assertIn("[Progress 1/2] Chapter 10:", output)
            self.assertIn("[Progress 1/2] Chapter 10:", buf.getvalue())
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("=== STAGE REPAIR ===", log_text)
            self.assertIn("[Progress 1/2] Chapter 10:", log_text)
            self.assertIn("=== STAGE REPAIR EXIT=0 ===", log_text)

    def test_hanzi_wordplay_override_api_and_repair_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "work"
            book_dir = work_dir / "wordplay_book"
            book_dir.mkdir(parents=True, exist_ok=True)
            (root / "raw" / "wordplay_book").mkdir(parents=True, exist_ok=True)
            (root / "library").mkdir(parents=True, exist_ok=True)
            (root / "catalog.json").write_text(
                json.dumps(
                    [
                        {
                            "slug": "wordplay_book",
                            "zh_title": "字谜之书",
                            "en_title": "Book of Puzzles",
                            "author": "Tester",
                            "genre": "Suspense",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            raw_chapters = [
                {"index": 1, "title": "第一章", "text": "他说出一个士字。"},
            ]
            tr_doc = {
                "metadata": {"total_chapters": 1, "qa_summary": {"passed_first_try": 0, "auto_healed": 0, "flagged": 1}},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第一章",
                        "hanzi_count": 8,
                        "english_word_count": 10,
                        "completeness_ratio": 1.25,
                        "qa_status": "flagged",
                        "qa_issues": ["Leftover Hanzi detected (1 chars, e.g. '士')"],
                        "translation": "## Chapter 1: Puzzle\n\nHe traced the character 士 in the dust carefully.",
                    }
                ],
            }
            (book_dir / "chapters.json").write_text(json.dumps(raw_chapters), encoding="utf-8")
            (book_dir / "translated.json").write_text(json.dumps(tr_doc, ensure_ascii=False), encoding="utf-8")
            (book_dir / "story_bible.json").write_text("{}", encoding="utf-8")
            (work_dir / "factory_state.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "books": {
                            "wordplay_book": {
                                "status": "FAILED",
                                "error": "AUDIT failed (exit=1)",
                                "audit": {"status": "FAIL", "critical_issues": 1},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            server = LoreLockServer(root_dir=root, host="127.0.0.1", port=0)
            server.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                base = f"http://127.0.0.1:{server.port}"
                with opener.open(f"{base}/api/books/wordplay_book/audit") as resp:
                    initial = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(initial["report"]["has_critical"])
                self.assertEqual(len(initial["report"]["hanzi_leak_chapters"]), 1)

                req = urllib.request.Request(
                    f"{base}/api/books/wordplay_book/audit/overrides",
                    data=json.dumps(
                        {"chapter_index": 1, "accepted": True, "reason": "wordplay"}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req) as resp:
                    accepted_res = json.loads(resp.read().decode("utf-8"))

                self.assertTrue(accepted_res["ok"])
                self.assertFalse(accepted_res["report"]["has_critical"])
                self.assertEqual(accepted_res["report"]["hanzi_leak_chapters"], [])
                self.assertEqual(len(accepted_res["report"]["accepted_hanzi_chapters"]), 1)
                self.assertEqual(accepted_res["overrides"]["accepted_hanzi_chapters"], [1])

                state_after = json.loads((work_dir / "factory_state.json").read_text(encoding="utf-8"))
                self.assertEqual(state_after["books"]["wordplay_book"]["status"], "COMPLETED")
                self.assertEqual(state_after["books"]["wordplay_book"]["audit"]["status"], "PASS")
                self.assertEqual(translate_mod._load_accepted_hanzi_overrides(book_dir), {1})

                # Undo override -> audit returns to FAIL
                undo_req = urllib.request.Request(
                    f"{base}/api/books/wordplay_book/audit/overrides",
                    data=json.dumps({"chapter_index": 1, "accepted": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(undo_req) as resp:
                    undo_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(undo_res["report"]["has_critical"])
                self.assertEqual(len(undo_res["report"]["hanzi_leak_chapters"]), 1)
                self.assertEqual(undo_res["report"]["accepted_hanzi_chapters"], [])
            finally:
                server.shutdown()
                server.server_close()

    def test_frontend_qol_hooks_present(self) -> None:
        jobs_js = (_REPO_ROOT / "web" / "js" / "views" / "jobs.js").read_text(encoding="utf-8")
        audit_js = (_REPO_ROOT / "web" / "js" / "views" / "audit.js").read_text(encoding="utf-8")
        dash_js = (_REPO_ROOT / "web" / "js" / "views" / "dashboard.js").read_text(encoding="utf-8")
        app_js = (_REPO_ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        simple_js = (_REPO_ROOT / "web" / "js" / "views" / "simple.js").read_text(encoding="utf-8")
        translate_js = (_REPO_ROOT / "web" / "js" / "views" / "translate.js").read_text(encoding="utf-8")
        bible_js = (_REPO_ROOT / "web" / "js" / "views" / "bible.js").read_text(encoding="utf-8")
        reader_js = (_REPO_ROOT / "web" / "js" / "views" / "reader.js").read_text(encoding="utf-8")
        settings_js = (_REPO_ROOT / "web" / "js" / "views" / "settings.js").read_text(encoding="utf-8")

        self.assertIn("parseJobProgress", jobs_js)
        self.assertIn("classifyLogLineColor", jobs_js)
        self.assertIn("jobs-progress-wrap", jobs_js)
        self.assertIn("computeRepairEstimate", audit_js)
        self.assertIn("data-accept-hanzi", audit_js)
        self.assertIn("data-undo-hanzi", audit_js)
        self.assertIn("data-expand-cat", audit_js)
        self.assertIn("Confirm Batch Repair", audit_js)
        self.assertIn("/audit/overrides", audit_js)
        self.assertIn("lorelock:job-finished", audit_js)
        self.assertIn("dash-repair-all-failed-btn", dash_js)
        self.assertIn("Confirm Batch Repair", dash_js)
        self.assertIn("dash-sort-select", dash_js)
        self.assertIn("dash-dropzone-toggle", dash_js)
        self.assertIn("repair_batch", dash_js)
        self.assertIn("beforeunload", app_js)
        self.assertIn("lorelock:job-finished", app_js)
        self.assertIn("server-status-pill", app_js)
        self.assertIn("lorelock.simple.ch.", simple_js)
        self.assertIn("sm-sort-select", simple_js)
        self.assertIn("replaceState", translate_js)
        self.assertIn("saveWorldProfile", bible_js)
        self.assertIn("reader-focus-btn", reader_js)
        self.assertIn("reader-bottom-next-btn", reader_js)
        self.assertIn("data-settings-tab", settings_js)
        self.assertIn("data-dash-delete", dash_js)
        self.assertIn("isBookFailing", dash_js)
        self.assertIn("data-card-delete", simple_js)
        self.assertIn("chunkDone", jobs_js)
        self.assertIn("Repair Surgery", jobs_js)
        self.assertIn("[Chunk", jobs_js)
        self.assertNotIn("audit-book-select", audit_js)
        self.assertIn('parsed.params?.tab === "audit"', app_js)
        self.assertIn("data-accept-override", audit_js)
        self.assertIn("acceptedTruncatedChapters", audit_js)
        self.assertIn("How to check:", audit_js)


class TestSmartRepairSurgeryAndChunkProgress(unittest.TestCase):
    """Verify fast in-place Hanzi surgery on mega-chapters and [Chunk X/Y] progress logging."""

    @staticmethod
    def _make_mega_chapter_and_record() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        raw_paragraphs = [
            f"第{i + 1}段，" + ("这是一段很长的中文小说正文测试段落，包含足够多的汉字用来触发章节分块限制并保持段落一一对应。" * 12)
            for i in range(20)
        ]
        raw_text = "\n\n".join(raw_paragraphs)
        hanzi_count = len(raw_text.replace("\n", ""))
        chapter = {
            "index": 1001,
            "title": "第1001章 终局",
            "text": raw_text,
            "source_char_count": hanzi_count,
        }

        en_para = (
            "The mist rolled across the silent courtyard as the lanterns flickered against the night wind, "
            "and everyone waited quietly for the bell to toll at midnight without uttering a single word. "
            * 18
        ).strip()
        en_paragraphs = [f"Passage {i + 1}: {en_para}" for i in range(20)]
        en_paragraphs[9] = '"How do you know it is made up?" "What if it\'s真的? What if it\'s true?"'
        translation = "## Chapter 1001: The Finale\n\n" + "\n\n".join(en_paragraphs)

        existing_rec = {
            "index": 1001,
            "source_title": "第1001章 终局",
            "translation": translation,
            "qa_status": "flagged",
            "retries": 1,
            "tokens": {"input": 1000, "output": 500, "thought": 0},
        }
        bible: dict[str, Any] = {
            "world_profile": {
                "genre": "Horror",
                "tone": "tense",
                "naming_rules": "pinyin",
            },
            "characters": [],
            "power_hierarchies": [],
            "lore_entries": [],
        }
        return chapter, existing_rec, bible

    def test_repair_critical_hanzi_surgery_fixes_mega_chapter_in_place(self) -> None:
        chapter, existing_rec, bible = self._make_mega_chapter_and_record()
        # Paragraph 0 is the "## Chapter 1001" heading; body paragraphs are 1..20, so en_paragraphs[9] is block 10
        fake_calls: list[str] = []

        def fake_invoke(prompt: str, *args: Any, **kwargs: Any):
            fake_calls.append(prompt)
            return (
                '[PARAGRAPH 10]\n"How do you know it is made up?" "What if it\'s real? What if it\'s true?"',
                (120, 40, 0, 0, 0),
            )

        with mock.patch.object(translate_mod, "_invoke_translation_model", side_effect=fake_invoke):
            repaired = translate_mod.attempt_repair_critical_hanzi_surgery(
                chapter=chapter,
                existing_record=existing_rec,
                defects=["Leftover Hanzi detected (2 chars, e.g. '真的')"],
                bible=bible,
                recap_by_index={},
                heal_model="deepseek-flash",
                provider="deepseek",
            )

        self.assertIsNotNone(repaired)
        assert repaired is not None
        self.assertEqual(len(fake_calls), 1)
        self.assertIn("[PARAGRAPH 10]", fake_calls[0])
        self.assertNotIn("真的", repaired["translation"])
        self.assertIn("What if it's real?", repaired["translation"])
        self.assertEqual(repaired["tokens"]["input"], 1120)
        self.assertEqual(repaired["tokens"]["output"], 540)
        self.assertEqual(repaired["retries"], 2)
        self.assertEqual(repaired["qa_status"], "auto_healed")
        self.assertEqual(repaired["qa_issues"], [])

    def test_repair_critical_hanzi_surgery_skips_non_hanzi_and_failed_surgery(self) -> None:
        chapter, existing_rec, bible = self._make_mega_chapter_and_record()

        with mock.patch.object(translate_mod, "_invoke_translation_model") as invoke_mock:
            res_non_hanzi = translate_mod.attempt_repair_critical_hanzi_surgery(
                chapter=chapter,
                existing_record=existing_rec,
                defects=["Truncated ending detected"],
                bible=bible,
                recap_by_index={},
                heal_model="deepseek-flash",
                provider="deepseek",
            )
            self.assertIsNone(res_non_hanzi)
            invoke_mock.assert_not_called()

        # If model fails to remove the leftover Hanzi, return None so caller falls back to full re-translation
        with mock.patch.object(
            translate_mod,
            "_invoke_translation_model",
            return_value=('[PARAGRAPH 10]\nStill has 真的 inside.', (50, 20, 0, 0, 0)),
        ):
            res_failed = translate_mod.attempt_repair_critical_hanzi_surgery(
                chapter=chapter,
                existing_record=existing_rec,
                defects=["Leftover Hanzi detected (2 chars, e.g. '真的')"],
                bible=bible,
                recap_by_index={},
                heal_model="deepseek-flash",
                provider="deepseek",
            )
        self.assertIsNone(res_failed)

    def test_mega_chapter_heal_prefers_paragraph_surgery_over_split_rescue(self) -> None:
        chapter, existing_rec, bible = self._make_mega_chapter_and_record()
        hanzi_count = int(chapter["source_char_count"])
        wc, rat = translate_mod.qa_utils.compute_body_words_and_ratio(
            existing_rec["translation"], hanzi_count
        )

        with mock.patch.object(
            translate_mod,
            "translate_chapter_chunked",
            side_effect=AssertionError("Should not run 20-chunk split rescue before Paragraph Surgery"),
        ), mock.patch.object(
            translate_mod,
            "_invoke_translation_model",
            return_value=(
                '[PARAGRAPH 10]\n"How do you know it is made up?" "What if it\'s real? What if it\'s true?"',
                (100, 30, 0, 0, 0),
            ),
        ) as invoke_mock, contextlib.redirect_stdout(io.StringIO()):
            res = translate_mod.heal_chapter_from_initial(
                chapter=chapter,
                bible=bible,
                recap_by_index={},
                initial_translation=existing_rec["translation"],
                initial_issues=["Leftover Hanzi detected (2 chars, e.g. '真的')"],
                initial_word_count=wc,
                initial_ratio=rat,
                initial_tokens=(0, 0, 0, 0, 0),
                max_retries=2,
                heal_model="deepseek-flash",
                paragraph_surgery=True,
                provider="deepseek",
            )

        invoke_mock.assert_called_once()
        self.assertEqual(res["qa_status"], "auto_healed")
        self.assertNotIn("真的", res["translation"])

    def test_repair_critical_hanzi_surgery_batches_and_recovers_in_two_passes(self) -> None:
        chapter, existing_rec, bible = self._make_mega_chapter_and_record()
        blocks = existing_rec["translation"].split("\n\n")
        base_blocks = list(blocks)
        # Inject leftover Hanzi into 10 long paragraphs (indices 1..10: > batch size 8 and > old cap 9)
        for idx in range(1, 11):
            blocks[idx] = f"{base_blocks[idx]} He whispered 真的 quietly."
        existing_rec = dict(existing_rec)
        existing_rec["translation"] = "\n\n".join(blocks)

        call_prompts: list[str] = []

        def fake_invoke(prompt: str, *args: Any, **kwargs: Any):
            call_prompts.append(prompt)
            call_num = len(call_prompts)
            if call_num == 1:
                # Pass 1, Batch 1: repair blocks 1..8 cleanly preserving full paragraph length
                out = "\n\n".join(
                    f"[PARAGRAPH {idx}]\n{base_blocks[idx]} He whispered truly quietly."
                    for idx in range(1, 9)
                )
                return out, (100, 50, 0, 0, 0)
            if call_num == 2:
                # Pass 1, Batch 2: repair block 9 cleanly, accidentally leave Hanzi in block 10
                clean_b10 = base_blocks[10].replace("真的", "made up")
                out = (
                    f"[PARAGRAPH 9]\n{base_blocks[9]} He whispered truly quietly.\n\n"
                    f"[PARAGRAPH 10]\n{clean_b10} He still left 还有 behind."
                )
                return out, (60, 30, 0, 0, 0)
            # Pass 2: target only block 10 and clean it
            clean_b10 = base_blocks[10].replace("真的", "made up")
            return (
                f"[PARAGRAPH 10]\n{clean_b10} He finally cleaned everything.",
                (40, 20, 0, 0, 0),
            )

        with mock.patch.object(translate_mod, "_invoke_translation_model", side_effect=fake_invoke):
            repaired = translate_mod.attempt_repair_critical_hanzi_surgery(
                chapter=chapter,
                existing_record=existing_rec,
                defects=["Leftover Hanzi detected (20 chars, e.g. '真的')"],
                bible=bible,
                recap_by_index={},
                heal_model="deepseek-flash",
                provider="deepseek",
            )

        self.assertIsNotNone(repaired)
        assert repaired is not None
        self.assertEqual(len(call_prompts), 3)
        self.assertIn("[PARAGRAPH 1]", call_prompts[0])
        self.assertIn("[PARAGRAPH 8]", call_prompts[0])
        self.assertNotIn("[PARAGRAPH 9]", call_prompts[0])
        self.assertIn("[PARAGRAPH 9]", call_prompts[1])
        self.assertIn("[PARAGRAPH 10]", call_prompts[1])
        self.assertIn("[PARAGRAPH 10]", call_prompts[2])
        self.assertNotIn("[PARAGRAPH 1]", call_prompts[2])
        self.assertNotIn("真的", repaired["translation"])
        self.assertNotIn("还有", repaired["translation"])
        self.assertEqual(repaired["tokens"]["input"], 1200)
        self.assertEqual(repaired["tokens"]["output"], 600)
        self.assertEqual(repaired["retries"], 3)
        self.assertEqual(repaired["qa_status"], "auto_healed")

    def test_mega_chapter_heal_never_repeats_split_rescue_and_uses_surgery_after_rescue(self) -> None:
        chapter, existing_rec, bible = self._make_mega_chapter_and_record()
        hanzi_count = int(chapter["source_char_count"])
        blocks = existing_rec["translation"].split("\n\n")
        # Make block 19 match block 18 so run_qa_checks also emits a non-structural Duplicate paragraph warning
        blocks[19] = blocks[18]
        rescue_translation = "\n\n".join(blocks)

        with mock.patch.object(
            translate_mod,
            "translate_chapter_chunked",
            return_value=(rescue_translation, (500, 250, 0, 0, 0), {}),
        ) as chunked_mock, mock.patch.object(
            translate_mod,
            "_invoke_translation_model",
            return_value=(
                '[PARAGRAPH 10]\n"How do you know it is made up?" "What if it\'s real? What if it\'s true?"',
                (80, 30, 0, 0, 0),
            ),
        ) as invoke_mock, contextlib.redirect_stdout(io.StringIO()):
            res = translate_mod.heal_chapter_from_initial(
                chapter=chapter,
                bible=bible,
                recap_by_index={},
                initial_translation="## Chapter 1001: The Finale\n\nToo short initial draft.",
                initial_issues=["Paragraph deficit detected (1/20 paragraphs)", "Low completeness ratio (0.01)"],
                initial_word_count=5,
                initial_ratio=0.01,
                initial_tokens=(100, 20, 0, 0, 0),
                max_retries=3,
                heal_model="deepseek-flash",
                paragraph_surgery=True,
                provider="deepseek",
            )

        chunked_mock.assert_called_once()
        invoke_mock.assert_called_once()
        self.assertNotIn("真的", res["translation"])
        self.assertFalse(any(i.startswith("Leftover ") for i in res["qa_issues"]))

    def test_translate_chapter_chunked_logs_chunk_progress(self) -> None:
        chapter = {
            "index": 42,
            "title": "第42章 分块进度",
            "text": ("这是一段第一部分的测试正文内容。\n\n" * 5) + ("这是第二部分的测试正文内容。\n\n" * 5),
        }
        ctx = {
            "world_profile": {"genre": "Fantasy", "tone": "calm", "naming_rules": "pinyin"},
            "prev_recap": "",
            "characters": [],
            "hierarchies": [],
            "lore_entries": [],
            "required_glossary": {},
        }
        buf = io.StringIO()
        with mock.patch.object(
            translate_mod,
            "_invoke_translation_model",
            side_effect=[
                ("## Chapter 42: Chunk One\n\nFirst half prose.", (40, 20, 0, 0, 0)),
                ("Second half prose.", (40, 20, 0, 0, 0)),
            ],
        ), contextlib.redirect_stdout(buf):
            stitched, toks, fb = translate_mod.translate_chapter_chunked(
                chapter=chapter,
                context=ctx,
                model="deepseek-flash",
                thinking_level=translate_mod.types.ThinkingLevel.LOW,
                provider="deepseek",
                target_hanzi=100,
                min_chunks=2,
            )

        out = buf.getvalue()
        self.assertIn("splitting into 2 chunks", out)
        self.assertIn("[Chunk 1/2] Chapter 42:", out)
        self.assertIn("[Chunk 2/2] Chapter 42:", out)
        self.assertIn("First half prose.", stitched)
        self.assertIn("Second half prose.", stitched)
        self.assertEqual(fb, {})
        self.assertGreater(toks[0], 0)

    def test_repair_critical_prints_this_run_cost_separately_from_book_total(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapters_path = root / "chapters.json"
            bible_path = root / "story_bible.json"
            out_md = root / "translated.md"
            out_json = root / "translated.json"

            raw_chapters = [
                {"index": 1, "title": "第1章 一", "text": "第一章测试正文。" * 10},
                {"index": 2, "title": "第2章 二", "text": "第二章测试正文。" * 10},
                {"index": 3, "title": "第3章 三", "text": "第三章测试正文。" * 10},
            ]
            chapters_path.write_text(json.dumps(raw_chapters, ensure_ascii=False), encoding="utf-8")
            bible = {
                "world_profile": {"genre": "Mystery", "tone": "tense", "naming_rules": "pinyin"},
                "characters": [],
                "power_hierarchies": [],
                "lore_entries": [],
                "chapter_recaps": [],
            }
            bible_path.write_text(json.dumps(bible, ensure_ascii=False), encoding="utf-8")

            good_body = (
                "The investigator stepped across the wet threshold and studied the silent hallway in the dim lantern light. "
                * 4
            ).strip()
            existing_translated = {
                "metadata": {"provider": "deepseek", "model": "deepseek-flash"},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第1章 一",
                        "source_char_count": 80,
                        "hanzi_count": 80,
                        "english_word_count": 68,
                        "completeness_ratio": 0.85,
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "retries": 0,
                        "tokens": {"input": 1_000_000, "output": 500_000, "thought": 0},
                        "translation": f"## Chapter 1: First\n\n{good_body}",
                    },
                    {
                        "index": 2,
                        "source_title": "第2章 二",
                        "source_char_count": 80,
                        "hanzi_count": 80,
                        "english_word_count": 68,
                        "completeness_ratio": 0.85,
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "retries": 0,
                        "tokens": {"input": 1_000_000, "output": 500_000, "thought": 0},
                        "translation": f"## Chapter 2: Second\n\n{good_body}",
                    },
                    {
                        "index": 3,
                        "source_title": "第3章 三",
                        "source_char_count": 80,
                        "hanzi_count": 80,
                        "english_word_count": 68,
                        "completeness_ratio": 0.85,
                        "qa_status": "flagged",
                        "qa_issues": ["Leftover Hanzi detected (2 chars, e.g. '真的')"],
                        "retries": 0,
                        "tokens": {"input": 500_000, "output": 200_000, "thought": 0},
                        "translation": f"## Chapter 3: Third\n\nWhat if it's真的? {good_body}",
                    },
                ],
            }
            out_json.write_text(json.dumps(existing_translated, ensure_ascii=False), encoding="utf-8")

            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-key"}, clear=False), mock.patch.object(
                translate_mod,
                "_invoke_translation_model",
                return_value=(f"[PARAGRAPH 1]\nWhat if it's real? {good_body}", (100, 40, 0, 0, 0)),
            ), contextlib.redirect_stdout(buf):
                rc = translate_mod.main(
                    [
                        "--provider",
                        "deepseek",
                        "--model",
                        "deepseek-flash",
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--repair-critical",
                    ]
                )

            self.assertEqual(rc, 0)
            stdout = buf.getvalue()
            self.assertIn("This run: 1 chapter(s) processed (input=100, output=40, thought=0)", stdout)
            self.assertIn("This run cost: $0.0000 USD (provider=deepseek)", stdout)
            self.assertIn("Book cumulative (all 3 chapters):", stdout)
            self.assertIn("Book total Estimated cost:", stdout)

            parsed = factory_mod.parse_pass2_output_and_json(stdout, out_json)
            self.assertGreater(parsed["pass2_usd"], 0.5)
            self.assertEqual(parsed["total_chapters"], 3)

    def test_repair_critical_preserves_prior_estimated_cost_and_factory_adds_run_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapters_path = root / "chapters.json"
            bible_path = root / "story_bible.json"
            out_md = root / "translated.md"
            out_json = root / "translated.json"

            raw_chapters = [
                {"index": 1, "title": "第1章 一", "text": "第一章测试正文。" * 10},
                {"index": 2, "title": "第2章 二", "text": "第二章测试正文。" * 10},
            ]
            chapters_path.write_text(json.dumps(raw_chapters, ensure_ascii=False), encoding="utf-8")
            bible_path.write_text(
                json.dumps(
                    {
                        "world_profile": {"genre": "Mystery", "tone": "tense", "naming_rules": "pinyin"},
                        "characters": [],
                        "power_hierarchies": [],
                        "lore_entries": [],
                        "chapter_recaps": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            good_body = (
                "The investigator stepped across the wet threshold and studied the silent hallway in the dim lantern light. "
                * 4
            ).strip()
            existing_translated = {
                "metadata": {
                    "provider": "anthropic",
                    "model": "claude-haiku-5-5",
                    "estimated_cost_usd": 5.27,
                },
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第1章 一",
                        "source_char_count": 80,
                        "hanzi_count": 80,
                        "english_word_count": 68,
                        "completeness_ratio": 0.85,
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "retries": 0,
                        "tokens": {"input": 20_000_000, "output": 10_000_000, "thought": 0},
                        "translation": f"## Chapter 1: First\n\n{good_body}",
                    },
                    {
                        "index": 2,
                        "source_title": "第2章 二",
                        "source_char_count": 80,
                        "hanzi_count": 80,
                        "english_word_count": 68,
                        "completeness_ratio": 0.85,
                        "qa_status": "flagged",
                        "qa_issues": ["Leftover Hanzi detected (2 chars, e.g. '真的')"],
                        "retries": 0,
                        "tokens": {"input": 4_000_000, "output": 1_500_000, "thought": 0},
                        "translation": f"## Chapter 2: Second\n\nWhat if it's真的? {good_body}",
                    },
                ],
            }
            out_json.write_text(json.dumps(existing_translated, ensure_ascii=False), encoding="utf-8")

            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-key"}, clear=False), mock.patch.object(
                translate_mod,
                "_invoke_translation_model",
                return_value=(f"[PARAGRAPH 1]\nWhat if it's real? {good_body}", (1000, 400, 0, 0, 0)),
            ), contextlib.redirect_stdout(buf):
                rc = translate_mod.main(
                    [
                        "--provider",
                        "deepseek",
                        "--model",
                        "deepseek-flash",
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--repair-critical",
                    ]
                )

            self.assertEqual(rc, 0)
            stdout = buf.getvalue()
            saved = json.loads(out_json.read_text(encoding="utf-8"))
            est = float(saved["metadata"]["estimated_cost_usd"])
            # Must stay near prior 5.27 + tiny surgery delta, NOT reprice 24M/11.5M tokens (~$10+)
            self.assertGreaterEqual(est, 5.27)
            self.assertLess(est, 5.28)

            parsed = factory_mod.parse_pass2_output_and_json(stdout, out_json)
            self.assertIsNotNone(parsed["run_cost_usd"])
            self.assertAlmostEqual(parsed["run_cost_usd"], 0.0004, places=6)
            self.assertAlmostEqual(parsed["pass2_usd"], est, places=4)


class TestDeleteBookAndStatusReconcile(unittest.TestCase):
    """Verify full book deletion, active-job guard, and stuck status reconciliation."""

    def test_delete_book_removes_all_artifacts_and_db_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "orphan_demo"
            (root / "catalog.json").write_text(
                json.dumps(
                    [
                        {
                            "slug": slug,
                            "zh_title": "测试书",
                            "en_title": "Orphan Demo",
                            "author": "Tester",
                            "genre": "Fantasy",
                            "workspace_id": "default",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            work_dir = root / "work"
            book_work = work_dir / slug
            book_work.mkdir(parents=True, exist_ok=True)
            (book_work / "story_bible.json").write_text(
                json.dumps({"characters": []}), encoding="utf-8"
            )
            (book_work / "chapters.json").write_text(
                json.dumps([{"index": 1, "title": "Ch 1", "text": "正文"}]),
                encoding="utf-8",
            )
            (book_work / "translated.json").write_text(
                json.dumps(
                    {
                        "metadata": {},
                        "chapters": [
                            {
                                "index": 1,
                                "source_title": "Ch 1",
                                "translation": "## Chapter 1: Start\n\nBody text.",
                                "qa_status": "passed_first_try",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            raw_dir = root / "raw" / slug
            raw_dir.mkdir(parents=True, exist_ok=True)
            (raw_dir / f"{slug}.txt").write_text("第一章 开始\n正文", encoding="utf-8")
            lib_dir = root / "library"
            lib_dir.mkdir(parents=True, exist_ok=True)
            (lib_dir / f"{slug}.epub").write_bytes(b"EPUB_DUMMY")
            (work_dir / "factory_state.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "books": {slug: {"status": "COMPLETED", "chapters_count": 1}},
                    }
                ),
                encoding="utf-8",
            )

            server = LoreLockServer(root, port=0).start()
            try:
                server.db.sync_from_workspace()
                self.assertGreater(server.db.status()["counts"]["books"], 0)
                self.assertGreater(server.db.status()["counts"]["chapters"], 0)

                base = f"http://127.0.0.1:{server.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                del_req = urllib.request.Request(f"{base}/api/books/{slug}", method="DELETE")
                with opener.open(del_req) as resp:
                    self.assertEqual(resp.status, 200)
                    del_payload = json.loads(resp.read().decode("utf-8"))

                self.assertEqual(del_payload["deleted"], slug)
                self.assertIn("catalog", del_payload["removed"])
                self.assertIn("factory_state", del_payload["removed"])
                self.assertIn("work_dir", del_payload["removed"])
                self.assertIn("raw_dir", del_payload["removed"])
                self.assertIn(f"library/{slug}.epub", del_payload["removed"])

                self.assertFalse(book_work.exists())
                self.assertFalse(raw_dir.exists())
                self.assertFalse((lib_dir / f"{slug}.epub").exists())
                self.assertEqual(
                    json.loads((root / "catalog.json").read_text(encoding="utf-8")),
                    [],
                )
                state_after = json.loads(
                    (work_dir / "factory_state.json").read_text(encoding="utf-8")
                )
                self.assertNotIn(slug, state_after["books"])
                self.assertEqual(server.db.status()["counts"]["books"], 0)
                self.assertEqual(server.db.status()["counts"]["chapters"], 0)

                with opener.open(f"{base}/api/books") as resp:
                    books_res = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(books_res["books"], [])

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(urllib.request.Request(f"{base}/api/books/{slug}", method="DELETE"))
                self.assertEqual(ctx.exception.code, 404)
            finally:
                server.shutdown()
                server.server_close()

    def test_delete_book_blocked_when_active_job_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "busy_book"
            book_work = root / "work" / slug
            book_work.mkdir(parents=True, exist_ok=True)
            (book_work / "story_bible.json").write_text("{}", encoding="utf-8")

            server = LoreLockServer(root, port=0).start()
            try:
                base = f"http://127.0.0.1:{server.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                # Single running job targeting slug
                server.jobs._jobs["job-single"] = JobRecord(
                    job_id="job-single",
                    job_type="repair",
                    slug=slug,
                    options={},
                    status="running",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(urllib.request.Request(f"{base}/api/books/{slug}", method="DELETE"))
                self.assertEqual(ctx.exception.code, 409)
                self.assertTrue(book_work.exists())

                # Batch repair job containing slug
                server.jobs._jobs.clear()
                server.jobs._jobs["job-batch"] = JobRecord(
                    job_id="job-batch",
                    job_type="repair_batch",
                    slug=None,
                    options={"slugs": [slug, "other_book"]},
                    status="running",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx2:
                    opener.open(urllib.request.Request(f"{base}/api/books/{slug}", method="DELETE"))
                self.assertEqual(ctx2.exception.code, 409)
                self.assertTrue(book_work.exists())
            finally:
                server.shutdown()
                server.server_close()

    def test_reconcile_interrupted_books_heals_stuck_repairing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "work"
            work_dir.mkdir(parents=True, exist_ok=True)
            (work_dir / "factory_state.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "books": {
                            "book_fail": {
                                "status": "REPAIRING",
                                "audit": {"status": "FAIL", "critical_issues": 5},
                            },
                            "book_pass": {
                                "status": "REPAIRING",
                                "audit": {"status": "PASS", "critical_issues": 0},
                            },
                            "book_active": {
                                "status": "REPAIRING",
                                "audit": {"status": "FAIL", "critical_issues": 2},
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )

            # Startup reconciliation (active_slugs empty) heals all three on LoreLockServer init;
            # verify direct store method first while preserving book_active when active_slugs includes it.
            from server.store import WorkspaceStore

            store = WorkspaceStore(root)
            healed = store.reconcile_interrupted_books(active_slugs={"book_active"})
            self.assertEqual(set(healed), {"book_fail", "book_pass"})

            state_mid = json.loads((work_dir / "factory_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state_mid["books"]["book_fail"]["status"], "FAILED")
            self.assertEqual(state_mid["books"]["book_pass"]["status"], "COMPLETED")
            self.assertEqual(state_mid["books"]["book_active"]["status"], "REPAIRING")

            # Now full LoreLockServer startup heals remaining stale book_active too
            server = LoreLockServer(root, port=0).start()
            try:
                state_after = json.loads((work_dir / "factory_state.json").read_text(encoding="utf-8"))
                self.assertEqual(state_after["books"]["book_active"]["status"], "FAILED")
            finally:
                server.shutdown()
                server.server_close()

    def test_tilde_ending_not_flagged_as_truncated_and_audit_refresh_syncs_state(self) -> None:
        import qa_utils

        self.assertIsNone(
            qa_utils.check_truncated_ending(
                "## Chapter 1: Test\n\nThose interested can go give it a listen~",
                500,
            )
        )
        self.assertIsNone(
            qa_utils.check_truncated_ending(
                "## Chapter 1: Test\n\nRemember to join in～",
                500,
            )
        )
        self.assertIsNotNone(
            qa_utils.check_truncated_ending(
                "## Chapter 1: Test\n\nHe opened the door and saw a",
                500,
            )
        )

        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "work"
            slug = "tilde_book"
            book_dir = work_dir / slug
            book_dir.mkdir(parents=True, exist_ok=True)
            body = (
                "They talked quietly in the courtyard until dusk fell over the city and remember to listen~ "
                * 8
            ).strip()
            (book_dir / "chapters.json").write_text(
                json.dumps([{"index": 1, "title": "第1章", "text": "测试。" * 60}], ensure_ascii=False),
                encoding="utf-8",
            )
            (book_dir / "translated.json").write_text(
                json.dumps(
                    {
                        "metadata": {},
                        "chapters": [
                            {
                                "index": 1,
                                "source_title": "第1章",
                                "translation": f"## Chapter 1: Note\n\n{body}",
                                "qa_status": "passed_first_try",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            (work_dir / "factory_state.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "books": {
                            slug: {
                                "status": "FAILED",
                                "error": "AUDIT FAIL",
                                "audit": {"status": "FAIL", "critical_issues": 1},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            res = reader_api.run_book_audit(work_dir, slug, force_refresh=True)
            self.assertFalse(res["report"]["has_critical"])
            self.assertEqual(res["report"]["truncated_endings"], [])

            synced = json.loads((work_dir / "factory_state.json").read_text(encoding="utf-8"))
            self.assertEqual(synced["books"][slug]["status"], "COMPLETED")
            self.assertEqual(synced["books"][slug]["error"], "")
            self.assertEqual(synced["books"][slug]["audit"]["status"], "PASS")
            self.assertEqual(synced["books"][slug]["audit"]["critical_issues"], 0)

    def test_truncated_ending_override_api_and_repair_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "work"
            slug = "quirky_book"
            book_dir = work_dir / slug
            book_dir.mkdir(parents=True, exist_ok=True)
            base_body = (
                "The teammates stepped into the dungeon hall and checked their inventory menus carefully before sunset. "
                * 10
            ).strip()
            dup_para = "System Notification: Your daily stamina reward has been deposited into your inventory pouch right now."
            ch1_tr = f"## Chapter 1: Emote\n\n{base_body}\n\nFengtang: ·ࡇ·"
            ch2_tr = f"## Chapter 2: System\n\n{base_body}\n\n{dup_para}\n\n{dup_para}"

            (book_dir / "chapters.json").write_text(
                json.dumps(
                    [
                        {"index": 1, "title": "第1章 表情", "text": "测试甲乙。" * 60},
                        {"index": 2, "title": "第2章 系统", "text": "测试甲乙。" * 60},
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            bible_path = book_dir / "story_bible.json"
            bible_path.write_text(
                json.dumps(
                    {
                        "world_profile": {"genre": "LitRPG", "tone": "fun", "naming_rules": "pinyin"},
                        "characters": [],
                        "power_hierarchies": [],
                        "lore_entries": [],
                        "chapter_recaps": [],
                    }
                ),
                encoding="utf-8",
            )
            translated_path = book_dir / "translated.json"
            translated_path.write_text(
                json.dumps(
                    {
                        "metadata": {"provider": "deepseek", "model": "deepseek-flash"},
                        "chapters": [
                            {
                                "index": 1,
                                "source_title": "第1章 表情",
                                "source_char_count": 240,
                                "hanzi_count": 240,
                                "translation": ch1_tr,
                                "qa_status": "passed_first_try",
                            },
                            {
                                "index": 2,
                                "source_title": "第2章 系统",
                                "source_char_count": 240,
                                "hanzi_count": 240,
                                "translation": ch2_tr,
                                "qa_status": "flagged",
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (work_dir / "factory_state.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "books": {
                            slug: {
                                "status": "FAILED",
                                "error": "AUDIT FAIL",
                                "audit": {"status": "FAIL", "critical_issues": 1},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            server = LoreLockServer(root, port=0).start()
            try:
                base = f"http://127.0.0.1:{server.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                with opener.open(f"{base}/api/books/{slug}/audit") as resp:
                    initial = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(initial["report"]["has_critical"])
                self.assertEqual([e["index"] for e in initial["report"]["truncated_endings"]], [1])

                acc_req = urllib.request.Request(
                    f"{base}/api/books/{slug}/audit/overrides",
                    data=json.dumps(
                        {"chapter_index": 1, "kind": "truncated", "accepted": True}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(acc_req) as resp:
                    accepted = json.loads(resp.read().decode("utf-8"))

                self.assertFalse(accepted["report"]["has_critical"])
                self.assertEqual(accepted["report"]["truncated_endings"], [])
                self.assertEqual(
                    [e["index"] for e in accepted["report"]["accepted_truncated_chapters"]],
                    [1],
                )
                self.assertEqual(accepted["overrides"]["accepted_truncated_chapters"], [1])

                state_after = json.loads((work_dir / "factory_state.json").read_text(encoding="utf-8"))
                self.assertEqual(state_after["books"][slug]["status"], "COMPLETED")
                self.assertEqual(state_after["books"][slug]["audit"]["status"], "PASS")
                self.assertEqual(translate_mod._load_all_audit_overrides(book_dir)["truncated"], {1})

                # Repair critical should now find 0 critical chapters (skipping Ch 1 accepted ending & Ch 2 non-critical dupe warning)
                buf = io.StringIO()
                with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-key"}, clear=False), mock.patch.object(
                    translate_mod,
                    "translate_chapter",
                    side_effect=AssertionError("Should skip accepted ending and non-critical duplicate warning"),
                ), contextlib.redirect_stdout(buf):
                    rc = translate_mod.main(
                        [
                            "--provider",
                            "deepseek",
                            "--model",
                            "deepseek-flash",
                            "--chapters",
                            str(book_dir / "chapters.json"),
                            "--bible",
                            str(bible_path),
                            "--out-md",
                            str(book_dir / "translated.md"),
                            "--out-json",
                            str(translated_path),
                            "--repair-critical",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertIn("re-translating 0 critical chapter(s)", buf.getvalue())

                # Undo -> returns to critical FAIL
                undo_req = urllib.request.Request(
                    f"{base}/api/books/{slug}/audit/overrides",
                    data=json.dumps(
                        {"chapter_index": 1, "kind": "truncated", "accepted": False}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(undo_req) as resp:
                    undone = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(undone["report"]["has_critical"])
                self.assertEqual([e["index"] for e in undone["report"]["truncated_endings"]], [1])
                self.assertEqual(undone["report"]["accepted_truncated_chapters"], [])
            finally:
                server.shutdown()
                server.server_close()

    def test_bulk_audit_overrides_hanzi_and_truncated_http_and_unit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "work"
            slug = "bulk_override_book"
            book_dir = work_dir / slug
            book_dir.mkdir(parents=True, exist_ok=True)
            base_body = (
                "The explorers checked every corridor inside the ancient tower before dusk fell today. "
                * 10
            ).strip()
            ch1_tr = f"## Chapter 1: Riddle\n\n{base_body}\n\nNote on wordplay: 明字拆开是日月."
            ch2_tr = f"## Chapter 2: Pun\n\n{base_body}\n\nThe old sign literally read 天下第一楼."
            ch3_tr = f"## Chapter 3: Emote End\n\n{base_body}\n\nBaili: | ᴥ•́ )✧"
            ch4_tr = f"## Chapter 4: Outro\n\n{base_body}\n\nFengtang: ·ࡇ·"

            (book_dir / "chapters.json").write_text(
                json.dumps(
                    [
                        {"index": 1, "title": "第1章", "text": "测试甲乙。" * 60},
                        {"index": 2, "title": "第2章", "text": "测试甲乙。" * 60},
                        {"index": 3, "title": "第3章", "text": "测试甲乙。" * 60},
                        {"index": 4, "title": "第4章", "text": "测试甲乙。" * 60},
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (book_dir / "translated.json").write_text(
                json.dumps(
                    {
                        "metadata": {"provider": "deepseek", "model": "deepseek-flash"},
                        "chapters": [
                            {"index": 1, "source_char_count": 240, "hanzi_count": 240, "translation": ch1_tr, "qa_status": "flagged"},
                            {"index": 2, "source_char_count": 240, "hanzi_count": 240, "translation": ch2_tr, "qa_status": "flagged"},
                            {"index": 3, "source_char_count": 240, "hanzi_count": 240, "translation": ch3_tr, "qa_status": "flagged"},
                            {"index": 4, "source_char_count": 240, "hanzi_count": 240, "translation": ch4_tr, "qa_status": "flagged"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (work_dir / "factory_state.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "books": {
                            slug: {
                                "status": "FAILED",
                                "error": "AUDIT FAIL",
                                "audit": {"status": "FAIL", "critical_issues": 4},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            # Bulk accept hanzi chapters [1, 2] directly via reader_api
            res_hanzi = reader_api.set_audit_overrides_bulk(
                work_dir, slug, [2, 1, 2], True, kind="hanzi"
            )
            self.assertEqual(res_hanzi["overrides"]["accepted_hanzi_chapters"], [1, 2])
            self.assertEqual(res_hanzi["report"]["hanzi_leak_chapters"], [])
            self.assertTrue(res_hanzi["report"]["has_critical"])  # Ch 3, 4 truncated still open

            # Bulk accept truncated chapters [3, 4] via HTTP POST /audit/overrides
            server = LoreLockServer(root, port=0).start()
            try:
                base = f"http://127.0.0.1:{server.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                acc_req = urllib.request.Request(
                    f"{base}/api/books/{slug}/audit/overrides",
                    data=json.dumps(
                        {"chapter_indices": [3, 4], "kind": "truncated", "accepted": True}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(acc_req) as resp:
                    acc_payload = json.loads(resp.read().decode("utf-8"))

                self.assertFalse(acc_payload["report"]["has_critical"])
                self.assertEqual(acc_payload["report"]["truncated_endings"], [])
                self.assertEqual(
                    acc_payload["overrides"]["accepted_truncated_chapters"], [3, 4]
                )
                state_pass = json.loads((work_dir / "factory_state.json").read_text(encoding="utf-8"))
                self.assertEqual(state_pass["books"][slug]["status"], "COMPLETED")
                self.assertEqual(state_pass["books"][slug]["audit"]["status"], "PASS")

                # Undo All hanzi via HTTP POST -> reverts book back to FAILED
                undo_req = urllib.request.Request(
                    f"{base}/api/books/{slug}/audit/overrides",
                    data=json.dumps(
                        {"chapter_indices": [1, 2], "kind": "hanzi", "accepted": False}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(undo_req) as resp:
                    undo_payload = json.loads(resp.read().decode("utf-8"))

                self.assertTrue(undo_payload["report"]["has_critical"])
                self.assertEqual(undo_payload["overrides"]["accepted_hanzi_chapters"], [])
                self.assertEqual(
                    [e["index"] for e in undo_payload["report"]["hanzi_leak_chapters"]], [1, 2]
                )
                state_fail = json.loads((work_dir / "factory_state.json").read_text(encoding="utf-8"))
                self.assertEqual(state_fail["books"][slug]["status"], "FAILED")
                self.assertEqual(state_fail["books"][slug]["audit"]["status"], "FAIL")

                # Invalid empty chapter_indices should return HTTP 400
                bad_req = urllib.request.Request(
                    f"{base}/api/books/{slug}/audit/overrides",
                    data=json.dumps({"chapter_indices": [], "kind": "hanzi"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(bad_req)
                self.assertEqual(ctx.exception.code, 400)
            finally:
                server.shutdown()
                server.server_close()

    def test_detect_meta_chatter_allows_in_story_note_tooltips_and_catches_real_notes(self) -> None:
        in_story_samples = [
            "Note: This sealed-body skill requires full spirit qi infusion before use!",
            "Note: The Fire Cup has two extraction modes. This product is one-time use!",
            "Note: This individual is extremely dangerous. Notify the Holy Law Council immediately.",
        ]
        for sample in in_story_samples:
            text = f"## Chapter 1: Tooltip\n\nHe opened the skill panel.\n\n{sample}"
            self.assertIsNone(
                translate_mod.qa_utils.detect_meta_chatter(text),
                f"In-story tooltip should not trigger meta-chatter: {sample!r}",
            )
            cleaned = translate_mod.sanitize_chapter_markdown(text, 1, hanzi_count=200)
            self.assertIn(sample, cleaned)

        real_meta_samples = [
            "Note: I could not verify the exact rank.",
            "Note: I'm unsure whether to keep the pun.",
            "Note: This translation preserves the original Chinese pun.",
            "Note: The original chapter ended here.",
        ]
        for meta in real_meta_samples:
            text = f"## Chapter 2: Meta\n\nSome prose.\n\n{meta}"
            self.assertIsNotNone(
                translate_mod.qa_utils.detect_meta_chatter(text),
                f"Real AI/translator note must trigger meta-chatter: {meta!r}",
            )

    def test_factory_update_book_merges_concurrent_disk_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path = root / "catalog.json"
            inbox_dir = root / "raw" / "_inbox"
            raw_dir = root / "raw"
            work_dir = root / "work"
            library_dir = root / "library"
            inbox_dir.mkdir(parents=True, exist_ok=True)
            work_dir.mkdir(parents=True, exist_ok=True)
            library_dir.mkdir(parents=True, exist_ok=True)
            catalog_path.write_text("[]", encoding="utf-8")
            state_file = work_dir / "factory_state.json"

            coord_a = factory_mod.FactoryCoordinator(
                catalog=[],
                inbox_dir=inbox_dir,
                raw_dir=raw_dir,
                work_dir=work_dir,
                library_dir=library_dir,
                state_file=state_file,
                budget_cap=50.0,
                max_pass2_workers=2,
            )
            coord_b = factory_mod.FactoryCoordinator(
                catalog=[],
                inbox_dir=inbox_dir,
                raw_dir=raw_dir,
                work_dir=work_dir,
                library_dir=library_dir,
                state_file=state_file,
                budget_cap=50.0,
                max_pass2_workers=2,
            )
            meta_a = {"slug": "book_a", "en_title": "Book A", "zh_title": "书A", "author": "A", "genre": "Fantasy"}
            meta_b = {"slug": "book_b", "en_title": "Book B", "zh_title": "书B", "author": "B", "genre": "Fantasy"}
            coord_a.ensure_book_record(meta_a)
            coord_b.ensure_book_record(meta_b)

            # Process A finishes first and writes COMPLETED / PASS for book_a to disk
            coord_a.update_book("book_a", lambda r: (r.__setitem__("status", "COMPLETED"), r.__setitem__("audit", {"status": "PASS", "critical_issues": 0})))
            # Process B (whose in-memory self.state still had old book_a) now updates book_b
            coord_b.update_book("book_b", lambda r: (r.__setitem__("status", "COMPLETED"), r.__setitem__("audit", {"status": "PASS", "critical_issues": 0})))

            merged = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(merged["books"]["book_a"]["status"], "COMPLETED")
            self.assertEqual(merged["books"]["book_a"]["audit"]["status"], "PASS")
            self.assertEqual(merged["books"]["book_b"]["status"], "COMPLETED")
            self.assertEqual(merged["books"]["book_b"]["audit"]["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
