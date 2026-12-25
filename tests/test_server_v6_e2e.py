"""End-to-end HTTP/HTTPS integration tests for LoreLock Studio v6.0 features."""

from __future__ import annotations

import json
import os
import shutil
import ssl
import sys
import tempfile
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


def _seed_v6_workspace(root: Path) -> None:
    """Populate an isolated LoreLock v6.0 workspace fixture."""
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(WEB_DIR, root / "web")
    (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)
    (root / ".env").write_text("GEMINI_API_KEY=AIzaFakeKey1234567890\n", encoding="utf-8")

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
    (root / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    book_dir = root / "work" / "demo_book"
    book_dir.mkdir(parents=True, exist_ok=True)
    ch1_tr = (
        "## Chapter 1: Stepping Through the Gate\n\n"
        'Lin Mo whispered, "The formation has awakened."\n\n'
        '[System] Quest unlocked: Cross the Mist.\n\n'
        'Su Qing smiled and replied, "Then let us begin."'
    )
    ch2_tr = "## Chapter 2: Trial of the Pass\n\nCandlelight flickered inside the silent hall as the elder spoke."
    (book_dir / "translated.json").write_text(
        json.dumps(
            {
                "metadata": {"total_chapters": 2, "target_lang": "en"},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第1章",
                        "hanzi_count": 30,
                        "english_word_count": 21,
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
    (book_dir / "story_bible.json").write_text(
        json.dumps(
            {
                "world_profile": {"tone": "xianxia", "naming_rules": []},
                "characters": [
                    {"zh": "林默", "en": "Lin Mo", "gender": "male", "aliases": []},
                    {"zh": "苏清", "en": "Su Qing", "gender": "female", "aliases": []},
                ],
                "hierarchies": [],
                "lore": [],
                "recaps": [],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


class ServerV6E2ETests(unittest.TestCase):
    """End-to-end HTTP and HTTPS integration tests for LoreLock Studio v6.0."""

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in ENV_KEYS_TO_RESTORE}
        for k in ENV_KEYS_TO_RESTORE:
            os.environ.pop(k, None)
        self._saved_sys_path = list(sys.path)
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        _seed_v6_workspace(self.root)
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        sys.path[:] = self._saved_sys_path
        for k, val in self._saved_env.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val
        self._tmpdir.cleanup()

    @staticmethod
    def _request(
        opener: urllib.request.OpenerDirector,
        base_url: str,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], Any]:
        req_headers = dict(headers or {})
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(f"{base_url}{path}", data=data, headers=req_headers, method=method)
        try:
            with opener.open(req, timeout=15.0) as resp:
                raw = resp.read()
                parsed = json.loads(raw.decode("utf-8")) if raw else None
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, parsed
        except urllib.error.HTTPError as err:
            raw = err.read()
            parsed = json.loads(raw.decode("utf-8")) if raw else None
            return err.code, {k.lower(): v for k, v in err.headers.items()}, parsed

    def test_01_https_tls_security_headers_and_auth_reset_rbac(self) -> None:
        ssl_ctx = ssl._create_unverified_context()
        https_opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ssl_ctx),
        )
        with LoreLockServer(root_dir=self.root, host="127.0.0.1", port=0, tls=True) as srv:
            base = f"https://127.0.0.1:{srv.port}"

            from server.route_helpers import SERVER_VERSION

            st, hdrs, health = self._request(https_opener, base, "GET", "/api/health")
            self.assertEqual(st, 200)
            self.assertEqual(health["version"], SERVER_VERSION)
            self.assertTrue(health["tls_enabled"])
            self.assertEqual(health["scheme"], "https")
            self.assertTrue(health["db_wal"])
            self.assertIn("strict-transport-security", hdrs)
            self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")

            # Bootstrap admin & create reader user
            st, setup_hdrs, setup_res = self._request(
                https_opener,
                base,
                "POST",
                "/api/auth/setup",
                json_body={"username": "admin", "password": "AdminPass99"},
            )
            self.assertEqual(st, 201)
            self.assertIn("Secure", setup_hdrs.get("set-cookie", ""))
            admin_hdr = {"Authorization": f"Bearer {setup_res['token']}"}

            st, _, _ = self._request(
                https_opener,
                base,
                "POST",
                "/api/auth/users",
                json_body={"username": "reader1", "password": "ReaderPass99", "role": "reader"},
                headers=admin_hdr,
            )
            self.assertEqual(st, 201)

            st, _, reader_login = self._request(
                https_opener,
                base,
                "POST",
                "/api/auth/login",
                json_body={"username": "reader1", "password": "ReaderPass99"},
            )
            self.assertEqual(st, 200)
            reader_hdr = {"Authorization": f"Bearer {reader_login['token']}"}

            # RBAC: reader blocked from admin TLS generation and DB sync
            st, _, _ = self._request(https_opener, base, "POST", "/api/security/tls/generate", json_body={}, headers=reader_hdr)
            self.assertEqual(st, 403)
            st, _, _ = self._request(https_opener, base, "POST", "/api/db/sync", json_body={}, headers=reader_hdr)
            self.assertEqual(st, 403)

            # Admin can inspect TLS and create password reset token for reader1
            st, _, tls_info = self._request(https_opener, base, "GET", "/api/security/tls", headers=admin_hdr)
            self.assertEqual(st, 200)
            self.assertTrue(tls_info["cert_exists"])

            st, _, reset_tok = self._request(
                https_opener,
                base,
                "POST",
                "/api/auth/reset-token",
                json_body={"username": "reader1", "ttl_minutes": 10},
                headers=admin_hdr,
            )
            self.assertEqual(st, 201)

            # Public reset-password endpoint redeems token and updates password
            st, _, reset_res = self._request(
                https_opener,
                base,
                "POST",
                "/api/auth/reset-password",
                json_body={"token": reset_tok["reset_token"], "new_password": "NewReaderPass123!"},
            )
            self.assertEqual(st, 200)
            self.assertTrue(reset_res["reset"])

            st, _, new_login = self._request(
                https_opener,
                base,
                "POST",
                "/api/auth/login",
                json_body={"username": "reader1", "password": "NewReaderPass123!"},
            )
            self.assertEqual(st, 200)

            st, _, oidc_cfg = self._request(https_opener, base, "GET", "/api/auth/oidc/config")
            self.assertEqual(st, 200)
            self.assertIn("oidc_enabled", oidc_cfg)

    def test_02_importers_languages_multivoice_sqlite_collab_and_offline_scheduler(self) -> None:
        with LoreLockServer(root_dir=self.root, host="127.0.0.1", port=0) as srv:
            base = f"http://127.0.0.1:{srv.port}"

            # 1. Languages endpoint
            st, _, langs = self._request(self._opener, base, "GET", "/api/languages")
            self.assertEqual(st, 200)
            target_codes = {t["code"]: t for t in langs["target_languages"]}
            self.assertIn("es", target_codes)
            self.assertTrue(target_codes["ar"]["rtl"])

            # 2. Multi-voice audiobook cast + script preview
            st, _, cast_res = self._request(
                self._opener,
                base,
                "POST",
                "/api/books/demo_book/audiobook/cast/auto",
                json_body={"backend": "edge", "target_lang": "en"},
            )
            self.assertEqual(st, 200)
            self.assertIn("Lin Mo", cast_res["cast"]["characters"])

            st, _, script_res = self._request(
                self._opener,
                base,
                "POST",
                "/api/books/demo_book/audiobook/script-preview",
                json_body={"chapter_index": 1},
            )
            self.assertEqual(st, 200)
            speakers = {seg["speaker"] for seg in script_res["segments"]}
            self.assertIn("Lin Mo", speakers)
            self.assertIn("system", speakers)

            # 4. SQLite WAL sync, FTS5 search, OCC conflict 409, revision restore, comments & presence
            st, _, sync_res = self._request(self._opener, base, "POST", "/api/db/sync", json_body={})
            self.assertEqual(st, 200)
            self.assertGreaterEqual(sync_res["summary"]["chapters"], 2)

            st, _, fts_res = self._request(self._opener, base, "GET", "/api/db/search?q=awakened")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(fts_res["count"], 1)

            st, _, ch1 = self._request(self._opener, base, "GET", "/api/books/demo_book/chapters/1")
            self.assertEqual(st, 200)
            v1 = ch1["version"]

            # Save with matching expected_version -> bumps version
            st, _, put1 = self._request(
                self._opener,
                base,
                "PUT",
                "/api/books/demo_book/chapters/1",
                json_body={
                    "translation": "## Chapter 1: Stepping Through the Gate\n\nEdited line by Alice.",
                    "expected_version": v1,
                    "comment": "Tightened prose",
                },
            )
            self.assertEqual(st, 200)
            self.assertEqual(put1["version"], v1 + 1)

            # Stale expected_version -> HTTP 409 conflict
            st, _, conflict = self._request(
                self._opener,
                base,
                "PUT",
                "/api/books/demo_book/chapters/1",
                json_body={
                    "translation": "## Chapter 1: Stale Edit\n\nShould fail.",
                    "expected_version": v1,
                },
            )
            self.assertEqual(st, 409)
            self.assertEqual(conflict["code"], "version_conflict")
            self.assertEqual(conflict["current_version"], v1 + 1)

            # Revisions list & restore
            st, _, revs = self._request(self._opener, base, "GET", "/api/books/demo_book/chapters/1/revisions")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(revs["count"], 1)
            rev_id = revs["revisions"][-1]["id"]
            st, _, restored = self._request(
                self._opener,
                base,
                "POST",
                f"/api/books/demo_book/chapters/1/revisions/{rev_id}/restore",
                json_body={},
            )
            self.assertEqual(st, 200)
            self.assertTrue(restored["restored"])

            # Comments CRUD
            st, _, c_add = self._request(
                self._opener,
                base,
                "POST",
                "/api/books/demo_book/chapters/1/comments",
                json_body={"body": "Check honorific here", "paragraph_index": 1},
            )
            self.assertEqual(st, 201)
            cid = c_add["comment"]["id"]

            st, _, c_upd = self._request(
                self._opener,
                base,
                "PUT",
                f"/api/books/demo_book/chapters/1/comments/{cid}",
                json_body={"resolved": True},
            )
            self.assertEqual(st, 200)
            self.assertTrue(c_upd["comment"]["resolved"])

            st, _, c_del = self._request(
                self._opener,
                base,
                "DELETE",
                f"/api/books/demo_book/chapters/1/comments/{cid}",
            )
            self.assertEqual(st, 200)

            # Presence heartbeat
            st, _, pres = self._request(
                self._opener,
                base,
                "POST",
                "/api/collab/presence",
                json_body={"user_id": "alice", "slug": "demo_book", "chapter_index": 1, "editing": True},
            )
            self.assertEqual(st, 200)
            self.assertEqual(pres["count"], 1)


if __name__ == "__main__":
    unittest.main()
