"""Phase B hardening regression tests: proxy/auth/RBAC, ReDoS, CRDT, FTS5 migration, and versioning."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import _version  # noqa: E402
from server import editor_tools  # noqa: E402
from server.app import LoreLockServer  # noqa: E402
from server.auth import AuthStore, UnauthorizedError, required_role_for_request  # noqa: E402
from server.collab import CollaborationHub  # noqa: E402
from server.crdt import RGADocument  # noqa: E402
from server.db import LoreLockDB  # noqa: E402
from server.route_helpers import SERVER_VERSION  # noqa: E402
from server.security import is_request_https, resolve_client_ip  # noqa: E402


class TestPhaseBHardening(unittest.TestCase):
    def test_single_source_server_version(self) -> None:
        self.assertEqual(SERVER_VERSION, _version.__version__)
        self.assertNotEqual(SERVER_VERSION, "1.3.1")

    def test_proxy_headers_ignored_from_untrusted_external_peer_and_loopback_spoof_blocked(self) -> None:
        external_handler = SimpleNamespace(
            client_address=("198.51.100.42", 55000),
            headers={"X-Forwarded-For": "127.0.0.1", "X-Forwarded-Proto": "https", "X-Real-IP": "127.0.0.1"},
        )
        self.assertEqual(resolve_client_ip(external_handler, trust_proxy=True), "198.51.100.42")
        self.assertFalse(is_request_https(external_handler, tls_enabled=False, trust_proxy=True))

        # Internal proxy forwarding spoofed 127.0.0.1 must not resolve to loopback
        internal_proxy = SimpleNamespace(
            client_address=("10.0.0.5", 44321),
            headers={"X-Forwarded-For": "127.0.0.1, 10.0.0.5"},
        )
        self.assertEqual(resolve_client_ip(internal_proxy, trust_proxy=True), "10.0.0.5")

    def test_admin_only_system_routes_and_health_path_hidden_when_auth_enabled(self) -> None:
        self.assertEqual(required_role_for_request("GET", "/api/security/tls"), "admin")
        self.assertEqual(required_role_for_request("GET", "/api/scheduler/windows"), "admin")
        self.assertEqual(required_role_for_request("GET", "/api/system/paths"), "admin")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "raw" / "_inbox").mkdir(parents=True)
            (root / "work").mkdir(parents=True)
            (root / "library").mkdir(parents=True)
            (root / "catalog.json").write_text("[]\n", encoding="utf-8")
            (root / "calques.json").write_text("{}\n", encoding="utf-8")

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                srv.auth.setup_initial_admin("admin", "StrongAdminPass1!", enable_auth=True)
                base = f"http://127.0.0.1:{srv.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                with opener.open(f"{base}/api/health", timeout=5) as resp:
                    unauth_health = json.loads(resp.read().decode("utf-8"))
                self.assertNotIn("workspace", unauth_health)
                self.assertNotIn("books_count", unauth_health)

                tok = srv.auth.create_api_token("admin", label="health")["token"]
                req = urllib.request.Request(
                    f"{base}/api/health",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                with opener.open(req, timeout=5) as resp:
                    admin_health = json.loads(resp.read().decode("utf-8"))
                self.assertIn("workspace", admin_health)
                self.assertEqual(admin_health["version"], SERVER_VERSION)

    def test_invalid_password_reset_token_does_not_rewrite_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "work").mkdir(parents=True)
            auth = AuthStore(root)
            auth.setup_initial_admin("admin", "StrongAdminPass1!")
            reset_path = root / "work" / "_auth_reset_tokens.json"
            self.assertFalse(reset_path.exists())
            with self.assertRaises(UnauthorizedError):
                auth.redeem_password_reset_token("rst_bogus_token", "NewPass123!")
            self.assertFalse(reset_path.exists())

    def test_redos_guard_blocks_alternation_and_nested_quantifiers(self) -> None:
        for evil in ("(a|a)+", "((a)+)+", "(a{1,100})+", r"(a)\1+"):
            with self.assertRaises(ValueError, msg=f"Expected ReDoS pattern {evil!r} to be blocked"):
                editor_tools._compile_search_pattern(evil, use_regex=True)

    def test_crdt_linear_init_input_validation_and_dirty_room_ttl_eviction(self) -> None:
        t0 = time.perf_counter()
        doc = RGADocument.from_text("a" * 20000, site_id="base")
        elapsed = time.perf_counter() - t0
        self.assertEqual(doc.visible_length(), 20000)
        self.assertLess(elapsed, 0.5)

        # Reject multi-char payload inflation & non-positive clocks
        res = doc.apply_ops(
            [
                {"t": "i", "id": [1, "bad"], "p": [0, ""], "c": "toolong"},
                {"t": "i", "id": [0, "bad"], "p": [0, ""], "c": "x"},
            ]
        )
        self.assertEqual(res, [])
        self.assertEqual(doc.visible_length(), 20000)

        hub = CollaborationHub(empty_dirty_room_ttl_seconds=0.01, max_rooms=4)
        init = hub.join_room("b1", 1, initial_text="Hi", version=1, user_id="u1", display_name="U1", readonly=False, ws=None)
        hub.apply_room_ops("b1", 1, init["site_id"], epoch=1, ops=[{"t": "i", "id": [10, init["site_id"]], "p": [0, ""], "c": "!"}])
        hub.leave_room("b1", 1, init["site_id"])
        time.sleep(0.03)
        evicted = hub.prune_empty_rooms()
        self.assertGreaterEqual(evicted, 1)
        self.assertNotIn(("b1", 1), hub._rooms)

    def test_sqlite_legacy_fts5_migration_and_workspace_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            work.mkdir(parents=True)
            db_path = work / "lorelock.db"

            # Seed a legacy standalone FTS5 table
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE books (slug TEXT PRIMARY KEY, zh_title TEXT, en_title TEXT, author TEXT, genre TEXT, status TEXT, source_lang TEXT, target_lang TEXT, chapters_count INTEGER, workspace_id TEXT, updated_at TEXT);
                CREATE TABLE chapters (slug TEXT, chapter_index INTEGER, raw_title TEXT, en_title TEXT, raw_text TEXT, translation TEXT, qa_status TEXT, qa_issues_json TEXT, version INTEGER, updated_by TEXT, updated_at TEXT, PRIMARY KEY (slug, chapter_index));
                CREATE VIRTUAL TABLE chapters_fts USING fts5(slug, chapter_index UNINDEXED, en_title, translation);
                INSERT INTO books (slug, en_title, workspace_id) VALUES ('ghost_book', 'Ghost', 'default');
                INSERT INTO chapters (slug, chapter_index, en_title, translation) VALUES ('ghost_book', 1, 'Ch 1', 'Phantom blade');
                """
            )
            conn.commit()
            conn.close()

            (root / "catalog.json").write_text("[]\n", encoding="utf-8")
            db = LoreLockDB(root)
            try:
                # Verify external-content migration happened
                with db._read_conn() as rconn:
                    sql_row = rconn.execute(
                        "SELECT sql FROM sqlite_master WHERE type='table' AND name='chapters_fts'"
                    ).fetchone()
                    self.assertIn("content='chapters'", str(sql_row[0]))

                # Verify sync_from_workspace prunes deleted ghost_book
                db.sync_from_workspace(root)
                self.assertEqual(db.fts_search("Phantom"), [])
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
