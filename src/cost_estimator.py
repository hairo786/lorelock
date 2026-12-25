"""Token & USD cost estimator for LoreLock Pass 1, Pass 2, and optional extras."""

from __future__ import annotations

import importlib
import json
import re
import sys
from pathlib import Path
from typing import Any

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import lang_profiles
import llm_client

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_INPUT_COST_PER_M = 0.75
GEMINI_OUTPUT_COST_PER_M = 3.75
GEMINI_3_8_FLASH_STANDARD_INPUT_COST_PER_M = llm_client.GEMINI_3_8_FLASH_STANDARD_INPUT_COST_PER_M
GEMINI_3_8_FLASH_STANDARD_OUTPUT_COST_PER_M = llm_client.GEMINI_3_8_FLASH_STANDARD_OUTPUT_COST_PER_M
GEMINI_3_8_FLASH_LITE_INPUT_COST_PER_M = llm_client.GEMINI_3_8_FLASH_LITE_INPUT_COST_PER_M
GEMINI_3_8_FLASH_LITE_OUTPUT_COST_PER_M = llm_client.GEMINI_3_8_FLASH_LITE_OUTPUT_COST_PER_M
GEMINI_DISCOUNT_MULTIPLIER = 0.5
get_gemini_pricing = llm_client.get_gemini_pricing

PASS1_ANCHOR_CHAPTER_CAP = 50
DEFAULT_HANZI_PER_CHAPTER = 2000
ANTHROPIC_EST_CACHE_READ_SHARE = 0.30
ANTHROPIC_EST_CACHE_WRITE_SHARE = 0.05

_HANZI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")

# Per-source-char token multipliers: (pass1_in, pass2_in, pass2_out, scout_in, esc_out)
_SOURCE_LANG_TOKEN_RATES: dict[str, tuple[float, float, float, float, float]] = {
    "zh": (1.35, 1.30, 1.60, 1.15, 1.55),
    "ja": (0.85, 0.82, 0.95, 0.75, 0.92),
    "ko": (1.05, 1.00, 1.15, 0.90, 1.12),
    "ru": (0.48, 0.46, 0.42, 0.42, 0.42),
    "ar": (0.48, 0.46, 0.42, 0.42, 0.42),
}
_LATIN_TOKEN_RATES: tuple[float, float, float, float, float] = (
    0.28,
    0.28,
    0.30,
    0.26,
    0.30,
)


def _token_rates_for_source_lang(
    source_lang: str = "zh",
) -> tuple[str, tuple[float, float, float, float, float]]:
    """Return normalized source_lang code and per-char token multipliers."""
    norm = lang_profiles.normalize_source_lang(source_lang)
    effective = "zh" if norm == "auto" else norm
    return effective, _SOURCE_LANG_TOKEN_RATES.get(effective, _LATIN_TOKEN_RATES)


def _default_chars_per_chapter(source_lang: str = "zh") -> int:
    """Return typical source-character count per chapter scaled by language char density."""
    effective, rates = _token_rates_for_source_lang(source_lang)
    if effective == "zh":
        return DEFAULT_HANZI_PER_CHAPTER
    zh_rate = _SOURCE_LANG_TOKEN_RATES["zh"][1]
    lang_rate = max(0.05, rates[1])
    return max(
        DEFAULT_HANZI_PER_CHAPTER,
        int(round(DEFAULT_HANZI_PER_CHAPTER * (zh_rate / lang_rate))),
    )


def _validate_slug_dir(base_dir: Path, slug: str) -> Path:
    """Validate slug format and ensure resolved path stays strictly inside base_dir."""
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise ValueError(f"Invalid book slug: {slug!r}")
    base_resolved = base_dir.resolve()
    target = (base_dir / slug).resolve()
    if not target.is_relative_to(base_resolved) or target == base_resolved:
        raise ValueError(f"Path traversal detected for slug: {slug!r}")
    return target


def _resolve_provider_models(
    provider: str,
    pass1_anchor_model: str | None,
    pass1_worker_model: str | None,
    pass2_model: str | None,
) -> tuple[str, str, str]:
    """Resolve effective Pass 1 anchor, Pass 1 worker, and Pass 2 model names."""
    prov = (provider or "anthropic").strip().lower()
    if prov == "anthropic":
        anchor = (pass1_anchor_model or "claude-sonnet-5-5").strip()
        worker = (pass1_worker_model or "claude-haiku-5-5").strip()
        p2 = (pass2_model or "claude-haiku-5-5").strip()
        return anchor, worker, p2
    if prov == "gemini":
        default_m = GEMINI_MODEL
        return (
            (pass1_anchor_model or default_m).strip(),
            (pass1_worker_model or default_m).strip(),
            (pass2_model or default_m).strip(),
        )
    if prov in ("deepseek", "local", "openrouter", "openai"):
        default_m = llm_client.DEFAULT_MODELS[prov]
        return (
            (pass1_anchor_model or default_m).strip(),
            (pass1_worker_model or default_m).strip(),
            (pass2_model or default_m).strip(),
        )
    raise ValueError(f"Unsupported provider: {provider!r}")


