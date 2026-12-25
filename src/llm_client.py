"""Shared multi-provider LLM client helpers (Gemini, DeepSeek, OpenAI, local OpenAI-compatible, Anthropic, OpenRouter)."""

import json
import os
import random
import re
import sys
import threading
import time
import weakref
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

import anthropic
from anthropic import Anthropic
import openai
from openai import OpenAI
from pydantic import BaseModel, ValidationError

try:
    import httpx
except ImportError:  # pragma: no cover - httpx ships with openai, fallback stays float
    httpx = None  # type: ignore[assignment]

PROVIDERS = ("gemini", "deepseek", "local", "anthropic", "openrouter", "openai")

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-3.8-flash",
    "deepseek": "deepseek-flash",
    "local": "qwen3.5-9b",
    "anthropic": "claude-sonnet-5-5",
    "openrouter": "google/gemini-3.8-flash",
    "openai": "gpt-5-mini",
}

DEFAULT_BASE_URLS: dict[str, str] = {
    "deepseek": "https://api.deepseek.com",
    "local": "http://127.0.0.1:8080/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "openai": "https://api.openai.com/v1",
}

DEEPSEEK_INPUT_COST_PER_M = 0.15
DEEPSEEK_CACHED_INPUT_COST_PER_M = 0.003
DEEPSEEK_OUTPUT_COST_PER_M = 0.60

DEEPSEEK_PRICING: dict[str, dict[str, float]] = {
    "deepseek-flash": {
        "input": DEEPSEEK_INPUT_COST_PER_M,
        "cached_input": DEEPSEEK_CACHED_INPUT_COST_PER_M,
        "output": DEEPSEEK_OUTPUT_COST_PER_M,
    },
    "deepseek-v4.1-flash": {
        "input": 0.10,
        "cached_input": 0.003,
        "output": 0.40,
    },
    "deepseek-v4-pro": {
        "input": 1.32,
        "cached_input": 0.132,
        "output": 3.96,
        "offpeak_input": 0.66,
        "offpeak_cached_input": 0.066,
        "offpeak_output": 1.98,
    },
}

GEMINI_3_8_FLASH_INPUT_COST_PER_M = 0.75
GEMINI_3_8_FLASH_OUTPUT_COST_PER_M = 3.75
GEMINI_3_8_FLASH_STANDARD_INPUT_COST_PER_M = 1.50
GEMINI_3_8_FLASH_STANDARD_OUTPUT_COST_PER_M = 7.50
GEMINI_3_8_FLASH_LITE_INPUT_COST_PER_M = 0.25
GEMINI_3_8_FLASH_LITE_OUTPUT_COST_PER_M = 1.50
GEMINI_3_1_FLASH_LITE_INPUT_COST_PER_M = 0.25
GEMINI_3_1_FLASH_LITE_OUTPUT_COST_PER_M = 1.50
GEMINI_4_HYDROGEN_INPUT_COST_PER_M = 1.50
GEMINI_4_HYDROGEN_OUTPUT_COST_PER_M = 7.50
GEMINI_4_NEON_INPUT_COST_PER_M = 3.00
GEMINI_4_NEON_OUTPUT_COST_PER_M = 15.00
GEMINI_4_CARBON_INPUT_COST_PER_M = 4.00
GEMINI_4_CARBON_OUTPUT_COST_PER_M = 20.00
GEMINI_PRO_INPUT_COST_PER_M = 1.25
GEMINI_PRO_OUTPUT_COST_PER_M = 10.00
GEMINI_CACHED_INPUT_MULTIPLIER = 0.25
GEMINI_3_8_STANDARD_EFFECTIVE_DATE = datetime(2027, 1, 1, tzinfo=timezone.utc)

OPENAI_PRICING: dict[str, dict[str, float]] = {
    "gpt-6.3-astra": {"input": 8.00, "cached_input": 2.00, "output": 40.00},
    "gpt-6.2-sol": {"input": 2.00, "cached_input": 0.50, "output": 10.00},
    "gpt-6.1-terra": {"input": 0.50, "cached_input": 0.125, "output": 2.50},
    "gpt-6-luna": {"input": 0.10, "cached_input": 0.025, "output": 0.50},
    "gpt-5-nano": {"input": 0.05, "cached_input": 0.0125, "output": 0.40},
    "gpt-5-mini": {"input": 0.25, "cached_input": 0.0625, "output": 2.00},
    "gpt-5": {"input": 1.25, "cached_input": 0.3125, "output": 10.00},
    "gpt-4.1-nano": {"input": 0.10, "cached_input": 0.025, "output": 0.40},
    "gpt-4.1-mini": {"input": 0.40, "cached_input": 0.10, "output": 1.60},
    "gpt-4.1": {"input": 2.00, "cached_input": 0.50, "output": 8.00},
    "gpt-4o-mini": {"input": 0.15, "cached_input": 0.075, "output": 0.60},
    "gpt-4o": {"input": 2.50, "cached_input": 1.25, "output": 10.00},
}

OPENROUTER_DEFAULT_INPUT_COST_PER_M = 0.75
OPENROUTER_DEFAULT_OUTPUT_COST_PER_M = 3.75
OPENROUTER_CACHED_INPUT_MULTIPLIER = 0.10
OPENROUTER_CACHE_WRITE_MULTIPLIER = 1.25
OPENROUTER_HEADERS: dict[str, str] = {
    "HTTP-Referer": "https://github.com/hairo786/lorelock",
    "X-Title": "LoreLock Studio",
}

ANTHROPIC_PROSE_MAX_TOKENS = 16384
ANTHROPIC_PROSE_RETRY_MAX_TOKENS = 32768
ANTHROPIC_JSON_MAX_TOKENS = 32768
ANTHROPIC_STREAMING_TOKEN_THRESHOLD = 16384
ANTHROPIC_JSON_RETRY_MAX_TOKENS = 65536
MAX_ANTHROPIC_TRUNCATION_RETRIES = 2

ANTHROPIC_EFFORT_MAP: dict[str, str] = {
    "LOW": "low",
    "MEDIUM": "medium",
    "HIGH": "high",
}
ANTHROPIC_EFFORT_STEP_DOWN: dict[str, str] = {
    "high": "medium",
    "medium": "low",
    "low": "low",
}

ANTHROPIC_PRICING: dict[str, dict[str, float]] = {
    "claude-haiku-5-5": {
        "input": 0.10,
        "output": 0.50,
        "batch_input": 0.05,
        "batch_output": 0.25,
        "cache_write": 0.125,
        "batch_cache_write": 0.0625,
        "cache_write_1h": 0.20,
        "batch_cache_write_1h": 0.10,
        "cache_read": 0.01,
        "batch_cache_read": 0.005,
    },
    "claude-sonnet-5-5": {
        "input": 2.00,
        "output": 10.00,
        "batch_input": 1.00,
        "batch_output": 5.00,
        "cache_write": 2.50,
        "batch_cache_write": 1.25,
        "cache_write_1h": 4.00,
        "batch_cache_write_1h": 2.00,
        "cache_read": 0.10,
        "batch_cache_read": 0.05,
    },
    "claude-sonnet-5-6": {
        "input": 2.00,
        "output": 10.00,
        "batch_input": 1.00,
        "batch_output": 5.00,
        "cache_write": 2.50,
        "batch_cache_write": 1.25,
        "cache_write_1h": 4.00,
        "batch_cache_write_1h": 2.00,
        "cache_read": 0.10,
        "batch_cache_read": 0.05,
    },
    "claude-opus-5-5": {
        "input": 4.00,
        "output": 20.00,
        "batch_input": 2.00,
        "batch_output": 10.00,
        "cache_write": 5.00,
        "batch_cache_write": 2.50,
        "cache_write_1h": 8.00,
        "batch_cache_write_1h": 4.00,
        "cache_read": 0.20,
        "batch_cache_read": 0.10,
    },
    "claude-opus-5-6": {
        "input": 4.00,
        "output": 20.00,
        "batch_input": 2.00,
        "batch_output": 10.00,
        "cache_write": 5.00,
        "batch_cache_write": 2.50,
        "cache_write_1h": 8.00,
        "batch_cache_write_1h": 4.00,
        "cache_read": 0.20,
        "batch_cache_read": 0.10,
    },
    "claude-fable-5-2": {
        "input": 8.00,
        "output": 40.00,
        "batch_input": 4.00,
        "batch_output": 20.00,
        "cache_write": 10.00,
        "batch_cache_write": 5.00,
        "cache_write_1h": 16.00,
        "batch_cache_write_1h": 8.00,
        "cache_read": 0.80,
        "batch_cache_read": 0.40,
    },
}

