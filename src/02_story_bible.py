"""Pass 1 Story Bible extraction CLI for Chinese-to-English web novel localization."""

import argparse
import json
import os
import random
import re
import sys
import time
import warnings
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Literal

try:
    from typing_extensions import TypedDict
except ImportError:  # pragma: no cover
    from typing import TypedDict

from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import app_paths
import glossary_packs
import lang_profiles
import llm_client
import secret_store

MODEL = "gemini-3.8-flash"
MAX_DISCOVERED_TOPICS = 20
FLEX_HTTP_TIMEOUT_MS = 600_000
MAX_API_BACKOFF_ATTEMPTS = 5
GEMINI_INPUT_COST_PER_M = 0.75
GEMINI_OUTPUT_COST_PER_M = 3.75
FLEX_DISCOUNT = 0.5
BARE_ASCII_ALNUM_RE = re.compile(r"^[A-Za-z0-9]+$")
_ASCII_ALIAS_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "him",
        "her",
        "his",
        "she",
        "you",
        "your",
        "are",
        "was",
        "were",
        "not",
        "but",
        "this",
        "that",
        "with",
        "from",
        "they",
        "them",
        "their",
        "have",
        "has",
        "had",
        "will",
        "would",
        "could",
        "should",
        "all",
        "one",
        "two",
        "out",
        "who",
        "what",
        "when",
        "where",
        "why",
        "how",
        "can",
        "did",
        "does",
        "its",
        "our",
        "into",
        "over",
        "then",
        "than",
        "also",
        "just",
        "very",
        "here",
        "there",
    }
)
ZH_SPLIT_RE = re.compile(r"[/／、]")
CHARACTER_HIGH_RISK_TITLE_RE = re.compile(
    r"\b(?:princess|prince|lord|lady|consort|duke|duchess|marquis|earl|count|"
    r"emperor|empress|general|master|elder|king|queen|madam|madame|concubine|"
    r"sister|brother)\b",
    re.IGNORECASE,
)
THINKING_LEVEL_MAP = {
    "LOW": types.ThinkingLevel.LOW,
    "MEDIUM": types.ThinkingLevel.MEDIUM,
    "HIGH": types.ThinkingLevel.HIGH,
}

SYSTEM_INSTRUCTION = """You are a senior Chinese-to-English web novel localization editor.

Read the provided Chinese novel chapters carefully and build a genre-agnostic, localization-ready Story Bible:

First, identify this specific novel's:
- genre
- tone (narrative voice, pacing, register)
- naming_rules (how names, titles, terms, and idioms should be rendered consistently in English)
- discovered_topics (define 8–15 broad, reusable worldbuilding topics/pillars actually present in this text—e.g., gods, factions, realms, abilities, artifacts, currencies, system_ui, locations—rather than hyper-specific one-off categories)

Then extract:
1) characters: recurring named characters with their Chinese name (zh), chosen English name (en), Chinese aliases/nicknames (aliases), gender ("male", "female", "neutral", or "unknown"), role, speech_style (a concise 2-4 word voice tag like "aloof, formal" or "brash, uses slang"), forms of address / honorific guidance (address_notes), first_appearance_chapter (integer chapter index where first introduced), pronunciation (short phonetic hint for tricky proper nouns, or ""), and evolution_notes (list of {chapter, note} objects for notable character progression milestones).
2) hierarchies: any ordered progression, power, or ranking ladders (lowest to highest, 1-based order).
3) lore_entries: recurring proper nouns, institutions, abilities, items, currencies, system prompts, or concepts tagged under discovered_topics with a brief usage_note, first_appearance_chapter (integer chapter index where first introduced), and pronunciation (short phonetic hint for tricky proper nouns, or "").
4) relationships: directional character pairs with source, target, relation, address_form (how source addresses target), register (tone/politeness), and chapter (integer chapter index where established).
5) chapter_recaps: a concise 2-sentence English recap for EVERY chapter index provided in the input, focusing on who is present and the exact ending state.

Glossary quality rules:
- Explicitly DO NOT lock generic everyday single-concept nouns or verbs (e.g., `资源`, `演化`, `力量`, `世界`) in lore_entries unless they appear as a specific proper-noun skill, talent, or system phrase (e.g., `资源天赋`, `SSS级天赋演化`).

Critical consistency rules:
- Every distinct Chinese term across hierarchies and lore_entries MUST receive a distinct English translation (case-insensitive). Never reuse the exact same English term for two different Chinese terms.
- Do not skip any chapter index in chapter_recaps.
"""

DELTA_SYSTEM_INSTRUCTION = """You are a senior Chinese-to-English web novel localization editor extending an existing Story Bible for the next batch of chapters.

You will be given:
(a) The locked Story Bible context:
    - world_profile (including existing discovered_topics)
    - FULL profiles for locked characters appearing in this batch, plus a compact `zh=en` ignore list for all other already-locked characters
    - existing hierarchies (names and tiers)
    - compact `zh=en` ignore lists for already-locked lore_entries (entries appearing in this batch listed first)
(b) The last 3 chapter_recaps for narrative continuity.
(c) The new Chinese novel chapters for the current batch.

Rules for extending the Story Bible:
1. NEVER rename, overwrite, or alter any already-locked entry in world_profile, characters, hierarchies, or lore_entries. Keep all existing `zh -> en` mappings untouched.
2. Reuse existing `world_profile.discovered_topics` for new lore entries whenever possible; ONLY add to `new_discovered_topics` if a genuinely distinct major worldbuilding system appears (hard cap of 20 topics total).
3. Return ONLY newly introduced items discovered in the current batch:
   - new_discovered_topics: only genuinely distinct major worldbuilding topics not already covered by world_profile.discovered_topics.
   - new_characters: newly introduced recurring named characters whose `zh` is not already in characters (include `speech_style` 2-4 word voice tag, `first_appearance_chapter`, optional `pronunciation` hint for tricky proper nouns, and `evolution_notes` as `[{chapter, note}]` for notable progression milestones; you may also include an already-locked character's exact `zh` solely to append new `evolution_notes` or backfill unknown gender/pronunciation without renaming).
   - character_alias_updates: newly discovered Chinese aliases/nicknames for already-locked characters, keyed by the character's exact locked `zh`.
   - new_hierarchies: brand-new hierarchy ladders OR existing ladder names containing ONLY newly discovered tiers not already locked.
   - new_lore_entries: newly introduced recurring proper nouns, institutions, abilities, items, currencies, or system terms not already in lore_entries (include `first_appearance_chapter` and optional `pronunciation` hint for tricky proper nouns).
   - relationships: newly established or changed directional character pairs (`source`, `target`, `relation`, `address_form`, `register`, `chapter`).
   - chapter_recaps: a concise 2-sentence English recap for EVERY chapter index in the current batch.
4. Glossary quality rule: Explicitly DO NOT lock generic everyday single-concept nouns or verbs (e.g., `资源`, `演化`, `力量`, `世界`) in new_lore_entries unless they appear as a specific proper-noun skill, talent, or system phrase (e.g., `资源天赋`, `SSS级天赋演化`).
5. Critical consistency rule: Every newly added Chinese term across new_hierarchies and new_lore_entries MUST receive a distinct English translation (case-insensitive) that does not collide with any already-locked English term or other new term.
6. Do not skip any chapter index from the current batch in chapter_recaps.
"""

COLLISION_INSTRUCTION = """You are a senior Chinese-to-English web novel localization editor resolving terminology collisions.

You may receive three types of collisions:
1. Distinct Chinese terms sharing the same case-insensitive English translation across hierarchies and lore_entries -> assign a distinct, natural, lore-accurate `new_en` to the colliding term(s).
2. The exact same Chinese term mapped to conflicting English translations across characters, hierarchies, and lore_entries -> unify them onto a single canonical `new_en` (with `section="all"`).
3. Distinct Chinese characters sharing the same case-insensitive English name -> assign a distinct `new_en` (with `section="character"`).

Ensure:
- Every distinct Chinese term in each collision group gets a unique English rendering (case-insensitive).
- None of your `new_en` values collide with `existing_english_terms` unless unifying an exact same `zh` conflict.
Only return fixes for entries that need to be changed."""

LINT_SYSTEM_INSTRUCTION = """You are a senior Chinese-to-English web novel localization editor performing a conservative Story Bible quality lint pass.

You will receive ONLY the high-risk slice of the Story Bible:
- `lore_entries` with `len(zh) <= 2` or `len(en.split()) >= 3`
- character `aliases` with `len(zh) <= 2`
- `characters_high_risk` (character `en` names containing possessive/relational descriptors, 3+ words, or titles/honorifics)
- all `hierarchies`
- `existing_english_terms` (avoid creating any collision with these)

Apply conservative localization-editor rules and return ONLY items that genuinely need changes:
a) Drop generic everyday nouns/verbs/adjectives from `lore_entries` (e.g. `道德`, `重塑`, `死战`, `资源`, `演化`, `路径`) and everyday common-noun nicknames from `aliases` (e.g. `桃子`, `妈`) that will false-match normal prose—while STRICTLY KEEPING genuine domain-specific 2-char proper nouns, factions, realms, and unique skills (e.g. `灰界`, `道基`, `红王`, `宗师`, `神国`).
b) Trim over-embellished English locks in `refine_lore` back to clean, natural phrasing (e.g. `Comprehensive Daily Settlement` -> `Daily Settlement`, `Crimson Paper Umbrella` -> `Crimson Umbrella`), and strip unprompted English filler suffixes (`Path`, `of the Realm`, `System`, `Art`) when the Chinese key does not actually contain the corresponding morpheme (`道`, `路径`, `界`, `术`)—e.g. `国公` -> `Duke` (not `Duke of the Realm`), `拂地` -> `Sweeping Earth` (not `Sweeping Earth Path`).
c) Fix bare or ambiguous hierarchy tiers in `patch_hierarchy_tiers`: qualify bare `zh` keys (e.g. `一级` -> `一级灾厄`) when they clearly belong to a specific system, or neutralize over-specific English (e.g. `Grade A Air Defense Shelter` -> `Grade A` when the Chinese key is just `甲级`).
d) Clean base character `en` names in `refine_characters`:
   - Forbid relational descriptors (e.g. `Peony's Sister-Courtesan`) in base character `en` names; keep only the character's concise name or clean title.
   - Forbid unprompted honorific prefixes (`Princess `, `Lord `, `Consort `) in base character `en` names when the Chinese key `zh` is just the personal name.
   - When a title IS part of the Chinese key `zh`, prefer natural English title order (`Consort Nan` over `Nan Consort`).

Never introduce an English term that already exists for a different Chinese term."""

RECAP_BACKFILL_INSTRUCTION = """You are a senior Chinese-to-English web novel localization editor.

For EVERY chapter index provided in the input, write a concise 2-sentence English recap focusing on who is present and the exact ending state.
Use any locked character English names provided so character references stay consistent. Do not skip any chapter index."""

SINGLE_RECAP_INSTRUCTION = """You are a senior Chinese-to-English web novel localization editor.

Write a concise 2-sentence English recap of the provided Chinese novel chapter, focusing on who is present and the exact ending state.
Output ONLY the 2-sentence English recap text with no headings, bullets, or commentary."""


def resolve_chapters_source_lang(
    chapters: list[dict], source_lang: str = "auto"
) -> str:
    """Resolve source language from explicit arg, chapter metadata, or script detection."""
    normalized = lang_profiles.normalize_source_lang(source_lang)
    if normalized != "auto":
        return normalized
    for ch in chapters:
        raw_lang = str(ch.get("source_lang") or "").strip()
        if raw_lang:
            cand = lang_profiles.normalize_source_lang(raw_lang)
            if cand != "auto":
                return cand
    sample = "\n".join(
        f"{ch.get('title', '')}\n{ch.get('text', '')}" for ch in chapters[:5]
    )
    return lang_profiles.detect_source_language(sample)


def _target_lang_prompt_suffix(target_lang: str = "en", *, mode: str = "extract") -> str:
    """Return explicit target-language guidance when building a non-English Story Bible."""
    resolved = lang_profiles.normalize_target_lang(target_lang)
    if resolved == "en":
        return ""
    t_prof = lang_profiles.get_target_language_profile(resolved)
    if mode == "recap":
        return (
            f"\n\n[TARGET LANGUAGE OVERRIDE: {t_prof.name} ({t_prof.native_name})]\n"
            f"Write every chapter recap strictly in natural {t_prof.name} ({t_prof.native_name}), NOT English. "
            f"Use the canonical {t_prof.name} character names from the locked Story Bible.\n"
            f"Target style guidance: {t_prof.style_guidance}"
        )
    if mode == "collision":
        return (
            f"\n\n[TARGET LANGUAGE OVERRIDE: {t_prof.name} ({t_prof.native_name})]\n"
            f"All `en` and `new_en` values in this Story Bible represent canonical {t_prof.name} ({t_prof.native_name}) "
            f"renderings (the JSON key remains `en` for schema compatibility). Produce every `new_en` in natural "
            f"{t_prof.name}, ensuring every distinct source term has a unique case-insensitive {t_prof.name} rendering.\n"
            f"Target style guidance: {t_prof.style_guidance}"
        )
    if mode == "lint":
        return (
            f"\n\n[TARGET LANGUAGE OVERRIDE: {t_prof.name} ({t_prof.native_name})]\n"
            f"All `en` and `new_en` values in this Story Bible represent canonical {t_prof.name} ({t_prof.native_name}) "
            f"renderings (the JSON key remains `en` for schema compatibility). Keep every refined term natural and "
            f"idiomatic in {t_prof.name}.\n"
            f"Target style guidance: {t_prof.style_guidance}"
        )
    return (
        f"\n\n[TARGET LANGUAGE OVERRIDE: {t_prof.name} ({t_prof.native_name})]\n"
        f"Produce ALL canonical target renderings stored in the JSON `en` field (for characters, hierarchy tiers, "
        f"and lore_entries), as well as `naming_rules`, `address_notes`, `usage_note`, and `chapter_recaps`, "
        f"strictly in natural {t_prof.name} ({t_prof.native_name}) rather than English (the JSON key remains `en` "
        f"purely for schema compatibility).\n"
        f"- Every distinct source term across hierarchies and lore_entries MUST receive a unique case-insensitive "
        f"{t_prof.name} rendering.\n"
        f"- Target style guidance: {t_prof.style_guidance}"
    )


def build_system_instruction(source_lang: str = "zh", target_lang: str = "en") -> str:
    """Build Pass 1 Story Bible extraction system instruction for the active language."""
    profile = lang_profiles.get_language_profile(source_lang)
    suffix = _target_lang_prompt_suffix(target_lang, mode="extract")
    if profile.code == "zh":
        return SYSTEM_INSTRUCTION + suffix
    if profile.code == "en":
        base = (
            "You are a senior English web novel developmental and continuity editor auditing an existing English translation or rough machine translation (MTL).\n\n"
            "Read the provided English novel chapters carefully and build a unified, publication-ready Story Bible to normalize drifting spellings and terminology:\n\n"
            "First, identify this specific novel's:\n"
            "- genre\n"
            "- tone (narrative voice, pacing, register)\n"
            "- naming_rules (canonical character name order, title casing, cultivation/magic terminology conventions, and honorific style)\n"
            "- discovered_topics (define 8–15 broad, reusable worldbuilding topics/pillars actually present in this text—e.g., gods, factions, realms, abilities, artifacts, currencies, system_ui, locations—rather than hyper-specific one-off categories)\n\n"
            "Editorial normalization guidance:\n"
            f"{profile.localization_guidance}\n\n"
            "Then extract (storing the primary raw/variant source spelling found in the text in `zh` and any alternate/drifted spellings in `aliases` for schema compatibility and glossary enforcement):\n"
            "1) characters: recurring named characters with their raw/variant name (`zh`), chosen canonical English name (`en`), drifted/alternate spellings or nicknames (`aliases`), gender (\"male\", \"female\", \"neutral\", or \"unknown\"), role, speech_style (a concise 2-4 word voice tag like \"aloof, formal\" or \"brash, uses slang\"), forms of address / honorific guidance (`address_notes`), `first_appearance_chapter` (integer chapter index where first introduced), `pronunciation` (short phonetic hint for tricky proper nouns, or \"\"), and `evolution_notes` (`[{chapter, note}]` for notable character progression milestones).\n"
            "2) hierarchies: any ordered progression, power, or ranking ladders (lowest to highest, 1-based order).\n"
            "3) lore_entries: recurring proper nouns, institutions, abilities, items, currencies, system prompts, or concepts tagged under discovered_topics with a brief usage_note, `first_appearance_chapter`, and optional `pronunciation` hint (store the raw/MTL term in `zh` and the canonical polished rendering in `en`).\n"
            "4) relationships: directional character pairs (`source`, `target`, `relation`, `address_form`, `register`, `chapter`).\n"
            "5) chapter_recaps: a concise 2-sentence English recap for EVERY chapter index provided in the input, focusing on who is present and the exact ending state.\n\n"
            "Glossary quality rules:\n"
            "- Explicitly DO NOT lock generic everyday single-concept nouns or verbs (e.g., `power`, `world`, `sword`, `mana` vs `Nine Heavens Sword Art`, `S-Rank Awakening`) unless they appear as a specific proper-noun skill, talent, or system phrase.\n\n"
            "Critical consistency rules:\n"
            "- Every distinct entity across hierarchies and lore_entries MUST receive a distinct canonical English rendering (`en`, case-insensitive). Unify drifted/MTL variants of the same entity onto one canonical `en` name.\n"
            "- Do not skip any chapter index in chapter_recaps."
        )
        return base + suffix
    generic_ex = (
        "`力`, `世界`, `魔力` vs `魔力覚醒`, `SSSランクスキル`"
        if profile.code == "ja"
        else "`힘`, `세계`, `마력` vs `S급 마력 각성`, `SSS급 특성`"
    )
    base = (
        f"You are a senior {profile.name}-to-English web novel localization editor.\n\n"
        f"Read the provided {profile.name} novel chapters carefully and build a genre-agnostic, localization-ready Story Bible:\n\n"
        "First, identify this specific novel's:\n"
        "- genre\n"
        "- tone (narrative voice, pacing, register)\n"
        "- naming_rules (how names, titles, terms, honorifics, and idioms should be rendered consistently in English)\n"
        "- discovered_topics (define 8–15 broad, reusable worldbuilding topics/pillars actually present in this text—e.g., gods, factions, realms, abilities, artifacts, currencies, system_ui, locations—rather than hyper-specific one-off categories)\n\n"
        f"Localization guidance for {profile.name}:\n{profile.localization_guidance}\n\n"
        "Then extract (storing the original source-language term in the `zh` JSON field for schema compatibility):\n"
        f"1) characters: recurring named characters with their {profile.name} name (`zh`), chosen English name (`en`), {profile.name} aliases/nicknames (`aliases`), gender (\"male\", \"female\", \"neutral\", or \"unknown\"), role, speech_style (a concise 2-4 word voice tag like \"aloof, formal\" or \"brash, uses slang\"), forms of address / honorific guidance (`address_notes`), `first_appearance_chapter` (integer chapter index where first introduced), `pronunciation` (short phonetic hint for tricky proper nouns, or \"\"), and `evolution_notes` (`[{{chapter, note}}]` for notable character progression milestones).\n"
        "2) hierarchies: any ordered progression, power, or ranking ladders (lowest to highest, 1-based order).\n"
        "3) lore_entries: recurring proper nouns, institutions, abilities, items, currencies, system prompts, or concepts tagged under discovered_topics with a brief usage_note, `first_appearance_chapter`, and optional `pronunciation` hint.\n"
        "4) relationships: directional character pairs (`source`, `target`, `relation`, `address_form`, `register`, `chapter`).\n"
        "5) chapter_recaps: a concise 2-sentence English recap for EVERY chapter index provided in the input, focusing on who is present and the exact ending state.\n\n"
        "Glossary quality rules:\n"
        f"- Explicitly DO NOT lock generic everyday single-concept nouns or verbs (e.g., {generic_ex}) unless they appear as a specific proper-noun skill, talent, or system phrase.\n\n"
        "Critical consistency rules:\n"
        f"- Every distinct {profile.name} term across hierarchies and lore_entries MUST receive a distinct English translation (case-insensitive). Never reuse the exact same English term for two different {profile.name} terms.\n"
        "- Do not skip any chapter index in chapter_recaps."
    )
    return base + suffix


