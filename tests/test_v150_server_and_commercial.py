"""Sprint 3 (v1.5.0) server & commercial feature tests: Demo Book, Series TM, LLM Judge, Installer/Signing."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import demo_book  # noqa: E402
import llm_judge  # noqa: E402
import series_tm  # noqa: E402
from server.app import LoreLockServer  # noqa: E402


class TestSprint3ServerAndCommercial(unittest.TestCase):
    def _seed_root(self, root: Path) -> None:
        (root / "raw" / "_inbox").mkdir(parents=True, exist_ok=True)
        (root / "work").mkdir(parents=True, exist_ok=True)
        (root / "library").mkdir(parents=True, exist_ok=True)
        (root / "catalog.json").write_text("[]\n", encoding="utf-8")
        (root / "calques.json").write_text("{}\n", encoding="utf-8")

    def test_demo_book_install_endpoint_and_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_root(root)
            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                base = f"http://127.0.0.1:{srv.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                req = urllib.request.Request(
                    f"{base}/api/demo/install",
                    data=b"{}",
                    method="POST",
                    headers={"Content-Type": "application/json", "Origin": base},
                )
                with opener.open(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 201)
                    data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["slug"], demo_book.DEMO_SLUG)
                self.assertEqual(data["chapters"], 2)

                work_demo = root / "work" / demo_book.DEMO_SLUG
                self.assertTrue((work_demo / "chapters.json").is_file())
                self.assertTrue((work_demo / "story_bible.json").is_file())
                self.assertTrue((work_demo / "translated.json").is_file())
                self.assertTrue((work_demo / "pronunciation.json").is_file())
                self.assertTrue((work_demo / "cover.png").is_file())

                # Chapter judge endpoint (offline heuristic mode)
                req_j = urllib.request.Request(
                    f"{base}/api/books/{demo_book.DEMO_SLUG}/chapters/1/judge",
                    data=json.dumps({"provider": "heuristic"}).encode("utf-8"),
                    method="POST",
                    headers={"Content-Type": "application/json", "Origin": base},
                )
                with opener.open(req_j, timeout=5) as resp_j:
                    jdata = json.loads(resp_j.read().decode("utf-8"))
                self.assertEqual(jdata["mode"], "heuristic")
                self.assertGreaterEqual(jdata["overall"], 1.0)
                self.assertLessEqual(jdata["overall"], 5.0)

    def test_series_translation_memory_lifecycle_and_http_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_root(root)
            demo_book.install_demo_book(root)

            # Create a sequel book in catalog
            (root / "work" / "sequel_book").mkdir(parents=True, exist_ok=True)
            cat = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
            cat.append({"slug": "sequel_book", "en_title": "Azure Spire II"})
            (root / "catalog.json").write_text(json.dumps(cat), encoding="utf-8")

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                base = f"http://127.0.0.1:{srv.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                def _req(method: str, path: str, body: dict | None = None) -> dict:
                    req = urllib.request.Request(
                        f"{base}{path}",
                        data=json.dumps(body).encode("utf-8") if body is not None else None,
                        method=method,
                        headers={"Content-Type": "application/json", "Origin": base},
                    )
                    with opener.open(req, timeout=5) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                created = _req(
                    "POST",
                    "/api/series",
                    {"id": "azure_universe", "name": "Azure Spire Universe", "books": [demo_book.DEMO_SLUG]},
                )
                self.assertEqual(created["series"]["id"], "azure_universe")

                synced = _req("POST", f"/api/series/azure_universe/sync/{demo_book.DEMO_SLUG}", {})
                self.assertTrue(synced["ok"])
                self.assertGreaterEqual(synced["total_characters"], 4)

                applied = _req("POST", "/api/series/azure_universe/apply/sequel_book", {})
                self.assertTrue(applied["ok"])
                self.assertGreaterEqual(applied["characters_applied"], 4)
                sequel_bible = json.loads(
                    (root / "work" / "sequel_book" / "story_bible.json").read_text(encoding="utf-8")
                )
                self.assertTrue(any(c.get("en") == "Lin Xiao" for c in sequel_bible["characters"]))

                listed = _req("GET", "/api/series")
                self.assertEqual(listed["count"], 1)

                deleted = _req("DELETE", "/api/series/azure_universe")
                self.assertEqual(deleted["deleted"], "azure_universe")

    def test_llm_judge_heuristic_flags_leaked_hanzi(self) -> None:
        res = llm_judge.judge_chapter_translation(
            "林霄拔剑。",
            "## Chapter 1\n\nLin Xiao drew his 青锋剑 and sighed. After all, it seemed he couldn't help but sigh.",
            provider="heuristic",
        )
        self.assertEqual(res["mode"], "heuristic")
        self.assertLess(res["scores"]["subtext_fidelity"], 5)
        self.assertTrue(any(s["category"] == "subtext_fidelity" for s in res["suggestions"]))

    def test_windows_installer_winget_and_signing_workflow_present(self) -> None:
        iss = (REPO_ROOT / "scripts" / "LoreLockStudio.iss").read_text(encoding="utf-8")
        self.assertIn("LoreLockStudio.exe", iss)
        self.assertIn("{localappdata}\\LoreLock\\App", iss)

        winget = (REPO_ROOT / "packaging" / "winget" / "hairo786.LoreLockStudio.yaml").read_text(
            encoding="utf-8"
        )
        self.assertIn("PackageIdentifier: hairo786.LoreLockStudio", winget)

        rel_yml = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("azure/trusted-signing-action", rel_yml)
        self.assertIn("LoreLockStudio.iss", rel_yml)

    def test_sprint3_integrated_http_endpoints_tooltips_graph_pron_exports_audio_and_bible_roundtrip(
        self,
    ) -> None:
        import io
        import zipfile
        from server import bible_api

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_root(root)
            demo_book.install_demo_book(root)
            slug = demo_book.DEMO_SLUG
            book_dir = root / "work" / slug

            # Verify bible_api full round-trip preserves v1.5.0 fields (relationships, evolution_notes, first_appearance_chapter, pronunciation)
            loaded = bible_api.get_bible(root / "work", slug)
            self.assertTrue(loaded["exists"])
            saved_res = bible_api.save_bible(root / "work", slug, loaded["bible"])
            self.assertTrue(saved_res["saved"])
            reloaded = bible_api.get_bible(root / "work", slug)["bible"]
            self.assertEqual(len(reloaded["relationships"]), 3)
            zhao = next(c for c in reloaded["characters"] if c["en"] == "Zhao Tieshan")
            self.assertEqual(zhao["first_appearance_chapter"], 2)
            self.assertEqual(zhao["pronunciation"], "Jow Tyeh-shahn")
            self.assertEqual(len(zhao["evolution_notes"]), 1)

            # Seed a tiny synthetic MP3 + timing manifest for Ch 1 to test Range streaming + Read-Along SMIL export
            audio_dir = book_dir / "audio"
            timings_dir = audio_dir / "timings"
            timings_dir.mkdir(parents=True, exist_ok=True)
            fake_mp3 = b"ID3" + (b"\x00" * 128) + b"\xff\xfb\x90\x00" + (b"\x55" * 1024)
            (audio_dir / "ch_0001.mp3").write_bytes(fake_mp3)
            (timings_dir / "ch_0001.json").write_text(
                json.dumps(
                    {
                        "chapter_index": 1,
                        "duration_sec": 12.0,
                        "sentences": [
                            {"id": "s1", "paragraph_id": "p1", "text": "Sentence 1.", "start_sec": 0.0, "end_sec": 6.0},
                            {"id": "s2", "paragraph_id": "p1", "text": "Sentence 2.", "start_sec": 6.0, "end_sec": 12.0},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            with LoreLockServer(root_dir=root, host="127.0.0.1", port=0) as srv:
                base = f"http://127.0.0.1:{srv.port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                def _json(method: str, path: str, body: dict | None = None) -> dict:
                    req = urllib.request.Request(
                        f"{base}{path}",
                        data=json.dumps(body).encode("utf-8") if body is not None else None,
                        method=method,
                        headers={"Content-Type": "application/json", "Origin": base},
                    )
                    with opener.open(req, timeout=10) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                # 1. Spoiler-safe Story Bible tooltips: Ch 1 must hide Zhao Tieshan (Ch 2) & Sword-Testing Terrace (Ch 2)
                tt1 = _json("GET", f"/api/books/{slug}/bible/glossary-tooltips?chapter=1")
                terms1 = {t["term"] for t in tt1["terms"]}
                self.assertIn("Lin Xiao", terms1)
                self.assertNotIn("Zhao Tieshan", terms1)
                self.assertNotIn("Sword-Testing Terrace", terms1)

                tt2 = _json("GET", f"/api/books/{slug}/bible/glossary-tooltips?chapter=2")
                terms2 = {t["term"] for t in tt2["terms"]}
                self.assertIn("Zhao Tieshan", terms2)
                self.assertIn("Sword-Testing Terrace", terms2)

                # 2. Relationship graph
                graph = _json("GET", f"/api/books/{slug}/bible/graph")
                self.assertGreaterEqual(len(graph["nodes"]), 4)
                self.assertGreaterEqual(len(graph["edges"]), 3)
                self.assertGreaterEqual(len(graph["timeline"]), 2)

                # 3. Pronunciation CRUD + auto-seed
                pron_get = _json("GET", f"/api/books/{slug}/pronunciation")
                self.assertGreaterEqual(len(pron_get["entries"]), 5)
                pron_put = _json(
                    "PUT",
                    f"/api/books/{slug}/pronunciation",
                    {"entries": [{"term": "Lin Xiao", "phonetic": "Lin Sh-yow", "enabled": True}]},
                )
                self.assertTrue(pron_put["saved"])
                pron_seed = _json("POST", f"/api/books/{slug}/pronunciation/seed", {})
                self.assertTrue(pron_seed["seeded"])
                self.assertTrue(any(e["term"] == "Lin Xiao" for e in pron_seed["entries"]))

                # 4. Anki TSV export
                with opener.open(f"{base}/api/books/{slug}/export/anki", timeout=10) as resp_anki:
                    self.assertEqual(resp_anki.status, 200)
                    tsv = resp_anki.read().decode("utf-8")
                self.assertIn("#separator:tab", tsv)
                self.assertIn("Lin Xiao", tsv)

                # 5. Bilingual EPUB 3 export
                with opener.open(
                    f"{base}/api/books/{slug}/export/bilingual-epub?mode=interleaved&ruby=1&tooltips=1",
                    timeout=10,
                ) as resp_bi:
                    self.assertEqual(resp_bi.status, 200)
                    bi_bytes = resp_bi.read()
                with zipfile.ZipFile(io.BytesIO(bi_bytes), "r") as zf:
                    self.assertEqual(zf.namelist()[0], "mimetype")
                    self.assertIn("OEBPS/content.opf", zf.namelist())

                # 6. Read-Along SMIL EPUB 3 export
                with opener.open(
                    f"{base}/api/books/{slug}/export/read-along-epub", timeout=10
                ) as resp_ra:
                    self.assertEqual(resp_ra.status, 200)
                    ra_bytes = resp_ra.read()
                with zipfile.ZipFile(io.BytesIO(ra_bytes), "r") as zf:
                    names = zf.namelist()
                    self.assertEqual(names[0], "mimetype")
                    self.assertTrue(any(n.endswith(".smil") for n in names))
                    self.assertTrue(any(n.endswith(".mp3") for n in names))

                # 7. Chapter audio Range streaming (206 Partial Content) & timings
                req_rng = urllib.request.Request(
                    f"{base}/api/books/{slug}/audio/chapter/1",
                    headers={"Range": "bytes=0-15"},
                )
                with opener.open(req_rng, timeout=5) as resp_rng:
                    self.assertEqual(resp_rng.status, 206)
                    self.assertEqual(len(resp_rng.read()), 16)
                    self.assertTrue(resp_rng.headers.get("Content-Range", "").startswith("bytes 0-15/"))

                t1 = _json("GET", f"/api/books/{slug}/audio/chapter/1/timings")
                self.assertTrue(t1["has_audio"])
                self.assertEqual(len(t1["sentences"]), 2)
                t2 = _json("GET", f"/api/books/{slug}/audio/chapter/2/timings")
                self.assertFalse(t2["has_audio"])
                self.assertEqual(t2["sentences"], [])

                # 8. Service Worker endpoint serves JS with Service-Worker-Allowed: /
                with opener.open(f"{base}/sw.js", timeout=5) as resp_sw:
                    self.assertEqual(resp_sw.status, 200)
                    self.assertEqual(resp_sw.headers.get("Service-Worker-Allowed"), "/")
                    sw_src = resp_sw.read().decode("utf-8")
                self.assertIn("lorelock", sw_src.lower())


if __name__ == "__main__":
    unittest.main()
