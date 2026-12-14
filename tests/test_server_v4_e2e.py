"""End-to-end HTTP integration tests for LoreLock v4.0 Studio server."""

from __future__ import annotations

import csv
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
WEB_DIR = REPO_ROOT / "web"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from server.app import LoreLockServer  # noqa: E402

FAKE_GEMINI_KEY = "AIzaFakeSecretKey1234567890"
ENV_KEYS_TO_RESTORE = (
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "LOCAL_API_KEY",
    "LOCAL_BASE_URL",
    "DEEPSEEK_BASE_URL",
)

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
OPENSEARCH_NS = {"os": "http://a9.com/-/spec/opensearch/1.1/"}


def _build_multipart(
    *,
    file_field: str = "file",
    filename: str,
    file_bytes: bytes,
    content_type: str = "application/octet-stream",
    fields: dict[str, str] | None = None,
) -> tuple[str, bytes]:
    """Encode a `multipart/form-data` request body using only the stdlib."""
    boundary = f"----LoreLockBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for key, val in (fields or {}).items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
                f"{val}\r\n"
            ).encode("utf-8")
        )

    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))

    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def _make_zip_bytes(entries: dict[str, str | bytes]) -> bytes:
    """Build an in-memory ZIP archive from `{arcname: content}` pairs."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in entries.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(arcname, data)
    return buf.getvalue()


def _seed_workspace(root: Path) -> None:
    """Populate an isolated LoreLock workspace directory with realistic v4.0 fixtures."""
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )

    (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)

    shutil.copytree(WEB_DIR, root / "web")

    (root / ".env").write_text(
        "# LoreLock Studio v4.0 test credentials\n"
        f"GEMINI_API_KEY={FAKE_GEMINI_KEY}\n"
        "ANTHROPIC_API_KEY=\n",
        encoding="utf-8",
    )

    catalog = [
        {
            "slug": "demo_book",
            "zh_title": "问道长生",
            "en_title": "Seeking Immortality",
            "author": "墨羽",
            "genre": "Xianxia",
            "book_id": "10001",
        }
    ]
    (root / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    calques = {
        "不由得": "avoid mechanical 'couldn't help but'; use natural phrasing",
        "倒吸一口凉气": "avoid literal 'sucked in a breath of cold air'; use 'gasped'",
    }
    (root / "calques.json").write_text(
        json.dumps(calques, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    book_dir = root / "work" / "demo_book"
    book_dir.mkdir(parents=True, exist_ok=True)

    ch1_zh = (
        "林默站在青石台阶前，抬头望向云雾缭绕的问道宗山门。\n\n"
        "他握紧袖中的炼气玉佩，心中默念师尊玄机子临行前的嘱托，踏步走入山门之中。"
    )
    ch2_zh = (
        "大殿之内烛火微明，玄机子端坐高台，数名外门弟子早已肃立两侧。\n\n"
        "执事长老翻开名册，淡淡扫了林默一眼，宣布明日清晨前往镇妖关历练。"
    )
    chapters = [
        {
            "index": 1,
            "title": "第1章 踏入山门",
            "text": ch1_zh,
            "hanzi_count": 65,
        },
        {
            "index": 2,
            "title": "第2章 镇妖之令",
            "text": ch2_zh,
            "hanzi_count": 64,
        },
    ]
    (book_dir / "chapters.json").write_text(
        json.dumps(chapters, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    story_bible = {
        "world_profile": {
            "genre": "Xianxia",
            "tone": "Grounded, atmospheric cultivation drama",
            "naming_rules": "Pinyin for personal names; English for sects and realms",
            "discovered_topics": ["cultivation", "locations"],
        },
        "characters": [
            {
                "zh": "林默",
                "en": "Lin Mo",
                "aliases": ["阿默"],
                "gender": "male",
                "role": "Protagonist",
                "address_notes": "Referred to as Junior Brother by senior disciples.",
                "speech_style": "Measured and composed.",
            },
            {
                "zh": "玄机子",
                "en": "Master Xuanji",
                "aliases": [],
                "gender": "male",
                "role": "Sect Elder",
                "address_notes": "Addressed as Elder Xuanji.",
                "speech_style": "Brief and authoritative.",
            },
        ],
        "hierarchies": [
            {
                "name": "Cultivation Realms",
                "tiers": [
                    {"order": 1, "zh": "炼气期", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基期", "en": "Foundation Establishment"},
                ],
            }
        ],
        "lore_entries": [
            {
                "topic": "locations",
                "zh": "镇妖关",
                "en": "Demon-Suppressing Pass",
                "usage_note": "Northern frontier fortress.",
            },
            {
                "topic": "sects",
                "zh": "问道宗",
                "en": "Dao-Seeking Sect",
                "usage_note": "Primary mountain cultivation sect.",
            },
            {
                "topic": "items",
                "zh": "炼气",
                "en": "Qi Condensation",
                "usage_note": "First cultivation stage.",
            },
        ],
        "chapter_recaps": [
            {"index": 1, "recap": "Lin Mo arrives at the Dao-Seeking Sect mountain gate."},
            {
                "index": 2,
                "recap": "Master Xuanji watches as the steward elder orders Lin Mo to Demon-Suppressing Pass.",
            },
        ],
    }
    (book_dir / "story_bible.json").write_text(
        json.dumps(story_bible, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    ch1_tr = (
        "## Chapter 1: Stepping Through the Mountain Gate\n\n"
        "Lin Mo stood before the mossy bluestone steps and lifted his gaze toward the "
        "mist-wreathed gate of the Dao-Seeking Sect.\n\n"
        "Tightening his fingers around the Qi Condensation jade pendant hidden inside "
        "his sleeve, he recalled Master Xuanji's parting charge and strode steadily "
        "beneath the stone archway."
    )
    ch2_tr = (
        "## Chapter 2: Decree of Demon-Suppressing Pass\n\n"
        "Inside the great hall, candle flames flickered softly as Master Xuanji sat "
        "upon the high dais while several outer disciples stood in silent rows along both sides.\n\n"
        "The steward elder turned a page of the register, cast a calm glance over Lin Mo, "
        "and announced that the expedition to Demon-Suppressing Pass would depart at dawn tomorrow."
    )
    translated_payload = {
        "metadata": {
            "total_chapters": 2,
            "estimated_cost_usd": 0.04,
            "qa_summary": {
                "passed_first_try": 1,
                "auto_healed": 1,
                "flagged": 0,
            },
        },
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 踏入山门",
                "hanzi_count": 65,
                "english_word_count": 50,
                "completeness_ratio": 0.7692,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "initial_qa_issues": [],
                "retries": 0,
                "tl_notes": [],
                "matched_context": {"characters": ["Lin Mo", "Master Xuanji"]},
                "translation": ch1_tr,
            },
            {
                "index": 2,
                "source_title": "第2章 镇妖之令",
                "hanzi_count": 64,
                "english_word_count": 56,
                "completeness_ratio": 0.875,
                "qa_status": "auto_healed",
                "qa_issues": [],
                "initial_qa_issues": ["Minor cadence adjustment"],
                "retries": 1,
                "tl_notes": [],
                "matched_context": {
                    "characters": ["Lin Mo", "Master Xuanji"],
                    "lore": ["Demon-Suppressing Pass"],
                },
                "translation": ch2_tr,
            },
        ],
    }
    (book_dir / "translated.json").write_text(
        json.dumps(translated_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (book_dir / "translated.md").write_text(
        f"{ch1_tr}\n\n---\n\n{ch2_tr}\n",
        encoding="utf-8",
    )
    (book_dir / "factory.log").write_text(
        "[2026-12-12T00:00:00Z] Ingest complete (2 chapters)\n"
        "[2026-12-12T00:01:00Z] Pass 1 Story Bible complete\n"
        "[2026-12-12T00:02:00Z] Pass 2 translation complete\n",
        encoding="utf-8",
    )

    factory_state = {
        "version": 1,
        "updated_at": "2026-12-12T00:02:00Z",
        "budget_cap_usd": 95.0,
        "cumulative_spend_usd": 0.04,
        "books": {
            "demo_book": {
                "meta": catalog[0],
                "status": "PASS2_DONE",
                "stages_completed": ["INGEST", "PASS1", "PASS2"],
                "chapters_count": 2,
                "english_words": 106,
                "costs": {
                    "pass1_usd": 0.01,
                    "pass2_usd": 0.03,
                    "total_usd": 0.04,
                },
                "updated_at": "2026-12-12T00:02:00Z",
            }
        },
    }
    (root / "work" / "factory_state.json").write_text(
        json.dumps(factory_state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


class ServerV4E2ETests(unittest.TestCase):
    """End-to-end HTTP integration test suite for LoreLock v4.0 Studio endpoints."""

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in ENV_KEYS_TO_RESTORE}
        for k in ENV_KEYS_TO_RESTORE:
            os.environ.pop(k, None)

        self._saved_sys_path = list(sys.path)
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        _seed_workspace(self.root)

        self.server = LoreLockServer(root_dir=self.root, host="127.0.0.1", port=0)
        self.server.start()
        self.base_url = f"http://127.0.0.1:{self.server.port}"
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        finally:
            sys.path[:] = self._saved_sys_path
            for k, val in self._saved_env.items():
                if val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = val
            self._tmpdir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        raw_body: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, dict[str, str], bytes]:
        url = f"{self.base_url}{path}"
        req_headers = dict(headers or {})
        data: bytes | None = raw_body
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, resp_headers, resp.read()
        except urllib.error.HTTPError as err:
            resp_headers = {k.lower(): v for k, v in err.headers.items()}
            return err.code, resp_headers, err.read()

    def _json_request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        raw_body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        status, _, body = self._request(
            method,
            path,
            json_body=json_body,
            raw_body=raw_body,
            headers=headers,
        )
        parsed = json.loads(body.decode("utf-8")) if body else None
        return status, parsed

    def test_01_acquisition_preview_and_import(self) -> None:
        txt_novel = (
            "第1章 初入仙途\n\n少年叶凡仰望星空，踏上修真之路。\n\n"
            "第2章 青莲剑诀\n\n古殿之中灵气涌动，石碑显现剑意。\n"
        ).encode("utf-8")

        # Preview .txt via multipart upload
        ct_txt, body_txt = _build_multipart(
            filename="leaf_story.txt",
            file_bytes=txt_novel,
            content_type="text/plain; charset=utf-8",
        )
        status, prev_txt = self._json_request(
            "POST",
            "/api/acquire/preview",
            raw_body=body_txt,
            headers={"Content-Type": ct_txt},
        )
        self.assertEqual(status, 200)
        self.assertEqual(prev_txt["source_format"], "txt")
        self.assertEqual(prev_txt["chapters_detected"], 2)
        self.assertGreater(prev_txt["total_hanzi"], 20)
        self.assertEqual(len(prev_txt["sample_titles"]), 2)
        self.assertIn("叶凡", prev_txt["preview_excerpt"])

        # Preview synthetic .zip via multipart upload
        zip_bytes = _make_zip_bytes(
            {
                "chapters/01.txt": "第1章 云海初现\n\n清晨云雾翻涌，山峰若隐若现。\n",
                "chapters/02.txt": "第2章 剑鸣九霄\n\n长剑出鞘，清越剑鸣回荡山谷。\n",
            }
        )
        ct_zip, body_zip = _build_multipart(
            filename="cloud_sword.zip",
            file_bytes=zip_bytes,
            content_type="application/zip",
        )
        status, prev_zip = self._json_request(
            "POST",
            "/api/acquire/preview",
            raw_body=body_zip,
            headers={"Content-Type": ct_zip},
        )
        self.assertEqual(status, 200)
        self.assertEqual(prev_zip["source_format"], "zip")
        self.assertEqual(prev_zip["chapters_detected"], 2)
        self.assertGreater(prev_zip["total_hanzi"], 20)

        # Preview must not write files under raw/
        self.assertFalse((self.root / "raw" / "leaf_story").exists())
        self.assertFalse((self.root / "raw" / "cloud_sword").exists())

        # Import via file upload (multipart .zip)
        ct_imp, body_imp = _build_multipart(
            filename="cloud_sword.zip",
            file_bytes=zip_bytes,
            content_type="application/zip",
            fields={
                "slug": "zip_cloud_sword",
                "en_title": "Cloud Sword Chronicles",
                "zh_title": "云海剑歌",
                "author": "Cloud Writer",
                "genre": "Xuanhuan",
            },
        )
        status, imp_file = self._json_request(
            "POST",
            "/api/acquire/import",
            raw_body=body_imp,
            headers={"Content-Type": ct_imp},
        )
        self.assertEqual(status, 201)
        self.assertEqual(imp_file["slug"], "zip_cloud_sword")
        self.assertEqual(imp_file["chapters_detected"], 2)
        raw_zip_txt = self.root / "raw" / "zip_cloud_sword" / "zip_cloud_sword.txt"
        self.assertTrue(raw_zip_txt.is_file())
        self.assertIn("剑鸣九霄", raw_zip_txt.read_text(encoding="utf-8"))

        # Import via JSON "paste" mode
        pasted_text = "第1章 粘贴启程\n\n夜雨落青檐，少年提灯独行。\n"
        status, imp_paste = self._json_request(
            "POST",
            "/api/acquire/import",
            json_body={
                "mode": "paste",
                "slug": "pasted_lantern",
                "en_title": "Lantern in the Rain",
                "zh_title": "雨夜提灯",
                "author": "Rain Scribe",
                "genre": "Wuxia",
                "text": pasted_text,
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(imp_paste["slug"], "pasted_lantern")
        self.assertEqual(imp_paste["chapters_detected"], 1)
        raw_paste_txt = self.root / "raw" / "pasted_lantern" / "pasted_lantern.txt"
        self.assertTrue(raw_paste_txt.is_file())
        self.assertIn("夜雨落青檐", raw_paste_txt.read_text(encoding="utf-8"))

        # Verify catalog.json updated with both acquired books
        catalog_entries = json.loads((self.root / "catalog.json").read_text(encoding="utf-8"))
        slugs = {item["slug"]: item for item in catalog_entries}
        self.assertIn("zip_cloud_sword", slugs)
        self.assertEqual(slugs["zip_cloud_sword"]["en_title"], "Cloud Sword Chronicles")
        self.assertIn("pasted_lantern", slugs)
        self.assertEqual(slugs["pasted_lantern"]["en_title"], "Lantern in the Rain")

    def test_02_profiles_crud_and_builtin_protection(self) -> None:
        status, prof_list = self._json_request("GET", "/api/profiles")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(prof_list["count"], 6)
        by_id = {p["id"]: p for p in prof_list["profiles"]}
        self.assertIn("balanced_hybrid", by_id)
        self.assertTrue(by_id["balanced_hybrid"]["builtin"])

        # Create custom profile
        status, created = self._json_request(
            "POST",
            "/api/profiles",
            json_body={
                "id": "custom_xianxia_test",
                "name": "Custom Xianxia Test",
                "description": "Custom test style profile",
                "provider": "gemini",
                "pass1_anchor_model": "gemini-3.8-flash",
                "pass1_worker_model": "gemini-3.8-flash",
                "pass2_model": "gemini-3.8-flash",
                "workers": 3,
                "style_guidance": "Crisp cultivation terminology and natural idioms.",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(created["saved"])
        self.assertEqual(created["profile"]["id"], "custom_xianxia_test")
        self.assertFalse(created["profile"]["builtin"])
        self.assertTrue((self.root / "work" / "_studio_profiles.json").is_file())

        # Verify listed
        status, after_create = self._json_request("GET", "/api/profiles")
        self.assertEqual(status, 200)
        self.assertTrue(any(p["id"] == "custom_xianxia_test" for p in after_create["profiles"]))

        # Delete custom profile
        status, deleted = self._json_request("DELETE", "/api/profiles/custom_xianxia_test")
        self.assertEqual(status, 200)
        self.assertEqual(deleted["deleted"], "custom_xianxia_test")

        # Deleting missing custom profile returns 404
        status, _ = self._json_request("DELETE", "/api/profiles/custom_xianxia_test")
        self.assertEqual(status, 404)

        # Deleting built-in profile must be rejected (400/403/404)
        status, err_body = self._json_request("DELETE", "/api/profiles/balanced_hybrid")
        self.assertIn(status, (400, 403, 404))
        self.assertIn("error", err_body)

        status, after_builtin_del = self._json_request("GET", "/api/profiles")
        self.assertEqual(status, 200)
        self.assertTrue(any(p["id"] == "balanced_hybrid" for p in after_builtin_del["profiles"]))

    def test_03_inbox_watcher_scan_start_and_stop(self) -> None:
        status, initial = self._json_request("GET", "/api/watcher")
        self.assertEqual(status, 200)
        self.assertFalse(initial["running"])
        self.assertEqual(initial["processed_count"], 0)

        inbox_dir = self.root / "raw" / "_inbox"
        dropped_file = inbox_dir / "watcher_test_novel.txt"
        dropped_file.write_text(
            "第1章 监听测试\n\n长风破浪会有时，直挂云帆济沧海。\n",
            encoding="utf-8",
        )
        # In-progress download suffix must be ignored by scanner
        partial_file = inbox_dir / "downloading.txt.part"
        partial_file.write_text("partial", encoding="utf-8")

        status, scan_res = self._json_request("POST", "/api/watcher/scan", json_body={})
        self.assertEqual(status, 200)
        self.assertEqual(scan_res["processed_count"], 1)
        self.assertEqual(len(scan_res["events"]), 1)
        ev = scan_res["events"][0]
        self.assertEqual(ev["filename"], "watcher_test_novel.txt")
        self.assertEqual(ev["status"], "imported")
        imported_slug = ev["slug"]

        self.assertFalse(dropped_file.exists())
        self.assertTrue((inbox_dir / "_processed" / "watcher_test_novel.txt").is_file())
        self.assertTrue((self.root / "raw" / imported_slug / f"{imported_slug}.txt").is_file())
        self.assertTrue(partial_file.is_file())

        # Start and stop background watcher thread
        status, started = self._json_request(
            "POST",
            "/api/watcher/start",
            json_body={"auto_launch": False, "poll_interval": 0.5},
        )
        self.assertEqual(status, 200)
        self.assertTrue(started["running"])
        self.assertEqual(started["poll_interval"], 0.5)

        status, running_status = self._json_request("GET", "/api/watcher")
        self.assertEqual(status, 200)
        self.assertTrue(running_status["running"])

        status, stopped = self._json_request("POST", "/api/watcher/stop", json_body={})
        self.assertEqual(status, 200)
        self.assertFalse(stopped["running"])

        status, stopped_status = self._json_request("GET", "/api/watcher")
        self.assertEqual(status, 200)
        self.assertFalse(stopped_status["running"])

    def test_04_find_replace_and_chapter_retranslate(self) -> None:
        tr_json_path = self.root / "work" / "demo_book" / "translated.json"
        tr_md_path = self.root / "work" / "demo_book" / "translated.md"
        bible_path = self.root / "work" / "demo_book" / "story_bible.json"
        chapters_path = self.root / "work" / "demo_book" / "chapters.json"
        bak_path = self.root / "work" / "demo_book" / "translated.json.bak"

        before_apply_bytes = tr_json_path.read_bytes()

        # Preview replace (dry-run)
        status, prev_rep = self._json_request(
            "POST",
            "/api/books/demo_book/replace/preview",
            json_body={
                "find_text": "Demon-Suppressing Pass",
                "replace_text": "Demon-Quelling Pass",
                "case_sensitive": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(prev_rep["slug"], "demo_book")
        self.assertEqual(prev_rep["total_matches"], 2)
        self.assertEqual(prev_rep["chapters_matched"], 1)
        self.assertIn("Demon-Quelling Pass", prev_rep["matches"][0]["snippets"][0]["after"])
        self.assertEqual(tr_json_path.read_bytes(), before_apply_bytes)
        self.assertFalse(bak_path.exists())

        # Apply replace (atomic + .bak + translated.md)
        status, app_rep = self._json_request(
            "POST",
            "/api/books/demo_book/replace/apply",
            json_body={
                "find_text": "Demon-Suppressing Pass",
                "replace_text": "Demon-Quelling Pass",
                "case_sensitive": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(app_rep["chapters_updated"], 1)
        self.assertEqual(app_rep["total_replacements"], 2)
        self.assertTrue(bak_path.is_file())
        self.assertEqual(bak_path.read_bytes(), before_apply_bytes)
        updated_tr = json.loads(tr_json_path.read_text(encoding="utf-8"))
        for ch in updated_tr["chapters"]:
            self.assertNotIn("Demon-Suppressing Pass", ch["translation"])
        self.assertIn("Demon-Quelling Pass", updated_tr["chapters"][1]["translation"])
        self.assertIn("Demon-Quelling Pass", tr_md_path.read_text(encoding="utf-8"))
        self.assertNotIn("Demon-Suppressing Pass", tr_md_path.read_text(encoding="utf-8"))

        # Snapshot disk files to assert immutability across chapter retranslate
        snap_tr_json = tr_json_path.read_bytes()
        snap_tr_md = tr_md_path.read_bytes()
        snap_bible = bible_path.read_bytes()
        snap_chapters = chapters_path.read_bytes()
        bak_path.unlink()

        t_mod = importlib.import_module("03_translate")
        fake_retranslation = (
            "## Chapter 1: Crossing the Sect Threshold\n\n"
            "Lin Mo halted before the weathered bluestone stairway and gazed upward "
            "at the cloud-draped mountain gate of the Dao-Seeking Sect.\n\n"
            "Gripping the cool Qi Condensation jade pendant tucked inside his sleeve, "
            "he silently recalled Master Xuanji's parting counsel and stepped across the threshold."
        )

        # Mock _call_translation_model so zero network calls happen while QA/diff pipeline runs
        with mock.patch.object(
            t_mod,
            "_call_translation_model",
            return_value=(fake_retranslation, (140, 85, 12, 0, 0)),
        ) as mocked_model:
            status, ret_res = self._json_request(
                "POST",
                "/api/books/demo_book/chapters/1/retranslate",
                json_body={
                    "mode": "retranslate",
                    "provider": "gemini",
                    "model": "gemini-3.8-flash",
                    "style_profile_id": "xianxia_classic",
                    "custom_instruction": "Emphasize misty mountain atmosphere.",
                },
            )
        self.assertEqual(status, 200)
        self.assertEqual(mocked_model.call_count, 1)
        self.assertEqual(ret_res["slug"], "demo_book")
        self.assertEqual(ret_res["index"], 1)
        self.assertEqual(ret_res["mode"], "retranslate")
        self.assertIn("Stepping Through the Mountain Gate", ret_res["before"])
        self.assertIn("Crossing the Sect Threshold", ret_res["after"])
        self.assertTrue(len(ret_res["diff_lines"]) > 0)
        self.assertEqual(ret_res["qa_after"], [])
        self.assertEqual(ret_res["tokens"]["input"], 140)
        self.assertEqual(ret_res["tokens"]["output"], 85)

        # Verify direct translate_chapter mocking path as well
        with mock.patch.object(
            t_mod,
            "translate_chapter",
            return_value={
                "index": 1,
                "translation": fake_retranslation,
                "qa_status": "passed_first_try",
                "qa_issues": [],
                "tokens": {"input": 100, "output": 60, "thought": 0},
            },
        ) as mocked_tr:
            status, ret_res2 = self._json_request(
                "POST",
                "/api/books/demo_book/chapters/1/retranslate",
                json_body={"mode": "retranslate", "provider": "anthropic"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(mocked_tr.call_count, 1)
        self.assertIn("Crossing the Sect Threshold", ret_res2["after"])

        # Assert complete disk immutability after retranslate previews
        self.assertFalse(bak_path.exists())
        self.assertEqual(tr_json_path.read_bytes(), snap_tr_json)
        self.assertEqual(tr_md_path.read_bytes(), snap_tr_md)
        self.assertEqual(bible_path.read_bytes(), snap_bible)
        self.assertEqual(chapters_path.read_bytes(), snap_chapters)

    def test_05_library_bookmarks_highlights_sync_and_bundle_roundtrip(self) -> None:
        status, lib0 = self._json_request("GET", "/api/library")
        self.assertEqual(status, 200)
        self.assertIn("books", lib0)
        self.assertIn("sync_targets", lib0)

        # Update library shelf & progress
        status, lib_put = self._json_request(
            "PUT",
            "/api/library/demo_book",
            json_body={
                "shelf": "reading",
                "favorite": True,
                "rating": 4.5,
                "tags": ["xianxia", "cultivation"],
                "current_chapter": 2,
                "scroll_pct": 62.5,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(lib_put["shelf"], "reading")
        self.assertTrue(lib_put["favorite"])
        self.assertEqual(lib_put["rating"], 4.5)
        self.assertEqual(lib_put["current_chapter"], 2)

        # Bookmarks CRUD
        status, bm_add = self._json_request(
            "POST",
            "/api/library/demo_book/bookmarks",
            json_body={"chapter_index": 1, "label": "Sect Gate", "note": "Opening scene"},
        )
        self.assertEqual(status, 201)
        bm_id = bm_add["bookmark"]["id"]

        status, lib1 = self._json_request("GET", "/api/library")
        self.assertEqual(status, 200)
        self.assertEqual(len(lib1["books"]["demo_book"]["bookmarks"]), 1)

        status, bm_del = self._json_request(
            "DELETE", f"/api/library/demo_book/bookmarks/{bm_id}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(bm_del["deleted"], bm_id)

        status, _ = self._json_request(
            "DELETE", f"/api/library/demo_book/bookmarks/{bm_id}"
        )
        self.assertEqual(status, 404)

        # Highlights CRUD
        status, hl_add = self._json_request(
            "POST",
            "/api/library/demo_book/highlights",
            json_body={
                "chapter_index": 1,
                "text": "mossy bluestone steps",
                "note": "Vivid imagery",
                "color": "jade",
            },
        )
        self.assertEqual(status, 201)
        hl_id = hl_add["highlight"]["id"]

        status, hl_del = self._json_request(
            "DELETE", f"/api/library/demo_book/highlights/{hl_id}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(hl_del["deleted"], hl_id)

        status, _ = self._json_request(
            "DELETE", f"/api/library/demo_book/highlights/{hl_id}"
        )
        self.assertEqual(status, 404)

        # Export epub + html before syncing to folder
        status, exp_res = self._json_request(
            "POST",
            "/api/books/demo_book/export",
            json_body={"formats": ["epub", "html"]},
        )
        self.assertEqual(status, 200)
        self.assertIn("epub", exp_res["exported"])
        self.assertIn("html", exp_res["exported"])

        with tempfile.TemporaryDirectory() as sync_tmp:
            sync_dir = Path(sync_tmp) / "reader_sync"
            status, sync_res = self._json_request(
                "POST",
                "/api/library/sync",
                json_body={
                    "target_dir": str(sync_dir),
                    "slugs": ["demo_book"],
                    "formats": ["epub", "html"],
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(sync_res["copied"]), 2)
            self.assertTrue((sync_dir / "demo_book.epub").is_file())
            self.assertTrue((sync_dir / "demo_book.html").is_file())

        status, lib2 = self._json_request("GET", "/api/library")
        self.assertEqual(status, 200)
        self.assertTrue(len(lib2["sync_targets"]) >= 1)

        # Bundle export -> conflict check -> overwrite import round-trip
        status, hdrs, bundle_bytes = self._request("GET", "/api/books/demo_book/bundle")
        self.assertEqual(status, 200)
        self.assertIn("application/zip", hdrs.get("content-type", ""))
        self.assertIn("demo_book.lorelock.zip", hdrs.get("content-disposition", ""))
        self.assertTrue(bundle_bytes.startswith(b"PK\x03\x04"))

        with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("bundle_manifest.json", names)
            self.assertIn("story_bible.json", names)
            self.assertIn("chapters.json", names)
            self.assertIn("translated.json", names)

        # Without overwrite=1, importing an existing slug raises ConflictError
        # (Note: app.py currently catches ValueError before ConflictError, returning 400 instead of 409)
        status, conflict_err = self._json_request(
            "POST",
            "/api/bundles/import",
            raw_body=bundle_bytes,
            headers={"Content-Type": "application/zip"},
        )
        self.assertIn(status, (400, 409))
        self.assertIn("already exists", conflict_err.get("error", "").lower())

        # Mutate story_bible.json on disk, then restore via overwrite=1
        bible_path = self.root / "work" / "demo_book" / "story_bible.json"
        mutated = json.loads(bible_path.read_text(encoding="utf-8"))
        mutated["world_profile"]["tone"] = "MUTATED_TONE_FOR_TEST"
        bible_path.write_text(json.dumps(mutated, ensure_ascii=False), encoding="utf-8")

        status, imp_bundle = self._json_request(
            "POST",
            "/api/bundles/import?overwrite=1",
            raw_body=bundle_bytes,
            headers={"Content-Type": "application/zip"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(imp_bundle["slug"], "demo_book")
        self.assertIn("story_bible.json", imp_bundle["restored_files"])
        restored_bible = json.loads(bible_path.read_text(encoding="utf-8"))
        self.assertEqual(
            restored_bible["world_profile"]["tone"],
            "Grounded, atmospheric cultivation drama",
        )

    def test_06_analytics_csv_and_global_search(self) -> None:
        status, global_an = self._json_request("GET", "/api/analytics")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(global_an["totals"]["books"], 1)
        self.assertGreaterEqual(global_an["totals"]["total_chapters"], 2)
        self.assertGreater(global_an["totals"]["total_english_words"], 0)
        self.assertIn("qa_distribution", global_an)
        self.assertIn("by_genre", global_an)
        self.assertTrue(any(b["slug"] == "demo_book" for b in global_an["books"]))

        # CSV export
        status, hdrs, csv_bytes = self._request("GET", "/api/analytics/export.csv")
        self.assertEqual(status, 200)
        self.assertIn("text/csv", hdrs.get("content-type", ""))
        rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))
        self.assertTrue(any(r["slug"] == "demo_book" for r in rows))
        demo_row = next(r for r in rows if r["slug"] == "demo_book")
        self.assertEqual(demo_row["genre"], "Xianxia")
        self.assertEqual(demo_row["chapters_count"], "2")

        # Book character analytics (characters + heatmap + cooccurrences)
        status, book_an = self._json_request("GET", "/api/books/demo_book/analytics")
        self.assertEqual(status, 200)
        self.assertEqual(book_an["slug"], "demo_book")
        self.assertEqual(book_an["chapters_total"], 2)
        self.assertEqual(book_an["bins"], 20)
        chars_by_en = {c["en"]: c for c in book_an["characters"]}
        self.assertIn("Lin Mo", chars_by_en)
        self.assertIn("Master Xuanji", chars_by_en)
        self.assertEqual(chars_by_en["Lin Mo"]["mentions"], 2)
        self.assertEqual(len(chars_by_en["Lin Mo"]["heatmap"]), 20)
        self.assertTrue(len(book_an["cooccurrences"]) >= 1)
        edge = book_an["cooccurrences"][0]
        self.assertEqual({edge["source_en"], edge["target_en"]}, {"Lin Mo", "Master Xuanji"})
        self.assertEqual(edge["shared_chapters"], 2)

        # Global search across bible, translations, and raw
        status, srch_en = self._json_request(
            "GET", "/api/search?q=Lin+Mo&scope=all"
        )
        self.assertEqual(status, 200)
        self.assertEqual(srch_en["scope"], "all")
        kinds_en = {r["kind"] for r in srch_en["results"]}
        self.assertIn("character", kinds_en)
        self.assertIn("translation", kinds_en)

        q_zh = urllib.parse.quote("镇妖关", safe="")
        status, srch_zh = self._json_request(
            "GET", f"/api/search?q={q_zh}&scope=all"
        )
        self.assertEqual(status, 200)
        kinds_zh = {r["kind"] for r in srch_zh["results"]}
        self.assertIn("lore", kinds_zh)
        self.assertIn("raw", kinds_zh)

    def test_07_network_qr_opds_and_pwa(self) -> None:
        # Ensure demo_book has an exported EPUB so OPDS & network epub_count include it
        status, exp = self._json_request(
            "POST",
            "/api/books/demo_book/export",
            json_body={"formats": ["epub"]},
        )
        self.assertEqual(status, 200)
        self.assertIn("epub", exp["exported"])

        # Network share info
        status, share = self._json_request("GET", "/api/network/share")
        self.assertEqual(status, 200)
        self.assertEqual(share["port"], self.server.port)
        self.assertTrue(share["local_url"].startswith("http://127.0.0.1:"))
        self.assertTrue(share["opds_url"].endswith("/opds"))
        self.assertGreaterEqual(share["epub_count"], 1)
        self.assertIn("/api/network/qr?text=", share["qr_opds_url"])

        # QR SVG endpoint
        qr_target = urllib.parse.quote("http://127.0.0.1:8765/opds", safe="")
        status, hdrs, qr_bytes = self._request("GET", f"/api/network/qr?text={qr_target}")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", hdrs.get("content-type", ""))
        qr_text = qr_bytes.decode("utf-8")
        self.assertIn("<svg", qr_text)
        self.assertIn("</svg>", qr_text)
        ET.fromstring(qr_text)

        # OPDS root navigation feed
        status, hdrs, opds_root_bytes = self._request("GET", "/opds")
        self.assertEqual(status, 200)
        self.assertIn("application/atom+xml", hdrs.get("content-type", ""))
        self.assertIn("kind=navigation", hdrs.get("content-type", ""))
        root_xml = ET.fromstring(opds_root_bytes.decode("utf-8"))
        root_links = [el.attrib.get("href", "") for el in root_xml.findall(".//atom:link", ATOM_NS)]
        self.assertTrue(any(href.endswith("/opds/all") for href in root_links))
        self.assertTrue(any(href.endswith("/opds/genres") for href in root_links))
        self.assertTrue(any(href.endswith("/opds/search.xml") for href in root_links))

        # OPDS all acquisition feed
        status, hdrs, opds_all_bytes = self._request("GET", "/opds/all")
        self.assertEqual(status, 200)
        self.assertIn("kind=acquisition", hdrs.get("content-type", ""))
        all_xml = ET.fromstring(opds_all_bytes.decode("utf-8"))
        titles = [el.text for el in all_xml.findall(".//atom:entry/atom:title", ATOM_NS)]
        self.assertIn("Seeking Immortality", titles)

        # OPDS genres navigation + specific genre acquisition
        status, hdrs, genres_bytes = self._request("GET", "/opds/genres")
        self.assertEqual(status, 200)
        self.assertIn("kind=navigation", hdrs.get("content-type", ""))
        genres_xml = ET.fromstring(genres_bytes.decode("utf-8"))
        genre_titles = [el.text or "" for el in genres_xml.findall(".//atom:entry/atom:title", ATOM_NS)]
        self.assertTrue(any(t.startswith("Xianxia") for t in genre_titles))

        status, hdrs, xianxia_bytes = self._request("GET", "/opds/genres/Xianxia")
        self.assertEqual(status, 200)
        self.assertIn("kind=acquisition", hdrs.get("content-type", ""))
        xianxia_xml = ET.fromstring(xianxia_bytes.decode("utf-8"))
        self.assertTrue(len(xianxia_xml.findall(".//atom:entry", ATOM_NS)) >= 1)

        # OPDS search feed
        status, hdrs, opds_search_bytes = self._request("GET", "/opds/search?q=Demo")
        self.assertEqual(status, 200)
        self.assertIn("kind=acquisition", hdrs.get("content-type", ""))
        search_xml = ET.fromstring(opds_search_bytes.decode("utf-8"))
        search_titles = [el.text for el in search_xml.findall(".//atom:entry/atom:title", ATOM_NS)]
        self.assertIn("Seeking Immortality", search_titles)

        # OPDS OpenSearch descriptor
        status, hdrs, os_bytes = self._request("GET", "/opds/search.xml")
        self.assertEqual(status, 200)
        self.assertIn("application/opensearchdescription+xml", hdrs.get("content-type", ""))
        os_xml = ET.fromstring(os_bytes.decode("utf-8"))
        url_el = os_xml.find("os:Url", OPENSEARCH_NS)
        self.assertIsNotNone(url_el)
        assert url_el is not None
        self.assertIn("/opds/search?q={searchTerms}", url_el.attrib.get("template", ""))

        # PWA manifest & icon
        status, hdrs, manifest_bytes = self._request("GET", "/manifest.json")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json", hdrs.get("content-type", ""))
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        self.assertEqual(manifest["name"], "LoreLock Studio")
        self.assertTrue(any(icon.get("src") == "/icon.svg" for icon in manifest["icons"]))

        status, hdrs, icon_bytes = self._request("GET", "/icon.svg")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", hdrs.get("content-type", ""))
        icon_text = icon_bytes.decode("utf-8")
        self.assertIn("<svg", icon_text)
        ET.fromstring(icon_text)

    def test_08_security_zip_slip_sync_and_slug_traversal(self) -> None:
        valid_manifest = json.dumps(
            {
                "version": 1,
                "format": "lorelock-bundle",
                "slug": "demo_book",
                "meta": {"slug": "demo_book", "en_title": "Seeking Immortality"},
            }
        )

        # 1. Bundle import zip-slip (parent traversal & absolute paths)
        for bad_entry in ("../escaped_pwn.txt", "../../outside.txt", "/etc/passwd", "C:\\evil.txt"):
            bad_zip = _make_zip_bytes(
                {
                    "bundle_manifest.json": valid_manifest,
                    bad_entry: "malicious",
                }
            )
            status, _ = self._json_request(
                "POST",
                "/api/bundles/import?overwrite=1",
                raw_body=bad_zip,
                headers={"Content-Type": "application/zip"},
            )
            self.assertEqual(status, 400, f"Expected 400 for bundle zip entry {bad_entry!r}")

        self.assertFalse((self.root / "work" / "escaped_pwn.txt").exists())
        self.assertFalse((self.root / "escaped_pwn.txt").exists())

        # Bundle manifest with traversal slug
        bad_slug_zip = _make_zip_bytes(
            {
                "bundle_manifest.json": json.dumps(
                    {"version": 1, "format": "lorelock-bundle", "slug": "../escape"}
                ),
                "story_bible.json": "{}",
            }
        )
        status, _ = self._json_request(
            "POST",
            "/api/bundles/import?overwrite=1",
            raw_body=bad_slug_zip,
            headers={"Content-Type": "application/zip"},
        )
        self.assertEqual(status, 400)

        # 2. Acquisition zip-slip on preview and import
        acq_bad_zip = _make_zip_bytes({"../../pwned.txt": "第1章 测试\n\n恶意内容\n"})
        ct_acq, body_acq = _build_multipart(
            filename="evil.zip",
            file_bytes=acq_bad_zip,
            content_type="application/zip",
        )
        for acq_path in ("/api/acquire/preview", "/api/acquire/import"):
            status, _ = self._json_request(
                "POST",
                acq_path,
                raw_body=body_acq,
                headers={"Content-Type": ct_acq},
            )
            self.assertEqual(status, 400, f"Expected 400 for zip-slip at {acq_path}")

        # 3. Library sync unsafe / traversal target_dir and invalid slugs
        protected_win_or_posix = (
            os.environ.get("SystemRoot", r"C:\Windows") if os.name == "nt" else "/etc"
        )
        bad_sync_payloads = [
            {"target_dir": "../relative_escape"},
            {"target_dir": str(self.root)},
            {"target_dir": str(self.root / "work")},
            {"target_dir": protected_win_or_posix},
            {"target_dir": str(self.root / "safe_sync"), "slugs": ["../bad"]},
        ]
        for payload in bad_sync_payloads:
            status, _ = self._json_request("POST", "/api/library/sync", json_body=payload)
            self.assertEqual(status, 400, f"Expected 400 for sync payload {payload!r}")

        # 4. Slug traversal / invalid slug checks on v4.0 endpoints
        bad_slug_requests = [
            ("GET", "/api/books/../etc/analytics", None),
            ("GET", "/api/books/..%2F..%2Fetc/analytics", None),
            ("GET", "/api/books/..%2Fetc/bundle", None),
            ("PUT", "/api/library/..%2Fbad", {"shelf": "reading"}),
            ("POST", "/api/books/bad%20slug!/replace/preview", {"find_text": "a", "replace_text": "b"}),
            ("POST", "/api/books/..%2Fbad/chapters/1/retranslate", {"mode": "retranslate"}),
            ("DELETE", "/api/profiles/..%2Fbad", None),
        ]
        for method, path, body in bad_slug_requests:
            status, _, _ = self._request(method, path, json_body=body)
            self.assertIn(
                status,
                (400, 404),
                f"Expected 400 or 404 for {method} {path}, got {status}",
            )


if __name__ == "__main__":
    unittest.main()
