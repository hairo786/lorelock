"""Checkpoint persistence, markdown/JSON/EPUB output helpers, and cost accounting."""

import importlib.util
import json
import os
import sys
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import app_paths
import llm_client

from .common import (
    BATCH_DISCOUNT,
    FLEX_DISCOUNT,
    INPUT_COST_PER_M,
    MODEL,
    OUTPUT_COST_PER_M,
    _checkpoint_lock,
    resolve_facade_attr,
)

CHECKPOINT_FLUSH_CHAPTERS = 10
CHECKPOINT_FLUSH_SECONDS = 15.0


def checkpoint_journal_path(out_json: Path) -> Path:
    """Return sibling JSONL journal path for incremental crash-safe checkpoints."""
    return out_json.with_name(f"{out_json.name}.journal.jsonl")


def clear_checkpoint_journal(out_json: Path) -> None:
    """Remove the incremental checkpoint journal file if present."""
    jpath = checkpoint_journal_path(out_json)
    if jpath.exists():
        try:
            jpath.unlink()
        except OSError:
            pass


def append_checkpoint_journal_entry(
    out_json: Path,
    record: dict[str, Any],
    *,
    _facade: Any = None,
) -> None:
    """Append a single completed chapter record to the sibling JSONL journal."""
    _lock = resolve_facade_attr(_facade, "_checkpoint_lock", _checkpoint_lock)
    jpath = checkpoint_journal_path(out_json)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with _lock:
        jpath.parent.mkdir(parents=True, exist_ok=True)
        with jpath.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
            fh.flush()


def _iter_checkpoint_journal(out_json: Path) -> list[dict[str, Any]]:
    """Read valid chapter dicts from the sibling JSONL journal, skipping truncated tail lines."""
    jpath = checkpoint_journal_path(out_json)
    if not jpath.is_file():
        return []
    entries: list[dict[str, Any]] = []
    try:
        raw_lines = jpath.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "index" in obj:
            entries.append(obj)
    return entries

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
    *,
    _facade: Any = None,
) -> None:
    """Thread-safely persist subtext scout notes checkpoint."""
    _lock = resolve_facade_attr(_facade, "_checkpoint_lock", _checkpoint_lock)
    with _lock:
        serialized = {str(idx): notes_by_index[idx] for idx in sorted(notes_by_index)}
        _atomic_write_json(path, serialized)

