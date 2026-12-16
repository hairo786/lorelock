"""Parallel, self-healing Pass 2 chapter translation CLI using Story Bible context."""

import argparse
import importlib.util
import json
import math
import os
import random
import re
import sys
import threading
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import app_paths
import lang_profiles
import llm_client
import qa_utils
import secret_store

MODEL = "gemini-3.8-flash"
COMPLETENESS_MIN_RATIO = qa_utils.COMPLETENESS_MIN_RATIO
COMPLETENESS_SHORT_MIN_RATIO = qa_utils.COMPLETENESS_SHORT_MIN_RATIO
COMPLETENESS_SEVERE_RATIO = qa_utils.COMPLETENESS_SEVERE_RATIO
MAX_SINGLE_SHOT_HANZI = 4500
MEGA_CHUNK_TARGET_HANZI = 3000
SPLIT_RESCUE_TARGET_HANZI = 1350
DEFAULT_LOOKAHEAD_PCT = 10.0
MIN_LOOKAHEAD_PCT = 0.0
MAX_LOOKAHEAD_PCT = 25.0
LOOKAHEAD_MIN_CHARS = 120
LOOKAHEAD_MAX_CHARS = 2000
SURGERY_BATCH_SIZE = 8
SURGERY_MAX_BLOCKS_NORMAL = 12
SURGERY_MAX_BLOCKS_MEGA = 40
INPUT_COST_PER_M = 0.75
OUTPUT_COST_PER_M = 3.75
BATCH_DISCOUNT = 0.5
FLEX_DISCOUNT = 0.5
FLEX_HTTP_TIMEOUT_MS = 600_000
MAX_API_BACKOFF_ATTEMPTS = 5
MIN_BOOK_CACHE_CHARS = 1200
MAX_BOOK_CACHE_CHARS = 24000
DEFAULT_CALQUES_PATH = Path(__file__).resolve().parent.parent / "calques.json"

HANZI_RE = qa_utils.HANZI_RE
WORD_RE = qa_utils.WORD_RE
FENCE_START_RE = qa_utils.FENCE_START_RE
FENCE_END_RE = qa_utils.FENCE_END_RE
PARAGRAPH_BLOCK_RE = re.compile(r"(?m)^\[PARAGRAPH\s+(\d+)\]\s*\n?")
LEADING_ARTICLES = ("the", "a", "an")

VALID_CHAPTER_HEADER_RE = qa_utils.VALID_CHAPTER_HEADER_RE
MALFORMED_HEADER_COLON_RE = qa_utils.MALFORMED_HEADER_COLON_RE
MALFORMED_HEADER_MARKDOWN_RE = qa_utils.MALFORMED_HEADER_MARKDOWN_RE
REFUSAL_PATTERNS = qa_utils.REFUSAL_UNCONDITIONAL_PATTERNS + qa_utils.REFUSAL_NON_DIALOGUE_PATTERNS
PART_LABEL_LINE_RE = re.compile(
    r"^\s*(?:---\s*)?(?:\*{1,2})?part\s+[1-9]\d*(?:\s+of\s+\d+)?(?:\s*[:：—–\-].*)?(?:\*{1,2})?\s*$",
    re.IGNORECASE,
)

detect_refusal = qa_utils.detect_refusal
detect_meta_chatter = qa_utils.detect_meta_chatter
normalize_chapter_header = qa_utils.normalize_chapter_header
sanitize_chapter_markdown = qa_utils.sanitize_chapter_markdown

ACTIVE_BATCH_STATES = {
    "JOB_STATE_UNSPECIFIED",
    "JOB_STATE_QUEUED",
    "JOB_STATE_PENDING",
    "JOB_STATE_RUNNING",
    "JOB_STATE_UPDATING",
    "JOB_STATE_PAUSED",
}
SUCCEEDED_BATCH_STATES = {
    "JOB_STATE_SUCCEEDED",
    "JOB_STATE_PARTIALLY_SUCCEEDED",
}
FAILED_BATCH_STATES = {
    "JOB_STATE_FAILED",
    "JOB_STATE_CANCELLING",
    "JOB_STATE_CANCELLED",
    "JOB_STATE_EXPIRED",
}

NO_SILENT_LYRIC_OMISSION_RULE = (
    "Never silently omit song lyrics or quoted verses. If copyrighted lyrics cannot be reproduced verbatim, "
    "replace the lyric block with a brief, natural italicized narrative line describing the song's mood and "
    "context (e.g., *A mournful ballad played softly over the speakers.*) rather than dropping the lines "
    "without a trace."
)

SYSTEM_INSTRUCTION = f"""You are a professional Chinese-to-English web novel translator.

Translate the provided Chinese web novel chapter into natural, fluid, engaging English prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context by default. Entries marked `[reference]` are non-binding context; for locked entries, override ONLY when literal use would cause a factual, grammatical, or unlisted compound-word error (e.g., `白金色` stays "platinum" even if `金色` is locked to "gold"), never for preference or variety.
2. Consistently translate familiar nickname prefixes (`老` -> Old, `小` -> Little/Young, `哥`/`姐` -> Brother/Sister) rather than leaving mixed Pinyin like "Lao Yang" or "Xiao Fan".
3. Localize Chinese idioms and set expressions (e.g., `哭笑不得`, or `七窍` rendered naturally as "eyes, nose, and mouth" rather than literal "seven orifices") into natural English equivalents instead of literal word-for-word phrasing.
4. Translate the chapter title using the exact same locked glossary terms.
5. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
6. Zero omissions, zero summarizing, zero Chinese characters left behind, and zero translator notes or commentary.
7. Natural cadence: never drop sentences, plot beats, or paragraphs, but DO drop redundant Chinese filler qualifiers (`毕竟` "after all", `似乎` "it seemed/seemingly", `不禁`/`忍不住` "couldn't help but") whenever context already carries the nuance, and simplify redundant body-part verbs (`点了点头` -> "nodded", `耸了耸肩` -> "shrugged", `摇了摇头` -> "shook his/her head" only when meaningful).
8. {NO_SILENT_LYRIC_OMISSION_RULE}
9. Output ONLY the translated chapter, starting strictly on the first line with:
## Chapter {{index}}: {{Translated Title}}
followed by a single blank line and the complete translated body. Do not wrap output in markdown code fences."""

CONTINUATION_SYSTEM_INSTRUCTION = f"""You are a professional Chinese-to-English web novel translator.

Translate the provided continuation segment of a Chinese web novel chapter into natural, fluid, engaging English prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context by default. Entries marked `[reference]` are non-binding context; for locked entries, override ONLY when literal use would cause a factual, grammatical, or unlisted compound-word error (e.g., `白金色` stays "platinum" even if `金色` is locked to "gold"), never for preference or variety.
2. Consistently translate familiar nickname prefixes (`老` -> Old, `小` -> Little/Young, `哥`/`姐` -> Brother/Sister) rather than leaving mixed Pinyin like "Lao Yang" or "Xiao Fan".
3. Localize Chinese idioms and set expressions (e.g., `哭笑不得`, or `七窍` rendered naturally as "eyes, nose, and mouth" rather than literal "seven orifices") into natural English equivalents instead of literal word-for-word phrasing.
4. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
5. Zero omissions, zero summarizing, zero Chinese characters left behind, and zero translator notes or commentary.
6. Natural cadence: never drop sentences, plot beats, or paragraphs, but DO drop redundant Chinese filler qualifiers (`毕竟` "after all", `似乎` "it seemed/seemingly", `不禁`/`忍不住` "couldn't help but") whenever context already carries the nuance, and simplify redundant body-part verbs (`点了点头` -> "nodded", `耸了耸肩` -> "shrugged", `摇了摇头` -> "shook his/her head" only when meaningful).
7. {NO_SILENT_LYRIC_OMISSION_RULE}
8. Continue seamlessly from the previous segment. Output ONLY the continued body prose with NO `## Chapter` heading, NO "Part 2" or continuation labels, and NO recap or meta-commentary. Do not wrap output in markdown code fences."""

PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION = """You are a professional Chinese-to-English web novel localization editor performing targeted Paragraph Surgery.

You will receive ONLY the specific paragraph(s) from a translated chapter that failed automated QA checks (leftover Chinese characters or missing locked glossary terms), along with matching Chinese source snippets and locked terminology.

Rules:
1. Repair ONLY the provided `[PARAGRAPH N]` blocks to fix every listed QA issue while keeping natural prose and locked terminology/names.
2. Output ONLY the repaired blocks using the exact `[PARAGRAPH N]` header before each block.
3. Zero leftover Chinese characters, zero translator notes, and do not add extra paragraphs."""

SUBTEXT_SCOUT_SYSTEM_INSTRUCTION = """You are a Chinese-native web novel editor scouting a raw Chinese chapter for non-literal translation traps.

Identify ONLY genuine subtext traps that a literal translation would botch:
- wordplay, homophone puns, and double-meaning names
- ACG / gaming / Chinese internet slang or pop-culture references
- classical poetry quotes, idioms with crucial cultural backstory, or historical allusions

Rules:
1. If a chapter has NO genuine subtext traps, return `notes: []`. Never pad with ordinary vocabulary.
2. Keep each `explanation` and `suggested_en` concise and actionable.
3. Set `needs_tl_note: true` ONLY when a brief 1–2 sentence pop-up footnote (`tl_note`) genuinely enhances an English reader's understanding; otherwise set `needs_tl_note: false` and `tl_note: ""`."""

LITERARY_ESCALATION_SYSTEM_INSTRUCTION = """You are an award-winning literary Chinese-to-English translator performing targeted transcreation on high-craft passages.

Preserve meter, rhythm, wordplay, and emotional punch in natural English while respecting all locked names and terminology.

Rules:
1. Transcreate ONLY the provided `[PARAGRAPH N]` blocks, matching the exact `[PARAGRAPH N]` header before each block.
2. Keep the exact paragraph count and do NOT output `[CONTEXT BEFORE]` or `[CONTEXT AFTER]` lines.
3. Zero leftover Chinese characters, zero commentary or translator notes, and never drop or alter any locked glossary term."""

SCOUT_PROVIDERS = ("local", "deepseek", "gemini", "anthropic", "openrouter")
ESCALATION_PROVIDERS = ("anthropic", "gemini", "deepseek", "local", "openrouter")
LITERARY_CLAUSE_SPLIT_RE = re.compile(r"[，,。！？!?；;、\n]+")
OPERA_LYRIC_CUE_RE = re.compile(
    r"(?:唱段|唱道|唱词|戏词|曲词|歌谣|民谣|小调|吟唱|轻唱|哼唱|[♪♫♬])"
)
POETRY_CUE_RE = re.compile(r"(?:诗|词|联|偈|吟|诵|唱|歌|道：|念道)")
COLLOQUIAL_END_PARTICLES = set("吗呢啊呀吧嘛哦啦呐呗")
COLLOQUIAL_PROSE_MARKERS = (
    "的",
    "们",
    "什么",
    "怎么",
    "那个",
    "这个",
    "已经",
    "突然",
    "立刻",
    "马上",
)
NARRATIVE_PARTICLES = set("了着过他她它很都把被给")
INLINE_TL_NOTE_RE = re.compile(r"\[TL:\s*([^\[\]]+?)\s*\]", re.IGNORECASE)


