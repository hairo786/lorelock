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
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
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


from translate import (
    batch as _batch,
    checkpoints as _checkpoints,
    common as _common,
    literary as _literary,
    prompts as _prompts,
    surgery as _surgery,
)
from translate.common import (  # noqa: F401
    ACTIVE_BATCH_STATES,
    BATCH_DISCOUNT,
    COLLOQUIAL_END_PARTICLES,
    COLLOQUIAL_PROSE_MARKERS,
    COMPLETENESS_MIN_RATIO,
    COMPLETENESS_SEVERE_RATIO,
    COMPLETENESS_SHORT_MIN_RATIO,
    CONTINUATION_SYSTEM_INSTRUCTION,
    DEFAULT_LOOKAHEAD_PCT,
    ESCALATION_PROVIDERS,
    FAILED_BATCH_STATES,
    FENCE_END_RE,
    FENCE_START_RE,
    FLEX_DISCOUNT,
    FLEX_HTTP_TIMEOUT_MS,
    HANZI_RE,
    INLINE_TL_NOTE_RE,
    INPUT_COST_PER_M,
    LEADING_ARTICLES,
    LITERARY_CLAUSE_SPLIT_RE,
    LITERARY_ESCALATION_SYSTEM_INSTRUCTION,
    LOOKAHEAD_MAX_CHARS,
    LOOKAHEAD_MIN_CHARS,
    MALFORMED_HEADER_COLON_RE,
    MALFORMED_HEADER_MARKDOWN_RE,
    MAX_API_BACKOFF_ATTEMPTS,
    MAX_BOOK_CACHE_CHARS,
    MAX_LOOKAHEAD_PCT,
    MAX_SINGLE_SHOT_HANZI,
    MEGA_CHUNK_TARGET_HANZI,
    MIN_BOOK_CACHE_CHARS,
    MIN_LOOKAHEAD_PCT,
    MODEL,
    NARRATIVE_PARTICLES,
    NON_CJK_SINGLE_SHOT_CHAR_LIMIT,
    NO_SILENT_LYRIC_OMISSION_RULE,
    OPERA_LYRIC_CUE_RE,
    OUTPUT_COST_PER_M,
    PARAGRAPH_BLOCK_RE,
    PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION,
    PART_LABEL_LINE_RE,
    POETRY_CUE_RE,
    REFUSAL_PATTERNS,
    SCOUT_PROVIDERS,
    SINGLE_SHOT_CHAR_LIMITS,
    SPLIT_RESCUE_TARGET_HANZI,
    SUBTEXT_SCOUT_SYSTEM_INSTRUCTION,
    SUCCEEDED_BATCH_STATES,
    SURGERY_BATCH_SIZE,
    SURGERY_MAX_BLOCKS_MEGA,
    SURGERY_MAX_BLOCKS_NORMAL,
    SYSTEM_INSTRUCTION,
    VALID_CHAPTER_HEADER_RE,
    WORD_RE,
    _checkpoint_lock,
    _print_lock,
    _thread_local,
    detect_meta_chatter,
    detect_refusal,
    get_single_shot_char_limit,
    normalize_chapter_header,
    sanitize_chapter_markdown,
)

PROMPT_CACHE_PROVIDERS = ("anthropic", "deepseek", "gemini", "openai", "openrouter")
_CACHE_PREFIX_PROVIDERS = PROMPT_CACHE_PROVIDERS

DEFAULT_CALQUES_PATH = Path(__file__).resolve().parent.parent / "calques.json"
_word_inflections = qa_utils.word_inflections
_build_term_pattern = qa_utils.build_term_pattern
_split_paragraphs = qa_utils.split_paragraphs


def _self_facade() -> Any:
    return sys.modules[__name__]


# --- Re-exports and facade wrappers for extracted modules ---
resolve_chapters_source_lang = _common.resolve_chapters_source_lang
_resolve_chapter_source_lang = _common._resolve_chapter_source_lang
_normalize_translation = _common._normalize_translation
_is_retryable_api_error = _common._is_retryable_api_error
_unpack_tokens = _common._unpack_tokens
_add_tokens = _common._add_tokens
_usage_dict_to_tuple = _common._usage_dict_to_tuple
_chapter_hanzi_count = _common._chapter_hanzi_count
_critical_issue_count = _common._critical_issue_count

