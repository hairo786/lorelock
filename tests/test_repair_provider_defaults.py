"""Tests for repair provider/model resolution, help formatting, and JobManager routing."""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import app_paths  # noqa: E402
import cli  # noqa: E402
import desktop_main  # noqa: E402
from server.app import LoreLockServer  # noqa: E402
from server.jobs import JobManager, JobRecord  # noqa: E402
from server.store import WorkspaceStore  # noqa: E402

translate_mod = importlib.import_module("03_translate")
factory = importlib.import_module("06_factory")
cover_generator = importlib.import_module("cover_generator")


def _seed_repair_workspace(root: Path, slug: str = "demo_novel") -> Path:
    """Create minimal raw/work/library artifacts needed by JobManager & FactoryCoordinator."""
    (root / "raw").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)
    work_book = root / "work" / slug
    work_book.mkdir(parents=True, exist_ok=True)

    (root / "catalog.json").write_text(
        json.dumps(
            [
                {
                    "slug": slug,
                    "zh_title": "测试书",
                    "en_title": "Demo Novel",
                    "author": "Test Author",
                    "genre": "Urban",
                }
            ]
        ),
        encoding="utf-8",
    )
    (work_book / "chapters.json").write_text(
        json.dumps([{"index": 1, "title": "第一章", "text": "测试内容。"}]),
        encoding="utf-8",
    )
    (work_book / "story_bible.json").write_text(
        json.dumps({"characters": [], "hierarchies": [], "lore_entries": [], "chapter_recaps": []}),
        encoding="utf-8",
    )
    (work_book / "translated.json").write_text(
        json.dumps(
            {
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第一章",
                        "translation": "## Chapter 1: Test\n\nTest content.",
                        "qa_status": "passed_first_try",
                        "english_word_count": 2,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return work_book


class TestRepairProviderDefaults(unittest.TestCase):
    """Verify repair defaults, help formatting, and JobManager subprocess settings."""

    def test_translate_build_parser_format_help_succeeds(self) -> None:
        help_text = translate_mod.build_parser().format_help()
        self.assertIn("--repair-critical", help_text)
        self.assertIn("50% token discount", help_text)

    def test_factory_repair_book_resolves_default_model_for_override_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "demo_novel"
            work_book = _seed_repair_workspace(root, slug=slug)
            (work_book / "cover.png").write_bytes(b"PNG")
            catalog = factory.load_catalog(root / "catalog.json")

            coordinator = factory.FactoryCoordinator(
                catalog=catalog,
                inbox_dir=root / "raw" / "_inbox",
                raw_dir=root / "raw",
                work_dir=root / "work",
                library_dir=root / "library",
                state_file=root / "work" / "factory_state.json",
                budget_cap=95.0,
                max_pass2_workers=1,
                pass2_provider="anthropic",
                pass2_model="claude-haiku-5-5",
                auto_cover=False,
            )

            stage_calls: list[tuple[str, list[str]]] = []

            def fake_run_stage(cmd: list[str], log_path: Path, stage_name: str) -> tuple[int, str]:
                stage_calls.append((stage_name, list(cmd)))
                if stage_name == "REPAIR":
                    return (
                        0,
                        "QA results: passed_first_try=1, auto_healed=0, flagged=0\n"
                        "Tokens: input=50, output=80, thought=0\n"
                        "Estimated cost: $0.0001 USD\n",
                    )
                if stage_name == "EXPORT_EPUB":
                    (work_book / f"{slug}.epub").write_bytes(b"EPUB")
                    return 0, "Exported EPUB 3"
                if stage_name == "AUDIT":
                    return (
                        0,
                        "Completeness ratio: median=0.90, min=0.90, max=0.90 (low < 0.58: 0)\n"
                        "Leftover Hanzi: 0 chapter(s), 0 char(s)\n"
                        "Missing '## Chapter N:' headers: 0\n"
                        "Refusal/summary hits: 0 | AI-chatter hits: 0\n",
                    )
                return 0, ""

            with mock.patch.object(factory, "run_stage_subprocess", side_effect=fake_run_stage):
                res = coordinator.repair_book(slug, provider="deepseek", model=None)

            self.assertTrue(res["ok"])
            repair_cmd = stage_calls[0][1]
            self.assertEqual(repair_cmd[repair_cmd.index("--provider") + 1], "deepseek")
            self.assertEqual(repair_cmd[repair_cmd.index("--model") + 1], "deepseek-flash")
            self.assertNotIn("claude-haiku-5-5", repair_cmd)

    def test_job_manager_repair_uses_studio_default_provider_and_cli_repair(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "demo_novel"
            _seed_repair_workspace(root, slug=slug)
            (root / "work" / "_studio_settings.json").write_text(
                json.dumps({"default_provider": "deepseek", "default_service_tier": "standard"}),
                encoding="utf-8",
            )
            store = WorkspaceStore(root)
            jm = JobManager(root, store=store)

            with mock.patch("server.jobs.is_frozen", return_value=False):
                cmd = jm._build_command("repair", slug, {})

            self.assertEqual(
                cmd,
                [
                    sys.executable,
                    "-m",
                    "src.cli",
                    "repair",
                    "--slug",
                    slug,
                    "--provider",
                    "deepseek",
                    "--auto-cover",
                ],
            )
            self.assertNotIn("--model", cmd)

    def test_job_manager_subprocess_env_includes_bundle_dir_in_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_repair_workspace(root)
            store = WorkspaceStore(root)
            jm = JobManager(root, store=store)

            with (
                mock.patch("server.jobs.is_frozen", return_value=False),
                mock.patch.dict(os.environ, {"PYTHONPATH": ""}, clear=False),
            ):
                env = jm._build_subprocess_env()

            bundle_str = str(app_paths.get_bundle_dir())
            pp_parts = [p for p in env["PYTHONPATH"].split(os.pathsep) if p]
            self.assertIn(bundle_str, pp_parts)
            self.assertEqual(env["LORELOCK_DATA_DIR"], str(root.resolve()))

    def test_cli_and_desktop_internal_cli_repair_accept_slug_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_repair_workspace(root, slug="demo_novel")
            recorded: list[tuple[str, dict[str, object]]] = []

            class DummyCoordinator:
                def __init__(self, *args: object, **kwargs: object) -> None:
                    pass

                def repair_book(self, slug: str, **kwargs: object) -> dict[str, object]:
                    recorded.append((slug, dict(kwargs)))
                    return {
                        "ok": True,
                        "status": "COMPLETED",
                        "audit": {"status": "PASS"},
                        "epub_path": str(root / "library" / f"{slug}.epub"),
                        "report_path": str(root / "work" / slug / "REPORT.md"),
                    }

            with (
                mock.patch.object(cli, "REPO_ROOT", root),
                mock.patch.object(factory, "FactoryCoordinator", DummyCoordinator),
            ):
                rc_cli = cli.main(
                    ["repair", "--slug", "demo_novel", "--provider", "deepseek", "--auto-cover"]
                )
                rc_frozen = desktop_main.main(
                    [
                        "--internal-cli",
                        "repair",
                        "--slug",
                        "demo_novel",
                        "--provider",
                        "deepseek",
                        "--auto-cover",
                    ]
                )

            self.assertEqual(rc_cli, 0)
            self.assertEqual(rc_frozen, 0)
            self.assertEqual(
                recorded,
                [
                    ("demo_novel", {"provider": "deepseek", "model": None, "service_tier": None}),
                    ("demo_novel", {"provider": "deepseek", "model": None, "service_tier": None}),
                ],
            )

    def test_cli_repair_help_forwards_cleanly(self) -> None:
        with mock.patch.object(cli, "_cmd_forward_script", return_value=0) as mock_fwd:
            rc = cli.main(["repair", "--help"])
        self.assertEqual(rc, 0)
        mock_fwd.assert_called_once_with("03_translate.py", ["--help"])

    def test_job_manager_clear_history_removes_terminal_jobs_and_keeps_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_repair_workspace(root, slug="demo_novel")
            store = WorkspaceStore(root)
            jm = JobManager(root, store=store)

            jm._jobs["j_done"] = JobRecord("j_done", "repair", "demo_novel", {}, status="completed")
            jm._jobs["j_fail"] = JobRecord("j_fail", "smoke", None, {}, status="failed")
            jm._jobs["j_canc"] = JobRecord("j_canc", "audit", "demo_novel", {}, status="cancelled")
            jm._jobs["j_run"] = JobRecord("j_run", "translate", "demo_novel", {}, status="running")
            jm._jobs["j_que"] = JobRecord("j_que", "repair", "demo_novel", {}, status="queued")
            jm._persist_jobs()

            res = jm.clear_history()
            self.assertEqual(res, {"cleared": 3, "remaining": 2})

            remaining_ids = {j["job_id"] for j in jm.list_jobs()}
            self.assertEqual(remaining_ids, {"j_run", "j_que"})

            persisted = json.loads((root / "work" / "_studio_jobs.json").read_text(encoding="utf-8"))
            persisted_ids = {j["job_id"] for j in persisted["jobs"]}
            self.assertEqual(persisted_ids, {"j_run", "j_que"})

    def test_server_jobs_clear_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_repair_workspace(root, slug="demo_novel")
            (root / "web").mkdir(parents=True, exist_ok=True)
            (root / "web" / "index.html").write_text("<html></html>", encoding="utf-8")

            server = LoreLockServer(root_dir=root, host="127.0.0.1", port=0).start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                server.jobs._jobs["j_done"] = JobRecord("j_done", "repair", "demo_novel", {}, status="completed")
                server.jobs._jobs["j_fail"] = JobRecord("j_fail", "smoke", None, {}, status="failed")
                server.jobs._jobs["j_run"] = JobRecord("j_run", "audit", "demo_novel", {}, status="running")

                base_url = f"http://127.0.0.1:{server.port}"
                req1 = urllib.request.Request(
                    f"{base_url}/api/jobs/clear",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req1, timeout=5) as resp1:
                    self.assertEqual(resp1.status, 200)
                    body1 = json.loads(resp1.read().decode("utf-8"))
                self.assertEqual(body1, {"cleared": 2, "remaining": 1})

                server.jobs._jobs["j_fail2"] = JobRecord("j_fail2", "smoke", None, {}, status="failed")
                req2 = urllib.request.Request(f"{base_url}/api/jobs?status=failed", method="DELETE")
                with opener.open(req2, timeout=5) as resp2:
                    self.assertEqual(resp2.status, 200)
                    body2 = json.loads(resp2.read().decode("utf-8"))
                self.assertEqual(body2, {"cleared": 1, "remaining": 1})
                self.assertEqual([j["job_id"] for j in server.jobs.list_jobs()], ["j_run"])
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
