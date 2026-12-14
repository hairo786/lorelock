"""Unit tests for V4 Core Modules: qrcode_svg, opds, library_api, editor_tools, and chapter_actions."""

from __future__ import annotations

import importlib
import io
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import qrcode_svg  # noqa: E402
from server import chapter_actions, editor_tools, library_api, opds  # noqa: E402
from server.store import ConflictError, PathTraversalError, WorkspaceStore  # noqa: E402

SVG_NS = "http://www.w3.org/2000/svg"
ATOM_NS = "http://www.w3.org/2005/Atom"
OPENSEARCH_NS = "http://a9.com/-/spec/opensearch/1.1/"

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR"
    b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
    b"\x00\x00\x00\x0bIDATx\x9cc`\x00\x02\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestQrCodeSvg(unittest.TestCase):
    """Tests for pure-Python QR code SVG generation and boundary validation."""

    def _assert_valid_svg(self, svg_text: str, *, expected_dim: int | None = None) -> ET.Element:
        root = ET.fromstring(svg_text)
        self.assertEqual(root.tag, f"{{{SVG_NS}}}svg")
        width = root.attrib.get("width")
        height = root.attrib.get("height")
        self.assertIsNotNone(width)
        self.assertIsNotNone(height)
        self.assertEqual(width, height)
        self.assertTrue(int(width) > 0)
        if expected_dim is not None:
            self.assertEqual(int(width), expected_dim)
        children = {el.tag for el in root}
        self.assertIn(f"{{{SVG_NS}}}rect", children)
        self.assertIn(f"{{{SVG_NS}}}path", children)
        return root

    def test_generate_qr_svg_urls_and_utf8_bounds(self) -> None:
        short_svg = qrcode_svg.generate_qr_svg("https://example.com")
        # Version 2 (25x25) for 19 bytes; (25 + 2*4)*6 = 198
        self._assert_valid_svg(short_svg, expected_dim=198)

        lan_svg = qrcode_svg.generate_qr_svg(
            "http://192.168.1.42:8765/opds", module_size=4, border=2
        )
        # 29 bytes fits Version 2 (25x25); (25 + 2*2)*4 = 116
        self._assert_valid_svg(lan_svg, expected_dim=116)

        # UTF-8 multi-byte payload up to 132 bytes (44 Chinese chars * 3 bytes)
        utf8_132 = "道" * 44
        self.assertEqual(len(utf8_132.encode("utf-8")), 132)
        utf8_svg = qrcode_svg.generate_qr_svg(utf8_132)
        # Version 6 (41x41); (41 + 2*4)*6 = 294
        self._assert_valid_svg(utf8_svg, expected_dim=294)

        # Exact 134-byte boundary succeeds
        exact_134 = "x" * 134
        exact_svg = qrcode_svg.generate_qr_svg(exact_134)
        self._assert_valid_svg(exact_svg, expected_dim=294)

    def test_generate_qr_svg_rejects_empty_and_oversize(self) -> None:
        with self.assertRaises(ValueError):
            qrcode_svg.generate_qr_svg("")

        with self.assertRaises(ValueError):
            qrcode_svg.generate_qr_svg("x" * 135)

        # 45 Chinese chars = 135 UTF-8 bytes even though len(str) == 45
        with self.assertRaises(ValueError):
            qrcode_svg.generate_qr_svg("道" * 45)


