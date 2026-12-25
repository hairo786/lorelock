"""Comprehensive unit tests for Sprint 3 (v1.5.0):
Spoiler-Safe Story Bible & Dyadic Honorific Continuity, Bilingual EPUB 3,
Ruby/Pinyin/Furigana annotations, and Anki TSV Flashcard Export."""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from google.genai import _transformers as genai_transformers

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _load_src_module(name: str, filename: str):
    path = SRC_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


import bilingual_epub as bi_epub  # noqa: E402
import llm_client  # noqa: E402
from translate import prompts as tr_prompts  # noqa: E402

sb = _load_src_module("lorelock_v150_story_bible", "02_story_bible.py")

TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _make_rich_bible() -> dict:
    """Build a multi-chapter Story Bible with evolution milestones and dyadic relationships."""
    return {
        "world_profile": {
            "genre": "Xianxia",
            "tone": "Atmospheric and mythic",
            "naming_rules": "Keep Pinyin character names; localize sect titles.",
            "discovered_topics": ["realms", "sects", "artifacts"],
        },
        "characters": [
            {
                "zh": "林凡",
                "en": "Lin Fan",
                "aliases": ["小凡"],
                "gender": "male",
                "role": "Outer Sect Disciple",
                "address_notes": "Calls Elder Mo 'Master'",
                "speech_style": "calm, guarded",
                "first_appearance_chapter": 1,
                "pronunciation": "Lín Fán",
                "evolution_notes": [
                    {"chapter": 2, "note": "Awakened Azure Meridian"},
                    {"chapter": 50, "note": "Betrayed by the Heavenly Court and ascended"},
                ],
            },
            {
                "zh": "墨长老",
                "en": "Elder Mo",
                "aliases": ["墨老"],
                "gender": "male",
                "role": "Sect Elder",
                "address_notes": "Addressed as Master by Lin Fan",
                "speech_style": "stern, archaic",
                "first_appearance_chapter": 1,
                "pronunciation": "Mò Zhǎnglǎo",
                "evolution_notes": [
                    {"chapter": 4, "note": "Accepted Lin Fan as personal disciple"},
                ],
            },
            {
                "zh": "魔尊",
                "en": "Demon Sovereign",
                "aliases": ["血魔"],
                "gender": "male",
                "role": "Final Antagonist",
                "address_notes": "Calls mortals insects",
                "speech_style": "imperious, mocking",
                "first_appearance_chapter": 50,
                "pronunciation": "Mó Zūn",
                "evolution_notes": [
                    {"chapter": 50, "note": "Broke the Abyssal Seal"},
                ],
            },
        ],
        "hierarchies": [
            {
                "name": "Cultivation Realms",
                "tiers": [
                    {"order": 1, "zh": "炼气", "en": "Qi Condensation", "first_appearance_chapter": 1},
                    {"order": 2, "zh": "筑基", "en": "Foundation Establishment", "first_appearance_chapter": 5},
                    {"order": 3, "zh": "化神", "en": "Soul Transformation", "first_appearance_chapter": 50},
                ],
            }
        ],
        "lore_entries": [
            {
                "topic": "sects",
                "zh": "青云宗",
                "en": "Azure Cloud Sect",
                "usage_note": "Righteous sword sect on Mount Qingyun",
                "first_appearance_chapter": 1,
                "pronunciation": "Qīngyún Zōng",
            },
            {
                "topic": "artifacts",
                "zh": "灭世鼎",
                "en": "Worldbreaker Cauldron",
                "usage_note": "Forbidden relic unveiled in the finale",
                "first_appearance_chapter": 50,
                "pronunciation": "Mièshì Dǐng",
            },
        ],
        "relationships": [
            {
                "source": "林凡",
                "target": "墨长老",
                "relation": "disciple_to_master",
                "address_form": "Master",
                "register": "deferential, formal",
                "chapter": 1,
            },
            {
                "source": "墨长老",
                "target": "林凡",
                "relation": "master_to_disciple",
                "address_form": "Little Fan",
                "register": "stern, protective",
                "chapter": 1,
            },
            {
                "source": "林凡",
                "target": "墨长老",
                "relation": "estranged_rivals",
                "address_form": "Old Man Mo",
                "register": "cold, bitter",
                "chapter": 50,
            },
            {
                "source": "林凡",
                "target": "魔尊",
                "relation": "nemesis",
                "address_form": "Demon Sovereign",
                "register": "hostile",
                "chapter": 50,
            },
        ],
        "chapter_recaps": [
            {"index": 1, "recap": "Lin Fan arrived at Azure Cloud Sect and met Elder Mo."},
            {"index": 5, "recap": "Lin Fan consolidated his Qi inside the sect courtyard."},
            {"index": 50, "recap": "The Demon Sovereign emerged and shattered the mountain gate."},
        ],
    }


