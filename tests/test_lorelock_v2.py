"""Unit tests for LoreLock v2 pipeline (offline, mocked Gemini calls)."""

import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import anthropic
from google.genai import types
import openai
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ing = _load_module("lorelock_ingest", "src/01_ingest.py")
llm = _load_module("llm_client", "src/llm_client.py")
sb = _load_module("lorelock_story_bible", "src/02_story_bible.py")
tr = _load_module("lorelock_translate", "src/03_translate.py")
ep = _load_module("lorelock_export_epub", "src/04_export_epub.py")
aud = _load_module("lorelock_audit", "src/05_audit.py")


def _sample_bible() -> sb.StoryBible:
    return sb.StoryBible(
        world_profile=sb.WorldProfile(
            genre="LitRPG",
            tone="Pragmatic",
            naming_rules="Pinyin names, English realms",
            discovered_topics=["divine_realm", "talent"],
        ),
        characters=[
            sb.CharacterEntry(
                zh="杨凡",
                en="Yang Fan",
                aliases=["小凡"],
                gender="male",
                role="Protagonist",
                address_notes="Brother Yang by peers",
            )
        ],
        hierarchies=[
            sb.HierarchyLadder(
                name="Godhood Realm",
                tiers=[
                    sb.HierarchyTier(order=1, zh="半神", en="Demigod"),
                    sb.HierarchyTier(order=2, zh="一阶神明", en="First-Rank God"),
                ],
            )
        ],
        lore_entries=[
            sb.LoreEntry(
                topic="divine_realm",
                zh="神国",
                en="Divine Kingdom",
                usage_note="Internal cosmic domain",
            )
        ],
        chapter_recaps=[
            sb.ChapterRecap(index=1, recap="Recap 1"),
            sb.ChapterRecap(index=2, recap="Recap 2"),
            sb.ChapterRecap(index=3, recap="Recap 3"),
            sb.ChapterRecap(index=4, recap="Recap 4"),
        ],
    )


class TestStoryBibleV2(unittest.TestCase):
    def test_glossary_quality_rule_present_in_prompts(self) -> None:
        for prompt in (sb.SYSTEM_INSTRUCTION, sb.DELTA_SYSTEM_INSTRUCTION):
            self.assertIn("资源", prompt)
            self.assertIn("演化", prompt)
            self.assertIn("资源天赋", prompt)
            self.assertIn("SSS级天赋演化", prompt)

    def test_format_delta_prompt_includes_only_locked_and_last_3_recaps(self) -> None:
        bible = _sample_bible()
        batch = [{"index": 5, "title": "第五章", "text": "正文内容"}]
        prompt = sb._format_delta_prompt(bible, batch)

        self.assertIn("Yang Fan", prompt)
        self.assertIn("Divine Kingdom", prompt)
        self.assertIn("Recap 2", prompt)
        self.assertIn("Recap 3", prompt)
        self.assertIn("Recap 4", prompt)
        self.assertNotIn("Recap 1", prompt)
        self.assertIn("=== CHAPTER 5: 第五章 ===", prompt)

    def test_merge_story_bible_delta_preserves_locks_and_deduplicates(self) -> None:
        bible = _sample_bible()
        delta = sb.StoryBibleDelta(
            new_discovered_topics=["TALENT", "building"],
            new_characters=[
                # Attempt to rename locked character杨凡 -> should NOT overwrite `en`!
                sb.CharacterEntry(
                    zh="杨凡",
                    en="RENAMED YANG",
                    aliases=["老杨", "小凡"],
                    gender="female",
                    role="Changed",
                    address_notes="Changed",
                ),
                sb.CharacterEntry(
                    zh="张胖",
                    en="Zhang Pang",
                    aliases=["胖子", "胖子"],
                    gender="male",
                    role="Friend",
                    address_notes="Fatty Zhang",
                ),
            ],
            character_alias_updates=[
                sb.CharacterAliasUpdate(zh="杨凡", new_aliases=["杨董", "老杨"]),
            ],
            new_hierarchies=[
                sb.HierarchyLadder(
                    name="godhood realm",
                    tiers=[
                        # Duplicate zh with changed English -> must NOT overwrite locked tier
                        sb.HierarchyTier(order=1, zh="半神", en="Half-God"),
                        sb.HierarchyTier(order=3, zh="二阶神明", en="Second-Rank God"),
                    ],
                ),
                sb.HierarchyLadder(
                    name="Talent Grades",
                    tiers=[
                        sb.HierarchyTier(order=2, zh="SSS级", en="SSS-Grade"),
                        sb.HierarchyTier(order=1, zh="F级", en="F-Grade"),
                    ],
                ),
            ],
            new_lore_entries=[
                # Duplicate zh -> must keep Divine Kingdom
                sb.LoreEntry(
                    topic="divine_realm",
                    zh="神国",
                    en="God Country",
                    usage_note="Ignored",
                ),
                sb.LoreEntry(
                    topic="building",
                    zh="月亮井",
                    en="Moon Well",
                    usage_note="Produces Lunar Dew",
                ),
            ],
            chapter_recaps=[
                sb.ChapterRecap(index=4, recap="Duplicate recap 4 should be ignored"),
                sb.ChapterRecap(index=5, recap="Recap 5"),
            ],
        )

        merged = sb.merge_story_bible_delta(bible, delta)

        # World profile topics deduplicated case-insensitively
        self.assertEqual(
            merged.world_profile.discovered_topics,
            ["divine_realm", "talent", "building"],
        )

        # Locked character kept intact, new aliases appended without duplicates
        yang = next(c for c in merged.characters if c.zh == "杨凡")
        self.assertEqual(yang.en, "Yang Fan")
        self.assertEqual(yang.gender, "male")
        self.assertEqual(yang.aliases, ["小凡", "老杨", "杨董"])
        zhang = next(c for c in merged.characters if c.zh == "张胖")
        self.assertEqual(zhang.aliases, ["胖子"])

        # Hierarchy merged without overwriting locked zh -> en and sorted by order
        godhood = next(h for h in merged.hierarchies if h.name == "Godhood Realm")
        self.assertEqual([(t.zh, t.en) for t in godhood.tiers], [
            ("半神", "Demigod"),
            ("一阶神明", "First-Rank God"),
            ("二阶神明", "Second-Rank God"),
        ])
        grades = next(h for h in merged.hierarchies if h.name == "Talent Grades")
        self.assertEqual([(t.order, t.zh) for t in grades.tiers], [(1, "F级"), (2, "SSS级")])

        # Lore preserved
        lore_map = {e.zh: e.en for e in merged.lore_entries}
        self.assertEqual(lore_map["神国"], "Divine Kingdom")
        self.assertEqual(lore_map["月亮井"], "Moon Well")

        # Recaps deduplicated and sorted
        self.assertEqual(
            [(r.index, r.recap) for r in merged.chapter_recaps],
            [(1, "Recap 1"), (2, "Recap 2"), (3, "Recap 3"), (4, "Recap 4"), (5, "Recap 5")],
        )

    def test_rolling_batches_checkpoint_resume_and_collision_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters_path.write_text(
                json.dumps(
                    [
                        {"index": 1, "title": "Ch1", "text": "One"},
                        {"index": 2, "title": "Ch2", "text": "Two"},
                        {"index": 3, "title": "Ch3", "text": "Three"},
                    ]
                ),
                encoding="utf-8",
            )

            base_bible = sb.StoryBible(
                world_profile=sb.WorldProfile(
                    genre="Sci-Fi",
                    tone="Crisp",
                    naming_rules="Pinyin",
                    discovered_topics=["talent"],
                ),
                characters=[],
                hierarchies=[],
                lore_entries=[
                    sb.LoreEntry(topic="talent", zh="神力", en="Divine Power", usage_note="u1"),
                ],
                chapter_recaps=[
                    sb.ChapterRecap(index=1, recap="R1"),
                    sb.ChapterRecap(index=2, recap="R2"),
                ],
            )
            delta_bible = sb.StoryBibleDelta(
                new_discovered_topics=[],
                new_characters=[],
                character_alias_updates=[],
                new_hierarchies=[],
                new_lore_entries=[
                    # Deliberate English collision to verify collision resolution runs once after batches
                    sb.LoreEntry(topic="talent", zh="神威", en="Divine Power", usage_note="u2"),
                ],
                chapter_recaps=[sb.ChapterRecap(index=3, recap="R3")],
            )

            extract_calls = []
            delta_calls = []
            collision_calls = []
            lint_calls = []

            def fake_extract(_client, batch, model=sb.MODEL):
                extract_calls.append([c["index"] for c in batch])
                return base_bible, (10, 20, 5)

            def fake_delta(
                _client,
                _bible,
                batch,
                model=sb.MODEL,
                thinking_level=types.ThinkingLevel.MEDIUM,
            ):
                delta_calls.append([c["index"] for c in batch])
                return delta_bible, (8, 12, 3)

            def fake_resolve(_client, bible, collisions, model=sb.MODEL):
                collision_calls.append(list(collisions.keys()))
                for entry in bible.lore_entries:
                    if entry.zh == "神威":
                        entry.en = "Divine Might"
                return 1, 0, (4, 4, 1)

            def fake_lint(_client, _bible, model=sb.MODEL):
                lint_calls.append(model)
                return {"pruned_lore": 0, "pruned_aliases": 0, "refined_entries": 0}, (2, 2, 0)

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(sb.genai, "Client", return_value=SimpleNamespace()),
                patch.object(sb, "extract_story_bible", side_effect=fake_extract),
                patch.object(sb, "extract_story_bible_delta", side_effect=fake_delta),
                patch.object(sb, "resolve_collisions", side_effect=fake_resolve),
                patch.object(sb, "lint_story_bible", side_effect=fake_lint),
            ):
                # Run 1: batch size 2 -> batch 1 ([1,2]) + batch 2 ([3]), then 1 collision call + 1 lint call
                rc = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "2",
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertEqual(extract_calls, [[1, 2]])
                self.assertEqual(delta_calls, [[3]])
                self.assertEqual(collision_calls, [["divine power"]])
                self.assertEqual(lint_calls, [sb.MODEL])

                saved = json.loads(out_path.read_text(encoding="utf-8"))
                self.assertEqual([r["index"] for r in saved["chapter_recaps"]], [1, 2, 3])

                # Run 2 (resume=True default): all batches covered -> zero extract/delta/collision/lint calls
                extract_calls.clear()
                delta_calls.clear()
                collision_calls.clear()
                lint_calls.clear()
                rc2 = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "2",
                    ]
                )
                self.assertEqual(rc2, 0)
                self.assertEqual(extract_calls, [])
                self.assertEqual(delta_calls, [])
                self.assertEqual(collision_calls, [])
                self.assertEqual(lint_calls, [])

                # Run 3 (--no-resume): forces full re-extraction
                rc3 = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "2",
                        "--no-resume",
                    ]
                )
                self.assertEqual(rc3, 0)
                self.assertEqual(extract_calls, [[1, 2]])
                self.assertEqual(delta_calls, [[3]])
                self.assertEqual(lint_calls, [sb.MODEL])

    def test_sanitize_story_bible_aliases_and_splits(self) -> None:
        bible = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="Urban Fantasy",
                tone="Tense",
                naming_rules="Natural",
                discovered_topics=["factions", "realms"],
            ),
            characters=[
                sb.CharacterEntry(
                    zh="陈默",
                    en="Chen Mo",
                    aliases=["妈", "白", "8", "J", "A1", "Boss", "阿默", "老白", "阿默"],
                    gender="male",
                    role="Protagonist",
                    address_notes="Brother Mo",
                ),
                sb.CharacterEntry(
                    zh="白夜",
                    en="Bai Ye",
                    aliases=["王", "白夜", "老白", "Night", "白哥"],
                    gender="male",
                    role="Ally",
                    address_notes="Brother Bai",
                ),
            ],
            hierarchies=[
                sb.HierarchyLadder(
                    name="Disaster Levels",
                    tiers=[
                        sb.HierarchyTier(order=1, zh="一级", en="Rank 1"),
                        sb.HierarchyTier(order=2, zh="二级/三级", en="Rank 2/Rank 3"),
                        sb.HierarchyTier(order=3, zh="四级、五级", en="High Rank"),
                    ],
                )
            ],
            lore_entries=[
                sb.LoreEntry(
                    topic="factions",
                    zh="灰界/暗界",
                    en="Gray Realm/Dark Realm",
                    usage_note="Parallel worlds",
                ),
                sb.LoreEntry(
                    topic="factions",
                    zh="灰界、影界",
                    en="Shadow Domain",
                    usage_note="Duplicate first term should be deduplicated",
                ),
            ],
            chapter_recaps=[],
        )

        sanitized = sb.sanitize_story_bible(bible)

        # Single-char, bare ASCII alnum, self-name, duplicate, and cross-character ambiguous ('老白') removed
        chen = next(c for c in sanitized.characters if c.zh == "陈默")
        bai = next(c for c in sanitized.characters if c.zh == "白夜")
        self.assertEqual(chen.aliases, ["阿默"])
        self.assertEqual(bai.aliases, ["白哥"])

        # Hierarchy split preserves adjacent order and renumbers 1..N
        tiers = sanitized.hierarchies[0].tiers
        self.assertEqual(
            [(t.order, t.zh, t.en) for t in tiers],
            [
                (1, "一级", "Rank 1"),
                (2, "二级", "Rank 2"),
                (3, "三级", "Rank 3"),
                (4, "四级", "High Rank"),
                (5, "五级", "High Rank"),
            ],
        )

        # Lore split separates compound keys and deduplicates
        self.assertEqual(
            [(e.zh, e.en) for e in sanitized.lore_entries],
            [
                ("灰界", "Gray Realm"),
                ("暗界", "Dark Realm"),
                ("影界", "Shadow Domain"),
            ],
        )

    def test_cross_section_collision_detection_and_resolution(self) -> None:
        bible = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="Xianxia",
                tone="Epic",
                naming_rules="Pinyin",
                discovered_topics=["titles", "realms"],
            ),
            characters=[
                sb.CharacterEntry(
                    zh="皇帝",
                    en="The Emperor",
                    aliases=[],
                    gender="male",
                    role="Ruler",
                    address_notes="Your Majesty",
                ),
                sb.CharacterEntry(
                    zh="李明",
                    en="Li Ming",
                    aliases=[],
                    gender="male",
                    role="Hero",
                    address_notes="Li Ming",
                ),
                sb.CharacterEntry(
                    zh="黎明",
                    en="li ming",
                    aliases=[],
                    gender="male",
                    role="Rival",
                    address_notes="Li Ming (Rival)",
                ),
            ],
            hierarchies=[
                sb.HierarchyLadder(
                    name="Ranks",
                    tiers=[
                        sb.HierarchyTier(order=1, zh="神力", en="Divine Power"),
                    ],
                )
            ],
            lore_entries=[
                sb.LoreEntry(
                    topic="titles",
                    zh="皇帝",
                    en="Sovereign",
                    usage_note="Imperial title",
                ),
                sb.LoreEntry(
                    topic="realms",
                    zh="神威",
                    en="divine power",
                    usage_note="Authority",
                ),
            ],
            chapter_recaps=[],
        )

        collisions = sb.find_collisions(bible)
        self.assertIn("divine power", collisions)
        self.assertIn("zh_conflict:皇帝", collisions)
        self.assertIn("char_en_dup:li ming", collisions)

        captured = {}

        def fake_generate_content(*, model, contents, config):
            captured["model"] = model
            captured["contents"] = json.loads(contents)
            captured["thinking_level"] = config.thinking_config.thinking_level
            return SimpleNamespace(
                parsed=sb.CollisionResolution(
                    fixes=[
                        sb.CollisionFix(zh="神威", new_en="Divine Might", section="lore"),
                        sb.CollisionFix(zh="皇帝", new_en="The Emperor", section="all"),
                        sb.CollisionFix(zh="黎明", new_en="Li Ming (Dawn)", section="character"),
                    ]
                ),
                text="",
                usage_metadata=SimpleNamespace(
                    prompt_token_count=30,
                    candidates_token_count=15,
                    thoughts_token_count=5,
                ),
            )

        fake_client = SimpleNamespace(
            models=SimpleNamespace(generate_content=fake_generate_content)
        )
        resolved, remaining, tokens = sb.resolve_collisions(fake_client, bible, collisions)

        self.assertEqual(captured["thinking_level"], types.ThinkingLevel.MEDIUM)
        self.assertEqual(resolved, 3)
        self.assertEqual(remaining, 0)
        self.assertEqual(tokens, (30, 15, 5))
        self.assertEqual(next(e.en for e in bible.lore_entries if e.zh == "皇帝"), "The Emperor")
        self.assertEqual(next(e.en for e in bible.lore_entries if e.zh == "神威"), "Divine Might")
        self.assertEqual(next(c.en for c in bible.characters if c.zh == "黎明"), "Li Ming (Dawn)")

    def test_lint_story_bible_slice_patching_and_no_lint_flag(self) -> None:
        bible = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="Weird Fiction",
                tone="Eerie",
                naming_rules="Natural",
                discovered_topics=["realms", "system"],
            ),
            characters=[
                sb.CharacterEntry(
                    zh="陈桃",
                    en="Chen Tao",
                    aliases=["桃子", "小桃子", "妈"],
                    gender="female",
                    role="Sister",
                    address_notes="Tao",
                )
            ],
            hierarchies=[
                sb.HierarchyLadder(
                    name="Disaster Tiers",
                    tiers=[
                        sb.HierarchyTier(order=1, zh="一级", en="Tier 1 Disaster"),
                        sb.HierarchyTier(
                            order=2, zh="甲级", en="Grade A Air Defense Shelter"
                        ),
                    ],
                )
            ],
            lore_entries=[
                sb.LoreEntry(topic="realms", zh="道德", en="Morality", usage_note="Generic"),
                sb.LoreEntry(topic="realms", zh="灰界", en="Gray Realm", usage_note="World"),
                sb.LoreEntry(
                    topic="system",
                    zh="每日结算",
                    en="Comprehensive Daily Settlement",
                    usage_note="System panel",
                ),
                sb.LoreEntry(
                    topic="system",
                    zh="安全屋系统",
                    en="Safehouse System",
                    usage_note="Normal 5-char, 2-word entry excluded from slice",
                ),
            ],
            chapter_recaps=[],
        )

        captured_payload = {}
        captured_thinking = {}

        def fake_generate_content(*, model, contents, config):
            captured_payload.update(json.loads(contents))
            captured_thinking["level"] = config.thinking_config.thinking_level
            return SimpleNamespace(
                parsed=sb.StoryBibleLintPatch(
                    drop_lore_zh=["道德"],
                    prune_aliases=[
                        sb.AliasPrune(character_zh="陈桃", remove_aliases=["桃子", "妈"])
                    ],
                    refine_lore=[
                        sb.LoreRefinement(zh="每日结算", new_en="Daily Settlement")
                    ],
                    patch_hierarchy_tiers=[
                        sb.HierarchyTierPatch(
                            ladder_name="Disaster Tiers",
                            old_zh="一级",
                            new_zh="一级灾厄",
                            new_en="Tier 1 Disaster",
                        ),
                        sb.HierarchyTierPatch(
                            ladder_name="Disaster Tiers",
                            old_zh="甲级",
                            new_zh="",
                            new_en="Grade A",
                        ),
                    ],
                ),
                text="",
                usage_metadata=SimpleNamespace(
                    prompt_token_count=40,
                    candidates_token_count=20,
                    thoughts_token_count=6,
                ),
            )

        fake_client = SimpleNamespace(
            models=SimpleNamespace(generate_content=fake_generate_content)
        )
        stats, tokens = sb.lint_story_bible(fake_client, bible)

        self.assertEqual(captured_thinking["level"], types.ThinkingLevel.MEDIUM)
        self.assertEqual(tokens, (40, 20, 6))

        # High-risk slice excludes normal 5-char / 2-word lore ("安全屋系统") and 3-char alias ("小桃子")
        slice_lore_zh = {e["zh"] for e in captured_payload["lore_entries_high_risk"]}
        self.assertEqual(slice_lore_zh, {"道德", "灰界", "每日结算"})
        self.assertEqual(
            captured_payload["short_character_aliases"][0]["short_aliases"],
            ["桃子", "妈"],
        )

        self.assertEqual(
            stats, {"pruned_lore": 1, "pruned_aliases": 2, "refined_entries": 3}
        )
        self.assertEqual([e.zh for e in bible.lore_entries], ["灰界", "每日结算", "安全屋系统"])
        self.assertEqual(
            next(e.en for e in bible.lore_entries if e.zh == "每日结算"),
            "Daily Settlement",
        )
        self.assertEqual(bible.characters[0].aliases, ["小桃子"])
        self.assertEqual(
            [(t.zh, t.en) for t in bible.hierarchies[0].tiers],
            [("一级灾厄", "Tier 1 Disaster"), ("甲级", "Grade A")],
        )

        # --no-lint opt-out skips lint_story_bible in main()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters_path.write_text(
                json.dumps([{"index": 1, "title": "Ch1", "text": "内容"}]),
                encoding="utf-8",
            )
            base_bible = _sample_bible().model_copy(
                update={"chapter_recaps": [sb.ChapterRecap(index=1, recap="R1")]}
            )
            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(sb.genai, "Client", return_value=SimpleNamespace()),
                patch.object(
                    sb, "extract_story_bible", return_value=(base_bible, (10, 10, 0))
                ),
                patch.object(sb, "lint_story_bible") as mock_lint,
            ):
                rc = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--no-lint",
                    ]
                )
            self.assertEqual(rc, 0)
            mock_lint.assert_not_called()

    def test_missing_recap_backfill_triggered_on_batch1_and_delta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters_path.write_text(
                json.dumps(
                    [
                        {"index": 1, "title": "Ch1", "text": "One"},
                        {"index": 2, "title": "Ch2", "text": "Two"},
                        {"index": 3, "title": "Ch3", "text": "Three"},
                        {"index": 4, "title": "Ch4", "text": "Four"},
                    ]
                ),
                encoding="utf-8",
            )

            # Batch 1 omits chapter 2; delta batch omits chapter 4
            base_bible = sb.StoryBible(
                world_profile=sb.WorldProfile(
                    genre="Sci-Fi",
                    tone="Crisp",
                    naming_rules="Pinyin",
                    discovered_topics=["talent"],
                ),
                characters=[
                    sb.CharacterEntry(
                        zh="杨凡",
                        en="Yang Fan",
                        aliases=[],
                        gender="male",
                        role="MC",
                        address_notes="Yang Fan",
                    )
                ],
                hierarchies=[],
                lore_entries=[],
                chapter_recaps=[sb.ChapterRecap(index=1, recap="R1")],
            )
            delta_bible = sb.StoryBibleDelta(
                new_discovered_topics=[],
                new_characters=[],
                character_alias_updates=[],
                new_hierarchies=[],
                new_lore_entries=[],
                chapter_recaps=[sb.ChapterRecap(index=3, recap="R3")],
            )

            backfill_calls = []
            seen_thinking_levels = []

            def fake_generate_content(*, model, contents, config):
                seen_thinking_levels.append(config.thinking_config.thinking_level)
                if "CHAPTER 2" in contents:
                    backfill_calls.append([2])
                    return SimpleNamespace(
                        parsed=sb.ChapterRecapBackfill(
                            chapter_recaps=[sb.ChapterRecap(index=2, recap="Backfilled R2")]
                        ),
                        text="",
                        usage_metadata=SimpleNamespace(
                            prompt_token_count=10,
                            candidates_token_count=8,
                            thoughts_token_count=1,
                        ),
                    )
                backfill_calls.append([4])
                return SimpleNamespace(
                    parsed=sb.ChapterRecapBackfill(
                        chapter_recaps=[sb.ChapterRecap(index=4, recap="Backfilled R4")]
                    ),
                    text="",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=10,
                        candidates_token_count=8,
                        thoughts_token_count=1,
                    ),
                )

            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=fake_generate_content)
            )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(sb.genai, "Client", return_value=fake_client),
                patch.object(
                    sb, "extract_story_bible", return_value=(base_bible, (10, 10, 0))
                ),
                patch.object(
                    sb, "extract_story_bible_delta", return_value=(delta_bible, (10, 10, 0))
                ),
                patch.object(
                    sb,
                    "lint_story_bible",
                    return_value=(
                        {"pruned_lore": 0, "pruned_aliases": 0, "refined_entries": 0},
                        (0, 0, 0),
                    ),
                ),
            ):
                rc = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "2",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(backfill_calls, [[2], [4]])
            self.assertEqual(
                seen_thinking_levels,
                [types.ThinkingLevel.LOW, types.ThinkingLevel.LOW],
            )
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(
                [(r["index"], r["recap"]) for r in saved["chapter_recaps"]],
                [
                    (1, "R1"),
                    (2, "Backfilled R2"),
                    (3, "R3"),
                    (4, "Backfilled R4"),
                ],
            )

    def test_topic_cap_diff_filtered_delta_prompt_and_delta_thinking_wiring(self) -> None:
        self.assertIn("8–15", sb.SYSTEM_INSTRUCTION)
        self.assertIn("20 topics", sb.DELTA_SYSTEM_INSTRUCTION)

        # Topic hard cap of 20 enforced in merge_story_bible_delta
        many_topics_bible = _sample_bible().model_copy(
            update={
                "world_profile": sb.WorldProfile(
                    genre="LitRPG",
                    tone="Crisp",
                    naming_rules="Pinyin",
                    discovered_topics=[f"topic_{i}" for i in range(1, 19)],
                )
            }
        )
        delta_topics = sb.StoryBibleDelta(
            new_discovered_topics=["topic_19", "topic_20", "topic_21", "topic_22"],
            new_characters=[],
            character_alias_updates=[],
            new_hierarchies=[],
            new_lore_entries=[],
            chapter_recaps=[],
        )
        capped = sb.merge_story_bible_delta(many_topics_bible, delta_topics)
        self.assertEqual(len(capped.world_profile.discovered_topics), 20)
        self.assertEqual(capped.world_profile.discovered_topics[-1], "topic_20")

        # Diff-filtered _format_delta_prompt
        rich_bible = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="Xianxia",
                tone="Grim",
                naming_rules="Natural",
                discovered_topics=["realms", "items"],
            ),
            characters=[
                sb.CharacterEntry(
                    zh="杨凡",
                    en="Yang Fan",
                    aliases=["小凡"],
                    gender="male",
                    role="Protagonist",
                    address_notes="Brother Yang",
                    speech_style="calm, concise",
                ),
                sb.CharacterEntry(
                    zh="李雪",
                    en="Li Xue",
                    aliases=["雪儿"],
                    gender="female",
                    role="Mentor",
                    address_notes="Senior Sister Li",
                    speech_style="cold, formal",
                ),
                sb.CharacterEntry(
                    zh="张胖",
                    en="Zhang Pang",
                    aliases=["胖子"],
                    gender="male",
                    role="Comic Relief",
                    address_notes="Fatty Zhang",
                    speech_style="loud, brash",
                ),
            ],
            hierarchies=[
                sb.HierarchyLadder(
                    name="Realms",
                    tiers=[sb.HierarchyTier(order=1, zh="半神", en="Demigod")],
                )
            ],
            lore_entries=[
                sb.LoreEntry(
                    topic="items",
                    zh="月亮井",
                    en="Moon Well",
                    usage_note="UNIQUE_USAGE_NOTE_MOON",
                ),
                sb.LoreEntry(
                    topic="realms",
                    zh="神国",
                    en="Divine Kingdom",
                    usage_note="UNIQUE_USAGE_NOTE_DIVINE",
                ),
            ],
            chapter_recaps=[sb.ChapterRecap(index=4, recap="Recap 4")],
        )
        batch = [
            {"index": 5, "title": "Ch5", "text": "杨凡与雪儿一起走进神国。"}
        ]
        prompt = sb._format_delta_prompt(rich_bible, batch)

        # Matched characters (杨凡 by zh, 李雪 by alias 雪儿) have FULL profiles
        self.assertIn("calm, concise", prompt)
        self.assertIn("cold, formal", prompt)
        # Unmatched character 张胖 is ONLY in compact zh=en ignore list (no role/speech_style)
        self.assertIn("张胖=Zhang Pang", prompt)
        self.assertNotIn("loud, brash", prompt)
        self.assertNotIn("Fatty Zhang", prompt)
        # Lore is compact zh=en (no usage_note), with batch-matched 神国 grouped first
        self.assertNotIn("UNIQUE_USAGE_NOTE_DIVINE", prompt)
        self.assertNotIn("UNIQUE_USAGE_NOTE_MOON", prompt)
        self.assertLess(prompt.index("神国=Divine Kingdom"), prompt.index("月亮井=Moon Well"))
        # Existing hierarchies present
        self.assertIn("Realms: [1] 半神=Demigod", prompt)

        # --delta-thinking wiring (default MEDIUM, explicit LOW, Batch 1 always HIGH)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters_path.write_text(
                json.dumps(
                    [
                        {"index": 1, "title": "Ch1", "text": "One"},
                        {"index": 2, "title": "Ch2", "text": "Two"},
                    ]
                ),
                encoding="utf-8",
            )
            seen_call_levels = []

            def fake_gen(*, model, contents, config):
                seen_call_levels.append(config.thinking_config.thinking_level)
                if "Required chapter_recaps indices" in contents and "WORLD PROFILE" not in contents:
                    return SimpleNamespace(
                        parsed=sb.StoryBible(
                            world_profile=sb.WorldProfile(
                                genre="Sci-Fi",
                                tone="Crisp",
                                naming_rules="Pinyin",
                                discovered_topics=["talent"],
                            ),
                            characters=[],
                            hierarchies=[],
                            lore_entries=[],
                            chapter_recaps=[sb.ChapterRecap(index=1, recap="R1")],
                        ),
                        text="",
                        usage_metadata=None,
                    )
                return SimpleNamespace(
                    parsed=sb.StoryBibleDelta(
                        new_discovered_topics=[],
                        new_characters=[],
                        character_alias_updates=[],
                        new_hierarchies=[],
                        new_lore_entries=[],
                        chapter_recaps=[sb.ChapterRecap(index=2, recap="R2")],
                    ),
                    text="",
                    usage_metadata=None,
                )

            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=fake_gen)
            )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(sb.genai, "Client", return_value=fake_client),
            ):
                rc_med = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "1",
                        "--no-lint",
                    ]
                )
                self.assertEqual(rc_med, 0)
                self.assertEqual(
                    seen_call_levels,
                    [types.ThinkingLevel.HIGH, types.ThinkingLevel.MEDIUM],
                )

                seen_call_levels.clear()
                rc_low = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "1",
                        "--no-resume",
                        "--no-lint",
                        "--delta-thinking",
                        "LOW",
                    ]
                )
                self.assertEqual(rc_low, 0)
                self.assertEqual(
                    seen_call_levels,
                    [types.ThinkingLevel.HIGH, types.ThinkingLevel.LOW],
                )