class TestOpdsFeeds(unittest.TestCase):
    """Tests for OPDS 1.2 Atom XML feeds, OpenSearch XML, and XML escaping."""

    def _sample_books(self) -> list[dict]:
        return [
            {
                "slug": "sword_and_dao",
                "zh_title": "剑与道",
                "en_title": "Sword & <Dao> > All",
                "author": "Lin & Chen <Co>",
                "genre": "Xianxia & Wuxia",
                "chapters_count": 12,
                "english_words": 24000,
                "updated_at": "2026-12-12T10:00:00Z",
                "artifacts": {"has_epub": True},
            },
            {
                "slug": "no_epub_draft",
                "en_title": "Draft Without EPUB",
                "genre": "Urban",
                "artifacts": {"has_epub": False},
            },
        ]

    def test_render_opds_root_acquisition_genres_and_opensearch(self) -> None:
        base_url = "http://192.168.1.50:8765"
        books = self._sample_books()

        root_xml = opds.render_opds_root(base_url, books)
        root_el = ET.fromstring(root_xml)
        self.assertEqual(root_el.tag, f"{{{ATOM_NS}}}feed")
        root_links = {
            el.attrib.get("rel"): el.attrib
            for el in root_el.findall(f"{{{ATOM_NS}}}link")
        }
        self.assertEqual(root_links["self"]["href"], f"{base_url}/opds")
        self.assertEqual(root_links["start"]["href"], f"{base_url}/opds")
        self.assertEqual(root_links["search"]["href"], f"{base_url}/opds/search.xml")

        root_entries = root_el.findall(f"{{{ATOM_NS}}}entry")
        self.assertEqual(len(root_entries), 2)
        all_title = root_entries[0].findtext(f"{{{ATOM_NS}}}title")
        self.assertEqual(all_title, "All Books (1)")
        sub_links = [
            entry.find(f"{{{ATOM_NS}}}link").attrib["href"] for entry in root_entries
        ]
        self.assertEqual(sub_links, [f"{base_url}/opds/all", f"{base_url}/opds/genres"])

        # Acquisition feed includes EPUB book, skips has_epub=False, escapes & < >
        acq_xml = opds.render_opds_acquisition(
            base_url,
            books,
            feed_id="urn:lorelock:opds:all",
            title="All Books & <More>",
            self_href="/opds/all",
        )
        acq_el = ET.fromstring(acq_xml)
        self.assertEqual(acq_el.findtext(f"{{{ATOM_NS}}}title"), "All Books & <More>")
        acq_entries = acq_el.findall(f"{{{ATOM_NS}}}entry")
        self.assertEqual(len(acq_entries), 1)
        entry = acq_entries[0]
        self.assertEqual(entry.findtext(f"{{{ATOM_NS}}}title"), "Sword & <Dao> > All")
        self.assertEqual(
            entry.find(f"{{{ATOM_NS}}}author/{{{ATOM_NS}}}name").text,
            "Lin & Chen <Co>",
        )
        entry_links = {
            el.attrib.get("rel"): el.attrib
            for el in entry.findall(f"{{{ATOM_NS}}}link")
        }
        self.assertEqual(
            entry_links["http://opds-spec.org/acquisition"]["href"],
            f"{base_url}/api/books/sword_and_dao/download/epub",
        )
        self.assertEqual(
            entry_links["http://opds-spec.org/acquisition"]["type"],
            opds.EPUB_MIME,
        )
        self.assertIn("http://opds-spec.org/image", entry_links)
        self.assertIn("http://opds-spec.org/image/thumbnail", entry_links)

        # Genres feed groups and escapes genres
        genres_xml = opds.render_opds_genres(base_url, books)
        genres_el = ET.fromstring(genres_xml)
        genre_entries = genres_el.findall(f"{{{ATOM_NS}}}entry")
        self.assertEqual(len(genre_entries), 1)
        self.assertEqual(
            genre_entries[0].findtext(f"{{{ATOM_NS}}}title"),
            "Xianxia & Wuxia (1)",
        )
        genre_href = genre_entries[0].find(f"{{{ATOM_NS}}}link").attrib["href"]
        self.assertEqual(genre_href, f"{base_url}/opds/genres/Xianxia%20%26%20Wuxia")

        # OpenSearch XML
        search_xml = opds.render_opensearch_xml(base_url)
        search_el = ET.fromstring(search_xml)
        self.assertEqual(search_el.tag, f"{{{OPENSEARCH_NS}}}OpenSearchDescription")
        url_el = search_el.find(f"{{{OPENSEARCH_NS}}}Url")
        self.assertIsNotNone(url_el)
        self.assertEqual(
            url_el.attrib.get("template"),
            f"{base_url}/opds/search?q={{searchTerms}}",
        )


