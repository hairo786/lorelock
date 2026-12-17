"""Unit tests for the v11 OpenRouter 1-key preset across backend and Studio UI."""

from __future__ import annotations

import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import audiobook_cast  # noqa: E402
import cost_estimator  # noqa: E402
import llm_client  # noqa: E402
import secret_store  # noqa: E402
from server.store import EXTRA_ENV_KEYS, PROVIDER_ENV_KEYS, VALID_PROVIDERS, WorkspaceStore  # noqa: E402

story_bible_mod = importlib.import_module("02_story_bible")
smoke_mod = importlib.import_module("00_smoke_test")


class _SamplePayload(BaseModel):
    title: str
    count: int


class _FakeHttp400Error(Exception):
    status_code = 400


class TestOpenRouterLlmClient(unittest.TestCase):
    """Verify OpenRouter constants, client creation, cost estimation, and OpenAI-compat calls."""

    def test_constants_and_defaults(self) -> None:
        self.assertIn("openrouter", llm_client.PROVIDERS)
        self.assertEqual(llm_client.DEFAULT_MODELS["openrouter"], "google/gemini-3.8-flash")
        self.assertEqual(llm_client.DEFAULT_BASE_URLS["openrouter"], "https://openrouter.ai/api/v1")
        self.assertAlmostEqual(llm_client.OPENROUTER_DEFAULT_INPUT_COST_PER_M, 0.75)
        self.assertAlmostEqual(llm_client.OPENROUTER_DEFAULT_OUTPUT_COST_PER_M, 3.75)
        self.assertEqual(
            llm_client.resolve_model("openrouter", None),
            "google/gemini-3.8-flash",
        )
        self.assertEqual(
            llm_client.resolve_model("openrouter", "anthropic/claude-sonnet-5.5"),
            "anthropic/claude-sonnet-5.5",
        )

    def test_validate_provider_env_openrouter(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENROUTER_API_KEY", None)
            err = llm_client.validate_provider_env("openrouter")
            self.assertIsNotNone(err)
            self.assertIn("OPENROUTER_API_KEY", err or "")

        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-v1-test"}, clear=False):
            self.assertIsNone(llm_client.validate_provider_env("openrouter"))

    def test_estimate_openrouter_cost_families_and_fallback(self) -> None:
        usage = {"input": 1_000_000, "output": 1_000_000}
        default_cost = llm_client.estimate_openrouter_cost("some-vendor/unknown-model", usage)
        none_cost = llm_client.estimate_openrouter_cost(None, usage)
        flash38_cost = llm_client.estimate_openrouter_cost("google/gemini-3.8-flash", usage)
        haiku55_cost = llm_client.estimate_openrouter_cost("anthropic/claude-haiku-5.5", usage)
        sonnet55_cost = llm_client.estimate_openrouter_cost("anthropic/claude-sonnet-5.5", usage)
        opus55_cost = llm_client.estimate_openrouter_cost("anthropic/claude-opus-5.5", usage)
        ds41_cost = llm_client.estimate_openrouter_cost("deepseek/deepseek-v4.1-flash", usage)

        self.assertAlmostEqual(default_cost, 4.50)
        self.assertAlmostEqual(none_cost, 4.50)
        self.assertAlmostEqual(flash38_cost, 4.50)
        self.assertAlmostEqual(haiku55_cost, 0.60)
        self.assertAlmostEqual(sonnet55_cost, 12.00)
        self.assertAlmostEqual(opus55_cost, 24.00)
        self.assertAlmostEqual(ds41_cost, 0.50)

        # Backward compatibility for legacy OpenRouter model IDs
        self.assertAlmostEqual(
            llm_client.estimate_openrouter_cost("google/gemini-2.5-flash", usage),
            1.50,
        )
        self.assertAlmostEqual(
            llm_client.estimate_openrouter_cost("anthropic/claude-haiku-4.5", usage),
            6.00,
        )
        self.assertAlmostEqual(
            llm_client.estimate_openrouter_cost("anthropic/claude-sonnet-4.5", usage),
            18.00,
        )
        self.assertAlmostEqual(
            llm_client.estimate_openrouter_cost("deepseek/deepseek-chat", usage),
            1.37,
        )
        self.assertEqual(llm_client.estimate_openrouter_cost("google/gemini-3.8-flash", {}), 0.0)

    def test_resolve_timeout_and_get_openai_client_headers(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LORELOCK_OPENAI_TIMEOUT_SECONDS", None)
            timeout = llm_client.resolve_openai_timeout("openrouter")
            self.assertEqual(
                float(getattr(timeout, "read", timeout)),
                llm_client.DEEPSEEK_REQUEST_TIMEOUT_SECONDS,
            )

        with (
            mock.patch.object(llm_client, "OpenAI", return_value=mock.Mock()) as openai_cls,
            mock.patch.object(llm_client._thread_local, "openai_clients", {}, create=True),
            mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-v1-abc123"}, clear=False),
        ):
            os.environ.pop("OPENROUTER_BASE_URL", None)
            llm_client.get_openai_client("openrouter")
            openai_cls.assert_called_once()
            _, kwargs = openai_cls.call_args
            self.assertEqual(kwargs["api_key"], "sk-or-v1-abc123")
            self.assertEqual(kwargs["base_url"], "https://openrouter.ai/api/v1")
            self.assertEqual(
                kwargs["default_headers"],
                {
                    "HTTP-Referer": "https://github.com/hairo786/lorelock",
                    "X-Title": "LoreLock Studio",
                },
            )

    def test_call_openai_json_no_extra_body_and_json_object_fallback(self) -> None:
        recorded_calls: list[dict] = []

        def fake_create(**kwargs):
            recorded_calls.append(kwargs)
            if kwargs["response_format"]["type"] == "json_schema":
                raise _FakeHttp400Error("json_schema not supported")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"title":"Jade","count":3}'))],
                usage=SimpleNamespace(prompt_tokens=120, completion_tokens=18),
            )

        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
        parsed, usage = llm_client.call_openai_json(
            fake_client,
            provider="openrouter",
            model="deepseek/deepseek-chat",
            system_instruction="Extract JSON.",
            prompt="Chapter 1",
            schema_cls=_SamplePayload,
        )
        self.assertEqual(parsed, _SamplePayload(title="Jade", count=3))
        self.assertEqual(usage["input"], 120)
        self.assertEqual(usage["output"], 18)
        self.assertEqual(len(recorded_calls), 2)
        self.assertEqual(recorded_calls[0]["response_format"]["type"], "json_schema")
        self.assertEqual(recorded_calls[1]["response_format"]["type"], "json_object")
        for call_kwargs in recorded_calls:
            self.assertNotIn("extra_body", call_kwargs)
            self.assertNotIn("reasoning_effort", call_kwargs)

    def test_call_openai_prose_no_extra_body(self) -> None:
        recorded_calls: list[dict] = []

        def fake_create(**kwargs):
            recorded_calls.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="  Translated prose line.  "))],
                usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10),
            )

        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
        text, usage = llm_client.call_openai_prose(
            fake_client,
            provider="openrouter",
            model="anthropic/claude-haiku-4.5",
            system_instruction="Translate",
            prompt="你好",
        )
        self.assertEqual(text, "Translated prose line.")
        self.assertEqual(usage["input"], 50)
        self.assertEqual(usage["output"], 10)
        self.assertEqual(len(recorded_calls), 1)
        self.assertNotIn("extra_body", recorded_calls[0])
        self.assertNotIn("reasoning_effort", recorded_calls[0])


