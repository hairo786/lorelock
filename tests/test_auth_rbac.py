"""Unit tests for multi-user auth, scrypt hashing, sessions, API tokens, rate limiting, and RBAC."""

from __future__ import annotations

import base64
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from server.auth import (  # noqa: E402
    AuthRateLimitError,
    AuthStore,
    UnauthorizedError,
    hash_password,
    required_role_for_request,
    role_allows,
    verify_password,
)
from server.store import ConflictError  # noqa: E402


class TestAuthAndRbac(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "work").mkdir(parents=True, exist_ok=True)
        self.store = AuthStore(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_scrypt_password_hashing_and_verification(self) -> None:
        hashed = hash_password("SecretPass123")
        self.assertTrue(hashed.startswith("scrypt$"))
        self.assertTrue(verify_password("SecretPass123", hashed))
        self.assertFalse(verify_password("WrongPass123", hashed))
        with self.assertRaises(ValueError):
            hash_password("short")

    def test_bootstrap_admin_and_duplicate_blocked(self) -> None:
        self.assertFalse(self.store.is_enabled())
        self.assertFalse(self.store.has_users())

        admin = self.store.setup_initial_admin("admin", "AdminPass99", display_name="Owner")
        self.assertEqual(admin["role"], "admin")
        self.assertTrue(self.store.is_enabled())
        self.assertTrue(self.store.has_users())

        with self.assertRaises(ConflictError):
            self.store.setup_initial_admin("admin2", "AnotherPass99")

    def test_sessions_cookies_bearer_api_tokens_and_basic_auth(self) -> None:
        self.store.setup_initial_admin("admin", "AdminPass99")
        editor = self.store.create_user("alice", "AlicePass99", role="editor")
        self.assertEqual(editor["role"], "editor")

        auth_user = self.store.authenticate("alice", "AlicePass99")
        raw_sess, _ = self.store.create_session(auth_user)

        # Bearer session
        resolved = self.store.resolve_request_user({"Authorization": f"Bearer {raw_sess}"})
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["username"], "alice")

        # Cookie session
        resolved_cookie = self.store.resolve_request_user({"Cookie": f"lorelock_session={raw_sess}"})
        self.assertIsNotNone(resolved_cookie)
        self.assertEqual(resolved_cookie["username"], "alice")

        # Query token (SSE)
        resolved_q = self.store.resolve_request_user({}, {"token": [raw_sess]})
        self.assertIsNotNone(resolved_q)
        self.assertEqual(resolved_q["username"], "alice")

        # Revoke session
        self.assertTrue(self.store.revoke_session(raw_sess))
        self.assertIsNone(self.store.resolve_request_user({"Authorization": f"Bearer {raw_sess}"}))

        # Personal API token
        tok_info = self.store.create_api_token("alice", label="KOReader")
        self.assertTrue(tok_info["token"].startswith("llk_"))
        resolved_tok = self.store.resolve_request_user({"Authorization": f"Bearer {tok_info['token']}"})
        self.assertIsNotNone(resolved_tok)
        self.assertEqual(resolved_tok["username"], "alice")

        # HTTP Basic Auth (password and API token)
        basic_pw = base64.b64encode(b"alice:AlicePass99").decode("ascii")
        resolved_basic = self.store.resolve_request_user({"Authorization": f"Basic {basic_pw}"})
        self.assertIsNotNone(resolved_basic)
        self.assertEqual(resolved_basic["username"], "alice")

        basic_tok = base64.b64encode(f"alice:{tok_info['token']}".encode("utf-8")).decode("ascii")
        resolved_basic_tok = self.store.resolve_request_user({"Authorization": f"Basic {basic_tok}"})
        self.assertIsNotNone(resolved_basic_tok)
        self.assertEqual(resolved_basic_tok["username"], "alice")

        # Revoke API token
        self.store.revoke_api_token("alice", tok_info["id"])
        self.assertIsNone(self.store.resolve_request_user({"Authorization": f"Bearer {tok_info['token']}"}))

    def test_last_admin_protection_and_user_crud(self) -> None:
        self.store.setup_initial_admin("boss", "BossPass99")
        with self.assertRaises(ValueError):
            self.store.delete_user("boss")
        with self.assertRaises(ValueError):
            self.store.update_user("boss", {"role": "reader"})
        with self.assertRaises(ValueError):
            self.store.update_user("boss", {"active": False})

        self.store.create_user("reader1", "ReaderPass99", role="reader")
        updated = self.store.update_user("reader1", {"role": "editor", "display_name": "Reader One"})
        self.assertEqual(updated["role"], "editor")
        self.assertEqual(updated["display_name"], "Reader One")

        self.store.change_password("reader1", "ReaderPass99", "NewReaderPass99")
        self.assertEqual(self.store.authenticate("reader1", "NewReaderPass99")["username"], "reader1")
        with self.assertRaises(UnauthorizedError):
            self.store.authenticate("reader1", "ReaderPass99")

        self.store.delete_user("reader1")
        self.assertIsNone(self.store.get_user("reader1"))

    def test_login_rate_limiter(self) -> None:
        self.store.setup_initial_admin("boss", "BossPass99")
        for _ in range(10):
            with self.assertRaises(UnauthorizedError):
                self.store.authenticate("boss", "WrongPass99", client_ip="10.0.0.5")
        with self.assertRaises(AuthRateLimitError):
            self.store.authenticate("boss", "BossPass99", client_ip="10.0.0.5")

    def test_rbac_route_matrix(self) -> None:
        # Public routes
        self.assertIsNone(required_role_for_request("GET", "/"))
        self.assertIsNone(required_role_for_request("GET", "/js/app.js"))
        self.assertIsNone(required_role_for_request("GET", "/api/health"))
        self.assertIsNone(required_role_for_request("GET", "/api/auth/status"))
        self.assertIsNone(required_role_for_request("POST", "/api/auth/login"))

        # Reader routes
        self.assertEqual(required_role_for_request("GET", "/opds"), "reader")
        self.assertEqual(required_role_for_request("GET", "/api/dashboard"), "reader")
        self.assertEqual(required_role_for_request("PUT", "/api/library/my_book"), "reader")
        self.assertEqual(required_role_for_request("POST", "/api/estimate"), "reader")

        # Editor routes
        self.assertEqual(required_role_for_request("POST", "/api/jobs"), "editor")
        self.assertEqual(required_role_for_request("POST", "/api/acquire/import"), "editor")
        self.assertEqual(required_role_for_request("PUT", "/api/calques"), "editor")
        self.assertEqual(required_role_for_request("POST", "/api/bundles/import"), "editor")

        # Admin routes
        self.assertEqual(required_role_for_request("POST", "/api/library/sync"), "admin")
        self.assertEqual(required_role_for_request("GET", "/api/settings/providers"), "admin")
        self.assertEqual(required_role_for_request("PUT", "/api/settings/providers"), "admin")
        self.assertEqual(required_role_for_request("GET", "/api/auth/users"), "admin")
        self.assertEqual(required_role_for_request("PUT", "/api/auth/config"), "admin")

        # Hierarchy checks
        self.assertTrue(role_allows("admin", "reader"))
        self.assertTrue(role_allows("admin", "editor"))
        self.assertTrue(role_allows("admin", "admin"))
        self.assertTrue(role_allows("editor", "reader"))
        self.assertTrue(role_allows("editor", "editor"))
        self.assertFalse(role_allows("editor", "admin"))
        self.assertTrue(role_allows("reader", "reader"))
        self.assertFalse(role_allows("reader", "editor"))


if __name__ == "__main__":
    unittest.main()
