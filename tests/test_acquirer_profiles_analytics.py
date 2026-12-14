"""Unit tests for V4 Core Modules: acquirer, prompt_profiles, watcher, and analytics."""

from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import acquirer  # noqa: E402
import analytics  # noqa: E402
import prompt_profiles  # noqa: E402
from server.store import PathTraversalError  # noqa: E402
from server.watcher import InboxWatcher  # noqa: E402


def _make_minimal_epub_bytes(
    *,
    spine_order: tuple[str, str] = ("ch2", "ch1"),
    ch1_html: str = "<html><body><h1>第一章 灵气复苏</h1><p>林风睁开眼睛。</p></body></html>",
    ch2_html: str = "<html><body><h1>第二章 初入宗门</h1><p>青云宗山门巍峨。</p></body></html>",
    container_opf_path: str = "OEBPS/content.opf",
) -> bytes:
    """Build a synthetic minimal valid EPUB archive in memory."""
    buf = io.BytesIO()
    manifest_items = [
        '<item id="ch1" href="text/ch1.xhtml" media-type="application/xhtml+xml"/>',
        '<item id="ch2" href="text/ch2.xhtml" media-type="application/xhtml+xml"/>',
    ]
    spine_items = [f'<itemref idref="{item_id}"/>' for item_id in spine_order]
    opf_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        "<manifest>" + "".join(manifest_items) + "</manifest>"
        "<spine>" + "".join(spine_items) + "</spine>"
        "</package>"
    )
    container_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        f'<rootfile full-path="{container_opf_path}" '
        'media-type="application/oebps-package+xml"/>'
        "</rootfiles>"
        "</container>"
    )
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", container_xml.encode("utf-8"))
        zf.writestr("OEBPS/content.opf", opf_xml.encode("utf-8"))
        zf.writestr("OEBPS/text/ch1.xhtml", ch1_html.encode("utf-8"))
        zf.writestr("OEBPS/text/ch2.xhtml", ch2_html.encode("utf-8"))
    return buf.getvalue()


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    """Build an in-memory ZIP archive from `{arcname: raw_bytes}`."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, data in entries.items():
            zf.writestr(arcname, data)
    return buf.getvalue()


class TestAcquirer(unittest.TestCase):
    """Tests for multi-format extraction, preview, import, zip-slip rejection, and catalog registration."""

    def test_extract_and_preview_txt_and_md(self) -> None:
        txt_raw = (
            "第一章 启程\r\n"
            "少年林风背起长剑，踏出青云山。\r\n\r\n"
            "第二章 剑鸣\r\n"
            "剑光如雪，惊起林中飞鸟。\r\n"
        ).encode("utf-8")

        extracted_txt = acquirer.extract_source_text("demo.txt", txt_raw)
        self.assertEqual(extracted_txt["source_format"], "txt")
        self.assertEqual(extracted_txt["encoding"], "utf-8-sig")
        self.assertEqual(extracted_txt["chapters_detected"], 2)
        self.assertGreater(extracted_txt["total_hanzi"], 20)
        self.assertEqual(extracted_txt["sample_titles"], ["第一章 启程", "第二章 剑鸣"])
        self.assertNotIn("\r", extracted_txt["text"])

        preview_txt = acquirer.preview_source("demo.txt", txt_raw)
        self.assertEqual(preview_txt["filename"], "demo.txt")
        self.assertEqual(preview_txt["chapters_detected"], 2)
        self.assertIn("第一章 启程", preview_txt["preview_excerpt"])

        md_raw = (
            "# 第一章 灵脉\n\n"
            "云雾缭绕。\n\n"
            "## 第二章 突破\n\n"
            "丹田震动。\n"
        ).encode("utf-8")
        extracted_md = acquirer.extract_source_text("novel.md", md_raw)
        self.assertEqual(extracted_md["source_format"], "md")
        self.assertEqual(extracted_md["chapters_detected"], 2)
        self.assertEqual(extracted_md["sample_titles"], ["第一章 灵脉", "第二章 突破"])
        self.assertNotIn("# ", extracted_md["text"])

    def test_extract_zip_natural_order_and_ignored_entries(self) -> None:
        zip_bytes = _make_zip_bytes(
            {
                "__MACOSX/._ch1.txt": b"garbage",
                ".DS_Store": b"garbage",
                "chapters/ch10.txt": "第十章 终局\n天地归寂。\n".encode("utf-8"),
                "chapters/ch2.md": "# 第二章 试炼\n寒风呼啸。\n".encode("utf-8"),
                "chapters/ch1.txt": "第一章 初入\n少年问道。\n".encode("utf-8"),
            }
        )
        extracted = acquirer.extract_source_text("bundle.zip", zip_bytes)
        self.assertEqual(extracted["source_format"], "zip")
        self.assertEqual(extracted["chapters_detected"], 3)
        self.assertEqual(
            extracted["sample_titles"],
            ["第一章 初入", "第二章 试炼", "第十章 终局"],
        )
        pos_1 = extracted["text"].index("第一章 初入")
        pos_2 = extracted["text"].index("第二章 试炼")
        pos_10 = extracted["text"].index("第十章 终局")
        self.assertLess(pos_1, pos_2)
        self.assertLess(pos_2, pos_10)

    def test_extract_epub_respects_opf_spine_order(self) -> None:
        epub_bytes = _make_minimal_epub_bytes(spine_order=("ch2", "ch1"))
        extracted = acquirer.extract_source_text("book.epub", epub_bytes)
        self.assertEqual(extracted["source_format"], "epub")
        self.assertEqual(extracted["chapters_detected"], 2)
        self.assertEqual(
            extracted["sample_titles"],
            ["第二章 初入宗门", "第一章 灵气复苏"],
        )
        self.assertLess(
            extracted["text"].index("第二章 初入宗门"),
            extracted["text"].index("第一章 灵气复苏"),
        )

    def test_zip_slip_traversal_rejected_in_zip_and_epub(self) -> None:
        evil_zip = _make_zip_bytes({"../escape.txt": "第一章 越狱\n内容\n".encode("utf-8")})
        with self.assertRaises(PathTraversalError):
            acquirer.extract_source_text("evil.zip", evil_zip)

        abs_zip = _make_zip_bytes({"/etc/passwd.txt": "第一章 绝对路径\n内容\n".encode("utf-8")})
        with self.assertRaises(PathTraversalError):
            acquirer.extract_source_text("abs.zip", abs_zip)

        evil_epub = _make_minimal_epub_bytes(container_opf_path="../../outside.opf")
        with self.assertRaises(PathTraversalError):
            acquirer.extract_source_text("evil.epub", evil_epub)

        # Symlink inside ZIP archive must also be rejected
        sym_buf = io.BytesIO()
        with zipfile.ZipFile(sym_buf, "w") as zf:
            info = zipfile.ZipInfo("link.txt")
            info.create_system = 3  # Unix
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, b"/etc/passwd")
        with self.assertRaises(PathTraversalError):
            acquirer.extract_source_text("symlink.zip", sym_buf.getvalue())

    def test_import_novel_source_and_pasted_text_catalog_and_bak(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first_txt = "第一章 初醒\n青山依旧。\n".encode("utf-8")
            res1 = acquirer.import_novel_source(
                root_dir=root,
                filename="azure_sword.txt",
                raw_bytes=first_txt,
                slug="azure_sword",
                en_title="Azure Sword",
                zh_title="青霜剑",
                author="Ink Feather",
                genre="Xianxia",
                register_catalog=True,
            )
            self.assertEqual(res1["slug"], "azure_sword")
            self.assertTrue((root / "raw" / "azure_sword" / "azure_sword.txt").is_file())
            self.assertTrue((root / "work" / "azure_sword").is_dir())
            catalog_path = root / "catalog.json"
            self.assertTrue(catalog_path.is_file())
            self.assertFalse((root / "catalog.json.bak").exists())

            # Second import registers another novel and triggers catalog.json.bak
            res2 = acquirer.import_pasted_text(
                root_dir=root,
                text="第一章 归来\n沧海桑田。\n",
                slug="pasted_tale",
                en_title="Pasted Tale",
                zh_title="归来记",
                author="Tester",
                genre="Wuxia",
                register_catalog=True,
            )
            self.assertEqual(res2["slug"], "pasted_tale")
            self.assertTrue((root / "raw" / "pasted_tale" / "pasted_tale.txt").is_file())
            self.assertTrue((root / "catalog.json.bak").is_file())

            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            self.assertEqual([item["slug"] for item in catalog], ["azure_sword", "pasted_tale"])
            self.assertEqual(catalog[0]["en_title"], "Azure Sword")
            self.assertEqual(catalog[1]["genre"], "Wuxia")

            # Empty pasted text raises ValueError
            with self.assertRaises(ValueError):
                acquirer.import_pasted_text(root_dir=root, text="   \n  ")


class TestPromptProfiles(unittest.TestCase):
    """Tests for built-in and custom translation prompt/execution profiles."""

    def test_builtin_profiles_count_and_immutability(self) -> None:
        self.assertGreaterEqual(len(prompt_profiles.BUILTIN_PROFILES), 6)
        for profile in prompt_profiles.BUILTIN_PROFILES:
            self.assertTrue(profile["builtin"])
            self.assertTrue(profile["id"])

        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = Path(tmpdir) / "work"
            work_dir.mkdir(parents=True, exist_ok=True)

            listed = prompt_profiles.list_profiles(work_dir)
            self.assertEqual(len(listed), len(prompt_profiles.BUILTIN_PROFILES))

            builtin_id = prompt_profiles.BUILTIN_PROFILES[0]["id"]
            with self.assertRaises(ValueError):
                prompt_profiles.save_custom_profile(
                    work_dir, {"id": builtin_id, "name": "Hacked"}
                )
            with self.assertRaises(ValueError):
                prompt_profiles.delete_custom_profile(work_dir, builtin_id)

    def test_save_list_get_and_delete_custom_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = Path(tmpdir) / "work"
            work_dir.mkdir(parents=True, exist_ok=True)

            saved = prompt_profiles.save_custom_profile(
                work_dir,
                {
                    "id": "my_wuxia_style",
                    "name": "My Wuxia Style",
                    "description": "Custom martial style",
                    "provider": "deepseek",
                    "pass2_model": "deepseek-flash",
                    "workers": 3,
                    "tl_notes": True,
                    "style_guidance": "Keep blade techniques punchy.",
                },
            )
            self.assertFalse(saved["builtin"])
            self.assertEqual(saved["id"], "my_wuxia_style")
            self.assertEqual(saved["workers"], 3)
            self.assertTrue(saved["tl_notes"])

            # Update existing custom profile creates .bak
            updated = prompt_profiles.save_custom_profile(
                work_dir,
                {
                    "id": "my_wuxia_style",
                    "name": "My Wuxia Style v2",
                    "workers": 5,
                },
            )
            self.assertEqual(updated["name"], "My Wuxia Style v2")
            self.assertEqual(updated["workers"], 5)
            self.assertTrue((work_dir / "_studio_profiles.json.bak").is_file())

            all_profiles = prompt_profiles.list_profiles(work_dir)
            self.assertEqual(
                len(all_profiles), len(prompt_profiles.BUILTIN_PROFILES) + 1
            )
            fetched = prompt_profiles.get_profile(work_dir, "my_wuxia_style")
            self.assertIsNotNone(fetched)
            self.assertEqual(fetched["name"], "My Wuxia Style v2")

            self.assertTrue(prompt_profiles.delete_custom_profile(work_dir, "my_wuxia_style"))
            self.assertFalse(prompt_profiles.delete_custom_profile(work_dir, "my_wuxia_style"))
            self.assertIsNone(prompt_profiles.get_profile(work_dir, "my_wuxia_style"))


class TestInboxWatcher(unittest.TestCase):
    """Tests for InboxWatcher.scan_once() import, temp skip, _processed move, and auto_launch."""

    def test_scan_once_imports_skips_moves_and_triggers_auto_launch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            inbox = root / "raw" / "_inbox"
            inbox.mkdir(parents=True, exist_ok=True)

            # Ready files: .txt and .zip
            (inbox / "alpha_book.txt").write_text(
                "第一章 黎明\n晨光微露。\n", encoding="utf-8"
            )
            (inbox / "beta_bundle.zip").write_bytes(
                _make_zip_bytes({"01.txt": "第一章 暮色\n晚风习习。\n".encode("utf-8")})
            )
            # Skipped temp / hidden / unsupported / empty files
            (inbox / "downloading.txt.part").write_text("第一章 未完成\n内容\n", encoding="utf-8")
            (inbox / "in_progress.tmp").write_text("第一章 临时\n内容\n", encoding="utf-8")
            (inbox / ".hidden.txt").write_text("第一章 隐藏\n内容\n", encoding="utf-8")
            (inbox / "empty.txt").write_bytes(b"")
            (inbox / "notes.bin").write_bytes(b"\x00\x01\x02\x03")

            job_manager = MagicMock()
            job_manager.start_job.return_value = {"job_id": "job_factory_1"}

            watcher = InboxWatcher(root, job_manager, poll_interval=5.0)
            watcher.auto_launch = True

            events = watcher.scan_once()
            self.assertEqual(len(events), 2)
            self.assertTrue(all(ev["status"] == "imported" for ev in events))
            slugs = {ev["slug"] for ev in events}
            self.assertEqual(slugs, {"alpha_book", "beta_bundle"})
            self.assertTrue(all(ev.get("job_id") == "job_factory_1" for ev in events))

            # Raw texts imported
            self.assertTrue((root / "raw" / "alpha_book" / "alpha_book.txt").is_file())
            self.assertTrue((root / "raw" / "beta_bundle" / "beta_bundle.txt").is_file())

            # Processed files moved out of inbox into _processed
            processed_dir = inbox / "_processed"
            self.assertFalse((inbox / "alpha_book.txt").exists())
            self.assertFalse((inbox / "beta_bundle.zip").exists())
            self.assertTrue((processed_dir / "alpha_book.txt").is_file())
            self.assertTrue((processed_dir / "beta_bundle.zip").is_file())

            # Temp/hidden/empty/unsupported files untouched in inbox
            self.assertTrue((inbox / "downloading.txt.part").is_file())
            self.assertTrue((inbox / "in_progress.tmp").is_file())
            self.assertTrue((inbox / ".hidden.txt").is_file())
            self.assertTrue((inbox / "empty.txt").is_file())
            self.assertTrue((inbox / "notes.bin").is_file())

            # Job manager called once per imported file with factory job type
            self.assertEqual(job_manager.start_job.call_count, 2)
            job_manager.start_job.assert_any_call("factory", slug="alpha_book", options={})
            job_manager.start_job.assert_any_call("factory", slug="beta_bundle", options={})

            # Collision handling when same filename arrives again with auto_launch=False
            job_manager.reset_mock()
            watcher.auto_launch = False
            (inbox / "alpha_book.txt").write_text(
                "第一章 黎明再临\n晨光重现。\n", encoding="utf-8"
            )
            events2 = watcher.scan_once()
            self.assertEqual(len(events2), 1)
            self.assertNotIn("job_id", events2[0])
            self.assertTrue((processed_dir / "alpha_book_1.txt").is_file())
            job_manager.start_job.assert_not_called()

            st = watcher.status()
            self.assertEqual(st["processed_count"], 3)
            self.assertEqual(len(st["recent_events"]), 3)


class TestAnalyticsAndSearch(unittest.TestCase):
    """Tests for factory analytics, CSV export, character analytics/caching, and global search."""

    def _seed_analytics_workspace(self, root: Path) -> None:
        (root / "library").mkdir(parents=True, exist_ok=True)
        (root / "work" / "book_a").mkdir(parents=True, exist_ok=True)
        (root / "work" / "book_b").mkdir(parents=True, exist_ok=True)

        catalog = [
            {
                "slug": "book_a",
                "zh_title": "青云志",
                "en_title": "Azure Cloud Record",
                "author": "Author A",
                "genre": "Xianxia",
                "book_id": "1",
            },
            {
                "slug": "book_b",
                "zh_title": "都市狂医",
                "en_title": "Urban Doctor",
                "author": "Author B",
                "genre": "Urban",
                "book_id": "2",
            },
        ]
        (root / "catalog.json").write_text(
            json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        factory_state = {
            "books": {
                "book_a": {
                    "status": "COMPLETED",
                    "chapters_count": 4,
                    "english_words": 2000,
                    "pass2_qa": {
                        "qa_summary": {
                            "passed_first_try": 3,
                            "auto_healed": 1,
                            "flagged": 0,
                        }
                    },
                    "audit": {"status": "PASS"},
                    "costs": {"pass1_usd": 0.25, "pass2_usd": 0.75, "total_usd": 1.0},
                }
            }
        }
        (root / "work" / "factory_state.json").write_text(
            json.dumps(factory_state, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # book_b derives metrics/status from translated.json on disk
        translated_b = {
            "metadata": {
                "estimated_cost_usd": 0.5,
                "qa_summary": {
                    "passed_first_try": 1,
                    "auto_healed": 0,
                    "flagged": 1,
                },
            },
            "chapters": [
                {
                    "index": 1,
                    "qa_status": "passed_first_try",
                    "english_word_count": 500,
                    "translation": "## Chapter 1: Clinic Arrival\n\nDoctor Chen stepped inside.",
                },
                {
                    "index": 2,
                    "qa_status": "flagged",
                    "english_word_count": 500,
                    "translation": "## Chapter 2: Golden Needle\n\nThe Azure Lotus pill gleamed.",
                },
            ],
        }
        (root / "work" / "book_b" / "translated.json").write_text(
            json.dumps(translated_b, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Story Bible & Chapters for book_a (character analytics + global search)
        bible_a = {
            "characters": [
                {
                    "zh": "林风",
                    "en": "Lin Feng",
                    "role": "Protagonist",
                    "gender": "male",
                    "aliases": ["风哥"],
                },
                {
                    "zh": "苏雪",
                    "en": "Su Xue",
                    "role": "Heroine",
                    "gender": "female",
                    "aliases": [],
                },
                {
                    "zh": "墨长老",
                    "en": "Elder Mo",
                    "role": "Mentor",
                    "gender": "male",
                    "aliases": [],
                },
            ],
            "hierarchies": [
                {
                    "name": "Cultivation Realms",
                    "tiers": [{"zh": "炼气期", "en": "Qi Condensation"}],
                }
            ],
            "lore_entries": [
                {
                    "topic": "sect",
                    "zh": "青云宗",
                    "en": "Azure Cloud Sect",
                    "usage_note": "Main righteous sect",
                }
            ],
            "chapter_recaps": [
                {"index": 1, "recap": "Lin Feng enters Azure Cloud Sect."}
            ],
        }
        (root / "work" / "book_a" / "story_bible.json").write_text(
            json.dumps(bible_a, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        chapters_a = {
            "chapters": [
                {"index": 1, "title": "第一章 入门", "text": "林风来到青云宗，风哥见到苏雪。"},
                {"index": 2, "title": "第二章 剑道", "text": "林风与苏雪一起拜见墨长老。"},
                {"index": 3, "title": "第三章 试剑", "text": "林风独自修炼青霜剑法。"},
                {"index": 4, "title": "第四章 下山", "text": "苏雪与墨长老在山下会合。"},
            ]
        }
        (root / "work" / "book_a" / "chapters.json").write_text(
            json.dumps(chapters_a, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        translated_a = {
            "chapters": [
                {
                    "index": 1,
                    "english_word_count": 500,
                    "translation": "## Chapter 1: Entering the Sect\n\nLin Feng reached the Azure Cloud Sect.",
                }
            ]
        }
        (root / "work" / "book_a" / "translated.json").write_text(
            json.dumps(translated_a, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def test_factory_analytics_and_csv_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._seed_analytics_workspace(root)

            data = analytics.get_factory_analytics(root)
            totals = data["totals"]
            self.assertEqual(totals["books"], 2)
            self.assertEqual(totals["completed"], 1)
            self.assertEqual(totals["other"], 1)
            self.assertEqual(totals["total_chapters"], 6)
            self.assertEqual(totals["total_english_words"], 3000)
            self.assertAlmostEqual(totals["total_spend_usd"], 1.5, places=6)
            self.assertEqual(totals["audit_pass_count"], 1)

            self.assertEqual(
                data["qa_distribution"],
                {"passed_first_try": 4, "auto_healed": 1, "flagged": 1},
            )
            self.assertEqual(len(data["by_genre"]), 2)
            self.assertEqual(data["by_genre"][0]["genre"], "Xianxia")

            books_by_slug = {b["slug"]: b for b in data["books"]}
            self.assertEqual(books_by_slug["book_a"]["pass_rate_pct"], 100.0)
            self.assertEqual(books_by_slug["book_b"]["status"], "PASS2_DONE")
            self.assertEqual(books_by_slug["book_b"]["pass_rate_pct"], 50.0)

            csv_text = analytics.export_analytics_csv(root)
            rows = list(csv.DictReader(io.StringIO(csv_text)))
            self.assertEqual(len(rows), 2)
            self.assertEqual(list(rows[0].keys()), list(analytics.ANALYTICS_CSV_FIELDS))
            self.assertEqual(rows[0]["slug"], "book_a")
            self.assertEqual(rows[1]["slug"], "book_b")

    def test_book_character_analytics_mentions_heatmap_cooccurrence_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._seed_analytics_workspace(root)
            work_dir = root / "work"

            res1 = analytics.get_book_character_analytics(
                work_dir, "book_a", bins=4, top_n=10
            )
            self.assertEqual(res1["slug"], "book_a")
            self.assertEqual(res1["chapters_total"], 4)
            self.assertEqual(res1["bins"], 4)

            chars = {c["en"]: c for c in res1["characters"]}
            # Lin Feng: ch1 (林风 + 风哥 = 2), ch2 (1), ch3 (1) -> 4 mentions across 3 chapters
            self.assertEqual(chars["Lin Feng"]["mentions"], 4)
            self.assertEqual(chars["Lin Feng"]["chapters_present"], 3)
            self.assertEqual(chars["Lin Feng"]["first_chapter"], 1)
            self.assertEqual(chars["Lin Feng"]["last_chapter"], 3)
            self.assertEqual(len(chars["Lin Feng"]["heatmap"]), 4)
            self.assertEqual(chars["Lin Feng"]["heatmap"], [2, 1, 1, 0])

            # Su Xue appears in ch1, ch2, ch4 -> 3 mentions
            self.assertEqual(chars["Su Xue"]["mentions"], 3)
            self.assertEqual(chars["Su Xue"]["heatmap"], [1, 1, 0, 1])

            # Co-occurrences: Lin Feng & Su Xue share ch1 and ch2 -> 2 shared chapters
            pairs = {
                tuple(sorted([edge["source_en"], edge["target_en"]])): edge["shared_chapters"]
                for edge in res1["cooccurrences"]
            }
            self.assertEqual(pairs[("Lin Feng", "Su Xue")], 2)
            self.assertEqual(pairs[("Elder Mo", "Su Xue")], 2)
            self.assertEqual(pairs[("Elder Mo", "Lin Feng")], 1)

            # Second call hits cache without re-reading JSON
            with patch.object(
                analytics, "_load_chapters_list", side_effect=AssertionError("Should use cache")
            ):
                res2 = analytics.get_book_character_analytics(
                    work_dir, "book_a", bins=4, top_n=10
                )
            self.assertEqual(res2, res1)

    def test_global_search_across_all_scopes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._seed_analytics_workspace(root)

            res_all = analytics.global_search(root, "Azure", scope="all")
            kinds_all = {item["kind"] for item in res_all["results"]}
            self.assertIn("lore", kinds_all)
            self.assertIn("recap", kinds_all)
            self.assertIn("translation", kinds_all)
            self.assertGreaterEqual(res_all["total"], 4)

            res_bible = analytics.global_search(root, "Lin Feng", scope="bible")
            self.assertEqual({item["kind"] for item in res_bible["results"]}, {"character", "recap"})

            res_tl = analytics.global_search(root, "Golden Needle", scope="translations")
            self.assertEqual(len(res_tl["results"]), 1)
            self.assertEqual(res_tl["results"][0]["slug"], "book_b")
            self.assertEqual(res_tl["results"][0]["chapter_index"], 2)

            res_raw = analytics.global_search(root, "青霜剑法", scope="raw")
            self.assertEqual(len(res_raw["results"]), 1)
            self.assertEqual(res_raw["results"][0]["slug"], "book_a")
            self.assertEqual(res_raw["results"][0]["chapter_index"], 3)

            # Slug filter and empty query
            res_scoped = analytics.global_search(root, "Azure", scope="all", slug="book_b")
            self.assertTrue(all(item["slug"] == "book_b" for item in res_scoped["results"]))

            res_empty = analytics.global_search(root, "   ", scope="all")
            self.assertEqual(res_empty["total"], 0)
            self.assertEqual(res_empty["results"], [])

            with self.assertRaises(ValueError):
                analytics.global_search(root, "Azure", scope="invalid_scope")


if __name__ == "__main__":
    unittest.main()
