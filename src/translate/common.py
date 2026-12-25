"""Shared constants, locks, token math, and client helpers for translation."""

import re
import sys
import threading
from pathlib import Path
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import lang_profiles
import qa_utils

MODEL = "gemini-3.8-flash"
COMPLETENESS_MIN_RATIO = qa_utils.COMPLETENESS_MIN_RATIO
COMPLETENESS_SHORT_MIN_RATIO = qa_utils.COMPLETENESS_SHORT_MIN_RATIO
COMPLETENESS_SEVERE_RATIO = qa_utils.COMPLETENESS_SEVERE_RATIO
MAX_SINGLE_SHOT_HANZI = 4500
SINGLE_SHOT_CHAR_LIMITS: dict[str, int] = {
    "zh": MAX_SINGLE_SHOT_HANZI,
    "ja": 7500,
    "ko": 8500,
}
NON_CJK_SINGLE_SHOT_CHAR_LIMIT = 16000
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
DEFAULT_CALQUES_PATH = Path(__file__).resolve().parent.parent.parent / "calques.json"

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

SCOUT_PROVIDERS = ("local", "deepseek", "gemini", "anthropic", "openrouter", "openai")
ESCALATION_PROVIDERS = ("anthropic", "gemini", "deepseek", "local", "openrouter", "openai")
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

_thread_local = threading.local()
_print_lock = threading.Lock()
_checkpoint_lock = threading.Lock()


def resolve_facade_attr(facade: Any, name: str, fallback: Any) -> Any:
    """Look up an attribute on the 03_translate facade so monkeypatches apply cleanly."""
    if facade is None:
        return fallback
    return getattr(facade, name, fallback)


def call_with_optional_facade(fn: Any, facade: Any, *args: Any, **kwargs: Any) -> Any:
    """Invoke fn passing _facade only when fn belongs to the translate package."""
    if facade is not None and getattr(fn, "__module__", "").startswith(("translate.", "src.translate.")):
        kwargs["_facade"] = facade
    return fn(*args, **kwargs)


_split_paragraphs = qa_utils.split_paragraphs

def _get_thread_client(service_tier: str = "standard", *, _facade: Any = None) -> genai.Client:
    """Return a thread-local google-genai Client instance (with extended timeout for Flex)."""
    _tl = resolve_facade_attr(_facade, "_thread_local", _thread_local)
    _genai = resolve_facade_attr(_facade, "genai", genai)
    _types = resolve_facade_attr(_facade, "types", types)
    _flex_timeout = resolve_facade_attr(_facade, "FLEX_HTTP_TIMEOUT_MS", FLEX_HTTP_TIMEOUT_MS)
    if service_tier == "flex":
        tiered: dict[str, _genai.Client] = getattr(_tl, "tiered_clients", {})
        client = tiered.get("flex")
        if client is None:
            client = _genai.Client(
                http_options=_types.HttpOptions(timeout=_flex_timeout)
            )
            tiered["flex"] = client
            _tl.tiered_clients = tiered
        return client

    client = getattr(_tl, "client", None)
    if client is None:
        client = _genai.Client()
        _tl.client = client
    return client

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

def _normalize_translation(raw_text: str) -> str:
    """Normalize line endings and strip accidental outer code fences."""
    return qa_utils.normalize_raw_text(raw_text)

def get_single_shot_char_limit(source_lang: str = "zh") -> int:
    """Return language-aware single-shot source char threshold before chunking."""
    norm = lang_profiles.normalize_source_lang(source_lang)
    if norm in ("auto", "zh"):
        return SINGLE_SHOT_CHAR_LIMITS["zh"]
    return SINGLE_SHOT_CHAR_LIMITS.get(norm, NON_CJK_SINGLE_SHOT_CHAR_LIMIT)


def _is_retryable_api_error(exc: Exception) -> bool:
    """Return True for transient 429/500/502/503/504 or network/timeout errors."""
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

def _chapter_hanzi_count(
    chapter: dict[str, Any], source_lang: str = "auto"
) -> int:
    """Return cached or computed source character count for a raw chapter dict."""
    cached = chapter.get("source_char_count") or chapter.get("hanzi_count")
    if cached:
        return int(cached)
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    return lang_profiles.count_source_chars(str(chapter.get("text", "")), resolved_lang)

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
    heal_tokens: tuple[int, ...] = (0, 0, 0, 0, 0),
    heal_model: str | None = None,
    batch_cache_ttl: str | None = None,
    _facade: Any = None,
) -> dict[str, Any]:
    """Build the standardized per-chapter JSON payload and log status."""
    _lock = resolve_facade_attr(_facade, "_print_lock", _print_lock)
    index = int(chapter["index"])
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    final_issues = best_attempt["issues"]
    if not final_issues:
        qa_status = "passed_first_try" if retries_used == 0 else "auto_healed"
    else:
        qa_status = "flagged"

    with _lock:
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
        if batch_cache_ttl and str(batch_cache_ttl).strip().lower() == "1h":
            result["batch_cache_ttl"] = "1h"
    h_in, h_out, h_thought, h_cached, h_cache_write = _unpack_tokens(heal_tokens)
    if heal_model and any((h_in, h_out, h_thought, h_cached, h_cache_write)):
        heal_payload: dict[str, int] = {
            "input": h_in,
            "output": h_out,
            "thought": h_thought,
        }
        if h_cached:
            heal_payload["cached_input"] = h_cached
        if h_cache_write:
            heal_payload["cache_write_input"] = h_cache_write
        result["heal_model"] = str(heal_model)
        result["heal_tokens"] = heal_payload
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