def build_delta_system_instruction(source_lang: str = "zh", target_lang: str = "en") -> str:
    """Build Pass 1 rolling delta extraction system instruction for the active language."""
    profile = lang_profiles.get_language_profile(source_lang)
    suffix = _target_lang_prompt_suffix(target_lang, mode="extract")
    if profile.code == "zh":
        return DELTA_SYSTEM_INSTRUCTION + suffix
    if profile.code == "en":
        base = (
            "You are a senior English web novel developmental and continuity editor extending an existing Story Bible for the next batch of rough/translated chapters.\n\n"
            "You will be given:\n"
            "(a) The locked Story Bible context (note: `zh` holds the raw/variant spelling and `en` holds the canonical polished rendering):\n"
            "    - world_profile (including existing discovered_topics)\n"
            "    - FULL profiles for locked characters appearing in this batch, plus a compact `zh=en` ignore list for all other already-locked characters\n"
            "    - existing hierarchies (names and tiers)\n"
            "    - compact `zh=en` ignore lists for already-locked lore_entries (entries appearing in this batch listed first)\n"
            "(b) The last 3 chapter_recaps for narrative continuity.\n"
            "(c) The new English novel chapters for the current batch.\n\n"
            "Editorial normalization guidance:\n"
            f"{profile.localization_guidance}\n\n"
            "Rules for extending the Story Bible:\n"
            "1. NEVER rename, overwrite, or alter any already-locked entry in world_profile, characters, hierarchies, or lore_entries. Keep all existing `zh -> en` canonical mappings untouched.\n"
            "2. Reuse existing `world_profile.discovered_topics` for new lore entries whenever possible; ONLY add to `new_discovered_topics` if a genuinely distinct major worldbuilding system appears (hard cap of 20 topics total).\n"
            "3. Return ONLY newly introduced items discovered in the current batch:\n"
            "   - new_discovered_topics: only genuinely distinct major worldbuilding topics not already covered by world_profile.discovered_topics.\n"
            "   - new_characters: newly introduced recurring named characters whose raw/canonical name is not already in characters (include a 2-4 word `speech_style` voice tag, `first_appearance_chapter`, optional `pronunciation` hint, and `evolution_notes` as `[{chapter, note}]` for notable progression milestones).\n"
            "   - character_alias_updates: newly discovered drifted spellings, MTL variants, or nicknames for already-locked characters, keyed by the character's exact locked `zh`.\n"
            "   - new_hierarchies: brand-new hierarchy ladders OR existing ladder names containing ONLY newly discovered tiers not already locked.\n"
            "   - new_lore_entries: newly introduced recurring proper nouns, institutions, abilities, items, currencies, or system terms not already in lore_entries (include `first_appearance_chapter` and optional `pronunciation` hint).\n"
            "   - relationships: newly established or changed directional character pairs (`source`, `target`, `relation`, `address_form`, `register`, `chapter`).\n"
            "   - chapter_recaps: a concise 2-sentence English recap for EVERY chapter index in the current batch.\n"
            "4. Glossary quality rule: Explicitly DO NOT lock generic everyday single-concept nouns or verbs (e.g., `power`, `world`, `sword` vs `Nine Heavens Sword Art`, `S-Rank Awakening`) in new_lore_entries unless they appear as a specific proper-noun skill, talent, or system phrase.\n"
            "5. Critical consistency rule: Every newly added term across new_hierarchies and new_lore_entries MUST receive a distinct canonical English rendering (case-insensitive) that does not collide with any already-locked English term or other new term.\n"
            "6. Do not skip any chapter index from the current batch in chapter_recaps."
        )
        return base + suffix
    generic_ex = (
        "`力`, `世界`, `魔力` vs `魔力覚醒`"
        if profile.code == "ja"
        else "`힘`, `세계`, `마력` vs `S급 마력 각성`"
    )
    base = (
        f"You are a senior {profile.name}-to-English web novel localization editor extending an existing Story Bible for the next batch of chapters.\n\n"
        "You will be given:\n"
        "(a) The locked Story Bible context (note: `zh` holds the source-language term):\n"
        "    - world_profile (including existing discovered_topics)\n"
        "    - FULL profiles for locked characters appearing in this batch, plus a compact `zh=en` ignore list for all other already-locked characters\n"
        "    - existing hierarchies (names and tiers)\n"
        "    - compact `zh=en` ignore lists for already-locked lore_entries (entries appearing in this batch listed first)\n"
        "(b) The last 3 chapter_recaps for narrative continuity.\n"
        f"(c) The new {profile.name} novel chapters for the current batch.\n\n"
        f"Localization guidance for {profile.name}:\n{profile.localization_guidance}\n\n"
        "Rules for extending the Story Bible:\n"
        "1. NEVER rename, overwrite, or alter any already-locked entry in world_profile, characters, hierarchies, or lore_entries. Keep all existing `zh -> en` mappings untouched.\n"
        "2. Reuse existing `world_profile.discovered_topics` for new lore entries whenever possible; ONLY add to `new_discovered_topics` if a genuinely distinct major worldbuilding system appears (hard cap of 20 topics total).\n"
        "3. Return ONLY newly introduced items discovered in the current batch:\n"
        "   - new_discovered_topics: only genuinely distinct major worldbuilding topics not already covered by world_profile.discovered_topics.\n"
        "   - new_characters: newly introduced recurring named characters whose `zh` is not already in characters (include a 2-4 word `speech_style` voice tag, `first_appearance_chapter`, optional `pronunciation` hint, and `evolution_notes` as `[{chapter, note}]` for notable progression milestones).\n"
        f"   - character_alias_updates: newly discovered {profile.name} aliases/nicknames for already-locked characters, keyed by the character's exact locked `zh`.\n"
        "   - new_hierarchies: brand-new hierarchy ladders OR existing ladder names containing ONLY newly discovered tiers not already locked.\n"
        "   - new_lore_entries: newly introduced recurring proper nouns, institutions, abilities, items, currencies, or system terms not already in lore_entries (include `first_appearance_chapter` and optional `pronunciation` hint).\n"
        "   - relationships: newly established or changed directional character pairs (`source`, `target`, `relation`, `address_form`, `register`, `chapter`).\n"
        "   - chapter_recaps: a concise 2-sentence English recap for EVERY chapter index in the current batch.\n"
        f"4. Glossary quality rule: Explicitly DO NOT lock generic everyday single-concept nouns or verbs (e.g., {generic_ex}) in new_lore_entries unless they appear as a specific proper-noun skill, talent, or system phrase.\n"
        f"5. Critical consistency rule: Every newly added {profile.name} term across new_hierarchies and new_lore_entries MUST receive a distinct English translation (case-insensitive) that does not collide with any already-locked English term or other new term.\n"
        "6. Do not skip any chapter index from the current batch in chapter_recaps."
    )
    return base + suffix


def build_collision_instruction(source_lang: str = "zh", target_lang: str = "en") -> str:
    """Build collision-resolution system instruction for the active language."""
    profile = lang_profiles.get_language_profile(source_lang)
    suffix = _target_lang_prompt_suffix(target_lang, mode="collision")
    if profile.code == "zh":
        return COLLISION_INSTRUCTION + suffix
    if profile.code == "en":
        base = (
            "You are a senior English web novel continuity editor resolving terminology collisions in a Story Bible.\n\n"
            "You may receive three types of collisions (where `zh` holds the raw/variant text term and `en` holds the canonical polished rendering):\n"
            "1. Distinct entities sharing the same case-insensitive canonical `en` rendering across hierarchies and lore_entries -> assign a distinct, clear `new_en` to the colliding term(s).\n"
            "2. The exact same raw term (`zh`) mapped to conflicting canonical `en` renderings across characters, hierarchies, and lore_entries -> unify them onto a single canonical `new_en` (with `section=\"all\"`).\n"
            "3. Distinct characters sharing the same case-insensitive canonical `en` name -> assign a distinct `new_en` (with `section=\"character\"`).\n\n"
            "Ensure:\n"
            "- Every distinct entity in each collision group gets a unique canonical English rendering (case-insensitive).\n"
            "- None of your `new_en` values collide with `existing_english_terms` unless unifying an exact same `zh` conflict.\n"
            "Only return fixes for entries that need to be changed."
        )
        return base + suffix
    base = (
        f"You are a senior {profile.name}-to-English web novel localization editor resolving terminology collisions.\n\n"
        "You may receive three types of collisions (where `zh` holds the source-language term):\n"
        f"1. Distinct {profile.name} terms sharing the same case-insensitive English translation across hierarchies and lore_entries -> assign a distinct, natural, lore-accurate `new_en` to the colliding term(s).\n"
        f"2. The exact same {profile.name} term mapped to conflicting English translations across characters, hierarchies, and lore_entries -> unify them onto a single canonical `new_en` (with `section=\"all\"`).\n"
        f"3. Distinct {profile.name} characters sharing the same case-insensitive English name -> assign a distinct `new_en` (with `section=\"character\"`).\n\n"
        "Ensure:\n"
        f"- Every distinct {profile.name} term in each collision group gets a unique English rendering (case-insensitive).\n"
        "- None of your `new_en` values collide with `existing_english_terms` unless unifying an exact same `zh` conflict.\n"
        "Only return fixes for entries that need to be changed."
    )
    return base + suffix


def build_lint_system_instruction(source_lang: str = "zh", target_lang: str = "en") -> str:
    """Build Pass 1.5 Story Bible linter instruction for the active language."""
    profile = lang_profiles.get_language_profile(source_lang)
    suffix = _target_lang_prompt_suffix(target_lang, mode="lint")
    if profile.code == "zh":
        return LINT_SYSTEM_INSTRUCTION + suffix
    if profile.code == "en":
        base = (
            "You are a senior English web novel continuity editor performing a conservative Story Bible quality lint pass.\n\n"
            "You will receive ONLY the high-risk slice of the Story Bible (where `zh` holds the raw/variant source spelling and `en` holds the canonical polished term):\n"
            "- `lore_entries` with short raw keys or long 3+ word `en` phrases\n"
            "- character `aliases` with short generic strings\n"
            "- `characters_high_risk` (character `en` names containing possessive/relational descriptors, 3+ words, or titles/honorifics)\n"
            "- all `hierarchies`\n"
            "- `existing_english_terms` (avoid creating any collision with these)\n\n"
            "Apply conservative editorial rules and return ONLY items that genuinely need changes:\n"
            "a) Drop generic everyday nouns/verbs/adjectives from `lore_entries` and common-noun nicknames from `aliases` that will false-match normal prose—while STRICTLY KEEPING genuine proper nouns, factions, realms, and unique skills.\n"
            "b) Trim over-embellished canonical `en` locks in `refine_lore` back to clean, natural phrasing.\n"
            "c) Fix bare or ambiguous hierarchy tiers in `patch_hierarchy_tiers` so tier names stay distinct and readable.\n"
            "d) Clean base character `en` names in `refine_characters`: forbid relational descriptors and unprompted honorific prefixes when the base entry is just a personal name.\n\n"
            "Never introduce a canonical `en` term that already exists for a different entity."
        )
        return base + suffix
    base = (
        f"You are a senior {profile.name}-to-English web novel localization editor performing a conservative Story Bible quality lint pass.\n\n"
        "You will receive ONLY the high-risk slice of the Story Bible (note: `zh` holds the source-language term):\n"
        "- `lore_entries` with `len(zh) <= 2` or `len(en.split()) >= 3`\n"
        "- character `aliases` with `len(zh) <= 2`\n"
        "- `characters_high_risk` (character `en` names containing possessive/relational descriptors, 3+ words, or titles/honorifics)\n"
        "- all `hierarchies`\n"
        "- `existing_english_terms` (avoid creating any collision with these)\n\n"
        "Apply conservative localization-editor rules and return ONLY items that genuinely need changes:\n"
        "a) Drop generic everyday nouns/verbs/adjectives from `lore_entries` and everyday common-noun nicknames from `aliases` that will false-match normal prose—while STRICTLY KEEPING genuine domain-specific proper nouns, factions, realms, and unique skills.\n"
        "b) Trim over-embellished English locks in `refine_lore` back to clean, natural phrasing, and strip unprompted English filler suffixes (`Path`, `of the Realm`, `System`, `Art`) when the source key does not actually contain them.\n"
        "c) Fix bare or ambiguous hierarchy tiers in `patch_hierarchy_tiers`: qualify bare `zh` keys when they clearly belong to a specific system, or neutralize over-specific English.\n"
        "d) Clean base character `en` names in `refine_characters`: forbid relational descriptors and unprompted honorific prefixes when `zh` is just the personal name; prefer natural English title order when a title IS part of `zh`.\n\n"
        f"Never introduce an English term that already exists for a different {profile.name} term."
    )
    return base + suffix


def build_recap_backfill_instruction(source_lang: str = "zh", target_lang: str = "en") -> str:
    """Build recap backfill instruction for the active language."""
    profile = lang_profiles.get_language_profile(source_lang)
    suffix = _target_lang_prompt_suffix(target_lang, mode="recap")
    if profile.code == "zh":
        return RECAP_BACKFILL_INSTRUCTION + suffix
    if profile.code == "en":
        base = (
            "You are a senior English web novel developmental editor.\n\n"
            "For EVERY chapter index provided in the input, write a concise 2-sentence English recap focusing on who is present and the exact ending state.\n"
            "Use any locked canonical character names provided so character references stay consistent. Do not skip any chapter index."
        )
        return base + suffix
    base = (
        f"You are a senior {profile.name}-to-English web novel localization editor.\n\n"
        "For EVERY chapter index provided in the input, write a concise 2-sentence English recap focusing on who is present and the exact ending state.\n"
        "Use any locked character English names provided so character references stay consistent. Do not skip any chapter index."
    )
    return base + suffix


def build_single_recap_instruction(source_lang: str = "zh", target_lang: str = "en") -> str:
    """Build single-chapter recap instruction for the active language."""
    profile = lang_profiles.get_language_profile(source_lang)
    suffix = _target_lang_prompt_suffix(target_lang, mode="recap")
    if profile.code == "zh":
        return SINGLE_RECAP_INSTRUCTION + suffix
    if profile.code == "en":
        base = (
            "You are a senior English web novel developmental editor.\n\n"
            "Write a concise 2-sentence English recap of the provided chapter, focusing on who is present and the exact ending state.\n"
            "Output ONLY the 2-sentence English recap text with no headings, bullets, or commentary."
        )
        return base + suffix
    base = (
        f"You are a senior {profile.name}-to-English web novel localization editor.\n\n"
        f"Write a concise 2-sentence English recap of the provided {profile.name} novel chapter, focusing on who is present and the exact ending state.\n"
        "Output ONLY the 2-sentence English recap text with no headings, bullets, or commentary."
    )
    return base + suffix


class WorldProfile(BaseModel):
    genre: str
    tone: str
    naming_rules: str
    discovered_topics: list[str]


class EvolutionNote(TypedDict):
    chapter: int
    note: str


class CharacterEntry(BaseModel):
    zh: str
    en: str
    aliases: list[str]
    gender: Literal["male", "female", "neutral", "unknown"]
    role: str
    address_notes: str
    speech_style: str = ""
    first_appearance_chapter: int = 1
    pronunciation: str = ""
    evolution_notes: list[EvolutionNote] = Field(default_factory=list)