def _price_tokens(
    provider: str,
    model: str,
    in_tokens: int,
    out_tokens: int,
    *,
    batch: bool = False,
    service_tier: str = "standard",
    prompt_cache: bool = True,
    cache_ttl: str | None = None,
) -> float:
    """Compute USD cost for (in_tokens, out_tokens) on the given provider/model/tier."""
    if in_tokens <= 0 and out_tokens <= 0:
        return 0.0
    prov = provider.lower()
    if prov == "local":
        return 0.0
    if prov == "deepseek":
        # Assume modest system-prompt cache hit (~15%) on repeated calls
        cached = int(in_tokens * 0.15)
        uncached = max(0, in_tokens - cached)
        return (
            (uncached / 1_000_000.0) * llm_client.DEEPSEEK_INPUT_COST_PER_M
            + (cached / 1_000_000.0) * llm_client.DEEPSEEK_CACHED_INPUT_COST_PER_M
            + (out_tokens / 1_000_000.0) * llm_client.DEEPSEEK_OUTPUT_COST_PER_M
        )
    if prov == "anthropic":
        if prompt_cache and in_tokens > 0:
            cached = int(round(in_tokens * ANTHROPIC_EST_CACHE_READ_SHARE))
            cache_write = int(round(in_tokens * ANTHROPIC_EST_CACHE_WRITE_SHARE))
            if cached + cache_write > in_tokens:
                cache_write = max(0, in_tokens - cached)
            eff_ttl = cache_ttl if cache_ttl is not None else ("1h" if batch else "5m")
            return llm_client.estimate_anthropic_cost(
                model,
                {
                    "input": in_tokens,
                    "cached_input": cached,
                    "cache_write_input": cache_write,
                    "output": out_tokens,
                },
                batch=batch,
                cache_ttl=eff_ttl,
            )
        return llm_client.estimate_anthropic_cost(
            model,
            {"input": in_tokens, "output": out_tokens},
            batch=batch,
            cache_ttl=cache_ttl or "5m",
        )
    if prov == "openrouter":
        return llm_client.estimate_openrouter_cost(
            model,
            {"input": in_tokens, "output": out_tokens},
        )
    if prov == "openai":
        cached = int(in_tokens * 0.15)
        return llm_client.estimate_openai_cost(
            model,
            {"input": in_tokens, "cached_input": cached, "output": out_tokens},
        )
    # Gemini family (supports flash-lite, pro, and date-aware 3.8-flash pricing)
    g_in, g_out = (
        get_gemini_pricing(model)
        if GEMINI_INPUT_COST_PER_M == 0.75 and GEMINI_OUTPUT_COST_PER_M == 3.75
        else (GEMINI_INPUT_COST_PER_M, GEMINI_OUTPUT_COST_PER_M)
    )
    mult = GEMINI_DISCOUNT_MULTIPLIER if (batch or service_tier == "flex") else 1.0
    return mult * (
        (in_tokens / 1_000_000.0) * g_in
        + (out_tokens / 1_000_000.0) * g_out
    )


