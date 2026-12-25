"""Subtext Scout (Pass 1.5), Literary Escalation (Pass 2.5), and TL footnote helpers."""

import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from google.genai import types
from pydantic import BaseModel, Field

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import lang_profiles
import llm_client
import qa_utils

from .checkpoints import load_subtext_notes_checkpoint, save_subtext_notes_checkpoint
from .common import (
    COLLOQUIAL_END_PARTICLES,
    COLLOQUIAL_PROSE_MARKERS,
    HANZI_RE,
    INLINE_TL_NOTE_RE,
    LITERARY_CLAUSE_SPLIT_RE,
    MAX_API_BACKOFF_ATTEMPTS,
    NARRATIVE_PARTICLES,
    OPERA_LYRIC_CUE_RE,
    POETRY_CUE_RE,
    _add_tokens,
    _chapter_hanzi_count,
    _critical_issue_count,
    _get_thread_client,
    _is_retryable_api_error,
    _print_lock,
    _resolve_chapter_source_lang,
    _split_paragraphs,
    _unpack_tokens,
    _usage_dict_to_tuple,
    call_with_optional_facade,
    detect_meta_chatter,
    detect_refusal,
    resolve_facade_attr,
    sanitize_chapter_markdown,
)
from .prompts import (
    build_literary_escalation_system_instruction,
    build_subtext_scout_system_instruction,
)
from .surgery import splice_repaired_paragraphs