def _assert_all_epub_xml_valid(testcase: unittest.TestCase, epub_path: Path) -> dict[str, str]:
    """Validate EPUB 3 mimetype rule and XML well-formedness of every XML/XHTML/OPF/NCX file."""
    contents: dict[str, str] = {}
    with zipfile.ZipFile(epub_path, "r") as zf:
        infos = zf.infolist()
        testcase.assertGreater(len(infos), 0)
        testcase.assertEqual(infos[0].filename, "mimetype")
        testcase.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
        testcase.assertEqual(zf.read("mimetype"), b"application/epub+zip")

        for info in infos:
            if info.filename.endswith((".xml", ".xhtml", ".opf", ".ncx")):
                raw = zf.read(info.filename).decode("utf-8")
                try:
                    ET.fromstring(raw)
                except ET.ParseError as exc:
                    testcase.fail(f"Invalid XML in {info.filename}: {exc}\n{raw[:1000]}")
                contents[info.filename] = raw
    return contents


class TestStoryBibleSchemaAndDeltaMerge(unittest.TestCase):
    """Verify v1.5.0 schema backward compatibility, strict LLM schemas, gender backfill, and delta merges."""

    def test_backward_compatible_schema_and_llm_schema_generation(self) -> None:
        self.assertIs(sb.CharacterProfile, sb.CharacterEntry)

        legacy_dict = {
            "world_profile": {
                "genre": "Xianxia",
                "tone": "Crisp",
                "naming_rules": "Pinyin",
                "discovered_topics": ["realms"],
            },
            "characters": [
                {
                    "zh": "神秘人",
                    "en": "Mysterious Figure",
                    "aliases": [],
                    "gender": "unknown",
                    "role": "Stranger",
                    "address_notes": "Unknown",
                }
            ],
            "hierarchies": [],
            "lore_entries": [
                {"topic": "realms", "zh": "灵石", "en": "Spirit Stone", "usage_note": "Currency"}
            ],
            "chapter_recaps": [{"index": 1, "recap": "A mysterious figure appeared."}],
        }
        parsed = sb.StoryBible.model_validate(legacy_dict)
        ch = parsed.characters[0]
        self.assertEqual(ch.first_appearance_chapter, 1)
        self.assertEqual(ch.pronunciation, "")
        self.assertEqual(ch.evolution_notes, [])
        self.assertEqual(parsed.lore_entries[0].first_appearance_chapter, 1)
        self.assertEqual(parsed.lore_entries[0].pronunciation, "")
        self.assertEqual(parsed.relationships, [])

        # Strict OpenAI JSON schema & Gemini t_schema must both succeed cleanly
        strict_schema = llm_client.build_strict_json_schema(sb.StoryBible)
        self.assertIn("relationships", strict_schema["properties"])
        self.assertFalse(strict_schema["additionalProperties"])
        gemini_schema = genai_transformers.t_schema(None, sb.StoryBible)
        self.assertIsNotNone(gemini_schema)
        gemini_delta_schema = genai_transformers.t_schema(None, sb.StoryBibleDelta)
        self.assertIsNotNone(gemini_delta_schema)

    def test_merge_delta_gender_backfill_first_appearance_evolution_and_relationships(self) -> None:
        base = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="Xianxia",
                tone="Dramatic",
                naming_rules="Pinyin",
                discovered_topics=["sects"],
            ),
            characters=[
                sb.CharacterEntry(
                    zh="神秘人",
                    en="Shadow Envoy",
                    aliases=[],
                    gender="unknown",
                    role="Masked Messenger",
                    address_notes="Formal",
                    first_appearance_chapter=1,
                ),
                sb.CharacterEntry(
                    zh="林凡",
                    en="Lin Fan",
                    aliases=[],
                    gender="male",
                    role="Protagonist",
                    address_notes="Brother Lin",
                    first_appearance_chapter=1,
                    evolution_notes=[{"chapter": 1, "note": "Entered the sect"}],
                ),
            ],
            hierarchies=[],
            lore_entries=[],
            chapter_recaps=[sb.ChapterRecap(index=1, recap="Ch1 recap")],
            relationships=[
                sb.RelationshipEntry(
                    source="林凡",
                    target="神秘人",
                    relation="acquaintance",
                    address_form="Sir",
                    register="cautious",
                    chapter=1,
                )
            ],
        )

        delta = sb.StoryBibleDelta(
            new_discovered_topics=[],
            new_characters=[
                # Backfills unknown -> female, pronunciation, and merges evolution note
                sb.CharacterEntry(
                    zh="神秘人",
                    en="SHOULD NOT OVERWRITE",
                    aliases=["暗使"],
                    gender="female",
                    role="Princess in Disguise",
                    address_notes="Ignored",
                    pronunciation="Shénmì Rén",
                    evolution_notes=[{"chapter": 50, "note": "Revealed true royal identity"}],
                ),
                # Locked male gender MUST NOT be overwritten to female
                sb.CharacterEntry(
                    zh="林凡",
                    en="WRONG",
                    aliases=[],
                    gender="female",
                    role="Changed",
                    address_notes="Changed",
                    evolution_notes=[
                        {"chapter": 1, "note": "Entered the sect"},  # duplicate
                        {"chapter": 52, "note": "Reached Golden Core"},
                    ],
                ),
                # Brand new character without explicit first_appearance_chapter -> inherits batch start 50
                sb.CharacterEntry(
                    zh="魔尊",
                    en="Demon Sovereign",
                    aliases=[],
                    gender="male",
                    role="Villain",
                    address_notes="Imperious",
                    pronunciation="Mó Zūn",
                ),
                # Brand new character with explicit first_appearance_chapter=53 -> preserves 53
                sb.CharacterEntry(
                    zh="苏瑶",
                    en="Su Yao",
                    aliases=[],
                    gender="female",
                    role="Senior Sister",
                    address_notes="Calls Lin Fan Junior Brother",
                    first_appearance_chapter=53,
                ),
            ],
            character_alias_updates=[],
            new_hierarchies=[],
            new_lore_entries=[
                sb.LoreEntry(
                    topic="sects",
                    zh="天魔宫",
                    en="Heavenly Demon Palace",
                    usage_note="Demon headquarters",
                    pronunciation="Tiānmó Gōng",
                ),
            ],
            chapter_recaps=[
                sb.ChapterRecap(index=50, recap="Ch50 recap"),
                sb.ChapterRecap(index=53, recap="Ch53 recap"),
            ],
            relationships=[
                # Same (source, target) with richer address_form & register -> enriches existing!
                sb.RelationshipEntry(
                    source="林凡",
                    target="神秘人",
                    relation="ally",
                    address_form="Your Highness, Envoy of Shadows",
                    register="respectful yet wary",
                    chapter=50,
                ),
                # Reverse direction is a distinct dyadic edge
                sb.RelationshipEntry(
                    source="神秘人",
                    target="林凡",
                    relation="patron",
                    address_form="Young Hero Lin",
                    register="composed, gracious",
                    chapter=50,
                ),
            ],
        )

        merged = sb.merge_story_bible_delta(base, delta)

        by_zh = {c.zh: c for c in merged.characters}
        # Gender backfilled cleanly from unknown -> female; locked en preserved
        self.assertEqual(by_zh["神秘人"].en, "Shadow Envoy")
        self.assertEqual(by_zh["神秘人"].gender, "female")
        self.assertEqual(by_zh["神秘人"].pronunciation, "Shénmì Rén")
        self.assertEqual(
            by_zh["神秘人"].evolution_notes,
            [{"chapter": 50, "note": "Revealed true royal identity"}],
        )

        # Known male gender never overwritten; evolution notes merged & deduplicated
        self.assertEqual(by_zh["林凡"].gender, "male")
        self.assertEqual(
            by_zh["林凡"].evolution_notes,
            [
                {"chapter": 1, "note": "Entered the sect"},
                {"chapter": 52, "note": "Reached Golden Core"},
            ],
        )

        # First appearance populated from earliest batch chapter (50), or preserved (53)
        self.assertEqual(by_zh["魔尊"].first_appearance_chapter, 50)
        self.assertEqual(by_zh["苏瑶"].first_appearance_chapter, 53)
        self.assertEqual(merged.lore_entries[0].first_appearance_chapter, 50)
        self.assertEqual(merged.lore_entries[0].pronunciation, "Tiānmó Gōng")

        # Chapter-versioned relationships preserve Ch 1 state alongside Ch 50 evolution & reverse edge
        self.assertEqual(len(merged.relationships), 3)
        by_key = {(r.source, r.target, r.chapter): r for r in merged.relationships}
        self.assertIn(("林凡", "神秘人", 1), by_key)
        fwd50 = by_key[("林凡", "神秘人", 50)]
        self.assertEqual(fwd50.address_form, "Your Highness, Envoy of Shadows")
        self.assertEqual(fwd50.register, "respectful yet wary")
        rev = by_key[("神秘人", "林凡", 50)]
        self.assertEqual(rev.address_form, "Young Hero Lin")
        self.assertEqual(rev.chapter, 50)