class TestOpenRouterVaultAndStore(unittest.TestCase):
    """Verify OPENROUTER_API_KEY in secret_store and WorkspaceStore."""

    def test_secret_store_supports_openrouter_api_key(self) -> None:
        self.assertIn("OPENROUTER_API_KEY", secret_store.API_SECRET_KEYS)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret_store.set_secrets(root, {"OPENROUTER_API_KEY": "sk-or-v1-vault9876"})
            loaded = secret_store.load_secrets(root, auto_migrate=False)
            self.assertEqual(loaded["OPENROUTER_API_KEY"], "sk-or-v1-vault9876")

    def test_workspace_store_openrouter_settings_crud(self) -> None:
        self.assertIn("openrouter", VALID_PROVIDERS)
        self.assertEqual(PROVIDER_ENV_KEYS["openrouter"], "OPENROUTER_API_KEY")
        self.assertIn("OPENROUTER_BASE_URL", EXTRA_ENV_KEYS)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "work").mkdir(parents=True, exist_ok=True)
            store = WorkspaceStore(root)

            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("OPENROUTER_API_KEY", None)
                os.environ.pop("OPENROUTER_BASE_URL", None)

                initial = store.get_provider_settings()
                self.assertIn("openrouter", initial["providers"])
                self.assertEqual(initial["providers"]["openrouter"]["env_var"], "OPENROUTER_API_KEY")
                self.assertEqual(
                    initial["providers"]["openrouter"]["default_model"],
                    "google/gemini-3.8-flash",
                )
                self.assertEqual(
                    initial["providers"]["openrouter"]["base_url"],
                    "https://openrouter.ai/api/v1",
                )
                self.assertFalse(initial["providers"]["openrouter"]["has_key"])

                updated = store.update_provider_settings(
                    {
                        "providers": {
                            "openrouter": {
                                "api_key": "sk-or-v1-abcd1234",
                                "base_url": "https://custom.openrouter.example/v1",
                            }
                        },
                        "default_provider": "openrouter",
                    }
                )
                or_info = updated["providers"]["openrouter"]
                self.assertTrue(or_info["configured"])
                self.assertTrue(or_info["has_key"])
                self.assertEqual(or_info["masked_key"], "sk-o...1234")
                self.assertEqual(or_info["base_url"], "https://custom.openrouter.example/v1")
                self.assertEqual(updated["default_provider"], "openrouter")

                after_del = store.delete_provider_key("openrouter")
                self.assertFalse(after_del["providers"]["openrouter"]["has_key"])
                self.assertFalse(after_del["providers"]["openrouter"]["configured"])


