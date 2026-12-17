"""Unit and integration tests for Reader, Library, HTTP, and Translation performance optimizations."""

from __future__ import annotations

import gzip
import importlib
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import llm_client  # noqa: E402
import qa_utils  # noqa: E402
from server import reader_api  # noqa: E402
from server.app import LoreLockServer  # noqa: E402
from server.store import WorkspaceStore  # noqa: E402

tr_mod = importlib.import_module("03_translate")
from translate import checkpoints as tr_checkpoints  # noqa: E402
from translate import prompts as tr_prompts  # noqa: E402


def _make_bad_request(msg: str = "unsupported parameter") -> Exception:
    exc = RuntimeError(msg)
    exc.status_code = 400  # type: ignore[attr-defined]
    return exc


class TestReaderBackendCacheAndHttp(unittest.TestCase):
    """Verify reader_api bounded LRU caching, invalidation, HTTP gzip, and ETag 304."""

    def setUp(self) -> None:
        with reader_api._BOOK_CACHE_LOCK:
            reader_api._TRANSLATED_BOOK_CACHE.clear()
            reader_api._RAW_BOOK_CACHE.clear()

    def test_reader_api_caches_copies_and_invalidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "work"
            book_dir = work_dir / "big_book"
            book_dir.mkdir(parents=True, exist_ok=True)

            raw_chapters = [
                {"index": i, "title": f"第{i}章", "text": f"秦禹进入第{i}区。"}
                for i in range(1, 6)
            ]
            tr_doc = {
                "metadata": {"total_chapters": 5},
                "chapters": [
                    {
                        "index": i,
                        "source_title": f"第{i}章",
                        "hanzi_count": 10,
                        "english_word_count": 8,
                        "completeness_ratio": 0.8,
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "tl_notes": [{"id": "fn1", "note": "Note"}],
                        "translation": f"## Chapter {i}: Zone {i}\n\nQin Yu entered Zone {i}.",
                    }
                    for i in range(1, 6)
                ],
            }
            (book_dir / "chapters.json").write_text(json.dumps(raw_chapters), encoding="utf-8")
            (book_dir / "translated.json").write_text(json.dumps(tr_doc), encoding="utf-8")

            with (
                mock.patch.object(
                    reader_api,
                    "_load_translated_payload",
                    wraps=reader_api._load_translated_payload,
                ) as spy_tr,
                mock.patch.object(
                    reader_api,
                    "_load_raw_chapters",
                    wraps=reader_api._load_raw_chapters,
                ) as spy_raw,
            ):
                listed = reader_api.list_chapters(work_dir, "big_book", page=1, page_size=50)
                self.assertEqual(listed["total"], 5)
                self.assertEqual(spy_tr.call_count, 1)

                # Subsequent list/get/search hits memory cache
                ch1 = reader_api.get_chapter(work_dir, "big_book", 1)
                ch2 = reader_api.get_chapter(work_dir, "big_book", 2)
                searched = reader_api.list_chapters(
                    work_dir, "big_book", page=1, page_size=50, search="Zone 4"
                )
                self.assertEqual(searched["total"], 1)
                self.assertEqual(searched["chapters"][0]["index"], 4)
                self.assertEqual(spy_tr.call_count, 1)
                self.assertEqual(spy_raw.call_count, 1)

                # Mutating returned lists/dicts must not corrupt cached entries
                ch1["tl_notes"].append({"id": "mutated", "note": "bad"})
                ch1_again = reader_api.get_chapter(work_dir, "big_book", 1)
                self.assertEqual(len(ch1_again["tl_notes"]), 1)
                self.assertEqual(ch2["prev_index"], 1)
                self.assertEqual(ch2["next_index"], 3)

                # Editing chapter invalidates cache and reflects updated translation
                reader_api.update_chapter_translation(
                    work_dir,
                    "big_book",
                    1,
                    "## Chapter 1: Updated Arrival\n\nQin Yu stepped inside Zone 1 carefully.",
                )
                ch1_updated = reader_api.get_chapter(work_dir, "big_book", 1)
                self.assertIn("Updated Arrival", ch1_updated["translation"])

                # External mtime/size update invalidates automatically
                time.sleep(0.02)
                tr_doc2 = json.loads((book_dir / "translated.json").read_text(encoding="utf-8"))
                tr_doc2["chapters"][1]["translation"] = (
                    "## Chapter 2: External Edit\n\nQin Yu crossed Zone 2."
                )
                (book_dir / "translated.json").write_text(json.dumps(tr_doc2), encoding="utf-8")
                ch2_ext = reader_api.get_chapter(work_dir, "big_book", 2)
                self.assertIn("External Edit", ch2_ext["translation"])

    def test_reader_api_lru_eviction_bound(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "work"
            for i in range(reader_api._BOOK_CACHE_MAX_ENTRIES + 3):
                slug = f"book_{i}"
                bdir = work_dir / slug
                bdir.mkdir(parents=True, exist_ok=True)
                (bdir / "translated.json").write_text(
                    json.dumps(
                        {
                            "metadata": {"total_chapters": 1},
                            "chapters": [
                                {
                                    "index": 1,
                                    "source_title": "Ch 1",
                                    "translation": "## Chapter 1: Test\n\nBody prose.",
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                reader_api.list_chapters(work_dir, slug)
            with reader_api._BOOK_CACHE_LOCK:
                self.assertLessEqual(
                    len(reader_api._TRANSLATED_BOOK_CACHE),
                    reader_api._BOOK_CACHE_MAX_ENTRIES,
                )

    def test_http_gzip_and_etag_304(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "web").mkdir(parents=True, exist_ok=True)
            (root / "web" / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
            (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
            (root / "library").mkdir(parents=True, exist_ok=True)
            book_dir = root / "work" / "demo"
            book_dir.mkdir(parents=True, exist_ok=True)

            chapters = [
                {
                    "index": i,
                    "source_title": f"第{i}章 标题",
                    "hanzi_count": 20,
                    "english_word_count": 15,
                    "completeness_ratio": 0.75,
                    "qa_status": "passed_first_try",
                    "qa_issues": [],
                    "translation": f"## Chapter {i}: Long Chapter Title For Compression\n\n"
                    + ("Sample English prose sentence. " * 4),
                }
                for i in range(1, 35)
            ]
            (book_dir / "translated.json").write_text(
                json.dumps({"metadata": {"total_chapters": 34}, "chapters": chapters}),
                encoding="utf-8",
            )
            (book_dir / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"abcd" * 20)

            (root / "catalog.json").write_text("[]", encoding="utf-8")
            server = LoreLockServer(root, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base_url = f"http://127.0.0.1:{server.port}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                # Gzipped JSON response when Accept-Encoding: gzip is sent
                req_gz = urllib.request.Request(
                    f"{base_url}/api/books/demo/chapters?page=1&page_size=50",
                    headers={"Accept-Encoding": "gzip"},
                )
                try:
                    with opener.open(req_gz) as resp:
                        self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
                        self.assertIn("Accept-Encoding", resp.headers.get("Vary") or "")
                        decompressed = gzip.decompress(resp.read()).decode("utf-8")
                        payload = json.loads(decompressed)
                        self.assertEqual(payload["total"], 34)
                except urllib.error.HTTPError as err:
                    body = err.read().decode("utf-8", errors="replace")
                    err.close()
                    self.fail(f"GET chapters failed with HTTP {err.code}: {body}")

                # Plain JSON when Accept-Encoding is omitted
                with opener.open(
                    f"{base_url}/api/books/demo/chapters?page=1&page_size=50"
                ) as resp_plain:
                    self.assertIsNone(resp_plain.headers.get("Content-Encoding"))
                    plain_payload = json.loads(resp_plain.read().decode("utf-8"))
                    self.assertEqual(plain_payload["total"], 34)

                # Cover handler skips get_book_detail when cover exists, and honors ETag 304
                with mock.patch.object(
                    server.store,
                    "get_book_detail",
                    side_effect=AssertionError("get_book_detail should not run when cover exists"),
                ):
                    with opener.open(f"{base_url}/api/books/demo/cover") as cov_resp:
                        etag = cov_resp.headers.get("ETag")
                        self.assertTrue(etag)
                        self.assertTrue(cov_resp.read().startswith(b"\x89PNG"))

                    req_304 = urllib.request.Request(
                        f"{base_url}/api/books/demo/cover",
                        headers={"If-None-Match": etag},
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx_err:
                        opener.open(req_304)
                    self.assertEqual(ctx_err.exception.code, 304)
                    ctx_err.exception.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


class TestLibraryScanningAndCoverPerf(unittest.TestCase):
    """Verify fast dashboard scanning, persistent _metrics_cache.json, and count_books."""

    def test_dashboard_skips_state_complete_books_and_persists_metrics_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            raw = root / "raw"
            lib = root / "library"
            work.mkdir()
            raw.mkdir()
            lib.mkdir()

            # Book A: fully populated in factory_state.json -> translated.json should NOT be parsed
            book_a = work / "book_a"
            book_a.mkdir()
            (book_a / "translated.json").write_text("{corrupt-if-read", encoding="utf-8")
            (book_a / "chapters.json").write_text("[]", encoding="utf-8")
            (book_a / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (lib / "book_a.epub").write_bytes(b"PK")

            # Book B: missing from factory_state.json -> parsed once, persisted to _metrics_cache.json
            book_b = work / "book_b"
            book_b.mkdir()
            (book_b / "chapters.json").write_text(
                json.dumps([{"index": 1, "title": "Ch 1", "text": "正文"}]),
                encoding="utf-8",
            )
            (book_b / "translated.json").write_text(
                json.dumps(
                    {
                        "metadata": {
                            "estimated_cost_usd": 0.42,
                            "qa_summary": {
                                "passed_first_try": 1,
                                "auto_healed": 0,
                                "flagged": 0,
                            },
                        },
                        "chapters": [
                            {
                                "index": 1,
                                "source_title": "marker_only_in_translated_json",
                                "english_word_count": 321,
                                "qa_status": "passed_first_try",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            (root / "catalog.json").write_text(
                json.dumps(
                    [
                        {"slug": "book_a", "en_title": "Book A", "workspace_id": "default"},
                        {"slug": "book_b", "en_title": "Book B", "workspace_id": "vip"},
                    ]
                ),
                encoding="utf-8",
            )
            (work / "factory_state.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "books": {
                            "book_a": {
                                "status": "COMPLETED",
                                "chapters_count": 10,
                                "english_words": 12000,
                                "costs": {"pass1_usd": 0.2, "pass2_usd": 1.1, "total_usd": 1.3},
                                "pass2_qa": {"pass_rate_pct": 100.0},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            store1 = WorkspaceStore(root)
            dash = store1.get_dashboard()
            self.assertEqual(dash["totals"]["books"], 2)
            by_slug = {b["slug"]: b for b in dash["books"]}
            self.assertEqual(by_slug["book_a"]["english_words"], 12000)
            self.assertEqual(by_slug["book_b"]["english_words"], 321)
            self.assertTrue(store1.metrics_cache_path.is_file())

            # Fresh WorkspaceStore loads _metrics_cache.json without re-parsing translated.json
            store2 = WorkspaceStore(root)
            with mock.patch.object(
                json, "loads", wraps=json.loads
            ) as spy_loads:
                dash2 = store2.get_dashboard()
            self.assertEqual(dash2["totals"]["books"], 2)
            # Only catalog, factory_state, _metrics_cache (not book_b's translated.json or chapters.json)
            parsed_strs = [str(call.args[0]) for call in spy_loads.call_args_list if call.args]
            self.assertFalse(any("marker_only_in_translated_json" in s for s in parsed_strs))

            self.assertEqual(store2.count_books(), 2)
            self.assertEqual(store2.count_books(allowed_workspaces={"vip"}), 1)


class TestTranslationThroughputOptimizations(unittest.TestCase):
    """Verify calques cache, longest-match bible matching, LRU term patterns, journal checkpoints, parallel chunking, and backoff."""

    def test_load_calques_caches_and_invalidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cpath = Path(tmp) / "calques.json"
            cpath.write_text(json.dumps({"师兄": "Senior Brother"}), encoding="utf-8")

            with mock.patch.object(json, "loads", wraps=json.loads) as spy_loads:
                c1 = tr_prompts.load_calques(cpath)
                c2 = tr_prompts.load_calques(cpath)
                self.assertEqual(c1, {"师兄": "Senior Brother"})
                self.assertEqual(c2, {"师兄": "Senior Brother"})
                self.assertEqual(spy_loads.call_count, 1)

                # Mutating returned dict does not poison cache
                c1["extra"] = "bad"
                c3 = tr_prompts.load_calques(cpath)
                self.assertNotIn("extra", c3)
                self.assertEqual(spy_loads.call_count, 1)

                time.sleep(0.02)
                cpath.write_text(
                    json.dumps({"师兄": "Senior Brother", "师姐": "Senior Sister"}),
                    encoding="utf-8",
                )
                c4 = tr_prompts.load_calques(cpath)
                self.assertEqual(c4["师姐"], "Senior Sister")
                self.assertEqual(spy_loads.call_count, 2)

    def test_match_bible_entries_longest_match_masking(self) -> None:
        bible = {
            "characters": [
                {"zh": "林凡", "en": "Lin Fan", "aliases": ["凡哥"], "strict": True},
                {"zh": "凡", "en": "Mortal", "aliases": [], "strict": True},
            ],
            "hierarchies": [
                {
                    "name": "Ranks",
                    "tiers": [
                        {"order": 1, "zh": "炼气期", "en": "Qi Condensation"},
                        {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                    ],
                }
            ],
            "lore_entries": [
                {"zh": "第九特区", "en": "Ninth Special Zone"},
                {"zh": "特区", "en": "Special Zone"},
                {"zh": "暗影阁", "en": "Shadow Pavilion", "strict": False},
            ],
        }
        blob = "第1章\n凡哥与林凡踏入第九特区的炼气期试炼，路过暗影阁。"
        matched = tr_prompts.match_bible_entries(blob, bible)
        char_zhs = [c["zh"] for c in matched["characters"]]
        self.assertEqual(char_zhs, ["林凡"])  # "凡" was masked by "凡哥" and "林凡"
        lore_zhs = [e["zh"] for e in matched["lore_entries"]]
        self.assertEqual(lore_zhs, ["第九特区", "暗影阁"])  # "特区" was masked by "第九特区"
        self.assertIn(("第九特区", "Ninth Special Zone"), matched["required_glossary"])
        self.assertNotIn(("暗影阁", "Shadow Pavilion"), matched["required_glossary"])

    def test_build_term_pattern_lru_cache_hit(self) -> None:
        qa_utils.build_term_pattern.cache_clear()
        p1 = qa_utils.build_term_pattern("Ninth Special Zone")
        p2 = qa_utils.build_term_pattern("Ninth Special Zone")
        self.assertIs(p1, p2)
        info = qa_utils.build_term_pattern.cache_info()
        self.assertGreaterEqual(info.hits, 1)

    def test_incremental_journal_recovery_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_json = root / "translated.json"
            ch_path = root / "chapters.json"
            bible_path = root / "story_bible.json"

            rec1 = {
                "index": 1,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "translation": "## Chapter 1: One\n\nProse one.",
                "tokens": {"input": 100, "output": 80, "thought": 0},
            }
            rec2 = {
                "index": 2,
                "qa_status": "flagged",
                "qa_issues": ["Low completeness ratio"],
                "translation": "## Chapter 2: Two\n\nShort.",
                "tokens": {"input": 100, "output": 20, "thought": 0},
            }
            tr_checkpoints.append_checkpoint_journal_entry(out_json, rec1)
            tr_checkpoints.append_checkpoint_journal_entry(out_json, rec2)
            # Simulate truncated tail write from abrupt crash
            jpath = tr_checkpoints.checkpoint_journal_path(out_json)
            with jpath.open("a", encoding="utf-8") as fh:
                fh.write('{"index": 3, "translation": "unterminated')

            self.assertTrue(jpath.is_file())
            passing = tr_checkpoints.load_passing_checkpoint(out_json)
            self.assertEqual(list(passing.keys()), [1])
            all_recs = tr_checkpoints.load_all_checkpoint(out_json)
            self.assertEqual(sorted(all_recs.keys()), [1, 2])

            # Flushing full checkpoint clears the journal file
            tr_checkpoints.save_translation_checkpoint(
                results_by_index={1: rec1, 2: rec2},
                out_json=out_json,
                chapters_path=ch_path,
                bible_path=bible_path,
                workers=4,
                max_retries=2,
                batch_mode=False,
            )
            self.assertTrue(out_json.is_file())
            self.assertFalse(jpath.is_file())

    def test_translate_chapter_chunked_parallel_preserves_order_and_tokens(self) -> None:
        chapter = {
            "index": 7,
            "title": "第7章 并行分块",
            "text": ("第一段正文内容在这里。\n\n" * 4) + ("第二段正文内容在这里。\n\n" * 4),
        }
        ctx = {
            "world_profile": {"genre": "Fantasy", "tone": "epic", "naming_rules": "pinyin"},
            "prev_recap": None,
            "characters": [],
            "hierarchies": [],
            "lore_entries": [],
            "required_glossary": [],
        }

        def fake_invoke(prompt, _level, **_kwargs):
            if "[PART 1 OF 2]" in prompt:
                time.sleep(0.03)  # chunk 1 finishes slower than chunk 2
                return "## Chapter 7: Parallel\n\nFirst chunk prose.", (100, 40, 2, 0, 0)
            return "Second chunk prose.", (120, 50, 3, 0, 0)

        with mock.patch.object(tr_mod, "_invoke_translation_model", side_effect=fake_invoke):
            stitched, toks, fb = tr_mod.translate_chapter_chunked(
                chapter=chapter,
                context=ctx,
                model=tr_mod.MODEL,
                thinking_level=tr_mod.types.ThinkingLevel.LOW,
                target_hanzi=60,
                min_chunks=2,
                chunk_workers=2,
            )

        self.assertEqual(fb, {})
        self.assertEqual(toks, (220, 90, 5, 0, 0))
        pos1 = stitched.index("First chunk prose.")
        pos2 = stitched.index("Second chunk prose.")
        self.assertLess(pos1, pos2)

    def test_deepseek_think_mode_memoized_and_retry_after_parsed(self) -> None:
        seen_calls: list[dict[str, object]] = []

        class _FakeCompletions:
            def create(self, **kwargs):
                seen_calls.append(kwargs)
                if "extra_body" in kwargs:
                    raise _make_bad_request("thinking parameter unsupported")
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="Translated prose."))],
                    usage=SimpleNamespace(prompt_token_count=10, prompt_tokens=10, completion_tokens=5),
                )

        class _FakeClient:
            def __init__(self) -> None:
                self.chat = SimpleNamespace(completions=_FakeCompletions())

        client_a = _FakeClient()
        text1, _ = llm_client.call_openai_prose(
            client_a,
            provider="deepseek",
            model="deepseek-flash",
            system_instruction="sys",
            prompt="p1",
        )
        self.assertEqual(text1, "Translated prose.")
        self.assertEqual(len(seen_calls), 2)  # thinking (400) -> reasoning_effort (200)

        text2, _ = llm_client.call_openai_prose(
            client_a,
            provider="deepseek",
            model="deepseek-flash",
            system_instruction="sys",
            prompt="p2",
        )
        self.assertEqual(text2, "Translated prose.")
        self.assertEqual(len(seen_calls), 3)  # memoized: went straight to reasoning_effort!
        self.assertEqual(seen_calls[2].get("reasoning_effort"), "none")

        # Separate client instance does not inherit client_a's memoized mode
        client_b = _FakeClient()
        llm_client.call_openai_prose(
            client_b,
            provider="deepseek",
            model="deepseek-flash",
            system_instruction="sys",
            prompt="p3",
        )
        self.assertEqual(len(seen_calls), 5)

        # Retry-After parsing (numeric and HTTP-date)
        exc_num = RuntimeError("429")
        exc_num.response = SimpleNamespace(headers={"Retry-After": "4.5"})  # type: ignore[attr-defined]
        self.assertAlmostEqual(llm_client._extract_retry_after_seconds(exc_num) or 0.0, 4.5, places=2)

        future_dt = datetime.now(timezone.utc) + timedelta(seconds=6)
        exc_date = RuntimeError("429")
        exc_date.response = SimpleNamespace(headers={"Retry-After": format_datetime(future_dt)})  # type: ignore[attr-defined]
        parsed_date_wait = llm_client._extract_retry_after_seconds(exc_date)
        self.assertIsNotNone(parsed_date_wait)
        self.assertGreater(parsed_date_wait or 0.0, 1.0)
        self.assertLessEqual(parsed_date_wait or 0.0, 8.0)


if __name__ == "__main__":
    unittest.main()
