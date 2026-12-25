"""Optional LLM-as-a-Judge Literary Critic Pass for chapter translation QA scoring."""

from __future__ import annotations

import random
import re
import sys
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import lang_profiles  # noqa: E402
import llm_client  # noqa: E402
import qa_utils  # noqa: E402

MAX_GEMINI_BACKOFF_ATTEMPTS = llm_client.MAX_API_BACKOFF_ATTEMPTS


class JudgeSuggestion(BaseModel):
    paragraph_index: int = Field(default=1, ge=0)
    category: str = Field(default="natural_flow")
    excerpt: str = Field(default="")
    issue: str = Field(default="")
    suggested_rewrite: str = Field(default="")


class LiteraryJudgeReport(BaseModel):
    voice_distinction: int = Field(ge=1, le=5)
    pronoun_accuracy: int = Field(ge=1, le=5)
    subtext_fidelity: int = Field(ge=1, le=5)
    natural_flow: int = Field(ge=1, le=5)
    overall_score: float = Field(ge=1.0, le=5.0)
    summary: str = Field(default="")
    suggestions: list[JudgeSuggestion] = Field(default_factory=list)


_JUDGE_SYSTEM_PROMPT = (
    "You are an expert literary fiction editor evaluating a translated novel chapter against its original source text. "
    "Grade strictly on four 1-5 axes:\n"
    "1. voice_distinction: Do characters sound distinct and true to their Story Bible speech styles?\n"
    "2. pronoun_accuracy: Are character genders, pronouns, and speaker attributions consistent throughout?\n"
    "3. subtext_fidelity: Are idioms, humor, emotional beats, and plot details faithfully preserved without omissions?\n"
    "4. natural_flow: Does the prose read like published native fiction without clunky translationese or repetitive fillers?\n"
    "Provide up to 6 concise, high-value paragraph-level suggestions with concrete rewrites."
)


def _is_retryable_gemini_error(exc: Exception, api_error_cls: type[Exception] | None = None) -> bool:
    """Return True for transient 429/5xx or network/timeout Gemini errors."""
    retry_codes = (429, 500, 502, 503, 504)
    if api_error_cls is not None and isinstance(exc, api_error_cls):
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


def _term_in_text(term: str, text: str) -> bool:
    """Match term in text using word boundaries for ASCII strings and substring otherwise."""
    if not term or not text:
        return False
    if term.isascii():
        return bool(
            re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.IGNORECASE)
        )
    return term in text


