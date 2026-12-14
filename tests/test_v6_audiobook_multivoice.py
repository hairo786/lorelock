"""Tests for v6 multi-voice audiobook casting, dialogue attribution, ambient mixing, and new TTS backends."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import audiobook
import audiobook_cast


SAMPLE_CHARACTERS = [
    {
        "zh": "林墨",
        "en": "Lin Mo",
        "aliases": ["Young Master Lin", "Mo'er"],
        "gender": "male",
    },
    {
        "zh": "苏妍",
        "en": "Su Yan",
        "aliases": ["Junior Sister Su"],
        "gender": "female",
    },
    {
        "zh": "陈长老",
        "en": "Elder Chen",
        "aliases": [],
        "gender": "male",
    },
    {
        "zh": "幽灵",
        "en": "Shadow Wisp",
        "aliases": [],
        "gender": "unknown",
    },
]


def _write_multivoice_book(root: Path, slug: str = "mv-test") -> Path:
    work_book = root / "work" / slug
    work_book.mkdir(parents=True, exist_ok=True)
    translated = {
        "metadata": {
            "en_title": "Echoes of the Azure Peak",
            "author": "Ling Yu",
            "genre": "Xianxia",
        },
        "chapters": [
            {
                "index": 1,
                "translation": (
                    "## Chapter 1: **First** Encounter\n\n"
                    "[System Notice: Spirit Vein Unlocked]\n\n"
                    'Lin Mo stepped forward and said, "Who stands in the mist?"\n\n'
                    '"Only a traveler," Su Yan replied softly.\n\n'
                    '"State your sect."\n\n'
                    '"Azure Cloud."'
                ),
            }
        ],
    }
    (work_book / "translated.json").write_text(
        json.dumps(translated, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    story_bible = {"characters": SAMPLE_CHARACTERS}
    (work_book / "story_bible.json").write_text(
        json.dumps(story_bible, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return work_book


class TestDialogueSegmentationAndAttribution(unittest.TestCase):
    """Tests for `parse_chapter_script`."""

    def test_strips_markdown_tags_system_and_splits_quotes(self) -> None:
        chapter = (
            "## Chapter 1: **Iron** & *Jade*\n\n"
            "[System Notice: Qi Gathering +10]\n\n"
            'Lin Mo frowned. "Stay back," he whispered, "the array is unstable."\n\n'
            "***\n\n"
            '“Understood,” Su Yan murmured.\n\n'
            "「Be careful!」 shouted Elder Chen."
        )
        segs = audiobook_cast.parse_chapter_script(chapter, characters=SAMPLE_CHARACTERS)

        self.assertEqual(segs[0], {"speaker": "narrator", "kind": "narration", "text": "Chapter 1: Iron & Jade"})
        self.assertEqual(
            segs[1],
            {"speaker": "system", "kind": "system", "text": "System Notice: Qi Gathering +10"},
        )

        dialogue_segs = [s for s in segs if s["kind"] == "dialogue"]
        self.assertEqual(
            [(s["speaker"], s["text"]) for s in dialogue_segs],
            [
                ("Lin Mo", "Stay back,"),
                ("Lin Mo", "the array is unstable."),
                ("Su Yan", "Understood,"),
                ("Elder Chen", "Be careful!"),
            ],
        )

        # Ensure markdown formatting and scene breaks were stripped.
        all_text = " ".join(s["text"] for s in segs)
        self.assertNotIn("**", all_text)
        self.assertNotIn("*", all_text)
        self.assertNotIn("##", all_text)

    def test_before_after_verbs_aliases_zh_and_turn_taking(self) -> None:
        chapter = (
            'Young Master Lin scoffed, "Is that all?"\n\n'
            '"Not even close," 苏妍 laughed.\n\n'
            '"Show me your true sword."\n\n'
            '"Watch closely."\n\n'
            '"Wait—did someone else arrive?"\n\n'
            '"Stand down!" Elder Chen growled.\n\n'
            '"Who is there?"'
        )
        segs = audiobook_cast.parse_chapter_script(chapter, characters=SAMPLE_CHARACTERS)
        dialogue = [(s["speaker"], s["text"]) for s in segs if s["kind"] == "dialogue"]
        self.assertEqual(
            dialogue,
            [
                ("Lin Mo", "Is that all?"),
                ("Su Yan", "Not even close,"),
                ("Lin Mo", "Show me your true sword."),
                ("Su Yan", "Watch closely."),
                ("Lin Mo", "Wait—did someone else arrive?"),
                ("Elder Chen", "Stand down!"),
                # Ambiguous after 3rd speaker enters -> falls back cleanly to narrator.
                ("narrator", "Who is there?"),
            ],
        )

    def test_ambiguous_dialogue_without_exchange_falls_back_to_narrator(self) -> None:
        chapter = (
            "Lin Mo and Su Yan watched the silent courtyard.\n\n"
            '"The storm is coming."'
        )
        segs = audiobook_cast.parse_chapter_script(chapter, characters=SAMPLE_CHARACTERS)
        dialogue = [s for s in segs if s["kind"] == "dialogue"]
        self.assertEqual(len(dialogue), 1)
        self.assertEqual(dialogue[0]["speaker"], "narrator")
        self.assertEqual(dialogue[0]["text"], "The storm is coming.")


class TestVoiceCastingAndPersistence(unittest.TestCase):
    """Tests for `build_default_voice_cast`, `load_voice_cast`, and `save_voice_cast`."""

    def test_build_default_voice_cast_matches_genders_across_backends(self) -> None:
        bible = {"characters": SAMPLE_CHARACTERS}
        for backend in ("edge", "openai", "gemini", "piper", "elevenlabs", "kokoro"):
            cast = audiobook_cast.build_default_voice_cast(bible, backend=backend)
            self.assertEqual(cast["backend"], backend)
            self.assertIn("voice", cast["narrator"])
            self.assertIn("voice", cast["system"])

            chars = cast["characters"]
            self.assertIn("Lin Mo", chars)
            self.assertIn("Su Yan", chars)
            self.assertIn("Elder Chen", chars)
            self.assertIn("Shadow Wisp", chars)

            self.assertEqual(chars["Lin Mo"]["gender"], "male")
            self.assertEqual(chars["Su Yan"]["gender"], "female")
            self.assertEqual(chars["Shadow Wisp"]["gender"], "unknown")

            pool = audiobook_cast.VOICE_POOLS[backend]
            self.assertIn(chars["Lin Mo"]["voice"], pool["male"])
            self.assertIn(chars["Su Yan"]["voice"], pool["female"])
            # Distinct voices assigned for two male characters when pool has >= 2 voices.
            self.assertNotEqual(chars["Lin Mo"]["voice"], chars["Elder Chen"]["voice"])

    def test_save_and_load_voice_cast_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = Path(tmp) / "work" / "dao-cast"
            self.assertIsNone(audiobook_cast.load_voice_cast(book_dir))

            cast = audiobook_cast.build_default_voice_cast(
                {"characters": SAMPLE_CHARACTERS},
                backend="edge",
                narrator_voice="en-GB-RyanNeural",
            )
            self.assertEqual(cast["narrator"]["voice"], "en-GB-RyanNeural")

            saved_path = audiobook_cast.save_voice_cast(book_dir, cast)
            self.assertEqual(saved_path, book_dir / "voice_cast.json")
            self.assertTrue(saved_path.is_file())

            loaded = audiobook_cast.load_voice_cast(book_dir)
            self.assertEqual(loaded, cast)


class TestAmbientMixingCommands(unittest.TestCase):
    """Tests for FFmpeg ambient mix & intro chime filtergraph builder."""

    def test_build_ambient_mix_command_ambient_only(self) -> None:
        cmd = audiobook_cast.build_ambient_mix_command(
            "ffmpeg",
            Path("voice.mp3"),
            Path("out.mp3"),
            ambient_audio=Path("rain.mp3"),
            ambient_volume=0.15,
            intro_chime=False,
            fade_seconds=2.0,
        )
        joined = " ".join(cmd)
        self.assertIn("-stream_loop -1", joined)
        self.assertIn("volume=0.15", joined)
        self.assertIn("afade=t=in:st=0:d=2.0", joined)
        self.assertIn("amix=inputs=2:duration=first:dropout_transition=2", joined)

    def test_build_ambient_mix_command_intro_chime_only(self) -> None:
        cmd = audiobook_cast.build_ambient_mix_command(
            "ffmpeg",
            Path("voice.mp3"),
            Path("out.mp3"),
            ambient_audio=None,
            intro_chime=True,
        )
        joined = " ".join(cmd)
        self.assertIn("-f lavfi", joined)
        self.assertIn("sine=frequency=528:duration=0.35", joined)
        self.assertIn("concat=n=2:v=0:a=1", joined)

    def test_build_ambient_mix_command_both_ambient_and_chime(self) -> None:
        cmd = audiobook_cast.build_ambient_mix_command(
            "ffmpeg",
            Path("voice.mp3"),
            Path("out.mp3"),
            ambient_audio=Path("wind.mp3"),
            ambient_volume=0.1,
            intro_chime=True,
        )
        joined = " ".join(cmd)
        self.assertIn("-stream_loop -1", joined)
        self.assertIn("sine=frequency=528:duration=0.35", joined)
        self.assertIn("amix=inputs=2:duration=first:dropout_transition=2", joined)

    def test_mix_ambient_audio_runs_if_ffmpeg_available(self) -> None:
        ffmpeg = audiobook.find_ffmpeg()
        if not ffmpeg:
            self.skipTest("ffmpeg not installed in test environment")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            voice_wav = tmp_dir / "voice.wav"
            ambient_wav = tmp_dir / "ambient.wav"
            out_mp3 = tmp_dir / "mixed.mp3"
            audiobook._write_silence_wav(voice_wav, duration_sec=0.4)
            audiobook._write_silence_wav(ambient_wav, duration_sec=0.3)

            res = audiobook_cast.mix_ambient_audio(
                voice_wav,
                out_mp3,
                ambient_audio=ambient_wav,
                ambient_volume=0.12,
                intro_chime=True,
                fade_seconds=0.2,
                ffmpeg_path=ffmpeg,
            )
            self.assertEqual(res, out_mp3)
            self.assertTrue(out_mp3.is_file())
            self.assertGreater(out_mp3.stat().st_size, 0)


class TestMultiVoiceExportAndBackends(unittest.TestCase):
    """Tests for multi-voice `export_audiobook`, new TTS backends, and offline flags."""

    def test_list_backends_includes_new_backends_and_offline_flags(self) -> None:
        with mock.patch.object(
            audiobook, "list_sapi_voices", return_value=["Microsoft David Desktop", "Microsoft Zira Desktop"]
        ):
            info = audiobook.list_backends()

        backends = info["backends"]
        for key in ("edge", "openai", "gemini", "sapi", "silent", "piper", "kokoro", "elevenlabs", "openai_compat"):
            self.assertIn(key, backends)
            self.assertIn("offline", backends[key])

        self.assertTrue(backends["sapi"]["offline"])
        self.assertTrue(backends["silent"]["offline"])
        self.assertTrue(backends["piper"]["offline"])
        self.assertTrue(backends["kokoro"]["offline"])

        self.assertFalse(backends["edge"]["offline"])
        self.assertFalse(backends["openai"]["offline"])
        self.assertFalse(backends["gemini"]["offline"])
        self.assertFalse(backends["elevenlabs"]["offline"])
        self.assertFalse(backends["openai_compat"]["offline"])

        self.assertEqual(
            backends["sapi"]["voices"],
            ["Microsoft David Desktop", "Microsoft Zira Desktop"],
        )

    def test_export_audiobook_multivoice_silent_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "mv-test"
            work_book = _write_multivoice_book(root, slug=slug)

            with redirect_stdout(io.StringIO()):
                res = audiobook.export_audiobook(
                    root_dir=root,
                    slug=slug,
                    backend="silent",
                    fmt="mp3_zip",
                    multi_voice=True,
                )

            self.assertTrue(res["multi_voice"])
            self.assertEqual(res["synthesized"], 1)
            zip_path = work_book / f"{slug}_mp3.zip"
            self.assertTrue(zip_path.is_file())
            with zipfile.ZipFile(zip_path, "r") as zf:
                self.assertEqual(len(zf.namelist()), 1)

    def test_export_audiobook_multivoice_pure_python_wav_concat_without_ffmpeg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "mv-wav"
            _write_multivoice_book(root, slug=slug)

            with mock.patch.object(audiobook, "find_ffmpeg", return_value=None):
                with redirect_stdout(io.StringIO()):
                    res = audiobook.export_audiobook(
                        root_dir=root,
                        slug=slug,
                        backend="silent",
                        fmt="mp3_zip",
                        multi_voice=True,
                    )

            self.assertEqual(res["synthesized"], 1)
            ch_file = root / "work" / slug / "audio" / "ch_0001.mp3"
            self.assertTrue(ch_file.is_file())
            # Pure Python WAV concatenation writes a valid RIFF WAV container.
            self.assertEqual(ch_file.read_bytes()[:4], b"RIFF")

    def test_export_audiobook_multivoice_invokes_distinct_voices_per_speaker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "mv-mock"
            _write_multivoice_book(root, slug=slug)

            calls: list[tuple[str | None, str]] = []

            def fake_synth(
                text: str,
                out_mp3: Path,
                *,
                backend: str = "edge",
                voice: str | None = None,
                model: str | None = None,
                rate: str = "+0%",
                bitrate: str = "128k",
            ) -> Path:
                calls.append((voice, text))
                out_mp3.parent.mkdir(parents=True, exist_ok=True)
                audiobook._write_silence_wav(out_mp3, duration_sec=0.1)
                return out_mp3

            with mock.patch.object(audiobook, "synthesize_chapter_mp3", side_effect=fake_synth):
                with redirect_stdout(io.StringIO()):
                    audiobook.export_audiobook(
                        root_dir=root,
                        slug=slug,
                        backend="edge",
                        fmt="mp3_zip",
                        multi_voice=True,
                    )

            cast = audiobook_cast.build_default_voice_cast(
                {"characters": SAMPLE_CHARACTERS}, backend="edge"
            )
            invoked_voices = {v for v, _ in calls}
            self.assertIn(cast["narrator"]["voice"], invoked_voices)
            self.assertIn(cast["system"]["voice"], invoked_voices)
            self.assertIn(cast["characters"]["Lin Mo"]["voice"], invoked_voices)
            self.assertIn(cast["characters"]["Su Yan"]["voice"], invoked_voices)
            self.assertGreaterEqual(len(invoked_voices), 4)

    def test_new_backend_synthesizers_mocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) ElevenLabs + OpenAI-compatible HTTP TTS adapters
            fake_mp3_bytes = b"ID3\x03\x00\x00\x00\x00\x00\x00FAKE_MP3_DATA"

            class FakeResp:
                status_code = 200
                content = fake_mp3_bytes
                text = ""

            with mock.patch.dict(
                os.environ,
                {
                    "ELEVENLABS_API_KEY": "test-el-key",
                    "CUSTOM_TTS_BASE_URL": "http://127.0.0.1:8880",
                    "CUSTOM_TTS_API_KEY": "test-custom-key",
                },
            ):
                with mock.patch("requests.post", return_value=FakeResp()) as mock_post:
                    el_out = tmp_dir / "el.mp3"
                    audiobook.synthesize_chapter_mp3(
                        "Hello cloned voice.",
                        el_out,
                        backend="elevenlabs",
                        voice="custom_cloned_id_123",
                    )
                    self.assertTrue(el_out.is_file())
                    self.assertIn(
                        "https://api.elevenlabs.io/v1/text-to-speech/custom_cloned_id_123",
                        mock_post.call_args[0][0],
                    )

                    compat_out = tmp_dir / "compat.mp3"
                    audiobook.synthesize_chapter_mp3(
                        "Hello local endpoint.",
                        compat_out,
                        backend="openai_compat",
                        voice="af_heart",
                    )
                    self.assertTrue(compat_out.is_file())
                    self.assertEqual(
                        mock_post.call_args[0][0],
                        "http://127.0.0.1:8880/v1/audio/speech",
                    )

            # 2) Kokoro HTTP + Piper CLI adapters
            with mock.patch.dict(os.environ, {"KOKORO_BASE_URL": "http://127.0.0.1:8880"}):
                with mock.patch("requests.post", return_value=FakeResp()) as mock_post:
                    kokoro_out = tmp_dir / "kokoro.mp3"
                    if audiobook.find_ffmpeg():
                        audiobook.synthesize_chapter_mp3(
                            "Hello kokoro.",
                            kokoro_out,
                            backend="kokoro",
                            voice="af_heart",
                        )
                        self.assertTrue(kokoro_out.is_file())
                        self.assertEqual(
                            mock_post.call_args[0][0],
                            "http://127.0.0.1:8880/v1/audio/speech",
                        )

            if audiobook.find_ffmpeg():
                onnx_file = tmp_dir / "en_US-lessac-medium.onnx"
                onnx_file.write_bytes(b"fake-onnx")
                real_subprocess_run = subprocess.run
                real_find_binary = audiobook._find_binary

                def fake_find_binary(name: str, env_override: str) -> str | None:
                    if name == "piper":
                        return "piper"
                    return real_find_binary(name, env_override)

                def fake_piper_run(cmd, **kwargs):
                    if cmd and cmd[0] == "piper":
                        out_idx = cmd.index("--output_file") + 1
                        audiobook._write_silence_wav(Path(cmd[out_idx]), duration_sec=0.2)
                        return mock.Mock(returncode=0, stderr="", stdout="")
                    return real_subprocess_run(cmd, **kwargs)

                with mock.patch.dict(os.environ, {"PIPER_MODEL_PATH": str(onnx_file)}):
                    with mock.patch.object(audiobook, "_find_binary", side_effect=fake_find_binary):
                        with mock.patch("subprocess.run", side_effect=fake_piper_run):
                            piper_out = tmp_dir / "piper.mp3"
                            audiobook.synthesize_chapter_mp3(
                                "Offline piper test.",
                                piper_out,
                                backend="piper",
                            )
                            self.assertTrue(piper_out.is_file())
                            self.assertGreater(piper_out.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
