"""Unit and concurrency tests for LoreLock v6 SQLite WAL DB, FTS5, OCC, comments, and CollaborationHub."""

from __future__ import annotations

import json
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from server.collab import CollaborationHub  # noqa: E402
from server.db import LoreLockDB, VersionConflictError  # noqa: E402
from server.store import ConflictError, InvalidSlugError, PathTraversalError  # noqa: E402


def _seed_workspace(root: Path) -> None:
    """Create a minimal workspace with `catalog.json`, `chapters.json`, and `translated.json`."""
    (root / "work" / "demo_book").mkdir(parents=True, exist_ok=True)
    (root / "work" / "other_book").mkdir(parents=True, exist_ok=True)

    catalog = [
        {
            "slug": "demo_book",
            "zh_title": "问道长生",
            "en_title": "Seeking Immortality",
            "author": "墨羽",
            "genre": "Xianxia",
            "source_lang": "zh",
        },
        {
            "slug": "other_book",
            "zh_title": "星海归途",
            "en_title": "Starlight Return",
            "author": "清风",
            "genre": "Sci-Fi",
            "source_lang": "zh",
        },
    ]
    (root / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    raw_chapters = [
        {"index": 1, "title": "第1章 山门", "text": "林默站在青石台阶前。"},
        {"index": 2, "title": "第2章 镇妖关", "text": "烛火微明，长老开口。"},
    ]
    (root / "work" / "demo_book" / "chapters.json").write_text(
        json.dumps(raw_chapters, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    translated_demo = {
        "metadata": {"total_chapters": 2, "source_lang": "zh"},
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 山门",
                "translation": "## Chapter 1: Stepping Through the Gate\n\nLin Mo stepped onto the mossy stone path.",
                "qa_status": "passed_first_try",
                "qa_issues": [],
            },
            {
                "index": 2,
                "source_title": "第2章 镇妖关",
                "translation": "## Chapter 2: Demon Suppressing Pass\n\nCandlelight flickered across the silent hall.",
                "qa_status": "auto_healed",
                "qa_issues": ["minor_style_note"],
            },
        ],
    }
    (root / "work" / "demo_book" / "translated.json").write_text(
        json.dumps(translated_demo, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    translated_other = {
        "metadata": {"total_chapters": 1, "source_lang": "zh"},
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 启航",
                "translation": "## Chapter 1: Orbital Launch\n\nThe starship cleared the upper atmosphere.",
                "qa_status": "passed_first_try",
                "qa_issues": [],
            }
        ],
    }
    (root / "work" / "other_book" / "translated.json").write_text(
        json.dumps(translated_other, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


class TestLoreLockDB(unittest.TestCase):
    """Tests for `LoreLockDB` WAL mode, sync, FTS5, OCC revisions, comments, and offline queue."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        _seed_workspace(self.root)
        self.db = LoreLockDB(self.root)

    def tearDown(self) -> None:
        self.db.close()
        self._tmpdir.cleanup()

    def test_wal_mode_and_status(self) -> None:
        status = self.db.status()
        self.assertEqual(Path(status["db_path"]).resolve(), (self.root / "work" / "lorelock.db").resolve())
        self.assertTrue(status["wal_active"])
        self.assertEqual(status["journal_mode"], "wal")
        self.assertGreater(status["size_bytes"], 0)
        self.assertEqual(
            status["counts"],
            {
                "books": 0,
                "chapters": 0,
                "revisions": 0,
                "comments": 0,
                "offline_queue": 0,
            },
        )

    def test_workspace_sync_is_idempotent_and_populates_fts(self) -> None:
        res1 = self.db.sync_from_workspace()
        self.assertEqual(res1, {"books": 2, "chapters": 3})

        res2 = self.db.sync_from_workspace()
        self.assertEqual(res2, {"books": 2, "chapters": 3})

        status = self.db.status()
        self.assertEqual(status["counts"]["books"], 2)
        self.assertEqual(status["counts"]["chapters"], 3)

        ch1 = self.db.get_chapter("demo_book", 1)
        self.assertIsNotNone(ch1)
        assert ch1 is not None
        self.assertEqual(ch1["en_title"], "Stepping Through the Gate")
        self.assertEqual(ch1["raw_title"], "第1章 山门")
        self.assertIn("青石台阶", ch1["raw_text"])
        self.assertEqual(ch1["version"], 1)

        ch2 = self.db.get_chapter("demo_book", 2)
        self.assertIsNotNone(ch2)
        assert ch2 is not None
        self.assertEqual(ch2["qa_issues"], ["minor_style_note"])

    def test_fts5_search_sanitization_and_sync_on_update_delete(self) -> None:
        self.db.sync_from_workspace()

        hits = self.db.fts_search("mossy stone")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["slug"], "demo_book")
        self.assertEqual(hits[0]["chapter_index"], 1)
        self.assertIn("<mark>", hits[0]["snippet"])

        # Slug scoping
        self.assertEqual(self.db.fts_search("atmosphere", slug="demo_book"), [])
        other_hits = self.db.fts_search("atmosphere", slug="other_book")
        self.assertEqual(len(other_hits), 1)

        # Update chapter via OCC -> FTS5 must reflect new text and drop removed terms
        self.db.save_chapter_occ(
            "demo_book",
            1,
            "## Chapter 1: Jade Courtyard\n\nLin Mo walked through the jade courtyard.",
            expected_version=1,
            editor="alice",
        )
        self.assertEqual(self.db.fts_search("mossy"), [])
        jade_hits = self.db.fts_search("jade courtyard")
        self.assertEqual(len(jade_hits), 1)
        self.assertEqual(jade_hits[0]["en_title"], "Jade Courtyard")

        # Direct SQL delete keeps FTS5 in sync via trigger
        with self.db._transaction() as conn:
            conn.execute(
                "DELETE FROM chapters WHERE slug = ? AND chapter_index = ?",
                ("demo_book", 1),
            )
        self.assertEqual(self.db.fts_search("jade courtyard"), [])

        # Special punctuation & FTS5 syntax edge cases must never crash SQLite
        for nasty_query in (
            "",
            '""":::***---',
            '"unclosed quote',
            "slug:demo_book OR NOT NEAR()",
            "candle* -hall --comment (test)",
            "flickered: 'silent' ^hall",
        ):
            res = self.db.fts_search(nasty_query)
            self.assertIsInstance(res, list)

        punct_hits = self.db.fts_search('"Candlelight" -flickered: *silent*')
        self.assertEqual(len(punct_hits), 1)
        self.assertEqual(punct_hits[0]["chapter_index"], 2)

    def test_occ_conflict_and_revision_restore(self) -> None:
        self.db.sync_from_workspace()

        v2 = self.db.save_chapter_occ(
            "demo_book",
            1,
            "## Chapter 1: Stepping Through the Gate\n\nVersion two prose.",
            expected_version=1,
            editor="alice",
            comment="Tightened opening",
        )
        self.assertEqual(v2["version"], 2)
        self.assertEqual(v2["updated_by"], "alice")

        # Stale expected_version=1 must raise VersionConflictError
        with self.assertRaises(VersionConflictError) as ctx:
            self.db.save_chapter_occ(
                "demo_book",
                1,
                "## Chapter 1: Stale Edit\n\nShould fail.",
                expected_version=1,
                editor="bob",
            )
        self.assertIsInstance(ctx.exception, ConflictError)
        self.assertEqual(ctx.exception.current_version, 2)
        self.assertIn("Version two prose.", ctx.exception.current_translation)
        self.assertEqual(ctx.exception.updated_by, "alice")
        self.assertTrue(ctx.exception.updated_at)

        revs = self.db.list_revisions("demo_book", 1)
        self.assertEqual(len(revs), 1)
        self.assertEqual(revs[0]["version"], 1)
        self.assertIn("mossy stone path", revs[0]["translation"])
        self.assertEqual(revs[0]["comment"], "Tightened opening")

        # Restore revision 1 -> becomes version 3, v2 is archived
        restored = self.db.restore_revision("demo_book", 1, revs[0]["id"], editor="carol")
        self.assertEqual(restored["version"], 3)
        self.assertEqual(restored["updated_by"], "carol")
        self.assertIn("mossy stone path", restored["translation"])

        revs_after = self.db.list_revisions("demo_book", 1)
        self.assertEqual([r["version"] for r in revs_after], [2, 1])
        self.assertEqual(len(self.db.fts_search("mossy")), 1)

        with self.assertRaises(FileNotFoundError):
            self.db.restore_revision("demo_book", 1, 999999)

    def test_comments_crud(self) -> None:
        c1 = self.db.add_comment(
            "demo_book",
            1,
            "Check honorific translation here.",
            author="alice",
            paragraph_index=2,
        )
        c2 = self.db.add_comment(
            "demo_book",
            1,
            "Opening line reads great.",
            author="bob",
            paragraph_index=0,
        )
        self.assertFalse(c1["resolved"])

        listed = self.db.list_comments("demo_book", 1)
        self.assertEqual([c["id"] for c in listed], [c2["id"], c1["id"]])

        updated = self.db.update_comment(
            "demo_book",
            1,
            c1["id"],
            resolved=True,
            body="Updated: honorific looks consistent.",
        )
        self.assertTrue(updated["resolved"])
        self.assertEqual(updated["body"], "Updated: honorific looks consistent.")

        deleted = self.db.delete_comment("demo_book", 1, c2["id"])
        self.assertEqual(deleted, {"deleted": c2["id"]})
        self.assertEqual(len(self.db.list_comments("demo_book", 1)), 1)

        with self.assertRaises(ValueError):
            self.db.add_comment("demo_book", 1, "   ")
        with self.assertRaises(FileNotFoundError):
            self.db.delete_comment("demo_book", 1, "nonexistent")

    def test_offline_queue_crud(self) -> None:
        job1 = self.db.enqueue_offline_job("translate", slug="demo_book", options={"chapters": [1, 2]})
        job2 = self.db.enqueue_offline_job("export", slug="other_book", options={"format": "epub"})
        self.assertEqual(job1["status"], "queued")
        self.assertEqual(job1["attempts"], 0)
        self.assertEqual(job1["options"], {"chapters": [1, 2]})

        all_jobs = self.db.list_offline_jobs()
        self.assertEqual(len(all_jobs), 2)

        failed = self.db.mark_offline_job(
            job1["id"],
            "failed",
            last_error="Network offline",
            increment_attempts=True,
        )
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["attempts"], 1)
        self.assertEqual(failed["last_error"], "Network offline")

        queued_only = self.db.list_offline_jobs(status="queued")
        self.assertEqual([j["id"] for j in queued_only], [job2["id"]])

        self.assertEqual(self.db.delete_offline_job(job1["id"]), {"deleted": job1["id"]})
        self.assertEqual(len(self.db.list_offline_jobs()), 1)

        with self.assertRaises(FileNotFoundError):
            self.db.mark_offline_job("missing_id", "completed")

    def test_concurrent_thread_writes_and_occ_race(self) -> None:
        self.db.sync_from_workspace()

        errors: list[BaseException] = []
        occ_winners: list[str] = []
        occ_conflicts = 0
        counter_lock = threading.Lock()
        barrier = threading.Barrier(6)

        def _race_occ(worker_idx: int) -> None:
            nonlocal occ_conflicts
            try:
                barrier.wait(timeout=5.0)
                self.db.save_chapter_occ(
                    "demo_book",
                    1,
                    f"## Chapter 1: Race\n\nEdit by worker {worker_idx}.",
                    expected_version=1,
                    editor=f"worker-{worker_idx}",
                )
                with counter_lock:
                    occ_winners.append(f"worker-{worker_idx}")
            except VersionConflictError:
                with counter_lock:
                    occ_conflicts += 1
            except BaseException as exc:  # pragma: no cover
                with counter_lock:
                    errors.append(exc)

        threads = [threading.Thread(target=_race_occ, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)

        self.assertEqual(errors, [])
        self.assertEqual(len(occ_winners), 1)
        self.assertEqual(occ_conflicts, 5)

        # Parallel independent chapter writes and comment inserts across threads
        def _write_worker(worker_idx: int) -> None:
            try:
                ch_idx = 10 + worker_idx
                self.db.save_chapter_occ(
                    "demo_book",
                    ch_idx,
                    f"## Chapter {ch_idx}: Thread {worker_idx}\n\nUnique token threadtok_{worker_idx}.",
                    editor=f"thread-{worker_idx}",
                )
                self.db.add_comment(
                    "demo_book",
                    ch_idx,
                    f"Note from thread {worker_idx}",
                    author=f"thread-{worker_idx}",
                )
            except BaseException as exc:  # pragma: no cover
                with counter_lock:
                    errors.append(exc)

        w_threads = [threading.Thread(target=_write_worker, args=(i,)) for i in range(8)]
        for t in w_threads:
            t.start()
        for t in w_threads:
            t.join(timeout=10.0)

        self.assertEqual(errors, [])
        self.assertEqual(self.db.status()["counts"]["comments"], 8)
        self.assertEqual(len(self.db.fts_search("threadtok_5")), 1)

    def test_slug_validation_and_containment(self) -> None:
        with self.assertRaises(InvalidSlugError):
            self.db.get_chapter("../escape", 1)
        with self.assertRaises(PathTraversalError):
            LoreLockDB(self.root)
            from server.store import resolve_contained_path

            resolve_contained_path(self.root, "..", "outside.db")


class TestCollaborationHub(unittest.TestCase):
    """Tests for `CollaborationHub` presence tracking, TTL expiry, and SSE fan-out."""

    def test_presence_lifecycle_filtering_and_ttl_expiry(self) -> None:
        hub = CollaborationHub(presence_ttl_seconds=0.06)
        q = hub.subscribe()
        try:
            p1 = hub.heartbeat(
                "u1",
                display_name="Alice",
                slug="demo_book",
                chapter_index=1,
                view="editor",
                editing=True,
            )
            self.assertEqual(len(p1), 1)
            self.assertEqual(p1[0]["display_name"], "Alice")
            self.assertTrue(p1[0]["editing"])

            hub.heartbeat(
                "u2",
                display_name="Bob",
                slug="demo_book",
                chapter_index=2,
                view="reader",
                editing=False,
            )
            hub.heartbeat(
                "u3",
                display_name="Cara",
                slug="other_book",
                chapter_index=1,
                view="reader",
                editing=False,
            )

            self.assertEqual(len(hub.active_presence()), 3)
            self.assertEqual(len(hub.active_presence(slug="demo_book")), 2)
            ch1_users = hub.active_presence(slug="demo_book", chapter_index=1)
            self.assertEqual([u["user_id"] for u in ch1_users], ["u1"])

            remaining = hub.leave("u2")
            self.assertEqual({u["user_id"] for u in remaining}, {"u1", "u3"})

            # Wait past TTL -> remaining entries auto-prune
            time.sleep(0.1)
            self.assertEqual(hub.active_presence(), [])

            # Presence events were broadcast to subscriber queue
            events = []
            while not q.empty():
                events.append(q.get_nowait())
            self.assertGreaterEqual(len(events), 4)
            self.assertTrue(all(ev["event"] == "presence_update" for ev in events))
        finally:
            hub.unsubscribe(q)

    def test_broadcast_fanout_and_slow_subscriber_non_blocking(self) -> None:
        hub = CollaborationHub()
        fast_q = hub.subscribe()
        slow_q = hub.subscribe(maxsize=2)
        try:
            for idx, ev_type in enumerate(
                ("chapter_updated", "bible_updated", "comment_added", "comment_updated")
            ):
                delivered = hub.broadcast(ev_type, {"seq": idx, "slug": "demo_book"})
                self.assertEqual(delivered, 2)

            fast_events = []
            while not fast_q.empty():
                fast_events.append(fast_q.get_nowait())
            self.assertEqual(
                [e["event"] for e in fast_events],
                ["chapter_updated", "bible_updated", "comment_added", "comment_updated"],
            )

            # Slow queue kept latest 2 events without blocking broadcast
            slow_events = []
            while not slow_q.empty():
                slow_events.append(slow_q.get_nowait())
            self.assertEqual(len(slow_events), 2)
            self.assertEqual([e["data"]["seq"] for e in slow_events], [2, 3])

            hub.unsubscribe(slow_q)
            self.assertEqual(hub.broadcast("chapter_updated", {"seq": 99}), 1)
            self.assertEqual(fast_q.get_nowait()["data"]["seq"], 99)
            self.assertTrue(isinstance(fast_q, queue.Queue))
        finally:
            hub.unsubscribe(fast_q)
            hub.unsubscribe(slow_q)


if __name__ == "__main__":
    unittest.main()
