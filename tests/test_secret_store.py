"""Tests for encrypted secret_store, log redaction, repair completion, and Pass 1 provider."""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import secret_store  # noqa: E402
from server.jobs import JobManager, JobRecord  # noqa: E402
from server.store import WorkspaceStore  # noqa: E402

factory = importlib.import_module("06_factory")


class TestSecretStoreAndPhase2(unittest.TestCase):
    """Verify DPAPI encryption, .env migration, log redaction, repair completion, and Pass 1."""

    def test_encrypt_decrypt_roundtrip_and_no_plaintext_in_vault_on_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret_val = "sk-deepseek-super-secret-value-123456"
            secret_store.set_secrets(root, {"DEEPSEEK_API_KEY": secret_val})

            vault_file = secret_store.vault_path_for(root)
            self.assertTrue(vault_file.is_file())
            raw_vault = vault_file.read_text(encoding="utf-8")
            self.assertNotIn(secret_val, raw_vault)
            if os.name == "nt":
                self.assertEqual(secret_store.get_backend_name(), "windows_dpapi")
                self.assertTrue(secret_store.is_encrypted_backend())
                self.assertIn('"windows_dpapi"', raw_vault)

            loaded = secret_store.load_secrets(root, auto_migrate=False)
            self.assertEqual(loaded, {"DEEPSEEK_API_KEY": secret_val})

    def test_migrate_plaintext_env_preserves_comments_and_removes_bak(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            bak_file = root / ".env.bak"
            env_file.write_text(
                "# Keep comment\n"
                "DEEPSEEK_API_KEY=sk-ds-migrate-11112222\n"
                "DEEPSEEK_BASE_URL=https://api.deepseek.com\n"
                "GEMINI_API_KEY=AIzaSyMigrateTest3333\n",
                encoding="utf-8",
            )
            bak_file.write_text("DEEPSEEK_API_KEY=old-plaintext\n", encoding="utf-8")

            migrated = secret_store.migrate_plaintext_env_secrets(root)
            self.assertEqual(migrated, 2)
            self.assertFalse(bak_file.exists())

            scrubbed_env = env_file.read_text(encoding="utf-8")
            self.assertIn("# Keep comment", scrubbed_env)
            self.assertIn("DEEPSEEK_BASE_URL=https://api.deepseek.com", scrubbed_env)
            self.assertNotIn("sk-ds-migrate-11112222", scrubbed_env)
            self.assertNotIn("AIzaSyMigrateTest3333", scrubbed_env)

            loaded = secret_store.load_secrets(root, auto_migrate=False)
            self.assertEqual(loaded["DEEPSEEK_API_KEY"], "sk-ds-migrate-11112222")
            self.assertEqual(loaded["GEMINI_API_KEY"], "AIzaSyMigrateTest3333")

            self.assertTrue(secret_store.delete_secret(root, "GEMINI_API_KEY"))
            self.assertFalse(secret_store.delete_secret(root, "GEMINI_API_KEY"))
            self.assertEqual(
                secret_store.load_secrets(root, auto_migrate=False),
                {"DEEPSEEK_API_KEY": "sk-ds-migrate-11112222"},
            )

    def test_redact_secrets_and_job_manager_log_redaction(self) -> None:
        secret = "sk-secret-token-abcdef1234"
        self.assertEqual(
            secret_store.redact_secrets(f"Authorization: Bearer {secret}", [secret]),
            "Authorization: Bearer [REDACTED]",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "work").mkdir(parents=True, exist_ok=True)
            secret_store.set_secrets(root, {"DEEPSEEK_API_KEY": secret})
            store = WorkspaceStore(root)
            jm = JobManager(root, store=store)
            rec = JobRecord("job_redact", "repair", "demo_book", {}, status="running")
            jm._append_log_and_broadcast(rec, f"Calling API with key={secret}")
            self.assertEqual(list(rec.logs), ["Calling API with key=[REDACTED]"])

    def test_job_manager_repair_completes_without_external_sharing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = root / "work" / "demo_book"
            book_dir.mkdir(parents=True, exist_ok=True)
            (root / "library").mkdir(parents=True, exist_ok=True)
            (book_dir / "chapters.json").write_text("[]", encoding="utf-8")
            (book_dir / "story_bible.json").write_text("{}", encoding="utf-8")
            (book_dir / "translated.json").write_text("{}", encoding="utf-8")
            (book_dir / "demo_book.epub").write_bytes(b"EPUB")

            store = WorkspaceStore(root)
            jm = JobManager(root, store=store)
            rec = JobRecord(
                job_id="job_rep_done",
                job_type="repair",
                slug="demo_book",
                options={},
                command=[sys.executable, "-c", "print('ok')"],
            )

            jm._run_subprocess_thread(rec)
            self.assertEqual(rec.status, "completed")

    def test_factory_pass1_respects_non_anthropic_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "raw" / "ds_book").mkdir(parents=True, exist_ok=True)
            (root / "raw" / "ds_book" / "ds_book.txt").write_text("第一章\n测试", encoding="utf-8")
            (root / "work" / "ds_book").mkdir(parents=True, exist_ok=True)
            (root / "library").mkdir(parents=True, exist_ok=True)
            (root / "catalog.json").write_text(
                json.dumps(
                    [
                        {
                            "slug": "ds_book",
                            "zh_title": "测试",
                            "en_title": "DS Book",
                            "author": "Author",
                            "genre": "Urban",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            (root / "work" / "ds_book" / "chapters.json").write_text(
                json.dumps([{"index": 1, "title": "第一章", "text": "测试文本"}]),
                encoding="utf-8",
            )

            coordinator = factory.FactoryCoordinator(
                catalog=factory.load_catalog(root / "catalog.json"),
                inbox_dir=root / "raw" / "_inbox",
                raw_dir=root / "raw",
                work_dir=root / "work",
                library_dir=root / "library",
                state_file=root / "work" / "factory_state.json",
                budget_cap=factory.DEFAULT_BUDGET_CAP_USD,
                max_pass2_workers=1,
                pass2_provider="deepseek",
            )
            self.assertEqual(coordinator.pass1_provider, "deepseek")
            self.assertEqual(coordinator.pass2_model, "deepseek-flash")

            calls: list[tuple[str, list[str]]] = []

            def fake_stage(cmd: list[str], _log: Path, stage_name: str) -> tuple[int, str]:
                calls.append((stage_name, list(cmd)))
                if stage_name == "PASS1":
                    return 1, "simulated stop after pass1 command inspection"
                return 0, ""

            with mock.patch.object(factory, "run_stage_subprocess", side_effect=fake_stage):
                coordinator.run_pass1_stages(
                    {
                        "slug": "ds_book",
                        "raw_txt": root / "raw" / "ds_book" / "ds_book.txt",
                        "meta": {
                            "slug": "ds_book",
                            "zh_title": "测试",
                            "en_title": "DS Book",
                            "author": "Author",
                            "genre": "Urban",
                        },
                    }
                )

            self.assertEqual(calls[0][0], "PASS1")
            p1_cmd = calls[0][1]
            self.assertEqual(p1_cmd[p1_cmd.index("--provider") + 1], "deepseek")
            self.assertEqual(p1_cmd[p1_cmd.index("--model") + 1], "deepseek-flash")
            self.assertNotIn("--anchor-model", p1_cmd)


if __name__ == "__main__":
    unittest.main()
