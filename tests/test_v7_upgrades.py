"""Comprehensive unit and E2E tests for LoreLock v7 upgrades:
1. Direct text-PDF import via installed `pypdf`
2. Optional LLM Dialogue Tagger for multi-character audiobooks
3. Per-workspace / multi-tenant catalog isolation & RBAC
4. True RGA CRDT & RFC 6455 WebSocket live co-editing in Reader
"""

from __future__ import annotations

from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
from typing import Any
import unittest
from unittest import mock
import urllib.error
import urllib.request

from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect as ws_connect

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
WEB_DIR = REPO_ROOT / "web"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from src.audiobook import export_audiobook  # noqa: E402
from src.audiobook_cast import (  # noqa: E402
    DialogueTagBatch,
    DialogueTagItem,
    parse_chapter_script_smart,
    tag_dialogue_with_llm,
)
from src.importers import extract_pdf_bytes  # noqa: E402
from src.server.app import LoreLockServer  # noqa: E402
from src.server.crdt import RGADocument  # noqa: E402


def _build_minimal_text_pdf(lines: list[str]) -> bytes:
    """Construct a valid single-page PDF 1.4 byte payload with Helvetica text."""
    escaped = []
    for line in lines:
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        escaped.append(f"({safe}) Tj T*")
    stream_text = "BT\n/F1 12 Tf\n72 720 Td\n16 TL\n" + "\n".join(escaped) + "\nET\n"
    stream_bytes = stream_text.encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(buf)