CharacterProfile = CharacterEntry


with warnings.catch_warnings():
    warnings.filterwarnings(
        "ignore",
        message=r'Field name "register" in "RelationshipEntry" shadows an attribute in parent "BaseModel"',
        category=UserWarning,
    )

    class RelationshipEntry(BaseModel):
        source: str
        target: str
        relation: str
        address_form: str = ""
        register: str = ""
        chapter: int = 1


class HierarchyTier(BaseModel):
    order: int
    zh: str
    en: str


class HierarchyLadder(BaseModel):
    name: str
    tiers: list[HierarchyTier]


class LoreEntry(BaseModel):
    topic: str
    zh: str
    en: str
    usage_note: str
    first_appearance_chapter: int = 1
    pronunciation: str = ""


class ChapterRecap(BaseModel):
    index: int
    recap: str


class StoryBible(BaseModel):
    world_profile: WorldProfile
    characters: list[CharacterEntry]
    hierarchies: list[HierarchyLadder]
    lore_entries: list[LoreEntry]
    chapter_recaps: list[ChapterRecap]
    relationships: list[RelationshipEntry] = Field(default_factory=list)


class CharacterAliasUpdate(BaseModel):
    zh: str
    new_aliases: list[str]


class StoryBibleDelta(BaseModel):
    new_discovered_topics: list[str]
    new_characters: list[CharacterEntry]
    character_alias_updates: list[CharacterAliasUpdate]
    new_hierarchies: list[HierarchyLadder]
    new_lore_entries: list[LoreEntry]
    chapter_recaps: list[ChapterRecap]
    relationships: list[RelationshipEntry] = Field(default_factory=list)


class CollisionFix(BaseModel):
    zh: str
    new_en: str
    section: Literal["all", "character", "hierarchy", "lore"] = "all"


class CollisionResolution(BaseModel):
    fixes: list[CollisionFix]


class ChapterRecapBackfill(BaseModel):
    chapter_recaps: list[ChapterRecap]


class AliasPrune(BaseModel):
    character_zh: str
    remove_aliases: list[str]


class LoreRefinement(BaseModel):
    zh: str
    new_en: str


class HierarchyTierPatch(BaseModel):
    ladder_name: str
    old_zh: str
    new_zh: str = ""
    new_en: str = ""


class StoryBibleLintPatch(BaseModel):
    drop_lore_zh: list[str]
    prune_aliases: list[AliasPrune]
    refine_lore: list[LoreRefinement]
    patch_hierarchy_tiers: list[HierarchyTierPatch]
    refine_characters: list[LoreRefinement] = Field(default_factory=list)


class _TrackExplicitTargetLang(argparse.Action):
    """Store --target-lang and flag that it was explicitly supplied on the CLI."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, "_target_lang_explicit", True)


def build_parser() -> argparse.ArgumentParser:
    """Create and configure the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Build a genre-agnostic Pass 1 Story Bible from sliced chapters JSON."
    )
    parser.add_argument(
        "--chapters",
        type=Path,
        default=Path("work/chapters.json"),
        help='Path to input chapters JSON (default: "work/chapters.json").',
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("work/story_bible.json"),
        help='Path to output Story Bible JSON (default: "work/story_bible.json").',
    )
    parser.add_argument(
        "--provider",
        type=str,
        choices=list(llm_client.PROVIDERS),
        default="gemini",
        help='LLM provider backend: "gemini" (default), "deepseek", "local", "anthropic", "openrouter", or "openai".',
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Optional API base URL override for deepseek/local/anthropic/openrouter/openai providers.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Number of chapters per rolling extraction batch (default: 5 for local, 50 otherwise).",
    )
    parser.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Resume from existing --out checkpoint by skipping covered batches (default: True; use --no-resume to restart).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Model name for Story Bible extraction (defaults by provider: gemini-3.8-flash, deepseek-flash, qwen3.5-9b, claude-sonnet-5-5, google/gemini-3.8-flash).",
    )
    parser.add_argument(
        "--lint",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Run Pass 1.5 Story Bible linter after collision resolution (default: True; use --no-lint to skip).",
    )
    parser.add_argument(
        "--delta-thinking",
        type=str,
        choices=["LOW", "MEDIUM", "HIGH"],
        default="MEDIUM",
        help='Thinking level for delta batches (default: "MEDIUM"). Batch 1 always uses HIGH.',
    )
    parser.add_argument(
        "--parallel-recaps",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Run fast concurrent non-thinking recap pass before rolling extraction (default: True for local, False otherwise).",
    )
    parser.add_argument(
        "--anchor-model",
        type=str,
        default=None,
        help="Optional stronger anchor model used for Batch 1 base extraction, collision resolution, and Pass 1.5 linting (default: None, uses --model for all steps).",
    )
    parser.add_argument(
        "--anchor-batch-size",
        type=int,
        default=50,
        help="Number of chapters for Batch 1 when --anchor-model is set (default: 50).",
    )
    parser.add_argument(
        "--service-tier",
        type=str,
        choices=["standard", "flex"],
        default="standard",
        help='Gemini API service tier for synchronous calls: "standard" (default) or "flex" (50%% cost discount, extended timeout).',
    )
    parser.add_argument(
        "--source-lang",
        type=lang_profiles.normalize_source_lang,
        choices=["auto", *lang_profiles.SUPPORTED_SOURCE_LANGS],
        default="auto",
        help='Source novel language: "auto" (default) or any supported source code.',
    )
    parser.add_argument(
        "--target-lang",
        type=lang_profiles.normalize_target_lang,
        choices=list(lang_profiles.SUPPORTED_TARGET_LANGS),
        default="en",
        action=_TrackExplicitTargetLang,
        help='Target translation language for canonical Story Bible renderings (default: "en").',
    )
    parser.add_argument(
        "--glossary-pack",
        type=str,
        default=None,
        help="Optional comma-separated built-in legal genre starter pack ID(s) to seed Pass 1 (e.g. xianxia_cultivation).",
    )
    parser.add_argument(
        "--seed-glossary",
        type=Path,
        default=None,
        help="Optional portable safe glossary JSON/CSV file path to pre-seed Pass 1 terminology.",
    )
    return parser


def _extract_tokens(response: types.GenerateContentResponse) -> tuple[int, ...]:
    """Extract (input, output, thought[, cached_input]) token counts from a Gemini response."""
    usage = llm_client.extract_gemini_usage(response)
    if usage["cached_input"] > 0:
        return (usage["input"], usage["output"], usage["thought"], usage["cached_input"])
    return (usage["input"], usage["output"], usage["thought"])


def _format_chapters_prompt(chapters: list[dict]) -> str:
    """Format chapter records into a structured prompt with explicit index coverage."""
    indices = [ch["index"] for ch in chapters]
    parts = [
        f"Total chapters provided: {len(chapters)}",
        f"Required chapter_recaps indices (include every single one): {indices}",
        "",
    ]
    for ch in chapters:
        parts.append(f"=== CHAPTER {ch['index']}: {ch['title']} ===")
        parts.append(ch["text"])
        parts.append("")
    return "\n".join(parts)


def load_chapters(path: Path) -> list[dict]:
    """Load and validate sliced chapters JSON."""
    if not path.is_file():
        raise FileNotFoundError(f"Chapters file not found: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError(f"Chapters JSON must be a non-empty list: {path}")

    for i, item in enumerate(data):
        if not isinstance(item, dict) or not {"index", "title", "text"} <= item.keys():
            raise ValueError(f"Chapter entry {i} is missing required keys (index, title, text).")

    return data


def _normalize_brackets(text: str) -> str:
    """Normalize full-width Chinese brackets 【】 to ASCII [] inside glossary fields."""
    return (text or "").replace("【", "[").replace("】", "]")


def _create_gemini_client(service_tier: str = "standard") -> genai.Client:
    """Create a Gemini client, configuring extended HTTP timeout when Flex tier is active."""
    if service_tier == "flex":
        return genai.Client(http_options=types.HttpOptions(timeout=FLEX_HTTP_TIMEOUT_MS))
    return genai.Client()


def _is_retryable_gemini_error(exc: Exception) -> bool:
    """Return True for transient 429/500/502/503/504 (sheddable Flex capacity) or network/timeout errors."""
    retry_codes = (429, 500, 502, 503, 504)
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        msg = str(exc).upper()
        if code in retry_codes:
            return True
        if (
            any(str(c) in msg for c in retry_codes)
            or "RESOURCE_EXHAUSTED" in status
            or "UNAVAILABLE" in status
            or "INTERNAL" in status
            or "DEADLINE_EXCEEDED" in status
        ):
            return True
        return False
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if status_code in retry_codes:
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


def _generate_content_with_backoff(
    client: genai.Client,
    *,
    model: str,
    contents: str,
    config: types.GenerateContentConfig,
) -> types.GenerateContentResponse:
    """Call client.models.generate_content with exponential backoff + jitter and Gemini cooldown on 429/5xx."""
    for attempt in range(MAX_API_BACKOFF_ATTEMPTS + 1):
        llm_client.wait_for_provider_cooldown("gemini")
        try:
            return client.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            if attempt >= MAX_API_BACKOFF_ATTEMPTS or not _is_retryable_gemini_error(exc):
                raise
            delay = min(30.0, (2 ** attempt) + random.uniform(0.0, 1.0))
            retry_after = llm_client._extract_retry_after_seconds(exc)
            if retry_after is not None:
                delay = max(delay, retry_after)
            if (
                llm_client._is_rate_limit_exception(exc)
                or getattr(exc, "code", None) == 429
                or "RESOURCE_EXHAUSTED" in str(getattr(exc, "status", "") or "").upper()
            ):
                llm_client.note_provider_rate_limit("gemini", delay)
            time.sleep(delay)
    raise RuntimeError("Exhausted API backoff attempts.")


def _build_gemini_config(
    *,
    service_tier: str = "standard",
    **kwargs: object,
) -> types.GenerateContentConfig:
    """Build GenerateContentConfig, attaching service_tier='flex' when Flex is enabled."""
    if service_tier == "flex":
        kwargs["service_tier"] = "flex"
    return types.GenerateContentConfig(**kwargs)


def _split_zh_and_en(zh_raw: str, en_raw: str) -> list[tuple[str, str]]:
    """Split a compound Chinese key on '/' or '、' and pair with split or shared English."""
    zh_parts = [p.strip() for p in ZH_SPLIT_RE.split(zh_raw) if p.strip()]
    if len(zh_parts) <= 1:
        cleaned_zh = zh_raw.strip()
        return [(cleaned_zh, en_raw.strip())] if cleaned_zh else []

    en_parts = [p.strip() for p in ZH_SPLIT_RE.split(en_raw) if p.strip()]
    if len(en_parts) == len(zh_parts):
        return list(zip(zh_parts, en_parts))
    shared_en = en_raw.strip()
    return [(zh_part, shared_en) for zh_part in zh_parts]


def _clean_evolution_notes(raw_notes: Any) -> list[EvolutionNote]:
    """Normalize, deduplicate, and sort character evolution_notes by chapter."""
    cleaned: list[EvolutionNote] = []
    seen: set[tuple[int, str]] = set()
    if not isinstance(raw_notes, list):
        return cleaned
    for item in raw_notes:
        if isinstance(item, dict):
            raw_ch = item.get("chapter", 1)
            raw_note = item.get("note", "")
        else:
            raw_ch = getattr(item, "chapter", 1)
            raw_note = getattr(item, "note", "")
        note_text = str(raw_note or "").strip()
        if not note_text:
            continue
        try:
            ch_num = max(1, int(raw_ch))
        except (TypeError, ValueError):
            ch_num = 1
        dedup_key = (ch_num, note_text.lower())
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        cleaned.append({"chapter": ch_num, "note": note_text})
    cleaned.sort(key=lambda n: n["chapter"])
    return cleaned


def _clean_relationships(raw_rels: Any) -> list[RelationshipEntry]:
    """Normalize and deduplicate chapter-versioned relationships by (source, target, chapter)."""
    if not isinstance(raw_rels, list):
        return []
    merged: list[RelationshipEntry] = []
    index_by_key: dict[tuple[str, str, int], int] = {}
    for item in raw_rels:
        if isinstance(item, RelationshipEntry):
            src = item.source.strip()
            tgt = item.target.strip()
            rel = item.relation.strip()
            addr = item.address_form.strip()
            reg = item.register.strip()
            raw_ch = item.chapter
        elif isinstance(item, dict):
            src = str(item.get("source") or "").strip()
            tgt = str(item.get("target") or "").strip()
            rel = str(item.get("relation") or "").strip()
            addr = str(item.get("address_form") or "").strip()
            reg = str(item.get("register") or "").strip()
            raw_ch = item.get("chapter", 1)
        else:
            continue
        if not src or not tgt:
            continue
        try:
            ch_num = max(1, int(raw_ch or 1))
        except (TypeError, ValueError):
            ch_num = 1
        triple_key = (src.lower(), tgt.lower(), ch_num)
        if triple_key in index_by_key:
            existing = merged[index_by_key[triple_key]]
            if not existing.relation and rel:
                existing.relation = rel
            if addr and (not existing.address_form or len(addr) > len(existing.address_form)):
                existing.address_form = addr
            if reg and (not existing.register or len(reg) > len(existing.register)):
                existing.register = reg
        else:
            index_by_key[triple_key] = len(merged)
            merged.append(
                RelationshipEntry(
                    source=src,
                    target=tgt,
                    relation=rel,
                    address_form=addr,
                    register=reg,
                    chapter=ch_num,
                )
            )
    merged.sort(key=lambda r: (r.chapter, r.source, r.target))
    return merged


def sanitize_story_bible(bible: StoryBible, source_lang: str = "zh") -> StoryBible:
    """Deterministically clean aliases, split compound keys, and prune 1-char lore traps in place."""
    norm_lang = lang_profiles.normalize_source_lang(source_lang)
    is_zh = norm_lang in ("zh", "auto")
    # 1. Clean per-character aliases and drop cross-character ambiguous aliases
    alias_owners: dict[str, set[int]] = defaultdict(set)
    cleaned_per_char: list[list[str]] = []

    for idx, char in enumerate(bible.characters):
        char.zh = char.zh.strip()
        char.en = _normalize_brackets(char.en).strip()
        char.pronunciation = (char.pronunciation or "").strip()
        try:
            char.first_appearance_chapter = max(1, int(char.first_appearance_chapter or 1))
        except (TypeError, ValueError):
            char.first_appearance_chapter = 1
        char.evolution_notes = _clean_evolution_notes(char.evolution_notes)
        seen_lower: set[str] = set()
        kept: list[str] = []
        for raw_alias in char.aliases:
            alias = raw_alias.strip()
            if not alias or alias == char.zh:
                continue
            if len(alias) <= 1:
                continue
            if BARE_ASCII_ALNUM_RE.match(alias):
                if is_zh:
                    continue
                if alias.isdigit() or alias.lower() in _ASCII_ALIAS_STOPWORDS:
                    continue
            alias_lower = alias.lower()
            if alias_lower in seen_lower:
                continue
            seen_lower.add(alias_lower)
            kept.append(alias)
            alias_owners[alias_lower].add(idx)
        cleaned_per_char.append(kept)

    ambiguous_aliases = {
        alias_lower for alias_lower, owners in alias_owners.items() if len(owners) >= 2
    }
    for char, kept in zip(bible.characters, cleaned_per_char):
        char.aliases = [a for a in kept if a.lower() not in ambiguous_aliases]

    # 2. Split compound hierarchy tier keys while preserving adjacent ordering
    for ladder in bible.hierarchies:
        ladder.name = ladder.name.strip()
        sorted_tiers = sorted(ladder.tiers, key=lambda t: t.order)
        expanded: list[HierarchyTier] = []
        seen_tier_zh: set[str] = set()
        had_split = False

        for tier in sorted_tiers:
            pairs = _split_zh_and_en(tier.zh, tier.en)
            if len(pairs) > 1:
                had_split = True
            for part_zh, part_en in pairs:
                if part_zh and part_zh not in seen_tier_zh:
                    seen_tier_zh.add(part_zh)
                    expanded.append(
                        HierarchyTier(
                            order=tier.order,
                            zh=part_zh,
                            en=_normalize_brackets(part_en).strip(),
                        )
                    )

        if had_split:
            for new_order, tier in enumerate(expanded, start=1):
                tier.order = new_order
        ladder.tiers = expanded

    # 3. Split compound lore_entries keys into separate valid entries and prune 1-char traps
    expanded_lore: list[LoreEntry] = []
    seen_lore_zh: set[str] = set()
    for entry in bible.lore_entries:
        try:
            entry_first = max(1, int(entry.first_appearance_chapter or 1))
        except (TypeError, ValueError):
            entry_first = 1
        entry_pron = (entry.pronunciation or "").strip()
        pairs = _split_zh_and_en(entry.zh, entry.en)
        for part_zh, part_en in pairs:
            cleaned_zh = part_zh.strip()
            if len(cleaned_zh) <= 1 or cleaned_zh in seen_lore_zh:
                continue
            seen_lore_zh.add(cleaned_zh)
            expanded_lore.append(
                LoreEntry(
                    topic=entry.topic.strip(),
                    zh=cleaned_zh,
                    en=_normalize_brackets(part_en).strip(),
                    usage_note=entry.usage_note,
                    first_appearance_chapter=entry_first,
                    pronunciation=entry_pron,
                )
            )
    bible.lore_entries = expanded_lore

    # 4. Clean and deduplicate dyadic relationships
    bible.relationships = _clean_relationships(bible.relationships)
    return bible


def _iter_terminology_items(
    bible: StoryBible, include_characters: bool = False
) -> list[dict[str, str]]:
    """Collect terminology items across hierarchies, lore_entries, and optionally characters."""
    items: list[dict[str, str]] = []
    if include_characters:
        for char in bible.characters:
            items.append(
                {
                    "section": "character",
                    "zh": char.zh.strip(),
                    "en": char.en.strip(),
                    "source": f"character:{char.role}",
                }
            )
    for ladder in bible.hierarchies:
        for tier in ladder.tiers:
            items.append(
                {
                    "section": "hierarchy",
                    "zh": tier.zh.strip(),
                    "en": tier.en.strip(),
                    "source": f"hierarchy:{ladder.name} (order {tier.order})",
                }
            )
    for entry in bible.lore_entries:
        items.append(
            {
                "section": "lore",
                "zh": entry.zh.strip(),
                "en": entry.en.strip(),
                "source": f"lore:{entry.topic} ({entry.usage_note})",
            }
        )
    return items


def find_collisions(bible: StoryBible) -> dict[str, list[dict[str, str]]]:
    """Find English collisions and cross-section Chinese/English conflicts."""
    collisions: dict[str, list[dict[str, str]]] = {}

    # 1. Existing check: distinct zh sharing the same case-insensitive en across hierarchies & lore
    by_en: dict[str, list[dict[str, str]]] = defaultdict(list)
    for item in _iter_terminology_items(bible, include_characters=False):
        if item["zh"] and item["en"]:
            by_en[item["en"].lower()].append(
                {**item, "collision_type": "duplicate_en_terminology"}
            )

    for en_lower, items in by_en.items():
        if len({item["zh"] for item in items}) > 1:
            collisions[en_lower] = items

    # 2. Reverse check: exact same zh mapped to conflicting en across characters, hierarchies, & lore
    by_zh: dict[str, list[dict[str, str]]] = defaultdict(list)
    for item in _iter_terminology_items(bible, include_characters=True):
        if item["zh"] and item["en"]:
            by_zh[item["zh"]].append(
                {**item, "collision_type": "conflicting_en_for_same_zh"}
            )

    for zh, items in by_zh.items():
        if len({item["en"].lower() for item in items}) > 1:
            collisions[f"zh_conflict:{zh}"] = items

    # 3. Duplicate case-insensitive English character names across distinct characters
    chars_by_en: dict[str, list[dict[str, str]]] = defaultdict(list)
    for char in bible.characters:
        zh = char.zh.strip()
        en = char.en.strip()
        if zh and en:
            chars_by_en[en.lower()].append(
                {
                    "section": "character",
                    "zh": zh,
                    "en": en,
                    "source": f"character:{char.role}",
                    "collision_type": "duplicate_en_character",
                }
            )

    for en_lower, items in chars_by_en.items():
        if len({item["zh"] for item in items}) > 1:
            collisions[f"char_en_dup:{en_lower}"] = items

    return collisions


def chunk_chapters(
    chapters: list[dict],
    batch_size: int,
    first_batch_size: int | None = None,
) -> list[list[dict]]:
    """Split chapters into sequential chunks, with optional distinct Batch 1 size."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if first_batch_size is not None:
        if first_batch_size < 1:
            raise ValueError("first_batch_size must be >= 1")
        if not chapters:
            return []
        return [chapters[:first_batch_size]] + [
            chapters[i : i + batch_size]
            for i in range(first_batch_size, len(chapters), batch_size)
        ]
    return [chapters[i : i + batch_size] for i in range(0, len(chapters), batch_size)]


def save_story_bible(
    bible: StoryBible,
    out_path: Path,
    *,
    target_lang: str = "en",
) -> None:
    """Atomically write the Story Bible JSON checkpoint to disk."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    payload = bible.model_dump()
    payload["target_lang"] = lang_profiles.normalize_target_lang(target_lang)
    with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp_path, out_path)