def _select_chapter_characters(
    bible: dict[str, Any] | None,
    source_text: str,
    translation: str,
    *,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Select chapter-matched characters (by en/zh/aliases) first, then top up to `limit`."""
    if not isinstance(bible, dict):
        return []
    src = source_text or ""
    trans = translation or ""
    matched: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    for c in bible.get("characters") or []:
        if not isinstance(c, dict):
            continue
        en = str(c.get("en") or "").strip()
        if not en:
            continue
        zh = str(c.get("zh") or "").strip()
        aliases = [str(a).strip() for a in (c.get("aliases") or []) if str(a).strip()]
        is_hit = (
            _term_in_text(en, trans)
            or _term_in_text(en, src)
            or (bool(zh) and (_term_in_text(zh, src) or _term_in_text(zh, trans)))
            or any(_term_in_text(a, src) or _term_in_text(a, trans) for a in aliases)
        )
        if is_hit:
            matched.append(c)
        else:
            unmatched.append(c)
    return (matched + unmatched)[:limit]


def _estimate_judge_cost_usd(
    provider: str,
    model: str,
    usage: dict[str, int] | None,
) -> float:
    """Estimate USD cost for an LLM judge call from provider, model, and normalized usage."""
    if not usage or provider in ("local", "heuristic", "offline", "none"):
        return 0.0
    t_in = max(0, int(usage.get("input", 0) or 0))
    t_out = max(0, int(usage.get("output", 0) or 0))
    t_thought = max(0, int(usage.get("thought", 0) or 0))
    t_cached = min(t_in, max(0, int(usage.get("cached_input", 0) or 0)))
    t_uncached = max(0, t_in - t_cached)
    if provider == "deepseek":
        return round(
            (t_uncached / 1_000_000.0) * llm_client.DEEPSEEK_INPUT_COST_PER_M
            + (t_cached / 1_000_000.0) * llm_client.DEEPSEEK_CACHED_INPUT_COST_PER_M
            + (t_out / 1_000_000.0) * llm_client.DEEPSEEK_OUTPUT_COST_PER_M,
            6,
        )
    if provider == "anthropic":
        rates = llm_client.get_anthropic_pricing(model)
        t_write = min(
            max(0, t_in - t_cached),
            max(0, int(usage.get("cache_write_input", 0) or 0)),
        )
        a_uncached = max(0, t_in - t_cached - t_write)
        return round(
            (a_uncached / 1_000_000.0) * rates["input"]
            + (t_write / 1_000_000.0) * rates["cache_write"]
            + (t_cached / 1_000_000.0) * rates["cache_read"]
            + (t_out / 1_000_000.0) * rates["output"],
            6,
        )
    if provider == "openai":
        return round(float(llm_client.estimate_openai_cost(model, usage)), 6)
    if provider == "openrouter":
        return round(float(llm_client.estimate_openrouter_cost(model, usage)), 6)
    if provider == "gemini":
        g_in, g_out = llm_client.get_gemini_pricing(model)
        cached_mult = float(getattr(llm_client, "GEMINI_CACHED_INPUT_MULTIPLIER", 0.25))
        return round(
            (t_uncached / 1_000_000.0) * g_in
            + (t_cached / 1_000_000.0) * (g_in * cached_mult)
            + ((t_out + t_thought) / 1_000_000.0) * g_out,
            6,
        )
    return 0.0


def _heuristic_fallback_judge(
    source_text: str,
    translation: str,
    *,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> dict[str, Any]:
    """Deterministic zero-cost literary rubric check when offline or no LLM provider is configured."""
    src_norm = lang_profiles.normalize_source_lang(source_lang)
    tgt_norm = lang_profiles.normalize_target_lang(target_lang)
    if src_norm == tgt_norm:
        leaked: list[str] = []
    else:
        leaked = qa_utils.find_untranslated_source_chars(
            translation, source_lang=src_norm
        )
    filler_hits = (
        qa_utils.count_translationese_fillers(translation)
        if tgt_norm == "en"
        else {}
    )
    filler_total = sum(filler_hits.values()) if isinstance(filler_hits, dict) else 0
    dup_paras = qa_utils.find_duplicate_paragraphs(translation, target_lang=tgt_norm)

    flow_score = 5
    if filler_total >= 8:
        flow_score = 3
    elif filler_total >= 4:
        flow_score = 4

    fidelity_score = 5
    if leaked:
        fidelity_score = max(2, 5 - min(3, len(leaked)))
    if dup_paras:
        fidelity_score = min(fidelity_score, 3)

    suggestions: list[dict[str, Any]] = []
    if leaked:
        suggestions.append(
            {
                "paragraph_index": 1,
                "category": "subtext_fidelity",
                "excerpt": "".join(leaked[:10]),
                "issue": f"Found {len(leaked)} untranslated source character(s).",
                "suggested_rewrite": "Replace leaked source characters with natural target phrasing.",
            }
        )
    if filler_total >= 4:
        nonzero_fillers = sorted(
            ((k, v) for k, v in filler_hits.items() if v > 0),
            key=lambda kv: (-kv[1], kv[0]),
        )
        suggestions.append(
            {
                "paragraph_index": 1,
                "category": "natural_flow",
                "excerpt": ", ".join(f"{k} (x{v})" for k, v in nonzero_fillers[:4]),
                "issue": "Elevated translationese filler density detected.",
                "suggested_rewrite": "Trim repetitive hedges ('after all', 'couldn't help', 'it seemed') where context already carries the beat.",
            }
        )

    voice = 4
    pronouns = 4
    overall = round((voice + pronouns + fidelity_score + flow_score) / 4.0, 2)
    return {
        "mode": "heuristic",
        "scores": {
            "voice_distinction": voice,
            "pronoun_accuracy": pronouns,
            "subtext_fidelity": fidelity_score,
            "natural_flow": flow_score,
        },
        "overall": overall,
        "summary": "Offline heuristic literary rubric completed (connect an AI provider for deep LLM-as-a-Judge prose critique).",
        "suggestions": suggestions,
        "usage": {"input": 0, "output": 0, "thought": 0, "cached_input": 0},
        "estimated_cost_usd": 0.0,
    }


def judge_chapter_translation(
    source_text: str,
    translation: str,
    *,
    bible: dict[str, Any] | None = None,
    provider: str = "heuristic",
    model: str | None = None,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> dict[str, Any]:
    """Evaluate a translated chapter with LLM-as-a-Judge (or deterministic heuristic fallback)."""
    prov = (provider or "heuristic").strip().lower()
    if prov in ("heuristic", "offline", "none") or llm_client.validate_provider_env(prov) is not None:
        return _heuristic_fallback_judge(
            source_text,
            translation,
            source_lang=source_lang,
            target_lang=target_lang,
        )

    char_lines: list[str] = []
    for c in _select_chapter_characters(bible, source_text, translation, limit=25):
        en = str(c.get("en") or "").strip()
        gender = str(c.get("gender") or "unknown").strip()
        style = str(c.get("speech_style") or "").strip()
        if en:
            char_lines.append(f"- {en} ({gender}): {style or 'standard'}")

    bible_block = "\n".join(char_lines) if char_lines else "(No Story Bible character profiles provided.)"
    user_prompt = (
        f"Source Language: {source_lang} | Target Language: {target_lang}\n\n"
        f"### Story Bible Character Voices\n{bible_block}\n\n"
        f"### Original Chapter (truncated to 12,000 chars)\n{(source_text or '')[:12000]}\n\n"
        f"### Translated Chapter (truncated to 16,000 chars)\n{(translation or '')[:16000]}"
    )

    resolved_model = llm_client.resolve_model(prov, model)
    usage: dict[str, int] = {"input": 0, "output": 0, "thought": 0, "cached_input": 0}

    if prov == "anthropic":
        client = llm_client.get_anthropic_client()
        report, usage = llm_client.call_anthropic_json(
            client,
            model=resolved_model,
            system_instruction=_JUDGE_SYSTEM_PROMPT,
            prompt=user_prompt,
            schema_cls=LiteraryJudgeReport,
            max_tokens=4096,
            thinking_level="LOW",
        )
    elif prov in ("deepseek", "openrouter", "openai", "local"):
        client = llm_client.get_openai_client(prov)
        report, usage = llm_client.call_openai_json(
            client,
            provider=prov,
            model=resolved_model,
            system_instruction=_JUDGE_SYSTEM_PROMPT,
            prompt=user_prompt,
            schema_cls=LiteraryJudgeReport,
            enable_thinking=False,
            temperature=0.1,
        )
    elif prov == "gemini":
        from google import genai
        from google.genai import errors as genai_errors
        from google.genai import types

        gclient = genai.Client()
        resp = None
        for attempt in range(MAX_GEMINI_BACKOFF_ATTEMPTS + 1):
            llm_client.wait_for_provider_cooldown("gemini")
            try:
                resp = gclient.models.generate_content(
                    model=resolved_model,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=_JUDGE_SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_schema=LiteraryJudgeReport,
                        temperature=0.1,
                    ),
                )
                break
            except Exception as exc:
                if attempt >= MAX_GEMINI_BACKOFF_ATTEMPTS or not _is_retryable_gemini_error(
                    exc, genai_errors.APIError
                ):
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
        if resp is None:
            raise RuntimeError("Exhausted Gemini API backoff attempts.")
        usage = llm_client.extract_gemini_usage(resp)
        parsed = getattr(resp, "parsed", None)
        if isinstance(parsed, LiteraryJudgeReport):
            report = parsed
        else:
            raw_text = llm_client.strip_thinking_and_fences(getattr(resp, "text", "") or "")
            report = LiteraryJudgeReport.model_validate_json(raw_text)
    else:
        return _heuristic_fallback_judge(
            source_text,
            translation,
            source_lang=source_lang,
            target_lang=target_lang,
        )

    return {
        "mode": "llm",
        "provider": prov,
        "model": resolved_model,
        "scores": {
            "voice_distinction": report.voice_distinction,
            "pronoun_accuracy": report.pronoun_accuracy,
            "subtext_fidelity": report.subtext_fidelity,
            "natural_flow": report.natural_flow,
        },
        "overall": round(float(report.overall_score), 2),
        "summary": report.summary,
        "suggestions": [s.model_dump() for s in report.suggestions],
        "usage": usage,
        "estimated_cost_usd": _estimate_judge_cost_usd(prov, resolved_model, usage),
    }