class TestSpoilerSafeTooltipsAndGraph(unittest.TestCase):
    """Verify zero-spoiler tooltip filtering and character relationship graph + timeline."""

    def test_spoiler_safe_tooltips_hides_future_characters_lore_tiers_notes_and_rels(self) -> None:
        bible = _make_rich_bible()

        # Chapter 5: MUST hide Ch 50 Demon Sovereign, Ch 50 artifact, Ch 50 tier, Ch 50 evolution & rels!
        tt_ch5 = sb.build_spoiler_safe_tooltips(bible, 5)
        self.assertEqual(tt_ch5["chapter"], 5)
        terms_ch5 = {item["term"]: item for item in tt_ch5["terms"]}

        self.assertIn("Lin Fan", terms_ch5)
        self.assertIn("Elder Mo", terms_ch5)
        self.assertIn("Azure Cloud Sect", terms_ch5)
        self.assertIn("Qi Condensation", terms_ch5)
        self.assertIn("Foundation Establishment", terms_ch5)

        # Future Ch 50 items strictly hidden
        self.assertNotIn("Demon Sovereign", terms_ch5)
        self.assertNotIn("Worldbreaker Cauldron", terms_ch5)
        self.assertNotIn("Soul Transformation", terms_ch5)

        # Lin Fan at Ch 5: only Ch 2 evolution note, NEVER Ch 50 betrayal!
        lin5 = terms_ch5["Lin Fan"]
        self.assertEqual(lin5["source"], "林凡")
        self.assertEqual(lin5["category"], "character")
        self.assertEqual(lin5["pronunciation"], "Lín Fán")
        self.assertEqual(lin5["gender"], "male")
        self.assertEqual(lin5["speech_style"], "calm, guarded")
        self.assertEqual(lin5["first_appearance_chapter"], 1)
        self.assertEqual(lin5["aliases"], ["小凡"])
        self.assertEqual(lin5["evolution"], [{"chapter": 2, "note": "Awakened Azure Meridian"}])
        # Only Ch 1 relationships visible; Ch 50 rival and Demon Sovereign rel hidden
        self.assertEqual(len(lin5["relationships"]), 2)
        self.assertTrue(all(r["chapter"] <= 5 for r in lin5["relationships"]))
        self.assertFalse(any("魔尊" in (r["source"], r["target"]) for r in lin5["relationships"]))
        self.assertFalse(any(r["relation"] == "estranged_rivals" for r in lin5["relationships"]))

        # Chapter 50: everything up to Ch 50 now visible, with Ch 50 relationship superseding Ch 1 on same pair!
        tt_ch50 = sb.build_spoiler_safe_tooltips(bible, 50)
        terms_ch50 = {item["term"]: item for item in tt_ch50["terms"]}
        self.assertIn("Demon Sovereign", terms_ch50)
        self.assertIn("Worldbreaker Cauldron", terms_ch50)
        self.assertIn("Soul Transformation", terms_ch50)
        self.assertEqual(len(terms_ch50["Lin Fan"]["evolution"]), 2)
        self.assertEqual(len(terms_ch50["Lin Fan"]["relationships"]), 3)
        self.assertTrue(
            any(r["relation"] == "estranged_rivals" for r in terms_ch50["Lin Fan"]["relationships"])
        )

    def test_spoiler_safe_tooltips_infers_first_appearance_from_chapters_for_legacy_bible(self) -> None:
        legacy_bible = {
            "world_profile": {"genre": "Xianxia", "tone": "Epic", "naming_rules": "Pinyin", "discovered_topics": []},
            "characters": [
                {"zh": "林凡", "en": "Lin Fan", "aliases": [], "gender": "male", "role": "Hero", "address_notes": ""},
                {"zh": "魔尊", "en": "Demon Sovereign", "aliases": [], "gender": "male", "role": "Boss", "address_notes": ""},
            ],
            "hierarchies": [],
            "lore_entries": [],
            "chapter_recaps": [],
        }
        chapters = [
            {"index": 1, "title": "第一章", "text": "林凡踏入山门。"},
            {"index": 50, "title": "第五十章", "text": "魔尊从深渊苏醒。"},
        ]
        tt5 = sb.build_spoiler_safe_tooltips(legacy_bible, 5, chapters=chapters)
        names5 = {t["term"] for t in tt5["terms"]}
        self.assertIn("Lin Fan", names5)
        self.assertNotIn("Demon Sovereign", names5)

        tt50 = sb.build_spoiler_safe_tooltips(legacy_bible, 50, chapters=chapters)
        names50 = {t["term"] for t in tt50["terms"]}
        self.assertIn("Demon Sovereign", names50)

    def test_build_relationship_graph_explicit_and_timeline(self) -> None:
        bible = _make_rich_bible()
        graph = sb.build_relationship_graph(bible)

        self.assertEqual(len(graph["nodes"]), 3)
        node_ids = {n["id"] for n in graph["nodes"]}
        self.assertEqual(node_ids, {"林凡", "墨长老", "魔尊"})
        lin_node = next(n for n in graph["nodes"] if n["id"] == "林凡")
        self.assertEqual(lin_node["label"], "Lin Fan")
        self.assertEqual(lin_node["pronunciation"], "Lín Fán")
        self.assertEqual(lin_node["first_appearance_chapter"], 1)

        self.assertEqual(len(graph["edges"]), 4)
        for edge in graph["edges"]:
            self.assertIn(edge["source"], node_ids)
            self.assertIn(edge["target"], node_ids)

        # Timeline sorted across recaps (1, 5, 50) + evolution chapters (2, 4, 50)
        timeline_chapters = [item["chapter"] for item in graph["timeline"]]
        self.assertEqual(timeline_chapters, [1, 2, 4, 5, 50])
        ch2 = next(item for item in graph["timeline"] if item["chapter"] == 2)
        self.assertEqual(ch2["recap"], "")
        self.assertEqual(len(ch2["milestones"]), 1)
        self.assertEqual(ch2["milestones"][0]["character"], "Lin Fan")
        ch50 = next(item for item in graph["timeline"] if item["chapter"] == 50)
        self.assertIn("Demon Sovereign", ch50["recap"])
        self.assertEqual(len(ch50["milestones"]), 2)

    def test_build_relationship_graph_fallback_from_address_notes(self) -> None:
        legacy_bible = {
            "world_profile": {"genre": "Xianxia", "tone": "Epic", "naming_rules": "Pinyin", "discovered_topics": []},
            "characters": [
                {
                    "zh": "林凡",
                    "en": "Lin Fan",
                    "aliases": [],
                    "gender": "male",
                    "role": "Disciple",
                    "address_notes": "Calls Elder Mo 'Master'; addressed as 'Junior Brother' by Su Yao",
                    "speech_style": "respectful",
                },
                {
                    "zh": "墨长老",
                    "en": "Elder Mo",
                    "aliases": [],
                    "gender": "male",
                    "role": "Sect Elder",
                    "address_notes": "Addressed as Master by disciples",
                    "speech_style": "formal",
                },
                {
                    "zh": "苏瑶",
                    "en": "Su Yao",
                    "aliases": [],
                    "gender": "female",
                    "role": "Senior Sister",
                    "address_notes": "Calls Lin Fan 'Little Fan'",
                    "speech_style": "playful",
                },
            ],
            "hierarchies": [],
            "lore_entries": [],
            "chapter_recaps": [{"index": 1, "recap": "Training began."}],
        }
        graph = sb.build_relationship_graph(legacy_bible)
        self.assertEqual(len(graph["nodes"]), 3)
        self.assertGreaterEqual(len(graph["edges"]), 2)
        edge_pairs = {(e["source"], e["target"]): e for e in graph["edges"]}
        self.assertIn(("林凡", "墨长老"), edge_pairs)
        self.assertEqual(edge_pairs[("林凡", "墨长老")]["address_form"], "Master")
        self.assertIn(("苏瑶", "林凡"), edge_pairs)
        self.assertEqual(edge_pairs[("苏瑶", "林凡")]["address_form"], "Junior Brother")