def _format_delta_prompt(bible: StoryBible, batch_chapters: list[dict]) -> str:
    """Build a diff-filtered delta prompt to avoid snowballing input tokens."""
    batch_blob = "\n".join(
        f"{ch.get('title', '')}\n{ch.get('text', '')}" for ch in batch_chapters
    )

    matched_chars: list[dict] = []
    unmatched_chars_ignore: list[str] = []
    for char in bible.characters:
        zh = char.zh.strip()
        en = char.en.strip()
        in_batch = bool(zh and zh in batch_blob) or any(
            a.strip() and a.strip() in batch_blob for a in char.aliases
        )
        if in_batch:
            matched_chars.append(char.model_dump())
        elif zh and en:
            unmatched_chars_ignore.append(f"{zh}={en}")

    hierarchy_lines: list[str] = []
    for ladder in bible.hierarchies:
        tiers_sorted = sorted(ladder.tiers, key=lambda t: t.order)
        tiers_str = ", ".join(
            f"[{t.order}] {t.zh.strip()}={t.en.strip()}"
            for t in tiers_sorted
            if t.zh.strip()
        )
        hierarchy_lines.append(f"- {ladder.name.strip()}: {tiers_str or '(none)'}")

    lore_in_batch: list[str] = []
    lore_other: list[str] = []
    for entry in bible.lore_entries:
        zh = entry.zh.strip()
        en = entry.en.strip()
        if not zh or not en:
            continue
        pair = f"{zh}={en}"
        if zh in batch_blob:
            lore_in_batch.append(pair)
        else:
            lore_other.append(pair)

    recent_recaps = [
        r.model_dump()
        for r in sorted(bible.chapter_recaps, key=lambda item: item.index)[-3:]
    ]

    parts = [
        "=== WORLD PROFILE (DO NOT RENAME OR MODIFY EXISTING FIELDS) ===",
        json.dumps(bible.world_profile.model_dump(), ensure_ascii=False, indent=2),
        "",
        "=== MATCHED LOCKED CHARACTERS IN THIS BATCH (FULL PROFILES, DO NOT RENAME) ===",
        json.dumps(matched_chars, ensure_ascii=False, indent=2),
        "",
        "=== OTHER LOCKED CHARACTERS (COMPACT zh=en IGNORE LIST) ===",
        "\n".join(unmatched_chars_ignore) if unmatched_chars_ignore else "(none)",
        "",
        "=== EXISTING HIERARCHIES (DO NOT RENAME EXISTING TIERS) ===",
        "\n".join(hierarchy_lines) if hierarchy_lines else "(none)",
        "",
        "=== LOCKED LORE TERMS APPEARING IN THIS BATCH (COMPACT zh=en IGNORE LIST) ===",
        "\n".join(lore_in_batch) if lore_in_batch else "(none)",
        "",
        "=== OTHER LOCKED LORE TERMS (COMPACT zh=en IGNORE LIST) ===",
        "\n".join(lore_other) if lore_other else "(none)",
        "",
        "=== RECENT CHAPTER RECAPS (LAST 3 FOR CONTINUITY) ===",
        json.dumps(recent_recaps, ensure_ascii=False, indent=2),
        "",
        "=== CURRENT BATCH CHAPTERS ===",
        _format_chapters_prompt(batch_chapters),
    ]
    return "\n".join(parts)


def _usage_to_tuple(usage: dict[str, int]) -> tuple[int, ...]:
    """Convert llm_client usage dict to (input, output, thought[, cached_input[, cache_write_input]]) tuple."""
    u_in = int(usage.get("input", 0))
    u_out = int(usage.get("output", 0))
    u_thought = int(usage.get("thought", 0))
    cached = int(usage.get("cached_input", 0))
    cache_write = int(usage.get("cache_write_input", 0))
    if cache_write > 0:
        return (u_in, u_out, u_thought, cached, cache_write)
    if cached > 0:
        return (u_in, u_out, u_thought, cached)
    return (u_in, u_out, u_thought)


def _parallel_recap_note(skip_recaps: bool) -> str:
    """Return prompt instruction suffix when recaps are handled in parallel."""
    if not skip_recaps:
        return ""
    return (
        "\n\n[PARALLEL RECAPS ACTIVE]\n"
        "Chapter recaps have already been generated separately. "
        "Return `chapter_recaps: []` and focus purely on world_profile, characters, hierarchies, and lore."
    )


def extract_story_bible(
    client: genai.Client | None,
    chapters: list[dict],
    model: str = MODEL,
    provider: str = "gemini",
    base_url: str | None = None,
    skip_recaps: bool = False,
    service_tier: str = "standard",
    source_lang: str = "zh",
    seed_glossary_prompt: str = "",
    target_lang: str = "en",
) -> tuple[StoryBible, tuple[int, ...]]:
    """Run Pass 1 Story Bible extraction with ThinkingLevel.HIGH (or provider thinking)."""
    sys_inst = build_system_instruction(source_lang, target_lang) + _parallel_recap_note(skip_recaps)
    prompt = _format_chapters_prompt(chapters)
    if seed_glossary_prompt and seed_glossary_prompt.strip():
        prompt = f"{seed_glossary_prompt.strip()}\n\n{prompt}"

    if provider == "anthropic":
        ant_client = llm_client.get_anthropic_client(base_url=base_url)
        bible, usage = llm_client.call_anthropic_json(
            ant_client,
            model=model,
            system_instruction=sys_inst,
            prompt=prompt,
            schema_cls=StoryBible,
            thinking_level="HIGH",
        )
        return bible, _usage_to_tuple(usage)

    if provider != "gemini":
        oai_client = llm_client.get_openai_client(provider, base_url=base_url)
        bible, usage = llm_client.call_openai_json(
            oai_client,
            provider=provider,
            model=model,
            system_instruction=sys_inst,
            prompt=prompt,
            schema_cls=StoryBible,
            enable_thinking=(provider not in ("openrouter", "openai")),
        )
        return bible, _usage_to_tuple(usage)

    assert client is not None
    response = _generate_content_with_backoff(
        client,
        model=model,
        contents=prompt,
        config=_build_gemini_config(
            service_tier=service_tier,
            system_instruction=sys_inst,
            temperature=0.2,
            response_mime_type="application/json",
            response_schema=StoryBible,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.HIGH,
            ),
        ),
    )

    if isinstance(response.parsed, StoryBible):
        bible = response.parsed
    elif response.text:
        bible = StoryBible.model_validate_json(response.text)
    else:
        raise RuntimeError("Model returned an empty StoryBible response.")

    return bible, _extract_tokens(response)


def extract_story_bible_delta(
    client: genai.Client | None,
    bible: StoryBible,
    batch_chapters: list[dict],
    model: str = MODEL,
    thinking_level: types.ThinkingLevel = types.ThinkingLevel.MEDIUM,
    provider: str = "gemini",
    base_url: str | None = None,
    skip_recaps: bool = False,
    service_tier: str = "standard",
    source_lang: str = "zh",
    target_lang: str = "en",
) -> tuple[StoryBibleDelta, tuple[int, ...]]:
    """Run Pass 1 delta extraction for subsequent batches with configurable thinking level."""
    sys_inst = build_delta_system_instruction(source_lang, target_lang) + _parallel_recap_note(skip_recaps)
    prompt = _format_delta_prompt(bible, batch_chapters)

    if provider == "anthropic":
        ant_client = llm_client.get_anthropic_client(base_url=base_url)
        delta, usage = llm_client.call_anthropic_json(
            ant_client,
            model=model,
            system_instruction=sys_inst,
            prompt=prompt,
            schema_cls=StoryBibleDelta,
            thinking_level=thinking_level.value,
        )
        return delta, _usage_to_tuple(usage)

    if provider != "gemini":
        oai_client = llm_client.get_openai_client(provider, base_url=base_url)
        enable_thinking = (
            False
            if provider in ("openrouter", "openai")
            else (True if provider == "local" else (thinking_level == types.ThinkingLevel.HIGH))
        )
        delta, usage = llm_client.call_openai_json(
            oai_client,
            provider=provider,
            model=model,
            system_instruction=sys_inst,
            prompt=prompt,
            schema_cls=StoryBibleDelta,
            enable_thinking=enable_thinking,
        )
        return delta, _usage_to_tuple(usage)

    assert client is not None
    response = _generate_content_with_backoff(
        client,
        model=model,
        contents=prompt,
        config=_build_gemini_config(
            service_tier=service_tier,
            system_instruction=sys_inst,
            temperature=0.2,
            response_mime_type="application/json",
            response_schema=StoryBibleDelta,
            thinking_config=types.ThinkingConfig(
                thinking_level=thinking_level,
            ),
        ),
    )

    if isinstance(response.parsed, StoryBibleDelta):
        delta = response.parsed
    elif response.text:
        delta = StoryBibleDelta.model_validate_json(response.text)
    else:
        raise RuntimeError("Model returned an empty StoryBibleDelta response.")

    return delta, _extract_tokens(response)


def _append_unique_aliases(existing: CharacterEntry, candidates: list[str]) -> None:
    """Append non-empty aliases to a locked character without duplicates."""
    seen = {a.strip() for a in existing.aliases if a.strip()}
    zh_self = existing.zh.strip()
    for alias in candidates:
        cleaned = alias.strip()
        if cleaned and cleaned != zh_self and cleaned not in seen:
            existing.aliases.append(cleaned)
            seen.add(cleaned)


def _resolve_first_appearance(raw_val: Any, batch_start: int | None = None) -> int:
    """Resolve first_appearance_chapter, defaulting to batch's earliest chapter when unset."""
    try:
        val = int(raw_val) if raw_val is not None else 1
    except (TypeError, ValueError):
        val = 1
    if val <= 1 and batch_start is not None and batch_start > 1:
        return int(batch_start)
    return max(1, val)


def _merge_evolution_notes(existing: CharacterEntry, incoming: Any) -> None:
    """Merge incoming evolution_notes into existing character cleanly without duplicates."""
    combined = list(existing.evolution_notes or [])
    if isinstance(incoming, list):
        combined.extend(incoming)
    existing.evolution_notes = _clean_evolution_notes(combined)


def merge_story_bible_delta(
    bible: StoryBible,
    delta: StoryBibleDelta,
    source_lang: str = "zh",
    *,
    batch_start_chapter: int | None = None,
) -> StoryBible:
    """Deterministically merge a StoryBibleDelta into the locked StoryBible."""
    merged = bible.model_copy(deep=True)

    inferred_batch_start: int | None = None
    if batch_start_chapter is not None:
        try:
            cand = int(batch_start_chapter)
            if cand >= 1:
                inferred_batch_start = cand
        except (TypeError, ValueError):
            inferred_batch_start = None
    if inferred_batch_start is None:
        recap_indices = [
            int(r.index) for r in delta.chapter_recaps if int(r.index) >= 1
        ]
        if recap_indices:
            inferred_batch_start = min(recap_indices)

    # 1. Discovered topics (preserve existing world_profile fields untouched, enforce hard cap)
    existing_topics = {
        t.strip().lower() for t in merged.world_profile.discovered_topics if t.strip()
    }
    for topic in delta.new_discovered_topics:
        if len(merged.world_profile.discovered_topics) >= MAX_DISCOVERED_TOPICS:
            break
        cleaned = topic.strip()
        if cleaned and cleaned.lower() not in existing_topics:
            merged.world_profile.discovered_topics.append(cleaned)
            existing_topics.add(cleaned.lower())

    # 2. Characters (never overwrite locked zh -> en; backfill unknown gender/voice/pronunciation, merge aliases & evolution)
    char_by_zh = {c.zh.strip(): c for c in merged.characters if c.zh.strip()}
    for new_char in delta.new_characters:
        zh = new_char.zh.strip()
        if not zh:
            continue
        if zh in char_by_zh:
            existing_char = char_by_zh[zh]
            _append_unique_aliases(existing_char, new_char.aliases)
            if (
                existing_char.gender == "unknown"
                and new_char.gender in ("male", "female", "neutral")
            ):
                existing_char.gender = new_char.gender
            if not existing_char.speech_style.strip() and new_char.speech_style.strip():
                existing_char.speech_style = new_char.speech_style.strip()
            if not existing_char.pronunciation.strip() and new_char.pronunciation.strip():
                existing_char.pronunciation = new_char.pronunciation.strip()
            _merge_evolution_notes(existing_char, new_char.evolution_notes)
        else:
            cleaned_aliases: list[str] = []
            seen_aliases: set[str] = set()
            for alias in new_char.aliases:
                a = alias.strip()
                if a and a != zh and a not in seen_aliases:
                    cleaned_aliases.append(a)
                    seen_aliases.add(a)
            first_ch = _resolve_first_appearance(
                new_char.first_appearance_chapter,
                batch_start=inferred_batch_start,
            )
            char_entry = CharacterEntry(
                zh=zh,
                en=new_char.en.strip(),
                aliases=cleaned_aliases,
                gender=new_char.gender,
                role=new_char.role,
                address_notes=new_char.address_notes,
                speech_style=new_char.speech_style.strip(),
                first_appearance_chapter=first_ch,
                pronunciation=new_char.pronunciation.strip(),
                evolution_notes=_clean_evolution_notes(new_char.evolution_notes),
            )
            merged.characters.append(char_entry)
            char_by_zh[zh] = char_entry

    for alias_update in delta.character_alias_updates:
        zh = alias_update.zh.strip()
        if zh in char_by_zh:
            _append_unique_aliases(char_by_zh[zh], alias_update.new_aliases)

    # 3. Hierarchies (merge tiers without duplicating zh, preserving locked zh -> en)
    ladder_by_name = {h.name.strip().lower(): h for h in merged.hierarchies if h.name.strip()}
    for delta_ladder in delta.new_hierarchies:
        ladder_name = delta_ladder.name.strip()
        if not ladder_name:
            continue
        key = ladder_name.lower()
        if key in ladder_by_name:
            target = ladder_by_name[key]
            existing_tier_zh = {t.zh.strip() for t in target.tiers if t.zh.strip()}
            for tier in delta_ladder.tiers:
                tier_zh = tier.zh.strip()
                if tier_zh and tier_zh not in existing_tier_zh:
                    target.tiers.append(
                        HierarchyTier(order=tier.order, zh=tier_zh, en=tier.en.strip())
                    )
                    existing_tier_zh.add(tier_zh)
            target.tiers.sort(key=lambda t: t.order)
        else:
            unique_tiers: list[HierarchyTier] = []
            seen_tier_zh: set[str] = set()
            for tier in delta_ladder.tiers:
                tier_zh = tier.zh.strip()
                if tier_zh and tier_zh not in seen_tier_zh:
                    unique_tiers.append(
                        HierarchyTier(order=tier.order, zh=tier_zh, en=tier.en.strip())
                    )
                    seen_tier_zh.add(tier_zh)
            unique_tiers.sort(key=lambda t: t.order)
            new_ladder = HierarchyLadder(name=ladder_name, tiers=unique_tiers)
            merged.hierarchies.append(new_ladder)
            ladder_by_name[key] = new_ladder

    # 4. Lore entries (never overwrite locked zh -> en; populate first_appearance_chapter & pronunciation)
    lore_by_zh = {e.zh.strip(): e for e in merged.lore_entries if e.zh.strip()}
    for entry in delta.new_lore_entries:
        zh = entry.zh.strip()
        if not zh:
            continue
        if zh in lore_by_zh:
            existing_lore = lore_by_zh[zh]
            if not existing_lore.pronunciation.strip() and entry.pronunciation.strip():
                existing_lore.pronunciation = entry.pronunciation.strip()
        else:
            first_ch = _resolve_first_appearance(
                entry.first_appearance_chapter,
                batch_start=inferred_batch_start,
            )
            new_lore = LoreEntry(
                topic=entry.topic.strip(),
                zh=zh,
                en=entry.en.strip(),
                usage_note=entry.usage_note,
                first_appearance_chapter=first_ch,
                pronunciation=entry.pronunciation.strip(),
            )
            merged.lore_entries.append(new_lore)
            lore_by_zh[zh] = new_lore

    # 5. Relationships (preserve chapter-versioned evolution; dedupe by (source, target, chapter))
    rel_by_key: dict[tuple[str, str, int], RelationshipEntry] = {}
    for r in merged.relationships:
        src_clean = r.source.strip()
        tgt_clean = r.target.strip()
        if not src_clean or not tgt_clean:
            continue
        try:
            r_ch = max(1, int(r.chapter or 1))
        except (TypeError, ValueError):
            r_ch = 1
        rel_by_key[(src_clean.lower(), tgt_clean.lower(), r_ch)] = r

    for rel in delta.relationships:
        src = rel.source.strip()
        tgt = rel.target.strip()
        if not src or not tgt:
            continue
        relation = rel.relation.strip()
        addr = rel.address_form.strip()
        reg = rel.register.strip()
        rel_ch = _resolve_first_appearance(
            rel.chapter,
            batch_start=inferred_batch_start,
        )
        triple_key = (src.lower(), tgt.lower(), rel_ch)
        if triple_key in rel_by_key:
            existing_rel = rel_by_key[triple_key]
            if not existing_rel.relation.strip() and relation:
                existing_rel.relation = relation
            if addr and (
                not existing_rel.address_form.strip()
                or len(addr) > len(existing_rel.address_form.strip())
            ):
                existing_rel.address_form = addr
            if reg and (
                not existing_rel.register.strip()
                or len(reg) > len(existing_rel.register.strip())
            ):
                existing_rel.register = reg
        else:
            new_rel = RelationshipEntry(
                source=src,
                target=tgt,
                relation=relation,
                address_form=addr,
                register=reg,
                chapter=rel_ch,
            )
            merged.relationships.append(new_rel)
            rel_by_key[triple_key] = new_rel
    merged.relationships.sort(key=lambda r: (r.chapter, r.source, r.target))

    # 6. Chapter recaps (deduplicate by index, sort by index)
    recaps_by_index = {r.index: r for r in merged.chapter_recaps}
    for recap in delta.chapter_recaps:
        if recap.index not in recaps_by_index:
            recaps_by_index[recap.index] = recap
    merged.chapter_recaps = [recaps_by_index[idx] for idx in sorted(recaps_by_index)]

    return sanitize_story_bible(merged, source_lang=source_lang)


