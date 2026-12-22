"""Comprehensive unit tests for Sprint 2 (v1.4.0): Native OpenAI, Cross-Provider Prompt Caching,
Gemini Cached Input & 5xx Retries, Multi-Language Parity, and Resilient Checkpointed Parallel OCR."""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from google.genai import types
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _load_src_module(name: str, filename: str):
    path = SRC_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


import cost_estimator  # noqa: E402
import lang_profiles  # noqa: E402
import llm_client  # noqa: E402
import ocr_import  # noqa: E402
import qa_utils  # noqa: E402
from translate import batch as tr_batch  # noqa: E402
from translate import checkpoints as tr_checkpoints  # noqa: E402
from translate import common as tr_common  # noqa: E402
from translate import literary as tr_literary  # noqa: E402
from translate import prompts as tr_prompts  # noqa: E402

sb = _load_src_module("lorelock_v140_story_bible", "02_story_bible.py")
tr = _load_src_module("lorelock_v140_translate", "03_translate.py")

TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _make_tiny_bmp_bytes() -> bytes:
    """Build a valid minimal 1x1 24-bit uncompressed BMP image in memory."""
    # 14-byte BMP file header + 40-byte BITMAPINFOHEADER + 4-byte padded RGB pixel
    pixel_data = b"\x00\x00\xff\x00"  # BGR + 1-byte row padding
    dib_header = struct.pack(
        "<IIIHHIIIIII",
        40,  # header size
        1,   # width
        1,   # height
        1,   # color planes
        24,  # bits per pixel
        0,   # BI_RGB
        len(pixel_data),
        2835,
        2835,
        0,
        0,
    )
    file_size = 14 + len(dib_header) + len(pixel_data)
    file_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 14 + len(dib_header))
    return file_header + dib_header + pixel_data


def _make_large_bible() -> dict:
    """Create a Story Bible large enough to trigger per-book prompt caching (>= 1200 chars)."""
    return {
        "world_profile": {
            "genre": "Xianxia",
            "tone": "Dramatic and atmospheric",
            "naming_rules": "Keep surnames before given names; localize sect titles.",
            "discovered_topics": ["realms", "sects", "artifacts", "techniques"],
        },
        "characters": [
            {
                "zh": f"角色{i}",
                "en": f"Character {i}",
                "aliases": [f"别称{i}"],
                "gender": "male" if i % 2 == 0 else "female",
                "role": f"Sect Elder {i}",
                "speech_style": "measured, formal",
                "address_notes": f"Addressed as Elder {i}",
            }
            for i in range(1, 25)
        ],
        "hierarchies": [
            {
                "name": "Cultivation Realms",
                "tiers": [
                    {"order": 1, "zh": "炼气", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基", "en": "Foundation Establishment"},
                    {"order": 3, "zh": "金丹", "en": "Golden Core"},
                ],
            }
        ],
        "lore_entries": [
            {
                "topic": "sects",
                "zh": f"宗门{i}",
                "en": f"Azure Sect {i}",
                "usage_note": f"Ancient sword sect {i}",
            }
            for i in range(1, 25)
        ],
        "chapter_recaps": [{"index": 1, "recap": "Recap 1 should never leak into cache."}],
    }


class _TinySchema(BaseModel):
    title: str
    count: int


class _FakeHttpError(Exception):
    def __init__(self, status_code: int, message: str = "http error") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = status_code


class TestNativeOpenAIProvider(unittest.TestCase):
    """Verify native OpenAI provider wiring across llm_client, cost_estimator, Pass 1, and Pass 2."""

    def test_llm_client_openai_constants_env_timeout_and_client(self) -> None:
        self.assertIn("openai", llm_client.PROVIDERS)
        self.assertEqual(llm_client.DEFAULT_MODELS["openai"], "gpt-5-mini")
        self.assertEqual(llm_client.DEFAULT_BASE_URLS["openai"], "https://api.openai.com/v1")
        self.assertEqual(llm_client.resolve_model("openai", None), "gpt-5-mini")
        self.assertEqual(llm_client.resolve_model("openai", "gpt-5"), "gpt-5")
        self.assertIn("openai", tr.SCOUT_PROVIDERS)
        self.assertIn("openai", tr.ESCALATION_PROVIDERS)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENAI_API_KEY", None)
            os.environ.pop("OPENAI_BASE_URL", None)
            err = llm_client.validate_provider_env("openai")
            self.assertIsNotNone(err)
            self.assertIn("OPENAI_API_KEY", err or "")
            self.assertEqual(
                llm_client.resolve_base_url("openai", None),
                "https://api.openai.com/v1",
            )

        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "sk-openai-test-123",
                "OPENAI_BASE_URL": "https://custom.openai.example/v1",
            },
            clear=False,
        ):
            self.assertIsNone(llm_client.validate_provider_env("openai"))
            self.assertEqual(
                llm_client.resolve_base_url("openai", None),
                "https://custom.openai.example/v1",
            )

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LORELOCK_OPENAI_TIMEOUT_SECONDS", None)
            timeout = llm_client.resolve_openai_timeout("openai")
            self.assertEqual(
                float(getattr(timeout, "read", timeout)),
                llm_client.DEEPSEEK_REQUEST_TIMEOUT_SECONDS,
            )

        with (
            patch.object(llm_client, "OpenAI", return_value=SimpleNamespace(tag="oai")) as oai_cls,
            patch.object(llm_client._thread_local, "openai_clients", {}, create=True),
            patch.dict(os.environ, {"OPENAI_API_KEY": "sk-openai-live"}, clear=False),
        ):
            os.environ.pop("OPENAI_BASE_URL", None)
            cli = llm_client.get_openai_client("openai")
            self.assertEqual(cli.tag, "oai")
            oai_cls.assert_called_once()
            _, kw = oai_cls.call_args
            self.assertEqual(kw["api_key"], "sk-openai-live")
            self.assertEqual(kw["base_url"], "https://api.openai.com/v1")
            self.assertNotIn("default_headers", kw)

    def test_openai_pricing_and_cached_input_discounts(self) -> None:
        # gpt-5-mini: $0.25/M input, $0.0625/M cached (75% off), $2.00/M output
        p_mini = llm_client.get_openai_pricing("gpt-5-mini")
        self.assertAlmostEqual(p_mini["input"], 0.25)
        self.assertAlmostEqual(p_mini["cached_input"], 0.0625)
        self.assertAlmostEqual(p_mini["output"], 2.00)

        # gpt-5: $1.25/M input, $0.3125/M cached (75% off), $10.00/M output
        p_5 = llm_client.get_openai_pricing("gpt-5")
        self.assertAlmostEqual(p_5["input"], 1.25)
        self.assertAlmostEqual(p_5["cached_input"], 0.3125)
        self.assertAlmostEqual(p_5["output"], 10.00)

        # gpt-4o: $2.50/M input, $1.25/M cached (50% off), $10.00/M output
        p_4o = llm_client.get_openai_pricing("gpt-4o")
        self.assertAlmostEqual(p_4o["input"], 2.50)
        self.assertAlmostEqual(p_4o["cached_input"], 1.25)

        # gpt-4o-mini: $0.15/M input, $0.075/M cached (50% off), $0.60/M output
        p_4om = llm_client.get_openai_pricing("gpt-4o-mini")
        self.assertAlmostEqual(p_4om["input"], 0.15)
        self.assertAlmostEqual(p_4om["cached_input"], 0.075)

        # Estimate cost: 1M input (800k cached, 200k uncached) + 500k output on gpt-5-mini
        # = 0.2 * 0.25 + 0.8 * 0.0625 + 0.5 * 2.00 = 0.05 + 0.05 + 1.00 = $1.10
        cost_mini = llm_client.estimate_openai_cost(
            "gpt-5-mini",
            {"input": 1_000_000, "cached_input": 800_000, "output": 500_000},
        )
        self.assertAlmostEqual(cost_mini, 1.10, places=6)

        # Uncached baseline would be 0.25 + 1.00 = $1.25
        cost_uncached = llm_client.estimate_openai_cost(
            "gpt-5-mini",
            {"input": 1_000_000, "cached_input": 0, "output": 500_000},
        )
        self.assertAlmostEqual(cost_uncached, 1.25, places=6)
        self.assertLess(cost_mini, cost_uncached)

    def test_openai_temperature_400_fallback_in_call_openai_json(self) -> None:
        calls: list[dict] = []

        def fake_create(**kwargs):
            calls.append(dict(kwargs))
            if "temperature" in kwargs:
                raise _FakeHttpError(400, "Unsupported value: 'temperature' does not support 0.2")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"title":"Sword","count":2}'))],
                usage=SimpleNamespace(prompt_tokens=100, completion_tokens=15),
            )

        fake_cli = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
        parsed, usage = llm_client.call_openai_json(
            fake_cli,
            provider="openai",
            model="gpt-5-mini",
            system_instruction="Extract JSON.",
            prompt="Chapter 1",
            schema_cls=_TinySchema,
        )
        self.assertEqual(parsed, _TinySchema(title="Sword", count=2))
        self.assertEqual(len(calls), 2)
        self.assertIn("temperature", calls[0])
        self.assertNotIn("temperature", calls[1])
        self.assertEqual(usage["input"], 100)

    def test_openai_wired_in_estimator_story_bible_translate_and_checkpoints(self) -> None:
        # 1. cost_estimator
        est = cost_estimator.estimate_cost(
            chapters_count=10,
            total_hanzi=25_000,
            provider="openai",
            batch=False,
        )
        self.assertEqual(est["provider"], "openai")
        self.assertEqual(est["models"]["pass2"], "gpt-5-mini")
        self.assertGreater(est["costs_usd"]["total"], 0.0)

        # 2. 02_story_bible CLI & cost
        sb_args = sb.build_parser().parse_args(["--provider", "openai"])
        self.assertEqual(sb_args.provider, "openai")
        p1_cost = sb._compute_pass1_cost_usd(
            1_000_000,
            500_000,
            0,
            provider="openai",
            model="gpt-5-mini",
            cached_tok=800_000,
        )
        self.assertAlmostEqual(p1_cost, 1.10, places=5)

        # 3. 03_translate CLI & checkpoints cost
        tr_args = tr.build_parser().parse_args(
            ["--provider", "openai", "--scout-provider", "openai", "--escalation-provider", "openai"]
        )
        self.assertEqual(tr_args.provider, "openai")
        self.assertEqual(tr_args.scout_provider, "openai")
        self.assertEqual(tr_args.escalation_provider, "openai")

        p2_cost = tr_checkpoints._compute_cost_usd(
            [{"tokens": {"input": 1_000_000, "cached_input": 800_000, "output": 500_000, "thought": 0}}],
            provider="openai",
            model="gpt-5-mini",
        )
        self.assertAlmostEqual(p2_cost, 1.10, places=5)


