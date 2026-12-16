"""Multi-provider smoke test for LoreLock Studio API connectivity and translation."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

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