_ASCII_WORD_TERM_RE = re.compile(r"^[A-Za-z0-9\u00C0-\u024F'’\- ]+$")
_QUOTED_PHRASE_RE = re.compile(r"['\"“‘「『]([^'\"”’」』]{1,60})['\"”’」』]")
_REGISTER_KEYWORDS: tuple[str, ...] = (
    "deferential",
    "respectful",
    "honorific",
    "formal",
    "polite",
    "casual",
    "informal",
    "intimate",
    "blunt",
    "hostile",
    "cold",
    "affectionate",
    "playful",
    "subservient",
    "arrogant",
)
_RELATION_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("master", "master_disciple"),
    ("teacher", "master_disciple"),
    ("mentor", "mentor"),
    ("disciple", "master_disciple"),
    ("apprentice", "master_disciple"),
    ("senior brother", "sect_siblings"),
    ("junior brother", "sect_siblings"),
    ("senior sister", "sect_siblings"),
    ("junior sister", "sect_siblings"),
    ("brother", "siblings_or_peers"),
    ("sister", "siblings_or_peers"),
    ("elder", "elder_junior"),
    ("patriarch", "sect_hierarchy"),
    ("emperor", "ruler_subject"),
    ("empress", "ruler_subject"),
    ("lord", "lord_retainer"),
    ("lady", "lord_retainer"),
    ("servant", "lord_retainer"),
    ("rival", "rival"),
    ("enemy", "enemy"),
    ("nemesis", "enemy"),
    ("wife", "spouse"),
    ("husband", "spouse"),
    ("lover", "romantic"),
    ("father", "family"),
    ("mother", "family"),
    ("son", "family"),
    ("daughter", "family"),
    ("friend", "friend"),
    ("ally", "ally"),
    ("peer", "peer"),
)
_ROLE_GROUP_SYNONYMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("elders", ("elder", "patriarch", "sect leader", "grand elder")),
    ("elder", ("elder", "patriarch")),
    ("disciples", ("disciple", "student", "apprentice", "junior")),
    ("masters", ("master", "teacher", "mentor", "sect leader")),
    ("master", ("master", "teacher", "mentor")),
    ("peers", ("friend", "ally", "companion", "peer", "disciple", "rival", "colleague")),
    ("friends", ("friend", "ally", "companion")),
    ("seniors", ("senior", "elder", "master")),
    ("juniors", ("junior", "disciple", "apprentice")),
)


def _as_bible_dict(bible: Any) -> dict[str, Any]:
    """Convert a StoryBible model or dict into a plain dict cleanly."""
    if hasattr(bible, "model_dump"):
        return bible.model_dump()
    return bible if isinstance(bible, dict) else {}


def _name_matches_text(name: str, text: str) -> bool:
    """Match a character/term name against text using word boundaries for Latin strings."""
    cleaned = str(name or "").strip()
    if len(cleaned) < 2 or not text:
        return False
    if _ASCII_WORD_TERM_RE.fullmatch(cleaned):
        return bool(
            re.search(
                r"(?<!\w)" + re.escape(cleaned) + r"(?!\w)",
                text,
                re.IGNORECASE,
            )
        )
    return cleaned in text


def _infer_first_chapter_from_chapters(
    terms: list[str],
    sorted_chapters: list[tuple[int, str]],
) -> int:
    """Return earliest chapter index where any term appears in sorted_chapters, or 1."""
    valid_terms = [t.strip() for t in terms if str(t or "").strip()]
    if not valid_terms or not sorted_chapters:
        return 1
    for ch_idx, blob in sorted_chapters:
        for term in valid_terms:
            if _name_matches_text(term, blob) or (len(term) == 1 and term in blob):
                return ch_idx
    return 1


def _effective_first_appearance(
    entry: dict[str, Any],
    *,
    terms: list[str],
    sorted_chapters: list[tuple[int, str]],
    fallback_default: int = 1,
) -> int:
    """Resolve an entry's first_appearance_chapter honoring explicit values and optional chapter scan."""
    raw = entry.get("first_appearance_chapter")
    if raw is not None:
        try:
            return max(1, int(raw))
        except (TypeError, ValueError):
            pass
    if sorted_chapters:
        return _infer_first_chapter_from_chapters(terms, sorted_chapters)
    return max(1, int(fallback_default))