def estimate_cost(
    *,
    chapters_count: int,
    total_hanzi: int,
    provider: str = "anthropic",
    pass1_worker_model: str | None = None,
    pass1_anchor_model: str | None = None,
    pass2_model: str | None = None,
    batch: bool = True,
    service_tier: str = "standard",
    subtext_scout: bool = False,
    literary_escalation: bool = False,
    escalation_provider: str | None = None,
    escalation_model: str | None = None,
    prompt_cache: bool = True,
    source_lang: str = "zh",
) -> dict[str, Any]:
    """Estimate Pass 1, Pass 2, and optional extra token usage and USD cost."""
    chapters = max(0, int(chapters_count))
    hanzi = max(0, int(total_hanzi))
    prov = (provider or "anthropic").strip().lower()
    tier = (service_tier or "standard").strip().lower()
    if tier not in ("standard", "flex"):
        raise ValueError(f"Unsupported service_tier: {service_tier!r}")
    resolved_source_lang, (
        p1_in_rate,
        p2_in_rate,
        p2_out_rate,
        scout_in_rate,
        esc_out_rate,
    ) = _token_rates_for_source_lang(source_lang)

    anchor_model, worker_model, p2_model = _resolve_provider_models(
        prov, pass1_anchor_model, pass1_worker_model, pass2_model
    )

    if chapters == 0 or hanzi == 0:
        return {
            "chapters_count": chapters,
            "total_hanzi": hanzi,
            "source_lang": resolved_source_lang,
            "provider": prov,
            "batch": bool(batch),
            "service_tier": tier,
            "models": {
                "pass1_anchor": anchor_model,
                "pass1_worker": worker_model,
                "pass2": p2_model,
            },
            "tokens": {
                "pass1_input": 0,
                "pass1_output": 0,
                "pass2_input": 0,
                "pass2_output": 0,
                "extras_input": 0,
                "extras_output": 0,
            },
            "costs_usd": {
                "pass1": 0.0,
                "pass2": 0.0,
                "subtext_scout": 0.0,
                "literary_escalation": 0.0,
                "total": 0.0,
            },
        }

    # Pass 1 token estimation (Story Bible extraction + delta context + lint/recap overhead)
    pass1_input = int(round(hanzi * p1_in_rate + chapters * 320))
    pass1_output = int(round(chapters * 260 + 1800))

    anchor_chapters = min(chapters, PASS1_ANCHOR_CHAPTER_CAP)
    anchor_share = anchor_chapters / chapters
    anchor_in = int(round(pass1_input * anchor_share))
    anchor_out = int(round(pass1_output * anchor_share))
    worker_in = max(0, pass1_input - anchor_in)
    worker_out = max(0, pass1_output - anchor_out)

    # Pass 1 runs synchronously in 02_story_bible.py (batch discount applies to Pass 2)
    pass1_cost = _price_tokens(
        prov,
        anchor_model,
        anchor_in,
        anchor_out,
        batch=False,
        service_tier=tier,
        prompt_cache=prompt_cache,
    ) + _price_tokens(
        prov,
        worker_model,
        worker_in,
        worker_out,
        batch=False,
        service_tier=tier,
        prompt_cache=prompt_cache,
    )

    # Pass 2 token estimation (prompt + matched bible + ~10% QA auto-heal retry factor)
    pass2_input = int(round(hanzi * p2_in_rate + chapters * 1850))
    pass2_output = int(round(hanzi * p2_out_rate))

    # In batch mode, initial pass (~90%) uses batch rates and QA auto-heal (~10%) runs live
    if batch and prov in ("anthropic", "gemini"):
        heal_share = 0.10
        batch_in = int(round(pass2_input * (1.0 - heal_share)))
        batch_out = int(round(pass2_output * (1.0 - heal_share)))
        live_in = max(0, pass2_input - batch_in)
        live_out = max(0, pass2_output - batch_out)
        pass2_cost = _price_tokens(
            prov,
            p2_model,
            batch_in,
            batch_out,
            batch=True,
            service_tier=tier,
            prompt_cache=prompt_cache,
        ) + _price_tokens(
            prov,
            p2_model,
            live_in,
            live_out,
            batch=False,
            service_tier=tier,
            prompt_cache=prompt_cache,
        )
    else:
        pass2_cost = _price_tokens(
            prov,
            p2_model,
            pass2_input,
            pass2_output,
            batch=False,
            service_tier=tier,
            prompt_cache=prompt_cache,
        )

    # Optional extras
    extras_input = 0
    extras_output = 0
    scout_cost = 0.0
    escalation_cost = 0.0

    if subtext_scout:
        s_in = int(round(hanzi * scout_in_rate + chapters * 450))
        s_out = int(round(chapters * 180))
        extras_input += s_in
        extras_output += s_out
        scout_cost = _price_tokens(
            prov,
            worker_model,
            s_in,
            s_out,
            batch=False,
            service_tier=tier,
            prompt_cache=prompt_cache,
        )

    if literary_escalation:
        # Surgical escalation touches ~12% of total source chars
        esc_hanzi = max(200, int(round(hanzi * 0.12)))
        esc_calls = max(1, round(chapters * 0.20))
        e_in = int(round(esc_hanzi * p2_in_rate + esc_calls * 650))
        e_out = int(round(esc_hanzi * esc_out_rate))
        extras_input += e_in
        extras_output += e_out
        if escalation_provider is not None and str(escalation_provider).strip():
            esc_provider = str(escalation_provider).strip().lower()
            if esc_provider not in llm_client.PROVIDERS:
                raise ValueError(
                    f"Unsupported escalation_provider: {escalation_provider!r}"
                )
        else:
            esc_provider = "local" if prov == "local" else "anthropic"
        if escalation_model is not None and str(escalation_model).strip():
            esc_model = str(escalation_model).strip()
        elif esc_provider == "local" and prov == "local":
            esc_model = worker_model
        else:
            esc_model = llm_client.resolve_model(esc_provider, None)
        esc_tier = tier if esc_provider == "gemini" else "standard"
        escalation_cost = _price_tokens(
            esc_provider,
            esc_model,
            e_in,
            e_out,
            batch=False,
            service_tier=esc_tier,
            prompt_cache=prompt_cache,
        )

    pass1_usd = round(pass1_cost, 4)
    pass2_usd = round(pass2_cost, 4)
    scout_usd = round(scout_cost, 4)
    esc_usd = round(escalation_cost, 4)
    total_usd = round(pass1_cost + pass2_cost + scout_cost + escalation_cost, 4)

    return {
        "chapters_count": chapters,
        "total_hanzi": hanzi,
        "source_lang": resolved_source_lang,
        "provider": prov,
        "batch": bool(batch),
        "service_tier": tier,
        "models": {
            "pass1_anchor": anchor_model,
            "pass1_worker": worker_model,
            "pass2": p2_model,
        },
        "tokens": {
            "pass1_input": pass1_input,
            "pass1_output": pass1_output,
            "pass2_input": pass2_input,
            "pass2_output": pass2_output,
            "extras_input": extras_input,
            "extras_output": extras_output,
        },
        "costs_usd": {
            "pass1": pass1_usd,
            "pass2": pass2_usd,
            "subtext_scout": scout_usd,
            "literary_escalation": esc_usd,
            "total": total_usd,
        },
    }


