"""Comprehensive unit tests for LoreLock v1.3.2 (Sprint 1) critical & high pipeline fixes."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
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
import importers  # noqa: E402
import lang_profiles  # noqa: E402
import llm_client  # noqa: E402
import prompt_profiles  # noqa: E402
from translate import checkpoints as tr_checkpoints  # noqa: E402
from translate import prompts as tr_prompts  # noqa: E402
from translate import surgery as tr_surgery  # noqa: E402

ing = _load_src_module("lorelock_v132_ingest", "01_ingest.py")
sb = _load_src_module("lorelock_v132_story_bible", "02_story_bible.py")
tr = _load_src_module("lorelock_v132_translate", "03_translate.py")
aud = _load_src_module("lorelock_v132_audit", "05_audit.py")
factory = _load_src_module("lorelock_v132_factory", "06_factory.py")


class _MiniJsonSchema(BaseModel):
    name: str
    count: int


class _FakeHttp400(Exception):
    status_code = 400


def _make_docx_bytes(paragraphs: list[tuple[str, str | None]]) -> bytes:
    """Create a minimal DOCX archive from [(text, style_or_None), ...]."""
    body_parts: list[str] = []
    for text, style in paragraphs:
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        body_parts.append(f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>")
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_parts)}<w:sectPr/></w:body>"
        "</w:document>"
    ).encode("utf-8")
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>DOCX Novel</dc:title><dc:creator>Author</dc:creator>"
        "</cp:coreProperties>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", b'<?xml version="1.0" encoding="UTF-8"?><Types/>')
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()


class TestFix1LiteraryEscalationNonEnglishTarget(unittest.TestCase):
    """Fix 1: build_chapter_context accepts target_lang & literary escalation works for non-EN."""

    def test_build_chapter_context_accepts_target_lang_and_skips_default_en_calques(self) -> None:
        bible = {
            "world_profile": {"genre": "Xianxia", "tone": "Epic", "naming_rules": "Keep names"},
            "characters": [],
            "hierarchies": [],
            "lore_entries": [],
        }
        ch = {
            "index": 1,
            "title": "第一章 初见",
            "text": "林风哭笑不得，忍不住摇了摇头。",
            "source_lang": "zh",
        }
        # Default EN loads calques when calques=None
        ctx_en = tr_prompts.build_chapter_context(ch, bible, {}, source_lang="zh", target_lang="en")
        # Non-EN target must NOT crash with TypeError and must NOT auto-inject EN-only calques
        ctx_es = tr_prompts.build_chapter_context(ch, bible, {}, source_lang="zh", target_lang="es")
        self.assertEqual(ctx_es["calques"], [])
        # Explicit calques override still works for non-EN target
        ctx_es_custom = tr_prompts.build_chapter_context(
            ch,
            bible,
            {},
            calques={"哭笑不得": "no saber si reír o llorar"},
            source_lang="zh",
            target_lang="es",
        )
        self.assertEqual(len(ctx_es_custom["calques"]), 1)
        self.assertIsInstance(ctx_en["calques"], list)

    def test_translate_main_literary_escalation_non_english_target_no_typeerror(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            chapters_path = root / "chapters.json"
            bible_path = root / "bible.json"
            out_json = root / "translated.json"
            out_md = root / "translated.md"
            chapters_path.write_text(
                json.dumps(
                    [
                        {
                            "index": 1,
                            "title": "第一章 咏剑",
                            "text": "他轻吟道：\n\n明月照大江，长剑啸九天。",
                            "hanzi_count": 14,
                            "source_char_count": 14,
                            "source_lang": "zh",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            bible_path.write_text(
                json.dumps(
                    {
                        "world_profile": {"genre": "Wuxia", "tone": "Poetic", "naming_rules": "Natural"},
                        "characters": [],
                        "hierarchies": [],
                        "lore_entries": [],
                        "chapter_recaps": [],
                    }
                ),
                encoding="utf-8",
            )

            esc_calls: list[dict] = []

            def fake_call_model(prompt, level, **kwargs):
                _ = (prompt, level, kwargs)
                return (
                    "## Capítulo 1: Canto de la Espada\n\n"
                    "Él recitó en voz baja:\n\n"
                    "La luna brillante ilumina el gran río; la larga espada ruge hacia los nueve cielos.",
                    (50, 30, 0, 0, 0),
                )

            def fake_escalate(*args, **kwargs):
                esc_calls.append(dict(kwargs))
                return (
                    args[2],
                    args[3],
                    args[4],
                    args[5],
                    {"accepted": False, "reason": "kept_base", "tokens": {"input": 0, "output": 0, "thought": 0}},
                )

            with (
                patch.object(tr.llm_client, "validate_provider_env", return_value=None),
                patch.object(tr, "_call_translation_model", side_effect=fake_call_model),
                patch.object(tr, "escalate_literary_paragraphs", side_effect=fake_escalate),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-json",
                        str(out_json),
                        "--out-md",
                        str(out_md),
                        "--provider",
                        "local",
                        "--target-lang",
                        "es",
                        "--literary-escalation",
                        "--escalation-provider",
                        "local",
                        "--no-resume",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(len(esc_calls), 1)
            self.assertEqual(esc_calls[0].get("target_lang"), "es")


class TestFix2ParagraphSurgeryGuardsAndBatching(unittest.TestCase):
    """Fix 2: Prevent heading repair from wiping chapters and avoid batch index-shift bugs."""

    def test_splice_heading_only_repair_never_wipes_chapter(self) -> None:
        original_blocks = [
            "## Chapter 1: 标题泄露",
            "Paragraph one stayed completely clean and intact.",
            "Paragraph two continued the scene cleanly.",
            "Paragraph three concluded the chapter.",
        ]
        # Single target [0]: model omits [PARAGRAPH 0] and returns only repaired heading
        spliced = tr_surgery.splice_repaired_paragraphs(
            original_blocks, [0], "## Chapter 1: Fixed Title"
        )
        self.assertIsNotNone(spliced)
        assert spliced is not None
        self.assertTrue(spliced.startswith("## Chapter 1: Fixed Title\n\n"))
        self.assertIn("Paragraph one stayed completely clean and intact.", spliced)
        self.assertIn("Paragraph three concluded the chapter.", spliced)
        self.assertEqual(len(spliced.split("\n\n")), 4)

    def test_splice_multi_target_rejects_short_heading_only_response(self) -> None:
        original_blocks = [
            "## Chapter 1: 标题",
            "Body paragraph one.",
            "Body paragraph two with 泄露.",
            "Body paragraph three.",
            "Body paragraph four.",
        ]
        # Model returned just a heading line without [PARAGRAPH N] markers -> must reject, never wipe!
        rejected = tr_surgery.splice_repaired_paragraphs(
            original_blocks, [0, 2], "## Chapter 1: Clean Title"
        )
        self.assertIsNone(rejected)

        # Genuine full-chapter rewrite for non-heading multi-target IS still accepted
        full_rewrite = (
            "## Chapter 1: Clean Title\n\n"
            "Body paragraph one.\n\n"
            "Body paragraph two repaired.\n\n"
            "Body paragraph three.\n\n"
            "Body paragraph four."
        )
        accepted = tr_surgery.splice_repaired_paragraphs(
            original_blocks, [1, 2], full_rewrite
        )
        self.assertEqual(accepted, full_rewrite)

    def test_batched_paragraph_surgery_handles_internal_newlines_without_index_shift(self) -> None:
        blocks = ["## Chapter 5: Storm"] + [
            f"Original paragraph {i} with 泄露." for i in range(1, 13)
        ]
        chapter = {
            "index": 5,
            "title": "第五章 风暴",
            "text": "\n\n".join(f"第{i}段原文内容。" for i in range(1, 13)),
        }
        context = {
            "world_profile": {"genre": "Fantasy", "tone": "Tense", "naming_rules": "Natural"},
            "prev_recap": None,
            "characters": [],
            "hierarchies": [],
            "lore_entries": [],
            "required_glossary": [],
        }
        target_indices = list(range(1, 12))  # 11 blocks -> batch 1: 1..8, batch 2: 9..11
        seen_prompts: list[str] = []

        def fake_invoke(prompt, *_args, **_kwargs):
            seen_prompts.append(prompt)
            if len(seen_prompts) == 1:
                # Batch 1 splits paragraph 2 into THREE sub-paragraphs (internal \n\n)!
                parts = []
                for idx in range(1, 9):
                    if idx == 2:
                        parts.append(
                            "[PARAGRAPH 2]\nSplit A of para 2.\n\nSplit B of para 2.\n\nSplit C of para 2."
                        )
                    else:
                        parts.append(f"[PARAGRAPH {idx}]\nRepaired paragraph {idx}.")
                return "\n\n".join(parts), (100, 50, 0, 0, 0)
            # Batch 2 MUST still receive the exact original paragraphs 9, 10, 11!
            self.assertIn("Original paragraph 9 with 泄露.", prompt)
            self.assertIn("Original paragraph 10 with 泄露.", prompt)
            self.assertIn("Original paragraph 11 with 泄露.", prompt)
            return (
                "[PARAGRAPH 9]\nRepaired paragraph 9.\n\n"
                "[PARAGRAPH 10]\nRepaired paragraph 10.\n\n"
                "[PARAGRAPH 11]\nRepaired paragraph 11.",
                (60, 30, 0, 0, 0),
            )

        with patch.object(tr_surgery, "_invoke_translation_model", side_effect=fake_invoke):
            repaired_text, toks, patched = tr_surgery._run_batched_paragraph_surgery(
                chapter=chapter,
                context=context,
                blocks=blocks,
                target_indices=target_indices,
                source_snippets=[],
                qa_feedback=["Leftover Hanzi detected"],
                heal_model="gemini-3.8-flash",
                thinking_level=types.ThinkingLevel.MEDIUM,
                provider="gemini",
                base_url=None,
                sys_surgery="Fix paragraphs.",
                service_tier="standard",
                source_lang="zh",
                target_lang="en",
                batch_size=8,
            )

        self.assertTrue(patched)
        self.assertIsNotNone(repaired_text)
        assert repaired_text is not None
        self.assertEqual(len(seen_prompts), 2)
        self.assertEqual(toks[0], 160)
        self.assertIn("Split A of para 2.", repaired_text)
        self.assertIn("Split C of para 2.", repaired_text)
        self.assertIn("Repaired paragraph 9.", repaired_text)
        self.assertIn("Repaired paragraph 11.", repaired_text)
        self.assertIn("Original paragraph 12 with 泄露.", repaired_text)


class TestFix3MultilangChoicesDetectionAndImporterLang(unittest.TestCase):
    """Fix 3: All CLI parsers support all source langs, single-Hanzi detection fix, clipper persistence."""

    def test_cli_parsers_accept_all_supported_source_langs(self) -> None:
        for lang in ("auto", *lang_profiles.SUPPORTED_SOURCE_LANGS):
            self.assertEqual(
                ing.build_parser().parse_args(["raw.txt", "--source-lang", lang]).source_lang,
                lang,
            )
            self.assertEqual(
                sb.build_parser().parse_args(["--source-lang", lang]).source_lang,
                lang,
            )
            self.assertEqual(
                aud.build_parser().parse_args(["--in-json", "t.json", "--source-lang", lang]).source_lang,
                lang,
            )
            self.assertEqual(
                factory.build_parser().parse_args(["--source-lang", lang]).source_lang,
                lang,
            )

    def test_detect_source_language_single_hanzi_and_short_latin(self) -> None:
        # English MTL prose containing 1-2 stray Hanzi must still detect as "en"
        en_with_hanzi = (
            "Chapter 1: Awakening\n"
            "The young swordsman raised his blade with a strange rune 剑 etched on the hilt, "
            "and he walked out of the silent hall into the cold autumn wind."
        )
        self.assertEqual(lang_profiles.detect_source_language(en_with_hanzi), "en")

        # Russian prose with a single Hanzi stays "ru"
        ru_with_hanzi = "Молодой воин держал древний клинок с символом 剑 в руках и смотрел на луну."
        self.assertEqual(lang_profiles.detect_source_language(ru_with_hanzi), "ru")

        # Arabic prose with a single Hanzi stays "ar"
        ar_with_hanzi = "حمل المحارب الشاب سيفاً قديماً عليه رمز 剑 وسار تحت ضوء القمر."
        self.assertEqual(lang_profiles.detect_source_language(ar_with_hanzi), "ar")

        # Short Latin sentences (< 12 words) with stopwords detect cleanly instead of falling back to "zh"
        self.assertEqual(
            lang_profiles.detect_source_language("The knight opened the iron gate."),
            "en",
        )
        self.assertEqual(
            lang_profiles.detect_source_language("El guerrero caminó por el bosque."),
            "es",
        )

        # Real CJK texts remain accurate
        self.assertEqual(
            lang_profiles.detect_source_language("第一章 剑道\n林风拔出长剑，HP 100。"),
            "zh",
        )
        self.assertEqual(
            lang_profiles.detect_source_language("第1話 転生\n目が覚めると森の中だった。"),
            "ja",
        )
        self.assertEqual(
            lang_profiles.detect_source_language("제1화 각성\n눈을 뜨자 상태창이 보였다."),
            "ko",
        )
        # Backward compatibility for tiny non-stopword Latin string
        self.assertEqual(lang_profiles.detect_source_language("Hello world"), "zh")

    def test_append_clipped_chapter_persists_non_cjk_source_lang(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            importers.append_clipped_chapter(
                root,
                slug="french_tale",
                title="Chapitre 1: La Nuit",
                text="Le jeune héros marchait dans la forêt sombre tandis que la lune brillait.",
                source_lang="fr",
            )
            catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
            self.assertEqual(catalog[0]["source_lang"], "fr")


class TestFix4AuditNonEnglishTargets(unittest.TestCase):
    """Fix 4: 05_audit.py handles non-English targets without false critical failures."""

    def test_audit_spanish_target_passes_headers_and_skips_english_term_drift(self) -> None:
        raw_chapters = [
            {
                "index": 1,
                "title": "第一章 神国",
                "text": "神国降临。" * 25,
                "hanzi_count": 100,
                "source_lang": "zh",
            }
        ]
        bible = {
            "characters": [],
            "hierarchies": [],
            "lore_entries": [
                {"topic": "realms", "zh": "神国", "en": "Divine Kingdom", "usage_note": ""}
            ],
        }
        translated = {
            "metadata": {"source_lang": "zh", "target_lang": "es"},
            "chapters": [
                {
                    "index": 1,
                    "source_title": "第一章 神国",
                    "hanzi_count": 100,
                    "source_lang": "zh",
                    "target_lang": "es",
                    "translation": (
                        "## Capítulo 1: El Reino Divino\n\n"
                        + ("El Reino Divino descendió sobre las montañas silenciosas. " * 10)
                    ),
                }
            ],
        }
        report = aud.audit_translations(translated, raw_chapters=raw_chapters, bible=bible)
        self.assertEqual(report["target_lang"], "es")
        self.assertEqual(report["missing_header_chapters"], [])
        self.assertEqual(report["hanzi_leak_chapters"], [])
        self.assertEqual(report["low_ratio_chapters"], [])
        self.assertEqual(report["term_drift_suspects"], [])
        self.assertFalse(report["has_critical"])

    def test_audit_zh_to_ja_exempts_kanji_and_computes_cjk_ratio(self) -> None:
        translated = {
            "metadata": {"source_lang": "zh", "target_lang": "ja"},
            "chapters": [
                {
                    "index": 1,
                    "source_title": "第一章 覚醒",
                    "hanzi_count": 100,
                    "source_lang": "zh",
                    "target_lang": "ja",
                    # Note: NO completeness_ratio precomputed -> _compute_ratio must count Japanese chars!
                    "translation": (
                        "## チャプター 1: 覚醒\n\n"
                        + ("少年は静かな森の中で目を覚まし、古い剣を手に取った。" * 4)
                    ),
                }
            ],
        }
        report = aud.audit_translations(translated)
        self.assertEqual(report["target_lang"], "ja")
        self.assertEqual(report["missing_header_chapters"], [])
        self.assertEqual(report["hanzi_leak_chapters"], [])
        self.assertEqual(report["low_ratio_chapters"], [])
        self.assertGreater(report["ratio_median"], 0.6)
        self.assertFalse(report["has_critical"])

    def test_audit_ja_to_zh_flags_only_kana_not_shared_hanzi(self) -> None:
        translated = {
            "metadata": {"source_lang": "ja", "target_lang": "zh"},
            "chapters": [
                {
                    "index": 1,
                    "hanzi_count": 50,
                    "source_lang": "ja",
                    "target_lang": "zh",
                    "translation": "## 章节 1: 觉醒\n\n" + ("少年睁开眼睛看向古老的城堡。" * 3),
                },
                {
                    "index": 2,
                    "hanzi_count": 50,
                    "source_lang": "ja",
                    "target_lang": "zh",
                    "translation": "## 章节 2: 试炼\n\n" + ("少年大喊ありがとう。" * 3),
                },
            ],
        }
        report = aud.audit_translations(translated)
        self.assertEqual(report["missing_header_chapters"], [])
        self.assertEqual(len(report["hanzi_leak_chapters"]), 1)
        self.assertEqual(report["hanzi_leak_chapters"][0]["index"], 2)
        self.assertEqual(report["hanzi_leak_chapters"][0]["sample"], "ありがとう")

    def test_audit_cli_accepts_target_lang_override(self) -> None:
        parsed = aud.build_parser().parse_args(
            ["--in-json", "translated.json", "--target-lang", "ar"]
        )
        self.assertEqual(parsed.target_lang, "ar")


class TestFix5DocxHeadingsAndCatalogWorkspacePreservation(unittest.TestCase):
    """Fix 5: DOCX markdown headings split cleanly in 01_ingest & catalog preserves workspace_id."""

    def test_docx_extracted_headings_split_cleanly_in_ingest(self) -> None:
        zh_docx = _make_docx_bytes(
            [
                ("第一章 初遇", "Heading1"),
                ("少年站在青云山门之前，目光坚定地望向远方云海。" * 4, None),
                ("第二章 问道", "Heading2"),
                ("风雪夜归，长剑出鞘，漫天剑意如霜雪一般凛然。" * 4, None),
            ]
        )
        parsed_zh = importers.extract_docx_bytes(zh_docx)
        self.assertIn("# 第一章 初遇", parsed_zh["text"])
        self.assertIn("## 第二章 问道", parsed_zh["text"])

        chapters_zh = ing.split_chapters(parsed_zh["text"], min_hanzi=20, source_lang="zh")
        self.assertEqual(len(chapters_zh), 2)
        self.assertEqual(chapters_zh[0]["title"], "第一章 初遇")
        self.assertEqual(chapters_zh[1]["title"], "第二章 问道")

        en_docx = _make_docx_bytes(
            [
                ("Chapter 1: Dawn", "Heading1"),
                ("The young knight stepped across the misty stone bridge before sunrise. " * 3, None),
                ("Chapter 2: Dusk", "Heading2"),
                ("Shadows stretched across the valley as the bronze bell tolled thrice. " * 3, None),
            ]
        )
        parsed_en = importers.extract_docx_bytes(en_docx)
        chapters_en = ing.split_chapters(parsed_en["text"], min_hanzi=20, source_lang="en")
        self.assertEqual(len(chapters_en), 2)
        self.assertEqual(chapters_en[0]["title"], "Chapter 1: Dawn")
        self.assertEqual(chapters_en[1]["title"], "Chapter 2: Dusk")

    def test_append_clipped_chapter_preserves_existing_catalog_workspace_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            existing_catalog = [
                {
                    "slug": "existing_novel",
                    "zh_title": "旧书",
                    "en_title": "Existing Novel",
                    "author": "Author A",
                    "genre": "Fantasy",
                    "book_id": "42",
                    "workspace_id": "editorial_team",
                    "source_lang": "zh",
                    "target_lang": "es",
                    "custom_flag": True,
                }
            ]
            (root / "catalog.json").write_text(
                json.dumps(existing_catalog, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            importers.append_clipped_chapter(
                root,
                slug="new_clipped",
                title="第一章 新篇",
                text="星光洒满古道，少年策马疾驰。",
                workspace_id="sandbox_ws",
            )
            reloaded = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
            by_slug = {item["slug"]: item for item in reloaded}
            self.assertEqual(by_slug["existing_novel"]["workspace_id"], "editorial_team")
            self.assertEqual(by_slug["existing_novel"]["target_lang"], "es")
            self.assertTrue(by_slug["existing_novel"]["custom_flag"])
            self.assertEqual(by_slug["new_clipped"]["workspace_id"], "sandbox_ws")


class TestFix6HighPipelineBugsAnd2027Pricing(unittest.TestCase):
    """Fix 6: Non-ZH aliases, factory Pass 1 cost, checkpoint resume, LLM client & pricing."""

    def test_sanitize_story_bible_preserves_non_zh_ascii_aliases(self) -> None:
        en_bible = sb.StoryBible(
            world_profile=sb.WorldProfile(
                genre="Fantasy",
                tone="Crisp",
                naming_rules="Natural",
                discovered_topics=["factions"],
            ),
            characters=[
                sb.CharacterEntry(
                    zh="Arthur Pendragon",
                    en="Arthur Pendragon",
                    aliases=["Artie", "King", "the", "and", "him", "her", "his", "she", "you", "for", "A", "42"],
                    gender="male",
                    role="Protagonist",
                    address_notes="Your Majesty",
                ),
            ],
            hierarchies=[],
            lore_entries=[],
            chapter_recaps=[],
        )
        cleaned_en = sb.sanitize_story_bible(en_bible, source_lang="en")
        self.assertEqual(cleaned_en.characters[0].aliases, ["Artie", "King"])

        # ZH default still strips bare ASCII aliases cleanly
        zh_bible = sb.StoryBible(
            world_profile=en_bible.world_profile,
            characters=[
                sb.CharacterEntry(
                    zh="林风",
                    en="Lin Feng",
                    aliases=["Boss", "阿风", "A1"],
                    gender="male",
                    role="MC",
                    address_notes="",
                )
            ],
            hierarchies=[],
            lore_entries=[],
            chapter_recaps=[],
        )
        cleaned_zh = sb.sanitize_story_bible(zh_bible)
        self.assertEqual(cleaned_zh.characters[0].aliases, ["阿风"])

    def test_factory_parse_pass1_usage_and_cost_provider_aware(self) -> None:
        # 1. Local provider -> $0.0000 even with huge token counts
        local_out = (
            "Tokens: input=500000, output=100000, thought=20000\n"
            "Estimated cost: $0.0000 USD (provider=local)\n"
        )
        parsed_local = factory.parse_pass1_usage_and_cost(local_out)
        self.assertEqual(parsed_local["pass1_usd"], 0.0)
        self.assertEqual(parsed_local["tokens"]["worker"]["input"], 500000)

        # Even without Estimated cost line, explicit provider='local' returns 0.0
        parsed_local_fallback = factory.parse_pass1_usage_and_cost(
            "Tokens: input=500000, output=100000, thought=0\n",
            provider="local",
        )
        self.assertEqual(parsed_local_fallback["pass1_usd"], 0.0)

        # 2. DeepSeek provider parses reported Estimated cost directly
        ds_out = (
            "Tokens: input=100000, output=20000, thought=0\n"
            "Estimated cost: $0.0270 USD (provider=deepseek)\n"
        )
        parsed_ds = factory.parse_pass1_usage_and_cost(ds_out)
        self.assertAlmostEqual(parsed_ds["pass1_usd"], 0.027, places=6)

        # 3. Role token line with deepseek-flash without Estimated cost line bills DeepSeek rates, not Sonnet
        ds_role_out = "  Tokens [worker: deepseek-flash]: input=1000000, output=1000000, thought=0\n"
        parsed_ds_role = factory.parse_pass1_usage_and_cost(ds_role_out)
        # DeepSeek: $0.15 + $0.60 = $0.75 (NOT Claude Sonnet $12.00!)
        self.assertAlmostEqual(parsed_ds_role["pass1_usd"], 0.75, places=6)

        # 4. Gemini flex provider parses Estimated cost directly
        gem_out = (
            "Tokens: input=200000, output=40000, thought=0\n"
            "Estimated cost: $0.1500 USD (provider=gemini, service_tier=flex)\n"
        )
        parsed_gem = factory.parse_pass1_usage_and_cost(gem_out)
        self.assertAlmostEqual(parsed_gem["pass1_usd"], 0.15, places=6)

    def test_checkpoint_resume_preserves_flagged_chapters_and_no_resume_clears_journal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            chapters_path = root / "chapters.json"
            bible_path = root / "bible.json"
            out_json = root / "translated.json"
            out_md = root / "translated.md"

            chapters = [
                {"index": i, "title": f"第{i}章", "text": "林风迈步前行，风声呼啸。", "hanzi_count": 10}
                for i in (1, 2, 3)
            ]
            chapters_path.write_text(json.dumps(chapters, ensure_ascii=False), encoding="utf-8")
            bible_path.write_text(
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

            # Seed checkpoint: Ch 1 passing, Ch 2 flagged, Ch 3 flagged
            prior_payload = {
                "metadata": {"provider": "gemini", "model": "gemini-3.8-flash", "estimated_cost_usd": 0.005},
                "chapters": [
                    {
                        "index": 1,
                        "source_title": "第1章",
                        "qa_status": "passed_first_try",
                        "qa_issues": [],
                        "english_word_count": 12,
                        "completeness_ratio": 1.2,
                        "tokens": {"input": 500, "output": 200, "thought": 0},
                        "translation": "## Chapter 1: One\n\nLin Feng stepped forward into the howling wind.",
                    },
                    {
                        "index": 2,
                        "source_title": "第2章",
                        "qa_status": "flagged",
                        "qa_issues": ["Leftover Hanzi detected"],
                        "english_word_count": 10,
                        "completeness_ratio": 1.0,
                        "tokens": {"input": 500, "output": 200, "thought": 0},
                        "translation": "## Chapter 2: Two\n\nOld flagged chapter 2 残留.",
                    },
                    {
                        "index": 3,
                        "source_title": "第3章",
                        "qa_status": "flagged",
                        "qa_issues": ["Leftover Hanzi detected"],
                        "english_word_count": 10,
                        "completeness_ratio": 1.0,
                        "tokens": {"input": 500, "output": 200, "thought": 0},
                        "translation": "## Chapter 3: Three\n\nOld flagged chapter 3 残留.",
                    },
                ],
            }
            out_json.write_text(json.dumps(prior_payload, ensure_ascii=False), encoding="utf-8")

            translated_indices: list[int] = []

            def fake_translate_chapter(chapter, *_args, **_kwargs):
                idx = int(chapter["index"])
                translated_indices.append(idx)
                return {
                    "index": idx,
                    "source_title": chapter["title"],
                    "hanzi_count": 10,
                    "source_char_count": 10,
                    "english_word_count": 12,
                    "completeness_ratio": 1.2,
                    "qa_status": "passed_first_try",
                    "retries": 0,
                    "initial_qa_issues": [],
                    "qa_issues": [],
                    # 10k in + 2k out on Gemini = $0.015 > --max-cost 0.01 -> pauses before Ch 3!
                    "tokens": {"input": 10000, "output": 2000, "thought": 0},
                    "translation": f"## Chapter {idx}: Fixed\n\nLin Feng stepped forward cleanly.",
                }

            with (
                patch.object(tr.llm_client, "validate_provider_env", return_value=None),
                patch.object(tr, "translate_chapter", side_effect=fake_translate_chapter),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-json",
                        str(out_json),
                        "--out-md",
                        str(out_md),
                        "--provider",
                        "gemini",
                        "--workers",
                        "1",
                        "--max-cost",
                        "0.01",
                        "--resume",
                    ]
                )
            self.assertEqual(rc, 0)
            # Ch 1 was skipped (passing); Ch 2 ran and triggered --max-cost pause before Ch 3!
            self.assertEqual(translated_indices, [2])
            saved = json.loads(out_json.read_text(encoding="utf-8"))
            by_idx = {int(c["index"]): c for c in saved["chapters"]}
            self.assertEqual(sorted(by_idx.keys()), [1, 2, 3])
            self.assertEqual(by_idx[2]["qa_status"], "passed_first_try")
            # Ch 3's previously flagged translation MUST be preserved, NOT deleted!
            self.assertEqual(by_idx[3]["qa_status"], "flagged")
            self.assertIn("Old flagged chapter 3", by_idx[3]["translation"])

            # Verify --no-resume clears any stale journal before running
            stale_journal = tr_checkpoints.checkpoint_journal_path(out_json)
            stale_journal.write_text('{"index": 99, "translation": "stale"}\n', encoding="utf-8")
            self.assertTrue(stale_journal.is_file())
            journal_existed_during_translate: list[bool] = []

            def fake_tr_no_resume(chapter, *_args, **_kwargs):
                journal_existed_during_translate.append(stale_journal.exists())
                idx = int(chapter["index"])
                return {
                    "index": idx,
                    "source_title": chapter["title"],
                    "hanzi_count": 10,
                    "source_char_count": 10,
                    "english_word_count": 10,
                    "completeness_ratio": 1.0,
                    "qa_status": "passed_first_try",
                    "retries": 0,
                    "initial_qa_issues": [],
                    "qa_issues": [],
                    "tokens": {"input": 10, "output": 10, "thought": 0},
                    "translation": f"## Chapter {idx}: Fresh\n\nFresh prose.",
                }

            with (
                patch.object(tr.llm_client, "validate_provider_env", return_value=None),
                patch.object(tr, "translate_chapter", side_effect=fake_tr_no_resume),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc2 = tr.main(
                    [
                        "--chapters",
                        str(chapters_path),
                        "--bible",
                        str(bible_path),
                        "--out-json",
                        str(out_json),
                        "--out-md",
                        str(out_md),
                        "--provider",
                        "local",
                        "--workers",
                        "1",
                        "--no-resume",
                    ]
                )
            self.assertEqual(rc2, 0)
            self.assertEqual(journal_existed_during_translate[0], False)
            self.assertFalse(stale_journal.exists())

    def test_anthropic_prose_max_tokens_default_and_truncation_streaming_retry(self) -> None:
        self.assertEqual(llm_client.ANTHROPIC_PROSE_MAX_TOKENS, 16384)

        create_calls: list[dict] = []
        stream_calls: list[dict] = []

        def fake_create(**kwargs):
            create_calls.append(kwargs)
            return SimpleNamespace(
                stop_reason="max_tokens",
                content=[SimpleNamespace(type="text", text="## Chapter 1: Cut\n\nHalfway cut")],
                usage=SimpleNamespace(input_tokens=500, cache_creation_input_tokens=0, cache_read_input_tokens=0, output_tokens=16384),
            )

        @contextmanager
        def fake_stream(**kwargs):
            stream_calls.append(kwargs)
            msg = SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text="## Chapter 1: Complete\n\nFull finished chapter.")],
                usage=SimpleNamespace(input_tokens=500, cache_creation_input_tokens=0, cache_read_input_tokens=0, output_tokens=18000),
            )
            yield SimpleNamespace(get_final_message=lambda: msg)

        fake_client = SimpleNamespace(
            messages=SimpleNamespace(create=fake_create, stream=fake_stream)
        )
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            text, usage = llm_client.call_anthropic_prose(
                fake_client,
                model="claude-sonnet-5-6",
                system_instruction="Translate.",
                prompt="Long chapter",
            )
        self.assertEqual(len(create_calls), 1)
        self.assertEqual(create_calls[0]["max_tokens"], 16384)
        self.assertEqual(len(stream_calls), 1)
        self.assertEqual(stream_calls[0]["max_tokens"], 32768)
        self.assertEqual(text, "## Chapter 1: Complete\n\nFull finished chapter.")
        self.assertEqual(usage["input"], 1000)
        self.assertEqual(usage["output"], 34384)
        self.assertIn("[Anthropic Warning]", stderr_buf.getvalue())

    def test_deepseek_json_tries_json_object_before_disabling_thinking(self) -> None:
        recorded: list[dict] = []

        def fake_create(**kwargs):
            recorded.append(kwargs)
            if kwargs["response_format"]["type"] == "json_schema":
                raise _FakeHttp400("response_format type json_schema is not supported")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"name":"Sword","count":2}'))],
                usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10),
            )

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
        )
        parsed, _usage = llm_client.call_openai_json(
            fake_client,
            provider="deepseek",
            model="deepseek-flash",
            system_instruction="Extract JSON.",
            prompt="Chapter 1",
            schema_cls=_MiniJsonSchema,
            enable_thinking=False,
        )
        self.assertEqual(parsed, _MiniJsonSchema(name="Sword", count=2))
        self.assertEqual(len(recorded), 2)
        self.assertEqual(recorded[0]["response_format"]["type"], "json_schema")
        self.assertEqual(recorded[0]["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertEqual(recorded[1]["response_format"]["type"], "json_object")
        # DeepSeek thinking control MUST stay preserved!
        self.assertEqual(recorded[1]["extra_body"], {"thinking": {"type": "disabled"}})

    def test_strip_thinking_and_fences_handles_unmatched_closing_think(self) -> None:
        raw_vllm = (
            "Let me analyze the Chinese grammar first.\n"
            "Then render naturally.</think>\n\n"
            "## Chapter 1: Dawn\n\nThe sun rose over the peaks."
        )
        self.assertEqual(
            llm_client.strip_thinking_and_fences(raw_vllm),
            "## Chapter 1: Dawn\n\nThe sun rose over the peaks.",
        )

        # Multiple closing tags + code fences
        raw_multi = 'first thought</think>second thought</THINK>\n```json\n{"a": 1}\n```'
        self.assertEqual(llm_client.strip_thinking_and_fences(raw_multi), '{"a": 1}')

    def test_2027_pricing_models_and_economy_flex_profile(self) -> None:
        # Anthropic 5.6 + Opus 5.5 cache_read fix
        self.assertIn("claude-sonnet-5-6", llm_client.ANTHROPIC_PRICING)
        self.assertIn("claude-opus-5-6", llm_client.ANTHROPIC_PRICING)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-sonnet-5-6")["input"], 2.00)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-sonnet-5-6")["output"], 10.00)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-sonnet-5-6")["cache_read"], 0.10)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-opus-5-6")["input"], 4.00)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-opus-5-6")["output"], 20.00)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-opus-5-6")["cache_read"], 0.20)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-opus-5-6")["batch_cache_read"], 0.10)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-opus-5-5")["cache_read"], 0.20)
        self.assertAlmostEqual(llm_client.get_anthropic_pricing("claude-opus-5-5")["batch_cache_read"], 0.10)

        # OpenRouter 2027 catalog
        self.assertEqual(llm_client.get_openrouter_pricing("anthropic/claude-sonnet-5.6"), (2.00, 10.00))
        self.assertEqual(llm_client.get_openrouter_pricing("anthropic/claude-opus-5-6"), (4.00, 20.00))
        self.assertEqual(llm_client.get_openrouter_pricing("google/gemini-3.8-flash-lite"), (0.25, 1.50))
        self.assertEqual(llm_client.get_openrouter_pricing("deepseek/deepseek-v4-pro"), (0.66, 1.98))
        self.assertEqual(llm_client.get_openrouter_pricing("openai/gpt-5"), (1.25, 10.00))
        self.assertEqual(llm_client.get_openrouter_pricing("openai/gpt-5-mini"), (0.25, 2.00))
        self.assertEqual(llm_client.get_openrouter_pricing("openai/gpt-4o"), (2.50, 10.00))
        self.assertEqual(llm_client.get_openrouter_pricing("openai/gpt-4o-mini"), (0.15, 0.60))

        # Date-aware Gemini pricing helper
        self.assertAlmostEqual(cost_estimator.GEMINI_3_8_FLASH_STANDARD_INPUT_COST_PER_M, 1.50)
        self.assertAlmostEqual(cost_estimator.GEMINI_3_8_FLASH_STANDARD_OUTPUT_COST_PER_M, 7.50)
        self.assertEqual(
            llm_client.get_gemini_pricing("gemini-3.8-flash-lite"),
            (0.25, 1.50),
        )
        self.assertEqual(
            llm_client.get_gemini_pricing("gemini-3.8-pro"),
            (1.25, 10.00),
        )
        self.assertEqual(
            llm_client.get_gemini_pricing(
                "gemini-3.8-flash",
                as_of=datetime(2026, 12, 22, tzinfo=timezone.utc),
            ),
            (0.75, 3.75),
        )
        self.assertEqual(
            llm_client.get_gemini_pricing(
                "gemini-3.8-flash",
                as_of=datetime(2027, 1, 1, tzinfo=timezone.utc),
            ),
            (1.50, 7.50),
        )

        # cost_estimator respects flash-lite model pricing
        est_std = cost_estimator.estimate_cost(
            chapters_count=10,
            total_hanzi=20000,
            provider="gemini",
            pass1_anchor_model="gemini-3.8-flash",
            pass1_worker_model="gemini-3.8-flash",
            pass2_model="gemini-3.8-flash",
            batch=False,
        )
        est_lite = cost_estimator.estimate_cost(
            chapters_count=10,
            total_hanzi=20000,
            provider="gemini",
            pass1_anchor_model="gemini-3.8-flash-lite",
            pass1_worker_model="gemini-3.8-flash-lite",
            pass2_model="gemini-3.8-flash-lite",
            batch=False,
        )
        self.assertLess(est_lite["costs_usd"]["total"], est_std["costs_usd"]["total"])

        # economy_flex profile no longer uses invalid Anthropic service_tier="flex"
        econ = next(p for p in prompt_profiles.BUILTIN_PROFILES if p["id"] == "economy_flex")
        self.assertEqual(econ["provider"], "anthropic")
        self.assertTrue(econ["batch"])
        self.assertEqual(econ["service_tier"], "standard")


if __name__ == "__main__":
    unittest.main()
