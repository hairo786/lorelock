"""Gemini Batch API and Anthropic Message Batches runners plus mega-chapter partitioners."""

import argparse
import json
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import lang_profiles
import llm_client

from .checkpoints import (
    CHECKPOINT_FLUSH_CHAPTERS,
    CHECKPOINT_FLUSH_SECONDS,
    _atomic_write_json,
    _compute_cost_usd,
    append_checkpoint_journal_entry,
    chunk_chapters,
    save_markdown_output,
    save_translation_checkpoint,
)


def _hit_batch_budget_cap(
    results_by_index: dict[int, dict[str, Any]],
    pre_existing_passed_indices: set[int],
    args: argparse.Namespace,
    default_provider: str,
    *,
    pre_existing_records: dict[int, dict[str, Any]] | None = None,
    _facade: Any = None,
) -> bool:
    """Return True and mark `args._budget_paused` once this-run spend reaches `args.max_cost`."""
    raw_max_cost = getattr(args, "max_cost", None)
    if raw_max_cost is None:
        return False
    max_cost = float(raw_max_cost)
    new_recs = [
        rec
        for idx, rec in results_by_index.items()
        if idx not in pre_existing_passed_indices
        and (pre_existing_records is None or rec is not pre_existing_records.get(idx))
    ]
    extra_cost = max(0.0, float(getattr(args, "_extra_run_cost_usd", 0.0) or 0.0))
    if not new_recs and extra_cost <= 0.0:
        return False
    spent = (
        _compute_cost_usd(
            new_recs,
            provider=getattr(args, "provider", default_provider),
            model=getattr(args, "model", MODEL),
            service_tier=getattr(args, "service_tier", "standard"),
            _facade=_facade,
        )
        + extra_cost
    )
    if spent >= max_cost:
        args._budget_paused = True
        print(
            f"[Budget Cap] Reached --max-cost (${spent:.4f} >= ${max_cost:.2f}); "
            "pausing batch cleanly. Resume anytime to continue.",
            flush=True,
        )
        return True
    return False


def _batch_checkpoint_extra_kwargs(
    results_by_index: dict[int, dict[str, Any]],
    args: argparse.Namespace,
    provider: str,
    service_tier: str,
    *,
    _facade: Any = None,
) -> dict[str, Any]:
    """Build optional budget/scout/cumulative-cost kwargs for mid-batch checkpoints."""
    kw: dict[str, Any] = {}
    raw_max = getattr(args, "max_cost", None)
    if raw_max is not None:
        kw["max_cost_usd"] = float(raw_max)
    if getattr(args, "_budget_paused", False):
        kw["budget_paused"] = True
    extra_cost = max(0.0, float(getattr(args, "_extra_run_cost_usd", 0.0) or 0.0))
    if extra_cost > 0.0:
        kw["extra_cost_usd"] = extra_cost
    scout_summary = getattr(args, "_scout_summary_meta", None)
    if isinstance(scout_summary, dict) and scout_summary.get("tokens"):
        kw["scout_summary"] = scout_summary
    prior_cost = getattr(args, "_prior_estimated_cost_usd", None)
    if getattr(args, "_is_partial_run", False) and prior_cost is not None:
        pre_passed = getattr(args, "_pre_existing_passed_indices", None)
        pre_recs = getattr(args, "_pre_existing_records", None)
        if pre_passed is not None:
            new_recs = [
                rec
                for idx, rec in results_by_index.items()
                if idx not in pre_passed
                and (pre_recs is None or rec is not pre_recs.get(idx))
            ]
            run_cost = (
                _compute_cost_usd(
                    new_recs,
                    provider=getattr(args, "provider", provider),
                    model=getattr(args, "model", MODEL),
                    service_tier=service_tier,
                    _facade=_facade,
                )
                + extra_cost
            )
            kw["estimated_cost_usd"] = round(float(prior_cost) + run_cost, 6)
    return kw
from .common import (
    ACTIVE_BATCH_STATES,
    DEFAULT_LOOKAHEAD_PCT,
    FAILED_BATCH_STATES,
    MAX_SINGLE_SHOT_HANZI,
    MIN_BOOK_CACHE_CHARS,
    MODEL,
    SUCCEEDED_BATCH_STATES,
    _chapter_hanzi_count,
    _format_chapter_result,
    _normalize_translation,
    _print_lock,
    _resolve_chapter_source_lang,
    _unpack_tokens,
    _usage_dict_to_tuple,
    call_with_optional_facade,
    get_single_shot_char_limit,
    resolve_facade_attr,
    sanitize_chapter_markdown,
)
from .prompts import (
    _normalize_lookahead_pct,
    build_book_cache_prefix,
    build_chapter_context,
    build_system_instruction,
    build_translation_prompt,
    extract_lookahead_preview,
)