def build_spoiler_safe_tooltips(
    bible: dict[str, Any],
    chapter_index: int,
    *,
    chapters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return spoiler-safe tooltip entries strictly filtered to <= chapter_index."""
    data = _as_bible_dict(bible)
    ch_limit = int(chapter_index)

    sorted_chapters: list[tuple[int, str]] = []
    if isinstance(chapters, list):
        for ch in chapters:
            if not isinstance(ch, dict) or "index" not in ch:
                continue
            try:
                idx = int(ch["index"])
            except (TypeError, ValueError):
                continue
            blob = f"{ch.get('title', '')}\n{ch.get('text', '')}"
            sorted_chapters.append((idx, blob))
        sorted_chapters.sort(key=lambda item: item[0])

    # Determine effective first appearance of every character first (for spoiler-safe relationship filtering)
    char_records: list[tuple[dict[str, Any], int, set[str]]] = []
    char_first_by_token: dict[str, int] = {}

    for char in data.get("characters") or []:
        if not isinstance(char, dict):
            continue
        zh = str(char.get("zh") or "").strip()
        en = str(char.get("en") or "").strip()
        if not zh and not en:
            continue
        aliases = [str(a).strip() for a in (char.get("aliases") or []) if str(a).strip()]
        first_ch = _effective_first_appearance(
            char,
            terms=[zh, en, *aliases],
            sorted_chapters=sorted_chapters,
        )
        tokens: set[str] = set()
        for tok in (zh, en, *aliases):
            if tok:
                tokens.add(tok.lower())
                if tok.lower() not in char_first_by_token or first_ch < char_first_by_token[tok.lower()]:
                    char_first_by_token[tok.lower()] = first_ch
        char_records.append((char, first_ch, tokens))

    # Filter relationships strictly to chapter <= ch_limit AND both known endpoints <= ch_limit,
    # keeping only the latest chapter state per (source, target) pair up to ch_limit.
    latest_rel_by_pair: dict[tuple[str, str], tuple[int, int, dict[str, Any]]] = {}
    for pos, rel in enumerate(data.get("relationships") or []):
        if not isinstance(rel, dict):
            continue
        src = str(rel.get("source") or "").strip()
        tgt = str(rel.get("target") or "").strip()
        if not src or not tgt:
            continue
        try:
            rel_ch = max(1, int(rel.get("chapter", 1) or 1))
        except (TypeError, ValueError):
            rel_ch = 1
        if rel_ch > ch_limit:
            continue
        src_first = char_first_by_token.get(src.lower())
        tgt_first = char_first_by_token.get(tgt.lower())
        if (src_first is not None and src_first > ch_limit) or (
            tgt_first is not None and tgt_first > ch_limit
        ):
            continue
        rel_obj = {
            "source": src,
            "target": tgt,
            "relation": str(rel.get("relation") or "").strip(),
            "address_form": str(rel.get("address_form") or "").strip(),
            "register": str(rel.get("register") or "").strip(),
            "chapter": rel_ch,
        }
        pair_key = (src.lower(), tgt.lower())
        prev = latest_rel_by_pair.get(pair_key)
        if prev is None or rel_ch > prev[0] or (rel_ch == prev[0] and pos >= prev[1]):
            latest_rel_by_pair[pair_key] = (rel_ch, pos, rel_obj)

    safe_relationships: list[dict[str, Any]] = [
        item[2]
        for item in sorted(
            latest_rel_by_pair.values(),
            key=lambda x: (x[0], x[2]["source"], x[2]["target"]),
        )
    ]

    terms_out: list[dict[str, Any]] = []

    # 1. Characters
    for char, first_ch, tokens in char_records:
        if first_ch > ch_limit:
            continue
        zh = str(char.get("zh") or "").strip()
        en = str(char.get("en") or "").strip()
        aliases = [str(a).strip() for a in (char.get("aliases") or []) if str(a).strip()]
        role = str(char.get("role") or "").strip()
        addr = str(char.get("address_notes") or "").strip()
        if role and addr:
            summary = f"{role} — {addr}"
        else:
            summary = role or addr

        safe_evolution: list[dict[str, Any]] = []
        for note_item in _clean_evolution_notes(char.get("evolution_notes") or []):
            if int(note_item["chapter"]) <= ch_limit:
                safe_evolution.append(
                    {"chapter": int(note_item["chapter"]), "note": str(note_item["note"])}
                )

        char_rels = [
            dict(r)
            for r in safe_relationships
            if r["source"].lower() in tokens or r["target"].lower() in tokens
        ]

        terms_out.append(
            {
                "term": en or zh,
                "source": zh,
                "category": "character",
                "summary": summary,
                "gender": str(char.get("gender") or "unknown").strip(),
                "speech_style": str(char.get("speech_style") or "").strip(),
                "pronunciation": str(char.get("pronunciation") or "").strip(),
                "first_appearance_chapter": first_ch,
                "aliases": aliases,
                "relationships": char_rels,
                "evolution": safe_evolution,
            }
        )

    # 2. Lore entries
    for entry in data.get("lore_entries") or []:
        if not isinstance(entry, dict):
            continue
        zh = str(entry.get("zh") or "").strip()
        en = str(entry.get("en") or "").strip()
        if not zh and not en:
            continue
        first_ch = _effective_first_appearance(
            entry,
            terms=[zh, en],
            sorted_chapters=sorted_chapters,
        )
        if first_ch > ch_limit:
            continue
        topic = str(entry.get("topic") or "lore").strip()
        usage = str(entry.get("usage_note") or "").strip()
        terms_out.append(
            {
                "term": en or zh,
                "source": zh,
                "category": "lore",
                "summary": usage or topic,
                "gender": "",
                "speech_style": "",
                "pronunciation": str(entry.get("pronunciation") or "").strip(),
                "first_appearance_chapter": first_ch,
                "aliases": [],
                "relationships": [],
                "evolution": [],
            }
        )

    # 3. Hierarchy tiers
    for ladder in data.get("hierarchies") or []:
        if not isinstance(ladder, dict):
            continue
        ladder_name = str(ladder.get("name") or "").strip()
        ladder_first = ladder.get("first_appearance_chapter")
        tiers = sorted(
            [t for t in (ladder.get("tiers") or []) if isinstance(t, dict)],
            key=lambda t: int(t.get("order", 0)),
        )
        for tier in tiers:
            zh = str(tier.get("zh") or "").strip()
            en = str(tier.get("en") or "").strip()
            if not zh and not en:
                continue
            tier_for_first = dict(tier)
            if "first_appearance_chapter" not in tier_for_first and ladder_first is not None:
                tier_for_first["first_appearance_chapter"] = ladder_first
            first_ch = _effective_first_appearance(
                tier_for_first,
                terms=[zh, en],
                sorted_chapters=sorted_chapters,
            )
            if first_ch > ch_limit:
                continue
            order = int(tier.get("order", 0))
            summary = f"{ladder_name} (Tier {order})" if ladder_name else f"Tier {order}"
            terms_out.append(
                {
                    "term": en or zh,
                    "source": zh,
                    "category": "hierarchy",
                    "summary": summary,
                    "gender": "",
                    "speech_style": "",
                    "pronunciation": str(tier.get("pronunciation") or "").strip(),
                    "first_appearance_chapter": first_ch,
                    "aliases": [],
                    "relationships": [],
                    "evolution": [],
                }
            )

    return {"chapter": ch_limit, "terms": terms_out}


def _infer_register_from_text(text: str) -> str:
    """Extract speech register hints from address_notes or speech_style."""
    lower = (text or "").lower()
    found = [kw for kw in _REGISTER_KEYWORDS if re.search(rf"\b{re.escape(kw)}\b", lower)]
    return ", ".join(found[:2])


def _infer_relation_from_text(text: str) -> str:
    """Extract a concise relation tag from address_notes or role text."""
    lower = (text or "").lower()
    for kw, label in _RELATION_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", lower):
            return label
    return "associated"


def _extract_address_form_snippet(clause: str) -> str:
    """Extract a quoted form of address or a concise cleaned clause."""
    m = _QUOTED_PHRASE_RE.search(clause)
    if m:
        return m.group(1).strip()
    m_as = re.search(
        r"(?:addressed|called|referred to)\s+as\s+([^,;:.]+?)(?:\s+by\b|$)",
        clause,
        re.IGNORECASE,
    )
    if m_as:
        return m_as.group(1).strip(" '\"")
    m_called = re.search(
        r"\bcalled\s+([^,;:.]+?)\s+by\b",
        clause,
        re.IGNORECASE,
    )
    if m_called:
        return m_called.group(1).strip(" '\"")
    cleaned = re.sub(r"\s+", " ", clause).strip()
    return cleaned[:80]


def build_relationship_graph(
    bible: dict[str, Any],
    current_chapter: int | None = None,
) -> dict[str, Any]:
    """Build character graph (nodes, dyadic edges with address_notes fallback, and chapter timeline).

    When `current_chapter` is provided, filters nodes, edges, and timeline to `chapter <= current_chapter`
    and selects the latest state per `(source, target)` pair up to `current_chapter`.
    """
    data = _as_bible_dict(bible)
    ch_limit = int(current_chapter) if current_chapter is not None else None

    all_nodes: list[dict[str, Any]] = []
    seen_node_ids: set[str] = set()
    char_lookup: dict[str, str] = {}
    node_meta_by_id: dict[str, dict[str, Any]] = {}
    char_raw_by_id: dict[str, dict[str, Any]] = {}

    for char in data.get("characters") or []:
        if not isinstance(char, dict):
            continue
        zh = str(char.get("zh") or "").strip()
        en = str(char.get("en") or "").strip()
        node_id = zh or en
        if not node_id or node_id in seen_node_ids:
            continue
        seen_node_ids.add(node_id)
        aliases = [str(a).strip() for a in (char.get("aliases") or []) if str(a).strip()]
        try:
            first_ch = max(1, int(char.get("first_appearance_chapter", 1) or 1))
        except (TypeError, ValueError):
            first_ch = 1
        node = {
            "id": node_id,
            "label": en or zh,
            "source": zh,
            "role": str(char.get("role") or "").strip(),
            "gender": str(char.get("gender") or "unknown").strip(),
            "first_appearance_chapter": first_ch,
            "aliases": aliases,
            "speech_style": str(char.get("speech_style") or "").strip(),
            "pronunciation": str(char.get("pronunciation") or "").strip(),
        }
        all_nodes.append(node)
        node_meta_by_id[node_id] = node
        char_raw_by_id[node_id] = char
        for tok in (zh, en, *aliases):
            if tok:
                char_lookup.setdefault(tok.lower(), node_id)

    nodes = (
        [n for n in all_nodes if n["first_appearance_chapter"] <= ch_limit]
        if ch_limit is not None
        else all_nodes
    )

    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, int]] = set()
    raw_relationships = [
        r for r in (data.get("relationships") or []) if isinstance(r, dict)
    ]

    if raw_relationships:
        if ch_limit is not None:
            latest_by_pair: dict[tuple[str, str], tuple[int, int, dict[str, Any]]] = {}
            for pos, rel in enumerate(raw_relationships):
                raw_src = str(rel.get("source") or "").strip()
                raw_tgt = str(rel.get("target") or "").strip()
                if not raw_src or not raw_tgt:
                    continue
                src_id = char_lookup.get(raw_src.lower(), raw_src)
                tgt_id = char_lookup.get(raw_tgt.lower(), raw_tgt)
                try:
                    ch_num = max(1, int(rel.get("chapter", 1) or 1))
                except (TypeError, ValueError):
                    ch_num = 1
                if ch_num > ch_limit:
                    continue
                src_meta = node_meta_by_id.get(src_id)
                tgt_meta = node_meta_by_id.get(tgt_id)
                if (src_meta and src_meta["first_appearance_chapter"] > ch_limit) or (
                    tgt_meta and tgt_meta["first_appearance_chapter"] > ch_limit
                ):
                    continue
                edge_obj = {
                    "source": src_id,
                    "target": tgt_id,
                    "relation": str(rel.get("relation") or "").strip(),
                    "address_form": str(rel.get("address_form") or "").strip(),
                    "register": str(rel.get("register") or "").strip(),
                    "chapter": ch_num,
                }
                pair_key = (src_id.lower(), tgt_id.lower())
                prev = latest_by_pair.get(pair_key)
                if prev is None or ch_num > prev[0] or (ch_num == prev[0] and pos >= prev[1]):
                    latest_by_pair[pair_key] = (ch_num, pos, edge_obj)
            edges = [
                item[2]
                for item in sorted(
                    latest_by_pair.values(),
                    key=lambda x: (x[0], x[2]["source"], x[2]["target"]),
                )
            ]
        else:
            for rel in raw_relationships:
                raw_src = str(rel.get("source") or "").strip()
                raw_tgt = str(rel.get("target") or "").strip()
                if not raw_src or not raw_tgt:
                    continue
                src_id = char_lookup.get(raw_src.lower(), raw_src)
                tgt_id = char_lookup.get(raw_tgt.lower(), raw_tgt)
                try:
                    ch_num = max(1, int(rel.get("chapter", 1) or 1))
                except (TypeError, ValueError):
                    ch_num = 1
                edge_key = (src_id.lower(), tgt_id.lower(), ch_num)
                if edge_key in seen_edges:
                    continue
                seen_edges.add(edge_key)
                edges.append(
                    {
                        "source": src_id,
                        "target": tgt_id,
                        "relation": str(rel.get("relation") or "").strip(),
                        "address_form": str(rel.get("address_form") or "").strip(),
                        "register": str(rel.get("register") or "").strip(),
                        "chapter": ch_num,
                    }
                )
            edges.sort(key=lambda e: (e["chapter"], e["source"], e["target"]))
    else:
        # Fallback: infer dyadic edges from character address_notes so existing Story Bibles render rich graphs
        inferred_pairs: set[tuple[str, str]] = set()

        def _add_inferred(
            src_id: str,
            tgt_id: str,
            clause: str,
            fallback_style: str = "",
        ) -> None:
            if src_id == tgt_id:
                return
            pair = (src_id.lower(), tgt_id.lower())
            if pair in inferred_pairs:
                return
            inferred_pairs.add(pair)
            src_ch = node_meta_by_id[src_id]["first_appearance_chapter"]
            tgt_ch = node_meta_by_id[tgt_id]["first_appearance_chapter"]
            edges.append(
                {
                    "source": src_id,
                    "target": tgt_id,
                    "relation": _infer_relation_from_text(clause),
                    "address_form": _extract_address_form_snippet(clause),
                    "register": _infer_register_from_text(f"{clause} {fallback_style}"),
                    "chapter": max(src_ch, tgt_ch),
                }
            )

        for node in nodes:
            a_id = node["id"]
            raw_char = char_raw_by_id[a_id]
            addr_notes = str(raw_char.get("address_notes") or "").strip()
            if not addr_notes:
                continue
            clauses = [
                c.strip() for c in re.split(r"[;；。\n]+", addr_notes) if c.strip()
            ]
            matched_direct_for_char = False
            for clause in clauses:
                clause_lower = clause.lower()
                clause_matched_other = False
                for other in nodes:
                    b_id = other["id"]
                    if b_id == a_id:
                        continue
                    candidate_names = [other["label"], other["source"], *other["aliases"]]
                    matched_name = next(
                        (nm for nm in candidate_names if _name_matches_text(nm, clause)),
                        None,
                    )
                    if not matched_name:
                        continue
                    clause_matched_other = True
                    matched_direct_for_char = True
                    esc_nm = re.escape(matched_name.lower())
                    if re.search(rf"\bby\s+(?:the\s+)?{esc_nm}\b", clause_lower):
                        _add_inferred(b_id, a_id, clause, other["speech_style"])
                    else:
                        _add_inferred(a_id, b_id, clause, node["speech_style"])

                if not clause_matched_other:
                    # Match group/role phrases like "by elders", "by peers", "by disciples"
                    for group_kw, role_terms in _ROLE_GROUP_SYNONYMS:
                        if not re.search(rf"\bby\s+(?:his\s+|her\s+|the\s+)?{re.escape(group_kw)}\b", clause_lower):
                            continue
                        for other in nodes:
                            b_id = other["id"]
                            if b_id == a_id:
                                continue
                            other_role_lower = other["role"].lower()
                            if any(rt in other_role_lower for rt in role_terms):
                                _add_inferred(b_id, a_id, clause, other["speech_style"])
                                matched_direct_for_char = True
            if not matched_direct_for_char:
                # Secondary check against character role text (e.g., "Master of Lin Fan")
                role_text = node["role"]
                if role_text:
                    for other in nodes:
                        b_id = other["id"]
                        if b_id == a_id:
                            continue
                        candidate_names = [other["label"], other["source"], *other["aliases"]]
                        if any(_name_matches_text(nm, role_text) for nm in candidate_names):
                            _add_inferred(a_id, b_id, f"{role_text}: {addr_notes}", node["speech_style"])

    # Timeline: sorted chapter recaps + character evolution milestones
    recap_by_chapter: dict[int, str] = {}
    for recap in data.get("chapter_recaps") or []:
        if not isinstance(recap, dict) or "index" not in recap:
            continue
        try:
            idx = int(recap["index"])
        except (TypeError, ValueError):
            continue
        if ch_limit is not None and idx > ch_limit:
            continue
        recap_by_chapter[idx] = str(recap.get("recap") or "").strip()

    milestones_by_chapter: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for node in nodes:
        raw_char = char_raw_by_id[node["id"]]
        for ev in _clean_evolution_notes(raw_char.get("evolution_notes") or []):
            ev_ch = int(ev["chapter"])
            if ch_limit is not None and ev_ch > ch_limit:
                continue
            milestones_by_chapter[ev_ch].append(
                {
                    "character": node["label"],
                    "character_id": node["id"],
                    "source": node["source"],
                    "note": str(ev["note"]),
                }
            )

    all_chapters = sorted(set(recap_by_chapter.keys()) | set(milestones_by_chapter.keys()))
    timeline = [
        {
            "chapter": ch_idx,
            "recap": recap_by_chapter.get(ch_idx, ""),
            "milestones": milestones_by_chapter.get(ch_idx, []),
        }
        for ch_idx in all_chapters
    ]

    return {
        "nodes": nodes,
        "edges": edges,
        "timeline": timeline,
    }


def resolve_collisions(
    client: genai.Client | None,
    bible: StoryBible,
    collisions: dict[str, list[dict[str, str]]],
    model: str = MODEL,
    provider: str = "gemini",
    base_url: str | None = None,
    service_tier: str = "standard",
    source_lang: str = "zh",
    target_lang: str = "en",
) -> tuple[int, int, tuple[int, ...]]:
    """Run one targeted cleanup call to disambiguate colliding English terms."""
    sys_inst = build_collision_instruction(source_lang, target_lang)
    existing_en = sorted(
        {
            item["en"]
            for item in _iter_terminology_items(bible, include_characters=True)
            if item["en"]
        }
    )
    payload = {
        "collisions": [
            {"collision_key": en_key, "items": items}
            for en_key, items in collisions.items()
        ],
        "existing_english_terms": existing_en,
    }
    payload_str = json.dumps(payload, ensure_ascii=False, indent=2)

    if provider == "anthropic":
        ant_client = llm_client.get_anthropic_client(base_url=base_url)
        resolution, usage = llm_client.call_anthropic_json(
            ant_client,
            model=model,
            system_instruction=sys_inst,
            prompt=payload_str,
            schema_cls=CollisionResolution,
            thinking_level="MEDIUM",
        )
        tokens = _usage_to_tuple(usage)
    elif provider != "gemini":
        oai_client = llm_client.get_openai_client(provider, base_url=base_url)
        resolution, usage = llm_client.call_openai_json(
            oai_client,
            provider=provider,
            model=model,
            system_instruction=sys_inst,
            prompt=payload_str,
            schema_cls=CollisionResolution,
            enable_thinking=(provider == "local"),
        )
        tokens = _usage_to_tuple(usage)
    else:
        assert client is not None
        response = _generate_content_with_backoff(
            client,
            model=model,
            contents=payload_str,
            config=_build_gemini_config(
                service_tier=service_tier,
                system_instruction=sys_inst,
                temperature=0.2,
                response_mime_type="application/json",
                response_schema=CollisionResolution,
                thinking_config=types.ThinkingConfig(
                    thinking_level=types.ThinkingLevel.MEDIUM,
                ),
            ),
        )

        if isinstance(response.parsed, CollisionResolution):
            resolution = response.parsed
        elif response.text:
            resolution = CollisionResolution.model_validate_json(response.text)
        else:
            raise RuntimeError("Model returned an empty CollisionResolution response.")
        tokens = _extract_tokens(response)

    fixes_by_target: dict[tuple[str, str], str] = {}
    for fix in resolution.fixes:
        zh = fix.zh.strip()
        new_en = fix.new_en.strip()
        if zh and new_en:
            fixes_by_target[(fix.section, zh)] = new_en

    for char in bible.characters:
        zh = char.zh.strip()
        new_en = fixes_by_target.get(("character", zh)) or fixes_by_target.get(("all", zh))
        if new_en:
            char.en = new_en

    for ladder in bible.hierarchies:
        for tier in ladder.tiers:
            zh = tier.zh.strip()
            new_en = fixes_by_target.get(("hierarchy", zh)) or fixes_by_target.get(("all", zh))
            if new_en:
                tier.en = new_en

    for entry in bible.lore_entries:
        zh = entry.zh.strip()
        new_en = fixes_by_target.get(("lore", zh)) or fixes_by_target.get(("all", zh))
        if new_en:
            entry.en = new_en

    remaining = find_collisions(bible)
    resolved_count = max(0, len(collisions) - len(remaining))
    return resolved_count, len(remaining), tokens


def _is_high_risk_character_name(en_name: str) -> bool:
    """Return True if a character English name looks over-long, relational, or title-prefixed."""
    cleaned = en_name.strip()
    if not cleaned:
        return False
    if "'s" in cleaned.lower() or "’s" in cleaned.lower():
        return True
    if len(cleaned.split()) >= 3:
        return True
    return bool(CHARACTER_HIGH_RISK_TITLE_RE.search(cleaned))


def _extract_lint_slice(
    bible: StoryBible,
) -> tuple[dict[str, object], set[str], dict[str, set[str]], set[str]]:
    """Extract only the high-risk Story Bible slice for Pass 1.5 linting."""
    lore_slice: list[dict[str, str]] = []
    allowed_lore_zh: set[str] = set()
    for entry in bible.lore_entries:
        zh = entry.zh.strip()
        en = entry.en.strip()
        if zh and (len(zh) <= 2 or len(en.split()) >= 3):
            lore_slice.append(entry.model_dump())
            allowed_lore_zh.add(zh)

    alias_slice: list[dict[str, object]] = []
    allowed_short_aliases: dict[str, set[str]] = {}
    char_slice: list[dict[str, str]] = []
    allowed_char_zh: set[str] = set()
    for char in bible.characters:
        char_zh = char.zh.strip()
        char_en = char.en.strip()
        short_aliases = [
            a.strip() for a in char.aliases if a.strip() and len(a.strip()) <= 2
        ]
        if char_zh and short_aliases:
            alias_slice.append(
                {
                    "zh": char_zh,
                    "en": char_en,
                    "role": char.role,
                    "short_aliases": short_aliases,
                }
            )
            allowed_short_aliases[char_zh] = set(short_aliases)
        if char_zh and _is_high_risk_character_name(char_en):
            char_slice.append(
                {
                    "zh": char_zh,
                    "en": char_en,
                    "role": char.role,
                }
            )
            allowed_char_zh.add(char_zh)

    hierarchies_slice = [h.model_dump() for h in bible.hierarchies]
    existing_en = sorted(
        {
            item["en"]
            for item in _iter_terminology_items(bible, include_characters=True)
            if item["en"]
        }
    )

    payload = {
        "lore_entries_high_risk": lore_slice,
        "short_character_aliases": alias_slice,
        "characters_high_risk": char_slice,
        "hierarchies": hierarchies_slice,
        "existing_english_terms": existing_en,
    }
    return payload, allowed_lore_zh, allowed_short_aliases, allowed_char_zh


def apply_lint_patch(
    bible: StoryBible,
    patch: StoryBibleLintPatch,
    allowed_lore_zh: set[str],
    allowed_short_aliases: dict[str, set[str]],
    allowed_char_zh: set[str] | None = None,
) -> dict[str, int]:
    """Deterministically apply a Pass 1.5 lint patch to the Story Bible."""
    pruned_lore = 0
    pruned_aliases = 0
    refined_entries = 0

    # 1. Drop generic lore entries (restricted to the high-risk slice)
    drop_lore_set = {
        z.strip() for z in patch.drop_lore_zh if z.strip() and z.strip() in allowed_lore_zh
    }
    if drop_lore_set:
        kept_lore: list[LoreEntry] = []
        for entry in bible.lore_entries:
            if entry.zh.strip() in drop_lore_set:
                pruned_lore += 1
            else:
                kept_lore.append(entry)
        bible.lore_entries = kept_lore

    # 2. Prune generic short aliases (restricted to short aliases in slice)
    prune_map: dict[str, set[str]] = defaultdict(set)
    for item in patch.prune_aliases:
        c_zh = item.character_zh.strip()
        allowed_for_char = allowed_short_aliases.get(c_zh, set())
        for alias in item.remove_aliases:
            cleaned = alias.strip()
            if cleaned and cleaned in allowed_for_char:
                prune_map[c_zh].add(cleaned)

    if prune_map:
        for char in bible.characters:
            to_drop = prune_map.get(char.zh.strip())
            if not to_drop:
                continue
            kept_aliases: list[str] = []
            for alias in char.aliases:
                if alias.strip() in to_drop:
                    pruned_aliases += 1
                else:
                    kept_aliases.append(alias)
            char.aliases = kept_aliases

    # Build terminology collision guard across hierarchies and remaining lore_entries
    en_to_zh: dict[str, set[str]] = defaultdict(set)
    for ladder in bible.hierarchies:
        for tier in ladder.tiers:
            if tier.zh.strip() and tier.en.strip():
                en_to_zh[tier.en.strip().lower()].add(tier.zh.strip())
    for entry in bible.lore_entries:
        if entry.zh.strip() and entry.en.strip():
            en_to_zh[entry.en.strip().lower()].add(entry.zh.strip())

    def _causes_en_collision(allowed_zh: set[str], new_en: str) -> bool:
        owners = en_to_zh.get(new_en.lower(), set())
        return bool(owners - allowed_zh)

    # 3. Refine over-embellished lore English locks
    lore_by_zh = {e.zh.strip(): e for e in bible.lore_entries if e.zh.strip()}
    for ref in patch.refine_lore:
        zh = ref.zh.strip()
        new_en = ref.new_en.strip()
        if not zh or not new_en or zh not in allowed_lore_zh or zh not in lore_by_zh:
            continue
        entry = lore_by_zh[zh]
        old_en = entry.en.strip()
        if new_en == old_en or _causes_en_collision({zh}, new_en):
            continue
        if old_en:
            en_to_zh[old_en.lower()].discard(zh)
        entry.en = new_en
        en_to_zh[new_en.lower()].add(zh)
        refined_entries += 1

    # 4. Patch bare/ambiguous hierarchy tiers
    ladder_by_name = {h.name.strip().lower(): h for h in bible.hierarchies if h.name.strip()}
    for hp in patch.patch_hierarchy_tiers:
        ladder = ladder_by_name.get(hp.ladder_name.strip().lower())
        if ladder is None:
            continue
        old_zh = hp.old_zh.strip()
        if not old_zh:
            continue
        existing_tier_zh = {t.zh.strip() for t in ladder.tiers if t.zh.strip()}
        for tier in ladder.tiers:
            if tier.zh.strip() != old_zh:
                continue
            target_zh = hp.new_zh.strip() or old_zh
            target_en = hp.new_en.strip() or tier.en.strip()
            if not target_zh or not target_en:
                continue
            if target_zh == old_zh and target_en == tier.en.strip():
                continue
            if target_zh != old_zh and target_zh in existing_tier_zh:
                continue
            if _causes_en_collision({old_zh, target_zh}, target_en):
                continue
            if tier.en.strip():
                en_to_zh[tier.en.strip().lower()].discard(old_zh)
            if target_zh != old_zh:
                existing_tier_zh.discard(old_zh)
                existing_tier_zh.add(target_zh)
            tier.zh = target_zh
            tier.en = _normalize_brackets(target_en).strip()
            en_to_zh[tier.en.lower()].add(target_zh)
            refined_entries += 1
            break

    # 5. Refine over-embellished / title-misordered base character names
    if patch.refine_characters:
        char_en_to_zh: dict[str, set[str]] = defaultdict(set)
        for char in bible.characters:
            if char.zh.strip() and char.en.strip():
                char_en_to_zh[char.en.strip().lower()].add(char.zh.strip())
        char_by_zh = {c.zh.strip(): c for c in bible.characters if c.zh.strip()}
        for ref in patch.refine_characters:
            zh = ref.zh.strip()
            new_en = _normalize_brackets(ref.new_en).strip()
            if not zh or not new_en or zh not in char_by_zh:
                continue
            if allowed_char_zh is not None and zh not in allowed_char_zh:
                continue
            char = char_by_zh[zh]
            old_en = char.en.strip()
            if new_en == old_en:
                continue
            owners = char_en_to_zh.get(new_en.lower(), set())
            if owners - {zh}:
                continue
            if old_en:
                char_en_to_zh[old_en.lower()].discard(zh)
            char.en = new_en
            char_en_to_zh[new_en.lower()].add(zh)
            refined_entries += 1

    return {
        "pruned_lore": pruned_lore,
        "pruned_aliases": pruned_aliases,
        "refined_entries": refined_entries,
    }


def lint_story_bible(
    client: genai.Client | None,
    bible: StoryBible,
    model: str = MODEL,
    provider: str = "gemini",
    base_url: str | None = None,
    service_tier: str = "standard",
    source_lang: str = "zh",
    target_lang: str = "en",
) -> tuple[dict[str, int], tuple[int, ...]]:
    """Run Pass 1.5 automated linter on the high-risk slice."""
    sys_inst = build_lint_system_instruction(source_lang, target_lang)
    payload, allowed_lore_zh, allowed_short_aliases, allowed_char_zh = _extract_lint_slice(
        bible
    )
    if (
        not payload["lore_entries_high_risk"]
        and not payload["short_character_aliases"]
        and not payload["characters_high_risk"]
        and not payload["hierarchies"]
    ):
        return {"pruned_lore": 0, "pruned_aliases": 0, "refined_entries": 0}, (0, 0, 0)

    payload_str = json.dumps(payload, ensure_ascii=False, indent=2)
    if provider == "anthropic":
        ant_client = llm_client.get_anthropic_client(base_url=base_url)
        patch, usage = llm_client.call_anthropic_json(
            ant_client,
            model=model,
            system_instruction=sys_inst,
            prompt=payload_str,
            schema_cls=StoryBibleLintPatch,
            thinking_level="MEDIUM",
        )
        tokens = _usage_to_tuple(usage)
    elif provider != "gemini":
        oai_client = llm_client.get_openai_client(provider, base_url=base_url)
        patch, usage = llm_client.call_openai_json(
            oai_client,
            provider=provider,
            model=model,
            system_instruction=sys_inst,
            prompt=payload_str,
            schema_cls=StoryBibleLintPatch,
            enable_thinking=(provider == "local"),
        )
        tokens = _usage_to_tuple(usage)
    else:
        assert client is not None
        response = _generate_content_with_backoff(
            client,
            model=model,
            contents=payload_str,
            config=_build_gemini_config(
                service_tier=service_tier,
                system_instruction=sys_inst,
                temperature=0.2,
                response_mime_type="application/json",
                response_schema=StoryBibleLintPatch,
                thinking_config=types.ThinkingConfig(
                    thinking_level=types.ThinkingLevel.MEDIUM,
                ),
            ),
        )

        if isinstance(response.parsed, StoryBibleLintPatch):
            patch = response.parsed
        elif response.text:
            patch = StoryBibleLintPatch.model_validate_json(response.text)
        else:
            raise RuntimeError("Model returned an empty StoryBibleLintPatch response.")
        tokens = _extract_tokens(response)

    stats = apply_lint_patch(
        bible,
        patch,
        allowed_lore_zh,
        allowed_short_aliases,
        allowed_char_zh=allowed_char_zh,
    )
    return stats, tokens


def _merge_recaps(bible: StoryBible, new_recaps: list[ChapterRecap]) -> None:
    """Merge chapter recaps into bible in place without overwriting existing non-empty recaps."""
    recaps_by_index = {
        r.index: r for r in bible.chapter_recaps if r.recap.strip()
    }
    for recap in new_recaps:
        if recap.index not in recaps_by_index and recap.recap.strip():
            recaps_by_index[recap.index] = ChapterRecap(
                index=recap.index,
                recap=recap.recap.strip(),
            )
    bible.chapter_recaps = [recaps_by_index[idx] for idx in sorted(recaps_by_index)]


def backfill_missing_recaps(
    client: genai.Client | None,
    bible: StoryBible,
    missing_chapters: list[dict],
    model: str = MODEL,
    provider: str = "gemini",
    base_url: str | None = None,
    service_tier: str = "standard",
    source_lang: str = "zh",
    target_lang: str = "en",
) -> tuple[list[ChapterRecap], tuple[int, ...]]:
    """Run a lightweight call to backfill missing chapter recaps."""
    sys_inst = build_recap_backfill_instruction(source_lang, target_lang)
    batch_blob = "\n".join(f"{ch['title']}\n{ch['text']}" for ch in missing_chapters)
    matched_chars = [
        f"{c.zh.strip()}={c.en.strip()}"
        for c in bible.characters
        if c.zh.strip()
        and (
            c.zh.strip() in batch_blob
            or any(a.strip() and a.strip() in batch_blob for a in c.aliases)
        )
    ]
    parts: list[str] = []
    if matched_chars:
        parts.append("=== LOCKED CHARACTER NAMES ===")
        parts.extend(matched_chars)
        parts.append("")
    parts.append("=== MISSING CHAPTERS TO SUMMARIZE ===")
    parts.append(_format_chapters_prompt(missing_chapters))
    prompt = "\n".join(parts)

    if provider == "anthropic":
        ant_client = llm_client.get_anthropic_client(base_url=base_url)
        backfill, usage = llm_client.call_anthropic_json(
            ant_client,
            model=model,
            system_instruction=sys_inst,
            prompt=prompt,
            schema_cls=ChapterRecapBackfill,
            thinking_level="LOW",
        )
        return backfill.chapter_recaps, _usage_to_tuple(usage)

    if provider != "gemini":
        oai_client = llm_client.get_openai_client(provider, base_url=base_url)
        backfill, usage = llm_client.call_openai_json(
            oai_client,
            provider=provider,
            model=model,
            system_instruction=sys_inst,
            prompt=prompt,
            schema_cls=ChapterRecapBackfill,
            enable_thinking=False,
        )
        return backfill.chapter_recaps, _usage_to_tuple(usage)

    assert client is not None
    response = _generate_content_with_backoff(
        client,
        model=model,
        contents=prompt,
        config=_build_gemini_config(
            service_tier=service_tier,
            system_instruction=sys_inst,
            temperature=0.2,
            response_mime_type="application/json",
            response_schema=ChapterRecapBackfill,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.LOW,
            ),
        ),
    )

    if isinstance(response.parsed, ChapterRecapBackfill):
        backfill = response.parsed
    elif response.text:
        backfill = ChapterRecapBackfill.model_validate_json(response.text)
    else:
        raise RuntimeError("Model returned an empty ChapterRecapBackfill response.")

    return backfill.chapter_recaps, _extract_tokens(response)


def _save_recaps_cache(recaps: dict[int, str], cache_path: Path) -> None:
    """Atomically save parallel recap checkpoint to a sidecar JSON file."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.with_suffix(cache_path.suffix + ".tmp")
    payload = [
        {"index": idx, "recap": recaps[idx]} for idx in sorted(recaps) if recaps[idx].strip()
    ]
    with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp_path, cache_path)