class TestDyadicPromptInjection(unittest.TestCase):
    """Verify dyadic relationship matching & prompt injection in src/translate/prompts.py."""

    def test_matches_both_speakers_via_zh_en_or_alias_and_avoids_bloat_when_unmatched(self) -> None:
        bible = _make_rich_bible()

        # Chapter mentions Lin Fan ONLY via alias 小凡 + Elder Mo via canonical 墨长老
        ch_both = {
            "index": 2,
            "title": "第二章 拜师",
            "text": "小凡恭敬地向墨长老行了一礼，踏入青云宗。",
        }
        matched = tr_prompts.match_bible_entries(f"{ch_both['title']}\n{ch_both['text']}", bible)
        # Should match林凡->墨长老 (ch1), 墨长老->林凡 (ch1), 林凡->墨长老 (ch50), NOT 林凡->魔尊!
        rel_pairs = {(r["source"], r["target"], r["relation"]) for r in matched["matched_relationships"]}
        self.assertIn(("林凡", "墨长老", "disciple_to_master"), rel_pairs)
        self.assertIn(("墨长老", "林凡", "master_to_disciple"), rel_pairs)
        self.assertNotIn(("林凡", "魔尊", "nemesis"), rel_pairs)

        ctx = tr_prompts.build_chapter_context(ch_both, bible, {1: "Previous recap."})
        prompt = tr_prompts.build_translation_prompt(ch_both, ctx)
        self.assertIn(
            "CHARACTER RELATIONSHIPS & SPEECH REGISTERS (enforce speaker -> addressee forms of address):",
            prompt,
        )
        self.assertIn("address_form: Master", prompt)
        self.assertIn("register: deferential, formal", prompt)
        self.assertIn("address_form: Little Fan", prompt)
        self.assertNotIn("Demon Sovereign", prompt)

        # Ordering stays cache-friendly
        self.assertLess(
            prompt.index("=== LOCKED CHARACTERS"),
            prompt.index("CHARACTER RELATIONSHIPS & SPEECH REGISTERS"),
        )
        self.assertLess(
            prompt.index("CHARACTER RELATIONSHIPS & SPEECH REGISTERS"),
            prompt.index("=== LOCKED LORE TERMS ==="),
        )

        # When only ONE character appears, zero relationship section bloat!
        ch_solo = {
            "index": 3,
            "title": "第三章 独行",
            "text": "林凡独自在青云宗后山打坐。",
        }
        ctx_solo = tr_prompts.build_chapter_context(ch_solo, bible, {2: "Recap 2."})
        self.assertEqual(ctx_solo["matched_relationships"], [])
        prompt_solo = tr_prompts.build_translation_prompt(ch_solo, ctx_solo)
        self.assertNotIn("CHARACTER RELATIONSHIPS & SPEECH REGISTERS", prompt_solo)


