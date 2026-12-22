"""Sprint 2 (v1.4.0) server hardening regression tests: Range 206, SQLite single-book sync, CRDT caps, CSV formula, ReDoS, scheduler."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import analytics  # noqa: E402
import windows_scheduler  # noqa: E402
from server import editor_tools  # noqa: E402
from server.app import LoreLockServer  # noqa: E402
from server.collab import CollaborationHub  # noqa: E402
from server.crdt import MAX_PENDING_OPS, RGADocument  # noqa: E402
from server.db import LoreLockDB  # noqa: E402


class TestSprint2ServerHardening(unittest.TestCase):
    def test_http_range_206_partial_content_and_416(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
            (root / "work" / "audio_demo" / "illustrations").mkdir(parents=True, exist_ok=True)
            (root / "library").mkdir(parents=True, exist_ok=True)
            (root / "catalog.json").write_text(
                json.dumps([{"slug": "audio_demo", "en_title": "Audio Demo"}]),
                encoding="utf-8",
            )
            (root / "calques.json").write_text("{}\n", encoding="utf-8")
            sample_bytes = bytes(range(64))
            (root / "work" / "audio_demo" / "illustrations" / "clip.png").write_bytes(sample_bytes)

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                base = f"http://127.0.0.1:{srv.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                req = urllib.request.Request(
                    f"{base}/api/books/audio_demo/illustrations/clip.png",
                    headers={"Range": "bytes=10-19"},
                )
                with opener.open(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 206)
                    self.assertEqual(resp.headers.get("Accept-Ranges"), "bytes")
                    self.assertEqual(resp.headers.get("Content-Range"), "bytes 10-19/64")
                    self.assertEqual(resp.read(), sample_bytes[10:20])

                req_bad = urllib.request.Request(
                    f"{base}/api/books/audio_demo/illustrations/clip.png",
                    headers={"Range": "bytes=999-1000"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(req_bad, timeout=5)
                self.assertEqual(ctx.exception.code, 416)

    def test_sqlite_sync_single_book_and_escaped_fts_snippet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bdir = root / "work" / "fts_book"
            bdir.mkdir(parents=True, exist_ok=True)
            (root / "catalog.json").write_text(
                json.dumps([{"slug": "fts_book", "en_title": "FTS Book"}]),
                encoding="utf-8",
            )
            (bdir / "translated.json").write_text(
                json.dumps(
                    {
                        "chapters": [
                            {
                                "index": 1,
                                "translation": "## Chapter 1: Blade\n\n<script>alert(1)</script> jade blade strikes.",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            db = LoreLockDB(root)
            res = db.sync_single_book("fts_book", root)
            self.assertEqual(res["books"], 1)
            self.assertEqual(res["chapters"], 1)

            hits = db.fts_search("blade", slug="fts_book")
            self.assertEqual(len(hits), 1)
            self.assertIn("<mark>blade</mark>", hits[0]["snippet"].lower())
            self.assertNotIn("<script>", hits[0]["snippet"])
            self.assertIn("&lt;script&gt;", hits[0]["snippet"])

    def test_crdt_pending_cap_and_save_clock_race_guard(self) -> None:
        doc = RGADocument("s1")
        for i in range(MAX_PENDING_OPS + 50):
            doc.apply_insert((i + 1, "peer"), (999999, "missing"), "x")
        self.assertLessEqual(len(doc._pending_inserts), MAX_PENDING_OPS)

        hub = CollaborationHub()
        hub.join_room("demo", 1, initial_text="Hello", version=1, user_id="u1", display_name="U1", readonly=False, ws=None)
        snap = hub.get_room_snapshot_for_save("demo", 1)
        self.assertIsNotNone(snap)
        text, ver, clock = snap
        self.assertEqual(text, "Hello")
        self.assertEqual(ver, 1)

        # Simulate concurrent op arriving mid-save -> room.dirty must STAY True
        hub.apply_room_ops(
            "demo",
            1,
            list(hub._rooms[("demo", 1)].peers.keys())[0],
            epoch=1,
            ops=[{"t": "i", "id": [clock + 1, "peer1"], "p": [0, ""], "c": "!"}],
        )
        hub.mark_room_saved("demo", 1, version=2, editor="u1", saved_clock=clock)
        self.assertTrue(hub._rooms[("demo", 1)].dirty)

        # Oversized op batch rejected
        with self.assertRaises(ValueError):
            hub.apply_room_ops(
                "demo",
                1,
                list(hub._rooms[("demo", 1)].peers.keys())[0],
                epoch=1,
                ops=[{"t": "d", "id": [1, "a"]}] * 5001,
            )

    def test_csv_formula_neutralization_and_redos_guard(self) -> None:
        self.assertEqual(analytics._neutralize_csv_cell("=CMD|' /C calc'!A0"), "'=CMD|' /C calc'!A0")
        self.assertEqual(analytics._neutralize_csv_cell("+1+1"), "'+1+1")
        self.assertEqual(analytics._neutralize_csv_cell("Safe Title"), "Safe Title")

        with self.assertRaises(ValueError):
            editor_tools._compile_search_pattern("(a+)+$", use_regex=True)
        with self.assertRaises(ValueError):
            editor_tools._compile_search_pattern("a" * 600, use_regex=True)

    def test_windows_scheduler_uses_valid_factory_cli_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xml = windows_scheduler.build_tracker_task_xml(root, interval_minutes=30, dry_run_flag=True)
            self.assertIn("factory", xml)
            self.assertNotIn("track run-once", xml)


if __name__ == "__main__":
    unittest.main()