MASS_SYNC_FALLBACK_MIN_CHAPTERS = 20
MASS_SYNC_FALLBACK_MAX_FAILED_RATIO = 0.80
PROMPT_CACHE_PROVIDERS = ("anthropic", "deepseek", "gemini", "openai", "openrouter")
_CACHE_PREFIX_PROVIDERS = PROMPT_CACHE_PROVIDERS


def _check_mass_batch_failure_guard(
    chapters_to_heal: list[tuple[Any, ...]],
    chunk_size: int,
    *,
    batch_num: int,
    total_batches: int,
    provider: str,
    job_id: str,
) -> str | None:
    """Return an abort error message if a large batch mostly expired/failed at batch infra level."""
    if chunk_size <= 0 or len(chapters_to_heal) <= MASS_SYNC_FALLBACK_MIN_CHAPTERS:
        return None
    batch_infra_failures = sum(
        1
        for item in chapters_to_heal
        if any(
            str(iss).startswith(("Batch response missing", "Batch request error:"))
            for iss in (item[2] or [])
        )
    )
    failed_ratio = batch_infra_failures / chunk_size
    if (
        batch_infra_failures > MASS_SYNC_FALLBACK_MIN_CHAPTERS
        and failed_ratio >= MASS_SYNC_FALLBACK_MAX_FAILED_RATIO
    ):
        return (
            f"[Batch {batch_num}/{total_batches}] Aborting mass synchronous fallback for {provider} "
            f"batch {job_id}: {batch_infra_failures}/{chunk_size} chapters ({failed_ratio:.0%}) "
            f"failed or expired at the batch level (exceeds safe guard >{MASS_SYNC_FALLBACK_MIN_CHAPTERS} "
            f"chapters and >={MASS_SYNC_FALLBACK_MAX_FAILED_RATIO:.0%}). "
            "Re-run with --resume to resubmit as a discounted batch instead of burning 2x sync rates."
        )
    return None


def _bible_target_lang(bible: dict[str, Any]) -> str | None:
    """Extract normalized bible target_lang metadata when present."""
    if not isinstance(bible, dict):
        return None
    raw = str(bible.get("target_lang") or "").strip()
    return lang_profiles.normalize_target_lang(raw) if raw else None