class TestLibraryApi(unittest.TestCase):
    """Tests for reader library state, bookmarks, highlights, folder sync, and project bundles."""

    def test_progress_bookmarks_and_highlights_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = Path(tmpdir) / "work"
            work_dir.mkdir(parents=True, exist_ok=True)

            initial = library_api.get_library_state(work_dir)
            self.assertEqual(initial, {"books": {}, "sync_targets": []})

            updated = library_api.update_book_progress(
                work_dir,
                "demo_book",
                {
                    "shelf": "reading",
                    "favorite": True,
                    "rating": 4.5,
                    "tags": ["xianxia", "sword", "xianxia"],
                    "current_chapter": 7,
                    "scroll_pct": 42.125,
                },
            )
            self.assertEqual(updated["shelf"], "reading")
            self.assertTrue(updated["favorite"])
            self.assertEqual(updated["rating"], 4.5)
            self.assertEqual(updated["tags"], ["xianxia", "sword"])
            self.assertEqual(updated["current_chapter"], 7)
            self.assertEqual(updated["scroll_pct"], 42.125)
            self.assertTrue(updated["last_read_at"])

            # Bookmarks add / delete
            bm_res = library_api.add_bookmark(
                work_dir,
                "demo_book",
                {"chapter_index": 7, "label": "Sect Gate", "note": "Great scene"},
            )
            bm_id = bm_res["bookmark"]["id"]
            self.assertEqual(len(bm_res["bookmarks"]), 1)
            del_bm = library_api.delete_bookmark(work_dir, "demo_book", bm_id)
            self.assertEqual(del_bm["deleted"], bm_id)
            self.assertEqual(del_bm["bookmarks"], [])
            with self.assertRaises(KeyError):
                library_api.delete_bookmark(work_dir, "demo_book", bm_id)

            # Highlights add / delete
            hl_res = library_api.add_highlight(
                work_dir,
                "demo_book",
                {
                    "chapter_index": 7,
                    "text": "The sword hummed beneath the moon.",
                    "note": "Key motif",
                    "color": "cyan",
                },
            )
            hl_id = hl_res["highlight"]["id"]
            self.assertEqual(len(hl_res["highlights"]), 1)
            del_hl = library_api.delete_highlight(work_dir, "demo_book", hl_id)
            self.assertEqual(del_hl["deleted"], hl_id)
            self.assertEqual(del_hl["highlights"], [])
            with self.assertRaises(KeyError):
                library_api.delete_highlight(work_dir, "demo_book", hl_id)

            # Reloaded state persists progress
            reloaded = library_api.get_library_state(work_dir)
            self.assertEqual(reloaded["books"]["demo_book"]["current_chapter"], 7)

    def test_sync_library_to_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "library").mkdir(parents=True, exist_ok=True)
            (root / "work" / "book_one").mkdir(parents=True, exist_ok=True)
            (root / "work" / "book_two").mkdir(parents=True, exist_ok=True)

            (root / "library" / "book_one.epub").write_bytes(b"EPUB_ONE")
            (root / "work" / "book_one" / "book_one.html").write_text(
                "<html><body>One</body></html>", encoding="utf-8"
            )
            (root / "library" / "book_two.epub").write_bytes(b"EPUB_TWO")

            sync_dest = root / "kindle_sync"
            res = library_api.sync_library_to_folder(
                root,
                str(sync_dest),
                slugs=["book_one", "book_two"],
                formats=["epub", "html"],
            )
            copied_names = {item["filename"] for item in res["copied"]}
            self.assertEqual(copied_names, {"book_one.epub", "book_one.html", "book_two.epub"})
            self.assertEqual(res["skipped"], ["book_two:html"])
            self.assertTrue((sync_dest / "book_one.epub").is_file())
            self.assertTrue((sync_dest / "book_one.html").is_file())
            self.assertTrue((sync_dest / "book_two.epub").is_file())

            state = library_api.get_library_state(root / "work")
            self.assertEqual(len(state["sync_targets"]), 1)
            self.assertEqual(state["sync_targets"][0]["copied_count"], 3)

            # Workspace root and relative paths must be rejected
            with self.assertRaises(ValueError):
                library_api.sync_library_to_folder(root, "relative/path")
            with self.assertRaises(ValueError):
                library_api.sync_library_to_folder(root, str(root / "work"))

    def test_export_import_bundle_roundtrip_conflict_and_zip_slip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src_root = Path(tmpdir) / "src_ws"
            dst_root = Path(tmpdir) / "dst_ws"
            (src_root / "work" / "jade_scroll").mkdir(parents=True, exist_ok=True)
            (dst_root / "work").mkdir(parents=True, exist_ok=True)

            store = WorkspaceStore(src_root)
            store.add_catalog_entry(
                {
                    "slug": "jade_scroll",
                    "zh_title": "玉简录",
                    "en_title": "Jade Scroll Record",
                    "author": "Daoist Lin",
                    "genre": "Xianxia",
                    "book_id": "99",
                }
            )
            store.save_calques({"道友": "Fellow Daoist"})

            book_dir = src_root / "work" / "jade_scroll"
            (book_dir / "story_bible.json").write_text(
                json.dumps({"characters": [{"zh": "林", "en": "Lin"}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            (book_dir / "chapters.json").write_text(
                json.dumps({"chapters": [{"index": 1, "title": "第一章", "text": "正文"}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            (book_dir / "translated.json").write_text(
                json.dumps({"chapters": [{"index": 1, "translation": "## Chapter 1\n\nBody."}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            (book_dir / "cover.png").write_bytes(TINY_PNG)
            (book_dir / "REPORT.md").write_text("# Report\nAll clear.\n", encoding="utf-8")

            bundle_path = Path(tmpdir) / "jade_scroll.lorelock.zip"
            out_path = library_api.export_project_bundle(src_root, "jade_scroll", bundle_path)
            self.assertTrue(out_path.is_file())
            zip_bytes = out_path.read_bytes()

            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                names = set(zf.namelist())
                self.assertIn(library_api.BUNDLE_MANIFEST_FILENAME, names)
                self.assertIn("story_bible.json", names)
                self.assertIn("translated.json", names)
                self.assertIn("cover.png", names)
                self.assertIn("calques.json", names)

            # Import into fresh destination workspace
            imported = library_api.import_project_bundle(dst_root, zip_bytes)
            self.assertEqual(imported["slug"], "jade_scroll")
            self.assertIn("story_bible.json", imported["restored_files"])
            self.assertIn("translated.json", imported["restored_files"])
            self.assertTrue((dst_root / "work" / "jade_scroll" / "cover.png").is_file())
            self.assertEqual(
                WorkspaceStore(dst_root).get_calques()["calques"].get("道友"),
                "Fellow Daoist",
            )
            dst_catalog = {c["slug"]: c for c in WorkspaceStore(dst_root).list_catalog()}
            self.assertEqual(dst_catalog["jade_scroll"]["en_title"], "Jade Scroll Record")

            # Re-importing without overwrite=True raises ConflictError
            with self.assertRaises(ConflictError):
                library_api.import_project_bundle(dst_root, zip_bytes, overwrite=False)

            # Re-importing with overwrite=True succeeds
            overwritten = library_api.import_project_bundle(dst_root, zip_bytes, overwrite=True)
            self.assertEqual(overwritten["slug"], "jade_scroll")

            # Zip-slip traversal rejection (.., absolute path, Windows drive, symlink)
            for evil_name in ("../evil.json", "/etc/passwd", "C:\\evil.json"):
                evil_buf = io.BytesIO()
                with zipfile.ZipFile(evil_buf, "w") as zf:
                    zf.writestr(
                        library_api.BUNDLE_MANIFEST_FILENAME,
                        json.dumps({"slug": "evil_book"}),
                    )
                    zf.writestr(evil_name, b"evil")
                with self.assertRaises(PathTraversalError):
                    library_api.import_project_bundle(dst_root, evil_buf.getvalue())

            sym_buf = io.BytesIO()
            with zipfile.ZipFile(sym_buf, "w") as zf:
                zf.writestr(
                    library_api.BUNDLE_MANIFEST_FILENAME,
                    json.dumps({"slug": "sym_book"}),
                )
                info = zipfile.ZipInfo("story_bible.json")
                info.create_system = 3
                info.external_attr = 0o120777 << 16
                zf.writestr(info, b"/etc/passwd")
            with self.assertRaises(PathTraversalError):
                library_api.import_project_bundle(dst_root, sym_buf.getvalue())


class TestEditorTools(unittest.TestCase):
    """Tests for preview_replace and apply_replace across search options and files."""

    def _seed_editor_book(self, work_dir: Path, slug: str = "blade_chronicle") -> Path:
        book_dir = work_dir / slug
        book_dir.mkdir(parents=True, exist_ok=True)
        chapters_json = {
            "chapters": [
                {"index": 1, "title": "第一章", "hanzi_count": 100, "text": "青云宗。" * 25},
                {"index": 2, "title": "第二章", "hanzi_count": 100, "text": "剑道。" * 25},
                {"index": 3, "title": "第三章", "hanzi_count": 100, "text": "归来。" * 25},
            ]
        }
        (book_dir / "chapters.json").write_text(
            json.dumps(chapters_json, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        translated_json = {
            "metadata": {"model": "test"},
            "chapters": [
                {
                    "index": 1,
                    "hanzi_count": 100,
                    "translation": (
                        "## Chapter 1: Azure Sect\n\n"
                        "Elder Lin entered Azure Sect and met azure elders in Azurestone."
                    ),
                },
                {
                    "index": 2,
                    "hanzi_count": 100,
                    "translation": (
                        "## Chapter 2: Sword Trial\n\n"
                        "Azure Sect stood tall. Elder Lin drew Sword-12 and Sword-3."
                    ),
                },
                {
                    "index": 3,
                    "hanzi_count": 100,
                    "translation": (
                        "## Chapter 3: Departure\n\n"
                        "Azure Sect faded behind Elder Lin."
                    ),
                },
            ],
        }
        (book_dir / "translated.json").write_text(
            json.dumps(translated_json, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return book_dir

    def test_preview_replace_options_and_invalid_regex(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = Path(tmpdir) / "work"
            self._seed_editor_book(work_dir)

            # Case-sensitive vs case-insensitive (whole_word=True skips "Azurestone" and "elders")
            cs_res = editor_tools.preview_replace(
                work_dir,
                "blade_chronicle",
                find_text="Azure",
                replace_text="Cobalt",
                case_sensitive=True,
                whole_word=True,
            )
            self.assertEqual(cs_res["total_matches"], 4)
            self.assertEqual(cs_res["chapters_matched"], 3)

            sub_res = editor_tools.preview_replace(
                work_dir,
                "blade_chronicle",
                find_text="Azure",
                replace_text="Cobalt",
                case_sensitive=True,
                whole_word=False,
            )
            self.assertEqual(sub_res["total_matches"], 5)

            ci_res = editor_tools.preview_replace(
                work_dir,
                "blade_chronicle",
                find_text="azure",
                replace_text="Cobalt",
                case_sensitive=False,
                whole_word=True,
            )
            self.assertEqual(ci_res["total_matches"], 5)

            # Whole-word prevents matching "elders" when searching "elder"
            ww_res = editor_tools.preview_replace(
                work_dir,
                "blade_chronicle",
                find_text="elder",
                replace_text="Master",
                case_sensitive=False,
                whole_word=True,
            )
            self.assertEqual(ww_res["total_matches"], 3)

            # Chapter range + regex capture group
            rng_res = editor_tools.preview_replace(
                work_dir,
                "blade_chronicle",
                find_text=r"Sword-(\d+)",
                replace_text=r"Blade #\1",
                use_regex=True,
                start_chapter=2,
                end_chapter=2,
            )
            self.assertEqual(rng_res["total_matches"], 2)
            self.assertEqual(rng_res["chapters_matched"], 1)
            self.assertIn("Blade #12", rng_res["matches"][0]["snippets"][0]["after"])

            # Invalid regex raises ValueError
            with self.assertRaises(ValueError):
                editor_tools.preview_replace(
                    work_dir,
                    "blade_chronicle",
                    find_text="[unclosed",
                    replace_text="x",
                    use_regex=True,
                )

    def test_apply_replace_creates_bak_and_regenerates_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = Path(tmpdir) / "work"
            book_dir = self._seed_editor_book(work_dir)

            with self.assertRaises(ValueError):
                editor_tools.apply_replace(
                    work_dir,
                    "blade_chronicle",
                    find_text="(unclosed",
                    replace_text="x",
                    use_regex=True,
                )

            applied = editor_tools.apply_replace(
                work_dir,
                "blade_chronicle",
                find_text="Azure Sect",
                replace_text="Verdant Sect",
                case_sensitive=True,
                whole_word=True,
                start_chapter=1,
                end_chapter=2,
            )
            self.assertEqual(applied["chapters_updated"], 2)
            self.assertEqual(applied["total_replacements"], 3)
            self.assertTrue((book_dir / "translated.json.bak").is_file())
            self.assertTrue((book_dir / "translated.md").is_file())

            updated_json = json.loads(
                (book_dir / "translated.json").read_text(encoding="utf-8")
            )
            ch_by_idx = {ch["index"]: ch for ch in updated_json["chapters"]}
            self.assertIn("Verdant Sect", ch_by_idx[1]["translation"])
            self.assertIn("Verdant Sect", ch_by_idx[2]["translation"])
            # Chapter 3 was outside start_chapter=1..end_chapter=2
            self.assertIn("Azure Sect", ch_by_idx[3]["translation"])
            self.assertGreater(ch_by_idx[1]["english_word_count"], 0)
            self.assertGreater(ch_by_idx[1]["completeness_ratio"], 0.0)

            md_text = (book_dir / "translated.md").read_text(encoding="utf-8")
            self.assertIn("\n\n---\n\n", md_text)
            self.assertIn("Verdant Sect", md_text)
            self.assertIn("## Chapter 3: Departure", md_text)


class TestChapterActions(unittest.TestCase):
    """Tests for non-mutating retranslate_chapter_preview across retranslate, heal, and polish modes."""

    def _seed_chapter_workspace(self, root: Path, slug: str = "sky_path") -> tuple[Path, bytes]:
        book_dir = root / "work" / slug
        book_dir.mkdir(parents=True, exist_ok=True)

        bible = {
            "characters": [{"zh": "林风", "en": "Lin Feng", "role": "Protagonist"}],
            "hierarchies": [],
            "lore_entries": [{"topic": "sect", "zh": "青云宗", "en": "Azure Cloud Sect"}],
            "chapter_recaps": [{"index": 1, "recap": "Lin Feng enters Azure Cloud Sect."}],
        }
        (book_dir / "story_bible.json").write_text(
            json.dumps(bible, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        chapters = {
            "chapters": [
                {
                    "index": 1,
                    "title": "第一章 问剑",
                    "text": "林风站在青云宗山门前，握紧手中长剑，迎着晨风缓缓吐出一口浊气。",
                }
            ]
        }
        (book_dir / "chapters.json").write_text(
            json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Before translation intentionally misses "Azure Cloud Sect" so qa_before flags it
        translated_payload = {
            "metadata": {},
            "chapters": [
                {
                    "index": 1,
                    "translation": "## Chapter 1: Questioning the Sword\n\nLin Feng stood before the mountain gate, gripping his longsword and exhaling slowly into the morning breeze.",
                }
            ],
        }
        translated_path = book_dir / "translated.json"
        translated_bytes = (
            json.dumps(translated_payload, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        translated_path.write_bytes(translated_bytes)
        return translated_path, translated_bytes

    def test_retranslate_heal_and_polish_modes_non_mutating(self) -> None:
        t_mod = importlib.import_module("03_translate")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            work_dir = root / "work"
            translated_path, original_bytes = self._seed_chapter_workspace(root)

            clean_after = (
                "## Chapter 1: Questioning the Sword\n\n"
                "Lin Feng stood before the mountain gate of the Azure Cloud Sect, "
                "gripping his longsword tightly and exhaling slowly into the crisp morning breeze."
            )
            mock_tokens = {"input": 1200, "output": 350, "thought": 0}

            # 1. Mode: retranslate
            with patch.object(
                t_mod,
                "translate_chapter",
                return_value={"translation": clean_after, "tokens": mock_tokens},
            ) as mock_tl:
                res_retl = chapter_actions.retranslate_chapter_preview(
                    work_dir,
                    "sky_path",
                    1,
                    mode="retranslate",
                    provider="anthropic",
                    model="claude-sonnet-5-5",
                    custom_instruction="Keep prose crisp.",
                )
            self.assertEqual(mock_tl.call_count, 1)
            self.assertEqual(res_retl["mode"], "retranslate")
            self.assertEqual(res_retl["after"], clean_after)
            self.assertTrue(any(line.startswith("+") for line in res_retl["diff_lines"]))
            self.assertTrue(len(res_retl["qa_before"]) >= 1)
            self.assertEqual(res_retl["qa_after"], [])
            self.assertGreater(res_retl["word_count_after"], res_retl["word_count_before"])
            self.assertGreater(res_retl["estimated_cost_usd"], 0.0)
            self.assertEqual(translated_path.read_bytes(), original_bytes)

            # 2. Mode: heal
            with patch.object(
                t_mod,
                "heal_chapter_from_initial",
                return_value={"translation": clean_after, "tokens": mock_tokens},
            ) as mock_heal:
                res_heal = chapter_actions.retranslate_chapter_preview(
                    work_dir,
                    "sky_path",
                    1,
                    mode="heal",
                    provider="anthropic",
                    model="claude-haiku-5-5",
                )
            self.assertEqual(mock_heal.call_count, 1)
            self.assertEqual(res_heal["mode"], "heal")
            self.assertEqual(res_heal["qa_after"], [])
            self.assertTrue(res_heal["diff_lines"])
            self.assertEqual(translated_path.read_bytes(), original_bytes)

            # 3. Mode: polish (escalate_literary_paragraphs accepted)
            polished_text = (
                "## Chapter 1: Questioning the Sword\n\n"
                "Before the towering gate of the Azure Cloud Sect, Lin Feng tightened his grip "
                "around the hilt of his longsword and breathed out into the dawn wind."
            )
            with patch.object(
                t_mod,
                "escalate_literary_paragraphs",
                return_value=(
                    polished_text,
                    [],
                    28,
                    1.0,
                    {
                        "provider": "anthropic",
                        "model": "claude-sonnet-5-5",
                        "accepted": True,
                        "tokens": mock_tokens,
                    },
                ),
            ) as mock_esc:
                res_polish = chapter_actions.retranslate_chapter_preview(
                    work_dir,
                    "sky_path",
                    1,
                    mode="polish",
                    provider="anthropic",
                    model="claude-sonnet-5-5",
                )
            self.assertEqual(mock_esc.call_count, 1)
            self.assertEqual(res_polish["mode"], "polish")
            self.assertEqual(res_polish["after"], polished_text)
            self.assertEqual(res_polish["qa_after"], [])
            self.assertTrue(res_polish["diff_lines"])
            self.assertEqual(translated_path.read_bytes(), original_bytes)

            # 4. Mode: polish fallback when escalate_literary_paragraphs does not accept
            with patch.object(
                t_mod,
                "escalate_literary_paragraphs",
                return_value=(
                    res_retl["before"],
                    res_retl["qa_before"],
                    res_retl["word_count_before"],
                    res_retl["ratio_before"],
                    None,
                ),
            ), patch.object(
                t_mod,
                "translate_chapter",
                return_value={"translation": polished_text, "tokens": mock_tokens},
            ) as mock_polish_fb:
                res_polish_fb = chapter_actions.retranslate_chapter_preview(
                    work_dir,
                    "sky_path",
                    1,
                    mode="polish",
                    provider="anthropic",
                    model="claude-sonnet-5-5",
                )
            self.assertEqual(mock_polish_fb.call_count, 1)
            self.assertEqual(res_polish_fb["after"], polished_text)
            self.assertEqual(translated_path.read_bytes(), original_bytes)


if __name__ == "__main__":
    unittest.main()