def _load_recaps_cache(cache_path: Path) -> dict[int, str]:
    """Load precomputed parallel recaps from sidecar JSON if readable."""
    if not cache_path.is_file():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return {}
        return {
            int(item["index"]): str(item["recap"]).strip()
            for item in data
            if isinstance(item, dict) and "index" in item and str(item.get("recap", "")).strip()
        }
    except Exception:
        return {}


def _generate_single_chapter_recap(
    chapter: dict,
    model: str,
    provider: str,
    base_url: str | None,
    service_tier: str = "standard",
    source_lang: str = "zh",
    target_lang: str = "en",
) -> tuple[int, str, tuple[int, ...]]:
    """Generate a 2-sentence non-thinking recap for one chapter."""
    idx = int(chapter["index"])
    prompt = f"=== CHAPTER {idx}: {chapter['title']} ===\n{chapter['text']}"
    sys_inst = build_single_recap_instruction(source_lang, target_lang)

    if provider == "anthropic":
        ant_client = llm_client.get_anthropic_client(base_url=base_url)
        text, usage = llm_client.call_anthropic_prose(
            ant_client,
            model=model,
            system_instruction=sys_inst,
            prompt=prompt,
        )
        return idx, text.strip(), _usage_to_tuple(usage)

    if provider != "gemini":
        oai_client = llm_client.get_openai_client(provider, base_url=base_url)
        text, usage = llm_client.call_openai_prose(
            oai_client,
            provider=provider,
            model=model,
            system_instruction=sys_inst,
            prompt=prompt,
            temperature=0.2,
        )
        return idx, text.strip(), _usage_to_tuple(usage)

    client = _create_gemini_client(service_tier)
    response = _generate_content_with_backoff(
        client,
        model=model,
        contents=prompt,
        config=_build_gemini_config(
            service_tier=service_tier,
            system_instruction=sys_inst,
            temperature=0.2,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.LOW,
            ),
        ),
    )
    text = (response.text or "").strip()
    if not text:
        raise RuntimeError(f"Empty recap returned for chapter {idx}.")
    return idx, text, _extract_tokens(response)


def generate_parallel_recaps(
    chapters: list[dict],
    existing_recaps: dict[int, str],
    cache_path: Path,
    model: str,
    provider: str,
    base_url: str | None = None,
    max_workers: int = 6,
    service_tier: str = "standard",
    source_lang: str = "zh",
    target_lang: str = "en",
) -> tuple[dict[int, str], tuple[int, ...]]:
    """Run a fast concurrent non-thinking recap pass and checkpoint results."""
    recaps = dict(existing_recaps)
    missing = [ch for ch in chapters if int(ch["index"]) not in recaps]
    if not missing:
        return recaps, (0, 0, 0)

    print(
        f"Parallel recap pass: summarizing {len(missing)} chapter(s) "
        f"with up to {min(max_workers, len(missing))} workers [model={model}]..."
    )
    in_tok = 0
    out_tok = 0
    thought_tok = 0
    cached_tok = 0
    cache_write_tok = 0
    with ThreadPoolExecutor(max_workers=min(max_workers, len(missing))) as executor:
        futures = [
            executor.submit(
                _generate_single_chapter_recap,
                ch,
                model,
                provider,
                base_url,
                service_tier,
                source_lang,
                target_lang,
            )
            for ch in missing
        ]
        for future in as_completed(futures):
            idx, text, toks = future.result()
            recaps[idx] = text
            in_tok += int(toks[0]) if len(toks) > 0 else 0
            out_tok += int(toks[1]) if len(toks) > 1 else 0
            thought_tok += int(toks[2]) if len(toks) > 2 else 0
            cached_tok += int(toks[3]) if len(toks) > 3 else 0
            cache_write_tok += int(toks[4]) if len(toks) > 4 else 0
            _save_recaps_cache(recaps, cache_path)

    if cache_write_tok > 0:
        return recaps, (in_tok, out_tok, thought_tok, cached_tok, cache_write_tok)
    if cached_tok > 0:
        return recaps, (in_tok, out_tok, thought_tok, cached_tok)
    return recaps, (in_tok, out_tok, thought_tok)