def _facade_required(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("This collaborator must be provided via _facade")

def _partition_mega_chapters(
    chapters: list[dict[str, Any]],
    *,
    source_lang: str = "auto",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split pending chapters into batch-eligible chapters and language-aware mega-chapters."""
    normal: list[dict[str, Any]] = []
    mega: list[dict[str, Any]] = []
    for ch in chapters:
        ch_lang = _resolve_chapter_source_lang(ch, source_lang)
        limit = get_single_shot_char_limit(ch_lang)
        if _chapter_hanzi_count(ch, source_lang=ch_lang) > limit:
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
    style_guidance: str = "",
    _facade: Any = None,
) -> None:
    """Translate mega-chapters (> MAX_SINGLE_SHOT_HANZI) sequentially per chapter via chunked sync translator."""
    _translate_fn = resolve_facade_attr(_facade, "translate_chapter", _facade_required)
    _save_cp_fn = resolve_facade_attr(_facade, "save_translation_checkpoint", save_translation_checkpoint)
    _lock = resolve_facade_attr(_facade, "_print_lock", _print_lock)
    if not mega_chapters:
        return
    heal_model = args.heal_model or args.model
    fallback_provider = getattr(args, "fallback_provider", "") or ""
    raw_fb_model = getattr(args, "fallback_model", None)
    fallback_model = (
        llm_client.resolve_model(fallback_provider, raw_fb_model)
        if fallback_provider
        else (raw_fb_model or MODEL)
    )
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
    if style_guidance and style_guidance.strip():
        lang_kw["style_guidance"] = style_guidance.strip()
    if args.provider in _CACHE_PREFIX_PROVIDERS and cached_book_context:
        lang_kw["cached_book_context"] = cached_book_context
    if next_chapter_by_index is not None:
        lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        lang_kw["lookahead_pct"] = effective_pct
    if len(mega_chapters) < args.workers and args.workers > 1:
        chunk_workers = max(1, min(4, args.workers // max(1, len(mega_chapters))))
        if chunk_workers > 1:
            lang_kw["chunk_workers"] = chunk_workers

    eff_pre_passed = getattr(args, "_pre_existing_passed_indices", None)
    eff_pre_records = getattr(args, "_pre_existing_records", None)
    if eff_pre_passed is None:
        mega_idx_set = {int(ch["index"]) for ch in mega_chapters}
        eff_pre_passed = {
            idx for idx in results_by_index.keys() if idx not in mega_idx_set
        }
        eff_pre_records = dict(results_by_index)

    if _hit_batch_budget_cap(
        results_by_index,
        eff_pre_passed,
        args,
        args.provider,
        pre_existing_records=eff_pre_records,
        _facade=_facade,
    ):
        return

    def _flush_mega_checkpoint() -> None:
        extra_cp_kw = _batch_checkpoint_extra_kwargs(
            results_by_index, args, args.provider, service_tier, _facade=_facade
        )
        payload = call_with_optional_facade(
            _save_cp_fn,
            _facade,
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
            **extra_cp_kw,
        )
        save_markdown_output(payload["chapters"], args.out_md)

    def _submit_mega(executor: ThreadPoolExecutor, chapter: dict[str, Any]) -> Any:
        return executor.submit(
            _translate_fn,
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

    print(
        f"[Post-Batch] Translating {len(mega_chapters)} mega-chapter(s) "
        f"(> {MAX_SINGLE_SHOT_HANZI} source chars) via chunked sync translator..."
    )
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        mega_iter = iter(mega_chapters)
        in_flight: set[Any] = set()
        max_in_flight = max(1, int(args.workers))
        for _ in range(max_in_flight):
            ch = next(mega_iter, None)
            if ch is None:
                break
            in_flight.add(_submit_mega(executor, ch))

        completed_mega = 0
        last_flush_ts = time.monotonic()
        dirty_since_flush = False
        mega_budget_paused = False
        try:
            while in_flight:
                done, in_flight = wait(in_flight, return_when=FIRST_COMPLETED)
                for future in done:
                    res = future.result()
                    results_by_index[int(res["index"])] = res
                    call_with_optional_facade(
                        append_checkpoint_journal_entry,
                        _facade,
                        args.out_json,
                        res,
                    )
                    dirty_since_flush = True
                    completed_mega += 1
                    if not mega_budget_paused and _hit_batch_budget_cap(
                        results_by_index,
                        eff_pre_passed,
                        args,
                        args.provider,
                        pre_existing_records=eff_pre_records,
                        _facade=_facade,
                    ):
                        mega_budget_paused = True
                    now_ts = time.monotonic()
                    if (
                        completed_mega % CHECKPOINT_FLUSH_CHAPTERS == 0
                        or (now_ts - last_flush_ts) >= CHECKPOINT_FLUSH_SECONDS
                    ):
                        _flush_mega_checkpoint()
                        last_flush_ts = now_ts
                        dirty_since_flush = False
                    if not mega_budget_paused:
                        nxt = next(mega_iter, None)
                        if nxt is not None:
                            in_flight.add(_submit_mega(executor, nxt))
        finally:
            if dirty_since_flush:
                _flush_mega_checkpoint()

def build_batch_jsonl_entries(
    chapters: list[dict[str, Any]],
    bible: dict[str, Any],
    recap_by_index: dict[int, str],
    scout_notes_by_index: dict[int, list[dict[str, Any]]] | None = None,
    *,
    source_lang: str = "auto",
    target_lang: str = "en",
    calques: dict[str, str] | None = None,
    cached_book_context: str | None = None,
    prompt_cache: bool = True,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
    style_guidance: str = "",
) -> list[dict[str, Any]]:
    """Build Gemini Batch API JSONL request dicts with ThinkingLevel.LOW and optional static prefix cache."""
    entries: list[dict[str, Any]] = []
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    style_kw = {"style_guidance": style_guidance.strip()} if style_guidance and style_guidance.strip() else {}
    effective_cache = cached_book_context
    if effective_cache is None and prompt_cache:
        candidate = build_book_cache_prefix(bible, target_lang=resolved_target)
        if len(candidate) >= MIN_BOOK_CACHE_CHARS:
            effective_cache = candidate
    eff_cache_str = (
        effective_cache.strip()
        if isinstance(effective_cache, str) and effective_cache.strip()
        else ""
    )
    prompt_cache_kw = {"cached_prefix": eff_cache_str} if eff_cache_str else {}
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
            **({"target_lang": resolved_target} if resolved_target != "en" else {}),
            next_chapter_preview=next_preview,
            **style_kw,
        )
        prompt = build_translation_prompt(
            chapter,
            context,
            qa_feedback=None,
            target_lang=resolved_target,
            **prompt_cache_kw,
            **style_kw,
        )
        sys_text = build_system_instruction(resolved_lang, resolved_target)
        if eff_cache_str:
            sys_text = f"{sys_text}\n\n{eff_cache_str}"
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
                                "text": sys_text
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
) -> tuple[str, tuple[int, ...]]:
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

    usage = llm_client.extract_gemini_usage(resp)
    in_tok = usage["input"]
    out_tok = usage["output"]
    thought_tok = usage["thought"]
    cached_tok = usage["cached_input"]
    tokens: tuple[int, ...] = (
        (in_tok, out_tok, thought_tok, cached_tok, 0)
        if cached_tok > 0
        else (in_tok, out_tok, thought_tok)
    )
    return _normalize_translation("".join(text_parts)), tokens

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
    style_guidance: str = "",
    _facade: Any = None,
) -> dict[str, Any]:
    """Isolate a per-chapter sync healing crash into a flagged chapter result."""
    _build_ctx_fn = resolve_facade_attr(_facade, "build_chapter_context", build_chapter_context)
    _lock = resolve_facade_attr(_facade, "_print_lock", _print_lock)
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
    context = _build_ctx_fn(
        chapter,
        bible,
        recap_by_index,
        calques=calques,
        source_lang=resolved_lang,
        **({"target_lang": resolved_target} if resolved_target != "en" else {}),
        next_chapter_preview=next_preview,
    )

    with _lock:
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
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
    style_guidance: str = "",
    _facade: Any = None,
) -> None:
    """Submit (or resume) one batch chunk, poll, parse, QA + heal, checkpoint, and clear batch_job.json."""
    _genai = resolve_facade_attr(_facade, "genai", genai)
    _time = resolve_facade_attr(_facade, "time", time)
    _run_qa_fn = resolve_facade_attr(_facade, "run_qa_checks", _facade_required)
    _heal_fn = resolve_facade_attr(_facade, "heal_chapter_from_initial", _facade_required)
    _translate_fn = resolve_facade_attr(_facade, "translate_chapter", _facade_required)
    _failed_heal_fn = resolve_facade_attr(_facade, "_build_failed_heal_result", _build_failed_heal_result)
    _save_cp_fn = resolve_facade_attr(_facade, "save_translation_checkpoint", save_translation_checkpoint)
    _build_sys_fn = resolve_facade_attr(_facade, "build_system_instruction", build_system_instruction)
    _build_prompt_fn = resolve_facade_attr(_facade, "build_translation_prompt", build_translation_prompt)
    _build_ctx_fn = resolve_facade_attr(_facade, "build_chapter_context", build_chapter_context)
    _build_jsonl_fn = resolve_facade_attr(_facade, "build_batch_jsonl_entries", build_batch_jsonl_entries)
    _write_jsonl_fn = resolve_facade_attr(_facade, "write_batch_jsonl", write_batch_jsonl)
    _parse_jsonl_fn = resolve_facade_attr(_facade, "parse_batch_output_jsonl", parse_batch_output_jsonl)
    _types = resolve_facade_attr(_facade, "types", types)
    _lock = resolve_facade_attr(_facade, "_print_lock", _print_lock)
    out_dir = args.out_json.parent
    chunk_indices = [int(ch["index"]) for ch in chunk]
    first_idx, last_idx = chunk_indices[0], chunk_indices[-1]
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    batch_lang_kw: dict[str, Any] = {}
    req_only_kw: dict[str, Any] = {}
    if source_lang != "auto":
        batch_lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        batch_lang_kw["target_lang"] = resolved_target
    if calques is not None:
        batch_lang_kw["calques"] = calques
    if style_guidance and style_guidance.strip():
        batch_lang_kw["style_guidance"] = style_guidance.strip()
    if cached_book_context is not None:
        batch_lang_kw["cached_book_context"] = cached_book_context
    elif not getattr(args, "prompt_cache", True):
        req_only_kw["prompt_cache"] = False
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
        jsonl_kw = {**batch_lang_kw, **req_only_kw}
        entries = (
            _build_jsonl_fn(
                chunk,
                bible,
                recap_by_index,
                scout_notes_by_index=scout_notes_by_index,
                **jsonl_kw,
            )
            if scout_notes_by_index
            else _build_jsonl_fn(
                chunk, bible, recap_by_index, **jsonl_kw
            )
        )
        _write_jsonl_fn(entries, jsonl_path)
        print(
            f"[Batch {batch_num}/{total_batches}] chapters {first_idx}..{last_idx} "
            f"({len(entries)} chapters): uploading {jsonl_path.name}..."
        )
        uploaded = client.files.upload(
            file=str(jsonl_path),
            config=_types.UploadFileConfig(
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
            config=_types.CreateBatchJobConfig(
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
        _time.sleep(args.batch_poll_interval)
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
        parsed_outputs = _parse_jsonl_fn(output_text)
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
        tuple[dict[str, Any], str, list[str], int, float, tuple[int, ...]]
    ] = []
    bible_tlang = _bible_target_lang(bible)
    qa_bible_kw = (
        {"bible_target_lang": bible_tlang}
        if bible_tlang and resolved_target != "en"
        else {}
    )
    passed_in_chunk = 0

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
        context = _build_ctx_fn(
            chapter,
            bible,
            recap_by_index,
            calques=calques,
            scout_notes=ch_notes,
            source_lang=resolved_lang,
            **({"target_lang": resolved_target} if resolved_target != "en" else {}),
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
        issues, word_count, ratio = _run_qa_fn(
            translation,
            hanzi_count,
            context["required_glossary"],
            raw_text=raw_text,
            raw_title=raw_title,
            source_lang=resolved_lang,
            target_lang=resolved_target,
            **qa_bible_kw,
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
            passed_in_chunk += 1
        else:
            chapters_to_heal.append(
                (chapter, translation, issues, word_count, ratio, item["tokens"])
            )

    heal_model = args.heal_model or args.model
    fallback_provider = getattr(args, "fallback_provider", "") or ""
    raw_fb_model = getattr(args, "fallback_model", None)
    fallback_model = (
        llm_client.resolve_model(fallback_provider, raw_fb_model)
        if fallback_provider
        else (raw_fb_model or MODEL)
    )
    service_tier = getattr(args, "service_tier", "standard")
    heal_tier_kw = {"service_tier": service_tier} if service_tier != "standard" else {}
    heal_base_model_kw = {"base_model": args.model} if heal_model != args.model else {}

    guard_err = _check_mass_batch_failure_guard(
        chapters_to_heal,
        len(chunk),
        batch_num=batch_num,
        total_batches=total_batches,
        provider="gemini",
        job_id=str(getattr(job, "name", "unknown")),
    )
    if guard_err:
        if passed_in_chunk > 0:
            extra_cp_kw = _batch_checkpoint_extra_kwargs(
                results_by_index, args, "gemini", service_tier, _facade=_facade
            )
            payload = call_with_optional_facade(
                _save_cp_fn,
                _facade,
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
                **extra_cp_kw,
            )
            save_markdown_output(payload["chapters"], args.out_md)
        if job_meta_path.exists():
            job_meta_path.unlink()
        raise RuntimeError(guard_err)
    if chapters_to_heal:
        print(
            f"[Batch {batch_num}/{total_batches}] auto-healing {len(chapters_to_heal)} chapter(s) synchronously..."
        )
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_map = {
                executor.submit(
                    _heal_fn,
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
                    **heal_base_model_kw,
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
                    res = _failed_heal_fn(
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

    extra_cp_kw = _batch_checkpoint_extra_kwargs(
        results_by_index, args, "gemini", service_tier, _facade=_facade
    )
    payload = call_with_optional_facade(
        _save_cp_fn,
        _facade,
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
        **extra_cp_kw,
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
    cached_book_context: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
    style_guidance: str = "",
    _facade: Any = None,
) -> None:
    """Process un-translated chapters in sequential Batch API chunks, routing mega-chapters to chunked sync."""
    _partition_fn = resolve_facade_attr(_facade, "_partition_mega_chapters", _partition_mega_chapters)
    _mega_sync_fn = resolve_facade_attr(_facade, "_translate_mega_chapters_sync", _translate_mega_chapters_sync)
    _chunk_fn = resolve_facade_attr(_facade, "_process_single_batch_chunk", _process_single_batch_chunk)
    _chunk_chapters_fn = resolve_facade_attr(_facade, "chunk_chapters", chunk_chapters)
    _lock = resolve_facade_attr(_facade, "_print_lock", _print_lock)
    out_dir = args.out_json.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    job_meta_path = out_dir / "batch_job.json"
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    pending_indices = {int(ch["index"]) for ch in pending_chapters}
    pre_existing_passed_indices = {
        idx for idx in results_by_index.keys() if idx not in pending_indices
    }
    pre_existing_records = dict(results_by_index)
    args._pre_existing_passed_indices = pre_existing_passed_indices
    args._pre_existing_records = pre_existing_records
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    lang_kw: dict[str, Any] = {}
    if source_lang != "auto":
        lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        lang_kw["target_lang"] = resolved_target
    if calques is not None:
        lang_kw["calques"] = calques
    if style_guidance and style_guidance.strip():
        lang_kw["style_guidance"] = style_guidance.strip()
    if cached_book_context is not None:
        lang_kw["cached_book_context"] = cached_book_context
    if next_chapter_by_index is not None:
        lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        lang_kw["lookahead_pct"] = effective_pct

    try:
        batch_chapters, mega_chapters = _partition_fn(
            pending_chapters, source_lang=source_lang
        )
    except TypeError:
        batch_chapters, mega_chapters = _partition_fn(pending_chapters)
    if mega_chapters:
        print(
            f"Skipping {len(mega_chapters)} mega-chapter(s) (> {get_single_shot_char_limit(source_lang)} source chars) from batch JSONL; "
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
                    _chunk_chapters_fn(remaining_after_resume, args.batch_chunk_size)
                    if remaining_after_resume
                    else []
                )
                total_batches = 1 + len(remaining_chunks)
                scout_kw = (
                    {"scout_notes_by_index": scout_notes_by_index}
                    if scout_notes_by_index
                    else {}
                )
                _chunk_fn(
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
                    if _hit_batch_budget_cap(
                        results_by_index,
                        pre_existing_passed_indices,
                        args,
                        "gemini",
                        pre_existing_records=pre_existing_records,
                        _facade=_facade,
                    ):
                        return
                    _chunk_fn(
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
                if _hit_batch_budget_cap(
                    results_by_index,
                    pre_existing_passed_indices,
                    args,
                    "gemini",
                    pre_existing_records=pre_existing_records,
                    _facade=_facade,
                ):
                    return
                call_with_optional_facade(_mega_sync_fn, _facade, 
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
    chunks = _chunk_chapters_fn(batch_chapters, args.batch_chunk_size) if batch_chapters else []
    total_batches = len(chunks)
    for batch_num, chunk in enumerate(chunks, start=1):
        if batch_num > 1 and _hit_batch_budget_cap(
            results_by_index,
            pre_existing_passed_indices,
            args,
            "gemini",
            pre_existing_records=pre_existing_records,
            _facade=_facade,
        ):
            return
        _chunk_fn(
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
    if _hit_batch_budget_cap(
        results_by_index,
        pre_existing_passed_indices,
        args,
        "gemini",
        pre_existing_records=pre_existing_records,
        _facade=_facade,
    ):
        return
    call_with_optional_facade(_mega_sync_fn, _facade, 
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
    cache_ttl: str | None = None,
    next_chapter_by_index: dict[int, dict[str, Any]] | None = None,
    lookahead_pct: float = DEFAULT_LOOKAHEAD_PCT,
    style_guidance: str = "",
) -> list[dict[str, Any]]:
    """Build Anthropic Message Batches requests with Prompt Caching and Claude 5.5 thinking rules."""
    requests: list[dict[str, Any]] = []
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    style_kw = {"style_guidance": style_guidance.strip()} if style_guidance and style_guidance.strip() else {}
    effective_cache = cached_book_context
    if effective_cache is None and prompt_cache:
        candidate = build_book_cache_prefix(bible, target_lang=resolved_target)
        if len(candidate) >= MIN_BOOK_CACHE_CHARS:
            effective_cache = candidate
    eff_cache_str = (
        effective_cache.strip()
        if isinstance(effective_cache, str) and effective_cache.strip()
        else ""
    )
    prompt_cache_kw = {"cached_prefix": eff_cache_str} if eff_cache_str else {}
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
            **({"target_lang": resolved_target} if resolved_target != "en" else {}),
            next_chapter_preview=next_preview,
            **style_kw,
        )
        prompt = build_translation_prompt(
            chapter,
            context,
            qa_feedback=None,
            target_lang=resolved_target,
            **prompt_cache_kw,
            **style_kw,
        )
        prose_kw: dict[str, Any] = {}
        if eff_cache_str:
            prose_kw["cached_context"] = eff_cache_str
        if cache_ttl is not None and str(cache_ttl).strip():
            prose_kw["cache_ttl"] = str(cache_ttl).strip()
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
    style_guidance: str = "",
    _facade: Any = None,
) -> None:
    """Submit (or resume) one Anthropic Message Batch chunk, poll, QA + heal, and checkpoint."""
    _llm = resolve_facade_attr(_facade, "llm_client", llm_client)
    _time = resolve_facade_attr(_facade, "time", time)
    _run_qa_fn = resolve_facade_attr(_facade, "run_qa_checks", _facade_required)
    _heal_fn = resolve_facade_attr(_facade, "heal_chapter_from_initial", _facade_required)
    _translate_fn = resolve_facade_attr(_facade, "translate_chapter", _facade_required)
    _failed_heal_fn = resolve_facade_attr(_facade, "_build_failed_heal_result", _build_failed_heal_result)
    _save_cp_fn = resolve_facade_attr(_facade, "save_translation_checkpoint", save_translation_checkpoint)
    _build_sys_fn = resolve_facade_attr(_facade, "build_system_instruction", build_system_instruction)
    _build_prompt_fn = resolve_facade_attr(_facade, "build_translation_prompt", build_translation_prompt)
    _build_ctx_fn = resolve_facade_attr(_facade, "build_chapter_context", build_chapter_context)
    _build_ant_reqs_fn = resolve_facade_attr(_facade, "build_anthropic_batch_requests", build_anthropic_batch_requests)
    _parse_ant_res_fn = resolve_facade_attr(_facade, "_parse_anthropic_batch_results", _parse_anthropic_batch_results)
    _lock = resolve_facade_attr(_facade, "_print_lock", _print_lock)
    chunk_indices = [int(ch["index"]) for ch in chunk]
    first_idx, last_idx = chunk_indices[0], chunk_indices[-1]
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    batch_lang_kw: dict[str, Any] = {}
    req_only_kw: dict[str, Any] = {}
    if source_lang != "auto":
        batch_lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        batch_lang_kw["target_lang"] = resolved_target
    if calques is not None:
        batch_lang_kw["calques"] = calques
    if style_guidance and style_guidance.strip():
        batch_lang_kw["style_guidance"] = style_guidance.strip()
    has_book_cache = False
    if cached_book_context is not None:
        batch_lang_kw["cached_book_context"] = cached_book_context
        has_book_cache = bool(cached_book_context.strip())
    elif not getattr(args, "prompt_cache", True):
        req_only_kw["prompt_cache"] = False
    else:
        candidate_prefix = build_book_cache_prefix(
            bible, target_lang=resolved_target
        )
        if len(candidate_prefix) >= MIN_BOOK_CACHE_CHARS:
            has_book_cache = True
    raw_batch_ttl = getattr(args, "batch_cache_ttl", None)
    if has_book_cache:
        effective_cache_ttl = (
            str(raw_batch_ttl).strip().lower() if raw_batch_ttl else "1h"
        )
        if effective_cache_ttl == "1h":
            req_only_kw["cache_ttl"] = "1h"
    else:
        effective_cache_ttl = "5m"
    batch_ttl_tag = "1h" if req_only_kw.get("cache_ttl") == "1h" else None
    if next_chapter_by_index is not None:
        batch_lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        batch_lang_kw["lookahead_pct"] = effective_pct

    if existing_job is not None:
        batch_job = existing_job
        batch_id = str(
            _llm._read_field(batch_job, "id")
            or (existing_meta or {}).get("message_batch_id", "")
        )
        status = str(_llm._read_field(batch_job, "processing_status") or "in_progress")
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
        req_kw = {**batch_lang_kw, **req_only_kw}
        requests = (
            _build_ant_reqs_fn(
                chunk,
                bible,
                recap_by_index,
                args.model,
                scout_notes_by_index=scout_notes_by_index,
                **req_kw,
            )
            if scout_notes_by_index
            else _build_ant_reqs_fn(
                chunk, bible, recap_by_index, args.model, **req_kw
            )
        )
        print(
            f"[Batch {batch_num}/{total_batches}] chapters {first_idx}..{last_idx} "
            f"({len(requests)} chapters): submitting Anthropic Message Batch..."
        )
        batch_job = _llm._call_anthropic_with_backoff(
            client.messages.batches.create, requests=requests
        )
        batch_id = str(_llm._read_field(batch_job, "id") or "")
        if not batch_id:
            raise RuntimeError("Anthropic Message Batch creation did not return an id.")
        status = str(_llm._read_field(batch_job, "processing_status") or "in_progress")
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

    while str(_llm._read_field(batch_job, "processing_status") or "") != "ended":
        status = str(_llm._read_field(batch_job, "processing_status") or "in_progress")
        print(
            f"[Batch {batch_num}/{total_batches}] {batch_id} status={status}; "
            f"polling in {args.batch_poll_interval}s..."
        )
        _time.sleep(args.batch_poll_interval)
        batch_job = _llm._call_anthropic_with_backoff(
            client.messages.batches.retrieve, message_batch_id=batch_id
        )
        job_meta["processing_status"] = str(
            _llm._read_field(batch_job, "processing_status") or "in_progress"
        )
        _atomic_write_json(job_meta_path, job_meta)

    results_iter = _llm._call_anthropic_with_backoff(
        client.messages.batches.results, message_batch_id=batch_id
    )
    parsed_outputs = _parse_ant_res_fn(results_iter)

    chapters_to_heal: list[
        tuple[dict[str, Any], str, list[str], int, float, tuple[int, int, int, int, int]]
    ] = []
    bible_tlang = _bible_target_lang(bible)
    qa_bible_kw = (
        {"bible_target_lang": bible_tlang}
        if bible_tlang and resolved_target != "en"
        else {}
    )
    passed_in_chunk = 0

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
        context = _build_ctx_fn(
            chapter,
            bible,
            recap_by_index,
            calques=calques,
            scout_notes=ch_notes,
            source_lang=resolved_lang,
            **({"target_lang": resolved_target} if resolved_target != "en" else {}),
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
        issues, word_count, ratio = _run_qa_fn(
            translation,
            hanzi_count,
            context["required_glossary"],
            raw_text=raw_text,
            raw_title=raw_title,
            source_lang=resolved_lang,
            target_lang=resolved_target,
            **qa_bible_kw,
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
                batch_cache_ttl=batch_ttl_tag,
            )
            passed_in_chunk += 1
        else:
            chapters_to_heal.append(
                (chapter, translation, issues, word_count, ratio, item["tokens"])
            )

    heal_model = args.heal_model or args.model
    fallback_provider = getattr(args, "fallback_provider", "") or ""
    raw_fb_model = getattr(args, "fallback_model", None)
    fallback_model = (
        llm_client.resolve_model(fallback_provider, raw_fb_model)
        if fallback_provider
        else (raw_fb_model or MODEL)
    )
    heal_base_model_kw = {"base_model": args.model} if heal_model != args.model else {}

    guard_err = _check_mass_batch_failure_guard(
        chapters_to_heal,
        len(chunk),
        batch_num=batch_num,
        total_batches=total_batches,
        provider="anthropic",
        job_id=batch_id,
    )
    if guard_err:
        if passed_in_chunk > 0:
            extra_cp_kw = _batch_checkpoint_extra_kwargs(
                results_by_index, args, "anthropic", "standard", _facade=_facade
            )
            payload = call_with_optional_facade(
                _save_cp_fn,
                _facade,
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
                **extra_cp_kw,
            )
            save_markdown_output(payload["chapters"], args.out_md)
        if job_meta_path.exists():
            job_meta_path.unlink()
        raise RuntimeError(guard_err)
    if chapters_to_heal:
        print(
            f"[Batch {batch_num}/{total_batches}] auto-healing {len(chapters_to_heal)} chapter(s) synchronously..."
        )
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_map = {
                executor.submit(
                    _heal_fn,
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
                    **heal_base_model_kw,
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
                    res = _failed_heal_fn(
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
                if batch_ttl_tag and isinstance(res.get("batch_tokens"), dict):
                    res["batch_cache_ttl"] = batch_ttl_tag
                results_by_index[int(res["index"])] = res

    extra_cp_kw = _batch_checkpoint_extra_kwargs(
        results_by_index, args, "anthropic", "standard", _facade=_facade
    )
    payload = call_with_optional_facade(
        _save_cp_fn,
        _facade,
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
        **extra_cp_kw,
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
    style_guidance: str = "",
    _facade: Any = None,
) -> None:
    """Process un-translated chapters in sequential Anthropic Message Batch chunks, routing mega-chapters to chunked sync."""
    _partition_fn = resolve_facade_attr(_facade, "_partition_mega_chapters", _partition_mega_chapters)
    _mega_sync_fn = resolve_facade_attr(_facade, "_translate_mega_chapters_sync", _translate_mega_chapters_sync)
    _chunk_fn = resolve_facade_attr(_facade, "_process_single_anthropic_batch_chunk", _process_single_anthropic_batch_chunk)
    _chunk_chapters_fn = resolve_facade_attr(_facade, "chunk_chapters", chunk_chapters)
    _lock = resolve_facade_attr(_facade, "_print_lock", _print_lock)
    out_dir = args.out_json.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    job_meta_path = out_dir / "batch_job.json"
    resolved_target = lang_profiles.normalize_target_lang(target_lang)
    pending_indices = {int(ch["index"]) for ch in pending_chapters}
    pre_existing_passed_indices = {
        idx for idx in results_by_index.keys() if idx not in pending_indices
    }
    pre_existing_records = dict(results_by_index)
    args._pre_existing_passed_indices = pre_existing_passed_indices
    args._pre_existing_records = pre_existing_records
    effective_pct = _normalize_lookahead_pct(lookahead_pct)
    lang_kw: dict[str, Any] = {}
    if source_lang != "auto":
        lang_kw["source_lang"] = source_lang
    if resolved_target != "en":
        lang_kw["target_lang"] = resolved_target
    if calques is not None:
        lang_kw["calques"] = calques
    if style_guidance and style_guidance.strip():
        lang_kw["style_guidance"] = style_guidance.strip()
    if cached_book_context is not None:
        lang_kw["cached_book_context"] = cached_book_context
    if next_chapter_by_index is not None:
        lang_kw["next_chapter_by_index"] = next_chapter_by_index
    if effective_pct != DEFAULT_LOOKAHEAD_PCT:
        lang_kw["lookahead_pct"] = effective_pct

    try:
        batch_chapters, mega_chapters = _partition_fn(
            pending_chapters, source_lang=source_lang
        )
    except TypeError:
        batch_chapters, mega_chapters = _partition_fn(pending_chapters)
    if mega_chapters:
        print(
            f"Skipping {len(mega_chapters)} mega-chapter(s) (> {get_single_shot_char_limit(source_lang)} source chars) from Anthropic batch requests; "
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
                    _chunk_chapters_fn(remaining_after_resume, args.batch_chunk_size)
                    if remaining_after_resume
                    else []
                )
                total_batches = 1 + len(remaining_chunks)
                scout_kw = (
                    {"scout_notes_by_index": scout_notes_by_index}
                    if scout_notes_by_index
                    else {}
                )
                _chunk_fn(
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
                    if _hit_batch_budget_cap(
                        results_by_index,
                        pre_existing_passed_indices,
                        args,
                        "anthropic",
                        pre_existing_records=pre_existing_records,
                        _facade=_facade,
                    ):
                        return
                    _chunk_fn(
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
                if _hit_batch_budget_cap(
                    results_by_index,
                    pre_existing_passed_indices,
                    args,
                    "anthropic",
                    pre_existing_records=pre_existing_records,
                    _facade=_facade,
                ):
                    return
                call_with_optional_facade(_mega_sync_fn, _facade, 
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
    chunks = _chunk_chapters_fn(batch_chapters, args.batch_chunk_size) if batch_chapters else []
    total_batches = len(chunks)
    for batch_num, chunk in enumerate(chunks, start=1):
        if batch_num > 1 and _hit_batch_budget_cap(
            results_by_index,
            pre_existing_passed_indices,
            args,
            "anthropic",
            pre_existing_records=pre_existing_records,
            _facade=_facade,
        ):
            return
        _chunk_fn(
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
    if _hit_batch_budget_cap(
        results_by_index,
        pre_existing_passed_indices,
        args,
        "anthropic",
        pre_existing_records=pre_existing_records,
        _facade=_facade,
    ):
        return
    call_with_optional_facade(_mega_sync_fn, _facade, 
        mega_chapters=mega_chapters,
        bible=bible,
        recap_by_index=recap_by_index,
        results_by_index=results_by_index,
        args=args,
        **scout_kw,
        **lang_kw,
    )
