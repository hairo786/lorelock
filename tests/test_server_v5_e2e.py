"""End-to-end HTTP integration tests for LoreLock Studio v5.0 features."""

from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
WEB_DIR = REPO_ROOT / "web"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from server.app import LoreLockServer  # noqa: E402

ENV_KEYS_TO_RESTORE = (
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "LOCAL_API_KEY",
    "LOCAL_BASE_URL",
    "DEEPSEEK_BASE_URL",
)


def _seed_v5_workspace(root: Path) -> None:
    """Populate an isolated LoreLock v5.0 workspace fixture."""
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(WEB_DIR, root / "web")
    (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)
    (root / ".env").write_text("GEMINI_API_KEY=AIzaFakeKey1234567890\n", encoding="utf-8")

    for cal_name in ("calques.json", "calques_ja.json", "calques_ko.json"):
        src_cal = REPO_ROOT / cal_name
        if src_cal.is_file():
            shutil.copy2(src_cal, root / cal_name)

    catalog = [
        {
            "slug": "demo_book",
            "zh_title": "问道长生",
            "en_title": "Seeking Immortality",
            "author": "墨羽",
            "genre": "Xianxia",
            "book_id": "10001",
            "source_lang": "zh",
        }
    ]
    (root / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    book_dir = root / "work" / "demo_book"
    book_dir.mkdir(parents=True, exist_ok=True)
    ch1_tr = "## Chapter 1: Stepping Through the Gate\n\nLin Mo stepped onto the stone path beneath the morning mist."
    ch2_tr = "## Chapter 2: Trial of the Pass\n\nCandlelight flickered inside the silent hall as the elder spoke."
    (book_dir / "translated.json").write_text(
        json.dumps(
            {
                "metadata": {"total_chapters": 2, "qa_summary": {"passed_first_try": 2, "auto_healed": 0, "flagged": 0}},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第1章",
                        "hanzi_count": 30,
                        "english_word_count": 11,
                        "completeness_ratio": 0.9,
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "translation": ch1_tr,
                    },
                    {
                        "index": 2,
                        "source_title": "第2章",
                        "hanzi_count": 30,
                        "english_word_count": 11,
                        "completeness_ratio": 0.9,
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "translation": ch2_tr,
                    },
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (book_dir / "translated.md").write_text(f"{ch1_tr}\n\n{ch2_tr}\n", encoding="utf-8")


class ServerV5E2ETests(unittest.TestCase):
    """End-to-end HTTP integration tests covering all 6 LoreLock v5.0 capabilities."""

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in ENV_KEYS_TO_RESTORE}
        for k in ENV_KEYS_TO_RESTORE:
            os.environ.pop(k, None)

        self._saved_sys_path = list(sys.path)
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        _seed_v5_workspace(self.root)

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
        headers: dict[str, str] | None = None,
        timeout: float = 20.0,
    ) -> tuple[int, dict[str, str], bytes]:
        url = f"{self.base_url}{path}"
        req_headers = dict(headers or {})
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()

    def _json_request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], Any]:
        status, resp_hdrs, body = self._request(method, path, json_body=json_body, headers=headers)
        parsed = json.loads(body.decode("utf-8")) if body else None
        return status, resp_hdrs, parsed

    def test_01_auth_rbac_opds_basic_and_per_user_library(self) -> None:
        # Initially auth disabled
        st, _, status_doc = self._json_request("GET", "/api/auth/status")
        self.assertEqual(st, 200)
        self.assertFalse(status_doc["auth_enabled"])
        self.assertTrue(status_doc["needs_setup"])

        # Bootstrap admin -> enables auth
        st, hdrs, setup_res = self._json_request(
            "POST",
            "/api/auth/setup",
            json_body={"username": "admin", "password": "AdminPass99", "display_name": "Boss"},
        )
        self.assertEqual(st, 201)
        self.assertTrue(setup_res["auth_enabled"])
        admin_cookie = hdrs.get("set-cookie", "").split(";", 1)[0]
        self.assertIn("lorelock_session=", admin_cookie)

        # Unauthenticated requests to protected routes are rejected with 401
        st, _, _ = self._json_request("GET", "/api/dashboard")
        self.assertEqual(st, 401)
        st, opds_hdrs, _ = self._request("GET", "/opds")
        self.assertEqual(st, 401)
        self.assertIn("basic", opds_hdrs.get("www-authenticate", "").lower())

        # Health remains public
        st, _, health = self._json_request("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(health["auth_enabled"])

        # Admin creates editor and reader users
        st, _, _ = self._json_request(
            "POST",
            "/api/auth/users",
            json_body={"username": "ed1", "password": "EditorPass99", "role": "editor"},
            headers={"Cookie": admin_cookie},
        )
        self.assertEqual(st, 201)
        st, _, _ = self._json_request(
            "POST",
            "/api/auth/users",
            json_body={"username": "rd1", "password": "ReaderPass99", "role": "reader"},
            headers={"Cookie": admin_cookie},
        )
        self.assertEqual(st, 201)

        # Login as reader
        st, _, rd_login = self._json_request(
            "POST",
            "/api/auth/login",
            json_body={"username": "rd1", "password": "ReaderPass99"},
        )
        self.assertEqual(st, 200)
        rd_bearer = {"Authorization": f"Bearer {rd_login['token']}"}

        # Reader can read dashboard, OPDS (Basic Auth), and update own bookshelf
        st, _, _ = self._json_request("GET", "/api/dashboard", headers=rd_bearer)
        self.assertEqual(st, 200)
        basic_hdr = base64.b64encode(b"rd1:ReaderPass99").decode("ascii")
        st, _, opds_xml = self._request("GET", "/opds", headers={"Authorization": f"Basic {basic_hdr}"})
        self.assertEqual(st, 200)
        self.assertIn(b"<feed", opds_xml)

        st, _, _ = self._json_request(
            "PUT",
            "/api/library/demo_book",
            json_body={"shelf": "reading", "current_chapter": 2, "favorite": True},
            headers=rd_bearer,
        )
        self.assertEqual(st, 200)

        # Reader is forbidden (403) from editor & admin mutations
        st, _, _ = self._json_request(
            "POST",
            "/api/jobs",
            json_body={"job_type": "audit", "slug": "demo_book"},
            headers=rd_bearer,
        )
        self.assertEqual(st, 403)
        st, _, _ = self._json_request("GET", "/api/settings/providers", headers=rd_bearer)
        self.assertEqual(st, 403)

        # Login as editor -> allowed to write calques/jobs, forbidden from admin users
        st, _, ed_login = self._json_request(
            "POST",
            "/api/auth/login",
            json_body={"username": "ed1", "password": "EditorPass99"},
        )
        self.assertEqual(st, 200)
        ed_bearer = {"Authorization": f"Bearer {ed_login['token']}"}
        st, _, _ = self._json_request("GET", "/api/auth/users", headers=ed_bearer)
        self.assertEqual(st, 403)

        # Bookshelf isolation: admin's library does not contain reader's bookmark/progress
        st, _, admin_lib = self._json_request("GET", "/api/library", headers={"Cookie": admin_cookie})
        self.assertEqual(st, 200)
        self.assertNotIn("demo_book", admin_lib.get("books", {}))

        # Disable auth again cleanly
        st, _, cfg = self._json_request(
            "PUT",
            "/api/auth/config",
            json_body={"auth_enabled": False},
            headers={"Cookie": admin_cookie},
        )
        self.assertEqual(st, 200)
        self.assertFalse(cfg["auth_enabled"])

    def test_02_multilang_acquire_and_calques_api(self) -> None:
        ja_text = (
            "第1話 転生の朝\n\n目を覚ますと、そこは見知らぬ異世界の森だった。魔法の気配が漂っている。\n\n"
            "第2話 最初の試練\n\n少年は剣を握りしめ、静かに森の奥へと歩き出した。\n"
        )
        st, _, prev = self._json_request(
            "POST",
            "/api/acquire/preview",
            json_body={"filename": "isekai.txt", "content": ja_text, "source_lang": "auto"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(prev["source_lang"], "ja")
        self.assertEqual(prev["chapters_detected"], 2)

        st, _, imported = self._json_request(
            "POST",
            "/api/acquire/import",
            json_body={
                "mode": "paste",
                "text": ja_text,
                "slug": "isekai_ja_demo",
                "en_title": "Isekai Dawn",
                "zh_title": "転生の朝",
                "source_lang": "ja",
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(imported["source_lang"], "ja")

        # Multi-language calques GET & PUT (?lang=ja / ?lang=ko)
        st, _, ja_calques = self._json_request("GET", "/api/calques?lang=ja")
        self.assertEqual(st, 200)
        self.assertEqual(ja_calques["lang"], "ja")
        self.assertGreater(ja_calques["count"], 10)

        st, _, ko_put = self._json_request(
            "PUT",
            "/api/calques?lang=ko",
            json_body={"calques": {"상태창": "Status Window"}},
        )
        self.assertEqual(st, 200)
        self.assertEqual(ko_put["lang"], "ko")
        self.assertEqual(ko_put["count"], 1)

    def test_05_audiobook_job_and_binary_downloads(self) -> None:
        st, _, backends = self._json_request("GET", "/api/audiobook/backends")
        self.assertEqual(st, 200)
        self.assertIn("edge", backends["backends"])
        self.assertIn("silent", backends["backends"])

        fmt = "both" if backends.get("ffmpeg_available") else "mp3_zip"
        st, _, job_res = self._json_request(
            "POST",
            "/api/jobs",
            json_body={
                "job_type": "audiobook",
                "slug": "demo_book",
                "options": {"backend": "silent", "format": fmt},
            },
        )
        self.assertEqual(st, 201)
        job_id = job_res["job_id"]

        deadline = time.monotonic() + 25.0
        final_job: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            _, _, info = self._json_request("GET", f"/api/jobs/{job_id}")
            if info["status"] in ("completed", "failed", "cancelled"):
                final_job = info
                break
            time.sleep(0.15)
        self.assertIsNotNone(final_job)
        self.assertEqual(final_job["status"], "completed", f"Audiobook error: {final_job.get('error')}")

        st, _, ab_status = self._json_request("GET", "/api/books/demo_book/audiobook")
        self.assertEqual(st, 200)
        self.assertTrue(ab_status["has_mp3_zip"])
        self.assertEqual(ab_status["cached_chapters"], 2)

        st, hdrs, zip_bytes = self._request("GET", "/api/books/demo_book/download/mp3_zip")
        self.assertEqual(st, 200)
        self.assertTrue(zip_bytes.startswith(b"PK"))
        self.assertIn("application/zip", hdrs.get("content-type", ""))

        if backends.get("ffmpeg_available"):
            self.assertTrue(ab_status["has_m4b"])
            st, m4b_hdrs, m4b_bytes = self._request("GET", "/api/books/demo_book/download/m4b")
            self.assertEqual(st, 200)
            self.assertIn(b"ftyp", m4b_bytes[:32])
            self.assertIn("audio/mp4", m4b_hdrs.get("content-type", ""))


if __name__ == "__main__":
    unittest.main()
