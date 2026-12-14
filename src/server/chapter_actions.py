"""Single-chapter AI retranslate, heal, and polish preview actions (non-mutating)."""

from __future__ import annotations

import copy
import difflib
import importlib
import json
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

_SRC_DIR = Path(__file__).resolve().parent.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import llm_client

try:
    from .store import resolve_contained_path, validate_slug
except ImportError:
    from store import resolve_contained_path, validate_slug  # type: ignore[no-redef]

VALID_MODES = ("retranslate", "heal", "polish")
VALID_SERVICE_TIERS = ("standard", "flex")


def _load_prompt_profile(work_dir: Path, profile_id: str) -> dict[str, Any]:
    """Load a style profile via `prompt_profiles.get_profile(work_dir, profile_id)`."""
    try:
        from . import prompt_profiles  # type: ignore[attr-defined]

        profile = prompt_profiles.get_profile(work_dir, profile_id)
        if isinstance(profile, dict):
            return profile
        raise FileNotFoundError(f"Style profile {profile_id!r} not found.")
    except ImportError:
        pass

    for mod_name in ("server.prompt_profiles", "prompt_profiles"):
        try:
            mod = importlib.import_module(mod_name)
        except ImportError:
            continue
        get_fn = getattr(mod, "get_profile", None)
        if callable(get_fn):
            profile = get_fn(work_dir, profile_id)
            if isinstance(profile, dict):
                return profile
            raise FileNotFoundError(f"Style profile {profile_id!r} not found.")

    raise ImportError("prompt_profiles module is not available.")


def _load_chapters_list(chapters_path: Path) -> list[dict[str, Any]]:
    """Read `chapters.json` and return a list of chapter dicts."""
    if not chapters_path.is_file():
        raise FileNotFoundError(f"Chapters JSON not found: {chapters_path}")
    raw = json.loads(chapters_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("chapters", [])
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"Unsupported chapters JSON structure: {chapters_path}")
    return [ch for ch in items if isinstance(ch, dict)]