class TestTranslateV2(unittest.TestCase):
    def test_prose_rules_in_system_instruction(self) -> None:
        for instr in (tr.SYSTEM_INSTRUCTION, tr.CONTINUATION_SYSTEM_INSTRUCTION):
            self.assertIn("Old", instr)
            self.assertIn("Brother/Sister", instr)
            self.assertIn("哭笑不得", instr)
            self.assertIn("七窍", instr)
            self.assertIn("eyes, nose, and mouth", instr)
            self.assertIn("Never silently omit song lyrics or quoted verses.", instr)
            self.assertIn("*A mournful ballad played softly over the speakers.*", instr)

    def test_inflection_aware_qa_checks(self) -> None:
        glossary = [
            ("神国", "Divine Kingdom"),
            ("古人", "Ancient Humans"),
            ("进化", "Evolution"),
            ("一阶神明", "First-Rank God"),
        ]
        # Uses plurals, possessives, singular of plural, and space instead of hyphen
        text = (
            "## Chapter 1: Awakening\n\n"
            "All Divine Kingdoms grew rapidly. An Ancient Human watched Yang Fan's "
            "Evolutions alongside several First Rank Gods in the hall today. "
            "Every warrior and scholar stood ready to advance further into the cosmos."
        )
        issues, _wc, _ratio = tr.run_qa_checks(text, hanzi_count=20, required_glossary=glossary)
        self.assertEqual(issues, [])

        # Verb inflections: -ed / -ing / -ies
        verb_glossary = [("觉醒", "Awaken"), ("创造", "Create"), ("领地", "Territory")]
        verb_text = "## Chapter 2: Trial\n\nHe awakened quickly while creating new territories."
        issues_v, _, _ = tr.run_qa_checks(verb_text, hanzi_count=10, required_glossary=verb_glossary)
        self.assertEqual(issues_v, [])

        # Genuine miss is still reported with exact term
        missing_text = "## Chapter 3: Empty\n\nHe walked away quietly."
        issues_m, _, _ = tr.run_qa_checks(missing_text, hanzi_count=10, required_glossary=[("神国", "Divine Kingdom")])
        self.assertEqual(len(issues_m), 1)
        self.assertIn("神国 -> Divine Kingdom", issues_m[0])

    def test_smart_retry_escalation_and_initial_qa_logging(self) -> None:
        self.assertEqual(
            tr.choose_retry_thinking_level(["Missing locked glossary terms: 神国 -> Divine Kingdom"]),
            types.ThinkingLevel.LOW,
        )
        self.assertEqual(
            tr.choose_retry_thinking_level(
                [
                    "Missing locked glossary terms: 神国 -> Divine Kingdom",
                    "Leftover Hanzi detected (2 chars, e.g. '神国')",
                ]
            ),
            types.ThinkingLevel.MEDIUM,
        )
        self.assertEqual(
            tr.choose_retry_thinking_level(["Low completeness ratio 0.100 (2 words / 20 hanzi < 0.38)"]),
            types.ThinkingLevel.MEDIUM,
        )

        chapter = {"index": 1, "title": "第一章", "text": "杨凡看着神国。"}
        bible = _sample_bible().model_dump()
        recaps = {}

        # Case 1: glossary-only miss retries on LOW and logs initial_qa_issues
        seen_levels = []
        seen_prompts = []

        def fake_gemini_glossary(prompt, level, model=tr.MODEL):
            seen_levels.append(level)
            seen_prompts.append(prompt)
            if len(seen_levels) == 1:
                return (
                    "## Chapter 1: Start\n\nYang Fan looked at his domain quietly in silence today.",
                    (100, 50, 10),
                )
            return (
                "## Chapter 1: Start\n\nYang Fan looked at his Divine Kingdom quietly in silence today.",
                (120, 55, 12),
            )

        with patch.object(tr, "call_gemini_with_backoff", side_effect=fake_gemini_glossary):
            res = tr.translate_chapter(chapter, bible, recaps, max_retries=2)

        self.assertEqual(seen_levels, [types.ThinkingLevel.LOW, types.ThinkingLevel.LOW])
        self.assertIn("神国 -> Divine Kingdom", seen_prompts[1])
        self.assertEqual(res["qa_status"], "auto_healed")
        self.assertEqual(res["qa_issues"], [])
        self.assertEqual(len(res["initial_qa_issues"]), 1)
        self.assertIn("神国 -> Divine Kingdom", res["initial_qa_issues"][0])

        # Case 2: Hanzi leak escalates to MEDIUM
        seen_levels.clear()

        def fake_gemini_hanzi(prompt, level, model=tr.MODEL):
            seen_levels.append(level)
            if len(seen_levels) == 1:
                return ("## Chapter 1: Start\n\nYang Fan looked at his 神国 quietly.", (100, 40, 10))
            return (
                "## Chapter 1: Start\n\nYang Fan looked at his Divine Kingdom quietly today.",
                (120, 55, 25),
            )

        with patch.object(tr, "call_gemini_with_backoff", side_effect=fake_gemini_hanzi):
            res2 = tr.translate_chapter(chapter, bible, recaps, max_retries=2)

        self.assertEqual(seen_levels, [types.ThinkingLevel.LOW, types.ThinkingLevel.MEDIUM])
        self.assertEqual(res2["qa_status"], "auto_healed")
        self.assertEqual(res2["qa_issues"], [])
        self.assertTrue(res2["initial_qa_issues"][0].startswith("Leftover Hanzi"))

    def test_checkpoint_resume_skips_passing_and_retries_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"

            chapters = [
                {"index": 1, "title": "Ch1", "text": "杨凡。"},
                {"index": 2, "title": "Ch2", "text": "神国。"},
            ]
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            bible_path.write_text(json.dumps(_sample_bible().model_dump()), encoding="utf-8")

            # Seed checkpoint with chapter 1 passing and chapter 2 flagged
            existing_payload = {
                "metadata": {},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "Ch1",
                        "hanzi_count": 3,
                        "english_word_count": 5,
                        "completeness_ratio": 1.66,
                        "qa_status": "passed_first_try",
                        "initial_qa_issues": [],
                        "qa_issues": [],
                        "retries": 0,
                        "matched_context": {},
                        "tokens": {"input": 10, "output": 10, "thought": 0},
                        "translation": "## Chapter 1: One\n\nYang Fan smiled.",
                    },
                    {
                        "index": 2,
                        "source_title": "Ch2",
                        "hanzi_count": 3,
                        "english_word_count": 3,
                        "completeness_ratio": 1.0,
                        "qa_status": "flagged",
                        "initial_qa_issues": ["Missing locked glossary terms: 神国 -> Divine Kingdom"],
                        "qa_issues": ["Missing locked glossary terms: 神国 -> Divine Kingdom"],
                        "retries": 1,
                        "matched_context": {},
                        "tokens": {"input": 10, "output": 10, "thought": 0},
                        "translation": "## Chapter 2: Two\n\nOld text.",
                    },
                ],
            }
            out_json.write_text(json.dumps(existing_payload), encoding="utf-8")

            called_indices = []

            def fake_translate(chapter, _bible, _recaps, _max_retries, *_args, **_kwargs):
                called_indices.append(chapter["index"])
                return {
                    "index": chapter["index"],
                    "source_title": chapter["title"],
                    "hanzi_count": 3,
                    "english_word_count": 6,
                    "completeness_ratio": 2.0,
                    "qa_status": "passed_first_try",
                    "initial_qa_issues": [],
                    "qa_issues": [],
                    "retries": 0,
                    "matched_context": {},
                    "tokens": {"input": 15, "output": 12, "thought": 2},
                    "translation": f"## Chapter {chapter['index']}: Fixed\n\nDivine Kingdom shone.",
                }

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr, "translate_chapter", side_effect=fake_translate),
            ):
                rc = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertEqual(called_indices, [2])

                # Now --no-resume translates both chapters
                called_indices.clear()
                rc2 = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--no-resume",
                    ]
                )
                self.assertEqual(rc2, 0)
                self.assertEqual(called_indices, [1, 2])

    def test_batch_jsonl_generation_parsing_and_flow(self) -> None:
        bible = _sample_bible().model_dump()
        recaps = {1: "Recap 1"}
        chapters = [
            {"index": 1, "title": "Ch1", "text": "杨凡站在神国中。"},
            {"index": 2, "title": "Ch2", "text": "杨凡成为半神。"},
        ]
        entries = tr.build_batch_jsonl_entries(chapters, bible, recaps)
        self.assertEqual([e["key"] for e in entries], ["chapter-1", "chapter-2"])
        self.assertEqual(
            entries[0]["request"]["generationConfig"]["thinkingConfig"]["thinkingLevel"],
            "LOW",
        )
        self.assertEqual(
            entries[0]["request"]["systemInstruction"]["parts"][0]["text"],
            tr.SYSTEM_INSTRUCTION,
        )
        # Chapter 2 has recap 1 injected, Chapter 1 does not
        self.assertNotIn("PREVIOUS CHAPTER RECAP", entries[0]["request"]["contents"][0]["parts"][0]["text"])
        self.assertIn("PREVIOUS CHAPTER RECAP (Chapter 1)", entries[1]["request"]["contents"][0]["parts"][0]["text"])

        # Output JSONL parsing: skips thought=True part and handles error lines
        output_jsonl = "\n".join(
            [
                json.dumps(
                    {
                        "key": "chapter-1",
                        "response": {
                            "candidates": [
                                {
                                    "content": {
                                        "parts": [
                                            {"text": "INTERNAL THOUGHT", "thought": True},
                                            {"text": "## Chapter 1: Kingdom\n\nYang Fan stood inside his Divine Kingdom."},
                                        ]
                                    }
                                }
                            ],
                            "usageMetadata": {
                                "promptTokenCount": 100,
                                "candidatesTokenCount": 40,
                                "thoughtsTokenCount": 20,
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "key": "chapter-2",
                        "response": {
                            "candidates": [
                                {
                                    "content": {
                                        "parts": [
                                            # Missing locked term "Demigod" -> triggers sync healing
                                            {"text": "## Chapter 2: Ascend\n\nYang Fan became stronger."},
                                        ]
                                    }
                                }
                            ],
                            "usageMetadata": {
                                "promptTokenCount": 100,
                                "candidatesTokenCount": 30,
                                "thoughtsTokenCount": 10,
                            },
                        },
                    }
                ),
            ]
        )

        parsed = tr.parse_batch_output_jsonl(output_jsonl)
        self.assertNotIn("INTERNAL THOUGHT", parsed["chapter-1"]["text"])
        self.assertEqual(parsed["chapter-1"]["tokens"], (100, 40, 20))

        # Full --batch flow + --out-epub
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"
            out_epub = tmp_dir / "book.epub"

            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")

            fake_client = SimpleNamespace()
            uploaded_file = SimpleNamespace(name="files/batch-in-123")
            created_job = SimpleNamespace(
                name="batches/job-999",
                state=types.JobState.JOB_STATE_PENDING,
                dest=None,
                error=None,
            )
            finished_job = SimpleNamespace(
                name="batches/job-999",
                state=types.JobState.JOB_STATE_SUCCEEDED,
                dest=SimpleNamespace(file_name="files/batch-out-456", inlined_responses=None),
                error=None,
            )

            get_calls = {"n": 0}
            seen_active_meta = {}

            def fake_get(*, name):
                get_calls["n"] += 1
                seen_active_meta.update(
                    json.loads((tmp_dir / "batch_job.json").read_text(encoding="utf-8"))
                )
                return finished_job

            fake_client.files = SimpleNamespace(
                upload=lambda **kwargs: uploaded_file,
                download=lambda **kwargs: output_jsonl.encode("utf-8"),
            )
            fake_client.batches = SimpleNamespace(
                create=lambda **kwargs: created_job,
                get=fake_get,
            )

            heal_calls = []

            def fake_sync_heal(prompt, level, model=tr.MODEL):
                heal_calls.append((level, prompt, model))
                return (
                    "## Chapter 2: Ascend\n\nYang Fan became a Demigod.",
                    (150, 40, 10),
                )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr.genai, "Client", return_value=fake_client),
                patch.object(tr, "call_gemini_with_backoff", side_effect=fake_sync_heal),
                patch.object(tr.time, "sleep", return_value=None),
            ):
                rc = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--batch",
                        "--batch-poll-interval",
                        "0.01",
                        "--out-epub",
                        str(out_epub),
                        "--title",
                        "Test Novel",
                        "--author",
                        "Tester",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(get_calls["n"], 1)
            self.assertEqual(seen_active_meta["job_name"], "batches/job-999")
            self.assertEqual(seen_active_meta["chunk_chapter_indices"], [1, 2])
            self.assertEqual(seen_active_meta["uploaded_file_name"], "files/batch-in-123")
            self.assertFalse((tmp_dir / "batch_job.json").exists())
            self.assertTrue((tmp_dir / "batch_chunk_001.jsonl").is_file())
            self.assertEqual(len(heal_calls), 1)
            self.assertEqual(heal_calls[0][0], types.ThinkingLevel.LOW)
            self.assertIn("半神 -> Demigod", heal_calls[0][1])

            result_json = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(result_json["metadata"]["qa_summary"]["passed_first_try"], 1)
            self.assertEqual(result_json["metadata"]["qa_summary"]["auto_healed"], 1)
            self.assertEqual(
                result_json["chapters"][1]["initial_qa_issues"],
                ["Missing locked glossary terms: 半神 -> Demigod"],
            )
            self.assertEqual(result_json["chapters"][1]["qa_issues"], [])
            self.assertTrue(out_epub.is_file())

    def test_batch_chunking_950_chapters_sequential_and_checkpointed(self) -> None:
        bible = _sample_bible().model_dump()
        chapters = [
            {"index": i, "title": f"第{i}章", "text": "神国。", "hanzi_count": 3}
            for i in range(1, 951)
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"

            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")

            upload_sizes = []
            checkpoints_before_next_create = []
            seen_meta_during_poll = []
            job_counter = {"n": 0}
            chunk_lines_by_output = {}

            def fake_upload(*, file, config=None):
                idx = len(upload_sizes) + 1
                lines = Path(file).read_text(encoding="utf-8").splitlines()
                upload_sizes.append(len(lines))
                return SimpleNamespace(name=f"files/in-{idx}")

            def fake_create(*, model, src, config=None):
                # Before submitting chunk 2 or 3, prior chunk must already be checkpointed
                # and batch_job.json cleared.
                if out_json.is_file():
                    saved = json.loads(out_json.read_text(encoding="utf-8"))
                    checkpoints_before_next_create.append(len(saved["chapters"]))
                else:
                    checkpoints_before_next_create.append(0)
                self.assertFalse((tmp_dir / "batch_job.json").exists())

                job_counter["n"] += 1
                n = job_counter["n"]
                jsonl_path = tmp_dir / f"batch_chunk_{n:03d}.jsonl"
                req_keys = [json.loads(line)["key"] for line in jsonl_path.read_text(encoding="utf-8").splitlines()]
                out_lines = []
                for key in req_keys:
                    ch_num = int(key.split("-")[1])
                    out_lines.append(
                        json.dumps(
                            {
                                "key": key,
                                "response": {
                                    "candidates": [
                                        {
                                            "content": {
                                                "parts": [
                                                    {
                                                        "text": (
                                                            f"## Chapter {ch_num}: Domain\n\n"
                                                            "The Divine Kingdom expanded brightly across the stars."
                                                        )
                                                    }
                                                ]
                                            }
                                        }
                                    ],
                                    "usageMetadata": {
                                        "promptTokenCount": 50,
                                        "candidatesTokenCount": 20,
                                        "thoughtsTokenCount": 5,
                                    },
                                },
                            }
                        )
                    )
                chunk_lines_by_output[f"files/out-{n}"] = "\n".join(out_lines)
                return SimpleNamespace(
                    name=f"batches/chunk-{n}",
                    state=types.JobState.JOB_STATE_PENDING,
                    dest=None,
                    error=None,
                )

            def fake_get(*, name):
                meta = json.loads((tmp_dir / "batch_job.json").read_text(encoding="utf-8"))
                seen_meta_during_poll.append(meta)
                n = int(name.split("-")[1])
                return SimpleNamespace(
                    name=name,
                    state=types.JobState.JOB_STATE_SUCCEEDED,
                    dest=SimpleNamespace(file_name=f"files/out-{n}", inlined_responses=None),
                    error=None,
                )

            def fake_download(*, file):
                return chunk_lines_by_output[file].encode("utf-8")

            fake_client = SimpleNamespace(
                files=SimpleNamespace(upload=fake_upload, download=fake_download),
                batches=SimpleNamespace(create=fake_create, get=fake_get),
            )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr.genai, "Client", return_value=fake_client),
                patch.object(tr.time, "sleep", return_value=None),
            ):
                rc = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--batch",
                        "--batch-chunk-size",
                        "400",
                        "--batch-poll-interval",
                        "0",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(upload_sizes, [400, 400, 150])
            self.assertEqual(checkpoints_before_next_create, [0, 400, 800])
            self.assertEqual(len(seen_meta_during_poll), 3)
            self.assertEqual(seen_meta_during_poll[0]["uploaded_file_name"], "files/in-1")
            self.assertEqual(len(seen_meta_during_poll[0]["chunk_chapter_indices"]), 400)
            self.assertEqual(seen_meta_during_poll[2]["chunk_chapter_indices"][0], 801)
            self.assertEqual(seen_meta_during_poll[2]["chunk_chapter_indices"][-1], 950)
            self.assertFalse((tmp_dir / "batch_job.json").exists())
            self.assertTrue((tmp_dir / "batch_chunk_001.jsonl").is_file())
            self.assertTrue((tmp_dir / "batch_chunk_002.jsonl").is_file())
            self.assertTrue((tmp_dir / "batch_chunk_003.jsonl").is_file())

            final_json = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(final_json["metadata"]["total_chapters"], 950)
            self.assertEqual(final_json["metadata"]["qa_summary"]["passed_first_try"], 950)
            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("## Chapter 1: Domain", md_text)
            self.assertIn("## Chapter 950: Domain", md_text)

    def test_batch_resume_polls_existing_job_then_continues_remaining_chunks(self) -> None:
        bible = _sample_bible().model_dump()
        chapters = [
            {"index": i, "title": f"第{i}章", "text": "神国。", "hanzi_count": 3}
            for i in range(1, 11)
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"
            job_meta_path = tmp_dir / "batch_job.json"

            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")

            # Seed checkpoint with chapters 1..4 already completed
            seeded_chapters = [
                {
                    "index": i,
                    "source_title": f"第{i}章",
                    "hanzi_count": 3,
                    "english_word_count": 6,
                    "completeness_ratio": 2.0,
                    "qa_status": "passed_first_try",
                    "initial_qa_issues": [],
                    "qa_issues": [],
                    "retries": 0,
                    "matched_context": {},
                    "tokens": {"input": 10, "output": 10, "thought": 0},
                    "translation": f"## Chapter {i}: Seeded\n\nDivine Kingdom shone.",
                }
                for i in range(1, 5)
            ]
            out_json.write_text(
                json.dumps({"metadata": {}, "chapters": seeded_chapters}),
                encoding="utf-8",
            )
            # Seed active batch_job.json for chunk 5..8
            job_meta_path.write_text(
                json.dumps(
                    {
                        "job_name": "batches/resumed-2",
                        "model": tr.MODEL,
                        "uploaded_file_name": "files/chunk-2",
                        "chunk_chapter_indices": [5, 6, 7, 8],
                        "state": "JOB_STATE_RUNNING",
                    }
                ),
                encoding="utf-8",
            )

            def _make_output_jsonl(indices: list[int]) -> str:
                return "\n".join(
                    json.dumps(
                        {
                            "key": f"chapter-{i}",
                            "response": {
                                "candidates": [
                                    {
                                        "content": {
                                            "parts": [
                                                {
                                                    "text": f"## Chapter {i}: Resumed\n\nThe Divine Kingdom shone brightly."
                                                }
                                            ]
                                        }
                                    }
                                ],
                                "usageMetadata": {
                                    "promptTokenCount": 40,
                                    "candidatesTokenCount": 15,
                                    "thoughtsTokenCount": 5,
                                },
                            },
                        }
                    )
                    for i in indices
                )

            upload_calls = []
            create_calls = []
            resumed_poll_count = {"n": 0}
            checkpoint_before_new_create = []

            def fake_upload(*, file, config=None):
                req_indices = [
                    int(json.loads(line)["key"].split("-")[1])
                    for line in Path(file).read_text(encoding="utf-8").splitlines()
                ]
                upload_calls.append(req_indices)
                return SimpleNamespace(name="files/chunk-3")

            def fake_create(*, model, src, config=None):
                saved = json.loads(out_json.read_text(encoding="utf-8"))
                checkpoint_before_new_create.append([c["index"] for c in saved["chapters"]])
                create_calls.append(src)
                return SimpleNamespace(
                    name="batches/new-3",
                    state=types.JobState.JOB_STATE_PENDING,
                    dest=None,
                    error=None,
                )

            def fake_get(*, name):
                if name == "batches/resumed-2":
                    resumed_poll_count["n"] += 1
                    if resumed_poll_count["n"] == 1:
                        return SimpleNamespace(
                            name=name,
                            state=types.JobState.JOB_STATE_RUNNING,
                            dest=None,
                            error=None,
                        )
                    return SimpleNamespace(
                        name=name,
                        state=types.JobState.JOB_STATE_SUCCEEDED,
                        dest=SimpleNamespace(file_name="files/out-resumed", inlined_responses=None),
                        error=None,
                    )
                self.assertEqual(name, "batches/new-3")
                return SimpleNamespace(
                    name=name,
                    state=types.JobState.JOB_STATE_SUCCEEDED,
                    dest=SimpleNamespace(file_name="files/out-new3", inlined_responses=None),
                    error=None,
                )

            def fake_download(*, file):
                if file == "files/out-resumed":
                    return _make_output_jsonl([5, 6, 7, 8]).encode("utf-8")
                self.assertEqual(file, "files/out-new3")
                return _make_output_jsonl([9, 10]).encode("utf-8")

            fake_client = SimpleNamespace(
                files=SimpleNamespace(upload=fake_upload, download=fake_download),
                batches=SimpleNamespace(create=fake_create, get=fake_get),
            )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr.genai, "Client", return_value=fake_client),
                patch.object(tr.time, "sleep", return_value=None),
            ):
                rc = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--batch",
                        "--batch-chunk-size",
                        "4",
                        "--batch-poll-interval",
                        "0",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(resumed_poll_count["n"], 2)
            # Only chunk [9, 10] was uploaded & created (no duplicate for [5, 6, 7, 8])
            self.assertEqual(upload_calls, [[9, 10]])
            self.assertEqual(create_calls, ["files/chunk-3"])
            self.assertEqual(checkpoint_before_new_create, [[1, 2, 3, 4, 5, 6, 7, 8]])
            self.assertFalse(job_meta_path.exists())

            final_json = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual([c["index"] for c in final_json["chapters"]], list(range(1, 11)))
            self.assertEqual(final_json["metadata"]["total_chapters"], 10)


class TestEpubExporter(unittest.TestCase):
    def test_epub3_structure_xml_validity_and_formatting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_json = tmp_dir / "translated.json"
            out_epub = tmp_dir / "sample.epub"

            payload = {
                "metadata": {},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第一章",
                        "translation": (
                            "## Chapter 1: Awakening & Trial <Test>\n\n"
                            "Yang Fan looked at the screen & smiled.\n\n"
                            "*Can I awaken a talent?* he wondered.\n\n"
                            "[God Lord: Yang Fan]\n\n"
                            "[SSS-Grade Talent: Divine Evolution]\n\n"
                            "...\n\n"
                            "Everything changed that day."
                        ),
                    }
                ],
            }
            in_json.write_text(json.dumps(payload), encoding="utf-8")

            summary = ep.export_epub(
                in_json=in_json,
                out_epub=out_epub,
                title="My Novel",
                author="Author A",
            )
            self.assertEqual(summary["chapter_count"], 1)

            with zipfile.ZipFile(out_epub, "r") as zf:
                infos = zf.infolist()
                self.assertGreaterEqual(len(infos), 6)
                # mimetype MUST be first and STORED (uncompressed)
                self.assertEqual(infos[0].filename, "mimetype")
                self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
                self.assertEqual(zf.read("mimetype"), b"application/epub+zip")

                names = set(zf.namelist())
                self.assertIn("META-INF/container.xml", names)
                self.assertIn("OEBPS/content.opf", names)
                self.assertIn("OEBPS/nav.xhtml", names)
                self.assertIn("OEBPS/styles/book.css", names)
                self.assertIn("OEBPS/chapters/chapter_0001.xhtml", names)

                # Every XML/XHTML/OPF file must strictly parse as valid XML
                for name in names:
                    if name.endswith((".xml", ".xhtml", ".opf")):
                        ET.fromstring(zf.read(name).decode("utf-8"))

                ch1_html = zf.read("OEBPS/chapters/chapter_0001.xhtml").decode("utf-8")
                self.assertIn("<em>Can I awaken a talent?</em>", ch1_html)
                self.assertIn('<div class="system-box">', ch1_html)
                self.assertIn("<p>[God Lord: Yang Fan]</p>", ch1_html)
                self.assertIn("<p>[SSS-Grade Talent: Divine Evolution]</p>", ch1_html)
                self.assertIn('<hr class="scene-break" />', ch1_html)
                self.assertIn("Awakening &amp; Trial &lt;Test&gt;", ch1_html)

                nav_html = zf.read("OEBPS/nav.xhtml").decode("utf-8")
                self.assertIn('href="chapters/chapter_0001.xhtml"', nav_html)


class TestIngestAuthorNotes(unittest.TestCase):
    def test_strip_author_notes_removes_begging_and_ps_while_keeping_dialogue(self) -> None:
        raw = (
            "第一章 初入神域\n\n"
            "杨凡推开大门，认真打量着眼前的神殿。\n"
            "“明天记得求推荐票！还有，谢谢大家的支持！”张胖笑着说道。\n"
            "张胖接着说：“大家快看，那个家伙居然说感谢大佬打赏！”\n"
            "杨凡心里很感谢师父的栽培，却没有多说什么。\n"
            "\n"
            "求月票！求推荐票！求订阅！求收藏！求催更！\n"
            "感谢大佬打赏！感谢书友“清风”的打赏！\n"
            "PS: 明天加更两章，大家多多支持。\n"
            "ps：新书启航，请多关照。\n"
            "作者有话说：\n"
            "今天状态不错，晚上还有一章更新。\n"
            "第二章 风起云涌\n\n"
            "夜幕降临，神国的光辉笼罩着整座城市，所有信徒都在祈祷。\n"
            "“今晚的星辰格外明亮。”杨凡低声自语，随即转身走入高塔。\n"
        )

        cleaned = ing.clean_text(raw)

        # Normal prose and character dialogue preserved verbatim
        self.assertIn("杨凡推开大门，认真打量着眼前的神殿。", cleaned)
        self.assertIn("“明天记得求推荐票！还有，谢谢大家的支持！”张胖笑着说道。", cleaned)
        self.assertIn("张胖接着说：“大家快看，那个家伙居然说感谢大佬打赏！”", cleaned)
        self.assertIn("杨凡心里很感谢师父的栽培，却没有多说什么。", cleaned)

        # Begging / reward / PS / author-note blocks stripped
        self.assertNotIn("求月票", cleaned)
        self.assertNotIn("求订阅", cleaned)
        self.assertNotIn("求收藏", cleaned)
        self.assertNotIn("求催更", cleaned)
        self.assertNotIn("感谢书友", cleaned)
        self.assertNotIn("明天加更两章", cleaned)
        self.assertNotIn("新书启航", cleaned)
        self.assertNotIn("作者有话说", cleaned)
        self.assertNotIn("今天状态不错", cleaned)

        # Chapter splitting still works cleanly
        chapters = ing.split_chapters(cleaned, min_hanzi=10)
        self.assertEqual(len(chapters), 2)
        self.assertEqual(chapters[0]["title"], "第一章 初入神域")
        self.assertEqual(chapters[1]["title"], "第二章 风起云涌")


