"""Offline unit and mocked end-to-end tests for src/06_factory.py and catalog.example.json."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
CATALOG_EXAMPLE_PATH = REPO_ROOT / "catalog.example.json"
FACTORY_PATH = REPO_ROOT / "src" / "06_factory.py"


def _write_sample_catalog(path: Path) -> Path:
    entries = [
        {
            "slug": "celestial_path",
            "zh_title": "苍穹问道",
            "en_title": "Celestial Path",
            "author": "林墨",
            "genre": "Xianxia",
            "book_id": "100001",
        },
        {
            "slug": "shadow_pavilion",
            "zh_title": "幽影阁",
            "en_title": "Shadow Pavilion",
            "author": "苏辰",
            "genre": "Mystery",
            "book_id": "100002",
        },
        {
            "slug": "iron_ledger",
            "zh_title": "铁账",
            "en_title": "The Iron Ledger",
            "author": "陈风",
            "genre": "Thriller",
            "book_id": "100003",
        },
        {
            "slug": "realm_awakening",
            "zh_title": "灵气觉醒：剑镇九州",
            "en_title": "Realm Awakening",
            "author": "寒山",
            "genre": "Action",
            "book_id": "100004",
        },
        {
            "slug": "star_forger",
            "zh_title": "星核铸剑，你管这叫炼器？？？",
            "en_title": "Star Forger",
            "author": "清河",
            "genre": "Fantasy",
            "book_id": "100005",
        },
        {
            "slug": "realm_invasion",
            "zh_title": "异界入侵：开局觉醒",
            "en_title": "Realm Invasion",
            "author": "白羽",
            "genre": "Sci-Fi",
            "book_id": "100006",
        },
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _load_factory_module():
    spec = importlib.util.spec_from_file_location("lorelock_factory", FACTORY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


factory = _load_factory_module()


def _write_chapters(path: Path, count: int) -> None:
    chapters = [
        {
            "index": idx,
            "title": f"第{idx}章 章节{idx}",
            "text": "林默走进古庙，灵气涌动。" * 10,
            "hanzi_count": 110,
        }
        for idx in range(1, count + 1)
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(chapters, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_story_bible(
    path: Path,
    *,
    recap_indices: list[int],
    characters: list[dict] | None = None,
    lore_entries: list[dict] | None = None,
    hierarchies: list[dict] | None = None,
) -> None:
    if characters is None:
        characters = [
            {
                "zh": "林默",
                "en": "Lin Mo",
                "aliases": ["阿默"],
                "gender": "male",
                "role": "Protagonist",
                "address_notes": "Keep Lin Mo.",
                "speech_style": "calm, observant",
            }
        ]
    if hierarchies is None:
        hierarchies = [
            {
                "name": "Cultivation",
                "tiers": [
                    {"order": 1, "zh": "炼气", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                ],
            }
        ]
    if lore_entries is None:
        lore_entries = [
            {
                "topic": "locations",
                "zh": "镇妖关",
                "en": "Demon-Suppressing Pass",
                "usage_note": "Border fortress",
            }
        ]
    bible = {
        "world_profile": {
            "genre": "Xuanhuan",
            "tone": "Tense",
            "naming_rules": "Pinyin for names, English for titles",
            "discovered_topics": ["locations", "cultivation"],
        },
        "characters": characters,
        "hierarchies": hierarchies,
        "lore_entries": lore_entries,
        "chapter_recaps": [
            {"index": idx, "recap": f"Lin Mo advances in chapter {idx}."}
            for idx in recap_indices
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(bible, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_translated_json(
    path: Path,
    *,
    count: int,
    passed: int,
    healed: int,
    flagged: int,
    cost_usd: float,
) -> None:
    chapters = []
    for idx in range(1, count + 1):
        chapters.append(
            {
                "index": idx,
                "source_title": f"第{idx}章",
                "hanzi_count": 100,
                "word_count": 75,
                "completeness_ratio": 0.75,
                "qa_status": "auto_healed" if idx <= healed else "passed_first_try",
                "retries": 1 if idx <= healed else 0,
                "initial_qa_issues": [],
                "qa_issues": [],
                "tokens": {"input": 1000, "output": 300, "thought": 0},
                "translation": f"## Chapter {idx}: Test\n\nTranslated prose for chapter {idx}.",
            }
        )
    payload = {
        "metadata": {
            "provider": "anthropic",
            "model": "claude-haiku-5-5",
            "total_chapters": count,
            "qa_summary": {
                "passed_first_try": passed,
                "auto_healed": healed,
                "flagged": flagged,
            },
            "tokens": {
                "input": 1000 * count,
                "output": 300 * count,
                "thought": 0,
                "cached_input": 400 * count,
                "cache_write_input": 100 * count,
            },
            "estimated_cost_usd": cost_usd,
        },
        "chapters": chapters,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class TestCatalogAndInboxMatching(unittest.TestCase):
    def test_catalog_example_and_loader_schema(self):
        example_catalog = factory.load_catalog(CATALOG_EXAMPLE_PATH)
        self.assertEqual(example_catalog, [])

        with tempfile.TemporaryDirectory() as tmp:
            catalog_path = _write_sample_catalog(Path(tmp) / "catalog.json")
            catalog = factory.load_catalog(catalog_path)
            self.assertEqual(len(catalog), 6)
            slugs = {entry["slug"] for entry in catalog}
            self.assertEqual(len(slugs), 6)
            required_keys = {"slug", "zh_title", "en_title", "author", "genre", "book_id"}
            for entry in catalog:
                self.assertEqual(set(entry.keys()), required_keys)
                self.assertTrue(entry["slug"])
                self.assertTrue(entry["zh_title"])
                self.assertTrue(entry["en_title"])

            by_slug = {e["slug"]: e for e in catalog}
            self.assertEqual(by_slug["celestial_path"]["book_id"], "100001")
            self.assertEqual(by_slug["star_forger"]["author"], "清河")
            self.assertEqual(
                by_slug["star_forger"]["zh_title"],
                "星核铸剑，你管这叫炼器？？？",
            )
            self.assertEqual(by_slug["realm_awakening"]["zh_title"], "灵气觉醒：剑镇九州")
            self.assertEqual(by_slug["realm_awakening"]["author"], "寒山")

    def test_inbox_matching_exact_prefix_author_slug_and_unlisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog_path = _write_sample_catalog(Path(tmp) / "catalog.json")
            catalog = factory.load_catalog(catalog_path)

            # 1. Exact Chinese title
            m1 = factory.match_filename_to_catalog("苍穹问道.txt", catalog)
            self.assertEqual(m1["slug"], "celestial_path")
            self.assertEqual(m1["en_title"], "Celestial Path")
            self.assertEqual(m1["author"], "林墨")

            # 2. Title - Author.txt with prefix before colon
            m2 = factory.match_filename_to_catalog("异界入侵 - 白羽.txt", catalog)
            self.assertEqual(m2["slug"], "realm_invasion")
            self.assertEqual(m2["author"], "白羽")

            # 3. Exact full title & colon-prefix matching for realm_awakening and star_forger
            m3 = factory.match_filename_to_catalog("灵气觉醒：剑镇九州.txt", catalog)
            self.assertEqual(m3["slug"], "realm_awakening")
            self.assertEqual(m3["author"], "寒山")

            m3_prefix = factory.match_filename_to_catalog("灵气觉醒 - 寒山.txt", catalog)
            self.assertEqual(m3_prefix["slug"], "realm_awakening")

            m4 = factory.match_filename_to_catalog("星核铸剑，你管这叫炼器？？？.txt", catalog)
            self.assertEqual(m4["slug"], "star_forger")
            self.assertEqual(m4["author"], "清河")

            # 4. Prefix before colon with parsed author when catalog entry author is empty
            synthetic_catalog = [
                {
                    "slug": "custom_gaowu",
                    "zh_title": "高武：开局觉醒",
                    "en_title": "High Martial",
                    "author": "",
                    "genre": "Action",
                    "book_id": "",
                },
                {
                    "slug": "custom_gaowu_era",
                    "zh_title": "高武纪元",
                    "en_title": "High Martial Era",
                    "author": "清风",
                    "genre": "Action",
                    "book_id": "",
                },
            ]
            m4_syn_exact = factory.match_filename_to_catalog("高武纪元.txt", synthetic_catalog)
            self.assertEqual(m4_syn_exact["slug"], "custom_gaowu_era")
            m4_syn_prefix = factory.match_filename_to_catalog("高武 - 神秘作者.txt", synthetic_catalog)
            self.assertEqual(m4_syn_prefix["slug"], "custom_gaowu")
            self.assertEqual(m4_syn_prefix["author"], "神秘作者")

            # 5. Slug match
            m5 = factory.match_filename_to_catalog("shadow_pavilion_raw.txt", catalog)
            self.assertEqual(m5["slug"], "shadow_pavilion")

            # 6. Unlisted Chinese Title - Author fallback
            m6 = factory.match_filename_to_catalog("无名秘境 - 张三.txt", catalog)
            self.assertTrue(m6["slug"].startswith("novel_"))
            self.assertEqual(m6["zh_title"], "无名秘境")
            self.assertEqual(m6["author"], "张三")

            # 7. Unlisted ASCII Title - Author fallback
            m7 = factory.match_filename_to_catalog("My Cool Novel - Jane Doe.txt", catalog)
            self.assertEqual(m7["slug"], "my_cool_novel")
            self.assertEqual(m7["author"], "Jane Doe")

    def test_is_inbox_file_ready_skips_temp_and_empty_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ready = root / "苍穹问道.txt"
            ready.write_text("第一章 开始\n正文", encoding="utf-8")
            part_file = root / "幽影阁.txt.part"
            part_file.write_text("partial", encoding="utf-8")
            tmp_txt = root / "幽影阁.tmp.txt"
            tmp_txt.write_text("temp", encoding="utf-8")
            empty_txt = root / "empty.txt"
            empty_txt.write_text("", encoding="utf-8")

            self.assertTrue(factory.is_inbox_file_ready(ready))
            self.assertFalse(factory.is_inbox_file_ready(part_file))
            self.assertFalse(factory.is_inbox_file_ready(tmp_txt))
            self.assertFalse(factory.is_inbox_file_ready(empty_txt))


class TestPass1QAGate(unittest.TestCase):
    def test_pass1_qa_gate_pass_with_warning_and_hard_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapters_path = root / "chapters.json"
            _write_chapters(chapters_path, 20)

            # Passing bible (100% recaps, 1 char, no 1-char lore/aliases, 1 wordy lore warning)
            good_bible = root / "good_bible.json"
            _write_story_bible(
                good_bible,
                recap_indices=list(range(1, 21)),
                lore_entries=[
                    {
                        "topic": "skills",
                        "zh": "天道九重剑诀",
                        "en": "Heavenly Dao Ninefold Sword Art",
                        "usage_note": "Sword technique",
                    }
                ],
            )
            good_res = factory.evaluate_pass1_qa(good_bible, chapters_path)
            self.assertTrue(good_res["passed"])
            self.assertEqual(good_res["status"], "PASS1_QA_PASSED")
            self.assertEqual(good_res["wordy_lore_count"], 1)
            self.assertEqual(len(good_res["warnings"]), 1)

            # Hard-fail: <95% recap coverage (18/20 = 90%)
            low_recap_bible = root / "low_recap_bible.json"
            _write_story_bible(low_recap_bible, recap_indices=list(range(1, 19)))
            low_res = factory.evaluate_pass1_qa(low_recap_bible, chapters_path)
            self.assertFalse(low_res["passed"])
            self.assertEqual(low_res["status"], "PASS1_QA_FAILED")

            # Hard-fail: 1-char lore trap
            one_char_lore_bible = root / "one_char_lore.json"
            _write_story_bible(
                one_char_lore_bible,
                recap_indices=list(range(1, 21)),
                lore_entries=[
                    {"topic": "misc", "zh": "剑", "en": "Sword", "usage_note": "Trap"}
                ],
            )
            lore_fail = factory.evaluate_pass1_qa(one_char_lore_bible, chapters_path)
            self.assertFalse(lore_fail["passed"])
            self.assertEqual(lore_fail["one_char_lore_count"], 1)

            # Hard-fail: 1-char alias trap
            one_char_alias_bible = root / "one_char_alias.json"
            _write_story_bible(
                one_char_alias_bible,
                recap_indices=list(range(1, 21)),
                characters=[
                    {
                        "zh": "林默",
                        "en": "Lin Mo",
                        "aliases": ["默"],
                        "gender": "male",
                        "role": "MC",
                        "address_notes": "",
                        "speech_style": "calm",
                    }
                ],
            )
            alias_fail = factory.evaluate_pass1_qa(one_char_alias_bible, chapters_path)
            self.assertFalse(alias_fail["passed"])
            self.assertEqual(alias_fail["one_char_alias_count"], 1)

            # Hard-fail: 0 characters
            zero_char_bible = root / "zero_char.json"
            _write_story_bible(
                zero_char_bible,
                recap_indices=list(range(1, 21)),
                characters=[],
            )
            char_fail = factory.evaluate_pass1_qa(zero_char_bible, chapters_path)
            self.assertFalse(char_fail["passed"])
            self.assertEqual(char_fail["character_count"], 0)


class TestFactoryOrchestration(unittest.TestCase):
    def test_mocked_e2e_orchestration_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path = _write_sample_catalog(root / "catalog.json")
            inbox = root / "raw" / "_inbox"
            inbox.mkdir(parents=True)
            library = root / "library"
            state_file = root / "work" / "factory_state.json"

            # Drop one catalog novel and one part file that should be ignored
            novel_file = inbox / "苍穹问道.txt"
            novel_file.write_text("第1章 问道之始\n正文内容" * 20, encoding="utf-8")
            (inbox / "幽影阁.txt.part").write_text("downloading", encoding="utf-8")

            recorded_cmds: list[list[str]] = []

            def fake_subprocess_run(cmd, **kwargs):
                recorded_cmds.append(list(cmd))
                script_name = Path(cmd[1]).name
                if script_name == "01_ingest.py":
                    out_idx = cmd.index("--out") + 1
                    _write_chapters(Path(cmd[out_idx]), 2)
                    return SimpleNamespace(
                        returncode=0,
                        stdout="PASS: sliced=2\n",
                    )
                if script_name == "02_story_bible.py":
                    out_idx = cmd.index("--out") + 1
                    _write_story_bible(Path(cmd[out_idx]), recap_indices=[1, 2])
                    return SimpleNamespace(
                        returncode=0,
                        stdout=(
                            "Counts: characters=1, hierarchies=1 (2 tiers), lore_entries=1, recaps=2\n"
                            "Tokens: input=20000, output=4000, thought=500\n"
                            "  Tokens [anchor: claude-sonnet-5-5]: input=10000, output=2000, thought=300\n"
                            "  Tokens [worker: claude-haiku-5-5]: input=10000, output=2000, thought=200\n"
                        ),
                    )
                if script_name == "03_translate.py":
                    out_json = Path(cmd[cmd.index("--out-json") + 1])
                    out_md = Path(cmd[cmd.index("--out-md") + 1])
                    out_epub = Path(cmd[cmd.index("--out-epub") + 1])
                    _write_translated_json(
                        out_json, count=2, passed=1, healed=1, flagged=0, cost_usd=0.0125
                    )
                    out_md.write_text("## Chapter 1\n\nHello\n", encoding="utf-8")
                    out_epub.write_bytes(b"PK\x03\x04mock-epub")
                    return SimpleNamespace(
                        returncode=0,
                        stdout=(
                            "Chapters translated: 2\n"
                            "QA results: passed_first_try=1, auto_healed=1, flagged=0\n"
                            "Tokens: input=2000, output=600, thought=0, cached_input=800, cache_write_input=200\n"
                            "Estimated cost: $0.0125 USD (provider=anthropic)\n"
                        ),
                    )
                if script_name == "05_audit.py":
                    return SimpleNamespace(
                        returncode=0,
                        stdout=(
                            "=== LoreLock Post-Run Audit ===\n"
                            "Chapters: 2 (indices 1..2)\n"
                            "Completeness ratio: median=0.750, min=0.750, max=0.750 (low < 0.38: 0)\n"
                            "Leftover Hanzi: 0 chapter(s), 0 char(s)\n"
                            "Missing '## Chapter N:' headers: 0\n"
                            "Refusal/summary hits: 0 | AI-chatter hits: 0\n"
                            "Trailing promo/author-note hits: 0\n"
                            "Healed paragraph-seam outliers: 0\n"
                            "Literal idiom calques: 0\n"
                        ),
                    )
                raise AssertionError(f"Unexpected script invoked: {cmd}")

            argv = [
                "--catalog",
                str(catalog_path),
                "--inbox",
                str(inbox),
                "--library-dir",
                str(library),
                "--state-file",
                str(state_file),
                "--budget-cap",
                "95.0",
                "--max-pass2-workers",
                "2",
            ]

            with patch.object(factory.subprocess, "run", side_effect=fake_subprocess_run):
                exit_code = factory.main(argv)

            self.assertEqual(exit_code, 0)
            self.assertFalse(novel_file.exists())
            staged_txt = root / "raw" / "celestial_path" / "celestial_path.txt"
            self.assertTrue(staged_txt.is_file())
            self.assertTrue((inbox / "幽影阁.txt.part").is_file())

            # Verify exact subprocess arguments
            self.assertEqual(len(recorded_cmds), 4)
            ingest_cmd, pass1_cmd, pass2_cmd, audit_cmd = recorded_cmds
            self.assertIn("--slice", ingest_cmd)
            self.assertEqual(ingest_cmd[ingest_cmd.index("--slice") + 1], "all")

            self.assertIn("--anchor-model", pass1_cmd)
            self.assertEqual(
                pass1_cmd[pass1_cmd.index("--anchor-model") + 1], "claude-sonnet-5-5"
            )
            self.assertEqual(
                pass1_cmd[pass1_cmd.index("--model") + 1], "claude-haiku-5-5"
            )
            self.assertEqual(
                pass1_cmd[pass1_cmd.index("--anchor-batch-size") + 1], "50"
            )
            self.assertEqual(pass1_cmd[pass1_cmd.index("--batch-size") + 1], "25")
            self.assertIn("--resume", pass1_cmd)

            self.assertIn("--batch", pass2_cmd)
            self.assertEqual(
                pass2_cmd[pass2_cmd.index("--batch-chunk-size") + 1], "2000"
            )
            self.assertEqual(
                pass2_cmd[pass2_cmd.index("--model") + 1], "claude-haiku-5-5"
            )
            self.assertEqual(
                pass2_cmd[pass2_cmd.index("--title") + 1], "Celestial Path"
            )
            self.assertEqual(
                pass2_cmd[pass2_cmd.index("--author") + 1], "林墨"
            )
            self.assertIn("--fail-on-critical", audit_cmd)

            # Verify artifacts
            epub_lib = library / "celestial_path.epub"
            report_md = root / "work" / "celestial_path" / "REPORT.md"
            factory_log = root / "work" / "celestial_path" / "factory.log"
            dashboard_md = root / "work" / "FACTORY_DASHBOARD.md"
            self.assertTrue(epub_lib.is_file())
            self.assertTrue(report_md.is_file())
            self.assertTrue(factory_log.is_file())
            self.assertTrue(state_file.is_file())
            self.assertTrue(dashboard_md.is_file())

            state_data = json.loads(state_file.read_text(encoding="utf-8"))
            book_state = state_data["books"]["celestial_path"]
            self.assertEqual(book_state["status"], "COMPLETED")
            self.assertEqual(book_state["audit"]["status"], "PASS")
            self.assertGreater(book_state["costs"]["pass1_anchor_usd"], 0.0)
            self.assertGreater(book_state["costs"]["pass1_worker_usd"], 0.0)
            self.assertEqual(book_state["costs"]["pass2_usd"], 0.0125)
            self.assertGreater(state_data["cumulative_spend_usd"], 0.0125)

            report_text = report_md.read_text(encoding="utf-8")
            self.assertIn("Celestial Path", report_text)
            self.assertIn("PASS1_QA_PASSED", report_text)
            self.assertIn("claude-sonnet-5-5", report_text)

            dashboard_text = dashboard_md.read_text(encoding="utf-8")
            self.assertIn("celestial_path", dashboard_text)
            self.assertIn("COMPLETED", dashboard_text)

            # Re-run: resume should skip all 4 subprocesses completely
            recorded_cmds.clear()
            with patch.object(factory.subprocess, "run", side_effect=fake_subprocess_run):
                exit_code_2 = factory.main(argv)
            self.assertEqual(exit_code_2, 0)
            self.assertEqual(recorded_cmds, [])

    def test_pass1_qa_hard_fail_skips_pass2_and_audit_failure_is_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path = _write_sample_catalog(root / "catalog.json")
            inbox = root / "raw" / "_inbox"
            inbox.mkdir(parents=True)
            library = root / "library"
            state_file = root / "work" / "factory_state.json"

            # Book 1: will fail Pass 1 QA (1-char lore)
            (inbox / "幽影阁.txt").write_text("第1章\n内容" * 10, encoding="utf-8")
            # Book 2: will pass Pass 1 QA, run Pass 2, and get non-zero AUDIT exit
            (inbox / "铁账.txt").write_text("第1章\n内容" * 10, encoding="utf-8")

            invoked: list[tuple[str, str]] = []

            def fake_run(cmd, **kwargs):
                script = Path(cmd[1]).name
                slug = Path(cmd[cmd.index("--out") + 1] if "--out" in cmd else cmd[cmd.index("--out-json") + 1] if "--out-json" in cmd else cmd[cmd.index("--in-json") + 1]).parent.name
                invoked.append((slug, script))
                if script == "01_ingest.py":
                    _write_chapters(Path(cmd[cmd.index("--out") + 1]), 2)
                    return SimpleNamespace(returncode=0, stdout="PASS\n")
                if script == "02_story_bible.py":
                    out_path = Path(cmd[cmd.index("--out") + 1])
                    if slug == "shadow_pavilion":
                        _write_story_bible(
                            out_path,
                            recap_indices=[1, 2],
                            lore_entries=[
                                {"topic": "misc", "zh": "影", "en": "Shadow", "usage_note": "Trap"}
                            ],
                        )
                    else:
                        _write_story_bible(out_path, recap_indices=[1, 2])
                    return SimpleNamespace(
                        returncode=0,
                        stdout="  Tokens [anchor: claude-sonnet-5-5]: input=100, output=50, thought=0\n",
                    )
                if script == "03_translate.py":
                    out_json = Path(cmd[cmd.index("--out-json") + 1])
                    out_md = Path(cmd[cmd.index("--out-md") + 1])
                    out_epub = Path(cmd[cmd.index("--out-epub") + 1])
                    _write_translated_json(
                        out_json, count=2, passed=2, healed=0, flagged=0, cost_usd=0.005
                    )
                    out_md.write_text("## Chapter 1\n\nHi\n", encoding="utf-8")
                    out_epub.write_bytes(b"EPUB")
                    return SimpleNamespace(
                        returncode=0,
                        stdout=(
                            "QA results: passed_first_try=2, auto_healed=0, flagged=0\n"
                            "Tokens: input=500, output=200, thought=0\n"
                            "Estimated cost: $0.0050 USD (provider=anthropic)\n"
                        ),
                    )
                if script == "05_audit.py":
                    return SimpleNamespace(
                        returncode=1,
                        stdout=(
                            "Completeness ratio: median=0.750, min=0.750, max=0.750 (low < 0.38: 0)\n"
                            "Leftover Hanzi: 1 chapter(s), 3 char(s)\n"
                            "Missing '## Chapter N:' headers: 0\n"
                            "Refusal/summary hits: 0 | AI-chatter hits: 0\n"
                        ),
                    )
                raise AssertionError(script)

            argv = [
                "--catalog",
                str(catalog_path),
                "--inbox",
                str(inbox),
                "--library-dir",
                str(library),
                "--state-file",
                str(state_file),
                "--max-pass2-workers",
                "1",
            ]
            with patch.object(factory.subprocess, "run", side_effect=fake_run):
                code = factory.main(argv)

            self.assertEqual(code, 0)
            self.assertNotIn(("shadow_pavilion", "03_translate.py"), invoked)
            state_data = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(
                state_data["books"]["shadow_pavilion"]["status"], "PASS1_QA_FAILED"
            )
            self.assertEqual(state_data["books"]["iron_ledger"]["status"], "COMPLETED")
            self.assertEqual(
                state_data["books"]["iron_ledger"]["audit"]["status"], "FAIL"
            )
            self.assertEqual(
                state_data["books"]["iron_ledger"]["audit"]["hanzi_leak_chapters"], 1
            )

    def test_budget_cap_pauses_remaining_books_and_dry_run_makes_no_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_path = _write_sample_catalog(root / "catalog.json")
            inbox = root / "raw" / "_inbox"
            inbox.mkdir(parents=True)
            library = root / "library"
            state_file = root / "work" / "factory_state.json"

            (inbox / "苍穹问道.txt").write_text("第1章\n内容" * 10, encoding="utf-8")
            (inbox / "幽影阁.txt").write_text("第1章\n内容" * 10, encoding="utf-8")

            # 1. Dry-run must not move files, write state, or invoke subprocess
            dry_argv = [
                "--catalog",
                str(catalog_path),
                "--inbox",
                str(inbox),
                "--library-dir",
                str(library),
                "--state-file",
                str(state_file),
                "--dry-run",
            ]
            with patch.object(factory.subprocess, "run") as mock_run:
                dry_code = factory.main(dry_argv)
            self.assertEqual(dry_code, 0)
            mock_run.assert_not_called()
            self.assertTrue((inbox / "苍穹问道.txt").is_file())
            self.assertFalse(state_file.exists())

            # 2. Budget cap of $0.05 with first book costing $0.06 pauses second book
            # Note: alphabetical slug order is celestial_path then shadow_pavilion.
            def expensive_run(cmd, **kwargs):
                script = Path(cmd[1]).name
                if script == "01_ingest.py":
                    _write_chapters(Path(cmd[cmd.index("--out") + 1]), 1)
                    return SimpleNamespace(returncode=0, stdout="PASS\n")
                if script == "02_story_bible.py":
                    _write_story_bible(Path(cmd[cmd.index("--out") + 1]), recap_indices=[1])
                    return SimpleNamespace(
                        returncode=0,
                        stdout="  Tokens [anchor: claude-sonnet-5-5]: input=30000, output=0, thought=0\n",
                    )
                if script == "03_translate.py":
                    out_json = Path(cmd[cmd.index("--out-json") + 1])
                    out_md = Path(cmd[cmd.index("--out-md") + 1])
                    out_epub = Path(cmd[cmd.index("--out-epub") + 1])
                    _write_translated_json(
                        out_json, count=1, passed=1, healed=0, flagged=0, cost_usd=0.01
                    )
                    out_md.write_text("## Chapter 1\n\nHi\n", encoding="utf-8")
                    out_epub.write_bytes(b"EPUB")
                    return SimpleNamespace(
                        returncode=0,
                        stdout=(
                            "QA results: passed_first_try=1, auto_healed=0, flagged=0\n"
                            "Tokens: input=500, output=100, thought=0\n"
                            "Estimated cost: $0.0100 USD (provider=anthropic)\n"
                        ),
                    )
                if script == "05_audit.py":
                    return SimpleNamespace(
                        returncode=0,
                        stdout=(
                            "Completeness ratio: median=0.750, min=0.750, max=0.750 (low < 0.38: 0)\n"
                            "Leftover Hanzi: 0 chapter(s), 0 char(s)\n"
                            "Missing '## Chapter N:' headers: 0\n"
                            "Refusal/summary hits: 0 | AI-chatter hits: 0\n"
                        ),
                    )
                raise AssertionError(script)

            budget_argv = [
                "--catalog",
                str(catalog_path),
                "--inbox",
                str(inbox),
                "--library-dir",
                str(library),
                "--state-file",
                str(state_file),
                "--budget-cap",
                "0.05",
                "--max-pass2-workers",
                "1",
            ]
            with patch.object(factory.subprocess, "run", side_effect=expensive_run):
                budget_code = factory.main(budget_argv)

            self.assertEqual(budget_code, 0)
            state_data = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(
                state_data["books"]["celestial_path"]["status"], "BUDGET_PAUSED"
            )
            self.assertEqual(
                state_data["books"]["shadow_pavilion"]["status"], "BUDGET_PAUSED"
            )

    def test_pass2_word_count_and_v25_audit_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tjson = Path(tmp) / "translated.json"
            tjson.write_text(
                json.dumps(
                    {
                        "metadata": {
                            "qa_summary": {"passed_first_try": 2, "auto_healed": 0, "flagged": 0},
                            "tokens": {"input": 100, "output": 50, "thought": 0},
                            "estimated_cost_usd": 0.001,
                        },
                        "chapters": [
                            {"index": 1, "english_word_count": 1200, "completeness_ratio": 0.72},
                            {"index": 2, "english_word_count": 1550, "completeness_ratio": 0.78},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            p2 = factory.parse_pass2_output_and_json("", tjson)
            self.assertEqual(p2["english_words"], 2750)

            v25_audit_stdout = (
                "=== LoreLock Post-Run Audit ===\n"
                "Chapters: 100 (indices 1..100)\n"
                "Completeness ratio: median=0.750, min=0.510, max=0.920 (low < 0.58: 3) | severe < 0.38: 1\n"
                "Leftover Hanzi: 0 chapter(s), 0 char(s)\n"
                "Missing '## Chapter N:' headers: 0\n"
                "Refusal/summary hits: 2 | AI-chatter hits: 1\n"
                "Paragraph deficits (< 72% raw, >=10p): 4\n"
                "Truncated endings: 1\n"
                "Formatting glitches: mid-body headers=2, doubled titles=1, untitled=3, full-width brackets=5, duplicate paragraphs=0\n"
                "Trailing promo/author-note hits: 0\n"
                "Healed paragraph-seam outliers: 1\n"
                "Literal idiom calques: 0\n"
            )
            parsed = factory.parse_audit_output(v25_audit_stdout, exit_code=1)
            self.assertEqual(parsed["status"], "FAIL")
            self.assertEqual(parsed["low_ratio_chapters"], 3)
            self.assertEqual(parsed["severe_low_ratio_chapters"], 1)
            self.assertEqual(parsed["ai_chatter_hits"], 1)
            self.assertEqual(parsed["paragraph_deficits"], 4)
            self.assertEqual(parsed["truncated_endings"], 1)
            self.assertEqual(parsed["formatting_glitches_total"], 11)
            self.assertEqual(parsed["critical_issues"], 11)

            report_md = factory.render_book_report(
                book_rec={
                    "meta": {"slug": "test_book", "en_title": "Test Book"},
                    "chapters_count": 2,
                    "english_words": p2["english_words"],
                    "pass1_qa": {},
                    "pass2_qa": p2,
                    "audit": parsed,
                    "costs": {},
                },
                work_book_dir=Path(tmp),
                library_epub_path=Path(tmp) / "test_book.epub",
            )
            self.assertIn("Total English Words:** 2,750", report_md)
            self.assertIn("Low Completeness Chapters (<0.58 / <0.38 severe):** 3 (1 severe)", report_md)
            self.assertIn("Paragraph Deficits / Truncated Endings / Formatting Glitches:** 4 / 1 / 11", report_md)


if __name__ == "__main__":
    unittest.main()
