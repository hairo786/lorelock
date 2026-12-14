"""Unit tests for src/cost_estimator.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import cost_estimator


class TestEstimateCost(unittest.TestCase):
    """Tests for estimate_cost across providers, tiers, extras, and edge cases."""

    def test_anthropic_batch_vs_live(self) -> None:
        live = cost_estimator.estimate_cost(
            chapters_count=100,
            total_hanzi=250_000,
            provider="anthropic",
            batch=False,
        )
        batch = cost_estimator.estimate_cost(
            chapters_count=100,
            total_hanzi=250_000,
            provider="anthropic",
            batch=True,
        )
        self.assertEqual(live["provider"], "anthropic")
        self.assertEqual(live["models"]["pass1_anchor"], "claude-sonnet-5-5")
        self.assertEqual(live["models"]["pass1_worker"], "claude-haiku-5-5")
        self.assertEqual(live["models"]["pass2"], "claude-haiku-5-5")
        # Pass 1 is always live synchronous, so pass1 cost matches across live and batch
        self.assertEqual(live["costs_usd"]["pass1"], batch["costs_usd"]["pass1"])
        # Batch mode lowers Pass 2 cost (90% batch rate + 10% live auto-heal)
        self.assertGreater(live["costs_usd"]["pass2"], batch["costs_usd"]["pass2"])
        self.assertGreater(live["costs_usd"]["total"], batch["costs_usd"]["total"])
        self.assertAlmostEqual(
            batch["costs_usd"]["total"],
            batch["costs_usd"]["pass1"] + batch["costs_usd"]["pass2"],
            places=3,
        )

    def test_gemini_standard_flex_and_batch(self) -> None:
        std = cost_estimator.estimate_cost(
            chapters_count=40,
            total_hanzi=100_000,
            provider="gemini",
            batch=False,
            service_tier="standard",
        )
        flex = cost_estimator.estimate_cost(
            chapters_count=40,
            total_hanzi=100_000,
            provider="gemini",
            batch=False,
            service_tier="flex",
        )
        batch = cost_estimator.estimate_cost(
            chapters_count=40,
            total_hanzi=100_000,
            provider="gemini",
            batch=True,
            service_tier="standard",
        )
        self.assertEqual(std["models"]["pass2"], cost_estimator.GEMINI_MODEL)
        # Flex applies 50% discount to both Pass 1 and Pass 2
        self.assertAlmostEqual(
            flex["costs_usd"]["pass1"], std["costs_usd"]["pass1"] * 0.5, places=3
        )
        self.assertAlmostEqual(
            flex["costs_usd"]["pass2"], std["costs_usd"]["pass2"] * 0.5, places=3
        )
        # Standard batch keeps Pass 1 at full price and discounts 90% of Pass 2
        self.assertEqual(batch["costs_usd"]["pass1"], std["costs_usd"]["pass1"])
        self.assertLess(batch["costs_usd"]["pass2"], std["costs_usd"]["pass2"])
        self.assertGreater(batch["costs_usd"]["pass2"], flex["costs_usd"]["pass2"])

    def test_deepseek_pricing(self) -> None:
        ds = cost_estimator.estimate_cost(
            chapters_count=20,
            total_hanzi=60_000,
            provider="deepseek",
            batch=False,
        )
        self.assertEqual(ds["provider"], "deepseek")
        self.assertEqual(ds["models"]["pass2"], "deepseek-flash")
        self.assertGreater(ds["costs_usd"]["pass1"], 0.0)
        self.assertGreater(ds["costs_usd"]["pass2"], 0.0)
        self.assertGreater(ds["costs_usd"]["total"], 0.0)

    def test_subtext_scout_and_literary_escalation(self) -> None:
        base = cost_estimator.estimate_cost(
            chapters_count=30,
            total_hanzi=80_000,
            provider="gemini",
            batch=True,
            subtext_scout=False,
            literary_escalation=False,
        )
        with_extras = cost_estimator.estimate_cost(
            chapters_count=30,
            total_hanzi=80_000,
            provider="gemini",
            batch=True,
            subtext_scout=True,
            literary_escalation=True,
        )
        self.assertEqual(base["tokens"]["extras_input"], 0)
        self.assertEqual(base["costs_usd"]["subtext_scout"], 0.0)
        self.assertEqual(base["costs_usd"]["literary_escalation"], 0.0)

        self.assertGreater(with_extras["tokens"]["extras_input"], 0)
        self.assertGreater(with_extras["tokens"]["extras_output"], 0)
        self.assertGreater(with_extras["costs_usd"]["subtext_scout"], 0.0)
        self.assertGreater(with_extras["costs_usd"]["literary_escalation"], 0.0)
        self.assertGreater(with_extras["costs_usd"]["total"], base["costs_usd"]["total"])

    def test_zero_chapters_and_zero_hanzi_edge_cases(self) -> None:
        zero_ch = cost_estimator.estimate_cost(chapters_count=0, total_hanzi=50_000)
        zero_hz = cost_estimator.estimate_cost(chapters_count=10, total_hanzi=0)
        for res in (zero_ch, zero_hz):
            self.assertEqual(res["tokens"]["pass1_input"], 0)
            self.assertEqual(res["tokens"]["pass2_output"], 0)
            self.assertEqual(res["costs_usd"]["pass1"], 0.0)
            self.assertEqual(res["costs_usd"]["pass2"], 0.0)
            self.assertEqual(res["costs_usd"]["total"], 0.0)

    def test_invalid_provider_or_service_tier_raises(self) -> None:
        with self.assertRaises(ValueError):
            cost_estimator.estimate_cost(
                chapters_count=5, total_hanzi=10_000, provider="unknown_ai"
            )
        with self.assertRaises(ValueError):
            cost_estimator.estimate_cost(
                chapters_count=5, total_hanzi=10_000, service_tier="turbo"
            )


class TestEstimateBookCost(unittest.TestCase):
    """Tests for estimate_book_cost reading chapters.json, raw fallback, and slug validation."""

    def test_estimate_book_cost_from_chapters_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "work"
            raw_dir = root / "raw"
            slug_work = work_dir / "jade_blade"
            slug_work.mkdir(parents=True)
            chapters = [
                {"index": 1, "text": "林默挥剑。", "hanzi_count": 2500},
                {"index": 2, "text": "天地灵气涌入丹田。"},  # fallback count from text
            ]
            (slug_work / "chapters.json").write_text(
                json.dumps(chapters, ensure_ascii=False), encoding="utf-8"
            )

            res = cost_estimator.estimate_book_cost(
                work_dir, raw_dir, "jade_blade", provider="anthropic", batch=True
            )
            self.assertEqual(res["slug"], "jade_blade")
            self.assertEqual(res["source"], "chapters.json")
            self.assertEqual(res["chapters_count"], 2)
            self.assertEqual(res["total_hanzi"], 2508)
            self.assertGreater(res["costs_usd"]["total"], 0.0)

    def test_estimate_book_cost_falls_back_to_raw_txt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "work"
            raw_dir = root / "raw"
            slug_raw = raw_dir / "mist_city"
            slug_raw.mkdir(parents=True)
            raw_text = (
                "第1章 夜雨\n林默走在长街上，雨点落下来。\n\n"
                "第2章 古镜\n铜镜之中映出星光。\n"
            )
            (slug_raw / "mist_city.txt").write_text(raw_text, encoding="utf-8")

            res = cost_estimator.estimate_book_cost(
                work_dir, raw_dir, "mist_city", provider="gemini", service_tier="flex"
            )
            self.assertEqual(res["slug"], "mist_city")
            self.assertEqual(res["source"], "mist_city.txt")
            self.assertEqual(res["chapters_count"], 2)
            self.assertGreater(res["total_hanzi"], 15)
            self.assertEqual(res["service_tier"], "flex")

    def test_estimate_book_cost_rejects_path_traversal_and_bad_slugs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "work"
            raw_dir = root / "raw"
            work_dir.mkdir()
            raw_dir.mkdir()

            for bad_slug in ("../secret", "..", "/etc/passwd", "bad/slug", "BadUpper", ""):
                with self.subTest(slug=bad_slug):
                    with self.assertRaises(ValueError):
                        cost_estimator.estimate_book_cost(work_dir, raw_dir, bad_slug)

    def test_estimate_book_cost_missing_book_raises_file_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                cost_estimator.estimate_book_cost(
                    root / "work", root / "raw", "nonexistent_book"
                )


class TestEstimateAllProfiles(unittest.TestCase):
    """Tests for estimate_all_profiles comparison output."""

    def test_returns_six_profiles_with_expected_structure(self) -> None:
        profiles = cost_estimator.estimate_all_profiles(
            chapters_count=50, total_hanzi=150_000
        )
        self.assertEqual(len(profiles), 6)
        expected_ids = [
            "anthropic_hybrid_batch",
            "anthropic_live",
            "gemini_flex",
            "gemini_batch",
            "gemini_standard",
            "deepseek",
        ]
        self.assertEqual([p["profile_id"] for p in profiles], expected_ids)

        for item in profiles:
            self.assertIn("profile", item)
            self.assertIn("provider", item)
            self.assertIn("models", item)
            self.assertIn("tokens", item)
            self.assertIn("costs_usd", item)
            self.assertEqual(item["chapters_count"], 50)
            self.assertEqual(item["total_hanzi"], 150_000)
            self.assertGreater(item["costs_usd"]["total"], 0.0)

        by_id = {p["profile_id"]: p for p in profiles}
        self.assertLess(
            by_id["anthropic_hybrid_batch"]["costs_usd"]["total"],
            by_id["anthropic_live"]["costs_usd"]["total"],
        )
        self.assertLess(
            by_id["gemini_flex"]["costs_usd"]["total"],
            by_id["gemini_standard"]["costs_usd"]["total"],
        )


if __name__ == "__main__":
    unittest.main()
