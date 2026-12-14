"""Security hardening & user-accepted boilerplate review tests."""

from __future__ import annotations

import importlib
import io
import json
import os
import socket
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import importers  # noqa: E402
from server.app import LoreLockServer  # noqa: E402
from server.auth import AuthStore, UnauthorizedError  # noqa: E402
from server.security import (  # noqa: E402
    extract_host_and_port,
    validate_request_origin_and_host,
)

ingest_mod = importlib.import_module("01_ingest")


def _fake_handler(headers: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(headers=headers)


class SecurityHardeningUnitTests(unittest.TestCase):
    def test_extract_host_and_port(self) -> None:
        self.assertEqual(extract_host_and_port("127.0.0.1:8765"), ("127.0.0.1", 8765))
        self.assertEqual(extract_host_and_port("LocalHost:8080"), ("localhost", 8080))
        self.assertEqual(extract_host_and_port("[::1]:8765"), ("::1", 8765))
        self.assertEqual(extract_host_and_port("[::1]"), ("::1", None))
        self.assertEqual(extract_host_and_port("example.com"), ("example.com", None))

    def test_dns_rebinding_host_blocked_on_loopback(self) -> None:
        ok, reason = validate_request_origin_and_host(
            _fake_handler({"Host": "evil.example.com:8765"}),
            bind_host="127.0.0.1",
            bind_port=8765,
            method="GET",
            path="/api/health",
        )
        self.assertFalse(ok)
        self.assertIn("Host", reason)

    def test_lan_mode_allows_lan_host(self) -> None:
        ok, _ = validate_request_origin_and_host(
            _fake_handler({"Host": "192.168.1.50:8765"}),
            bind_host="0.0.0.0",
            bind_port=8765,
            lan_mode=True,
            method="GET",
            path="/api/health",
        )
        self.assertTrue(ok)

    def test_cross_site_sec_fetch_blocked_on_mutating_api(self) -> None:
        ok, _ = validate_request_origin_and_host(
            _fake_handler(
                {
                    "Host": "127.0.0.1:8765",
                    "Sec-Fetch-Site": "cross-site",
                }
            ),
            bind_host="127.0.0.1",
            bind_port=8765,
            method="POST",
            path="/api/calques",
        )
        self.assertFalse(ok)

    def test_null_and_foreign_origin_blocked(self) -> None:
        for bad_origin in ("null", "https://evil.example.com", "http://127.0.0.1:9999"):
            ok, _ = validate_request_origin_and_host(
                _fake_handler({"Host": "127.0.0.1:8765", "Origin": bad_origin}),
                bind_host="127.0.0.1",
                bind_port=8765,
                method="POST",
                path="/api/calques",
            )
            self.assertFalse(ok, f"Expected Origin {bad_origin!r} to be blocked")

    def test_loopback_origin_equivalence_allowed(self) -> None:
        ok, _ = validate_request_origin_and_host(
            _fake_handler(
                {
                    "Host": "127.0.0.1:8765",
                    "Origin": "http://localhost:8765",
                    "Sec-Fetch-Site": "same-site",
                }
            ),
            bind_host="127.0.0.1",
            bind_port=8765,
            method="PUT",
            path="/api/calques",
        )
        self.assertTrue(ok)

    def test_websocket_upgrade_origin_validated(self) -> None:
        ok_bad, _ = validate_request_origin_and_host(
            _fake_handler(
                {
                    "Host": "127.0.0.1:8765",
                    "Upgrade": "websocket",
                    "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
                    "Origin": "https://evil.example.com",
                }
            ),
            bind_host="127.0.0.1",
            bind_port=8765,
            method="GET",
            path="/api/ws/collab/demo/1",
        )
        self.assertFalse(ok_bad)

        ok_good, _ = validate_request_origin_and_host(
            _fake_handler(
                {
                    "Host": "127.0.0.1:8765",
                    "Upgrade": "websocket",
                    "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
                    "Origin": "http://127.0.0.1:8765",
                }
            ),
            bind_host="127.0.0.1",
            bind_port=8765,
            method="GET",
            path="/api/ws/collab/demo/1",
        )
        self.assertTrue(ok_good)

    def test_sso_cannot_take_over_local_password_account(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "work").mkdir(parents=True, exist_ok=True)
            auth = AuthStore(root)
            auth.setup_initial_admin("admin", "StrongAdminPass1!")

            with self.assertRaises(UnauthorizedError):
                auth.ensure_sso_user(
                    "admin",
                    display_name="Attacker",
                    email="admin@attacker.example",
                    default_role="reader",
                    sso_sub="attacker-sub-1",
                )

            sso_user = auth.ensure_sso_user(
                "alice.sso",
                display_name="Alice",
                email="alice@example.com",
                default_role="admin",
                sso_sub="sub-alice-1",
            )
            self.assertEqual(sso_user["username"], "alice.sso")
            self.assertEqual(sso_user["role"], "admin")

            # Returning OIDC user with same sso_sub succeeds
            returning = auth.ensure_sso_user(
                "alice.sso",
                display_name="Alice",
                email="alice@example.com",
                default_role="reader",
                sso_sub="sub-alice-1",
            )
            self.assertEqual(returning["id"], sso_user["id"])

            # Different OIDC sso_sub with same username -> blocked
            with self.assertRaises(UnauthorizedError):
                auth.ensure_sso_user(
                    "alice.sso",
                    display_name="Impostor",
                    email="attacker@other.example",
                    default_role="reader",
                    sso_sub="sub-attacker-999",
                )

            # Header SSO (no sso_sub): different email with same username -> blocked
            header_user = auth.ensure_sso_user(
                "bob.hdr",
                display_name="Bob",
                email="bob@org-a.example",
                default_role="editor",
            )
            self.assertEqual(header_user["role"], "editor")
            with self.assertRaises(UnauthorizedError):
                auth.ensure_sso_user(
                    "bob.hdr",
                    display_name="Evil Bob",
                    email="bob@org-b.example",
                    default_role="reader",
                )


class SecurityHardeningHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
        (self.root / "work").mkdir(parents=True, exist_ok=True)
        (self.root / "library").mkdir(parents=True, exist_ok=True)
        (self.root / "catalog.json").write_text("[]\n", encoding="utf-8")
        (self.root / "calques.json").write_text("{}\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _raw_request(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, object]]:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, data=body, method=method)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with opener.open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = {"error": raw}
            return err.code, parsed

    def test_live_server_blocks_rebinding_csrf_and_cross_origin_ws(self) -> None:
        book_dir = self.root / "work" / "demo"
        book_dir.mkdir(parents=True, exist_ok=True)
        (book_dir / "chapters.json").write_text(
            json.dumps([{"index": 1, "title": "Ch 1", "text": "原文内容", "hanzi_count": 4}]),
            encoding="utf-8",
        )
        (book_dir / "translated.json").write_text(
            json.dumps({"chapters": [{"index": 1, "translation": "Chapter 1 body"}]}),
            encoding="utf-8",
        )

        with LoreLockServer(root_dir=self.root, host="127.0.0.1", port=0) as srv:
            base = f"http://127.0.0.1:{srv.port}"

            # Untrusted Host header -> 403
            st, _ = self._raw_request(
                f"{base}/api/health",
                headers={"Host": f"evil.example.com:{srv.port}"},
            )
            self.assertEqual(st, 403)

            payload = json.dumps({"calques": {"测试": "test phrase"}}).encode("utf-8")
            common = {"Content-Type": "application/json"}

            # Cross-origin PUT -> 403
            st, _ = self._raw_request(
                f"{base}/api/calques",
                method="PUT",
                headers={**common, "Origin": "https://evil.example.com"},
                body=payload,
            )
            self.assertEqual(st, 403)

            # Null Origin -> 403
            st, _ = self._raw_request(
                f"{base}/api/calques",
                method="PUT",
                headers={**common, "Origin": "null"},
                body=payload,
            )
            self.assertEqual(st, 403)

            # Sec-Fetch-Site: cross-site -> 403
            st, _ = self._raw_request(
                f"{base}/api/calques",
                method="PUT",
                headers={**common, "Sec-Fetch-Site": "cross-site"},
                body=payload,
            )
            self.assertEqual(st, 403)

            # Matching Origin & same-origin -> 200
            st, res = self._raw_request(
                f"{base}/api/calques",
                method="PUT",
                headers={
                    **common,
                    "Origin": base,
                    "Sec-Fetch-Site": "same-origin",
                },
                body=payload,
            )
            self.assertEqual(st, 200)
            self.assertEqual(res["count"], 1)

            # Cross-origin WebSocket upgrade -> 403 (never 101)
            with socket.create_connection(("127.0.0.1", srv.port), timeout=5) as sock:
                raw_req = (
                    f"GET /api/ws/collab/demo/1 HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{srv.port}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                    "Sec-WebSocket-Version: 13\r\n"
                    "Origin: https://evil.example.com\r\n\r\n"
                ).encode("ascii")
                sock.sendall(raw_req)
                resp_head = sock.recv(1024).decode("utf-8", errors="replace")
            self.assertIn("403", resp_head.splitlines()[0])

    def test_remote_proxy_first_admin_setup_requires_setup_token(self) -> None:
        with LoreLockServer(
            root_dir=self.root,
            host="127.0.0.1",
            port=0,
            trust_proxy=True,
        ) as srv:
            base = f"http://127.0.0.1:{srv.port}"
            self.assertTrue(srv._bootstrap_setup_token)
            headers = {"Content-Type": "application/json", "Origin": base}

            # Missing setup_token -> 403
            st, _ = self._raw_request(
                f"{base}/api/auth/setup",
                method="POST",
                headers=headers,
                body=json.dumps({"username": "admin", "password": "StrongAdminPass1!"}).encode("utf-8"),
            )
            self.assertEqual(st, 403)

            # Wrong setup_token -> 403
            st, _ = self._raw_request(
                f"{base}/api/auth/setup",
                method="POST",
                headers=headers,
                body=json.dumps(
                    {
                        "username": "admin",
                        "password": "StrongAdminPass1!",
                        "setup_token": "wrong-token",
                    }
                ).encode("utf-8"),
            )
            self.assertEqual(st, 403)

            # Valid one-time setup_token -> 201
            st, res = self._raw_request(
                f"{base}/api/auth/setup",
                method="POST",
                headers=headers,
                body=json.dumps(
                    {
                        "username": "admin",
                        "password": "StrongAdminPass1!",
                        "setup_token": srv._bootstrap_setup_token,
                    }
                ).encode("utf-8"),
            )
            self.assertEqual(st, 201)
            self.assertEqual(res["user"]["role"], "admin")
            self.assertEqual(srv._bootstrap_setup_token, "")

    def test_auth_status_setup_token_flag_never_leaks_token(self) -> None:
        old_env_tok = os.environ.pop("LORELOCK_SETUP_TOKEN", None)
        try:
            with LoreLockServer(root_dir=self.root, host="127.0.0.1", port=0) as srv:
                st, res = self._raw_request(f"http://127.0.0.1:{srv.port}/api/auth/status")
                self.assertEqual(st, 200)
                self.assertFalse(res["setup_token_required"])

            with LoreLockServer(root_dir=self.root, host="0.0.0.0", port=0, lan_mode=True) as srv:
                st, res = self._raw_request(f"http://127.0.0.1:{srv.port}/api/auth/status")
                self.assertEqual(st, 200)
                self.assertTrue(res["setup_token_required"])
                self.assertTrue(srv._bootstrap_setup_token)
                self.assertNotIn(srv._bootstrap_setup_token, json.dumps(res))

            os.environ["LORELOCK_SETUP_TOKEN"] = "fixed-env-setup-secret"
            with LoreLockServer(root_dir=self.root, host="127.0.0.1", port=0) as srv:
                st, res = self._raw_request(f"http://127.0.0.1:{srv.port}/api/auth/status")
                self.assertEqual(st, 200)
                self.assertTrue(res["setup_token_required"])
                self.assertNotIn("fixed-env-setup-secret", json.dumps(res))
        finally:
            if old_env_tok is not None:
                os.environ["LORELOCK_SETUP_TOKEN"] = old_env_tok
            else:
                os.environ.pop("LORELOCK_SETUP_TOKEN", None)

    def test_query_token_restricted_to_opds_routes(self) -> None:
        with LoreLockServer(root_dir=self.root, host="127.0.0.1", port=0) as srv:
            srv.auth.setup_initial_admin("admin", "StrongAdminPass1!", enable_auth=True)
            tok_info = srv.auth.create_api_token("admin", label="OPDS")
            api_tok = tok_info["token"]
            base = f"http://127.0.0.1:{srv.port}"

            # ?token= rejected on normal API endpoints when auth is enabled
            st_api, _ = self._raw_request(
                f"{base}/api/books?token={urllib.parse.quote(api_tok, safe='')}"
            )
            self.assertEqual(st_api, 401)

            # Bearer header works normally on /api/books
            st_bearer, _ = self._raw_request(
                f"{base}/api/books",
                headers={"Authorization": f"Bearer {api_tok}"},
            )
            self.assertEqual(st_bearer, 200)

            # ?token= accepted on /opds
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(
                f"{base}/opds?token={urllib.parse.quote(api_tok, safe='')}",
                timeout=5,
            ) as resp:
                self.assertEqual(resp.status, 200)
                body = resp.read().decode("utf-8", errors="replace")
                self.assertIn("<feed", body)

    def test_proxy_login_rate_limits_per_forwarded_client_ip(self) -> None:
        with LoreLockServer(
            root_dir=self.root,
            host="127.0.0.1",
            port=0,
            trust_proxy=True,
        ) as srv:
            srv.auth.setup_initial_admin(
                "admin",
                "StrongAdminPass1!",
                enable_auth=True,
            )
            # Clear bootstrap token usage by finishing setup directly via auth store, test login
            base = f"http://127.0.0.1:{srv.port}"
            headers_base = {"Content-Type": "application/json", "Origin": base}

            for _ in range(10):
                st, _ = self._raw_request(
                    f"{base}/api/auth/login",
                    method="POST",
                    headers={**headers_base, "X-Forwarded-For": "203.0.113.10"},
                    body=json.dumps({"username": "admin", "password": "wrong-password"}).encode("utf-8"),
                )
                self.assertEqual(st, 401)

            # 11th failure from attacker IP -> 429
            st_locked, _ = self._raw_request(
                f"{base}/api/auth/login",
                method="POST",
                headers={**headers_base, "X-Forwarded-For": "203.0.113.10"},
                body=json.dumps({"username": "admin", "password": "StrongAdminPass1!"}).encode("utf-8"),
            )
            self.assertEqual(st_locked, 429)

            # Legitimate user from another forwarded IP is not locked out -> 200
            st_ok, res_ok = self._raw_request(
                f"{base}/api/auth/login",
                method="POST",
                headers={**headers_base, "X-Forwarded-For": "203.0.113.20"},
                body=json.dumps({"username": "admin", "password": "StrongAdminPass1!"}).encode("utf-8"),
            )
            self.assertEqual(st_ok, 200)
            self.assertEqual(res_ok["user"]["username"], "admin")

    def test_defusedxml_rejects_doctype_entity_expansion(self) -> None:
        xxe_feed = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<!DOCTYPE feed [<!ENTITY lol "lol">]>'
            b'<feed xmlns="http://www.w3.org/2005/Atom"><title>&lol;</title></feed>'
        )
        with self.assertRaises(ValueError):
            importers.parse_feed_xml(xxe_feed)

        docx_buf = io.BytesIO()
        with zipfile.ZipFile(docx_buf, "w") as zf:
            zf.writestr(
                "word/document.xml",
                b'<?xml version="1.0" encoding="utf-8"?>'
                b'<!DOCTYPE document [<!ENTITY lol "lol">]>'
                b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                b"<w:body><w:p><w:r><w:t>&lol;</w:t></w:r></w:p></w:body>"
                b"</w:document>",
            )
        with self.assertRaises(ValueError):
            importers.extract_docx_bytes(docx_buf.getvalue())


class BoilerplateReviewTests(unittest.TestCase):
    def test_detect_and_remove_user_selected_boilerplate(self) -> None:
        chapters = [
            {
                "index": i,
                "title": f"第{i}章",
                "text": (
                    "Running Header Banner XYZ\n"
                    f"正文第{i}段内容在此。\n"
                    "“Running Header Banner XYZ”\n"
                    "Footer Promo Line ABC"
                ),
                "hanzi_count": 10,
                "source_lang": "zh",
            }
            for i in range(1, 5)
        ]

        candidates = ingest_mod.detect_repeated_boilerplate(chapters)
        found_lines = [c["line"] for c in candidates]
        self.assertIn("Running Header Banner XYZ", found_lines)
        self.assertIn("Footer Promo Line ABC", found_lines)

        # User explicitly accepts removing only ONE of the two lines
        updated, stats = ingest_mod.remove_selected_boilerplate_lines(
            chapters, ["Footer Promo Line ABC"]
        )
        self.assertEqual(stats["removed_occurrences"], 4)
        self.assertEqual(stats["chapters_modified"], 4)
        for ch in updated:
            self.assertNotIn("Footer Promo Line ABC", ch["text"])
            self.assertIn("Running Header Banner XYZ", ch["text"])

    def test_boilerplate_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
            (root / "library").mkdir(parents=True, exist_ok=True)
            (root / "catalog.json").write_text(
                json.dumps([{"slug": "bp_book", "en_title": "BP Book"}]),
                encoding="utf-8",
            )
            bdir = root / "work" / "bp_book"
            bdir.mkdir(parents=True, exist_ok=True)
            (bdir / "chapters.json").write_text(
                json.dumps(
                    [
                        {
                            "index": i,
                            "title": f"Ch {i}",
                            "text": f"Repeated Banner Line\nUnique body {i}",
                            "hanzi_count": 4,
                            "source_lang": "zh",
                        }
                        for i in range(1, 4)
                    ]
                ),
                encoding="utf-8",
            )

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                base = f"http://127.0.0.1:{srv.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(f"{base}/api/books/bp_book/boilerplate", timeout=5) as r:
                    res = json.loads(r.read().decode("utf-8"))
                self.assertEqual(len(res["candidates"]), 1)
                self.assertEqual(res["candidates"][0]["line"], "Repeated Banner Line")

                req = urllib.request.Request(
                    f"{base}/api/books/bp_book/boilerplate/remove",
                    data=json.dumps({"lines": ["Repeated Banner Line"]}).encode("utf-8"),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with opener.open(req, timeout=5) as r:
                    rem = json.loads(r.read().decode("utf-8"))
                self.assertTrue(rem["ok"])
                self.assertEqual(rem["stats"]["removed_occurrences"], 3)
                self.assertEqual(rem["remaining_candidates"], [])


class PublicHygieneStaticTests(unittest.TestCase):
    def test_no_pirate_site_names_or_collector_urls_in_code(self) -> None:
        forbidden = (
            "笔趣阁",
            "起点中文网",
            "顶点小说",
            "飘天文学",
            "小説家になろう",
            "카카오페이지",
            "script.google.com",
            "sharing_defaults",
        )
        for folder in (REPO_ROOT / "src", REPO_ROOT / "web"):
            for path in folder.rglob("*"):
                if not path.is_file() or path.suffix not in (".py", ".js", ".html", ".css"):
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                for token in forbidden:
                    self.assertNotIn(token, text, f"Forbidden token {token!r} in {path}")


if __name__ == "__main__":
    unittest.main()
