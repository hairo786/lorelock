"""Comprehensive Sprint 3 (v1.5.0) unit tests for Pronunciation Lexicon, Qwen3-TTS, Timing Manifests, and EPUB 3 SMIL Media Overlays."""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import app_paths  # noqa: E402
import audiobook  # noqa: E402
import pronunciation  # noqa: E402
import smil_epub  # noqa: E402

TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _write_sample_book(root: Path, slug: str = "smil-book") -> Path:
    """Create a sample translated workspace with Story Bible and two chapters."""
    book_dir = root / "work" / slug
    book_dir.mkdir(parents=True, exist_ok=True)
    translated = {
        "metadata": {
            "en_title": "Chronicles of Xiao Yan",
            "author": "Tian Can",
            "genre": "Xianxia",
            "target_lang": "en",
        },
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 觉醒",
                "translation": (
                    "## Chapter 1: Qi Awakening\n\n"
                    "Xiao Yan opened his eyes. Cold wind brushed across his **dantian**.\n\n"
                    "[System Notice: Qi Gathering +10]\n\n"
                    "***\n\n"
                    'Elder Qing Xuan said, "Draw your *spirit* blade, Xiao Yan."\n\n'
                    '"I am ready," Xiao Yan replied.'
                ),
            },
            {
                "index": 2,
                "source_title": "第2章 暗影",
                "translation": (
                    "## Chapter 2: Shadow of the Daoist\n\n"
                    "The Daoist walked silently through the Jianghu. "
                    "Far away, a Dokkaebi watched from the mist."
                ),
            },
        ],
    }
    (book_dir / "translated.json").write_text(
        json.dumps(translated, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    story_bible = {
        "characters": [
            {
                "zh": "萧炎",
                "en": "Xiao Yan",
                "aliases": ["Young Master Xiao", "萧少"],
                "gender": "male",
                "role": "Protagonist",
                "speech_style": "determined, youthful",
            },
            {
                "zh": "清玄长老",
                "en": "Elder Qing Xuan",
                "aliases": ["Qingxuan"],
                "gender": "male",
                "role": "Sect Elder",
                "speech_style": "raspy, solemn elder",
            },
            {
                "zh": "凯尔",
                "en": "Kael",
                "aliases": [],
                "gender": "male",
                "role": "Wanderer",
                "pronunciation": "Kay-el",
                "ipa": "keɪ.ɛl",
                "speech_style": "calm, measured",
            },
        ],
        "hierarchies": [
            {
                "name": "Cultivation Realms",
                "tiers": [
                    {"order": 1, "zh": "炼气期", "en": "Qi Condensation"},
                    {"order": 2, "zh": "筑基期", "en": "Foundation Establishment"},
                    {"order": 3, "zh": "元婴期", "en": "Nascent Soul"},
                ],
            }
        ],
        "lore_entries": [
            {"topic": "cultivation", "zh": "丹田", "en": "Dantian", "usage_note": "Core center"},
            {"topic": "world", "zh": "江湖", "en": "Jianghu", "usage_note": "Martial world"},
            {"topic": "items", "zh": "铁剑", "en": "Iron Sword", "usage_note": "Ordinary blade"},
        ],
    }
    (book_dir / "story_bible.json").write_text(
        json.dumps(story_bible, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return book_dir


class TestPronunciationLexicon(unittest.TestCase):
    """Tests for `src/pronunciation.py` heuristics, persistence, auto-seeding, and replacement."""

    def test_default_cjk_phonetics_contains_curated_terms(self) -> None:
        expected = {
            "Xiao": "Sh-yow",
            "Qi": "Chee",
            "Xianxia": "Shyen-shyah",
            "Wuxia": "Woo-shyah",
            "Dantian": "Dahn-tyen",
            "Zhou": "Joe",
            "Qin": "Chin",
            "Qing": "Ching",
            "Xuan": "Shwan",
            "Zhen": "Jen",
            "Shen": "Shun",
            "Qian": "Chyen",
            "Xue": "Shweh",
            "Yuan": "Yoo-ahn",
            "Dao": "Dow",
            "Daoist": "Dow-ist",
            "Jianghu": "Jyahng-hoo",
            "Shifu": "Sher-foo",
            "Shixiong": "Sher-shyong",
            "Shijie": "Sher-jyeh",
            "Nasu": "Nah-soo",
            "Onmyoji": "Ohn-myoh-jee",
            "Murim": "Moo-reem",
            "Hyung": "Hyung",
            "Noona": "Noo-nah",
            "Sunbae": "Sun-bay",
            "Dokkaebi": "Dohk-kay-bee",
            "Nascent": "Nay-sent",
        }
        for term, phonetic in expected.items():
            self.assertEqual(pronunciation.DEFAULT_CJK_PHONETICS.get(term), phonetic)

    def test_guess_phonetic_hint_handles_pinyin_compounds_jp_kr_and_avoids_english(self) -> None:
        self.assertEqual(pronunciation.guess_phonetic_hint("Xiao"), "Sh-yow")
        self.assertEqual(pronunciation.guess_phonetic_hint("Xiao Yan"), "Sh-yow Yan")
        self.assertEqual(pronunciation.guess_phonetic_hint("Qi Condensation"), "Chee Condensation")
        self.assertEqual(pronunciation.guess_phonetic_hint("Qin"), "Chin")
        self.assertEqual(pronunciation.guess_phonetic_hint("Qing"), "Ching")
        self.assertEqual(pronunciation.guess_phonetic_hint("Xuan"), "Shwan")
        self.assertEqual(pronunciation.guess_phonetic_hint("Xue"), "Shweh")
        self.assertEqual(pronunciation.guess_phonetic_hint("Zhou Zhen"), "Joe Jen")
        self.assertEqual(pronunciation.guess_phonetic_hint("Qian"), "Chyen")
        self.assertEqual(pronunciation.guess_phonetic_hint("Cang Yuan"), "Tsahng Yoo-ahn")
        self.assertEqual(pronunciation.guess_phonetic_hint("Cao Xiang"), "Tsow Shyahng")
        self.assertEqual(pronunciation.guess_phonetic_hint("Shao"), "Show")

        # Compound Pinyin names written as a single word
        self.assertEqual(pronunciation.guess_phonetic_hint("Qingxuan"), "Ching-shwan")
        self.assertEqual(pronunciation.guess_phonetic_hint("Xuanyuan"), "Shwan-yoo-ahn")
        self.assertEqual(pronunciation.guess_phonetic_hint("Qiankun"), "Chyen-koon")
        self.assertEqual(pronunciation.guess_phonetic_hint("Shenzhou"), "Shun-joe")

        # Japanese & Korean romanized names
        self.assertEqual(pronunciation.guess_phonetic_hint("Onmyoji"), "Ohn-myoh-jee")
        self.assertEqual(pronunciation.guess_phonetic_hint("Dokkaebi"), "Dohk-kay-bee")
        self.assertEqual(pronunciation.guess_phonetic_hint("Baek Seung", "백승"), "Bek Sung")
        self.assertEqual(pronunciation.guess_phonetic_hint("Kyou", "きょう"), "Kyoh")

        # Plain English words must NOT be falsely rewritten
        for english_term in ("Iron Sword", "Golden Core", "Queen", "Quiet", "Shadow", "Queer", "Quanta", "XI", ""):
            with self.subTest(english_term=english_term):
                self.assertEqual(pronunciation.guess_phonetic_hint(english_term), "")

    def test_load_save_pronunciation_lexicon_atomic_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = Path(tmp) / "work" / "lex-book"
            empty = pronunciation.load_pronunciation_lexicon(book_dir)
            self.assertEqual(empty, {"version": 1, "entries": []})

            payload = {
                "version": 1,
                "entries": [
                    {
                        "term": "Xiao",
                        "phonetic": "Sh-yow",
                        "ipa": "ɕjɑʊ̯",
                        "source": "character",
                        "notes": "Protagonist surname",
                        "enabled": True,
                    },
                    {
                        "term": "xiao",  # Duplicate case-insensitive -> latest wins
                        "phonetic": "Shao",
                        "ipa": "ɕjɑʊ̯",
                        "source": "manual",
                        "notes": "User override",
                        "enabled": True,
                    },
                    {"term": "   ", "phonetic": "ignored"},  # Empty term dropped
                    {
                        "term": "Qi",
                        "phonetic": "Chee",
                        "enabled": False,
                    },
                ],
            }
            with mock.patch.object(
                app_paths, "replace_file_with_retry", wraps=app_paths.replace_file_with_retry
            ) as spy_replace:
                saved = pronunciation.save_pronunciation_lexicon(book_dir, payload)
            self.assertEqual(spy_replace.call_count, 1)
            self.assertEqual(len(saved["entries"]), 2)
            self.assertEqual(saved["entries"][0]["phonetic"], "Shao")
            self.assertFalse(saved["entries"][1]["enabled"])

            reloaded = pronunciation.load_pronunciation_lexicon(book_dir)
            self.assertEqual(reloaded, saved)

    def test_auto_seed_pronunciation_from_bible_preserves_user_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = _write_sample_book(Path(tmp))
            bible = json.loads((book_dir / "story_bible.json").read_text(encoding="utf-8"))

            existing = {
                "version": 1,
                "entries": [
                    {
                        "term": "Xiao Yan",
                        "phonetic": "Shao Yahn Custom",
                        "ipa": "ɕjɑʊ̯ jɛn",
                        "source": "manual",
                        "notes": "Locked by user",
                        "enabled": True,
                    },
                    {
                        "term": "Dantian",
                        "phonetic": "Dan-tyen",
                        "ipa": "",
                        "source": "manual",
                        "notes": "Disabled by user",
                        "enabled": False,
                    },
                ],
            }

            seeded = pronunciation.auto_seed_pronunciation_from_bible(bible, existing=existing)
            by_term = {e["term"].lower(): e for e in seeded["entries"]}

            # User-edited entries preserved verbatim (including disabled state!)
            self.assertEqual(by_term["xiao yan"]["phonetic"], "Shao Yahn Custom")
            self.assertEqual(by_term["xiao yan"]["source"], "manual")
            self.assertFalse(by_term["dantian"]["enabled"])
            self.assertEqual(by_term["dantian"]["phonetic"], "Dan-tyen")

            # Explicit character pronunciation & IPA honored
            self.assertIn("kael", by_term)
            self.assertEqual(by_term["kael"]["phonetic"], "Kay-el")
            self.assertEqual(by_term["kael"]["ipa"], "keɪ.ɛl")

            # Auto-seeded aliases, characters, hierarchies, and lore terms
            self.assertEqual(by_term["young master xiao"]["phonetic"], "Young Master Sh-yow")
            self.assertEqual(by_term["elder qing xuan"]["phonetic"], "Elder Ching Shwan")
            self.assertEqual(by_term["qingxuan"]["phonetic"], "Ching-shwan")
            self.assertEqual(by_term["qi condensation"]["phonetic"], "Chee Condensation")
            self.assertEqual(by_term["nascent soul"]["phonetic"], "Nay-sent Soul")
            self.assertEqual(by_term["jianghu"]["phonetic"], "Jyahng-hoo")

            # Plain English lore / hierarchy items without phonetic hints are NOT needlessly seeded
            self.assertNotIn("iron sword", by_term)
            self.assertNotIn("foundation establishment", by_term)

    def test_apply_pronunciation_lexicon_longest_match_case_boundaries_and_ssml(self) -> None:
        entries = [
            {"term": "Dao", "phonetic": "Dow", "ipa": "taʊ", "enabled": True},
            {"term": "Daoist", "phonetic": "Dow-ist", "ipa": "ˈtaʊ.ɪst", "enabled": True},
            {"term": "Qi", "phonetic": "Chee", "ipa": "tɕʰiː", "enabled": True},
            {"term": "Xiao", "phonetic": "Sh-yow", "ipa": "", "enabled": True},
            {"term": "DisabledTerm", "phonetic": "ShouldNotApply", "ipa": "xxx", "enabled": False},
            {"term": "EmptyPhonetic", "phonetic": "", "ipa": "", "enabled": True},
        ]

        sample = (
            "The Daoist followed the Dao. Xiao's qi surged, XIAO roared, "
            "and QI filled the quick liquid vessel with DisabledTerm."
        )
        plain = pronunciation.apply_pronunciation_lexicon(sample, entries, use_ssml=False)
        self.assertIn("The Dow-ist followed the Dow.", plain)
        self.assertIn("Sh-yow's chee surged, SH-YOW roared,", plain)
        self.assertIn("CHEE filled the quick liquid vessel with DisabledTerm.", plain)

        ssml = pronunciation.apply_pronunciation_lexicon(
            "Daoist Xiao gathered Qi.", entries, use_ssml=True
        )
        self.assertIn('<phoneme alphabet="ipa" ph="ˈtaʊ.ɪst">Daoist</phoneme>', ssml)
        self.assertIn("Sh-yow", ssml)  # No IPA -> falls back cleanly to phonetic respelling
        self.assertIn('<phoneme alphabet="ipa" ph="tɕʰiː">Qi</phoneme>', ssml)
        # Resulting SSML fragment parses as valid XML
        ET.fromstring(f"<speak>{ssml}</speak>")


class TestQwen3TtsAndAudiobookIntegration(unittest.TestCase):
    """Tests for Qwen3-TTS backend, pronunciation hook, hash invalidation, and timing manifests."""

    def test_list_backends_exposes_qwen3_tts_metadata(self) -> None:
        info = audiobook.list_backends()
        self.assertIn("qwen3_tts", info["backends"])
        qwen = info["backends"]["qwen3_tts"]
        self.assertEqual(qwen["label"], "Qwen3-TTS Local Neural Voice Design (Apache 2.0)")
        self.assertTrue(qwen["free"])
        self.assertTrue(qwen["offline"])
        self.assertFalse(qwen["requires_api_key"])
        self.assertIsNone(qwen["env_key"])
        self.assertEqual(qwen["base_url_env"], "QWEN3_TTS_BASE_URL")
        self.assertEqual(qwen["default_model"], "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign")
        self.assertIn("Qwen/Qwen3-TTS-12Hz-0.6B-Base", qwen["models"])
        self.assertIn("Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice", qwen["models"])
        self.assertEqual(qwen["default_voice"], "warm, articulate audiobook narrator")
        self.assertIn("raspy, wise elderly martial sect elder", qwen["voices"])
        self.assertEqual(qwen["base_url"], "http://127.0.0.1:8890/v1")

    def test_qwen3_tts_dispatch_instructions_retry_and_pronunciation_autoload(self) -> None:
        fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00QWEN3_OK"
        resp_503 = mock.Mock(status_code=503, text="loading model", headers={}, content=b"")
        resp_200 = mock.Mock(status_code=200, text="", headers={}, content=fake_mp3)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = _write_sample_book(root)
            pronunciation.save_pronunciation_lexicon(
                book_dir,
                {
                    "version": 1,
                    "entries": [
                        {"term": "Xiao Yan", "phonetic": "Sh-yow Yan", "enabled": True},
                        {"term": "Qi", "phonetic": "Chee", "enabled": True},
                    ],
                },
            )

            out_mp3 = root / "qwen_out.mp3"
            with (
                mock.patch.dict(os.environ, {"QWEN3_TTS_BASE_URL": "http://127.0.0.1:8899/v1"}),
                mock.patch("requests.post", side_effect=[resp_503, resp_200]) as mock_post,
                mock.patch.object(audiobook.time, "sleep"),
            ):
                audiobook.synthesize_chapter_mp3(
                    "Xiao Yan gathered his Qi.",
                    out_mp3,
                    backend="qwen3_tts",
                    voice="energetic young protagonist",
                    speech_style="determined, youthful male voice",
                    rate="+10%",
                    book_dir=book_dir,
                )

            self.assertTrue(out_mp3.is_file())
            self.assertEqual(mock_post.call_count, 2)
            url = mock_post.call_args[0][0]
            payload = mock_post.call_args[1]["json"]
            self.assertEqual(url, "http://127.0.0.1:8899/v1/audio/speech")
            self.assertEqual(payload["model"], "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign")
            self.assertEqual(payload["voice"], "energetic young protagonist")
            self.assertEqual(payload["instructions"], "determined, youthful male voice")
            self.assertEqual(payload["input"], "Sh-yow Yan gathered his Chee.")
            self.assertAlmostEqual(payload["speed"], 1.1, places=3)
            self.assertEqual(payload["response_format"], "mp3")

    def test_qwen3_tts_multivoice_uses_story_bible_speech_style_and_writes_timings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "qwen-mv"
            book_dir = _write_sample_book(root, slug=slug)
            pronunciation.save_pronunciation_lexicon(
                book_dir,
                {
                    "version": 1,
                    "entries": [
                        {"term": "Xiao Yan", "phonetic": "Sh-yow Yan", "enabled": True},
                        {"term": "Qi", "phonetic": "Chee", "enabled": True},
                    ],
                },
            )

            captured_calls: list[dict[str, object]] = []

            def fake_synth(
                text: str,
                out_mp3: Path,
                *,
                backend: str = "edge",
                voice: str | None = None,
                model: str | None = None,
                rate: str = "+0%",
                pitch: str = "+0Hz",
                bitrate: str = "128k",
                loudnorm: bool = False,
                instructions: str | None = None,
            ) -> Path:
                captured_calls.append(
                    {
                        "text": text,
                        "backend": backend,
                        "voice": voice,
                        "instructions": instructions,
                    }
                )
                out_mp3.parent.mkdir(parents=True, exist_ok=True)
                audiobook._write_silence_wav(out_mp3, duration_sec=0.25)
                return out_mp3

            with (
                mock.patch.object(audiobook, "synthesize_chapter_mp3", side_effect=fake_synth),
                mock.patch.object(audiobook, "find_ffmpeg", return_value=None),
                redirect_stdout(io.StringIO()),
            ):
                res = audiobook.export_audiobook(
                    root_dir=root,
                    slug=slug,
                    backend="qwen3_tts",
                    fmt="mp3_zip",
                    chapters_spec="1",
                    multi_voice=True,
                )

            self.assertEqual(res["synthesized"], 1)
            self.assertGreaterEqual(len(captured_calls), 3)
            # Verify Story Bible speech_style flowed into Qwen3-TTS Voice Design instructions
            all_instructions = " | ".join(str(c["instructions"] or "") for c in captured_calls)
            self.assertIn("determined, youthful", all_instructions)
            self.assertIn("raspy, solemn elder", all_instructions)
            # Verify pronunciation lexicon was applied to TTS input
            all_tts_text = " ".join(str(c["text"]) for c in captured_calls)
            self.assertIn("Sh-yow Yan", all_tts_text)
            self.assertIn("Chee", all_tts_text)

            # Timing JSON saved with original display text (NOT phonetic respelling) & segment timing mode
            timing_file = book_dir / "audio" / "timings" / "ch_0001.json"
            self.assertTrue(timing_file.is_file())
            timing_data = json.loads(timing_file.read_text(encoding="utf-8"))
            self.assertEqual(timing_data["chapter_index"], 1)
            self.assertEqual(timing_data["timing_mode"], "segments")
            self.assertGreater(timing_data["duration_sec"], 0.0)
            joined_display = " ".join(s["text"] for s in timing_data["sentences"])
            self.assertIn("Xiao Yan", joined_display)
            self.assertNotIn("Sh-yow Yan", joined_display)

    def test_pronunciation_update_invalidates_chapter_cache_and_writes_timings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "pron-cache"
            book_dir = _write_sample_book(root, slug=slug)

            # 1) Direct hash check
            h1 = audiobook._compute_chapter_hash("silent", "silent", "+0%", "Xiao", pronunciation_hash="aaa")
            h2 = audiobook._compute_chapter_hash("silent", "silent", "+0%", "Xiao", pronunciation_hash="bbb")
            self.assertNotEqual(h1, h2)

            # 2) Initial export without pronunciation.json
            with redirect_stdout(io.StringIO()):
                res1 = audiobook.export_audiobook(
                    root_dir=root, slug=slug, backend="silent", fmt="mp3_zip"
                )
            self.assertEqual(res1["synthesized"], 2)
            self.assertEqual(res1["cached"], 0)
            self.assertTrue((book_dir / "audio" / "timings" / "ch_0001.json").is_file())
            self.assertTrue((book_dir / "audio" / "timings" / "ch_0002.json").is_file())

            # 3) Second run hits cache
            with redirect_stdout(io.StringIO()):
                res2 = audiobook.export_audiobook(
                    root_dir=root, slug=slug, backend="silent", fmt="mp3_zip"
                )
            self.assertEqual(res2["synthesized"], 0)
            self.assertEqual(res2["cached"], 2)

            # 4) Saving pronunciation.json invalidates cache and regenerates chapters
            pronunciation.save_pronunciation_lexicon(
                book_dir,
                {"version": 1, "entries": [{"term": "Xiao", "phonetic": "Sh-yow", "enabled": True}]},
            )
            with redirect_stdout(io.StringIO()):
                res3 = audiobook.export_audiobook(
                    root_dir=root, slug=slug, backend="silent", fmt="mp3_zip"
                )
            self.assertEqual(res3["synthesized"], 2)
            self.assertEqual(res3["cached"], 0)
            self.assertEqual(res3["pronunciation_count"], 1)

    def test_build_chapter_timing_manifest_proportional_and_segments(self) -> None:
        text = "Mr. Lin drew his sword. Lightning cracked the sky!\n\nSilence returned."
        manifest = audiobook.build_chapter_timing_manifest(1, text, 10.0)
        self.assertEqual(manifest["chapter_index"], 1)
        self.assertEqual(manifest["timing_mode"], "proportional")
        self.assertEqual(manifest["duration_sec"], 10.0)
        sents = manifest["sentences"]
        self.assertEqual([s["id"] for s in sents], ["s1", "s2", "s3"])
        self.assertEqual([s["paragraph_id"] for s in sents], ["p1", "p1", "p2"])
        self.assertEqual(sents[0]["text"], "Mr. Lin drew his sword.")
        self.assertEqual(sents[0]["start_sec"], 0.0)
        self.assertEqual(sents[-1]["end_sec"], 10.0)
        for i in range(len(sents)):
            self.assertLessEqual(sents[i]["start_sec"], sents[i]["end_sec"])
            if i > 0:
                self.assertEqual(sents[i]["start_sec"], sents[i - 1]["end_sec"])
        self.assertEqual(len(manifest["paragraphs"]), 2)
        self.assertEqual(manifest["paragraphs"][0]["sentence_ids"], ["s1", "s2"])

        # Segment-backed timing manifest preserves segment proportions and scales to total duration
        seg_manifest = audiobook.build_chapter_timing_manifest(
            2,
            "",
            8.0,
            segments=[
                {"speaker": "narrator", "kind": "narration", "text": "He stepped forward.", "duration_sec": 1.0},
                {"speaker": "Xiao Yan", "kind": "dialogue", "text": "Who is there? Show yourself!", "duration_sec": 3.0},
            ],
        )
        self.assertEqual(seg_manifest["timing_mode"], "segments")
        self.assertEqual(len(seg_manifest["sentences"]), 3)
        self.assertEqual(seg_manifest["sentences"][0]["start_sec"], 0.0)
        self.assertEqual(seg_manifest["sentences"][0]["end_sec"], 2.0)  # 1/(1+3) * 8.0
        self.assertEqual(seg_manifest["sentences"][1]["speaker"], "Xiao Yan")
        self.assertEqual(seg_manifest["sentences"][-1]["end_sec"], 8.0)


class TestSmilReadAlongEpub(unittest.TestCase):
    """Tests for `src/smil_epub.py` clock formatting, timings loading, and EPUB 3 SMIL generation."""

    def test_format_smil_clock_precision_and_rollover(self) -> None:
        self.assertEqual(smil_epub.format_smil_clock(0.0), "00:00:00.000")
        self.assertEqual(smil_epub.format_smil_clock(-5.2), "00:00:00.000")
        self.assertEqual(smil_epub.format_smil_clock(83.45), "00:01:23.450")
        self.assertEqual(smil_epub.format_smil_clock(3661.005), "01:01:01.005")
        # Rollover boundary must never emit .1000 or :60.000
        self.assertEqual(smil_epub.format_smil_clock(59.9999), "00:01:00.000")

    def test_load_chapter_timings_from_json_and_mp3_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = _write_sample_book(root)
            audio_dir = book_dir / "audio"
            timings_dir = audio_dir / "timings"
            timings_dir.mkdir(parents=True, exist_ok=True)

            # Chapter 1 has explicit timings JSON
            custom = {
                "version": 1,
                "chapter_index": 1,
                "duration_sec": 5.5,
                "sentences": [
                    {"id": "s1", "paragraph_id": "p1", "text": "Line 1.", "start_sec": 0.0, "end_sec": 5.5}
                ],
            }
            (timings_dir / "ch_0001.json").write_text(json.dumps(custom), encoding="utf-8")
            loaded1 = smil_epub.load_chapter_timings(book_dir, 1)
            self.assertEqual(loaded1, custom)

            # Chapter 2 has only `chapter_0002.mp3` (no timings JSON) -> synthesized on the fly
            audiobook._write_silence_wav(audio_dir / "chapter_0002.mp3", duration_sec=0.6)
            loaded2 = smil_epub.load_chapter_timings(book_dir, 2)
            self.assertIsNotNone(loaded2)
            assert loaded2 is not None
            self.assertEqual(loaded2["chapter_index"], 2)
            self.assertGreaterEqual(len(loaded2["sentences"]), 2)
            self.assertAlmostEqual(loaded2["duration_sec"], 0.6, delta=0.05)

            # Chapter 99 has neither -> None
            self.assertIsNone(smil_epub.load_chapter_timings(book_dir, 99))

    def test_export_read_along_epub_full_smil_validation_mixed_chapters_and_xml_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "smil-full"
            book_dir = root / "work" / slug
            book_dir.mkdir(parents=True, exist_ok=True)

            cover_file = book_dir / "cover.png"
            cover_file.write_bytes(TINY_PNG_BYTES)

            # Include control chars, overlapping torture emphasis, system box, scene break, and 2 chapters
            # where Chapter 1 has audio + timings, Chapter 2 has NO audio (text-only), Chapter 3 has chapter_0003.mp3 only!
            translated = {
                "metadata": {
                    "en_title": "Read-Along\x00 Chronicle\x07",
                    "author": "Li\x0bQing",
                    "target_lang": "en",
                },
                "chapters": [
                    {
                        "index": 1,
                        "translation": (
                            "## Chapter 1: **Awakening**\x00 & *Dawn*\n\n"
                            "Xiao Yan stepped\x07 forward. **Overlapping *emphasis** test* here!\n\n"
                            "[System Notice: Qi +5]\n\n"
                            "***\n\n"
                            "Final sentence of chapter one."
                        ),
                    },
                    {
                        "index": 2,
                        "translation": (
                            "## Chapter 2: Text Only Interlude\n\n"
                            "This chapter has no audio file yet. It must still export cleanly."
                        ),
                    },
                    {
                        "index": 3,
                        "translation": (
                            "## Chapter 3: Fallback Audio Naming\n\n"
                            "Audio exists as chapter_0003.mp3 without timings JSON. Second sentence."
                        ),
                    },
                ],
            }
            (book_dir / "translated.json").write_text(
                json.dumps(translated, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            audio_dir = book_dir / "audio"
            timings_dir = audio_dir / "timings"
            timings_dir.mkdir(parents=True, exist_ok=True)
            audiobook._write_silence_wav(audio_dir / "ch_0001.mp3", duration_sec=4.0)
            audiobook._write_silence_wav(audio_dir / "chapter_0003.mp3", duration_sec=2.0)

            # Exact 4-sentence timings for Chapter 1 (matches the 4 body sentences s1..s4)
            ch1_timings = {
                "version": 1,
                "chapter_index": 1,
                "duration_sec": 4.0,
                "sentences": [
                    {"id": "s1", "paragraph_id": "p1", "text": "Xiao Yan stepped forward.", "start_sec": 0.0, "end_sec": 1.0},
                    {"id": "s2", "paragraph_id": "p1", "text": "Overlapping emphasis test here!", "start_sec": 1.0, "end_sec": 2.1},
                    {"id": "s3", "paragraph_id": "p2", "text": "[System Notice: Qi +5]", "start_sec": 2.1, "end_sec": 3.0},
                    {"id": "s4", "paragraph_id": "p3", "text": "Final sentence of chapter one.", "start_sec": 3.0, "end_sec": 4.0},
                ],
            }
            (timings_dir / "ch_0001.json").write_text(json.dumps(ch1_timings), encoding="utf-8")

            out_epub = root / "out" / "read_along.epub"
            with mock.patch.object(
                app_paths, "replace_file_with_retry", wraps=app_paths.replace_file_with_retry
            ) as spy_replace:
                summary = smil_epub.export_read_along_epub(
                    book_dir,
                    out_epub,
                    cover_path=cover_file,
                )

            self.assertEqual(spy_replace.call_count, 1)
            self.assertTrue(out_epub.is_file())
            self.assertEqual(summary["chapter_count"], 3)
            self.assertEqual(summary["synced_chapters"], 2)
            self.assertEqual(summary["text_only_chapters"], 1)
            self.assertTrue(summary["has_cover"])
            self.assertAlmostEqual(summary["total_duration_sec"], 6.0, delta=0.05)

            with zipfile.ZipFile(out_epub, "r") as zf:
                namelist = zf.namelist()
                # mimetype MUST be first and stored uncompressed
                self.assertEqual(namelist[0], "mimetype")
                self.assertEqual(zf.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
                self.assertEqual(zf.read("mimetype"), b"application/epub+zip")

                names_set = set(namelist)
                self.assertIn("OEBPS/text/ch_0001.xhtml", names_set)
                self.assertIn("OEBPS/text/ch_0002.xhtml", names_set)
                self.assertIn("OEBPS/text/ch_0003.xhtml", names_set)
                self.assertIn("OEBPS/smil/ch_0001.smil", names_set)
                self.assertNotIn("OEBPS/smil/ch_0002.smil", names_set)
                self.assertIn("OEBPS/smil/ch_0003.smil", names_set)
                self.assertIn("OEBPS/audio/ch_0001.mp3", names_set)
                self.assertIn("OEBPS/audio/ch_0003.mp3", names_set)

                # Every XML/XHTML/SMIL/OPF/NCX file MUST be well-formed XML with zero illegal control chars
                parsed_docs: dict[str, ET.Element] = {}
                for member in namelist:
                    if member.endswith((".xml", ".xhtml", ".smil", ".opf", ".ncx")):
                        raw = zf.read(member).decode("utf-8")
                        self.assertIsNone(
                            smil_epub.XML_ILLEGAL_CTRL_RE.search(raw),
                            f"Illegal control character in {member}",
                        )
                        parsed_docs[member] = ET.fromstring(raw)

                # Verify deterministic paragraph & sentence IDs in Chapter 1 XHTML
                ch1_xhtml = zf.read("OEBPS/text/ch_0001.xhtml").decode("utf-8")
                self.assertIn('<p id="p1"><span id="s1">Xiao Yan stepped forward.</span>', ch1_xhtml)
                self.assertIn('<span id="s2">', ch1_xhtml)
                self.assertIn('<p id="p2"><span id="s3">[System Notice: Qi +5]</span></p>', ch1_xhtml)
                self.assertIn('<hr class="scene-break" />', ch1_xhtml)
                self.assertIn('<p id="p3"><span id="s4">Final sentence of chapter one.</span></p>', ch1_xhtml)

                # Verify SMIL 3.0 structure and exact 1-to-1 span alignment
                smil_ns = {
                    "smil": "http://www.w3.org/ns/SMIL",
                    "epub": "http://www.idpf.org/2007/ops",
                }
                for ch_num in (1, 3):
                    smil_root = parsed_docs[f"OEBPS/smil/ch_{ch_num:04d}.smil"]
                    xhtml_root = parsed_docs[f"OEBPS/text/ch_{ch_num:04d}.xhtml"]
                    xhtml_ids = {el.attrib["id"] for el in xhtml_root.iter() if "id" in el.attrib}

                    self.assertEqual(smil_root.attrib.get("version"), "3.0")
                    seq = smil_root.find(".//smil:seq", smil_ns)
                    self.assertIsNotNone(seq)
                    assert seq is not None
                    self.assertEqual(
                        seq.attrib.get("{http://www.idpf.org/2007/ops}textref"),
                        f"../text/ch_{ch_num:04d}.xhtml",
                    )
                    pars = seq.findall("smil:par", smil_ns)
                    self.assertGreaterEqual(len(pars), 2)
                    first_audio = pars[0].find("smil:audio", smil_ns)
                    assert first_audio is not None
                    self.assertEqual(first_audio.attrib["clipBegin"], "00:00:00.000")
                    self.assertEqual(first_audio.attrib["src"], f"../audio/ch_{ch_num:04d}.mp3")

                    for par in pars:
                        text_el = par.find("smil:text", smil_ns)
                        assert text_el is not None
                        src = text_el.attrib["src"]
                        self.assertTrue(src.startswith(f"../text/ch_{ch_num:04d}.xhtml#"))
                        frag_id = src.split("#", 1)[1]
                        self.assertIn(frag_id, xhtml_ids)

                # Verify exact timestamps preserved from ch1_timings JSON
                ch1_smil_raw = zf.read("OEBPS/smil/ch_0001.smil").decode("utf-8")
                self.assertIn('clipBegin="00:00:00.000" clipEnd="00:00:01.000"', ch1_smil_raw)
                self.assertIn('clipBegin="00:00:01.000" clipEnd="00:00:02.100"', ch1_smil_raw)
                self.assertIn('clipBegin="00:00:03.000" clipEnd="00:00:04.000"', ch1_smil_raw)

                # Verify OPF media-overlay wiring & metadata
                opf_raw = zf.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn('id="ch_0001" href="text/ch_0001.xhtml" media-type="application/xhtml+xml" media-overlay="smil_ch_0001"', opf_raw)
                self.assertIn('id="ch_0002" href="text/ch_0002.xhtml" media-type="application/xhtml+xml" />', opf_raw)
                self.assertIn('id="ch_0003" href="text/ch_0003.xhtml" media-type="application/xhtml+xml" media-overlay="smil_ch_0003"', opf_raw)
                self.assertIn('<meta property="media:duration" refines="#smil_ch_0001">00:00:04.000</meta>', opf_raw)
                self.assertIn('<meta property="media:duration" refines="#smil_ch_0003">00:00:02.000</meta>', opf_raw)
                self.assertIn('<meta property="media:duration">00:00:06.000</meta>', opf_raw)
                self.assertIn('<meta property="media:active-class">-epub-media-overlay-active</meta>', opf_raw)

                # Verify active highlight CSS rule
                css = zf.read("OEBPS/styles/book.css").decode("utf-8")
                self.assertIn(".-epub-media-overlay-active", css)
                self.assertIn("background: rgba(212, 168, 83, 0.28);", css)
                self.assertIn("border-radius: 3px;", css)

    def test_end_to_end_audiobook_export_into_read_along_smil_epub(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "e2e-smil"
            book_dir = _write_sample_book(root, slug=slug)

            with redirect_stdout(io.StringIO()):
                ab_res = audiobook.export_audiobook(
                    root_dir=root,
                    slug=slug,
                    backend="silent",
                    fmt="mp3_zip",
                )
            self.assertEqual(ab_res["synthesized"], 2)

            out_epub = root / "library" / f"{slug}_read_along.epub"
            smil_res = smil_epub.export_read_along_epub(book_dir, out_epub)
            self.assertEqual(smil_res["chapter_count"], 2)
            self.assertEqual(smil_res["synced_chapters"], 2)
            self.assertGreater(smil_res["total_duration_sec"], 0.0)

            with zipfile.ZipFile(out_epub, "r") as zf:
                for name in zf.namelist():
                    if name.endswith((".xml", ".xhtml", ".smil", ".opf", ".ncx")):
                        ET.fromstring(zf.read(name).decode("utf-8"))

            # Atomic failure safety preserves existing output file
            existing_bytes = out_epub.read_bytes()
            with mock.patch.object(smil_epub, "_build_content_opf", side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    smil_epub.export_read_along_epub(book_dir, out_epub)
            self.assertEqual(out_epub.read_bytes(), existing_bytes)
            self.assertEqual(list(out_epub.parent.glob(f"{out_epub.name}.tmp.*")), [])


if __name__ == "__main__":
    unittest.main()
