"""Multi-provider smoke test for LoreLock Studio API connectivity and translation."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, load_dotenv

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import app_paths  # noqa: E402
import llm_client  # noqa: E402
import secret_store  # noqa: E402

SAMPLE_SOURCE_TEXT = "高武校长，我的实力是全校总和！"
SYSTEM_PROMPT = "You are a literary Chinese-to-English translator. Output only the English translation."
USER_PROMPT = (
    "Translate the following Chinese web novel sentence into natural English. "
    "Output only the English translation:\n\n"
    f"{SAMPLE_SOURCE_TEXT}"
)

_PROVIDER_ENV_KEY: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "local": "LOCAL_API_KEY",
}


def _resolve_provider_key(
    provider: str,
    *,
    explicit_key: str | None,
    data_dir: Path,
) -> tuple[str, list[str]]:
    """Resolve effective API key for `provider` and gather known secrets for redaction."""
    env_var = _PROVIDER_ENV_KEY.get(provider, "")
    vault_secrets = secret_store.load_secrets(data_dir, auto_migrate=False)
    dotenv_map: dict[str, str] = {}
    for candidate_env in (data_dir / ".env", Path.cwd() / ".env"):
        if candidate_env.is_file():
            try:
                for k, v in (dotenv_values(candidate_env) or {}).items():
                    if k and v is not None and k not in dotenv_map:
                        dotenv_map[str(k)] = str(v)
            except Exception:
                pass

    known_secrets: list[str] = [
        *[v for v in vault_secrets.values() if v],
        *[os.getenv(k, "").strip() for k in _PROVIDER_ENV_KEY.values() if os.getenv(k, "").strip()],
    ]
    if explicit_key is not None and str(explicit_key).strip():
        cleaned = str(explicit_key).strip()
        known_secrets.append(cleaned)
        return cleaned, known_secrets

    if env_var:
        from_vault = str(vault_secrets.get(env_var) or "").strip()
        if from_vault:
            return from_vault, known_secrets
        from_env = os.getenv(env_var, "").strip()
        if from_env:
            return from_env, known_secrets
        from_dotenv = str(dotenv_map.get(env_var) or "").strip()
        if from_dotenv:
            known_secrets.append(from_dotenv)
            return from_dotenv, known_secrets

    return "", known_secrets


def _friendly_connection_error(raw_error: str, provider: str) -> str:
    """Format an API connection failure into a concise plain-English message."""
    lowered = raw_error.lower()
    if any(tok in lowered for tok in ("401", "403", "unauthorized", "invalid api key", "invalid_api_key", "authentication", "permission denied")):
        return f"API key rejected by {provider} (HTTP 401/403). Double-check the key and try again."
    if any(tok in lowered for tok in ("insufficient", "quota", "credit", "balance", "billing", "402")):
        return f"{provider} account has no remaining credits or billing is not enabled."
    if any(tok in lowered for tok in ("429", "rate limit", "too many requests")):
        return f"{provider} is rate-limiting requests right now (HTTP 429). Key is recognized; retry shortly."
    if any(tok in lowered for tok in ("timed out", "timeout", "connection", "refused", "name resolution", "getaddrinfo")):
        return f"Could not reach {provider} server ({raw_error}). Check your internet or Base URL."
    return raw_error


def test_provider_connection(
    provider: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Run a tiny 1-line connectivity & auth check against `provider` and return a structured result."""
    prov = str(provider or "").strip().lower()
    if prov not in _PROVIDER_ENV_KEY:
        return {
            "ok": False,
            "provider": prov,
            "model": "",
            "latency_ms": 0,
            "error": f"Unsupported provider: {provider!r}",
        }

    resolved_dir = Path(data_dir).resolve() if data_dir is not None else app_paths.get_data_dir()
    resolved_model = "tts-1" if prov == "openai" else llm_client.resolve_model(prov, model)
    effective_key, known_secrets = _resolve_provider_key(
        prov,
        explicit_key=api_key,
        data_dir=resolved_dir,
    )

    env_var = _PROVIDER_ENV_KEY[prov]
    if prov != "local" and not effective_key:
        return {
            "ok": False,
            "provider": prov,
            "model": resolved_model,
            "latency_ms": 0,
            "error": f"{env_var} is missing. Save or paste an API key first.",
        }

    t0 = time.monotonic()
    try:
        if prov == "openai":
            from openai import OpenAI

            client = OpenAI(api_key=effective_key)
            client.models.retrieve("tts-1")
            latency_ms = int(round((time.monotonic() - t0) * 1000))
            return {
                "ok": True,
                "provider": prov,
                "model": "tts-1",
                "latency_ms": latency_ms,
                "message": f"Connected (tts-1, {latency_ms}ms)",
            }

        if prov == "gemini":
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=effective_key)
            response = client.models.generate_content(
                model=resolved_model,
                contents=USER_PROMPT,
                config=types.GenerateContentConfig(
                    thinking_config=types.ThinkingConfig(
                        thinking_level=types.ThinkingLevel.LOW,
                    )
                ),
            )
            translation = (response.text or "").strip()
            if not translation:
                raise RuntimeError("Model returned an empty response.")
            latency_ms = int(round((time.monotonic() - t0) * 1000))
            return {
                "ok": True,
                "provider": prov,
                "model": resolved_model,
                "latency_ms": latency_ms,
                "sample": translation[:120],
                "message": f"Connected ({resolved_model}, {latency_ms}ms)",
            }

        if prov in ("deepseek", "local", "openrouter"):
            client = llm_client.get_openai_client(
                prov,
                base_url=base_url,
                api_key=effective_key if effective_key else None,
            )
            translation, _usage = llm_client.call_openai_prose(
                client,
                provider=prov,
                model=resolved_model,
                system_instruction=SYSTEM_PROMPT,
                prompt=USER_PROMPT,
            )
        elif prov == "anthropic":
            client = llm_client.get_anthropic_client(
                api_key=effective_key,
                base_url=base_url,
            )
            translation, _usage = llm_client.call_anthropic_prose(
                client,
                model=resolved_model,
                system_instruction=SYSTEM_PROMPT,
                prompt=USER_PROMPT,
            )
        else:  # pragma: no cover
            raise RuntimeError(f"Unsupported provider: {prov}")

        latency_ms = int(round((time.monotonic() - t0) * 1000))
        return {
            "ok": True,
            "provider": prov,
            "model": resolved_model,
            "latency_ms": latency_ms,
            "sample": str(translation).strip()[:120],
            "message": f"Connected ({resolved_model}, {latency_ms}ms)",
        }
    except Exception as exc:
        latency_ms = int(round((time.monotonic() - t0) * 1000))
        redacted = secret_store.redact_secrets(str(exc), known_secrets)
        return {
            "ok": False,
            "provider": prov,
            "model": resolved_model,
            "latency_ms": latency_ms,
            "error": _friendly_connection_error(redacted, prov),
        }