class TestRubyAnnotation(unittest.TestCase):
    """Verify Ruby/Pinyin/Furigana conversion and strict XML well-formedness."""

    def test_preserves_existing_ruby_and_converts_aozora_narou_furigana(self) -> None:
        raw = (
            "これは<ruby>漢字<rt>かんじ</rt></ruby>と"
            "剣聖《けんせい》と｜魔法剣《マジックソード》と"
            "冒険(ぼうけん)と騎士（きし）です & <test>."
        )
        out = bi_epub.annotate_ruby_html(raw, source_lang="ja")
        self.assertIn("<ruby>漢字<rt>かんじ</rt></ruby>", out)
        self.assertIn("<ruby>剣聖<rt>けんせい</rt></ruby>", out)
        self.assertIn("<ruby>魔法剣<rt>マジックソード</rt></ruby>", out)
        self.assertIn("<ruby>冒険<rt>ぼうけん</rt></ruby>", out)
        self.assertIn("<ruby>騎士<rt>きし</rt></ruby>", out)
        self.assertIn("&amp; &lt;test&gt;.", out)
        # Strictly valid XML
        ET.fromstring(f"<div>{out}</div>")

    def test_chinese_pinyin_story_bible_and_book_title_safety(self) -> None:
        bible = _make_rich_bible()
        raw = "林凡吸收灵气，运转气海，翻开《九阳神功》 & <剑>。\x00"
        out = bi_epub.annotate_ruby_html(raw, source_lang="zh", bible=bible)
        self.assertIn("<ruby>林凡<rt>Lín Fán</rt></ruby>", out)
        self.assertIn("<ruby>灵气<rt>líng qì</rt></ruby>", out)
        self.assertIn("<ruby>气海<rt>qì hǎi</rt></ruby>", out)
        # Book title brackets preserved (NOT turned into ruby reading!)
        self.assertIn("《", out)
        self.assertIn("》", out)
        self.assertNotIn("<rt>九阳神功</rt>", out)
        self.assertIn("&amp; &lt;<ruby>剑<rt>jiàn</rt></ruby>&gt;", out)
        self.assertNotIn("\x00", out)
        ET.fromstring(f"<div>{out}</div>")

        # Single char cultivation Pinyin example from spec
        single_out = bi_epub.annotate_ruby_html("气", source_lang="zh")
        self.assertEqual(single_out, "<ruby>气<rt>qì</rt></ruby>")

        # Aozora kana ruby works even when called with default source_lang="zh"
        aozora_default = bi_epub.annotate_ruby_html("漢字《かんじ》")
        self.assertEqual(aozora_default, "<ruby>漢字<rt>かんじ</rt></ruby>")


