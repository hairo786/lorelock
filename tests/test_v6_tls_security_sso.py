"""Unit tests for v6.0 TLS certificates, security headers, rate limiting, password reset, and SSO."""

from __future__ import annotations

import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from server.auth import AuthStore, UnauthorizedError  # noqa: E402
from server.security import (  # noqa: E402
    SlidingWindowRateLimiter,
    build_security_headers,
    is_request_https,
    resolve_client_ip,
)
from server.sso import OIDCProviderConfig, SSOHelper  # noqa: E402
from server.tls import (  # noqa: E402
    build_ssl_context,
    ensure_tls_certificate,
    generate_self_signed_cert,
    inspect_certificate,
)


class _FakeHTTPResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class TestV6TlsSecuritySso(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "work").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_tls_cert_generation_inspection_and_ssl_context(self) -> None:
        cert_path = self.root / "work" / "_tls" / "custom.crt"
        key_path = self.root / "work" / "_tls" / "custom.key"

        info = generate_self_signed_cert(
            cert_path,
            key_path,
            hostnames=["lorelock.local"],
            ip_addresses=["192.168.1.50"],
            days=30,
        )
        self.assertTrue(cert_path.is_file())
        self.assertTrue(key_path.is_file())
        self.assertTrue(info["is_self_signed"])
        self.assertIn("localhost", info["sans"])
        self.assertIn("lorelock.local", info["sans"])
        self.assertIn("127.0.0.1", info["sans"])
        self.assertIn("192.168.1.50", info["sans"])
        self.assertTrue(info["fingerprint_sha256"])

        inspected = inspect_certificate(cert_path)
        self.assertEqual(inspected["fingerprint_sha256"], info["fingerprint_sha256"])

        ssl_ctx = build_ssl_context(cert_path, key_path)
        self.assertIsInstance(ssl_ctx, ssl.SSLContext)
        self.assertGreaterEqual(ssl_ctx.minimum_version, ssl.TLSVersion.TLSv1_2)

        # ensure_tls_certificate creates default cert & reuses it on subsequent calls
        c2, k2, i2 = ensure_tls_certificate(self.root / "work")
        self.assertTrue(c2.is_file() and k2.is_file())
        c3, k3, i3 = ensure_tls_certificate(self.root / "work")
        self.assertEqual(c2, c3)
        self.assertEqual(k2, k3)
        self.assertEqual(i2["fingerprint_sha256"], i3["fingerprint_sha256"])

    def test_security_headers_proxy_detection_and_rate_limiter(self) -> None:
        http_hdrs = build_security_headers(is_https=False)
        self.assertEqual(http_hdrs["X-Content-Type-Options"], "nosniff")
        self.assertEqual(http_hdrs["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("Content-Security-Policy", http_hdrs)
        self.assertNotIn("Strict-Transport-Security", http_hdrs)

        https_hdrs = build_security_headers(is_https=True, cors_origin="https://app.example")
        self.assertIn("Strict-Transport-Security", https_hdrs)
        self.assertEqual(https_hdrs["Access-Control-Allow-Origin"], "https://app.example")

        fake_handler = SimpleNamespace(
            client_address=("10.0.0.5", 12345),
            headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.5", "X-Forwarded-Proto": "https"},
        )
        self.assertEqual(resolve_client_ip(fake_handler, trust_proxy=False), "10.0.0.5")
        self.assertEqual(resolve_client_ip(fake_handler, trust_proxy=True), "203.0.113.9")
        self.assertFalse(is_request_https(fake_handler, tls_enabled=False, trust_proxy=False))
        self.assertTrue(is_request_https(fake_handler, tls_enabled=False, trust_proxy=True))

        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0)
        self.assertTrue(limiter.allow("1.2.3.4")[0])
        self.assertTrue(limiter.allow("1.2.3.4")[0])
        allowed, retry_after = limiter.allow("1.2.3.4")
        self.assertFalse(allowed)
        self.assertGreaterEqual(retry_after, 1)
        self.assertTrue(limiter.allow("5.6.7.8")[0])

    def test_password_reset_token_lifecycle_and_session_revocation(self) -> None:
        store = AuthStore(self.root)
        store.setup_initial_admin("admin", "AdminPass99")
        store.create_user("alice", "OldPass123", role="editor", email="alice@example.com")

        auth_user = store.authenticate("alice", "OldPass123")
        sess_tok, _ = store.create_session(auth_user)
        self.assertIsNotNone(store.validate_session(sess_tok))

        reset_info = store.create_password_reset_token("alice", ttl_minutes=15)
        raw_reset = reset_info["reset_token"]
        self.assertTrue(raw_reset.startswith("rst_"))

        # Redeem token -> password updated & old session revoked
        updated = store.redeem_password_reset_token(raw_reset, "NewPass456!")
        self.assertEqual(updated["username"], "alice")
        self.assertIsNone(store.validate_session(sess_tok))

        # Token is single-use
        with self.assertRaises(UnauthorizedError):
            store.redeem_password_reset_token(raw_reset, "AnotherPass789!")

        # Old password fails, new password succeeds
        with self.assertRaises(UnauthorizedError):
            store.authenticate("alice", "OldPass123")
        re_authed = store.authenticate("alice", "NewPass456!")
        self.assertEqual(re_authed["username"], "alice")

        # SMTP unconfigured returns False cleanly
        with mock.patch.dict(os.environ, {"LORELOCK_SMTP_HOST": ""}, clear=False):
            self.assertFalse(store.send_password_reset_email("alice@example.com", "alice", raw_reset))

    def test_oidc_flow_and_trusted_header_sso(self) -> None:
        cfg = OIDCProviderConfig(
            client_id="cid",
            client_secret="csecret",
            auth_url="https://idp.example.com/authorize",
            token_url="https://idp.example.com/token",
            userinfo_url="https://idp.example.com/userinfo",
            redirect_uri="https://localhost:8765/api/auth/oidc/callback",
            default_role="editor",
            provider_name="TestIDP",
        )
        sso = SSOHelper(cfg)
        self.assertTrue(sso.is_oidc_enabled())
        auth_url, state = sso.build_authorize_url()
        self.assertIn("client_id=cid", auth_url)
        self.assertIn(f"state={state}", auth_url)

        def fake_post(url, data=None, headers=None, timeout=15):
            return _FakeHTTPResponse(200, {"access_token": "tok_abc"})

        def fake_get(url, headers=None, timeout=15):
            return _FakeHTTPResponse(
                200,
                {
                    "sub": "sub-42",
                    "preferred_username": "bob.reader",
                    "name": "Bob Reader",
                    "email": "bob@example.com",
                },
            )

        info = sso.exchange_code_for_userinfo("code_123", state, http_post=fake_post, http_get=fake_get)
        self.assertEqual(info["username"], "bob.reader")
        self.assertEqual(info["default_role"], "editor")

        # Replay of consumed state fails
        with self.assertRaises(ValueError):
            sso.exchange_code_for_userinfo("code_123", state, http_post=fake_post, http_get=fake_get)

        # Auto-provision SSO user in AuthStore
        store = AuthStore(self.root)
        store.setup_initial_admin("admin", "AdminPass99")
        sso_user = store.ensure_sso_user(
            info["username"],
            display_name=info["display_name"],
            email=info["email"],
            default_role=info["default_role"],
        )
        self.assertEqual(sso_user["username"], "bob.reader")
        self.assertEqual(sso_user["role"], "editor")
        self.assertEqual(sso_user["email"], "bob@example.com")

        # Trusted header SSO honored ONLY when trust_proxy=True
        with mock.patch.dict(
            os.environ,
            {
                "LORELOCK_TRUSTED_SSO_HEADER": "Tailscale-User-Login",
                "LORELOCK_TRUSTED_SSO_NAME_HEADER": "Tailscale-User-Name",
            },
            clear=False,
        ):
            hdrs = {"Tailscale-User-Login": "carol@tailnet.ts.net", "Tailscale-User-Name": "Carol"}
            self.assertIsNone(sso.resolve_trusted_header_user(hdrs, trust_proxy=False))
            hdr_user = sso.resolve_trusted_header_user(hdrs, trust_proxy=True)
            self.assertIsNotNone(hdr_user)
            self.assertEqual(hdr_user["username"], "carol")
            self.assertEqual(hdr_user["display_name"], "Carol")
            self.assertEqual(hdr_user["email"], "carol@tailnet.ts.net")


if __name__ == "__main__":
    unittest.main()
