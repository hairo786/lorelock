"""Unit and integration tests for src/audiobook.py."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import audiobook
import cover_generator


def _write_sample_book(
    root: Path,
    slug: str = "dao-test",
    *,
    with_cover: bool = True,
) -> Path:
    """Create a sample translated book workspace with optional PNG cover and catalog."""
    work_book = root / "work" / slug
    work_book.mkdir(parents=True, exist_ok=True)

    translated = {
        "metadata": {
            "en_title": "Chronicles of the Silent Peak",
            "author": "Li Qing",
            "genre": "Xianxia",
        },
        "chapters": [
            {
                "index": 1,
                "source_title": "第1章 启程",
                "translation": (
                    "## Chapter 1: Departure\n\n"
                    "Lin Mo pushed open the **ancient** gate [TL: Mountain archway].\n\n"
                    "[System Notice: Awakening Complete]\n\n"
                    "***\n\n"
                    "Cold wind swept across the *stone* steps."
                ),
            },
            {
                "index": 2,
                "source_title": "第2章 暗潮",
                "translation": (
                    "## Chapter 2: Undertow\n\n"
                    "He gripped his _iron_ sword and listened to the distant bell."
                ),
            },
            {
                "index": 3,
                "source_title": "第3章 破晓",
                "translation": (
                    "## Chapter 3: Dawn = Light; Hope #1\n\n"
                    "Dawn broke over the valley as the sect elders gathered."
                ),
            },
        ],
    }
    (work_book / "translated.json").write_text(
        json.dumps(translated, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (root / "catalog.json").write_text(
        json.dumps(
            [
                {
                    "slug": slug,
                    "zh_title": "寂静峰传",
                    "en_title": "Chronicles of the Silent Peak",
                    "author": "Li Qing",
                    "genre": "Xianxia",
                }
            ],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    if with_cover:
        cover_generator.generate_cover_png(
            work_book / "cover.png",
            title="Chronicles of the Silent Peak",
            author="Li Qing",
            genre="Xianxia",
            width=240,
            height=360,
        )
    return work_book


class TestAudiobookTextAndMetadata(unittest.TestCase):
    """Tests for TTS text cleaning, chunking, backend discovery, and FFMETADATA1."""

    def test_prepare_chapter_for_tts_cleans_markdown_notes_and_brackets(self) -> None:
        md = (
            "## Chapter 4: **Iron** & *Jade*\n\n"
            "He read the [ancient scroll](https://example.com) carefully [TL: Daoist scripture].\n\n"
            "[System Notice: Qi Gathering +10]\n\n"
            "***\n\n"
            "---\n\n"
            "...\n\n"
            "[System] A chime echoed in his **mind** and _spirit_."
        )
        title, spoken = audiobook.prepare_chapter_for_tts(md, chapter_index=4)
        self.assertEqual(title, "Chapter 4: Iron & Jade")
        self.assertTrue(spoken.startswith("Chapter 4: Iron & Jade.\n\n"))
        self.assertNotIn("**", spoken)
        self.assertNotIn("*", spoken)
        self.assertNotIn("_", spoken)
        self.assertNotIn("[TL:", spoken)
        self.assertNotIn("https://example.com", spoken)
        self.assertNotIn("***", spoken)
        self.assertNotIn("---", spoken)
        self.assertNotIn("[", spoken)
        self.assertNotIn("]", spoken)
        self.assertIn("System Notice: Qi Gathering +10.", spoken)
        self.assertIn("System. A chime echoed in his mind and spirit.", spoken)

    def test_prepare_chapter_for_tts_fallback_title(self) -> None:
        title, spoken = audiobook.prepare_chapter_for_tts(
            "Plain prose without a heading.",
            chapter_index=7,
            title="Seventh Trial",
        )
        self.assertEqual(title, "Seventh Trial")
        self.assertEqual(spoken, "Seventh Trial.\n\nPlain prose without a heading.")

    def test_chunk_text_splits_paragraphs_sentences_and_words(self) -> None:
        para_text = "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
        para_chunks = audiobook.chunk_text(para_text, max_chars=36)
        self.assertEqual(
            para_chunks,
            ["First paragraph.\n\nSecond paragraph.", "Third paragraph."],
        )

        long_para = (
            "Sentence one is moderately long. "
            "Sentence two is also moderately long. "
            "Sentence three finishes it."
        )
        sent_chunks = audiobook.chunk_text(long_para, max_chars=45)
        self.assertTrue(all(len(c) <= 45 for c in sent_chunks))
        self.assertGreaterEqual(len(sent_chunks), 3)

        giant_sentence = " ".join(["cultivation"] * 12)
        word_chunks = audiobook.chunk_text(giant_sentence, max_chars=25)
        self.assertTrue(all(len(c) <= 25 for c in word_chunks))
        self.assertEqual(" ".join(word_chunks), giant_sentence)
        self.assertEqual(audiobook.chunk_text("   "), [])

    def test_build_ffmetadata_escaping_and_offsets(self) -> None:
        meta = audiobook.build_ffmetadata(
            [
                {"title": "Ch 1 = Dawn; Hope #1", "duration_ms": 1250},
                {"title": "Ch 2\\Path\nNext", "duration_ms": 2750},
            ],
            title="Book = Title; #1",
            author="Author\\Name",
            genre="Xianxia; Action",
        )
        self.assertTrue(meta.startswith(";FFMETADATA1\n"))
        self.assertIn(r"title=Book \= Title\; \#1", meta)
        self.assertIn(r"artist=Author\\Name", meta)
        self.assertIn(r"genre=Xianxia\; Action", meta)
        self.assertIn("TIMEBASE=1/1000\nSTART=0\nEND=1250\ntitle=Ch 1 \\= Dawn\\; Hope \\#1", meta)
        self.assertIn("TIMEBASE=1/1000\nSTART=1250\nEND=4000\ntitle=Ch 2\\\\Path\\\nNext", meta)

    def test_list_backends_and_find_ffmpeg(self) -> None:
        info = audiobook.list_backends()
        self.assertIn("ffmpeg_available", info)
        self.assertIn("ffmpeg_path", info)
        backends = info["backends"]
        for key in ("edge", "openai", "gemini", "sapi", "silent"):
            self.assertIn(key, backends)
        self.assertIn("en-US-AndrewMultilingualNeural", backends["edge"]["voices"])
        self.assertIn("onyx", backends["openai"]["voices"])
        self.assertIn("Charon", backends["gemini"]["voices"])
        sapi_voices = backends["sapi"]["voices"]
        self.assertIsInstance(sapi_voices, list)
        self.assertGreaterEqual(len(sapi_voices), 1)
        self.assertTrue(all(isinstance(v, str) and v.strip() for v in sapi_voices))
        self.assertTrue(backends["silent"]["available"])
        if info["ffmpeg_available"]:
            self.assertIsNotNone(audiobook.find_ffmpeg())


class TestAudiobookExportPipeline(unittest.TestCase):
    """End-to-end tests using the offline `silent` backend."""

    def test_export_audiobook_both_resumable_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "dao-test"
            work_book = _write_sample_book(root, slug=slug, with_cover=True)

            buf = io.StringIO()
            with redirect_stdout(buf):
                res1 = audiobook.export_audiobook(
                    root_dir=root,
                    slug=slug,
                    backend="silent",
                    fmt="both",
                )

            self.assertEqual(res1["chapters_total"], 3)
            self.assertEqual(res1["synthesized"], 3)
            self.assertEqual(res1["cached"], 0)
            self.assertGreater(res1["total_duration_ms"], 0)

            mp3_zip = work_book / f"{slug}_mp3.zip"
            self.assertTrue(mp3_zip.is_file())
            with zipfile.ZipFile(mp3_zip, "r") as zf:
                names = zf.namelist()
            self.assertEqual(len(names), 3)
            self.assertTrue(names[0].startswith("0001 - Chapter 1 Departure"))
            self.assertTrue(names[1].startswith("0002 - Chapter 2 Undertow"))
            self.assertTrue(names[2].startswith("0003 - Chapter 3 Dawn = Light; Hope #1"))

            ffmpeg_path = audiobook.find_ffmpeg()
            ffprobe_path = audiobook.find_ffprobe()
            if ffmpeg_path:
                work_m4b = work_book / f"{slug}.m4b"
                lib_m4b = root / "library" / f"{slug}.m4b"
                self.assertTrue(work_m4b.is_file())
                self.assertTrue(lib_m4b.is_file())
                self.assertGreater(work_m4b.stat().st_size, 0)

                if ffprobe_path:
                    probe = subprocess.run(
                        [
                            ffprobe_path,
                            "-v",
                            "quiet",
                            "-print_format",
                            "json",
                            "-show_chapters",
                            "-show_streams",
                            str(work_m4b),
                        ],
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    probe_data = json.loads(probe.stdout)
                    chapters = probe_data.get("chapters") or []
                    self.assertEqual(len(chapters), 3)
                    self.assertEqual(
                        chapters[0]["tags"]["title"], "Chapter 1: Departure"
                    )
                    self.assertEqual(
                        chapters[2]["tags"]["title"], "Chapter 3: Dawn = Light; Hope #1"
                    )
                    streams = probe_data.get("streams") or []
                    video_streams = [s for s in streams if s.get("codec_type") == "video"]
                    self.assertEqual(len(video_streams), 1)
                    self.assertEqual(
                        video_streams[0].get("disposition", {}).get("attached_pic"), 1
                    )

            # Second run must hit the per-chapter SHA-256 cache.
            with redirect_stdout(io.StringIO()):
                res2 = audiobook.export_audiobook(
                    root_dir=root,
                    slug=slug,
                    backend="silent",
                    fmt="both",
                )
            self.assertEqual(res2["synthesized"], 0)
            self.assertEqual(res2["cached"], 3)

            # Forced re-synthesis must synthesize all 3 again.
            with redirect_stdout(io.StringIO()):
                res3 = audiobook.export_audiobook(
                    root_dir=root,
                    slug=slug,
                    backend="silent",
                    fmt="mp3_zip",
                    force=True,
                )
            self.assertEqual(res3["synthesized"], 3)
            self.assertEqual(res3["cached"], 0)

            status = audiobook.get_audiobook_status(root, slug)
            self.assertTrue(status["manifest_exists"])
            self.assertEqual(status["total_chapters"], 3)
            self.assertEqual(status["cached_chapters"], 3)
            self.assertTrue(status["has_mp3_zip"])
            self.assertEqual(status["has_m4b"], bool(ffmpeg_path))

    def test_chapters_slice_and_cli_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "slice-book"
            _write_sample_book(root, slug=slug, with_cover=False)

            list_buf = io.StringIO()
            with redirect_stdout(list_buf):
                rc_list = audiobook.main(["--list-backends"])
            self.assertEqual(rc_list, 0)
            listed = json.loads(list_buf.getvalue())
            self.assertIn("silent", listed["backends"])

            cli_buf = io.StringIO()
            with redirect_stdout(cli_buf):
                rc_export = audiobook.main(
                    [
                        "--root",
                        str(root),
                        "--slug",
                        slug,
                        "--backend",
                        "silent",
                        "--format",
                        "mp3_zip",
                        "--chapters",
                        "1,3",
                    ]
                )
            self.assertEqual(rc_export, 0)
            zip_path = root / "work" / slug / f"{slug}_mp3.zip"
            self.assertTrue(zip_path.is_file())
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = zf.namelist()
            self.assertEqual(len(names), 2)
            self.assertTrue(names[0].startswith("0001 - "))
            self.assertTrue(names[1].startswith("0003 - "))


if __name__ == "__main__":
    unittest.main()