def build_parser() -> argparse.ArgumentParser:
    """Build argument parser for multi-provider smoke testing."""
    parser = argparse.ArgumentParser(
        description="Verify provider API key and run a one-sentence translation smoke test."
    )
    parser.add_argument(
        "--provider",
        choices=["gemini", "deepseek", "anthropic", "local", "openrouter", "openai"],
        default="gemini",
        help="Provider backend to test (default: gemini).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Optional model override for the selected provider.",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    """Run a single-sentence smoke test against the requested provider."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    data_dir = app_paths.get_data_dir()
    data_env = data_dir / ".env"
    if data_env.is_file():
        load_dotenv(dotenv_path=data_env, override=False)
    load_dotenv(override=False)
    secret_store.load_secrets_into_env(data_dir, override=False)
    args = build_parser().parse_args(argv)
    provider = str(args.provider or "gemini").strip().lower()

    if provider == "openai":
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is missing. Set it in .env or environment variables.")
        from openai import OpenAI

        client = OpenAI(api_key=api_key)
        client.models.retrieve("tts-1")
        print("Provider: openai")
        print("Model: tts-1")
        print("Status: OK (API key verified for TTS)")
        return

    err = llm_client.validate_provider_env(provider)
    if err:
        raise RuntimeError(err)

    model = llm_client.resolve_model(provider, args.model)

    if provider == "gemini":
        from google import genai
        from google.genai import types

        client = genai.Client()
        response = client.models.generate_content(
            model=model,
            contents=USER_PROMPT,
            config=types.GenerateContentConfig(
                thinking_config=types.ThinkingConfig(
                    thinking_level=types.ThinkingLevel.LOW,
                )
            ),
        )
        translation = (response.text or "").strip()
        if not translation:
            raise RuntimeError("Model returned an empty translation.")
        usage = response.usage_metadata
        if usage is None:
            raise RuntimeError("Response did not include usage_metadata.")
        input_tokens = usage.prompt_token_count or 0
        output_tokens = usage.candidates_token_count or 0
        thought_tokens = usage.thoughts_token_count or 0
        print(f"Provider: {provider}")
        print(f"Model: {model}")
        print(f"Translation: {translation}")
        print(f"Input tokens: {input_tokens}")
        print(f"Output tokens: {output_tokens}")
        print(f"Thought tokens: {thought_tokens}")
        return

    if provider in ("deepseek", "local", "openrouter"):
        client = llm_client.get_openai_client(provider)
        translation, usage = llm_client.call_openai_prose(
            client,
            provider=provider,
            model=model,
            system_instruction=SYSTEM_PROMPT,
            prompt=USER_PROMPT,
        )
    elif provider == "anthropic":
        client = llm_client.get_anthropic_client()
        translation, usage = llm_client.call_anthropic_prose(
            client,
            model=model,
            system_instruction=SYSTEM_PROMPT,
            prompt=USER_PROMPT,
        )
    else:
        raise RuntimeError(f"Unsupported provider: {provider}")

    print(f"Provider: {provider}")
    print(f"Model: {model}")
    print(f"Translation: {translation}")
    print(f"Input tokens: {usage.get('input_tokens', usage.get('input', 0))}")
    print(f"Output tokens: {usage.get('output_tokens', usage.get('output', 0))}")


if __name__ == "__main__":
    main()