class TestOpenRouterEstimatorBibleSmokeCast(unittest.TestCase):
    """Verify cost_estimator, 02_story_bible, 00_smoke_test, and audiobook_cast support."""

    def test_cost_estimator_openrouter(self) -> None:
        anchor, worker, p2 = cost_estimator._resolve_provider_models("openrouter", None, None, None)
        self.assertEqual((anchor, worker, p2), ("google/gemini-3.8-flash",) * 3)

        est_flash = cost_estimator.estimate_cost(
            chapters_count=20,
            total_hanzi=60_000,
            provider="openrouter",
            batch=False,
        )
        est_sonnet = cost_estimator.estimate_cost(
            chapters_count=20,
            total_hanzi=60_000,
            provider="openrouter",
            pass1_anchor_model="anthropic/claude-sonnet-5.5",
            pass1_worker_model="anthropic/claude-sonnet-5.5",
            pass2_model="anthropic/claude-sonnet-5.5",
            batch=False,
        )
        self.assertEqual(est_flash["provider"], "openrouter")
        self.assertEqual(est_flash["models"]["pass2"], "google/gemini-3.8-flash")
        self.assertGreater(est_flash["costs_usd"]["total"], 0.0)
        self.assertGreater(est_sonnet["costs_usd"]["total"], est_flash["costs_usd"]["total"])

    def test_story_bible_openrouter_non_thinking_and_cost(self) -> None:
        parsed = story_bible_mod.build_parser().parse_args(["--provider", "openrouter"])
        self.assertEqual(parsed.provider, "openrouter")

        fake_client = object()
        fake_bible = story_bible_mod.StoryBible(
            world_profile=story_bible_mod.WorldProfile(
                genre="Xianxia",
                tone="Epic",
                naming_rules="Keep pinyin",
                discovered_topics=["Cultivation"],
            ),
            characters=[],
            hierarchies=[],
            lore_entries=[],
            chapter_recaps=[story_bible_mod.ChapterRecap(index=1, recap="Lin Mo draws his sword.")],
        )
        with (
            mock.patch.object(
                story_bible_mod.llm_client, "get_openai_client", return_value=fake_client
            ) as get_cli,
            mock.patch.object(
                story_bible_mod.llm_client,
                "call_openai_json",
                return_value=(fake_bible, {"input": 100, "output": 50, "thought": 0}),
            ) as call_json,
        ):
            bible, toks = story_bible_mod.extract_story_bible(
                None,
                [{"index": 1, "title": "第1章", "text": "测试"}],
                model="google/gemini-2.5-flash",
                provider="openrouter",
            )
            self.assertIs(bible, fake_bible)
            self.assertEqual(toks, (100, 50, 0))
            get_cli.assert_called_once_with("openrouter", base_url=None)
            self.assertFalse(call_json.call_args.kwargs["enable_thinking"])

        fake_delta = story_bible_mod.StoryBibleDelta(
            new_discovered_topics=[],
            new_characters=[],
            character_alias_updates=[],
            new_hierarchies=[],
            new_lore_entries=[],
            chapter_recaps=[story_bible_mod.ChapterRecap(index=2, recap="Lin Mo enters the sect.")],
        )
        with (
            mock.patch.object(
                story_bible_mod.llm_client, "get_openai_client", return_value=fake_client
            ),
            mock.patch.object(
                story_bible_mod.llm_client,
                "call_openai_json",
                return_value=(fake_delta, {"input": 80, "output": 20, "thought": 0}),
            ) as call_delta,
        ):
            delta, d_toks = story_bible_mod.extract_story_bible_delta(
                None,
                fake_bible,
                [{"index": 2, "title": "第2章", "text": "测试"}],
                model="anthropic/claude-haiku-4.5",
                provider="openrouter",
            )
            self.assertIs(delta, fake_delta)
            self.assertEqual(d_toks, (80, 20, 0))
            self.assertFalse(call_delta.call_args.kwargs["enable_thinking"])

        cost = story_bible_mod._compute_pass1_cost_usd(
            1_000_000,
            1_000_000,
            0,
            provider="openrouter",
            model="google/gemini-3.8-flash",
        )
        self.assertAlmostEqual(cost, 4.50, places=4)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ch_path = root / "chapters.json"
            out_path = root / "story_bible.json"
            ch_path.write_text(
                json.dumps([{"index": 1, "title": "第1章", "text": "林默拔剑。"}]),
                encoding="utf-8",
            )
            with (
                mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-v1-test"}, clear=False),
                mock.patch.object(story_bible_mod, "load_dotenv"),
                mock.patch.object(story_bible_mod.secret_store, "load_secrets_into_env"),
                mock.patch.object(
                    story_bible_mod, "extract_story_bible", return_value=(fake_bible, (10, 5, 0))
                ),
                mock.patch.object(
                    story_bible_mod,
                    "chunk_chapters",
                    wraps=story_bible_mod.chunk_chapters,
                ) as chunk_spy,
                redirect_stdout(io.StringIO()),
            ):
                rc = story_bible_mod.main(
                    [
                        "--chapters",
                        str(ch_path),
                        "--out",
                        str(out_path),
                        "--provider",
                        "openrouter",
                        "--no-lint",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(chunk_spy.call_args.args[1], 50)

    def test_smoke_test_dispatches_openrouter(self) -> None:
        parsed = smoke_mod.build_parser().parse_args(
            ["--provider", "openrouter", "--model", "anthropic/claude-haiku-4.5"]
        )
        self.assertEqual(parsed.provider, "openrouter")
        self.assertEqual(parsed.model, "anthropic/claude-haiku-4.5")

        fake_client = object()
        buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-v1-smoke"}, clear=False),
            mock.patch.object(smoke_mod, "load_dotenv"),
            mock.patch.object(smoke_mod.secret_store, "load_secrets_into_env"),
            mock.patch.object(
                smoke_mod.llm_client, "get_openai_client", return_value=fake_client
            ) as get_cli,
            mock.patch.object(
                smoke_mod.llm_client,
                "call_openai_prose",
                return_value=("High Martial Principal!", {"input": 14, "output": 6}),
            ) as call_prose,
            redirect_stdout(buf),
        ):
            smoke_mod.main(["--provider", "openrouter"])

        get_cli.assert_called_once_with("openrouter")
        call_prose.assert_called_once()
        out = buf.getvalue()
        self.assertIn("Provider: openrouter", out)
        self.assertIn("Model: google/gemini-3.8-flash", out)
        self.assertIn("Input tokens: 14", out)
        self.assertIn("Output tokens: 6", out)

    def test_audiobook_cast_openrouter_tagger(self) -> None:
        self.assertEqual(
            audiobook_cast.DEFAULT_TAGGER_MODELS["openrouter"],
            "google/gemini-3.8-flash",
        )
        fake_client = object()
        fake_batch = audiobook_cast.DialogueTagBatch(
            tags=[audiobook_cast.DialogueTagItem(segment_index=0, speaker="Lin Mo")]
        )
        with (
            mock.patch.object(llm_client, "get_openai_client", return_value=fake_client) as get_cli,
            mock.patch.object(
                llm_client, "call_openai_json", return_value=(fake_batch, {"input": 10, "output": 5})
            ) as call_json,
        ):
            res = audiobook_cast._invoke_tagger_llm(
                provider="openrouter",
                model="google/gemini-2.5-flash",
                system_instruction="Tag dialogue",
                prompt="Segment 0",
            )
        self.assertEqual(res, fake_batch)
        get_cli.assert_called_once_with("openrouter")
        self.assertEqual(call_json.call_args.kwargs["provider"], "openrouter")
        self.assertFalse(call_json.call_args.kwargs["enable_thinking"])


class TestOpenRouterStudioUiFiles(unittest.TestCase):
    """Verify settings.js, pipeline.js, and simple.js include the OpenRouter preset cleanly."""

    def test_ui_views_contain_openrouter_presets(self) -> None:
        settings_js = (REPO_ROOT / "web" / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        pipeline_js = (REPO_ROOT / "web" / "js" / "views" / "pipeline.js").read_text(encoding="utf-8")
        simple_js = (REPO_ROOT / "web" / "js" / "views" / "simple.js").read_text(encoding="utf-8")

        self.assertIn("OpenRouter (1 Key for All Models)", settings_js)
        self.assertIn("OPENROUTER_API_KEY", settings_js)
        self.assertIn('"openrouter"', settings_js)

        self.assertIn('openrouter: "google/gemini-3.8-flash"', pipeline_js)
        self.assertIn('"openrouter"', pipeline_js)

        self.assertIn("OpenRouter (1 Key for All Models)", simple_js)
        for model_id in (
            "google/gemini-3.8-flash",
            "anthropic/claude-haiku-5.5",
            "anthropic/claude-sonnet-5.5",
            "anthropic/claude-opus-5.5",
            "deepseek/deepseek-v4.1-flash",
        ):
            self.assertIn(model_id, simple_js)


if __name__ == "__main__":
    unittest.main()
