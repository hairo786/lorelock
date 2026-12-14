"""Comprehensive unit tests for Gap 2 multi-language support (ZH, JA, KO -> EN)."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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


import acquirer  # noqa: E402
import lang_profiles  # noqa: E402
import qa_utils  # noqa: E402

ing = _load_src_module("lorelock_ml_ingest", "01_ingest.py")
sb = _load_src_module("lorelock_ml_story_bible", "02_story_bible.py")
tr = _load_src_module("lorelock_ml_translate", "03_translate.py")
aud = _load_src_module("lorelock_ml_audit", "05_audit.py")
factory = _load_src_module("lorelock_ml_factory", "06_factory.py")


class TestLanguageProfilesAndDetection(unittest.TestCase):
    def test_normalize_source_lang_aliases_and_errors(self) -> None:
        self.assertEqual(lang_profiles.normalize_source_lang(None), "auto")
        self.assertEqual(lang_profiles.normalize_source_lang(""), "auto")
        self.assertEqual(lang_profiles.normalize_source_lang("AUTO"), "auto")
        for alias in ("zh", "cn", "zh-cn", "zh-tw", "chinese", "ZH-CN"):
            self.assertEqual(lang_profiles.normalize_source_lang(alias), "zh")
        for alias in ("ja", "jp", "japanese", "JP"):
            self.assertEqual(lang_profiles.normalize_source_lang(alias), "ja")
        for alias in ("ko", "kr", "korean", "Korean"):
            self.assertEqual(lang_profiles.normalize_source_lang(alias), "ko")
        with self.assertRaises(ValueError):
            lang_profiles.normalize_source_lang("xx-invalid")
        with self.assertRaises(ValueError):
            lang_profiles.normalize_source_lang("klingon")

    def test_detect_source_language_scripts(self) -> None:
        zh_text = "第一章 灵气复苏\n林风睁开眼睛，看着窗外漫天飞雪，心中暗自叹息。这是一个修仙的世界。"
        ja_text = "第1話 異世界転生\n目が覚めると、そこは見知らぬ森の中だった。「ここはどこだ？」と彼は呟いた。"
        ko_text = "제1화 회귀자의 시작\n눈을 뜨자 낯선 천장이 보였다. 상태창을 열어보니 레벨 1이었다."

        self.assertEqual(lang_profiles.detect_source_language(zh_text), "zh")
        self.assertEqual(lang_profiles.detect_source_language(ja_text), "ja")
        self.assertEqual(lang_profiles.detect_source_language(ko_text), "ko")
        self.assertEqual(lang_profiles.detect_source_language("Hello world"), "zh")

    def test_get_language_profile_fields_and_fallback(self) -> None:
        self.assertEqual(lang_profiles.get_language_profile("auto").code, "zh")
        self.assertEqual(lang_profiles.get_language_profile(None).code, "zh")

        zh = lang_profiles.get_language_profile("zh")
        ja = lang_profiles.get_language_profile("ja")
        ko = lang_profiles.get_language_profile("ko")

        self.assertEqual(zh.encodings, ("utf-8-sig", "gb18030", "big5"))
        self.assertEqual(ja.encodings, ("utf-8-sig", "cp932", "shift_jis", "euc_jp"))
        self.assertEqual(ko.encodings, ("utf-8-sig", "cp949", "euc_kr"))

        self.assertAlmostEqual(zh.completeness_min_ratio, 0.58)
        self.assertAlmostEqual(ja.completeness_min_ratio, 0.35)
        self.assertAlmostEqual(ko.completeness_min_ratio, 0.45)

        self.assertEqual(zh.calques_filename, "calques.json")
        self.assertEqual(ja.calques_filename, "calques_ja.json")
        self.assertEqual(ko.calques_filename, "calques_ko.json")


class TestMultiLangIngest(unittest.TestCase):
    def test_japanese_shift_jis_and_utf8_ingest_and_splitting(self) -> None:
        ja_raw = (
            "プロローグ 異世界の目覚め\n"
            "気がつくと、少年は深い森の中で目を覚ました。魔力の流れが体中に感じられる。\n"
            "「ここはどこなんだ……」と呟きながら立ち上がった。\n"
            "あとがき：ブックマーク登録よろしくお願いします！\n\n"
            "第1話 最初の街へ\n"
            "森を抜けた先には大きな城壁が見えた。冒険者ギルドの看板が風で揺れている。\n"
            "「仕方ない、まずは街に入ってみよう」と彼は歩き出した。\n"
            "https://promo.example.com/ad-banner\n\n"
            "第2話 ステータス確認\n"
            "宿屋でステータスを開くと、見慣れないスキルがいくつも並んでいた。\n"
            "「まさか一撃必殺のスキルを持っているなんて……信じられないな」と彼は呟いた。\n"
        )
        # 1. Shift-JIS (cp932) auto-detection
        sjis_bytes = ja_raw.encode("cp932")
        decoded_auto, enc_auto = ing.decode_raw_bytes(sjis_bytes, source_lang="auto")
        self.assertEqual(enc_auto, "cp932")
        self.assertEqual(lang_profiles.detect_source_language(decoded_auto), "ja")

        cleaned = ing.clean_text(decoded_auto, source_lang="ja")
        self.assertNotIn("promo.example.com", cleaned)
        self.assertNotIn("あとがき", cleaned)

        chapters = ing.split_chapters(cleaned, min_hanzi=15, source_lang="ja")
        self.assertEqual(len(chapters), 3)
        self.assertEqual(chapters[0]["title"], "プロローグ 異世界の目覚め")
        self.assertEqual(chapters[1]["title"], "第1話 最初の街へ")
        self.assertEqual(chapters[2]["title"], "第2話 ステータス確認")
        for ch in chapters:
            self.assertEqual(ch["source_lang"], "ja")
            self.assertEqual(ch["hanzi_count"], ch["source_char_count"])
            self.assertGreaterEqual(ch["source_char_count"], 15)

        # 2. Explicit UTF-8 CLI ingest end-to-end
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            raw_path = tmp / "ja_novel.txt"
            out_path = tmp / "chapters.json"
            raw_path.write_bytes(ja_raw.encode("utf-8"))
            rc = ing.main([str(raw_path), "--slice", "all", "--out", str(out_path), "--source-lang", "auto"])
            self.assertEqual(rc, 0)
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(len(loaded), 3)
            self.assertEqual(loaded[0]["source_lang"], "ja")

    def test_korean_cp949_and_utf8_ingest_and_splitting(self) -> None:
        ko_raw = (
            "프롤로그 각성의 날\n"
            "눈을 뜨자 눈앞에 반투명한 상태창이 떠올랐다. 마력이 혈관을 타고 흐르는 감각이 생생했다.\n"
            "\"말도 안 돼, 내가 회귀를 했다고?\"\n"
            "작가의 말: 추천과 선호작 부탁드립니다!\n\n"
            "제1화 헌터의 길\n"
            "각성자 등록 센터 앞에는 수많은 사람들이 길게 줄을 서 있었다. 내공을 끌어올리며 조용히 숨을 골랐다.\n"
            "안내 창구의 아저씨가 고개를 끄덕이며 등록 서류를 건넸다. 모두가 긴장된 표정이었다.\n"
            "https://munpia.example.com/promo\n\n"
            "2화 마탑의 비밀\n"
            "마탑의 탑주는 미친 놈처럼 크게 웃으며 화려한 마법을 시전했다. 어쩔 수 없다며 검은 칼을 뽑았다.\n"
            "마력이 사방으로 흩어지며 거대한 폭발음이 울려 퍼졌다.\n"
        )
        cp949_bytes = ko_raw.encode("cp949")
        decoded_auto, enc_auto = ing.decode_raw_bytes(cp949_bytes, source_lang="auto")
        self.assertEqual(enc_auto, "cp949")
        self.assertEqual(lang_profiles.detect_source_language(decoded_auto), "ko")

        cleaned = ing.clean_text(decoded_auto, source_lang="ko")
        self.assertNotIn("munpia.example.com", cleaned)
        self.assertNotIn("작가의 말", cleaned)

        chapters = ing.split_chapters(cleaned, min_hanzi=15, source_lang="ko")
        self.assertEqual(len(chapters), 3)
        self.assertEqual(chapters[0]["title"], "프롤로그 각성의 날")
        self.assertEqual(chapters[1]["title"], "제1화 헌터의 길")
        self.assertEqual(chapters[2]["title"], "2화 마탑의 비밀")
        for ch in chapters:
            self.assertEqual(ch["source_lang"], "ko")
            self.assertEqual(ch["hanzi_count"], ch["source_char_count"])

        # Explicit --source-lang ko CLI test
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            raw_path = tmp / "ko_cp949.txt"
            out_path = tmp / "chapters.json"
            raw_path.write_bytes(cp949_bytes)
            rc = ing.main([str(raw_path), "--slice", "1-2", "--out", str(out_path), "--source-lang", "ko"])
            self.assertEqual(rc, 0)
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded[0]["source_lang"], "ko")


class TestMultiLangQAAndAudit(unittest.TestCase):
    def test_leak_detection_and_kaomoji_handling(self) -> None:
        # Japanese leaks: Hiragana, Katakana, Kanji
        self.assertEqual(
            qa_utils.find_untranslated_source_chars(
                "He said ありがとう and walked to 東京.", source_lang="ja"
            ),
            ["あ", "り", "が", "と", "う", "東", "京"],
        )
        # Japanese kaomoji is ignored cleanly
        self.assertEqual(
            qa_utils.find_untranslated_source_chars(
                "She smiled brightly (´・ω・`) and waved (ノД`)ノ!", source_lang="ja"
            ),
            [],
        )

        # Korean leaks: Hangul + Hanja
        self.assertEqual(
            qa_utils.find_untranslated_source_chars(
                "He opened 상태창 inside 魔塔.", source_lang="ko"
            ),
            ["상", "태", "창", "魔", "塔"],
        )

        # Chinese default parity
        self.assertEqual(
            qa_utils.find_untranslated_source_chars("Hello 世界 (╯°皿°)╯", source_lang="zh"),
            ["世", "界"],
        )

    def test_completeness_thresholds_per_language(self) -> None:
        self.assertAlmostEqual(qa_utils.min_completeness_ratio_for_source(500, "zh"), 0.58)
        self.assertAlmostEqual(qa_utils.min_completeness_ratio_for_source(200, "zh"), 0.38)
        self.assertAlmostEqual(qa_utils.min_completeness_ratio_for_source(500, "ja"), 0.35)
        self.assertAlmostEqual(qa_utils.min_completeness_ratio_for_source(200, "ja"), 0.22)
        self.assertAlmostEqual(qa_utils.min_completeness_ratio_for_source(500, "ko"), 0.45)
        self.assertAlmostEqual(qa_utils.min_completeness_ratio_for_source(200, "ko"), 0.28)

        # 200 words for 500 chars -> ratio 0.40: passes JA (0.35), fails KO (0.45) and ZH (0.58)
        prose_200 = "## Chapter 1: Test\n\n" + ("word " * 199) + "end."
        ja_issues = qa_utils.detect_critical_defects(prose_200, 500, source_lang="ja")
        ko_issues = qa_utils.detect_critical_defects(prose_200, 500, source_lang="ko")
        zh_issues = qa_utils.detect_critical_defects(prose_200, 500, source_lang="zh")
        self.assertEqual(ja_issues, [])
        self.assertTrue(any("Low completeness ratio" in i for i in ko_issues))
        self.assertTrue(any("Low completeness ratio" in i for i in zh_issues))

    def test_sanitize_chapter_markdown_strips_ja_and_ko_prefixes(self) -> None:
        ja_clean = qa_utils.sanitize_chapter_markdown(
            "He opened his eyes.", 1, "第1話 Awakening", source_lang="ja"
        )
        self.assertTrue(ja_clean.startswith("## Chapter 1: Awakening\n\n"))

        ko_clean = qa_utils.sanitize_chapter_markdown(
            "He raised his sword.", 2, "제2화 Regression", source_lang="ko"
        )
        self.assertTrue(ko_clean.startswith("## Chapter 2: Regression\n\n"))

    def test_audit_translations_ja_and_ko(self) -> None:
        # Japanese clean vs leaked
        ja_payload = {
            "metadata": {"source_lang": "ja"},
            "chapters": [
                {
                    "index": 1,
                    "source_title": "第1話 はじまり",
                    "hanzi_count": 500,
                    "source_char_count": 500,
                    "source_lang": "ja",
                    "translation": "## Chapter 1: Beginning\n\n" + ("word " * 199) + "end.",
                },
                {
                    "index": 2,
                    "source_title": "第2話 試練",
                    "hanzi_count": 500,
                    "source_char_count": 500,
                    "source_lang": "ja",
                    "translation": "## Chapter 2: Trial\n\n" + ("word " * 199) + "まさか.",
                },
            ],
        }
        ja_report = aud.audit_translations(ja_payload, source_lang="ja")
        self.assertEqual(ja_report["source_lang"], "ja")
        self.assertEqual(ja_report["low_ratio_chapters"], [])
        self.assertEqual(len(ja_report["hanzi_leak_chapters"]), 1)
        self.assertEqual(ja_report["hanzi_leak_chapters"][0]["index"], 2)
        self.assertTrue(ja_report["has_critical"])

        # Korean clean vs leaked & low ratio
        ko_payload = {
            "chapters": [
                {
                    "index": 1,
                    "source_title": "제1화 각성",
                    "hanzi_count": 500,
                    "source_lang": "ko",
                    "translation": "## Chapter 1: Awakening\n\n" + ("word " * 249) + "end.",
                },
                {
                    "index": 2,
                    "source_title": "제2화 상태창",
                    "hanzi_count": 500,
                    "source_lang": "ko",
                    "translation": "## Chapter 2: Status\n\nHe checked 상태창 right away.",
                },
            ]
        }
        ko_report = aud.audit_translations(ko_payload, source_lang="ko")
        self.assertEqual(ko_report["source_lang"], "ko")
        self.assertEqual(len(ko_report["low_ratio_chapters"]), 1)
        self.assertEqual(ko_report["low_ratio_chapters"][0]["index"], 2)
        self.assertEqual(len(ko_report["hanzi_leak_chapters"]), 1)
        self.assertEqual(ko_report["hanzi_leak_chapters"][0]["sample"], "상태창")


class TestMultiLangAcquirerAndCalques(unittest.TestCase):
    def test_calques_files_validity_and_coverage(self) -> None:
        ja_path = REPO_ROOT / "calques_ja.json"
        ko_path = REPO_ROOT / "calques_ko.json"
        self.assertTrue(ja_path.is_file())
        self.assertTrue(ko_path.is_file())

        ja_data = json.loads(ja_path.read_text(encoding="utf-8"))
        ko_data = json.loads(ko_path.read_text(encoding="utf-8"))
        self.assertIsInstance(ja_data, dict)
        self.assertIsInstance(ko_data, dict)
        self.assertGreaterEqual(len(ja_data), 20)
        self.assertGreaterEqual(len(ko_data), 20)

        for term in ("仕方ない", "よろしくお願いします", "先輩", "異世界", "一撃必殺"):
            self.assertIn(term, ja_data)
            self.assertTrue(ja_data[term].strip())
        for term in ("헌터", "각성자", "상태창", "회귀", "말도 안 돼"):
            self.assertIn(term, ko_data)
            self.assertTrue(ko_data[term].strip())

        # 03_translate resolves default calques per language
        self.assertEqual(tr.resolve_calques_path("zh").name, "calques.json")
        self.assertEqual(tr.resolve_calques_path("ja").name, "calques_ja.json")
        self.assertEqual(tr.resolve_calques_path("ko").name, "calques_ko.json")

    def test_acquirer_preview_and_import_ja_and_ko(self) -> None:
        ja_bytes = (
            "第1話 転生\n"
            "気がつくと、見知らぬ森の中にいた。\n\n"
            "第2話 街へ\n"
            "冒険者ギルドに向かった。\n"
        ).encode("cp932")
        ja_preview = acquirer.preview_source("isekai.txt", ja_bytes, source_lang="auto")
        self.assertEqual(ja_preview["source_lang"], "ja")
        self.assertEqual(ja_preview["encoding"], "cp932")
        self.assertEqual(ja_preview["chapters_detected"], 2)
        self.assertGreater(ja_preview["source_char_count"], 10)
        self.assertEqual(ja_preview["total_hanzi"], ja_preview["source_char_count"])

        ko_bytes = (
            "제1화 회귀\n"
            "눈을 뜨자 상태창이 보였다.\n\n"
            "제2화 던전\n"
            "게이트 안으로 들어갔다.\n"
        ).encode("cp949")
        ko_preview = acquirer.preview_source("hunter.txt", ko_bytes, source_lang="auto")
        self.assertEqual(ko_preview["source_lang"], "ko")
        self.assertEqual(ko_preview["encoding"], "cp949")
        self.assertEqual(ko_preview["chapters_detected"], 2)
        self.assertGreater(ko_preview["source_char_count"], 10)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            res_ja = acquirer.import_novel_source(
                root_dir=root,
                filename="isekai.txt",
                raw_bytes=ja_bytes,
                slug="isekai_tale",
                en_title="Isekai Tale",
                zh_title="異世界物語",
                author="Yamada",
                genre="Fantasy",
                register_catalog=True,
                source_lang="auto",
            )
            self.assertEqual(res_ja["source_lang"], "ja")
            self.assertEqual(res_ja["catalog_entry"]["source_lang"], "ja")

            res_ko = acquirer.import_pasted_text(
                root_dir=root,
                text="제1화 각성\n헌터로 각성했다.",
                slug="hunter_tale",
                en_title="Hunter Tale",
                zh_title="헌터 이야기",
                author="Kim",
                genre="Action",
                register_catalog=True,
                source_lang="auto",
            )
            self.assertEqual(res_ko["source_lang"], "ko")
            catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
            by_slug = {item["slug"]: item for item in catalog}
            self.assertEqual(by_slug["isekai_tale"]["source_lang"], "ja")
            self.assertEqual(by_slug["hunter_tale"]["source_lang"], "ko")


class TestMultiLangPromptsAndFactoryPropagation(unittest.TestCase):
    def test_prompts_and_factory_source_lang_propagation(self) -> None:
        ja_p1 = sb.build_system_instruction("ja")
        ko_p1 = sb.build_system_instruction("ko")
        self.assertIn("Japanese-to-English", ja_p1)
        self.assertIn("-san", ja_p1)
        self.assertIn("Korean-to-English", ko_p1)
        self.assertIn("-nim", ko_p1)

        ja_p2 = tr.build_system_instruction("ja")
        ko_p2 = tr.build_system_instruction("ko")
        self.assertIn("Japanese-to-English", ja_p2)
        self.assertIn("Korean-to-English", ko_p2)

        # Factory propagates source_lang from catalog.json to subprocesses
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            catalog_path = root / "catalog.json"
            catalog_path.write_text(
                json.dumps(
                    [
                        {
                            "slug": "isekai_demo",
                            "zh_title": "異世界デモ",
                            "en_title": "Isekai Demo",
                            "author": "Sato",
                            "genre": "Fantasy",
                            "book_id": "",
                            "source_lang": "ja",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            inbox = root / "raw" / "_inbox"
            inbox.mkdir(parents=True)
            (inbox / "isekai_demo.txt").write_text(
                "第1話 開始\n気がつくと異世界にいた。" * 10, encoding="utf-8"
            )
            recorded_cmds: list[list[str]] = []

            def fake_run(cmd, **_kwargs):
                recorded_cmds.append(list(cmd))
                script = Path(cmd[1]).name
                if script == "01_ingest.py":
                    out_p = Path(cmd[cmd.index("--out") + 1])
                    out_p.parent.mkdir(parents=True, exist_ok=True)
                    out_p.write_text(
                        json.dumps(
                            [
                                {
                                    "index": 1,
                                    "title": "第1話 開始",
                                    "text": "気がつくと異世界にいた。",
                                    "hanzi_count": 12,
                                    "source_char_count": 12,
                                    "source_lang": "ja",
                                }
                            ],
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )
                    return SimpleNamespace(returncode=0, stdout="PASS\n")
                if script == "02_story_bible.py":
                    out_p = Path(cmd[cmd.index("--out") + 1])
                    out_p.parent.mkdir(parents=True, exist_ok=True)
                    out_p.write_text(
                        json.dumps(
                            {
                                "world_profile": {
                                    "genre": "Fantasy",
                                    "tone": "Light",
                                    "naming_rules": "Keep -san",
                                    "discovered_topics": ["magic"],
                                },
                                "characters": [
                                    {
                                        "zh": "佐藤",
                                        "en": "Sato",
                                        "aliases": [],
                                        "gender": "male",
                                        "role": "MC",
                                        "address_notes": "",
                                        "speech_style": "casual",
                                    }
                                ],
                                "hierarchies": [],
                                "lore_entries": [],
                                "chapter_recaps": [{"index": 1, "recap": "Sato wakes up."}],
                            }
                        ),
                        encoding="utf-8",
                    )
                    return SimpleNamespace(
                        returncode=0,
                        stdout="  Tokens [anchor: claude-sonnet-5-5]: input=100, output=50, thought=0\n",
                    )
                if script == "03_translate.py":
                    out_json = Path(cmd[cmd.index("--out-json") + 1])
                    out_md = Path(cmd[cmd.index("--out-md") + 1])
                    out_epub = Path(cmd[cmd.index("--out-epub") + 1])
                    out_json.write_text(
                        json.dumps(
                            {
                                "metadata": {
                                    "source_lang": "ja",
                                    "qa_summary": {"passed_first_try": 1, "auto_healed": 0, "flagged": 0},
                                    "tokens": {"input": 100, "output": 50, "thought": 0},
                                    "estimated_cost_usd": 0.001,
                                },
                                "chapters": [
                                    {
                                        "index": 1,
                                        "source_title": "第1話 開始",
                                        "source_lang": "ja",
                                        "hanzi_count": 12,
                                        "english_word_count": 10,
                                        "completeness_ratio": 0.83,
                                        "qa_status": "passed_first_try",
                                        "qa_issues": [],
                                        "translation": "## Chapter 1: Beginning\n\nSato woke up in another world.",
                                    }
                                ],
                            }
                        ),
                        encoding="utf-8",
                    )
                    out_md.write_text("## Chapter 1: Beginning\n\nSato woke up.\n", encoding="utf-8")
                    out_epub.write_bytes(b"EPUB")
                    return SimpleNamespace(
                        returncode=0,
                        stdout="QA results: passed_first_try=1, auto_healed=0, flagged=0\nTokens: input=100, output=50, thought=0\nEstimated cost: $0.0010 USD\n",
                    )
                if script == "05_audit.py":
                    return SimpleNamespace(
                        returncode=0,
                        stdout=(
                            "Completeness ratio: median=0.830, min=0.830, max=0.830 (low < 0.35: 0)\n"
                            "Leftover Hanzi: 0 chapter(s), 0 char(s)\n"
                            "Missing '## Chapter N:' headers: 0\n"
                            "Refusal/summary hits: 0 | AI-chatter hits: 0\n"
                        ),
                    )
                raise AssertionError(script)

            with patch.object(factory.subprocess, "run", side_effect=fake_run):
                rc = factory.main(
                    [
                        "--catalog",
                        str(catalog_path),
                        "--inbox",
                        str(inbox),
                        "--library-dir",
                        str(root / "library"),
                        "--state-file",
                        str(root / "work" / "factory_state.json"),
                        "--max-pass2-workers",
                        "1",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(len(recorded_cmds), 4)
            for cmd in recorded_cmds:
                self.assertIn("--source-lang", cmd)
                self.assertEqual(cmd[cmd.index("--source-lang") + 1], "ja")


if __name__ == "__main__":
    unittest.main()
