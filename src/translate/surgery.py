"""Targeted Paragraph Surgery repairs for leftover source text and missing glossary terms."""

import re
import sys
from pathlib import Path
from typing import Any

from google.genai import types

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import lang_profiles
import qa_utils

from .common import (
    MAX_SINGLE_SHOT_HANZI,
    PARAGRAPH_BLOCK_RE,
    PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION,
    SURGERY_BATCH_SIZE,
    SURGERY_MAX_BLOCKS_MEGA,
    SURGERY_MAX_BLOCKS_NORMAL,
    _add_tokens,
    _chapter_hanzi_count,
    _normalize_translation,
    _resolve_chapter_source_lang,
    _split_paragraphs,
    _unpack_tokens,
    _usage_dict_to_tuple,
    detect_meta_chatter,
    detect_refusal,
    get_single_shot_char_limit,
    resolve_facade_attr,
    sanitize_chapter_markdown,
)
from .prompts import (
    _WORDPLAY_PUZZLE_RULE,
    _has_leftover_source_char_issue,
    _is_duplicate_paragraph_defect,
    _is_hanzi_only_defect,
    build_chapter_context,
    build_paragraph_surgery_system_instruction,
    match_bible_entries,
)


def _invoke_translation_model(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("_invoke_translation_model requires _facade")


def _facade_required_run_qa_checks(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("run_qa_checks requires _facade")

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
                "Missing opening",
                "Missing chapter header",
                "Truncated ending",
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

def _find_leftover_chars_for_pair(
    text: str, source_lang: str, target_lang: str
) -> list[str]:
    """Return untranslated source characters in `text`, respecting shared-script target languages."""
    profile = lang_profiles.get_language_profile(source_lang)
    target_norm = lang_profiles.normalize_target_lang(target_lang)
    if target_norm == profile.code or (
        profile.code == "zh" and target_norm in ("zh", "ja")
    ):
        return []
    if profile.code == "ja" and target_norm == "zh":
        return lang_profiles._KANA_RE.findall(text)
    if profile.code == "ko" and target_norm in ("zh", "ja"):
        return lang_profiles._HANGUL_RE.findall(text)
    return qa_utils.find_untranslated_source_chars(text, source_lang=profile.code)


def _select_surgery_targets(
    translation_blocks: list[str],
    has_heading: bool,
    chapter: dict[str, Any],
    issues: list[str],
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
) -> tuple[list[int], list[str]]:
    """Locate translated block indices and matching source snippets for surgery."""
    if not translation_blocks:
        return [], []

    resolved_lang = _resolve_chapter_source_lang(chapter, source_lang)
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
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
        if _find_leftover_chars_for_pair(block, resolved_lang, resolved_target):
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

def _can_replace_full_chapter(
    cleaned: str,
    original_blocks: list[str],
    target_indices: list[int],
) -> bool:
    """Return True only when an unmarked `## ` response looks like a genuine full-chapter rewrite."""
    if not cleaned.startswith("## "):
        return False
    if len(cleaned.splitlines()) < 3:
        return False
    min_blocks = max(2, len(original_blocks) // 2)
    if len(_split_paragraphs(cleaned)) < min_blocks:
        return False
    if 0 in target_indices and len(target_indices) == 1:
        return False
    return True


def _extract_batch_repaired_blocks(
    original_blocks: list[str],
    target_indices: list[int],
    raw_response: str,
) -> tuple[dict[int, str] | None, str | None]:
    """Parse a surgery model response into either a {block_idx: text} map or a safe full-chapter text."""
    cleaned = _normalize_translation(raw_response)
    if not cleaned:
        return None, None
    if detect_refusal(cleaned) or detect_meta_chatter(
        cleaned, allow_paragraph_markers=True
    ):
        return None, None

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
                    return None, None
                repaired_map[p_idx] = body

        target_set = set(target_indices)
        filtered = {
            idx: content
            for idx, content in repaired_map.items()
            if idx in target_set and 0 <= idx < len(original_blocks)
        }
        if not filtered:
            return None, None
        return filtered, None

    if len(target_indices) == 1:
        idx = target_indices[0]
        if not (0 <= idx < len(original_blocks)):
            return None, None
        if idx != 0 and _can_replace_full_chapter(cleaned, original_blocks, target_indices):
            return None, cleaned
        return {idx: cleaned}, None

    if _can_replace_full_chapter(cleaned, original_blocks, target_indices):
        return None, cleaned

    return None, None


def splice_repaired_paragraphs(
    original_blocks: list[str],
    target_indices: list[int],
    raw_response: str,
) -> str | None:
    """Splice repaired [PARAGRAPH N] blocks back into original_blocks after refusal/leak validation."""
    repaired_map, full_chapter = _extract_batch_repaired_blocks(
        original_blocks, target_indices, raw_response
    )
    if full_chapter is not None:
        return full_chapter
    if not repaired_map:
        return None
    patched = list(original_blocks)
    for idx, content in repaired_map.items():
        if 0 <= idx < len(patched):
            patched[idx] = content
    return "\n\n".join(patched)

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
    batch_size: int | None = None,
    _facade: Any = None,
) -> tuple[str | None, tuple[int, ...], bool]:
    """Repair targeted paragraphs in compact batches of `batch_size` blocks per model call."""
    _default_batch_size = resolve_facade_attr(_facade, "SURGERY_BATCH_SIZE", SURGERY_BATCH_SIZE)
    _build_sys = resolve_facade_attr(_facade, "build_paragraph_surgery_system_instruction", build_paragraph_surgery_system_instruction)
    _invoke_fn = resolve_facade_attr(_facade, "_invoke_translation_model", _invoke_translation_model)
    if not target_indices:
        return None, (0, 0, 0, 0, 0), False

    has_heading = bool(blocks and blocks[0].startswith("## "))
    patched_blocks = list(blocks)
    total_tokens: tuple[int, ...] = (0, 0, 0, 0, 0)
    patched_any = False
    full_chapter_override: str | None = None
    step = max(1, int(_default_batch_size if batch_size is None else batch_size))

    for offset in range(0, len(target_indices), step):
        batch_indices = [
            idx
            for idx in target_indices[offset : offset + step]
            if 0 <= idx < len(patched_blocks)
        ]
        if not batch_indices:
            continue
        batch_snippets = (
            source_snippets
            if len(target_indices) <= step
            else _build_batch_source_snippets(
                chapter,
                len(patched_blocks),
                has_heading,
                batch_indices,
                source_snippets,
            )
        )
        surgery_prompt = build_paragraph_surgery_prompt(
            chapter,
            context,
            patched_blocks,
            batch_indices,
            batch_snippets,
            qa_feedback,
            source_lang=source_lang,
            target_lang=target_lang,
        )
        raw_surgery, toks = _invoke_fn(
            surgery_prompt,
            thinking_level,
            model=heal_model,
            provider=provider,
            base_url=base_url,
            system_instruction=sys_surgery,
            service_tier=service_tier,
        )
        total_tokens = _add_tokens(total_tokens, toks)
        repaired_map, full_chapter = _extract_batch_repaired_blocks(
            patched_blocks, batch_indices, raw_surgery
        )
        if repaired_map:
            for idx, content in repaired_map.items():
                if 0 <= idx < len(patched_blocks):
                    patched_blocks[idx] = content
            patched_any = True
            full_chapter_override = None
        elif full_chapter is not None:
            new_blocks = _split_paragraphs(full_chapter)
            if len(new_blocks) == len(patched_blocks):
                patched_blocks = new_blocks
                patched_any = True
                full_chapter_override = None
            elif offset + step >= len(target_indices):
                full_chapter_override = full_chapter
                patched_any = True

    if not patched_any:
        return None, total_tokens, False
    if full_chapter_override is not None:
        return full_chapter_override, total_tokens, True
    return "\n\n".join(patched_blocks), total_tokens, True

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
    base_model: str | None = None,
    _facade: Any = None,
) -> dict[str, Any] | None:
    """Fix isolated leftover-source-character defects in-place via batched multi-pass Paragraph Surgery."""
    _batch_size_default = resolve_facade_attr(_facade, "SURGERY_BATCH_SIZE", SURGERY_BATCH_SIZE)
    _max_blocks_normal = resolve_facade_attr(_facade, "SURGERY_MAX_BLOCKS_NORMAL", SURGERY_MAX_BLOCKS_NORMAL)
    _max_blocks_mega = resolve_facade_attr(_facade, "SURGERY_MAX_BLOCKS_MEGA", SURGERY_MAX_BLOCKS_MEGA)
    _sys_default = resolve_facade_attr(_facade, "PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION", PARAGRAPH_SURGERY_SYSTEM_INSTRUCTION)
    _build_sys = resolve_facade_attr(_facade, "build_paragraph_surgery_system_instruction", build_paragraph_surgery_system_instruction)
    _match_bible = resolve_facade_attr(_facade, "match_bible_entries", match_bible_entries)
    _build_ctx = resolve_facade_attr(_facade, "build_chapter_context", build_chapter_context)
    _run_qa = resolve_facade_attr(_facade, "run_qa_checks", _facade_required_run_qa_checks)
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
    single_shot_limit = get_single_shot_char_limit(resolved_lang)
    max_blocks = (
        _max_blocks_mega
        if hanzi_count > single_shot_limit
        else _max_blocks_normal
    )
    context = _build_ctx(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        scout_notes=scout_notes,
        source_lang=resolved_lang,
        **({"target_lang": resolved_target} if resolved_target != "en" else {}),
    )
    sys_surgery = _build_sys(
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
            target_lang=resolved_target,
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
            batch_size=_batch_size_default,
            _facade=_facade,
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

    bible_target_kw = (
        {"bible_target_lang": context["bible_target_lang"]}
        if resolved_target != "en" and context.get("bible_target_lang")
        else {}
    )
    qa_issues, word_count, ratio = _run_qa(
        clean_spliced,
        hanzi_count,
        context["required_glossary"],
        raw_text=raw_text,
        raw_title=raw_title,
        source_lang=resolved_lang,
        target_lang=resolved_target,
        **bible_target_kw,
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
    if base_model and heal_model and heal_model != base_model and any(total_toks):
        prev_heal = _usage_dict_to_tuple(existing_record.get("heal_tokens") or {})
        merged_heal = _add_tokens(prev_heal, total_toks)
        h_in, h_out, h_thought, h_cached, h_write = _unpack_tokens(merged_heal)
        heal_payload: dict[str, int] = {
            "input": h_in,
            "output": h_out,
            "thought": h_thought,
        }
        if h_cached:
            heal_payload["cached_input"] = h_cached
        if h_write:
            heal_payload["cache_write_input"] = h_write
        updated["heal_model"] = str(heal_model)
        updated["heal_tokens"] = heal_payload
    return updated