def _compute_provider_tokens_cost(
    toks: dict[str, Any],
    provider: str,
    model: str | None = None,
    *,
    cache_ttl: str = "5m",
    _facade: Any = None,
) -> float:
    """Compute USD cost for a single non-batch token dict on a given provider."""
    _llm = resolve_facade_attr(_facade, "llm_client", llm_client)
    _in_cost = resolve_facade_attr(_facade, "INPUT_COST_PER_M", INPUT_COST_PER_M)
    _out_cost = resolve_facade_attr(_facade, "OUTPUT_COST_PER_M", OUTPUT_COST_PER_M)
    if provider == "local" or not toks:
        return 0.0
    t_in = int(toks.get("input", 0))
    t_out = int(toks.get("output", 0))
    t_thought = int(toks.get("thought", 0))
    if provider == "deepseek":
        t_cached = min(t_in, int(toks.get("cached_input", 0)))
        t_uncached = max(0, t_in - t_cached)
        # DeepSeek completion_tokens (output) already includes reasoning_tokens (thought).
        return (
            (t_uncached / 1_000_000) * _llm.DEEPSEEK_INPUT_COST_PER_M
            + (t_cached / 1_000_000) * _llm.DEEPSEEK_CACHED_INPUT_COST_PER_M
            + (t_out / 1_000_000) * _llm.DEEPSEEK_OUTPUT_COST_PER_M
        )
    if provider == "anthropic":
        ant_est = getattr(_llm, "estimate_anthropic_cost", None)
        if callable(ant_est):
            return float(
                ant_est(
                    model,
                    {
                        "input": t_in,
                        "output": t_out,
                        "cached_input": int(toks.get("cached_input", 0)),
                        "cache_write_input": int(toks.get("cache_write_input", 0)),
                    },
                    batch=False,
                    cache_ttl=cache_ttl,
                )
            )
        ant_rates = _llm.get_anthropic_pricing(model)
        t_cached = min(t_in, int(toks.get("cached_input", 0)))
        t_write = min(max(0, t_in - t_cached), int(toks.get("cache_write_input", 0)))
        t_uncached = max(0, t_in - t_cached - t_write)
        write_rate = (
            ant_rates.get("cache_write_1h", ant_rates["input"] * 2.0)
            if str(cache_ttl or "5m").strip().lower() == "1h"
            else ant_rates["cache_write"]
        )
        return (
            (t_uncached / 1_000_000) * ant_rates["input"]
            + (t_write / 1_000_000) * write_rate
            + (t_cached / 1_000_000) * ant_rates["cache_read"]
            + (t_out / 1_000_000) * ant_rates["output"]
        )
    if provider == "openrouter":
        estimator = getattr(_llm, "estimate_openrouter_cost", None)
        if callable(estimator):
            return float(
                estimator(
                    model,
                    {
                        "input": t_in,
                        "output": t_out,
                        "thought": t_thought,
                        "cached_input": int(toks.get("cached_input", 0)),
                        "cache_write_input": int(toks.get("cache_write_input", 0)),
                    },
                )
            )
        return (
            (t_in / 1_000_000) * 0.50
            + ((t_out + t_thought) / 1_000_000) * 1.50
        )
    if provider == "openai":
        return float(
            _llm.estimate_openai_cost(
                model,
                {
                    "input": t_in,
                    "output": t_out,
                    "thought": t_thought,
                    "cached_input": int(toks.get("cached_input", 0)),
                },
            )
        )
    g_in, g_out = _in_cost, _out_cost
    if _in_cost == INPUT_COST_PER_M and _out_cost == OUTPUT_COST_PER_M:
        gemini_pricer = getattr(_llm, "get_gemini_pricing", None)
        if callable(gemini_pricer):
            g_in, g_out = gemini_pricer(model)
    t_cached = min(t_in, max(0, int(toks.get("cached_input", 0))))
    t_uncached = max(0, t_in - t_cached)
    cached_mult = float(getattr(_llm, "GEMINI_CACHED_INPUT_MULTIPLIER", 0.25))
    return (
        (t_uncached / 1_000_000) * g_in
        + (t_cached / 1_000_000) * (g_in * cached_mult)
        + ((t_out + t_thought) / 1_000_000) * g_out
    )


def _split_heal_tokens_from_sync(
    sync_toks: dict[str, int],
    heal_toks: dict[str, Any],
) -> tuple[dict[str, int], dict[str, int]]:
    """Split clamped heal_tokens out of non-batch sync_toks -> (remaining_sync, clamped_heal)."""
    s_in = max(0, int(sync_toks.get("input", 0)))
    s_cached = min(s_in, max(0, int(sync_toks.get("cached_input", 0))))
    s_write = min(
        max(0, s_in - s_cached), max(0, int(sync_toks.get("cache_write_input", 0)))
    )
    s_out = max(0, int(sync_toks.get("output", 0)))
    s_thought = max(0, int(sync_toks.get("thought", 0)))

    h_in = min(s_in, max(0, int(heal_toks.get("input", 0))))
    h_cached = min(h_in, s_cached, max(0, int(heal_toks.get("cached_input", 0))))
    h_write = min(
        max(0, h_in - h_cached),
        s_write,
        max(0, int(heal_toks.get("cache_write_input", 0))),
    )
    h_out = min(s_out, max(0, int(heal_toks.get("output", 0))))
    h_thought = min(s_thought, max(0, int(heal_toks.get("thought", 0))))

    rem_in = max(0, s_in - h_in)
    rem_cached = min(rem_in, max(0, s_cached - h_cached))
    rem_write = min(max(0, rem_in - rem_cached), max(0, s_write - h_write))
    rem_out = max(0, s_out - h_out)
    rem_thought = max(0, s_thought - h_thought)

    return (
        {
            "input": rem_in,
            "output": rem_out,
            "thought": rem_thought,
            "cached_input": rem_cached,
            "cache_write_input": rem_write,
        },
        {
            "input": h_in,
            "output": h_out,
            "thought": h_thought,
            "cached_input": h_cached,
            "cache_write_input": h_write,
        },
    )


