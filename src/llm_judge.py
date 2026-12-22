"""Optional LLM-as-a-Judge Literary Critic Pass for chapter translation QA scoring."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import llm_client  # noqa: E402
import qa_utils  # noqa: E402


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


def _heuristic_fallback_judge(
    source_text: str,
    translation: str,
    *,
    source_lang: str = "zh",
    target_lang: str = "en",
) -> dict[str, Any]:
    """Deterministic zero-cost literary rubric check when offline or no LLM provider is configured."""
    leaked = qa_utils.find_untranslated_source_chars(translation, source_lang=source_lang)
    filler_hits = qa_utils.count_filler_hits(translation) if hasattr(qa_utils, "count_filler_hits") else {}
    filler_total = sum(filler_hits.values()) if isinstance(filler_hits, dict) else 0
    dup_paras = qa_utils.find_duplicate_paragraphs(translation)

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
        suggestions.append(
            {
                "paragraph_index": 1,
                "category": "natural_flow",
                "excerpt": ", ".join(f"{k} (x{v})" for k, v in list(filler_hits.items())[:4]),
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
    if isinstance(bible, dict):
        for c in (bible.get("characters") or [])[:25]:
            if not isinstance(c, dict):
                continue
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
        from google.genai import types

        gclient = genai.Client()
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
        usage = llm_client.extract_gemini_usage(resp)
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
    }
