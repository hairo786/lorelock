"""Tests for AppData path resolution, frozen command helpers, and desktop_main."""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import app_paths  # noqa: E402
import audiobook  # noqa: E402
import cli  # noqa: E402
import desktop_main  # noqa: E402
import windows_scheduler  # noqa: E402
from server.store import WorkspaceStore  # noqa: E402


class TestAppPathsAndPackaging(unittest.TestCase):
    """Verify bundle vs. AppData isolation and frozen subprocess dispatching."""

    def test_ensure_data_dir_creates_layout_without_copying_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            (bundle / "calques.json").write_text('{"foo": "bar"}\n', encoding="utf-8")
            (bundle / "calques_ja.json").write_text("{}\n", encoding="utf-8")
            (bundle / ".env").write_text("DEEPSEEK_API_KEY=secret\n", encoding="utf-8")
            (bundle / "work" / "secret_book").mkdir(parents=True)
            (bundle / "work" / "secret_book" / "chapters.json").write_text("[]", encoding="utf-8")

            data_dir = tmp_path / "appdata" / "LoreLock"
            result = app_paths.ensure_data_dir(data_dir=data_dir, bundle_dir=bundle)

            self.assertEqual(result, data_dir.resolve())
            self.assertTrue((data_dir / "raw").is_dir())
            self.assertTrue((data_dir / "raw" / "_inbox").is_dir())
            self.assertTrue((data_dir / "work").is_dir())
            self.assertTrue((data_dir / "library").is_dir())
            self.assertTrue((data_dir / "catalog.json").is_file())
            self.assertEqual(json.loads((data_dir / "catalog.json").read_text(encoding="utf-8")), [])
            self.assertTrue((data_dir / "calques.json").is_file())
            self.assertTrue((data_dir / "calques_ja.json").is_file())
            self.assertFalse((data_dir / ".env").exists())
            self.assertFalse((data_dir / "work" / "secret_book").exists())

    def test_workspace_store_uses_bundle_web_and_src_with_appdata_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "AppData" / "LoreLock"
            app_paths.ensure_data_dir(data_dir=data_dir, bundle_dir=_REPO_ROOT)

            store = WorkspaceStore(data_dir)
            self.assertEqual(store.root_dir, data_dir.resolve())
            self.assertEqual(store.work_dir, (data_dir / "work").resolve())
            self.assertEqual(store.raw_dir, (data_dir / "raw").resolve())
            self.assertEqual(store.library_dir, (data_dir / "library").resolve())
            self.assertEqual(store.env_path, (data_dir / ".env").resolve())
            self.assertEqual(store.web_dir, (_REPO_ROOT / "web").resolve())
            self.assertEqual(store.src_dir, (_REPO_ROOT / "src").resolve())

    def test_build_commands_source_vs_frozen(self) -> None:
        with mock.patch.object(app_paths, "is_frozen", return_value=False):
            script_cmd = app_paths.build_python_script_cmd("01_ingest.py", ["--help"], src_dir=_SRC_DIR)
            self.assertEqual(script_cmd[0], sys.executable)
            self.assertEqual(Path(script_cmd[1]).resolve(), (_SRC_DIR / "01_ingest.py").resolve())
            self.assertEqual(script_cmd[2:], ["--help"])

            cli_cmd = app_paths.build_cli_cmd(["repair", "--slug", "demo"])
            self.assertEqual(cli_cmd, [sys.executable, "-m", "src.cli", "repair", "--slug", "demo"])

        with mock.patch.object(app_paths, "is_frozen", return_value=True):
            frozen_script_cmd = app_paths.build_python_script_cmd("01_ingest.py", ["--help"])
            self.assertEqual(
                frozen_script_cmd,
                [sys.executable, "--internal-script", "01_ingest.py", "--help"],
            )

            frozen_cli_cmd = app_paths.build_cli_cmd(["repair", "--slug", "demo"])
            self.assertEqual(
                frozen_cli_cmd,
                [sys.executable, "--internal-cli", "repair", "--slug", "demo"],
            )

    def test_desktop_main_internal_script_help_returns_zero(self) -> None:
        rc = desktop_main.main(["--internal-script", "01_ingest.py", "--help"])
        self.assertEqual(rc, 0)

    def test_subprocess_no_window_kwargs_windows_and_fresh_startupinfo(self) -> None:
        if os.name != "nt":
            self.assertEqual(app_paths.subprocess_no_window_kwargs(), {})
            return
        kw1 = app_paths.subprocess_no_window_kwargs()
        kw2 = app_paths.subprocess_no_window_kwargs()
        self.assertEqual(kw1["creationflags"], subprocess.CREATE_NO_WINDOW)
        self.assertIn("startupinfo", kw1)
        si1 = kw1["startupinfo"]
        si2 = kw2["startupinfo"]
        self.assertIsNot(si1, si2)
        self.assertTrue(bool(si1.dwFlags & subprocess.STARTF_USESHOWWINDOW))
        self.assertEqual(si1.wShowWindow, subprocess.SW_HIDE)

    def test_run_schtasks_passes_no_window_kwargs_only_for_default_runner(self) -> None:
        fake_proc = mock.Mock(returncode=0, stdout="ok", stderr="")
        with mock.patch.object(windows_scheduler.subprocess, "run", return_value=fake_proc) as run_mock:
            rc, out, err = windows_scheduler._run_schtasks(["schtasks", "/Query"])
        self.assertEqual((rc, out, err), (0, "ok", ""))
        run_mock.assert_called_once()
        _, kwargs = run_mock.call_args
        if os.name == "nt":
            self.assertEqual(kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
            self.assertIn("startupinfo", kwargs)
            self.assertEqual(kwargs["startupinfo"].wShowWindow, subprocess.SW_HIDE)

        seen_kwargs: dict[str, object] = {}

        def custom_runner(cmd: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False):
            seen_kwargs.update({"cmd": cmd, "capture_output": capture_output, "text": text, "check": check})
            return fake_proc

        rc2, _, _ = windows_scheduler._run_schtasks(["schtasks", "/Query"], runner=custom_runner)
        self.assertEqual(rc2, 0)
        self.assertNotIn("creationflags", seen_kwargs)
        self.assertNotIn("startupinfo", seen_kwargs)

    def test_list_sapi_voices_uses_hidden_window_flags(self) -> None:
        fake_proc = mock.Mock(returncode=0, stdout="Microsoft David Desktop\n", stderr="")
        with mock.patch.object(audiobook.sys, "platform", "win32"), mock.patch.object(
            audiobook.subprocess, "run", return_value=fake_proc
        ) as run_mock:
            voices = audiobook.list_sapi_voices()
        self.assertEqual(voices, ["Microsoft David Desktop"])
        run_mock.assert_called_once()
        args, kwargs = run_mock.call_args
        cmd = args[0]
        self.assertIn("-WindowStyle", cmd)
        ws_idx = cmd.index("-WindowStyle")
        self.assertEqual(cmd[ws_idx + 1], "Hidden")
        if os.name == "nt":
            self.assertEqual(kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
            self.assertIn("startupinfo", kwargs)
            self.assertEqual(kwargs["startupinfo"].wShowWindow, subprocess.SW_HIDE)

    def test_desktop_main_internal_cli_swallows_closed_pipe_oserror(self) -> None:
        with mock.patch.object(
            cli,
            "main",
            side_effect=OSError(errno.EINVAL, "Invalid argument"),
        ):
            rc = desktop_main.main(["--internal-cli", "repair", "--slug", "demo"])
        self.assertEqual(rc, 1)

    def test_lorelock_spec_disables_windowed_traceback(self) -> None:
        spec_text = (_REPO_ROOT / "lorelock.spec").read_text(encoding="utf-8")
        self.assertIn("disable_windowed_traceback=True", spec_text)

    def test_cmd_forward_script_passes_no_window_kwargs(self) -> None:
        fake_proc = mock.Mock(returncode=0)
        with mock.patch.object(cli.subprocess, "run", return_value=fake_proc) as run_mock:
            rc = cli._cmd_forward_script("01_ingest.py", ["--help"])
        self.assertEqual(rc, 0)
        run_mock.assert_called_once()
        _, kwargs = run_mock.call_args
        if os.name == "nt":
            self.assertEqual(kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
            self.assertIn("startupinfo", kwargs)
            self.assertEqual(kwargs["startupinfo"].wShowWindow, subprocess.SW_HIDE)

    def test_desktop_main_internal_cli_swallows_closed_pipe_oserror(self) -> None:
        with mock.patch.object(
            cli,
            "main",
            side_effect=OSError(errno.EINVAL, "Invalid argument"),
        ):
            rc = desktop_main.main(["--internal-cli", "repair", "--slug", "demo"])
        self.assertEqual(rc, 1)

    def test_lorelock_spec_disables_windowed_traceback(self) -> None:
        spec_text = (_REPO_ROOT / "lorelock.spec").read_text(encoding="utf-8")
        self.assertIn("disable_windowed_traceback=True", spec_text)

    def test_replace_file_with_retry_recovers_from_transient_windows_permission_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "translated.json.tmp"
            dst = root / "translated.json"
            src.write_text('{"ok": true}', encoding="utf-8")
            dst.write_text('{"ok": false}', encoding="utf-8")

            real_replace = os.replace
            calls = {"n": 0}

            def flaky_replace(s, d):
                calls["n"] += 1
                if calls["n"] <= 2:
                    err = PermissionError(13, "Access is denied")
                    err.winerror = 5
                    raise err
                real_replace(s, d)

            with mock.patch.object(app_paths.os, "replace", side_effect=flaky_replace), mock.patch.object(
                app_paths.time, "sleep"
            ) as sleep_mock:
                app_paths.replace_file_with_retry(src, dst, attempts=5, base_delay=0.01)

            self.assertEqual(calls["n"], 3)
            self.assertEqual(sleep_mock.call_count, 2)
            self.assertFalse(src.exists())
            self.assertEqual(dst.read_text(encoding="utf-8"), '{"ok": true}')

    def test_resolve_python_executable_prefers_pythonw_when_windowless_on_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            scripts_dir = root / ".venv" / "Scripts"
            scripts_dir.mkdir(parents=True)
            py_exe = scripts_dir / "python.exe"
            pyw_exe = scripts_dir / "pythonw.exe"
            py_exe.write_bytes(b"")
            pyw_exe.write_bytes(b"")

            with mock.patch.object(windows_scheduler, "_is_windows", return_value=True):
                self.assertEqual(
                    windows_scheduler.resolve_python_executable(root, windowless=True),
                    pyw_exe,
                )
                self.assertEqual(
                    windows_scheduler.resolve_python_executable(root, windowless=False),
                    py_exe,
                )
                pyw_exe.unlink()
                self.assertEqual(
                    windows_scheduler.resolve_python_executable(root, windowless=True),
                    py_exe,
                )

    def test_cli_main_handles_none_stdio_in_windowless_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                mock.patch.object(cli, "REPO_ROOT", root),
                mock.patch.object(cli.sys, "stdout", None),
                mock.patch.object(cli.sys, "stderr", None),
                mock.patch.object(cli, "_load_env"),
            ):
                try:
                    with self.assertRaises(SystemExit) as ctx:
                        cli.main(["--help"])
                    self.assertEqual(ctx.exception.code, 0)
                finally:
                    for stream in (cli.sys.stdout, cli.sys.stderr):
                        if stream is not None:
                            stream.close()
            self.assertTrue((root / "work" / "_desktop_app.log").is_file())


if __name__ == "__main__":
    unittest.main()