def _compute_cost_usd(
    results: list[dict[str, Any]],
    provider: str = "gemini",
    model: str | None = None,
    service_tier: str = "standard",
    *,
    _facade: Any = None,
) -> float:
    """Estimate USD cost using provider-specific rates (including Flex/Batch discounts and fallback tokens)."""
    _llm = resolve_facade_attr(_facade, "llm_client", llm_client)
    _default_model = resolve_facade_attr(_facade, "MODEL", MODEL)
    _in_cost = resolve_facade_attr(_facade, "INPUT_COST_PER_M", INPUT_COST_PER_M)
    _out_cost = resolve_facade_attr(_facade, "OUTPUT_COST_PER_M", OUTPUT_COST_PER_M)
    _batch_disc = resolve_facade_attr(_facade, "BATCH_DISCOUNT", BATCH_DISCOUNT)
    _flex_disc = resolve_facade_attr(_facade, "FLEX_DISCOUNT", FLEX_DISCOUNT)
    total_cost = 0.0
    ant_rates = (
        _llm.get_anthropic_pricing(model) if provider == "anthropic" else None
    )

    for r in results:
        fb = r.get("fallback")
        if isinstance(fb, dict) and isinstance(fb.get("tokens"), dict):
            total_cost += _compute_provider_tokens_cost(
                fb["tokens"],
                str(fb.get("provider") or "gemini"),
                str(fb.get("model") or _default_model),
                _facade=_facade,
            )
        esc = r.get("escalation")
        if isinstance(esc, dict) and isinstance(esc.get("tokens"), dict):
            total_cost += _compute_provider_tokens_cost(
                esc["tokens"],
                str(esc.get("provider") or "anthropic"),
                str(esc.get("model") or "claude-sonnet-5-5"),
                _facade=_facade,
            )
        scout = r.get("scout")
        if isinstance(scout, dict) and isinstance(scout.get("tokens"), dict):
            scout_prov = str(scout.get("provider") or "local")
            scout_cost = _compute_provider_tokens_cost(
                scout["tokens"],
                scout_prov,
                str(scout.get("model") or _default_model),
                _facade=_facade,
            )
            if scout_prov == "gemini" and str(scout.get("service_tier") or "") == "flex":
                scout_cost *= _flex_disc
            total_cost += scout_cost

        if provider == "local":
            continue

        toks = r.get("tokens", {})
        rec_heal_model = str(r.get("heal_model") or "").strip()
        rec_heal_toks = r.get("heal_tokens") if isinstance(r.get("heal_tokens"), dict) else None
        has_distinct_heal = bool(
            rec_heal_model and rec_heal_toks and rec_heal_model != (model or "")
        )

        if provider in ("deepseek", "openrouter", "openai"):
            if has_distinct_heal and rec_heal_toks is not None:
                rem_toks, clamped_heal = _split_heal_tokens_from_sync(toks, rec_heal_toks)
                total_cost += _compute_provider_tokens_cost(
                    rem_toks, provider, model, _facade=_facade
                )
                total_cost += _compute_provider_tokens_cost(
                    clamped_heal, provider, rec_heal_model, _facade=_facade
                )
            else:
                total_cost += _compute_provider_tokens_cost(
                    toks, provider, model, _facade=_facade
                )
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
            s_out = max(0, t_out - b_out)

            sync_dict = {
                "input": s_in,
                "cached_input": s_cached,
                "cache_write_input": s_write,
                "output": s_out,
                "thought": 0,
            }
            sync_ttl = str(r.get("cache_ttl") or "5m")
            batch_ttl = str(r.get("batch_cache_ttl") or "5m")

            if has_distinct_heal and rec_heal_toks is not None:
                rem_sync, clamped_heal = _split_heal_tokens_from_sync(
                    sync_dict, rec_heal_toks
                )
                sync_cost = _compute_provider_tokens_cost(
                    rem_sync, "anthropic", model, cache_ttl=sync_ttl, _facade=_facade
                ) + _compute_provider_tokens_cost(
                    clamped_heal,
                    "anthropic",
                    rec_heal_model,
                    cache_ttl=sync_ttl,
                    _facade=_facade,
                )
            else:
                sync_cost = _compute_provider_tokens_cost(
                    sync_dict, "anthropic", model, cache_ttl=sync_ttl, _facade=_facade
                )

            ant_est = getattr(_llm, "estimate_anthropic_cost", None)
            if callable(ant_est):
                batch_cost = float(
                    ant_est(
                        model,
                        {
                            "input": b_in,
                            "cached_input": b_cached,
                            "cache_write_input": b_write,
                            "output": b_out,
                        },
                        batch=True,
                        cache_ttl=batch_ttl,
                    )
                )
            else:
                b_write_rate = (
                    ant_rates.get("batch_cache_write_1h", ant_rates["input"])
                    if batch_ttl.strip().lower() == "1h"
                    else ant_rates["batch_cache_write"]
                )
                batch_cost = (
                    (b_uncached / 1_000_000) * ant_rates["batch_input"]
                    + (b_write / 1_000_000) * b_write_rate
                    + (b_cached / 1_000_000) * ant_rates["batch_cache_read"]
                    + (b_out / 1_000_000) * ant_rates["batch_output"]
                )
            total_cost += sync_cost + batch_cost
            continue

        btoks = r.get("batch_tokens", {})
        b_in = int(btoks.get("input", 0))
        b_cached = min(b_in, max(0, int(btoks.get("cached_input", 0))))
        b_uncached = max(0, b_in - b_cached)
        b_out = int(btoks.get("output", 0))
        b_thought = int(btoks.get("thought", 0))

        t_in = int(toks.get("input", 0))
        t_cached = max(0, int(toks.get("cached_input", 0)))
        s_in = max(0, t_in - b_in)
        s_cached = min(s_in, max(0, t_cached - b_cached))
        s_out = max(0, int(toks.get("output", 0)) - b_out)
        s_thought = max(0, int(toks.get("thought", 0)) - b_thought)

        g_in, g_out = _in_cost, _out_cost
        if _in_cost == INPUT_COST_PER_M and _out_cost == OUTPUT_COST_PER_M:
            gemini_pricer = getattr(_llm, "get_gemini_pricing", None)
            if callable(gemini_pricer):
                g_in, g_out = gemini_pricer(model)

        cached_mult = float(getattr(_llm, "GEMINI_CACHED_INPUT_MULTIPLIER", 0.25))
        sync_multiplier = _flex_disc if service_tier == "flex" else 1.0
        sync_dict = {
            "input": s_in,
            "cached_input": s_cached,
            "cache_write_input": 0,
            "output": s_out,
            "thought": s_thought,
        }
        if has_distinct_heal and rec_heal_toks is not None:
            rem_sync, clamped_heal = _split_heal_tokens_from_sync(
                sync_dict, rec_heal_toks
            )
            sync_cost = sync_multiplier * (
                _compute_provider_tokens_cost(rem_sync, "gemini", model, _facade=_facade)
                + _compute_provider_tokens_cost(
                    clamped_heal, "gemini", rec_heal_model, _facade=_facade
                )
            )
        else:
            s_uncached = max(0, s_in - s_cached)
            sync_cost = sync_multiplier * (
                (s_uncached / 1_000_000) * g_in
                + (s_cached / 1_000_000) * (g_in * cached_mult)
                + ((s_out + s_thought) / 1_000_000) * g_out
            )
        batch_cost = _batch_disc * (
            (b_uncached / 1_000_000) * g_in
            + (b_cached / 1_000_000) * (g_in * cached_mult)
            + ((b_out + b_thought) / 1_000_000) * g_out
        )
        total_cost += sync_cost + batch_cost
    return round(total_cost, 6)

