"""Unit and integration tests for src/cli.py and src/06_factory.py v2.7+ upgrades."""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import cli
import cover_generator

FACTORY_PATH = SRC_DIR / "06_factory.py"
_SPEC = importlib.util.spec_from_file_location("lorelock_factory_v27", FACTORY_PATH)
assert _SPEC is not None and _SPEC.loader is not None
factory = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(factory)


_ORIG_GENERATE_COVER = cover_generator.generate_cover_png


def _fast_cover_png(
    output_path: Path,
    title: str,
    author: str = "Unknown",
    genre: str = "",
    zh_title: str = "",
    theme: str = "auto",
    width: int = 160,
    height: int = 240,
) -> Path:
    return _ORIG_GENERATE_COVER(
        output_path,
        title=title,
        author=author,
        genre=genre,
        zh_title=zh_title,
        theme=theme,
        width=min(width, 160),
        height=min(height, 240),
    )


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run cli.main(argv) while capturing stdout and stderr."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        code = cli.main(argv)
    return code, out_buf.getvalue(), err_buf.getvalue()


def _seed_book_workspace(root: Path, slug: str = "demo_novel") -> tuple[Path, Path]:
    """Create minimal catalog.json, chapters.json, story_bible.json, and translated.json in root."""
    catalog = [
        {
            "slug": slug,
            "zh_title": "测试小说",
            "en_title": "Demo Novel",
            "author": "Tester",
            "genre": "Xianxia",
            "book_id": "1001",
        }
    ]
    (root / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    work_book = root / "work" / slug
    work_book.mkdir(parents=True, exist_ok=True)
    chapters = [
        {"index": 1, "title": "第1章 开端", "text": "林默走入大殿。", "hanzi_count": 7}
    ]
    bible = {
        "world_profile": {"genre": "Xianxia"},
        "characters": [{"zh": "林默", "en": "Lin Mo", "aliases": []}],
        "hierarchies": [],
        "lore_entries": [],
        "chapter_recaps": [{"index": 1, "recap": "Lin Mo enters the hall."}],
    }
    translated = {
        "metadata": {"english_words": 12},
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 开端",
                "translation": "## Chapter 1: Beginning\n\nLin Mo walked into the hall.",
                "english_word_count": 12,
                "completeness_ratio": 0.9,
            }
        ],
    }
    (work_book / "chapters.json").write_text(
        json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (work_book / "story_bible.json").write_text(
        json.dumps(bible, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (work_book / "translated.json").write_text(
        json.dumps(translated, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return work_book, root / "library"


class TestLoreLockCLI(unittest.TestCase):
    """Tests for unified CLI subcommands in src/cli.py."""

    def test_doctor_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "raw" / "_inbox").mkdir(parents=True)
            (root / "work").mkdir(parents=True)
            (root / "library").mkdir(parents=True)
            (root / "web").mkdir(parents=True)
            (root / "catalog.json").write_text("[]", encoding="utf-8")

            with patch.object(cli, "REPO_ROOT", root):
                code, out, err = _run_cli(["doctor"])

            self.assertEqual(code, 0, msg=err)
            self.assertIn("LoreLock Studio Doctor", out)
            self.assertIn("Overall status : HEALTHY", out)
            self.assertIn("catalog.json   : 0 book(s)", out)

    def test_status_command_with_state_and_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path = root / "catalog.json"
            state_path = root / "work" / "factory_state.json"
            catalog_path.write_text(
                json.dumps(
                    [
                        {
                            "slug": "book_a",
                            "zh_title": "甲书",
                            "en_title": "Book Alpha",
                            "author": "Author A",
                            "genre": "Urban",
                            "book_id": "1",
                        },
                        {
                            "slug": "book_b",
                            "zh_title": "乙书",
                            "en_title": "Book Beta",
                            "author": "Author B",
                            "genre": "Xianxia",
                            "book_id": "2",
                        },
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "budget_cap_usd": 95.0,
                        "cumulative_spend_usd": 1.25,
                        "books": {
                            "book_a": {
                                "meta": {"en_title": "Book Alpha", "zh_title": "甲书"},
                                "status": "COMPLETED",
                                "chapters_count": 12,
                                "pass2_qa": {"pass_rate_pct": 100.0},
                                "audit": {"status": "PASS"},
                                "costs": {"total_usd": 1.25},
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            code, out, err = _run_cli(
                [
                    "status",
                    "--state-file",
                    str(state_path),
                    "--catalog",
                    str(catalog_path),
                    "--all",
                ]
            )
            self.assertEqual(code, 0, msg=err)
            self.assertIn("LoreLock Studio Status", out)
            self.assertIn("book_a", out)
            self.assertIn("COMPLETED", out)
            self.assertIn("book_b", out)
            self.assertIn("CATALOG", out)

    def test_catalog_add_list_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path = root / "catalog.json"
            catalog_path.write_text("[]", encoding="utf-8")

            with patch.object(cli, "REPO_ROOT", root):
                c_add, out_add, err_add = _run_cli(
                    [
                        "catalog",
                        "--catalog",
                        str(catalog_path),
                        "add",
                        "--slug",
                        "silver_sword",
                        "--zh-title",
                        "银剑录",
                        "--en-title",
                        "Silver Sword",
                        "--author",
                        "Lin",
                        "--genre",
                        "Wuxia",
                    ]
                )
                self.assertEqual(c_add, 0, msg=err_add)
                self.assertIn("Added 'silver_sword'", out_add)

                c_list, out_list, _ = _run_cli(
                    ["catalog", "--catalog", str(catalog_path), "list"]
                )
                self.assertEqual(c_list, 0)
                self.assertIn("silver_sword", out_list)
                self.assertIn("Silver Sword", out_list)

                c_rm, out_rm, _ = _run_cli(
                    ["catalog", "--catalog", str(catalog_path), "remove", "silver_sword"]
                )
                self.assertEqual(c_rm, 0)
                self.assertIn("Removed 'silver_sword'", out_rm)

                c_empty, out_empty, _ = _run_cli(
                    ["catalog", "--catalog", str(catalog_path), "list"]
                )
                self.assertEqual(c_empty, 0)
                self.assertIn("Catalog is empty.", out_empty)

    def test_estimate_compare_command(self) -> None:
        code, out, err = _run_cli(
            ["estimate", "--chapters", "25", "--hanzi", "60000", "--compare"]
        )
        self.assertEqual(code, 0, msg=err)
        self.assertIn("Cost Comparison (25 chapters, 60,000 Hanzi)", out)
        self.assertIn("Anthropic Hybrid Batch", out)
        self.assertIn("Gemini 3.8 Flash Flex", out)
        self.assertIn("DeepSeek Flash", out)

    def test_cover_and_export_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_book, library_dir = _seed_book_workspace(root, slug="demo_novel")

            with patch.object(cli, "REPO_ROOT", root):
                # Use a small width cover via patched cover_generator or direct cover cmd
                out_cover = work_book / "custom_cover.png"
                with patch.object(
                    cover_generator,
                    "generate_cover_png",
                    _fast_cover_png,
                ):
                    c_cov, out_cov, err_cov = _run_cli(
                        [
                            "cover",
                            "--slug",
                            "demo_novel",
                            "--theme",
                            "xianxia",
                            "--out",
                            str(out_cover),
                        ]
                    )
                    self.assertEqual(c_cov, 0, msg=err_cov)
                    self.assertTrue(out_cover.is_file())
                    self.assertIn("Saved cover:", out_cov)

                    c_exp, out_exp, err_exp = _run_cli(
                        [
                            "export",
                            "--slug",
                            "demo_novel",
                            "--format",
                            "all",
                            "--auto-cover",
                        ]
                    )
                    self.assertEqual(c_exp, 0, msg=err_exp)
                    self.assertIn("Exported epub:", out_exp)
                    self.assertIn("Exported html:", out_exp)
                    self.assertIn("Exported bilingual_html:", out_exp)
                    self.assertIn("Exported bilingual_md:", out_exp)

            self.assertTrue((work_book / "cover.png").is_file())
            self.assertTrue((work_book / "demo_novel.epub").is_file())
            self.assertTrue((library_dir / "demo_novel.epub").is_file())
            self.assertTrue((work_book / "demo_novel.html").is_file())
            self.assertTrue((work_book / "demo_novel_bilingual.html").is_file())
            self.assertTrue((work_book / "demo_novel_bilingual.md").is_file())


class TestFactoryV27Upgrades(unittest.TestCase):
    """Tests for 06_factory.py v2.7+ parser flags, forwarding, word count fallback, and repair_book."""

    def test_build_parser_accepts_v27_flags(self) -> None:
        args = factory.build_parser().parse_args(
            [
                "--pass2-provider",
                "gemini",
                "--pass2-model",
                "gemini-3.8-flash",
                "--service-tier",
                "flex",
                "--subtext-scout",
                "--scout-provider",
                "deepseek",
                "--literary-escalation",
                "--escalation-provider",
                "anthropic",
                "--tl-notes",
                "--auto-cover",
            ]
        )
        self.assertEqual(args.pass2_provider, "gemini")
        self.assertEqual(args.pass2_model, "gemini-3.8-flash")
        self.assertEqual(args.service_tier, "flex")
        self.assertTrue(args.subtext_scout)
        self.assertEqual(args.scout_provider, "deepseek")
        self.assertTrue(args.literary_escalation)
        self.assertEqual(args.escalation_provider, "anthropic")
        self.assertTrue(args.tl_notes)
        self.assertTrue(args.auto_cover)

    def test_parse_pass2_output_sums_chapter_english_word_count_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tr_path = Path(tmp) / "translated.json"
            payload = {
                "metadata": {
                    "english_words": 0,
                    "qa_summary": {
                        "passed_first_try": 2,
                        "auto_healed": 0,
                        "flagged": 0,
                    },
                },
                "chapters": [
                    {"index": 1, "english_word_count": 1200, "completeness_ratio": 0.72},
                    {"index": 2, "english_word_count": 850, "completeness_ratio": 0.68},
                ],
            }
            tr_path.write_text(json.dumps(payload), encoding="utf-8")

            parsed = factory.parse_pass2_output_and_json("", tr_path)
            self.assertEqual(parsed["english_words"], 2050)
            self.assertEqual(parsed["total_chapters"], 2)
            self.assertEqual(parsed["pass_rate_pct"], 100.0)

    def test_run_pass2_audit_report_forwards_v27_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "jade_blade"
            work_book, library_dir = _seed_book_workspace(root, slug=slug)
            catalog = factory.load_catalog(root / "catalog.json")

            coordinator = factory.FactoryCoordinator(
                catalog=catalog,
                inbox_dir=root / "raw" / "_inbox",
                raw_dir=root / "raw",
                work_dir=root / "work",
                library_dir=library_dir,
                state_file=root / "work" / "factory_state.json",
                budget_cap=95.0,
                max_pass2_workers=1,
                pass2_provider="gemini",
                pass2_model="gemini-3.8-flash",
                service_tier="flex",
                subtext_scout=True,
                scout_provider="deepseek",
                literary_escalation=True,
                escalation_provider="anthropic",
                tl_notes=True,
                auto_cover=True,
            )
            meta = catalog[0]
            coordinator.ensure_book_record(meta)
            book = {"slug": slug, "meta": meta, "raw_txt": root / "raw" / slug / f"{slug}.txt"}

            recorded_cmds: list[tuple[str, list[str]]] = []

            def fake_run_stage(cmd: list[str], log_path: Path, stage_name: str) -> tuple[int, str]:
                recorded_cmds.append((stage_name, list(cmd)))
                if stage_name == "PASS2":
                    (work_book / "translated.md").write_text("## Chapter 1\n\nText", encoding="utf-8")
                    (work_book / f"{slug}.epub").write_bytes(b"FAKE_EPUB")
                    return (
                        0,
                        "QA results: passed_first_try=1, auto_healed=0, flagged=0\n"
                        "Tokens: input=100, output=200, thought=0\n"
                        "Estimated cost: $0.0010 USD\n",
                    )
                if stage_name == "AUDIT":
                    return (
                        0,
                        "Completeness ratio: median=0.90, min=0.90, max=0.90 (low < 0.58: 0)\n"
                        "Leftover Hanzi: 0 chapter(s), 0 char(s)\n"
                        "Missing '## Chapter N:' headers: 0\n"
                        "Refusal/summary hits: 0 | AI-chatter hits: 0\n",
                    )
                return 0, ""

            with (
                patch.object(
                    cover_generator,
                    "generate_cover_png",
                    _fast_cover_png,
                ),
                patch.object(factory, "run_stage_subprocess", side_effect=fake_run_stage),
            ):
                coordinator.run_pass2_audit_report(book)

            stages = [name for name, _ in recorded_cmds]
            self.assertEqual(stages, ["PASS2", "AUDIT"])

            pass2_cmd = recorded_cmds[0][1]
            self.assertIn("--provider", pass2_cmd)
            self.assertEqual(pass2_cmd[pass2_cmd.index("--provider") + 1], "gemini")
            self.assertIn("--model", pass2_cmd)
            self.assertEqual(pass2_cmd[pass2_cmd.index("--model") + 1], "gemini-3.8-flash")
            self.assertIn("--service-tier", pass2_cmd)
            self.assertEqual(pass2_cmd[pass2_cmd.index("--service-tier") + 1], "flex")
            self.assertIn("--subtext-scout", pass2_cmd)
            self.assertEqual(pass2_cmd[pass2_cmd.index("--scout-provider") + 1], "deepseek")
            self.assertIn("--literary-escalation", pass2_cmd)
            self.assertEqual(pass2_cmd[pass2_cmd.index("--escalation-provider") + 1], "anthropic")
            self.assertIn("--tl-notes", pass2_cmd)
            self.assertIn("--cover", pass2_cmd)
            self.assertTrue((work_book / "cover.png").is_file())
            self.assertTrue((work_book / "REPORT.md").is_file())
            self.assertTrue((library_dir / f"{slug}.epub").is_file())

    def test_repair_book_pipeline_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "demo_novel"
            work_book, library_dir = _seed_book_workspace(root, slug=slug)
            catalog = factory.load_catalog(root / "catalog.json")

            coordinator = factory.FactoryCoordinator(
                catalog=catalog,
                inbox_dir=root / "raw" / "_inbox",
                raw_dir=root / "raw",
                work_dir=root / "work",
                library_dir=library_dir,
                state_file=root / "work" / "factory_state.json",
                budget_cap=95.0,
                max_pass2_workers=1,
                tl_notes=True,
                auto_cover=True,
            )

            stage_calls: list[tuple[str, list[str]]] = []

            def fake_run_stage(cmd: list[str], log_path: Path, stage_name: str) -> tuple[int, str]:
                stage_calls.append((stage_name, list(cmd)))
                if stage_name == "REPAIR":
                    return (
                        0,
                        "QA results: passed_first_try=1, auto_healed=0, flagged=0\n"
                        "Tokens: input=50, output=80, thought=0\n"
                        "Estimated cost: $0.0005 USD\n",
                    )
                if stage_name == "EXPORT_EPUB":
                    (work_book / f"{slug}.epub").write_bytes(b"REPAIRED_EPUB_ZIP")
                    return 0, "Exported EPUB 3"
                if stage_name == "AUDIT":
                    return (
                        0,
                        "Completeness ratio: median=0.92, min=0.92, max=0.92 (low < 0.58: 0)\n"
                        "Leftover Hanzi: 0 chapter(s), 0 char(s)\n"
                        "Missing '## Chapter N:' headers: 0\n"
                        "Refusal/summary hits: 0 | AI-chatter hits: 0\n",
                    )
                return 0, ""

            with (
                patch.object(
                    cover_generator,
                    "generate_cover_png",
                    _fast_cover_png,
                ),
                patch.object(factory, "run_stage_subprocess", side_effect=fake_run_stage),
            ):
                res = coordinator.repair_book(
                    slug, provider="gemini", model="gemini-3.8-flash", service_tier="flex"
                )

            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "COMPLETED")
            self.assertEqual([s for s, _ in stage_calls], ["REPAIR", "EXPORT_EPUB", "AUDIT"])

            repair_cmd = stage_calls[0][1]
            self.assertIn("--repair-critical", repair_cmd)
            self.assertEqual(repair_cmd[repair_cmd.index("--provider") + 1], "gemini")
            self.assertEqual(repair_cmd[repair_cmd.index("--model") + 1], "gemini-3.8-flash")
            self.assertEqual(repair_cmd[repair_cmd.index("--service-tier") + 1], "flex")
            self.assertIn("--tl-notes", repair_cmd)

            export_cmd = stage_calls[1][1]
            self.assertIn("--cover", export_cmd)
            self.assertEqual(res["audit"]["status"], "PASS")
            self.assertTrue((library_dir / f"{slug}.epub").is_file())
            self.assertTrue((work_book / "REPORT.md").is_file())
            self.assertEqual(coordinator.state["books"][slug]["status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