def _seed_workspace(root: Path, catalog: list[dict[str, Any]] | None = None) -> None:
    """Create an isolated LoreLock workspace directory for server E2E tests."""
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(WEB_DIR, root / "web")
    (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)
    (root / ".env").write_text("GEMINI_API_KEY=AIzaFakeKey1234567890\n", encoding="utf-8")

    items = catalog if catalog is not None else [
        {
            "slug": "demo_book",
            "zh_title": "问道长生",
            "en_title": "Seeking Immortality",
            "author": "Mo Yu",
            "genre": "Xianxia",
            "book_id": "10001",
            "source_lang": "zh",
            "workspace_id": "default",
        }
    ]
    (root / "catalog.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    for entry in items:
        slug = str(entry["slug"])
        bdir = root / "work" / slug
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "story_bible.json").write_text(
            json.dumps(
                {
                    "characters": [
                        {
                            "zh": "林默",
                            "en": "Lin Mo",
                            "aliases": ["Junior Brother Lin"],
                            "gender": "male",
                        },
                        {
                            "zh": "苏清",
                            "en": "Su Qing",
                            "aliases": ["Sister Qing"],
                            "gender": "female",
                        },
                    ]
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (bdir / "translated.json").write_text(
            json.dumps(
                {
                    "metadata": {"total_chapters": 1, "target_lang": "en"},
                    "chapters": [
                        {
                            "index": 1,
                            "source_title": "第1章",
                            "hanzi_count": 30,
                            "english_word_count": 20,
                            "completeness_ratio": 0.9,
                            "qa_status": "passed_first_try",
                            "qa_issues": [],
                            "translation": (
                                f"## Chapter 1: {entry.get('en_title', slug)}\n\n"
                                'He whispered, "Do not move."\n\n'
                                '"Why wait?" came the answer.'
                            ),
                        }
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        raw_dir = root / "raw" / slug
        raw_dir.mkdir(parents=True, exist_ok=True)
        (raw_dir / f"{slug}.txt").write_text("第1章 初入\n正文内容。\n", encoding="utf-8")


class _CookieHttpClient:
    """Minimal stateful HTTP/JSON helper supporting cookie jars per user."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.jar),
        )

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        req_headers = {"Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=req_headers,
            method=method.upper(),
        )
        try:
            with self.opener.open(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                ct = resp.headers.get("Content-Type", "")
                if "json" in ct:
                    return resp.status, json.loads(raw)
                return resp.status, raw
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                body = raw
            return exc.code, body

    def cookie_header(self) -> str:
        return "; ".join(f"{c.name}={c.value}" for c in self.jar)


class TestPypdfImport(unittest.TestCase):
    """Verify real `pypdf` installation extracts text-based PDFs directly."""

    def test_extract_pdf_bytes_with_installed_pypdf(self) -> None:
        import pypdf  # noqa: F401

        pdf_data = _build_minimal_text_pdf(
            [
                "Chapter 1 The Iron Gate",
                "Lin Mo stepped across the frost-covered threshold.",
            ]
        )
        result = extract_pdf_bytes(pdf_data)
        self.assertEqual(result["format"], "pdf")
        self.assertEqual(result["pages"], 1)
        self.assertIn("Chapter 1 The Iron Gate", result["text"])
        self.assertIn("Lin Mo stepped across the frost-covered threshold.", result["text"])


class TestLlmDialogueTagger(unittest.TestCase):
    """Verify optional LLM dialogue tagging, script caching, fallback, and preview API."""

    def test_tag_dialogue_alias_normalization_and_only_ambiguous(self) -> None:
        characters = [
            {"en": "Lin Mo", "aliases": ["Junior Brother Lin"], "gender": "male"},
            {"en": "Su Qing", "aliases": ["Sister Qing"], "gender": "female"},
        ]
        segments = [
            {"kind": "narration", "speaker": "narrator", "text": "Mist drifted."},
            {"kind": "dialogue", "speaker": "Lin Mo", "text": "Stay close."},
            {"kind": "dialogue", "speaker": "narrator", "text": "Where does this lead?"},
            {"kind": "system", "speaker": "system", "text": "[System] Gate Open"},
        ]

        seen_targets: list[int] = []

        def fake_caller(**kwargs: Any) -> DialogueTagBatch:
            prompt = str(kwargs.get("prompt") or "")
            if "[TARGET 1]" in prompt:
                seen_targets.append(1)
            if "[TARGET 2]" in prompt:
                seen_targets.append(2)
            return DialogueTagBatch(
                tags=[
                    DialogueTagItem(segment_index=2, speaker="Sister Qing", emotion="curious"),
                    DialogueTagItem(segment_index=0, speaker="Lin Mo", emotion="none"),
                ]
            )

        out = tag_dialogue_with_llm(
            segments,
            characters=characters,
            only_ambiguous=True,
            llm_caller=fake_caller,
        )
        self.assertEqual(seen_targets, [2])
        self.assertEqual(out[0]["speaker"], "narrator")
        self.assertEqual(out[1]["speaker"], "Lin Mo")
        self.assertEqual(out[2]["speaker"], "Su Qing")
        self.assertEqual(out[2]["attribution"], "llm")
        self.assertEqual(out[2]["emotion"], "curious")
        self.assertEqual(out[3]["speaker"], "system")

    def test_parse_chapter_script_smart_caching_and_fallback(self) -> None:
        characters = [{"en": "Su Qing", "aliases": ["Sister Qing"], "gender": "female"}]
        text = 'A voice asked softly, "Will you stay until dawn?"'
        calls = {"n": 0}

        def fake_caller(**_kwargs: Any) -> DialogueTagBatch:
            calls["n"] += 1
            return DialogueTagBatch(
                tags=[DialogueTagItem(segment_index=1, speaker="Sister Qing", emotion="gentle")]
            )

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "scripts" / "ch_0001_llm.json"
            first = parse_chapter_script_smart(
                text,
                characters=characters,
                use_llm_tagger=True,
                llm_provider="anthropic",
                cache_path=cache_file,
                llm_caller=fake_caller,
            )
            self.assertEqual(calls["n"], 1)
            self.assertTrue(cache_file.is_file())
            self.assertEqual(first[1]["speaker"], "Su Qing")

            # Second call with identical inputs hits disk cache without calling LLM again
            second = parse_chapter_script_smart(
                text,
                characters=characters,
                use_llm_tagger=True,
                llm_provider="anthropic",
                cache_path=cache_file,
                llm_caller=fake_caller,
            )
            self.assertEqual(calls["n"], 1)
            self.assertEqual(second[1]["speaker"], "Su Qing")

            # Changed chapter text invalidates fingerprint cache
            parse_chapter_script_smart(
                text + " She waited.",
                characters=characters,
                use_llm_tagger=True,
                llm_provider="anthropic",
                cache_path=cache_file,
                llm_caller=fake_caller,
            )
            self.assertEqual(calls["n"], 2)

        # Graceful fallback on LLM error when strict_llm=False
        def broken_caller(**_kwargs: Any) -> DialogueTagBatch:
            raise RuntimeError("Simulated API outage")

        fallback = parse_chapter_script_smart(
            text,
            characters=characters,
            use_llm_tagger=True,
            cache_path=None,
            strict_llm=False,
            llm_caller=broken_caller,
        )
        self.assertEqual(len(fallback), 2)
        self.assertEqual(fallback[1]["attribution"], "heuristic")

    def test_audiobook_export_and_preview_endpoint_with_llm_tagger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)
            calls = {"n": 0}

            def fake_invoke(**_kwargs: Any) -> dict[str, Any]:
                calls["n"] += 1
                return {
                    "tags": [
                        {"segment_index": 2, "speaker": "Lin Mo", "emotion": "tense"},
                        {"segment_index": 3, "speaker": "Su Qing", "emotion": "curious"},
                    ]
                }

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as server:
                cast_mod = server._import_module("audiobook_cast")
                with (
                    mock.patch("src.audiobook_cast._invoke_tagger_llm", side_effect=fake_invoke),
                    mock.patch.object(cast_mod, "_invoke_tagger_llm", side_effect=fake_invoke),
                ):
                    base_url = f"http://127.0.0.1:{server.port}"
                    client = _CookieHttpClient(base_url)
                    status, data = client.request(
                        "POST",
                        "/api/books/demo_book/audiobook/script-preview",
                        {
                            "chapter_index": 1,
                            "use_llm_tagger": True,
                            "tagger_provider": "gemini",
                        },
                    )
                    self.assertEqual(status, 200, data)
                    self.assertEqual(data["tagger_mode"], "llm")
                    self.assertGreaterEqual(data["llm_tagged_count"], 1)
                    speakers = [s.get("speaker") for s in data["segments"]]
                    self.assertIn("Su Qing", speakers)
                    self.assertEqual(calls["n"], 1)

                    export_res = export_audiobook(
                        root_dir=root,
                        slug="demo_book",
                        fmt="mp3_zip",
                        backend="silent",
                        multi_voice=True,
                        llm_dialogue_tagger=True,
                        tagger_provider="gemini",
                    )
                    self.assertTrue(Path(export_res["mp3_zip_path"]).is_file())
                    self.assertTrue(export_res["llm_dialogue_tagger"])


class TestWorkspaceTenantIsolation(unittest.TestCase):
    """Verify multi-tenant workspace CRUD and strict isolation across API endpoints."""

    def test_workspace_isolation_rbac_and_crud(self) -> None:
        catalog = [
            {
                "slug": "book_def",
                "en_title": "Default Realm",
                "zh_title": "默认界",
                "author": "Author D",
                "genre": "Xianxia",
                "source_lang": "zh",
                "workspace_id": "default",
            },
            {
                "slug": "book_a",
                "en_title": "Alpha Chronicles",
                "zh_title": "甲界",
                "author": "Author A",
                "genre": "Fantasy",
                "source_lang": "zh",
                "workspace_id": "team_a",
            },
            {
                "slug": "book_b",
                "en_title": "Beta Chronicles",
                "zh_title": "乙界",
                "author": "Author B",
                "genre": "SciFi",
                "source_lang": "zh",
                "workspace_id": "team_b",
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root, catalog=catalog)
            (root / "library" / "book_a.epub").write_bytes(b"PK\x03\x04dummy-epub-a")
            (root / "library" / "book_b.epub").write_bytes(b"PK\x03\x04dummy-epub-b")
            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as server:
                base_url = f"http://127.0.0.1:{server.port}"
                admin = _CookieHttpClient(base_url)
                ed_a = _CookieHttpClient(base_url)
                ed_b = _CookieHttpClient(base_url)

                # Setup admin
                s, _ = admin.request(
                    "POST",
                    "/api/auth/setup",
                    {"username": "alice", "password": "secret-password-1"},
                )
                self.assertIn(s, (200, 201))

                # Create workspaces
                s, ws_a = admin.request("POST", "/api/workspaces", {"id": "team_a", "name": "Team Alpha"})
                self.assertEqual(s, 201, ws_a)
                s, ws_b = admin.request("POST", "/api/workspaces", {"id": "team_b", "name": "Team Beta"})
                self.assertEqual(s, 201, ws_b)

                # Default workspace cannot be deleted
                s, _ = admin.request("DELETE", "/api/workspaces/default")
                self.assertEqual(s, 400)

                # Create workspace-scoped editors
                s, _ = admin.request(
                    "POST",
                    "/api/auth/users",
                    {
                        "username": "ed_a",
                        "password": "password-a-123",
                        "role": "editor",
                        "workspaces": ["team_a"],
                    },
                )
                self.assertEqual(s, 201)
                s, _ = admin.request(
                    "POST",
                    "/api/auth/users",
                    {
                        "username": "ed_b",
                        "password": "password-b-123",
                        "role": "editor",
                        "workspaces": ["team_b"],
                    },
                )
                self.assertEqual(s, 201)

                s, _ = ed_a.request("POST", "/api/auth/login", {"username": "ed_a", "password": "password-a-123"})
                self.assertEqual(s, 200)
                s, _ = ed_b.request("POST", "/api/auth/login", {"username": "ed_b", "password": "password-b-123"})
                self.assertEqual(s, 200)

                # ed_a sees ONLY team_a workspaces and book_a everywhere
                s, ws_list_a = ed_a.request("GET", "/api/workspaces")
                self.assertEqual(s, 200)
                self.assertEqual([w["id"] for w in ws_list_a["workspaces"]], ["team_a"])

                s, books_a = ed_a.request("GET", "/api/books")
                self.assertEqual(s, 200)
                self.assertEqual([b["slug"] for b in books_a["books"]], ["book_a"])

                s, dash_a = ed_a.request("GET", "/api/dashboard")
                self.assertEqual(s, 200)
                self.assertEqual([b["slug"] for b in dash_a["books"]], ["book_a"])

                s, cat_a = ed_a.request("GET", "/api/catalog")
                self.assertEqual(s, 200)
                self.assertEqual([b["slug"] for b in cat_a["books"]], ["book_a"])

                s, _ = ed_a.request("PUT", "/api/library/book_a", {"current_chapter": 1})
                self.assertEqual(s, 200)
                s, _ = ed_a.request("PUT", "/api/library/book_b", {"current_chapter": 1})
                self.assertEqual(s, 403)
                s, lib_a = ed_a.request("GET", "/api/library")
                self.assertEqual(s, 200)
                self.assertEqual(set(lib_a["books"].keys()), {"book_a"})

                s, search_a = ed_a.request("GET", "/api/search?q=Chronicles")
                self.assertEqual(s, 200)
                self.assertTrue(all(h["slug"] == "book_a" for h in search_a.get("results", [])))
                self.assertGreaterEqual(len(search_a.get("results", [])), 1)

                admin.request("POST", "/api/db/sync", {})
                s, db_a = ed_a.request("GET", "/api/db/search?q=Chronicles")
                self.assertEqual(s, 200)
                self.assertTrue(all(h["slug"] == "book_a" for h in db_a.get("hits", [])))
                self.assertGreaterEqual(len(db_a.get("hits", [])), 1)

                s, analytics_a = ed_a.request("GET", "/api/analytics")
                self.assertEqual(s, 200)
                self.assertEqual([b["slug"] for b in analytics_a.get("books", [])], ["book_a"])

                s, opds_a = ed_a.request("GET", "/opds/all")
                self.assertEqual(s, 200)
                self.assertIn("Alpha Chronicles", opds_a)
                self.assertNotIn("Beta Chronicles", opds_a)

                # Cross-tenant direct access is rejected with 403
                s, _ = ed_a.request("GET", "/api/books/book_b")
                self.assertEqual(s, 403)
                s, _ = ed_a.request("GET", "/api/books/book_b/chapters")
                self.assertEqual(s, 403)
                s, _ = ed_b.request("GET", "/api/books/book_a")
                self.assertEqual(s, 403)

                # Admin sees all 3, and ?workspace= filters cleanly
                s, books_all = admin.request("GET", "/api/books")
                self.assertEqual(s, 200)
                self.assertEqual(
                    {b["slug"] for b in books_all["books"]},
                    {"book_def", "book_a", "book_b"},
                )
                s, books_filtered = admin.request("GET", "/api/books?workspace=team_b")
                self.assertEqual(s, 200)
                self.assertEqual([b["slug"] for b in books_filtered["books"]], ["book_b"])

                # Deleting team_b reassigns its users and books back to default
                s, del_res = admin.request("DELETE", "/api/workspaces/team_b")
                self.assertEqual(s, 200, del_res)
                self.assertEqual(del_res["reassigned_users"], 1)
                s, books_ed_b_after = ed_b.request("GET", "/api/books")
                self.assertEqual(s, 200)
                self.assertEqual(
                    {b["slug"] for b in books_ed_b_after["books"]},
                    {"book_def", "book_b"},
                )


class TestCrdtAndWebSocketCollab(unittest.TestCase):
    """Verify RGA CRDT convergence and live multi-client WebSocket co-editing."""

    def test_rga_document_convergence_out_of_order_and_anchors(self) -> None:
        base = RGADocument.from_text("hello", site_id="base")
        snap = base.to_snapshot()
        doc_a = RGADocument.from_snapshot(snap, site_id="alice")
        doc_b = RGADocument.from_snapshot(snap, site_id="bob")

        ops_a = doc_a.diff_and_apply("hi hello")
        ops_b = doc_b.diff_and_apply("hello world")
        self.assertEqual(doc_a.text(), "hi hello")
        self.assertEqual(doc_b.text(), "hello world")

        doc_a.apply_ops(ops_b)
        doc_b.apply_ops(ops_a)
        self.assertEqual(doc_a.text(), doc_b.text())
        self.assertEqual(doc_a.text(), "hi hello world")

        # Out-of-order delivery: reverse insert sequence + delete arriving before insert
        doc_src = RGADocument(site_id="src")
        insert_ops = doc_src.local_insert_text(0, "XYZ")
        del_ops = doc_src.local_delete_range(1, 1)  # removes 'Y' -> "XZ"
        doc_late = RGADocument(site_id="late")
        doc_late.apply_ops(del_ops + list(reversed(insert_ops)))
        self.assertEqual(doc_late.text(), "XZ")

        # Cursor anchor tracks across remote prepend
        anchor = doc_b.anchor_for_offset(8)  # inside "world"
        prepend = doc_a.local_insert_text(0, ">> ")
        doc_b.apply_ops(prepend)
        self.assertEqual(doc_b.offset_for_anchor(anchor), 11)

        # Snapshot roundtrip
        rehydrated = RGADocument.from_snapshot(doc_b.to_snapshot(), site_id="c")
        self.assertEqual(rehydrated.text(), doc_b.text())

    def test_live_websocket_two_editors_concurrent_merge_cursor_save_and_rbac(self) -> None:
        catalog = [
            {
                "slug": "book_a",
                "en_title": "CoEdit Novel",
                "zh_title": "共编",
                "author": "Tester",
                "source_lang": "zh",
                "workspace_id": "team_a",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root, catalog=catalog)
            # Clean deterministic Chapter 1 initial text
            tr_path = root / "work" / "book_a" / "translated.json"
            tr_data = json.loads(tr_path.read_text(encoding="utf-8"))
            tr_data["chapters"][0]["translation"] = "Opening line."
            tr_path.write_text(json.dumps(tr_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as server:
                base_url = f"http://127.0.0.1:{server.port}"
                admin = _CookieHttpClient(base_url)
                bob = _CookieHttpClient(base_url)
                carol = _CookieHttpClient(base_url)
                eve = _CookieHttpClient(base_url)
                outsider = _CookieHttpClient(base_url)

                admin.request("POST", "/api/auth/setup", {"username": "alice", "password": "secret-password-1"})
                admin.request("POST", "/api/workspaces", {"id": "team_a", "name": "Team A"})
                admin.request("POST", "/api/workspaces", {"id": "team_b", "name": "Team B"})
                admin.request("POST", "/api/auth/users", {"username": "bob", "password": "bob-password-1", "role": "editor", "workspaces": ["team_a"]})
                admin.request("POST", "/api/auth/users", {"username": "carol", "password": "carol-password-1", "role": "editor", "workspaces": ["team_a"]})
                admin.request("POST", "/api/auth/users", {"username": "eve", "password": "eve-password-1", "role": "reader", "workspaces": ["team_a"]})
                admin.request("POST", "/api/auth/users", {"username": "outsider", "password": "out-password-1", "role": "editor", "workspaces": ["team_b"]})

                bob.request("POST", "/api/auth/login", {"username": "bob", "password": "bob-password-1"})
                carol.request("POST", "/api/auth/login", {"username": "carol", "password": "carol-password-1"})
                eve.request("POST", "/api/auth/login", {"username": "eve", "password": "eve-password-1"})
                outsider.request("POST", "/api/auth/login", {"username": "outsider", "password": "out-password-1"})

                ws_base = base_url.replace("http://", "ws://")
                ws_url = f"{ws_base}/api/ws/collab/book_a/1"

                # Cross-workspace outsider cannot connect to team_a book
                with self.assertRaises(InvalidStatus) as ctx:
                    with ws_connect(ws_url, proxy=None, additional_headers={"Cookie": outsider.cookie_header()}):
                        pass
                self.assertEqual(ctx.exception.response.status_code, 403)

                with (
                    ws_connect(ws_url, proxy=None, additional_headers={"Cookie": bob.cookie_header()}) as ws_bob,
                    ws_connect(ws_url, proxy=None, additional_headers={"Cookie": carol.cookie_header()}) as ws_carol,
                    ws_connect(ws_url, proxy=None, additional_headers={"Cookie": eve.cookie_header()}) as ws_eve,
                ):
                    init_bob = json.loads(ws_bob.recv(timeout=5))
                    init_carol = json.loads(ws_carol.recv(timeout=5))
                    init_eve = json.loads(ws_eve.recv(timeout=5))

                    self.assertEqual(init_bob["type"], "init")
                    self.assertFalse(init_bob["readonly"])
                    self.assertFalse(init_carol["readonly"])
                    self.assertTrue(init_eve["readonly"])

                    doc_bob = RGADocument.from_snapshot(init_bob["snapshot"], site_id=init_bob["site_id"])
                    doc_carol = RGADocument.from_snapshot(init_carol["snapshot"], site_id=init_carol["site_id"])
                    self.assertEqual(doc_bob.text(), "Opening line.")
                    self.assertEqual(doc_carol.text(), "Opening line.")

                    epoch = int(init_bob["epoch"])

                    # Reader role blocked from applying ops or saving
                    ws_eve.send(json.dumps({"type": "ops", "epoch": epoch, "ops": [{"op": "ins", "id": [99, "eve"], "parent": [0, ""], "ch": "X"}]}))
                    eve_err = json.loads(ws_eve.recv(timeout=5))
                    while eve_err["type"] in ("peer_joined", "peer_left"):
                        eve_err = json.loads(ws_eve.recv(timeout=5))
                    self.assertEqual(eve_err["type"], "error")

                    # Concurrent edits: Bob appends " [Bob]", Carol prepends "Intro: "
                    ops_bob = doc_bob.diff_and_apply("Opening line. [Bob]")
                    ops_carol = doc_carol.diff_and_apply("Intro: Opening line.")
                    ws_bob.send(json.dumps({"type": "ops", "epoch": epoch, "ops": ops_bob}))
                    ws_carol.send(json.dumps({"type": "ops", "epoch": epoch, "ops": ops_carol}))

                    def pump_until(sock: Any, target_types: set[str], doc: RGADocument | None = None) -> dict[str, Any]:
                        while True:
                            msg = json.loads(sock.recv(timeout=5))
                            if msg["type"] == "ops" and doc is not None:
                                doc.apply_ops(msg["ops"])
                            if msg["type"] in target_types:
                                return msg

                    pump_until(ws_bob, {"ops"}, doc_bob)
                    pump_until(ws_carol, {"ops"}, doc_carol)
                    self.assertEqual(doc_bob.text(), "Intro: Opening line. [Bob]")
                    self.assertEqual(doc_carol.text(), "Intro: Opening line. [Bob]")

                    # Cursor broadcast
                    ws_bob.send(json.dumps({"type": "cursor", "start": 7, "end": 7}))
                    cursor_msg = pump_until(ws_carol, {"peer_cursor"}, doc_carol)
                    self.assertEqual(cursor_msg["site_id"], init_bob["site_id"])
                    self.assertEqual(cursor_msg["cursor_start"], 7)

                    # Save via WebSocket persists merged text & bumps OCC version
                    ws_carol.send(json.dumps({"type": "save", "comment": "CRDT merge"}))
                    saved_msg = pump_until(ws_bob, {"saved"}, doc_bob)
                    self.assertEqual(saved_msg["version"], 2)

                    s, ch_after = bob.request("GET", "/api/books/book_a/chapters/1")
                    self.assertEqual(s, 200)
                    self.assertIn("Intro: Opening line. [Bob]", ch_after["translation"])
                    self.assertEqual(ch_after["version"], 2)


if __name__ == "__main__":
    unittest.main()
