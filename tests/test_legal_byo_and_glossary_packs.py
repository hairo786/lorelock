"""Tests for legal genre starter packs, stripped safe glossaries, per-book prompt caching, and BYO-only mode."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import glossary_packs  # noqa: E402
import llm_client  # noqa: E402
import qa_utils  # noqa: E402
from server import bible_api  # noqa: E402
from server.app import LoreLockServer  # noqa: E402

mod_story_bible = importlib.import_module("02_story_bible")
mod_translate = importlib.import_module("03_translate")


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _http_bytes(url: str) -> tuple[int, bytes, dict[str, str]]:
    req = urllib.request.Request(url, method="GET")
    with _NO_PROXY_OPENER.open(req, timeout=10) as resp:
        return resp.status, resp.read(), dict(resp.headers.items())


def _seed_server_workspace(root: Path) -> None:
    shutil.copytree(
        SRC_DIR,
        root / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
    (root / "library").mkdir(parents=True, exist_ok=True)
    (root / "web").mkdir(parents=True, exist_ok=True)
    (root / "web" / "index.html").write_text("<html></html>\n", encoding="utf-8")
    (root / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-test\n", encoding="utf-8")
    (root / "catalog.json").write_text(
        json.dumps(
            [
                {
                    "slug": "demo_xianxia",
                    "zh_title": "修仙测试",
                    "en_title": "Demo Cultivation",
                    "author": "Test Author",
                    "genre": "Xianxia",
                }
            ],
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    book_dir = root / "work" / "demo_xianxia"
    book_dir.mkdir(parents=True, exist_ok=True)
    (book_dir / "chapters.json").write_text(
        json.dumps(
            [
                {
                    "index": 1,
                    "title": "第一章 筑基",
                    "text": "韩立吞服丹药，终于突破到筑基期，成为宗门内门弟子。",
                },
                {
                    "index": 2,
                    "title": "第二章 秘境",
                    "text": "他带着储物袋与灵石进入秘境探险。",
                },
            ],
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


class TestGlossaryPacksAndSafeExport(unittest.TestCase):
    def test_builtin_packs_integrity_and_lang_filter(self) -> None:
        all_packs = glossary_packs.list_glossary_packs()
        self.assertEqual(len(all_packs), 6)
        zh_packs = glossary_packs.list_glossary_packs(lang="zh")
        self.assertEqual(len(zh_packs), 3)
        ja_packs = glossary_packs.list_glossary_packs(lang="ja")
        self.assertEqual([p["id"] for p in ja_packs], ["ja_isekai_fantasy"])
        ko_packs = glossary_packs.list_glossary_packs(lang="ko")
        self.assertEqual(len(ko_packs), 2)

        for summary in all_packs:
            pack = glossary_packs.get_glossary_pack(summary["id"])
            seen_en: dict[str, str] = {}
            for ladder in pack["hierarchies"]:
                for tier in ladder["tiers"]:
                    self.assertGreater(len(tier["zh"]), 1, f"1-char tier in {summary['id']}")
                    norm = qa_utils.normalize_brackets(tier["en"]).strip().lower()
                    self.assertNotIn(norm, seen_en, f"Collision in {summary['id']}: {norm}")
                    seen_en[norm] = tier["zh"]
            for entry in pack["lore_entries"]:
                self.assertGreater(len(entry["zh"]), 1, f"1-char lore in {summary['id']}")
                norm = qa_utils.normalize_brackets(entry["en"]).strip().lower()
                self.assertNotIn(norm, seen_en, f"Collision in {summary['id']}: {norm}")
                seen_en[norm] = entry["zh"]

    def test_safe_glossary_strips_recaps_bios_and_prose_roundtrip_csv(self) -> None:
        full_bible = {
            "world_profile": {
                "genre": "Xianxia",
                "tone": "Formal",
                "naming_rules": "Pinyin",
                "discovered_topics": ["realms", "sects"],
            },
            "characters": [
                {
                    "zh": "韩立",
                    "en": "Han Li",
                    "aliases": ["韩跑跑"],
                    "gender": "male",
                    "role": "Secretive protagonist who hoards pills",
                    "address_notes": "Called Junior Brother Han by seniors",
                    "speech_style": "cautious, terse",
                }
            ],
            "hierarchies": [
                {
                    "name": "Cultivation Realm",
                    "tiers": [
                        {"order": 1, "zh": "练气", "en": "Qi Condensation"},
                        {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                    ],
                }
            ],
            "lore_entries": [
                {
                    "topic": "sects",
                    "zh": "七玄门",
                    "en": "Seven Mysteries Sect",
                    "usage_note": "Mortal martial sect in Chapter 1 secret arc",
                }
            ],
            "chapter_recaps": [
                {"index": 1, "recap": "Han Li leaves home and joins the sect."},
            ],
        }

        safe = glossary_packs.export_safe_glossary(full_bible, book_title="RMJI")
        self.assertEqual(safe["schema"], glossary_packs.SAFE_GLOSSARY_SCHEMA)
        self.assertTrue(safe["recaps_omitted"])
        self.assertTrue(safe["prose_omitted"])
        self.assertNotIn("chapter_recaps", safe)
        self.assertEqual(
            set(safe["characters"][0].keys()),
            {"zh", "en", "aliases", "gender"},
        )
        self.assertEqual(
            set(safe["lore_entries"][0].keys()),
            {"topic", "zh", "en"},
        )

        csv_text = glossary_packs.safe_glossary_to_csv(safe)
        self.assertNotIn("Secretive protagonist", csv_text)
        self.assertNotIn("leaves home", csv_text)
        self.assertNotIn("Mortal martial sect", csv_text)

        parsed = glossary_packs.parse_safe_glossary_csv(csv_text)
        self.assertEqual(parsed["characters"][0]["zh"], "韩立")
        self.assertEqual(parsed["characters"][0]["en"], "Han Li")
        self.assertEqual(parsed["characters"][0]["aliases"], ["韩跑跑"])
        self.assertEqual(len(parsed["hierarchies"][0]["tiers"]), 2)
        self.assertEqual(parsed["lore_entries"][0]["en"], "Seven Mysteries Sect")

    def test_merge_preserves_locked_blocks_collisions_and_filters_chapters(self) -> None:
        pack = glossary_packs.get_glossary_pack("xianxia_cultivation")
        chapters = [
            {"index": 1, "title": "Ch1", "text": "主角服下丹药突破筑基期。"},
        ]
        filtered = glossary_packs.filter_glossary_to_chapters(pack, chapters)
        lore_zh = {e["zh"] for e in filtered["lore_entries"]}
        self.assertIn("丹药", lore_zh)
        self.assertNotIn("玉简", lore_zh)
        # Whole hierarchy ladder preserved when any tier matches
        self.assertEqual(len(filtered["hierarchies"]), 1)
        self.assertEqual(len(filtered["hierarchies"][0]["tiers"]), 9)

        existing = {
            "world_profile": {
                "genre": "Custom Xianxia",
                "tone": "",
                "naming_rules": "",
                "discovered_topics": ["alchemy"],
            },
            "characters": [],
            "hierarchies": [],
            "lore_entries": [
                {"topic": "alchemy", "zh": "仙丹", "en": "Elixir Pill", "usage_note": ""},
                {"topic": "sects", "zh": "宗门", "en": "Great Sect", "usage_note": ""},
            ],
            "chapter_recaps": [],
        }
        merged, stats = glossary_packs.merge_glossary_into_bible(
            existing, filtered, overwrite=False
        )
        # 宗门 kept as "Great Sect" (skipped_existing), 丹药 skipped due to "Elixir Pill" collision with 仙丹
        lore_map = {e["zh"]: e["en"] for e in merged["lore_entries"]}
        self.assertEqual(lore_map["宗门"], "Great Sect")
        self.assertNotIn("丹药", lore_map)
        self.assertGreaterEqual(stats["skipped_collisions"], 1)


class TestPass1SeedingAndPass2PromptCache(unittest.TestCase):
    def test_pass1_cli_seeding_injects_prompt_and_merges_matched_terms(self) -> None:
        captured_prompts: list[str] = []

        def fake_extract_story_bible(
            client: Any,
            chapters: list[dict],
            model: str = "claude-sonnet-5-5",
            provider: str = "gemini",
            base_url: str | None = None,
            skip_recaps: bool = False,
            service_tier: str = "standard",
            source_lang: str = "zh",
            seed_glossary_prompt: str = "",
        ) -> tuple[Any, tuple[int, int, int]]:
            captured_prompts.append(seed_glossary_prompt)
            bible = mod_story_bible.StoryBible(
                world_profile=mod_story_bible.WorldProfile(
                    genre="Xianxia",
                    tone="Epic",
                    naming_rules="Pinyin",
                    discovered_topics=["realms", "sects"],
                ),
                characters=[
                    mod_story_bible.CharacterEntry(
                        zh="韩立",
                        en="Han Li",
                        aliases=[],
                        gender="male",
                        role="Protagonist",
                        address_notes="Senior/Junior",
                    )
                ],
                hierarchies=[],
                lore_entries=[],
                chapter_recaps=[
                    mod_story_bible.ChapterRecap(
                        index=1,
                        recap="Han Li takes a pill and enters Foundation Establishment.",
                    )
                ],
            )
            return bible, (100, 50, 0)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters_path.write_text(
                json.dumps(
                    [
                        {
                            "index": 1,
                            "title": "第一章",
                            "text": "韩立服下丹药突破筑基期。",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            with (
                mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-test"}),
                mock.patch.object(
                    mod_story_bible, "extract_story_bible", side_effect=fake_extract_story_bible
                ),
            ):
                rc = mod_story_bible.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--provider",
                        "anthropic",
                        "--glossary-pack",
                        "xianxia_cultivation",
                        "--no-lint",
                        "--no-resume",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(len(captured_prompts), 1)
            self.assertIn("SEEDED LOCKED GLOSSARY", captured_prompts[0])
            self.assertIn("筑基=Foundation Establishment", captured_prompts[0])

            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["hierarchies"]), 1)
            lore_zh = {e["zh"] for e in saved["lore_entries"]}
            self.assertIn("丹药", lore_zh)
            self.assertNotIn("玉简", lore_zh)

    def test_pass2_book_cache_prefix_and_anthropic_cache_blocks(self) -> None:
        bible = {
            "world_profile": {
                "genre": "Xianxia",
                "tone": "Mythic",
                "naming_rules": "Pinyin",
            },
            "characters": [
                {
                    "zh": f"角色{i}",
                    "en": f"Character {i}",
                    "aliases": [f"别名{i}"],
                    "gender": "male",
                    "role": "Supporting cast",
                    "address_notes": "Standard address",
                    "speech_style": "calm, measured",
                }
                for i in range(1, 25)
            ],
            "hierarchies": [
                {
                    "name": "Cultivation Realm",
                    "tiers": [
                        {"order": 1, "zh": "练气", "en": "Qi Condensation"},
                        {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                    ],
                }
            ],
            "lore_entries": [
                {
                    "topic": "sects",
                    "zh": f"宗门{i}",
                    "en": f"Sect {i}",
                    "usage_note": "Major sect",
                }
                for i in range(1, 25)
            ],
            "chapter_recaps": [
                {"index": 1, "recap": "TOP_SECRET_RECAP_SHOULD_NOT_BE_CACHED"}
            ],
        }

        prefix = mod_translate.build_book_cache_prefix(bible)
        self.assertGreaterEqual(len(prefix), mod_translate.MIN_BOOK_CACHE_CHARS)
        self.assertNotIn("TOP_SECRET_RECAP_SHOULD_NOT_BE_CACHED", prefix)
        self.assertIn("Cultivation Realm", prefix)
        self.assertIn("Character 1", prefix)

        capped = mod_translate.build_book_cache_prefix(bible, max_chars=250)
        self.assertLessEqual(len(capped), 250)

        blocks_default = llm_client.build_anthropic_system_blocks("SYS_PROMPT")
        self.assertEqual(len(blocks_default), 1)
        self.assertEqual(blocks_default[0]["cache_control"], {"type": "ephemeral"})

        blocks_cached = llm_client.build_anthropic_system_blocks("SYS_PROMPT", prefix)
        self.assertEqual(len(blocks_cached), 2)
        self.assertNotIn("cache_control", blocks_cached[0])
        self.assertEqual(blocks_cached[1]["text"], prefix)
        self.assertEqual(blocks_cached[1]["cache_control"], {"type": "ephemeral"})

        reqs = mod_translate.build_anthropic_batch_requests(
            chapters=[{"index": 1, "title": "第一章", "text": "角色1进入宗门1。"}],
            bible=bible,
            recap_by_index={},
            model="claude-haiku-5-5",
        )
        self.assertEqual(len(reqs), 1)
        sys_blocks = reqs[0]["params"]["system"]
        self.assertEqual(len(sys_blocks), 2)
        self.assertEqual(sys_blocks[1]["cache_control"], {"type": "ephemeral"})


class TestServerGlossaryApisAndByoMode(unittest.TestCase):
    def test_server_glossary_endpoints_and_byo_only_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_server_workspace(root)

            with LoreLockServer(root, host="127.0.0.1", port=0, byo_only=True) as srv:
                base = f"http://127.0.0.1:{srv.port}"

                # 1. Health reflects byo_only=True
                st, health = _http_json(f"{base}/api/health")
                self.assertEqual(st, 200)
                self.assertTrue(health["byo_only"])

                # 2. Deleted scraper / discovery / tracker / offline routes return 404
                for method, path, body in (
                    ("GET", "/api/scrapers", None),
                    ("GET", "/api/discovery/sources", None),
                    ("GET", "/api/tracker", None),
                    ("GET", "/api/offline/status", None),
                ):
                    code, _err_payload = _http_json(f"{base}{path}", method=method, body=body)
                    self.assertEqual(code, 404, f"Expected 404 for removed route {path}")

                # 3. Local BYO acquire preview/import + inbox upload still work
                code, prev_res = _http_json(
                    f"{base}/api/acquire/preview",
                    method="POST",
                    body={
                        "filename": "byo_sample.txt",
                        "content": "第一章 启程\n这是用户自己上传的小说文本。\n",
                    },
                )
                self.assertEqual(code, 200)
                self.assertGreaterEqual(int(prev_res.get("chapter_count") or 1), 1)

                code, imp_book = _http_json(
                    f"{base}/api/acquire/import",
                    method="POST",
                    body={
                        "mode": "paste",
                        "slug": "byo_uploaded",
                        "en_title": "BYO Uploaded",
                        "text": "第一章 启程\n这是用户自己上传的小说文本。\n",
                    },
                )
                self.assertIn(code, (200, 201))
                self.assertEqual(imp_book.get("slug"), "byo_uploaded")

                code, up_res = _http_json(
                    f"{base}/api/inbox/upload",
                    method="POST",
                    body={
                        "filename": "my_novel.txt",
                        "content": "第一章 启程\n这是用户自己上传的小说文本。\n",
                    },
                )
                self.assertIn(code, (200, 201))
                self.assertTrue(up_res.get("filename") or up_res.get("path") or up_res.get("saved"))

                # 4. Glossary packs list & detail
                code, packs_res = _http_json(f"{base}/api/glossary-packs?lang=zh")
                self.assertEqual(code, 200)
                self.assertEqual(packs_res["count"], 3)

                code, pack_detail = _http_json(f"{base}/api/glossary-packs/xianxia_cultivation")
                self.assertEqual(code, 200)
                self.assertEqual(pack_detail["pack"]["id"], "xianxia_cultivation")

                # 5. Apply pack before story_bible.json exists
                code, apply_res = _http_json(
                    f"{base}/api/books/demo_xianxia/bible/apply-pack",
                    method="POST",
                    body={"pack_id": "xianxia_cultivation", "filter_to_chapters": True},
                )
                self.assertEqual(code, 200)
                self.assertTrue(apply_res["saved"])
                self.assertGreater(apply_res["stats"]["added_tiers"], 0)
                self.assertGreater(apply_res["stats"]["added_lore"], 0)

                # Add a recap + character with private bio to verify export strips them
                bible_api.upsert_character(
                    root / "work",
                    "demo_xianxia",
                    {
                        "zh": "韩立",
                        "en": "Han Li",
                        "aliases": ["韩跑跑"],
                        "gender": "male",
                        "role": "Private protagonist role bio",
                        "address_notes": "Private address note",
                        "speech_style": "cautious",
                    },
                )
                bible_api.update_recap(
                    root / "work",
                    "demo_xianxia",
                    1,
                    "Private chapter 1 recap text.",
                )

                # 6. Export Safe Glossary (JSON & CSV)
                code, safe_json = _http_json(
                    f"{base}/api/books/demo_xianxia/bible/export-glossary?format=json&download=0"
                )
                self.assertEqual(code, 200)
                self.assertEqual(safe_json["schema"], glossary_packs.SAFE_GLOSSARY_SCHEMA)
                self.assertNotIn("chapter_recaps", safe_json)
                self.assertNotIn("role", safe_json["characters"][0])

                code, csv_bytes, csv_headers = _http_bytes(
                    f"{base}/api/books/demo_xianxia/bible/export-glossary?format=csv"
                )
                self.assertEqual(code, 200)
                csv_text = csv_bytes.decode("utf-8")
                self.assertIn("attachment", csv_headers.get("Content-Disposition", ""))
                self.assertNotIn("Private chapter 1 recap text", csv_text)
                self.assertIn("韩立", csv_text)

                # 7. Import Safe Glossary (CSV)
                code, imp_res = _http_json(
                    f"{base}/api/books/demo_xianxia/bible/import-glossary",
                    method="POST",
                    body={
                        "csv": "section,group,order,source,target,aliases,gender\nlore,sects,,青云门,Azure Cloud Sect,,\n"
                    },
                )
                self.assertEqual(code, 200)
                self.assertEqual(imp_res["stats"]["added_lore"], 1)
                lore_map = {e["zh"]: e["en"] for e in imp_res["bible"]["lore_entries"]}
                self.assertEqual(lore_map["青云门"], "Azure Cloud Sect")


if __name__ == "__main__":
    unittest.main()