class TestBilingualEpub3AndAnkiExport(unittest.TestCase):
    """Verify Bilingual EPUB 3 export (interleaved, reveal, tooltips, RTL, cover) and Anki TSV."""

    def _create_sample_book_dir(self, root: Path, *, target_lang: str = "en") -> Path:
        book_dir = root / "azure_cloud"
        book_dir.mkdir(parents=True, exist_ok=True)
        bible = _make_rich_bible()
        (book_dir / "story_bible.json").write_text(
            json.dumps(bible, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        chapters = [
            {
                "index": 5,
                "title": "第五章 灵气初现",
                "text": "林凡吸收灵气，拜见墨长老。\n\n青云宗上空风云变幻，林凡再次拔剑。",
            },
            {
                "index": 50,
                "title": "第五十章 魔尊降临",
                "text": "魔尊手持灭世鼎，林凡与墨长老反目。",
            },
        ]
        (book_dir / "chapters.json").write_text(
            json.dumps(chapters, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        translated = {
            "metadata": {"source_lang": "zh", "target_lang": target_lang},
            "chapters": [
                {
                    "index": 5,
                    "source_title": "第五章 灵气初现",
                    "translation": (
                        "## Chapter 5: First Glimpse of Spirit Qi\n\n"
                        "Lin Fan absorbed spirit qi and bowed to Elder Mo.\n\n"
                        "Clouds churned above Azure Cloud Sect as Lin Fan drew his sword again."
                    ),
                },
                {
                    "index": 50,
                    "source_title": "第五十章 魔尊降临",
                    "translation": (
                        "## Chapter 50: Descent of the Demon Sovereign\n\n"
                        "The Demon Sovereign raised the Worldbreaker Cauldron while Lin Fan faced Elder Mo."
                    ),
                },
            ],
        }
        (book_dir / "translated.json").write_text(
            json.dumps(translated, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return book_dir

    def test_interleaved_mode_ruby_tooltips_spoiler_safety_and_cover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = self._create_sample_book_dir(root)
            cover_path = root / "cover.png"
            cover_path.write_bytes(TINY_PNG_BYTES)
            out_epub = root / "out" / "azure_bilingual.epub"

            summary = bi_epub.export_bilingual_epub(
                book_dir,
                out_epub,
                title="Azure Cloud Chronicles",
                author="Daoist Writer",
                mode="interleaved",
                include_ruby=True,
                include_tooltips=True,
                cover_path=cover_path,
            )
            self.assertTrue(out_epub.is_file())
            self.assertEqual(summary["mode"], "interleaved")
            self.assertEqual(summary["chapter_count"], 2)
            self.assertTrue(summary["has_cover"])
            self.assertGreaterEqual(summary["tooltip_count"], 5)

            xml_files = _assert_all_epub_xml_valid(self, out_epub)
            self.assertIn("META-INF/container.xml", xml_files)
            self.assertIn("OEBPS/content.opf", xml_files)
            self.assertIn("OEBPS/nav.xhtml", xml_files)
            self.assertIn("OEBPS/toc.ncx", xml_files)
            self.assertIn("OEBPS/cover.xhtml", xml_files)
            self.assertIn('epub:type="landmarks"', xml_files["OEBPS/nav.xhtml"])

            ch5_xhtml = xml_files["OEBPS/chapters/chapter_0005.xhtml"]
            ch50_xhtml = xml_files["OEBPS/chapters/chapter_0050.xhtml"]

            # Interleaved structure & Ruby Pinyin present
            self.assertIn('class="bi-orig"', ch5_xhtml)
            self.assertIn('class="bi-trans"', ch5_xhtml)
            self.assertNotIn("<details", ch5_xhtml)
            self.assertIn("<ruby>林凡<rt>Lín Fán</rt></ruby>", ch5_xhtml)
            self.assertIn("<ruby>灵气<rt>líng qì</rt></ruby>", ch5_xhtml)

            # Spoiler-safe tooltips in Chapter 5:
            # 1) Lin Fan linked ONLY ONCE (first occurrence in paragraph 1, NOT paragraph 2!)
            self.assertEqual(ch5_xhtml.count(">Lin Fan</a>"), 1)
            self.assertIn('epub:type="noteref"', ch5_xhtml)
            self.assertIn('href="#lore-5-', ch5_xhtml)
            self.assertIn('<aside epub:type="footnote" id="lore-5-', ch5_xhtml)
            # 2) Ch 2 evolution note present, Ch 50 betrayal & Demon Sovereign strictly ABSENT!
            self.assertIn("Awakened Azure Meridian", ch5_xhtml)
            self.assertNotIn("Betrayed by the Heavenly Court", ch5_xhtml)
            self.assertNotIn("Demon Sovereign", ch5_xhtml)
            self.assertNotIn("Worldbreaker Cauldron", ch5_xhtml)

            # Chapter 50: future items now revealed!
            self.assertIn("Demon Sovereign", ch50_xhtml)
            self.assertIn("Worldbreaker Cauldron", ch50_xhtml)
            self.assertIn("Betrayed by the Heavenly Court", ch50_xhtml)

    def test_reveal_mode_no_ruby_no_tooltips_and_rtl_languages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = self._create_sample_book_dir(root)

            # Reveal mode without ruby/tooltips
            out_reveal = root / "reveal.epub"
            summary = bi_epub.export_bilingual_epub(
                book_dir,
                out_reveal,
                title="Reveal Edition",
                mode="reveal",
                include_ruby=False,
                include_tooltips=False,
            )
            self.assertEqual(summary["mode"], "reveal")
            self.assertEqual(summary["tooltip_count"], 0)
            xml_files = _assert_all_epub_xml_valid(self, out_reveal)
            ch5 = xml_files["OEBPS/chapters/chapter_0005.xhtml"]
            self.assertIn('<details class="bi-orig-toggle">', ch5)
            self.assertIn("<summary>Original</summary>", ch5)
            self.assertNotIn("<ruby>", ch5)
            self.assertNotIn('class="lore-ref"', ch5)

            # RTL target languages: Arabic, Hebrew, Persian, Urdu
            for rtl_code in ("ar", "he", "fa", "ur"):
                with self.subTest(target_lang=rtl_code):
                    out_rtl = root / f"rtl_{rtl_code}.epub"
                    res = bi_epub.export_bilingual_epub(
                        book_dir,
                        out_rtl,
                        title=f"RTL {rtl_code}",
                        target_lang=rtl_code,
                        mode="interleaved",
                    )
                    self.assertTrue(res["rtl"])
                    rtl_xml = _assert_all_epub_xml_valid(self, out_rtl)
                    self.assertIn(
                        'page-progression-direction="rtl"',
                        rtl_xml["OEBPS/content.opf"],
                    )
                    self.assertIn(
                        'dir="rtl"',
                        rtl_xml["OEBPS/chapters/chapter_0005.xhtml"],
                    )

            with self.assertRaises(ValueError):
                bi_epub.export_bilingual_epub(book_dir, root / "bad.epub", mode="sidebyside")

    def test_export_anki_tsv_formatting_headers_library_state_and_escaping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = self._create_sample_book_dir(root)

            library_state = {
                "books": {
                    "azure_cloud": {
                        "highlights": [
                            {
                                "id": "hl-1",
                                "chapter_index": 5,
                                "text": "灵气\t初现\n风云变幻",
                                "note": "Key cultivation\tmoment\r\nfor Lin Fan",
                            }
                        ],
                        "bookmarks": [
                            {
                                "id": "bm-1",
                                "chapter_index": 50,
                                "label": "Final\tBattle",
                                "note": "Demon Sovereign\nappears here",
                            }
                        ],
                    }
                }
            }

            tsv = bi_epub.export_anki_tsv(
                book_dir,
                book_title="Azure Cloud\tChronicles",
                library_state=library_state,
            )
            lines = tsv.strip().split("\n")
            self.assertEqual(lines[0], "#separator:tab")
            self.assertEqual(lines[1], "#html:false")
            self.assertEqual(lines[2], "#columns:Front\tBack\tReading\tContext\tTags")
            self.assertEqual(lines[3], "#tags column:5")

            data_rows = lines[4:]
            # 3 characters + 2 lore + 3 hierarchy tiers + 1 highlight + 1 bookmark = 10 rows
            self.assertEqual(len(data_rows), 10)
            for row in data_rows:
                cols = row.split("\t")
                self.assertEqual(len(cols), 5, f"Expected 5 tab-separated columns in row: {row!r}")
                self.assertNotIn("\r", row)

            # Spot-check character, lore, highlight, and bookmark rows
            by_front = {row.split("\t")[0]: row.split("\t") for row in data_rows}
            self.assertIn("林凡", by_front)
            self.assertIn("Lin Fan", by_front["林凡"][1])
            self.assertEqual(by_front["林凡"][2], "Lín Fán")
            self.assertEqual(by_front["林凡"][4], "lorelock::azure_cloud character")

            self.assertIn("青云宗", by_front)
            self.assertIn("Azure Cloud Sect", by_front["青云宗"][1])
            self.assertEqual(by_front["青云宗"][2], "Qīngyún Zōng")
            self.assertIn("lorelock::azure_cloud lore", by_front["青云宗"][4])

            # Highlight with embedded tabs/newlines was cleanly flattened
            self.assertIn("灵气 初现 风云变幻", by_front)
            self.assertEqual(by_front["灵气 初现 风云变幻"][1], "Key cultivation moment for Lin Fan")
            self.assertIn("lorelock::azure_cloud highlight", by_front["灵气 初现 风云变幻"][4])

            # Bookmark with embedded tabs/newlines was cleanly flattened
            self.assertIn("Final Battle", by_front)
            self.assertEqual(by_front["Final Battle"][1], "Demon Sovereign appears here")
            self.assertEqual(by_front["Final Battle"][4], "lorelock::azure_cloud bookmark")


if __name__ == "__main__":
    unittest.main()
