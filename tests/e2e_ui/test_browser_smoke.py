"""Playwright browser smoke tests covering core LoreLock Studio UI flows."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from typing import Any

try:
    from playwright.sync_api import Page, sync_playwright
except ImportError:  # pragma: no cover - optional in non-browser unit-test CI
    Page = Any  # type: ignore[assignment,misc]
    sync_playwright = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from server.app import LoreLockServer  # noqa: E402

ENV_KEYS_TO_RESTORE = (
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "LOCAL_API_KEY",
    "LOCAL_BASE_URL",
    "DEEPSEEK_BASE_URL",
    "OPENROUTER_BASE_URL",
)


def _seed_browser_workspace(root: Path) -> None:
    """Populate an isolated LoreLock workspace with real web assets and demo book fixtures."""
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(REPO_ROOT / "web", root / "web")
    for calque_name in ("calques.json", "calques_ja.json", "calques_ko.json"):
        src_calque = REPO_ROOT / calque_name
        if src_calque.is_file():
            shutil.copy2(src_calque, root / calque_name)

    (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)
    (root / ".env").write_text("", encoding="utf-8")

    catalog = [
        {
            "slug": "demo_book",
            "zh_title": "问道长生",
            "en_title": "Seeking Immortality",
            "author": "墨羽",
            "genre": "Xianxia",
            "book_id": "10001",
        }
    ]
    (root / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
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
                "玄机子展开灵卷，沉声说道：“镇妖关危机四伏。”"
            ),
            "hanzi_count": 46,
        },
    ]
    (book_dir / "chapters.json").write_text(
        json.dumps(chapters, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    story_bible = {
        "world_profile": {
            "genre": "Xianxia",
            "tone": "Atmospheric cultivation drama",
            "naming_rules": "Pinyin for personal names; English for sects and realms",
            "discovered_topics": ["cultivation", "locations"],
        },
        "characters": [
            {
                "zh": "林默",
                "en": "Lin Mo",
                "aliases": ["阿默"],
                "gender": "male",
                "role": "Protagonist",
                "address_notes": "Addressed as Junior Brother.",
                "speech_style": "Measured",
                "strict": True,
            },
            {
                "zh": "玄机子",
                "en": "Master Xuanji",
                "aliases": [],
                "gender": "male",
                "role": "Sect Elder",
                "address_notes": "",
                "speech_style": "Authoritative",
                "strict": True,
            },
        ],
        "hierarchies": [
            {
                "name": "Cultivation Realms",
                "tiers": [
                    {"order": 1, "zh": "炼气", "en": "Qi Condensation", "strict": True},
                    {"order": 2, "zh": "筑基", "en": "Foundation Establishment", "strict": True},
                ],
            }
        ],
        "lore_entries": [
            {
                "topic": "locations",
                "zh": "镇妖关",
                "en": "Demon-Suppressing Pass",
                "usage_note": "Northern frontier fortress.",
                "strict": True,
            },
            {
                "topic": "cultivation",
                "zh": "天道",
                "en": "Heaven's Dao",
                "usage_note": "Supreme natural law governing mortal and immortal realms.",
                "first_appearance_chapter": 1,
                "strict": True,
            },
        ],
        "relationships": [
            {
                "source": "Master Xuanji",
                "target": "Lin Mo",
                "relation": "mentor",
                "address_form": "Junior Disciple",
                "register": "authoritative",
                "chapter": 1,
            }
        ],
        "chapter_recaps": [
            {"index": 1, "recap": "Lin Mo arrives at the Dao-Seeking Sect mountain gate."},
            {"index": 2, "recap": "Master Xuanji assigns Lin Mo to Demon-Suppressing Pass."},
        ],
    }
    (book_dir / "story_bible.json").write_text(
        json.dumps(story_bible, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    translated_payload = {
        "metadata": {
            "total_chapters": 2,
            "estimated_cost_usd": 0.04,
            "qa_summary": {
                "passed_first_try": 2,
                "auto_healed": 0,
                "flagged": 0,
            },
        },
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 踏入山门",
                "hanzi_count": 50,
                "english_word_count": 44,
                "completeness_ratio": 0.88,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "initial_qa_issues": [],
                "retries": 0,
                "tl_notes": [],
                "matched_context": {"characters": ["Lin Mo"]},
                "translation": (
                    "## Chapter 1: Stepping Through the Mountain Gate\n\n"
                    "Lin Mo stood before the mossy bluestone steps and gazed up at the mist-wreathed gate.\n\n"
                    "He tightened his grip on the Qi Condensation jade pendant inside his sleeve, pondering Heaven's Dao."
                ),
            },
            {
                "index": 2,
                "source_title": "第2章 镇妖之令",
                "hanzi_count": 46,
                "english_word_count": 36,
                "completeness_ratio": 0.78,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "initial_qa_issues": [],
                "retries": 0,
                "tl_notes": [],
                "matched_context": {"characters": ["Lin Mo", "Master Xuanji"]},
                "translation": (
                    "## Chapter 2: Decree of Demon-Suppressing Pass\n\n"
                    "Candlelight flickered inside the great hall while Lin Mo stood quietly before the elder.\n\n"
                    "Master Xuanji unrolled the spirit scroll and spoke of Heaven's Dao and danger at Demon-Suppressing Pass."
                ),
            },
        ],
    }
    (book_dir / "translated.json").write_text(
        json.dumps(translated_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Seed chapter 1 read-along audio, manifest & timing data (backend returns `sentences` + `segments` alias)
    audio_dir = book_dir / "audio"
    timings_dir = audio_dir / "timings"
    timings_dir.mkdir(parents=True, exist_ok=True)
    # Minimal valid MPEG-1 Layer III silent frame bytes
    (audio_dir / "ch_0001.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 413)
    (audio_dir / "manifest.json").write_text(
        json.dumps(
            {
                "backend": "silent",
                "voice": "silent",
                "rate": "+0%",
                "chapters": {
                    "1": {
                        "file": "ch_0001.mp3",
                        "title": "Chapter 1: Stepping Through the Mountain Gate",
                        "duration_ms": 6000,
                    }
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    ch1_timings = {
        "chapter_index": 1,
        "duration_sec": 6.0,
        "sentences": [
            {
                "id": "s1",
                "text": "Lin Mo stood before the mossy bluestone steps and gazed up at the mist-wreathed gate.",
                "start_sec": 0.35,
                "end_sec": 3.1,
            },
            {
                "id": "s2",
                "text": "He tightened his grip on the Qi Condensation jade pendant inside his sleeve, pondering Heaven's Dao.",
                "start_sec": 3.1,
                "end_sec": 6.0,
            },
        ],
    }
    (timings_dir / "ch_0001.json").write_text(
        json.dumps(ch1_timings, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


@unittest.skipIf(
    sync_playwright is None and not os.getenv("LORELOCK_REQUIRE_PLAYWRIGHT"),
    "playwright is not installed",
)
class BrowserSmokeTests(unittest.TestCase):
    """Real Chromium smoke tests for LoreLock Studio Simple Mode & Advanced Studio."""

    _tmp_dir: tempfile.TemporaryDirectory[str]
    _saved_env: dict[str, str | None]
    _server: LoreLockServer
    _thread: threading.Thread
    _base_url: str
    _playwright: object
    _browser: object

    @classmethod
    def setUpClass(cls) -> None:
        cls._saved_env = {k: os.environ.get(k) for k in ENV_KEYS_TO_RESTORE}
        for key in ENV_KEYS_TO_RESTORE:
            os.environ.pop(key, None)

        cls._tmp_dir = tempfile.TemporaryDirectory()
        root = Path(cls._tmp_dir.name)
        _seed_browser_workspace(root)

        cls._server = LoreLockServer(root, host="127.0.0.1", port=0)
        cls._thread = threading.Thread(target=cls._server.serve_forever, daemon=True)
        cls._thread.start()
        cls._base_url = f"http://127.0.0.1:{cls._server.port}"

        cls._playwright = sync_playwright().start()
        cls._browser = cls._playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls._browser.close()
        finally:
            cls._playwright.stop()
            cls._server.shutdown()
            cls._server.server_close()
            cls._thread.join(timeout=5)
            cls._tmp_dir.cleanup()
            for key, val in cls._saved_env.items():
                if val is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = val

    def setUp(self) -> None:
        self._page_errors: list[str] = []
        self._console_errors: list[str] = []
        self._server_500s: list[str] = []
        self._context = self._browser.new_context(viewport={"width": 1440, "height": 900})
        self.page: Page = self._context.new_page()
        self.page.on("pageerror", lambda err: self._page_errors.append(str(err)))
        self.page.on(
            "console",
            lambda msg: self._console_errors.append(msg.text)
            if msg.type == "error"
            else None,
        )
        self.page.on(
            "response",
            lambda resp: self._server_500s.append(f"{resp.status} {resp.url}")
            if resp.status >= 500
            else None,
        )

    def tearDown(self) -> None:
        try:
            self._context.close()
        finally:
            self.assertEqual(self._page_errors, [], f"Uncaught page errors: {self._page_errors}")
            self.assertEqual(self._console_errors, [], f"Console errors: {self._console_errors}")
            self.assertEqual(self._server_500s, [], f"HTTP 5xx responses: {self._server_500s}")

    def test_01_simple_home_and_theme_toggle(self) -> None:
        self.page.goto(self._base_url, wait_until="networkidle")
        self.page.get_by_role("heading", name="Translate & Read Your Books").wait_for()
        self.page.locator(".sm-book-title", has_text="Seeking Immortality").wait_for()

        self.page.locator("#simple-theme-btn").click()
        self.assertEqual(
            self.page.locator("html").get_attribute("data-theme"),
            "light",
        )
        self.page.reload(wait_until="networkidle")
        self.assertEqual(
            self.page.locator("html").get_attribute("data-theme"),
            "light",
        )
        self.page.locator("#simple-theme-btn").click()
        self.assertIsNone(self.page.locator("html").get_attribute("data-theme"))

    def test_02_api_key_vault_modal(self) -> None:
        self.page.goto(self._base_url, wait_until="networkidle")
        self.page.locator("#simple-keys-btn").click()
        self.page.locator('[data-key-input="openrouter"]').fill("sk-or-v1-smoke1234")
        self.page.locator('[data-key-save="openrouter"]').click()
        self.page.locator('[data-key-badge="openrouter"]').get_by_text("Saved").wait_for()

        self.page.locator("#sm-default-provider-select").select_option("openrouter")
        self.page.get_by_role("button", name="Done").click()

        self.page.reload(wait_until="networkidle")
        self.page.locator("#simple-keys-btn").click()
        self.page.locator('[data-key-badge="openrouter"]').get_by_text("Saved").wait_for()
        self.assertEqual(
            self.page.locator("#sm-default-provider-select").input_value(),
            "openrouter",
        )

        # Clean up saved test key via Playwright APIRequestContext
        resp = self.page.request.delete(
            f"{self._base_url}/api/settings/providers/openrouter"
        )
        self.assertEqual(resp.status, 200)

    def test_03_simple_mode_book_import(self) -> None:
        self.page.goto(self._base_url, wait_until="networkidle")
        self.page.locator("#sm-toggle-paste-btn").click()
        self.page.locator("#sm-paste-title").fill("Jade Dawn")
        self.page.locator("#sm-paste-lang").select_option("zh")
        self.page.locator("#sm-paste-text").fill(
            "第1章 初入宗门\n林尘推开山门，望见满山灵雾。\n\n"
            "第2章 青云试炼\n石台之上钟声响起，众弟子齐聚。"
        )
        self.page.locator("#sm-import-paste-btn").click()

        self.page.wait_for_url("**/simple/book/jade_dawn/translate", timeout=10000)
        self.page.locator(".sm-book-header-title", has_text="Jade Dawn").wait_for()
        self.page.locator(".sm-book-header-sub", has_text="Imported manuscript").wait_for()

    def test_04_translate_workspace_and_live_cost_estimator(self) -> None:
        self.page.goto(f"{self._base_url}/#/simple/book/demo_book/translate", wait_until="networkidle")
        self.page.locator("#sm-cost-box .sm-cost-value").wait_for(timeout=10000)
        self.assertIn("$", self.page.locator("#sm-cost-box").inner_text())

        for provider in ("gemini", "anthropic", "deepseek", "openrouter"):
            self.page.locator("#sm-provider-select").select_option(provider)
            self.page.locator("#sm-cost-box .sm-cost-value").wait_for(timeout=10000)
            self.assertIn("$", self.page.locator("#sm-cost-box").inner_text())

        model_values = self.page.locator("#sm-model-select option").evaluate_all(
            "els => els.map(e => e.value)"
        )
        self.assertIn("google/gemini-3.8-flash", model_values)
        self.assertIn("anthropic/claude-sonnet-5.5", model_values)
        self.assertIn("deepseek/deepseek-v4.1-flash", model_values)

        self.page.locator("#sm-batch-check").click()
        self.page.locator("#sm-cost-box .sm-cost-value").wait_for(timeout=10000)
        self.assertIn("$", self.page.locator("#sm-cost-box").inner_text())

    def test_05_story_bible_and_glossary_crud(self) -> None:
        self.page.goto(f"{self._base_url}/#/bible/demo_book", wait_until="networkidle")
        self.page.locator('[data-bb-tab="characters"]').click()
        self.page.locator("#bb-add-char-btn").click()
        self.page.locator("#bb-m-char-zh").fill("苏晚晴")
        self.page.locator("#bb-m-char-en").fill("Su Wanqing")
        self.page.locator("#bb-m-char-strict").uncheck()
        self.page.locator("#bb-m-char-save").click()

        self.page.get_by_text("Su Wanqing").wait_for()
        self.page.get_by_text("Reference").first.wait_for()

        self.page.locator('[data-bb-tab="lore"]').click()
        self.page.locator("#bb-add-lore-btn").click()
        self.page.locator("#bb-m-lore-zh").fill("灵玉简")
        self.page.locator("#bb-m-lore-en").fill("Spirit Jade Slip")
        self.page.locator("#bb-m-lore-topic").fill("artifacts")
        self.page.locator("#bb-m-lore-save").click()

        self.page.get_by_text("Spirit Jade Slip").wait_for()

        self.page.reload(wait_until="networkidle")
        self.page.locator('[data-bb-tab="characters"]').click()
        self.page.get_by_text("Su Wanqing").wait_for()
        self.page.locator('[data-bb-tab="lore"]').click()
        self.page.get_by_text("Spirit Jade Slip").wait_for()

    def test_06_reader_bilingual_and_inline_edit(self) -> None:
        self.page.goto(f"{self._base_url}/#/simple/book/demo_book/read", wait_until="networkidle")
        self.page.get_by_text("mossy bluestone steps").wait_for()

        self.page.locator("#sm-split-toggle").click()
        self.page.locator(".sm-reader-split").wait_for()
        self.page.get_by_text("林默站在青石台阶前").wait_for()

        self.page.locator("#sm-edit-toggle").click()
        edited_text = (
            "## Chapter 1: Stepping Through the Mountain Gate\n\n"
            "Lin Mo stood at the top of the polished marble steps and breathed in the mountain mist."
        )
        self.page.locator("#sm-edit-textarea").fill(edited_text)
        self.page.locator("#sm-edit-save").click()

        self.page.get_by_text("polished marble steps").wait_for()
        self.page.reload(wait_until="networkidle")
        self.page.get_by_text("polished marble steps").wait_for()

    def test_07_prompt_inspector_modal(self) -> None:
        self.page.goto(f"{self._base_url}/#/reader/demo_book/1", wait_until="networkidle")
        self.page.locator("#reader-inspect-prompt-btn").wait_for()
        self.page.locator("#reader-inspect-prompt-btn").click()

        prompt_body = self.page.locator("#reader-prompt-body")
        prompt_body.locator(".reader-prompt-stats").wait_for(timeout=10000)
        text = prompt_body.inner_text()
        self.assertIn("tokens", text)
        self.assertIn("Lookahead:", text)
        self.assertIn("Lin Mo", text)

    def test_08_simple_and_advanced_studio_navigation(self) -> None:
        self.page.goto(self._base_url, wait_until="networkidle")
        self.page.locator("#simple-to-advanced-btn").click()
        self.page.locator("#advanced-topbar").wait_for()

        for route_name in ("library", "pipeline", "bible", "reader", "settings"):
            self.page.locator(f'#sidebar-nav .nav-item[data-route="{route_name}"]').click()
            self.page.locator("#view-root").wait_for()
            self.assertIn(f"#/{route_name}", self.page.url)

        self.page.locator("#advanced-to-simple-btn").click()
        self.page.locator("#simple-topbar").wait_for()
        self.page.get_by_role("heading", name="Translate & Read Your Books").wait_for()

    def test_09_v13_key_test_append_chapters_budget_cap_and_quit_modal(self) -> None:
        # 1. API Key modal Test button checks missing key cleanly
        self.page.goto(self._base_url, wait_until="networkidle")
        self.page.locator("#simple-keys-btn").click()
        self.page.locator('[data-key-test="gemini"]').click()
        self.page.locator('[data-key-status="gemini"]').get_by_text("Paste or save an API key first").wait_for()
        self.page.get_by_role("button", name="Done").click()

        # 2. + Add Chapters modal appends a new chapter & updates count
        self.page.goto(f"{self._base_url}/#/simple/book/demo_book/translate", wait_until="networkidle")
        self.page.locator("#sm-append-chapters-btn").wait_for()
        self.page.locator("#sm-max-cost-input").fill("2.50")
        self.assertEqual(self.page.locator("#sm-max-cost-input").input_value(), "2.50")

        self.page.locator("#sm-append-chapters-btn").click()
        self.page.locator("#sm-append-tab-paste").click()
        self.page.locator("#sm-append-paste-text").fill(
            "第3章 初探灵脉\n林默沿着石阶而下，发现山腹中竟有一座古阵。"
        )
        self.page.locator("#sm-append-submit-btn").click()
        self.page.locator(".sm-book-header-sub", has_text="3 chapters").wait_for(timeout=10000)

        # 3. Quit button opens confirmation modal and cancels cleanly
        self.page.locator("#simple-quit-btn").click()
        self.page.get_by_role("heading", name="Quit LoreLock Studio?").wait_for()
        self.page.locator("#ll-quit-cancel").click()

    def test_10_v151_typography_readalong_tooltips_and_graph_light_mode(self) -> None:
        # 1. Advanced Reader renders Live Read-Along bar & preserves Aa Typography across reload
        self.page.goto(f"{self._base_url}/#/reader/demo_book/1", wait_until="networkidle")
        self.page.locator("#reader-readalong-bar").wait_for(timeout=10000)
        self.assertIn("2 synced lines", self.page.locator("#reader-readalong-status").inner_text())

        self.page.locator("#reader-typo-btn").click()
        self.page.locator("#reader-typo-family").select_option("dyslexic")
        self.page.locator("#reader-typo-lh").fill("1.95")
        self.page.locator("#reader-typo-lh").dispatch_event("input")
        self.page.locator("#reader-typo-width").fill("820")
        self.page.locator("#reader-typo-width").dispatch_event("input")
        self.page.get_by_role("button", name="Done").click()

        self.page.reload(wait_until="networkidle")
        self.page.locator(".reader-stage").wait_for(timeout=10000)
        stage_style = self.page.locator(".reader-stage").get_attribute("style") or ""
        self.assertIn("--reader-line-height: 1.95", stage_style)
        self.assertIn("--reader-max-width: 820px", stage_style)
        self.assertIn("OpenDyslexic", stage_style)

        # 2. Spoiler-Safe Lore Tooltips match apostrophe terms & show incoming relationship source (on Ch 2)
        self.page.goto(f"{self._base_url}/#/reader/demo_book/2", wait_until="networkidle")
        heaven_chip = self.page.locator(".lore-term-chip", has_text="Heaven's Dao").first
        heaven_chip.wait_for(timeout=10000)
        heaven_chip.click()
        self.page.get_by_text("Supreme natural law").wait_for(timeout=5000)
        self.page.keyboard.press("Escape")

        lin_chip = self.page.locator(".lore-term-chip", has_text="Lin Mo").first
        lin_chip.wait_for(timeout=10000)
        lin_chip.click()
        self.page.get_by_text("Known Relationships").wait_for(timeout=5000)
        modal_text = self.page.locator("#modal-root").inner_text()
        self.assertIn("Master Xuanji", modal_text)
        self.page.keyboard.press("Escape")

        # 3. Story Bible Relationship Graph uses theme-aware text fills in Light Mode
        self.page.goto(f"{self._base_url}/#/bible/demo_book", wait_until="networkidle")
        self.page.locator('[data-bb-tab="graph"]').click()
        svg = self.page.locator(".bb-graph-svg")
        svg.wait_for(timeout=10000)
        svg_html = svg.inner_html()
        self.assertNotIn('fill="#cbd5e1"', svg_html)
        self.assertNotIn('fill="#e2e8f0"', svg_html)
        self.assertIn("var(--text-", svg_html)

    def test_11_v160_bilingual_modal_bible_rel_and_settings_lan_opds(self) -> None:
        # 1. Bilingual EPUB Export Options Modal (Interleaved vs Tap-to-Reveal, Ruby, Tooltips)
        self.page.goto(f"{self._base_url}/#/reader/demo_book/2", wait_until="networkidle")
        self.page.locator("#reader-tools-menu-btn").wait_for(timeout=10000)
        self.page.locator("#reader-tools-menu-btn").click()
        self.page.locator("#reader-bilingual-epub-btn").click()
        self.page.locator("#modal-root").get_by_text("Tap-to-Reveal").wait_for(timeout=5000)
        self.page.keyboard.press("Escape")

        # 2. Story Bible Graph tab exposes + Add Relationship button & modal
        self.page.goto(f"{self._base_url}/#/bible/demo_book", wait_until="networkidle")
        self.page.locator('[data-bb-tab="graph"]').click()
        self.page.locator("#bb-add-rel-btn").wait_for(timeout=10000)
        self.page.locator("#bb-add-rel-btn").click()
        self.page.locator("#modal-root").get_by_text("Relationship", exact=False).first.wait_for(timeout=5000)
        self.page.keyboard.press("Escape")

        # 3. Settings exposes Local OpenAI-Compatible config, inline Test Key/Connection & LAN/OPDS panel
        self.page.goto(f"{self._base_url}/#/settings", wait_until="networkidle")
        self.page.get_by_text("Test Connection").wait_for(timeout=10000)
        self.page.locator('[data-settings-tab="system"]').click()
        self.page.get_by_text("LAN Share, Mobile QR & OPDS Catalog").wait_for(timeout=10000)

        # 4. Pipeline exposes Translation Style Preset & local provider
        self.page.goto(f"{self._base_url}/#/pipeline", wait_until="networkidle")
        self.page.locator("#cfg-style-profile").wait_for(timeout=10000)


if __name__ == "__main__":
    unittest.main()