def _get_thread_client(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _common._get_thread_client(*args, **kwargs)

def _format_chapter_result(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _common._format_chapter_result(*args, **kwargs)

resolve_calques_path = _prompts.resolve_calques_path
load_calques = _prompts.load_calques
build_system_instruction = _prompts.build_system_instruction
build_continuation_system_instruction = _prompts.build_continuation_system_instruction
build_paragraph_surgery_system_instruction = _prompts.build_paragraph_surgery_system_instruction
build_subtext_scout_system_instruction = _prompts.build_subtext_scout_system_instruction
build_literary_escalation_system_instruction = _prompts.build_literary_escalation_system_instruction
_load_json = _prompts._load_json
_is_strict_entry = _prompts._is_strict_entry
_SENTENCE_END_RE = _prompts._SENTENCE_END_RE
_CLAUSE_BREAK_RE = _prompts._CLAUSE_BREAK_RE
_normalize_lookahead_pct = _prompts._normalize_lookahead_pct
_trim_to_clean_boundary = _prompts._trim_to_clean_boundary
extract_lookahead_preview = _prompts.extract_lookahead_preview
build_next_chapter_map = _prompts.build_next_chapter_map
match_bible_entries = _prompts.match_bible_entries
build_chapter_context = _prompts.build_chapter_context
build_book_cache_prefix = _prompts.build_book_cache_prefix
_WORDPLAY_PUZZLE_RULE = _prompts._WORDPLAY_PUZZLE_RULE
_has_leftover_source_char_issue = _prompts._has_leftover_source_char_issue
_load_all_audit_overrides = _prompts._load_all_audit_overrides
_load_accepted_hanzi_overrides = _prompts._load_accepted_hanzi_overrides
_is_hanzi_only_defect = _prompts._is_hanzi_only_defect
_is_truncated_only_defect = _prompts._is_truncated_only_defect
_is_duplicate_paragraph_defect = _prompts._is_duplicate_paragraph_defect
build_translation_prompt = _prompts.build_translation_prompt
build_chapter_prompt_preview = _prompts.build_chapter_prompt_preview


load_subtext_notes_checkpoint = _checkpoints.load_subtext_notes_checkpoint
CHECKPOINT_FLUSH_CHAPTERS = _checkpoints.CHECKPOINT_FLUSH_CHAPTERS
CHECKPOINT_FLUSH_SECONDS = _checkpoints.CHECKPOINT_FLUSH_SECONDS
checkpoint_journal_path = _checkpoints.checkpoint_journal_path
append_checkpoint_journal_entry = _checkpoints.append_checkpoint_journal_entry
clear_checkpoint_journal = _checkpoints.clear_checkpoint_journal
def _load_prior_estimated_cost(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _checkpoints._load_prior_estimated_cost(*args, **kwargs)
_atomic_write_json = _checkpoints._atomic_write_json
save_markdown_output = _checkpoints.save_markdown_output
chunk_chapters = _checkpoints.chunk_chapters
load_passing_checkpoint = _checkpoints.load_passing_checkpoint
load_all_checkpoint = _checkpoints.load_all_checkpoint
_export_epub_from_json = _checkpoints._export_epub_from_json

def save_subtext_notes_checkpoint(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _checkpoints.save_subtext_notes_checkpoint(*args, **kwargs)

def _compute_provider_tokens_cost(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _checkpoints._compute_provider_tokens_cost(*args, **kwargs)

def _compute_cost_usd(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _checkpoints._compute_cost_usd(*args, **kwargs)

def _compute_partial_run_summary(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _checkpoints._compute_partial_run_summary(*args, **kwargs)

def _build_output_payload(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _checkpoints._build_output_payload(*args, **kwargs)

def save_translation_checkpoint(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _checkpoints.save_translation_checkpoint(*args, **kwargs)

SubtextNote = _literary.SubtextNote
ChapterSubtextReport = _literary.ChapterSubtextReport
detect_literary_paragraphs = _literary.detect_literary_paragraphs
build_literary_escalation_prompt = _literary.build_literary_escalation_prompt
build_chapter_tl_notes = _literary.build_chapter_tl_notes

def scout_chapter_subtext(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _literary.scout_chapter_subtext(*args, **kwargs)

def run_subtext_scout_pass(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _literary.run_subtext_scout_pass(*args, **kwargs)

def escalate_literary_paragraphs(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _literary.escalate_literary_paragraphs(*args, **kwargs)

_can_attempt_paragraph_surgery = _surgery._can_attempt_paragraph_surgery
_can_attempt_mega_post_rescue_surgery = _surgery._can_attempt_mega_post_rescue_surgery
_parse_missing_glossary_pairs = _surgery._parse_missing_glossary_pairs
_select_surgery_targets = _surgery._select_surgery_targets
build_paragraph_surgery_prompt = _surgery.build_paragraph_surgery_prompt
splice_repaired_paragraphs = _surgery.splice_repaired_paragraphs
_build_batch_source_snippets = _surgery._build_batch_source_snippets

def _run_batched_paragraph_surgery(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _surgery._run_batched_paragraph_surgery(*args, **kwargs)

def attempt_repair_critical_hanzi_surgery(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _surgery.attempt_repair_critical_hanzi_surgery(*args, **kwargs)

_partition_mega_chapters = _batch._partition_mega_chapters
build_batch_jsonl_entries = _batch.build_batch_jsonl_entries
write_batch_jsonl = _batch.write_batch_jsonl
_extract_response_dict_text_and_tokens = _batch._extract_response_dict_text_and_tokens
parse_batch_output_jsonl = _batch.parse_batch_output_jsonl
_job_state_str = _batch._job_state_str
build_anthropic_batch_requests = _batch.build_anthropic_batch_requests
_parse_anthropic_batch_results = _batch._parse_anthropic_batch_results

def _translate_mega_chapters_sync(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _batch._translate_mega_chapters_sync(*args, **kwargs)

def _build_failed_heal_result(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _batch._build_failed_heal_result(*args, **kwargs)

def _process_single_batch_chunk(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _batch._process_single_batch_chunk(*args, **kwargs)

def run_batch_translation(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _batch.run_batch_translation(*args, **kwargs)

def _process_single_anthropic_batch_chunk(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _batch._process_single_anthropic_batch_chunk(*args, **kwargs)

def run_anthropic_batch_translation(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("_facade", _self_facade())
    return _batch.run_anthropic_batch_translation(*args, **kwargs)

# --- Core orchestration, QA, and CLI entrypoint ---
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
        help='LLM provider backend: "gemini" (default), "deepseek", "local", "anthropic", "openrouter", or "openai".',
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Optional API base URL override for deepseek/local/anthropic/openrouter/openai providers.",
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
        default=None,
        help="Optional model name for fallback provider rescue (defaults via llm_client.resolve_model for --fallback-provider).",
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
        "--batch-cache-ttl",
        type=str,
        choices=["5m", "1h"],
        default="1h",
        help='Anthropic Batch API prompt-cache TTL: "1h" (default) or "5m".',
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
        default=None,
        help="Optional model name for --literary-escalation (defaults via llm_client.resolve_model for --escalation-provider).",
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
        "--style-guidance",
        type=str,
        default="",
        help="Optional custom prose style or tone instructions injected into translation prompts.",
    )
    parser.add_argument(
        "--prompt-cache",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable per-book static Story Bible prompt caching for Anthropic, DeepSeek, Gemini, OpenAI, and OpenRouter Pass 2 (default: True).",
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
    parser.add_argument(
        "--max-cost",
        type=float,
        default=None,
        help="Optional per-run USD spend cap; pauses cleanly with checkpoint once reached.",
    )
    return parser

def call_gemini_with_backoff(
    prompt: str,
    thinking_level: types.ThinkingLevel,
    model: str = MODEL,
    system_instruction: str = SYSTEM_INSTRUCTION,
    service_tier: str = "standard",
) -> tuple[str, tuple[int, int, int, int, int]]:
    """Invoke the configured Gemini model with exponential backoff + jitter on 429/5xx errors."""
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
        llm_client.wait_for_provider_cooldown("gemini")
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(**config_kwargs),
            )
            text = _normalize_translation(response.text or "")
            if not text:
                raise RuntimeError("Model returned an empty translation.")

            usage = llm_client.extract_gemini_usage(response)
            tokens = _usage_dict_to_tuple(usage)
            return text, tokens
        except Exception as exc:
            if attempt >= MAX_API_BACKOFF_ATTEMPTS or not _is_retryable_api_error(exc):
                raise
            delay = min(30.0, (2 ** attempt) + random.uniform(0.0, 1.0))
            retry_after = llm_client._extract_retry_after_seconds(exc)
            if retry_after is not None:
                delay = max(delay, retry_after)
            if llm_client._is_rate_limit_exception(exc) or getattr(exc, "code", None) == 429:
                llm_client.note_provider_rate_limit("gemini", delay)
            time.sleep(delay)

    raise RuntimeError("Exhausted API backoff attempts.")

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
    """Count non-overlapping raw occurrences of locked terms using NFKC + longest-match masking."""
    import unicodedata

    counts: dict[str, int] = {}
    remaining = unicodedata.normalize("NFKC", raw_blob or "")
    unique_zh = sorted(
        {zh.strip() for zh, _ in required_glossary if zh.strip()},
        key=lambda s: (-len(_prompts._nfkc_clean(s)), s),
    )
    for zh in unique_zh:
        norm_zh = _prompts._nfkc_clean(zh)
        if not norm_zh:
            counts[zh] = 0
            continue
        if _prompts._is_boundary_script_term(norm_zh):
            pat = _prompts._build_boundary_term_re(norm_zh)
            matches = list(pat.finditer(remaining))
            counts[zh] = len(matches)
            if matches:
                remaining = pat.sub(
                    lambda m: "\x00" * (m.end() - m.start()),
                    remaining,
                )
        else:
            n = remaining.count(norm_zh)
            counts[zh] = n
            if n > 0:
                remaining = remaining.replace(norm_zh, "\x00" * len(norm_zh))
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
    bible_target_lang: str | None = None,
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

    resolved_bible_target = (
        lang_profiles.normalize_target_lang(bible_target_lang)
        if bible_target_lang and str(bible_target_lang).strip()
        else None
    )
    enforce_glossary = resolved_target == "en" or (
        resolved_bible_target is not None
        and resolved_bible_target == resolved_target
    )
    if not enforce_glossary:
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
        effective_sys = system_instruction
        if cached_book_context and cached_book_context.strip():
            effective_sys = f"{system_instruction}\n\n{cached_book_context.strip()}"
        extra_kwargs: dict[str, Any] = {}
        if effective_sys != SYSTEM_INSTRUCTION:
            extra_kwargs["system_instruction"] = effective_sys
        if service_tier != "standard":
            extra_kwargs["service_tier"] = service_tier
        if not extra_kwargs:
            text, raw_toks = call_gemini_with_backoff(
                prompt, thinking_level, model=model
            )
        else:
            try:
                text, raw_toks = call_gemini_with_backoff(
                    prompt,
                    thinking_level,
                    model=model,
                    **extra_kwargs,
                )
            except TypeError:
                if "system_instruction" in extra_kwargs:
                    try:
                        text, raw_toks = call_gemini_with_backoff(
                            prompt,
                            thinking_level,
                            model=model,
                            system_instruction=effective_sys,
                        )
                    except TypeError:
                        text, raw_toks = call_gemini_with_backoff(
                            prompt, thinking_level, model=model
                        )
                else:
                    text, raw_toks = call_gemini_with_backoff(
                        prompt, thinking_level, model=model
                    )
        return text, _unpack_tokens(raw_toks)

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
    if provider in _CACHE_PREFIX_PROVIDERS and cached_book_context and cached_book_context.strip():
        try:
            text, usage = llm_client.call_openai_prose(
                client,
                provider=provider,
                model=model,
                system_instruction=system_instruction,
                prompt=prompt,
                cached_context=cached_book_context,
            )
        except TypeError:
            text, usage = llm_client.call_openai_prose(
                client,
                provider=provider,
                model=model,
                system_instruction=system_instruction,
                prompt=prompt,
            )
    else:
        text, usage = llm_client.call_openai_prose(
            client,
            provider=provider,
            model=model,
            system_instruction=system_instruction,
            prompt=prompt,
        )
    return text, _usage_dict_to_tuple(usage)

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

def _split_chinese_chapter_halves(chapter: dict[str, Any]) -> tuple[str, str]:
    """Split raw Chinese chapter text into two balanced non-empty halves."""
    text = str(chapter.get("text", "")).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return "", ""
    chunks = split_chinese_into_chunks(text, target_hanzi=max(1, len(text)), min_chunks=2)
    if len(chunks) >= 2:
        return chunks[0], "\n\n".join(chunks[1:])
    return chunks[0], ""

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
    has_cache = bool(
        provider in _CACHE_PREFIX_PROVIDERS
        and cached_book_context
        and cached_book_context.strip()
    )
    has_tier = bool(service_tier != "standard" and provider == "gemini")
    if has_cache and has_tier:
        try:
            return _call_translation_model(
                prompt,
                thinking_level,
                model=model,
                provider=provider,
                base_url=base_url,
                system_instruction=system_instruction,
                service_tier=service_tier,
                cached_book_context=cached_book_context,
            )
        except TypeError:
            pass
    if has_cache:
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
    if has_tier:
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
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
    chunk_workers: int = 1,
    style_guidance: str = "",
) -> tuple[str, tuple[int, int, int, int, int], dict[str, Any]]:
    """Translate a chapter in paragraph-aligned chunks (optionally parallel) and stitch seamlessly."""
    index = int(chapter["index"])
    raw_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    target_profile = lang_profiles.get_target_language_profile(resolved_target)
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
    single_shot_limit = get_single_shot_char_limit(resolved_lang)
    sys_primary = build_system_instruction(resolved_lang, resolved_target)
    sys_cont = build_continuation_system_instruction(resolved_lang, resolved_target)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    eff_style = str(style_guidance or context.get("style_guidance") or "").strip()
    style_kw = {"style_guidance": eff_style} if eff_style else {}
    final_next_preview = (
        extract_lookahead_preview(
            next_chapter_by_index.get(index), lookahead_pct=effective_pct
        )
        if next_chapter_by_index is not None
        else context.get("next_chapter_preview")
    )
    chunk_cache_kw: dict[str, Any] = (
        {"cached_book_context": cached_book_context}
        if provider in _CACHE_PREFIX_PROVIDERS and cached_book_context and cached_book_context.strip()
        else {}
    )
    chunk_prompt_cache_kw: dict[str, Any] = (
        {"cached_prefix": cached_book_context.strip()}
        if chunk_cache_kw and cached_book_context
        else {}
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
            chapter,
            single_context,
            qa_feedback=None,
            target_lang=resolved_target,
            **chunk_prompt_cache_kw,
            **style_kw,
        )
        raw, toks = _invoke_translation_model(
            prompt,
            thinking_level,
            model=model,
            provider=provider,
            base_url=base_url,
            system_instruction=sys_primary,
            service_tier=service_tier,
            **chunk_cache_kw,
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

    can_fallback = bool(fallback_provider and fallback_provider != provider)
    resolved_fallback_model = (
        llm_client.resolve_model(fallback_provider, fallback_model)
        if can_fallback
        else (fallback_model or MODEL)
    )

    def _translate_one_chunk(
        chunk_num: int, chunk_text: str
    ) -> tuple[
        int,
        str,
        tuple[int, int, int, int, int],
        tuple[int, int, int, int, int],
        bool,
        llm_client.AnthropicRefusalError | None,
    ]:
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
        if bible is not None and hanzi_count > single_shot_limit:
            chunk1_recaps: dict[int, str] = {}
            if chunk_num == 1:
                if context.get("prev_recaps"):
                    for item in context["prev_recaps"]:
                        if isinstance(item, dict) and item.get("index") is not None and item.get("recap"):
                            chunk1_recaps[int(item["index"])] = str(item["recap"])
                elif context.get("prev_recap"):
                    chunk1_recaps[index - 1] = str(context["prev_recap"])
            chunk_context = build_chapter_context(
                chunk_chapter,
                bible,
                chunk1_recaps,
                calques=calques,
                source_lang=resolved_lang,
                **({"target_lang": resolved_target} if resolved_target != "en" else {}),
                next_chapter_preview=chunk_next_preview,
                **style_kw,
            )
        else:
            chunk_context = (
                {**context, "next_chapter_preview": chunk_next_preview}
                if chunk_num == 1
                else {
                    **context,
                    "prev_recap": None,
                    "prev_recaps": [],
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
            chunk_chapter,
            chunk_context,
            qa_feedback=feedback,
            target_lang=resolved_target,
            **chunk_prompt_cache_kw,
            **style_kw,
        )
        raw_chunk = ""
        chunk_primary_toks = (0, 0, 0, 0, 0)
        chunk_fb_toks = (0, 0, 0, 0, 0)
        used_fallback = False
        refused_exc: llm_client.AnthropicRefusalError | None = None
        refused_in_text = False

        try:
            raw_chunk, chunk_primary_toks = _invoke_translation_model(
                prompt,
                thinking_level,
                model=model,
                provider=provider,
                base_url=base_url,
                system_instruction=sys_inst,
                service_tier=service_tier,
                **chunk_cache_kw,
            )
            if detect_refusal(raw_chunk) or detect_meta_chatter(raw_chunk):
                refused_in_text = True
        except llm_client.AnthropicRefusalError as exc:
            chunk_primary_toks = _usage_dict_to_tuple(exc.usage)
            refused_exc = exc

        if refused_exc is not None or refused_in_text:
            if can_fallback:
                with _print_lock:
                    print(
                        f"Chapter {index} chunk {chunk_num}/{total_chunks}: "
                        f"primary provider '{provider}' refused; falling back to "
                        f"'{fallback_provider}' ({resolved_fallback_model})."
                    )
                fallback_prompt = (
                    prompt
                    if (rescue_mode and not chunk_prompt_cache_kw)
                    else build_translation_prompt(
                        chunk_chapter,
                        chunk_context,
                        qa_feedback=[
                            feedback[0]
                            if rescue_mode
                            else feedback[0] + rescue_lyric_guidance
                        ],
                        target_lang=resolved_target,
                        **style_kw,
                    )
                )
                raw_chunk, chunk_fb_toks = _invoke_translation_model(
                    fallback_prompt,
                    thinking_level,
                    model=resolved_fallback_model,
                    provider=fallback_provider,
                    base_url=None,
                    system_instruction=sys_inst,
                    service_tier=service_tier,
                )
                used_fallback = True
            elif refused_exc is not None:
                return (
                    chunk_num,
                    "",
                    chunk_primary_toks,
                    chunk_fb_toks,
                    False,
                    refused_exc,
                )

        if chunk_num == 1:
            part = normalize_chapter_header(
                raw_chunk,
                index,
                raw_title,
                source_lang=resolved_lang,
                target_lang=resolved_target,
            )
        else:
            part = _strip_leading_chapter_header(raw_chunk)

        with _print_lock:
            print(
                f"[Chunk {chunk_num}/{total_chunks}] Chapter {index}: "
                f"chunk {chunk_num}/{total_chunks} complete.",
                flush=True,
            )
        return chunk_num, part, chunk_primary_toks, chunk_fb_toks, used_fallback, None

    chunk_results: list[
        tuple[
            int,
            str,
            tuple[int, int, int, int, int],
            tuple[int, int, int, int, int],
            bool,
            llm_client.AnthropicRefusalError | None,
        ]
    ] = []
    effective_chunk_workers = max(1, min(int(chunk_workers or 1), total_chunks))
    if effective_chunk_workers > 1:
        with ThreadPoolExecutor(max_workers=effective_chunk_workers) as chunk_pool:
            chunk_futures = [
                chunk_pool.submit(_translate_one_chunk, c_num, c_text)
                for c_num, c_text in enumerate(chunks, start=1)
            ]
            for fut in as_completed(chunk_futures):
                chunk_results.append(fut.result())
        chunk_results.sort(key=lambda item: item[0])
    else:
        for c_num, c_text in enumerate(chunks, start=1):
            chunk_results.append(_translate_one_chunk(c_num, c_text))

    for c_num, part, c_prim_toks, c_fb_toks, used_fb, c_refused_exc in chunk_results:
        primary_tokens = _add_tokens(primary_tokens, c_prim_toks)
        fallback_tokens = _add_tokens(fallback_tokens, c_fb_toks)
        if c_refused_exc is not None:
            p_in, p_out, p_thought, p_cached, p_write = primary_tokens
            raise llm_client.AnthropicRefusalError(
                str(c_refused_exc),
                usage={
                    "input": p_in,
                    "output": p_out,
                    "thought": p_thought,
                    "cached_input": p_cached,
                    "cache_write_input": p_write,
                },
                text=c_refused_exc.text,
                reason=getattr(c_refused_exc, "reason", "stop_reason='refusal'"),
            ) from c_refused_exc
        if used_fb:
            fallback_chunks.append(c_num)
        if part:
            translated_parts.append(part)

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
            "model": resolved_fallback_model,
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
    chunk_workers: int = 1,
    style_guidance: str = "",
    base_model: str | None = None,
) -> dict[str, Any]:
    """Run synchronous self-healing retries (Split Rescue / Guarded Surgery / full retry)."""
    index = int(chapter["index"])
    fallback_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    style_kw = (
        {"style_guidance": style_guidance.strip()}
        if style_guidance and style_guidance.strip()
        else {}
    )
    chunk_workers_kw = {"chunk_workers": chunk_workers} if chunk_workers > 1 else {}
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
        **({"target_lang": resolved_target} if resolved_target != "en" else {}),
        next_chapter_preview=next_preview,
        **style_kw,
    )
    sys_primary = build_system_instruction(resolved_lang, resolved_target)
    sys_surgery = build_paragraph_surgery_system_instruction(
        resolved_lang, resolved_target
    )

    primary_tokens = _unpack_tokens(initial_tokens)
    batch_tokens = _unpack_tokens(initial_tokens) if from_batch else (0, 0, 0, 0, 0)
    heal_tokens = (0, 0, 0, 0, 0)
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
        single_shot_limit = get_single_shot_char_limit(resolved_lang)
        is_mega = hanzi_count > single_shot_limit
        rescue_target = int(
            round(SPLIT_RESCUE_TARGET_HANZI * (single_shot_limit / MAX_SINGLE_SHOT_HANZI))
        )
        max_surgery_blocks = (
            SURGERY_MAX_BLOCKS_MEGA if is_mega else SURGERY_MAX_BLOCKS_NORMAL
        )
        heal_cache_kw: dict[str, Any] = (
            {"cached_book_context": cached_book_context}
            if provider in _CACHE_PREFIX_PROVIDERS and cached_book_context and cached_book_context.strip()
            else {}
        )
        qa_bible_kw: dict[str, Any] = (
            {"bible_target_lang": context["bible_target_lang"]}
            if resolved_target != "en" and context.get("bible_target_lang")
            else {}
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
                or (hanzi_count > single_shot_limit and not can_surgery_now)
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
                        target_hanzi=rescue_target,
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
                        **heal_cache_kw,
                        **chunk_workers_kw,
                        **style_kw,
                    )
                    primary_tokens = _add_tokens(primary_tokens, toks)
                    heal_tokens = _add_tokens(heal_tokens, toks)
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
                        target_lang=resolved_target,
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
                        heal_tokens = _add_tokens(heal_tokens, toks)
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
                                target_lang=resolved_target,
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
                                heal_tokens = _add_tokens(heal_tokens, toks)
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
                            target_hanzi=rescue_target,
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
                            **heal_cache_kw,
                            **chunk_workers_kw,
                            **style_kw,
                        )
                        primary_tokens = _add_tokens(primary_tokens, toks)
                        heal_tokens = _add_tokens(heal_tokens, toks)
                        fallback_meta = _merge_fallback_meta(fallback_meta, fb_delta)
                    else:
                        heal_prompt_cache_kw: dict[str, Any] = (
                            {"cached_prefix": cached_book_context.strip()}
                            if heal_cache_kw and cached_book_context
                            else {}
                        )
                        prompt = build_translation_prompt(
                            chapter,
                            context,
                            qa_feedback,
                            target_lang=resolved_target,
                            **heal_prompt_cache_kw,
                            **style_kw,
                        )
                        translation, toks = _invoke_translation_model(
                            prompt,
                            thinking_level,
                            model=heal_model,
                            provider=provider,
                            base_url=base_url,
                            system_instruction=sys_primary,
                            service_tier=service_tier,
                            **heal_cache_kw,
                        )
                        primary_tokens = _add_tokens(primary_tokens, toks)
                        heal_tokens = _add_tokens(heal_tokens, toks)
            except llm_client.AnthropicRefusalError as exc:
                ref_toks = _usage_dict_to_tuple(exc.usage)
                primary_tokens = _add_tokens(primary_tokens, ref_toks)
                heal_tokens = _add_tokens(heal_tokens, ref_toks)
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
                    **qa_bible_kw,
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

    distinct_heal = bool(
        base_model and heal_model and heal_model != base_model and any(heal_tokens)
    )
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
        **(
            {"heal_tokens": heal_tokens, "heal_model": heal_model}
            if distinct_heal
            else {}
        ),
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
    chunk_workers: int = 1,
    style_guidance: str = "",
) -> dict[str, Any]:
    """Translate a single chapter with proactive mega-chapter chunking, QA checks, and healing."""
    index = int(chapter["index"])
    raw_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    hanzi_count = _chapter_hanzi_count(chapter, source_lang=resolved_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    style_kw = (
        {"style_guidance": style_guidance.strip()}
        if style_guidance and style_guidance.strip()
        else {}
    )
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
        **({"target_lang": resolved_target} if resolved_target != "en" else {}),
        next_chapter_preview=next_preview,
        **style_kw,
    )
    sys_primary = build_system_instruction(resolved_lang, resolved_target)
    initial_fallback_meta: dict[str, Any] = {}
    single_shot_limit = get_single_shot_char_limit(resolved_lang)
    mega_target = int(
        round(MEGA_CHUNK_TARGET_HANZI * (single_shot_limit / MAX_SINGLE_SHOT_HANZI))
    )
    ch_cache_kw: dict[str, Any] = (
        {"cached_book_context": cached_book_context}
        if provider in _CACHE_PREFIX_PROVIDERS and cached_book_context and cached_book_context.strip()
        else {}
    )
    qa_bible_kw: dict[str, Any] = (
        {"bible_target_lang": context["bible_target_lang"]}
        if resolved_target != "en" and context.get("bible_target_lang")
        else {}
    )

    try:
        if hanzi_count > single_shot_limit:
            translation, initial_tokens, initial_fallback_meta = translate_chapter_chunked(
                chapter=chapter,
                context=context,
                model=model,
                thinking_level=types.ThinkingLevel.LOW,
                provider=provider,
                base_url=base_url,
                target_hanzi=mega_target,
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
                **ch_cache_kw,
                **({"chunk_workers": chunk_workers} if chunk_workers > 1 else {}),
                **style_kw,
            )
        else:
            ch_prompt_cache_kw: dict[str, Any] = (
                {"cached_prefix": cached_book_context.strip()}
                if ch_cache_kw and cached_book_context
                else {}
            )
            prompt = build_translation_prompt(
                chapter,
                context,
                qa_feedback=None,
                target_lang=resolved_target,
                **ch_prompt_cache_kw,
                **style_kw,
            )
            translation, initial_tokens = _invoke_translation_model(
                prompt,
                types.ThinkingLevel.LOW,
                model=model,
                provider=provider,
                base_url=base_url,
                system_instruction=sys_primary,
                service_tier=service_tier,
                **ch_cache_kw,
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
            **qa_bible_kw,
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
    if ch_cache_kw:
        heal_kwargs.update(ch_cache_kw)
    if next_chapter_by_index is not None:
        heal_kwargs["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        heal_kwargs["lookahead_pct"] = effective_pct
    if chunk_workers > 1:
        heal_kwargs["chunk_workers"] = chunk_workers
    if style_kw:
        heal_kwargs.update(style_kw)
    effective_heal_model = heal_model or model
    if effective_heal_model != model:
        heal_kwargs["base_model"] = model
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
        heal_model=effective_heal_model,
        paragraph_surgery=paragraph_surgery,
        provider=provider,
        base_url=base_url,
        fallback_provider=fallback_provider,
        fallback_model=fallback_model,
        initial_fallback_meta=initial_fallback_meta,
        service_tier=service_tier,
        **heal_kwargs,
    )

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
            style_guidance=str(getattr(args, "style_guidance", "") or ""),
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
    max_cost = getattr(args, "max_cost", None)
    if max_cost is not None:
        if float(max_cost) <= 0:
            print("FAIL: --max-cost must be > 0.", file=sys.stderr)
            return 1
        max_cost = float(max_cost)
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
    if args.fallback_provider:
        args.fallback_model = llm_client.resolve_model(
            args.fallback_provider, args.fallback_model
        )
    else:
        args.fallback_model = (args.fallback_model or "").strip() or MODEL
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
        args.escalation_model = llm_client.resolve_model(
            args.escalation_provider, args.escalation_model
        )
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
        if (calques_override is not None or resolved_target_lang == "en")
        else {}
    )
    lang_call_kw: dict[str, Any] = {}
    if resolved_source_lang != "zh":
        lang_call_kw["source_lang"] = resolved_source_lang
    if resolved_target_lang != "en":
        lang_call_kw["target_lang"] = resolved_target_lang
    if calques_override is not None or loaded_calques:
        lang_call_kw["calques"] = loaded_calques
    resolved_style_guidance = str(getattr(args, "style_guidance", "") or "").strip()
    if resolved_style_guidance:
        lang_call_kw["style_guidance"] = resolved_style_guidance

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
        passing_records = load_passing_checkpoint(args.out_json)
        passing_indices = set(passing_records.keys())
        try:
            results_by_index = load_all_checkpoint(args.out_json)
        except Exception:
            results_by_index = dict(passing_records)
        else:
            results_by_index.update(passing_records)
        if passing_indices:
            flagged_preserved = len(results_by_index) - len(passing_indices)
            preserved_note = (
                f" (preserving {flagged_preserved} flagged chapter(s) for retry)"
                if flagged_preserved > 0
                else ""
            )
            print(
                f"Resuming from checkpoint {args.out_json}: "
                f"skipping {len(passing_indices)} passing chapter(s){preserved_note}."
            )
        pending_chapters = [
            ch for ch in chapters if int(ch["index"]) not in passing_indices
        ]
    else:
        clear_checkpoint_journal(args.out_json)
        pending_chapters = list(chapters)

    pre_existing_records = dict(results_by_index)
    pre_existing_count = len(results_by_index)
    pre_tokens_by_index = {
        idx: dict(rec.get("tokens") or {})
        for idx, rec in results_by_index.items()
    }
    prior_estimated_cost_usd = (
        _load_prior_estimated_cost(
            args.out_json,
            provider=args.provider,
            model=args.model,
            service_tier=effective_service_tier,
        )
        if (args.repair_critical or args.resume) and pre_existing_count > 0
        else None
    )
    surgery_indices: set[int] = set()
    completed_this_run: set[int] = set()
    budget_paused = False
    is_partial_run = (args.repair_critical or args.resume) and pre_existing_count > 0

    scout_notes_by_index: dict[int, list[dict[str, Any]]] = {}
    scout_usage: dict[str, Any] = {}
    scout_per_chapter_cost: dict[int, float] = {}
    scout_total_cost_usd = 0.0
    if getattr(args, "subtext_scout", False) and pending_chapters:
        scout_ckpt_path = args.out_json.parent / "subtext_notes.json"
        scout_tier = effective_service_tier if args.scout_provider == "gemini" else "standard"
        scout_call_kw: dict[str, Any] = {
            "provider": args.scout_provider,
            "model": getattr(args, "scout_model", None),
            "base_url": getattr(args, "scout_base_url", None),
            "workers": args.workers,
            "resume": bool(args.resume),
            "service_tier": scout_tier,
            "usage_out": scout_usage,
            **(
                {"source_lang": resolved_source_lang}
                if resolved_source_lang != "zh"
                else {}
            ),
        }
        try:
            scout_notes_by_index = run_subtext_scout_pass(
                pending_chapters,
                scout_ckpt_path,
                **scout_call_kw,
            )
        except TypeError:
            scout_call_kw.pop("usage_out", None)
            scout_notes_by_index = run_subtext_scout_pass(
                pending_chapters,
                scout_ckpt_path,
                **scout_call_kw,
            )
        if isinstance(scout_usage, dict) and scout_usage.get("tokens"):
            s_prov = str(scout_usage.get("provider") or args.scout_provider)
            s_model = str(
                scout_usage.get("model")
                or llm_client.resolve_model(s_prov, getattr(args, "scout_model", None))
            )
            s_tier = str(scout_usage.get("service_tier") or scout_tier)
            for s_idx, s_toks in (scout_usage.get("per_chapter") or {}).items():
                c_usd = _compute_provider_tokens_cost(s_toks, s_prov, s_model)
                if s_prov == "gemini" and s_tier == "flex":
                    c_usd *= FLEX_DISCOUNT
                scout_per_chapter_cost[int(s_idx)] = c_usd
            if scout_per_chapter_cost:
                scout_total_cost_usd = round(sum(scout_per_chapter_cost.values()), 6)
            else:
                tot_usd = _compute_provider_tokens_cost(scout_usage["tokens"], s_prov, s_model)
                if s_prov == "gemini" and s_tier == "flex":
                    tot_usd *= FLEX_DISCOUNT
                scout_total_cost_usd = round(tot_usd, 6)

    def _attach_scout_meta(res_rec: dict[str, Any]) -> None:
        per_ch = scout_usage.get("per_chapter") if isinstance(scout_usage, dict) else None
        if not isinstance(per_ch, dict):
            return
        r_idx = int(res_rec["index"])
        ch_toks = per_ch.get(r_idx)
        if ch_toks and any(int(v) for v in ch_toks.values()):
            res_rec["scout"] = {
                "provider": str(scout_usage.get("provider") or args.scout_provider),
                "model": str(scout_usage.get("model") or ""),
                "service_tier": str(scout_usage.get("service_tier") or "standard"),
                "tokens": dict(ch_toks),
            }

    def _unattached_scout_cost(covered_indices: Iterable[int]) -> float:
        if not scout_total_cost_usd:
            return 0.0
        if not scout_per_chapter_cost:
            return scout_total_cost_usd
        attached_set = {
            int(i)
            for i in covered_indices
            if isinstance(results_by_index.get(int(i)), dict)
            and isinstance(results_by_index[int(i)].get("scout"), dict)
        }
        return round(
            sum(c for idx, c in scout_per_chapter_cost.items() if idx not in attached_set),
            6,
        )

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
            extra_cost_usd=_unattached_scout_cost(processed_indices),
        )
        return round(prior_estimated_cost_usd + float(partial["cost_usd"]), 6)

    scout_summary_meta: dict[str, Any] | None = None
    if isinstance(scout_usage, dict) and scout_usage.get("tokens") and any(
        int(v) for v in scout_usage["tokens"].values()
    ):
        scout_summary_meta = {
            "provider": str(scout_usage.get("provider") or args.scout_provider),
            "model": str(scout_usage.get("model") or ""),
            "chapters_scanned": int(scout_usage.get("chapters_scanned") or 0),
            "tokens": dict(scout_usage["tokens"]),
        }

    if max_cost is not None and scout_total_cost_usd >= max_cost:
        budget_paused = True
        print(
            f"[Budget Cap] Reached --max-cost during subtext scout "
            f"(${scout_total_cost_usd:.4f} >= ${max_cost:.2f}); pausing cleanly before Pass 2.",
            flush=True,
        )

    if pending_chapters and not budget_paused:
        book_cache_prefix = ""
        if args.provider in _CACHE_PREFIX_PROVIDERS and getattr(args, "prompt_cache", True):
            candidate_prefix = build_book_cache_prefix(
                bible, target_lang=resolved_target_lang
            )
            if len(candidate_prefix) >= MIN_BOOK_CACHE_CHARS:
                book_cache_prefix = candidate_prefix
                print(
                    f"Per-book static prompt cache active for {args.provider} "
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
            args._extra_run_cost_usd = scout_total_cost_usd
            args._scout_summary_meta = scout_summary_meta
            args._prior_estimated_cost_usd = prior_estimated_cost_usd
            args._is_partial_run = is_partial_run
            args._budget_paused = False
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
                    **cache_kw,
                    **lookahead_kw,
                )
            for ch in pending_chapters:
                rec_b = results_by_index.get(int(ch["index"]))
                if rec_b is not None and rec_b is not pre_existing_records.get(int(ch["index"])):
                    _attach_scout_meta(rec_b)
            if getattr(args, "_budget_paused", False):
                budget_paused = True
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
                                **({"base_model": args.model} if heal_model != args.model else {}),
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

            def _flush_sync_checkpoint() -> None:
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
                    budget_paused=budget_paused,
                    max_cost_usd=max_cost,
                    extra_cost_usd=_unattached_scout_cost(results_by_index.keys()),
                    scout_summary=scout_summary_meta,
                )

            with ThreadPoolExecutor(max_workers=args.workers) as executor:
                pending_iter = iter(pending_chapters)
                in_flight: set[Any] = set()
                max_in_flight = max(1, int(args.workers))
                for _ in range(max_in_flight):
                    ch = next(pending_iter, None)
                    if ch is None:
                        break
                    in_flight.add(executor.submit(_run_one_chapter, ch))

                completed_count = 0
                total_pending = len(pending_chapters)
                last_flush_ts = time.monotonic()
                dirty_since_flush = False
                try:
                    while in_flight:
                        done, in_flight = wait(in_flight, return_when=FIRST_COMPLETED)
                        for future in done:
                            res = future.result()
                            _attach_scout_meta(res)
                            res_idx = int(res["index"])
                            results_by_index[res_idx] = res
                            completed_this_run.add(res_idx)
                            append_checkpoint_journal_entry(args.out_json, res)
                            dirty_since_flush = True
                            completed_count += 1
                            now_ts = time.monotonic()
                            if (
                                completed_count % CHECKPOINT_FLUSH_CHAPTERS == 0
                                or (now_ts - last_flush_ts) >= CHECKPOINT_FLUSH_SECONDS
                            ):
                                _flush_sync_checkpoint()
                                last_flush_ts = now_ts
                                dirty_since_flush = False
                            print(
                                f"[Progress {completed_count}/{total_pending}] Chapter {res['index']}: "
                                f"{res['qa_status']} (retries={res['retries']}, "
                                f"words={res['english_word_count']}, issues={len(res['qa_issues'])})",
                                flush=True,
                            )
                            if max_cost is not None and not budget_paused:
                                current_run_summary = _compute_partial_run_summary(
                                    completed_this_run,
                                    results_by_index,
                                    surgery_indices,
                                    pre_tokens_by_index,
                                    provider=args.provider,
                                    model=args.model,
                                    service_tier=effective_service_tier,
                                    extra_cost_usd=_unattached_scout_cost(completed_this_run),
                                )
                                run_spent = float(current_run_summary["cost_usd"])
                                if run_spent >= max_cost:
                                    budget_paused = True
                            if not budget_paused:
                                nxt = next(pending_iter, None)
                                if nxt is not None:
                                    in_flight.add(executor.submit(_run_one_chapter, nxt))
                finally:
                    if dirty_since_flush:
                        _flush_sync_checkpoint()
                if budget_paused:
                    remaining_ch = sum(1 for _ in pending_iter)
                    paused_summary = _compute_partial_run_summary(
                        completed_this_run,
                        results_by_index,
                        surgery_indices,
                        pre_tokens_by_index,
                        provider=args.provider,
                        model=args.model,
                        service_tier=effective_service_tier,
                        extra_cost_usd=_unattached_scout_cost(completed_this_run),
                    )
                    print(
                        f"[Budget Cap] Reached --max-cost (${float(paused_summary['cost_usd']):.4f} >= ${max_cost:.2f}); "
                        f"paused cleanly with {remaining_ch} chapter(s) remaining. Resume anytime to continue.",
                        flush=True,
                    )

    if getattr(args, "literary_escalation", False) and pending_chapters and not budget_paused:
        pending_by_idx = {int(ch["index"]): ch for ch in pending_chapters}
        escalation_candidates: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
        for idx, ch in pending_by_idx.items():
            rec = results_by_index.get(idx)
            if rec and "escalation" not in rec:
                escalation_candidates.append((idx, ch, rec))
        escalated_this_run: set[int] = set()
        esc_base_url = (
            args.base_url if args.escalation_provider == args.provider else None
        )

        def _escalation_run_spend_usd() -> float:
            proc_indices: set[int] = (
                set(completed_this_run)
                if completed_this_run
                else {
                    int(ch["index"])
                    for ch in pending_chapters
                    if int(ch["index"]) in results_by_index
                    and results_by_index[int(ch["index"])]
                    is not pre_existing_records.get(int(ch["index"]))
                }
            )
            proc_indices.update(escalated_this_run)
            summary = _compute_partial_run_summary(
                proc_indices,
                results_by_index,
                surgery_indices,
                pre_tokens_by_index,
                provider=args.provider,
                model=args.model,
                service_tier=effective_service_tier,
                extra_cost_usd=_unattached_scout_cost(proc_indices),
            )
            return float(summary["cost_usd"])

        def _run_escalation_item(
            item: tuple[int, dict[str, Any], dict[str, Any]],
        ) -> tuple[int, str, list[str], int, float, dict[str, Any] | None]:
            idx, ch, rec = item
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
                base_url=esc_base_url,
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
            return idx, esc_tr, esc_issues, esc_words, esc_ratio, esc_meta

        def _apply_escalation_result(
            res_tuple: tuple[int, str, list[str], int, float, dict[str, Any] | None],
        ) -> None:
            idx, esc_tr, esc_issues, esc_words, esc_ratio, esc_meta = res_tuple
            rec = results_by_index.get(idx)
            if rec is not None and esc_meta is not None:
                rec["escalation"] = esc_meta
                escalated_this_run.add(idx)
                if esc_meta.get("accepted"):
                    rec["translation"] = esc_tr
                    rec["qa_issues"] = esc_issues
                    rec["english_word_count"] = esc_words
                    rec["completeness_ratio"] = esc_ratio
                    if not esc_issues and rec.get("qa_status") == "flagged":
                        rec["qa_status"] = "auto_healed"

        if max_cost is not None and _escalation_run_spend_usd() >= max_cost:
            budget_paused = True
            print(
                f"[Budget Cap] Reached --max-cost before literary escalation "
                f"(${_escalation_run_spend_usd():.4f} >= ${max_cost:.2f}); pausing cleanly.",
                flush=True,
            )
        elif len(escalation_candidates) > 1 and args.workers > 1:
            with ThreadPoolExecutor(
                max_workers=min(args.workers, len(escalation_candidates))
            ) as esc_pool:
                esc_iter = iter(escalation_candidates)
                esc_in_flight: set[Any] = set()
                esc_max = min(args.workers, len(escalation_candidates))
                for _ in range(esc_max):
                    nxt_item = next(esc_iter, None)
                    if nxt_item is None:
                        break
                    esc_in_flight.add(esc_pool.submit(_run_escalation_item, nxt_item))
                while esc_in_flight:
                    done_esc, esc_in_flight = wait(
                        esc_in_flight, return_when=FIRST_COMPLETED
                    )
                    for fut in done_esc:
                        _apply_escalation_result(fut.result())
                        if max_cost is not None and not budget_paused:
                            spent_now = _escalation_run_spend_usd()
                            if spent_now >= max_cost:
                                budget_paused = True
                                print(
                                    f"[Budget Cap] Reached --max-cost during literary escalation "
                                    f"(${spent_now:.4f} >= ${max_cost:.2f}); pausing cleanly.",
                                    flush=True,
                                )
                        if not budget_paused:
                            nxt_item = next(esc_iter, None)
                            if nxt_item is not None:
                                esc_in_flight.add(
                                    esc_pool.submit(_run_escalation_item, nxt_item)
                                )
        else:
            for item in escalation_candidates:
                if max_cost is not None:
                    spent_now = _escalation_run_spend_usd()
                    if spent_now >= max_cost:
                        budget_paused = True
                        print(
                            f"[Budget Cap] Reached --max-cost during literary escalation "
                            f"(${spent_now:.4f} >= ${max_cost:.2f}); pausing cleanly.",
                            flush=True,
                        )
                        break
                _apply_escalation_result(_run_escalation_item(item))
                if max_cost is not None and not budget_paused:
                    spent_now = _escalation_run_spend_usd()
                    if spent_now >= max_cost:
                        budget_paused = True
                        print(
                            f"[Budget Cap] Reached --max-cost during literary escalation "
                            f"(${spent_now:.4f} >= ${max_cost:.2f}); pausing cleanly.",
                            flush=True,
                        )
                        break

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

    final_processed_list: list[int] = (
        list(completed_this_run)
        if completed_this_run
        else [
            int(ch["index"])
            for ch in pending_chapters
            if int(ch["index"]) in results_by_index
            and results_by_index[int(ch["index"])]
            is not pre_existing_records.get(int(ch["index"]))
        ]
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
        estimated_cost_usd=_effective_book_cost(final_processed_list),
        budget_paused=budget_paused,
        max_cost_usd=max_cost,
        extra_cost_usd=_unattached_scout_cost(results_by_index.keys()),
        scout_summary=scout_summary_meta,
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
            final_processed_list,
            results_by_index,
            surgery_indices,
            pre_tokens_by_index,
            provider=args.provider,
            model=args.model,
            service_tier=effective_service_tier,
            extra_cost_usd=_unattached_scout_cost(final_processed_list),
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
            f"This run: {len(final_processed_list) if budget_paused else len(pending_chapters)} chapter(s) processed "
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
        if budget_paused:
            print(
                f"Skipped EPUB export ({args.out_epub}) because run paused at --max-cost; "
                "resume to finish remaining chapters and export the complete EPUB."
            )
        else:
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
    main()
