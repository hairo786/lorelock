"""Tests for Simple Mode UI assets, shell routes, and silent Windows launcher helpers."""

from __future__ import annotations

import importlib
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from src import cli  # noqa: E402
from src.server.app import LoreLockServer  # noqa: E402


class TestSimpleUiAndLauncher(unittest.TestCase):
    """Verify Simple Mode frontend assets and CLI silent-launcher helpers."""

    def test_server_serves_simple_mode_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(REPO_ROOT / "web", root / "web")
            (root / "work").mkdir(parents=True, exist_ok=True)
            (root / "raw").mkdir(parents=True, exist_ok=True)
            (root / "library").mkdir(parents=True, exist_ok=True)
            (root / "catalog.json").write_text("[]\n", encoding="utf-8")

            server = LoreLockServer(root_dir=root, host="127.0.0.1", port=0)
            server.start()
            base_url = f"http://127.0.0.1:{server.port}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(f"{base_url}/", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    index_html = resp.read().decode("utf-8")
                self.assertIn("/styles/simple.css", index_html)
                self.assertIn('id="simple-topbar"', index_html)
                self.assertIn('id="simple-to-advanced-btn"', index_html)
                self.assertIn('id="advanced-to-simple-btn"', index_html)

                with opener.open(f"{base_url}/js/views/simple.js", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    simple_js = resp.read().decode("utf-8")
                self.assertIn("openSimpleApiKeysModal", simple_js)
                self.assertIn("export async function render", simple_js)

                with opener.open(f"{base_url}/styles/simple.css", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    simple_css = resp.read().decode("utf-8")
                self.assertIn(".app-shell.ui-simple", simple_css)

                self.assertTrue(cli._is_server_already_running(base_url))
            finally:
                server.shutdown()
                server.server_close()

    def test_is_server_already_running_returns_false_when_closed(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            unused_port = sock.getsockname()[1]
        self.assertFalse(cli._is_server_already_running(f"http://127.0.0.1:{unused_port}"))

    def test_ensure_stdio_for_windowless_handles_none_streams(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orig_root = cli.REPO_ROOT
            orig_out, orig_err = sys.stdout, sys.stderr
            try:
                cli.REPO_ROOT = Path(tmp)
                sys.stdout = None
                sys.stderr = None
                cli._ensure_stdio_for_windowless()
                self.assertIsNotNone(sys.stdout)
                self.assertIsNotNone(sys.stderr)
                print("windowless smoke log")
                sys.stdout.flush()
                log_file = Path(tmp) / "work" / "_desktop_app.log"
                self.assertTrue(log_file.is_file())
                self.assertIn("windowless smoke log", log_file.read_text(encoding="utf-8"))
            finally:
                for stream in (sys.stdout, sys.stderr):
                    if stream not in (None, orig_out, orig_err):
                        try:
                            stream.close()
                        except Exception:
                            pass
                sys.stdout = orig_out
                sys.stderr = orig_err
                cli.REPO_ROOT = orig_root

    def test_smoke_test_dispatches_to_requested_provider(self) -> None:
        smoke_mod = importlib.import_module("src.00_smoke_test")
        parsed = smoke_mod.build_parser().parse_args(["--provider", "deepseek", "--model", "deepseek-chat"])
        self.assertEqual(parsed.provider, "deepseek")
        self.assertEqual(parsed.model, "deepseek-chat")

        fake_client = object()
        buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-deepseek"}, clear=False),
            mock.patch.object(smoke_mod, "load_dotenv"),
            mock.patch.object(smoke_mod.llm_client, "get_openai_client", return_value=fake_client) as get_cli,
            mock.patch.object(
                smoke_mod.llm_client,
                "call_openai_prose",
                return_value=("High Martial Principal!", {"input_tokens": 12, "output_tokens": 5}),
            ) as call_prose,
            redirect_stdout(buf),
        ):
            smoke_mod.main(["--provider", "deepseek"])

        get_cli.assert_called_once_with("deepseek")
        call_prose.assert_called_once()
        out = buf.getvalue()
        self.assertIn("Provider: deepseek", out)
        self.assertIn("Translation: High Martial Principal!", out)

    def test_epub_cover_first_page_in_spine(self) -> None:
        epub_mod = importlib.import_module("src.04_export_epub")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_json = root / "translated.json"
            cover_png = root / "cover.png"
            out_epub = root / "book.epub"

            in_json.write_text(
                json.dumps(
                    {
                        "chapters": [
                            {
                                "index": 1,
                                "translation": "## Chapter 1: Start\n\nHello world.",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            cover_png.write_bytes(b"\x89PNG\r\n\x1a\nfake-cover")

            summary = epub_mod.export_epub(
                in_json=in_json,
                out_epub=out_epub,
                title="My Test Book",
                author="Tester",
                cover=cover_png,
            )
            self.assertTrue(summary["has_cover"])

            with zipfile.ZipFile(out_epub, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("OEBPS/cover.xhtml", names)
                self.assertIn("OEBPS/images/cover.png", names)
                cover_html = zf.read("OEBPS/cover.xhtml").decode("utf-8")
                self.assertIn("images/cover.png", cover_html)
                opf = zf.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn('id="cover-page" href="cover.xhtml"', opf)
                self.assertLess(
                    opf.index('<itemref idref="cover-page" />'),
                    opf.index('<itemref idref="nav" />'),
                )

    def test_system_paths_and_open_folder_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(REPO_ROOT / "web", root / "web")
            (root / "work" / "demo_book").mkdir(parents=True, exist_ok=True)
            (root / "raw").mkdir(parents=True, exist_ok=True)
            (root / "library").mkdir(parents=True, exist_ok=True)
            (root / "catalog.json").write_text("[]\n", encoding="utf-8")

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as server:
                base = f"http://127.0.0.1:{server.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                with opener.open(f"{base}/api/system/paths", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    paths = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(Path(paths["work_dir"]).resolve(), (root / "work").resolve())
                self.assertEqual(Path(paths["library_dir"]).resolve(), (root / "library").resolve())

                req = urllib.request.Request(
                    f"{base}/api/system/open-folder",
                    data=json.dumps({"slug": "demo_book", "dry_run": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    open_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(open_res["ok"])
                self.assertFalse(open_res["opened"])
                self.assertEqual(
                    Path(open_res["path"]).resolve(),
                    (root / "work" / "demo_book").resolve(),
                )

                bad_req = urllib.request.Request(
                    f"{base}/api/system/open-folder",
                    data=json.dumps({"slug": "../etc", "dry_run": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(bad_req, timeout=3)
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