class TestSpeechStyleAndModelWiring(unittest.TestCase):
    def test_speech_style_backward_compat_delta_merge_and_prompt_order(self) -> None:
        # Backward compatibility: legacy JSON without speech_style loads with ""
        legacy_data = _sample_bible().model_dump()
        legacy_data["characters"][0].pop("speech_style", None)
        loaded_legacy = sb.StoryBible.model_validate(legacy_data)
        self.assertEqual(loaded_legacy.characters[0].speech_style, "")

        # Delta merge: backfills empty speech_style, preserves locked non-empty, copies for new chars
        delta = sb.StoryBibleDelta(
            new_discovered_topics=[],
            new_characters=[
                sb.CharacterEntry(
                    zh="杨凡",
                    en="WRONG",
                    aliases=[],
                    gender="male",
                    role="Protagonist",
                    address_notes="Brother Yang",
                    speech_style="calm, calculating",
                ),
                sb.CharacterEntry(
                    zh="张胖",
                    en="Zhang Pang",
                    aliases=[],
                    gender="male",
                    role="Friend",
                    address_notes="Fatty Zhang",
                    speech_style="brash, uses slang",
                ),
            ],
            character_alias_updates=[],
            new_hierarchies=[],
            new_lore_entries=[],
            chapter_recaps=[],
        )
        merged_once = sb.merge_story_bible_delta(loaded_legacy, delta)
        yang = next(c for c in merged_once.characters if c.zh == "杨凡")
        zhang = next(c for c in merged_once.characters if c.zh == "张胖")
        self.assertEqual(yang.en, "Yang Fan")
        self.assertEqual(yang.speech_style, "calm, calculating")
        self.assertEqual(zhang.speech_style, "brash, uses slang")

        # Subsequent delta must NOT overwrite already-populated speech_style
        delta_overwrite = sb.StoryBibleDelta(
            new_discovered_topics=[],
            new_characters=[
                sb.CharacterEntry(
                    zh="杨凡",
                    en="Yang Fan",
                    aliases=[],
                    gender="male",
                    role="Protagonist",
                    address_notes="Brother Yang",
                    speech_style="loud, goofy",
                )
            ],
            character_alias_updates=[],
            new_hierarchies=[],
            new_lore_entries=[],
            chapter_recaps=[],
        )
        merged_twice = sb.merge_story_bible_delta(merged_once, delta_overwrite)
        yang2 = next(c for c in merged_twice.characters if c.zh == "杨凡")
        self.assertEqual(yang2.speech_style, "calm, calculating")

        # Prompt injection & cache-friendly ordering
        chapter = {"index": 2, "title": "Ch2", "text": "杨凡与张胖看着神国。"}
        ctx = tr.build_chapter_context(
            chapter,
            merged_twice.model_dump(),
            {1: "Recap 1"},
        )
        prompt = tr.build_translation_prompt(chapter, ctx)
        self.assertIn("speech_style: calm, calculating", prompt)
        self.assertIn("speech_style: brash, uses slang", prompt)

        # Static world_profile first, then recap, then glossary, then raw chapter last
        idx_world = prompt.index("=== WORLD PROFILE ===")
        idx_recap = prompt.index("=== PREVIOUS CHAPTER RECAP (Chapter 1) ===")
        idx_chars = prompt.index("=== LOCKED CHARACTERS")
        idx_lore = prompt.index("=== LOCKED LORE TERMS ===")
        idx_src = prompt.index("=== SOURCE CHAPTER TO TRANSLATE ===")
        self.assertEqual(idx_world, 0)
        self.assertTrue(idx_world < idx_recap < idx_chars < idx_lore < idx_src)

    def test_cli_model_and_heal_model_wiring(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_out = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"

            chapters = [
                {"index": 1, "title": "Ch1", "text": "杨凡看着神国。"},
                {"index": 2, "title": "Ch2", "text": "杨凡成为半神。"},
            ]
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")

            base_bible = sb.StoryBible(
                world_profile=sb.WorldProfile(
                    genre="Sci-Fi",
                    tone="Crisp",
                    naming_rules="Pinyin",
                    discovered_topics=["talent"],
                ),
                characters=[
                    sb.CharacterEntry(
                        zh="杨凡",
                        en="Yang Fan",
                        aliases=[],
                        gender="male",
                        role="MC",
                        address_notes="Yang Fan",
                        speech_style="calm, concise",
                    )
                ],
                hierarchies=[],
                lore_entries=[
                    sb.LoreEntry(topic="talent", zh="神力", en="Divine Power", usage_note="u1")
                ],
                chapter_recaps=[sb.ChapterRecap(index=1, recap="R1")],
            )
            delta_bible = sb.StoryBibleDelta(
                new_discovered_topics=[],
                new_characters=[],
                character_alias_updates=[],
                new_hierarchies=[],
                new_lore_entries=[
                    sb.LoreEntry(topic="talent", zh="神威", en="Divine Power", usage_note="u2")
                ],
                chapter_recaps=[sb.ChapterRecap(index=2, recap="R2")],
            )

            seen_p1_models = {"extract": [], "delta": [], "collision": [], "lint": []}
            seen_delta_levels = []

            def fake_extract(_client, _batch, model=sb.MODEL):
                seen_p1_models["extract"].append(model)
                return base_bible, (10, 10, 0)

            def fake_delta(
                _client,
                _bible,
                _batch,
                model=sb.MODEL,
                thinking_level=types.ThinkingLevel.MEDIUM,
            ):
                seen_p1_models["delta"].append(model)
                seen_delta_levels.append(thinking_level)
                return delta_bible, (10, 10, 0)

            def fake_resolve(_client, bible, _collisions, model=sb.MODEL):
                seen_p1_models["collision"].append(model)
                bible.lore_entries[1].en = "Divine Might"
                return 1, 0, (5, 5, 0)

            def fake_lint(_client, _bible, model=sb.MODEL):
                seen_p1_models["lint"].append(model)
                return {"pruned_lore": 0, "pruned_aliases": 0, "refined_entries": 0}, (3, 3, 0)

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(sb.genai, "Client", return_value=SimpleNamespace()),
                patch.object(sb, "extract_story_bible", side_effect=fake_extract),
                patch.object(sb, "extract_story_bible_delta", side_effect=fake_delta),
                patch.object(sb, "resolve_collisions", side_effect=fake_resolve),
                patch.object(sb, "lint_story_bible", side_effect=fake_lint),
            ):
                rc_sb = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(bible_out),
                        "--batch-size",
                        "1",
                        "--model",
                        "gemini-custom-p1",
                    ]
                )
            self.assertEqual(rc_sb, 0)
            self.assertEqual(seen_p1_models["extract"], ["gemini-custom-p1"])
            self.assertEqual(seen_p1_models["delta"], ["gemini-custom-p1"])
            self.assertEqual(seen_p1_models["collision"], ["gemini-custom-p1"])
            self.assertEqual(seen_p1_models["lint"], ["gemini-custom-p1"])
            self.assertEqual(seen_delta_levels, [types.ThinkingLevel.MEDIUM])

            # Pass 2 sync: --model + --heal-model wiring
            bible_for_p2 = _sample_bible().model_dump()
            bible_path = tmp_dir / "p2_bible.json"
            bible_path.write_text(json.dumps(bible_for_p2), encoding="utf-8")
            single_ch_path = tmp_dir / "single_ch.json"
            single_ch_path.write_text(
                json.dumps([{"index": 1, "title": "Ch1", "text": "杨凡看着神国。"}]),
                encoding="utf-8",
            )

            seen_sync_calls = []

            def fake_backoff(prompt, level, model=tr.MODEL):
                seen_sync_calls.append((model, level))
                if len(seen_sync_calls) == 1:
                    # Misses Divine Kingdom -> triggers heal retry
                    return ("## Chapter 1: Start\n\nYang Fan looked around silently.", (20, 10, 0))
                return (
                    "## Chapter 1: Start\n\nYang Fan looked at the Divine Kingdom silently.",
                    (25, 12, 0),
                )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr, "call_gemini_with_backoff", side_effect=fake_backoff),
            ):
                rc_p2 = tr.main(
                    [
                        "--chapters",
                        str(single_ch_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--no-resume",
                        "--model",
                        "gemini-custom-p2",
                        "--heal-model",
                        "gemini-custom-heal",
                    ]
                )
            self.assertEqual(rc_p2, 0)
            self.assertEqual(
                [m for m, _ in seen_sync_calls],
                ["gemini-custom-p2", "gemini-custom-heal"],
            )
            saved_p2 = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved_p2["metadata"]["model"], "gemini-custom-p2")
            self.assertEqual(saved_p2["metadata"]["heal_model"], "gemini-custom-heal")

            # Pass 2 batch: --model without --heal-model defaults heal_model to --model
            batch_models = []
            heal_models = []

            def fake_batch_create(*, model, src, config=None):
                batch_models.append(model)
                return SimpleNamespace(
                    name="batches/custom-m",
                    state=types.JobState.JOB_STATE_SUCCEEDED,
                    dest=SimpleNamespace(file_name="files/out-m", inlined_responses=None),
                    error=None,
                )

            batch_out_jsonl = json.dumps(
                {
                    "key": "chapter-1",
                    "response": {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        # Missing Divine Kingdom -> triggers sync heal
                                        {"text": "## Chapter 1: Start\n\nYang Fan waited quietly."}
                                    ]
                                }
                            }
                        ],
                        "usageMetadata": {
                            "promptTokenCount": 30,
                            "candidatesTokenCount": 10,
                            "thoughtsTokenCount": 0,
                        },
                    },
                }
            )
            fake_client = SimpleNamespace(
                files=SimpleNamespace(
                    upload=lambda **kwargs: SimpleNamespace(name="files/in-m"),
                    download=lambda **kwargs: batch_out_jsonl.encode("utf-8"),
                ),
                batches=SimpleNamespace(
                    create=fake_batch_create,
                    get=lambda **kwargs: SimpleNamespace(name="batches/custom-m"),
                ),
            )

            def fake_batch_heal(prompt, level, model=tr.MODEL):
                heal_models.append(model)
                return (
                    "## Chapter 1: Start\n\nYang Fan waited in the Divine Kingdom.",
                    (30, 12, 0),
                )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr.genai, "Client", return_value=fake_client),
                patch.object(tr, "call_gemini_with_backoff", side_effect=fake_batch_heal),
            ):
                rc_batch = tr.main(
                    [
                        "--chapters",
                        str(single_ch_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--no-resume",
                        "--batch",
                        "--model",
                        "gemini-batch-custom",
                    ]
                )
            self.assertEqual(rc_batch, 0)
            self.assertEqual(batch_models, ["gemini-batch-custom"])
            self.assertEqual(heal_models, ["gemini-batch-custom"])
            saved_batch = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved_batch["metadata"]["model"], "gemini-batch-custom")
            self.assertEqual(saved_batch["metadata"]["heal_model"], "gemini-batch-custom")