MAX_API_BACKOFF_ATTEMPTS = 5
DEEPSEEK_REQUEST_TIMEOUT_SECONDS = 150.0
LOCAL_REQUEST_TIMEOUT_SECONDS = 600.0
OPENAI_CONNECT_TIMEOUT_SECONDS = 15.0
OPENAI_SDK_MAX_RETRIES = 1

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_UNMATCHED_CLOSE_THINK_RE = re.compile(r"^.*</think>", re.DOTALL | re.IGNORECASE)
FENCE_START_RE = re.compile(r"^```[a-zA-Z0-9_-]*\n")
FENCE_END_RE = re.compile(r"\n```$")

T = TypeVar("T", bound=BaseModel)

_thread_local = threading.local()
_PROVIDER_COOLDOWN_LOCK = threading.Lock()
_PROVIDER_COOLDOWN_UNTIL: dict[str, float] = {}
MAX_SHARED_RATE_LIMIT_WAIT_SECONDS = 15.0

_CLIENT_THINK_LOCK = threading.RLock()
_CLIENT_THINK_MODES: dict[int, dict[tuple[str, bool], str]] = {}
_CLIENT_THINK_REFS: dict[int, weakref.ref[Any]] = {}


def _extract_retry_after_seconds(exc: Exception) -> float | None:
    """Parse numeric or HTTP-date Retry-After header from an SDK exception response."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else getattr(exc, "headers", None)
    if not headers:
        return None
    raw_val: Any = None
    if hasattr(headers, "get"):
        raw_val = headers.get("retry-after") or headers.get("Retry-After")
    if raw_val is None:
        return None
    cleaned = str(raw_val).strip()
    if not cleaned:
        return None
    try:
        secs = float(cleaned)
        if secs >= 0.0:
            return min(60.0, secs)
        return None
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return min(60.0, max(0.0, delta))
    except (TypeError, ValueError, OverflowError):
        return None


def _is_rate_limit_exception(exc: Exception) -> bool:
    """Return True if exception represents HTTP 429 rate limiting."""
    if getattr(exc, "status_code", None) == 429:
        return True
    name = type(exc).__name__
    if "RateLimit" in name:
        return True
    return False


def note_provider_rate_limit(provider: str, delay_seconds: float) -> None:
    """Record a bounded shared cooldown deadline after a 429 rate-limit response."""
    if not provider:
        return
    wait_s = min(MAX_SHARED_RATE_LIMIT_WAIT_SECONDS, max(0.0, float(delay_seconds)))
    if wait_s <= 0.0:
        return
    deadline = time.monotonic() + wait_s
    with _PROVIDER_COOLDOWN_LOCK:
        prev = _PROVIDER_COOLDOWN_UNTIL.get(provider, 0.0)
        if deadline > prev:
            _PROVIDER_COOLDOWN_UNTIL[provider] = deadline


def wait_for_provider_cooldown(provider: str) -> None:
    """Sleep briefly if another worker recently recorded a 429 cooldown for `provider`."""
    if not provider:
        return
    with _PROVIDER_COOLDOWN_LOCK:
        deadline = _PROVIDER_COOLDOWN_UNTIL.get(provider, 0.0)
    remaining = deadline - time.monotonic()
    if remaining > 0.0:
        time.sleep(min(MAX_SHARED_RATE_LIMIT_WAIT_SECONDS, remaining))


def _get_cached_deepseek_think_mode(
    client: Any, model: str, json_mode: bool
) -> str | None:
    """Return memoized working DeepSeek think-mode for this client instance, if any."""
    cid = id(client)
    with _CLIENT_THINK_LOCK:
        ref = _CLIENT_THINK_REFS.get(cid)
        if ref is None or ref() is not client:
            return None
        return _CLIENT_THINK_MODES.get(cid, {}).get((model, json_mode))


def _set_cached_deepseek_think_mode(
    client: Any, model: str, json_mode: bool, mode: str
) -> None:
    """Memoize working DeepSeek think-mode scoped strictly to `client` lifetime."""
    cid = id(client)

    def _cleanup(_ref: Any) -> None:
        with _CLIENT_THINK_LOCK:
            _CLIENT_THINK_MODES.pop(cid, None)
            _CLIENT_THINK_REFS.pop(cid, None)

    with _CLIENT_THINK_LOCK:
        existing_ref = _CLIENT_THINK_REFS.get(cid)
        if existing_ref is None or existing_ref() is not client:
            try:
                _CLIENT_THINK_REFS[cid] = weakref.ref(client, _cleanup)
            except TypeError:
                return
            _CLIENT_THINK_MODES[cid] = {}
        _CLIENT_THINK_MODES.setdefault(cid, {})[(model, json_mode)] = mode


def get_gemini_pricing(
    model: str | None = None,
    *,
    as_of: datetime | None = None,
) -> tuple[float, float]:
    """Return (input_per_1m, output_per_1m) USD pricing for a Gemini model.

    Supports `gemini-3.1-flash-lite` / `gemini-3.8-flash-lite` ($0.25/$1.50),
    `gemini-4-hydrogen` ($1.50/$7.50), `gemini-4-neon` ($3.00/$15.00),
    `gemini-4-carbon` / `gemini-4-argon` ($4.00/$20.00), `pro` ($1.25/$10.00),
    `2.5` ($0.30/$1.20), and date-aware `gemini-3.8-flash` ($0.75/$3.75 through Dec 2026;
    $1.50/$7.50 standard effective Jan 1, 2027 UTC).
    """
    lower = (model or "").strip().lower()
    if "flash-lite" in lower or "flash_lite" in lower or "lite" in lower:
        return GEMINI_3_8_FLASH_LITE_INPUT_COST_PER_M, GEMINI_3_8_FLASH_LITE_OUTPUT_COST_PER_M
    if "carbon" in lower or "argon" in lower:
        return GEMINI_4_CARBON_INPUT_COST_PER_M, GEMINI_4_CARBON_OUTPUT_COST_PER_M
    if "neon" in lower:
        return GEMINI_4_NEON_INPUT_COST_PER_M, GEMINI_4_NEON_OUTPUT_COST_PER_M
    if "hydrogen" in lower:
        return GEMINI_4_HYDROGEN_INPUT_COST_PER_M, GEMINI_4_HYDROGEN_OUTPUT_COST_PER_M
    if "pro" in lower:
        return GEMINI_PRO_INPUT_COST_PER_M, GEMINI_PRO_OUTPUT_COST_PER_M
    if "gemini-4" in lower or "gemini4" in lower:
        return GEMINI_4_HYDROGEN_INPUT_COST_PER_M, GEMINI_4_HYDROGEN_OUTPUT_COST_PER_M
    if "2.5" in lower:
        return 0.30, 1.20
    now_dt = as_of if as_of is not None else datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    if now_dt >= GEMINI_3_8_STANDARD_EFFECTIVE_DATE:
        return (
            GEMINI_3_8_FLASH_STANDARD_INPUT_COST_PER_M,
            GEMINI_3_8_FLASH_STANDARD_OUTPUT_COST_PER_M,
        )
    return GEMINI_3_8_FLASH_INPUT_COST_PER_M, GEMINI_3_8_FLASH_OUTPUT_COST_PER_M


def get_deepseek_pricing(
    model: str | None = None,
    *,
    off_peak: bool = False,
) -> dict[str, float]:
    """Return per-1M-token USD pricing {input, cached_input, output} for a native DeepSeek model."""
    lower = (model or "").strip().lower()
    if (
        "v4-pro" in lower
        or "v4.pro" in lower
        or "v4_pro" in lower
        or ("v4" in lower and "pro" in lower)
    ):
        entry = dict(DEEPSEEK_PRICING["deepseek-v4-pro"])
        if off_peak:
            entry["input"] = entry["offpeak_input"]
            entry["cached_input"] = entry["offpeak_cached_input"]
            entry["output"] = entry["offpeak_output"]
        return entry
    if "v4.1" in lower or "v4-1" in lower or "v4_1" in lower:
        return dict(DEEPSEEK_PRICING["deepseek-v4.1-flash"])
    return {
        "input": DEEPSEEK_INPUT_COST_PER_M,
        "cached_input": DEEPSEEK_CACHED_INPUT_COST_PER_M,
        "output": DEEPSEEK_OUTPUT_COST_PER_M,
    }


def estimate_deepseek_cost(
    model: str | None,
    usage: dict[str, int],
    *,
    off_peak: bool = False,
) -> float:
    """Estimate USD cost for a native DeepSeek API call, honoring cached_input and peak/off-peak rates."""
    rates = get_deepseek_pricing(model, off_peak=off_peak)
    u = usage or {}
    in_tok = max(0, int(u.get("input", u.get("input_tokens", 0)) or 0))
    cached_tok = min(
        in_tok,
        max(0, int(u.get("cached_input", u.get("cached_tokens", 0)) or 0)),
    )
    uncached_tok = max(0, in_tok - cached_tok)
    out_tok = max(0, int(u.get("output", u.get("output_tokens", 0)) or 0))
    return (
        (uncached_tok / 1_000_000.0) * rates["input"]
        + (cached_tok / 1_000_000.0) * rates["cached_input"]
        + (out_tok / 1_000_000.0) * rates["output"]
    )


def get_openrouter_pricing(
    model: str | None,
    *,
    as_of: datetime | None = None,
) -> tuple[float, float]:
    """Return (input_per_1m, output_per_1m) USD pricing for an OpenRouter model."""
    lower = (model or "").strip().lower()
    if not lower:
        return OPENROUTER_DEFAULT_INPUT_COST_PER_M, OPENROUTER_DEFAULT_OUTPUT_COST_PER_M
    if "fable" in lower:
        return 8.00, 40.00
    if "haiku" in lower:
        if any(ver in lower for ver in ("5.5", "5-5", "5.6", "5-6")):
            return 0.10, 0.50
        return 1.00, 5.00
    if "sonnet" in lower:
        if any(ver in lower for ver in ("5.5", "5-5", "5.6", "5-6")):
            return 2.00, 10.00
        return 3.00, 15.00
    if "opus" in lower:
        if any(ver in lower for ver in ("5.5", "5-5", "5.6", "5-6")):
            return 4.00, 20.00
        return 15.00, 75.00
    if "gemini" in lower:
        if as_of is not None:
            return get_gemini_pricing(lower, as_of=as_of)
        return get_gemini_pricing(lower)
    if "deepseek" in lower:
        if "v4-pro" in lower or "v4.pro" in lower or "v4_pro" in lower or ("v4" in lower and "pro" in lower):
            return 0.66, 1.98
        if "r1" in lower or "reasoner" in lower:
            return 0.55, 2.19
        if "v4.1" in lower or "v4-1" in lower or "flash" in lower:
            return 0.10, 0.40
        return 0.27, 1.10
    if "gpt-6" in lower or "gpt6" in lower:
        p6 = get_openai_pricing(lower)
        return p6["input"], p6["output"]
    if "gpt-5" in lower or "gpt5" in lower:
        if "nano" in lower:
            return 0.05, 0.40
        if "mini" in lower:
            return 0.25, 2.00
        return 1.25, 10.00
    if "gpt-4.1" in lower or "gpt4.1" in lower:
        if "nano" in lower:
            return 0.10, 0.40
        if "mini" in lower:
            return 0.40, 1.60
        return 2.00, 8.00
    if "gpt-4o" in lower or "gpt4o" in lower:
        if "mini" in lower:
            return 0.15, 0.60
        return 2.50, 10.00
    return OPENROUTER_DEFAULT_INPUT_COST_PER_M, OPENROUTER_DEFAULT_OUTPUT_COST_PER_M


def get_openai_pricing(model: str | None) -> dict[str, float]:
    """Return per-1M-token USD pricing {input, cached_input, output} for a native OpenAI model."""
    lower = (model or "").strip().lower()
    if not lower:
        return dict(OPENAI_PRICING["gpt-5-mini"])
    if "gpt-6" in lower or "gpt6" in lower:
        if "astra" in lower or "6.3" in lower or "6-3" in lower:
            return dict(OPENAI_PRICING["gpt-6.3-astra"])
        if "sol" in lower or "6.2" in lower or "6-2" in lower:
            return dict(OPENAI_PRICING["gpt-6.2-sol"])
        if "terra" in lower or "6.1" in lower or "6-1" in lower:
            return dict(OPENAI_PRICING["gpt-6.1-terra"])
        return dict(OPENAI_PRICING["gpt-6-luna"])
    if "gpt-5" in lower or "gpt5" in lower:
        if "nano" in lower:
            return dict(OPENAI_PRICING["gpt-5-nano"])
        if "mini" in lower:
            return dict(OPENAI_PRICING["gpt-5-mini"])
        return dict(OPENAI_PRICING["gpt-5"])
    if "gpt-4.1" in lower or "gpt4.1" in lower:
        if "nano" in lower:
            return dict(OPENAI_PRICING["gpt-4.1-nano"])
        if "mini" in lower:
            return dict(OPENAI_PRICING["gpt-4.1-mini"])
        return dict(OPENAI_PRICING["gpt-4.1"])
    if "gpt-4o" in lower or "gpt4o" in lower:
        if "mini" in lower:
            return dict(OPENAI_PRICING["gpt-4o-mini"])
        return dict(OPENAI_PRICING["gpt-4o"])
    return dict(OPENAI_PRICING["gpt-5-mini"])


def estimate_openai_cost(model: str | None, usage: dict[str, int]) -> float:
    """Estimate USD cost for a native OpenAI API call, honoring cached_input discounts."""
    rates = get_openai_pricing(model)
    u = usage or {}
    in_tok = max(0, int(u.get("input", u.get("input_tokens", 0)) or 0))
    cached_tok = min(
        in_tok,
        max(0, int(u.get("cached_input", u.get("cached_tokens", 0)) or 0)),
    )
    uncached_tok = max(0, in_tok - cached_tok)
    out_tok = max(0, int(u.get("output", u.get("output_tokens", 0)) or 0))
    return (
        (uncached_tok / 1_000_000.0) * rates["input"]
        + (cached_tok / 1_000_000.0) * rates["cached_input"]
        + (out_tok / 1_000_000.0) * rates["output"]
    )


def estimate_openrouter_cost(model: str | None, usage: dict[str, int]) -> float:
    """Estimate USD cost for an OpenRouter call from model family and token usage."""
    in_rate, out_rate = get_openrouter_pricing(model)
    u = usage or {}
    in_tok = max(0, int(u.get("input", u.get("input_tokens", 0)) or 0))
    cached_tok = min(
        in_tok,
        max(0, int(u.get("cached_input", u.get("cached_tokens", 0)) or 0)),
    )
    cache_write_tok = min(
        max(0, in_tok - cached_tok),
        max(
            0,
            int(
                u.get(
                    "cache_write_input",
                    u.get("cache_write_tokens", u.get("cache_creation_input_tokens", 0)),
                )
                or 0
            ),
        ),
    )
    uncached_tok = max(0, in_tok - cached_tok - cache_write_tok)
    out_tok = max(0, int(u.get("output", u.get("output_tokens", 0)) or 0))
    return (
        (uncached_tok / 1_000_000.0) * in_rate
        + (cache_write_tok / 1_000_000.0) * (in_rate * OPENROUTER_CACHE_WRITE_MULTIPLIER)
        + (cached_tok / 1_000_000.0) * (in_rate * OPENROUTER_CACHED_INPUT_MULTIPLIER)
        + (out_tok / 1_000_000.0) * out_rate
    )


def resolve_model(provider: str, model: str | None) -> str:
    """Resolve explicit --model or provider default."""
    if model is not None and str(model).strip():
        return str(model).strip()
    if provider not in DEFAULT_MODELS:
        raise ValueError(f"Unsupported provider: {provider}")
    return DEFAULT_MODELS[provider]


def resolve_base_url(provider: str, base_url: str | None) -> str | None:
    """Resolve explicit --base-url or provider default for OpenAI-compatible backends."""
    if base_url is not None and str(base_url).strip():
        return str(base_url).strip()
    if provider == "openrouter":
        env_url = os.getenv("OPENROUTER_BASE_URL", "").strip()
        if env_url:
            return env_url
    elif provider == "openai":
        env_url = os.getenv("OPENAI_BASE_URL", "").strip()
        if env_url:
            return env_url
    return DEFAULT_BASE_URLS.get(provider)


def validate_provider_env(provider: str) -> str | None:
    """Return an error string if required API key env var is missing, else None."""
    if provider == "gemini":
        if not os.getenv("GEMINI_API_KEY"):
            return "GEMINI_API_KEY is missing. Set it in .env or environment variables."
    elif provider == "deepseek":
        if not os.getenv("DEEPSEEK_API_KEY"):
            return "DEEPSEEK_API_KEY is missing. Set it in .env or environment variables."
    elif provider == "anthropic":
        if not os.getenv("ANTHROPIC_API_KEY"):
            return "ANTHROPIC_API_KEY is missing. Set it in .env or environment variables."
    elif provider == "openrouter":
        if not os.getenv("OPENROUTER_API_KEY"):
            return "OPENROUTER_API_KEY is missing. Set it in .env or environment variables."
    elif provider == "openai":
        if not os.getenv("OPENAI_API_KEY"):
            return "OPENAI_API_KEY is missing. Set it in .env or environment variables."
    elif provider == "local":
        return None
    else:
        return f"Unsupported provider: {provider}"
    return None


def resolve_openai_timeout(provider: str) -> Any:
    """Resolve per-request HTTP timeout for DeepSeek/OpenAI/OpenRouter vs. local endpoints."""
    default_s = (
        DEEPSEEK_REQUEST_TIMEOUT_SECONDS
        if provider in ("deepseek", "openrouter", "openai")
        else LOCAL_REQUEST_TIMEOUT_SECONDS
    )
    raw_override = os.getenv("LORELOCK_OPENAI_TIMEOUT_SECONDS", "").strip()
    read_s = default_s
    if raw_override:
        try:
            parsed = float(raw_override)
            if parsed > 0:
                read_s = parsed
        except ValueError:
            pass
    if httpx is not None:
        return httpx.Timeout(
            timeout=read_s,
            connect=min(OPENAI_CONNECT_TIMEOUT_SECONDS, read_s),
        )
    return float(read_s)


def get_openai_client(
    provider: str,
    base_url: str | None = None,
    api_key: str | None = None,
) -> OpenAI:
    """Return a thread-local cached OpenAI client for deepseek, openai, openrouter, or local."""
    resolved_url = resolve_base_url(provider, base_url)
    if api_key is not None:
        resolved_key = api_key
    elif provider == "deepseek":
        resolved_key = os.getenv("DEEPSEEK_API_KEY", "")
    elif provider == "openrouter":
        resolved_key = os.getenv("OPENROUTER_API_KEY", "")
    elif provider == "openai":
        resolved_key = os.getenv("OPENAI_API_KEY", "")
    else:
        resolved_key = os.getenv("LOCAL_API_KEY") or "local-no-key"

    timeout_cfg = resolve_openai_timeout(provider)
    timeout_key = float(getattr(timeout_cfg, "read", timeout_cfg) or 0.0)
    cache: dict[tuple[str, str | None, str, float], OpenAI] = getattr(
        _thread_local, "openai_clients", {}
    )
    cache_key = (provider, resolved_url, resolved_key, timeout_key)
    client = cache.get(cache_key)
    if client is None:
        client_kwargs: dict[str, Any] = {
            "api_key": resolved_key,
            "base_url": resolved_url,
            "timeout": timeout_cfg,
            "max_retries": OPENAI_SDK_MAX_RETRIES,
        }
        if provider == "openrouter":
            client_kwargs["default_headers"] = dict(OPENROUTER_HEADERS)
        client = OpenAI(**client_kwargs)
        cache[cache_key] = client
        _thread_local.openai_clients = cache
    return client


def _enforce_strict_schema_node(node: Any) -> Any:
    """Recursively ensure OpenAI strict json_schema constraints on an object schema."""
    if not isinstance(node, dict):
        return node

    if node.get("type") == "object" or "properties" in node:
        props = node.get("properties")
        if isinstance(props, dict):
            node["required"] = list(props.keys())
            for prop_schema in props.values():
                _enforce_strict_schema_node(prop_schema)
        node["additionalProperties"] = False

    if "items" in node:
        _enforce_strict_schema_node(node["items"])

    for composite_key in ("anyOf", "oneOf", "allOf"):
        variants = node.get(composite_key)
        if isinstance(variants, list):
            for variant in variants:
                _enforce_strict_schema_node(variant)

    for defs_key in ("$defs", "definitions"):
        defs = node.get(defs_key)
        if isinstance(defs, dict):
            for def_schema in defs.values():
                _enforce_strict_schema_node(def_schema)

    return node


def build_strict_json_schema(schema_cls: type[BaseModel]) -> dict[str, Any]:
    """Build a Pydantic JSON schema normalized for OpenAI strict json_schema mode."""
    schema = schema_cls.model_json_schema()
    return _enforce_strict_schema_node(schema)


def strip_thinking_and_fences(raw_text: str) -> str:
    """Remove <think> blocks (including prompt-injected prefix up to </think>) and outer markdown fences."""
    text = THINK_TAG_RE.sub("", raw_text or "")
    if "</think>" in text.lower():
        text = _UNMATCHED_CLOSE_THINK_RE.sub("", text, count=1)
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if text.startswith("```"):
        text = FENCE_START_RE.sub("", text, count=1)
        text = FENCE_END_RE.sub("", text, count=1).strip()
    return text


def _read_field(obj: Any, *keys: str) -> Any:
    """Read the first non-None attribute or dict key from obj."""
    if obj is None:
        return None
    for key in keys:
        if isinstance(obj, dict) and key in obj and obj[key] is not None:
            return obj[key]
        val = getattr(obj, key, None)
        if val is not None:
            return val
    return None


def extract_gemini_usage(response: Any) -> dict[str, int]:
    """Extract normalized token counts {input, output, thought, cached_input} from a Gemini response."""
    usage = _read_field(response, "usage_metadata", "usageMetadata")
    if usage is None:
        return {"input": 0, "output": 0, "thought": 0, "cached_input": 0}
    in_tok = int(_read_field(usage, "prompt_token_count", "promptTokenCount") or 0)
    out_tok = int(
        _read_field(usage, "candidates_token_count", "candidatesTokenCount") or 0
    )
    thought_tok = int(
        _read_field(usage, "thoughts_token_count", "thoughtsTokenCount") or 0
    )
    cached_tok = int(
        _read_field(
            usage, "cached_content_token_count", "cachedContentTokenCount"
        )
        or 0
    )
    return {
        "input": in_tok,
        "output": out_tok,
        "thought": thought_tok,
        "cached_input": cached_tok,
    }


def extract_openai_usage(response: Any) -> dict[str, int]:
    """Extract normalized token counts (input, output, thought, cached_input[, cache_write_input])."""
    usage = _read_field(response, "usage")
    if usage is None:
        return {"input": 0, "output": 0, "thought": 0, "cached_input": 0}

    prompt_tokens = int(_read_field(usage, "prompt_tokens") or 0)
    completion_tokens = int(_read_field(usage, "completion_tokens") or 0)

    comp_details = _read_field(usage, "completion_tokens_details")
    thought_tokens = int(
        _read_field(comp_details, "reasoning_tokens")
        or _read_field(usage, "reasoning_tokens")
        or 0
    )

    prompt_details = _read_field(usage, "prompt_tokens_details")
    cached_tokens = int(
        _read_field(prompt_details, "cached_tokens")
        or _read_field(usage, "prompt_cache_hit_tokens", "cache_read_input_tokens")
        or 0
    )
    cache_write_tokens = int(
        _read_field(
            prompt_details, "cache_write_tokens", "cache_creation_input_tokens"
        )
        or _read_field(usage, "cache_creation_input_tokens", "cache_write_tokens")
        or 0
    )

    normalized: dict[str, int] = {
        "input": prompt_tokens,
        "output": completion_tokens,
        "thought": thought_tokens,
        "cached_input": cached_tokens,
    }
    if cache_write_tokens > 0:
        normalized["cache_write_input"] = cache_write_tokens
    return normalized


def _warn_unexpected_deepseek_thought(model: str, usage: dict[str, int]) -> None:
    """Warn to stderr if DeepSeek returns reasoning tokens on a non-thinking call."""
    thought = int(usage.get("thought") or 0)
    if thought > 0:
        print(
            f"[DeepSeek Warning] {model} returned {thought} reasoning token(s) despite "
            "non-thinking mode; verify endpoint support for 'thinking' or 'reasoning_effort'.",
            file=sys.stderr,
            flush=True,
        )


def _merge_usage(acc: dict[str, int], delta: dict[str, int]) -> dict[str, int]:
    """Sum two usage dicts cleanly."""
    merged = {
        "input": acc.get("input", 0) + delta.get("input", 0),
        "output": acc.get("output", 0) + delta.get("output", 0),
        "thought": acc.get("thought", 0) + delta.get("thought", 0),
        "cached_input": acc.get("cached_input", 0) + delta.get("cached_input", 0),
    }
    if "cache_write_input" in acc or "cache_write_input" in delta:
        merged["cache_write_input"] = acc.get("cache_write_input", 0) + delta.get(
            "cache_write_input", 0
        )
    return merged


def _is_retryable_openai_error(exc: Exception) -> bool:
    """Return True for transient 429/5xx or network/timeout errors."""
    if isinstance(
        exc,
        (
            openai.RateLimitError,
            openai.APIConnectionError,
            openai.APITimeoutError,
            openai.InternalServerError,
        ),
    ):
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and (status_code == 429 or status_code >= 500):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


def _is_bad_request_error(exc: Exception) -> bool:
    """Return True when an endpoint rejects optional parameters with HTTP 400."""
    if isinstance(exc, openai.BadRequestError):
        return True
    return getattr(exc, "status_code", None) == 400


def _create_chat_completion_with_backoff(
    client: OpenAI, **kwargs: Any
) -> Any:
    """Call client.chat.completions.create with exponential backoff + jitter."""
    rate_provider = str(kwargs.pop("_rate_limit_provider", "") or "")
    for attempt in range(MAX_API_BACKOFF_ATTEMPTS + 1):
        wait_for_provider_cooldown(rate_provider)
        try:
            return client.chat.completions.create(**kwargs)
        except Exception as exc:
            if attempt >= MAX_API_BACKOFF_ATTEMPTS or not _is_retryable_openai_error(exc):
                raise
            delay = min(30.0, (2 ** attempt) + random.uniform(0.0, 1.0))
            retry_after = _extract_retry_after_seconds(exc)
            if retry_after is not None:
                delay = max(delay, retry_after)
            if _is_rate_limit_exception(exc):
                note_provider_rate_limit(rate_provider, delay)
            print(
                f"[API Retry {attempt + 1}/{MAX_API_BACKOFF_ATTEMPTS}] "
                f"{type(exc).__name__} on {kwargs.get('model', 'model')} — retrying in {delay:.1f}s...",
                flush=True,
            )
            time.sleep(delay)
    raise RuntimeError("Exhausted API backoff attempts.")


def _extract_choice_text(response: Any) -> str:
    """Extract assistant message content from an OpenAI chat completion response."""
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif hasattr(item, "text"):
                parts.append(str(item.text))
        return "".join(parts)
    return ""


def call_openai_json(
    client: OpenAI,
    *,
    provider: str,
    model: str,
    system_instruction: str,
    prompt: str,
    schema_cls: type[T],
    enable_thinking: bool | None = None,
    temperature: float = 0.2,
) -> tuple[T, dict[str, int]]:
    """Call an OpenAI-compatible endpoint expecting Pydantic-validated structured JSON."""
    schema = build_strict_json_schema(schema_cls)
    response_format: dict[str, Any] = {
        "type": "json_schema",
        "json_schema": {
            "name": schema_cls.__name__,
            "schema": schema,
            "strict": True,
        },
    }

    if provider == "local":
        use_thinking = True if enable_thinking is None else bool(enable_thinking)
    else:
        use_thinking = False if enable_thinking is None else bool(enable_thinking)

    def _run_once(
        think_flag: bool,
        deepseek_think_mode: str = "thinking",
        use_json_object_fallback: bool = False,
        omit_temperature: bool = False,
    ) -> tuple[str, dict[str, int]]:
        sys_msg = system_instruction
        fmt = response_format
        if use_json_object_fallback:
            fmt = {"type": "json_object"}
            sys_msg = (
                f"{system_instruction}\n\n"
                f"Return ONLY valid JSON matching this schema:\n"
                f"{json.dumps(schema, ensure_ascii=False)}"
            )

        req: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": prompt},
            ],
            "response_format": fmt,
        }
        if not omit_temperature:
            req["temperature"] = temperature
        if provider == "local":
            req["extra_body"] = {
                "chat_template_kwargs": {"enable_thinking": think_flag}
            }
        elif provider == "deepseek":
            if deepseek_think_mode == "thinking":
                req["extra_body"] = {
                    "thinking": {"type": "enabled" if think_flag else "disabled"}
                }
            elif deepseek_think_mode == "reasoning_effort":
                req["reasoning_effort"] = "high" if think_flag else "none"

        try:
            resp = _create_chat_completion_with_backoff(
                client, _rate_limit_provider=provider, **req
            )
        except Exception as exc:
            if _is_bad_request_error(exc):
                err_lower = _collect_error_text(exc).lower()
                if (
                    provider == "openai"
                    and not omit_temperature
                    and "temperature" in err_lower
                ):
                    return _run_once(
                        think_flag,
                        deepseek_think_mode=deepseek_think_mode,
                        use_json_object_fallback=use_json_object_fallback,
                        omit_temperature=True,
                    )
                is_think_param_error = provider == "deepseek" and (
                    "thinking" in err_lower or "reasoning_effort" in err_lower
                )
                if not use_json_object_fallback and not is_think_param_error:
                    return _run_once(
                        think_flag,
                        deepseek_think_mode=deepseek_think_mode,
                        use_json_object_fallback=True,
                        omit_temperature=omit_temperature,
                    )
                if provider == "deepseek" and deepseek_think_mode == "thinking":
                    return _run_once(
                        think_flag,
                        deepseek_think_mode="reasoning_effort",
                        use_json_object_fallback=use_json_object_fallback,
                        omit_temperature=omit_temperature,
                    )
                if provider == "deepseek" and deepseek_think_mode == "reasoning_effort":
                    return _run_once(
                        think_flag,
                        deepseek_think_mode="none",
                        use_json_object_fallback=use_json_object_fallback,
                        omit_temperature=omit_temperature,
                    )
                if not use_json_object_fallback:
                    return _run_once(
                        think_flag,
                        deepseek_think_mode=deepseek_think_mode,
                        use_json_object_fallback=True,
                        omit_temperature=omit_temperature,
                    )
            raise

        if provider == "deepseek":
            _set_cached_deepseek_think_mode(client, model, True, deepseek_think_mode)
        raw_text = _extract_choice_text(resp)
        usage = extract_openai_usage(resp)
        if provider == "deepseek" and not think_flag:
            _warn_unexpected_deepseek_thought(model, usage)
        return strip_thinking_and_fences(raw_text), usage

    initial_ds_mode = (
        _get_cached_deepseek_think_mode(client, model, True)
        if provider == "deepseek"
        else None
    ) or "thinking"
    total_usage = {"input": 0, "output": 0, "thought": 0, "cached_input": 0}
    cleaned_text, usage1 = _run_once(use_thinking, deepseek_think_mode=initial_ds_mode)
    total_usage = _merge_usage(total_usage, usage1)

    try:
        if not cleaned_text:
            raise ValueError("Model returned an empty JSON response.")
        parsed = schema_cls.model_validate_json(cleaned_text)
        return parsed, total_usage
    except (ValidationError, ValueError) as first_err:
        if provider == "local" and use_thinking:
            cleaned_retry, usage2 = _run_once(False)
            total_usage = _merge_usage(total_usage, usage2)
            if not cleaned_retry:
                raise RuntimeError(
                    "Model returned an empty JSON response on non-thinking retry."
                ) from first_err
            parsed_retry = schema_cls.model_validate_json(cleaned_retry)
            return parsed_retry, total_usage
        raise


def _build_openai_system_content(
    provider: str,
    model: str,
    system_instruction: str,
    cached_context: str | None = None,
) -> Any:
    """Build static system message content with prefix caching for OpenAI/DeepSeek/OpenRouter."""
    extra = str(cached_context or "").strip()
    if not extra:
        return system_instruction
    lower_model = (model or "").strip().lower()
    if provider == "openrouter" and (
        "claude" in lower_model or lower_model.startswith("anthropic/")
    ):
        return [
            {"type": "text", "text": system_instruction},
            {
                "type": "text",
                "text": extra,
                "cache_control": {"type": "ephemeral"},
            },
        ]
    return f"{system_instruction}\n\n{extra}"


def call_openai_prose(
    client: OpenAI,
    *,
    provider: str,
    model: str,
    system_instruction: str,
    prompt: str,
    temperature: float | None = None,
    cached_context: str | None = None,
) -> tuple[str, dict[str, int]]:
    """Call an OpenAI-compatible endpoint for non-thinking prose or recap generation."""
    sys_content = _build_openai_system_content(
        provider, model, system_instruction, cached_context=cached_context
    )

    def _build_req(
        deepseek_think_mode: str, *, omit_temperature: bool = False
    ) -> dict[str, Any]:
        req: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": sys_content},
                {"role": "user", "content": prompt},
            ],
        }
        if temperature is not None and not omit_temperature:
            req["temperature"] = temperature
        if provider == "local":
            req["extra_body"] = {
                "chat_template_kwargs": {"enable_thinking": False}
            }
        elif provider == "deepseek":
            if deepseek_think_mode == "thinking":
                req["extra_body"] = {"thinking": {"type": "disabled"}}
            elif deepseek_think_mode == "reasoning_effort":
                req["reasoning_effort"] = "none"
        return req

    if provider == "deepseek":
        ds_order = ("thinking", "reasoning_effort", "none")
        cached_mode = _get_cached_deepseek_think_mode(client, model, False)
        start_idx = ds_order.index(cached_mode) if cached_mode in ds_order else 0
        resp = None
        for mode_idx in range(start_idx, len(ds_order)):
            mode = ds_order[mode_idx]
            try:
                resp = _create_chat_completion_with_backoff(
                    client, _rate_limit_provider=provider, **_build_req(mode)
                )
                _set_cached_deepseek_think_mode(client, model, False, mode)
                break
            except Exception as exc:
                if mode_idx == len(ds_order) - 1 or not _is_bad_request_error(exc):
                    raise
    else:
        try:
            resp = _create_chat_completion_with_backoff(
                client, _rate_limit_provider=provider, **_build_req("none")
            )
        except Exception as exc:
            if (
                provider == "openai"
                and temperature is not None
                and _is_bad_request_error(exc)
                and "temperature" in _collect_error_text(exc).lower()
            ):
                resp = _create_chat_completion_with_backoff(
                    client,
                    _rate_limit_provider=provider,
                    **_build_req("none", omit_temperature=True),
                )
            else:
                raise

    text = strip_thinking_and_fences(_extract_choice_text(resp))
    if not text:
        raise RuntimeError("Model returned an empty prose response.")
    usage = extract_openai_usage(resp)
    if provider == "deepseek":
        _warn_unexpected_deepseek_thought(model, usage)
    return text, usage


ANTHROPIC_CONTENT_FILTER_MARKERS = (
    "content filtering policy",
    "blocked by content",
    "output blocked",
)


def _collect_error_text(obj: Any, *, _depth: int = 0) -> str:
    """Recursively collect error text from exceptions, dicts, and SDK error objects."""
    if obj is None or _depth > 4:
        return ""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        parts = [_collect_error_text(v, _depth=_depth + 1) for v in obj.values()]
        return " ".join(p for p in parts if p)
    parts: list[str] = []
    for attr in ("message", "api_message", "body", "error"):
        val = getattr(obj, attr, None)
        if val is not None and val is not obj:
            text = _collect_error_text(val, _depth=_depth + 1)
            if text:
                parts.append(text)
    raw_str = str(obj)
    if raw_str:
        parts.append(raw_str)
    return " ".join(parts)


def is_anthropic_content_filter_message(obj: Any) -> bool:
    """Return True if an Anthropic error payload or message indicates a content-filter block."""
    lower = _collect_error_text(obj).lower()
    return any(marker in lower for marker in ANTHROPIC_CONTENT_FILTER_MARKERS)


def is_anthropic_content_filter_error(exc: Exception) -> bool:
    """Return True when an HTTP 400 / BadRequestError is an Anthropic content-filter block."""
    is_400 = isinstance(exc, anthropic.BadRequestError) or getattr(exc, "status_code", None) == 400
    if not is_400:
        return False
    return is_anthropic_content_filter_message(exc)


class AnthropicRefusalError(RuntimeError):
    """Raised when Claude refuses via stop_reason == 'refusal' or HTTP 400 content filter."""

    def __init__(
        self,
        message: str,
        *,
        usage: dict[str, int] | None = None,
        text: str = "",
        reason: str = "stop_reason='refusal'",
    ) -> None:
        super().__init__(message)
        self.usage = dict(
            usage
            or {
                "input": 0,
                "output": 0,
                "thought": 0,
                "cached_input": 0,
            }
        )
        self.text = text
        self.reason = reason


def get_anthropic_pricing(model: str | None) -> dict[str, float]:
    """Return per-1M-token USD pricing for Claude 5.x (Haiku, Sonnet, Opus, Fable) models."""
    lower = (model or "").strip().lower()
    if "fable" in lower:
        return ANTHROPIC_PRICING["claude-fable-5-2"]
    if "haiku" in lower:
        return ANTHROPIC_PRICING["claude-haiku-5-5"]
    if "opus" in lower:
        if "5-6" in lower or "5.6" in lower:
            return ANTHROPIC_PRICING["claude-opus-5-6"]
        return ANTHROPIC_PRICING["claude-opus-5-5"]
    if "5-6" in lower or "5.6" in lower:
        return ANTHROPIC_PRICING["claude-sonnet-5-6"]
    return ANTHROPIC_PRICING["claude-sonnet-5-5"]


def estimate_anthropic_cost(
    model: str | None,
    usage: dict[str, int],
    *,
    batch: bool = False,
    cache_ttl: str = "5m",
) -> float:
    """Estimate USD cost for an Anthropic API call with 5m/1h cache write pricing."""
    rates = get_anthropic_pricing(model)
    u = usage or {}
    in_tok = max(0, int(u.get("input", u.get("input_tokens", 0)) or 0))
    cached_tok = min(
        in_tok,
        max(0, int(u.get("cached_input", u.get("cache_read_input_tokens", 0)) or 0)),
    )
    write_tok = min(
        max(0, in_tok - cached_tok),
        max(
            0,
            int(
                u.get("cache_write_input", u.get("cache_creation_input_tokens", 0))
                or 0
            ),
        ),
    )
    uncached_tok = max(0, in_tok - cached_tok - write_tok)
    out_tok = max(0, int(u.get("output", u.get("output_tokens", 0)) or 0))

    is_1h = str(cache_ttl or "5m").strip().lower() == "1h"
    if batch:
        in_rate = rates["batch_input"]
        out_rate = rates["batch_output"]
        read_rate = rates["batch_cache_read"]
        write_rate = (
            rates.get("batch_cache_write_1h", rates["input"])
            if is_1h
            else rates["batch_cache_write"]
        )
    else:
        in_rate = rates["input"]
        out_rate = rates["output"]
        read_rate = rates["cache_read"]
        write_rate = (
            rates.get("cache_write_1h", rates["input"] * 2.0)
            if is_1h
            else rates["cache_write"]
        )

    return (
        (uncached_tok / 1_000_000.0) * in_rate
        + (write_tok / 1_000_000.0) * write_rate
        + (cached_tok / 1_000_000.0) * read_rate
        + (out_tok / 1_000_000.0) * out_rate
    )


def get_anthropic_client(
    api_key: str | None = None,
    base_url: str | None = None,
) -> Anthropic:
    """Return a thread-local cached native Anthropic client."""
    resolved_key = api_key if api_key is not None else os.getenv("ANTHROPIC_API_KEY", "")
    resolved_url = str(base_url).strip() if base_url and str(base_url).strip() else None

    cache: dict[tuple[str, str | None], Anthropic] = getattr(
        _thread_local, "anthropic_clients", {}
    )
    cache_key = (resolved_key, resolved_url)
    client = cache.get(cache_key)
    if client is None:
        kwargs: dict[str, Any] = {"api_key": resolved_key}
        if resolved_url is not None:
            kwargs["base_url"] = resolved_url
        client = Anthropic(**kwargs)
        cache[cache_key] = client
        _thread_local.anthropic_clients = cache
    return client


def build_anthropic_system_blocks(
    system_instruction: str,
    cached_context: str | None = None,
    *,
    cache_ttl: str | None = None,
) -> list[dict[str, Any]]:
    """Wrap static system instructions (and optional per-book reference) in ephemeral Prompt Caching blocks."""
    cache_control: dict[str, Any] = {"type": "ephemeral"}
    if cache_ttl is not None and str(cache_ttl).strip():
        cache_control["ttl"] = str(cache_ttl).strip()
    extra = str(cached_context or "").strip()
    if not extra:
        return [
            {
                "type": "text",
                "text": system_instruction,
                "cache_control": cache_control,
            }
        ]
    return [
        {"type": "text", "text": system_instruction},
        {
            "type": "text",
            "text": extra,
            "cache_control": cache_control,
        },
    ]


def build_anthropic_prose_params(
    *,
    model: str,
    system_instruction: str,
    prompt: str,
    max_tokens: int = ANTHROPIC_PROSE_MAX_TOKENS,
    cached_context: str | None = None,
    cache_ttl: str | None = None,
) -> dict[str, Any]:
    """Build Claude 5.5 prose/recap request parameters without sampling or budget keys."""
    params: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": build_anthropic_system_blocks(
            system_instruction,
            cached_context=cached_context,
            cache_ttl=cache_ttl,
        ),
        "messages": [{"role": "user", "content": prompt}],
    }
    lower = model.lower()
    if "haiku" in lower:
        params["thinking"] = {"type": "disabled"}
    elif "opus" in lower or "fable" in lower:
        params["output_config"] = {"effort": "low"}
    else:
        params["thinking"] = {"type": "between_tools"}
    return params


def extract_anthropic_text(response: Any) -> str:
    """Join all content blocks with type == 'text', skipping leading thinking blocks."""
    content = _read_field(response, "content") or []
    parts: list[str] = []
    for block in content:
        if _read_field(block, "type") == "text":
            block_text = _read_field(block, "text")
            if block_text is not None:
                parts.append(str(block_text))
    return "".join(parts)


def extract_anthropic_usage(response: Any) -> dict[str, int]:
    """Normalize Anthropic usage into {input, output, thought, cached_input}."""
    usage = _read_field(response, "usage")
    if usage is None:
        return {"input": 0, "output": 0, "thought": 0, "cached_input": 0}

    raw_in = int(_read_field(usage, "input_tokens") or 0)
    cache_read = int(_read_field(usage, "cache_read_input_tokens") or 0)
    cache_write = int(_read_field(usage, "cache_creation_input_tokens") or 0)
    out_tok = int(_read_field(usage, "output_tokens") or 0)

    normalized: dict[str, int] = {
        "input": raw_in + cache_write + cache_read,
        "output": out_tok,
        "thought": 0,
        "cached_input": cache_read,
    }
    if cache_write > 0:
        normalized["cache_write_input"] = cache_write
    return normalized


def _is_retryable_anthropic_error(exc: Exception) -> bool:
    """Return True for transient Anthropic 429/529/5xx or network/timeout errors."""
    if isinstance(exc, AnthropicRefusalError) or is_anthropic_content_filter_error(exc):
        return False
    if isinstance(
        exc,
        (
            anthropic.RateLimitError,
            anthropic.APIConnectionError,
            anthropic.APITimeoutError,
            anthropic.InternalServerError,
        ),
    ):
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and (
        status_code == 429 or status_code == 529 or status_code >= 500
    ):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


def _call_anthropic_with_backoff(fn: Any, **kwargs: Any) -> Any:
    """Execute an Anthropic SDK call with exponential backoff + jitter."""
    for attempt in range(MAX_API_BACKOFF_ATTEMPTS + 1):
        wait_for_provider_cooldown("anthropic")
        try:
            return fn(**kwargs)
        except Exception as exc:
            if is_anthropic_content_filter_error(exc):
                raise AnthropicRefusalError(
                    f"Anthropic request blocked by content filtering policy (HTTP 400): {exc}",
                    reason="http_400_content_filter",
                ) from exc
            if attempt >= MAX_API_BACKOFF_ATTEMPTS or not _is_retryable_anthropic_error(exc):
                raise
            delay = min(30.0, (2 ** attempt) + random.uniform(0.0, 1.0))
            retry_after = _extract_retry_after_seconds(exc)
            if retry_after is not None:
                delay = max(delay, retry_after)
            if _is_rate_limit_exception(exc):
                note_provider_rate_limit("anthropic", delay)
            time.sleep(delay)
    raise RuntimeError("Exhausted API backoff attempts.")


def call_anthropic_prose(
    client: Anthropic,
    *,
    model: str,
    system_instruction: str,
    prompt: str,
    max_tokens: int = ANTHROPIC_PROSE_MAX_TOKENS,
    cached_context: str | None = None,
    cache_ttl: str | None = None,
) -> tuple[str, dict[str, int]]:
    """Call Claude 5.5/5.6 for prose translation, surgery, or recaps with Prompt Caching."""

    def _dispatch_prose(req_params: dict[str, Any]) -> Any:
        stream_fn = getattr(client.messages, "stream", None)
        if (
            int(req_params.get("max_tokens", 0)) > ANTHROPIC_STREAMING_TOKEN_THRESHOLD
            and callable(stream_fn)
        ):
            def _run_stream(**kw: Any) -> Any:
                with stream_fn(**kw) as stream:
                    return stream.get_final_message()

            return _call_anthropic_with_backoff(_run_stream, **req_params)
        return _call_anthropic_with_backoff(client.messages.create, **req_params)

    params = build_anthropic_prose_params(
        model=model,
        system_instruction=system_instruction,
        prompt=prompt,
        max_tokens=max_tokens,
        cached_context=cached_context,
        cache_ttl=cache_ttl,
    )
    try:
        resp = _dispatch_prose(params)
    except Exception as exc:
        if is_anthropic_content_filter_error(exc):
            raise AnthropicRefusalError(
                f"Anthropic prose request blocked by content filtering policy (HTTP 400): {exc}",
                reason="http_400_content_filter",
            ) from exc
        raise
    usage = extract_anthropic_usage(resp)
    text = strip_thinking_and_fences(extract_anthropic_text(resp))
    stop_reason = _read_field(resp, "stop_reason")

    if stop_reason == "refusal":
        raise AnthropicRefusalError(
            "Anthropic prose request refused (stop_reason='refusal').",
            usage=usage,
            text=text,
        )

    if stop_reason == "max_tokens":
        if int(max_tokens) < ANTHROPIC_PROSE_RETRY_MAX_TOKENS:
            print(
                f"[Anthropic Warning] Prose response truncated at max_tokens={max_tokens} ({model}); "
                f"retrying once at max_tokens={ANTHROPIC_PROSE_RETRY_MAX_TOKENS}...",
                file=sys.stderr,
                flush=True,
            )
            retry_params = build_anthropic_prose_params(
                model=model,
                system_instruction=system_instruction,
                prompt=prompt,
                max_tokens=ANTHROPIC_PROSE_RETRY_MAX_TOKENS,
                cached_context=cached_context,
                cache_ttl=cache_ttl,
            )
            try:
                retry_resp = _dispatch_prose(retry_params)
            except Exception as exc:
                if is_anthropic_content_filter_error(exc):
                    raise AnthropicRefusalError(
                        f"Anthropic prose retry blocked by content filtering policy (HTTP 400): {exc}",
                        usage=usage,
                        reason="http_400_content_filter",
                    ) from exc
                raise
            retry_usage = extract_anthropic_usage(retry_resp)
            usage = _merge_usage(usage, retry_usage)
            retry_text = strip_thinking_and_fences(extract_anthropic_text(retry_resp))
            retry_stop = _read_field(retry_resp, "stop_reason")
            if retry_stop == "refusal":
                raise AnthropicRefusalError(
                    "Anthropic prose retry refused (stop_reason='refusal').",
                    usage=usage,
                    text=retry_text,
                )
            if retry_stop == "max_tokens":
                print(
                    f"[Anthropic Warning] Prose response still truncated at "
                    f"max_tokens={ANTHROPIC_PROSE_RETRY_MAX_TOKENS} ({model}).",
                    file=sys.stderr,
                    flush=True,
                )
            if retry_text:
                text = retry_text
        else:
            print(
                f"[Anthropic Warning] Prose response truncated at max_tokens={max_tokens} ({model}).",
                file=sys.stderr,
                flush=True,
            )

    if not text:
        raise RuntimeError("Model returned an empty prose response.")
    return text, usage


def _resolve_anthropic_effort(thinking_level: Any) -> str | None:
    """Map thinking_level ('LOW'/'MEDIUM'/'HIGH' or enum) to Anthropic effort string."""
    if thinking_level is None:
        return None
    raw = thinking_level.value if hasattr(thinking_level, "value") else thinking_level
    key = str(raw).strip().upper()
    if not key:
        return None
    if key not in ANTHROPIC_EFFORT_MAP:
        raise ValueError(f"Unsupported Anthropic thinking_level: {thinking_level!r}")
    return ANTHROPIC_EFFORT_MAP[key]


def _is_truncated_json_error(exc: Exception) -> bool:
    """Return True when a JSON/ValidationError indicates truncated or EOF JSON."""
    if isinstance(exc, json.JSONDecodeError):
        return True
    if isinstance(exc, ValidationError):
        for err in exc.errors():
            err_type = str(err.get("type", "")).lower()
            err_msg = str(err.get("msg", "")).lower()
            if err_type == "json_invalid" or any(
                marker in err_msg for marker in ("eof", "unterminated", "truncated")
            ):
                return True
    return False


def call_anthropic_json(
    client: Anthropic,
    *,
    model: str,
    system_instruction: str,
    prompt: str,
    schema_cls: type[T],
    max_tokens: int = ANTHROPIC_JSON_MAX_TOKENS,
    thinking_level: str | Any | None = None,
) -> tuple[T, dict[str, int]]:
    """Call Claude 5.5 with adaptive thinking + structured JSON output + Prompt Caching."""
    current_max_tokens = int(max_tokens)
    current_effort = _resolve_anthropic_effort(thinking_level)
    total_usage: dict[str, int] = {
        "input": 0,
        "output": 0,
        "thought": 0,
        "cached_input": 0,
    }

    def _advance_truncation_retry(retry_idx: int) -> None:
        nonlocal current_max_tokens, current_effort
        current_max_tokens = max(current_max_tokens, ANTHROPIC_JSON_RETRY_MAX_TOKENS)
        if retry_idx >= 1:
            current_effort = (
                ANTHROPIC_EFFORT_STEP_DOWN.get(current_effort, "low")
                if current_effort is not None
                else "low"
            )

    def _dispatch_json_call(params: dict[str, Any]) -> Any:
        stream_fn = getattr(client.messages, "stream", None)
        if current_max_tokens > ANTHROPIC_STREAMING_TOKEN_THRESHOLD and callable(stream_fn):
            def _run_stream(**kw: Any) -> Any:
                with stream_fn(**kw) as stream:
                    return stream.get_final_message()

            return _call_anthropic_with_backoff(
                _run_stream,
                output_format=schema_cls,
                **params,
            )

        parse_fn = getattr(client.messages, "parse", None)
        if callable(parse_fn):
            return _call_anthropic_with_backoff(
                parse_fn,
                output_format=schema_cls,
                **params,
            )

        schema = (
            anthropic.transform_schema(schema_cls.model_json_schema())
            if hasattr(anthropic, "transform_schema")
            else build_strict_json_schema(schema_cls)
        )
        create_params = dict(params)
        existing_cfg = dict(create_params.get("output_config") or {})
        existing_cfg["format"] = {"type": "json_schema", "schema": schema}
        create_params["output_config"] = existing_cfg
        return _call_anthropic_with_backoff(
            client.messages.create,
            **create_params,
        )

    for retry_idx in range(MAX_ANTHROPIC_TRUNCATION_RETRIES + 1):
        base_params: dict[str, Any] = {
            "model": model,
            "max_tokens": current_max_tokens,
            "system": build_anthropic_system_blocks(system_instruction),
            "messages": [{"role": "user", "content": prompt}],
            "thinking": {"type": "adaptive"},
        }
        if current_effort is not None:
            base_params["output_config"] = {"effort": current_effort}

        try:
            resp = _dispatch_json_call(base_params)
            usage = extract_anthropic_usage(resp)
            total_usage = _merge_usage(total_usage, usage)
            raw_text = extract_anthropic_text(resp)
            stop_reason = _read_field(resp, "stop_reason")

            if stop_reason == "refusal":
                raise AnthropicRefusalError(
                    "Anthropic JSON request refused (stop_reason='refusal').",
                    usage=total_usage,
                    text=raw_text,
                )

            if stop_reason == "max_tokens":
                if retry_idx < MAX_ANTHROPIC_TRUNCATION_RETRIES:
                    _advance_truncation_retry(retry_idx)
                    continue
                raise RuntimeError(
                    f"Anthropic JSON response truncated at max_tokens={current_max_tokens} "
                    f"after {MAX_ANTHROPIC_TRUNCATION_RETRIES} retries."
                )

            parsed_output = getattr(resp, "parsed_output", None)
            if isinstance(parsed_output, schema_cls):
                return parsed_output, total_usage

            cleaned = strip_thinking_and_fences(raw_text)
            if not cleaned:
                raise ValueError("Model returned an empty JSON response.")
            return schema_cls.model_validate_json(cleaned), total_usage
        except (ValidationError, json.JSONDecodeError) as exc:
            if _is_truncated_json_error(exc) and retry_idx < MAX_ANTHROPIC_TRUNCATION_RETRIES:
                _advance_truncation_retry(retry_idx)
                continue
            raise
        except AnthropicRefusalError as exc:
            if any(total_usage.values()) and not any(exc.usage.values()):
                raise AnthropicRefusalError(
                    str(exc),
                    usage=total_usage,
                    text=exc.text,
                    reason=getattr(exc, "reason", "stop_reason='refusal'"),
                ) from exc
            raise
        except Exception as exc:
            if is_anthropic_content_filter_error(exc):
                raise AnthropicRefusalError(
                    f"Anthropic JSON request blocked by content filtering policy (HTTP 400): {exc}",
                    usage=total_usage,
                    reason="http_400_content_filter",
                ) from exc
            raise

    raise RuntimeError("Exhausted Anthropic JSON truncation retries.")