def _load_optional_bible(bible_path: Path) -> dict[str, Any]:
    """Load `story_bible.json` if present, otherwise return `{}`."""
    if not bible_path.is_file():
        return {}
    raw = json.loads(bible_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Story Bible JSON must be an object: {bible_path}")
    return raw


def _load_before_translation(translated_path: Path, index: int) -> str:
    """Return existing translated markdown for `index` if present, else `""`."""
    if not translated_path.is_file():
        return ""
    raw = json.loads(translated_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("chapters") or []
    elif isinstance(raw, list):
        items = raw
    else:
        return ""
    for ch in items:
        if isinstance(ch, dict) and int(ch.get("index", -1)) == index:
            return str(ch.get("translation", ""))
    return ""


def _normalize_tokens_dict(raw_tokens: Any) -> dict[str, int]:
    """Normalize token usage dictionary to standard integer keys."""
    src = raw_tokens if isinstance(raw_tokens, dict) else {}
    out: dict[str, int] = {
        "input": int(src.get("input", 0) or 0),
        "output": int(src.get("output", 0) or 0),
        "thought": int(src.get("thought", 0) or 0),
    }
    cached = int(src.get("cached_input", 0) or 0)
    cache_write = int(src.get("cache_write_input", 0) or 0)
    if cached:
        out["cached_input"] = cached
    if cache_write:
        out["cache_write_input"] = cache_write
    return out


def _merge_tokens_dicts(acc: dict[str, int], delta: Any) -> dict[str, int]:
    """Sum two token usage dicts cleanly."""
    d = _normalize_tokens_dict(delta)
    merged: dict[str, int] = {
        "input": int(acc.get("input", 0)) + d["input"],
        "output": int(acc.get("output", 0)) + d["output"],
        "thought": int(acc.get("thought", 0)) + d["thought"],
    }
    cached = int(acc.get("cached_input", 0)) + int(d.get("cached_input", 0))
    cache_write = int(acc.get("cache_write_input", 0)) + int(
        d.get("cache_write_input", 0)
    )
    if cached:
        merged["cached_input"] = cached
    if cache_write:
        merged["cache_write_input"] = cache_write
    return merged


def _compute_call_cost_usd(
    t_mod: Any,
    toks: dict[str, int],
    provider: str,
    model: str,
    service_tier: str,
) -> float:
    """Compute USD cost for a single non-batch call using `03_translate` pricing."""
    cost = float(t_mod._compute_provider_tokens_cost(toks, provider, model))
    if provider == "gemini" and service_tier == "flex":
        cost *= float(getattr(t_mod, "FLEX_DISCOUNT", 0.5))
    return cost


def _build_effective_bible(
    bible: dict[str, Any],
    *,
    extra_instructions: list[str],
    calque_notes: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Create an in-memory copy of `bible` enriched with style/custom instructions."""
    effective = copy.deepcopy(bible) if isinstance(bible, dict) else {}
    wp = effective.get("world_profile")
    if not isinstance(wp, dict):
        wp = {}
        effective["world_profile"] = wp

    additions = [item.strip() for item in extra_instructions if item and item.strip()]
    if calque_notes:
        calque_lines = "; ".join(
            f"{item['zh']} -> {item['guidance']}" for item in calque_notes
        )
        additions.append(f"Idiom & Calque Guidance: {calque_lines}")

    if additions:
        base_tone = str(wp.get("tone", "") or "").strip()
        joined = "\n".join(additions)
        wp["tone"] = f"{base_tone}\n{joined}".strip() if base_tone else joined

    return effective


def retranslate_chapter_preview(
    work_dir: Path,
    slug: str,
    index: int,
    *,
    mode: str = "retranslate",
    provider: str = "anthropic",
    model: str | None = None,
    service_tier: str = "standard",
    custom_instruction: str = "",
    style_profile_id: str | None = None,
) -> dict[str, Any]:
    """Run single-chapter retranslate, heal, or polish preview without modifying disk files."""
    valid_slug = validate_slug(slug)
    work_root = Path(work_dir)
    book_dir = resolve_contained_path(work_root, valid_slug)

    clean_mode = (mode or "").strip().lower()
    if clean_mode not in VALID_MODES:
        raise ValueError(
            f"Invalid mode {mode!r}: must be one of {', '.join(VALID_MODES)}."
        )

    clean_tier = (service_tier or "standard").strip().lower()
    if clean_tier not in VALID_SERVICE_TIERS:
        raise ValueError(
            f"Invalid service_tier {service_tier!r}: must be one of {', '.join(VALID_SERVICE_TIERS)}."
        )

    load_dotenv(work_root.parent / ".env", override=False)

    effective_provider = (provider or "anthropic").strip().lower()
    explicit_model = model.strip() if isinstance(model, str) and model.strip() else None

    style_guidance = ""
    if style_profile_id is not None and str(style_profile_id).strip():
        profile = _load_prompt_profile(work_root, str(style_profile_id).strip())
        style_guidance = str(
            profile.get("style_guidance") or profile.get("guidance") or ""
        ).strip()
        profile_provider = str(
            profile.get("provider") or profile.get("default_provider") or ""
        ).strip().lower()
        profile_model = str(
            profile.get("pass2_model")
            or profile.get("model")
            or profile.get("default_model")
            or ""
        ).strip()

        if (
            (not provider or effective_provider == "anthropic")
            and explicit_model is None
            and profile_provider in llm_client.PROVIDERS
        ):
            effective_provider = profile_provider

        if explicit_model is None and profile_model:
            if not profile_provider or effective_provider == profile_provider:
                explicit_model = profile_model

    if effective_provider not in llm_client.PROVIDERS:
        raise ValueError(f"Unsupported provider: {effective_provider!r}")

    resolved_model = llm_client.resolve_model(effective_provider, explicit_model)
    effective_tier = clean_tier if effective_provider == "gemini" else "standard"

    chapters_path = resolve_contained_path(book_dir, "chapters.json")
    bible_path = resolve_contained_path(book_dir, "story_bible.json")
    translated_path = resolve_contained_path(book_dir, "translated.json")
    subtext_path = resolve_contained_path(book_dir, "subtext_notes.json")
    calques_path = work_root.parent / "calques.json"

    chapters = _load_chapters_list(chapters_path)
    idx_int = int(index)
    chapter = next(
        (ch for ch in chapters if int(ch.get("index", -1)) == idx_int),
        None,
    )
    if chapter is None:
        raise KeyError(f"Chapter {idx_int} not found in {chapters_path}")

    bible = _load_optional_bible(bible_path)
    recap_by_index = {
        int(recap["index"]): str(recap["recap"])
        for recap in (bible.get("chapter_recaps") or [])
        if isinstance(recap, dict) and "index" in recap and "recap" in recap
    }
    before_text = _load_before_translation(translated_path, idx_int)

    t_mod = importlib.import_module("03_translate")
    calques = t_mod.load_calques(calques_path) if calques_path.is_file() else {}
    ch_scout_notes = (
        t_mod.load_subtext_notes_checkpoint(subtext_path).get(idx_int)
        if subtext_path.is_file()
        else None
    )

    raw_title = str(chapter.get("title", ""))
    raw_text = str(chapter.get("text", ""))
    hanzi_count = t_mod._chapter_hanzi_count(chapter)

    base_context = t_mod.build_chapter_context(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        scout_notes=ch_scout_notes,
    )
    required_glossary = base_context["required_glossary"]

    if before_text.strip():
        qa_before, word_count_before, ratio_before = t_mod.run_qa_checks(
            before_text,
            hanzi_count,
            required_glossary,
            raw_text=raw_text,
            raw_title=raw_title,
        )
    else:
        qa_before, word_count_before, ratio_before = [], 0, 0.0

    extra_instructions: list[str] = []
    if style_guidance:
        extra_instructions.append(f"Style Profile Guidance: {style_guidance}")
    if custom_instruction and custom_instruction.strip():
        extra_instructions.append(
            f"Custom Instruction: {custom_instruction.strip()}"
        )

    custom_calques: list[dict[str, str]] = []
    if calques_path.is_file():
        try:
            if calques_path.resolve() != t_mod.DEFAULT_CALQUES_PATH.resolve():
                custom_calques = list(base_context.get("calques") or [])
        except OSError:
            custom_calques = list(base_context.get("calques") or [])

    effective_bible = _build_effective_bible(
        bible,
        extra_instructions=extra_instructions,
        calque_notes=custom_calques,
    )

    tokens_total: dict[str, int] = {"input": 0, "output": 0, "thought": 0}
    cost_total = 0.0
    after_text = ""

    def _accumulate_result(res: dict[str, Any]) -> None:
        nonlocal tokens_total, cost_total
        res_toks = _normalize_tokens_dict(res.get("tokens"))
        tokens_total = _merge_tokens_dicts(tokens_total, res_toks)
        cost_total += _compute_call_cost_usd(
            t_mod, res_toks, effective_provider, resolved_model, effective_tier
        )
        fb = res.get("fallback")
        if isinstance(fb, dict) and isinstance(fb.get("tokens"), dict):
            fb_toks = _normalize_tokens_dict(fb["tokens"])
            fb_prov = str(fb.get("provider") or "gemini")
            fb_mod = str(fb.get("model") or t_mod.MODEL)
            cost_total += _compute_call_cost_usd(
                t_mod, fb_toks, fb_prov, fb_mod, "standard"
            )

    scout_kw = {"scout_notes": ch_scout_notes} if ch_scout_notes else {}

    if clean_mode == "retranslate":
        res = t_mod.translate_chapter(
            chapter,
            effective_bible,
            recap_by_index,
            max_retries=1,
            model=resolved_model,
            heal_model=resolved_model,
            provider=effective_provider,
            service_tier=effective_tier,
            **scout_kw,
        )
        after_text = str(res.get("translation", ""))
        _accumulate_result(res)

    elif clean_mode == "heal":
        if qa_before:
            heal_issues = list(qa_before)
        elif before_text.strip():
            note = (
                f"Apply user instruction while preserving all locked terms: {'; '.join(extra_instructions)}"
                if extra_instructions
                else "Verify and refine translation completeness, naturalness, and locked glossary consistency."
            )
            heal_issues = [note]
        else:
            heal_issues = [
                "Chapter has not been translated yet; produce a complete, QA-passing English translation."
            ]

        res = t_mod.heal_chapter_from_initial(
            chapter=chapter,
            bible=effective_bible,
            recap_by_index=recap_by_index,
            initial_translation=before_text,
            initial_issues=heal_issues,
            initial_word_count=word_count_before,
            initial_ratio=ratio_before,
            initial_tokens=(0, 0, 0, 0, 0),
            max_retries=1,
            from_batch=False,
            heal_model=resolved_model,
            provider=effective_provider,
            service_tier=effective_tier,
            **scout_kw,
        )
        after_text = str(res.get("translation", ""))
        _accumulate_result(res)

    else:  # clean_mode == "polish"
        escalated_accepted = False
        if before_text.strip():
            esc_tr, _esc_issues, _esc_words, _esc_ratio, esc_meta = (
                t_mod.escalate_literary_paragraphs(
                    chapter,
                    base_context,
                    before_text,
                    qa_before,
                    word_count_before,
                    ratio_before,
                    escalation_provider=effective_provider,
                    escalation_model=resolved_model,
                    scout_notes=ch_scout_notes,
                    service_tier=effective_tier,
                )
            )
            if isinstance(esc_meta, dict):
                esc_toks = _normalize_tokens_dict(esc_meta.get("tokens"))
                tokens_total = _merge_tokens_dicts(tokens_total, esc_toks)
                cost_total += _compute_call_cost_usd(
                    t_mod,
                    esc_toks,
                    str(esc_meta.get("provider") or effective_provider),
                    str(esc_meta.get("model") or resolved_model),
                    effective_tier,
                )
                if esc_meta.get("accepted") and esc_tr != before_text:
                    after_text = esc_tr
                    escalated_accepted = True

        if not escalated_accepted:
            polish_instruction = (
                "Literary Transcreation & Polish Mode: Elevate prose rhythm, imagery, "
                "dialogue naturalness, and emotional resonance in fluid English while "
                "maintaining complete fidelity to the Chinese source and every locked glossary term."
            )
            polish_bible = _build_effective_bible(
                bible,
                extra_instructions=[polish_instruction, *extra_instructions],
                calque_notes=custom_calques,
            )
            res = t_mod.translate_chapter(
                chapter,
                polish_bible,
                recap_by_index,
                max_retries=1,
                model=resolved_model,
                heal_model=resolved_model,
                provider=effective_provider,
                service_tier=effective_tier,
                **scout_kw,
            )
            after_text = str(res.get("translation", ""))
            _accumulate_result(res)

    qa_after, word_count_after, ratio_after = t_mod.run_qa_checks(
        after_text,
        hanzi_count,
        required_glossary,
        raw_text=raw_text,
        raw_title=raw_title,
    )

    diff_lines = list(
        difflib.unified_diff(
            before_text.splitlines(),
            after_text.splitlines(),
            fromfile=f"chapter_{idx_int}_before.md",
            tofile=f"chapter_{idx_int}_after.md",
            lineterm="",
        )
    )

    return {
        "slug": valid_slug,
        "index": idx_int,
        "mode": clean_mode,
        "provider": effective_provider,
        "model": resolved_model,
        "before": before_text,
        "after": after_text,
        "diff_lines": diff_lines,
        "qa_before": list(qa_before),
        "qa_after": list(qa_after),
        "word_count_before": int(word_count_before),
        "word_count_after": int(word_count_after),
        "ratio_before": float(ratio_before),
        "ratio_after": float(ratio_after),
        "tokens": tokens_total,
        "estimated_cost_usd": round(cost_total, 6),
    }
