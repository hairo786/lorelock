"""Unit and integration tests for LoreLock Studio v1.3.0 upgrades."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
WEB_DIR = REPO_ROOT / "web"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import acquirer  # noqa: E402
import windows_tray  # noqa: E402
from server.app import LoreLockServer  # noqa: E402
from server.jobs import JobManager, JobRecord  # noqa: E402

smoke_mod = importlib.import_module("00_smoke_test")
translate_mod = importlib.import_module("03_translate")
factory_mod = importlib.import_module("06_factory")


def _seed_workspace(root: Path) -> None:
    """Create an isolated minimal LoreLock workspace fixture."""
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(WEB_DIR, root / "web")
    (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)
    (root / ".env").write_text("", encoding="utf-8")

    for cal_name in ("calques.json", "calques_ja.json", "calques_ko.json"):
        src_cal = REPO_ROOT / cal_name
        if src_cal.is_file():
            shutil.copy2(src_cal, root / cal_name)

    catalog = [
        {
            "slug": "demo_book",
            "zh_title": "问道长生",
            "en_title": "Seeking Immortality",
            "author": "墨羽",
            "genre": "Xianxia",
            "book_id": "10001",
            "source_lang": "zh",
        }
    ]
    (root / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    raw_dir = root / "raw" / "demo_book"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "demo_book.txt").write_text(
        "第1章 踏入山门\n\n林默站在青石台阶前，抬头望向云雾缭绕的问道宗山门。\n\n"
        "第2章 镇妖之令\n\n大殿之内烛火微明，玄机子展开灵卷。\n",
        encoding="utf-8",
    )

    work_dir = root / "work" / "demo_book"
    work_dir.mkdir(parents=True, exist_ok=True)
    chapters = [
        {
            "index": 1,
            "title": "第1章 踏入山门",
            "text": "林默站在青石台阶前，抬头望向云雾缭绕的问道宗山门。",
            "hanzi_count": 25,
            "source_char_count": 25,
            "source_lang": "zh",
        },
        {
            "index": 2,
            "title": "第2章 镇妖之令",
            "text": "大殿之内烛火微明，玄机子展开灵卷。",
            "hanzi_count": 17,
            "source_char_count": 17,
            "source_lang": "zh",
        },
    ]
    (work_dir / "chapters.json").write_text(
        json.dumps(chapters, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (work_dir / "story_bible.json").write_text(
        json.dumps(
            {
                "world_profile": {"genre": "Xianxia"},
                "characters": [],
                "hierarchies": [],
                "lore_entries": [],
                "chapter_recaps": [],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    json_body: dict | None = None,
    headers: dict[str, str] | None = None,
    raw_body: bytes | None = None,
    content_type: str | None = None,
) -> tuple[int, dict | None]:
    req_headers = dict(headers or {})
    data: bytes | None = raw_body
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif content_type:
        req_headers["Content-Type"] = content_type
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers=req_headers,
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")) if raw else None
    except urllib.error.HTTPError as err:
        raw = err.read()
        return err.code, json.loads(raw.decode("utf-8")) if raw else None


class TestV13LicenseAndPackaging(unittest.TestCase):
    """Verify PolyForm Noncommercial 1.0.0 transition, Anthropic exclusion, and v1.3.0 version bumps."""

    def test_license_and_version_metadata(self) -> None:
        lic = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("PolyForm Noncommercial License 1.0.0", lic)
        self.assertIn("https://github.com/hairo786/lorelock", lic)
        self.assertIn("Anthropic, PBC", lic)
        self.assertIn("Directive (EU) 2019/790", lic)
        self.assertIn("Article 4(3)", lic)
        self.assertIn("ClaudeBot", lic)

        comm = (REPO_ROOT / "COMMERCIAL_LICENSE.md").read_text(encoding="utf-8")
        self.assertIn("Commercial License", comm)
        self.assertIn("PolyForm Noncommercial License 1.0.0", comm)
        self.assertIn("Anthropic, PBC", comm)
        self.assertIn("2019/790", comm)

        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Anthropic, PBC", readme)
        self.assertIn("2019/790", readme)

        robots = (WEB_DIR / "robots.txt").read_text(encoding="utf-8")
        for agent in (
            "ClaudeBot",
            "Claude-Web",
            "Claude-User",
            "Claude-SearchBot",
            "anthropic-ai",
        ):
            self.assertIn(f"User-agent: {agent}\nDisallow: /", robots)

        import _version

        pyproj = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{_version.__version__}"', pyproj)
        self.assertIn('license = {file = "LICENSE"}', pyproj)

        spec = (REPO_ROOT / "lorelock.spec").read_text(encoding="utf-8")
        self.assertIn('"windows_tray"', spec)

    def test_robots_txt_served_publicly_even_with_auth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)
            with LoreLockServer(root, host="127.0.0.1", port=0, require_auth=True) as srv:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(f"http://127.0.0.1:{srv.port}/robots.txt", timeout=10) as resp:
                    body = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertTrue(
                        (resp.headers.get("Content-Type") or "").startswith("text/plain")
                    )
                    self.assertIn("User-agent: ClaudeBot", body)
                    self.assertIn("User-agent: anthropic-ai", body)
                    self.assertIn("Disallow: /", body)


class TestWindowsTrayAndShutdown(unittest.TestCase):
    """Verify WindowsTrayIcon fallback and /api/system/shutdown guards."""

    def test_tray_non_windows_safe_noop(self) -> None:
        with mock.patch.object(windows_tray.os, "name", "posix"):
            self.assertFalse(windows_tray.is_supported())
            tray = windows_tray.WindowsTrayIcon("http://127.0.0.1:8765")
            self.assertFalse(tray.start())
            tray.stop()

    @unittest.skipUnless(os.name == "nt", "Windows-only Win32 tray check")
    def test_tray_windows_lifecycle_no_ctypes_overflow(self) -> None:
        icon_file = WEB_DIR / "icon.ico"
        tray = windows_tray.WindowsTrayIcon(
            "http://127.0.0.1:8765",
            icon_path=icon_file if icon_file.is_file() else None,
        )
        started = tray.start()
        self.assertIsInstance(started, bool)
        tray.stop()

    def test_shutdown_endpoint_dry_run_active_jobs_and_lan_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                base = f"http://127.0.0.1:{srv.port}"

                st, res = _http_json(
                    base, "POST", "/api/system/shutdown", json_body={"dry_run": True}
                )
                self.assertEqual(st, 200)
                self.assertTrue(res["ok"])
                self.assertTrue(res["dry_run"])
                self.assertFalse(res["shutting_down"])

                # Simulate an active job -> 409 unless force=True
                active_job = JobRecord(
                    job_id="job-active-1",
                    job_type="translate",
                    slug="demo_book",
                    options={},
                    status="running",
                )
                with srv.jobs._lock:
                    srv.jobs._jobs[active_job.job_id] = active_job

                st, res = _http_json(
                    base, "POST", "/api/system/shutdown", json_body={"dry_run": True}
                )
                self.assertEqual(st, 409)
                self.assertTrue(res["requires_force"])
                self.assertEqual(res["active_jobs"], 1)

                st, res = _http_json(
                    base,
                    "POST",
                    "/api/system/shutdown",
                    json_body={"dry_run": True, "force": True},
                )
                self.assertEqual(st, 200)
                self.assertTrue(res["ok"])

                # Simulate lan_mode=True without auth -> 403
                srv.lan_mode = True
                st, _res = _http_json(
                    base, "POST", "/api/system/shutdown", json_body={"dry_run": True}
                )
                self.assertEqual(st, 403)

    def test_shutdown_and_key_test_require_admin_when_auth_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)

            with LoreLockServer(
                root_dir=root, host="127.0.0.1", port=0, require_auth=True
            ) as srv:
                base = f"http://127.0.0.1:{srv.port}"
                st, setup_res = _http_json(
                    base,
                    "POST",
                    "/api/auth/setup",
                    json_body={"username": "admin", "password": "AdminPassword123"},
                )
                self.assertEqual(st, 201)
                admin_hdr = {"Authorization": f"Bearer {setup_res['token']}"}

                st, _ = _http_json(
                    base,
                    "POST",
                    "/api/auth/users",
                    json_body={
                        "username": "reader1",
                        "password": "ReaderPassword123",
                        "role": "reader",
                    },
                    headers=admin_hdr,
                )
                self.assertEqual(st, 201)

                st, login_res = _http_json(
                    base,
                    "POST",
                    "/api/auth/login",
                    json_body={"username": "reader1", "password": "ReaderPassword123"},
                )
                self.assertEqual(st, 200)
                reader_hdr = {"Authorization": f"Bearer {login_res['token']}"}

                st, _ = _http_json(
                    base,
                    "POST",
                    "/api/system/shutdown",
                    json_body={"dry_run": True},
                    headers=reader_hdr,
                )
                self.assertEqual(st, 403)

                st, _ = _http_json(
                    base,
                    "POST",
                    "/api/settings/providers/gemini/test",
                    json_body={},
                    headers=reader_hdr,
                )
                self.assertEqual(st, 403)

                st, res = _http_json(
                    base,
                    "POST",
                    "/api/system/shutdown",
                    json_body={"dry_run": True},
                    headers=admin_hdr,
                )
                self.assertEqual(st, 200)
                self.assertTrue(res["ok"])


class TestAppendChaptersWorkflow(unittest.TestCase):
    """Verify ongoing-novel chapter appending preserves 1..N and skips duplicates."""

    def test_append_chapters_to_book_preserves_existing_and_skips_dupes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)

            # Includes duplicate of Chapter 2 + two brand new chapters (3 and 4)
            incoming_text = (
                "第2章 镇妖之令\n\n大殿之内烛火微明，玄机子展开灵卷。\n\n"
                "第3章 苍山古碑\n\n林默沿着石阶走入后山，石碑上刻着古老剑意。\n\n"
                "第4章 灵脉初醒\n\n夜色沉沉，玉佩散发微光，灵气涌入经脉。\n"
            )
            res = acquirer.append_chapters_to_book(
                root_dir=root,
                slug="demo_book",
                text=incoming_text,
                skip_duplicates=True,
            )
            self.assertEqual(res["existing_chapters"], 2)
            self.assertEqual(res["added_chapters"], 2)
            self.assertEqual(res["skipped_duplicates"], 1)
            self.assertEqual(res["total_chapters"], 4)
            self.assertEqual(res["start_index"], 3)
            self.assertEqual(res["end_index"], 4)

            chapters = json.loads(
                (root / "work" / "demo_book" / "chapters.json").read_text(encoding="utf-8")
            )
            self.assertEqual([c["index"] for c in chapters], [1, 2, 3, 4])
            self.assertEqual(chapters[0]["title"], "第1章 踏入山门")
            self.assertEqual(chapters[2]["title"], "第3章 苍山古碑")
            self.assertEqual(chapters[3]["title"], "第4章 灵脉初醒")

            raw_txt = (root / "raw" / "demo_book" / "demo_book.txt").read_text(encoding="utf-8")
            self.assertIn("第1章 踏入山门", raw_txt)
            self.assertIn("第4章 灵脉初醒", raw_txt)

    def test_append_chapters_http_json_and_multipart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                base = f"http://127.0.0.1:{srv.port}"

                # 1. JSON paste append
                st, res = _http_json(
                    base,
                    "POST",
                    "/api/books/demo_book/append-chapters",
                    json_body={
                        "text": "第3章 初入秘境\n\n雾气弥漫在山谷之间，林默缓缓拔剑。\n",
                        "skip_duplicates": True,
                    },
                )
                self.assertEqual(st, 200)
                self.assertEqual(res["added_chapters"], 1)
                self.assertEqual(res["total_chapters"], 3)

                # 2. Multipart upload append
                boundary = "----LoreLockBoundary13"
                file_payload = "第4章 归来之时\n\n风雪散去，山门钟声再次响起。\n".encode("utf-8")
                multipart_body = (
                    f"--{boundary}\r\n"
                    'Content-Disposition: form-data; name="file"; filename="ch4.txt"\r\n'
                    "Content-Type: text/plain; charset=utf-8\r\n\r\n"
                ).encode("utf-8") + file_payload + f"\r\n--{boundary}--\r\n".encode("utf-8")

                st, res2 = _http_json(
                    base,
                    "POST",
                    "/api/books/demo_book/append-chapters?skip_duplicates=1",
                    raw_body=multipart_body,
                    content_type=f"multipart/form-data; boundary={boundary}",
                )
                self.assertEqual(st, 200)
                self.assertEqual(res2["added_chapters"], 1)
                self.assertEqual(res2["start_index"], 4)
                self.assertEqual(res2["total_chapters"], 4)


class TestApiKeyConnectionAndBudgetCap(unittest.TestCase):
    """Verify fast API key tester (with secret redaction) and --max-cost pause/resume."""

    def test_provider_test_endpoint_success_and_secret_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                base = f"http://127.0.0.1:{srv.port}"

                fake_client = mock.Mock()
                with (
                    mock.patch.object(
                        smoke_mod.llm_client, "get_openai_client", return_value=fake_client
                    ),
                    mock.patch.object(
                        smoke_mod.llm_client,
                        "call_openai_prose",
                        return_value=("High Martial Principal, my power equals the entire school!", {"input": 10, "output": 8}),
                    ),
                ):
                    st, ok_res = _http_json(
                        base,
                        "POST",
                        "/api/settings/providers/openrouter/test",
                        json_body={"api_key": "sk-or-v1-secret-999999"},
                    )
                    self.assertEqual(st, 200)
                    self.assertTrue(ok_res["ok"])
                    self.assertEqual(ok_res["provider"], "openrouter")
                    self.assertIn("Connected", ok_res["message"])

                # Simulate SDK exception leaking raw API key -> must be redacted
                with (
                    mock.patch.object(
                        smoke_mod.llm_client, "get_openai_client", return_value=fake_client
                    ),
                    mock.patch.object(
                        smoke_mod.llm_client,
                        "call_openai_prose",
                        side_effect=RuntimeError("Bearer sk-or-v1-leaktest-888888 unauthorized 401"),
                    ),
                ):
                    st, err_res = _http_json(
                        base,
                        "POST",
                        "/api/settings/providers/openrouter/test",
                        json_body={"api_key": "sk-or-v1-leaktest-888888"},
                    )
                    self.assertEqual(st, 200)
                    self.assertFalse(err_res["ok"])
                    self.assertNotIn("sk-or-v1-leaktest-888888", err_res["error"])

    def test_translate_max_cost_pauses_cleanly_and_resumes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)
            work_dir = root / "work" / "demo_book"
            chapters_path = work_dir / "chapters.json"
            bible_path = work_dir / "story_bible.json"
            out_md = work_dir / "translated.md"
            out_json = work_dir / "translated.json"

            four_chapters = [
                {
                    "index": idx,
                    "title": f"第{idx}章 测试",
                    "text": "林默在山门前静静站立，观察灵气流动。",
                    "hanzi_count": 18,
                    "source_char_count": 18,
                    "source_lang": "zh",
                }
                for idx in range(1, 5)
            ]
            chapters_path.write_text(json.dumps(four_chapters, ensure_ascii=False), encoding="utf-8")

            def _fake_translate(chapter, *args, **kwargs):
                idx = int(chapter["index"])
                # Gemini cost per chapter: (1000 * 0.75 + 600 * 3.75) / 1e6 = $0.0030
                return {
                    "index": idx,
                    "source_title": chapter["title"],
                    "hanzi_count": 18,
                    "source_char_count": 18,
                    "english_word_count": 10,
                    "completeness_ratio": 0.9,
                    "qa_status": "passed_first_try",
                    "qa_issues": [],
                    "initial_qa_issues": [],
                    "retries": 0,
                    "tl_notes": [],
                    "matched_context": {},
                    "tokens": {"input": 1000, "output": 600, "thought": 0},
                    "translation": f"## Chapter {idx}: Test\n\nLin Mo stood quietly before the gate.",
                }

            with (
                mock.patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaFakeKey123"}, clear=False),
                mock.patch.object(translate_mod, "translate_chapter", side_effect=_fake_translate),
            ):
                rc = translate_mod.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--provider",
                        "gemini",
                        "--workers",
                        "1",
                        "--max-cost",
                        "0.005",
                    ]
                )
                self.assertEqual(rc, 0)

                paused_payload = json.loads(out_json.read_text(encoding="utf-8"))
                self.assertEqual(len(paused_payload["chapters"]), 2)
                self.assertTrue(paused_payload["metadata"].get("budget_paused"))
                self.assertAlmostEqual(paused_payload["metadata"].get("max_cost_usd"), 0.005)

                # Resume without --max-cost completes remaining chapters 3 and 4
                rc2 = translate_mod.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--provider",
                        "gemini",
                        "--workers",
                        "1",
                    ]
                )
                self.assertEqual(rc2, 0)
                full_payload = json.loads(out_json.read_text(encoding="utf-8"))
                self.assertEqual([c["index"] for c in full_payload["chapters"]], [1, 2, 3, 4])
                self.assertFalse(full_payload["metadata"].get("budget_paused", False))

    def test_job_manager_forwards_max_cost_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)
            jm = JobManager(root)

            cmd_tr = jm._build_command(
                "translate",
                "demo_book",
                {"provider": "gemini", "max_cost": 3.5},
            )
            self.assertIn("--max-cost", cmd_tr)
            self.assertEqual(cmd_tr[cmd_tr.index("--max-cost") + 1], "3.5")

            cmd_fac = jm._build_command(
                "factory",
                "demo_book",
                {"provider": "gemini", "max_cost": 4.25},
            )
            self.assertIn("--max-cost", cmd_fac)
            self.assertEqual(cmd_fac[cmd_fac.index("--max-cost") + 1], "4.25")

    def test_factory_marks_budget_paused_when_pass2_hits_max_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_workspace(root)
            work_dir = root / "work"
            book_work = work_dir / "demo_book"
            translated_json = book_work / "translated.json"
            translated_md = book_work / "translated.md"

            coord = factory_mod.FactoryCoordinator(
                catalog=[
                    {
                        "slug": "demo_book",
                        "zh_title": "问道长生",
                        "en_title": "Seeking Immortality",
                        "author": "墨羽",
                        "genre": "Xianxia",
                    }
                ],
                inbox_dir=root / "raw" / "_inbox",
                raw_dir=root / "raw",
                work_dir=work_dir,
                library_dir=root / "library",
                state_file=work_dir / "factory_state.json",
                budget_cap=95.0,
                max_pass2_workers=1,
                pass2_provider="gemini",
                max_cost=0.005,
            )

            def _fake_run_stage(cmd, log_path, stage_name):
                self.assertIn("--max-cost", cmd)
                translated_json.write_text(
                    json.dumps(
                        {
                            "metadata": {
                                "budget_paused": True,
                                "max_cost_usd": 0.005,
                                "estimated_cost_usd": 0.006,
                                "tokens": {"input": 2000, "output": 1200, "thought": 0},
                                "qa_summary": {"passed_first_try": 1, "auto_healed": 0, "flagged": 0},
                            },
                            "chapters": [
                                {
                                    "index": 1,
                                    "english_word_count": 10,
                                    "qa_status": "passed_first_try",
                                    "qa_issues": [],
                                    "translation": "## Chapter 1\n\nPaused cleanly.",
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                translated_md.write_text("## Chapter 1\n\nPaused cleanly.\n", encoding="utf-8")
                return 0, "Estimated cost: $0.0060 USD\n"

            book_obj = {
                "slug": "demo_book",
                "raw_txt": root / "raw" / "demo_book" / "demo_book.txt",
                "meta": {
                    "slug": "demo_book",
                    "zh_title": "问道长生",
                    "en_title": "Seeking Immortality",
                    "author": "墨羽",
                    "genre": "Xianxia",
                },
            }
            coord.ensure_book_record(book_obj["meta"])
            with mock.patch.object(factory_mod, "run_stage_subprocess", side_effect=_fake_run_stage):
                coord.run_pass2_audit_report(book_obj)

            rec = coord.state["books"]["demo_book"]
            self.assertEqual(rec["status"], "BUDGET_PAUSED")
            self.assertNotIn("PASS2", rec["stages_completed"])
            self.assertFalse((root / "library" / "demo_book.epub").exists())


if __name__ == "__main__":
    unittest.main()