def _facade_required_invoke(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("_invoke_translation_model requires _facade")


def _facade_required_run_qa(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("run_qa_checks requires _facade")

class SubtextNote(BaseModel):
    term_zh: str
    explanation: str
    suggested_en: str
    needs_tl_note: bool = False
    tl_note: str = ""

class ChapterSubtextReport(BaseModel):
    notes: list[SubtextNote] = Field(default_factory=list)

def scout_chapter_subtext(
    chapter: dict[str, Any],
    *,
    provider: str = "local",
    model: str | None = None,
    base_url: str | None = None,
    service_tier: str = "standard",
    source_lang: str = "auto",
    _facade: Any = None,
) -> tuple[list[dict[str, Any]], tuple[int, int, int, int, int]]:
    """Scan one raw novel chapter for puns, ACG memes, double-meaning names, and allusions."""
    _client_fn = resolve_facade_attr(_facade, "_get_thread_client", _get_thread_client)
    _llm = resolve_facade_attr(_facade, "llm_client", llm_client)
    _time = resolve_facade_attr(_facade, "time", time)
    _build_sys = resolve_facade_attr(_facade, "build_subtext_scout_system_instruction", build_subtext_scout_system_instruction)
    _retryable_fn = resolve_facade_attr(_facade, "_is_retryable_api_error", _is_retryable_api_error)
    resolved_model = _llm.resolve_model(provider, model)
    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    scout_sys_inst = _build_sys(resolved_lang)
    prompt = (
        f"Chapter Index: {chapter['index']}\n"
        f"Chapter Title: {chapter.get('title', '')}\n\n"
        f"{chapter.get('text', '')}"
    )
    if provider == "anthropic":
        ant_client = _llm.get_anthropic_client(base_url=base_url)
        report, usage = _llm.call_anthropic_json(
            ant_client,
            model=resolved_model,
            system_instruction=scout_sys_inst,
            prompt=prompt,
            schema_cls=ChapterSubtextReport,
            thinking_level="LOW",
        )
        toks = _usage_dict_to_tuple(usage)
    elif provider == "gemini":
        client = _client_fn(service_tier)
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
            _llm.wait_for_provider_cooldown("gemini")
            try:
                response = client.models.generate_content(
                    model=resolved_model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
                break
            except Exception as exc:
                if attempt >= MAX_API_BACKOFF_ATTEMPTS or not _retryable_fn(exc):
                    raise
                delay = min(30.0, (2 ** attempt) + random.uniform(0.0, 1.0))
                retry_after = _llm._extract_retry_after_seconds(exc)
                if retry_after is not None:
                    delay = max(delay, retry_after)
                if _llm._is_rate_limit_exception(exc) or getattr(exc, "code", None) == 429:
                    _llm.note_provider_rate_limit("gemini", delay)
                _time.sleep(delay)
        if response is None:
            raise RuntimeError("Subtext scout failed to receive Gemini response.")
        if isinstance(response.parsed, ChapterSubtextReport):
            report = response.parsed
        elif response.text:
            report = ChapterSubtextReport.model_validate_json(response.text)
        else:
            report = ChapterSubtextReport(notes=[])
        usage = _llm.extract_gemini_usage(response)
        toks = _usage_dict_to_tuple(usage)
    else:
        oai_client = _llm.get_openai_client(provider, base_url=base_url)
        report, usage = _llm.call_openai_json(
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

def _tuple_to_tokens_dict(toks: tuple[int, ...]) -> dict[str, int]:
    """Convert a 3/4/5 token tuple to a compact dict omitting zero cache fields."""
    u_in, u_out, u_thought, u_cached, u_write = _unpack_tokens(toks)
    out: dict[str, int] = {
        "input": u_in,
        "output": u_out,
        "thought": u_thought,
    }
    if u_cached:
        out["cached_input"] = u_cached
    if u_write:
        out["cache_write_input"] = u_write
    return out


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
    usage_out: dict[str, Any] | None = None,
    return_usage: bool = False,
    _facade: Any = None,
) -> Any:
    """Run lightweight pre-Pass-2 subtext scout with checkpoint resume and token accumulation."""
    def _scout_wrapped(*a: Any, **kw: Any) -> Any:
        return call_with_optional_facade(_scout_fn, _facade, *a, **kw)
    _scout_fn = resolve_facade_attr(_facade, "scout_chapter_subtext", scout_chapter_subtext)
    _load_cp = resolve_facade_attr(_facade, "load_subtext_notes_checkpoint", load_subtext_notes_checkpoint)
    _save_cp = resolve_facade_attr(_facade, "save_subtext_notes_checkpoint", save_subtext_notes_checkpoint)
    _lock = resolve_facade_attr(_facade, "_print_lock", _print_lock)
    notes_by_index = _load_cp(checkpoint_path) if resume else {}
    pending = [ch for ch in chapters if int(ch["index"]) not in notes_by_index]
    resolved_model = llm_client.resolve_model(provider, model)
    total_toks: tuple[int, int, int, int, int] = (0, 0, 0, 0, 0)
    per_chapter_tokens: dict[int, dict[str, int]] = {}
    if not pending:
        usage_summary: dict[str, Any] = {
            "provider": provider,
            "model": resolved_model,
            "service_tier": service_tier if provider == "gemini" else "standard",
            "chapters_scanned": 0,
            "tokens": _tuple_to_tokens_dict(total_toks),
            "per_chapter": per_chapter_tokens,
        }
        if usage_out is not None:
            usage_out.clear()
            usage_out.update(usage_summary)
        return (notes_by_index, usage_summary) if return_usage else notes_by_index

    print(
        f"[Subtext Scout] Scanning {len(pending)} chapter(s) "
        f"[provider={provider}, model={resolved_model}]..."
    )
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(pending)))) as executor:
        future_map = {
            executor.submit(
                _scout_wrapped,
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
            ch_notes, ch_toks = future.result()
            total_toks = _add_tokens(total_toks, ch_toks)
            per_chapter_tokens[ch_idx] = _tuple_to_tokens_dict(ch_toks)
            notes_by_index[ch_idx] = ch_notes
            call_with_optional_facade(_save_cp, _facade, notes_by_index, checkpoint_path)

    usage_summary = {
        "provider": provider,
        "model": resolved_model,
        "service_tier": service_tier if provider == "gemini" else "standard",
        "chapters_scanned": len(pending),
        "tokens": _tuple_to_tokens_dict(total_toks),
        "per_chapter": per_chapter_tokens,
    }
    if usage_out is not None:
        usage_out.clear()
        usage_out.update(usage_summary)
    return (notes_by_index, usage_summary) if return_usage else notes_by_index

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
    source_lang: str = "zh",
    target_lang: str = "en",
) -> str:
    """Format a surgical transcreation prompt for high-craft paragraphs."""
    src_profile = lang_profiles.get_language_profile(source_lang)
    tgt_profile = lang_profiles.get_target_language_profile(target_lang)
    src_name = src_profile.name
    tgt_name = tgt_profile.name

    sections: list[str] = [
        f"Chapter Index: {chapter['index']}",
        f"Goal: Preserve meter, rhythm, wordplay, and emotional punch in natural {tgt_name} while respecting all locked names.",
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
        sections.append(f"=== {src_name.upper()} SOURCE PASSAGES ===")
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

    if src_profile.code == tgt_profile.code:
        tail_rule = f"Keep every locked term intact in natural {tgt_name}."
    else:
        tail_rule = f"Keep every locked term intact and leave zero {src_name} characters."
    sections.append(
        "Return ONLY the transcreated paragraphs using the exact `[PARAGRAPH N]` header before each block. "
        + tail_rule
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
    escalation_model: str | None = None,
    base_url: str | None = None,
    scout_notes: list[dict[str, Any]] | None = None,
    service_tier: str = "standard",
    source_lang: str = "auto",
    target_lang: str = "en",
    _facade: Any = None,
) -> tuple[str, list[str], int, float, dict[str, Any] | None]:
    """Surgically transcreate high-craft paragraphs and revert cleanly if QA degrades."""
    _build_sys = resolve_facade_attr(_facade, "build_literary_escalation_system_instruction", build_literary_escalation_system_instruction)
    _invoke_fn = resolve_facade_attr(_facade, "_invoke_translation_model", _facade_required_invoke)
    _run_qa = resolve_facade_attr(_facade, "run_qa_checks", _facade_required_run_qa)
    _splice_fn = resolve_facade_attr(_facade, "splice_repaired_paragraphs", splice_repaired_paragraphs)
    resolved_esc_model = llm_client.resolve_model(escalation_provider, escalation_model)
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

    base_min_ratio = lang_profiles.get_completeness_min_ratio(
        resolved_lang, resolved_target
    )
    if (
        not base_translation.strip()
        or base_ratio < base_min_ratio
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
        source_lang=resolved_lang,
        target_lang=resolved_target,
    )
    esc_tier = service_tier if escalation_provider == "gemini" else "standard"
    esc_tokens = (0, 0, 0, 0, 0)
    esc_sys_inst = _build_sys(
        resolved_lang, resolved_target
    )
    try:
        raw_esc, esc_tokens = _invoke_fn(
            prompt,
            types.ThinkingLevel.MEDIUM,
            model=resolved_esc_model,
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
        "model": resolved_esc_model,
        "paragraphs": target_indices,
        "accepted": False,
        "tokens": tok_dict,
    }

    spliced = _splice_fn(blocks, target_indices, raw_esc) if raw_esc else None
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
    bible_target_kw = (
        {"bible_target_lang": context["bible_target_lang"]}
        if resolved_target != "en" and context.get("bible_target_lang")
        else {}
    )
    cand_issues, cand_words, cand_ratio = _run_qa(
        sanitized,
        hanzi_count,
        context["required_glossary"],
        raw_text=raw_text,
        raw_title=raw_title,
        source_lang=resolved_lang,
        target_lang=resolved_target,
        **bible_target_kw,
    )
    cand_rank = (_critical_issue_count(cand_issues), len(cand_issues))
    base_rank = (_critical_issue_count(base_issues), len(base_issues))
    if cand_rank > base_rank:
        return base_translation, base_issues, base_word_count, base_ratio, meta

    meta["accepted"] = True
    return sanitized, cand_issues, cand_words, cand_ratio, meta

_INLINE_TL_WITH_SPACE_RE = re.compile(
    rf"([ \t]*){INLINE_TL_NOTE_RE.pattern}([ \t]*)",
    INLINE_TL_NOTE_RE.flags,
)
_INLINE_TL_DASH_SPLIT_RE = re.compile(r"\s*(?:—|–|\s-\s)\s*")
_INLINE_TL_COLON_SPLIT_RE = re.compile(r"\s*[:：]\s*")
_TRAILING_PUNCT_CHARS = frozenset(".,!?;:)]}\"”’、。！？；：）】》」』")


def _parse_inline_tl_payload(raw_content: str) -> tuple[str, str]:
    """Split '[TL: term — explanation]' payload into (anchor_text, note_text)."""
    cleaned = raw_content.strip()
    if not cleaned:
        return "", ""
    dash_parts = _INLINE_TL_DASH_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(dash_parts) == 2 and dash_parts[0].strip() and dash_parts[1].strip():
        return dash_parts[0].strip(), dash_parts[1].strip()
    colon_parts = _INLINE_TL_COLON_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(colon_parts) == 2:
        left = colon_parts[0].strip()
        right = colon_parts[1].strip()
        if left and right and len(left) <= 50 and len(left.split()) <= 5:
            return left, right
    return "", cleaned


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
    has_inline_markers = bool(translation and INLINE_TL_NOTE_RE.search(translation))
    if not enable_tl_notes and not scout_tl_items and not has_inline_markers:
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

    cleaned_translation = translation
    if has_inline_markers:
        src_text = translation

        def _extract_inline(match: re.Match[str]) -> str:
            nonlocal next_id
            lead_ws = match.group(1)
            raw_payload = match.group(2)
            trail_ws = match.group(3)
            anchor, note_text = _parse_inline_tl_payload(raw_payload)
            if note_text and note_text not in seen_notes:
                seen_notes.add(note_text)
                tl_notes.append(
                    {
                        "id": f"fn-{next_id}",
                        "anchor_text": anchor,
                        "note": note_text,
                    }
                )
                next_id += 1

            prev_ch = src_text[match.start() - 1] if match.start() > 0 else ""
            next_ch = src_text[match.end()] if match.end() < len(src_text) else ""
            if not prev_ch or prev_ch == "\n":
                return ""
            if not next_ch or next_ch == "\n":
                return ""
            if next_ch in _TRAILING_PUNCT_CHARS:
                return ""
            if lead_ws or trail_ws:
                return " "
            return ""

        cleaned_translation = _INLINE_TL_WITH_SPACE_RE.sub(_extract_inline, src_text)
        cleaned_translation = re.sub(r"\n{3,}", "\n\n", cleaned_translation).strip()

    return cleaned_translation, tl_notes