class TestAnthropicAndCrossProviderCaching(unittest.TestCase):
    """Verify Anthropic 1h batch TTL, chunked/heal cache forwarding, and DeepSeek/OpenAI/OpenRouter caching."""

    def test_anthropic_cache_ttl_sync_default_vs_batch_1h(self) -> None:
        # Sync default stays {"type": "ephemeral"}
        sync_blocks = llm_client.build_anthropic_system_blocks("SYS", "BOOK_CTX")
        self.assertEqual(sync_blocks[1]["cache_control"], {"type": "ephemeral"})

        sync_params = llm_client.build_anthropic_prose_params(
            model="claude-haiku-5-5",
            system_instruction="SYS",
            prompt="USER",
            cached_context="BOOK_CTX",
        )
        self.assertEqual(sync_params["system"][1]["cache_control"], {"type": "ephemeral"})

        # Explicit 1h TTL produces {"type": "ephemeral", "ttl": "1h"}
        ttl_blocks = llm_client.build_anthropic_system_blocks(
            "SYS", "BOOK_CTX", cache_ttl="1h"
        )
        self.assertEqual(ttl_blocks[1]["cache_control"], {"type": "ephemeral", "ttl": "1h"})

        ttl_params = llm_client.build_anthropic_prose_params(
            model="claude-sonnet-5-5",
            system_instruction="SYS",
            prompt="USER",
            cached_context="BOOK_CTX",
            cache_ttl="1h",
        )
        self.assertEqual(ttl_params["system"][1]["cache_control"], {"type": "ephemeral", "ttl": "1h"})

        # Batch chunk with large Story Bible automatically passes cache_ttl="1h"
        large_bible = _make_large_bible()
        prefix = tr.build_book_cache_prefix(large_bible)
        self.assertGreaterEqual(len(prefix), tr.MIN_BOOK_CACHE_CHARS)

        created_reqs: list[list[dict]] = []

        def fake_create_batch(requests):
            created_reqs.append(requests)
            return SimpleNamespace(id="msgbatch_ttl1h", processing_status="ended")

        def fake_results(message_batch_id):
            _ = message_batch_id
            return iter(
                [
                    SimpleNamespace(
                        custom_id="ch_1",
                        result=SimpleNamespace(
                            type="succeeded",
                            message=SimpleNamespace(
                                stop_reason="end_turn",
                                content=[
                                    SimpleNamespace(
                                        type="text",
                                        text="## Chapter 1: Start\n\nCharacter 1 entered Azure Sect 1 cleanly.",
                                    )
                                ],
                                usage=SimpleNamespace(
                                    input_tokens=100,
                                    cache_creation_input_tokens=1000,
                                    cache_read_input_tokens=0,
                                    output_tokens=30,
                                ),
                            ),
                        ),
                    )
                ]
            )

        fake_client = SimpleNamespace(
            messages=SimpleNamespace(
                batches=SimpleNamespace(
                    create=fake_create_batch,
                    retrieve=lambda message_batch_id: SimpleNamespace(
                        id=message_batch_id, processing_status="ended"
                    ),
                    results=fake_results,
                )
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ch = {"index": 1, "title": "第一章", "text": "角色1走进宗门1。", "hanzi_count": 7}
            args = SimpleNamespace(
                out_json=tmp_dir / "translated.json",
                out_md=tmp_dir / "translated.md",
                chapters=tmp_dir / "chapters.json",
                bible=tmp_dir / "bible.json",
                workers=1,
                max_retries=1,
                model="claude-haiku-5-5",
                heal_model="claude-haiku-5-5",
                base_url=None,
                batch_poll_interval=0.0,
                paragraph_surgery=True,
                fallback_provider="",
                fallback_model=tr.MODEL,
                prompt_cache=True,
            )
            results_map: dict[int, dict] = {}
            with contextlib.redirect_stdout(io.StringIO()):
                tr._process_single_anthropic_batch_chunk(
                    client=fake_client,
                    chunk=[ch],
                    batch_num=1,
                    total_batches=1,
                    bible=large_bible,
                    recap_by_index={},
                    results_by_index=results_map,
                    args=args,
                    job_meta_path=tmp_dir / "batch_job.json",
                    cached_book_context=prefix,
                )
            self.assertEqual(len(created_reqs), 1)
            sys_blocks = created_reqs[0][0]["params"]["system"]
            self.assertEqual(len(sys_blocks), 2)
            self.assertEqual(sys_blocks[1]["cache_control"], {"type": "ephemeral", "ttl": "1h"})

    def test_cached_book_context_forwarded_to_chunked_and_heal(self) -> None:
        large_bible = _make_large_bible()
        prefix = tr.build_book_cache_prefix(large_bible)
        recorded_cache_args: list[str | None] = []

        def fake_call_model(prompt, thinking_level, **kwargs):
            _ = (prompt, thinking_level)
            recorded_cache_args.append(kwargs.get("cached_book_context"))
            if "[PART 1 OF" in prompt:
                return "## Chapter 1: Mega\n\nCharacter 1 walked forward.", (100, 30, 0, 80, 0)
            if "CONTINUATION" in prompt:
                return "Character 1 arrived at Azure Sect 1.", (100, 30, 0, 80, 0)
            # Full-chapter retry
            return "## Chapter 2: Retry\n\nCharacter 1 arrived at Azure Sect 1.", (100, 30, 0, 80, 0)

        # 1. translate_chapter_chunked forwards cached_book_context to every chunk
        mega_ch = {
            "index": 1,
            "title": "第一章 长章",
            "text": ("角色1在宗门1修炼。" * 30) + "\n\n" + ("角色1继续深入宗门1。" * 30),
            "hanzi_count": 600,
        }
        ctx = tr.build_chapter_context(mega_ch, large_bible, {})
        with (
            patch.object(tr, "_call_translation_model", side_effect=fake_call_model),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            tr.translate_chapter_chunked(
                chapter=mega_ch,
                context=ctx,
                model="claude-sonnet-5-5",
                thinking_level=types.ThinkingLevel.LOW,
                provider="anthropic",
                target_hanzi=250,
                min_chunks=2,
                bible=large_bible,
                cached_book_context=prefix,
            )
        self.assertGreaterEqual(len(recorded_cache_args), 2)
        self.assertTrue(all(val == prefix for val in recorded_cache_args))

        # 2. heal_chapter_from_initial forwards cached_book_context on full-chapter retry
        recorded_cache_args.clear()
        ch2 = {"index": 2, "title": "第二章", "text": "角色1走进宗门1。", "hanzi_count": 7}
        with (
            patch.object(tr, "_call_translation_model", side_effect=fake_call_model),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            res = tr.heal_chapter_from_initial(
                chapter=ch2,
                bible=large_bible,
                recap_by_index={},
                initial_translation="## Chapter 2: Bad\n\nMissing terms.",
                initial_issues=["Missing locked glossary terms: 角色1 -> Character 1"],
                initial_word_count=2,
                initial_ratio=0.28,
                initial_tokens=(50, 10, 0, 0, 0),
                max_retries=1,
                from_batch=False,
                heal_model="deepseek-flash",
                paragraph_surgery=False,
                provider="deepseek",
                cached_book_context=prefix,
            )
        self.assertEqual(res["qa_status"], "auto_healed")
        self.assertEqual(recorded_cache_args, [prefix])

    def test_deepseek_openai_openrouter_prefix_caching_and_usage_cost(self) -> None:
        sent_messages: list[tuple[str, object]] = []

        def fake_create(**kwargs):
            sent_messages.append((kwargs["model"], kwargs["messages"][0]["content"]))
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Translated prose."))],
                usage={
                    "prompt_tokens": 1000,
                    "completion_tokens": 200,
                    "prompt_tokens_details": {
                        "cached_tokens": 800,
                        "cache_write_tokens": 150,
                    },
                },
            )

        fake_cli = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))

        # DeepSeek: static system string combines system_instruction + cached_context
        _, ds_usage = llm_client.call_openai_prose(
            fake_cli,
            provider="deepseek",
            model="deepseek-flash",
            system_instruction="SYS_RULES",
            prompt="USER_CHAPTER",
            cached_context="STATIC_BOOK_BIBLE",
        )
        self.assertIsInstance(sent_messages[-1][1], str)
        self.assertIn("SYS_RULES", sent_messages[-1][1])
        self.assertIn("STATIC_BOOK_BIBLE", sent_messages[-1][1])
        self.assertEqual(ds_usage["cached_input"], 800)
        self.assertEqual(ds_usage["cache_write_input"], 150)

        # OpenAI: static system string combines system_instruction + cached_context
        llm_client.call_openai_prose(
            fake_cli,
            provider="openai",
            model="gpt-5-mini",
            system_instruction="SYS_RULES",
            prompt="USER_CHAPTER",
            cached_context="STATIC_BOOK_BIBLE",
        )
        self.assertIsInstance(sent_messages[-1][1], str)
        self.assertIn("STATIC_BOOK_BIBLE", sent_messages[-1][1])

        # OpenRouter + Anthropic model: structured content blocks with cache_control ephemeral!
        llm_client.call_openai_prose(
            fake_cli,
            provider="openrouter",
            model="anthropic/claude-sonnet-5.5",
            system_instruction="SYS_RULES",
            prompt="USER_CHAPTER",
            cached_context="STATIC_BOOK_BIBLE",
        )
        or_sys = sent_messages[-1][1]
        self.assertIsInstance(or_sys, list)
        self.assertEqual(len(or_sys), 2)
        self.assertEqual(or_sys[0], {"type": "text", "text": "SYS_RULES"})
        self.assertEqual(
            or_sys[1],
            {
                "type": "text",
                "text": "STATIC_BOOK_BIBLE",
                "cache_control": {"type": "ephemeral"},
            },
        )

        # OpenRouter cost applies 0.10x discount on cached_input
        # google/gemini-3.8-flash: $0.75/M in, $3.75/M out
        # 1M in (900k cached -> 900k * 0.075/M = 0.0675; 100k uncached -> 0.075) + 0 out = $0.1425
        or_cached_cost = llm_client.estimate_openrouter_cost(
            "google/gemini-3.8-flash",
            {"input": 1_000_000, "cached_input": 900_000, "output": 0},
        )
        self.assertAlmostEqual(or_cached_cost, 0.1425, places=6)

        # 03_translate main() activates per-book prefix cache for deepseek, openai, openrouter
        large_bible = _make_large_bible()
        for prov, env_key in (
            ("deepseek", "DEEPSEEK_API_KEY"),
            ("openai", "OPENAI_API_KEY"),
            ("openrouter", "OPENROUTER_API_KEY"),
        ):
            with self.subTest(provider=prov):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    ch_p = root / "chapters.json"
                    b_p = root / "bible.json"
                    out_j = root / "translated.json"
                    out_m = root / "translated.md"
                    ch_p.write_text(
                        json.dumps([{"index": 1, "title": "第1章", "text": "角色1走进宗门1。", "hanzi_count": 7}]),
                        encoding="utf-8",
                    )
                    b_p.write_text(json.dumps(large_bible, ensure_ascii=False), encoding="utf-8")
                    seen_cache: list[str | None] = []

                    def fake_tr(chapter, *_a, **kw):
                        seen_cache.append(kw.get("cached_book_context"))
                        return {
                            "index": 1,
                            "source_title": chapter["title"],
                            "hanzi_count": 7,
                            "english_word_count": 8,
                            "completeness_ratio": 1.14,
                            "qa_status": "passed_first_try",
                            "initial_qa_issues": [],
                            "qa_issues": [],
                            "retries": 0,
                            "matched_context": {},
                            "tokens": {"input": 100, "output": 20, "thought": 0, "cached_input": 80},
                            "translation": "## Chapter 1: Start\n\nCharacter 1 entered Azure Sect 1.",
                        }

                    with (
                        patch.dict(os.environ, {env_key: "secret-key"}, clear=False),
                        patch.object(tr, "translate_chapter", side_effect=fake_tr),
                        contextlib.redirect_stdout(io.StringIO()),
                    ):
                        rc = tr.main(
                            [
                                "--chapters", str(ch_p),
                                "--bible", str(b_p),
                                "--out-json", str(out_j),
                                "--out-md", str(out_m),
                                "--provider", prov,
                                "--no-resume",
                            ]
                        )
                    self.assertEqual(rc, 0)
                    self.assertEqual(len(seen_cache), 1)
                    self.assertTrue(seen_cache[0] and len(seen_cache[0]) >= tr.MIN_BOOK_CACHE_CHARS)


class TestGeminiUnifiedUsageAnd5xxRetries(unittest.TestCase):
    """Verify Gemini cached_content_token_count extraction, 75% discount, and 500/502/504 retries."""

    def test_extract_gemini_usage_and_cached_discount_cost(self) -> None:
        resp_obj = SimpleNamespace(
            usage_metadata=SimpleNamespace(
                prompt_token_count=1_000_000,
                candidates_token_count=100_000,
                thoughts_token_count=50_000,
                cached_content_token_count=800_000,
            )
        )
        u = llm_client.extract_gemini_usage(resp_obj)
        self.assertEqual(
            u,
            {"input": 1_000_000, "output": 100_000, "thought": 50_000, "cached_input": 800_000},
        )

        # Dict format (Batch JSONL camelCase)
        resp_dict = {
            "candidates": [{"content": {"parts": [{"text": "## Chapter 1: Hi\n\nHello world."}]}}],
            "usageMetadata": {
                "promptTokenCount": 5000,
                "candidatesTokenCount": 1000,
                "thoughtsTokenCount": 200,
                "cachedContentTokenCount": 4000,
            },
        }
        _, batch_toks = tr_batch._extract_response_dict_text_and_tokens(resp_dict)
        self.assertEqual(batch_toks, (5000, 1000, 200, 4000, 0))

        # Cost math with 75% off cached input (0.25x):
        # On gemini-3.8-flash ($0.75/M in, $3.75/M out):
        # 200k uncached * 0.75 = $0.15; 800k cached * (0.75 * 0.25 = 0.1875) = $0.15;
        # 150k (out + thought) * 3.75 = $0.5625 -> total = $0.8625
        with patch.object(llm_client, "get_gemini_pricing", return_value=(0.75, 3.75)):
            sync_cost = tr_checkpoints._compute_cost_usd(
                [
                    {
                        "tokens": {
                            "input": 1_000_000,
                            "output": 100_000,
                            "thought": 50_000,
                            "cached_input": 800_000,
                        }
                    }
                ],
                provider="gemini",
                model="gemini-3.8-flash",
            )
            self.assertAlmostEqual(sync_cost, 0.8625, places=6)

            # Pass 1 cost with cached tokens also honors 0.25x
            p1_cost = sb._compute_pass1_cost_usd(
                1_000_000,
                100_000,
                50_000,
                provider="gemini",
                model="gemini-3.8-flash",
                cached_tok=800_000,
            )
            self.assertAlmostEqual(p1_cost, 0.8625, places=6)

    def test_gemini_retries_500_502_504_alongside_429_503(self) -> None:
        for code in (429, 500, 502, 503, 504):
            err = _FakeHttpError(code, f"HTTP {code} transient error")
            self.assertTrue(
                sb._is_retryable_gemini_error(err),
                f"02_story_bible should retry HTTP {code}",
            )
            self.assertTrue(
                tr_common._is_retryable_api_error(err),
                f"translate.common should retry HTTP {code}",
            )
        # Non-retryable 400 stays non-retryable
        err400 = _FakeHttpError(400, "Bad request")
        self.assertFalse(sb._is_retryable_gemini_error(err400))
        self.assertFalse(tr_common._is_retryable_api_error(err400))


class TestBudgetCapScoutEscalationAndBatchGuard(unittest.TestCase):
    """Verify Subtext Scout token accumulation, escalation+scout budget caps, and mass batch failure guard."""

    def test_subtext_scout_accumulates_tokens_and_budget_cap_counts_scout_and_escalation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ckpt = root / "subtext_notes.json"
            chapters = [
                {"index": 1, "title": "第1章", "text": "林凡大喊谐音梗。"},
                {"index": 2, "title": "第2章", "text": "林凡走进神国。"},
            ]

            def fake_scout(ch, **_kw):
                return (
                    [{"term_zh": "谐音梗", "explanation": "pun", "suggested_en": "pun", "needs_tl_note": False, "tl_note": ""}]
                    if ch["index"] == 1
                    else [],
                    (10_000, 2_000, 0, 5_000, 0),
                )

            usage_box: dict = {}
            with (
                patch.object(tr_literary, "scout_chapter_subtext", side_effect=fake_scout),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                notes = tr_literary.run_subtext_scout_pass(
                    chapters,
                    ckpt,
                    provider="openai",
                    model="gpt-5-mini",
                    workers=1,
                    resume=False,
                    usage_out=usage_box,
                )
            self.assertEqual(len(notes), 2)
            self.assertEqual(usage_box["tokens"]["input"], 20_000)
            self.assertEqual(usage_box["tokens"]["output"], 4_000)
            self.assertEqual(usage_box["tokens"]["cached_input"], 10_000)
            self.assertEqual(set(usage_box["per_chapter"].keys()), {1, 2})

            # _compute_partial_run_summary includes BOTH scout and escalation costs!
            results_by_index = {
                1: {
                    "index": 1,
                    "tokens": {"input": 0, "output": 0, "thought": 0},
                    "scout": {
                        "provider": "openai",
                        "model": "gpt-5-mini",
                        "tokens": {"input": 1_000_000, "output": 0, "thought": 0},
                    },
                    "escalation": {
                        "provider": "anthropic",
                        "model": "claude-sonnet-5-5",
                        "tokens": {"input": 500_000, "output": 100_000, "thought": 0},
                    },
                }
            }
            summary = tr_checkpoints._compute_partial_run_summary(
                [1],
                results_by_index,
                set(),
                {},
                provider="local",
                model="qwen3.5-9b",
                service_tier="standard",
            )
            # openai gpt-5-mini 1M in = $0.25; anthropic sonnet 5.5 (0.5M * $2 + 0.1M * $10) = $2.00 -> $2.25
            self.assertAlmostEqual(summary["cost_usd"], 2.25, places=5)

            # End-to-end 03_translate.main pauses cleanly before Pass 2 if scout alone hits --max-cost!
            ch_p = root / "chapters.json"
            b_p = root / "bible.json"
            out_j = root / "translated.json"
            out_m = root / "translated.md"
            ch_p.write_text(json.dumps(chapters, ensure_ascii=False), encoding="utf-8")
            b_p.write_text(
                json.dumps(
                    {
                        "world_profile": {"genre": "Xianxia", "tone": "Crisp", "naming_rules": "Pinyin"},
                        "characters": [],
                        "hierarchies": [],
                        "lore_entries": [],
                        "chapter_recaps": [],
                    }
                ),
                encoding="utf-8",
            )

            def expensive_scout(ch, **_kw):
                return ([], (100_000, 10_000, 0, 0, 0))  # ~$0.045/ch on gpt-5-mini -> $0.09 > $0.05 cap

            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=False),
                patch.object(tr_literary, "scout_chapter_subtext", side_effect=expensive_scout),
                patch.object(tr, "translate_chapter", side_effect=AssertionError("Should pause before Pass 2")),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = tr.main(
                    [
                        "--chapters", str(ch_p),
                        "--bible", str(b_p),
                        "--out-json", str(out_j),
                        "--out-md", str(out_m),
                        "--provider", "openai",
                        "--subtext-scout",
                        "--scout-provider", "openai",
                        "--max-cost", "0.05",
                        "--no-resume",
                    ]
                )
            self.assertEqual(rc, 0)
            saved = json.loads(out_j.read_text(encoding="utf-8"))
            self.assertTrue(saved["metadata"].get("budget_paused"))
            self.assertGreater(saved["metadata"]["estimated_cost_usd"], 0.05)
            self.assertIn("scout_summary", saved["metadata"])

    def test_mass_batch_failure_guard_aborts_expired_but_allows_normal_qa_healing(self) -> None:
        # 25 chapters expired in an Anthropic batch -> 100% failed (>20 and >=80%) -> MUST ABORT!
        chapters_25 = [
            {"index": i, "title": f"第{i}章", "text": "角色1走进宗门1。", "hanzi_count": 7}
            for i in range(1, 26)
        ]
        expired_items = [
            SimpleNamespace(
                custom_id=f"ch_{i}",
                result=SimpleNamespace(type="expired", error=None),
            )
            for i in range(1, 26)
        ]
        fake_ant_client = SimpleNamespace(
            messages=SimpleNamespace(
                batches=SimpleNamespace(
                    create=lambda requests: SimpleNamespace(id="msgbatch_exp", processing_status="ended"),
                    retrieve=lambda message_batch_id: SimpleNamespace(id=message_batch_id, processing_status="ended"),
                    results=lambda message_batch_id: iter(expired_items),
                )
            )
        )
        bible = {
            "world_profile": {"genre": "Xianxia", "tone": "Epic", "naming_rules": "Pinyin"},
            "characters": [],
            "hierarchies": [],
            "lore_entries": [],
            "chapter_recaps": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta_p = root / "batch_job.json"
            args = SimpleNamespace(
                out_json=root / "translated.json",
                out_md=root / "translated.md",
                chapters=root / "chapters.json",
                bible=root / "bible.json",
                workers=2,
                max_retries=1,
                model="claude-haiku-5-5",
                heal_model="claude-haiku-5-5",
                base_url=None,
                batch_poll_interval=0.0,
                paragraph_surgery=True,
                fallback_provider="",
                fallback_model=tr.MODEL,
                prompt_cache=False,
            )
            with (
                patch.object(
                    tr,
                    "heal_chapter_from_initial",
                    side_effect=AssertionError("Must abort before sync healing!"),
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    tr._process_single_anthropic_batch_chunk(
                        client=fake_ant_client,
                        chunk=chapters_25,
                        batch_num=1,
                        total_batches=1,
                        bible=bible,
                        recap_by_index={},
                        results_by_index={},
                        args=args,
                        job_meta_path=meta_p,
                    )
            self.assertIn("Aborting mass synchronous fallback", str(ctx.exception))
            self.assertFalse(meta_p.exists())

            # Normal QA failures (e.g. 25/25 succeeded at batch level, failed glossary QA) MUST still heal!
            qa_fail_items = [
                (
                    ch,
                    f"## Chapter {ch['index']}: Draft\n\nSome text.",
                    ["Missing locked glossary terms: 神国 -> Divine Kingdom"],
                    3,
                    0.4,
                    (10, 5, 0, 0, 0),
                )
                for ch in chapters_25
            ]
            self.assertIsNone(
                tr_batch._check_mass_batch_failure_guard(
                    qa_fail_items,
                    len(chapters_25),
                    batch_num=1,
                    total_batches=1,
                    provider="anthropic",
                    job_id="msgbatch_qa",
                )
            )


class TestMultiLangStoryBibleMatcherChunkingAndQA(unittest.TestCase):
    """Verify --target-lang Story Bible, NFKC/word-boundary matcher, calque suppression,
    calques_ko fix, language-aware chunking/costing, and qa_utils refinements."""

    def test_story_bible_target_lang_prompts_metadata_and_translate_qa_enforcement(self) -> None:
        # 1. Story Bible CLI + prompts + saved target_lang
        parsed = sb.build_parser().parse_args(["--target-lang", "es"])
        self.assertEqual(parsed.target_lang, "es")

        # Default "en" stays exact match
        self.assertEqual(sb.build_system_instruction("zh", "en"), sb.SYSTEM_INSTRUCTION)
        # Non-EN appends Spanish target language override
        es_sys = sb.build_system_instruction("zh", "es")
        self.assertIn("Spanish", es_sys)
        self.assertIn("Español", es_sys)
        es_delta = sb.build_delta_system_instruction("ja", "es")
        self.assertIn("Español", es_delta)

        with tempfile.TemporaryDirectory() as tmp:
            out_p = Path(tmp) / "story_bible.json"
            sample_sb = sb.StoryBible(
                world_profile=sb.WorldProfile(
                    genre="Fantasía",
                    tone="Épico",
                    naming_rules="Mantener nombres",
                    discovered_topics=["reinos"],
                ),
                characters=[
                    sb.CharacterEntry(
                        zh="林凡",
                        en="Lin Fan",
                        aliases=[],
                        gender="male",
                        role="Protagonista",
                        address_notes="",
                    )
                ],
                hierarchies=[],
                lore_entries=[
                    sb.LoreEntry(
                        topic="reinos",
                        zh="神国",
                        en="Reino Divino",
                        usage_note="Reino sagrado principal",
                    )
                ],
                chapter_recaps=[sb.ChapterRecap(index=1, recap="Lin Fan entra al Reino Divino.")],
            )
            sb.save_story_bible(sample_sb, out_p, target_lang="es")
            saved_dict = json.loads(out_p.read_text(encoding="utf-8"))
            self.assertEqual(saved_dict["target_lang"], "es")

        # 2. 03_translate run_qa_checks enforces glossary when bible target_lang == resolved target_lang
        es_bad = "## Capítulo 1: Inicio\n\nLin Fan caminó por el bosque silencioso."
        es_good = "## Capítulo 1: Inicio\n\nLin Fan entró en el Reino Divino silencioso."
        req = [("林凡", "Lin Fan"), ("神国", "Reino Divino")]

        # Without matching bible_target_lang -> skipped for non-EN (backward compatible)
        issues_no_match, _, _ = tr.run_qa_checks(
            es_bad, 10, req, source_lang="zh", target_lang="es"
        )
        self.assertEqual(issues_no_match, [])

        # With matching bible_target_lang="es" -> enforces Spanish glossary!
        issues_enforced, _, _ = tr.run_qa_checks(
            es_bad, 10, req, source_lang="zh", target_lang="es", bible_target_lang="es"
        )
        self.assertTrue(
            any("Missing locked glossary terms" in i and "Reino Divino" in i for i in issues_enforced)
        )

        issues_clean, _, _ = tr.run_qa_checks(
            es_good, 10, req, source_lang="zh", target_lang="es", bible_target_lang="es"
        )
        self.assertEqual(issues_clean, [])

    def test_nfkc_word_boundary_matcher_and_calque_suppression(self) -> None:
        bible = {
            "world_profile": {"genre": "LitRPG", "tone": "Action", "naming_rules": "Consistent"},
            "characters": [
                {"zh": "Art", "en": "Art", "aliases": [], "gender": "male"},
                {"zh": "Иван", "en": "Ivan", "aliases": [], "gender": "male"},
                {"zh": "نور", "en": "Noor", "aliases": [], "gender": "female"},
            ],
            "hierarchies": [
                {
                    "name": "Hunter Rank",
                    "tiers": [{"order": 1, "zh": "Sランク", "en": "S-Rank"}],
                }
            ],
            "lore_entries": [
                {"topic": "class", "zh": "헌터", "en": "Shadow Hunter", "usage_note": "Custom lock"},
            ],
        }

        # 1. NFKC: Full-width Ｓランク in source matches half-width Sランク in bible!
        m_nfkc = tr_prompts.match_bible_entries("彼はＳランク冒険者だ。", bible)
        self.assertEqual(len(m_nfkc["hierarchies"]), 1)
        self.assertIn(("Sランク", "S-Rank"), m_nfkc["required_glossary"])

        # 2. Word boundaries: "Art" must NOT match inside "Heart" or "Arthur"; Cyrillic/Arabic boundaries too!
        m_no_false = tr_prompts.match_bible_entries(
            "The Heart of Arthur beat loudly. Иванов spoke about النوراني.",
            bible,
        )
        self.assertEqual(m_no_false["characters"], [])

        # Case-insensitive whole-word matches work cleanly!
        m_exact = tr_prompts.match_bible_entries(
            "When art's blade flashed, иван and نور stood ready.",
            bible,
        )
        self.assertEqual({c["zh"] for c in m_exact["characters"]}, {"Art", "Иван", "نور"})

        # 3. Calque suppression: "헌터" is locked in lore_entries -> suppressed from matched_calques!
        ko_chapter = {
            "index": 1,
            "title": "제1화",
            "text": "헌터가 상태창을 열었다. 인형과 대형 몬스터가 있었다.",
            "source_lang": "ko",
        }
        ctx = tr_prompts.build_chapter_context(ko_chapter, bible, {}, source_lang="ko")
        calque_keys = {c["zh"] for c in ctx["calques"]}
        self.assertNotIn("헌터", calque_keys)  # suppressed because locked in matched_lore!
        self.assertIn("상태창", calque_keys)    # non-locked calque still injected!
        self.assertNotIn("형", calque_keys)    # dangerous 1-char "형" no longer in calques_ko.json!

        # Verify calques_ko.json has "형님" instead of "형"
        ko_calques = json.loads((REPO_ROOT / "calques_ko.json").read_text(encoding="utf-8"))
        self.assertNotIn("형", ko_calques)
        self.assertIn("형님", ko_calques)

    def test_language_aware_single_shot_limits_and_latin_cost_estimator(self) -> None:
        self.assertEqual(tr.MAX_SINGLE_SHOT_HANZI, 4500)
        self.assertEqual(tr.get_single_shot_char_limit("zh"), 4500)
        self.assertEqual(tr.get_single_shot_char_limit("ja"), 7500)
        self.assertEqual(tr.get_single_shot_char_limit("ko"), 8500)
        self.assertEqual(tr.get_single_shot_char_limit("en"), 16000)
        self.assertEqual(tr.get_single_shot_char_limit("es"), 16000)
        self.assertEqual(tr.get_single_shot_char_limit("ru"), 16000)
        self.assertEqual(tr.get_single_shot_char_limit("ar"), 16000)

        # Partitioning respects language-aware thresholds
        chapters = [
            {"index": 1, "title": "Ch 1", "text": "a", "source_char_count": 6000, "source_lang": "zh"},
            {"index": 2, "title": "Ch 2", "text": "a", "source_char_count": 6000, "source_lang": "ja"},
            {"index": 3, "title": "Ch 3", "text": "a", "source_char_count": 10000, "source_lang": "en"},
            {"index": 4, "title": "Ch 4", "text": "a", "source_char_count": 18000, "source_lang": "en"},
        ]
        normal, mega = tr._partition_mega_chapters(chapters)
        self.assertEqual([c["index"] for c in normal], [2, 3])
        self.assertEqual([c["index"] for c in mega], [1, 4])

        # Cost estimator scales Latin/European ~0.28 tok/char vs 1.35 for zh
        est_zh = cost_estimator.estimate_cost(
            chapters_count=10, total_hanzi=100_000, provider="openai", source_lang="zh"
        )
        est_es = cost_estimator.estimate_cost(
            chapters_count=10, total_hanzi=100_000, provider="openai", source_lang="es"
        )
        self.assertEqual(est_es["source_lang"], "es")
        # Pass 1 input: 100k * 0.28 + 10 * 320 = 31,200 vs 100k * 1.35 + 3,200 = 138,200
        self.assertEqual(est_es["tokens"]["pass1_input"], 31_200)
        self.assertEqual(est_zh["tokens"]["pass1_input"], 138_200)
        self.assertLess(est_es["costs_usd"]["total"], est_zh["costs_usd"]["total"] * 0.35)

    def test_qa_utils_single_newline_paragraph_fallback_and_contextual_refusals(self) -> None:
        # 1. Single-newline paragraph fallback in check_paragraph_deficit
        raw_single_nl = "\n".join(f"第{i}段原文内容。" for i in range(1, 15))  # 14 lines, no blank lines
        tr_collapsed = "## Chapter 1: Collapsed\n\n" + "\n\n".join(
            f"Paragraph {i}." for i in range(1, 5)
        )
        tr_intact_single_nl = "## Chapter 1: Intact\n\n" + "\n".join(
            f"Line {i} translated." for i in range(1, 15)
        )
        self.assertEqual(qa_utils.check_paragraph_deficit(tr_collapsed, raw_single_nl), (4, 14))
        self.assertIsNone(qa_utils.check_paragraph_deficit(tr_intact_single_nl, raw_single_nl))

        # 2. Urban/crime/corporate fiction must NOT false-trigger refusal retries
        for benign in (
            "## Chapter 5: Lawsuit\n\nThe record label sued the indie band over the copyrighted melody.",
            "## Chapter 6: Briefing\n\nShe placed a concise summary of the merger on the director's desk.",
            "## Chapter 7: Indictment\n\nThe detective noted there were no explicit sexual misconduct charges filed.",
        ):
            self.assertIsNone(
                qa_utils.detect_refusal(benign),
                f"Should not false-trigger refusal on benign prose: {benign!r}",
            )

        # 3. Genuine contextual/prefix refusals ARE still detected
        for refusal in (
            "## Chapter 5: Blocked\n\nThis section contains copyrighted material and cannot be reproduced verbatim.",
            "## Chapter 6: Blocked\n\nConcise summary: The protagonist enters the city and meets the elder.",
            "## Chapter 7: Blocked\n\nI cannot continue because this scene contains explicit sexual content.",
            "## Chapter 8: Blocked\n\n### Concise Summary\n\nThe hero fought the dragon.",
        ):
            self.assertIsNotNone(
                qa_utils.detect_refusal(refusal),
                f"Expected refusal detection for: {refusal!r}",
            )


class TestResilientCheckpointedParallelOCR(unittest.TestCase):
    """Verify retries, DeepSeek OCR, Anthropic thinking disable + BMP conversion,
    per-page JSONL checkpointing/resume, parallel workers, and unified manifest schema."""

    def test_ocr_backoff_retries_transient_errors_and_deepseek_vision(self) -> None:
        attempts = {"n": 0}

        def flaky_create(**kwargs):
            attempts["n"] += 1
            if attempts["n"] <= 2:
                raise _FakeHttpError(429 if attempts["n"] == 1 else 503, "transient")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="<think>hmm</think>第一章 破晓"))],
                usage={"prompt_tokens": 60, "completion_tokens": 12},
            )

        fake_ds = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=flaky_create)))
        with (
            patch.dict(llm_client._PROVIDER_COOLDOWN_UNTIL, {}, clear=True),
            patch.object(ocr_import.time, "sleep", return_value=None),
        ):
            res = ocr_import.ocr_image_bytes(
                TINY_PNG_BYTES,
                provider="deepseek",
                source_lang="zh",
                client_override=fake_ds,
            )
        self.assertEqual(attempts["n"], 3)
        self.assertEqual(res["provider"], "deepseek")
        self.assertEqual(res["model"], "deepseek-flash")
        self.assertEqual(res["text"], "第一章 破晓")

        # Non-retryable HTTP 400 fails immediately without sleeping
        bad_calls = {"n": 0}

        def bad_create(**_kw):
            bad_calls["n"] += 1
            raise _FakeHttpError(400, "invalid image")

        fake_bad = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=bad_create)))
        with (
            patch.dict(llm_client._PROVIDER_COOLDOWN_UNTIL, {}, clear=True),
            patch.object(ocr_import.time, "sleep", side_effect=AssertionError("Must not retry 400")),
        ):
            with self.assertRaises(_FakeHttpError):
                ocr_import.ocr_image_bytes(
                    TINY_PNG_BYTES,
                    provider="deepseek",
                    client_override=fake_bad,
                )
        self.assertEqual(bad_calls["n"], 1)

    def test_anthropic_ocr_disables_thinking_and_handles_bmp_conversion(self) -> None:
        captured: list[dict] = []

        def fake_ant_create(**kwargs):
            captured.append(dict(kwargs))
            return SimpleNamespace(
                content=[{"type": "text", "text": "Page text."}],
                usage={"input_tokens": 40, "output_tokens": 10},
            )

        fake_ant = SimpleNamespace(messages=SimpleNamespace(create=fake_ant_create))
        res = ocr_import.ocr_image_bytes(
            TINY_PNG_BYTES,
            mime_type="image/png",
            provider="anthropic",
            source_lang="en",
            client_override=fake_ant,
        )
        self.assertEqual(res["text"], "Page text.")
        self.assertEqual(captured[-1]["thinking"], {"type": "disabled"})

        # BMP image with PIL available converts cleanly to image/png
        bmp_bytes = _make_tiny_bmp_bytes()
        try:
            import PIL  # noqa: F401
            has_pil = True
        except ImportError:
            has_pil = False

        if has_pil:
            captured.clear()
            ocr_import.ocr_image_bytes(
                bmp_bytes,
                mime_type="image/bmp",
                provider="anthropic",
                source_lang="en",
                client_override=fake_ant,
            )
            img_block = captured[0]["messages"][0]["content"][0]
            self.assertEqual(img_block["source"]["media_type"], "image/png")
            self.assertTrue(base64.b64decode(img_block["source"]["data"]).startswith(b"\x89PNG"))

        # BMP image when PIL is unavailable gives clear ValueError BEFORE calling Anthropic
        captured.clear()
        with patch.dict(sys.modules, {"PIL": None, "PIL.Image": None}):
            with self.assertRaises(ValueError) as ctx:
                ocr_import.ocr_image_bytes(
                    bmp_bytes,
                    mime_type="image/bmp",
                    provider="anthropic",
                    source_lang="en",
                    client_override=fake_ant,
                )
        self.assertIn("Pillow", str(ctx.exception))
        self.assertEqual(captured, [])

    def test_ocr_archive_checkpoint_resume_parallel_workers_and_unified_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cbz = root / "vol1.cbz"
            # Distinct page bytes so sha256 differs per page
            p1_bytes = TINY_PNG_BYTES + b"1"
            p2_bytes = TINY_PNG_BYTES + b"2"
            p3_bytes = TINY_PNG_BYTES + b"3"
            with zipfile.ZipFile(cbz, "w") as zf:
                zf.writestr("page_1.png", p1_bytes)
                zf.writestr("page_2.png", p2_bytes)
                zf.writestr("page_3.png", p3_bytes)

            # First run fails on page 3 after checkpointing pages 1 and 2
            seen_pages: list[int] = []
            seen_lock = threading.Lock()
            fail_on_third = {"active": True}

            def fake_gemini_gen(*, model, contents):
                _ = model
                raw_data = contents[0].inline_data.data
                page_idx = int(chr(raw_data[-1]))
                with seen_lock:
                    seen_pages.append(page_idx)
                if page_idx == 3 and fail_on_third["active"]:
                    raise RuntimeError("fatal page 3 error")
                return SimpleNamespace(
                    text=f"Chapter {page_idx}: Text from page {page_idx}.",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=20,
                        candidates_token_count=10,
                        thoughts_token_count=0,
                        cached_content_token_count=5,
                    ),
                )

            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=fake_gemini_gen)
            )

            with self.assertRaises(RuntimeError):
                ocr_import.ocr_archive_to_book(
                    cbz,
                    root,
                    slug="ocr_book",
                    source_lang="en",
                    provider="gemini",
                    client_override=fake_client,
                    resume=True,
                    workers=1,
                )

            ckpt_path = root / "work" / "ocr_book" / "ocr_checkpoint.jsonl"
            self.assertTrue(ckpt_path.is_file())
            ckpt_lines = [ln for ln in ckpt_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(ckpt_lines), 2)

            # Resume run skips pages 1 & 2 and OCRs ONLY page 3!
            seen_pages.clear()
            fail_on_third["active"] = False
            resumed = ocr_import.ocr_archive_to_book(
                cbz,
                root,
                slug="ocr_book",
                source_lang="en",
                provider="gemini",
                client_override=fake_client,
                resume=True,
                workers=3,
            )
            self.assertEqual(seen_pages, [3])
            self.assertEqual(resumed["resumed_pages"], 2)
            self.assertEqual(resumed["page_count"], 3)
            self.assertEqual(resumed["tokens"]["input"], 60)
            self.assertEqual(resumed["tokens"]["cached_input"], 15)

            raw_txt = (root / "raw" / "ocr_book" / "ocr_book.txt").read_text(encoding="utf-8")
            self.assertEqual(
                raw_txt,
                "Chapter 1: Text from page 1.\n\nChapter 2: Text from page 2.\n\nChapter 3: Text from page 3.",
            )

            # Unified manifest schema: version=1, illustrations=[...], pages=[...]
            manifest_path = root / "work" / "ocr_book" / "illustrations" / "illustrations_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], 1)
            self.assertEqual(len(manifest["illustrations"]), 3)
            self.assertEqual(len(manifest["pages"]), 3)
            self.assertEqual(manifest["illustrations"], manifest["pages"])

            # Fresh run with resume=False and workers=3 re-runs all 3 pages in parallel & preserves order
            seen_pages.clear()
            fresh = ocr_import.ocr_archive_to_book(
                cbz,
                root,
                slug="ocr_book",
                source_lang="en",
                provider="gemini",
                client_override=fake_client,
                resume=False,
                workers=3,
            )
            self.assertEqual(sorted(seen_pages), [1, 2, 3])
            self.assertEqual(fresh["resumed_pages"], 0)
            raw_txt2 = (root / "raw" / "ocr_book" / "ocr_book.txt").read_text(encoding="utf-8")
            self.assertEqual(raw_txt2, raw_txt)


if __name__ == "__main__":
    unittest.main()
