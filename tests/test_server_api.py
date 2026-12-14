"""End-to-end HTTP/SSE integration tests for LoreLock v3.0 Studio server."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from server.app import LoreLockServer  # noqa: E402

FAKE_GEMINI_KEY = "AIzaFakeSecretKey1234567890"
ENV_KEYS_TO_RESTORE = (
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "LOCAL_API_KEY",
    "LOCAL_BASE_URL",
    "DEEPSEEK_BASE_URL",
)

# Minimal valid 1x1 transparent PNG
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR"
    b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
    b"\x00\x00\x00\x0bIDATx\x9cc`\x00\x02\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _seed_workspace(root: Path) -> None:
    """Populate an isolated LoreLock workspace directory with realistic fixtures."""
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )

    (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)

    web_dir = root / "web"
    (web_dir / "js").mkdir(parents=True, exist_ok=True)
    (web_dir / "styles").mkdir(parents=True, exist_ok=True)
    (web_dir / "index.html").write_text(
        "<!doctype html><html><head><title>LoreLock Studio</title></head><body><h1>LoreLock</h1></body></html>\n",
        encoding="utf-8",
    )
    (web_dir / "js" / "app.js").write_text("console.log('lorelock');\n", encoding="utf-8")
    (web_dir / "styles" / "theme.css").write_text("body { margin: 0; }\n", encoding="utf-8")

    (root / ".env").write_text(
        "# LoreLock Studio test credentials\n"
        f"GEMINI_API_KEY={FAKE_GEMINI_KEY}\n"
        "# Keep this comment intact\n"
        "ANTHROPIC_API_KEY=\n",
        encoding="utf-8",
    )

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

    calques = {
        "不由得": "avoid mechanical 'couldn't help but'; use natural phrasing",
        "倒吸一口凉气": "avoid literal 'sucked in a breath of cold air'; use 'gasped'",
    }
    (root / "calques.json").write_text(
        json.dumps(calques, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    book_dir = root / "work" / "demo_book"
    book_dir.mkdir(parents=True, exist_ok=True)

    ch1_zh = (
        "林默站在青石台阶前，抬头望向云雾缭绕的问道宗山门。\n\n"
        "他握紧袖中的炼气玉佩，心中默念师尊临行前的嘱托，踏步走入山门之中。"
    )
    ch2_zh = (
        "大殿之内烛火微明，数名外门弟子早已肃立两侧。\n\n"
        "执事长老翻开名册，淡淡扫了林默一眼，宣布明日清晨前往镇妖关历练。"
    )
    chapters = [
        {
            "index": 1,
            "title": "第1章 踏入山门",
            "text": ch1_zh,
            "hanzi_count": 62,
        },
        {
            "index": 2,
            "title": "第2章 镇妖之令",
            "text": ch2_zh,
            "hanzi_count": 61,
        },
    ]
    (book_dir / "chapters.json").write_text(
        json.dumps(chapters, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    story_bible = {
        "world_profile": {
            "genre": "Xianxia",
            "tone": "Grounded, atmospheric cultivation drama",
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
                "address_notes": "Referred to as Junior Brother by senior disciples.",
                "speech_style": "Measured and composed.",
            },
            {
                "zh": "玄机子",
                "en": "Master Xuanji",
                "aliases": [],
                "gender": "male",
                "role": "Sect Elder",
                "address_notes": "Addressed as Elder Xuanji.",
                "speech_style": "Brief and authoritative.",
            },
        ],
        "hierarchies": [
            {
                "name": "Cultivation Realms",
                "tiers": [
                    {"order": 1, "zh": "炼气期", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基期", "en": "Foundation Establishment"},
                ],
            }
        ],
        "lore_entries": [
            {
                "topic": "locations",
                "zh": "镇妖关",
                "en": "Demon-Suppressing Pass",
                "usage_note": "Northern frontier fortress.",
            }
        ],
        "chapter_recaps": [
            {"index": 1, "recap": "Lin Mo arrives at the Dao-Seeking Sect mountain gate."},
            {"index": 2, "recap": "The steward elder orders Lin Mo to march to Demon-Suppressing Pass."},
        ],
    }
    (book_dir / "story_bible.json").write_text(
        json.dumps(story_bible, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    ch1_tr = (
        "## Chapter 1: Stepping Through the Mountain Gate\n\n"
        "Lin Mo stood before the mossy bluestone steps and lifted his gaze toward the mist-wreathed gate of the Dao-Seeking Sect [TL: A traditional mountain cultivation sect].\n\n"
        "Tightening his fingers around the Qi Condensation jade pendant hidden inside his sleeve, he recalled his master's parting charge and strode steadily beneath the stone archway."
    )
    ch2_tr = (
        "## Chapter 2: Decree of Demon-Suppressing Pass\n\n"
        "Inside the great hall, candle flames flickered softly while several outer disciples already stood in silent rows along both sides.\n\n"
        "The steward elder turned a page of the register, cast a calm glance over Lin Mo, and announced that the expedition to Demon-Suppressing Pass would depart at dawn tomorrow."
    )
    translated_payload = {
        "metadata": {
            "total_chapters": 2,
            "estimated_cost_usd": 0.04,
            "qa_summary": {
                "passed_first_try": 1,
                "auto_healed": 1,
                "flagged": 0,
            },
        },
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 踏入山门",
                "hanzi_count": 62,
                "english_word_count": 56,
                "completeness_ratio": 0.9032,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "initial_qa_issues": [],
                "retries": 0,
                "tl_notes": [
                    {
                        "term": "Dao-Seeking Sect",
                        "note": "A traditional mountain cultivation sect",
                    }
                ],
                "matched_context": {"characters": ["Lin Mo"]},
                "translation": ch1_tr,
            },
            {
                "index": 2,
                "source_title": "第2章 镇妖之令",
                "hanzi_count": 61,
                "english_word_count": 48,
                "completeness_ratio": 0.7869,
                "qa_status": "auto_healed",
                "qa_issues": [],
                "initial_qa_issues": ["Minor cadence adjustment"],
                "retries": 1,
                "tl_notes": [],
                "matched_context": {"characters": ["Lin Mo"], "lore": ["Demon-Suppressing Pass"]},
                "translation": ch2_tr,
            },
        ],
    }
    (book_dir / "translated.json").write_text(
        json.dumps(translated_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (book_dir / "translated.md").write_text(
        f"{ch1_tr}\n\n---\n\n{ch2_tr}\n",
        encoding="utf-8",
    )
    (book_dir / "factory.log").write_text(
        "[2026-12-12T00:00:00Z] Ingest complete (2 chapters)\n"
        "[2026-12-12T00:01:00Z] Pass 1 Story Bible complete\n"
        "[2026-12-12T00:02:00Z] Pass 2 translation complete\n",
        encoding="utf-8",
    )

    factory_state = {
        "version": 1,
        "updated_at": "2026-12-12T00:02:00Z",
        "budget_cap_usd": 95.0,
        "cumulative_spend_usd": 0.04,
        "books": {
            "demo_book": {
                "meta": catalog[0],
                "status": "PASS2_DONE",
                "stages_completed": ["INGEST", "PASS1", "PASS2"],
                "chapters_count": 2,
                "english_words": 104,
                "costs": {
                    "pass1_usd": 0.01,
                    "pass2_usd": 0.03,
                    "total_usd": 0.04,
                },
                "updated_at": "2026-12-12T00:02:00Z",
            }
        },
    }
    (root / "work" / "factory_state.json").write_text(
        json.dumps(factory_state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


class ServerApiIntegrationTests(unittest.TestCase):
    """End-to-end integration test suite for LoreLockServer HTTP and SSE endpoints."""

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in ENV_KEYS_TO_RESTORE}
        for k in ENV_KEYS_TO_RESTORE:
            os.environ.pop(k, None)

        self._saved_sys_path = list(sys.path)
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        _seed_workspace(self.root)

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
            for k, val in self._saved_env.items():
                if val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = val
            self._tmpdir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        raw_body: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, dict[str, str], bytes]:
        url = f"{self.base_url}{path}"
        req_headers = dict(headers or {})
        data: bytes | None = raw_body
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, resp_headers, resp.read()
        except urllib.error.HTTPError as err:
            resp_headers = {k.lower(): v for k, v in err.headers.items()}
            return err.code, resp_headers, err.read()

    def _json_request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        raw_body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        status, _, body = self._request(
            method,
            path,
            json_body=json_body,
            raw_body=raw_body,
            headers=headers,
        )
        parsed = json.loads(body.decode("utf-8")) if body else None
        return status, parsed

    def test_01_health_dashboard_and_static_web(self) -> None:
        status, _, html_bytes = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"LoreLock", html_bytes)

        status, health = self._json_request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["books_count"], 1)
        self.assertEqual(health["active_jobs"], 0)

        status, dash = self._json_request("GET", "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(dash["totals"]["books"], 1)
        self.assertEqual(dash["totals"]["total_chapters"], 2)
        self.assertEqual(dash["totals"]["total_english_words"], 104)
        self.assertEqual(dash["books"][0]["slug"], "demo_book")
        self.assertEqual(dash["books"][0]["english_words"], 104)

    def test_02_catalog_crud_and_inbox_upload(self) -> None:
        status, cat = self._json_request("GET", "/api/catalog")
        self.assertEqual(status, 200)
        self.assertEqual(cat["count"], 1)

        status, created = self._json_request(
            "POST",
            "/api/catalog",
            json_body={
                "slug": "extra_novel",
                "zh_title": "青云志",
                "en_title": "Azure Cloud",
                "author": "Test Author",
                "genre": "Xianxia",
                "book_id": "20002",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["book"]["slug"], "extra_novel")

        status, updated = self._json_request(
            "PUT",
            "/api/catalog/extra_novel",
            json_body={"en_title": "Azure Cloud Chronicles", "genre": "Xuanhuan"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["book"]["en_title"], "Azure Cloud Chronicles")
        self.assertEqual(updated["book"]["genre"], "Xuanhuan")

        status, deleted = self._json_request("DELETE", "/api/catalog/extra_novel")
        self.assertEqual(status, 200)
        self.assertEqual(deleted["deleted"], "extra_novel")

        # JSON inbox upload
        status, up_json = self._json_request(
            "POST",
            "/api/inbox/upload",
            json_body={
                "filename": "json_upload.txt",
                "slug": "json_novel",
                "content": "第1章 测试\n\n这是测试内容。",
            },
        )
        self.assertEqual(status, 201)
        self.assertTrue(up_json["staged"])
        self.assertEqual(up_json["slug"], "json_novel")
        self.assertTrue((self.root / "raw" / "json_novel" / "json_novel.txt").is_file())

        # Raw binary X-Filename upload
        raw_txt = "第1章 二进制上传\n\n测试正文。".encode("utf-8")
        status, up_bin = self._json_request(
            "POST",
            "/api/inbox/upload?slug=bin_novel",
            raw_body=raw_txt,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Filename": urllib.parse.quote("二进制小说.txt"),
            },
        )
        self.assertEqual(status, 201)
        self.assertTrue(up_bin["staged"])
        self.assertEqual(up_bin["slug"], "bin_novel")
        self.assertEqual(
            (self.root / "raw" / "bin_novel" / "bin_novel.txt").read_bytes(),
            raw_txt,
        )

    def test_03_book_detail_log_cover_export_and_download(self) -> None:
        status, detail = self._json_request("GET", "/api/books/demo_book")
        self.assertEqual(status, 200)
        self.assertEqual(detail["slug"], "demo_book")
        self.assertEqual(detail["bible_summary"]["character_count"], 2)

        status, log_res = self._json_request("GET", "/api/books/demo_book/log?lines=2")
        self.assertEqual(status, 200)
        self.assertTrue(log_res["exists"])
        self.assertEqual(log_res["total_lines"], 3)
        self.assertEqual(len(log_res["lines"]), 2)

        # Auto-generated cover PNG
        status, hdrs, png_bytes = self._request("GET", "/api/books/demo_book/cover")
        self.assertEqual(status, 200)
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn("image/png", hdrs.get("content-type", ""))

        # POST auto cover JSON mode
        status, cov_auto = self._json_request(
            "POST",
            "/api/books/demo_book/cover",
            json_body={"mode": "auto", "theme": "xianxia"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(cov_auto["slug"], "demo_book")

        # Export all 4 formats and download each
        formats = ["epub", "html", "bilingual_html", "bilingual_md"]
        status, exp = self._json_request(
            "POST",
            "/api/books/demo_book/export",
            json_body={"formats": formats},
        )
        self.assertEqual(status, 200)
        for fmt in formats:
            self.assertIn(fmt, exp["exported"])

        status, hdrs, epub_bytes = self._request("GET", "/api/books/demo_book/download/epub")
        self.assertEqual(status, 200)
        self.assertTrue(epub_bytes.startswith(b"PK\x03\x04"))
        self.assertIn("attachment;", hdrs.get("content-disposition", ""))

        status, _, html_bytes = self._request("GET", "/api/books/demo_book/download/html")
        self.assertEqual(status, 200)
        self.assertIn(b"<!DOCTYPE html>", html_bytes)
        self.assertIn(b"Seeking Immortality", html_bytes)

        status, _, bi_html = self._request("GET", "/api/books/demo_book/download/bilingual_html")
        self.assertEqual(status, 200)
        self.assertIn("林默".encode("utf-8"), bi_html)
        self.assertIn(b"Lin Mo", bi_html)

        status, _, bi_md = self._request("GET", "/api/books/demo_book/download/bilingual_md")
        self.assertEqual(status, 200)
        self.assertIn("林默".encode("utf-8"), bi_md)
        self.assertIn(b"Lin Mo", bi_md)

    def test_03b_binary_cover_upload(self) -> None:
        # POST binary PNG cover upload
        status, cov_up = self._json_request(
            "POST",
            "/api/books/demo_book/cover",
            raw_body=TINY_PNG,
            headers={"Content-Type": "image/png"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(cov_up["size_bytes"], len(TINY_PNG))
        self.assertEqual(
            (self.root / "work" / "demo_book" / "cover.png").read_bytes(),
            TINY_PNG,
        )

    def test_04_story_bible_endpoints_and_backups(self) -> None:
        bible_path = self.root / "work" / "demo_book" / "story_bible.json"
        bak_path = self.root / "work" / "demo_book" / "story_bible.json.bak"

        status, bible_resp = self._json_request("GET", "/api/books/demo_book/bible")
        self.assertEqual(status, 200)
        self.assertTrue(bible_resp["exists"])
        bible_data = bible_resp["bible"]

        # PUT full bible
        bible_data["world_profile"]["tone"] = "Epic xianxia chronicle"
        status, put_res = self._json_request(
            "PUT",
            "/api/books/demo_book/bible",
            json_body=bible_data,
        )
        self.assertEqual(status, 200)
        self.assertTrue(put_res["saved"])
        self.assertTrue(bak_path.is_file())

        # PUT world-profile
        status, wp_res = self._json_request(
            "PUT",
            "/api/books/demo_book/bible/world-profile",
            json_body={"genre": "Xianxia", "tone": "Sharp and mythic"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(wp_res["world_profile"]["tone"], "Sharp and mythic")

        # POST & DELETE character with Chinese characters
        status, ch_add = self._json_request(
            "POST",
            "/api/books/demo_book/bible/characters",
            json_body={
                "zh": "苏婉清",
                "en": "Su Wanqing",
                "aliases": ["婉清"],
                "gender": "female",
                "role": "Senior Sister",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(ch_add["character"]["en"], "Su Wanqing")

        encoded_char = urllib.parse.quote("苏婉清", safe="")
        status, ch_del = self._json_request(
            "DELETE",
            f"/api/books/demo_book/bible/characters/{encoded_char}",
        )
        self.assertEqual(status, 200)
        self.assertEqual(ch_del["deleted"], "苏婉清")

        # POST & DELETE hierarchy
        status, h_add = self._json_request(
            "POST",
            "/api/books/demo_book/bible/hierarchies",
            json_body={
                "name": "Sword Ranks",
                "tiers": [{"order": 1, "zh": "剑意", "en": "Sword Intent"}],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(h_add["hierarchy"]["name"], "Sword Ranks")

        encoded_hier = urllib.parse.quote("Sword Ranks", safe="")
        status, h_del = self._json_request(
            "DELETE",
            f"/api/books/demo_book/bible/hierarchies/{encoded_hier}",
        )
        self.assertEqual(status, 200)
        self.assertEqual(h_del["deleted"], "Sword Ranks")

        # POST & DELETE lore with Chinese characters
        status, l_add = self._json_request(
            "POST",
            "/api/books/demo_book/bible/lore",
            json_body={
                "topic": "artifacts",
                "zh": "玄天剑",
                "en": "Mystic Heaven Sword",
                "usage_note": "Ancestral sect blade",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(l_add["lore_entry"]["en"], "Mystic Heaven Sword")

        encoded_lore = urllib.parse.quote("玄天剑", safe="")
        status, l_del = self._json_request(
            "DELETE",
            f"/api/books/demo_book/bible/lore/{encoded_lore}",
        )
        self.assertEqual(status, 200)
        self.assertEqual(l_del["deleted"], "玄天剑")

        # PUT recap and verify .bak backup
        bak_path.unlink(missing_ok=True)
        status, recap_res = self._json_request(
            "PUT",
            "/api/books/demo_book/bible/recaps/1",
            json_body={"recap": "Lin Mo enters the mountain gate carrying his jade pendant."},
        )
        self.assertEqual(status, 200)
        self.assertEqual(recap_res["recap"]["index"], 1)
        self.assertTrue(bak_path.is_file())
        saved_bible = json.loads(bible_path.read_text(encoding="utf-8"))
        self.assertEqual(
            saved_bible["chapter_recaps"][0]["recap"],
            "Lin Mo enters the mountain gate carrying his jade pendant.",
        )

    def test_05_reader_chapters_audit_and_edit_side_effects(self) -> None:
        # Pagination, status filter, search
        status, page1 = self._json_request(
            "GET", "/api/books/demo_book/chapters?page=1&page_size=1"
        )
        self.assertEqual(status, 200)
        self.assertEqual(page1["total"], 2)
        self.assertEqual(len(page1["chapters"]), 1)
        self.assertEqual(page1["chapters"][0]["index"], 1)

        status, filtered = self._json_request(
            "GET", "/api/books/demo_book/chapters?status=auto_healed"
        )
        self.assertEqual(status, 200)
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["chapters"][0]["index"], 2)

        status, searched = self._json_request(
            "GET", "/api/books/demo_book/chapters?search=Expedition"
        )
        self.assertEqual(status, 200)
        self.assertEqual(searched["total"], 1)
        self.assertEqual(searched["chapters"][0]["index"], 2)

        # Single chapter GET
        status, ch1 = self._json_request("GET", "/api/books/demo_book/chapters/1")
        self.assertEqual(status, 200)
        self.assertEqual(ch1["index"], 1)
        self.assertIn("林默", ch1["raw_text"])
        self.assertEqual(len(ch1["tl_notes"]), 1)

        # Chapter PUT -> QA recompute + .bak + translated.md update
        new_translation = (
            "## Chapter 1: Entering the Ancient Gate\n\n"
            "Lin Mo paused at the foot of the weathered bluestone stairway and gazed upward toward the cloud-shrouded archway of the Dao-Seeking Sect.\n\n"
            "Clasping the cool Qi Condensation jade pendant tucked deep inside his sleeve, he repeated his master's final instructions in silence and stepped firmly past the threshold."
        )
        status, ch_put = self._json_request(
            "PUT",
            "/api/books/demo_book/chapters/1",
            json_body={
                "translation": new_translation,
                "tl_notes": [{"term": "Threshold", "note": "Outer sect boundary"}],
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(ch_put["saved"])
        self.assertEqual(ch_put["chapter"]["qa_status"], "passed_first_try")
        self.assertGreater(ch_put["chapter"]["english_word_count"], 40)
        self.assertTrue((self.root / "work" / "demo_book" / "translated.json.bak").is_file())
        md_text = (self.root / "work" / "demo_book" / "translated.md").read_text(encoding="utf-8")
        self.assertIn("Entering the Ancient Gate", md_text)

        # Book audit endpoint
        status, audit_res = self._json_request("GET", "/api/books/demo_book/audit")
        self.assertEqual(status, 200)
        self.assertEqual(audit_res["slug"], "demo_book")
        self.assertIn("report", audit_res)
        self.assertIn("report_text", audit_res)

    def test_06_estimate_calques_settings_and_security(self) -> None:
        # Estimate compare_all
        status, est = self._json_request(
            "POST",
            "/api/estimate",
            json_body={"slug": "demo_book", "compare_all": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(est["slug"], "demo_book")
        self.assertIn("profiles", est)
        self.assertTrue(len(est["profiles"]) >= 1)

        # Calques GET & PUT
        status, calq = self._json_request("GET", "/api/calques")
        self.assertEqual(status, 200)
        self.assertEqual(calq["count"], 2)

        status, calq_put = self._json_request(
            "PUT",
            "/api/calques",
            json_body={"calques": {"面色一变": "use 'paled' or 'expressions hardened'"}},
        )
        self.assertEqual(status, 200)
        self.assertEqual(calq_put["count"], 1)
        self.assertTrue((self.root / "calques.json.bak").is_file())

        # Settings GET: raw secret must NEVER appear
        status, raw_body_headers, raw_settings_bytes = self._request("GET", "/api/settings/providers")
        self.assertEqual(status, 200)
        raw_settings_text = raw_settings_bytes.decode("utf-8")
        self.assertNotIn(FAKE_GEMINI_KEY, raw_settings_text)
        settings = json.loads(raw_settings_text)
        self.assertTrue(settings["providers"]["gemini"]["has_key"])
        self.assertEqual(settings["providers"]["gemini"]["masked_key"], "AIza...7890")

        # Settings PUT: preserve comments, blank key must NOT overwrite existing key
        status, updated_settings = self._json_request(
            "PUT",
            "/api/settings/providers",
            json_body={
                "providers": {
                    "gemini": {"api_key": ""},
                    "deepseek": {"api_key": "sk-deepseek-test-9999"},
                },
                "budget_cap_usd": 120.0,
                "default_provider": "gemini",
                "default_service_tier": "flex",
            },
        )
        self.assertEqual(status, 200)
        self.assertNotIn(FAKE_GEMINI_KEY, json.dumps(updated_settings))
        self.assertNotIn("sk-deepseek-test-9999", json.dumps(updated_settings))
        self.assertEqual(updated_settings["providers"]["gemini"]["masked_key"], "AIza...7890")
        self.assertEqual(updated_settings["providers"]["deepseek"]["masked_key"], "sk-d...9999")
        self.assertEqual(updated_settings["budget_cap_usd"], 120.0)

        env_text = (self.root / ".env").read_text(encoding="utf-8")
        self.assertIn("# LoreLock Studio test credentials", env_text)
        self.assertIn("# Keep this comment intact", env_text)
        self.assertNotIn(FAKE_GEMINI_KEY, env_text)
        self.assertNotIn("sk-deepseek-test-9999", env_text)
        self.assertFalse((self.root / ".env.bak").exists())

        import secret_store

        vault_secrets = secret_store.load_secrets(self.root, auto_migrate=False)
        self.assertEqual(vault_secrets.get("GEMINI_API_KEY"), FAKE_GEMINI_KEY)
        self.assertEqual(vault_secrets.get("DEEPSEEK_API_KEY"), "sk-deepseek-test-9999")

        del_status, after_delete = self._json_request("DELETE", "/api/settings/providers/deepseek")
        self.assertEqual(del_status, 200)
        self.assertFalse(after_delete["providers"]["deepseek"]["has_key"])
        self.assertTrue(after_delete["providers"]["gemini"]["has_key"])

        # Security: invalid slug / path traversal
        for method, bad_path in (
            ("GET", "/api/books/../etc"),
            ("GET", "/api/books/..%2F.."),
            ("GET", "/api/books/bad%20slug!"),
            ("DELETE", "/api/catalog/..%2F.."),
            ("GET", "/../.env"),
        ):
            bad_status, _, _ = self._request(method, bad_path)
            self.assertIn(
                bad_status,
                (400, 404),
                f"Expected 400 or 404 for {method} {bad_path}, got {bad_status}",
            )

    def test_07_job_lifecycle_and_sse_stream(self) -> None:
        status, started = self._json_request(
            "POST",
            "/api/jobs",
            json_body={"job_type": "audit", "slug": "demo_book"},
        )
        self.assertEqual(status, 201)
        job_id = started["job_id"]

        status, listing = self._json_request("GET", "/api/jobs?slug=demo_book")
        self.assertEqual(status, 200)
        self.assertTrue(any(j["job_id"] == job_id for j in listing["jobs"]))

        deadline = time.monotonic() + 15.0
        final_job: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            poll_status, job_info = self._json_request("GET", f"/api/jobs/{job_id}")
            self.assertEqual(poll_status, 200)
            if job_info["status"] in ("completed", "failed", "cancelled"):
                final_job = job_info
                break
            time.sleep(0.1)

        self.assertIsNotNone(final_job, "Audit job did not reach terminal status in time")
        assert final_job is not None
        self.assertEqual(final_job["status"], "completed", f"Job error: {final_job.get('error')}")
        self.assertEqual(final_job["exit_code"], 0)

        req = urllib.request.Request(
            f"{self.base_url}/api/jobs/{job_id}/stream", method="GET"
        )
        events: list[tuple[str, dict[str, Any]]] = []
        with self._opener.open(req, timeout=10.0) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", (resp.headers.get("Content-Type") or ""))
            cur_event = ""
            cur_data_lines: list[str] = []
            while True:
                raw_line = resp.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8").rstrip("\r\n")
                if line == "":
                    if cur_event:
                        payload_obj = json.loads("\n".join(cur_data_lines)) if cur_data_lines else {}
                        events.append((cur_event, payload_obj))
                        if cur_event == "status" and payload_obj.get("status") in (
                            "completed",
                            "failed",
                            "cancelled",
                        ):
                            break
                    cur_event = ""
                    cur_data_lines = []
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith("event: "):
                    cur_event = line[len("event: ") :].strip()
                elif line.startswith("data: "):
                    cur_data_lines.append(line[len("data: ") :])

        self.assertTrue(any(name == "log" and "line" in data for name, data in events))
        status_events = [data for name, data in events if name == "status"]
        self.assertTrue(status_events)
        self.assertEqual(status_events[-1]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