def _load_prior_estimated_cost(
    out_json: Path,
    *,
    provider: str | None = None,
    model: str | None = None,
    service_tier: str | None = None,
    _facade: Any = None,
) -> float | None:
    """Return prior estimated_cost_usd from out_json plus any uncheckpointed journal entries."""
    base_cost: float | None = None
    meta: dict[str, Any] = {}
    if out_json.is_file():
        try:
            data = json.loads(out_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("metadata"), dict):
            meta = data["metadata"]
            if meta.get("estimated_cost_usd") is not None:
                try:
                    val = float(meta["estimated_cost_usd"])
                    if val >= 0.0:
                        base_cost = val
                except (TypeError, ValueError):
                    pass

    journal_entries = _iter_checkpoint_journal(out_json)
    journal_by_idx: dict[int, dict[str, Any]] = {}
    for entry in journal_entries:
        journal_by_idx[int(entry["index"])] = entry

    if base_cost is None and not journal_by_idx:
        return None

    journal_cost = 0.0
    if journal_by_idx:
        eff_provider = str(meta.get("provider") or provider or "gemini")
        eff_model = meta.get("model") or model
        eff_tier = str(meta.get("service_tier") or service_tier or "standard")
        journal_cost = _compute_cost_usd(
            list(journal_by_idx.values()),
            provider=eff_provider,
            model=eff_model,
            service_tier=eff_tier,
            _facade=_facade,
        )
    return round((base_cost or 0.0) + journal_cost, 6)