class TestQaFixesParagraphSurgeryAndMultiProvider(unittest.TestCase):
    def test_qa_optional_leading_article_and_skip_single_char_zh(self) -> None:
        glossary = [
            ("刺客", "The Assassin"),
            ("屠夫", "A Butcher"),
            ("长老", "An Elder"),
            ("夭", "Yao"),
        ]
        # Uses bare nouns without leading articles and omits 1-char 'Yao'
        text = (
            "## Chapter 1: Shadows\n\n"
            "The city feared every assassin and butcher who walked at dusk, "
            "while elders whispered warnings inside the stone hall."
        )
        issues, _wc, _ratio = tr.run_qa_checks(text, hanzi_count=12, required_glossary=glossary)
        self.assertEqual(issues, [])

        # Substring inside another word still does NOT pass
        bad_text = "## Chapter 1: Shadows\n\nA massassin walked past calmly today."
        issues_bad, _, _ = tr.run_qa_checks(
            bad_text, hanzi_count=5, required_glossary=[("刺客", "The Assassin")]
        )
        self.assertEqual(len(issues_bad), 1)
        self.assertIn("刺客 -> The Assassin", issues_bad[0])

        # 1-char zh still stays in prompt context even though QA skips hard miss
        bible = {
            "world_profile": {"genre": "Xianxia", "tone": "Calm", "naming_rules": "Pinyin"},
            "characters": [
                {
                    "zh": "夭",
                    "en": "Yao",
                    "aliases": [],
                    "gender": "female",
                    "role": "Spirit",
                    "address_notes": "Yao",
                }
            ],
            "hierarchies": [],
            "lore_entries": [],
        }
        ch = {"index": 1, "title": "Ch1", "text": "夭折？不，夭笑了。"}
        ctx = tr.build_chapter_context(ch, bible, {})
        prompt = tr.build_translation_prompt(ch, ctx)
        self.assertIn("夭 -> Yao", prompt)

    def test_paragraph_surgery_hanzi_glossary_and_low_ratio_fallback(self) -> None:
        bible = _sample_bible().model_dump()

        # Case 1: Hanzi leak in paragraph 3 of 5 -> surgery sends ONLY paragraph 3 and splices cleanly
        ch_hanzi = {
            "index": 1,
            "title": "第一章",
            "text": "第一段。\n\n第二段。\n\n第三段神国。\n\n第四段。\n\n第五段。",
            "hanzi_count": 20,
        }
        initial_hanzi = (
            "## Chapter 1: Arrival\n\n"
            "Paragraph one opened quietly under the pale autumn sky.\n\n"
            "Paragraph two described the quiet courtyard and stone lantern.\n\n"
            "Paragraph three showed Yang Fan inside his 神国 quietly.\n\n"
            "Paragraph four followed the guards patrolling the outer wall.\n\n"
            "Paragraph five ended the evening watch without further incident."
        )
        seen_prompts_1 = []

        def fake_surgery_hanzi(prompt, level, model=tr.MODEL):
            seen_prompts_1.append(prompt)
            return (
                "[PARAGRAPH 3]\nParagraph three showed Yang Fan inside his Divine Kingdom quietly.",
                (30, 15, 2),
            )

        with patch.object(tr, "call_gemini_with_backoff", side_effect=fake_surgery_hanzi):
            res1 = tr.heal_chapter_from_initial(
                chapter=ch_hanzi,
                bible=bible,
                recap_by_index={},
                initial_translation=initial_hanzi,
                initial_issues=[
                    "Leftover Hanzi detected (2 chars, e.g. '神国')",
                ],
                initial_word_count=45,
                initial_ratio=2.25,
                initial_tokens=(100, 60, 5),
                max_retries=2,
                heal_model=tr.MODEL,
                paragraph_surgery=True,
            )

        self.assertEqual(res1["qa_status"], "auto_healed")
        self.assertEqual(res1["retries"], 1)
        self.assertEqual(len(seen_prompts_1), 1)
        self.assertIn("PARAGRAPH SURGERY", seen_prompts_1[0])
        self.assertIn("[PARAGRAPH 3]", seen_prompts_1[0])
        self.assertNotIn("[PARAGRAPH 2]", seen_prompts_1[0])
        self.assertNotIn("[PARAGRAPH 4]", seen_prompts_1[0])
        self.assertNotIn("Paragraph one opened quietly", seen_prompts_1[0])
        self.assertNotIn("Paragraph five ended the evening", seen_prompts_1[0])
        self.assertIn("Paragraph one opened quietly", res1["translation"])
        self.assertIn("Divine Kingdom", res1["translation"])
        self.assertIn("Paragraph five ended the evening", res1["translation"])

        # Case 2: Missing glossary term mapped proportionally +-1 from source paragraph 3 of 5
        ch_gloss = {
            "index": 2,
            "title": "第二章",
            "text": "第一段。\n\n第二段。\n\n第三段杨凡进入神国。\n\n第四段。\n\n第五段。",
            "hanzi_count": 20,
        }
        initial_gloss = (
            "## Chapter 2: Kingdom\n\n"
            "Opening paragraph one sets the calm morning scene.\n\n"
            "Second paragraph introduces the winding mountain road.\n\n"
            "Third paragraph shows Yang Fan entering his sacred domain.\n\n"
            "Fourth paragraph describes the ringing bronze bells.\n\n"
            "Fifth paragraph closes the chapter on a quiet note."
        )
        seen_prompts_2 = []

        def fake_surgery_gloss(prompt, level, model=tr.MODEL):
            seen_prompts_2.append(prompt)
            return (
                "[PARAGRAPH 2]\nSecond paragraph introduces the winding mountain road.\n\n"
                "[PARAGRAPH 3]\nThird paragraph shows Yang Fan entering his Divine Kingdom.\n\n"
                "[PARAGRAPH 4]\nFourth paragraph describes the ringing bronze bells.",
                (40, 25, 0),
            )

        with patch.object(tr, "call_gemini_with_backoff", side_effect=fake_surgery_gloss):
            res2 = tr.heal_chapter_from_initial(
                chapter=ch_gloss,
                bible=bible,
                recap_by_index={},
                initial_translation=initial_gloss,
                initial_issues=["Missing locked glossary terms: 神国 -> Divine Kingdom"],
                initial_word_count=42,
                initial_ratio=2.1,
                initial_tokens=(90, 50, 0),
                max_retries=2,
                paragraph_surgery=True,
            )

        self.assertEqual(res2["qa_status"], "auto_healed")
        self.assertEqual(res2["retries"], 1)
        self.assertIn("PARAGRAPH SURGERY", seen_prompts_2[0])
        self.assertIn("[Source Paragraph 3] 第三段杨凡进入神国。", seen_prompts_2[0])
        self.assertNotIn("Opening paragraph one", seen_prompts_2[0])
        self.assertNotIn("Fifth paragraph closes", seen_prompts_2[0])
        self.assertIn("Divine Kingdom", res2["translation"])

        # Case 3: Low completeness ratio (< 0.38) MUST skip Paragraph Surgery and use full rewrite
        seen_prompts_3 = []

        def fake_full_retry(prompt, level, model=tr.MODEL):
            seen_prompts_3.append((level, prompt))
            return (
                "## Chapter 2: Kingdom\n\n"
                "Yang Fan entered the Divine Kingdom and looked across the golden halls "
                "while bells rang throughout the vast realm.",
                (80, 40, 10),
            )

        with patch.object(tr, "call_gemini_with_backoff", side_effect=fake_full_retry):
            res3 = tr.heal_chapter_from_initial(
                chapter=ch_gloss,
                bible=bible,
                recap_by_index={},
                initial_translation="## Chapter 2: Kingdom\n\nShort.",
                initial_issues=[
                    "Low completeness ratio 0.050 (1 words / 20 hanzi < 0.38)",
                    "Missing locked glossary terms: 神国 -> Divine Kingdom",
                ],
                initial_word_count=1,
                initial_ratio=0.05,
                initial_tokens=(50, 10, 0),
                max_retries=2,
                paragraph_surgery=True,
            )

        self.assertEqual(res3["qa_status"], "auto_healed")
        self.assertEqual(res3["retries"], 1)
        self.assertEqual(seen_prompts_3[0][0], types.ThinkingLevel.MEDIUM)
        self.assertIn("=== SOURCE CHAPTER TO TRANSLATE ===", seen_prompts_3[0][1])
        self.assertNotIn("PARAGRAPH SURGERY", seen_prompts_3[0][1])

        # Case 4: Surgery fails QA on attempt 1 -> falls back to full rewrite on attempt 2
        seen_prompts_4 = []

        def fake_surgery_then_full(prompt, level, model=tr.MODEL):
            seen_prompts_4.append(prompt)
            if len(seen_prompts_4) == 1:
                return "[PARAGRAPH 3]\nStill broken without the locked term.", (20, 10, 0)
            return (
                "## Chapter 2: Kingdom\n\n"
                "Opening paragraph one.\n\nYang Fan walked into his Divine Kingdom peacefully today.",
                (90, 40, 5),
            )

        with patch.object(tr, "call_gemini_with_backoff", side_effect=fake_surgery_then_full):
            res4 = tr.heal_chapter_from_initial(
                chapter=ch_gloss,
                bible=bible,
                recap_by_index={},
                initial_translation=initial_gloss,
                initial_issues=["Missing locked glossary terms: 神国 -> Divine Kingdom"],
                initial_word_count=42,
                initial_ratio=2.1,
                initial_tokens=(90, 50, 0),
                max_retries=2,
                paragraph_surgery=True,
            )

        self.assertEqual(res4["qa_status"], "auto_healed")
        self.assertEqual(res4["retries"], 2)
        self.assertIn("PARAGRAPH SURGERY", seen_prompts_4[0])
        self.assertIn("=== SOURCE CHAPTER TO TRANSLATE ===", seen_prompts_4[1])

    def test_llm_client_openai_json_thinking_fallback_and_prose_payloads(self) -> None:
        class MiniSchema(BaseModel):
            name: str
            count: int

        # 1. Local JSON: starts with enable_thinking=True, fails validation, retries with False
        local_requests = []

        def fake_local_create(**kwargs):
            local_requests.append(kwargs)
            if len(local_requests) == 1:
                content = "<think>long reasoning...</think>INVALID NOT JSON"
                usage = SimpleNamespace(
                    prompt_tokens=100,
                    completion_tokens=40,
                    completion_tokens_details=SimpleNamespace(reasoning_tokens=30),
                    prompt_tokens_details=None,
                )
            else:
                content = '{"name": "Gray Realm", "count": 3}'
                usage = SimpleNamespace(
                    prompt_tokens=90,
                    completion_tokens=12,
                    completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
                    prompt_tokens_details=None,
                )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                usage=usage,
            )

        fake_local_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_local_create))
        )
        parsed_local, usage_local = llm.call_openai_json(
            fake_local_client,
            provider="local",
            model="qwen3.5-9b",
            system_instruction="Extract.",
            prompt="Input.",
            schema_cls=MiniSchema,
        )
        self.assertEqual(parsed_local, MiniSchema(name="Gray Realm", count=3))
        self.assertEqual(len(local_requests), 2)
        self.assertEqual(
            local_requests[0]["response_format"]["json_schema"]["strict"], True
        )
        self.assertEqual(
            local_requests[0]["extra_body"],
            {"chat_template_kwargs": {"enable_thinking": True}},
        )
        self.assertEqual(
            local_requests[1]["extra_body"],
            {"chat_template_kwargs": {"enable_thinking": False}},
        )
        self.assertEqual(
            usage_local,
            {"input": 190, "output": 52, "thought": 30, "cached_input": 0},
        )

        # 2. Local prose: strictly passes enable_thinking=False
        prose_reqs = []

        def fake_local_prose(**kwargs):
            prose_reqs.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Translated text."))],
                usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10),
            )

        fake_local_prose_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_local_prose))
        )
        prose_out, prose_usage = llm.call_openai_prose(
            fake_local_prose_client,
            provider="local",
            model="qwen3.5-9b",
            system_instruction="Translate.",
            prompt="Source.",
        )
        self.assertEqual(prose_out, "Translated text.")
        self.assertEqual(
            prose_reqs[0]["extra_body"],
            {"chat_template_kwargs": {"enable_thinking": False}},
        )
        self.assertEqual(prose_usage["input"], 50)

        # 3. DeepSeek prose: passes thinking disabled, safely falls back if 400 raised
        ds_reqs = []

        class _FakeBadRequest(openai.BadRequestError):
            def __init__(self, msg: str) -> None:
                Exception.__init__(self, msg)
                self.status_code = 400

        def fake_ds_prose(**kwargs):
            ds_reqs.append(kwargs)
            if len(ds_reqs) == 1:
                raise _FakeBadRequest("unknown field thinking")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="DeepSeek prose."))],
                usage=SimpleNamespace(
                    prompt_tokens=1000,
                    completion_tokens=200,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=600),
                    completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
                ),
            )

        fake_ds_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_ds_prose))
        )
        ds_text, ds_usage = llm.call_openai_prose(
            fake_ds_client,
            provider="deepseek",
            model="deepseek-flash",
            system_instruction="Translate.",
            prompt="Source.",
        )
        self.assertEqual(ds_text, "DeepSeek prose.")
        self.assertEqual(ds_reqs[0]["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertNotIn("extra_body", ds_reqs[1])
        self.assertEqual(ds_reqs[1]["reasoning_effort"], "none")
        self.assertEqual(ds_usage["cached_input"], 600)

        # 3b. Full 3-stage DeepSeek prose fallback + hidden reasoning-token warning
        ds3_reqs = []

        def fake_ds_prose_3stage(**kwargs):
            ds3_reqs.append(kwargs)
            if len(ds3_reqs) == 1:
                raise _FakeBadRequest("unknown field thinking")
            if len(ds3_reqs) == 2:
                raise _FakeBadRequest("unknown field reasoning_effort")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Fallback prose."))],
                usage=SimpleNamespace(
                    prompt_tokens=100,
                    completion_tokens=40,
                    completion_tokens_details=SimpleNamespace(reasoning_tokens=150),
                ),
            )

        fake_ds3_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_ds_prose_3stage))
        )
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            ds3_text, ds3_usage = llm.call_openai_prose(
                fake_ds3_client,
                provider="deepseek",
                model="deepseek-flash",
                system_instruction="Translate.",
                prompt="Source.",
            )
        self.assertEqual(ds3_text, "Fallback prose.")
        self.assertEqual(len(ds3_reqs), 3)
        self.assertEqual(ds3_reqs[0]["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertEqual(ds3_reqs[1]["reasoning_effort"], "none")
        self.assertNotIn("extra_body", ds3_reqs[1])
        self.assertNotIn("extra_body", ds3_reqs[2])
        self.assertNotIn("reasoning_effort", ds3_reqs[2])
        self.assertEqual(ds3_usage["thought"], 150)
        self.assertIn("[DeepSeek Warning]", stderr_buf.getvalue())
        self.assertIn("150 reasoning token(s)", stderr_buf.getvalue())

        # 3c. DeepSeek JSON fallback: thinking 400 -> reasoning_effort ("none" and "high")
        for think_flag, expected_effort in ((False, "none"), (True, "high")):
            ds_json_reqs = []

            def fake_ds_json(**kwargs):
                ds_json_reqs.append(kwargs)
                if len(ds_json_reqs) == 1:
                    raise _FakeBadRequest("unknown field thinking")
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content='{"name": "Realm", "count": 7}'))],
                    usage=SimpleNamespace(
                        prompt_tokens=40,
                        completion_tokens=10,
                        completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
                    ),
                )

            fake_ds_json_client = SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(create=fake_ds_json))
            )
            parsed_ds, _ = llm.call_openai_json(
                fake_ds_json_client,
                provider="deepseek",
                model="deepseek-flash",
                system_instruction="Return JSON.",
                prompt="Extract.",
                schema_cls=MiniSchema,
                enable_thinking=think_flag,
            )
            self.assertEqual(parsed_ds.count, 7)
            self.assertEqual(len(ds_json_reqs), 2)
            self.assertEqual(
                ds_json_reqs[0]["extra_body"],
                {"thinking": {"type": "enabled" if think_flag else "disabled"}},
            )
            self.assertEqual(ds_json_reqs[1]["reasoning_effort"], expected_effort)
            self.assertNotIn("extra_body", ds_json_reqs[1])

        # DeepSeek cost math check
        cost_ds = tr._compute_cost_usd(
            [
                {
                    "tokens": {
                        "input": 1_000_000,
                        "cached_input": 500_000,
                        "output": 1_000_000,
                        "thought": 0,
                    }
                }
            ],
            provider="deepseek",
        )
        # 0.5M * 0.15 + 0.5M * 0.003 + 1M * 0.60 = 0.075 + 0.0015 + 0.60 = 0.6765
        self.assertAlmostEqual(cost_ds, 0.6765, places=6)
        self.assertEqual(
            tr._compute_cost_usd(
                [{"tokens": {"input": 50000, "output": 10000, "thought": 0}}],
                provider="local",
            ),
            0.0,
        )

    def test_translate_batch_rejected_on_non_gemini_and_local_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"

            chapters_path.write_text(
                json.dumps([{"index": 1, "title": "Ch1", "text": "杨凡看着神国。"}]),
                encoding="utf-8",
            )
            bible_path.write_text(
                json.dumps(_sample_bible().model_dump()), encoding="utf-8"
            )

            for prov in ("deepseek", "local"):
                rc_err = tr.main(
                    [
                        "--provider",
                        prov,
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--batch",
                    ]
                )
                self.assertEqual(rc_err, 1)

            seen_calls = []

            def fake_local_prose(client, *, provider, model, system_instruction, prompt, temperature=None):
                seen_calls.append((provider, model))
                return (
                    "## Chapter 1: Awakening\n\nYang Fan looked at his Divine Kingdom calmly.",
                    {"input": 100, "output": 30, "thought": 0, "cached_input": 0},
                )

            with (
                patch.object(llm, "get_openai_client", return_value=SimpleNamespace()),
                patch.object(llm, "call_openai_prose", side_effect=fake_local_prose),
            ):
                rc_ok = tr.main(
                    [
                        "--provider",
                        "local",
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--no-resume",
                    ]
                )
            self.assertEqual(rc_ok, 0)
            self.assertEqual(seen_calls, [("local", "qwen3.5-9b")])
            saved = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved["metadata"]["provider"], "local")
            self.assertEqual(saved["metadata"]["model"], "qwen3.5-9b")
            self.assertEqual(saved["metadata"]["workers"], 6)
            self.assertEqual(saved["metadata"]["estimated_cost_usd"], 0.0)

    def test_story_bible_local_defaults_micro_batches_and_parallel_recaps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            # 7 chapters -> with local default --batch-size 5, runs batches of 5 and 2
            chapters = [
                {"index": i, "title": f"第{i}章", "text": f"杨凡第{i}章内容。"}
                for i in range(1, 8)
            ]
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")

            recap_models = []
            json_calls = []

            def fake_prose(client, *, provider, model, system_instruction, prompt, temperature=None):
                recap_models.append((provider, model))
                first_line = prompt.splitlines()[0]
                ch_num = int(first_line.split("CHAPTER ")[1].split(":")[0])
                return f"Yang Fan acted in chapter {ch_num}. Situation resolved.", {
                    "input": 20,
                    "output": 10,
                    "thought": 0,
                    "cached_input": 0,
                }

            def fake_json(
                client,
                *,
                provider,
                model,
                system_instruction,
                prompt,
                schema_cls,
                enable_thinking=None,
                temperature=0.2,
            ):
                json_calls.append((provider, model, schema_cls.__name__, enable_thinking))
                if schema_cls is sb.StoryBible:
                    return (
                        sb.StoryBible(
                            world_profile=sb.WorldProfile(
                                genre="LitRPG",
                                tone="Crisp",
                                naming_rules="Pinyin",
                                discovered_topics=["realms"],
                            ),
                            characters=[
                                sb.CharacterEntry(
                                    zh="杨凡",
                                    en="Yang Fan",
                                    aliases=[],
                                    gender="male",
                                    role="MC",
                                    address_notes="Yang Fan",
                                )
                            ],
                            hierarchies=[],
                            lore_entries=[],
                            chapter_recaps=[],
                        ),
                        {"input": 100, "output": 50, "thought": 20, "cached_input": 0},
                    )
                if schema_cls is sb.StoryBibleDelta:
                    return (
                        sb.StoryBibleDelta(
                            new_discovered_topics=[],
                            new_characters=[],
                            character_alias_updates=[],
                            new_hierarchies=[],
                            new_lore_entries=[],
                            chapter_recaps=[],
                        ),
                        {"input": 80, "output": 30, "thought": 10, "cached_input": 0},
                    )
                raise AssertionError(f"Unexpected schema {schema_cls}")

            with (
                patch.object(llm, "get_openai_client", return_value=SimpleNamespace()),
                patch.object(llm, "call_openai_prose", side_effect=fake_prose),
                patch.object(llm, "call_openai_json", side_effect=fake_json),
            ):
                rc = sb.main(
                    [
                        "--provider",
                        "local",
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--no-lint",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(len(recap_models), 7)
            self.assertTrue(all(m == ("local", "qwen3.5-9b") for m in recap_models))
            # Batch 1 (chapters 1..5) + Batch 2 (chapters 6..7) BOTH ran
            self.assertEqual(
                json_calls,
                [
                    ("local", "qwen3.5-9b", "StoryBible", True),
                    ("local", "qwen3.5-9b", "StoryBibleDelta", True),
                ],
            )
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual([r["index"] for r in saved["chapter_recaps"]], list(range(1, 8)))
            self.assertFalse(out_path.with_name("story_bible_recaps.json").exists())


class TestProductionReliabilityLearnings(unittest.TestCase):
    def test_refusal_detection_and_split_half_rescue(self) -> None:
        # Refusal in opening 600 chars + ratio < 0.45 triggers QA failure
        refusal_text = (
            "## Chapter 10: Trial\n\n"
            "I am unable to provide a full translation of this lengthy chapter, "
            "so I will offer a concise summary instead."
        )
        issues, _wc, ratio = tr.run_qa_checks(
            refusal_text, hanzi_count=200, required_glossary=[]
        )
        self.assertLess(ratio, 0.45)
        self.assertTrue(
            any(i.startswith("Refusal/summary fallback detected") for i in issues)
        )
        self.assertEqual(tr.choose_retry_thinking_level(issues), types.ThinkingLevel.MEDIUM)

        # Same phrase in dialogue when ratio >= 0.45 does NOT trigger refusal
        normal_dialogue = (
            "## Chapter 10: Trial\n\n"
            "\"I am unable to provide those supplies today,\" the merchant said quietly, "
            "stepping back behind the counter as rain hammered the stone courtyard outside."
        )
        issues_ok, _wc_ok, ratio_ok = tr.run_qa_checks(
            normal_dialogue, hanzi_count=30, required_glossary=[]
        )
        self.assertGreaterEqual(ratio_ok, 0.45)
        self.assertEqual(issues_ok, [])

        # Automatic 2-half split rescue on refusal
        bible = _sample_bible().model_dump()
        ch = {
            "index": 10,
            "title": "第十章 神国初现",
            "text": "杨凡走进第一座大殿，仔细观察着壁画。\n\n随后他步入神国核心，感受着无尽法则的流动。",
            "hanzi_count": 100,
        }
        seen_prompts = []

        def fake_gemini(prompt, level, model=tr.MODEL):
            seen_prompts.append((level, prompt))
            if len(seen_prompts) == 1:
                return refusal_text, (50, 20, 0)
            if len(seen_prompts) == 2:
                return (
                    "## Chapter 10: Divine Kingdom Revealed\n\n"
                    "Yang Fan stepped quietly into the first grand stone hall and studied the ancient murals "
                    "depicting forgotten battles across the stars before moving deeper inside.",
                    (40, 25, 5),
                )
            # Simulate Half 2 accidentally emitting a heading -> should be stripped on stitch
            return (
                "## Chapter 10: Continued\n\n"
                "Soon after, he entered the luminous core of the Divine Kingdom and sensed boundless cosmic laws "
                "flowing silently all around him in every direction.",
                (40, 28, 5),
            )

        with patch.object(tr, "call_gemini_with_backoff", side_effect=fake_gemini):
            res = tr.translate_chapter(ch, bible, {}, max_retries=2)

        self.assertEqual(res["qa_status"], "auto_healed")
        self.assertEqual(res["retries"], 1)
        self.assertEqual(len(seen_prompts), 3)
        self.assertEqual(seen_prompts[1][0], types.ThinkingLevel.MEDIUM)
        self.assertIn("[PART 1 OF 2]", seen_prompts[1][1])
        self.assertIn("[PART 2 OF 2", seen_prompts[2][1])
        # Only a single ## Chapter 10 header exists in stitched output
        self.assertEqual(res["translation"].count("## Chapter 10"), 1)
        self.assertIn("first grand stone hall", res["translation"])
        self.assertIn("luminous core of the Divine Kingdom", res["translation"])

    def test_normalize_chapter_header_variants(self) -> None:
        valid = "## Chapter 5: The Dawn\n\nYang Fan looked up."
        self.assertEqual(tr.normalize_chapter_header(valid, 5, "Ignored"), valid)

        self.assertEqual(
            tr.normalize_chapter_header("# Chapter 5: The Dawn\nBody text.", 5),
            "## Chapter 5: The Dawn\n\nBody text.",
        )
        self.assertEqual(
            tr.normalize_chapter_header("### Chapter 99 — Deep Night\n\nLine one.", 5),
            "## Chapter 5: Deep Night\n\nLine one.",
        )
        self.assertEqual(
            tr.normalize_chapter_header("**Chapter 5: Iron Will**\n\nHe stood firm.", 5),
            "## Chapter 5: Iron Will\n\nHe stood firm.",
        )
        self.assertEqual(
            tr.normalize_chapter_header("Chapter 5: Quiet Rain\n\nRain fell.", 5),
            "## Chapter 5: Quiet Rain\n\nRain fell.",
        )
        # Missing header entirely -> prepends ## Chapter N (with English fallback if clean, else no Hanzi)
        self.assertEqual(
            tr.normalize_chapter_header("Yang Fan opened his eyes.", 7, "Awakening"),
            "## Chapter 7: Awakening\n\nYang Fan opened his eyes.",
        )
        self.assertEqual(
            tr.normalize_chapter_header("Yang Fan opened his eyes.", 7, "第七章 觉醒"),
            "## Chapter 7\n\nYang Fan opened his eyes.",
        )

    def test_longest_match_first_glossary_masking(self) -> None:
        bible = {
            "world_profile": {"genre": "Historical", "tone": "Formal", "naming_rules": "Natural"},
            "characters": [],
            "hierarchies": [],
            "lore_entries": [
                {
                    "topic": "titles",
                    "zh": "国公",
                    "en": "Duke",
                    "usage_note": "Generic noble rank",
                },
                {
                    "topic": "titles",
                    "zh": "星国公",
                    "en": "Star Duke",
                    "usage_note": "Specific peerage title",
                },
            ],
        }

        # Only 星国公 appears -> 国公 must NOT trigger standalone QA check
        ch_compound = {"index": 1, "title": "第一章", "text": "星国公走进大殿。"}
        ctx_compound = tr.build_chapter_context(ch_compound, bible, {})
        self.assertEqual(ctx_compound["required_glossary"], [("星国公", "Star Duke")])

        # Translating 星国公 as "Star Duke" passes QA (would fail if "Duke" wasn't enough or if separate check wanted both)
        issues, _, _ = tr.run_qa_checks(
            "## Chapter 1: Court\n\nThe Star Duke walked calmly into the grand palace hall today.",
            hanzi_count=8,
            required_glossary=ctx_compound["required_glossary"],
        )
        self.assertEqual(issues, [])

        # When 国公 ALSO appears independently outside 星国公, both are matched
        ch_both = {"index": 2, "title": "第二章", "text": "星国公与另一位国公并肩而立。"}
        ctx_both = tr.build_chapter_context(ch_both, bible, {})
        self.assertEqual(
            set(ctx_both["required_glossary"]),
            {("星国公", "Star Duke"), ("国公", "Duke")},
        )

    def test_linter_filler_suffix_rule_and_modern_promo_stripping(self) -> None:
        self.assertIn("Duke of the Realm", sb.LINT_SYSTEM_INSTRUCTION)
        self.assertIn("Sweeping Earth Path", sb.LINT_SYSTEM_INSTRUCTION)
        self.assertIn("道", sb.LINT_SYSTEM_INSTRUCTION)

        raw = (
            "第一章 初试锋芒\n\n"
            "第一段正文描写杨凡在晨光中练剑，动作行云流水。\n\n"
            "第二段写他想起朋友说过：“今晚微博和抖音都有直播间抽奖活动，还送周边呢！”\n\n"
            "第三段写他收剑入鞘，转身走入高塔之中，神色平静而坚定。\n\n"
            "欢迎关注我的微博和公众号，今晚抖音直播间抽奖送周边！\n\n"
            "请假条：明天爆更五章，动画定档下周番剧同步上线！\n"
        )
        cleaned = ing.strip_author_notes(raw)
        self.assertIn("第一段正文描写杨凡在晨光中练剑", cleaned)
        self.assertIn("“今晚微博和抖音都有直播间抽奖活动，还送周边呢！”", cleaned)
        self.assertIn("第三段写他收剑入鞘", cleaned)
        self.assertNotIn("欢迎关注我的微博", cleaned)
        self.assertNotIn("请假条", cleaned)
        self.assertNotIn("动画定档", cleaned)

    def test_post_run_auditor_cli_and_false_positive_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            clean_json = tmp_dir / "clean.json"
            dirty_json = tmp_dir / "dirty.json"

            chapters_path.write_text(
                json.dumps(
                    [
                        {
                            "index": 1,
                            "title": "第一章",
                            "text": "第一段。\n\n第二段。\n\n第三段。\n\n第四段。",
                            "hanzi_count": 12,
                        },
                        {
                            "index": 500,
                            "title": "第五百章",
                            "text": "第一段。\n\n第二段。\n\n第三段。",
                            "hanzi_count": 20,
                        },
                    ]
                ),
                encoding="utf-8",
            )

            # Clean payload includes "as an air purifier" (must NOT trigger \bas an ai\b!)
            # and dialogue mentioning "I am unable to provide" at high ratio (must NOT trigger refusal)
            clean_payload = {
                "metadata": {},
                "chapters": [
                    {
                        "index": 1,
                        "hanzi_count": 12,
                        "completeness_ratio": 1.5,
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "retries": 0,
                        "translation": (
                            "## Chapter 1: Clean Air\n\n"
                            "The machine worked as an air purifier inside the stone room.\n\n"
                            "\"I am unable to provide more cores right now,\" Chen smiled.\n\n"
                            "They walked out before noon.\n\n"
                            "The street stayed quiet."
                        ),
                    },
                    {
                        "index": 500,
                        "hanzi_count": 20,
                        "completeness_ratio": 1.2,
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "retries": 0,
                        "translation": (
                            "## Chapter 500: Milestone\n\n"
                            "Para one.\n\nPara two.\n\nPara three."
                        ),
                    },
                ],
            }
            clean_json.write_text(json.dumps(clean_payload), encoding="utf-8")

            report_clean = aud.audit_translations(
                clean_payload,
                raw_chapters=json.loads(chapters_path.read_text(encoding="utf-8")),
            )
            self.assertEqual(report_clean["ai_chatter_hits"], [])
            self.assertEqual(report_clean["refusal_hits"], [])
            self.assertEqual(report_clean["missing_header_chapters"], [])
            self.assertEqual(report_clean["hanzi_leak_chapters"], [])
            self.assertFalse(report_clean["has_critical"])

            rc_clean = aud.main(
                [
                    "--in-json",
                    str(clean_json),
                    "--chapters",
                    str(chapters_path),
                    "--sample",
                    "1,500",
                    "--fail-on-critical",
                ]
            )
            self.assertEqual(rc_clean, 0)

            # Dirty payload triggers critical exit code 1 with --fail-on-critical
            dirty_payload = {
                "metadata": {},
                "chapters": [
                    {
                        "index": 1,
                        "hanzi_count": 100,
                        "completeness_ratio": 0.15,
                        "qa_status": "flagged",
                        "qa_issues": ["Leftover Hanzi detected"],
                        "retries": 2,
                        "translation": (
                            "I am unable to provide a full translation of 禁区 today.\n\n"
                            "Follow my Weibo for giveaway merchandise!"
                        ),
                    }
                ],
            }
            dirty_json.write_text(json.dumps(dirty_payload), encoding="utf-8")
            report_dirty = aud.audit_translations(dirty_payload)
            self.assertTrue(report_dirty["has_critical"])
            self.assertEqual(len(report_dirty["hanzi_leak_chapters"]), 1)
            self.assertEqual(report_dirty["missing_header_chapters"], [1])
            self.assertEqual(len(report_dirty["refusal_hits"]), 1)
            self.assertEqual(len(report_dirty["trailing_promo_hits"]), 1)

            rc_dirty = aud.main(
                ["--in-json", str(dirty_json), "--fail-on-critical"]
            )
            self.assertEqual(rc_dirty, 1)


class TestAnthropicProviderAndBatch(unittest.TestCase):
    def test_anthropic_env_default_model_payloads_and_block_extraction(self) -> None:
        class MiniSchema(BaseModel):
            title: str
            rank: int

        with patch.dict(os.environ, {}, clear=True):
            err = llm.validate_provider_env("anthropic")
            self.assertIsNotNone(err)
            self.assertIn("ANTHROPIC_API_KEY", err or "")

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ant-test-key"}):
            self.assertIsNone(llm.validate_provider_env("anthropic"))

        self.assertEqual(llm.resolve_model("anthropic", None), "claude-sonnet-5-5")

        forbidden_keys = {"temperature", "top_p", "top_k", "budget_tokens"}

        # 1. Prose payloads across Haiku 5.5, Sonnet 5.5, Opus 5.5 + leading thinking blocks + cache usage
        prose_requests = []

        def fake_messages_create(**kwargs):
            prose_requests.append(kwargs)
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[
                    SimpleNamespace(type="thinking", thinking="internal thoughts..."),
                    SimpleNamespace(type="text", text="## Chapter 1: Dawn\n\n"),
                    SimpleNamespace(type="text", text="Yang Fan looked at the Divine Kingdom."),
                ],
                usage=SimpleNamespace(
                    input_tokens=100,
                    cache_creation_input_tokens=400,
                    cache_read_input_tokens=1500,
                    output_tokens=250,
                ),
            )

        fake_client = SimpleNamespace(
            messages=SimpleNamespace(create=fake_messages_create)
        )

        # Haiku 5.5 -> thinking={"type": "disabled"}
        txt_h, usage_h = llm.call_anthropic_prose(
            fake_client,
            model="claude-haiku-5-5",
            system_instruction="Translate.",
            prompt="Chapter 1",
        )
        self.assertEqual(
            txt_h, "## Chapter 1: Dawn\n\nYang Fan looked at the Divine Kingdom."
        )
        self.assertEqual(prose_requests[0]["thinking"], {"type": "disabled"})
        self.assertEqual(prose_requests[0]["max_tokens"], 16384)
        self.assertEqual(
            prose_requests[0]["system"],
            [
                {
                    "type": "text",
                    "text": "Translate.",
                    "cache_control": {"type": "ephemeral"},
                }
            ],
        )
        self.assertEqual(
            usage_h,
            {
                "input": 2000,
                "output": 250,
                "thought": 0,
                "cached_input": 1500,
                "cache_write_input": 400,
            },
        )

        # Sonnet 5.5 -> thinking={"type": "between_tools"}
        llm.call_anthropic_prose(
            fake_client,
            model="claude-sonnet-5-5",
            system_instruction="Translate.",
            prompt="Chapter 1",
        )
        self.assertEqual(prose_requests[1]["thinking"], {"type": "between_tools"})

        # Opus 5.5 -> omit thinking, set output_config={"effort": "low"}
        llm.call_anthropic_prose(
            fake_client,
            model="claude-opus-5-5",
            system_instruction="Translate.",
            prompt="Chapter 1",
        )
        self.assertNotIn("thinking", prose_requests[2])
        self.assertEqual(prose_requests[2]["output_config"], {"effort": "low"})

        for req in prose_requests:
            self.assertTrue(forbidden_keys.isdisjoint(req.keys()))

        # 2. Structured JSON via client.messages.parse -> adaptive thinking, max_tokens=16384, cache_control
        parse_requests = []

        def fake_messages_parse(**kwargs):
            parse_requests.append(kwargs)
            return SimpleNamespace(
                stop_reason="end_turn",
                parsed_output=MiniSchema(title="Realm", rank=1),
                content=[
                    SimpleNamespace(type="thinking", thinking="adaptive reasoning"),
                    SimpleNamespace(type="text", text='{"title": "Realm", "rank": 1}'),
                ],
                usage=SimpleNamespace(
                    input_tokens=300,
                    cache_creation_input_tokens=0,
                    cache_read_input_tokens=700,
                    output_tokens=45,
                ),
            )

        fake_parse_client = SimpleNamespace(
            messages=SimpleNamespace(parse=fake_messages_parse, create=fake_messages_create)
        )
        parsed_obj, parsed_usage = llm.call_anthropic_json(
            fake_parse_client,
            model="claude-sonnet-5-5",
            system_instruction="Extract JSON.",
            prompt="Chapters",
            schema_cls=MiniSchema,
            max_tokens=16384,
        )
        self.assertEqual(parsed_obj, MiniSchema(title="Realm", rank=1))
        self.assertEqual(parsed_usage, {"input": 1000, "output": 45, "thought": 0, "cached_input": 700})
        self.assertEqual(parse_requests[0]["thinking"], {"type": "adaptive"})
        self.assertEqual(parse_requests[0]["max_tokens"], 16384)
        self.assertIs(parse_requests[0]["output_format"], MiniSchema)
        self.assertEqual(
            parse_requests[0]["system"][0]["cache_control"], {"type": "ephemeral"}
        )
        self.assertTrue(forbidden_keys.isdisjoint(parse_requests[0].keys()))

    def test_anthropic_refusal_handling_and_split_half_rescue(self) -> None:
        bible = _sample_bible().model_dump()
        ch = {
            "index": 3,
            "title": "第三章 试炼",
            "text": "杨凡走进第一座大殿，仔细观察着壁画。\n\n随后他步入神国核心，感受着无尽法则的流动。",
            "hanzi_count": 40,
        }

        calls = []

        def fake_create(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return SimpleNamespace(
                    stop_reason="refusal",
                    content=[SimpleNamespace(type="text", text="")],
                    usage=SimpleNamespace(
                        input_tokens=200,
                        cache_creation_input_tokens=0,
                        cache_read_input_tokens=0,
                        output_tokens=15,
                    ),
                )
            if len(calls) == 2:
                return SimpleNamespace(
                    stop_reason="end_turn",
                    content=[
                        SimpleNamespace(type="thinking", thinking="t1"),
                        SimpleNamespace(
                            type="text",
                            text=(
                                "## Chapter 3: The Trial\n\n"
                                "Yang Fan stepped into the first grand hall and carefully studied the ancient murals."
                            ),
                        ),
                    ],
                    usage=SimpleNamespace(
                        input_tokens=150,
                        cache_creation_input_tokens=0,
                        cache_read_input_tokens=100,
                        output_tokens=30,
                    ),
                )
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[
                    SimpleNamespace(
                        type="text",
                        text=(
                            "Soon after, he stepped into the core of the Divine Kingdom and sensed boundless laws flowing."
                        ),
                    )
                ],
                usage=SimpleNamespace(
                    input_tokens=150,
                    cache_creation_input_tokens=0,
                    cache_read_input_tokens=100,
                    output_tokens=32,
                ),
            )

        fake_client = SimpleNamespace(messages=SimpleNamespace(create=fake_create))
        with patch.object(llm, "get_anthropic_client", return_value=fake_client):
            res = tr.translate_chapter(
                ch,
                bible,
                {},
                max_retries=2,
                model="claude-sonnet-5-5",
                provider="anthropic",
            )

        self.assertEqual(res["qa_status"], "auto_healed")
        self.assertEqual(res["retries"], 1)
        self.assertEqual(len(calls), 3)
        self.assertIn("Stop_reason='refusal'".lower(), res["initial_qa_issues"][0].lower())
        self.assertIn("Divine Kingdom", res["translation"])
        self.assertEqual(res["tokens"]["input"], 700)
        self.assertEqual(res["tokens"]["cached_input"], 200)
        self.assertEqual(res["tokens"]["output"], 77)

    def test_anthropic_story_bible_pass1_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters_path.write_text(
                json.dumps(
                    [
                        {"index": 1, "title": "Ch1", "text": "杨凡看着神力。"},
                        {"index": 2, "title": "Ch2", "text": "杨凡看着神威。"},
                    ]
                ),
                encoding="utf-8",
            )

            base_bible = sb.StoryBible(
                world_profile=sb.WorldProfile(
                    genre="Sci-Fi",
                    tone="Crisp",
                    naming_rules="Pinyin",
                    discovered_topics=["talent"],
                ),
                characters=[
                    sb.CharacterEntry(
                        zh="杨凡",
                        en="Yang Fan",
                        aliases=[],
                        gender="male",
                        role="MC",
                        address_notes="Yang Fan",
                    )
                ],
                hierarchies=[],
                lore_entries=[
                    sb.LoreEntry(topic="talent", zh="神力", en="Divine Power", usage_note="u1")
                ],
                chapter_recaps=[sb.ChapterRecap(index=1, recap="R1")],
            )
            delta_bible = sb.StoryBibleDelta(
                new_discovered_topics=[],
                new_characters=[],
                character_alias_updates=[],
                new_hierarchies=[],
                new_lore_entries=[
                    sb.LoreEntry(topic="talent", zh="神威", en="Divine Power", usage_note="u2")
                ],
                chapter_recaps=[sb.ChapterRecap(index=2, recap="R2")],
            )

            seen_schemas = []

            def fake_call_json(
                client,
                *,
                model,
                system_instruction,
                prompt,
                schema_cls,
                max_tokens=32768,
                thinking_level=None,
            ):
                seen_schemas.append((model, schema_cls.__name__, thinking_level))
                if schema_cls is sb.StoryBible:
                    return base_bible, {"input": 100, "output": 50, "thought": 0, "cached_input": 0}
                if schema_cls is sb.StoryBibleDelta:
                    return delta_bible, {"input": 90, "output": 40, "thought": 0, "cached_input": 50}
                if schema_cls is sb.CollisionResolution:
                    return (
                        sb.CollisionResolution(
                            fixes=[sb.CollisionFix(zh="神威", new_en="Divine Might", section="lore")]
                        ),
                        {"input": 30, "output": 10, "thought": 0, "cached_input": 0},
                    )
                if schema_cls is sb.StoryBibleLintPatch:
                    return (
                        sb.StoryBibleLintPatch(
                            drop_lore_zh=[],
                            prune_aliases=[],
                            refine_lore=[],
                            patch_hierarchy_tiers=[],
                        ),
                        {"input": 20, "output": 10, "thought": 0, "cached_input": 0},
                    )
                raise AssertionError(f"Unexpected schema {schema_cls}")

            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ant-key"}),
                patch.object(llm, "get_anthropic_client", return_value=SimpleNamespace()),
                patch.object(llm, "call_anthropic_json", side_effect=fake_call_json),
            ):
                rc = sb.main(
                    [
                        "--provider",
                        "anthropic",
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "1",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(
                seen_schemas,
                [
                    ("claude-sonnet-5-5", "StoryBible", "HIGH"),
                    ("claude-sonnet-5-5", "StoryBibleDelta", "MEDIUM"),
                    ("claude-sonnet-5-5", "CollisionResolution", "MEDIUM"),
                    ("claude-sonnet-5-5", "StoryBibleLintPatch", "MEDIUM"),
                ],
            )
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            lore_map = {e["zh"]: e["en"] for e in saved["lore_entries"]}
            self.assertEqual(lore_map["神威"], "Divine Might")

    def test_anthropic_batch_chunking_surgery_epub_and_resume(self) -> None:
        bible = _sample_bible().model_dump()
        chapters = [
            {
                "index": i,
                "title": f"第{i}章",
                "text": "第一段杨凡站在殿外。\n\n第二段杨凡步入神国之中。",
                "hanzi_count": 20,
            }
            for i in range(1, 4)
        ]

        # 1. End-to-end batch run with chunk_size=2 (2 chunks: [1,2] and [3]),
        #    leading thinking block, Paragraph Surgery live healing on ch 2, and --out-epub
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"
            out_epub = tmp_dir / "book.epub"

            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")

            created_batches = []
            poll_counts = {"msgbatch_1": 0, "msgbatch_2": 0}
            seen_meta_during_poll = []
            checkpoints_before_second_batch = []
            surgery_calls = []

            def fake_batches_create(*, requests):
                if len(created_batches) == 1 and out_json.is_file():
                    saved = json.loads(out_json.read_text(encoding="utf-8"))
                    checkpoints_before_second_batch.append(
                        [c["index"] for c in saved["chapters"]]
                    )
                batch_id = f"msgbatch_{len(created_batches) + 1}"
                created_batches.append((batch_id, requests))
                return SimpleNamespace(id=batch_id, processing_status="in_progress")

            def fake_batches_retrieve(*, message_batch_id):
                meta = json.loads((tmp_dir / "batch_job.json").read_text(encoding="utf-8"))
                seen_meta_during_poll.append(meta)
                poll_counts[message_batch_id] += 1
                status = "ended" if poll_counts[message_batch_id] >= 2 else "in_progress"
                return SimpleNamespace(id=message_batch_id, processing_status=status)

            def fake_batches_results(*, message_batch_id):
                if message_batch_id == "msgbatch_1":
                    return iter(
                        [
                            SimpleNamespace(
                                custom_id="ch_1",
                                result=SimpleNamespace(
                                    type="succeeded",
                                    message=SimpleNamespace(
                                        stop_reason="end_turn",
                                        content=[
                                            SimpleNamespace(type="thinking", thinking="ignore"),
                                            SimpleNamespace(
                                                type="text",
                                                text=(
                                                    "## Chapter 1: Arrival\n\n"
                                                    "Yang Fan stood outside the stone hall.\n\n"
                                                    "Yang Fan stepped calmly into the Divine Kingdom."
                                                ),
                                            ),
                                        ],
                                        usage=SimpleNamespace(
                                            input_tokens=100,
                                            cache_creation_input_tokens=200,
                                            cache_read_input_tokens=700,
                                            output_tokens=100,
                                        ),
                                    ),
                                ),
                            ),
                            # Ch 2 fails QA due to missing locked glossary term -> triggers Paragraph Surgery
                            SimpleNamespace(
                                custom_id="ch_2",
                                result=SimpleNamespace(
                                    type="succeeded",
                                    message=SimpleNamespace(
                                        stop_reason="end_turn",
                                        content=[
                                            SimpleNamespace(
                                                type="text",
                                                text=(
                                                    "## Chapter 2: Entry\n\n"
                                                    "Yang Fan stood outside the grand hall peacefully.\n\n"
                                                    "Yang Fan stepped inside the sacred realm quietly."
                                                ),
                                            )
                                        ],
                                        usage=SimpleNamespace(
                                            input_tokens=100,
                                            cache_creation_input_tokens=0,
                                            cache_read_input_tokens=900,
                                            output_tokens=100,
                                        ),
                                    ),
                                ),
                            ),
                        ]
                    )
                return iter(
                    [
                        SimpleNamespace(
                            custom_id="ch_3",
                            result=SimpleNamespace(
                                type="succeeded",
                                message=SimpleNamespace(
                                    stop_reason="end_turn",
                                    content=[
                                        SimpleNamespace(
                                            type="text",
                                            text=(
                                                "## Chapter 3: Horizon\n\n"
                                                "Yang Fan stood outside the hall.\n\n"
                                                "Yang Fan entered the Divine Kingdom silently."
                                            ),
                                        )
                                    ],
                                    usage=SimpleNamespace(
                                        input_tokens=100,
                                        cache_creation_input_tokens=0,
                                        cache_read_input_tokens=900,
                                        output_tokens=100,
                                    ),
                                ),
                            ),
                        )
                    ]
                )

            def fake_live_create(**kwargs):
                surgery_calls.append(kwargs)
                return SimpleNamespace(
                    stop_reason="end_turn",
                    content=[
                        SimpleNamespace(type="thinking", thinking="fix"),
                        SimpleNamespace(
                            type="text",
                            text="[PARAGRAPH 2]\nYang Fan stepped inside the Divine Kingdom quietly.",
                        ),
                    ],
                    usage=SimpleNamespace(
                        input_tokens=50,
                        cache_creation_input_tokens=0,
                        cache_read_input_tokens=150,
                        output_tokens=20,
                    ),
                )

            fake_client = SimpleNamespace(
                messages=SimpleNamespace(
                    create=fake_live_create,
                    batches=SimpleNamespace(
                        create=fake_batches_create,
                        retrieve=fake_batches_retrieve,
                        results=fake_batches_results,
                    ),
                )
            )

            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ant-key"}),
                patch.object(llm, "get_anthropic_client", return_value=fake_client),
                patch.object(tr.time, "sleep", return_value=None),
            ):
                rc = tr.main(
                    [
                        "--provider",
                        "anthropic",
                        "--model",
                        "claude-haiku-5-5",
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--out-epub",
                        str(out_epub),
                        "--batch",
                        "--batch-chunk-size",
                        "2",
                        "--batch-poll-interval",
                        "0",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual([len(reqs) for _, reqs in created_batches], [2, 1])
            self.assertEqual(
                [r["custom_id"] for r in created_batches[0][1]], ["ch_1", "ch_2"]
            )
            self.assertEqual(created_batches[1][1][0]["custom_id"], "ch_3")
            for _, reqs in created_batches:
                for req in reqs:
                    params = req["params"]
                    self.assertEqual(params["thinking"], {"type": "disabled"})
                    self.assertEqual(
                        params["system"][0]["cache_control"], {"type": "ephemeral"}
                    )
                    for forbidden in ("temperature", "top_p", "top_k", "budget_tokens"):
                        self.assertNotIn(forbidden, params)

            self.assertEqual(checkpoints_before_second_batch, [[1, 2]])
            self.assertTrue(
                all(m["provider"] == "anthropic" for m in seen_meta_during_poll)
            )
            self.assertEqual(seen_meta_during_poll[0]["message_batch_id"], "msgbatch_1")
            self.assertEqual(len(surgery_calls), 1)
            self.assertEqual(surgery_calls[0]["thinking"], {"type": "disabled"})
            self.assertFalse((tmp_dir / "batch_job.json").exists())
            self.assertTrue(out_epub.is_file())

            saved = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved["metadata"]["provider"], "anthropic")
            self.assertEqual(saved["metadata"]["model"], "claude-haiku-5-5")
            self.assertEqual(
                saved["metadata"]["qa_summary"],
                {"passed_first_try": 2, "auto_healed": 1, "flagged": 0},
            )
            ch2 = next(c for c in saved["chapters"] if c["index"] == 2)
            self.assertIn("Divine Kingdom", ch2["translation"])

        # 2. Interrupted run resume from batch_job.json without re-submitting
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"
            job_meta_path = tmp_dir / "batch_job.json"

            chapters_path.write_text(json.dumps(chapters[:2]), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")
            job_meta_path.write_text(
                json.dumps(
                    {
                        "provider": "anthropic",
                        "message_batch_id": "msgbatch_resumed",
                        "model": "claude-sonnet-5-5",
                        "chunk_chapter_indices": [1, 2],
                        "processing_status": "in_progress",
                    }
                ),
                encoding="utf-8",
            )

            create_calls = []

            def fake_resume_create(**kwargs):
                create_calls.append(kwargs)
                raise AssertionError("Should not re-submit an active batch_job.json!")

            def fake_resume_retrieve(*, message_batch_id):
                self.assertEqual(message_batch_id, "msgbatch_resumed")
                return SimpleNamespace(id=message_batch_id, processing_status="ended")

            def fake_resume_results(*, message_batch_id):
                return iter(
                    [
                        SimpleNamespace(
                            custom_id=f"ch_{i}",
                            result=SimpleNamespace(
                                type="succeeded",
                                message=SimpleNamespace(
                                    stop_reason="end_turn",
                                    content=[
                                        SimpleNamespace(
                                            type="text",
                                            text=(
                                                f"## Chapter {i}: Resumed\n\n"
                                                "Yang Fan stood outside the hall and entered the Divine Kingdom calmly."
                                            ),
                                        )
                                    ],
                                    usage=SimpleNamespace(
                                        input_tokens=100,
                                        cache_creation_input_tokens=0,
                                        cache_read_input_tokens=400,
                                        output_tokens=50,
                                    ),
                                ),
                            ),
                        )
                        for i in (1, 2)
                    ]
                )

            resume_client = SimpleNamespace(
                messages=SimpleNamespace(
                    batches=SimpleNamespace(
                        create=fake_resume_create,
                        retrieve=fake_resume_retrieve,
                        results=fake_resume_results,
                    )
                )
            )

            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ant-key"}),
                patch.object(llm, "get_anthropic_client", return_value=resume_client),
            ):
                rc_resume = tr.main(
                    [
                        "--provider",
                        "anthropic",
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--batch",
                        "--batch-poll-interval",
                        "0",
                    ]
                )

            self.assertEqual(rc_resume, 0)
            self.assertEqual(create_calls, [])
            self.assertFalse(job_meta_path.exists())
            resumed_json = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual([c["index"] for c in resumed_json["chapters"]], [1, 2])

    def test_anthropic_cost_math(self) -> None:
        # Sonnet 5.5 standard: $2/1M uncached in, $2.50/1M cache write, $0.10/1M cache read, $10/1M out
        sonnet_std = tr._compute_cost_usd(
            [
                {
                    "tokens": {
                        "input": 2_000_000,
                        "cached_input": 500_000,
                        "cache_write_input": 500_000,
                        "output": 100_000,
                        "thought": 0,
                    }
                }
            ],
            provider="anthropic",
            model="claude-sonnet-5-5",
        )
        # 1.0M * 2.00 + 0.5M * 2.50 + 0.5M * 0.10 + 0.1M * 10.00 = 2.00 + 1.25 + 0.05 + 1.00 = 4.30
        self.assertAlmostEqual(sonnet_std, 4.30, places=6)

        # Haiku 5.5 50%-off batch + live sync heal mixed in one chapter:
        # Batch: 1M cached_input ($0.005/M), 1M uncached ($0.05/M), 1M output ($0.25/M) -> 0.305
        # Sync heal: 1M uncached ($0.10/M), 1M output ($0.50/M) -> 0.60
        haiku_mixed = tr._compute_cost_usd(
            [
                {
                    "tokens": {
                        "input": 3_000_000,
                        "cached_input": 1_000_000,
                        "output": 2_000_000,
                        "thought": 0,
                    },
                    "batch_tokens": {
                        "input": 2_000_000,
                        "cached_input": 1_000_000,
                        "output": 1_000_000,
                        "thought": 0,
                    },
                }
            ],
            provider="anthropic",
            model="claude-haiku-5-5",
        )
        self.assertAlmostEqual(haiku_mixed, 0.905, places=6)

        # Opus 5.5 50%-off batch ($2/1M in, $10/1M out)
        opus_batch = tr._compute_cost_usd(
            [
                {
                    "tokens": {"input": 1_000_000, "output": 500_000, "thought": 0},
                    "batch_tokens": {"input": 1_000_000, "output": 500_000, "thought": 0},
                }
            ],
            provider="anthropic",
            model="claude-opus-5-5",
        )
        # 1M * 2.00 + 0.5M * 10.00 = 2.00 + 5.00 = 7.00
        self.assertAlmostEqual(opus_batch, 7.00, places=6)

    def test_anthropic_json_streaming_and_effort_mapping(self) -> None:
        from contextlib import contextmanager
        from pydantic import ValidationError

        class MiniSchema(BaseModel):
            title: str
            rank: int

        forbidden_keys = {"temperature", "top_p", "top_k", "budget_tokens"}
        stream_calls = []
        parse_calls = []

        @contextmanager
        def fake_stream(**kwargs):
            stream_calls.append(kwargs)
            msg = SimpleNamespace(
                stop_reason="end_turn",
                parsed_output=MiniSchema(title="Streamed", rank=7),
                content=[
                    SimpleNamespace(type="thinking", thinking="reasoning"),
                    SimpleNamespace(type="text", text='{"title": "Streamed", "rank": 7}'),
                ],
                usage=SimpleNamespace(
                    input_tokens=200,
                    cache_creation_input_tokens=100,
                    cache_read_input_tokens=500,
                    output_tokens=40,
                ),
            )
            yield SimpleNamespace(get_final_message=lambda: msg)

        def fake_parse(**kwargs):
            parse_calls.append(kwargs)
            return SimpleNamespace(
                stop_reason="end_turn",
                parsed_output=MiniSchema(title="Parsed", rank=3),
                content=[SimpleNamespace(type="text", text='{"title": "Parsed", "rank": 3}')],
                usage=SimpleNamespace(
                    input_tokens=100,
                    cache_creation_input_tokens=0,
                    cache_read_input_tokens=0,
                    output_tokens=20,
                ),
            )

        fake_client = SimpleNamespace(
            messages=SimpleNamespace(stream=fake_stream, parse=fake_parse)
        )

        # Default max_tokens=32768 -> uses stream() with thinking_level="HIGH" -> effort="high"
        obj1, usage1 = llm.call_anthropic_json(
            fake_client,
            model="claude-sonnet-5-5",
            system_instruction="Extract.",
            prompt="Ch1",
            schema_cls=MiniSchema,
            thinking_level="HIGH",
        )
        self.assertEqual(obj1, MiniSchema(title="Streamed", rank=7))
        self.assertEqual(usage1["input"], 800)
        self.assertEqual(len(stream_calls), 1)
        self.assertEqual(len(parse_calls), 0)
        self.assertEqual(stream_calls[0]["max_tokens"], 32768)
        self.assertEqual(stream_calls[0]["thinking"], {"type": "adaptive"})
        self.assertEqual(stream_calls[0]["output_config"], {"effort": "high"})
        self.assertIs(stream_calls[0]["output_format"], MiniSchema)
        self.assertEqual(
            stream_calls[0]["system"][0]["cache_control"], {"type": "ephemeral"}
        )
        self.assertTrue(forbidden_keys.isdisjoint(stream_calls[0].keys()))

        # Map LOW and ThinkingLevel.MEDIUM
        llm.call_anthropic_json(
            fake_client,
            model="claude-sonnet-5-5",
            system_instruction="Extract.",
            prompt="Ch2",
            schema_cls=MiniSchema,
            thinking_level="LOW",
        )
        llm.call_anthropic_json(
            fake_client,
            model="claude-sonnet-5-5",
            system_instruction="Extract.",
            prompt="Ch3",
            schema_cls=MiniSchema,
            thinking_level=types.ThinkingLevel.MEDIUM,
        )
        self.assertEqual(stream_calls[1]["output_config"], {"effort": "low"})
        self.assertEqual(stream_calls[2]["output_config"], {"effort": "medium"})

        # Explicit max_tokens=16384 -> uses parse() rather than stream()
        obj_p, _ = llm.call_anthropic_json(
            fake_client,
            model="claude-sonnet-5-5",
            system_instruction="Extract.",
            prompt="Ch4",
            schema_cls=MiniSchema,
            max_tokens=16384,
            thinking_level="MEDIUM",
        )
        self.assertEqual(obj_p, MiniSchema(title="Parsed", rank=3))
        self.assertEqual(len(parse_calls), 1)
        self.assertEqual(parse_calls[0]["max_tokens"], 16384)
        self.assertEqual(parse_calls[0]["output_config"], {"effort": "medium"})

        # Quick sanity check that ValidationError import works cleanly for next test
        self.assertTrue(issubclass(ValidationError, Exception))

    def test_anthropic_json_truncation_retry_recovery(self) -> None:
        from contextlib import contextmanager
        from pydantic import ValidationError

        class MiniSchema(BaseModel):
            title: str
            rank: int

        # Case 1: stop_reason == "max_tokens" twice -> retries (32768, medium) -> (65536, medium) -> (65536, low)
        case1_calls = []

        @contextmanager
        def fake_stream_max_tokens(**kwargs):
            case1_calls.append((kwargs["max_tokens"], kwargs["output_config"]["effort"]))
            attempt = len(case1_calls)
            if attempt <= 2:
                msg = SimpleNamespace(
                    stop_reason="max_tokens",
                    parsed_output=None,
                    content=[
                        SimpleNamespace(type="thinking", thinking="long thought"),
                        SimpleNamespace(type="text", text='{"title": "Half'),
                    ],
                    usage=SimpleNamespace(
                        input_tokens=100,
                        cache_creation_input_tokens=0,
                        cache_read_input_tokens=0,
                        output_tokens=kwargs["max_tokens"],
                    ),
                )
            else:
                msg = SimpleNamespace(
                    stop_reason="end_turn",
                    parsed_output=MiniSchema(title="Recovered", rank=9),
                    content=[
                        SimpleNamespace(type="text", text='{"title": "Recovered", "rank": 9}')
                    ],
                    usage=SimpleNamespace(
                        input_tokens=100,
                        cache_creation_input_tokens=0,
                        cache_read_input_tokens=400,
                        output_tokens=50,
                    ),
                )
            yield SimpleNamespace(get_final_message=lambda: msg)

        client1 = SimpleNamespace(messages=SimpleNamespace(stream=fake_stream_max_tokens))
        res1, usage1 = llm.call_anthropic_json(
            client1,
            model="claude-sonnet-5-5",
            system_instruction="Extract.",
            prompt="Big batch",
            schema_cls=MiniSchema,
            thinking_level="MEDIUM",
        )
        self.assertEqual(res1, MiniSchema(title="Recovered", rank=9))
        self.assertEqual(case1_calls, [(32768, "medium"), (65536, "medium"), (65536, "low")])
        self.assertEqual(usage1["input"], 700)
        self.assertEqual(usage1["cached_input"], 400)
        self.assertEqual(usage1["output"], 32768 + 65536 + 50)

        # Case 2: ValidationError (json_invalid / EOF) raised inside stream.get_final_message() -> retries at 65536
        case2_calls = []

        @contextmanager
        def fake_stream_eof(**kwargs):
            case2_calls.append(kwargs["max_tokens"])

            def _get_final():
                if len(case2_calls) == 1:
                    MiniSchema.model_validate_json('{"title": "Truncated')
                return SimpleNamespace(
                    stop_reason="end_turn",
                    parsed_output=MiniSchema(title="Complete", rank=2),
                    content=[SimpleNamespace(type="text", text='{"title": "Complete", "rank": 2}')],
                    usage=SimpleNamespace(
                        input_tokens=150,
                        cache_creation_input_tokens=0,
                        cache_read_input_tokens=0,
                        output_tokens=30,
                    ),
                )

            yield SimpleNamespace(get_final_message=_get_final)

        client2 = SimpleNamespace(messages=SimpleNamespace(stream=fake_stream_eof))
        res2, _ = llm.call_anthropic_json(
            client2,
            model="claude-sonnet-5-5",
            system_instruction="Extract.",
            prompt="EOF test",
            schema_cls=MiniSchema,
            thinking_level="HIGH",
        )
        self.assertEqual(res2, MiniSchema(title="Complete", rank=2))
        self.assertEqual(case2_calls, [32768, 65536])

        # Case 3: Non-truncation ValidationError (type mismatch) does NOT retry
        case3_calls = []

        @contextmanager
        def fake_stream_type_err(**kwargs):
            case3_calls.append(kwargs["max_tokens"])

            def _get_final():
                MiniSchema.model_validate_json('{"title": "Bad", "rank": "not-an-int"}')

            yield SimpleNamespace(get_final_message=_get_final)

        client3 = SimpleNamespace(messages=SimpleNamespace(stream=fake_stream_type_err))
        with self.assertRaises(ValidationError):
            llm.call_anthropic_json(
                client3,
                model="claude-sonnet-5-5",
                system_instruction="Extract.",
                prompt="Schema mismatch",
                schema_cls=MiniSchema,
            )
        self.assertEqual(case3_calls, [32768])

        # Case 4: Starts at max_tokens=16384 on parse(), truncates -> retry 1 bumps to 65536 & switches to stream()
        case4_trace = []

        def fake_parse_trunc(**kwargs):
            case4_trace.append(("parse", kwargs["max_tokens"]))
            return SimpleNamespace(
                stop_reason="max_tokens",
                parsed_output=None,
                content=[SimpleNamespace(type="text", text='{"title": "Cut')],
                usage=SimpleNamespace(
                    input_tokens=100,
                    cache_creation_input_tokens=0,
                    cache_read_input_tokens=0,
                    output_tokens=16384,
                ),
            )

        @contextmanager
        def fake_stream_after_parse(**kwargs):
            case4_trace.append(("stream", kwargs["max_tokens"]))
            msg = SimpleNamespace(
                stop_reason="end_turn",
                parsed_output=MiniSchema(title="Switched", rank=5),
                content=[SimpleNamespace(type="text", text='{"title": "Switched", "rank": 5}')],
                usage=SimpleNamespace(
                    input_tokens=100,
                    cache_creation_input_tokens=0,
                    cache_read_input_tokens=0,
                    output_tokens=40,
                ),
            )
            yield SimpleNamespace(get_final_message=lambda: msg)

        client4 = SimpleNamespace(
            messages=SimpleNamespace(parse=fake_parse_trunc, stream=fake_stream_after_parse)
        )
        res4, _ = llm.call_anthropic_json(
            client4,
            model="claude-sonnet-5-5",
            system_instruction="Extract.",
            prompt="Switch to stream",
            schema_cls=MiniSchema,
            max_tokens=16384,
            thinking_level="MEDIUM",
        )
        self.assertEqual(res4, MiniSchema(title="Switched", rank=5))
        self.assertEqual(case4_trace, [("parse", 16384), ("stream", 65536)])

    @staticmethod
    def _make_anthropic_bad_request(message: str) -> anthropic.BadRequestError:
        resp = SimpleNamespace(status_code=400, headers={}, request=SimpleNamespace())
        return anthropic.BadRequestError(
            message,
            response=resp,
            body={
                "type": "error",
                "error": {"type": "invalid_request_error", "message": message},
            },
        )

    def test_anthropic_400_content_filter_fast_fail_and_non_filter_passthrough(self) -> None:
        class MiniSchema(BaseModel):
            title: str

        # 1. call_anthropic_prose converts BadRequestError("Output blocked by content filtering policy")
        #    immediately into AnthropicRefusalError with zero backoff sleeps or retries
        prose_calls = 0

        def fake_prose_blocked(**_kwargs):
            nonlocal prose_calls
            prose_calls += 1
            raise self._make_anthropic_bad_request("Output blocked by content filtering policy")

        client_prose = SimpleNamespace(messages=SimpleNamespace(create=fake_prose_blocked))
        with patch.object(llm.time, "sleep") as mock_sleep:
            with self.assertRaises(llm.AnthropicRefusalError) as ctx_prose:
                llm.call_anthropic_prose(
                    client_prose,
                    model="claude-sonnet-5-5",
                    system_instruction="Translate.",
                    prompt="Chapter 1",
                )
        self.assertEqual(prose_calls, 1)
        mock_sleep.assert_not_called()
        self.assertEqual(ctx_prose.exception.reason, "http_400_content_filter")

        # 2. Generic status_code==400 exception with "blocked by content" / "output blocked" also converts fast
        for msg in ("Request blocked by content safety", "Output blocked due to policy"):
            generic_calls = 0

            def fake_generic_blocked(**_kwargs):
                nonlocal generic_calls
                generic_calls += 1
                err = RuntimeError(msg)
                err.status_code = 400  # type: ignore[attr-defined]
                raise err

            client_generic = SimpleNamespace(messages=SimpleNamespace(create=fake_generic_blocked))
            with patch.object(llm.time, "sleep") as mock_sleep:
                with self.assertRaises(llm.AnthropicRefusalError):
                    llm.call_anthropic_prose(
                        client_generic,
                        model="claude-sonnet-5-5",
                        system_instruction="Translate.",
                        prompt="Chapter 1",
                    )
            self.assertEqual(generic_calls, 1)
            mock_sleep.assert_not_called()

        # 3. call_anthropic_json converts BadRequestError("Output blocked by content filtering policy")
        #    on parse/stream/create immediately without backoff retries
        json_calls = 0

        def fake_json_blocked(**_kwargs):
            nonlocal json_calls
            json_calls += 1
            raise self._make_anthropic_bad_request("Output blocked by content filtering policy")

        client_json = SimpleNamespace(messages=SimpleNamespace(parse=fake_json_blocked))
        with patch.object(llm.time, "sleep") as mock_sleep:
            with self.assertRaises(llm.AnthropicRefusalError) as ctx_json:
                llm.call_anthropic_json(
                    client_json,
                    model="claude-sonnet-5-5",
                    system_instruction="Extract.",
                    prompt="Chapter 1",
                    schema_cls=MiniSchema,
                    max_tokens=8192,
                )
        self.assertEqual(json_calls, 1)
        mock_sleep.assert_not_called()
        self.assertEqual(ctx_json.exception.reason, "http_400_content_filter")

        # 4. Non-content-filter BadRequestError still propagates as BadRequestError (no false refusal conversion)
        non_filter_calls = 0

        def fake_non_filter_bad_request(**_kwargs):
            nonlocal non_filter_calls
            non_filter_calls += 1
            raise self._make_anthropic_bad_request("max_tokens: invalid value")

        client_bad = SimpleNamespace(messages=SimpleNamespace(create=fake_non_filter_bad_request))
        with patch.object(llm.time, "sleep") as mock_sleep:
            with self.assertRaises(anthropic.BadRequestError):
                llm.call_anthropic_prose(
                    client_bad,
                    model="claude-sonnet-5-5",
                    system_instruction="Translate.",
                    prompt="Chapter 1",
                )
        self.assertEqual(non_filter_calls, 1)
        mock_sleep.assert_not_called()

    def test_anthropic_400_content_filter_routes_to_gemini_fallback_in_chunked_and_live(self) -> None:
        bible = _sample_bible().model_dump()
        ch = {
            "index": 42,
            "title": "第四十二章 禁忌之歌",
            "text": "杨凡站在神国石阶前。\n\n夜风吹过古塔的铜铃。",
            "hanzi_count": 21,
        }
        context = tr.build_chapter_context(ch, bible, {})

        # 1. Direct translate_chapter_chunked: chunk 1 succeeds on Anthropic,
        #    chunk 2 raises BadRequestError -> instant Gemini fallback
        ant_calls_chunked = 0

        def fake_ant_chunked(**_kwargs):
            nonlocal ant_calls_chunked
            ant_calls_chunked += 1
            if ant_calls_chunked == 1:
                return SimpleNamespace(
                    stop_reason="end_turn",
                    content=[
                        SimpleNamespace(
                            type="text",
                            text="## Chapter 42: Forbidden Song\n\nYang Fan stood before the stone steps of the Divine Kingdom.",
                        )
                    ],
                    usage=SimpleNamespace(
                        input_tokens=110,
                        cache_creation_input_tokens=0,
                        cache_read_input_tokens=40,
                        output_tokens=25,
                    ),
                )
            raise self._make_anthropic_bad_request("Output blocked by content filtering policy")

        gemini_calls_chunked: list[str] = []

        def fake_gemini_chunked(prompt, _level, model=tr.MODEL, system_instruction=tr.SYSTEM_INSTRUCTION):
            gemini_calls_chunked.append(model)
            return (
                "The night breeze swept past the bronze bells of the ancient pagoda, stirring quiet echoes across the courtyard.",
                (95, 32, 4),
            )

        fake_ant_client = SimpleNamespace(messages=SimpleNamespace(create=fake_ant_chunked))
        with (
            patch.object(llm, "get_anthropic_client", return_value=fake_ant_client),
            patch.object(tr, "call_gemini_with_backoff", side_effect=fake_gemini_chunked),
            patch.object(llm.time, "sleep") as mock_sleep,
        ):
            stitched, primary_toks, fb_meta = tr.translate_chapter_chunked(
                chapter=ch,
                context=context,
                model="claude-sonnet-5-5",
                thinking_level=types.ThinkingLevel.LOW,
                provider="anthropic",
                target_hanzi=tr.SPLIT_RESCUE_TARGET_HANZI,
                min_chunks=2,
                rescue_mode=True,
                fallback_provider="gemini",
                fallback_model="gemini-3.8-flash",
                bible=bible,
            )

        mock_sleep.assert_not_called()
        self.assertEqual(ant_calls_chunked, 2)
        self.assertEqual(gemini_calls_chunked, ["gemini-3.8-flash"])
        self.assertIn("Yang Fan stood before the stone steps of the Divine Kingdom.", stitched)
        self.assertIn("bronze bells of the ancient pagoda", stitched)
        self.assertEqual(primary_toks[0], 150)
        self.assertEqual(fb_meta["provider"], "gemini")
        self.assertEqual(fb_meta["model"], "gemini-3.8-flash")
        self.assertEqual(fb_meta["chunks"], [2])

        # 2. Full translate_chapter flow: initial single-shot raises BadRequestError ->
        #    split-rescue runs chunk 1 on Anthropic, chunk 2 hits BadRequestError -> Gemini fallback heals chapter
        ant_calls_live = 0

        def fake_ant_live(**kwargs):
            nonlocal ant_calls_live
            ant_calls_live += 1
            user_prompt = kwargs["messages"][0]["content"]
            if "[PART 1 OF" in user_prompt:
                return SimpleNamespace(
                    stop_reason="end_turn",
                    content=[
                        SimpleNamespace(
                            type="text",
                            text="## Chapter 42: Forbidden Song\n\nYang Fan stood before the stone steps of the Divine Kingdom.",
                        )
                    ],
                    usage=SimpleNamespace(
                        input_tokens=120,
                        cache_creation_input_tokens=0,
                        cache_read_input_tokens=50,
                        output_tokens=26,
                    ),
                )
            raise self._make_anthropic_bad_request("Output blocked by content filtering policy")

        gemini_calls_live: list[str] = []

        def fake_gemini_live(prompt, _level, model=tr.MODEL, system_instruction=tr.SYSTEM_INSTRUCTION):
            gemini_calls_live.append(model)
            return (
                "The night breeze swept past the bronze bells of the ancient pagoda, leaving calm silence in its wake.",
                (85, 28, 3),
            )

        fake_ant_live_client = SimpleNamespace(messages=SimpleNamespace(create=fake_ant_live))
        with (
            patch.object(llm, "get_anthropic_client", return_value=fake_ant_live_client),
            patch.object(tr, "call_gemini_with_backoff", side_effect=fake_gemini_live),
            patch.object(llm.time, "sleep") as mock_sleep_live,
        ):
            res = tr.translate_chapter(
                ch,
                bible,
                {},
                max_retries=2,
                model="claude-sonnet-5-5",
                provider="anthropic",
                fallback_provider="gemini",
                fallback_model="gemini-3.8-flash",
            )

        mock_sleep_live.assert_not_called()
        self.assertEqual(ant_calls_live, 3)
        self.assertEqual(gemini_calls_live, ["gemini-3.8-flash"])
        self.assertEqual(res["qa_status"], "auto_healed")
        self.assertEqual(res["retries"], 1)
        self.assertIn("http_400_content_filter", res["initial_qa_issues"][0])
        self.assertEqual(res["fallback"]["provider"], "gemini")
        self.assertEqual(res["fallback"]["model"], "gemini-3.8-flash")
        self.assertEqual(res["fallback"]["chunks"], [2])
        self.assertIn("bronze bells of the ancient pagoda", res["translation"])

    def test_anthropic_batch_errored_content_filter_routes_to_split_rescue_and_gemini_fallback(
        self,
    ) -> None:
        # 1. Direct unit test on _parse_anthropic_batch_results for errored items
        parsed = tr._parse_anthropic_batch_results(
            [
                SimpleNamespace(
                    custom_id="ch_2",
                    result=SimpleNamespace(
                        type="errored",
                        error=SimpleNamespace(
                            type="error",
                            error=SimpleNamespace(
                                type="invalid_request_error",
                                message="Output blocked by content filtering policy",
                            ),
                        ),
                    ),
                ),
                SimpleNamespace(
                    custom_id="ch_3",
                    result=SimpleNamespace(
                        type="errored",
                        error=SimpleNamespace(
                            type="error",
                            error=SimpleNamespace(
                                type="invalid_request_error",
                                message="max_tokens: invalid value",
                            ),
                        ),
                    ),
                ),
            ]
        )
        self.assertIsNone(parsed["ch_2"]["error"])
        self.assertTrue(parsed["ch_2"]["refusal"])
        self.assertIn("content filtering policy", parsed["ch_2"]["refusal_reason"].lower())
        self.assertFalse(parsed["ch_3"]["refusal"])
        self.assertTrue(str(parsed["ch_3"]["error"]).startswith("errored:"))

        # 2. End-to-end offline Anthropic --batch run: ch_1 succeeds, ch_2 returns errored content filter ->
        #    auto-heals via split-rescue (chunk 1 Anthropic, chunk 2 BadRequestError -> Gemini fallback)
        bible = _sample_bible().model_dump()
        chapters = [
            {
                "index": 1,
                "title": "第一章",
                "text": "杨凡看着神国。",
                "hanzi_count": 7,
            },
            {
                "index": 2,
                "title": "第二章 禁曲",
                "text": "杨凡站在神国石阶前。\n\n夜风吹过古塔的铜铃。",
                "hanzi_count": 21,
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")

            def fake_batches_create(*, requests):
                return SimpleNamespace(id="msgbatch_cf1", processing_status="ended")

            def fake_batches_results(*, message_batch_id):
                return iter(
                    [
                        SimpleNamespace(
                            custom_id="ch_1",
                            result=SimpleNamespace(
                                type="succeeded",
                                message=SimpleNamespace(
                                    stop_reason="end_turn",
                                    content=[
                                        SimpleNamespace(
                                            type="text",
                                            text="## Chapter 1: Start\n\nYang Fan looked at the Divine Kingdom.",
                                        )
                                    ],
                                    usage=SimpleNamespace(
                                        input_tokens=40,
                                        cache_creation_input_tokens=0,
                                        cache_read_input_tokens=0,
                                        output_tokens=14,
                                    ),
                                ),
                            ),
                        ),
                        SimpleNamespace(
                            custom_id="ch_2",
                            result=SimpleNamespace(
                                type="errored",
                                error=SimpleNamespace(
                                    type="error",
                                    error=SimpleNamespace(
                                        type="invalid_request_error",
                                        message="Output blocked by content filtering policy",
                                    ),
                                ),
                            ),
                        ),
                    ]
                )

            sync_ant_calls = 0

            def fake_sync_create(**kwargs):
                nonlocal sync_ant_calls
                sync_ant_calls += 1
                user_prompt = kwargs["messages"][0]["content"]
                if "[PART 1 OF" in user_prompt:
                    return SimpleNamespace(
                        stop_reason="end_turn",
                        content=[
                            SimpleNamespace(
                                type="text",
                                text="## Chapter 2: Forbidden Tune\n\nYang Fan stood before the stone steps of the Divine Kingdom.",
                            )
                        ],
                        usage=SimpleNamespace(
                            input_tokens=100,
                            cache_creation_input_tokens=0,
                            cache_read_input_tokens=20,
                            output_tokens=24,
                        ),
                    )
                raise self._make_anthropic_bad_request("Output blocked by content filtering policy")

            gemini_fb_calls: list[str] = []

            def fake_gemini_fb(prompt, _level, model=tr.MODEL, system_instruction=tr.SYSTEM_INSTRUCTION):
                gemini_fb_calls.append(model)
                return (
                    "The night breeze swept past the bronze bells of the ancient pagoda, stirring quiet echoes.",
                    (80, 26, 2),
                )

            fake_ant_client = SimpleNamespace(
                messages=SimpleNamespace(
                    create=fake_sync_create,
                    batches=SimpleNamespace(
                        create=fake_batches_create,
                        retrieve=lambda **kwargs: SimpleNamespace(
                            id="msgbatch_cf1", processing_status="ended"
                        ),
                        results=fake_batches_results,
                    ),
                )
            )

            with (
                patch.dict(
                    os.environ,
                    {"ANTHROPIC_API_KEY": "ant-key", "GEMINI_API_KEY": "gem-key"},
                    clear=True,
                ),
                patch.object(llm, "get_anthropic_client", return_value=fake_ant_client),
                patch.object(tr, "call_gemini_with_backoff", side_effect=fake_gemini_fb),
                patch.object(llm.time, "sleep") as mock_sleep,
            ):
                rc = tr.main(
                    [
                        "--provider",
                        "anthropic",
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--no-resume",
                        "--batch",
                        "--fallback-provider",
                        "gemini",
                        "--fallback-model",
                        "gemini-3.8-flash",
                    ]
                )

            self.assertEqual(rc, 0)
            mock_sleep.assert_not_called()
            self.assertEqual(sync_ant_calls, 2)
            self.assertEqual(gemini_fb_calls, ["gemini-3.8-flash"])

            saved = json.loads(out_json.read_text(encoding="utf-8"))
            by_idx = {c["index"]: c for c in saved["chapters"]}
            self.assertEqual(by_idx[1]["qa_status"], "passed_first_try")
            self.assertEqual(by_idx[2]["qa_status"], "auto_healed")
            self.assertEqual(by_idx[2]["fallback"]["provider"], "gemini")
            self.assertEqual(by_idx[2]["fallback"]["model"], "gemini-3.8-flash")
            self.assertEqual(by_idx[2]["fallback"]["chunks"], [2])
            self.assertIn("bronze bells of the ancient pagoda", by_idx[2]["translation"])


class TestHybridAnchorAndLoreSanitizer(unittest.TestCase):
    def test_anchor_model_hybrid_routing_and_token_logging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters = [
                {"index": i, "title": f"第{i}章", "text": f"杨凡第{i}章内容。"}
                for i in range(1, 101)
            ]
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")

            base_bible = sb.StoryBible(
                world_profile=sb.WorldProfile(
                    genre="Sci-Fi",
                    tone="Crisp",
                    naming_rules="Pinyin",
                    discovered_topics=["talent"],
                ),
                characters=[
                    sb.CharacterEntry(
                        zh="杨凡",
                        en="Yang Fan",
                        aliases=[],
                        gender="male",
                        role="MC",
                        address_notes="Yang Fan",
                    )
                ],
                hierarchies=[],
                lore_entries=[
                    sb.LoreEntry(
                        topic="talent", zh="神力", en="Divine Power", usage_note="u1"
                    )
                ],
                # Intentionally omit chapter 50 to trigger backfill_missing_recaps
                chapter_recaps=[
                    sb.ChapterRecap(index=i, recap=f"R{i}") for i in range(1, 50)
                ],
            )

            seen_json_calls: list[tuple[str, str, str | None, list[int]]] = []

            def fake_call_json(
                _client,
                *,
                model,
                system_instruction,
                prompt,
                schema_cls,
                max_tokens=32768,
                thinking_level=None,
            ):
                ch_indices = [int(m) for m in re.findall(r"=== CHAPTER (\d+):", prompt)]
                seen_json_calls.append(
                    (model, schema_cls.__name__, thinking_level, ch_indices)
                )
                if schema_cls is sb.StoryBible:
                    return base_bible.model_copy(deep=True), {
                        "input": 1000,
                        "output": 400,
                        "thought": 50,
                        "cached_input": 0,
                    }
                if schema_cls is sb.ChapterRecapBackfill:
                    return (
                        sb.ChapterRecapBackfill(
                            chapter_recaps=[
                                sb.ChapterRecap(index=idx, recap=f"BF{idx}")
                                for idx in ch_indices
                            ]
                        ),
                        {"input": 100, "output": 30, "thought": 0, "cached_input": 0},
                    )
                if schema_cls is sb.StoryBibleDelta:
                    # Introduce a collision in the first delta batch (chapters 51..75)
                    new_lore = (
                        [
                            sb.LoreEntry(
                                topic="talent",
                                zh="神威",
                                en="Divine Power",
                                usage_note="u2",
                            )
                        ]
                        if ch_indices and ch_indices[0] == 51
                        else []
                    )
                    return (
                        sb.StoryBibleDelta(
                            new_discovered_topics=[],
                            new_characters=[],
                            character_alias_updates=[],
                            new_hierarchies=[],
                            new_lore_entries=new_lore,
                            chapter_recaps=[
                                sb.ChapterRecap(index=idx, recap=f"R{idx}")
                                for idx in ch_indices
                            ],
                        ),
                        {"input": 300, "output": 120, "thought": 10, "cached_input": 0},
                    )
                if schema_cls is sb.CollisionResolution:
                    return (
                        sb.CollisionResolution(
                            fixes=[
                                sb.CollisionFix(
                                    zh="神威", new_en="Divine Might", section="lore"
                                )
                            ]
                        ),
                        {"input": 80, "output": 25, "thought": 5, "cached_input": 0},
                    )
                if schema_cls is sb.StoryBibleLintPatch:
                    return (
                        sb.StoryBibleLintPatch(
                            drop_lore_zh=[],
                            prune_aliases=[],
                            refine_lore=[],
                            patch_hierarchy_tiers=[],
                        ),
                        {"input": 60, "output": 20, "thought": 5, "cached_input": 0},
                    )
                raise AssertionError(f"Unexpected schema {schema_cls}")

            stdout_buf = io.StringIO()
            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ant-key"}),
                patch.object(llm, "get_anthropic_client", return_value=SimpleNamespace()),
                patch.object(llm, "call_anthropic_json", side_effect=fake_call_json),
                contextlib.redirect_stdout(stdout_buf),
            ):
                rc = sb.main(
                    [
                        "--provider",
                        "anthropic",
                        "--model",
                        "claude-haiku-5-5",
                        "--anchor-model",
                        "claude-sonnet-5-5",
                        "--batch-size",
                        "25",
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(
                seen_json_calls,
                [
                    ("claude-sonnet-5-5", "StoryBible", "HIGH", list(range(1, 51))),
                    ("claude-haiku-5-5", "ChapterRecapBackfill", "LOW", [50]),
                    ("claude-haiku-5-5", "StoryBibleDelta", "MEDIUM", list(range(51, 76))),
                    ("claude-haiku-5-5", "StoryBibleDelta", "MEDIUM", list(range(76, 101))),
                    ("claude-sonnet-5-5", "CollisionResolution", "MEDIUM", []),
                    ("claude-sonnet-5-5", "StoryBibleLintPatch", "MEDIUM", []),
                ],
            )
            out_text = stdout_buf.getvalue()
            self.assertIn("Hybrid Pass 1 mode: anchor=claude-sonnet-5-5", out_text)
            self.assertIn("[model=claude-sonnet-5-5]", out_text)
            self.assertIn("[model=claude-haiku-5-5]", out_text)
            self.assertIn("Tokens: input=1840, output=715, thought=80", out_text)
            self.assertIn(
                "Tokens [anchor: claude-sonnet-5-5]: input=1140, output=445, thought=60",
                out_text,
            )
            self.assertIn(
                "Tokens [worker: claude-haiku-5-5]: input=700, output=270, thought=20",
                out_text,
            )

            # Sub-case: --parallel-recaps routes to --model while Batch 1 routes to --anchor-model
            small_chapters_path = tmp_dir / "small_chapters.json"
            small_out_path = tmp_dir / "small_bible.json"
            small_chapters_path.write_text(
                json.dumps(chapters[:4]), encoding="utf-8"
            )
            parallel_recap_models: list[str] = []
            parallel_json_calls: list[tuple[str, str]] = []

            def fake_call_prose(_client, *, model, system_instruction, prompt):
                parallel_recap_models.append(model)
                ch_num = int(re.search(r"=== CHAPTER (\d+):", prompt).group(1))
                return f"Parallel recap {ch_num}.", {
                    "input": 10,
                    "output": 5,
                    "thought": 0,
                    "cached_input": 0,
                }

            def fake_call_json_parallel(
                _client,
                *,
                model,
                system_instruction,
                prompt,
                schema_cls,
                max_tokens=32768,
                thinking_level=None,
            ):
                parallel_json_calls.append((model, schema_cls.__name__))
                if schema_cls is sb.StoryBible:
                    return (
                        sb.StoryBible(
                            world_profile=base_bible.world_profile,
                            characters=base_bible.characters,
                            hierarchies=[],
                            lore_entries=[],
                            chapter_recaps=[],
                        ),
                        {"input": 50, "output": 20, "thought": 0, "cached_input": 0},
                    )
                if schema_cls is sb.StoryBibleDelta:
                    return (
                        sb.StoryBibleDelta(
                            new_discovered_topics=[],
                            new_characters=[],
                            character_alias_updates=[],
                            new_hierarchies=[],
                            new_lore_entries=[],
                            chapter_recaps=[],
                        ),
                        {"input": 30, "output": 10, "thought": 0, "cached_input": 0},
                    )
                raise AssertionError(f"Unexpected schema {schema_cls}")

            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ant-key"}),
                patch.object(llm, "get_anthropic_client", return_value=SimpleNamespace()),
                patch.object(llm, "call_anthropic_prose", side_effect=fake_call_prose),
                patch.object(llm, "call_anthropic_json", side_effect=fake_call_json_parallel),
            ):
                rc_par = sb.main(
                    [
                        "--provider",
                        "anthropic",
                        "--model",
                        "claude-haiku-5-5",
                        "--anchor-model",
                        "claude-sonnet-5-5",
                        "--anchor-batch-size",
                        "2",
                        "--batch-size",
                        "2",
                        "--parallel-recaps",
                        "--no-lint",
                        "--chapters",
                        str(small_chapters_path),
                        "--out",
                        str(small_out_path),
                    ]
                )
            self.assertEqual(rc_par, 0)
            self.assertEqual(parallel_recap_models, ["claude-haiku-5-5"] * 4)
            self.assertEqual(
                parallel_json_calls,
                [
                    ("claude-sonnet-5-5", "StoryBible"),
                    ("claude-haiku-5-5", "StoryBibleDelta"),
                ],
            )

    def test_anchor_model_resume_with_heterogeneous_batch_sizes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters = [
                {"index": i, "title": f"第{i}章", "text": f"杨凡第{i}章内容。"}
                for i in range(1, 101)
            ]
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")

            # Checkpoint after Batch 1 (50 chapters covered)
            ckpt_50 = sb.StoryBible(
                world_profile=sb.WorldProfile(
                    genre="Sci-Fi",
                    tone="Crisp",
                    naming_rules="Pinyin",
                    discovered_topics=["talent"],
                ),
                characters=[
                    sb.CharacterEntry(
                        zh="杨凡",
                        en="Yang Fan",
                        aliases=[],
                        gender="male",
                        role="MC",
                        address_notes="Yang Fan",
                    )
                ],
                hierarchies=[],
                lore_entries=[
                    sb.LoreEntry(
                        topic="talent", zh="神力", en="Divine Power", usage_note="u1"
                    )
                ],
                chapter_recaps=[
                    sb.ChapterRecap(index=i, recap=f"R{i}") for i in range(1, 51)
                ],
            )
            sb.save_story_bible(ckpt_50, out_path)

            seen_calls: list[tuple[str, str, list[int]]] = []

            def fake_call_json(
                _client,
                *,
                model,
                system_instruction,
                prompt,
                schema_cls,
                max_tokens=32768,
                thinking_level=None,
            ):
                ch_indices = [int(m) for m in re.findall(r"=== CHAPTER (\d+):", prompt)]
                seen_calls.append((model, schema_cls.__name__, ch_indices))
                if schema_cls is sb.StoryBibleDelta:
                    return (
                        sb.StoryBibleDelta(
                            new_discovered_topics=[],
                            new_characters=[],
                            character_alias_updates=[],
                            new_hierarchies=[],
                            new_lore_entries=[],
                            chapter_recaps=[
                                sb.ChapterRecap(index=idx, recap=f"R{idx}")
                                for idx in ch_indices
                            ],
                        ),
                        {"input": 200, "output": 80, "thought": 0, "cached_input": 0},
                    )
                if schema_cls is sb.StoryBibleLintPatch:
                    return (
                        sb.StoryBibleLintPatch(
                            drop_lore_zh=[],
                            prune_aliases=[],
                            refine_lore=[],
                            patch_hierarchy_tiers=[],
                        ),
                        {"input": 50, "output": 15, "thought": 0, "cached_input": 0},
                    )
                raise AssertionError(f"Unexpected schema {schema_cls}")

            common_args = [
                "--provider",
                "anthropic",
                "--model",
                "claude-haiku-5-5",
                "--anchor-model",
                "claude-sonnet-5-5",
                "--batch-size",
                "25",
                "--anchor-batch-size",
                "50",
                "--chapters",
                str(chapters_path),
                "--out",
                str(out_path),
            ]

            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ant-key"}),
                patch.object(llm, "get_anthropic_client", return_value=SimpleNamespace()),
                patch.object(llm, "call_anthropic_json", side_effect=fake_call_json),
            ):
                # Resume from 50-chapter checkpoint -> skips Batch 1 (50), runs deltas 51..75 & 76..100 + lint
                rc1 = sb.main(common_args)
                self.assertEqual(rc1, 0)
                self.assertEqual(
                    seen_calls,
                    [
                        ("claude-haiku-5-5", "StoryBibleDelta", list(range(51, 76))),
                        ("claude-haiku-5-5", "StoryBibleDelta", list(range(76, 101))),
                        ("claude-sonnet-5-5", "StoryBibleLintPatch", []),
                    ],
                )
                saved = json.loads(out_path.read_text(encoding="utf-8"))
                self.assertEqual(
                    [r["index"] for r in saved["chapter_recaps"]], list(range(1, 101))
                )

                # Re-run on completed 100-chapter checkpoint -> zero LLM calls
                seen_calls.clear()
                rc2 = sb.main(common_args)
                self.assertEqual(rc2, 0)
                self.assertEqual(seen_calls, [])

                # Resume from 75-chapter checkpoint (1..75 covered) -> skips Batch 1 (50) & Batch 2 (25), runs only 76..100 + lint
                ckpt_75 = ckpt_50.model_copy(
                    update={
                        "chapter_recaps": [
                            sb.ChapterRecap(index=i, recap=f"R{i}")
                            for i in range(1, 76)
                        ]
                    }
                )
                sb.save_story_bible(ckpt_75, out_path)
                seen_calls.clear()
                rc3 = sb.main(common_args)
                self.assertEqual(rc3, 0)
                self.assertEqual(
                    seen_calls,
                    [
                        ("claude-haiku-5-5", "StoryBibleDelta", list(range(76, 101))),
                        ("claude-sonnet-5-5", "StoryBibleLintPatch", []),
                    ],
                )
                saved3 = json.loads(out_path.read_text(encoding="utf-8"))
                self.assertEqual(
                    [r["index"] for r in saved3["chapter_recaps"]], list(range(1, 101))
                )

    def test_sanitize_prunes_single_char_lore_entries_before_save(self) -> None:
        # 1. Direct unit check on sanitize_story_bible
        dirty_bible = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="Xianxia",
                tone="Crisp",
                naming_rules="Natural",
                discovered_topics=["realms", "skills"],
            ),
            characters=[],
            hierarchies=[],
            lore_entries=[
                sb.LoreEntry(topic="realms", zh="域", en="Domain", usage_note="1-char"),
                sb.LoreEntry(topic="skills", zh="剑", en="Sword", usage_note="1-char"),
                sb.LoreEntry(topic="realms", zh="末", en="End", usage_note="1-char"),
                sb.LoreEntry(topic="realms", zh="岩", en="Rock", usage_note="1-char"),
                sb.LoreEntry(topic="skills", zh="遁", en="Escape", usage_note="1-char"),
                sb.LoreEntry(topic="skills", zh=" 气 ", en="Qi", usage_note="padded 1-char"),
                sb.LoreEntry(
                    topic="realms",
                    zh="域/灰界",
                    en="Domain/Gray Realm",
                    usage_note="compound with 1-char half",
                ),
                sb.LoreEntry(
                    topic="realms", zh="神国", en="Divine Kingdom", usage_note="valid"
                ),
                sb.LoreEntry(
                    topic="realms", zh="月亮井", en="Moon Well", usage_note="valid"
                ),
            ],
            chapter_recaps=[],
        )
        cleaned = sb.sanitize_story_bible(dirty_bible)
        self.assertEqual(
            [(e.zh, e.en) for e in cleaned.lore_entries],
            [
                ("灰界", "Gray Realm"),
                ("神国", "Divine Kingdom"),
                ("月亮井", "Moon Well"),
            ],
        )

        # 2. End-to-end offline sb.main() + legacy checkpoint resume pruning
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            out_path = tmp_dir / "story_bible.json"
            chapters_path.write_text(
                json.dumps(
                    [
                        {"index": 1, "title": "Ch1", "text": "One"},
                        {"index": 2, "title": "Ch2", "text": "Two"},
                    ]
                ),
                encoding="utf-8",
            )

            base_with_traps = sb.StoryBible(
                world_profile=dirty_bible.world_profile,
                characters=[],
                hierarchies=[],
                lore_entries=[
                    sb.LoreEntry(topic="realms", zh="域", en="Domain", usage_note="trap"),
                    sb.LoreEntry(topic="skills", zh="剑", en="Sword", usage_note="trap"),
                    sb.LoreEntry(
                        topic="realms", zh="神国", en="Divine Kingdom", usage_note="valid"
                    ),
                ],
                chapter_recaps=[sb.ChapterRecap(index=1, recap="R1")],
            )
            delta_with_traps = sb.StoryBibleDelta(
                new_discovered_topics=[],
                new_characters=[],
                character_alias_updates=[],
                new_hierarchies=[],
                new_lore_entries=[
                    sb.LoreEntry(topic="realms", zh="末", en="End", usage_note="trap"),
                    sb.LoreEntry(topic="realms", zh="岩", en="Rock", usage_note="trap"),
                    sb.LoreEntry(topic="skills", zh="遁", en="Escape", usage_note="trap"),
                    sb.LoreEntry(
                        topic="realms", zh="月亮井", en="Moon Well", usage_note="valid"
                    ),
                ],
                chapter_recaps=[sb.ChapterRecap(index=2, recap="R2")],
            )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(sb.genai, "Client", return_value=SimpleNamespace()),
                patch.object(
                    sb, "extract_story_bible", return_value=(base_with_traps, (10, 10, 0))
                ),
                patch.object(
                    sb,
                    "extract_story_bible_delta",
                    return_value=(delta_with_traps, (10, 10, 0)),
                ),
                patch.object(
                    sb,
                    "lint_story_bible",
                    return_value=(
                        {"pruned_lore": 0, "pruned_aliases": 0, "refined_entries": 0},
                        (0, 0, 0),
                    ),
                ),
            ):
                rc = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "1",
                    ]
                )
            self.assertEqual(rc, 0)
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(
                [e["zh"] for e in saved["lore_entries"]],
                ["神国", "月亮井"],
            )

            # 3. Completed legacy checkpoint containing a 1-char lore entry ('域') is cleaned with 0 LLM calls
            saved["lore_entries"].append(
                {"topic": "realms", "zh": "域", "en": "Domain", "usage_note": "legacy"}
            )
            out_path.write_text(json.dumps(saved), encoding="utf-8")

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(sb.genai, "Client", return_value=SimpleNamespace()),
                patch.object(sb, "extract_story_bible") as mock_ext,
                patch.object(sb, "extract_story_bible_delta") as mock_delta,
                patch.object(sb, "lint_story_bible") as mock_lint,
            ):
                rc_legacy = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(out_path),
                        "--batch-size",
                        "1",
                    ]
                )
            self.assertEqual(rc_legacy, 0)
            mock_ext.assert_not_called()
            mock_delta.assert_not_called()
            mock_lint.assert_not_called()
            cleaned_legacy = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(
                [e["zh"] for e in cleaned_legacy["lore_entries"]],
                ["神国", "月亮井"],
            )


