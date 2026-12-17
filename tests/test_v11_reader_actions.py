"""Unit and HTTP API tests for v11 Reader Studio features:
1. Zero-cost prompt preview (`inspect_chapter_prompt` + `GET .../prompt-preview`)
2. Single-paragraph re-translate preview (`retranslate_paragraph_preview` + `POST .../retranslate-paragraph`)
3. Auth/RBAC + workspace isolation + non-mutation guarantees
"""

from __future__ import annotations

import importlib
import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from server import chapter_actions  # noqa: E402
from server.app import LoreLockServer  # noqa: E402


def _seed_book_workspace(root: Path) -> Path:
    """Create an isolated workspace with realistic chapters, bible, calques, and subtext notes."""
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (root / "web").mkdir(parents=True, exist_ok=True)
    (root / "web" / "index.html").write_text("<html></html>\n", encoding="utf-8")
    (root / ".env").write_text(
        "GEMINI_API_KEY=fake-gemini\nANTHROPIC_API_KEY=fake-anthropic\n",
        encoding="utf-8",
    )

    calques = {
        "不由得": "avoid mechanical 'couldn't help but'; convey natural impulse",
    }
    (root / "calques.json").write_text(
        json.dumps(calques, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    book_dir = root / "work" / "demo_book"
    book_dir.mkdir(parents=True, exist_ok=True)

    chapters = [
        {
            "index": 1,
            "title": "第1章 踏入山门",
            "text": (
                "林默站在青石台阶前，抬头望向云雾缭绕的问道宗山门。\n\n"
                "他握紧袖中的炼气玉佩，心中不由得想起玄机子的叮嘱。"
            ),
            "hanzi_count": 50,
        },
        {
            "index": 2,
            "title": "第2章 镇妖之令",
            "text": (
                "大殿之内烛火微明，林默肃立在问道宗长老面前。\n\n"
                "玄机子展开灵卷，不由得沉声叹道：“镇妖关危机四伏。”"
            ),
            "hanzi_count": 50,
        },
        {
            "index": 3,
            "title": "第3章 远行之初",
            "text": "翌日清晨，林默背起行囊独自下山。",
            "hanzi_count": 16,
        },
    ]
    (book_dir / "chapters.json").write_text(
        json.dumps(chapters, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    bible = {
        "world_profile": {
            "genre": "Xianxia",
            "tone": "Atmospheric cultivation drama",
            "naming_rules": "Pinyin for personal names",
        },
        "characters": [
            {
                "zh": "林默",
                "en": "Lin Mo",
                "aliases": [],
                "gender": "male",
                "role": "Protagonist",
                "address_notes": "",
                "speech_style": "Calm",
            },
            {
                "zh": "玄机子",
                "en": "Master Xuanji",
                "aliases": [],
                "gender": "male",
                "role": "Elder",
                "address_notes": "",
                "speech_style": "Measured",
            },
        ],
        "hierarchies": [
            {
                "name": "Cultivation Realms",
                "tiers": [
                    {"order": 1, "zh": "炼气", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                ],
            }
        ],
        "lore_entries": [
            {
                "topic": "sect",
                "zh": "问道宗",
                "en": "Dao-Seeking Sect",
                "usage_note": "Major righteous sect",
            },
            {
                "topic": "location",
                "zh": "镇妖关",
                "en": "Demon-Suppressing Pass",
                "usage_note": "Northern frontier pass",
            },
        ],
        "chapter_recaps": [
            {"index": 1, "recap": "Lin Mo entered the Dao-Seeking Sect with his jade pendant."}
        ],
    }
    (book_dir / "story_bible.json").write_text(
        json.dumps(bible, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    subtext_notes = {
        "2": [
            {
                "term_zh": "灵卷",
                "suggested_en": "spirit scroll",
                "explanation": "Inscribed jade/silk decree",
                "needs_tl_note": False,
                "tl_note": "",
            }
        ]
    }
    (book_dir / "subtext_notes.json").write_text(
        json.dumps(subtext_notes, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    translated = {
        "book_title": "Seeking Immortality",
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 踏入山门",
                "en_title": "Stepping Through the Gate",
                "hanzi_count": 50,
                "english_word_count": 32,
                "completeness_ratio": 0.64,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "translation": (
                    "## Chapter 1: Stepping Through the Gate\n\n"
                    "Lin Mo stood before the bluestone steps, looking up at the Dao-Seeking Sect.\n\n"
                    "He gripped the Qi Condensation jade pendant and recalled Master Xuanji's counsel."
                ),
            },
            {
                "index": 2,
                "source_title": "第2章 镇妖之令",
                "en_title": "The Frontier Decree",
                "hanzi_count": 50,
                "english_word_count": 30,
                "completeness_ratio": 0.6,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "translation": (
                    "## Chapter 2: The Frontier Decree\n\n"
                    "Inside the hall, Lin Mo stood solemnly before the Dao-Seeking Sect elders.\n\n"
                    "Master Xuanji unrolled the scroll and spoke of the Demon-Suppressing Pass."
                ),
            },
        ],
    }
    (book_dir / "translated.json").write_text(
        json.dumps(translated, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return book_dir


class TestChapterActionsUnit(unittest.TestCase):
    """Direct unit tests for inspect_chapter_prompt and retranslate_paragraph_preview."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.book_dir = _seed_book_workspace(self.root)
        self.work_dir = self.root / "work"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_inspect_chapter_prompt_standalone_zero_cost(self) -> None:
        t_mod = importlib.import_module("03_translate")
        with mock.patch.object(
            t_mod,
            "_call_translation_model",
            side_effect=AssertionError("LLM must not be called during prompt preview"),
        ):
            preview = chapter_actions.inspect_chapter_prompt(
                self.work_dir,
                "demo_book",
                2,
                source_lang="zh",
                target_lang="en",
            )

        self.assertEqual(preview["slug"], "demo_book")
        self.assertEqual(preview["index"], 2)
        self.assertIn("You are a professional Chinese-to-English", preview["system_instruction"])
        self.assertIn("Lin Mo", preview["user_prompt"])
        self.assertIn("Master Xuanji", preview["user_prompt"])
        self.assertIn("Demon-Suppressing Pass", preview["user_prompt"])
        self.assertIn("PREVIOUS CHAPTER RECAP", preview["user_prompt"])
        self.assertIn("不由得", preview["user_prompt"])
        self.assertIn("灵卷", preview["user_prompt"])

        stats = preview["stats"]
        self.assertEqual(stats["characters"], 2)
        self.assertEqual(stats["lore_entries"], 2)
        self.assertEqual(stats["calques"], 1)
        self.assertTrue(stats["has_prev_recap"])
        self.assertGreater(stats["approx_tokens"], 50)

    def test_inspect_chapter_prompt_without_optional_files(self) -> None:
        for fname in ("story_bible.json", "subtext_notes.json"):
            (self.book_dir / fname).unlink()
        (self.root / "calques.json").unlink()

        preview = chapter_actions.inspect_chapter_prompt(self.work_dir, "demo_book", 1)
        self.assertEqual(preview["stats"]["characters"], 0)
        self.assertEqual(preview["stats"]["hierarchies"], 0)
        self.assertEqual(preview["stats"]["lore_entries"], 0)
        self.assertEqual(preview["stats"]["calques"], 0)
        self.assertFalse(preview["stats"]["has_prev_recap"])
        self.assertGreater(preview["stats"]["approx_tokens"], 20)

    def test_inspect_chapter_prompt_uses_03_translate_helper_when_present(self) -> None:
        t_mod = importlib.import_module("03_translate")
        fake_res = {
            "system_instruction": "SYS_FROM_03",
            "user_prompt": "PROMPT_FROM_03",
            "context": {
                "characters": [{"zh": "林默", "en": "Lin Mo"}],
                "hierarchies": [],
                "lore_entries": [],
                "calques": [],
                "prev_recap": None,
                "next_chapter_preview": "Next preview",
            },
            "stats": {
                "characters": 1,
                "hierarchies": 0,
                "lore_entries": 0,
                "calques": 0,
                "has_prev_recap": False,
                "has_next_lookahead": True,
                "approx_tokens": 12,
            },
        }
        with mock.patch.object(
            t_mod,
            "build_chapter_prompt_preview",
            create=True,
            return_value=fake_res,
        ) as mocked_fn:
            res = chapter_actions.inspect_chapter_prompt(self.work_dir, "demo_book", 1)

        self.assertEqual(mocked_fn.call_count, 1)
        self.assertEqual(res["system_instruction"], "SYS_FROM_03")
        self.assertEqual(res["user_prompt"], "PROMPT_FROM_03")
        self.assertTrue(res["stats"]["has_next_lookahead"])

    def test_retranslate_paragraph_preview_tagged_and_non_mutating(self) -> None:
        t_mod = importlib.import_module("03_translate")
        tr_bytes_before = (self.book_dir / "translated.json").read_bytes()

        with mock.patch.object(
            t_mod,
            "_call_translation_model",
            return_value=(
                "[PARAGRAPH 2]\nTightening his fingers around the Qi Condensation jade pendant, "
                "he recalled Master Xuanji's final warning.",
                (120, 45, 0, 0, 0),
            ),
        ) as mocked_call:
            res = chapter_actions.retranslate_paragraph_preview(
                self.work_dir,
                "demo_book",
                1,
                2,
                provider="anthropic",
                custom_instruction="Make it more dramatic.",
            )

        self.assertEqual(mocked_call.call_count, 1)
        call_args, call_kwargs = mocked_call.call_args
        prompt_sent = call_args[0]
        self.assertEqual(
            call_kwargs.get("system_instruction"),
            t_mod.PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION,
        )
        self.assertIn("[PARAGRAPH 2]", prompt_sent)
        self.assertIn("[Source Paragraph 2]", prompt_sent)
        self.assertIn("Make it more dramatic.", prompt_sent)
        self.assertIn("Master Xuanji", prompt_sent)

        self.assertEqual(res["slug"], "demo_book")
        self.assertEqual(res["index"], 1)
        self.assertEqual(res["paragraph_index"], 2)
        self.assertIn("recalled Master Xuanji's counsel", res["before_paragraph"])
        self.assertIn("final warning", res["after_paragraph"])

        # Only paragraph 2 changed; heading and paragraph 1 remain identical
        self.assertIn("## Chapter 1: Stepping Through the Gate", res["after_full_text"])
        self.assertIn(
            "Lin Mo stood before the bluestone steps, looking up at the Dao-Seeking Sect.",
            res["after_full_text"],
        )
        self.assertIn("final warning", res["after_full_text"])
        self.assertEqual(res["tokens"]["input"], 120)
        self.assertEqual(res["tokens"]["output"], 45)
        self.assertGreater(res["estimated_cost_usd"], 0.0)
        self.assertEqual((self.book_dir / "translated.json").read_bytes(), tr_bytes_before)

    def test_retranslate_paragraph_fallback_untagged_and_proportional_slice(self) -> None:
        t_mod = importlib.import_module("03_translate")
        # Update translated.json chapter 1 to have 4 paragraphs while raw has 2
        tr_path = self.book_dir / "translated.json"
        tr_data = json.loads(tr_path.read_text(encoding="utf-8"))
        tr_data["chapters"][0]["translation"] = (
            "## Chapter 1: Gate\n\nPara one.\n\nPara two.\n\nPara three.\n\nPara four."
        )
        tr_path.write_text(json.dumps(tr_data, ensure_ascii=False), encoding="utf-8")

        with mock.patch.object(
            t_mod,
            "_call_translation_model",
            return_value=("Revised paragraph four without tag.", (80, 20, 0, 0, 0)),
        ) as mocked_call:
            res = chapter_actions.retranslate_paragraph_preview(
                self.work_dir,
                "demo_book",
                1,
                4,
                provider="gemini",
            )

        prompt_sent = mocked_call.call_args[0][0]
        self.assertIn("[Source Paragraph 2]", prompt_sent)
        self.assertEqual(res["before_paragraph"], "Para four.")
        self.assertEqual(res["after_paragraph"], "Revised paragraph four without tag.")
        self.assertEqual(
            res["after_full_text"],
            "## Chapter 1: Gate\n\nPara one.\n\nPara two.\n\nPara three.\n\nRevised paragraph four without tag.",
        )

    def test_retranslate_paragraph_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            chapter_actions.retranslate_paragraph_preview(self.work_dir, "demo_book", 1, 0)
        with self.assertRaises(ValueError):
            chapter_actions.retranslate_paragraph_preview(self.work_dir, "demo_book", 1, 99)
        with self.assertRaises(KeyError):
            chapter_actions.retranslate_paragraph_preview(self.work_dir, "demo_book", 999, 1)


class TestReaderActionsHttpApi(unittest.TestCase):
    """HTTP API tests for prompt-preview and retranslate-paragraph endpoints."""

    def setUp(self) -> None:
        self._saved_sys_path = list(sys.path)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.book_dir = _seed_book_workspace(self.root)
        self.server = LoreLockServer(root_dir=self.root, host="127.0.0.1", port=0)
        self.server.start()
        self.base_url = f"http://127.0.0.1:{self.server.port}"
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        finally:
            sys.path[:] = self._saved_sys_path
            self.tmp.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        req_headers = {"Accept": "application/json", **(headers or {})}
        data = None
        if json_body is not None:
            req_headers["Content-Type"] = "application/json"
            data = json.dumps(json_body).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=req_headers,
            method=method,
        )
        try:
            with self._opener.open(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, (json.loads(raw) if raw else {})

    def test_prompt_preview_endpoint_and_errors(self) -> None:
        status, payload = self._request(
            "GET", "/api/books/demo_book/chapters/2/prompt-preview?source_lang=zh&target_lang=en"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["slug"], "demo_book")
        self.assertEqual(payload["index"], 2)
        self.assertIn("system_instruction", payload)
        self.assertIn("user_prompt", payload)
        self.assertTrue(payload["stats"]["has_prev_recap"])

        status_404, _ = self._request("GET", "/api/books/demo_book/chapters/999/prompt-preview")
        self.assertEqual(status_404, 404)

        status_bad_slug, _ = self._request("GET", "/api/books/..%2Fbad/chapters/1/prompt-preview")
        self.assertIn(status_bad_slug, (400, 404))

    def test_retranslate_paragraph_endpoint(self) -> None:
        t_mod = importlib.import_module("03_translate")
        tr_snap = (self.book_dir / "translated.json").read_bytes()

        with mock.patch.object(
            t_mod,
            "_call_translation_model",
            return_value=(
                "[PARAGRAPH 1]\nLin Mo paused on the weathered bluestone steps before the Dao-Seeking Sect.",
                (100, 30, 0, 0, 0),
            ),
        ):
            status, res = self._request(
                "POST",
                "/api/books/demo_book/chapters/1/retranslate-paragraph",
                json_body={
                    "paragraph_index": 1,
                    "provider": "gemini",
                    "custom_instruction": "Add weathered detail",
                },
            )

        self.assertEqual(status, 200)
        self.assertEqual(res["paragraph_index"], 1)
        self.assertIn("weathered bluestone steps", res["after_paragraph"])
        self.assertIn("weathered bluestone steps", res["after_full_text"])
        self.assertIn("recalled Master Xuanji's counsel", res["after_full_text"])
        self.assertEqual((self.book_dir / "translated.json").read_bytes(), tr_snap)

        status_bad, _ = self._request(
            "POST",
            "/api/books/demo_book/chapters/1/retranslate-paragraph",
            json_body={"paragraph_index": 0},
        )
        self.assertEqual(status_bad, 400)

        status_missing, _ = self._request(
            "POST",
            "/api/books/demo_book/chapters/1/retranslate-paragraph",
            json_body={},
        )
        self.assertEqual(status_missing, 400)

    def test_rbac_and_workspace_permissions(self) -> None:
        self.server.auth.create_user("admin1", "adminpass1", role="admin")
        self.server.auth.create_user("editor1", "editorpass1", role="editor", workspaces=["default"])
        self.server.auth.create_user("reader1", "readerpass1", role="reader", workspaces=["default"])
        self.server.auth.create_user("isolated_ed", "isolatedpass1", role="editor", workspaces=["other_ws"])
        self.server.auth.set_enabled(True)

        reader_tok = self.server.auth.create_api_token("reader1", "reader-tok")["token"]
        editor_tok = self.server.auth.create_api_token("editor1", "editor-tok")["token"]
        isolated_tok = self.server.auth.create_api_token("isolated_ed", "isolated-tok")["token"]

        # Unauthenticated -> 401
        st_unauth, _ = self._request("GET", "/api/books/demo_book/chapters/1/prompt-preview")
        self.assertEqual(st_unauth, 401)

        # Reader can inspect prompt (GET), cannot retranslate paragraph (POST)
        st_r_get, _ = self._request(
            "GET",
            "/api/books/demo_book/chapters/1/prompt-preview",
            headers={"Authorization": f"Bearer {reader_tok}"},
        )
        self.assertEqual(st_r_get, 200)

        st_r_post, _ = self._request(
            "POST",
            "/api/books/demo_book/chapters/1/retranslate-paragraph",
            json_body={"paragraph_index": 1},
            headers={"Authorization": f"Bearer {reader_tok}"},
        )
        self.assertEqual(st_r_post, 403)

        # Isolated workspace editor gets 403 on both
        st_iso_get, _ = self._request(
            "GET",
            "/api/books/demo_book/chapters/1/prompt-preview",
            headers={"Authorization": f"Bearer {isolated_tok}"},
        )
        self.assertEqual(st_iso_get, 403)

        st_iso_post, _ = self._request(
            "POST",
            "/api/books/demo_book/chapters/1/retranslate-paragraph",
            json_body={"paragraph_index": 1},
            headers={"Authorization": f"Bearer {isolated_tok}"},
        )
        self.assertEqual(st_iso_post, 403)

        # Authorized editor succeeds
        t_mod = importlib.import_module("03_translate")
        with mock.patch.object(
            t_mod,
            "_call_translation_model",
            return_value=("[PARAGRAPH 1]\nEdited line.", (50, 10, 0, 0, 0)),
        ):
            st_e_post, res_e = self._request(
                "POST",
                "/api/books/demo_book/chapters/1/retranslate-paragraph",
                json_body={"paragraph_index": 1},
                headers={"Authorization": f"Bearer {editor_tok}"},
            )
        self.assertEqual(st_e_post, 200)
        self.assertEqual(res_e["after_paragraph"], "Edited line.")

    def test_reader_js_hooks_present(self) -> None:
        reader_dir = REPO_ROOT / "web" / "js" / "views"
        reader_js = "\n".join(
            p.read_text(encoding="utf-8")
            for p in [
                reader_dir / "reader.js",
                *sorted((reader_dir / "reader").glob("*.js")),
            ]
        )
        for token in (
            "reader-sel-popover",
            "reader-pop-bible",
            "reader-pop-calque",
            "reader-pop-retranslate",
            "reader-inspect-prompt-btn",
            "/prompt-preview",
            "/retranslate-paragraph",
            "/bible/lore",
            "/api/calques",
            "data-body-para",
        ):
            self.assertIn(token, reader_js)

    def test_prompt_preview_lookahead_pct_and_studio_settings(self) -> None:
        # Update chapters.json with a long Chapter 2 so 20% vs 10% vs 0% produces distinct preview lengths
        long_ch2 = "青石古道尽头，幽暗石门缓缓开启。" * 250  # 4,000 chars
        chapters = [
            {"index": 1, "title": "第一章 起程", "text": "林凡踏上石阶。"},
            {"index": 2, "title": "第二章 秘境", "text": long_ch2},
        ]
        (self.book_dir / "chapters.json").write_text(
            json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Studio settings persistence & validation for lookahead_pct
        saved = self.server.store.update_provider_settings({"lookahead_pct": 15})
        self.assertEqual(saved["lookahead_pct"], 15.0)
        with self.assertRaises(ValueError):
            self.server.store.update_provider_settings({"lookahead_pct": 30})

        # Default uses studio setting (15%)
        st_def, data_def = self._request("GET", "/api/books/demo_book/chapters/1/prompt-preview")
        self.assertEqual(st_def, 200)
        self.assertEqual(data_def["stats"]["lookahead_pct"], 15.0)
        self.assertTrue(data_def["stats"]["has_next_lookahead"])
        chars_15 = data_def["stats"]["lookahead_chars"]
        self.assertGreaterEqual(chars_15, 500)

        # Query override ?lookahead_pct=20 produces larger preview
        st_20, data_20 = self._request(
            "GET", "/api/books/demo_book/chapters/1/prompt-preview?lookahead_pct=20"
        )
        self.assertEqual(st_20, 200)
        self.assertEqual(data_20["stats"]["lookahead_pct"], 20.0)
        self.assertGreater(data_20["stats"]["lookahead_chars"], chars_15)

        # Query override ?lookahead_pct=0 disables lookahead
        st_0, data_0 = self._request(
            "GET", "/api/books/demo_book/chapters/1/prompt-preview?lookahead_pct=0"
        )
        self.assertEqual(st_0, 200)
        self.assertEqual(data_0["stats"]["lookahead_pct"], 0.0)
        self.assertFalse(data_0["stats"]["has_next_lookahead"])
        self.assertEqual(data_0["stats"]["lookahead_chars"], 0)
        self.assertNotIn("NEXT CHAPTER OPENING", data_0["user_prompt"])

        # Out-of-range query param returns 400
        st_bad, _ = self._request(
            "GET", "/api/books/demo_book/chapters/1/prompt-preview?lookahead_pct=40"
        )
        self.assertEqual(st_bad, 400)


if __name__ == "__main__":
    unittest.main()