def _compute_partial_run_summary(
    processed_indices: Iterable[int],
    results_by_index: dict[int, dict[str, Any]],
    surgery_indices: set[int],
    pre_tokens_by_index: dict[int, dict[str, Any]],
    *,
    provider: str,
    model: str,
    service_tier: str,
    extra_cost_usd: float = 0.0,
    _facade: Any = None,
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
            delta_rec: dict[str, Any] = {
                "tokens": delta_toks,
                "fallback": p_rec.get("fallback"),
                "escalation": p_rec.get("escalation"),
                "scout": p_rec.get("scout"),
            }
            if p_rec.get("heal_model"):
                delta_rec["heal_model"] = p_rec.get("heal_model")
                delta_rec["heal_tokens"] = dict(delta_toks)
        else:
            delta_toks = dict(p_toks)
            delta_rec = {
                "tokens": delta_toks,
                "batch_tokens": p_rec.get("batch_tokens"),
                "fallback": p_rec.get("fallback"),
                "escalation": p_rec.get("escalation"),
                "scout": p_rec.get("scout"),
            }
            if not isinstance(delta_rec["batch_tokens"], dict):
                delta_rec.pop("batch_tokens", None)
            elif p_rec.get("batch_cache_ttl"):
                delta_rec["batch_cache_ttl"] = p_rec.get("batch_cache_ttl")
            if p_rec.get("cache_ttl"):
                delta_rec["cache_ttl"] = p_rec.get("cache_ttl")
            if p_rec.get("heal_model") and isinstance(p_rec.get("heal_tokens"), dict):
                delta_rec["heal_model"] = p_rec.get("heal_model")
                delta_rec["heal_tokens"] = dict(p_rec["heal_tokens"])
        run_delta_records.append(delta_rec)

    base_cost = _compute_cost_usd(
        run_delta_records,
        provider=provider,
        model=model,
        service_tier=service_tier,
        _facade=_facade,
    )
    return {
        "input": sum(int(r["tokens"].get("input", 0)) for r in run_delta_records),
        "output": sum(int(r["tokens"].get("output", 0)) for r in run_delta_records),
        "thought": sum(int(r["tokens"].get("thought", 0)) for r in run_delta_records),
        "cached_input": sum(int(r["tokens"].get("cached_input", 0)) for r in run_delta_records),
        "cache_write_input": sum(
            int(r["tokens"].get("cache_write_input", 0)) for r in run_delta_records
        ),
        "cost_usd": round(base_cost + max(0.0, float(extra_cost_usd or 0.0)), 6),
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
    budget_paused: bool = False,
    max_cost_usd: float | None = None,
    extra_cost_usd: float = 0.0,
    scout_summary: dict[str, Any] | None = None,
    *,
    _facade: Any = None,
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
            else round(
                _compute_cost_usd(
                    sorted_results,
                    provider=provider,
                    model=model,
                    service_tier=service_tier,
                    _facade=_facade,
                )
                + max(0.0, float(extra_cost_usd or 0.0)),
                6,
            )
        ),
    }
    if budget_paused:
        metadata_payload["budget_paused"] = True
    if max_cost_usd is not None:
        metadata_payload["max_cost_usd"] = round(float(max_cost_usd), 6)
    if isinstance(scout_summary, dict) and scout_summary.get("tokens"):
        metadata_payload["scout_summary"] = scout_summary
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
    budget_paused: bool = False,
    max_cost_usd: float | None = None,
    extra_cost_usd: float = 0.0,
    scout_summary: dict[str, Any] | None = None,
    *,
    _facade: Any = None,
) -> dict[str, Any]:
    """Thread-safely persist current translation results to out_json."""
    _lock = resolve_facade_attr(_facade, "_checkpoint_lock", _checkpoint_lock)
    with _lock:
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
            budget_paused=budget_paused,
            max_cost_usd=max_cost_usd,
            extra_cost_usd=extra_cost_usd,
            scout_summary=scout_summary,
            _facade=_facade,
        )
        _atomic_write_json(out_json, payload)
        clear_checkpoint_journal(out_json)
        return payload