def _compute_pass1_cost_usd(
    in_tok: int,
    out_tok: int,
    thought_tok: int,
    *,
    provider: str = "gemini",
    model: str | None = None,
    service_tier: str = "standard",
    cached_tok: int = 0,
    cache_write_tok: int = 0,
) -> float:
    """Estimate Pass 1 USD cost using provider rates, cached discounts, and Gemini Flex 50% discount."""
    if provider == "local":
        return 0.0
    c_in = min(max(0, int(in_tok)), max(0, int(cached_tok)))
    u_in = max(0, int(in_tok) - c_in)
    if provider == "deepseek":
        # OpenAI/DeepSeek completion_tokens (`out_tok`) already includes reasoning_tokens (`thought_tok`).
        ds_est = getattr(llm_client, "estimate_deepseek_cost", None)
        if callable(ds_est):
            return round(
                float(
                    ds_est(
                        model,
                        {
                            "input": in_tok,
                            "output": out_tok,
                            "cached_input": c_in,
                        },
                    )
                ),
                6,
            )
        return round(
            (u_in / 1_000_000) * llm_client.DEEPSEEK_INPUT_COST_PER_M
            + (c_in / 1_000_000) * llm_client.DEEPSEEK_CACHED_INPUT_COST_PER_M
            + (out_tok / 1_000_000) * llm_client.DEEPSEEK_OUTPUT_COST_PER_M,
            6,
        )
    if provider == "openrouter":
        return round(
            llm_client.estimate_openrouter_cost(
                model,
                {
                    "input": in_tok,
                    "output": out_tok,
                    "thought": thought_tok,
                    "cached_input": c_in,
                },
            ),
            6,
        )
    if provider == "openai":
        return round(
            llm_client.estimate_openai_cost(
                model,
                {
                    "input": in_tok,
                    "output": out_tok,
                    "thought": thought_tok,
                    "cached_input": c_in,
                },
            ),
            6,
        )
    if provider == "anthropic":
        rates = llm_client.get_anthropic_pricing(model)
        w_in = min(max(0, int(in_tok) - c_in), max(0, int(cache_write_tok)))
        a_uncached = max(0, int(in_tok) - c_in - w_in)
        return round(
            (a_uncached / 1_000_000) * rates["input"]
            + (w_in / 1_000_000) * rates["cache_write"]
            + (c_in / 1_000_000) * rates["cache_read"]
            + (out_tok / 1_000_000) * rates["output"],
            6,
        )
    g_in, g_out = GEMINI_INPUT_COST_PER_M, GEMINI_OUTPUT_COST_PER_M
    if g_in == 0.75 and g_out == 3.75:
        gemini_pricer = getattr(llm_client, "get_gemini_pricing", None)
        if callable(gemini_pricer):
            g_in, g_out = gemini_pricer(model)
    cached_mult = float(getattr(llm_client, "GEMINI_CACHED_INPUT_MULTIPLIER", 0.25))
    multiplier = FLEX_DISCOUNT if service_tier == "flex" else 1.0
    return round(
        multiplier
        * (
            (u_in / 1_000_000) * g_in
            + (c_in / 1_000_000) * (g_in * cached_mult)
            + ((out_tok + thought_tok) / 1_000_000) * g_out
        ),
        6,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for Pass 1 Story Bible generation."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    args = build_parser().parse_args(argv)
    args.model = llm_client.resolve_model(args.provider, args.model)
    if args.batch_size is None:
        args.batch_size = 5 if args.provider == "local" else 50
    parallel_recaps = (
        (args.provider == "local")
        if args.parallel_recaps is None
        else bool(args.parallel_recaps)
    )

    if args.batch_size < 1:
        print("FAIL: --batch-size must be >= 1.", file=sys.stderr)
        return 1
    if args.anchor_batch_size < 1:
        print("FAIL: --anchor-batch-size must be >= 1.", file=sys.stderr)
        return 1
    if not str(args.model).strip():
        print("FAIL: --model cannot be empty.", file=sys.stderr)
        return 1

    anchor_model: str | None = None
    if args.anchor_model is not None:
        anchor_model = args.anchor_model.strip()
        if not anchor_model:
            print("FAIL: --anchor-model cannot be empty.", file=sys.stderr)
            return 1
    effective_anchor_model = anchor_model if anchor_model is not None else args.model

    data_dir = app_paths.get_data_dir()
    data_env = data_dir / ".env"
    if data_env.is_file():
        load_dotenv(dotenv_path=data_env, override=False)
    load_dotenv()
    secret_store.load_secrets_into_env(data_dir, override=False)
    env_error = llm_client.validate_provider_env(args.provider)
    if env_error:
        print(f"FAIL: {env_error}", file=sys.stderr)
        return 1

    try:
        chapters = load_chapters(args.chapters)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    source_lang = resolve_chapters_source_lang(chapters, args.source_lang)
    target_lang = lang_profiles.normalize_target_lang(
        getattr(args, "target_lang", "en")
    )
    target_lang_explicit = bool(getattr(args, "_target_lang_explicit", False))

    combined_seed: dict | None = None
    seed_prompt = ""
    matched_seed: dict | None = None
    seed_sources: list[dict] = []
    raw_pack_arg = str(getattr(args, "glossary_pack", None) or "").strip()
    if raw_pack_arg:
        for pid in [p.strip() for p in raw_pack_arg.split(",") if p.strip()]:
            try:
                seed_sources.append(glossary_packs.get_glossary_pack(pid))
            except KeyError as exc:
                print(f"FAIL: {exc}", file=sys.stderr)
                return 1
    seed_file_arg: Path | None = getattr(args, "seed_glossary", None)
    if seed_file_arg is not None:
        try:
            seed_sources.append(glossary_packs.load_glossary_file(seed_file_arg))
        except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
    if seed_sources:
        combined_seed = glossary_packs.combine_glossaries(seed_sources)
        matched_seed = glossary_packs.filter_glossary_to_chapters(combined_seed, chapters)
        seed_prompt = glossary_packs.format_seed_glossary_for_prompt(matched_seed)
        print(
            f"Pass 1 glossary seed active: "
            f"{len(matched_seed.get('hierarchies', []))} matched hierarchy ladder(s), "
            f"{len(matched_seed.get('lore_entries', []))} matched lore term(s), "
            f"{len(matched_seed.get('characters', []))} matched character(s)."
        )

    out_path: Path = args.out
    recaps_cache_path = out_path.with_name(f"{out_path.stem}_recaps.json")
    bible: StoryBible | None = None
    if args.resume and out_path.is_file():
        try:
            raw_checkpoint_text = out_path.read_text(encoding="utf-8")
            bible = StoryBible.model_validate_json(raw_checkpoint_text)
            if not target_lang_explicit:
                try:
                    raw_checkpoint_obj = json.loads(raw_checkpoint_text)
                    if isinstance(raw_checkpoint_obj, dict):
                        existing_target = str(
                            raw_checkpoint_obj.get("target_lang") or ""
                        ).strip()
                        if existing_target:
                            target_lang = lang_profiles.normalize_target_lang(
                                existing_target
                            )
                except (ValueError, json.JSONDecodeError):
                    pass
            print(
                f"Resuming from checkpoint {out_path} "
                f"({len(bible.chapter_recaps)} recaps covered)."
            )
        except Exception as exc:
            print(
                f"WARN: Ignoring unreadable checkpoint {out_path}: {exc}",
                file=sys.stderr,
            )
            bible = None
    elif not args.resume and recaps_cache_path.exists():
        recaps_cache_path.unlink()

    lang_kw: dict[str, object] = {}
    if source_lang != "zh":
        lang_kw["source_lang"] = source_lang
    if target_lang != "en":
        lang_kw["target_lang"] = target_lang

    effective_service_tier = getattr(args, "service_tier", "standard")
    if effective_service_tier != "standard" and args.provider != "gemini":
        print(
            f"WARNING: --service-tier {effective_service_tier} is only supported with --provider gemini; ignoring for --provider {args.provider}.",
            file=sys.stderr,
        )
        effective_service_tier = "standard"

    client = _create_gemini_client(effective_service_tier) if args.provider == "gemini" else None
    first_batch_size = args.anchor_batch_size if anchor_model is not None else None
    batches = chunk_chapters(
        chapters, args.batch_size, first_batch_size=first_batch_size
    )
    if anchor_model is not None:
        print(
            f"Hybrid Pass 1 mode: anchor={effective_anchor_model} "
            f"(Batch 1 size={args.anchor_batch_size}, collision, lint), "
            f"worker={args.model} (delta batch size={args.batch_size}, backfill, recaps)"
        )
    delta_thinking_level = THINKING_LEVEL_MAP[args.delta_thinking]
    in_tok = 0
    out_tok = 0
    thought_tok = 0
    cached_tok = 0
    cache_write_tok = 0
    tokens_by_model: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0, 0])
    ran_any_batch = False
    seed_modified = False

    if bible is not None and matched_seed is not None:
        merged_dict, seed_stats = glossary_packs.merge_glossary_into_bible(
            bible.model_dump(), matched_seed, overwrite=False
        )
        bible = StoryBible.model_validate(merged_dict)
        sanitize_story_bible(bible, source_lang=source_lang)
        if (
            seed_stats["added_characters"]
            or seed_stats["added_tiers"]
            or seed_stats["added_lore"]
        ):
            seed_modified = True

    def _record_tokens(model_name: str, usage_tuple: tuple[int, ...]) -> None:
        nonlocal in_tok, out_tok, thought_tok, cached_tok, cache_write_tok
        u_in = int(usage_tuple[0]) if len(usage_tuple) > 0 else 0
        u_out = int(usage_tuple[1]) if len(usage_tuple) > 1 else 0
        u_thought = int(usage_tuple[2]) if len(usage_tuple) > 2 else 0
        u_cached = int(usage_tuple[3]) if len(usage_tuple) > 3 else 0
        u_cache_write = int(usage_tuple[4]) if len(usage_tuple) > 4 else 0
        in_tok += u_in
        out_tok += u_out
        thought_tok += u_thought
        cached_tok += u_cached
        cache_write_tok += u_cache_write
        bucket = tokens_by_model[model_name]
        bucket[0] += u_in
        bucket[1] += u_out
        bucket[2] += u_thought
        bucket[3] += u_cached
        bucket[4] += u_cache_write

    precomputed_recaps: dict[int, str] = {}
    if parallel_recaps:
        existing_recaps: dict[int, str] = {}
        if args.resume:
            existing_recaps.update(_load_recaps_cache(recaps_cache_path))
        if bible is not None:
            for r in bible.chapter_recaps:
                if r.recap.strip():
                    existing_recaps[r.index] = r.recap.strip()
        pr_kwargs: dict[str, object] = {}
        if effective_service_tier != "standard":
            pr_kwargs["service_tier"] = effective_service_tier
        precomputed_recaps, pr_tokens = generate_parallel_recaps(
            chapters=chapters,
            existing_recaps=existing_recaps,
            cache_path=recaps_cache_path,
            model=args.model,
            provider=args.provider,
            base_url=args.base_url,
            **pr_kwargs,
            **lang_kw,
        )
        _record_tokens(args.model, pr_tokens)

    for batch_num, batch in enumerate(batches, start=1):
        batch_indices = [int(ch["index"]) for ch in batch]
        active_batch = batch
        active_indices = batch_indices
        if bible is not None:
            covered_indices = {
                r.index for r in bible.chapter_recaps if r.recap.strip()
            }
            if all(idx in covered_indices for idx in batch_indices):
                print(
                    f"Batch {batch_num}/{len(batches)} "
                    f"(chapters {batch_indices[0]}..{batch_indices[-1]}): already covered, skipping."
                )
                continue
            active_batch = [
                ch for ch in batch if int(ch["index"]) not in covered_indices
            ]
            active_indices = [int(ch["index"]) for ch in active_batch]

        if bible is None:
            print(
                f"Batch {batch_num}/{len(batches)} "
                f"(chapters {active_indices[0]}..{active_indices[-1]}): "
                f"extracting base Story Bible [model={effective_anchor_model}]..."
            )
            seed_kw: dict[str, object] = (
                {"seed_glossary_prompt": seed_prompt} if seed_prompt else {}
            )
            if args.provider == "gemini" and not parallel_recaps:
                if effective_service_tier != "standard" or lang_kw or seed_kw:
                    bible, batch_tokens = extract_story_bible(
                        client,
                        active_batch,
                        model=effective_anchor_model,
                        **(
                            {"service_tier": effective_service_tier}
                            if effective_service_tier != "standard"
                            else {}
                        ),
                        **lang_kw,
                        **seed_kw,
                    )
                else:
                    bible, batch_tokens = extract_story_bible(
                        client, active_batch, model=effective_anchor_model
                    )
            else:
                extra_kw = (
                    {"service_tier": effective_service_tier}
                    if effective_service_tier != "standard"
                    else {}
                )
                bible, batch_tokens = extract_story_bible(
                    client,
                    active_batch,
                    model=effective_anchor_model,
                    provider=args.provider,
                    base_url=args.base_url,
                    skip_recaps=parallel_recaps,
                    **extra_kw,
                    **lang_kw,
                    **seed_kw,
                )
            _record_tokens(effective_anchor_model, batch_tokens)
            initial_recaps = list(bible.chapter_recaps)
            bible.chapter_recaps = []
            _merge_recaps(bible, initial_recaps)
            sanitize_story_bible(bible, source_lang=source_lang)
            if matched_seed is not None:
                merged_dict, _seed_stats = glossary_packs.merge_glossary_into_bible(
                    bible.model_dump(), matched_seed, overwrite=False
                )
                bible = StoryBible.model_validate(merged_dict)
                sanitize_story_bible(bible, source_lang=source_lang)
        else:
            print(
                f"Batch {batch_num}/{len(batches)} "
                f"(chapters {active_indices[0]}..{active_indices[-1]}): "
                f"extracting Story Bible delta [model={args.model}]..."
            )
            if args.provider == "gemini" and not parallel_recaps:
                if effective_service_tier != "standard" or lang_kw:
                    delta, batch_tokens = extract_story_bible_delta(
                        client,
                        bible,
                        active_batch,
                        model=args.model,
                        thinking_level=delta_thinking_level,
                        **(
                            {"service_tier": effective_service_tier}
                            if effective_service_tier != "standard"
                            else {}
                        ),
                        **lang_kw,
                    )
                else:
                    delta, batch_tokens = extract_story_bible_delta(
                        client,
                        bible,
                        active_batch,
                        model=args.model,
                        thinking_level=delta_thinking_level,
                    )
            else:
                extra_kw = (
                    {"service_tier": effective_service_tier}
                    if effective_service_tier != "standard"
                    else {}
                )
                delta, batch_tokens = extract_story_bible_delta(
                    client,
                    bible,
                    active_batch,
                    model=args.model,
                    thinking_level=delta_thinking_level,
                    provider=args.provider,
                    base_url=args.base_url,
                    skip_recaps=parallel_recaps,
                    **extra_kw,
                    **lang_kw,
                )
            _record_tokens(args.model, batch_tokens)
            bible = merge_story_bible_delta(
                bible,
                delta,
                source_lang=source_lang,
                batch_start_chapter=min(active_indices) if active_indices else None,
            )

        if parallel_recaps:
            batch_precomputed = [
                ChapterRecap(index=idx, recap=precomputed_recaps[idx])
                for idx in active_indices
                if idx in precomputed_recaps
            ]
            _merge_recaps(bible, batch_precomputed)

        covered_after_batch = {
            r.index for r in bible.chapter_recaps if r.recap.strip()
        }
        missing_indices = [
            idx for idx in active_indices if idx not in covered_after_batch
        ]
        if missing_indices:
            missing_set = set(missing_indices)
            missing_chapters = [
                ch for ch in active_batch if int(ch["index"]) in missing_set
            ]
            print(
                f"Batch {batch_num}/{len(batches)}: backfilling "
                f"{len(missing_chapters)} missing recap(s) {missing_indices} "
                f"[model={args.model}]..."
            )
            if args.provider == "gemini":
                if effective_service_tier != "standard" or lang_kw:
                    backfilled, bf_tokens = backfill_missing_recaps(
                        client,
                        bible,
                        missing_chapters,
                        model=args.model,
                        **(
                            {"service_tier": effective_service_tier}
                            if effective_service_tier != "standard"
                            else {}
                        ),
                        **lang_kw,
                    )
                else:
                    backfilled, bf_tokens = backfill_missing_recaps(
                        client, bible, missing_chapters, model=args.model
                    )
            else:
                backfilled, bf_tokens = backfill_missing_recaps(
                    client,
                    bible,
                    missing_chapters,
                    model=args.model,
                    provider=args.provider,
                    base_url=args.base_url,
                    **lang_kw,
                )
            _merge_recaps(bible, backfilled)
            _record_tokens(args.model, bf_tokens)

        ran_any_batch = True
        save_story_bible(bible, out_path, target_lang=target_lang)
        print(
            f"Checkpoint saved after batch {batch_num}/{len(batches)}: "
            f"{len(bible.chapter_recaps)} recaps total."
        )

    assert bible is not None
    collisions = find_collisions(bible)
    detected_collisions = len(collisions)
    resolved_collisions = 0
    remaining_collisions = 0
    needs_final_save = ran_any_batch or seed_modified or not out_path.is_file()

    if collisions:
        print(
            f"Resolving {detected_collisions} terminology collision(s) "
            f"[model={effective_anchor_model}]..."
        )
        if args.provider == "gemini":
            if effective_service_tier != "standard" or lang_kw:
                resolved_collisions, remaining_collisions, c_tokens = resolve_collisions(
                    client,
                    bible,
                    collisions,
                    model=effective_anchor_model,
                    **(
                        {"service_tier": effective_service_tier}
                        if effective_service_tier != "standard"
                        else {}
                    ),
                    **lang_kw,
                )
            else:
                resolved_collisions, remaining_collisions, c_tokens = resolve_collisions(
                    client, bible, collisions, model=effective_anchor_model
                )
        else:
            resolved_collisions, remaining_collisions, c_tokens = resolve_collisions(
                client,
                bible,
                collisions,
                model=effective_anchor_model,
                provider=args.provider,
                base_url=args.base_url,
                **lang_kw,
            )
        _record_tokens(effective_anchor_model, c_tokens)
        needs_final_save = True

    lint_stats = {"pruned_lore": 0, "pruned_aliases": 0, "refined_entries": 0}
    ran_lint = False
    if args.lint and (ran_any_batch or resolved_collisions > 0):
        print(
            f"Running Pass 1.5 Story Bible linter [model={effective_anchor_model}]..."
        )
        if args.provider == "gemini":
            if effective_service_tier != "standard" or lang_kw:
                lint_stats, l_tokens = lint_story_bible(
                    client,
                    bible,
                    model=effective_anchor_model,
                    **(
                        {"service_tier": effective_service_tier}
                        if effective_service_tier != "standard"
                        else {}
                    ),
                    **lang_kw,
                )
            else:
                lint_stats, l_tokens = lint_story_bible(
                    client, bible, model=effective_anchor_model
                )
        else:
            lint_stats, l_tokens = lint_story_bible(
                client,
                bible,
                model=effective_anchor_model,
                provider=args.provider,
                base_url=args.base_url,
                **lang_kw,
            )
        _record_tokens(effective_anchor_model, l_tokens)
        ran_lint = True
        if sum(lint_stats.values()) > 0:
            needs_final_save = True

    before_sanitize = bible.model_dump()
    sanitize_story_bible(bible, source_lang=source_lang)
    if bible.model_dump() != before_sanitize:
        needs_final_save = True
    if needs_final_save:
        save_story_bible(bible, out_path, target_lang=target_lang)

    if recaps_cache_path.exists():
        all_chapter_indices = {int(ch["index"]) for ch in chapters}
        covered_final = {r.index for r in bible.chapter_recaps if r.recap.strip()}
        if all_chapter_indices <= covered_final:
            recaps_cache_path.unlink()

    tier_count = sum(len(ladder.tiers) for ladder in bible.hierarchies)
    topics_str = ", ".join(bible.world_profile.discovered_topics) or "(none)"

    print(f"Discovered topics: {topics_str}")
    print(
        f"Counts: characters={len(bible.characters)}, "
        f"hierarchies={len(bible.hierarchies)} ({tier_count} tiers), "
        f"lore_entries={len(bible.lore_entries)}, "
        f"recaps={len(bible.chapter_recaps)}"
    )
    if remaining_collisions > 0:
        print(
            f"Collisions resolved: {resolved_collisions}/{detected_collisions} "
            f"(remaining: {remaining_collisions})"
        )
    else:
        print(f"Collisions resolved: {resolved_collisions}/{detected_collisions}")
    if ran_lint:
        print(
            f"Linter: pruned_lore={lint_stats['pruned_lore']}, "
            f"pruned_aliases={lint_stats['pruned_aliases']}, "
            f"refined_entries={lint_stats['refined_entries']}"
        )
    elif not args.lint:
        print("Linter: skipped (--no-lint)")
    print(f"Tokens: input={in_tok}, output={out_tok}, thought={thought_tok}")
    if tokens_by_model:
        est_cost = sum(
            _compute_pass1_cost_usd(
                m_in,
                m_out,
                m_thought,
                provider=args.provider,
                model=m_name,
                service_tier=effective_service_tier,
                cached_tok=m_cached,
                cache_write_tok=m_cache_write,
            )
            for m_name, (
                m_in,
                m_out,
                m_thought,
                m_cached,
                m_cache_write,
            ) in tokens_by_model.items()
        )
    else:
        est_cost = _compute_pass1_cost_usd(
            in_tok,
            out_tok,
            thought_tok,
            provider=args.provider,
            model=args.model,
            service_tier=effective_service_tier,
            cached_tok=cached_tok,
            cache_write_tok=cache_write_tok,
        )
    tier_suffix = (
        f", service_tier={effective_service_tier}"
        if args.provider == "gemini" and effective_service_tier != "standard"
        else ""
    )
    print(f"Estimated cost: ${est_cost:.4f} USD (provider={args.provider}{tier_suffix})")
    if anchor_model is not None and tokens_by_model:
        for m_name, (
            m_in,
            m_out,
            m_thought,
            _m_cached,
            _m_cache_write,
        ) in tokens_by_model.items():
            if m_name == effective_anchor_model and m_name == args.model:
                role = "anchor+worker"
            elif m_name == effective_anchor_model:
                role = "anchor"
            else:
                role = "worker"
            print(
                f"  Tokens [{role}: {m_name}]: "
                f"input={m_in}, output={m_out}, thought={m_thought}"
            )
    print(f"Saved to: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