def estimate_book_cost(
    work_dir: Path, raw_dir: Path, slug: str, **opts: Any
) -> dict[str, Any]:
    """Estimate cost for a specific book from work/<slug>/chapters.json or raw/<slug>/<slug>.txt."""
    work_book_dir = _validate_slug_dir(work_dir, slug)
    raw_book_dir = _validate_slug_dir(raw_dir, slug)

    chapters_json = work_book_dir / "chapters.json"
    chapters_count = 0
    total_hanzi = 0
    source = ""
    inferred_source_lang: str | None = None
    explicit_source_lang = opts.get("source_lang")

    if chapters_json.is_file():
        chapters = json.loads(chapters_json.read_text(encoding="utf-8"))
        if not isinstance(chapters, list):
            raise ValueError(f"Expected list in {chapters_json}")
        chapters_count = len(chapters)
        for ch in chapters:
            if not isinstance(ch, dict):
                continue
            if inferred_source_lang is None and ch.get("source_lang"):
                cand = lang_profiles.normalize_source_lang(str(ch.get("source_lang")))
                if cand != "auto":
                    inferred_source_lang = cand
            hc = ch.get("source_char_count")
            if hc is None:
                hc = ch.get("hanzi_count")
            if hc is not None:
                total_hanzi += int(hc)
            else:
                ch_lang = inferred_source_lang or (
                    lang_profiles.normalize_source_lang(str(explicit_source_lang))
                    if explicit_source_lang
                    else "zh"
                )
                if ch_lang in ("zh", "auto"):
                    total_hanzi += len(_HANZI_RE.findall(str(ch.get("text", ""))))
                else:
                    total_hanzi += lang_profiles.count_source_chars(
                        str(ch.get("text", "")), ch_lang
                    )
        source = "chapters.json"
    else:
        raw_txt = raw_book_dir / f"{slug}.txt"
        if not raw_txt.is_file():
            candidates = sorted(raw_book_dir.glob("*.txt")) if raw_book_dir.is_dir() else []
            if not candidates:
                raise FileNotFoundError(
                    f"Neither {chapters_json} nor {raw_txt} exists for slug {slug!r}"
                )
            raw_txt = candidates[0]

        ingest_mod = importlib.import_module("01_ingest")
        decoded, _ = ingest_mod.decode_raw_bytes(raw_txt.read_bytes())
        inferred_source_lang = lang_profiles.detect_source_language(decoded)
        eff_lang = (
            lang_profiles.normalize_source_lang(str(explicit_source_lang))
            if explicit_source_lang
            else inferred_source_lang
        )
        if eff_lang == "auto":
            eff_lang = inferred_source_lang
        total_hanzi = (
            ingest_mod.count_hanzi(decoded)
            if eff_lang == "zh"
            else lang_profiles.count_source_chars(decoded, eff_lang)
        )
        profile_hdr_re = lang_profiles.get_language_profile(eff_lang).chapter_header_re
        header_hits = sum(
            1
            for ln in decoded.splitlines()
            if profile_hdr_re.match(ln.strip())
            or ingest_mod.CHAPTER_HEADER_RE.match(ln.strip())
        )
        if header_hits > 0:
            chapters_count = header_hits
        elif total_hanzi > 0:
            chapters_count = max(
                1, round(total_hanzi / _default_chars_per_chapter(eff_lang))
            )
        else:
            chapters_count = 0
        source = raw_txt.name

    call_opts = dict(opts)
    if "source_lang" not in call_opts and inferred_source_lang is not None:
        call_opts["source_lang"] = inferred_source_lang

    result = estimate_cost(
        chapters_count=chapters_count,
        total_hanzi=total_hanzi,
        **call_opts,
    )
    result["slug"] = slug
    result["source"] = source
    return result