class TestLoreLockV25Reliability(unittest.TestCase):
    def test_mega_chapter_proactive_chunking_sync_and_batch_skip(self) -> None:
        bible = _sample_bible().model_dump()
        # 6,500+ Hanzi chapter across 14 paragraphs -> > MAX_SINGLE_SHOT_HANZI (4500), 3 chunks at 3000 target
        para = "杨凡站在神国大殿前看着远方星海，" + ("清晨的微风拂过古老石阶，钟声回荡。" * 30)
        mega_text = "\n\n".join([para] * 14)
        mega_ch = {
            "index": 146,
            "title": "第一百四十六章 终章番外",
            "text": mega_text,
            "hanzi_count": len(tr.HANZI_RE.findall(mega_text)),
        }
        self.assertGreater(mega_ch["hanzi_count"], 6000)

        seen_calls: list[tuple[str, str]] = []

        def fake_call_model(
            prompt,
            level,
            model=tr.MODEL,
            provider="gemini",
            base_url=None,
            system_instruction=tr.SYSTEM_INSTRUCTION,
        ):
            seen_calls.append((system_instruction, prompt))
            idx = len(seen_calls)
            paras = "\n\n".join(
                f"Section {idx}-{p_i}: Yang Fan stood before the grand palace of the Divine Kingdom watching the distant stars shimmer. "
                + ("Gold light rippled quietly across the courtyard. " * 55).strip()
                for p_i in range(1, 6)
            )
            if idx == 1:
                return f"## Chapter 146: Grand Finale\n\n{paras}", (500, 300, 10, 0, 0)
            # Chunk 2 intentionally emits an accidental heading to verify seamless stripping
            if idx == 2:
                return f"## Chapter 146: Continued\n\n{paras}", (500, 300, 10, 0, 0)
            return paras, (500, 300, 10, 0, 0)

        with patch.object(tr, "_call_translation_model", side_effect=fake_call_model):
            res = tr.translate_chapter(mega_ch, bible, {}, max_retries=1)

        self.assertEqual(res["qa_status"], "passed_first_try")
        self.assertEqual(len(seen_calls), 3)
        self.assertEqual(seen_calls[0][0], tr.SYSTEM_INSTRUCTION)
        self.assertIn("[PART 1 OF 3]", seen_calls[0][1])
        self.assertEqual(seen_calls[1][0], tr.CONTINUATION_SYSTEM_INSTRUCTION)
        self.assertIn("[PART 2 OF 3", seen_calls[1][1])
        self.assertEqual(seen_calls[2][0], tr.CONTINUATION_SYSTEM_INSTRUCTION)
        self.assertIn("[PART 3 OF 3", seen_calls[2][1])
        self.assertEqual(res["translation"].count("## Chapter 146"), 1)
        self.assertNotIn("Part 2", res["translation"])

        # --batch mode (Gemini & Anthropic) skips mega-chapters from batch requests and runs them sync post-batch
        normal_ch = {
            "index": 1,
            "title": "第一章",
            "text": "杨凡看着神国。",
            "hanzi_count": 7,
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"
            chapters_path.write_text(json.dumps([normal_ch, mega_ch]), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")

            gemini_uploaded_keys: list[str] = []

            def fake_upload(*, file, config=None):
                for line in Path(file).read_text(encoding="utf-8").splitlines():
                    gemini_uploaded_keys.append(json.loads(line)["key"])
                return SimpleNamespace(name="files/in-1")

            gem_out_jsonl = json.dumps(
                {
                    "key": "chapter-1",
                    "response": {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "text": "## Chapter 1: Start\n\nYang Fan looked at the Divine Kingdom."
                                        }
                                    ]
                                }
                            }
                        ],
                        "usageMetadata": {
                            "promptTokenCount": 30,
                            "candidatesTokenCount": 12,
                            "thoughtsTokenCount": 0,
                        },
                    },
                }
            )
            fake_gem_client = SimpleNamespace(
                files=SimpleNamespace(
                    upload=fake_upload,
                    download=lambda **kwargs: gem_out_jsonl.encode("utf-8"),
                ),
                batches=SimpleNamespace(
                    create=lambda **kwargs: SimpleNamespace(
                        name="batches/g1",
                        state=types.JobState.JOB_STATE_SUCCEEDED,
                        dest=SimpleNamespace(file_name="files/out-1", inlined_responses=None),
                        error=None,
                    ),
                    get=lambda **kwargs: SimpleNamespace(name="batches/g1"),
                ),
            )
            sync_mega_indices: list[int] = []

            def fake_sync_translate(chapter, *_args, **_kwargs):
                sync_mega_indices.append(int(chapter["index"]))
                return {
                    "index": int(chapter["index"]),
                    "source_title": chapter["title"],
                    "hanzi_count": mega_ch["hanzi_count"],
                    "english_word_count": 4200,
                    "completeness_ratio": 0.63,
                    "qa_status": "passed_first_try",
                    "initial_qa_issues": [],
                    "qa_issues": [],
                    "retries": 0,
                    "matched_context": {},
                    "tokens": {"input": 1000, "output": 800, "thought": 0},
                    "translation": "## Chapter 146: Finale\n\nComplete chunked mega finale.",
                }

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr.genai, "Client", return_value=fake_gem_client),
                patch.object(tr, "translate_chapter", side_effect=fake_sync_translate),
            ):
                rc_gem = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--no-resume",
                        "--batch",
                    ]
                )
            self.assertEqual(rc_gem, 0)
            self.assertEqual(gemini_uploaded_keys, ["chapter-1"])
            self.assertEqual(sync_mega_indices, [146])

            # Anthropic batch skips mega-chapter too
            ant_custom_ids: list[str] = []
            sync_mega_indices.clear()

            def fake_ant_create(*, requests):
                ant_custom_ids.extend(r["custom_id"] for r in requests)
                return SimpleNamespace(id="msgbatch_m1", processing_status="ended")

            def fake_ant_results(*, message_batch_id):
                return iter(
                    [
                        SimpleNamespace(
                            custom_id="ch_1",
                            result=SimpleNamespace(
                                type="succeeded",
                                message=SimpleNamespace(
                                    stop_reason="end_turn",
                                    content=[
                                        SimpleNamespace(
                                            type="text",
                                            text="## Chapter 1: Start\n\nYang Fan looked at the Divine Kingdom.",
                                        )
                                    ],
                                    usage=SimpleNamespace(
                                        input_tokens=30,
                                        cache_creation_input_tokens=0,
                                        cache_read_input_tokens=0,
                                        output_tokens=12,
                                    ),
                                ),
                            ),
                        )
                    ]
                )

            fake_ant_client = SimpleNamespace(
                messages=SimpleNamespace(
                    batches=SimpleNamespace(
                        create=fake_ant_create,
                        retrieve=lambda **kwargs: SimpleNamespace(
                            id="msgbatch_m1", processing_status="ended"
                        ),
                        results=fake_ant_results,
                    )
                )
            )
            with (
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ant-key"}, clear=True),
                patch.object(llm, "get_anthropic_client", return_value=fake_ant_client),
                patch.object(tr, "translate_chapter", side_effect=fake_sync_translate),
            ):
                rc_ant = tr.main(
                    [
                        "--provider",
                        "anthropic",
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--no-resume",
                        "--batch",
                    ]
                )
            self.assertEqual(rc_ant, 0)
            self.assertEqual(ant_custom_ids, ["ch_1"])
            self.assertEqual(sync_mega_indices, [146])

    def test_full_chapter_refusal_meta_chatter_thresholds_and_parity(self) -> None:
        # 1. Refusal past char 600 and at ratio ~0.60 still detected
        prose_prefix = ("Yang Fan walked steadily down the moonlit stone boulevard. " * 20).strip()
        self.assertGreater(len(prose_prefix), 700)
        mid_refusal = (
            f"## Chapter 19: Watching\n\n{prose_prefix}\n\n"
            "I can't translate this chapter in full because it reproduces copyrighted song lyrics."
        )
        issues_ref, _, ratio_ref = tr.run_qa_checks(
            mid_refusal, hanzi_count=300, required_glossary=[]
        )
        self.assertGreater(ratio_ref, 0.55)
        self.assertTrue(any(i.startswith("Refusal/summary fallback") for i in issues_ref))

        # 2. Prompt/repair leakage & continuation meta-chatter detected anywhere in chapter
        for snippet in (
            "Return ONLY the repaired paragraphs using the exact format.",
            "The QA instruction asks for body prose only.",
            "I have preserved all locked names from your list.",
            "Part 2",
            "Here is the repaired chapter:",
            "[Translation note: omitted idiom]",
            "Note: I could not verify the exact rank.",
        ):
            txt = f"## Chapter 5: Test\n\n{prose_prefix}\n\n{snippet}\n\nDone."
            self.assertIsNotNone(tr.detect_meta_chatter(txt), f"Expected meta hit for {snippet!r}")

        # Quoted dialogue must not trigger false positives
        dialogue_safe = (
            '## Chapter 5: Dialogue\n\n'
            '"I am unable to provide more cores today," said the merchant.\n\n'
            '"Note: I never promised you a discount," he added calmly.'
        )
        self.assertIsNone(tr.detect_refusal(dialogue_safe))
        self.assertIsNone(tr.detect_meta_chatter(dialogue_safe))

        # 3. Tightened completeness ratio (0.58 for hanzi >= 400 vs 0.38 for < 400)
        words_250 = " ".join(["word"] * 250) + "."
        txt_250 = f"## Chapter 8: Ratio\n\n{words_250}"
        issues_450, _, rat_450 = tr.run_qa_checks(txt_250, hanzi_count=450, required_glossary=[])
        self.assertAlmostEqual(rat_450, 0.5556, places=3)
        self.assertTrue(any(i.startswith("Low completeness ratio") for i in issues_450))

        issues_350, _, rat_350 = tr.run_qa_checks(txt_250, hanzi_count=350, required_glossary=[])
        self.assertGreater(rat_350, 0.38)
        self.assertFalse(any(i.startswith("Low completeness ratio") for i in issues_350))

        # 4. Paragraph-parity check (raw_paras >= 10, translated < 0.72 * raw_paras)
        raw_12 = "\n\n".join(["杨凡往前走了一步。"] * 12)
        tr_6 = "## Chapter 9: Parity\n\n" + "\n\n".join(["Yang Fan stepped forward calmly."] * 6)
        issues_par, _, _ = tr.run_qa_checks(
            tr_6, hanzi_count=108, required_glossary=[], raw_text=raw_12
        )
        self.assertTrue(any(i.startswith("Paragraph deficit") for i in issues_par))

        # 5. Mid-sentence truncated ending check (hanzi >= 200)
        tr_trunc = f"## Chapter 10: Cut\n\n{prose_prefix}\n\nThe principal,"
        issues_trunc, _, _ = tr.run_qa_checks(tr_trunc, hanzi_count=250, required_glossary=[])
        self.assertTrue(any(i.startswith("Truncated ending") for i in issues_trunc))

        # 6. Duplicate paragraph check (>= 80 chars)
        dup_para = "Yang Fan gazed across the silent courtyard as cold mist drifted over the ancient stone stairs."
        tr_dup = f"## Chapter 11: Echo\n\n{dup_para}\n\n{dup_para}"
        issues_dup, _, _ = tr.run_qa_checks(tr_dup, hanzi_count=40, required_glossary=[])
        self.assertTrue(any(i.startswith("Duplicate paragraph") for i in issues_dup))

        # 7. Core-term frequency check (zh >= 4 requires en >= max(1, count // 3))
        raw_freq = "杨凡进入神国。神国震动。神国扩张。神国光辉万丈。神国之门开启。神国复苏。"
        tr_drift = (
            "## Chapter 12: Drift\n\n"
            "Yang Fan entered the Divine Kingdom. The sacred realm trembled. "
            "The heavenly domain expanded. Its golden light shone endlessly. "
            "The celestial gate opened. The inner world awakened."
        )
        issues_freq, _, _ = tr.run_qa_checks(
            tr_drift,
            hanzi_count=36,
            required_glossary=[("神国", "Divine Kingdom")],
            raw_text=raw_freq,
        )
        self.assertTrue(
            any(i.startswith("Under-represented locked glossary terms:") for i in issues_freq)
        )

    def test_paragraph_surgery_guards_and_splice_rejection(self) -> None:
        # Surgery MUST be refused on refusal, meta-chatter, ratio < 0.58, paragraph deficit, or truncated ending
        self.assertFalse(
            tr._can_attempt_paragraph_surgery(
                ["Leftover Hanzi detected (2 chars, e.g. '神国')"],
                0.55,
                "## Chapter 1: A\n\nSome text.",
            )
        )
        self.assertFalse(
            tr._can_attempt_paragraph_surgery(
                ["Leftover Hanzi detected (2 chars, e.g. '神国')"],
                0.85,
                "## Chapter 1: A\n\nI can't translate this chapter.",
            )
        )
        self.assertFalse(
            tr._can_attempt_paragraph_surgery(
                ["Leftover Hanzi detected (2 chars, e.g. '神国')"],
                0.85,
                "## Chapter 1: A\n\nReturn ONLY the repaired paragraphs.",
            )
        )
        self.assertFalse(
            tr._can_attempt_paragraph_surgery(
                ["Paragraph deficit detected (5 translated < 10 expected from 14 raw paragraphs)"],
                0.85,
                "## Chapter 1: A\n\nSome prose.",
            )
        )
        self.assertFalse(
            tr._can_attempt_paragraph_surgery(
                ["Truncated ending detected (final line ends with 'The principal,')"],
                0.85,
                "## Chapter 1: A\n\nThe principal,",
            )
        )

        # Surgery response containing leaked instruction or refusal MUST be rejected by splice and trigger full rewrite
        bible = _sample_bible().model_dump()
        ch = {
            "index": 4,
            "title": "第四章",
            "text": "第一段。\n\n第二段神国。",
            "hanzi_count": 10,
        }
        initial = "## Chapter 4: Test\n\nFirst paragraph stayed clean.\n\nSecond paragraph has 神国 here."
        calls: list[str] = []

        def fake_gemini(prompt, level, model=tr.MODEL, system_instruction=tr.SYSTEM_INSTRUCTION):
            calls.append(prompt)
            if len(calls) == 1:
                return (
                    "[PARAGRAPH 2]\nReturn ONLY the repaired paragraphs without any extra text.",
                    (20, 10, 0),
                )
            return (
                "## Chapter 4: Test\n\nFirst paragraph stayed clean.\n\nSecond paragraph has Divine Kingdom here.",
                (40, 20, 0),
            )

        with patch.object(tr, "call_gemini_with_backoff", side_effect=fake_gemini):
            res = tr.heal_chapter_from_initial(
                chapter=ch,
                bible=bible,
                recap_by_index={},
                initial_translation=initial,
                initial_issues=["Leftover Hanzi detected (2 chars, e.g. '神国')"],
                initial_word_count=10,
                initial_ratio=1.0,
                initial_tokens=(20, 10, 0),
                max_retries=2,
                paragraph_surgery=True,
            )
        self.assertEqual(res["qa_status"], "auto_healed")
        self.assertEqual(len(calls), 2)
        self.assertIn("PARAGRAPH SURGERY", calls[0])
        self.assertIn("=== SOURCE CHAPTER TO TRANSLATE ===", calls[1])
        self.assertNotIn("Return ONLY", res["translation"])

    def test_escalating_split_rescue_and_fallback_provider(self) -> None:
        with patch.dict(os.environ, {"GEMINI_API_KEY": "g-key"}, clear=True):
            self.assertEqual(tr.resolve_fallback_provider("anthropic", None), "gemini")
            self.assertEqual(tr.resolve_fallback_provider("anthropic", ""), "")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(tr.resolve_fallback_provider("anthropic", None), "")

        bible = _sample_bible().model_dump()
        ch = {
            "index": 31,
            "title": "第三十一章 歌声",
            "text": "杨凡走进礼堂。\n\n台上响起了歌词。\n\n众人鼓掌离开。",
            "hanzi_count": 30,
        }
        provider_trace: list[tuple[str, str, str]] = []

        def fake_call_model(
            prompt,
            level,
            model=tr.MODEL,
            provider="gemini",
            base_url=None,
            system_instruction=tr.SYSTEM_INSTRUCTION,
        ):
            provider_trace.append((provider, model, prompt))
            if provider == "anthropic":
                # Initial single-shot refuses; Chunk 1 succeeds; Chunk 2 still refuses on Anthropic
                if "[PART 1 OF" in prompt:
                    return (
                        "## Chapter 31: The Song\n\nYang Fan stepped into the grand auditorium.",
                        (100, 30, 0, 50, 0),
                    )
                raise llm.AnthropicRefusalError(
                    "Refused lyrics",
                    usage={"input": 120, "output": 10, "thought": 0, "cached_input": 0},
                    text="",
                )
            # Gemini fallback translates ONLY Chunk 2 cleanly
            return (
                "On stage, a bittersweet melody drifted through the air, singing of parting and dawn, before the crowd applauded and departed.",
                (90, 40, 5, 0, 0),
            )

        with patch.object(tr, "_call_translation_model", side_effect=fake_call_model):
            res = tr.translate_chapter(
                ch,
                bible,
                {},
                max_retries=2,
                model="claude-haiku-5-5",
                provider="anthropic",
                fallback_provider="gemini",
                fallback_model="gemini-3.8-flash",
            )

        self.assertEqual(res["qa_status"], "auto_healed")
        self.assertEqual(res["retries"], 1)
        self.assertEqual([p for p, _, _ in provider_trace], ["anthropic", "anthropic", "anthropic", "gemini"])
        self.assertIn("render its meaning naturally in idiomatic English prose", provider_trace[1][2])
        self.assertIn("fallback", res)
        self.assertEqual(res["fallback"]["provider"], "gemini")
        self.assertEqual(res["fallback"]["model"], "gemini-3.8-flash")
        self.assertEqual(res["fallback"]["chunks"], [2])
        self.assertEqual(res["fallback"]["tokens"]["input"], 90)
        self.assertEqual(res["fallback"]["tokens"]["output"], 40)
        self.assertGreater(tr._compute_cost_usd([res], provider="anthropic", model="claude-haiku-5-5"), 0.0)

    def test_sanitize_chapter_markdown_and_epub_cleanup(self) -> None:
        # 1. Collapses doubled title, promotes mid-body title onto bare opening header, strips mid-body header, normalizes brackets
        dirty_bare = (
            "## Chapter 555\n\n"
            "Here is the translated chapter:\n\n"
            "【System Notice: Quest Ready】\n\n"
            "## Chapter 555: Killing the Chicken to Scare the Monkey\n\n"
            "Yu Sheng smiled coldly at the stunned crowd."
        )
        cleaned = tr.sanitize_chapter_markdown(dirty_bare, 555, "第555章", hanzi_count=10)
        self.assertTrue(
            cleaned.startswith("## Chapter 555: Killing the Chicken to Scare the Monkey\n\n")
        )
        self.assertEqual(cleaned.count("## Chapter 555"), 1)
        self.assertIn("[System Notice: Quest Ready]", cleaned)
        self.assertNotIn("【", cleaned)
        self.assertNotIn("Here is the translated chapter:", cleaned)

        # 2. Collapses doubled title like Chapter 1599: Chapter 1561: Foo and Chapter 633: Chapter 633
        dbl1 = tr.sanitize_chapter_markdown(
            "## Chapter 1599: Chapter 1561: The Man Who Fears His Wife\n\nHe laughed.",
            1599,
        )
        self.assertEqual(
            dbl1, "## Chapter 1599: The Man Who Fears His Wife\n\nHe laughed."
        )
        dbl2 = tr.sanitize_chapter_markdown("## Chapter 633: Chapter 633\n\nDarkness fell.", 633)
        self.assertEqual(dbl2, "## Chapter 633\n\nDarkness fell.")

        # 3. NEVER strips refusal lines when refusal or low ratio is present
        refusal_kept = tr.sanitize_chapter_markdown(
            "## Chapter 10: Trial\n\nI can't translate this chapter.\n\nNote: I can summarize instead.",
            10,
            hanzi_count=500,
        )
        self.assertIn("I can't translate this chapter.", refusal_kept)
        self.assertIn("Note: I can summarize instead.", refusal_kept)

        # 4. EPUB exporter applies sanitize_chapter_markdown on older translated.json inputs
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_json = tmp_dir / "old.json"
            out_epub = tmp_dir / "clean.epub"
            in_json.write_text(
                json.dumps(
                    {
                        "metadata": {},
                        "chapters": [
                            {
                                "index": 1599,
                                "source_title": "第1599章",
                                "translation": (
                                    "## Chapter 1599: Chapter 1561: Final Trial\n\n"
                                    "【Skill: Blade Flash】\n\n"
                                    "## Chapter 1599: Continued\n\n"
                                    "He stepped forward."
                                ),
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            ep.export_epub(in_json=in_json, out_epub=out_epub, title="Test", author="Auth")
            with zipfile.ZipFile(out_epub, "r") as zf:
                ch_html = zf.read("OEBPS/chapters/chapter_1599.xhtml").decode("utf-8")
            self.assertIn("Chapter 1599: Final Trial", ch_html)
            self.assertNotIn("Chapter 1561", ch_html)
            self.assertNotIn("Continued", ch_html)
            self.assertIn('<div class="system-box">', ch_html)
            self.assertIn("[Skill: Blade Flash]", ch_html)

    def test_upgraded_audit_and_repair_critical_cli(self) -> None:
        raw_12 = "\n\n".join(["杨凡进入神国，神国震动。"] * 12)
        raw_chapters = [
            {"index": 1, "title": "第一章", "text": "杨凡看着神国。", "hanzi_count": 7},
            {"index": 2, "title": "第二章", "text": raw_12, "hanzi_count": 500},
            {"index": 3, "title": "第三章", "text": "杨凡看着神国。" * 30, "hanzi_count": 210},
        ]
        # Repeat 神国 40 times across raw chapters to trigger --bible core-term drift check
        raw_chapters[2]["text"] = "神国震动。" * 40
        bible = _sample_bible().model_dump()

        dirty_payload = {
            "metadata": {},
            "chapters": [
                {
                    "index": 1,
                    "source_title": "第一章",
                    "hanzi_count": 7,
                    "english_word_count": 8,
                    "completeness_ratio": 1.14,
                    "qa_status": "passed_first_try",
                    "qa_issues": [],
                    "retries": 0,
                    "translation": (
                        "## Chapter 1: Chapter 1: Clean\n\n"
                        "【Notice: Ready】\n\n"
                        "Yang Fan entered the Divine Kingdom calmly."
                    ),
                },
                {
                    "index": 2,
                    "source_title": "第二章",
                    "hanzi_count": 500,
                    "english_word_count": 270,
                    "completeness_ratio": 0.54,  # < 0.58 normal threshold
                    "qa_status": "auto_healed",
                    "qa_issues": [],
                    "retries": 1,
                    "translation": (
                        "## Chapter 2\n\n"
                        + ("Yang Fan walked slowly down the hall. " * 30)
                        + "\n\nReturn ONLY the repaired paragraphs."
                    ),
                },
                {
                    "index": 3,
                    "source_title": "第三章",
                    "hanzi_count": 210,
                    "english_word_count": 150,
                    "completeness_ratio": 0.71,
                    "qa_status": "passed_first_try",
                    "qa_issues": [],
                    "retries": 0,
                    "translation": "## Chapter 3: Cut Off\n\nThe sacred realm trembled,\n\nThe principal,",
                },
            ],
        }

        report = aud.audit_translations(dirty_payload, raw_chapters=raw_chapters, bible=bible)
        self.assertTrue(report["has_critical"])
        self.assertEqual([x["index"] for x in report["low_ratio_chapters"]], [2])
        self.assertEqual([x["index"] for x in report["ai_chatter_hits"]], [2])
        self.assertEqual([x["index"] for x in report["paragraph_deficit_chapters"]], [2])
        self.assertEqual([x["index"] for x in report["truncated_endings"]], [3])
        self.assertEqual(report["doubled_title_chapters"], [1])
        self.assertEqual(report["mixed_bracket_chapters"], [1])
        self.assertEqual(report["untitled_chapters"], [2])
        self.assertTrue(any(d["zh"] == "神国" for d in report["term_drift_suspects"]))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "bible.json"
            out_json = tmp_dir / "translated.json"
            out_md = tmp_dir / "translated.md"
            out_epub = tmp_dir / "book.epub"

            chapters_path.write_text(json.dumps(raw_chapters), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")
            out_json.write_text(json.dumps(dirty_payload), encoding="utf-8")

            # Audit CLI exits 1 with --fail-on-critical
            rc_aud = aud.main(
                [
                    "--in-json",
                    str(out_json),
                    "--chapters",
                    str(chapters_path),
                    "--bible",
                    str(bible_path),
                    "--fail-on-critical",
                ]
            )
            self.assertEqual(rc_aud, 1)

            # --repair-critical sanitizes Ch 1 for free and re-translates ONLY Ch 2 & Ch 3
            retranslated_indices: list[int] = []

            def fake_repair_translate(chapter, *_args, **_kwargs):
                idx = int(chapter["index"])
                retranslated_indices.append(idx)
                return {
                    "index": idx,
                    "source_title": chapter["title"],
                    "hanzi_count": chapter["hanzi_count"],
                    "english_word_count": 350,
                    "completeness_ratio": 0.70,
                    "qa_status": "passed_first_try",
                    "initial_qa_issues": [],
                    "qa_issues": [],
                    "retries": 0,
                    "matched_context": {},
                    "tokens": {"input": 100, "output": 80, "thought": 0},
                    "translation": f"## Chapter {idx}: Repaired\n\nYang Fan entered the Divine Kingdom safely.",
                }

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(tr, "translate_chapter", side_effect=fake_repair_translate),
            ):
                rc_rep = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-json",
                        str(out_json),
                        "--out-md",
                        str(out_md),
                        "--out-epub",
                        str(out_epub),
                        "--repair-critical",
                    ]
                )
            self.assertEqual(rc_rep, 0)
            self.assertEqual(sorted(retranslated_indices), [2, 3])
            repaired_data = json.loads(out_json.read_text(encoding="utf-8"))
            ch1_rep = next(c for c in repaired_data["chapters"] if c["index"] == 1)
            self.assertTrue(ch1_rep["translation"].startswith("## Chapter 1: Clean\n\n"))
            self.assertIn("[Notice: Ready]", ch1_rep["translation"])
            self.assertNotIn("【", ch1_rep["translation"])
            self.assertTrue(out_md.is_file())
            self.assertTrue(out_epub.is_file())

    def test_lyric_omission_guardrail_in_split_rescue_and_fallback_prompts(self) -> None:
        bible = _sample_bible().model_dump()
        ch = {
            "index": 88,
            "title": "第八十八章 歌声",
            "text": "杨凡走进礼堂。\n\n台上响起了歌词。\n\n众人鼓掌离开。",
            "hanzi_count": 30,
        }
        context = tr.build_chapter_context(ch, bible, {})
        seen_rescue_prompts: list[str] = []

        def fake_rescue_call(
            prompt,
            _level,
            model=tr.MODEL,
            provider="gemini",
            base_url=None,
            system_instruction=tr.SYSTEM_INSTRUCTION,
        ):
            seen_rescue_prompts.append(prompt)
            if "[PART 1 OF" in prompt:
                return (
                    "## Chapter 88: The Song\n\nYang Fan walked into the auditorium.",
                    (50, 20, 0, 0, 0),
                )
            return (
                "*A mournful ballad played softly over the speakers.* Afterward, the crowd applauded and left.",
                (50, 20, 0, 0, 0),
            )

        with patch.object(tr, "_call_translation_model", side_effect=fake_rescue_call):
            tr.translate_chapter_chunked(
                ch,
                context,
                model=tr.MODEL,
                thinking_level=types.ThinkingLevel.LOW,
                target_hanzi=10,
                min_chunks=2,
                rescue_mode=True,
            )

        self.assertGreaterEqual(len(seen_rescue_prompts), 2)
        for p in seen_rescue_prompts:
            self.assertIn("render its meaning naturally in idiomatic English prose", p)
            self.assertIn("Never silently omit song lyrics or quoted verses.", p)
            self.assertIn("*A mournful ballad played softly over the speakers.*", p)

        # Even when rescue_mode=False, falling back to fallback_provider injects the lyric omission guardrail
        seen_fb_prompts: list[tuple[str, str]] = []

        def fake_non_rescue_with_fallback(
            prompt,
            _level,
            model=tr.MODEL,
            provider="gemini",
            base_url=None,
            system_instruction=tr.SYSTEM_INSTRUCTION,
        ):
            seen_fb_prompts.append((provider, prompt))
            if provider == "anthropic":
                if "[PART 1 OF" in prompt:
                    return (
                        "## Chapter 88: The Song\n\nYang Fan walked into the auditorium.",
                        (50, 20, 0, 0, 0),
                    )
                raise llm.AnthropicRefusalError(
                    "Refused lyrics",
                    usage={"input": 40, "output": 5, "thought": 0, "cached_input": 0},
                    text="",
                )
            return (
                "*A mournful ballad played softly over the speakers.* Afterward, the crowd applauded and left.",
                (50, 20, 0, 0, 0),
            )

        with patch.object(tr, "_call_translation_model", side_effect=fake_non_rescue_with_fallback):
            tr.translate_chapter_chunked(
                ch,
                context,
                model="claude-haiku-5-5",
                thinking_level=types.ThinkingLevel.LOW,
                provider="anthropic",
                target_hanzi=10,
                min_chunks=2,
                rescue_mode=False,
                fallback_provider="gemini",
                fallback_model="gemini-3.8-flash",
            )

        fb_only = [p for prov, p in seen_fb_prompts if prov == "gemini"]
        self.assertEqual(len(fb_only), 1)
        self.assertIn("Never silently omit song lyrics or quoted verses.", fb_only[0])
        self.assertIn("render its meaning naturally in idiomatic English prose", fb_only[0])

    def test_sanitize_echoed_chapter_line_and_bogus_part_titles(self) -> None:
        # 1. Echoed bare "Chapter N" and markdown-styled echoed variants immediately after heading
        echoed_bare = "## Chapter 1063: The Silent Hall\n\nChapter 1063\n\nHe stepped inside."
        self.assertEqual(
            tr.sanitize_chapter_markdown(echoed_bare, 1063),
            "## Chapter 1063: The Silent Hall\n\nHe stepped inside.",
        )
        for variant in ("**Chapter 1063**", "Chapter 1063:", "### Chapter 1063"):
            cleaned_variant = tr.sanitize_chapter_markdown(
                f"## Chapter 1063: The Silent Hall\n\n{variant}\n\nHe stepped inside.",
                1063,
            )
            self.assertEqual(
                cleaned_variant,
                "## Chapter 1063: The Silent Hall\n\nHe stepped inside.",
                f"Failed to strip echoed variant {variant!r}",
            )

        # Legitimate opening prose or dialogue starting with "Chapter N" must NOT be stripped
        prose_opening = "## Chapter 1063: Trial\n\nChapter 1063 was the hardest trial."
        self.assertEqual(tr.sanitize_chapter_markdown(prose_opening, 1063), prose_opening)
        dialogue_opening = '## Chapter 1063: Trial\n\n"Chapter 1063," he muttered.'
        self.assertEqual(tr.sanitize_chapter_markdown(dialogue_opening, 1063), dialogue_opening)

        # 2. Bogus Part 1 / Part 2 titles are stripped (and flagged in audit as untitled)
        for bogus in ("Part 1", "Part 2", "Part 1 of 2"):
            cleaned_bogus = tr.sanitize_chapter_markdown(
                f"## Chapter 1063: {bogus}\n\nHe stepped inside.",
                1063,
            )
            self.assertEqual(
                cleaned_bogus,
                "## Chapter 1063\n\nHe stepped inside.",
                f"Bogus title {bogus!r} was not stripped",
            )

        audit_rep = aud.audit_translations(
            {
                "chapters": [
                    {
                        "index": 1063,
                        "hanzi_count": 10,
                        "translation": tr.sanitize_chapter_markdown(
                            "## Chapter 1063: Part 1\n\nHe stepped inside.", 1063
                        ),
                    }
                ]
            }
        )
        self.assertEqual(audit_rep["untitled_chapters"], [1063])

        # 3. "Part 1 - Real Title" keeps the real title; mid-body title promotes onto stripped Part 1
        self.assertEqual(
            tr.sanitize_chapter_markdown(
                "## Chapter 1063: Part 1 - The Silent Hall\n\nHe stepped inside.", 1063
            ),
            "## Chapter 1063: The Silent Hall\n\nHe stepped inside.",
        )
        self.assertEqual(
            tr.sanitize_chapter_markdown(
                "## Chapter 1063: Part 1\n\n## Chapter 1063: The Silent Hall\n\nHe stepped inside.",
                1063,
            ),
            "## Chapter 1063: The Silent Hall\n\nHe stepped inside.",
        )

        # 4. Combined bogus Part 1 title + echoed Chapter 1063 body line
        self.assertEqual(
            tr.sanitize_chapter_markdown(
                "## Chapter 1063: Part 1\n\nChapter 1063\n\nHe stepped inside.", 1063
            ),
            "## Chapter 1063\n\nHe stepped inside.",
        )

        # 5. Legitimate titles containing "Part" must remain untouched
        for valid_title in (
            "## Chapter 1063: The Final Battle (Part 1)\n\nHe stepped inside.",
            "## Chapter 1063: Parting Ways\n\nHe stepped inside.",
        ):
            self.assertEqual(tr.sanitize_chapter_markdown(valid_title, 1063), valid_title)


class TestLoreLockV26Upgrades(unittest.TestCase):
    def test_ingest_stray_ufffd_auto_strip_vs_hard_fail(self) -> None:
        body = "林默走进古老的大殿，感受着周围涌动的灵气，心中暗自警惕。" * 4
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1 stray U+FFFD (pua == 0) -> auto-strip + WARNING + exit 0
            one_fffd = tmp_dir / "one_fffd.txt"
            out_one = tmp_dir / "one.json"
            one_fffd.write_text(f"第1章 开始\n{body}\ufffd结尾。", encoding="utf-8")
            buf1 = io.StringIO()
            with contextlib.redirect_stdout(buf1):
                rc1 = ing.main([str(one_fffd), "--slice", "all", "--out", str(out_one)])
            self.assertEqual(rc1, 0)
            self.assertIn("WARNING: Stripped 1 stray U+FFFD character(s)", buf1.getvalue())
            loaded1 = json.loads(out_one.read_text(encoding="utf-8"))
            self.assertNotIn("\ufffd", loaded1[0]["text"])

            # 5 stray U+FFFD (boundary, pua == 0) -> auto-strip + WARNING + exit 0
            five_fffd = tmp_dir / "five_fffd.txt"
            out_five = tmp_dir / "five.json"
            five_fffd.write_text(
                f"第1章 开始\n{body}" + ("\ufffd" * 5) + "结尾。",
                encoding="utf-8",
            )
            buf5 = io.StringIO()
            with contextlib.redirect_stdout(buf5):
                rc5 = ing.main([str(five_fffd), "--slice", "all", "--out", str(out_five)])
            self.assertEqual(rc5, 0)
            self.assertIn("WARNING: Stripped 5 stray U+FFFD character(s)", buf5.getvalue())
            loaded5 = json.loads(out_five.read_text(encoding="utf-8"))
            self.assertNotIn("\ufffd", loaded5[0]["text"])

            # 6 U+FFFD (> 5) -> hard fail
            six_fffd = tmp_dir / "six_fffd.txt"
            out_six = tmp_dir / "six.json"
            six_fffd.write_text(
                f"第1章 开始\n{body}" + ("\ufffd" * 6),
                encoding="utf-8",
            )
            buf6 = io.StringIO()
            with contextlib.redirect_stdout(buf6):
                rc6 = ing.main([str(six_fffd), "--slice", "all", "--out", str(out_six)])
            self.assertEqual(rc6, 1)
            self.assertIn("FAIL: Corrupted/obfuscated characters detected", buf6.getvalue())
            self.assertFalse(out_six.exists())

            # PUA > 0 (alone or alongside <=5 U+FFFD) -> hard fail
            pua_file = tmp_dir / "pua.txt"
            out_pua = tmp_dir / "pua.json"
            pua_file.write_text(f"第1章 开始\n{body}\ufffd\ue000", encoding="utf-8")
            buf_pua = io.StringIO()
            with contextlib.redirect_stdout(buf_pua):
                rc_pua = ing.main([str(pua_file), "--slice", "all", "--out", str(out_pua)])
            self.assertEqual(rc_pua, 1)
            self.assertIn("PUA U+E000-U+F8FF: 1", buf_pua.getvalue())
            self.assertFalse(out_pua.exists())

    def test_kaomoji_and_riddle_hanzi_filtering_vs_real_leaks(self) -> None:
        qa_utils = tr.qa_utils
        clean_with_kaomoji_and_riddle = (
            "## Chapter 12: Oddities\n\n"
            "He flashed a wicked grin 乛益乛 and muttered (乛益乛) while making a face 艹皿艹.\n\n"
            "His friend flipped a table 凸(艹皿艹 ) and glared 艹益艹 or just 凸 with (╯°口°)╯.\n\n"
            'Then he wrote the riddle on the board: 丘 + 八 = 兵, and drew "工" beside (口).'
        )
        self.assertEqual(qa_utils.find_untranslated_hanzi(clean_with_kaomoji_and_riddle), [])

        issues_clean, _, _ = tr.run_qa_checks(
            clean_with_kaomoji_and_riddle,
            hanzi_count=40,
            required_glossary=[],
        )
        self.assertFalse(any(i.startswith("Leftover Hanzi") for i in issues_clean))

        audit_clean = aud.audit_translations(
            {
                "chapters": [
                    {
                        "index": 12,
                        "hanzi_count": 40,
                        "translation": clean_with_kaomoji_and_riddle,
                    }
                ]
            }
        )
        self.assertEqual(audit_clean["hanzi_leak_chapters"], [])
        self.assertFalse(audit_clean["has_critical"])

        # Genuine multi-char leaks (including inside parens/quotes or compound words with 凸) MUST still fail
        for leaked_snippet in (
            "He stepped into the 神国 silently.",
            'The sign read "神国" above the gate.',
            "The stone road was 凹凸不平 at night.",
            "Someone whispered (你好世界) nearby.",
        ):
            text = (
                "## Chapter 12: Leak\n\n"
                + ("A full descriptive English sentence kept long enough for ratio. " * 4)
                + leaked_snippet
            )
            self.assertTrue(
                qa_utils.find_untranslated_hanzi(text),
                f"Expected leak detection for {leaked_snippet!r}",
            )
            issues_bad, _, _ = tr.run_qa_checks(text, hanzi_count=20, required_glossary=[])
            self.assertTrue(
                any(i.startswith("Leftover Hanzi") for i in issues_bad),
                f"Expected Leftover Hanzi QA failure for {leaked_snippet!r}",
            )
            audit_bad = aud.audit_translations(
                {"chapters": [{"index": 12, "hanzi_count": 20, "translation": text}]}
            )
            self.assertEqual(len(audit_bad["hanzi_leak_chapters"]), 1)
            self.assertTrue(audit_bad["has_critical"])

    def test_full_width_bracket_normalization_bible_qa_and_audit(self) -> None:
        bible = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="System",
                tone="Sharp",
                naming_rules="Natural",
                discovered_topics=["system"],
            ),
            characters=[
                sb.CharacterEntry(
                    zh="系统娘",
                    en="【System Avatar】",
                    aliases=[],
                    gender="female",
                    role="Guide",
                    address_notes="System Avatar",
                )
            ],
            hierarchies=[
                sb.HierarchyLadder(
                    name="Ranks",
                    tiers=[sb.HierarchyTier(order=1, zh="甲级", en="【Grade A】")],
                )
            ],
            lore_entries=[
                sb.LoreEntry(
                    topic="system",
                    zh="神圣演化",
                    en="【Divine Evolution】",
                    usage_note="System panel",
                )
            ],
            chapter_recaps=[],
        )
        sb.sanitize_story_bible(bible)
        self.assertEqual(bible.characters[0].en, "[System Avatar]")
        self.assertEqual(bible.hierarchies[0].tiers[0].en, "[Grade A]")
        self.assertEqual(bible.lore_entries[0].en, "[Divine Evolution]")

        # Legacy story_bible with full-width brackets must NOT trigger false QA retries or audit drift
        legacy_glossary = [("神圣演化", "【Divine Evolution】"), ("甲级", "【Grade A】")]
        translated = (
            "## Chapter 1: System Wake\n\n"
            "[Divine Evolution] activated automatically at [Grade A] tier across the hall."
        )
        issues, _, _ = tr.run_qa_checks(
            translated, hanzi_count=10, required_glossary=legacy_glossary
        )
        self.assertEqual(issues, [])

        legacy_bible = {
            "characters": [],
            "hierarchies": [],
            "lore_entries": [
                {"topic": "system", "zh": "神圣演化", "en": "【Divine Evolution】", "usage_note": "u"}
            ],
        }
        raw_ch = [{"index": 1, "title": "Ch1", "text": "神圣演化 " * 25}]
        tr_ch = [{"index": 1, "hanzi_count": 50, "translation": ("[Divine Evolution] " * 25).strip()}]
        drift = aud._scan_core_term_drift(legacy_bible, raw_ch, tr_ch)
        self.assertEqual(drift, [])

    def test_pass15_concise_character_name_linting(self) -> None:
        self.assertIn("Peony's Sister-Courtesan", sb.LINT_SYSTEM_INSTRUCTION)
        self.assertIn("Princess ", sb.LINT_SYSTEM_INSTRUCTION)
        self.assertIn("Lord ", sb.LINT_SYSTEM_INSTRUCTION)
        self.assertIn("Consort ", sb.LINT_SYSTEM_INSTRUCTION)
        self.assertIn("Consort Nan", sb.LINT_SYSTEM_INSTRUCTION)
        self.assertIn("Nan Consort", sb.LINT_SYSTEM_INSTRUCTION)

        bible = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="Historical",
                tone="Formal",
                naming_rules="Natural titles",
                discovered_topics=["court"],
            ),
            characters=[
                sb.CharacterEntry(
                    zh="翠儿",
                    en="Peony's Sister-Courtesan Cui'er",
                    aliases=[],
                    gender="female",
                    role="Courtesan",
                    address_notes="Cui'er",
                ),
                sb.CharacterEntry(
                    zh="南贵妃",
                    en="Nan Consort",
                    aliases=[],
                    gender="female",
                    role="Imperial Consort",
                    address_notes="Consort Nan",
                ),
                sb.CharacterEntry(
                    zh="林默",
                    en="Lin Mo",
                    aliases=[],
                    gender="male",
                    role="Guard",
                    address_notes="Lin Mo",
                ),
            ],
            hierarchies=[],
            lore_entries=[],
            chapter_recaps=[],
        )

        captured_payload = {}

        def fake_generate_content(*, model, contents, config):
            captured_payload.update(json.loads(contents))
            return SimpleNamespace(
                parsed=sb.StoryBibleLintPatch(
                    drop_lore_zh=[],
                    prune_aliases=[],
                    refine_lore=[],
                    patch_hierarchy_tiers=[],
                    refine_characters=[
                        sb.LoreRefinement(zh="翠儿", new_en="Cui'er"),
                        sb.LoreRefinement(zh="南贵妃", new_en="Consort Nan"),
                    ],
                ),
                text="",
                usage_metadata=SimpleNamespace(
                    prompt_token_count=30,
                    candidates_token_count=15,
                    thoughts_token_count=3,
                ),
            )

        fake_client = SimpleNamespace(
            models=SimpleNamespace(generate_content=fake_generate_content)
        )
        stats, _ = sb.lint_story_bible(fake_client, bible)
        high_risk_zh = {c["zh"] for c in captured_payload["characters_high_risk"]}
        self.assertEqual(high_risk_zh, {"翠儿", "南贵妃"})
        self.assertEqual(stats["refined_entries"], 2)
        by_zh = {c.zh: c.en for c in bible.characters}
        self.assertEqual(by_zh["翠儿"], "Cui'er")
        self.assertEqual(by_zh["南贵妃"], "Consort Nan")

    def test_sanitize_title_echo_part_roman_laughter_and_soft_truncation(self) -> None:
        qa_utils = tr.qa_utils
        # 1. Echoed "Chapter N: Title" line stripped; bogus Part I rejected with clean fallback
        echoed_with_title = (
            "## Chapter 1063: The Silent Hall\n\n"
            "Chapter 1063: The Silent Hall\n\n"
            "He stepped inside."
        )
        self.assertEqual(
            tr.sanitize_chapter_markdown(echoed_with_title, 1063),
            "## Chapter 1063: The Silent Hall\n\nHe stepped inside.",
        )
        self.assertEqual(
            tr.sanitize_chapter_markdown(
                "## Chapter 1063: Part I\n\nHe stepped inside.",
                1063,
                raw_title="The Silent Hall",
            ),
            "## Chapter 1063: The Silent Hall\n\nHe stepped inside.",
        )
        # Normal Hanzi raw_title must NOT leak into header when Part I is stripped
        self.assertEqual(
            tr.sanitize_chapter_markdown(
                "## Chapter 1063: Part I\n\nHe stepped inside.",
                1063,
                raw_title="第1063章 寂静之厅",
            ),
            "## Chapter 1063\n\nHe stepped inside.",
        )
        # Short laughter title preserved cleanly
        self.assertEqual(
            tr.sanitize_chapter_markdown(
                "## Chapter 5\n\nEveryone burst out laughing.",
                5,
                raw_title="第5章 哈哈哈哈哈",
            ),
            "## Chapter 5: Hahahaha\n\nEveryone burst out laughing.",
        )

        # 2. Softened check_truncated_ending exemptions vs real truncations
        clean_endings = [
            "End of Part 1",
            "April 1, 2024",
            "— End of Volume 1 —",
            "Crit Rate: 25%",
            "Attack Power: +50",
            "Strength: 120",
            "Strength 120",
            "*And softly the autumn ballad faded into the night*",
        ]
        for tail in clean_endings:
            doc = f"## Chapter 1: Test\n\nA complete opening paragraph.\n\n{tail}"
            self.assertIsNone(
                qa_utils.check_truncated_ending(doc, hanzi_count=250),
                f"Expected non-truncated exemption for {tail!r}",
            )

        for bad_tail in ("The principal,", "He walked slowly toward the", "Suddenly, he shouted"):
            doc = f"## Chapter 1: Test\n\nA complete opening paragraph.\n\n{bad_tail}"
            self.assertIsNotNone(
                qa_utils.check_truncated_ending(doc, hanzi_count=250),
                f"Expected truncation flag for {bad_tail!r}",
            )

    def test_calques_json_chapter_matched_injection_and_batch_heal_crash_isolation(self) -> None:
        calques = tr.load_calques(ROOT / "calques.json")
        self.assertEqual(calques["七窍"], "eyes, nose, and mouth (never 'seven orifices')")
        self.assertEqual(calques["哭笑不得"], "didn't know whether to laugh or groan")
        self.assertEqual(calques["鹅毛大雪"], "thick, heavy snowflakes")
        self.assertEqual(calques["严肃一拳"], "Serious Punch")
        self.assertEqual(calques["白手起家"], "built from scratch")

        bible = _sample_bible().model_dump()
        ch_match = {
            "index": 1,
            "title": "第一章 风雪",
            "text": "鹅毛大雪落下，杨凡哭笑不得，只得使出严肃一拳。",
            "hanzi_count": 20,
        }
        ctx = tr.build_chapter_context(ch_match, bible, {})
        prompt = tr.build_translation_prompt(ch_match, ctx)
        self.assertIn("IDIOM & CALQUE GUIDANCE", prompt)
        self.assertIn("鹅毛大雪 -> thick, heavy snowflakes", prompt)
        self.assertIn("哭笑不得 -> didn't know whether to laugh or groan", prompt)
        self.assertIn("严肃一拳 -> Serious Punch", prompt)
        self.assertNotIn("七窍 ->", prompt)
        self.assertNotIn("白手起家 ->", prompt)

        # Isolated per-chapter batch healing crash (both Gemini & Anthropic batch chunks)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "bible.json"
            chapters_data = [
                {"index": 1, "title": "Ch1", "text": "杨凡看着神国。", "hanzi_count": 7},
                {"index": 2, "title": "Ch2", "text": "杨凡走出神国。", "hanzi_count": 7},
            ]
            chapters_path.write_text(json.dumps(chapters_data), encoding="utf-8")
            bible_path.write_text(json.dumps(bible), encoding="utf-8")

            # Gemini batch chunk: Ch1 healing raises RuntimeError; Ch2 heals cleanly; chunk still checkpoints
            gem_out_json = tmp_dir / "gem_out.json"
            gem_out_md = tmp_dir / "gem_out.md"
            gem_meta_path = tmp_dir / "gem_batch_job.json"
            gem_jsonl = "\n".join(
                [
                    json.dumps(
                        {
                            "key": "chapter-1",
                            "response": {
                                "candidates": [
                                    {"content": {"parts": [{"text": "## Chapter 1: A\n\nYang Fan paused."}]}}
                                ],
                                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 8, "thoughtsTokenCount": 0},
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "key": "chapter-2",
                            "response": {
                                "candidates": [
                                    {"content": {"parts": [{"text": "## Chapter 2: B\n\nYang Fan walked."}]}}
                                ],
                                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 8, "thoughtsTokenCount": 0},
                            },
                        }
                    ),
                ]
            )
            fake_gem_client = SimpleNamespace(
                files=SimpleNamespace(
                    upload=lambda **_kw: SimpleNamespace(name="files/in-iso"),
                    download=lambda **_kw: gem_jsonl.encode("utf-8"),
                ),
                batches=SimpleNamespace(
                    create=lambda **_kw: SimpleNamespace(
                        name="batches/iso-1",
                        state=types.JobState.JOB_STATE_SUCCEEDED,
                        dest=SimpleNamespace(file_name="files/out-iso", inlined_responses=None),
                        error=None,
                    ),
                    get=lambda **_kw: SimpleNamespace(name="batches/iso-1"),
                ),
            )

            def fake_heal_crash_ch1(chapter, *_args, **_kwargs):
                idx = int(chapter["index"])
                if idx == 1:
                    raise RuntimeError("transient socket drop")
                return {
                    "index": 2,
                    "source_title": "Ch2",
                    "hanzi_count": 7,
                    "english_word_count": 8,
                    "completeness_ratio": 1.14,
                    "qa_status": "auto_healed",
                    "initial_qa_issues": ["Missing locked glossary terms: 神国 -> Divine Kingdom"],
                    "qa_issues": [],
                    "retries": 1,
                    "matched_context": {},
                    "tokens": {"input": 30, "output": 12, "thought": 0},
                    "batch_tokens": {"input": 20, "output": 8, "thought": 0},
                    "translation": "## Chapter 2: B\n\nYang Fan left the Divine Kingdom.",
                }

            gem_args = SimpleNamespace(
                out_json=gem_out_json,
                out_md=gem_out_md,
                chapters=chapters_path,
                bible=bible_path,
                workers=2,
                max_retries=2,
                model=tr.MODEL,
                heal_model=tr.MODEL,
                batch_poll_interval=0.0,
                paragraph_surgery=True,
                fallback_provider="",
                fallback_model=tr.MODEL,
                service_tier="standard",
            )
            gem_results: dict[int, dict] = {}
            err_buf = io.StringIO()
            with (
                contextlib.redirect_stderr(err_buf),
                patch.object(tr, "heal_chapter_from_initial", side_effect=fake_heal_crash_ch1),
            ):
                tr._process_single_batch_chunk(
                    client=fake_gem_client,
                    chunk=chapters_data,
                    batch_num=1,
                    total_batches=1,
                    bible=bible,
                    recap_by_index={},
                    results_by_index=gem_results,
                    args=gem_args,
                    job_meta_path=gem_meta_path,
                )

            self.assertIn("ERROR: Chapter 1 sync healing failed", err_buf.getvalue())
            self.assertEqual(gem_results[1]["qa_status"], "flagged")
            self.assertIn("Yang Fan paused.", gem_results[1]["translation"])
            self.assertTrue(any("Sync healing error (RuntimeError)" in i for i in gem_results[1]["qa_issues"]))
            self.assertEqual(gem_results[2]["qa_status"], "auto_healed")
            self.assertTrue(gem_out_json.is_file())
            self.assertTrue(gem_out_md.is_file())

            # Anthropic batch chunk isolation check
            ant_out_json = tmp_dir / "ant_out.json"
            ant_out_md = tmp_dir / "ant_out.md"
            ant_meta_path = tmp_dir / "ant_batch_job.json"
            ant_entries = [
                SimpleNamespace(
                    custom_id="ch_1",
                    result=SimpleNamespace(
                        type="succeeded",
                        message=SimpleNamespace(
                            stop_reason="end_turn",
                            content=[SimpleNamespace(type="text", text="## Chapter 1: A\n\nYang Fan waited.")],
                            usage=SimpleNamespace(input_tokens=20, output_tokens=8, cache_read_input_tokens=0, cache_creation_input_tokens=0),
                        ),
                    ),
                ),
                SimpleNamespace(
                    custom_id="ch_2",
                    result=SimpleNamespace(
                        type="succeeded",
                        message=SimpleNamespace(
                            stop_reason="end_turn",
                            content=[SimpleNamespace(type="text", text="## Chapter 2: B\n\nYang Fan waited.")],
                            usage=SimpleNamespace(input_tokens=20, output_tokens=8, cache_read_input_tokens=0, cache_creation_input_tokens=0),
                        ),
                    ),
                ),
            ]
            fake_ant_client = SimpleNamespace(
                messages=SimpleNamespace(
                    batches=SimpleNamespace(
                        create=lambda **_kw: SimpleNamespace(id="msgbatch_iso", processing_status="ended"),
                        retrieve=lambda **_kw: SimpleNamespace(id="msgbatch_iso", processing_status="ended"),
                        results=lambda **_kw: iter(ant_entries),
                    )
                )
            )
            ant_args = SimpleNamespace(
                out_json=ant_out_json,
                out_md=ant_out_md,
                chapters=chapters_path,
                bible=bible_path,
                workers=2,
                max_retries=2,
                model="claude-haiku-5-5",
                heal_model="claude-haiku-5-5",
                base_url=None,
                batch_poll_interval=0.0,
                paragraph_surgery=True,
                fallback_provider="",
                fallback_model=tr.MODEL,
            )
            ant_results: dict[int, dict] = {}
            err_ant = io.StringIO()
            with (
                contextlib.redirect_stderr(err_ant),
                patch.object(tr, "heal_chapter_from_initial", side_effect=fake_heal_crash_ch1),
            ):
                tr._process_single_anthropic_batch_chunk(
                    client=fake_ant_client,
                    chunk=chapters_data,
                    batch_num=1,
                    total_batches=1,
                    bible=bible,
                    recap_by_index={},
                    results_by_index=ant_results,
                    args=ant_args,
                    job_meta_path=ant_meta_path,
                )
            self.assertEqual(ant_results[1]["qa_status"], "flagged")
            self.assertIn("Yang Fan waited.", ant_results[1]["translation"])
            self.assertEqual(ant_results[2]["qa_status"], "auto_healed")
            self.assertTrue(ant_out_json.is_file())

    def test_gemini_flex_service_tier_pass1_and_pass2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_out = tmp_dir / "story_bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"

            chapters = [{"index": 1, "title": "Ch1", "text": "杨凡看着神国。", "hanzi_count": 7}]
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")

            # 1. Pass 1 Flex: timeout=600_000, service_tier='flex' in config, 503 retry, 50% cost discount
            p1_http_options = []
            p1_service_tiers = []
            p1_calls = {"n": 0}
            sample_b = _sample_bible().model_copy(
                update={"chapter_recaps": [sb.ChapterRecap(index=1, recap="R1")]}
            )

            def fake_p1_generate(*, model, contents, config):
                p1_service_tiers.append(getattr(config, "service_tier", None))
                p1_calls["n"] += 1
                if p1_calls["n"] == 1:
                    err = RuntimeError("503 service unavailable")
                    err.code = 503
                    raise err
                if config.response_schema is sb.StoryBible:
                    return SimpleNamespace(
                        parsed=sample_b,
                        text="",
                        usage_metadata=SimpleNamespace(
                            prompt_token_count=1_000_000,
                            candidates_token_count=0,
                            thoughts_token_count=0,
                        ),
                    )
                return SimpleNamespace(
                    parsed=sb.StoryBibleLintPatch(
                        drop_lore_zh=[],
                        prune_aliases=[],
                        refine_lore=[],
                        patch_hierarchy_tiers=[],
                    ),
                    text="",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=0,
                        candidates_token_count=0,
                        thoughts_token_count=0,
                    ),
                )

            def fake_p1_client(**kwargs):
                p1_http_options.append(kwargs.get("http_options"))
                return SimpleNamespace(models=SimpleNamespace(generate_content=fake_p1_generate))

            p1_stdout = io.StringIO()
            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(sb.genai, "Client", side_effect=fake_p1_client),
                patch.object(sb.time, "sleep"),
                contextlib.redirect_stdout(p1_stdout),
            ):
                rc_p1 = sb.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--out",
                        str(bible_out),
                        "--no-resume",
                        "--service-tier",
                        "flex",
                    ]
                )
            self.assertEqual(rc_p1, 0)
            self.assertIsNotNone(p1_http_options[0])
            self.assertEqual(p1_http_options[0].timeout, 600_000)
            self.assertTrue(all(t == types.ServiceTier.FLEX for t in p1_service_tiers))
            # 1M input @ $0.75 * 50% Flex = $0.3750 USD
            self.assertIn("Estimated cost: $0.3750 USD (provider=gemini, service_tier=flex)", p1_stdout.getvalue())

            # 2. Pass 2 Flex sync: timeout=600_000, service_tier='flex', 429 retry, 50% cost discount
            p2_http_options = []
            p2_service_tiers = []
            p2_calls = {"n": 0}

            def fake_p2_generate(*, model, contents, config):
                p2_service_tiers.append(getattr(config, "service_tier", None))
                p2_calls["n"] += 1
                if p2_calls["n"] == 1:
                    err = RuntimeError("429 resource exhausted")
                    err.code = 429
                    raise err
                return SimpleNamespace(
                    text="## Chapter 1: Start\n\nYang Fan gazed across the Divine Kingdom peacefully.",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=1_000_000,
                        candidates_token_count=1_000_000,
                        thoughts_token_count=0,
                    ),
                )

            def fake_p2_client(**kwargs):
                p2_http_options.append(kwargs.get("http_options"))
                return SimpleNamespace(models=SimpleNamespace(generate_content=fake_p2_generate))

            tr._thread_local = tr.threading.local()
            p2_stdout = io.StringIO()
            try:
                with (
                    patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                    patch.object(tr.genai, "Client", side_effect=fake_p2_client),
                    patch.object(tr.time, "sleep"),
                    contextlib.redirect_stdout(p2_stdout),
                ):
                    rc_p2 = tr.main(
                        [
                            "--chapters",
                            str(chapters_path),
                            "--bible",
                            str(bible_out),
                            "--out-md",
                            str(out_md),
                            "--out-json",
                            str(out_json),
                            "--no-resume",
                            "--service-tier",
                            "flex",
                        ]
                    )
            finally:
                tr._thread_local = tr.threading.local()

            self.assertEqual(rc_p2, 0)
            self.assertEqual(len(p2_http_options), 1)
            self.assertEqual(p2_http_options[0].timeout, 600_000)
            self.assertEqual(p2_service_tiers, [types.ServiceTier.FLEX, types.ServiceTier.FLEX])
            saved_p2 = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved_p2["metadata"]["service_tier"], "flex")
            # 1M*0.75 + 1M*3.75 = $4.50 * 0.5 = $2.25
            self.assertAlmostEqual(saved_p2["metadata"]["estimated_cost_usd"], 2.25, places=6)
            self.assertIn("service_tier=flex", p2_stdout.getvalue())

            # Cost math: Flex discount applies to sync tokens only, never double-discounts batch_tokens
            mixed_cost = tr._compute_cost_usd(
                [
                    {
                        "tokens": {"input": 2_000_000, "output": 0, "thought": 0},
                        "batch_tokens": {"input": 1_000_000, "output": 0, "thought": 0},
                    }
                ],
                provider="gemini",
                service_tier="flex",
            )
            # 1M batch @ 0.5*0.75 = 0.375 + 1M sync flex @ 0.5*0.75 = 0.375 -> 0.75
            self.assertAlmostEqual(mixed_cost, 0.75, places=6)

            # Non-gemini provider warns cleanly on --service-tier flex
            warn_err = io.StringIO()
            with (
                patch.object(llm, "get_openai_client", return_value=SimpleNamespace()),
                patch.object(
                    llm,
                    "call_openai_prose",
                    return_value=(
                        "## Chapter 1: Start\n\nYang Fan looked at the Divine Kingdom.",
                        {"input": 10, "output": 10, "thought": 0, "cached_input": 0},
                    ),
                ),
                contextlib.redirect_stderr(warn_err),
            ):
                rc_local = tr.main(
                    [
                        "--provider",
                        "local",
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_out),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--no-resume",
                        "--service-tier",
                        "flex",
                    ]
                )
            self.assertEqual(rc_local, 0)
            self.assertIn("WARNING: --service-tier flex is only supported with --provider gemini", warn_err.getvalue())

    def test_epub_retail_metadata_cover_embedding_and_translate_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_json = tmp_dir / "translated.json"
            cover_png = tmp_dir / "cover.png"
            cover_jpg = tmp_dir / "cover.jpg"
            out_epub_png = tmp_dir / "retail_png.epub"
            out_epub_jpg = tmp_dir / "retail_jpg.epub"

            cover_png.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-bytes")
            cover_jpg.write_bytes(b"\xff\xd8\xff\xe0fake-jpg-bytes")
            in_json.write_text(
                json.dumps(
                    {
                        "metadata": {},
                        "chapters": [
                            {
                                "index": 1,
                                "source_title": "第一章",
                                "translation": "## Chapter 1: Dawn\n\nYang Fan looked at the sky.",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            rc_ep = ep.main(
                [
                    "--in-json",
                    str(in_json),
                    "--out",
                    str(out_epub_png),
                    "--title",
                    "Retail Novel",
                    "--author",
                    "Author R",
                    "--cover",
                    str(cover_png),
                    "--description",
                    "A sweeping tale of swords & cultivation <v2.6>.",
                    "--tags",
                    "Xianxia, Progression, Action, xianxia",
                ]
            )
            self.assertEqual(rc_ep, 0)

            with zipfile.ZipFile(out_epub_png, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("OEBPS/images/cover.png", names)
                self.assertEqual(zf.read("OEBPS/images/cover.png"), b"\x89PNG\r\n\x1a\nfake-png-bytes")
                for name in names:
                    if name.endswith((".xml", ".xhtml", ".opf")):
                        ET.fromstring(zf.read(name).decode("utf-8"))
                opf_text = zf.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn('id="cover-image"', opf_text)
                self.assertIn('href="images/cover.png"', opf_text)
                self.assertIn('media-type="image/png"', opf_text)
                self.assertIn('properties="cover-image"', opf_text)
                self.assertIn('<meta name="cover" content="cover-image" />', opf_text)
                self.assertIn(
                    "<dc:description>A sweeping tale of swords &amp; cultivation &lt;v2.6&gt;.</dc:description>",
                    opf_text,
                )
                self.assertIn("<dc:subject>Xianxia</dc:subject>", opf_text)
                self.assertIn("<dc:subject>Progression</dc:subject>", opf_text)
                self.assertIn("<dc:subject>Action</dc:subject>", opf_text)
                self.assertEqual(opf_text.count("<dc:subject>"), 3)

            ep.export_epub(
                in_json=in_json,
                out_epub=out_epub_jpg,
                title="Retail JPG",
                author="Author J",
                cover=cover_jpg,
            )
            with zipfile.ZipFile(out_epub_jpg, "r") as zf_jpg:
                self.assertIn("OEBPS/images/cover.jpg", set(zf_jpg.namelist()))
                opf_jpg = zf_jpg.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn('media-type="image/jpeg"', opf_jpg)

            # 03_translate.py CLI pass-through for --cover / --description / --tags
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated_pass.json"
            out_epub_pass = tmp_dir / "passthrough.epub"
            chapters_path.write_text(
                json.dumps([{"index": 1, "title": "Ch1", "text": "杨凡看着神国。"}]),
                encoding="utf-8",
            )
            bible_path.write_text(json.dumps(_sample_bible().model_dump()), encoding="utf-8")

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(
                    tr,
                    "call_gemini_with_backoff",
                    return_value=(
                        "## Chapter 1: Dawn\n\nYang Fan gazed across the Divine Kingdom.",
                        (20, 15, 0),
                    ),
                ),
            ):
                rc_tr = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--out-epub",
                        str(out_epub_pass),
                        "--title",
                        "Pass Novel",
                        "--author",
                        "Author P",
                        "--cover",
                        str(cover_png),
                        "--description",
                        "Synopsis text.",
                        "--tags",
                        "Fantasy, LitRPG",
                        "--no-resume",
                    ]
                )
            self.assertEqual(rc_tr, 0)
            with zipfile.ZipFile(out_epub_pass, "r") as zf_pass:
                opf_pass = zf_pass.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn("OEBPS/images/cover.png", set(zf_pass.namelist()))
                self.assertIn("<dc:description>Synopsis text.</dc:description>", opf_pass)
                self.assertIn("<dc:subject>Fantasy</dc:subject>", opf_pass)
                self.assertIn("<dc:subject>LitRPG</dc:subject>", opf_pass)


class TestLoreLockV27LiteraryCraftPack(unittest.TestCase):
    def test_subtext_scout_extraction_checkpoint_resume_and_prompt_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            chapters_path = tmp_dir / "chapters.json"
            bible_path = tmp_dir / "bible.json"
            out_md = tmp_dir / "translated.md"
            out_json = tmp_dir / "translated.json"
            scout_ckpt = tmp_dir / "subtext_notes.json"

            chapters = [
                {
                    "index": 1,
                    "title": "第一章 梗王",
                    "text": "杨凡看着神国，嘴里哼着白日依山尽，还顺口玩了个谐音梗。",
                    "hanzi_count": 28,
                },
                {
                    "index": 2,
                    "title": "第二章 平常",
                    "text": "杨凡推开大门走进神国大厅。",
                    "hanzi_count": 13,
                },
            ]
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            bible = _sample_bible().model_dump()
            bible_path.write_text(json.dumps(bible), encoding="utf-8")

            scout_calls: list[str] = []

            def fake_scout_json(
                client,
                *,
                provider,
                model,
                system_instruction,
                prompt,
                schema_cls,
                enable_thinking=False,
            ):
                scout_calls.append(prompt)
                if "Chapter Index: 1\n" in prompt:
                    return (
                        schema_cls(
                            notes=[
                                tr.SubtextNote(
                                    term_zh="谐音梗",
                                    explanation="Homophone pun mocking his rival's surname.",
                                    suggested_en="homophone wordplay",
                                    needs_tl_note=True,
                                    tl_note="A pun playing on the homophone between 'Yan' (salt) and the rival's name.",
                                )
                            ]
                        ),
                        {"input": 30, "output": 20, "thought": 0, "cached_input": 0},
                    )
                return (
                    schema_cls(notes=[]),
                    {"input": 20, "output": 5, "thought": 0, "cached_input": 0},
                )

            with (
                patch.object(llm, "get_openai_client", return_value=SimpleNamespace()),
                patch.object(llm, "call_openai_json", side_effect=fake_scout_json),
            ):
                notes_map = tr.run_subtext_scout_pass(
                    chapters,
                    scout_ckpt,
                    provider="local",
                    workers=1,
                    resume=True,
                )
                self.assertEqual(len(scout_calls), 2)
                self.assertTrue(scout_ckpt.is_file())
                self.assertEqual(len(notes_map[1]), 1)
                self.assertEqual(notes_map[2], [])

                # Resume must skip BOTH Ch 1 and Ch 2 (even though Ch 2 had empty notes [])
                scout_calls.clear()
                resumed_map = tr.run_subtext_scout_pass(
                    chapters,
                    scout_ckpt,
                    provider="local",
                    workers=1,
                    resume=True,
                )
                self.assertEqual(scout_calls, [])
                self.assertEqual(resumed_map, notes_map)

            # Prompt injection: Ch 1 gets SUBTEXT section right after LOCKED LORE TERMS; Ch 2 gets none
            ctx1 = tr.build_chapter_context(chapters[0], bible, {}, scout_notes=notes_map[1])
            p1 = tr.build_translation_prompt(chapters[0], ctx1)
            self.assertIn("=== LOCKED LORE TERMS ===", p1)
            self.assertIn("=== SUBTEXT, PUNS & CULTURAL NOTES (THIS CHAPTER) ===", p1)
            self.assertIn("谐音梗 -> suggested: homophone wordplay", p1)
            self.assertLess(
                p1.index("=== LOCKED LORE TERMS ==="),
                p1.index("=== SUBTEXT, PUNS & CULTURAL NOTES (THIS CHAPTER) ==="),
            )

            ctx2 = tr.build_chapter_context(chapters[1], bible, {}, scout_notes=notes_map[2])
            p2 = tr.build_translation_prompt(chapters[1], ctx2)
            self.assertNotIn("SUBTEXT, PUNS & CULTURAL NOTES", p2)

            # End-to-end CLI with --subtext-scout auto-attaches tl_notes for Ch 1 and leaves Ch 2 clean
            seen_pass2_prompts: list[str] = []

            def fake_pass2(prompt, level, model=tr.MODEL):
                seen_pass2_prompts.append(prompt)
                if "Chapter Index: 1" in prompt:
                    return (
                        "## Chapter 1: Meme King\n\n"
                        "Yang Fan stared at the Divine Kingdom and cracked a homophone wordplay joke calmly.",
                        (30, 18, 0),
                    )
                return (
                    "## Chapter 2: Ordinary\n\n"
                    "Yang Fan pushed open the gate and stepped into the Divine Kingdom hall.",
                    (25, 15, 0),
                )

            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(llm, "get_openai_client", return_value=SimpleNamespace()),
                patch.object(llm, "call_openai_json", side_effect=fake_scout_json),
                patch.object(tr, "call_gemini_with_backoff", side_effect=fake_pass2),
            ):
                rc = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-md",
                        str(out_md),
                        "--out-json",
                        str(out_json),
                        "--subtext-scout",
                        "--scout-provider",
                        "local",
                        "--workers",
                        "1",
                        "--resume",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(len(seen_pass2_prompts), 2)
            saved = json.loads(out_json.read_text(encoding="utf-8"))
            ch1_rec = next(c for c in saved["chapters"] if c["index"] == 1)
            ch2_rec = next(c for c in saved["chapters"] if c["index"] == 2)
            self.assertIn("tl_notes", ch1_rec)
            self.assertEqual(ch1_rec["tl_notes"][0]["anchor_text"], "homophone wordplay")
            self.assertIn("homophone between 'Yan'", ch1_rec["tl_notes"][0]["note"])
            self.assertNotIn("tl_notes", ch2_rec)

    def test_detect_literary_paragraphs_and_surgical_escalation_with_qa_rollback(self) -> None:
        raw_text = (
            "林默挥剑向前，对手退后三步。\n\n"
            "白日依山尽，黄河入海流。\n\n"
            "天生我材必有用，千金散尽还复来。\n\n"
            "台下众人低声议论，他却只是摇了摇头。\n\n"
            "只听戏台上传来一段唱段，声调婉转凄凉。\n\n"
            "老张冷笑一声，说了个关于谐音梗的冷笑话。"
        )
        scout_notes = [
            {
                "term_zh": "谐音梗",
                "explanation": "Pun",
                "suggested_en": "pun",
                "needs_tl_note": False,
                "tl_note": "",
            }
        ]
        flagged = tr.detect_literary_paragraphs(raw_text, scout_notes=scout_notes)
        # Flagged: 5-char couplet (1), 7-char couplet (2), opera/唱段 (4), scout pun (5)
        # Ignored: plain action (0), plain dialogue/reaction (3)
        self.assertEqual(flagged, [1, 2, 4, 5])

        # Surgical escalation sends ONLY flagged paragraphs and splices cleanly when QA passes
        bible = _sample_bible().model_dump()
        ch = {
            "index": 10,
            "title": "第十章 诗剑",
            "text": (
                "杨凡走进神国大殿。\n\n"
                "白日依山尽，黄河入海流。\n\n"
                "众人起身鼓掌离开。"
            ),
            "hanzi_count": 26,
        }
        ctx = tr.build_chapter_context(ch, bible, {})
        base_translation = (
            "## Chapter 10: Poem & Sword\n\n"
            "Yang Fan walked into the grand hall of the Divine Kingdom.\n\n"
            "The white sun rests by the mountain end, the yellow river flows into the sea.\n\n"
            "Everyone stood up, applauded, and walked away."
        )
        base_issues, base_wc, base_ratio = tr.run_qa_checks(
            base_translation,
            ch["hanzi_count"],
            ctx["required_glossary"],
            raw_text=ch["text"],
            raw_title=ch["title"],
        )
        self.assertEqual(base_issues, [])

        seen_esc_calls: list[tuple[str, str, str, str]] = []

        def fake_esc_pass(
            prompt,
            level,
            model=tr.MODEL,
            provider="gemini",
            base_url=None,
            system_instruction=tr.SYSTEM_INSTRUCTION,
        ):
            seen_esc_calls.append((provider, model, system_instruction, prompt))
            return (
                "[PARAGRAPH 2]\n"
                "Beyond the peaks the pale sun sinks from sight;\n"
                "Into the sea the Yellow River sweeps.",
                (60, 28, 0, 0, 0),
            )

        with patch.object(tr, "_call_translation_model", side_effect=fake_esc_pass):
            new_tr, new_issues, _wc, _ratio, meta = tr.escalate_literary_paragraphs(
                ch,
                ctx,
                base_translation,
                base_issues,
                base_wc,
                base_ratio,
                escalation_provider="anthropic",
                escalation_model="claude-sonnet-5-5",
            )
        self.assertEqual(len(seen_esc_calls), 1)
        self.assertEqual(seen_esc_calls[0][0], "anthropic")
        self.assertEqual(seen_esc_calls[0][1], "claude-sonnet-5-5")
        self.assertIn("Preserve meter, rhythm, wordplay, and emotional punch", seen_esc_calls[0][2])
        self.assertIn("[PARAGRAPH 2]", seen_esc_calls[0][3])
        self.assertNotIn("[PARAGRAPH 1]", seen_esc_calls[0][3])
        self.assertNotIn("[PARAGRAPH 3]", seen_esc_calls[0][3])
        self.assertTrue(meta["accepted"])
        self.assertEqual(meta["paragraphs"], [2])
        self.assertEqual(new_issues, [])
        self.assertIn("Beyond the peaks the pale sun sinks from sight", new_tr)
        self.assertIn("Yang Fan walked into the grand hall of the Divine Kingdom.", new_tr)

        # QA rollback guard: if escalation leaks Hanzi, cleanly revert to base_translation!
        def fake_esc_bad(
            prompt,
            level,
            model=tr.MODEL,
            provider="gemini",
            base_url=None,
            system_instruction=tr.SYSTEM_INSTRUCTION,
        ):
            return "[PARAGRAPH 2]\nBeyond the peaks 白日依山尽.", (40, 12, 0, 0, 0)

        with patch.object(tr, "_call_translation_model", side_effect=fake_esc_bad):
            rev_tr, rev_issues, _rwc, _rrat, rev_meta = tr.escalate_literary_paragraphs(
                ch,
                ctx,
                base_translation,
                base_issues,
                base_wc,
                base_ratio,
                escalation_provider="anthropic",
                escalation_model="claude-sonnet-5-5",
            )
        self.assertFalse(rev_meta["accepted"])
        self.assertEqual(rev_tr, base_translation)
        self.assertEqual(rev_issues, base_issues)

    def test_epub3_popup_tl_notes_xhtml_and_xml_validity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_json = tmp_dir / "translated.json"
            out_epub = tmp_dir / "popup_notes.epub"

            payload = {
                "metadata": {},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第一章",
                        "translation": (
                            "## Chapter 1: Wordplay & Irony\n\n"
                            "Yang Fan cracked a homophone wordplay joke in the courtyard.\n\n"
                            "Then he recited an ancient verse [TL: Allusion to Li Bai's 'Bring in the Wine'.] calmly."
                        ),
                        "tl_notes": [
                            {
                                "id": "fn-1",
                                "anchor_text": "homophone wordplay",
                                "note": "Plays on 'Yan' (salt) & the rival's name <pun>.",
                            }
                        ],
                    },
                    {
                        "index": 2,
                        "source_title": "第二章",
                        "translation": "## Chapter 2: Quiet\n\nNo translator notes appear in this chapter.",
                    },
                ],
            }
            in_json.write_text(json.dumps(payload), encoding="utf-8")

            ep.export_epub(
                in_json=in_json,
                out_epub=out_epub,
                title="Craft Novel",
                author="Craft Author",
            )

            with zipfile.ZipFile(out_epub, "r") as zf:
                names = set(zf.namelist())
                for name in names:
                    if name.endswith((".xml", ".xhtml", ".opf")):
                        ET.fromstring(zf.read(name).decode("utf-8"))

                ch1_html = zf.read("OEBPS/chapters/chapter_0001.xhtml").decode("utf-8")
                self.assertIn('xmlns:epub="http://www.idpf.org/2007/ops"', ch1_html)
                self.assertIn('<a epub:type="noteref" href="#fn-2" class="tl-ref">[1]</a>', ch1_html)
                self.assertIn('<a epub:type="noteref" href="#fn-1" class="tl-ref">[2]</a>', ch1_html)
                self.assertIn('<aside epub:type="footnote" id="fn-2" class="tl-note">', ch1_html)
                self.assertIn('<aside epub:type="footnote" id="fn-1" class="tl-note">', ch1_html)
                self.assertIn(
                    "Allusion to Li Bai's 'Bring in the Wine'.",
                    ch1_html,
                )
                self.assertIn(
                    "Plays on 'Yan' (salt) &amp; the rival's name &lt;pun&gt;.",
                    ch1_html,
                )
                self.assertNotIn('<div class="system-box">', ch1_html)

                ch2_html = zf.read("OEBPS/chapters/chapter_0002.xhtml").decode("utf-8")
                self.assertIn('xmlns:epub="http://www.idpf.org/2007/ops"', ch2_html)
                self.assertNotIn('epub:type="footnote"', ch2_html)

                css_text = zf.read("OEBPS/styles/book.css").decode("utf-8")
                self.assertIn("aside.tl-note", css_text)


if __name__ == "__main__":
    unittest.main()