def load_passing_checkpoint(out_json: Path) -> dict[int, dict[str, Any]]:
    """Load already-passing chapter translations from an existing --out-json checkpoint."""
    all_records: dict[int, dict[str, Any]] = {}
    if out_json.is_file():
        try:
            data = json.loads(out_json.read_text(encoding="utf-8"))
        except Exception:
            data = None
        chapters = data.get("chapters", []) if isinstance(data, dict) else []
        if isinstance(chapters, list):
            for ch in chapters:
                if isinstance(ch, dict) and "index" in ch:
                    all_records[int(ch["index"])] = ch

    for j_ch in _iter_checkpoint_journal(out_json):
        all_records[int(j_ch["index"])] = j_ch

    if not all_records:
        return {}

    passing: dict[int, dict[str, Any]] = {}
    for idx, ch in all_records.items():
        status = ch.get("qa_status")
        issues = ch.get("qa_issues", [])
        translation = str(ch.get("translation", "")).strip()
        if status in ("passed_first_try", "auto_healed") and not issues and translation:
            if "initial_qa_issues" not in ch:
                ch["initial_qa_issues"] = list(issues)
            passing[idx] = ch
    return passing

def load_all_checkpoint(out_json: Path) -> dict[int, dict[str, Any]]:
    """Load all existing chapter records from --out-json regardless of QA status."""
    loaded: dict[int, dict[str, Any]] = {}
    if out_json.is_file():
        data = json.loads(out_json.read_text(encoding="utf-8"))
        chapters = data.get("chapters", []) if isinstance(data, dict) else []
        if isinstance(chapters, list):
            for ch in chapters:
                if isinstance(ch, dict) and "index" in ch:
                    loaded[int(ch["index"])] = dict(ch)

    for j_ch in _iter_checkpoint_journal(out_json):
        loaded[int(j_ch["index"])] = dict(j_ch)

    return loaded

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
    exporter_path = Path(__file__).resolve().parent.parent / "04_export_epub.py"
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