def build_system_instruction(
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Build Pass 2 translation system instruction for the active source/target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_profile = lang_profiles.get_target_language_profile(target_lang)
    if profile.code == "zh" and target_profile.code == "en":
        return SYSTEM_INSTRUCTION
    if profile.code == target_profile.code:
        return f"""You are a professional literary editor and web-novel localization specialist polishing an existing {target_profile.name} translation or rough machine translation (MTL) into publication-grade {target_profile.name} prose.

Refine and rewrite the provided {target_profile.name} chapter into natural, fluid, engaging {target_profile.name} ({target_profile.native_name}) prose that matches the novel's tone and narrative voice.

Strict editorial polish rules:
1. Enforce EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency (unifying any drifted or garbled rough/MTL spellings onto the canonical locked terms).
2. Repair MTL pronoun swaps (he/she/they), awkward literal calques/translationese, broken syntax, and repetitive phrasing while elevating cadence and clarity.
3. Preserve 100% of plot beats, scene order, dialogue meaning, character intent, paragraph breaks, and [System] / status panel formatting cleanly.
4. Zero omissions, zero summarizing, zero invented plot events, and zero editorial notes or commentary.
5. {NO_SILENT_LYRIC_OMISSION_RULE}
6. Output ONLY the polished chapter in {target_profile.name}, starting strictly on the first line with:
## {target_profile.chapter_word} {{index}}: {{Polished Title}}
followed by a single blank line and the complete polished body. Do not wrap output in markdown code fences."""
    if target_profile.code == "en":
        return f"""You are a professional {profile.name}-to-English web novel translator.

Translate the provided {profile.name} web novel chapter into natural, fluid, engaging English prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency (note: the `zh` key in context entries holds the original {profile.name} term).
2. {profile.localization_guidance}
3. Translate the chapter title using the exact same locked glossary terms.
4. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
5. Zero omissions, zero summarizing, zero {profile.name} characters left behind, and zero translator notes or commentary.
6. {NO_SILENT_LYRIC_OMISSION_RULE}
7. Output ONLY the translated chapter, starting strictly on the first line with:
## Chapter {{index}}: {{Translated Title}}
followed by a single blank line and the complete translated body. Do not wrap output in markdown code fences."""

    same_script_note = (
        ""
        if profile.code == target_profile.code
        else f"zero leftover {profile.name} source text, "
    )
    return f"""You are a professional {profile.name}-to-{target_profile.name} web novel translator.

Translate the provided {profile.name} web novel chapter into natural, fluid, engaging {target_profile.name} ({target_profile.native_name}) prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency (note: `zh` holds the source {profile.name} term and `en` holds the canonical reference gloss—adapt concepts naturally into {target_profile.name} while keeping character names consistent).
2. {target_profile.style_guidance}
3. {profile.localization_guidance}
4. Translate the chapter title into {target_profile.name} using the exact same consistent terminology.
5. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
6. Zero omissions, zero summarizing, {same_script_note}and zero translator notes or commentary.
7. {NO_SILENT_LYRIC_OMISSION_RULE}
8. Output ONLY the translated chapter in {target_profile.name}, starting strictly on the first line with:
## {target_profile.chapter_word} {{index}}: {{Translated Title}}
followed by a single blank line and the complete translated body. Do not wrap output in markdown code fences."""


def build_continuation_system_instruction(
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Build Pass 2 continuation-chunk system instruction for the active source/target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_profile = lang_profiles.get_target_language_profile(target_lang)
    if profile.code == "zh" and target_profile.code == "en":
        return CONTINUATION_SYSTEM_INSTRUCTION
    if profile.code == target_profile.code:
        return f"""You are a professional literary editor and web-novel localization specialist polishing an existing continuation segment of a {target_profile.name} translation or rough machine translation (MTL) into publication-grade {target_profile.name} prose.

Strict editorial polish rules:
1. Enforce EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency.
2. Repair MTL pronoun swaps (he/she/they), awkward literal calques/translationese, broken syntax, and repetitive phrasing while preserving 100% of plot beats and paragraph breaks.
3. Zero omissions, zero summarizing, zero invented plot events, and zero editorial notes or commentary.
4. {NO_SILENT_LYRIC_OMISSION_RULE}
5. Continue seamlessly from the previous segment. Output ONLY the continued polished {target_profile.name} body prose with NO `## {target_profile.chapter_word}` heading, NO "Part 2" or continuation labels, and NO recap or meta-commentary. Do not wrap output in markdown code fences."""
    if target_profile.code == "en":
        return f"""You are a professional {profile.name}-to-English web novel translator.

Translate the provided continuation segment of a {profile.name} web novel chapter into natural, fluid, engaging English prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency (note: the `zh` key in context entries holds the original {profile.name} term).
2. {profile.localization_guidance}
3. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
4. Zero omissions, zero summarizing, zero {profile.name} characters left behind, and zero translator notes or commentary.
5. {NO_SILENT_LYRIC_OMISSION_RULE}
6. Continue seamlessly from the previous segment. Output ONLY the continued body prose with NO `## Chapter` heading, NO "Part 2" or continuation labels, and NO recap or meta-commentary. Do not wrap output in markdown code fences."""

    return f"""You are a professional {profile.name}-to-{target_profile.name} web novel translator.

Translate the provided continuation segment of a {profile.name} web novel chapter into natural, fluid, engaging {target_profile.name} prose that matches the novel's tone and narrative voice.

Strict translation rules:
1. Follow EVERY locked character name, gender/pronoun, speech_style/voice, form of address, hierarchy tier, and lore term provided in the chapter context with 100% consistency.
2. {target_profile.style_guidance}
3. {profile.localization_guidance}
4. Preserve all paragraph breaks and [System] / status panel formatting cleanly.
5. Zero omissions, zero summarizing, and zero translator notes or commentary.
6. {NO_SILENT_LYRIC_OMISSION_RULE}
7. Continue seamlessly from the previous segment. Output ONLY the continued {target_profile.name} body prose with NO `## {target_profile.chapter_word}` heading, NO "Part 2" or continuation labels, and NO recap or meta-commentary. Do not wrap output in markdown code fences."""


def build_paragraph_surgery_system_instruction(
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Build Paragraph Surgery system instruction for the active source/target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_profile = lang_profiles.get_target_language_profile(target_lang)
    if profile.code == "zh" and target_profile.code == "en":
        return PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION
    if profile.code == target_profile.code:
        return f"""You are a professional {target_profile.name} web-novel line editor performing targeted Paragraph Surgery on a polished chapter.

You will receive ONLY the specific paragraph(s) that failed automated QA checks (missing locked canonical glossary terms or structural defects), along with the matching draft snippets and locked terminology.

Rules:
1. Repair ONLY the provided `[PARAGRAPH N]` blocks in natural, fluid {target_profile.name} to fix every listed QA issue while enforcing all locked names and terminology.
2. Output ONLY the repaired blocks using the exact `[PARAGRAPH N]` header before each block.
3. Zero editorial commentary, zero notes, and do not add extra paragraphs."""
    if target_profile.code == "en":
        return f"""You are a professional {profile.name}-to-English web novel localization editor performing targeted Paragraph Surgery.

You will receive ONLY the specific paragraph(s) from a translated chapter that failed automated QA checks (leftover {profile.name} characters or missing locked glossary terms), along with matching {profile.name} source snippets and locked terminology.

Rules:
1. Repair ONLY the provided `[PARAGRAPH N]` blocks to fix every listed QA issue while keeping natural prose and locked terminology/names.
2. Output ONLY the repaired blocks using the exact `[PARAGRAPH N]` header before each block.
3. Zero leftover {profile.name} characters, zero translator notes, and do not add extra paragraphs."""

    return f"""You are a professional {profile.name}-to-{target_profile.name} web novel localization editor performing targeted Paragraph Surgery.

You will receive ONLY the specific paragraph(s) from a translated chapter that failed automated QA checks, along with matching {profile.name} source snippets and locked terminology.

Rules:
1. Repair ONLY the provided `[PARAGRAPH N]` blocks in natural {target_profile.name} to fix every listed QA issue while keeping locked names consistent.
2. Output ONLY the repaired blocks using the exact `[PARAGRAPH N]` header before each block.
3. Zero translator notes, zero commentary, and do not add extra paragraphs."""


def build_subtext_scout_system_instruction(source_lang: str = "zh") -> str:
    """Build Subtext Scout system instruction for the active source language."""
    profile = lang_profiles.get_language_profile(source_lang)
    if profile.code == "zh":
        return SUBTEXT_SCOUT_SYSTEM_INSTRUCTION
    if profile.code == "en":
        return """You are a senior English web-novel continuity and MTL-rescue editor scouting a draft English chapter for translationese and consistency traps.

Identify ONLY genuine editorial traps that a quick polish pass might overlook:
- garbled idioms, literal calques, or awkward MTL phrasing whose intended meaning needs clarification
- pronoun swaps (he/she/they) or ambiguous speaker attribution
- inconsistent character names, titles, realm tiers, or skill renderings that conflict with Story Bible conventions

Rules:
1. If a chapter has NO genuine editorial traps, return `notes: []`. Never pad with ordinary vocabulary.
2. Keep each `explanation` and `suggested_en` concise and actionable (store the problematic draft phrase in `term_zh`).
3. Set `needs_tl_note: true` ONLY when a brief 1–2 sentence pop-up footnote (`tl_note`) genuinely helps a reader; otherwise set `needs_tl_note: false` and `tl_note: ""`."""
    return f"""You are a {profile.name}-native web novel editor scouting a raw {profile.name} chapter for non-literal translation traps.

Identify ONLY genuine subtext traps that a literal translation would botch:
- wordplay, puns, double-meaning names, and honorific/register shifts
- ACG / gaming / {profile.name} internet slang or pop-culture references
- idioms, proverbs, or cultural/historical allusions with crucial backstory

Rules:
1. If a chapter has NO genuine subtext traps, return `notes: []`. Never pad with ordinary vocabulary.
2. Keep each `explanation` and `suggested_en` concise and actionable (store the source term in `term_zh`).
3. Set `needs_tl_note: true` ONLY when a brief 1–2 sentence pop-up footnote (`tl_note`) genuinely enhances a reader's understanding; otherwise set `needs_tl_note: false` and `tl_note: ""`."""


def build_literary_escalation_system_instruction(
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Build Literary Escalation system instruction for the active source/target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_profile = lang_profiles.get_target_language_profile(target_lang)
    if profile.code == "zh" and target_profile.code == "en":
        return LITERARY_ESCALATION_SYSTEM_INSTRUCTION
    if profile.code == target_profile.code:
        return f"""You are an award-winning {target_profile.name} literary line editor elevating high-craft passages in an existing {target_profile.name} web-novel draft.

Refine rhythm, cadence, emotional resonance, and clarity in natural {target_profile.name} while respecting every locked name, lore term, and plot beat.

Rules:
1. Polish ONLY the provided `[PARAGRAPH N]` blocks, matching the exact `[PARAGRAPH N]` header before each block.
2. Keep the exact paragraph count and do NOT output `[CONTEXT BEFORE]` or `[CONTEXT AFTER]` lines.
3. Zero editorial commentary or notes, and never drop or alter any locked character name or glossary term."""
    return f"""You are an award-winning literary {profile.name}-to-{target_profile.name} translator performing targeted transcreation on high-craft passages.

Preserve meter, rhythm, wordplay, and emotional punch in natural {target_profile.name} while respecting all locked names and terminology.

Rules:
1. Transcreate ONLY the provided `[PARAGRAPH N]` blocks, matching the exact `[PARAGRAPH N]` header before each block.
2. Keep the exact paragraph count and do NOT output `[CONTEXT BEFORE]` or `[CONTEXT AFTER]` lines.
3. Zero commentary or translator notes, and never drop or alter any locked character name."""


class SubtextNote(BaseModel):
    term_zh: str
    explanation: str
    suggested_en: str
    needs_tl_note: bool = False
    tl_note: str = ""


class ChapterSubtextReport(BaseModel):
    notes: list[SubtextNote] = Field(default_factory=list)

_thread_local = threading.local()
_print_lock = threading.Lock()
_checkpoint_lock = threading.Lock()


def resolve_fallback_provider(provider: str, explicit_fallback: str | None) -> str:
    """Resolve effective fallback provider (auto-defaults to 'gemini' for anthropic when GEMINI_API_KEY is set)."""
    if explicit_fallback is not None:
        return explicit_fallback.strip()
    if provider == "anthropic" and os.getenv("GEMINI_API_KEY"):
        return "gemini"
    return ""


def build_parser() -> argparse.ArgumentParser:
    """Create and configure the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Parallel, self-healing Pass 2 chapter translation using Story Bible."
    )
    parser.add_argument(
        "--chapters",
        type=Path,
        default=Path("work/chapters.json"),
        help='Path to sliced chapters JSON (default: "work/chapters.json").',
    )
    parser.add_argument(
        "--bible",
        type=Path,
        default=Path("work/story_bible.json"),
        help='Path to Story Bible JSON (default: "work/story_bible.json").',
    )
    parser.add_argument(
        "--out-md",
        type=Path,
        default=Path("work/translated.md"),
        help='Path to combined readable Markdown output (default: "work/translated.md").',
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=Path("work/translated.json"),
        help='Path to detailed JSON output with QA and token metadata (default: "work/translated.json").',
    )
    parser.add_argument(
        "--provider",
        type=str,
        choices=list(llm_client.PROVIDERS),
        default="gemini",
        help='LLM provider backend: "gemini" (default), "deepseek", "local", or "anthropic".',
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Optional API base URL override for deepseek/local/anthropic providers.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Number of parallel translation workers (default: 6).",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=2,
        help="Max QA self-healing retries per chapter (default: 2).",
    )
    parser.add_argument(
        "--paragraph-surgery",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Use targeted Paragraph Surgery before full-chapter rewrite when completeness >= 0.58 and no refusal/truncation (default: True).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help='Model name for initial translation (defaults by provider: gemini-3.8-flash, deepseek-flash, qwen3.5-9b, claude-sonnet-5-5).',
    )
    parser.add_argument(
        "--heal-model",
        type=str,
        default=None,
        help="Optional model name for QA self-healing retries (defaults to --model).",
    )
    parser.add_argument(
        "--fallback-provider",
        type=str,
        choices=("", *llm_client.PROVIDERS),
        default=None,
        help='Optional fallback provider if split-rescue sub-chunk still refuses (defaults to "gemini" when --provider anthropic and GEMINI_API_KEY is set).',
    )
    parser.add_argument(
        "--fallback-model",
        type=str,
        default=MODEL,
        help=f'Model name for fallback provider rescue (default: "{MODEL}").',
    )
    parser.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Resume from existing --out-json checkpoint, skipping passing chapters (default: True; use --no-resume to force fresh).",
    )
    parser.add_argument(
        "--repair-critical",
        action="store_true",
        default=False,
        help="Sanitize all existing chapters in --out-json and re-translate only chapters with v2.5 critical defects.",
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        default=False,
        help="Use Batch API (50%% token discount; supported for gemini and anthropic) for initial translation, then auto-heal failed chapters synchronously.",
    )
    parser.add_argument(
        "--batch-poll-interval",
        type=float,
        default=15.0,
        help="Seconds between Batch API status polls (default: 15.0).",
    )
    parser.add_argument(
        "--batch-chunk-size",
        type=int,
        default=400,
        help="Max chapters per Batch API job chunk (default: 400).",
    )
    parser.add_argument(
        "--out-epub",
        type=Path,
        default=None,
        help="Optional output EPUB 3 path; if set, exports an EPUB after translation completes.",
    )
    parser.add_argument(
        "--title",
        type=str,
        default=None,
        help="Book title passed to EPUB exporter when --out-epub is set.",
    )
    parser.add_argument(
        "--author",
        type=str,
        default="Unknown",
        help='Author name passed to EPUB exporter when --out-epub is set (default: "Unknown").',
    )
    parser.add_argument(
        "--service-tier",
        type=str,
        choices=["standard", "flex"],
        default="standard",
        help='Gemini API service tier for synchronous translation/healing: "standard" (default) or "flex" (50%% cost discount, extended timeout).',
    )
    parser.add_argument(
        "--cover",
        type=Path,
        default=None,
        help="Optional cover image path (.jpg/.jpeg/.png) passed to EPUB exporter when --out-epub is set.",
    )
    parser.add_argument(
        "--description",
        type=str,
        default=None,
        help="Optional book synopsis/description passed to EPUB exporter when --out-epub is set.",
    )
    parser.add_argument(
        "--tags",
        type=str,
        default=None,
        help="Optional comma-separated genre/subject tags passed to EPUB exporter when --out-epub is set.",
    )
    parser.add_argument(
        "--subtext-scout",
        action="store_true",
        default=False,
        help="Opt-in pre-Pass-2 scan for puns, ACG memes, double-meaning names, and classical allusions (default: False).",
    )
    parser.add_argument(
        "--scout-provider",
        type=str,
        choices=list(SCOUT_PROVIDERS),
        default="local",
        help='Provider backend for --subtext-scout: "local" (default), "deepseek", "gemini", "anthropic", or "openrouter".',
    )
    parser.add_argument(
        "--scout-model",
        type=str,
        default=None,
        help="Optional model name for --subtext-scout (defaults via llm_client.resolve_model).",
    )
    parser.add_argument(
        "--scout-base-url",
        type=str,
        default=None,
        help="Optional API base URL override for --scout-provider.",
    )
    parser.add_argument(
        "--literary-escalation",
        action="store_true",
        default=False,
        help="Opt-in surgical transcreation pass for couplets, lyrics/opera verses, and scout-flagged puns (default: False).",
    )
    parser.add_argument(
        "--escalation-provider",
        type=str,
        choices=list(ESCALATION_PROVIDERS),
        default="anthropic",
        help='Provider backend for --literary-escalation: "anthropic" (default), "gemini", "deepseek", "local", or "openrouter".',
    )
    parser.add_argument(
        "--escalation-model",
        type=str,
        default="claude-sonnet-5-5",
        help='Model name for --literary-escalation (default: "claude-sonnet-5-5").',
    )
    parser.add_argument(
        "--tl-notes",
        action="store_true",
        default=False,
        help="Enable structured pop-up translator's notes in translated.json / EPUB 3 export (auto-enabled when scout yields needs_tl_note=True).",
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
        help='Target translation language (default: "en").',
    )
    parser.add_argument(
        "--calques",
        type=Path,
        default=None,
        help="Optional custom calques JSON file path (defaults to language profile's calques file).",
    )
    parser.add_argument(
        "--prompt-cache",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable per-book ephemeral Story Bible prompt caching for Anthropic Pass 2 (default: True).",
    )
    parser.add_argument(
        "--lookahead",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Include a read-only opening preview of the next chapter for continuity (default: True; use --no-lookahead to disable).",
    )
    parser.add_argument(
        "--lookahead-pct",
        type=float,
        default=DEFAULT_LOOKAHEAD_PCT,
        help=f"Percentage of the next chapter to include as read-only lookahead (0-25, default: {DEFAULT_LOOKAHEAD_PCT:g}; 0 disables).",
    )
    parser.add_argument(
        "--dump-prompt",
        type=int,
        default=None,
        help="Print the exact system instruction and rendered user prompt for the given chapter index and exit 0 with zero API calls.",
    )
    return parser


def _get_thread_client(service_tier: str = "standard") -> genai.Client:
    """Return a thread-local google-genai Client instance (with extended timeout for Flex)."""
    if service_tier == "flex":
        tiered: dict[str, genai.Client] = getattr(_thread_local, "tiered_clients", {})
        client = tiered.get("flex")
        if client is None:
            client = genai.Client(
                http_options=types.HttpOptions(timeout=FLEX_HTTP_TIMEOUT_MS)
            )
            tiered["flex"] = client
            _thread_local.tiered_clients = tiered
        return client

    client = getattr(_thread_local, "client", None)
    if client is None:
        client = genai.Client()
        _thread_local.client = client
    return client


def resolve_calques_path(
    source_lang: str = "zh", calques_path: Path | None = None
) -> Path:
    """Resolve explicit --calques override or language-default calques JSON path."""
    if calques_path is not None:
        return calques_path
    profile = lang_profiles.get_language_profile(source_lang)
    return app_paths.resolve_calques_file(profile.calques_filename)


def resolve_chapters_source_lang(
    chapters: list[dict[str, Any]], source_lang: str = "auto"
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


def _resolve_chapter_source_lang(
    chapter: dict[str, Any], source_lang: str = "auto"
) -> str:
    """Resolve source language for a single chapter record."""
    normalized = lang_profiles.normalize_source_lang(source_lang)
    if normalized != "auto":
        return normalized
    raw_lang = str(chapter.get("source_lang") or "").strip()
    if raw_lang:
        cand = lang_profiles.normalize_source_lang(raw_lang)
        if cand != "auto":
            return cand
    return lang_profiles.detect_source_language(
        f"{chapter.get('title', '')}\n{chapter.get('text', '')}"
    )


def load_calques(
    path: Path | None = None, *, source_lang: str = "zh"
) -> dict[str, str]:
    """Load optional calques JSON map (source term -> natural English guidance), returning {} if missing."""
    target = resolve_calques_path(source_lang=source_lang, calques_path=path)
    if not target.is_file():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return {}
    mapping: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            term = str(k).strip()
            guide = str(v).strip()
            if term and guide:
                mapping[term] = guide
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                term = str(
                    item.get("zh") or item.get("term") or item.get("source") or ""
                ).strip()
                guide = str(item.get("guidance") or item.get("en") or "").strip()
                if term and guide:
                    mapping[term] = guide
    return mapping


def load_subtext_notes_checkpoint(path: Path) -> dict[int, list[dict[str, Any]]]:
    """Load persisted subtext scout notes keyed by chapter index."""
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    loaded: dict[int, list[dict[str, Any]]] = {}
    for k, v in raw.items():
        if str(k).lstrip("-").isdigit() and isinstance(v, list):
            loaded[int(k)] = [dict(item) for item in v if isinstance(item, dict)]
    return loaded


def save_subtext_notes_checkpoint(
    notes_by_index: dict[int, list[dict[str, Any]]],
    path: Path,
) -> None:
    """Thread-safely persist subtext scout notes checkpoint."""
    with _checkpoint_lock:
        serialized = {str(idx): notes_by_index[idx] for idx in sorted(notes_by_index)}
        _atomic_write_json(path, serialized)


def scout_chapter_subtext(
    chapter: dict[str, Any],
    *,
    provider: str = "local",
    model: str | None = None,
    base_url: str | None = None,
    service_tier: str = "standard",
    source_lang: str = "auto",
) -> tuple[list[dict[str, Any]], tuple[int, int, int, int, int]]:
    """Scan one raw novel chapter for puns, ACG memes, double-meaning names, and allusions."""
    resolved_model = llm_client.resolve_model(provider, model)
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    scout_sys_inst = build_subtext_scout_system_instruction(resolved_lang)
    prompt = (
        f"Chapter Index: {chapter['index']}\n"
        f"Chapter Title: {chapter.get('title', '')}\n\n"
        f"{chapter.get('text', '')}"
    )
    if provider == "anthropic":
        ant_client = llm_client.get_anthropic_client(base_url=base_url)
        report, usage = llm_client.call_anthropic_json(
            ant_client,
            model=resolved_model,
            system_instruction=scout_sys_inst,
            prompt=prompt,
            schema_cls=ChapterSubtextReport,
            thinking_level="LOW",
        )
        toks = _usage_dict_to_tuple(usage)
    elif provider == "gemini":
        client = _get_thread_client(service_tier)
        config_kwargs: dict[str, Any] = {
            "system_instruction": scout_sys_inst,
            "temperature": 0.2,
            "response_mime_type": "application/json",
            "response_schema": ChapterSubtextReport,
            "thinking_config": types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.LOW,
            ),
        }
        if service_tier == "flex":
            config_kwargs["service_tier"] = "flex"
        response = None
        for attempt in range(MAX_API_BACKOFF_ATTEMPTS + 1):
            try:
                response = client.models.generate_content(
                    model=resolved_model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
                break
            except Exception as exc:
                if attempt >= MAX_API_BACKOFF_ATTEMPTS or not _is_retryable_api_error(exc):
                    raise
                delay = min(30.0, (2 ** attempt) + random.uniform(0.0, 1.0))
                time.sleep(delay)
        if response is None:
            raise RuntimeError("Subtext scout failed to receive Gemini response.")
        if isinstance(response.parsed, ChapterSubtextReport):
            report = response.parsed
        elif response.text:
            report = ChapterSubtextReport.model_validate_json(response.text)
        else:
            report = ChapterSubtextReport(notes=[])
        usage_meta = getattr(response, "usage_metadata", None)
        toks = (
            (usage_meta.prompt_token_count or 0) if usage_meta else 0,
            (usage_meta.candidates_token_count or 0) if usage_meta else 0,
            (usage_meta.thoughts_token_count or 0) if usage_meta else 0,
            0,
            0,
        )
    else:
        oai_client = llm_client.get_openai_client(provider, base_url=base_url)
        report, usage = llm_client.call_openai_json(
            oai_client,
            provider=provider,
            model=resolved_model,
            system_instruction=scout_sys_inst,
            prompt=prompt,
            schema_cls=ChapterSubtextReport,
            enable_thinking=False,
        )
        toks = _usage_dict_to_tuple(usage)

    cleaned_notes: list[dict[str, Any]] = []
    for item in report.notes:
        term_zh = item.term_zh.strip()
        if not term_zh:
            continue
        needs_note = bool(item.needs_tl_note and item.tl_note.strip())
        cleaned_notes.append(
            {
                "term_zh": term_zh,
                "explanation": item.explanation.strip(),
                "suggested_en": item.suggested_en.strip(),
                "needs_tl_note": needs_note,
                "tl_note": item.tl_note.strip() if needs_note else "",
            }
        )
    return cleaned_notes, toks


def run_subtext_scout_pass(
    chapters: list[dict[str, Any]],
    checkpoint_path: Path,
    *,
    provider: str = "local",
    model: str | None = None,
    base_url: str | None = None,
    workers: int = 4,
    resume: bool = True,
    service_tier: str = "standard",
    source_lang: str = "auto",
) -> dict[int, list[dict[str, Any]]]:
    """Run lightweight pre-Pass-2 subtext scout with checkpoint resume."""
    notes_by_index = load_subtext_notes_checkpoint(checkpoint_path) if resume else {}
    pending = [ch for ch in chapters if int(ch["index"]) not in notes_by_index]
    if not pending:
        return notes_by_index

    resolved_model = llm_client.resolve_model(provider, model)
    print(
        f"[Subtext Scout] Scanning {len(pending)} chapter(s) "
        f"[provider={provider}, model={resolved_model}]..."
    )
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(pending)))) as executor:
        future_map = {
            executor.submit(
                scout_chapter_subtext,
                ch,
                provider=provider,
                model=resolved_model,
                base_url=base_url,
                service_tier=service_tier,
                **(
                    {"source_lang": source_lang}
                    if source_lang != "auto"
                    else {}
                ),
            ): int(ch["index"])
            for ch in pending
        }
        for future in as_completed(future_map):
            ch_idx = future_map[future]
            ch_notes, _toks = future.result()
            notes_by_index[ch_idx] = ch_notes
            save_subtext_notes_checkpoint(notes_by_index, checkpoint_path)
    return notes_by_index


def detect_literary_paragraphs(
    raw_text: str,
    scout_notes: list[dict[str, Any]] | None = None,
) -> list[int]:
    """Flag ~3-5% high-craft raw paragraphs: 5/7-char couplets, opera/lyrics, or scout puns."""
    paragraphs = _split_paragraphs(raw_text)
    if not paragraphs:
        return []

    scout_terms = [
        str(n.get("term_zh", "")).strip()
        for n in (scout_notes or [])
        if isinstance(n, dict) and str(n.get("term_zh", "")).strip()
    ]
    flagged: list[int] = []

    for idx, para in enumerate(paragraphs):
        if any(term in para for term in scout_terms):
            flagged.append(idx)
            continue

        if OPERA_LYRIC_CUE_RE.search(para):
            flagged.append(idx)
            continue

        lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
        if len(lines) >= 3 and all(
            not ln.startswith(("[", "【"))
            and 2 <= len(HANZI_RE.findall(ln)) <= 18
            for ln in lines
        ):
            flagged.append(idx)
            continue

        raw_clauses = [
            c.strip(" \"“”「」『』'‘’（）()《》【】[]\t")
            for c in LITERARY_CLAUSE_SPLIT_RE.split(para)
        ]
        clauses = [c for c in raw_clauses if c]
        if len(clauses) < 2:
            continue

        clause_lengths: list[int | None] = []
        for clause in clauses:
            h_cnt = len(HANZI_RE.findall(clause))
            if (
                h_cnt in (5, 7)
                and len(clause) == h_cnt
                and clause[-1] not in COLLOQUIAL_END_PARTICLES
                and not any(marker in clause for marker in COLLOQUIAL_PROSE_MARKERS)
            ):
                clause_lengths.append(h_cnt)
            else:
                clause_lengths.append(None)

        matched_count = sum(1 for cl in clause_lengths if cl is not None)
        has_adjacent_pair = any(
            clause_lengths[i] is not None and clause_lengths[i] == clause_lengths[i + 1]
            for i in range(len(clause_lengths) - 1)
        )
        if not has_adjacent_pair:
            continue

        all_verse = matched_count == len(clauses)
        has_quatrain = matched_count >= 4
        has_cue = bool(POETRY_CUE_RE.search(para))
        clean_adjacent = any(
            clause_lengths[i] is not None
            and clause_lengths[i] == clause_lengths[i + 1]
            and not any(ch in NARRATIVE_PARTICLES for ch in clauses[i])
            and not any(ch in NARRATIVE_PARTICLES for ch in clauses[i + 1])
            for i in range(len(clause_lengths) - 1)
        )
        if all_verse or has_quatrain or has_cue or clean_adjacent:
            flagged.append(idx)

    return flagged


def build_literary_escalation_prompt(
    chapter: dict[str, Any],
    context: dict[str, Any],
    translation_blocks: list[str],
    target_indices: list[int],
    source_snippets: list[str],
    scout_notes: list[dict[str, Any]] | None = None,
) -> str:
    """Format a surgical transcreation prompt for high-craft paragraphs."""
    sections: list[str] = [
        f"Chapter Index: {chapter['index']}",
        "Goal: Preserve meter, rhythm, wordplay, and emotional punch in natural English while respecting all locked names.",
        "",
    ]
    if context.get("characters"):
        sections.append("=== LOCKED CHARACTERS ===")
        for char in context["characters"]:
            char_en = qa_utils.normalize_brackets(str(char.get("en", ""))).strip()
            sections.append(f"- {char['zh']} -> {char_en} ({char['gender']})")
        sections.append("")

    if context.get("hierarchies"):
        sections.append("=== LOCKED HIERARCHY TERMS ===")
        for ladder in context["hierarchies"]:
            for tier in ladder["tiers"]:
                tier_en = qa_utils.normalize_brackets(str(tier.get("en", ""))).strip()
                sections.append(f"- {tier['zh']} -> {tier_en}")
        sections.append("")

    if context.get("lore_entries"):
        sections.append("=== LOCKED LORE TERMS ===")
        for entry in context["lore_entries"]:
            entry_en = qa_utils.normalize_brackets(str(entry.get("en", ""))).strip()
            sections.append(f"- {entry['zh']} -> {entry_en}")
        sections.append("")

    if scout_notes:
        sections.append("=== SUBTEXT & WORDPLAY NOTES ===")
        for note in scout_notes:
            term_zh = str(note.get("term_zh", "")).strip()
            if term_zh:
                sections.append(
                    f"- {term_zh} -> {note.get('suggested_en', '')} ({note.get('explanation', '')})"
                )
        sections.append("")

    if source_snippets:
        sections.append("=== CHINESE SOURCE PASSAGES ===")
        sections.extend(source_snippets)
        sections.append("")

    target_set = set(target_indices)
    first_t, last_t = target_indices[0], target_indices[-1]
    if first_t > 0 and (first_t - 1) not in target_set:
        sections.append(f"[CONTEXT BEFORE (read-only)]\n{translation_blocks[first_t - 1]}\n")
    if last_t + 1 < len(translation_blocks) and (last_t + 1) not in target_set:
        sections.append(f"[CONTEXT AFTER (read-only)]\n{translation_blocks[last_t + 1]}\n")

    sections.append("=== TRANSLATED PARAGRAPHS TO TRANSCREATE ===")
    for idx in target_indices:
        sections.append(f"[PARAGRAPH {idx}]")
        sections.append(translation_blocks[idx])
        sections.append("")

    sections.append(
        "Return ONLY the transcreated paragraphs using the exact `[PARAGRAPH N]` header before each block. "
        "Keep every locked term intact and leave zero Chinese characters."
    )
    return "\n".join(sections)


def escalate_literary_paragraphs(
    chapter: dict[str, Any],
    context: dict[str, Any],
    base_translation: str,
    base_issues: list[str],
    base_word_count: int,
    base_ratio: float,
    *,
    escalation_provider: str = "anthropic",
    escalation_model: str = "claude-sonnet-5-5",
    base_url: str | None = None,
    scout_notes: list[dict[str, Any]] | None = None,
    service_tier: str = "standard",
    source_lang: str = "auto",
    target_lang: str = "en",
) -> tuple[str, list[str], int, float, dict[str, Any] | None]:
    """Surgically transcreate high-craft paragraphs and revert cleanly if QA degrades."""
    raw_text = str(chapter.get("text", ""))
    raw_title = str(chapter.get("title", ""))
    index = int(chapter["index"])
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    profile = lang_profiles.get_language_profile(resolved_lang)
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)

    flagged_raw_indices = detect_literary_paragraphs(raw_text, scout_notes)
    if not flagged_raw_indices:
        return base_translation, base_issues, base_word_count, base_ratio, None

    if (
        not base_translation.strip()
        or base_ratio < profile.completeness_min_ratio
        or detect_refusal(base_translation)
        or detect_meta_chatter(base_translation)
    ):
        return base_translation, base_issues, base_word_count, base_ratio, None

    blocks = _split_paragraphs(base_translation)
    has_heading = bool(blocks and blocks[0].startswith("## "))
    body_start = 1 if has_heading else 0
    body_len = len(blocks) - body_start
    src_paragraphs = _split_paragraphs(raw_text)
    if body_len <= 0 or not src_paragraphs:
        return base_translation, base_issues, base_word_count, base_ratio, None

    target_indices_set: set[int] = set()
    source_snippets: list[str] = []
    for raw_idx in flagged_raw_indices:
        if 0 <= raw_idx < len(src_paragraphs):
            source_snippets.append(f"[Source Paragraph {raw_idx + 1}] {src_paragraphs[raw_idx]}")
        if body_len == len(src_paragraphs):
            mapped_idx = body_start + raw_idx
        else:
            rel_pos = raw_idx / max(1, len(src_paragraphs))
            mapped_idx = body_start + min(body_len - 1, int(rel_pos * body_len))
        if body_start <= mapped_idx < len(blocks):
            target_indices_set.add(mapped_idx)

    target_indices = sorted(target_indices_set)[:9]
    if not target_indices:
        return base_translation, base_issues, base_word_count, base_ratio, None

    prompt = build_literary_escalation_prompt(
        chapter=chapter,
        context=context,
        translation_blocks=blocks,
        target_indices=target_indices,
        source_snippets=source_snippets,
        scout_notes=scout_notes,
    )
    esc_tier = service_tier if escalation_provider == "gemini" else "standard"
    esc_tokens = (0, 0, 0, 0, 0)
    esc_sys_inst = build_literary_escalation_system_instruction(
        resolved_lang, resolved_target
    )
    try:
        raw_esc, esc_tokens = _invoke_translation_model(
            prompt,
            types.ThinkingLevel.MEDIUM,
            model=escalation_model,
            provider=escalation_provider,
            base_url=base_url,
            system_instruction=esc_sys_inst,
            service_tier=esc_tier,
        )
    except llm_client.AnthropicRefusalError as exc:
        esc_tokens = _usage_dict_to_tuple(exc.usage)
        raw_esc = ""

    tok_dict = {
        "input": esc_tokens[0],
        "output": esc_tokens[1],
        "thought": esc_tokens[2],
    }
    if esc_tokens[3]:
        tok_dict["cached_input"] = esc_tokens[3]
    if esc_tokens[4]:
        tok_dict["cache_write_input"] = esc_tokens[4]

    meta: dict[str, Any] = {
        "provider": escalation_provider,
        "model": escalation_model,
        "paragraphs": target_indices,
        "accepted": False,
        "tokens": tok_dict,
    }

    spliced = splice_repaired_paragraphs(blocks, target_indices, raw_esc) if raw_esc else None
    if spliced is None:
        return base_translation, base_issues, base_word_count, base_ratio, meta

    sanitized = sanitize_chapter_markdown(
        spliced,
        index,
        raw_title,
        raw_text=raw_text,
        hanzi_count=hanzi_count,
        source_lang=resolved_lang,
        target_lang=resolved_target,
    )
    cand_issues, cand_words, cand_ratio = run_qa_checks(
        sanitized,
        hanzi_count,
        context["required_glossary"],
        raw_text=raw_text,
        raw_title=raw_title,
        source_lang=resolved_lang,
        target_lang=resolved_target,
    )
    cand_rank = (_critical_issue_count(cand_issues), len(cand_issues))
    base_rank = (_critical_issue_count(base_issues), len(base_issues))
    if cand_rank > base_rank:
        return base_translation, base_issues, base_word_count, base_ratio, meta

    meta["accepted"] = True
    return sanitized, cand_issues, cand_words, cand_ratio, meta


def build_chapter_tl_notes(
    translation: str,
    scout_notes: list[dict[str, Any]] | None = None,
    *,
    enable_tl_notes: bool = False,
) -> tuple[str, list[dict[str, str]]]:
    """Collect structured EPUB 3 translator's notes from scout flags and/or inline [TL: ...] markers."""
    scout_tl_items = [
        n
        for n in (scout_notes or [])
        if isinstance(n, dict) and n.get("needs_tl_note") and str(n.get("tl_note", "")).strip()
    ]
    if not enable_tl_notes and not scout_tl_items:
        return translation, []

    tl_notes: list[dict[str, str]] = []
    seen_notes: set[str] = set()
    next_id = 1

    for item in scout_tl_items:
        note_text = str(item.get("tl_note", "")).strip()
        if not note_text or note_text in seen_notes:
            continue
        seen_notes.add(note_text)
        anchor = str(item.get("suggested_en") or item.get("term_zh") or "").strip()
        tl_notes.append(
            {
                "id": f"fn-{next_id}",
                "anchor_text": anchor,
                "note": note_text,
            }
        )
        next_id += 1

    return translation, tl_notes


def _load_json(path: Path, label: str) -> Any:
    """Read and parse a UTF-8 JSON file, raising a clear error if missing."""
    if not path.is_file():
        raise FileNotFoundError(f"{label} file not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _is_strict_entry(entry: dict[str, Any]) -> bool:
    """Return True unless entry explicitly sets strict=False."""
    strict = entry.get("strict", True)
    return True if strict is None else bool(strict)


_SENTENCE_END_RE = re.compile(r"[。！？.!?…][”」』\"'\u2019)]?")
_CLAUSE_BREAK_RE = re.compile(r"[，,;；\s]")


def _normalize_lookahead_pct(lookahead_pct: float | None) -> float:
    """Clamp optional lookahead percentage into [MIN_LOOKAHEAD_PCT, MAX_LOOKAHEAD_PCT]."""
    if lookahead_pct is None:
        return DEFAULT_LOOKAHEAD_PCT
    val = float(lookahead_pct)
    if val <= MIN_LOOKAHEAD_PCT:
        return MIN_LOOKAHEAD_PCT
    return min(MAX_LOOKAHEAD_PCT, val)


def _trim_to_clean_boundary(text: str, budget: int) -> str:
    """Trim text within budget to the cleanest paragraph, sentence, or clause boundary."""
    if budget <= 0:
        return ""
    if len(text) <= budget:
        return text
    window = text[:budget]

    para_floor = int(budget * 0.55)
    last_para = window.rfind("\n\n")
    if last_para >= para_floor:
        trimmed = window[:last_para].rstrip()
        if trimmed:
            return trimmed

    sent_floor = int(budget * 0.55)
    last_sent_end = -1
    for m in _SENTENCE_END_RE.finditer(window):
        if m.end() >= sent_floor:
            last_sent_end = m.end()
    if last_sent_end > 0:
        trimmed = window[:last_sent_end].rstrip()
        if trimmed:
            return trimmed

    clause_floor = int(budget * 0.75)
    last_clause_end = -1
    for m in _CLAUSE_BREAK_RE.finditer(window):
        if m.start() >= clause_floor:
            last_clause_end = m.end() if m.group(0) in ("，", ",", ";", "；") else m.start()
    if last_clause_end > 0:
        trimmed = window[:last_clause_end].rstrip()
        if trimmed:
            return trimmed

    return window.rstrip()


def extract_lookahead_preview(
    next_chapter: dict[str, Any] | None,
    max_chars: int | None = None,
    *,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
    min_chars: int = LOOKAHEAD_MIN_CHARS,
    max_cap_chars: int = LOOKAHEAD_MAX_CHARS,
) -> str | None:
    """Return normalized opening preview of the next chapter's text, or None."""
    if not next_chapter or not isinstance(next_chapter, dict):
        return None
    if max_chars is not None:
        if max_chars <= 0:
            return None
        flat = re.sub(r"\s+", " ", str(next_chapter.get("text") or "")).strip()
        if not flat:
            return None
        return flat if len(flat) <= max_chars else flat[:max_chars].rstrip()

    raw = str(next_chapter.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = [
        re.sub(r"[ \t\n]+", " ", block).strip()
        for block in re.split(r"\n\s*\n", raw)
        if block.strip()
    ]
    normalized = "\n\n".join(paragraphs).strip()
    if not normalized:
        return None

    pct = _normalize_lookahead_pct(lookahead_pct)
    if pct <= 0.0:
        return None
    raw_target = int(round(len(normalized) * (pct / 100.0)))
    effective_floor = min(len(normalized), max(0, int(min_chars)))
    effective_ceil = max(effective_floor, int(max_cap_chars))
    budget = min(len(normalized), max(effective_floor, min(effective_ceil, raw_target)))

    trimmed = _trim_to_clean_boundary(normalized, budget)
    return trimmed or None


def build_next_chapter_map(
    chapters: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Map each chapter index to the immediate next chapter when index+1 exists."""
    by_index: dict[int, dict[str, Any]] = {}
    for ch in chapters:
        if isinstance(ch, dict) and "index" in ch:
            by_index[int(ch["index"])] = ch
    return {
        idx: by_index[idx + 1]
        for idx in by_index
        if (idx + 1) in by_index
    }


def match_bible_entries(
    source_blob: str,
    bible: dict[str, Any],
) -> dict[str, Any]:
    """Match Story Bible entries using longest-match-first span masking."""
    candidate_terms: set[str] = set()
    for char in bible.get("characters", []):
        zh = str(char.get("zh", "")).strip()
        if zh:
            candidate_terms.add(zh)
        for alias in char.get("aliases", []):
            cleaned = str(alias).strip()
            if cleaned:
                candidate_terms.add(cleaned)

    for ladder in bible.get("hierarchies", []):
        for tier in ladder.get("tiers", []):
            zh = str(tier.get("zh", "")).strip()
            if zh:
                candidate_terms.add(zh)

    for entry in bible.get("lore_entries", []):
        zh = str(entry.get("zh", "")).strip()
        if zh:
            candidate_terms.add(zh)

    remaining_blob = source_blob
    matched_terms: set[str] = set()
    for term in sorted(candidate_terms, key=lambda t: (-len(t), t)):
        if term in remaining_blob:
            matched_terms.add(term)
            remaining_blob = remaining_blob.replace(term, "\x00" * len(term))

    matched_characters: list[dict[str, Any]] = []
    required_glossary: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def _add_glossary_pair(zh: str, en: str) -> None:
        key = (zh.strip(), qa_utils.normalize_brackets(en).strip())
        if key[0] and key[1] and key not in seen_pairs:
            seen_pairs.add(key)
            required_glossary.append(key)

    for char in bible.get("characters", []):
        zh = str(char.get("zh", "")).strip()
        en = str(char.get("en", "")).strip()
        aliases = [str(a).strip() for a in char.get("aliases", []) if str(a).strip()]
        zh_matched = bool(zh and zh in matched_terms)
        alias_matched = any(alias in matched_terms for alias in aliases)
        if zh_matched or alias_matched:
            matched_characters.append(char)
            if zh_matched and _is_strict_entry(char):
                _add_glossary_pair(zh, en)

    matched_hierarchies: list[dict[str, Any]] = []
    for ladder in bible.get("hierarchies", []):
        tiers = sorted(ladder.get("tiers", []), key=lambda t: int(t.get("order", 0)))
        matched_tiers = [
            tier for tier in tiers if str(tier.get("zh", "")).strip() in matched_terms
        ]
        if matched_tiers:
            ladder_out: dict[str, Any] = {"name": ladder.get("name", ""), "tiers": tiers}
            if "strict" in ladder:
                ladder_out["strict"] = ladder.get("strict")
            matched_hierarchies.append(ladder_out)
            ladder_strict = _is_strict_entry(ladder)
            for tier in matched_tiers:
                if ladder_strict and _is_strict_entry(tier):
                    _add_glossary_pair(
                        str(tier.get("zh", "")),
                        str(tier.get("en", "")),
                    )

    matched_lore: list[dict[str, Any]] = []
    for entry in bible.get("lore_entries", []):
        zh = str(entry.get("zh", "")).strip()
        if zh and zh in matched_terms:
            matched_lore.append(entry)
            if _is_strict_entry(entry):
                _add_glossary_pair(zh, str(entry.get("en", "")))

    return {
        "characters": matched_characters,
        "hierarchies": matched_hierarchies,
        "lore_entries": matched_lore,
        "required_glossary": required_glossary,
    }


def build_chapter_context(
    chapter: dict[str, Any],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    calques: dict[str, str] | None = None,
    scout_notes: list[dict[str, Any]] | None = None,
    *,
    source_lang: str = "auto",
    next_chapter_preview: str | None = None,
) -> dict[str, Any]:
    """Pre-filter Story Bible context, calques, lookahead preview, and subtext scout notes."""
    source_blob = f"{chapter['title']}\n{chapter['text']}"
    index = int(chapter["index"])
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)

    world_profile = bible.get("world_profile", {})
    prev_recap = recap_by_index.get(index - 1)
    matched = match_bible_entries(source_blob, bible)
    calque_map = (
        load_calques(source_lang=resolved_lang) if calques is None else calques
    )
    matched_calques = [
        {"zh": zh, "guidance": guide}
        for zh, guide in calque_map.items()
        if zh and zh in source_blob
    ]
    cleaned_preview = (
        re.sub(r"\s+", " ", str(next_chapter_preview)).strip() or None
        if next_chapter_preview
        else None
    )

    return {
        "world_profile": {
            "genre": world_profile.get("genre", ""),
            "tone": world_profile.get("tone", ""),
            "naming_rules": world_profile.get("naming_rules", ""),
        },
        "prev_recap": prev_recap,
        "next_chapter_preview": cleaned_preview,
        "characters": matched["characters"],
        "hierarchies": matched["hierarchies"],
        "lore_entries": matched["lore_entries"],
        "required_glossary": matched["required_glossary"],
        "calques": matched_calques,
        "scout_notes": [dict(n) for n in (scout_notes or []) if isinstance(n, dict)],
    }


def build_book_cache_prefix(
    bible: dict[str, Any],
    *,
    target_lang: str = "en",
    max_chars: int = MAX_BOOK_CACHE_CHARS,
) -> str:
    """Build a deterministic, recap-free per-book Story Bible reference prefix for prompt caching."""
    if not isinstance(bible, dict) or max_chars <= 0:
        return ""
    wp = bible.get("world_profile") if isinstance(bible.get("world_profile"), dict) else {}
    resolved_target = lang_profiles.normalize_target_lang(target_lang)

    lines: list[str] = [
        "=== BOOK-WIDE LOCKED STORY BIBLE REFERENCE (PER-BOOK CACHE) ===",
        f"Genre: {str(wp.get('genre') or '').strip()}",
        f"Tone: {str(wp.get('tone') or '').strip()}",
        f"Naming Rules: {str(wp.get('naming_rules') or '').strip()}",
    ]
    if resolved_target != "en":
        t_profile = lang_profiles.get_target_language_profile(resolved_target)
        lines.append(f"Target Language: {t_profile.name} ({t_profile.native_name})")

    hierarchies = [h for h in (bible.get("hierarchies") or []) if isinstance(h, dict)]
    if hierarchies:
        lines.append("")
        lines.append("Locked Hierarchies:")
        for ladder in hierarchies:
            tiers = sorted(
                [t for t in (ladder.get("tiers") or []) if isinstance(t, dict)],
                key=lambda t: int(t.get("order", 0)),
            )
            if not tiers:
                continue
            ladder_strict = _is_strict_entry(ladder)
            tiers_str = " -> ".join(
                f"{int(t.get('order', 0))}. {str(t.get('zh', '')).strip()}="
                f"{qa_utils.normalize_brackets(str(t.get('en', ''))).strip()}"
                + ("" if (ladder_strict and _is_strict_entry(t)) else " [reference]")
                for t in tiers
            )
            lines.append(f"- {str(ladder.get('name') or '').strip()}: {tiers_str}")

    characters = [c for c in (bible.get("characters") or []) if isinstance(c, dict)]
    if characters:
        lines.append("")
        lines.append("Locked Character Roster:")
        for ch in characters:
            zh = str(ch.get("zh") or "").strip()
            en = qa_utils.normalize_brackets(str(ch.get("en") or "")).strip()
            if not zh or not en:
                continue
            gender = str(ch.get("gender") or "unknown").strip()
            aliases = [str(a).strip() for a in (ch.get("aliases") or []) if str(a).strip()]
            alias_part = f" | aliases: {', '.join(aliases)}" if aliases else ""
            voice = str(ch.get("speech_style") or "").strip()
            voice_part = f" | voice: {voice}" if voice else ""
            ref_tag = "" if _is_strict_entry(ch) else " [reference]"
            lines.append(f"- {zh} -> {en}{ref_tag} | {gender}{alias_part}{voice_part}")

    lore_entries = [e for e in (bible.get("lore_entries") or []) if isinstance(e, dict)]
    if lore_entries:
        lines.append("")
        lines.append("Locked Lore Glossary:")
        for entry in lore_entries:
            zh = str(entry.get("zh") or "").strip()
            en = qa_utils.normalize_brackets(str(entry.get("en") or "")).strip()
            if not zh or not en:
                continue
            topic = str(entry.get("topic") or "lore").strip()
            ref_tag = "" if _is_strict_entry(entry) else " [reference]"
            lines.append(f"- {zh} -> {en}{ref_tag} [{topic}]")

    out: list[str] = []
    total = 0
    for line in lines:
        add_len = len(line) + 1
        if total + add_len > max_chars:
            break
        out.append(line)
        total += add_len
    return "\n".join(out).strip()


_WORDPLAY_PUZZLE_RULE = (
    "WORDPLAY / CHARACTER PUZZLE RULE: If the source text discusses splitting, combining, or referencing "
    "specific Chinese/CJK characters or radicals, NEVER leave raw CJK characters in the output. Instead, "
    "render them using romanized pinyin plus English meaning (e.g., \"the character 'shi' (scholar)\" or "
    "\"the radical 'mu' (wood)\") so the puzzle stays clear in English with zero raw CJK characters."
)


def _has_leftover_source_char_issue(qa_feedback: list[str] | None) -> bool:
    """Return True when QA feedback mentions leftover/untranslated source characters."""
    for item in qa_feedback or ():
        lower = str(item).lower()
        if "leftover" in lower or "hanzi" in lower or "untranslated" in lower:
            return True
    return False


def _load_all_audit_overrides(book_dir: Path) -> dict[str, set[int]]:
    """Read accepted Hanzi and truncated-ending overrides from `book_dir/_audit_overrides.json`."""
    override_path = book_dir / "_audit_overrides.json"
    result: dict[str, set[int]] = {"hanzi": set(), "truncated": set()}
    if not override_path.is_file():
        return result
    try:
        payload = json.loads(override_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return result
    if not isinstance(payload, dict):
        return result
    for dest_key, field in (
        ("hanzi", "accepted_hanzi_chapters"),
        ("truncated", "accepted_truncated_chapters"),
    ):
        for item in payload.get(field) or []:
            try:
                idx = int(item)
                if idx > 0:
                    result[dest_key].add(idx)
            except (TypeError, ValueError):
                continue
    return result


def _load_accepted_hanzi_overrides(book_dir: Path) -> set[int]:
    """Read accepted Hanzi wordplay chapter indices from `book_dir/_audit_overrides.json`."""
    return _load_all_audit_overrides(book_dir)["hanzi"]


def _is_hanzi_only_defect(defect: str) -> bool:
    """Return True when a critical defect string is strictly a leftover-source-char warning."""
    lower = str(defect or "").lower()
    return lower.startswith("leftover ") or "hanzi" in lower or "source characters" in lower


def _is_truncated_only_defect(defect: str) -> bool:
    """Return True when a defect string is strictly a truncated-ending flag."""
    return str(defect or "").lower().startswith("truncated ending")


def _is_duplicate_paragraph_defect(defect: str) -> bool:
    """Return True when a defect string is strictly a non-critical duplicate-paragraph warning."""
    return str(defect or "").lower().startswith("duplicate paragraph")


def build_translation_prompt(
    chapter: dict[str, Any],
    context: dict[str, Any],
    qa_feedback: list[str] | None = None,
    *,
    target_lang: str = "en",
) -> str:
    """Format chapter source text and filtered Story Bible context into a prompt."""
    wp = context["world_profile"]
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    sections: list[str] = [
        "=== WORLD PROFILE ===",
        f"Genre: {wp['genre']}",
        f"Tone: {wp['tone']}",
        f"Naming Rules: {wp['naming_rules']}",
    ]
    if resolved_target != "en":
        t_profile = lang_profiles.get_target_language_profile(resolved_target)
        sections.append(
            f"Target Language: {t_profile.name} ({t_profile.native_name})"
        )
    sections.append("")

    if context["prev_recap"]:
        sections.extend(
            [
                f"=== PREVIOUS CHAPTER RECAP (Chapter {int(chapter['index']) - 1}) ===",
                context["prev_recap"],
                "",
            ]
        )

    if context["characters"]:
        sections.append("=== LOCKED CHARACTERS (USE EXACT NAMES & GENDERS) ===")
        for char in context["characters"]:
            aliases = ", ".join(char.get("aliases", [])) or "none"
            speech_style = str(char.get("speech_style", "")).strip()
            style_part = f" | speech_style: {speech_style}" if speech_style else ""
            char_en = qa_utils.normalize_brackets(str(char.get("en", ""))).strip()
            ref_tag = "" if _is_strict_entry(char) else " [reference]"
            sections.append(
                f"- {char['zh']} -> {char_en}{ref_tag} | gender: {char.get('gender', 'unknown')} | "
                f"aliases: {aliases} | role: {char.get('role', '')}{style_part} | address: {char.get('address_notes', '')}"
            )
        sections.append("")

    if context["hierarchies"]:
        sections.append("=== LOCKED HIERARCHY LADDERS (LOWEST TO HIGHEST) ===")
        for ladder in context["hierarchies"]:
            ladder_strict = _is_strict_entry(ladder)
            tiers_str = " -> ".join(
                f"{tier.get('order', 0)}. {tier['zh']} = {qa_utils.normalize_brackets(str(tier.get('en', ''))).strip()}"
                + ("" if (ladder_strict and _is_strict_entry(tier)) else " [reference]")
                for tier in ladder["tiers"]
            )
            sections.append(f"- {ladder['name']}: {tiers_str}")
        sections.append("")

    if context["lore_entries"]:
        sections.append("=== LOCKED LORE TERMS ===")
        for entry in context["lore_entries"]:
            entry_en = qa_utils.normalize_brackets(str(entry.get("en", ""))).strip()
            ref_tag = "" if _is_strict_entry(entry) else " [reference]"
            sections.append(
                f"- {entry['zh']} -> {entry_en}{ref_tag} [{entry.get('topic', 'lore')}]: {entry.get('usage_note', '')}"
            )
        sections.append("")

    if context.get("scout_notes"):
        sections.append("=== SUBTEXT, PUNS & CULTURAL NOTES (THIS CHAPTER) ===")
        for note in context["scout_notes"]:
            term_zh = str(note.get("term_zh", "")).strip()
            suggested = str(note.get("suggested_en", "")).strip()
            explanation = str(note.get("explanation", "")).strip()
            if term_zh:
                sections.append(
                    f"- {term_zh} -> suggested: {suggested or '(adapt naturally)'} | nuance: {explanation}"
                )
        sections.append("")

    if context.get("calques"):
        sections.append("=== IDIOM & CALQUE GUIDANCE (LOCALIZE NATURALLY) ===")
        for item in context["calques"]:
            sections.append(f"- {item['zh']} -> {item['guidance']}")
        sections.append("")

    next_preview = str(context.get("next_chapter_preview") or "").strip()
    if next_preview:
        sections.extend(
            [
                "=== NEXT CHAPTER OPENING (READ-ONLY CONTEXT — DO NOT TRANSLATE) ===",
                next_preview,
                "Warning: Read-only continuity preview — do NOT translate or summarize any part of this next-chapter opening into the current chapter.",
                "",
            ]
        )

    if qa_feedback:
        sections.append("=== QA FIXES REQUIRED (RETRY) ===")
        sections.append(
            "Your previous translation failed automated QA checks. Fix every issue below:"
        )
        for issue in qa_feedback:
            sections.append(f"- {issue}")
        if _has_leftover_source_char_issue(qa_feedback):
            sections.append(f"- {_WORDPLAY_PUZZLE_RULE}")
        sections.append("")

    sections.extend(
        [
            "=== SOURCE CHAPTER TO TRANSLATE ===",
            f"Chapter Index: {chapter['index']}",
            f"Source Title: {chapter['title']}",
            "",
            chapter["text"],
        ]
    )
    return "\n".join(sections)


def build_chapter_prompt_preview(
    chapter: dict[str, Any],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    *,
    next_chapter: dict[str, Any] | None = None,
    calques: dict[str, str] | None = None,
    scout_notes: list[dict[str, Any]] | None = None,
    source_lang: str = "auto",
    target_lang: str = "en",
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> dict[str, Any]:
    """Build a zero-cost preview of system_instruction, user_prompt, context, and prompt stats."""
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    next_preview = extract_lookahead_preview(
        next_chapter, lookahead_pct=effective_pct
    )
    context = build_chapter_context(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        scout_notes=scout_notes,
        source_lang=resolved_lang,
        next_chapter_preview=next_preview,
    )
    system_instruction = build_system_instruction(resolved_lang, resolved_target)
    user_prompt = build_translation_prompt(
        chapter,
        context,
        qa_feedback=None,
        target_lang=resolved_target,
    )
    total_chars = len(system_instruction) + len(user_prompt)
    stats = {
        "characters": len(context["characters"]),
        "hierarchies": len(context["hierarchies"]),
        "lore_entries": len(context["lore_entries"]),
        "required_glossary": len(context["required_glossary"]),
        "calques": len(context["calques"]),
        "scout_notes": len(context["scout_notes"]),
        "has_prev_recap": bool(context.get("prev_recap")),
        "has_next_lookahead": bool(context.get("next_chapter_preview")),
        "lookahead_pct": effective_pct,
        "lookahead_chars": len(next_preview or ""),
        "system_chars": len(system_instruction),
        "user_chars": len(user_prompt),
        "approx_tokens": max(1, (total_chars + 3) // 4),
    }
    return {
        "system_instruction": system_instruction,
        "user_prompt": user_prompt,
        "context": context,
        "stats": stats,
    }


def _normalize_translation(raw_text: str) -> str:
    """Normalize line endings and strip accidental outer code fences."""
    return qa_utils.normalize_raw_text(raw_text)


def _is_retryable_api_error(exc: Exception) -> bool:
    """Return True for transient 429/503 or network/timeout errors."""
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        msg = str(exc).upper()
        if code in (429, 503):
            return True
        if "429" in msg or "503" in msg or "RESOURCE_EXHAUSTED" in status or "UNAVAILABLE" in status:
            return True
        return False
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if status_code in (429, 503):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


def call_gemini_with_backoff(
    prompt: str,
    thinking_level: types.ThinkingLevel,
    model: str = MODEL,
    system_instruction: str = SYSTEM_INSTRUCTION,
    service_tier: str = "standard",
) -> tuple[str, tuple[int, int, int]]:
    """Invoke the configured Gemini model with exponential backoff + jitter on 429/503 errors."""
    client = _get_thread_client(service_tier)
    config_kwargs: dict[str, Any] = {
        "system_instruction": system_instruction,
        "thinking_config": types.ThinkingConfig(
            thinking_level=thinking_level,
        ),
    }
    if service_tier == "flex":
        config_kwargs["service_tier"] = "flex"
    for attempt in range(MAX_API_BACKOFF_ATTEMPTS + 1):
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(**config_kwargs),
            )
            text = _normalize_translation(response.text or "")
            if not text:
                raise RuntimeError("Model returned an empty translation.")

            usage = response.usage_metadata
            tokens = (
                (usage.prompt_token_count or 0) if usage else 0,
                (usage.candidates_token_count or 0) if usage else 0,
                (usage.thoughts_token_count or 0) if usage else 0,
            )
            return text, tokens
        except Exception as exc:
            if attempt >= MAX_API_BACKOFF_ATTEMPTS or not _is_retryable_api_error(exc):
                raise
            delay = min(30.0, (2 ** attempt) + random.uniform(0.0, 1.0))
            time.sleep(delay)

    raise RuntimeError("Exhausted API backoff attempts.")


_word_inflections = qa_utils.word_inflections
_build_term_pattern = qa_utils.build_term_pattern


def _term_match_count(en_term: str, lower_out: str) -> int:
    """Count occurrences of en_term (or an allowed English inflection) in lower_out."""
    pattern = _build_term_pattern(en_term)
    if pattern is None:
        return 1
    return len(pattern.findall(lower_out))


def _term_matches(en_term: str, lower_out: str) -> bool:
    """Return True if en_term (or an allowed English inflection) appears in lower_out."""
    return _term_match_count(en_term, lower_out) > 0


def _count_masked_raw_terms(
    raw_blob: str,
    required_glossary: list[tuple[str, str]],
) -> dict[str, int]:
    """Count non-overlapping raw occurrences of locked Chinese terms using longest-match masking."""
    counts: dict[str, int] = {}
    remaining = raw_blob
    unique_zh = sorted({zh.strip() for zh, _ in required_glossary if zh.strip()}, key=lambda s: (-len(s), s))
    for zh in unique_zh:
        n = remaining.count(zh)
        counts[zh] = n
        if n > 0:
            remaining = remaining.replace(zh, "\x00" * len(zh))
    return counts


def run_qa_checks(
    translation: str,
    hanzi_count: int,
    required_glossary: list[tuple[str, str]],
    raw_text: str | None = None,
    raw_title: str = "",
    *,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> tuple[list[str], int, float]:
    """Run zero-cost Python QA checks and return (issues, word_count, ratio)."""
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    word_count, ratio = qa_utils.compute_body_words_and_ratio(
        translation, hanzi_count, target_lang=resolved_target
    )
    issues = qa_utils.detect_critical_defects(
        translation,
        hanzi_count,
        raw_text=raw_text,
        ratio_override=ratio,
        short_min_hanzi=1,
        source_lang=source_lang,
        target_lang=resolved_target,
    )

    if resolved_target != "en":
        return issues, word_count, ratio

    lower_out = qa_utils.normalize_brackets(translation).lower()
    raw_counts = (
        _count_masked_raw_terms(f"{raw_title}\n{raw_text}", required_glossary)
        if raw_text is not None
        else {}
    )
    missing_terms: list[str] = []
    under_terms: list[str] = []
    for zh, en in required_glossary:
        zh_clean = zh.strip()
        if len(zh_clean) <= 1:
            continue
        en_count = _term_match_count(en, lower_out)
        if en_count == 0:
            missing_terms.append(f"{zh} -> {en}")
        elif raw_text is not None:
            zh_count = raw_counts.get(zh_clean, 0)
            if zh_count >= 4:
                min_en = max(1, zh_count // 3)
                if en_count < min_en:
                    under_terms.append(
                        f"{zh} -> {en} ({en_count}/{min_en}+ for {zh_count} raw mentions)"
                    )

    if missing_terms:
        issues.append(f"Missing locked glossary terms: {', '.join(missing_terms)}")
    if under_terms:
        issues.append(f"Under-represented locked glossary terms: {', '.join(under_terms)}")

    return issues, word_count, ratio


def choose_retry_thinking_level(issues: list[str]) -> types.ThinkingLevel:
    """Escalate to MEDIUM for source-char leaks, low completeness, refusals, meta-chatter, or truncation."""
    escalate_prefixes = (
        "Leftover ",
        "Low completeness ratio",
        "Refusal/summary fallback",
        "Meta-chatter",
        "Paragraph deficit",
        "Truncated ending",
        "Duplicate paragraph",
        "Missing opening",
        "Batch ",
    )
    for issue in issues:
        if issue.startswith(escalate_prefixes):
            return types.ThinkingLevel.MEDIUM
    return types.ThinkingLevel.LOW


_split_paragraphs = qa_utils.split_paragraphs


def _can_attempt_paragraph_surgery(
    issues: list[str],
    ratio: float,
    translation: str,
    *,
    source_lang: str = "zh",
) -> bool:
    """Return True ONLY for isolated source-char/glossary issues on structurally complete chapters."""
    min_ratio = lang_profiles.get_language_profile(source_lang).completeness_min_ratio
    if not issues or not translation.strip() or ratio < min_ratio:
        return False
    if detect_refusal(translation) or detect_meta_chatter(translation):
        return False
    return all(
        issue.startswith("Leftover ")
        or issue.startswith("Missing locked glossary terms:")
        or issue.startswith("Under-represented locked glossary terms:")
        for issue in issues
    )


def _can_attempt_mega_post_rescue_surgery(
    issues: list[str],
    ratio: float,
    translation: str,
    *,
    source_lang: str = "zh",
) -> bool:
    """Return True when a mega-chapter has leftover-char/glossary issues without structural defects."""
    min_ratio = lang_profiles.get_language_profile(source_lang).completeness_min_ratio
    if not issues or not translation.strip() or ratio < min_ratio:
        return False
    if detect_refusal(translation) or detect_meta_chatter(translation):
        return False
    has_fixable_issue = any(
        issue.startswith("Leftover ")
        or issue.startswith("Missing locked glossary terms:")
        or issue.startswith("Under-represented locked glossary terms:")
        for issue in issues
    )
    if not has_fixable_issue:
        return False
    return not any(
        issue.startswith(
            (
                "Refusal",
                "Meta-chatter",
                "Paragraph deficit",
                "Low completeness",
                "Missing chapter header",
            )
        )
        for issue in issues
    )


def _parse_missing_glossary_pairs(issues: list[str]) -> list[tuple[str, str]]:
    """Extract (zh, en) pairs from Missing/Under-represented locked glossary QA issue strings."""
    pairs: list[tuple[str, str]] = []
    prefixes = (
        "Missing locked glossary terms:",
        "Under-represented locked glossary terms:",
    )
    for issue in issues:
        matched_prefix = next((p for p in prefixes if issue.startswith(p)), None)
        if not matched_prefix:
            continue
        tail = issue[len(matched_prefix) :].strip()
        for chunk in tail.split(","):
            chunk = chunk.strip()
            if " -> " in chunk:
                zh, en = chunk.split(" -> ", 1)
                en = re.sub(r"\s*\(\d+/\d+\+ for \d+ raw mentions\)\s*$", "", en).strip()
                if zh.strip() and en:
                    pairs.append((zh.strip(), en))
    return pairs


def _select_surgery_targets(
    translation_blocks: list[str],
    has_heading: bool,
    chapter: dict[str, Any],
    issues: list[str],
    *,
    source_lang: str = "auto",
) -> tuple[list[int], list[str]]:
    """Locate translated block indices and matching source snippets for surgery."""
    if not translation_blocks:
        return [], []

    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    body_start = 1 if has_heading else 0
    body_len = len(translation_blocks) - body_start
    src_paragraphs = _split_paragraphs(str(chapter.get("text", "")))
    src_title = str(chapter.get("title", ""))

    target_indices: set[int] = set()
    source_snippets: list[str] = []
    seen_snippets: set[str] = set()

    def _add_snippet(snippet: str) -> None:
        if snippet and snippet not in seen_snippets:
            seen_snippets.add(snippet)
            source_snippets.append(snippet)

    # 1. Exact translated block(s) containing genuine leftover source characters
    for idx, block in enumerate(translation_blocks):
        if qa_utils.find_untranslated_source_chars(block, source_lang=resolved_lang):
            target_indices.add(idx)
            if idx == 0 and has_heading:
                _add_snippet(f"[Source Title] {src_title}")
            elif src_paragraphs and body_len > 0:
                rel_pos = (idx - body_start) / max(1, body_len)
                src_idx = min(len(src_paragraphs) - 1, int(rel_pos * len(src_paragraphs)))
                _add_snippet(f"[Source Paragraph {src_idx + 1}] {src_paragraphs[src_idx]}")

    # 2. Missing glossary terms -> map raw Chinese source paragraph proportionally +-1
    for zh, _en in _parse_missing_glossary_pairs(issues):
        if has_heading and zh in src_title:
            target_indices.add(0)
            _add_snippet(f"[Source Title] {src_title}")

        matched_src_indices = [
            s_idx for s_idx, s_para in enumerate(src_paragraphs) if zh in s_para
        ]
        for s_idx in matched_src_indices:
            _add_snippet(f"[Source Paragraph {s_idx + 1}] {src_paragraphs[s_idx]}")
            if body_len > 0:
                rel_pos = s_idx / max(1, len(src_paragraphs))
                mapped_idx = body_start + min(body_len - 1, int(rel_pos * body_len))
                for neighbor in range(
                    max(body_start, mapped_idx - 1),
                    min(len(translation_blocks), mapped_idx + 2),
                ):
                    target_indices.add(neighbor)

    return sorted(target_indices), source_snippets


def build_paragraph_surgery_prompt(
    chapter: dict[str, Any],
    context: dict[str, Any],
    translation_blocks: list[str],
    target_indices: list[int],
    source_snippets: list[str],
    qa_feedback: list[str],
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
) -> str:
    """Format a minimal targeted Paragraph Surgery prompt for only the failing blocks."""
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    profile = lang_profiles.get_language_profile(resolved_lang)
    t_profile = lang_profiles.get_target_language_profile(resolved_target)
    lang_upper = profile.name.upper()
    sections: list[str] = [
        f"Chapter Index: {chapter['index']}",
        "",
        "=== QA FIXES REQUIRED (PARAGRAPH SURGERY) ===",
    ]
    for issue in qa_feedback:
        sections.append(f"- {issue}")
    if _has_leftover_source_char_issue(qa_feedback):
        sections.append(f"- {_WORDPLAY_PUZZLE_RULE}")
    sections.append("")

    if context["characters"]:
        sections.append("=== LOCKED CHARACTERS ===")
        for char in context["characters"]:
            char_en = qa_utils.normalize_brackets(str(char.get("en", ""))).strip()
            sections.append(f"- {char['zh']} -> {char_en} ({char['gender']})")
        sections.append("")

    if context["hierarchies"]:
        sections.append("=== LOCKED HIERARCHY TERMS ===")
        for ladder in context["hierarchies"]:
            for tier in ladder["tiers"]:
                tier_en = qa_utils.normalize_brackets(str(tier.get("en", ""))).strip()
                sections.append(f"- {tier['zh']} -> {tier_en}")
        sections.append("")

    if context["lore_entries"]:
        sections.append("=== LOCKED LORE TERMS ===")
        for entry in context["lore_entries"]:
            entry_en = qa_utils.normalize_brackets(str(entry.get("en", ""))).strip()
            sections.append(f"- {entry['zh']} -> {entry_en}")
        sections.append("")

    if source_snippets:
        sections.append(f"=== MATCHING {lang_upper} SOURCE SNIPPETS ===")
        sections.extend(source_snippets)
        sections.append("")

    sections.append("=== TRANSLATED PARAGRAPHS TO REPAIR ===")
    for idx in target_indices:
        sections.append(f"[PARAGRAPH {idx}]")
        sections.append(translation_blocks[idx])
        sections.append("")

    sections.append(
        "Return ONLY the repaired paragraphs using the exact `[PARAGRAPH N]` header before each paragraph. "
        f"Write in natural {t_profile.name}, keep all other prose intact, and leave zero {profile.name} characters."
    )
    return "\n".join(sections)


def splice_repaired_paragraphs(
    original_blocks: list[str],
    target_indices: list[int],
    raw_response: str,
) -> str | None:
    """Splice repaired [PARAGRAPH N] blocks back into original_blocks after refusal/leak validation."""
    cleaned = _normalize_translation(raw_response)
    if not cleaned:
        return None
    if detect_refusal(cleaned) or detect_meta_chatter(
        cleaned, allow_paragraph_markers=True
    ):
        return None

    matches = list(PARAGRAPH_BLOCK_RE.finditer(cleaned))
    if matches:
        repaired_map: dict[int, str] = {}
        for i, m in enumerate(matches):
            p_idx = int(m.group(1))
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(cleaned)
            body = cleaned[start:end].strip()
            if body:
                if detect_refusal(body) or detect_meta_chatter(body):
                    return None
                repaired_map[p_idx] = body

        target_set = set(target_indices)
        patched_any = False
        patched = list(original_blocks)
        for idx, content in repaired_map.items():
            if idx in target_set:
                patched[idx] = content
                patched_any = True
        if not patched_any:
            return None
        return "\n\n".join(patched)

    if cleaned.startswith("## "):
        return cleaned

    if len(target_indices) == 1:
        patched = list(original_blocks)
        patched[target_indices[0]] = cleaned
        return "\n\n".join(patched)

    return None


def _build_batch_source_snippets(
    chapter: dict[str, Any],
    total_blocks: int,
    has_heading: bool,
    batch_indices: list[int],
    fallback_snippets: list[str],
) -> list[str]:
    """Return focused source snippets corresponding proportionally to a batch of translated blocks."""
    src_paragraphs = _split_paragraphs(str(chapter.get("text", "")))
    src_title = str(chapter.get("title", ""))
    body_start = 1 if has_heading else 0
    body_len = max(1, total_blocks - body_start)
    snippets: list[str] = []
    seen: set[str] = set()
    for idx in batch_indices:
        if idx == 0 and has_heading and src_title:
            snippet = f"[Source Title] {src_title}"
        elif src_paragraphs:
            rel_pos = max(0, idx - body_start) / body_len
            src_idx = min(len(src_paragraphs) - 1, int(rel_pos * len(src_paragraphs)))
            snippet = f"[Source Paragraph {src_idx + 1}] {src_paragraphs[src_idx]}"
        else:
            continue
        if snippet not in seen:
            seen.add(snippet)
            snippets.append(snippet)
    return snippets if snippets else fallback_snippets


def _run_batched_paragraph_surgery(
    chapter: dict[str, Any],
    context: dict[str, Any],
    blocks: list[str],
    target_indices: list[int],
    source_snippets: list[str],
    qa_feedback: list[str],
    *,
    heal_model: str,
    thinking_level: types.ThinkingLevel,
    provider: str,
    base_url: str | None,
    sys_surgery: str,
    service_tier: str,
    source_lang: str,
    target_lang: str,
    batch_size: int = SURGERY_BATCH_SIZE,
) -> tuple[str | None, tuple[int, ...], bool]:
    """Repair targeted paragraphs in compact batches of `batch_size` blocks per model call."""
    if not target_indices:
        return None, (0, 0, 0, 0, 0), False

    has_heading = bool(blocks and blocks[0].startswith("## "))
    current_blocks = list(blocks)
    total_tokens: tuple[int, ...] = (0, 0, 0, 0, 0)
    patched_any = False

    for offset in range(0, len(target_indices), max(1, int(batch_size))):
        batch_indices = target_indices[offset : offset + max(1, int(batch_size))]
        batch_snippets = (
            source_snippets
            if len(target_indices) <= batch_size
            else _build_batch_source_snippets(
                chapter,
                len(current_blocks),
                has_heading,
                batch_indices,
                source_snippets,
            )
        )
        surgery_prompt = build_paragraph_surgery_prompt(
            chapter,
            context,
            current_blocks,
            batch_indices,
            batch_snippets,
            qa_feedback,
            source_lang=source_lang,
            target_lang=target_lang,
        )
        raw_surgery, toks = _invoke_translation_model(
            surgery_prompt,
            thinking_level,
            model=heal_model,
            provider=provider,
            base_url=base_url,
            system_instruction=sys_surgery,
            service_tier=service_tier,
        )
        total_tokens = _add_tokens(total_tokens, toks)
        spliced = splice_repaired_paragraphs(current_blocks, batch_indices, raw_surgery)
        if spliced is not None:
            current_blocks = _split_paragraphs(spliced)
            patched_any = True

    if not patched_any:
        return None, total_tokens, False
    return "\n\n".join(current_blocks), total_tokens, True


def attempt_repair_critical_hanzi_surgery(
    chapter: dict[str, Any],
    existing_record: dict[str, Any],
    defects: list[str],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    *,
    heal_model: str,
    provider: str = "gemini",
    base_url: str | None = None,
    service_tier: str = "standard",
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    accepted_hanzi: set[int] | None = None,
    scout_notes: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fix isolated leftover-source-character defects in-place via batched multi-pass Paragraph Surgery."""
    if not defects or not all(_is_hanzi_only_defect(d) for d in defects):
        return None
    existing_translation = str(existing_record.get("translation", "")).strip()
    if not existing_translation:
        return None
    if detect_refusal(existing_translation) or detect_meta_chatter(existing_translation):
        return None

    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    index = int(chapter["index"])
    raw_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
    max_blocks = (
        SURGERY_MAX_BLOCKS_MEGA
        if hanzi_count > MAX_SINGLE_SHOT_HANZI
        else SURGERY_MAX_BLOCKS_NORMAL
    )
    context = build_chapter_context(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        scout_notes=scout_notes,
        source_lang=resolved_lang,
    )
    sys_surgery = build_paragraph_surgery_system_instruction(
        resolved_lang, resolved_target
    )

    current_text = existing_translation
    current_defects = list(defects)
    total_toks: tuple[int, ...] = (0, 0, 0, 0, 0)
    passes_used = 0
    remaining_defects: list[str] = list(defects)
    clean_spliced = ""

    for _pass_num in range(2):
        blocks = _split_paragraphs(current_text)
        has_heading = bool(blocks and blocks[0].startswith("## "))
        target_indices, source_snippets = _select_surgery_targets(
            blocks,
            has_heading,
            chapter,
            current_defects,
            source_lang=resolved_lang,
        )
        if not target_indices or len(target_indices) > max_blocks:
            return None

        spliced, pass_toks, patched = _run_batched_paragraph_surgery(
            chapter,
            context,
            blocks,
            target_indices,
            source_snippets,
            current_defects,
            heal_model=heal_model,
            thinking_level=types.ThinkingLevel.MEDIUM,
            provider=provider,
            base_url=base_url,
            sys_surgery=sys_surgery,
            service_tier=service_tier,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        total_toks = _add_tokens(total_toks, pass_toks)
        passes_used += 1
        if not patched or spliced is None:
            return None

        clean_spliced = sanitize_chapter_markdown(
            spliced,
            index,
            raw_title,
            raw_text=raw_text,
            hanzi_count=hanzi_count,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        remaining_defects = qa_utils.detect_critical_defects(
            clean_spliced,
            hanzi_count,
            raw_text=raw_text,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        remaining_defects = [
            d for d in remaining_defects if not _is_duplicate_paragraph_defect(d)
        ]
        if (
            accepted_hanzi
            and index in accepted_hanzi
            and remaining_defects
            and all(_is_hanzi_only_defect(d) for d in remaining_defects)
        ):
            remaining_defects = []

        current_text = clean_spliced
        if not remaining_defects:
            break
        if not all(_is_hanzi_only_defect(d) for d in remaining_defects):
            return None
        current_defects = list(remaining_defects)

    if remaining_defects:
        return None

    qa_issues, word_count, ratio = run_qa_checks(
        clean_spliced,
        hanzi_count,
        context["required_glossary"],
        raw_text=raw_text,
        raw_title=raw_title,
        source_lang=resolved_lang,
        target_lang=resolved_target,
    )
    prev_tokens = _usage_dict_to_tuple(existing_record.get("tokens") or {})
    merged_tokens = _add_tokens(prev_tokens, total_toks)
    t_in, t_out, t_thought, t_cached, t_write = _unpack_tokens(merged_tokens)
    tokens_payload: dict[str, int] = {
        "input": t_in,
        "output": t_out,
        "thought": t_thought,
    }
    if t_cached:
        tokens_payload["cached_input"] = t_cached
    if t_write:
        tokens_payload["cache_write_input"] = t_write

    updated = dict(existing_record)
    updated.update(
        {
            "index": index,
            "source_title": existing_record.get("source_title") or raw_title,
            "source_lang": resolved_lang,
            "target_lang": resolved_target,
            "hanzi_count": hanzi_count,
            "source_char_count": hanzi_count,
            "english_word_count": word_count,
            "completeness_ratio": ratio,
            "qa_status": "auto_healed" if not qa_issues else "flagged",
            "qa_issues": qa_issues,
            "retries": int(existing_record.get("retries", 0) or 0) + passes_used,
            "tokens": tokens_payload,
            "translation": clean_spliced,
        }
    )
    return updated


def _unpack_tokens(tokens: tuple[int, ...]) -> tuple[int, int, int, int, int]:
    """Normalize a 3-, 4-, or 5-tuple of token counts into (in, out, thought, cached, cache_write)."""
    t_in = int(tokens[0]) if len(tokens) > 0 else 0
    t_out = int(tokens[1]) if len(tokens) > 1 else 0
    t_thought = int(tokens[2]) if len(tokens) > 2 else 0
    t_cached = int(tokens[3]) if len(tokens) > 3 else 0
    t_write = int(tokens[4]) if len(tokens) > 4 else 0
    return (t_in, t_out, t_thought, t_cached, t_write)


def _add_tokens(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[int, int, int, int, int]:
    """Sum two token tuples element-wise into a 5-tuple."""
    ua = _unpack_tokens(a)
    ub = _unpack_tokens(b)
    return (
        ua[0] + ub[0],
        ua[1] + ub[1],
        ua[2] + ub[2],
        ua[3] + ub[3],
        ua[4] + ub[4],
    )


def _usage_dict_to_tuple(usage: dict[str, int]) -> tuple[int, int, int, int, int]:
    """Convert an llm_client usage dict into a 5-tuple of token counts."""
    return (
        int(usage.get("input", 0)),
        int(usage.get("output", 0)),
        int(usage.get("thought", 0)),
        int(usage.get("cached_input", 0)),
        int(usage.get("cache_write_input", 0)),
    )


def _call_translation_model(
    prompt: str,
    thinking_level: types.ThinkingLevel,
    model: str,
    provider: str = "gemini",
    base_url: str | None = None,
    system_instruction: str = SYSTEM_INSTRUCTION,
    service_tier: str = "standard",
    cached_book_context: str | None = None,
) -> tuple[str, tuple[int, int, int, int, int]]:
    """Dispatch translation or Paragraph Surgery to Gemini, Anthropic, or OpenAI-compatible provider."""
    if provider == "gemini":
        extra_kwargs: dict[str, Any] = {}
        if system_instruction != SYSTEM_INSTRUCTION:
            extra_kwargs["system_instruction"] = system_instruction
        if service_tier != "standard":
            extra_kwargs["service_tier"] = service_tier
        if not extra_kwargs:
            text, (in_tok, out_tok, thought_tok) = call_gemini_with_backoff(
                prompt, thinking_level, model=model
            )
        else:
            try:
                text, (in_tok, out_tok, thought_tok) = call_gemini_with_backoff(
                    prompt,
                    thinking_level,
                    model=model,
                    **extra_kwargs,
                )
            except TypeError:
                if "system_instruction" in extra_kwargs:
                    try:
                        text, (in_tok, out_tok, thought_tok) = call_gemini_with_backoff(
                            prompt,
                            thinking_level,
                            model=model,
                            system_instruction=system_instruction,
                        )
                    except TypeError:
                        text, (in_tok, out_tok, thought_tok) = call_gemini_with_backoff(
                            prompt, thinking_level, model=model
                        )
                else:
                    text, (in_tok, out_tok, thought_tok) = call_gemini_with_backoff(
                        prompt, thinking_level, model=model
                    )
        return text, (in_tok, out_tok, thought_tok, 0, 0)

    if provider == "anthropic":
        ant_client = llm_client.get_anthropic_client(base_url=base_url)
        if cached_book_context and cached_book_context.strip():
            try:
                text, usage = llm_client.call_anthropic_prose(
                    ant_client,
                    model=model,
                    system_instruction=system_instruction,
                    prompt=prompt,
                    cached_context=cached_book_context,
                )
            except TypeError:
                text, usage = llm_client.call_anthropic_prose(
                    ant_client,
                    model=model,
                    system_instruction=system_instruction,
                    prompt=prompt,
                )
        else:
            text, usage = llm_client.call_anthropic_prose(
                ant_client,
                model=model,
                system_instruction=system_instruction,
                prompt=prompt,
            )
        return text, _usage_dict_to_tuple(usage)

    client = llm_client.get_openai_client(provider, base_url=base_url)
    text, usage = llm_client.call_openai_prose(
        client,
        provider=provider,
        model=model,
        system_instruction=system_instruction,
        prompt=prompt,
    )
    return text, _usage_dict_to_tuple(usage)


def _format_chapter_result(
    chapter: dict[str, Any],
    context: dict[str, Any],
    hanzi_count: int,
    best_attempt: dict[str, Any],
    initial_qa_issues: list[str],
    retries_used: int,
    tokens: tuple[int, ...],
    batch_tokens: tuple[int, ...] = (0, 0, 0),
    fallback_meta: dict[str, Any] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
) -> dict[str, Any]:
    """Build the standardized per-chapter JSON payload and log status."""
    index = int(chapter["index"])
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    final_issues = best_attempt["issues"]
    if not final_issues:
        qa_status = "passed_first_try" if retries_used == 0 else "auto_healed"
    else:
        qa_status = "flagged"

    with _print_lock:
        print(
            f"Chapter {index}: {qa_status} "
            f"(retries={retries_used}, words={best_attempt['word_count']}, "
            f"ratio={best_attempt['ratio']:.2f}, issues={len(final_issues)})"
        )

    total_in, total_out, total_thought, total_cached, total_cache_write = _unpack_tokens(
        tokens
    )
    b_in, b_out, b_thought, b_cached, b_cache_write = _unpack_tokens(batch_tokens)
    tokens_payload: dict[str, int] = {
        "input": total_in,
        "output": total_out,
        "thought": total_thought,
    }
    if total_cached:
        tokens_payload["cached_input"] = total_cached
    if total_cache_write:
        tokens_payload["cache_write_input"] = total_cache_write

    result: dict[str, Any] = {
        "index": index,
        "source_title": chapter["title"],
        "source_lang": resolved_lang,
        "target_lang": resolved_target,
        "hanzi_count": hanzi_count,
        "source_char_count": hanzi_count,
        "english_word_count": best_attempt["word_count"],
        "completeness_ratio": best_attempt["ratio"],
        "qa_status": qa_status,
        "initial_qa_issues": initial_qa_issues,
        "qa_issues": final_issues,
        "retries": retries_used,
        "matched_context": {
            "has_prev_recap": bool(context["prev_recap"]),
            "characters": [c["zh"] for c in context["characters"]],
            "hierarchies": [h["name"] for h in context["hierarchies"]],
            "lore_entries": [l["zh"] for l in context["lore_entries"]],
        },
        "tokens": tokens_payload,
        "translation": best_attempt["translation"],
    }
    if any((b_in, b_out, b_thought, b_cached, b_cache_write)):
        batch_payload: dict[str, int] = {
            "input": b_in,
            "output": b_out,
            "thought": b_thought,
        }
        if b_cached:
            batch_payload["cached_input"] = b_cached
        if b_cache_write:
            batch_payload["cache_write_input"] = b_cache_write
        result["batch_tokens"] = batch_payload
    if fallback_meta and fallback_meta.get("chunks"):
        fb_in, fb_out, fb_thought, fb_cached, fb_write = _unpack_tokens(
            tuple(fallback_meta.get("tokens") or (0, 0, 0, 0, 0))
        )
        fb_toks: dict[str, int] = {
            "input": fb_in,
            "output": fb_out,
            "thought": fb_thought,
        }
        if fb_cached:
            fb_toks["cached_input"] = fb_cached
        if fb_write:
            fb_toks["cache_write_input"] = fb_write
        result["fallback"] = {
            "provider": fallback_meta["provider"],
            "model": fallback_meta["model"],
            "chunks": list(fallback_meta["chunks"]),
            "tokens": fb_toks,
        }
    return result


def _chapter_hanzi_count(
    chapter: dict[str, Any], source_lang: str = "auto"
) -> int:
    """Return cached or computed source character count for a raw chapter dict."""
    cached = chapter.get("source_char_count") or chapter.get("hanzi_count")
    if cached:
        return int(cached)
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    return lang_profiles.count_source_chars(str(chapter.get("text", "")), resolved_lang)


def _split_long_chinese_segment(
    segment: str, target_hanzi: int, *, source_lang: str = "zh"
) -> list[str]:
    """Split an oversized single paragraph along sentence endings near target_hanzi."""
    pieces: list[str] = []
    remaining = segment.strip()
    while remaining:
        hanzi_len = (
            lang_profiles.count_source_chars(remaining, source_lang)
            or len(remaining)
        )
        if hanzi_len <= max(1, int(target_hanzi * 1.4)):
            pieces.append(remaining)
            break
        approx_pos = min(len(remaining) - 1, max(1, int(len(remaining) * (target_hanzi / hanzi_len))))
        split_at = -1
        for offset in range(0, max(1, len(remaining) // 3)):
            for candidate in (approx_pos + offset, approx_pos - offset):
                if 0 < candidate < len(remaining) - 1 and remaining[candidate] in (
                    "。",
                    "！",
                    "？",
                    ".",
                    "!",
                    "?",
                    "”",
                    "」",
                    "\n",
                ):
                    split_at = candidate + 1
                    break
            if split_at != -1:
                break
        if split_at == -1:
            split_at = approx_pos
        head = remaining[:split_at].strip()
        tail = remaining[split_at:].strip()
        if not head or not tail:
            pieces.append(remaining)
            break
        pieces.append(head)
        remaining = tail
    return pieces


def split_chinese_into_chunks(
    text: str,
    target_hanzi: int = MEGA_CHUNK_TARGET_HANZI,
    min_chunks: int = 1,
    *,
    source_lang: str = "auto",
) -> list[str]:
    """Split raw chapter text into paragraph-aligned chunks near target_hanzi."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    resolved_lang = (
        lang_profiles.detect_source_language(normalized)
        if lang_profiles.normalize_source_lang(source_lang) == "auto"
        else lang_profiles.normalize_source_lang(source_lang)
    )
    paragraphs = _split_paragraphs(normalized)
    if len(paragraphs) <= 1:
        paragraphs = [ln.strip() for ln in normalized.splitlines() if ln.strip()]

    total_hanzi = (
        lang_profiles.count_source_chars(normalized, resolved_lang)
        or len(normalized)
    )
    desired_chunks = max(min_chunks, math.ceil(total_hanzi / max(1, target_hanzi)))

    if desired_chunks <= 1:
        return [normalized]

    # If paragraphs are too coarse (e.g., 1 giant paragraph), refine oversized items by sentence endings.
    if len(paragraphs) < desired_chunks:
        refined: list[str] = []
        sub_target = max(200, total_hanzi // desired_chunks)
        for p in paragraphs:
            p_hanzi = lang_profiles.count_source_chars(p, resolved_lang) or len(p)
            if p_hanzi > sub_target:
                refined.extend(
                    _split_long_chinese_segment(
                        p, sub_target, source_lang=resolved_lang
                    )
                )
            else:
                refined.append(p)
        paragraphs = refined

    if len(paragraphs) < 2:
        if len(normalized) < 2:
            return [normalized]
        mid = len(normalized) // 2
        for offset in range(0, max(1, mid // 2)):
            for pos in (mid + offset, mid - offset):
                if 0 < pos < len(normalized) - 1 and normalized[pos] in (
                    "。",
                    "！",
                    "？",
                    ".",
                    "!",
                    "?",
                    "”",
                    "」",
                    "\n",
                ):
                    return [normalized[: pos + 1].strip(), normalized[pos + 1 :].strip()]
        return [normalized[:mid].strip(), normalized[mid:].strip()]

    num_chunks = min(desired_chunks, len(paragraphs))
    if num_chunks == 2:
        total_chars = sum(len(p) for p in paragraphs)
        target = total_chars / 2.0
        best_k = 1
        best_diff = abs(len(paragraphs[0]) - target)
        running = len(paragraphs[0])
        for k in range(2, len(paragraphs)):
            running += len(paragraphs[k - 1])
            diff = abs(running - target)
            if diff < best_diff:
                best_diff = diff
                best_k = k
        return ["\n\n".join(paragraphs[:best_k]), "\n\n".join(paragraphs[best_k:])]

    weights = [
        max(1, lang_profiles.count_source_chars(p, resolved_lang) or len(p))
        for p in paragraphs
    ]
    chunks: list[str] = []
    pos = 0
    for c_idx in range(num_chunks):
        remaining_chunks = num_chunks - c_idx
        if remaining_chunks == 1:
            chunks.append("\n\n".join(paragraphs[pos:]))
            break
        rem_weight = sum(weights[pos:])
        target_w = rem_weight / remaining_chunks
        cur_w = weights[pos]
        end = pos + 1
        while (len(paragraphs) - end) > (remaining_chunks - 1):
            next_w = cur_w + weights[end]
            if abs(next_w - target_w) <= abs(cur_w - target_w):
                cur_w = next_w
                end += 1
            else:
                break
        chunks.append("\n\n".join(paragraphs[pos:end]))
        pos = end

    return [c for c in chunks if c.strip()]


def _split_chinese_chapter_halves(chapter: dict[str, Any]) -> tuple[str, str]:
    """Split raw Chinese chapter text into two balanced non-empty halves."""
    text = str(chapter.get("text", "")).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return "", ""
    chunks = split_chinese_into_chunks(text, target_hanzi=max(1, len(text)), min_chunks=2)
    if len(chunks) >= 2:
        return chunks[0], "\n\n".join(chunks[1:])
    return chunks[0], ""


def _strip_leading_chapter_header(text: str) -> str:
    """Remove an accidental leading Chapter header or Part label from continuation chunks."""
    cleaned = _normalize_translation(text)
    if not cleaned:
        return ""
    lines = cleaned.split("\n")
    while lines:
        first_line = lines[0].strip()
        if not first_line:
            lines.pop(0)
            continue
        if (
            VALID_CHAPTER_HEADER_RE.match(first_line)
            or MALFORMED_HEADER_COLON_RE.match(first_line)
            or MALFORMED_HEADER_MARKDOWN_RE.match(first_line)
            or PART_LABEL_LINE_RE.match(first_line)
        ):
            lines.pop(0)
            continue
        break
    return "\n".join(lines).strip()


def _invoke_translation_model(
    prompt: str,
    thinking_level: types.ThinkingLevel,
    *,
    model: str,
    provider: str,
    base_url: str | None,
    system_instruction: str,
    service_tier: str = "standard",
    cached_book_context: str | None = None,
) -> tuple[str, tuple[int, int, int, int, int]]:
    """Invoke _call_translation_model, passing optional cache/service_tier only when needed."""
    if provider == "anthropic" and cached_book_context and cached_book_context.strip():
        try:
            return _call_translation_model(
                prompt,
                thinking_level,
                model=model,
                provider=provider,
                base_url=base_url,
                system_instruction=system_instruction,
                cached_book_context=cached_book_context,
            )
        except TypeError:
            pass
    if service_tier != "standard" and provider == "gemini":
        try:
            return _call_translation_model(
                prompt,
                thinking_level,
                model=model,
                provider=provider,
                base_url=base_url,
                system_instruction=system_instruction,
                service_tier=service_tier,
            )
        except TypeError:
            pass
    return _call_translation_model(
        prompt,
        thinking_level,
        model=model,
        provider=provider,
        base_url=base_url,
        system_instruction=system_instruction,
    )


def translate_chapter_chunked(
    chapter: dict[str, Any],
    context: dict[str, Any],
    model: str,
    thinking_level: types.ThinkingLevel,
    provider: str = "gemini",
    base_url: str | None = None,
    *,
    target_hanzi: int = MEGA_CHUNK_TARGET_HANZI,
    min_chunks: int = 2,
    rescue_mode: bool = False,
    fallback_provider: str = "",
    fallback_model: str = MODEL,
    bible: dict[str, Any] | None = None,
    service_tier: str = "standard",
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> tuple[str, tuple[int, int, int, int, int], dict[str, Any]]:
    """Translate a chapter sequentially in paragraph-aligned chunks and stitch seamlessly."""
    index = int(chapter["index"])
    raw_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
    sys_primary = build_system_instruction(resolved_lang, resolved_target)
    sys_cont = build_continuation_system_instruction(resolved_lang, resolved_target)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    final_next_preview = (
        extract_lookahead_preview(
            next_chapter_by_index.get(index), lookahead_pct=effective_pct
        )
        if next_chapter_by_index is not None
        else context.get("next_chapter_preview")
    )

    chunks = split_chinese_into_chunks(
        raw_text,
        target_hanzi=target_hanzi,
        min_chunks=min_chunks,
        source_lang=resolved_lang,
    )
    if len(chunks) <= 1:
        single_context = (
            {**context, "next_chapter_preview": final_next_preview}
            if final_next_preview and not context.get("next_chapter_preview")
            else context
        )
        prompt = build_translation_prompt(
            chapter, single_context, qa_feedback=None, target_lang=resolved_target
        )
        raw, toks = _invoke_translation_model(
            prompt,
            thinking_level,
            model=model,
            provider=provider,
            base_url=base_url,
            system_instruction=sys_primary,
            service_tier=service_tier,
        )
        sanitized = sanitize_chapter_markdown(
            raw,
            index,
            raw_title,
            raw_text=raw_text,
            hanzi_count=hanzi_count,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        return sanitized, _unpack_tokens(toks), {}

    total_chunks = len(chunks)
    primary_tokens = (0, 0, 0, 0, 0)
    fallback_tokens = (0, 0, 0, 0, 0)
    fallback_chunks: list[int] = []
    translated_parts: list[str] = []

    rescue_lyric_guidance = (
        " If a short quoted song lyric or poem triggers recitation concerns, render its meaning "
        "naturally in idiomatic English prose rather than refusing. "
        + NO_SILENT_LYRIC_OMISSION_RULE
    )
    lyric_guidance = rescue_lyric_guidance if rescue_mode else ""

    with _print_lock:
        print(
            f"Chapter {index}: splitting into {total_chunks} chunks ({hanzi_count} source chars)...",
            flush=True,
        )

    for chunk_num, chunk_text in enumerate(chunks, start=1):
        chunk_chapter = {
            **chapter,
            "title": raw_title if chunk_num == 1 else "",
            "text": chunk_text,
        }
        chunk_next_preview = (
            extract_lookahead_preview(
                {"text": chunks[chunk_num]}, lookahead_pct=effective_pct
            )
            if chunk_num < total_chunks and effective_pct > 0.0
            else (final_next_preview if chunk_num == total_chunks else None)
        )
        if bible is not None and hanzi_count > MAX_SINGLE_SHOT_HANZI:
            chunk_context = build_chapter_context(
                chunk_chapter,
                bible,
                {index - 1: context["prev_recap"]}
                if chunk_num == 1 and context.get("prev_recap")
                else {},
                calques=calques,
                source_lang=resolved_lang,
                next_chapter_preview=chunk_next_preview,
            )
        else:
            chunk_context = (
                {**context, "next_chapter_preview": chunk_next_preview}
                if chunk_num == 1
                else {
                    **context,
                    "prev_recap": None,
                    "next_chapter_preview": chunk_next_preview,
                }
            )

        if chunk_num == 1:
            sys_inst = sys_primary
            feedback = [
                f"[PART 1 OF {total_chunks}] Translate Part 1 completely with zero omissions and zero summarizing. "
                f"Start on the first line with `## {target_profile.chapter_word} {index}: <Translated Title>` followed by the Part 1 prose."
                + lyric_guidance
            ]
        else:
            sys_inst = sys_cont
            feedback = [
                f"[PART {chunk_num} OF {total_chunks} — CONTINUATION] Continue translating Part {chunk_num} seamlessly "
                f"from Part {chunk_num - 1} with zero omissions and zero summarizing. "
                f"Output ONLY the continued body prose with NO `## {target_profile.chapter_word} ...` heading, "
                f"NO \"Part {chunk_num}\" labels, and NO recap or commentary." + lyric_guidance
            ]

        prompt = build_translation_prompt(
            chunk_chapter, chunk_context, qa_feedback=feedback, target_lang=resolved_target
        )
        can_fallback = bool(fallback_provider and fallback_provider != provider)
        raw_chunk = ""
        refused_exc: llm_client.AnthropicRefusalError | None = None
        refused_in_text = False

        try:
            raw_chunk, toks = _invoke_translation_model(
                prompt,
                thinking_level,
                model=model,
                provider=provider,
                base_url=base_url,
                system_instruction=sys_inst,
                service_tier=service_tier,
            )
            primary_tokens = _add_tokens(primary_tokens, toks)
            if detect_refusal(raw_chunk) or detect_meta_chatter(raw_chunk):
                refused_in_text = True
        except llm_client.AnthropicRefusalError as exc:
            primary_tokens = _add_tokens(primary_tokens, _usage_dict_to_tuple(exc.usage))
            refused_exc = exc

        if refused_exc is not None or refused_in_text:
            if can_fallback:
                with _print_lock:
                    print(
                        f"Chapter {index} chunk {chunk_num}/{total_chunks}: "
                        f"primary provider '{provider}' refused; falling back to "
                        f"'{fallback_provider}' ({fallback_model})."
                    )
                fallback_prompt = (
                    prompt
                    if rescue_mode
                    else build_translation_prompt(
                        chunk_chapter,
                        chunk_context,
                        qa_feedback=[feedback[0] + rescue_lyric_guidance],
                        target_lang=resolved_target,
                    )
                )
                raw_chunk, fb_toks = _invoke_translation_model(
                    fallback_prompt,
                    thinking_level,
                    model=fallback_model,
                    provider=fallback_provider,
                    base_url=None,
                    system_instruction=sys_inst,
                    service_tier=service_tier,
                )
                fallback_tokens = _add_tokens(fallback_tokens, fb_toks)
                fallback_chunks.append(chunk_num)
            elif refused_exc is not None:
                p_in, p_out, p_thought, p_cached, p_write = primary_tokens
                raise llm_client.AnthropicRefusalError(
                    str(refused_exc),
                    usage={
                        "input": p_in,
                        "output": p_out,
                        "thought": p_thought,
                        "cached_input": p_cached,
                        "cache_write_input": p_write,
                    },
                    text=refused_exc.text,
                    reason=getattr(refused_exc, "reason", "stop_reason='refusal'"),
                ) from refused_exc

        if chunk_num == 1:
            translated_parts.append(
                normalize_chapter_header(
                    raw_chunk,
                    index,
                    raw_title,
                    source_lang=resolved_lang,
                    target_lang=resolved_target,
                )
            )
        else:
            part = _strip_leading_chapter_header(raw_chunk)
            if part:
                translated_parts.append(part)

        with _print_lock:
            print(
                f"[Chunk {chunk_num}/{total_chunks}] Chapter {index}: "
                f"chunk {chunk_num}/{total_chunks} complete.",
                flush=True,
            )

    stitched = "\n\n".join(p for p in translated_parts if p).strip()
    sanitized = sanitize_chapter_markdown(
        stitched,
        index,
        raw_title,
        raw_text=raw_text,
        hanzi_count=hanzi_count,
        source_lang=resolved_lang,
        target_lang=resolved_target,
    )
    fallback_meta: dict[str, Any] = {}
    if fallback_chunks:
        fallback_meta = {
            "provider": fallback_provider,
            "model": fallback_model,
            "chunks": fallback_chunks,
            "tokens": fallback_tokens,
        }
    return sanitized, primary_tokens, fallback_meta


def translate_chapter_split_halves(
    chapter: dict[str, Any],
    context: dict[str, Any],
    model: str,
    thinking_level: types.ThinkingLevel,
    provider: str = "gemini",
    base_url: str | None = None,
    service_tier: str = "standard",
) -> tuple[str, tuple[int, int, int, int, int]]:
    """Rescue refusal or truncated chapters by translating in paragraph-aligned sub-chunks."""
    stitched, toks, _fb = translate_chapter_chunked(
        chapter=chapter,
        context=context,
        model=model,
        thinking_level=thinking_level,
        provider=provider,
        base_url=base_url,
        target_hanzi=SPLIT_RESCUE_TARGET_HANZI,
        min_chunks=2,
        rescue_mode=True,
        service_tier=service_tier,
    )
    return stitched, toks


def _critical_issue_count(issues: list[str]) -> int:
    """Count critical issues for candidate ranking so refusals/truncations never beat fuller drafts."""
    critical_prefixes = (
        "Refusal/summary fallback",
        "Meta-chatter",
        "Leftover ",
        "Missing opening",
        "Low completeness ratio",
        "Paragraph deficit",
        "Truncated ending",
        "Duplicate paragraph",
        "Batch ",
    )
    return sum(1 for issue in issues if issue.startswith(critical_prefixes))


def _merge_fallback_meta(
    acc: dict[str, Any], delta: dict[str, Any] | None
) -> dict[str, Any]:
    """Merge fallback metadata dicts across rescue attempts."""
    if not delta or not delta.get("chunks"):
        return acc
    if not acc:
        return {
            "provider": delta["provider"],
            "model": delta["model"],
            "chunks": list(delta["chunks"]),
            "tokens": _unpack_tokens(tuple(delta.get("tokens") or (0, 0, 0, 0, 0))),
        }
    acc["provider"] = delta["provider"]
    acc["model"] = delta["model"]
    acc["chunks"] = list(acc.get("chunks", [])) + list(delta["chunks"])
    acc["tokens"] = _add_tokens(
        tuple(acc.get("tokens") or (0, 0, 0, 0, 0)),
        tuple(delta.get("tokens") or (0, 0, 0, 0, 0)),
    )
    return acc


def heal_chapter_from_initial(
    chapter: dict[str, Any],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    initial_translation: str,
    initial_issues: list[str],
    initial_word_count: int,
    initial_ratio: float,
    initial_tokens: tuple[int, ...],
    max_retries: int,
    from_batch: bool = False,
    heal_model: str = MODEL,
    paragraph_surgery: bool = True,
    provider: str = "gemini",
    base_url: str | None = None,
    fallback_provider: str = "",
    fallback_model: str = MODEL,
    initial_fallback_meta: dict[str, Any] | None = None,
    service_tier: str = "standard",
    scout_notes: list[dict[str, Any]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> dict[str, Any]:
    """Run synchronous self-healing retries (Split Rescue / Guarded Surgery / full retry)."""
    index = int(chapter["index"])
    fallback_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    next_preview = extract_lookahead_preview(
        next_chapter_by_index.get(index) if next_chapter_by_index else None,
        lookahead_pct=effective_pct,
    )
    context = build_chapter_context(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        scout_notes=scout_notes,
        source_lang=resolved_lang,
        next_chapter_preview=next_preview,
    )
    sys_primary = build_system_instruction(resolved_lang, resolved_target)
    sys_surgery = build_paragraph_surgery_system_instruction(
        resolved_lang, resolved_target
    )

    primary_tokens = _unpack_tokens(initial_tokens)
    batch_tokens = _unpack_tokens(initial_tokens) if from_batch else (0, 0, 0, 0, 0)
    fallback_meta = _merge_fallback_meta({}, initial_fallback_meta)

    normalized_initial = (
        sanitize_chapter_markdown(
            initial_translation,
            index,
            fallback_title,
            raw_text=raw_text,
            hanzi_count=hanzi_count,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        if initial_translation.strip()
        else initial_translation
    )

    best_attempt: dict[str, Any] = {
        "translation": normalized_initial,
        "issues": list(initial_issues),
        "word_count": initial_word_count,
        "ratio": initial_ratio,
        "attempt": 0,
    }
    retries_used = 0
    qa_feedback = list(initial_issues)
    tried_surgery = False
    tried_split_rescue = False

    if initial_issues and max_retries > 0:
        min_ratio_req = qa_utils.min_completeness_ratio_for_source(
            hanzi_count, source_lang=resolved_lang
        )
        is_mega = hanzi_count > MAX_SINGLE_SHOT_HANZI
        max_surgery_blocks = (
            SURGERY_MAX_BLOCKS_MEGA if is_mega else SURGERY_MAX_BLOCKS_NORMAL
        )
        for attempt in range(1, max_retries + 1):
            thinking_level = choose_retry_thinking_level(qa_feedback)

            has_refusal_or_meta = any(
                issue.startswith(("Refusal/summary fallback", "Meta-chatter"))
                for issue in qa_feedback
            )
            can_surgery_now = bool(
                paragraph_surgery
                and not tried_surgery
                and (
                    _can_attempt_paragraph_surgery(
                        qa_feedback,
                        best_attempt["ratio"],
                        best_attempt["translation"],
                        source_lang=resolved_lang,
                    )
                    or (
                        is_mega
                        and _can_attempt_mega_post_rescue_surgery(
                            qa_feedback,
                            best_attempt["ratio"],
                            best_attempt["translation"],
                            source_lang=resolved_lang,
                        )
                    )
                )
            )
            needs_split_rescue = (
                has_refusal_or_meta
                or (hanzi_count > MAX_SINGLE_SHOT_HANZI and not can_surgery_now)
                or (
                    hanzi_count >= qa_utils.TRUNCATED_ENDING_MIN_HANZI
                    and (
                        best_attempt["ratio"] < min_ratio_req
                        or any(
                            issue.startswith(
                                (
                                    "Paragraph deficit",
                                    "Truncated ending",
                                    "Duplicate paragraph",
                                    "Low completeness ratio",
                                )
                            )
                            for issue in qa_feedback
                        )
                    )
                )
            )

            did_special = False
            translation = ""
            try:
                if (
                    not tried_split_rescue
                    and needs_split_rescue
                    and len(raw_text.strip()) >= 20
                ):
                    tried_split_rescue = True
                    did_special = True
                    translation, toks, fb_delta = translate_chapter_chunked(
                        chapter=chapter,
                        context=context,
                        model=heal_model,
                        thinking_level=thinking_level,
                        provider=provider,
                        base_url=base_url,
                        target_hanzi=SPLIT_RESCUE_TARGET_HANZI,
                        min_chunks=2,
                        rescue_mode=True,
                        fallback_provider=fallback_provider,
                        fallback_model=fallback_model,
                        bible=bible,
                        service_tier=service_tier,
                        source_lang=resolved_lang,
                        target_lang=resolved_target,
                        calques=calques,
                        next_chapter_by_index=next_chapter_by_index,
                        lookahead_pct=effective_pct,
                    )
                    primary_tokens = _add_tokens(primary_tokens, toks)
                    fallback_meta = _merge_fallback_meta(fallback_meta, fb_delta)
                elif can_surgery_now:
                    blocks = _split_paragraphs(best_attempt["translation"])
                    has_heading = bool(blocks and blocks[0].startswith("## "))
                    target_indices, source_snippets = _select_surgery_targets(
                        blocks,
                        has_heading,
                        chapter,
                        qa_feedback,
                        source_lang=resolved_lang,
                    )
                    if target_indices and len(target_indices) <= max_surgery_blocks:
                        tried_surgery = True
                        spliced, toks, patched = _run_batched_paragraph_surgery(
                            chapter,
                            context,
                            blocks,
                            target_indices,
                            source_snippets,
                            qa_feedback,
                            heal_model=heal_model,
                            thinking_level=thinking_level,
                            provider=provider,
                            base_url=base_url,
                            sys_surgery=sys_surgery,
                            service_tier=service_tier,
                            source_lang=resolved_lang,
                            target_lang=resolved_target,
                        )
                        primary_tokens = _add_tokens(primary_tokens, toks)
                        if patched and spliced is not None:
                            translation = spliced
                            did_special = True

                if not did_special:
                    if is_mega and tried_split_rescue:
                        if (
                            paragraph_surgery
                            and not tried_surgery
                            and _can_attempt_mega_post_rescue_surgery(
                                qa_feedback,
                                best_attempt["ratio"],
                                best_attempt["translation"],
                                source_lang=resolved_lang,
                            )
                        ):
                            blocks = _split_paragraphs(best_attempt["translation"])
                            has_heading = bool(blocks and blocks[0].startswith("## "))
                            target_indices, source_snippets = _select_surgery_targets(
                                blocks,
                                has_heading,
                                chapter,
                                qa_feedback,
                                source_lang=resolved_lang,
                            )
                            if (
                                target_indices
                                and len(target_indices) <= SURGERY_MAX_BLOCKS_MEGA
                            ):
                                tried_surgery = True
                                spliced, toks, patched = _run_batched_paragraph_surgery(
                                    chapter,
                                    context,
                                    blocks,
                                    target_indices,
                                    source_snippets,
                                    qa_feedback,
                                    heal_model=heal_model,
                                    thinking_level=thinking_level,
                                    provider=provider,
                                    base_url=base_url,
                                    sys_surgery=sys_surgery,
                                    service_tier=service_tier,
                                    source_lang=resolved_lang,
                                    target_lang=resolved_target,
                                )
                                primary_tokens = _add_tokens(primary_tokens, toks)
                                if patched and spliced is not None:
                                    translation = spliced
                                    did_special = True
                        if not did_special:
                            break
                    if not did_special and (
                        is_mega
                        or any(
                            issue.startswith(
                                (
                                    "Refusal/summary fallback",
                                    "Meta-chatter",
                                    "Truncated ending",
                                    "Paragraph deficit",
                                )
                            )
                            for issue in qa_feedback
                        )
                    ) and len(raw_text.strip()) >= 20:
                        translation, toks, fb_delta = translate_chapter_chunked(
                            chapter=chapter,
                            context=context,
                            model=heal_model,
                            thinking_level=thinking_level,
                            provider=provider,
                            base_url=base_url,
                            target_hanzi=SPLIT_RESCUE_TARGET_HANZI,
                            min_chunks=2,
                            rescue_mode=True,
                            fallback_provider=fallback_provider,
                            fallback_model=fallback_model,
                            bible=bible,
                            service_tier=service_tier,
                            source_lang=resolved_lang,
                            target_lang=resolved_target,
                            calques=calques,
                            next_chapter_by_index=next_chapter_by_index,
                        )
                        primary_tokens = _add_tokens(primary_tokens, toks)
                        fallback_meta = _merge_fallback_meta(fallback_meta, fb_delta)
                    else:
                        prompt = build_translation_prompt(
                            chapter,
                            context,
                            qa_feedback,
                            target_lang=resolved_target,
                        )
                        translation, toks = _invoke_translation_model(
                            prompt,
                            thinking_level,
                            model=heal_model,
                            provider=provider,
                            base_url=base_url,
                            system_instruction=sys_primary,
                            service_tier=service_tier,
                        )
                        primary_tokens = _add_tokens(primary_tokens, toks)
            except llm_client.AnthropicRefusalError as exc:
                primary_tokens = _add_tokens(
                    primary_tokens, _usage_dict_to_tuple(exc.usage)
                )
                retries_used = attempt
                reason = getattr(exc, "reason", None) or "stop_reason='refusal'"
                qa_feedback = [f"Refusal/summary fallback detected ({reason})"]
                continue

            retries_used = attempt
            if translation:
                translation = sanitize_chapter_markdown(
                    translation,
                    index,
                    fallback_title,
                    raw_text=raw_text,
                    hanzi_count=hanzi_count,
                    source_lang=resolved_lang,
                    target_lang=resolved_target,
                )
                issues, word_count, ratio = run_qa_checks(
                    translation,
                    hanzi_count,
                    context["required_glossary"],
                    raw_text=raw_text,
                    raw_title=fallback_title,
                    source_lang=resolved_lang,
                    target_lang=resolved_target,
                )
                candidate = {
                    "translation": translation,
                    "issues": issues,
                    "word_count": word_count,
                    "ratio": ratio,
                    "attempt": attempt,
                }
                cand_rank = (_critical_issue_count(issues), len(issues))
                best_rank = (
                    _critical_issue_count(best_attempt["issues"]),
                    len(best_attempt["issues"]),
                )
                if not best_attempt["translation"] or cand_rank <= best_rank:
                    best_attempt = candidate

                if not issues:
                    break
                qa_feedback = issues

    return _format_chapter_result(
        chapter=chapter,
        context=context,
        hanzi_count=hanzi_count,
        best_attempt=best_attempt,
        initial_qa_issues=list(initial_issues),
        retries_used=retries_used,
        tokens=primary_tokens,
        batch_tokens=batch_tokens,
        fallback_meta=fallback_meta,
        source_lang=resolved_lang,
        target_lang=resolved_target,
    )


def translate_chapter(
    chapter: dict[str, Any],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    max_retries: int,
    model: str = MODEL,
    heal_model: str | None = None,
    paragraph_surgery: bool = True,
    provider: str = "gemini",
    base_url: str | None = None,
    fallback_provider: str = "",
    fallback_model: str = MODEL,
    service_tier: str = "standard",
    scout_notes: list[dict[str, Any]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> dict[str, Any]:
    """Translate a single chapter with proactive mega-chapter chunking, QA checks, and healing."""
    index = int(chapter["index"])
    raw_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    next_preview = extract_lookahead_preview(
        next_chapter_by_index.get(index) if next_chapter_by_index else None,
        lookahead_pct=effective_pct,
    )
    context = build_chapter_context(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        scout_notes=scout_notes,
        source_lang=resolved_lang,
        next_chapter_preview=next_preview,
    )
    sys_primary = build_system_instruction(resolved_lang, resolved_target)
    initial_fallback_meta: dict[str, Any] = {}

    try:
        if hanzi_count > MAX_SINGLE_SHOT_HANZI:
            translation, initial_tokens, initial_fallback_meta = translate_chapter_chunked(
                chapter=chapter,
                context=context,
                model=model,
                thinking_level=types.ThinkingLevel.LOW,
                provider=provider,
                base_url=base_url,
                target_hanzi=MEGA_CHUNK_TARGET_HANZI,
                min_chunks=2,
                rescue_mode=False,
                fallback_provider=fallback_provider,
                fallback_model=fallback_model,
                bible=bible,
                service_tier=service_tier,
                source_lang=resolved_lang,
                target_lang=resolved_target,
                calques=calques,
                next_chapter_by_index=next_chapter_by_index,
                lookahead_pct=effective_pct,
            )
        else:
            prompt = build_translation_prompt(
                chapter, context, qa_feedback=None, target_lang=resolved_target
            )
            translation, initial_tokens = _invoke_translation_model(
                prompt,
                types.ThinkingLevel.LOW,
                model=model,
                provider=provider,
                base_url=base_url,
                system_instruction=sys_primary,
                service_tier=service_tier,
                **(
                    {"cached_book_context": cached_book_context}
                    if provider == "anthropic" and cached_book_context
                    else {}
                ),
            )
    except llm_client.AnthropicRefusalError as exc:
        initial_tokens = _usage_dict_to_tuple(exc.usage)
        translation = exc.text
        reason = getattr(exc, "reason", None) or "stop_reason='refusal'"
        initial_issues = [f"Refusal/summary fallback detected ({reason})"]
        initial_word_count = 0
        initial_ratio = 0.0
    else:
        translation = sanitize_chapter_markdown(
            translation,
            index,
            raw_title,
            raw_text=raw_text,
            hanzi_count=hanzi_count,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        initial_issues, initial_word_count, initial_ratio = run_qa_checks(
            translation,
            hanzi_count,
            context["required_glossary"],
            raw_text=raw_text,
            raw_title=raw_title,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )

    heal_kwargs: dict[str, Any] = {}
    if scout_notes:
        heal_kwargs["scout_notes"] = scout_notes
    if resolved_lang != "zh":
        heal_kwargs["source_lang"] = resolved_lang
    if resolved_target != "en":
        heal_kwargs["target_lang"] = resolved_target
    if calques is not None:
        heal_kwargs["calques"] = calques
    if next_chapter_by_index is not None:
        heal_kwargs["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        heal_kwargs["lookahead_pct"] = effective_pct
    return heal_chapter_from_initial(
        chapter=chapter,
        bible=bible,
        recap_by_index=recap_by_index,
        initial_translation=translation,
        initial_issues=initial_issues,
        initial_word_count=initial_word_count,
        initial_ratio=initial_ratio,
        initial_tokens=initial_tokens,
        max_retries=max_retries,
        from_batch=False,
        heal_model=heal_model or model,
        paragraph_surgery=paragraph_surgery,
        provider=provider,
        base_url=base_url,
        fallback_provider=fallback_provider,
        fallback_model=fallback_model,
        initial_fallback_meta=initial_fallback_meta,
        service_tier=service_tier,
        **heal_kwargs,
    )


def _compute_provider_tokens_cost(
    toks: dict[str, Any],
    provider: str,
    model: str | None = None,
) -> float:
    """Compute USD cost for a single non-batch token dict on a given provider."""
    if provider == "local" or not toks:
        return 0.0
    t_in = int(toks.get("input", 0))
    t_out = int(toks.get("output", 0))
    t_thought = int(toks.get("thought", 0))
    if provider == "deepseek":
        t_cached = min(t_in, int(toks.get("cached_input", 0)))
        t_uncached = max(0, t_in - t_cached)
        return (
            (t_uncached / 1_000_000) * llm_client.DEEPSEEK_INPUT_COST_PER_M
            + (t_cached / 1_000_000) * llm_client.DEEPSEEK_CACHED_INPUT_COST_PER_M
            + ((t_out + t_thought) / 1_000_000) * llm_client.DEEPSEEK_OUTPUT_COST_PER_M
        )
    if provider == "anthropic":
        ant_rates = llm_client.get_anthropic_pricing(model)
        t_cached = min(t_in, int(toks.get("cached_input", 0)))
        t_write = min(max(0, t_in - t_cached), int(toks.get("cache_write_input", 0)))
        t_uncached = max(0, t_in - t_cached - t_write)
        return (
            (t_uncached / 1_000_000) * ant_rates["input"]
            + (t_write / 1_000_000) * ant_rates["cache_write"]
            + (t_cached / 1_000_000) * ant_rates["cache_read"]
            + (t_out / 1_000_000) * ant_rates["output"]
        )
    if provider == "openrouter":
        estimator = getattr(llm_client, "estimate_openrouter_cost", None)
        if callable(estimator):
            return float(
                estimator(
                    model,
                    {
                        "input": t_in,
                        "output": t_out,
                        "thought": t_thought,
                        "cached_input": int(toks.get("cached_input", 0)),
                    },
                )
            )
        return (
            (t_in / 1_000_000) * 0.50
            + ((t_out + t_thought) / 1_000_000) * 1.50
        )
    return (
        (t_in / 1_000_000) * INPUT_COST_PER_M
        + ((t_out + t_thought) / 1_000_000) * OUTPUT_COST_PER_M
    )


def _compute_cost_usd(
    results: list[dict[str, Any]],
    provider: str = "gemini",
    model: str | None = None,
    service_tier: str = "standard",
) -> float:
    """Estimate USD cost using provider-specific rates (including Flex/Batch discounts and fallback tokens)."""
    total_cost = 0.0
    ant_rates = (
        llm_client.get_anthropic_pricing(model) if provider == "anthropic" else None
    )

    for r in results:
        fb = r.get("fallback")
        if isinstance(fb, dict) and isinstance(fb.get("tokens"), dict):
            total_cost += _compute_provider_tokens_cost(
                fb["tokens"],
                str(fb.get("provider") or "gemini"),
                str(fb.get("model") or MODEL),
            )
        esc = r.get("escalation")
        if isinstance(esc, dict) and isinstance(esc.get("tokens"), dict):
            total_cost += _compute_provider_tokens_cost(
                esc["tokens"],
                str(esc.get("provider") or "anthropic"),
                str(esc.get("model") or "claude-sonnet-5-5"),
            )

        if provider == "local":
            continue

        toks = r.get("tokens", {})
        if provider == "deepseek":
            t_in = int(toks.get("input", 0))
            t_cached = min(t_in, int(toks.get("cached_input", 0)))
            t_uncached = max(0, t_in - t_cached)
            t_out = int(toks.get("output", 0))
            t_thought = int(toks.get("thought", 0))
            total_cost += (
                (t_uncached / 1_000_000) * llm_client.DEEPSEEK_INPUT_COST_PER_M
                + (t_cached / 1_000_000) * llm_client.DEEPSEEK_CACHED_INPUT_COST_PER_M
                + ((t_out + t_thought) / 1_000_000) * llm_client.DEEPSEEK_OUTPUT_COST_PER_M
            )
            continue

        if provider == "openrouter":
            total_cost += _compute_provider_tokens_cost(toks, "openrouter", model)
            continue

        if provider == "anthropic":
            assert ant_rates is not None
            btoks = r.get("batch_tokens", {})
            b_in = int(btoks.get("input", 0))
            b_cached = min(b_in, int(btoks.get("cached_input", 0)))
            b_write = min(max(0, b_in - b_cached), int(btoks.get("cache_write_input", 0)))
            b_uncached = max(0, b_in - b_cached - b_write)
            b_out = int(btoks.get("output", 0))

            t_in = int(toks.get("input", 0))
            t_cached = int(toks.get("cached_input", 0))
            t_write = int(toks.get("cache_write_input", 0))
            t_out = int(toks.get("output", 0))

            s_in = max(0, t_in - b_in)
            s_cached = min(s_in, max(0, t_cached - b_cached))
            s_write = min(max(0, s_in - s_cached), max(0, t_write - b_write))
            s_uncached = max(0, s_in - s_cached - s_write)
            s_out = max(0, t_out - b_out)

            sync_cost = (
                (s_uncached / 1_000_000) * ant_rates["input"]
                + (s_write / 1_000_000) * ant_rates["cache_write"]
                + (s_cached / 1_000_000) * ant_rates["cache_read"]
                + (s_out / 1_000_000) * ant_rates["output"]
            )
            batch_cost = (
                (b_uncached / 1_000_000) * ant_rates["batch_input"]
                + (b_write / 1_000_000) * ant_rates["batch_cache_write"]
                + (b_cached / 1_000_000) * ant_rates["batch_cache_read"]
                + (b_out / 1_000_000) * ant_rates["batch_output"]
            )
            total_cost += sync_cost + batch_cost
            continue

        btoks = r.get("batch_tokens", {})
        b_in = int(btoks.get("input", 0))
        b_out = int(btoks.get("output", 0))
        b_thought = int(btoks.get("thought", 0))

        s_in = max(0, int(toks.get("input", 0)) - b_in)
        s_out = max(0, int(toks.get("output", 0)) - b_out)
        s_thought = max(0, int(toks.get("thought", 0)) - b_thought)

        sync_multiplier = FLEX_DISCOUNT if service_tier == "flex" else 1.0
        sync_cost = sync_multiplier * (
            (s_in / 1_000_000) * INPUT_COST_PER_M
            + ((s_out + s_thought) / 1_000_000) * OUTPUT_COST_PER_M
        )
        batch_cost = BATCH_DISCOUNT * (
            (b_in / 1_000_000) * INPUT_COST_PER_M
            + ((b_out + b_thought) / 1_000_000) * OUTPUT_COST_PER_M
        )
        total_cost += sync_cost + batch_cost
    return round(total_cost, 6)


def _load_prior_estimated_cost(out_json: Path) -> float | None:
    """Return prior metadata estimated_cost_usd from out_json if present and valid."""
    if not out_json.is_file():
        return None
    try:
        data = json.loads(out_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    meta = data.get("metadata") if isinstance(data, dict) else None
    if not isinstance(meta, dict) or meta.get("estimated_cost_usd") is None:
        return None
    try:
        val = float(meta["estimated_cost_usd"])
    except (TypeError, ValueError):
        return None
    return val if val >= 0.0 else None


def _compute_partial_run_summary(
    processed_indices: Iterable[int],
    results_by_index: dict[int, dict[str, Any]],
    surgery_indices: set[int],
    pre_tokens_by_index: dict[int, dict[str, Any]],
    *,
    provider: str,
    model: str,
    service_tier: str,
) -> dict[str, Any]:
    """Compute token totals and USD cost strictly for chapters processed in this run."""
    run_delta_records: list[dict[str, Any]] = []
    for raw_idx in processed_indices:
        p_idx = int(raw_idx)
        p_rec = results_by_index.get(p_idx)
        if not isinstance(p_rec, dict):
            continue
        p_toks = p_rec.get("tokens") or {}
        if p_idx in surgery_indices:
            prev_toks = pre_tokens_by_index.get(p_idx, {})
            delta_toks = {
                k: max(0, int(p_toks.get(k, 0)) - int(prev_toks.get(k, 0)))
                for k in ("input", "output", "thought", "cached_input", "cache_write_input")
            }
        else:
            delta_toks = dict(p_toks)
        run_delta_records.append({"tokens": delta_toks, "fallback": p_rec.get("fallback")})

    return {
        "input": sum(int(r["tokens"].get("input", 0)) for r in run_delta_records),
        "output": sum(int(r["tokens"].get("output", 0)) for r in run_delta_records),
        "thought": sum(int(r["tokens"].get("thought", 0)) for r in run_delta_records),
        "cached_input": sum(int(r["tokens"].get("cached_input", 0)) for r in run_delta_records),
        "cache_write_input": sum(
            int(r["tokens"].get("cache_write_input", 0)) for r in run_delta_records
        ),
        "cost_usd": _compute_cost_usd(
            run_delta_records,
            provider=provider,
            model=model,
            service_tier=service_tier,
        ),
    }


def _build_output_payload(
    results: list[dict[str, Any]],
    chapters_path: Path,
    bible_path: Path,
    workers: int,
    max_retries: int,
    batch_mode: bool,
    model: str = MODEL,
    heal_model: str | None = None,
    provider: str = "gemini",
    service_tier: str = "standard",
    source_lang: str | None = None,
    target_lang: str | None = None,
    estimated_cost_usd: float | None = None,
) -> dict[str, Any]:
    """Assemble the complete translated.json payload from sorted chapter records."""
    sorted_results = sorted(results, key=lambda item: int(item["index"]))
    passed_first = sum(1 for r in sorted_results if r["qa_status"] == "passed_first_try")
    auto_healed = sum(1 for r in sorted_results if r["qa_status"] == "auto_healed")
    flagged = sum(1 for r in sorted_results if r["qa_status"] == "flagged")

    total_in = sum(int(r.get("tokens", {}).get("input", 0)) for r in sorted_results)
    total_out = sum(int(r.get("tokens", {}).get("output", 0)) for r in sorted_results)
    total_thought = sum(int(r.get("tokens", {}).get("thought", 0)) for r in sorted_results)
    total_cached = sum(int(r.get("tokens", {}).get("cached_input", 0)) for r in sorted_results)
    total_cache_write = sum(
        int(r.get("tokens", {}).get("cache_write_input", 0)) for r in sorted_results
    )

    tokens_meta: dict[str, int] = {
        "input": total_in,
        "output": total_out,
        "thought": total_thought,
    }
    if total_cached:
        tokens_meta["cached_input"] = total_cached
    if total_cache_write:
        tokens_meta["cache_write_input"] = total_cache_write

    fallback_chapters = 0
    fb_in = fb_out = fb_thought = fb_cached = fb_write = 0
    for r in sorted_results:
        fb = r.get("fallback")
        if isinstance(fb, dict) and fb.get("chunks"):
            fallback_chapters += 1
            f_toks = fb.get("tokens") or {}
            fb_in += int(f_toks.get("input", 0))
            fb_out += int(f_toks.get("output", 0))
            fb_thought += int(f_toks.get("thought", 0))
            fb_cached += int(f_toks.get("cached_input", 0))
            fb_write += int(f_toks.get("cache_write_input", 0))

    inferred_lang = source_lang or next(
        (str(r.get("source_lang")) for r in sorted_results if r.get("source_lang")),
        "zh",
    )
    inferred_target = target_lang or next(
        (str(r.get("target_lang")) for r in sorted_results if r.get("target_lang")),
        "en",
    )
    metadata_payload: dict[str, Any] = {
        "provider": provider,
        "model": model,
        "heal_model": heal_model or model,
        "source_lang": inferred_lang,
        "target_lang": inferred_target,
        "chapters_source": str(chapters_path),
        "bible_source": str(bible_path),
        "workers": workers,
        "max_retries": max_retries,
        "batch_mode": batch_mode,
        "service_tier": service_tier,
        "total_chapters": len(sorted_results),
        "qa_summary": {
            "passed_first_try": passed_first,
            "auto_healed": auto_healed,
            "flagged": flagged,
        },
        "tokens": tokens_meta,
        "estimated_cost_usd": (
            round(float(estimated_cost_usd), 6)
            if estimated_cost_usd is not None
            else _compute_cost_usd(
                sorted_results,
                provider=provider,
                model=model,
                service_tier=service_tier,
            )
        ),
    }
    if fallback_chapters > 0:
        fb_meta_toks: dict[str, int] = {
            "input": fb_in,
            "output": fb_out,
            "thought": fb_thought,
        }
        if fb_cached:
            fb_meta_toks["cached_input"] = fb_cached
        if fb_write:
            fb_meta_toks["cache_write_input"] = fb_write
        metadata_payload["fallback_summary"] = {
            "chapters": fallback_chapters,
            "tokens": fb_meta_toks,
        }

    return {
        "metadata": metadata_payload,
        "chapters": sorted_results,
    }


def _atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically via temporary file and retry-safe os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        app_paths.replace_file_with_retry(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def save_markdown_output(results: list[dict[str, Any]], out_md: Path) -> None:
    """Atomically write sorted translated chapters to the combined Markdown file."""
    sorted_results = sorted(results, key=lambda item: int(item["index"]))
    out_md.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_md.with_name(f"{out_md.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            if sorted_results:
                fh.write("\n\n---\n\n".join(r["translation"] for r in sorted_results) + "\n")
        app_paths.replace_file_with_retry(tmp_path, out_md)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def chunk_chapters(
    chapters: list[dict[str, Any]], chunk_size: int
) -> list[list[dict[str, Any]]]:
    """Split chapters into sequential chunks of at most chunk_size."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    return [chapters[i : i + chunk_size] for i in range(0, len(chapters), chunk_size)]


def save_translation_checkpoint(
    results_by_index: dict[int, dict[str, Any]],
    out_json: Path,
    chapters_path: Path,
    bible_path: Path,
    workers: int,
    max_retries: int,
    batch_mode: bool,
    model: str = MODEL,
    heal_model: str | None = None,
    provider: str = "gemini",
    service_tier: str = "standard",
    source_lang: str | None = None,
    target_lang: str | None = None,
    estimated_cost_usd: float | None = None,
) -> dict[str, Any]:
    """Thread-safely persist current translation results to out_json."""
    with _checkpoint_lock:
        payload = _build_output_payload(
            results=list(results_by_index.values()),
            chapters_path=chapters_path,
            bible_path=bible_path,
            workers=workers,
            max_retries=max_retries,
            batch_mode=batch_mode,
            model=model,
            heal_model=heal_model,
            provider=provider,
            service_tier=service_tier,
            source_lang=source_lang,
            target_lang=target_lang,
            estimated_cost_usd=estimated_cost_usd,
        )
        _atomic_write_json(out_json, payload)
        return payload


def load_passing_checkpoint(out_json: Path) -> dict[int, dict[str, Any]]:
    """Load already-passing chapter translations from an existing --out-json checkpoint."""
    if not out_json.is_file():
        return {}
    try:
        data = json.loads(out_json.read_text(encoding="utf-8"))
    except Exception:
        return {}

    chapters = data.get("chapters", []) if isinstance(data, dict) else []
    if not isinstance(chapters, list):
        return {}

    passing: dict[int, dict[str, Any]] = {}
    for ch in chapters:
        if not isinstance(ch, dict) or "index" not in ch:
            continue
        status = ch.get("qa_status")
        issues = ch.get("qa_issues", [])
        translation = str(ch.get("translation", "")).strip()
        if status in ("passed_first_try", "auto_healed") and not issues and translation:
            if "initial_qa_issues" not in ch:
                ch["initial_qa_issues"] = list(issues)
            passing[int(ch["index"])] = ch
    return passing


def load_all_checkpoint(out_json: Path) -> dict[int, dict[str, Any]]:
    """Load all existing chapter records from --out-json regardless of QA status."""
    if not out_json.is_file():
        return {}
    data = json.loads(out_json.read_text(encoding="utf-8"))
    chapters = data.get("chapters", []) if isinstance(data, dict) else []
    if not isinstance(chapters, list):
        return {}
    loaded: dict[int, dict[str, Any]] = {}
    for ch in chapters:
        if isinstance(ch, dict) and "index" in ch:
            loaded[int(ch["index"])] = dict(ch)
    return loaded


def _partition_mega_chapters(
    chapters: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split pending chapters into normal batch-eligible chapters and >4500-Hanzi mega-chapters."""
    normal: list[dict[str, Any]] = []
    mega: list[dict[str, Any]] = []
    for ch in chapters:
        if _chapter_hanzi_count(ch) > MAX_SINGLE_SHOT_HANZI:
            mega.append(ch)
        else:
            normal.append(ch)
    return normal, mega


def _translate_mega_chapters_sync(
    mega_chapters: list[dict[str, Any]],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    results_by_index: dict[int, dict[str, Any]],
    args: argparse.Namespace,
    scout_notes_by_index: dict[int, list[dict[str, Any]]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> None:
    """Translate mega-chapters (> MAX_SINGLE_SHOT_HANZI) sequentially per chapter via chunked sync translator."""
    if not mega_chapters:
        return
    heal_model = args.heal_model or args.model
    fallback_provider = getattr(args, "fallback_provider", "") or ""
    fallback_model = getattr(args, "fallback_model", MODEL) or MODEL
    service_tier = getattr(args, "service_tier", "standard")
    if args.provider != "gemini":
        service_tier = "standard"
    extra_tier_kw = {"service_tier": service_tier} if service_tier != "standard" else {}
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    lang_kw: dict[str, Any] = {}
    if source_lang != "auto":
        lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        lang_kw["target_lang"] = resolved_target
    if calques is not None:
        lang_kw["calques"] = calques
    if args.provider == "anthropic" and cached_book_context:
        lang_kw["cached_book_context"] = cached_book_context
    if next_chapter_by_index is not None:
        lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        lang_kw["lookahead_pct"] = effective_pct
    print(
        f"[Post-Batch] Translating {len(mega_chapters)} mega-chapter(s) "
        f"(> {MAX_SINGLE_SHOT_HANZI} source chars) via chunked sync translator..."
    )
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [
            executor.submit(
                translate_chapter,
                chapter,
                bible,
                recap_by_index,
                args.max_retries,
                args.model,
                heal_model,
                getattr(args, "paragraph_surgery", True),
                args.provider,
                getattr(args, "base_url", None),
                fallback_provider,
                fallback_model,
                **extra_tier_kw,
                **lang_kw,
                **(
                    {"scout_notes": scout_notes_by_index[int(chapter["index"])]}
                    if scout_notes_by_index and scout_notes_by_index.get(int(chapter["index"]))
                    else {}
                ),
            )
            for chapter in mega_chapters
        ]
        for future in as_completed(futures):
            res = future.result()
            results_by_index[int(res["index"])] = res
            payload = save_translation_checkpoint(
                results_by_index=results_by_index,
                out_json=args.out_json,
                chapters_path=args.chapters,
                bible_path=args.bible,
                workers=args.workers,
                max_retries=args.max_retries,
                batch_mode=True,
                model=args.model,
                heal_model=heal_model,
                provider=args.provider,
                service_tier=service_tier,
                source_lang=source_lang if source_lang != "auto" else None,
                **({"target_lang": resolved_target} if resolved_target != "en" else {}),
            )
            save_markdown_output(payload["chapters"], args.out_md)


def build_batch_jsonl_entries(
    chapters: list[dict[str, Any]],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    scout_notes_by_index: dict[int, list[dict[str, Any]]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> list[dict[str, Any]]:
    """Build Gemini Batch API JSONL request dicts with ThinkingLevel.LOW."""
    entries: list[dict[str, Any]] = []
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    for chapter in chapters:
        index = int(chapter["index"])
        resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
        ch_notes = scout_notes_by_index.get(index) if scout_notes_by_index else None
        next_preview = extract_lookahead_preview(
            next_chapter_by_index.get(index) if next_chapter_by_index else None,
            lookahead_pct=effective_pct,
        )
        context = build_chapter_context(
            chapter,
            bible,
            recap_by_index,
            calques=calques,
            scout_notes=ch_notes,
            source_lang=resolved_lang,
            next_chapter_preview=next_preview,
        )
        prompt = build_translation_prompt(
            chapter, context, qa_feedback=None, target_lang=resolved_target
        )
        entries.append(
            {
                "key": f"chapter-{index}",
                "request": {
                    "contents": [
                        {
                            "role": "user",
                            "parts": [{"text": prompt}],
                        }
                    ],
                    "systemInstruction": {
                        "parts": [
                            {
                                "text": build_system_instruction(
                                    resolved_lang, resolved_target
                                )
                            }
                        ],
                    },
                    "generationConfig": {
                        "thinkingConfig": {
                            "thinkingLevel": types.ThinkingLevel.LOW.value,
                        }
                    },
                },
            }
        )
    return entries


def write_batch_jsonl(entries: list[dict[str, Any]], path: Path) -> Path:
    """Write Batch API request entries as UTF-8 JSONL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for entry in entries:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path


def _extract_response_dict_text_and_tokens(
    resp: dict[str, Any],
) -> tuple[str, tuple[int, int, int]]:
    """Extract non-thought translation text and token counts from a GenerateContentResponse dict."""
    candidates = resp.get("candidates") or []
    text_parts: list[str] = []
    if candidates:
        content = candidates[0].get("content") or {}
        for part in content.get("parts") or []:
            if part.get("thought"):
                continue
            part_text = part.get("text")
            if isinstance(part_text, str):
                text_parts.append(part_text)

    usage = resp.get("usageMetadata") or resp.get("usage_metadata") or {}
    in_tok = int(usage.get("promptTokenCount") or usage.get("prompt_token_count") or 0)
    out_tok = int(
        usage.get("candidatesTokenCount") or usage.get("candidates_token_count") or 0
    )
    thought_tok = int(
        usage.get("thoughtsTokenCount") or usage.get("thoughts_token_count") or 0
    )
    return _normalize_translation("".join(text_parts)), (in_tok, out_tok, thought_tok)


def parse_batch_output_jsonl(jsonl_text: str) -> dict[str, dict[str, Any]]:
    """Parse Gemini Batch API JSONL response lines keyed by request key."""
    parsed: dict[str, dict[str, Any]] = {}
    for idx, line in enumerate(jsonl_text.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        record = json.loads(stripped)
        key = str(record.get("key") or f"line-{idx}")
        if "error" in record and record["error"] is not None:
            parsed[key] = {
                "error": str(record["error"]),
                "text": "",
                "tokens": (0, 0, 0),
            }
            continue

        resp = record.get("response") or {}
        text, tokens = _extract_response_dict_text_and_tokens(resp)
        if not text:
            parsed[key] = {
                "error": "Batch response returned empty translation text.",
                "text": "",
                "tokens": tokens,
            }
        else:
            parsed[key] = {
                "error": None,
                "text": text,
                "tokens": tokens,
            }
    return parsed


def _job_state_str(job: Any) -> str:
    """Normalize BatchJob.state (Enum or str) to its canonical uppercase string."""
    state = getattr(job, "state", None)
    if state is None:
        return "JOB_STATE_UNSPECIFIED"
    if hasattr(state, "value"):
        return str(state.value)
    return str(state)


def _build_failed_heal_result(
    chapter: dict[str, Any],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    init_text: str,
    init_issues: list[str],
    init_words: int,
    init_ratio: float,
    init_tokens: tuple[int, ...],
    exc: Exception,
    *,
    from_batch: bool = True,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> dict[str, Any]:
    """Isolate a per-chapter sync healing crash into a flagged chapter result."""
    idx = int(chapter["index"])
    fallback_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
    next_preview = extract_lookahead_preview(
        next_chapter_by_index.get(idx) if next_chapter_by_index else None,
        lookahead_pct=_normalize_lookahead_pct(lookahead_pct),
    )
    context = build_chapter_context(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        source_lang=resolved_lang,
        next_chapter_preview=next_preview,
    )

    with _print_lock:
        print(
            f"ERROR: Chapter {idx} sync healing failed ({type(exc).__name__}: {exc}); "
            "marking flagged and preserving initial output.",
            file=sys.stderr,
        )

    preserved_text = (
        sanitize_chapter_markdown(
            init_text,
            idx,
            fallback_title,
            raw_text=raw_text,
            hanzi_count=hanzi_count,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        if init_text and init_text.strip()
        else ""
    )
    flagged_issues = list(init_issues)
    flagged_issues.append(f"Sync healing error ({type(exc).__name__}): {exc}")

    best_attempt = {
        "translation": preserved_text,
        "issues": flagged_issues,
        "word_count": init_words,
        "ratio": init_ratio,
        "attempt": 0,
    }
    toks = _unpack_tokens(init_tokens)
    return _format_chapter_result(
        chapter=chapter,
        context=context,
        hanzi_count=hanzi_count,
        best_attempt=best_attempt,
        initial_qa_issues=list(init_issues),
        retries_used=0,
        tokens=toks,
        batch_tokens=toks if from_batch else (0, 0, 0, 0, 0),
        source_lang=resolved_lang,
        target_lang=resolved_target,
    )


def _process_single_batch_chunk(
    client: genai.Client,
    chunk: list[dict[str, Any]],
    batch_num: int,
    total_batches: int,
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    results_by_index: dict[int, dict[str, Any]],
    args: argparse.Namespace,
    job_meta_path: Path,
    existing_job: Any = None,
    existing_meta: dict[str, Any] | None = None,
    scout_notes_by_index: dict[int, list[dict[str, Any]]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> None:
    """Submit (or resume) one batch chunk, poll, parse, QA + heal, checkpoint, and clear batch_job.json."""
    out_dir = args.out_json.parent
    chunk_indices = [int(ch["index"]) for ch in chunk]
    first_idx, last_idx = chunk_indices[0], chunk_indices[-1]
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    batch_lang_kw: dict[str, Any] = {}
    if source_lang != "auto":
        batch_lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        batch_lang_kw["target_lang"] = resolved_target
    if calques is not None:
        batch_lang_kw["calques"] = calques
    if next_chapter_by_index is not None:
        batch_lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        batch_lang_kw["lookahead_pct"] = effective_pct

    if existing_job is not None:
        job = existing_job
        job_meta = dict(existing_meta or {})
        job_meta.setdefault("job_name", job.name)
        job_meta.setdefault("model", args.model)
        job_meta["chunk_chapter_indices"] = chunk_indices
        job_meta["state"] = _job_state_str(job)
        _atomic_write_json(job_meta_path, job_meta)
        print(
            f"[Batch {batch_num}/{total_batches}] chapters {first_idx}..{last_idx} "
            f"({len(chunk)} chapters, resuming {job.name}, state={job_meta['state']})"
        )
    else:
        jsonl_path = out_dir / f"batch_chunk_{batch_num:03d}.jsonl"
        entries = (
            build_batch_jsonl_entries(
                chunk,
                bible,
                recap_by_index,
                scout_notes_by_index=scout_notes_by_index,
                **batch_lang_kw,
            )
            if scout_notes_by_index
            else build_batch_jsonl_entries(
                chunk, bible, recap_by_index, **batch_lang_kw
            )
        )
        write_batch_jsonl(entries, jsonl_path)
        print(
            f"[Batch {batch_num}/{total_batches}] chapters {first_idx}..{last_idx} "
            f"({len(entries)} chapters): uploading {jsonl_path.name}..."
        )
        uploaded = client.files.upload(
            file=str(jsonl_path),
            config=types.UploadFileConfig(
                display_name=f"lorelock-batch-{out_dir.name or 'run'}-chunk-{batch_num:03d}",
                mime_type="jsonl",
            ),
        )
        uploaded_name = getattr(uploaded, "name", None)
        if not uploaded_name:
            raise RuntimeError("Uploaded batch JSONL did not return a valid file name.")

        job = client.batches.create(
            model=args.model,
            src=uploaded_name,
            config=types.CreateBatchJobConfig(
                display_name=f"lorelock-translate-chunk-{batch_num:03d}-{len(entries)}ch",
            ),
        )
        job_meta = {
            "job_name": job.name,
            "model": args.model,
            "uploaded_file_name": uploaded_name,
            "requests_jsonl": str(jsonl_path),
            "chunk_chapter_indices": chunk_indices,
            "state": _job_state_str(job),
        }
        _atomic_write_json(job_meta_path, job_meta)
        print(
            f"[Batch {batch_num}/{total_batches}] submitted {job.name} (state={job_meta['state']})"
        )

    while _job_state_str(job) in ACTIVE_BATCH_STATES:
        state_str = _job_state_str(job)
        print(
            f"[Batch {batch_num}/{total_batches}] {job.name} state={state_str}; "
            f"polling in {args.batch_poll_interval}s..."
        )
        time.sleep(args.batch_poll_interval)
        job = client.batches.get(name=job.name)
        job_meta["state"] = _job_state_str(job)
        _atomic_write_json(job_meta_path, job_meta)

    final_state = _job_state_str(job)
    if final_state in FAILED_BATCH_STATES:
        error_detail = getattr(job, "error", None)
        raise RuntimeError(
            f"[Batch {batch_num}/{total_batches}] job {job.name} ended in {final_state}: {error_detail}"
        )

    dest = getattr(job, "dest", None)
    dest_file = getattr(dest, "file_name", None) if dest else None
    parsed_outputs: dict[str, dict[str, Any]] = {}

    if dest_file:
        raw_bytes = client.files.download(file=dest_file)
        if raw_bytes is None:
            raise RuntimeError(f"Batch output download returned None for {dest_file}")
        output_text = (
            raw_bytes.decode("utf-8")
            if isinstance(raw_bytes, (bytes, bytearray))
            else str(raw_bytes)
        )
        parsed_outputs = parse_batch_output_jsonl(output_text)
    elif dest and getattr(dest, "inlined_responses", None):
        for i, inlined in enumerate(dest.inlined_responses):
            ch_idx = int(chunk[i]["index"]) if i < len(chunk) else i
            key = f"chapter-{ch_idx}"
            if getattr(inlined, "error", None):
                parsed_outputs[key] = {
                    "error": str(inlined.error),
                    "text": "",
                    "tokens": (0, 0, 0),
                }
            else:
                resp = getattr(inlined, "response", None)
                resp_dict = (
                    resp.model_dump(by_alias=True, exclude_none=True)
                    if hasattr(resp, "model_dump")
                    else (resp if isinstance(resp, dict) else {})
                )
                text, tokens = _extract_response_dict_text_and_tokens(resp_dict)
                parsed_outputs[key] = {
                    "error": None if text else "Empty inlined batch response.",
                    "text": text,
                    "tokens": tokens,
                }
    else:
        raise RuntimeError(
            f"[Batch {batch_num}/{total_batches}] job {job.name} succeeded with no output file or inlined responses."
        )

    chapters_to_heal: list[
        tuple[dict[str, Any], str, list[str], int, float, tuple[int, int, int]]
    ] = []

    for chapter in chunk:
        idx = int(chapter["index"])
        key = f"chapter-{idx}"
        resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
        hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
        ch_notes = scout_notes_by_index.get(idx) if scout_notes_by_index else None
        next_preview = extract_lookahead_preview(
            next_chapter_by_index.get(idx) if next_chapter_by_index else None,
            lookahead_pct=effective_pct,
        )
        context = build_chapter_context(
            chapter,
            bible,
            recap_by_index,
            calques=calques,
            scout_notes=ch_notes,
            source_lang=resolved_lang,
            next_chapter_preview=next_preview,
        )
        item = parsed_outputs.get(key)

        if item is None:
            chapters_to_heal.append(
                (chapter, "", [f"Batch response missing for key {key}"], 0, 0.0, (0, 0, 0))
            )
            continue

        if item["error"]:
            chapters_to_heal.append(
                (
                    chapter,
                    item["text"],
                    [f"Batch request error: {item['error']}"],
                    0,
                    0.0,
                    item["tokens"],
                )
            )
            continue

        raw_title = str(chapter.get("title", ""))
        raw_text = str(chapter.get("text", ""))
        translation = sanitize_chapter_markdown(
            item["text"],
            idx,
            raw_title,
            raw_text=raw_text,
            hanzi_count=hanzi_count,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        issues, word_count, ratio = run_qa_checks(
            translation,
            hanzi_count,
            context["required_glossary"],
            raw_text=raw_text,
            raw_title=raw_title,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        if not issues:
            best_attempt = {
                "translation": translation,
                "issues": [],
                "word_count": word_count,
                "ratio": ratio,
                "attempt": 0,
            }
            results_by_index[idx] = _format_chapter_result(
                chapter=chapter,
                context=context,
                hanzi_count=hanzi_count,
                best_attempt=best_attempt,
                initial_qa_issues=[],
                retries_used=0,
                tokens=item["tokens"],
                batch_tokens=item["tokens"],
                source_lang=resolved_lang,
                target_lang=resolved_target,
            )
        else:
            chapters_to_heal.append(
                (chapter, translation, issues, word_count, ratio, item["tokens"])
            )

    heal_model = args.heal_model or args.model
    fallback_provider = getattr(args, "fallback_provider", "") or ""
    fallback_model = getattr(args, "fallback_model", MODEL) or MODEL
    service_tier = getattr(args, "service_tier", "standard")
    heal_tier_kw = {"service_tier": service_tier} if service_tier != "standard" else {}
    if chapters_to_heal:
        print(
            f"[Batch {batch_num}/{total_batches}] auto-healing {len(chapters_to_heal)} chapter(s) synchronously..."
        )
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_map = {
                executor.submit(
                    heal_chapter_from_initial,
                    chapter,
                    bible,
                    recap_by_index,
                    init_text,
                    init_issues,
                    init_words,
                    init_ratio,
                    init_tokens,
                    args.max_retries,
                    True,
                    heal_model,
                    getattr(args, "paragraph_surgery", True),
                    "gemini",
                    None,
                    fallback_provider,
                    fallback_model,
                    **heal_tier_kw,
                    **batch_lang_kw,
                    **(
                        {"scout_notes": scout_notes_by_index[int(chapter["index"])]}
                        if scout_notes_by_index
                        and scout_notes_by_index.get(int(chapter["index"]))
                        else {}
                    ),
                ): (chapter, init_text, init_issues, init_words, init_ratio, init_tokens)
                for chapter, init_text, init_issues, init_words, init_ratio, init_tokens in chapters_to_heal
            }
            for future in as_completed(future_map):
                chapter, init_text, init_issues, init_words, init_ratio, init_tokens = future_map[
                    future
                ]
                try:
                    res = future.result()
                except Exception as exc:
                    res = _build_failed_heal_result(
                        chapter,
                        bible,
                        recap_by_index,
                        init_text,
                        init_issues,
                        init_words,
                        init_ratio,
                        init_tokens,
                        exc,
                        from_batch=True,
                        **batch_lang_kw,
                    )
                results_by_index[int(res["index"])] = res

    payload = save_translation_checkpoint(
        results_by_index=results_by_index,
        out_json=args.out_json,
        chapters_path=args.chapters,
        bible_path=args.bible,
        workers=args.workers,
        max_retries=args.max_retries,
        batch_mode=True,
        model=args.model,
        heal_model=heal_model,
        service_tier=service_tier,
        source_lang=source_lang if source_lang != "auto" else None,
        **({"target_lang": resolved_target} if resolved_target != "en" else {}),
    )
    save_markdown_output(payload["chapters"], args.out_md)

    if job_meta_path.exists():
        job_meta_path.unlink()


def run_batch_translation(
    client: genai.Client,
    pending_chapters: list[dict[str, Any]],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    results_by_index: dict[int, dict[str, Any]],
    args: argparse.Namespace,
    scout_notes_by_index: dict[int, list[dict[str, Any]]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> None:
    """Process un-translated chapters in sequential Batch API chunks, routing mega-chapters to chunked sync."""
    out_dir = args.out_json.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    job_meta_path = out_dir / "batch_job.json"
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    lang_kw: dict[str, Any] = {}
    if source_lang != "auto":
        lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        lang_kw["target_lang"] = resolved_target
    if calques is not None:
        lang_kw["calques"] = calques
    if next_chapter_by_index is not None:
        lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        lang_kw["lookahead_pct"] = effective_pct

    batch_chapters, mega_chapters = _partition_mega_chapters(pending_chapters)
    if mega_chapters:
        print(
            f"Skipping {len(mega_chapters)} mega-chapter(s) (> {MAX_SINGLE_SHOT_HANZI} Hanzi) from batch JSONL; "
            "they will be translated via chunked sync post-batch."
        )

    if not args.resume and job_meta_path.exists():
        job_meta_path.unlink()

    if args.resume and job_meta_path.is_file():
        try:
            saved_meta = json.loads(job_meta_path.read_text(encoding="utf-8"))
        except Exception:
            saved_meta = {}
        existing_name = saved_meta.get("job_name")
        saved_indices = [int(i) for i in saved_meta.get("chunk_chapter_indices", [])]
        pending_by_index = {int(ch["index"]): ch for ch in batch_chapters}
        resumed_chunk = [
            pending_by_index[idx] for idx in saved_indices if idx in pending_by_index
        ]

        if existing_name and resumed_chunk:
            print(f"Found active batch job metadata ({existing_name}); checking status...")
            existing_job = client.batches.get(name=existing_name)
            state_str = _job_state_str(existing_job)
            if state_str in ACTIVE_BATCH_STATES or state_str in SUCCEEDED_BATCH_STATES:
                resumed_set = set(saved_indices)
                remaining_after_resume = [
                    ch for ch in batch_chapters if int(ch["index"]) not in resumed_set
                ]
                remaining_chunks = (
                    chunk_chapters(remaining_after_resume, args.batch_chunk_size)
                    if remaining_after_resume
                    else []
                )
                total_batches = 1 + len(remaining_chunks)
                scout_kw = (
                    {"scout_notes_by_index": scout_notes_by_index}
                    if scout_notes_by_index
                    else {}
                )
                _process_single_batch_chunk(
                    client=client,
                    chunk=resumed_chunk,
                    batch_num=1,
                    total_batches=total_batches,
                    bible=bible,
                    recap_by_index=recap_by_index,
                    results_by_index=results_by_index,
                    args=args,
                    job_meta_path=job_meta_path,
                    existing_job=existing_job,
                    existing_meta=saved_meta,
                    **scout_kw,
                    **lang_kw,
                )
                for offset, next_chunk in enumerate(remaining_chunks, start=2):
                    _process_single_batch_chunk(
                        client=client,
                        chunk=next_chunk,
                        batch_num=offset,
                        total_batches=total_batches,
                        bible=bible,
                        recap_by_index=recap_by_index,
                        results_by_index=results_by_index,
                        args=args,
                        job_meta_path=job_meta_path,
                        **scout_kw,
                        **lang_kw,
                    )
                _translate_mega_chapters_sync(
                    mega_chapters=mega_chapters,
                    bible=bible,
                    recap_by_index=recap_by_index,
                    results_by_index=results_by_index,
                    args=args,
                    **scout_kw,
                    **lang_kw,
                )
                return
            print(
                f"Previous batch job {existing_name} ended in state {state_str}; clearing stale metadata."
            )
        if job_meta_path.exists():
            job_meta_path.unlink()

    scout_kw = (
        {"scout_notes_by_index": scout_notes_by_index}
        if scout_notes_by_index
        else {}
    )
    chunks = chunk_chapters(batch_chapters, args.batch_chunk_size) if batch_chapters else []
    total_batches = len(chunks)
    for batch_num, chunk in enumerate(chunks, start=1):
        _process_single_batch_chunk(
            client=client,
            chunk=chunk,
            batch_num=batch_num,
            total_batches=total_batches,
            bible=bible,
            recap_by_index=recap_by_index,
            results_by_index=results_by_index,
            args=args,
            job_meta_path=job_meta_path,
            **scout_kw,
            **lang_kw,
        )
    _translate_mega_chapters_sync(
        mega_chapters=mega_chapters,
        bible=bible,
        recap_by_index=recap_by_index,
        results_by_index=results_by_index,
        args=args,
        **scout_kw,
        **lang_kw,
    )


def build_anthropic_batch_requests(
    chapters: list[dict[str, Any]],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    model: str,
    scout_notes_by_index: dict[int, list[dict[str, Any]]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    cached_book_context: str | None = None,
    prompt_cache: bool = True,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> list[dict[str, Any]]:
    """Build Anthropic Message Batches requests with Prompt Caching and Claude 5.5 thinking rules."""
    requests: list[dict[str, Any]] = []
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    effective_cache = cached_book_context
    if effective_cache is None and prompt_cache:
        candidate = build_book_cache_prefix(bible, target_lang=resolved_target)
        if len(candidate) >= MIN_BOOK_CACHE_CHARS:
            effective_cache = candidate
    for chapter in chapters:
        index = int(chapter["index"])
        resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
        ch_notes = scout_notes_by_index.get(index) if scout_notes_by_index else None
        next_preview = extract_lookahead_preview(
            next_chapter_by_index.get(index) if next_chapter_by_index else None,
            lookahead_pct=effective_pct,
        )
        context = build_chapter_context(
            chapter,
            bible,
            recap_by_index,
            calques=calques,
            scout_notes=ch_notes,
            source_lang=resolved_lang,
            next_chapter_preview=next_preview,
        )
        prompt = build_translation_prompt(
            chapter, context, qa_feedback=None, target_lang=resolved_target
        )
        prose_kw: dict[str, Any] = {}
        if effective_cache and effective_cache.strip():
            prose_kw["cached_context"] = effective_cache
        params = llm_client.build_anthropic_prose_params(
            model=model,
            system_instruction=build_system_instruction(
                resolved_lang, resolved_target
            ),
            prompt=prompt,
            **prose_kw,
        )
        requests.append({"custom_id": f"ch_{index}", "params": params})
    return requests


def _parse_anthropic_batch_results(
    results_iter: Any,
) -> dict[str, dict[str, Any]]:
    """Parse Anthropic Message Batches results stream keyed by custom_id."""
    parsed: dict[str, dict[str, Any]] = {}
    for entry in results_iter:
        custom_id = str(llm_client._read_field(entry, "custom_id") or "")
        result = llm_client._read_field(entry, "result")
        res_type = str(llm_client._read_field(result, "type") or "")
        if res_type == "succeeded":
            message = llm_client._read_field(result, "message")
            usage = llm_client.extract_anthropic_usage(message)
            tok_tuple = _usage_dict_to_tuple(usage)
            text = _normalize_translation(llm_client.extract_anthropic_text(message))
            stop_reason = llm_client._read_field(message, "stop_reason")
            if stop_reason == "refusal":
                parsed[custom_id] = {
                    "error": None,
                    "refusal": True,
                    "text": text,
                    "tokens": tok_tuple,
                }
            elif not text:
                parsed[custom_id] = {
                    "error": "Batch response returned empty translation text.",
                    "refusal": False,
                    "text": "",
                    "tokens": tok_tuple,
                }
            else:
                parsed[custom_id] = {
                    "error": None,
                    "refusal": False,
                    "text": text,
                    "tokens": tok_tuple,
                }
        elif res_type == "errored":
            err_obj = llm_client._read_field(result, "error")
            err_detail = f"{res_type}: {err_obj}" if err_obj else res_type
            if llm_client.is_anthropic_content_filter_message(err_obj):
                parsed[custom_id] = {
                    "error": None,
                    "refusal": True,
                    "refusal_reason": f"batch_content_filter: {err_detail}",
                    "text": "",
                    "tokens": (0, 0, 0, 0, 0),
                }
            else:
                parsed[custom_id] = {
                    "error": err_detail,
                    "refusal": False,
                    "text": "",
                    "tokens": (0, 0, 0, 0, 0),
                }
        else:
            err_obj = llm_client._read_field(result, "error")
            parsed[custom_id] = {
                "error": f"{res_type}: {err_obj}" if err_obj else (res_type or "batch error"),
                "refusal": False,
                "text": "",
                "tokens": (0, 0, 0, 0, 0),
            }
    return parsed


def _process_single_anthropic_batch_chunk(
    client: Any,
    chunk: list[dict[str, Any]],
    batch_num: int,
    total_batches: int,
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    results_by_index: dict[int, dict[str, Any]],
    args: argparse.Namespace,
    job_meta_path: Path,
    existing_job: Any = None,
    existing_meta: dict[str, Any] | None = None,
    scout_notes_by_index: dict[int, list[dict[str, Any]]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> None:
    """Submit (or resume) one Anthropic Message Batch chunk, poll, QA + heal, and checkpoint."""
    chunk_indices = [int(ch["index"]) for ch in chunk]
    first_idx, last_idx = chunk_indices[0], chunk_indices[-1]
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    batch_lang_kw: dict[str, Any] = {}
    if source_lang != "auto":
        batch_lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        batch_lang_kw["target_lang"] = resolved_target
    if calques is not None:
        batch_lang_kw["calques"] = calques
    if cached_book_context is not None:
        batch_lang_kw["cached_book_context"] = cached_book_context
    elif not getattr(args, "prompt_cache", True):
        batch_lang_kw["prompt_cache"] = False
    if next_chapter_by_index is not None:
        batch_lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        batch_lang_kw["lookahead_pct"] = effective_pct

    if existing_job is not None:
        batch_job = existing_job
        batch_id = str(
            llm_client._read_field(batch_job, "id")
            or (existing_meta or {}).get("message_batch_id", "")
        )
        status = str(llm_client._read_field(batch_job, "processing_status") or "in_progress")
        job_meta = dict(existing_meta or {})
        job_meta.update(
            {
                "provider": "anthropic",
                "message_batch_id": batch_id,
                "model": args.model,
                "chunk_chapter_indices": chunk_indices,
                "processing_status": status,
            }
        )
        _atomic_write_json(job_meta_path, job_meta)
        print(
            f"[Batch {batch_num}/{total_batches}] chapters {first_idx}..{last_idx} "
            f"({len(chunk)} chapters, resuming {batch_id}, status={status})"
        )
    else:
        requests = (
            build_anthropic_batch_requests(
                chunk,
                bible,
                recap_by_index,
                args.model,
                scout_notes_by_index=scout_notes_by_index,
                **batch_lang_kw,
            )
            if scout_notes_by_index
            else build_anthropic_batch_requests(
                chunk, bible, recap_by_index, args.model, **batch_lang_kw
            )
        )
        print(
            f"[Batch {batch_num}/{total_batches}] chapters {first_idx}..{last_idx} "
            f"({len(requests)} chapters): submitting Anthropic Message Batch..."
        )
        batch_job = llm_client._call_anthropic_with_backoff(
            client.messages.batches.create, requests=requests
        )
        batch_id = str(llm_client._read_field(batch_job, "id") or "")
        if not batch_id:
            raise RuntimeError("Anthropic Message Batch creation did not return an id.")
        status = str(llm_client._read_field(batch_job, "processing_status") or "in_progress")
        job_meta = {
            "provider": "anthropic",
            "message_batch_id": batch_id,
            "model": args.model,
            "chunk_chapter_indices": chunk_indices,
            "processing_status": status,
        }
        _atomic_write_json(job_meta_path, job_meta)
        print(
            f"[Batch {batch_num}/{total_batches}] submitted {batch_id} (status={status})"
        )

    while str(llm_client._read_field(batch_job, "processing_status") or "") != "ended":
        status = str(llm_client._read_field(batch_job, "processing_status") or "in_progress")
        print(
            f"[Batch {batch_num}/{total_batches}] {batch_id} status={status}; "
            f"polling in {args.batch_poll_interval}s..."
        )
        time.sleep(args.batch_poll_interval)
        batch_job = llm_client._call_anthropic_with_backoff(
            client.messages.batches.retrieve, message_batch_id=batch_id
        )
        job_meta["processing_status"] = str(
            llm_client._read_field(batch_job, "processing_status") or "in_progress"
        )
        _atomic_write_json(job_meta_path, job_meta)

    results_iter = llm_client._call_anthropic_with_backoff(
        client.messages.batches.results, message_batch_id=batch_id
    )
    parsed_outputs = _parse_anthropic_batch_results(results_iter)

    chapters_to_heal: list[
        tuple[dict[str, Any], str, list[str], int, float, tuple[int, int, int, int, int]]
    ] = []

    for chapter in chunk:
        idx = int(chapter["index"])
        key = f"ch_{idx}"
        resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
        hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
        ch_notes = scout_notes_by_index.get(idx) if scout_notes_by_index else None
        next_preview = extract_lookahead_preview(
            next_chapter_by_index.get(idx) if next_chapter_by_index else None,
            lookahead_pct=effective_pct,
        )
        context = build_chapter_context(
            chapter,
            bible,
            recap_by_index,
            calques=calques,
            scout_notes=ch_notes,
            source_lang=resolved_lang,
            next_chapter_preview=next_preview,
        )
        item = parsed_outputs.get(key)

        if item is None:
            chapters_to_heal.append(
                (chapter, "", [f"Batch response missing for key {key}"], 0, 0.0, (0, 0, 0, 0, 0))
            )
            continue

        if item["error"]:
            chapters_to_heal.append(
                (
                    chapter,
                    item["text"],
                    [f"Batch request error: {item['error']}"],
                    0,
                    0.0,
                    item["tokens"],
                )
            )
            continue

        if item.get("refusal"):
            reason = item.get("refusal_reason") or "stop_reason='refusal'"
            chapters_to_heal.append(
                (
                    chapter,
                    item["text"],
                    [f"Refusal/summary fallback detected ({reason})"],
                    0,
                    0.0,
                    item["tokens"],
                )
            )
            continue

        raw_title = str(chapter.get("title", ""))
        raw_text = str(chapter.get("text", ""))
        translation = sanitize_chapter_markdown(
            item["text"],
            idx,
            raw_title,
            raw_text=raw_text,
            hanzi_count=hanzi_count,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        issues, word_count, ratio = run_qa_checks(
            translation,
            hanzi_count,
            context["required_glossary"],
            raw_text=raw_text,
            raw_title=raw_title,
            source_lang=resolved_lang,
            target_lang=resolved_target,
        )
        if not issues:
            best_attempt = {
                "translation": translation,
                "issues": [],
                "word_count": word_count,
                "ratio": ratio,
                "attempt": 0,
            }
            results_by_index[idx] = _format_chapter_result(
                chapter=chapter,
                context=context,
                hanzi_count=hanzi_count,
                best_attempt=best_attempt,
                initial_qa_issues=[],
                retries_used=0,
                tokens=item["tokens"],
                batch_tokens=item["tokens"],
                source_lang=resolved_lang,
                target_lang=resolved_target,
            )
        else:
            chapters_to_heal.append(
                (chapter, translation, issues, word_count, ratio, item["tokens"])
            )

    heal_model = args.heal_model or args.model
    fallback_provider = getattr(args, "fallback_provider", "") or ""
    fallback_model = getattr(args, "fallback_model", MODEL) or MODEL
    if chapters_to_heal:
        print(
            f"[Batch {batch_num}/{total_batches}] auto-healing {len(chapters_to_heal)} chapter(s) synchronously..."
        )
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_map = {
                executor.submit(
                    heal_chapter_from_initial,
                    chapter,
                    bible,
                    recap_by_index,
                    init_text,
                    init_issues,
                    init_words,
                    init_ratio,
                    init_tokens,
                    args.max_retries,
                    True,
                    heal_model,
                    getattr(args, "paragraph_surgery", True),
                    "anthropic",
                    getattr(args, "base_url", None),
                    fallback_provider,
                    fallback_model,
                    **batch_lang_kw,
                    **(
                        {"scout_notes": scout_notes_by_index[int(chapter["index"])]}
                        if scout_notes_by_index
                        and scout_notes_by_index.get(int(chapter["index"]))
                        else {}
                    ),
                ): (chapter, init_text, init_issues, init_words, init_ratio, init_tokens)
                for chapter, init_text, init_issues, init_words, init_ratio, init_tokens in chapters_to_heal
            }
            for future in as_completed(future_map):
                chapter, init_text, init_issues, init_words, init_ratio, init_tokens = future_map[
                    future
                ]
                try:
                    res = future.result()
                except Exception as exc:
                    res = _build_failed_heal_result(
                        chapter,
                        bible,
                        recap_by_index,
                        init_text,
                        init_issues,
                        init_words,
                        init_ratio,
                        init_tokens,
                        exc,
                        from_batch=True,
                        **batch_lang_kw,
                    )
                results_by_index[int(res["index"])] = res

    payload = save_translation_checkpoint(
        results_by_index=results_by_index,
        out_json=args.out_json,
        chapters_path=args.chapters,
        bible_path=args.bible,
        workers=args.workers,
        max_retries=args.max_retries,
        batch_mode=True,
        model=args.model,
        heal_model=heal_model,
        provider="anthropic",
        source_lang=source_lang if source_lang != "auto" else None,
        **({"target_lang": resolved_target} if resolved_target != "en" else {}),
    )
    save_markdown_output(payload["chapters"], args.out_md)

    if job_meta_path.exists():
        job_meta_path.unlink()


def run_anthropic_batch_translation(
    client: Any,
    pending_chapters: list[dict[str, Any]],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    results_by_index: dict[int, dict[str, Any]],
    args: argparse.Namespace,
    scout_notes_by_index: dict[int, list[dict[str, Any]]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
) -> None:
    """Process un-translated chapters in sequential Anthropic Message Batch chunks, routing mega-chapters to chunked sync."""
    out_dir = args.out_json.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    job_meta_path = out_dir / "batch_job.json"
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    lang_kw: dict[str, Any] = {}
    if source_lang != "auto":
        lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        lang_kw["target_lang"] = resolved_target
    if calques is not None:
        lang_kw["calques"] = calques
    if cached_book_context is not None:
        lang_kw["cached_book_context"] = cached_book_context
    if next_chapter_by_index is not None:
        lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        lang_kw["lookahead_pct"] = effective_pct

    batch_chapters, mega_chapters = _partition_mega_chapters(pending_chapters)
    if mega_chapters:
        print(
            f"Skipping {len(mega_chapters)} mega-chapter(s) (> {MAX_SINGLE_SHOT_HANZI} Hanzi) from Anthropic batch requests; "
            "they will be translated via chunked sync post-batch."
        )

    if not args.resume and job_meta_path.exists():
        job_meta_path.unlink()

    if args.resume and job_meta_path.is_file():
        try:
            saved_meta = json.loads(job_meta_path.read_text(encoding="utf-8"))
        except Exception:
            saved_meta = {}
        existing_id = saved_meta.get("message_batch_id")
        saved_indices = [int(i) for i in saved_meta.get("chunk_chapter_indices", [])]
        pending_by_index = {int(ch["index"]): ch for ch in batch_chapters}
        resumed_chunk = [
            pending_by_index[idx] for idx in saved_indices if idx in pending_by_index
        ]

        if existing_id and resumed_chunk:
            print(f"Found active Anthropic batch metadata ({existing_id}); checking status...")
            existing_job = llm_client._call_anthropic_with_backoff(
                client.messages.batches.retrieve, message_batch_id=existing_id
            )
            status = str(
                llm_client._read_field(existing_job, "processing_status") or "in_progress"
            )
            if status in ("in_progress", "canceling", "ended"):
                resumed_set = set(saved_indices)
                remaining_after_resume = [
                    ch for ch in batch_chapters if int(ch["index"]) not in resumed_set
                ]
                remaining_chunks = (
                    chunk_chapters(remaining_after_resume, args.batch_chunk_size)
                    if remaining_after_resume
                    else []
                )
                total_batches = 1 + len(remaining_chunks)
                scout_kw = (
                    {"scout_notes_by_index": scout_notes_by_index}
                    if scout_notes_by_index
                    else {}
                )
                _process_single_anthropic_batch_chunk(
                    client=client,
                    chunk=resumed_chunk,
                    batch_num=1,
                    total_batches=total_batches,
                    bible=bible,
                    recap_by_index=recap_by_index,
                    results_by_index=results_by_index,
                    args=args,
                    job_meta_path=job_meta_path,
                    existing_job=existing_job,
                    existing_meta=saved_meta,
                    **scout_kw,
                    **lang_kw,
                )
                for offset, next_chunk in enumerate(remaining_chunks, start=2):
                    _process_single_anthropic_batch_chunk(
                        client=client,
                        chunk=next_chunk,
                        batch_num=offset,
                        total_batches=total_batches,
                        bible=bible,
                        recap_by_index=recap_by_index,
                        results_by_index=results_by_index,
                        args=args,
                        job_meta_path=job_meta_path,
                        **scout_kw,
                        **lang_kw,
                    )
                _translate_mega_chapters_sync(
                    mega_chapters=mega_chapters,
                    bible=bible,
                    recap_by_index=recap_by_index,
                    results_by_index=results_by_index,
                    args=args,
                    **scout_kw,
                    **lang_kw,
                )
                return
        if job_meta_path.exists():
            job_meta_path.unlink()

    scout_kw = (
        {"scout_notes_by_index": scout_notes_by_index}
        if scout_notes_by_index
        else {}
    )
    chunks = chunk_chapters(batch_chapters, args.batch_chunk_size) if batch_chapters else []
    total_batches = len(chunks)
    for batch_num, chunk in enumerate(chunks, start=1):
        _process_single_anthropic_batch_chunk(
            client=client,
            chunk=chunk,
            batch_num=batch_num,
            total_batches=total_batches,
            bible=bible,
            recap_by_index=recap_by_index,
            results_by_index=results_by_index,
            args=args,
            job_meta_path=job_meta_path,
            **scout_kw,
            **lang_kw,
        )
    _translate_mega_chapters_sync(
        mega_chapters=mega_chapters,
        bible=bible,
        recap_by_index=recap_by_index,
        results_by_index=results_by_index,
        args=args,
        **scout_kw,
        **lang_kw,
    )


def _export_epub_from_json(
    in_json: Path,
    out_epub: Path,
    title: str | None,
    author: str,
    cover: Path | None = None,
    description: str | None = None,
    tags: str | None = None,
    target_lang: str | None = None,
) -> dict[str, Any]:
    """Load src/04_export_epub.py and invoke export_epub."""
    exporter_path = Path(__file__).resolve().parent / "04_export_epub.py"
    spec = importlib.util.spec_from_file_location("lorelock_export_epub", exporter_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load EPUB exporter module from {exporter_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    kwargs: dict[str, Any] = {
        "in_json": in_json,
        "out_epub": out_epub,
        "title": title,
        "author": author,
    }
    if cover is not None:
        kwargs["cover"] = cover
    if description is not None:
        kwargs["description"] = description
    if tags is not None:
        kwargs["tags"] = tags
    if target_lang is not None and target_lang != "en":
        kwargs["target_lang"] = target_lang
    return module.export_epub(**kwargs)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for parallel Pass 2 chapter translation."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    args = build_parser().parse_args(argv)
    raw_lookahead_pct = float(getattr(args, "lookahead_pct", DEFAULT_LOOKAHEAD_PCT))
    if not (MIN_LOOKAHEAD_PCT <= raw_lookahead_pct <= MAX_LOOKAHEAD_PCT):
        print(
            f"FAIL: --lookahead-pct must be between {MIN_LOOKAHEAD_PCT:g} and {MAX_LOOKAHEAD_PCT:g} "
            f"(got {raw_lookahead_pct:g}).",
            file=sys.stderr,
        )
        return 1
    effective_lookahead_pct = (
        raw_lookahead_pct if getattr(args, "lookahead", True) else 0.0
    )
    dump_idx = getattr(args, "dump_prompt", None)
    if dump_idx is not None:
        try:
            chapters = _load_json(args.chapters, "Chapters")
            bible = _load_json(args.bible, "Story Bible")
        except (FileNotFoundError, json.JSONDecodeError) as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        if not isinstance(chapters, list) or not chapters:
            print(
                f"FAIL: Chapters JSON must be a non-empty list: {args.chapters}",
                file=sys.stderr,
            )
            return 1
        if not isinstance(bible, dict):
            print(
                f"FAIL: Story Bible JSON must be an object: {args.bible}",
                file=sys.stderr,
            )
            return 1
        target_ch = next(
            (
                ch
                for ch in chapters
                if isinstance(ch, dict) and "index" in ch and int(ch["index"]) == dump_idx
            ),
            None,
        )
        if target_ch is None:
            print(
                f"FAIL: Chapter index {dump_idx} not found in {args.chapters}",
                file=sys.stderr,
            )
            return 1
        resolved_source_lang = resolve_chapters_source_lang(
            chapters, getattr(args, "source_lang", "auto")
        )
        resolved_target_lang = lang_profiles.normalize_target_lang(
            getattr(args, "target_lang", "en")
        )
        calques_override: Path | None = getattr(args, "calques", None)
        loaded_calques = (
            load_calques(calques_override, source_lang=resolved_source_lang)
            if calques_override is not None or resolved_source_lang != "zh"
            else None
        )
        recap_by_index = {
            int(recap["index"]): str(recap["recap"])
            for recap in bible.get("chapter_recaps", [])
            if "index" in recap and "recap" in recap
        }
        next_chapter_by_index = (
            build_next_chapter_map(chapters) if effective_lookahead_pct > 0.0 else {}
        )
        scout_notes_map = load_subtext_notes_checkpoint(
            args.out_json.parent / "subtext_notes.json"
        )
        preview = build_chapter_prompt_preview(
            target_ch,
            bible,
            recap_by_index,
            next_chapter=next_chapter_by_index.get(int(target_ch["index"])),
            calques=loaded_calques,
            scout_notes=scout_notes_map.get(int(target_ch["index"])),
            source_lang=resolved_source_lang,
            target_lang=resolved_target_lang,
            lookahead_pct=effective_lookahead_pct,
        )
        print("=== SYSTEM INSTRUCTION ===")
        print(preview["system_instruction"])
        print("")
        print("=== USER PROMPT ===")
        print(preview["user_prompt"])
        return 0

    args.workers = 6 if args.workers is None else args.workers
    args.model = llm_client.resolve_model(args.provider, args.model)

    if args.workers < 1:
        print("FAIL: --workers must be >= 1.", file=sys.stderr)
        return 1
    if args.max_retries < 0:
        print("FAIL: --max-retries must be >= 0.", file=sys.stderr)
        return 1
    if args.batch_chunk_size < 1:
        print("FAIL: --batch-chunk-size must be >= 1.", file=sys.stderr)
        return 1
    if args.batch and args.provider not in ("gemini", "anthropic"):
        print(
            f"FAIL: --batch is only supported with --provider gemini or anthropic (got --provider {args.provider}).",
            file=sys.stderr,
        )
        return 1
    if not str(args.model).strip():
        print("FAIL: --model cannot be empty.", file=sys.stderr)
        return 1
    heal_model = (args.heal_model or args.model).strip()
    if not heal_model:
        print("FAIL: --heal-model cannot be empty.", file=sys.stderr)
        return 1

    _data_env = app_paths.get_data_dir() / ".env"
    if _data_env.is_file():
        load_dotenv(dotenv_path=_data_env, override=False)
    load_dotenv()
    secret_store.load_secrets_into_env(app_paths.get_data_dir(), override=False)
    env_error = llm_client.validate_provider_env(args.provider)
    if env_error:
        print(f"FAIL: {env_error}", file=sys.stderr)
        return 1

    effective_service_tier = getattr(args, "service_tier", "standard")
    if effective_service_tier != "standard" and args.provider != "gemini":
        print(
            f"WARNING: --service-tier {effective_service_tier} is only supported with --provider gemini; ignoring for --provider {args.provider}.",
            file=sys.stderr,
        )
        effective_service_tier = "standard"
    elif args.batch and not args.repair_critical and effective_service_tier == "flex":
        print(
            "Note: --service-tier flex applies to post-batch synchronous healing and mega-chapters (initial Batch API submission uses standard batch mode)."
        )
    args.service_tier = effective_service_tier

    args.fallback_provider = resolve_fallback_provider(
        args.provider, args.fallback_provider
    )
    args.fallback_model = (args.fallback_model or MODEL).strip()
    if args.fallback_provider and args.fallback_provider != args.provider:
        fb_env_error = llm_client.validate_provider_env(args.fallback_provider)
        if fb_env_error:
            print(f"FAIL: Fallback provider --fallback-provider {args.fallback_provider}: {fb_env_error}", file=sys.stderr)
            return 1

    if getattr(args, "subtext_scout", False):
        scout_env_err = llm_client.validate_provider_env(args.scout_provider)
        if scout_env_err:
            print(f"FAIL: Subtext scout --scout-provider {args.scout_provider}: {scout_env_err}", file=sys.stderr)
            return 1

    if getattr(args, "literary_escalation", False):
        esc_env_err = llm_client.validate_provider_env(args.escalation_provider)
        if esc_env_err:
            print(f"FAIL: Literary escalation --escalation-provider {args.escalation_provider}: {esc_env_err}", file=sys.stderr)
            return 1

    try:
        chapters = _load_json(args.chapters, "Chapters")
        bible = _load_json(args.bible, "Story Bible")
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    if not isinstance(chapters, list) or not chapters:
        print(f"FAIL: Chapters JSON must be a non-empty list: {args.chapters}", file=sys.stderr)
        return 1
    if not isinstance(bible, dict):
        print(f"FAIL: Story Bible JSON must be an object: {args.bible}", file=sys.stderr)
        return 1

    resolved_source_lang = resolve_chapters_source_lang(
        chapters, getattr(args, "source_lang", "auto")
    )
    resolved_target_lang = lang_profiles.normalize_target_lang(
        getattr(args, "target_lang", "en")
    )
    calques_override: Path | None = getattr(args, "calques", None)
    loaded_calques = (
        load_calques(calques_override, source_lang=resolved_source_lang)
        if calques_override is not None or resolved_source_lang != "zh"
        else None
    )
    lang_call_kw: dict[str, Any] = {}
    if resolved_source_lang != "zh":
        lang_call_kw["source_lang"] = resolved_source_lang
    if resolved_target_lang != "en":
        lang_call_kw["target_lang"] = resolved_target_lang
    if loaded_calques is not None:
        lang_call_kw["calques"] = loaded_calques

    recap_by_index = {
        int(recap["index"]): str(recap["recap"])
        for recap in bible.get("chapter_recaps", [])
        if "index" in recap and "recap" in recap
    }
    next_chapter_by_index = (
        build_next_chapter_map(chapters) if effective_lookahead_pct > 0.0 else {}
    )
    lookahead_kw: dict[str, Any] = {}
    if next_chapter_by_index:
        lookahead_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_lookahead_pct != DEFAULT_LOOKAHEAD_PCT:
        lookahead_kw["lookahead_pct"] = effective_lookahead_pct

    results_by_index: dict[int, dict[str, Any]] = {}
    if args.repair_critical:
        if not args.out_json.is_file():
            print(
                f"FAIL: --repair-critical requires an existing --out-json file: {args.out_json}",
                file=sys.stderr,
            )
            return 1
        results_by_index = load_all_checkpoint(args.out_json)
        raw_by_index = {int(ch["index"]): ch for ch in chapters if "index" in ch}

        sanitized_count = 0
        for idx, rec in list(results_by_index.items()):
            raw_ch = raw_by_index.get(idx, {})
            raw_title = str(raw_ch.get("title") or rec.get("source_title") or "")
            raw_text = str(raw_ch.get("text") or "") if raw_ch else None
            ch_lang = _resolve_chapter_source_lang(raw_ch, resolved_source_lang) if raw_ch else resolved_source_lang
            hanzi_count = (
                _chapter_hanzi_count(raw_ch, source_lang=ch_lang)
                if raw_ch
                else int(rec.get("source_char_count") or rec.get("hanzi_count") or 0)
            )
            orig_tr = str(rec.get("translation", ""))
            clean_tr = sanitize_chapter_markdown(
                orig_tr,
                idx,
                raw_title,
                raw_text=raw_text,
                hanzi_count=hanzi_count,
                source_lang=ch_lang,
                target_lang=resolved_target_lang,
            )
            if clean_tr != orig_tr:
                sanitized_count += 1
                rec["translation"] = clean_tr
                wc, rat = qa_utils.compute_body_words_and_ratio(
                    clean_tr, hanzi_count, target_lang=resolved_target_lang
                )
                rec["english_word_count"] = wc
                rec["completeness_ratio"] = rat

        all_overrides = _load_all_audit_overrides(args.out_json.parent)
        accepted_hanzi = all_overrides["hanzi"]
        accepted_truncated = all_overrides["truncated"]
        repair_defects_by_index: dict[int, list[str]] = {}
        pending_chapters = []
        for ch in chapters:
            idx = int(ch["index"])
            rec = results_by_index.get(idx)
            if rec is None:
                pending_chapters.append(ch)
                continue
            ch_lang = _resolve_chapter_source_lang(ch, resolved_source_lang)
            hanzi_count = _chapter_hanzi_count(ch, source_lang=ch_lang)
            defects = qa_utils.detect_critical_defects(
                str(rec.get("translation", "")),
                hanzi_count,
                raw_text=str(ch.get("text", "")),
                source_lang=ch_lang,
                target_lang=resolved_target_lang,
            )
            defects = [d for d in defects if not _is_duplicate_paragraph_defect(d)]
            if idx in accepted_hanzi:
                defects = [d for d in defects if not _is_hanzi_only_defect(d)]
            if idx in accepted_truncated:
                defects = [d for d in defects if not _is_truncated_only_defect(d)]
            if defects:
                repair_defects_by_index[idx] = defects
                pending_chapters.append(ch)

        print(
            f"[Repair Critical] Sanitized {sanitized_count} chapter(s); "
            f"re-translating {len(pending_chapters)} critical chapter(s)...",
            flush=True,
        )
    elif args.resume:
        results_by_index = load_passing_checkpoint(args.out_json)
        if results_by_index:
            print(
                f"Resuming from checkpoint {args.out_json}: "
                f"skipping {len(results_by_index)} passing chapter(s)."
            )
        pending_chapters = [
            ch for ch in chapters if int(ch["index"]) not in results_by_index
        ]
    else:
        pending_chapters = list(chapters)

    pre_existing_count = len(results_by_index)
    pre_tokens_by_index = {
        idx: dict(rec.get("tokens") or {})
        for idx, rec in results_by_index.items()
    }
    prior_estimated_cost_usd = (
        _load_prior_estimated_cost(args.out_json)
        if (args.repair_critical or args.resume) and pre_existing_count > 0
        else None
    )
    surgery_indices: set[int] = set()
    completed_this_run: set[int] = set()
    is_partial_run = (args.repair_critical or args.resume) and pre_existing_count > 0

    def _effective_book_cost(processed_indices: Iterable[int]) -> float | None:
        if not (is_partial_run and prior_estimated_cost_usd is not None):
            return None
        partial = _compute_partial_run_summary(
            processed_indices,
            results_by_index,
            surgery_indices,
            pre_tokens_by_index,
            provider=args.provider,
            model=args.model,
            service_tier=effective_service_tier,
        )
        return round(prior_estimated_cost_usd + float(partial["cost_usd"]), 6)

    scout_notes_by_index: dict[int, list[dict[str, Any]]] = {}
    if getattr(args, "subtext_scout", False) and pending_chapters:
        scout_ckpt_path = args.out_json.parent / "subtext_notes.json"
        scout_notes_by_index = run_subtext_scout_pass(
            pending_chapters,
            scout_ckpt_path,
            provider=args.scout_provider,
            model=getattr(args, "scout_model", None),
            base_url=getattr(args, "scout_base_url", None),
            workers=args.workers,
            resume=bool(args.resume),
            service_tier=effective_service_tier if args.scout_provider == "gemini" else "standard",
            **(
                {"source_lang": resolved_source_lang}
                if resolved_source_lang != "zh"
                else {}
            ),
        )

    if pending_chapters:
        book_cache_prefix = ""
        if args.provider == "anthropic" and getattr(args, "prompt_cache", True):
            candidate_prefix = build_book_cache_prefix(
                bible, target_lang=resolved_target_lang
            )
            if len(candidate_prefix) >= MIN_BOOK_CACHE_CHARS:
                book_cache_prefix = candidate_prefix
                print(
                    f"Per-book ephemeral prompt cache active "
                    f"({len(book_cache_prefix)} chars, recap-free)."
                )
        cache_kw: dict[str, Any] = (
            {"cached_book_context": book_cache_prefix} if book_cache_prefix else {}
        )
        scout_batch_kw = (
            {"scout_notes_by_index": scout_notes_by_index}
            if scout_notes_by_index
            else {}
        )
        if args.batch and not args.repair_critical:
            if args.provider == "anthropic":
                ant_client = llm_client.get_anthropic_client(base_url=args.base_url)
                run_anthropic_batch_translation(
                    client=ant_client,
                    pending_chapters=pending_chapters,
                    bible=bible,
                    recap_by_index=recap_by_index,
                    results_by_index=results_by_index,
                    args=args,
                    **scout_batch_kw,
                    **lang_call_kw,
                    **cache_kw,
                    **lookahead_kw,
                )
            else:
                client = genai.Client()
                run_batch_translation(
                    client=client,
                    pending_chapters=pending_chapters,
                    bible=bible,
                    recap_by_index=recap_by_index,
                    results_by_index=results_by_index,
                    args=args,
                    **scout_batch_kw,
                    **lang_call_kw,
                    **lookahead_kw,
                )
        else:
            extra_tier_kw = (
                {"service_tier": effective_service_tier}
                if effective_service_tier != "standard"
                else {}
            )
            repair_accepted_hanzi = (
                accepted_hanzi if args.repair_critical else set()
            )
            repair_defects_snapshot = (
                repair_defects_by_index if args.repair_critical else {}
            )

            def _run_one_chapter(chapter: dict[str, Any]) -> dict[str, Any]:
                idx = int(chapter["index"])
                if args.repair_critical and args.paragraph_surgery:
                    existing_rec = results_by_index.get(idx)
                    existing_defects = repair_defects_snapshot.get(idx)
                    if (
                        existing_rec is not None
                        and existing_defects
                        and all(_is_hanzi_only_defect(d) for d in existing_defects)
                    ):
                        try:
                            repaired = attempt_repair_critical_hanzi_surgery(
                                chapter=chapter,
                                existing_record=existing_rec,
                                defects=existing_defects,
                                bible=bible,
                                recap_by_index=recap_by_index,
                                heal_model=heal_model,
                                provider=args.provider,
                                base_url=args.base_url,
                                service_tier=effective_service_tier,
                                source_lang=resolved_source_lang,
                                target_lang=resolved_target_lang,
                                calques=loaded_calques,
                                accepted_hanzi=repair_accepted_hanzi,
                                scout_notes=scout_notes_by_index.get(idx),
                            )
                        except Exception as exc:
                            with _print_lock:
                                print(
                                    f"[Repair Surgery] Chapter {idx}: in-place surgery error ({exc}); "
                                    "falling back to full re-translation.",
                                    flush=True,
                                )
                            repaired = None
                        if repaired is not None:
                            with _print_lock:
                                surgery_indices.add(idx)
                                print(
                                    f"[Repair Surgery] Chapter {idx}: fixed leftover characters "
                                    "in-place (0 critical defects).",
                                    flush=True,
                                )
                            return repaired
                        with _print_lock:
                            print(
                                f"[Repair Surgery] Chapter {idx}: in-place surgery did not clear "
                                "all defects; falling back to full chapter re-translation.",
                                flush=True,
                            )

                return translate_chapter(
                    chapter,
                    bible,
                    recap_by_index,
                    args.max_retries,
                    args.model,
                    heal_model,
                    args.paragraph_surgery,
                    args.provider,
                    args.base_url,
                    args.fallback_provider,
                    args.fallback_model,
                    **extra_tier_kw,
                    **lang_call_kw,
                    **cache_kw,
                    **lookahead_kw,
                    **(
                        {"scout_notes": scout_notes_by_index[idx]}
                        if scout_notes_by_index.get(idx)
                        else {}
                    ),
                )

            with ThreadPoolExecutor(max_workers=args.workers) as executor:
                futures = [
                    executor.submit(_run_one_chapter, chapter)
                    for chapter in pending_chapters
                ]
                completed_count = 0
                total_pending = len(pending_chapters)
                for future in as_completed(futures):
                    res = future.result()
                    res_idx = int(res["index"])
                    results_by_index[res_idx] = res
                    completed_this_run.add(res_idx)
                    save_translation_checkpoint(
                        results_by_index=results_by_index,
                        out_json=args.out_json,
                        chapters_path=args.chapters,
                        bible_path=args.bible,
                        workers=args.workers,
                        max_retries=args.max_retries,
                        batch_mode=False,
                        model=args.model,
                        heal_model=heal_model,
                        provider=args.provider,
                        service_tier=effective_service_tier,
                        source_lang=resolved_source_lang,
                        **({"target_lang": resolved_target_lang} if resolved_target_lang != "en" else {}),
                        estimated_cost_usd=_effective_book_cost(completed_this_run),
                    )
                    completed_count += 1
                    print(
                        f"[Progress {completed_count}/{total_pending}] Chapter {res['index']}: "
                        f"{res['qa_status']} (retries={res['retries']}, "
                        f"words={res['english_word_count']}, issues={len(res['qa_issues'])})",
                        flush=True,
                    )

    if getattr(args, "literary_escalation", False) and pending_chapters:
        pending_by_idx = {int(ch["index"]): ch for ch in pending_chapters}
        for idx, ch in pending_by_idx.items():
            rec = results_by_index.get(idx)
            if not rec or "escalation" in rec:
                continue
            ch_notes = scout_notes_by_index.get(idx)
            ctx = build_chapter_context(
                ch,
                bible,
                recap_by_index,
                scout_notes=ch_notes,
                next_chapter_preview=extract_lookahead_preview(
                    next_chapter_by_index.get(idx),
                    lookahead_pct=effective_lookahead_pct,
                ),
                **lang_call_kw,
            )
            esc_tr, esc_issues, esc_words, esc_ratio, esc_meta = escalate_literary_paragraphs(
                ch,
                ctx,
                str(rec.get("translation", "")),
                list(rec.get("qa_issues") or []),
                int(rec.get("english_word_count") or 0),
                float(rec.get("completeness_ratio") or 0.0),
                escalation_provider=args.escalation_provider,
                escalation_model=args.escalation_model,
                scout_notes=ch_notes,
                service_tier=effective_service_tier,
                **(
                    {"source_lang": resolved_source_lang}
                    if resolved_source_lang != "zh"
                    else {}
                ),
                **(
                    {"target_lang": resolved_target_lang}
                    if resolved_target_lang != "en"
                    else {}
                ),
            )
            if esc_meta is not None:
                rec["escalation"] = esc_meta
                if esc_meta.get("accepted"):
                    rec["translation"] = esc_tr
                    rec["qa_issues"] = esc_issues
                    rec["english_word_count"] = esc_words
                    rec["completeness_ratio"] = esc_ratio
                    if not esc_issues and rec.get("qa_status") == "flagged":
                        rec["qa_status"] = "auto_healed"

    enable_tl_notes = bool(getattr(args, "tl_notes", False))
    for idx, rec in results_by_index.items():
        ch_notes = scout_notes_by_index.get(idx)
        cleaned_tr, tl_notes = build_chapter_tl_notes(
            str(rec.get("translation", "")),
            ch_notes,
            enable_tl_notes=enable_tl_notes,
        )
        if tl_notes:
            rec["translation"] = cleaned_tr
            rec["tl_notes"] = tl_notes

    final_processed_indices: Iterable[int] = (
        completed_this_run
        if completed_this_run
        else [int(ch["index"]) for ch in pending_chapters if int(ch["index"]) in results_by_index]
    )
    payload = save_translation_checkpoint(
        results_by_index=results_by_index,
        out_json=args.out_json,
        chapters_path=args.chapters,
        bible_path=args.bible,
        workers=args.workers,
        max_retries=args.max_retries,
        batch_mode=bool(args.batch and not args.repair_critical),
        model=args.model,
        heal_model=heal_model,
        provider=args.provider,
        service_tier=effective_service_tier,
        source_lang=resolved_source_lang,
        **({"target_lang": resolved_target_lang} if resolved_target_lang != "en" else {}),
        estimated_cost_usd=_effective_book_cost(final_processed_indices),
    )
    results = payload["chapters"]
    meta = payload["metadata"]
    qa_summary = meta["qa_summary"]
    tokens = meta["tokens"]

    out_md: Path = args.out_md
    save_markdown_output(results, out_md)

    tier_suffix = (
        f", service_tier={effective_service_tier}"
        if args.provider == "gemini" and effective_service_tier != "standard"
        else ""
    )
    cached_str = (
        f", cached_input={tokens['cached_input']}"
        if tokens.get("cached_input")
        else ""
    )
    cache_write_str = (
        f", cache_write_input={tokens['cache_write_input']}"
        if tokens.get("cache_write_input")
        else ""
    )

    if is_partial_run:
        run_summary = _compute_partial_run_summary(
            final_processed_indices,
            results_by_index,
            surgery_indices,
            pre_tokens_by_index,
            provider=args.provider,
            model=args.model,
            service_tier=effective_service_tier,
        )
        run_in = int(run_summary["input"])
        run_out = int(run_summary["output"])
        run_thought = int(run_summary["thought"])
        run_cached = int(run_summary["cached_input"])
        run_cache_write = int(run_summary["cache_write_input"])
        run_cost_usd = float(run_summary["cost_usd"])
        run_cached_str = f", cached_input={run_cached}" if run_cached else ""
        run_cw_str = f", cache_write_input={run_cache_write}" if run_cache_write else ""
        print("")
        print(
            f"This run: {len(pending_chapters)} chapter(s) processed "
            f"(input={run_in}, output={run_out}, thought={run_thought}{run_cached_str}{run_cw_str})"
        )
        print(
            f"This run cost: ${run_cost_usd:.4f} USD (provider={args.provider}{tier_suffix})"
        )
        print(f"Book cumulative (all {len(results)} chapters):")
    else:
        print("")

    print(f"Chapters translated: {len(results)}")
    print(
        f"QA results: passed_first_try={qa_summary['passed_first_try']}, "
        f"auto_healed={qa_summary['auto_healed']}, flagged={qa_summary['flagged']}"
    )
    print(
        f"Tokens: input={tokens['input']}, output={tokens['output']}, thought={tokens['thought']}{cached_str}{cache_write_str}"
    )
    cost_prefix = "Book total Estimated cost" if is_partial_run else "Estimated cost"
    print(
        f"{cost_prefix}: ${meta['estimated_cost_usd']:.4f} USD (provider={args.provider}{tier_suffix})"
    )
    print(f"Saved Markdown: {out_md}")
    print(f"Saved JSON: {args.out_json}")

    if args.out_epub is not None:
        epub_summary = _export_epub_from_json(
            in_json=args.out_json,
            out_epub=args.out_epub,
            title=args.title,
            author=args.author,
            cover=getattr(args, "cover", None),
            description=getattr(args, "description", None),
            tags=getattr(args, "tags", None),
            target_lang=resolved_target_lang if resolved_target_lang != "en" else None,
        )
        print(f"Saved EPUB: {epub_summary['out']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
