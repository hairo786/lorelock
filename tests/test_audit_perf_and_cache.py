"""Tests for fast _scan_core_term_drift accuracy and run_book_audit mtime/size caching."""

from __future__ import annotations

import importlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

audit_mod = importlib.import_module("05_audit")
from server import reader_api  # noqa: E402


class TestAuditPerfAndCache(unittest.TestCase):
    """Verify optimized term drift scanner semantics and audit caching."""

    def test_scan_core_term_drift_semantics(self) -> None:
        bible = {
            "characters": [
                {"zh": "秦禹", "en": "Qin Yu"},
            ],
            "hierarchies": [],
            "lore_entries": [
                {"zh": "第九特区", "en": "The Special Zone"},
                {"zh": "特区", "en": "District"},
                {"zh": "黑市", "en": "Black Market"},
            ],
        }
        # 25 occurrences of 第九特区 (which contains 特区), 0 standalone 特区 ->
        # only 第九特区 should hit >= 20, 特区 masked count is 0.
        # 25 occurrences of 黑市 -> raw=25.
        raw_chapters = [
            {
                "index": i,
                "title": f"第{i}章",
                "text": "秦禹前往第九特区，路过黑市。",
            }
            for i in range(1, 26)
        ]
        # Translated:
        # - Qin Yu appears 25 times (100% -> not suspect)
        # - Special Zones / special-zone / The Special Zone appear 24 times (96% -> not suspect)
        # - "black, market" (punctuation breaks phrase) + "Black Market" once -> en_count=1/25 (4% -> suspect!)
        translated_chapters = []
        for i in range(1, 26):
            if i == 1:
                zone_phrase = "The Special Zone"
                market_phrase = "Black Market"
            elif i % 2 == 0:
                zone_phrase = "special-zone"
                market_phrase = "black, market"
            else:
                zone_phrase = "special zones"
                market_phrase = "dark bazaar"
            translated_chapters.append(
                {
                    "index": i,
                    "translation": f"## Chapter {i}: Test\n\nQin Yu walked into {zone_phrase} near {market_phrase}.",
                }
            )

        suspects = audit_mod._scan_core_term_drift(bible, raw_chapters, translated_chapters)
        self.assertEqual(len(suspects), 1)
        self.assertEqual(suspects[0]["zh"], "黑市")
        self.assertEqual(suspects[0]["raw_count"], 25)
        self.assertEqual(suspects[0]["en_count"], 1)

    def test_run_book_audit_caches_and_invalidates_on_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "work"
            book_dir = work_dir / "demo_book"
            book_dir.mkdir(parents=True, exist_ok=True)

            raw_ch = [{"index": 1, "title": "第一章", "text": "秦禹进入第九特区。"}]
            tr_doc = {
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第一章",
                        "hanzi_count": 8,
                        "english_word_count": 6,
                        "completeness_ratio": 0.75,
                        "translation": "## Chapter 1: Arrival\n\nQin Yu entered the Ninth Special Zone.",
                    }
                ]
            }
            (book_dir / "chapters.json").write_text(json.dumps(raw_ch), encoding="utf-8")
            (book_dir / "translated.json").write_text(json.dumps(tr_doc), encoding="utf-8")
            (book_dir / "story_bible.json").write_text(json.dumps({}), encoding="utf-8")

            with mock.patch.object(
                audit_mod,
                "audit_translations",
                wraps=audit_mod.audit_translations,
            ) as spy_audit:
                res1 = reader_api.run_book_audit(work_dir, "demo_book")
                self.assertEqual(spy_audit.call_count, 1)
                self.assertTrue((book_dir / reader_api.AUDIT_CACHE_FILENAME).is_file())

                # Second call hits memory cache
                res2 = reader_api.run_book_audit(work_dir, "demo_book")
                self.assertEqual(spy_audit.call_count, 1)
                self.assertEqual(res1["report"]["has_critical"], res2["report"]["has_critical"])

                # Clearing memory cache still hits disk _audit_cache.json
                with reader_api._AUDIT_CACHE_LOCK:
                    reader_api._AUDIT_MEM_CACHE.clear()
                res3 = reader_api.run_book_audit(work_dir, "demo_book")
                self.assertEqual(spy_audit.call_count, 1)
                self.assertEqual(res3["report_text"], res1["report_text"])

                # force_refresh=True bypasses cache
                reader_api.run_book_audit(work_dir, "demo_book", force_refresh=True)
                self.assertEqual(spy_audit.call_count, 2)

                # Modifying translated.json invalidates cache automatically
                time.sleep(0.02)
                tr_doc["chapters"][0]["translation"] += " Added sentence."
                (book_dir / "translated.json").write_text(json.dumps(tr_doc), encoding="utf-8")
                reader_api.run_book_audit(work_dir, "demo_book")
                self.assertEqual(spy_audit.call_count, 3)


if __name__ == "__main__":
    unittest.main()