def estimate_all_profiles(
    chapters_count: int,
    total_hanzi: int,
    *,
    subtext_scout: bool = False,
    literary_escalation: bool = False,
    escalation_provider: str | None = None,
    escalation_model: str | None = None,
    prompt_cache: bool = True,
    source_lang: str = "zh",
) -> list[dict[str, Any]]:
    """Compare estimated cost across all supported LoreLock execution profiles."""
    profiles: list[tuple[str, str, dict[str, Any]]] = [
        (
            "anthropic_hybrid_batch",
            "Anthropic Hybrid Batch (Sonnet 5.5 Anchor + Haiku 5.5)",
            {
                "provider": "anthropic",
                "pass1_anchor_model": "claude-sonnet-5-5",
                "pass1_worker_model": "claude-haiku-5-5",
                "pass2_model": "claude-haiku-5-5",
                "batch": True,
                "service_tier": "standard",
            },
        ),
        (
            "anthropic_live",
            "Anthropic Live (Sonnet 5.5 Anchor + Haiku 5.5)",
            {
                "provider": "anthropic",
                "pass1_anchor_model": "claude-sonnet-5-5",
                "pass1_worker_model": "claude-haiku-5-5",
                "pass2_model": "claude-haiku-5-5",
                "batch": False,
                "service_tier": "standard",
            },
        ),
        (
            "gemini_flex",
            "Gemini 3.8 Flash Flex (50% Discount)",
            {
                "provider": "gemini",
                "pass1_anchor_model": GEMINI_MODEL,
                "pass1_worker_model": GEMINI_MODEL,
                "pass2_model": GEMINI_MODEL,
                "batch": False,
                "service_tier": "flex",
            },
        ),
        (
            "gemini_batch",
            "Gemini 3.8 Flash Batch (50% Discount)",
            {
                "provider": "gemini",
                "pass1_anchor_model": GEMINI_MODEL,
                "pass1_worker_model": GEMINI_MODEL,
                "pass2_model": GEMINI_MODEL,
                "batch": True,
                "service_tier": "standard",
            },
        ),
        (
            "gemini_standard",
            "Gemini 3.8 Flash Standard",
            {
                "provider": "gemini",
                "pass1_anchor_model": GEMINI_MODEL,
                "pass1_worker_model": GEMINI_MODEL,
                "pass2_model": GEMINI_MODEL,
                "batch": False,
                "service_tier": "standard",
            },
        ),
        (
            "deepseek",
            "DeepSeek Flash",
            {
                "provider": "deepseek",
                "pass1_anchor_model": "deepseek-flash",
                "pass1_worker_model": "deepseek-flash",
                "pass2_model": "deepseek-flash",
                "batch": False,
                "service_tier": "standard",
            },
        ),
    ]

    comparisons: list[dict[str, Any]] = []
    for profile_id, profile_name, opts in profiles:
        est = estimate_cost(
            chapters_count=chapters_count,
            total_hanzi=total_hanzi,
            subtext_scout=subtext_scout,
            literary_escalation=literary_escalation,
            escalation_provider=escalation_provider,
            escalation_model=escalation_model,
            prompt_cache=prompt_cache,
            source_lang=source_lang,
            **opts,
        )
        est["profile_id"] = profile_id
        est["profile"] = profile_name
        comparisons.append(est)
    return comparisons
