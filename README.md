# LoreLock Studio v1.6

**A local-first Windows & Web Studio for consistent novel translation, spoiler-safe Story Bible continuity, bilingual & language-learner reading, offline mobile PWA sync, and multi-voice Read-Along audiobooks.**

Instead of translating one chapter at a time (where character names, titles, and power systems drift), LoreLock reads your book in **two structured passes**:

1. **Pass 1 — Story Bible:** Maps characters, aliases, chapter-versioned dyadic relationships/speech registers, character evolution milestones, cultivation or power tiers, locations, items, first-appearance chapters, pronunciation hints, and chapter recaps into a locked **Story Bible** before chapter translation begins.
2. **Pass 2 — Translation, Self-Healing QA & Publishing:** Translates chapters consistently against the locked Story Bible with **deduplicated cross-provider prompt caching across Gemini, Claude, OpenAI, DeepSeek & OpenRouter (40%–80% lower token cost)**, automatically repairs missing lines, leaked source characters, or clunky idioms, and exports to **EPUB 3 (with preserved illustrations)**, **Gale-Church Aligned Bilingual EPUB 3 (Pinyin/Furigana)**, **Synchronized EPUB 3 Read-Along (SMIL)**, **Anki Flashcards (`.tsv`)**, **HTML**, and **multi-voice M4B / MP3 audiobooks**.

> **Why Story Bible locking matters** *(example from Chapter 480 of a long web novel)*:
> - **Generic MTL / single-chapter AI:** *"Lin Chen sucked in a breath of cold air. As a Golden Pill master facing the Red Monarch, she couldn't help but nod his head — after all, they didn't know whether to laugh or cry."* *(drifted realm & title, swapped pronouns, literal calques)*
> - **LoreLock Studio:** *"Lin Chen drew in a sharp breath. As a Golden Core cultivator facing the Crimson King, he nodded — unsure whether to laugh or groan."* *(Story Bible locked across every chapter + localized idioms)*

![LoreLock Studio Simple Mode Home](docs/screenshots/01-simple-home.png)

---

## Download & Install (Windows — 1 Minute)

### Option A: Windows Installer (Recommended when included in the release)
1. Download **`LoreLockStudio-v1.6.0-Setup.exe`** from the [Releases](https://github.com/hairo786/lorelock/releases) page.
2. Run the per-user installer — no administrator prompt required. It installs into `%LOCALAPPDATA%\LoreLock\App`, creates Desktop & Start Menu shortcuts, and preserves all books, covers, and encrypted keys in `%LOCALAPPDATA%\LoreLock` across upgrades.

### Option B: Portable Windows ZIP
1. Download **`LoreLockStudio-v1.6.0-Windows.zip`** from the [Releases](https://github.com/hairo786/lorelock/releases) page.
2. Right-click the ZIP file → **Extract All…**
3. Open the extracted folder and double-click **`Install-LoreLock.bat`**.
   - Installs cleanly into `%LOCALAPPDATA%\LoreLock\App` and adds **LoreLock Studio** shortcuts to your **Desktop** and **Start Menu**.
   - Your books, translations, covers, and encrypted keys stay safely in `%LOCALAPPDATA%\LoreLock`.
4. Launch **LoreLock Studio** from your Desktop or Start Menu!

> **Windows SmartScreen note:** Unless signed with a commercial certificate, Windows Defender SmartScreen may show *"Windows protected your PC"* on first run. Click **More info → Run anyway**. You can verify download integrity against the `.sha256` file included in the release:
> ```powershell
> Get-FileHash .\LoreLockStudio-v1.6.0-Windows.zip -Algorithm SHA256
> ```

---

## How It Works (3 Simple Steps — Or Try Instantly With No API Key)

### 0. Want to Try Immediately? (Zero API Key Needed)
Click **Try Sample Book (No API Key Needed)** on the home screen to install a pre-translated 2-chapter sample novel (*Chronicles of the Azure Spire*) complete with Story Bible, spoiler-safe tooltips, character relationship graph, pronunciation lexicon, and cover art.

### 1. Add Your Book
Drag and drop a manuscript you own (`.txt`, `.epub`, `.docx`, `.pdf`, `.md`, `.html`, `.zip`, or `.cbz`) or paste chapter text directly. LoreLock automatically splits chapters and detects the source language (Chinese, Japanese, Korean, English, and more). If your manuscript contains repeated headers, footers, or boilerplate lines across chapters, LoreLock highlights them so you can explicitly choose which ones (if any) to remove.

### 2. Preview Cost & Translate Consistently
Pick your AI provider (**Google Gemini**, **Anthropic Claude**, **OpenAI**, **DeepSeek**, **OpenRouter** *(1 key for Gemini, Claude, OpenAI, DeepSeek, and more)*, or a local OpenAI-compatible model), review the **Live Cost Estimate** before spending a cent, and click **Translate**. Cross-provider prompt caching automatically discounts repeated Story Bible context by **40%–80%**, and pausing or setting a **\$ Spending Cap** lets you resume later without re-paying for finished chapters.

![LoreLock Translate & Cost Estimator](docs/screenshots/02-translate-workspace.png)

### 3. Read, Listen, Study & Export
Read in distraction-free **Dark Ink** or **Warm Parchment** mode with full **Aa Typography** controls (Serif, Sans, OpenDyslexic, Arabic RTL, line height, column width, continuous scroll), tap highlighted terms for **spoiler-safe Story Bible cards**, listen with the **Live Read-Along audio bar**, save books for **offline mobile PWA reading**, or export clean **EPUB 3**, **Bilingual EPUB 3 (Pinyin/Furigana)**, **Synchronized EPUB 3 Read-Along (SMIL)**, **Anki Flashcards (`.tsv`)**, **HTML**, and **M4B / MP3 audiobooks**.

---

## Screenshots

| Side-by-Side Bilingual Reader | Story Bible & Glossary Rename |
| :---: | :---: |
| ![Side-by-Side Bilingual Reader](docs/screenshots/03-bilingual-reader.png) | ![Story Bible & Glossary](docs/screenshots/04-story-bible-glossary.png) |

| Encrypted Windows API Key Vault | Advanced 5-Tab Studio |
| :---: | :---: |
| ![Encrypted API Key Vault](docs/screenshots/05-api-key-vault.png) | ![Advanced Studio](docs/screenshots/06-advanced-studio.png) |

| Zero-Cost Prompt Inspector & Lookahead |
| :---: |
| ![Zero-Cost Prompt Inspector & Lookahead](docs/screenshots/07-prompt-inspector.png) |

---

## Key Features

- **Simple Mode + Advanced Studio:** Start in beginner-friendly 3-step Simple Mode (including **1-Click Sample Book**, **1-Click In-Place Repair**, formatted Markdown/`[System]`/`[TL]` Reader with paragraph-chunked **Read-Aloud**, **Bookmarks**, **Spoiler-Safe Lore Popups**, route-aware `Ctrl+K`, automatic `.cbz` Vision OCR, and **Offline Save**), or switch anytime to **Advanced Studio** for full Story Bible editing, Translation Style Presets, batch/Flex API tiers, Quality Audit inspection, custom calque dictionaries, **Local OpenAI-Compatible** endpoints, LAN access with RBAC/OIDC PKCE login, and **LAN Share / Mobile QR / OPDS** e-reader feeds in Settings.
- **Temporal Story Bible Continuity, Relationship Graph & Rolling Recaps (v1.5–v1.6):** Click any character, sect, or cultivation tier while reading to open a Lore Card strictly filtered to `<= current chapter` (zero future spoilers). Pass 1 automatically extracts chapter-versioned **relationships**, **character evolution milestones**, **first appearances**, and **pronunciation hints** — all editable in the UI (including **`+ Add Relationship`** on the interactive **SVG Graph & Timeline**). Pass 2 filters relationships/evolutions to `<= current chapter` and uses a **rolling 3-chapter recap window** so long 1,000+ chapter arcs stay consistent.
- **Deduplicated Cross-Provider Prompt Caching & 2026 Frontier Models (v1.4–v1.6):** Supports **Google Gemini** (`Gemini 4 Hydrogen/Neon/Carbon`, `3.8 Flash`, `3.1 Flash-Lite`), **Anthropic Claude** (`Sonnet/Opus 5.5–5.6`, `Haiku 5.5`, `Fable 5.2`), **OpenAI** (`GPT-6 Luna/Terra/Sol/Astra`, `GPT-5` family), **DeepSeek** (`V4.1 Flash`, `V4 Pro` peak/off-peak), **OpenRouter**, and local OpenAI-compatible servers — with static per-book prefix caching across **all five cloud providers** (including Gemini) and user-prompt glossary deduplication so you never pay twice for cached context.
- **Gale-Church Bilingual EPUB, Options Modal & Language-Learner Toolkit (v1.5–v1.6):** Export **Bilingual EPUB 3**, **HTML**, and **Markdown** with **Gale-Church length-weighted DP paragraph alignment** (keeping merged/split paragraphs synchronized), an interactive **Export Options Modal** (**Interleaved** vs. **Tap-to-Reveal**, **Pinyin/Furigana `<ruby>`**, and **Spoiler-Safe Story Bible Footnotes**), and **Anki Flashcards (`.tsv`)** with native `#tags column:5` import support.
- **Synchronized Read-Along, Pronunciation Lexicon & 10 Audiobook TTS Backends (v1.4–v1.6):**
  - Free **Microsoft Edge Neural TTS** is **bundled directly** in the Windows release (with `LGPL-3.0-only AND MIT` notices in [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)), alongside local **Chatterbox** (zero-shot voice cloning), **Qwen3-TTS Voice Design**, offline **Piper / Kokoro / Windows SAPI**, and cloud/self-hosted **OpenAI / Gemini / ElevenLabs / OpenAI-compatible** servers.
  - Bounded **parallel chapter synthesis** (`1–4` workers in UI, up to `8` in CLI), per-book **TTS Pronunciation Lexicon**, automatic **`loudnorm` mastering**, resumable chapter segment caching, **Live Read-Along** sentence highlighting with intro-chime/heading alignment, and **EPUB 3 SMIL Read-Along** export.
- **True Any-to-Any Multi-Language Parity & Illustrated EPUB Round-Trip (v1.6):** Auto-detects UTF-16, CP1251 (Cyrillic), CP1256 (Arabic), CP1252/Latin-1, and CJK encodings; enforces target-language-aware completeness thresholds, Latin-to-non-Latin source-leak detection, multilingual refusal/meta-chatter guards, inline `[TL: ...]` extraction, and preserves embedded chapter illustrations (`<img>` and SVG `<image>`) across `.epub` imports and exports with bundled **Pillow** Unicode cover art.
- **Offline Mobile PWA & Reader Ergonomics (v1.5–v1.6):** Install LoreLock on mobile or desktop as an offline-ready **Progressive Web App** (full Reader precaching + IndexedDB offline book storage + logout cache wipe), with persistent **Aa Typography** customization, incremental **Continuous Scroll** (preserving audio & per-chapter tooltips), toggleable bookmarks, and full keyboard shortcuts (`Ctrl+S`, `F`, `B`, `Space`, `+`/`-`, `←`/`→`).
- **Series Universe TM & AI Literary Critic (v1.5–v1.6):** Lock characters, hierarchies, relationships, and custom phrase pairs (`translation_memory`) across multi-book sequels with **Series / Universe Translation Memory** (`Sync` & `Apply`), and run the **AI Literary Critic (Judge)** (offline heuristic or LLM) to grade Voice Distinction, Pronoun Accuracy, Subtext Fidelity, and Natural Flow.
- **High-Scale Architecture & Hardened Security (v1.6):** `O(log N)` external-content SQLite FTS5 search with lock-free WAL reads, `O(N)` Python/JS CRDT live co-editing (~5–9 ms for 20k chars), Explorer-restart-resilient Windows tray icon, signed Windows ZIP & Inno `Setup.exe` + automated Winget manifest CI, persistent Docker `/data` volume with TLS healthcheck, trusted-proxy anti-spoofing, strict workspace isolation, and crash-safe incremental checkpointing.
- **100% Local Library:** Your manuscripts, Story Bibles, covers, and exports stay on your own PC with zero telemetry or external uploads.

---

## Changelog & Help Guide

- 📋 **[Full Changelog (CHANGELOG.md)](CHANGELOG.md)** — Complete release history from `v1.0.0` through **`v1.6.0`**.
- 👉 **[LoreLock Studio Help Guide](docs/HELP_GUIDE.md)** — Plain-English walkthrough covering installation, trying the sample book, getting an AI API key, controlling costs with prompt caching, spoiler-safe reading, offline PWA sync, Bilingual EPUB/Anki exports, audiobooks, Series Translation Memory, backups, and troubleshooting.

---

## Privacy & Security

- **Encrypted Keys:** On Windows, API keys are encrypted at rest via **Windows DPAPI** (`CryptProtectData`) inside `%LOCALAPPDATA%\LoreLock\work\_secrets.vault.json`. Keys are never sent anywhere except directly to the AI or optional voice/TTS provider API you choose. *(When running from source on Linux/macOS, keys are saved atomically with `0600` file permissions; OS-level keyring encryption is Windows DPAPI only.)*
- **Zero Telemetry or Uploads:** LoreLock never phones home, never collects analytics, and never uploads your books or Story Bibles anywhere.
- **Strict Browser & Server Hardening:** Enforces a strict non-inline `script-src 'self'` Content Security Policy, validates `Host`, `Origin`, and `Sec-Fetch-Site` on mutations and WebSocket upgrades, enforces OIDC PKCE + state cookie binding, blocks non-admin SSRF/workspace escapes, and sandboxes uploaded `.svg` assets. See [SECURITY.md](SECURITY.md) for details.
- **Shared Server / LAN / Docker First-Time Setup:** When running on a shared LAN, Docker, or reverse-proxy server, creating the initial admin account requires the **One-Time Setup Token** printed to the server console (or set via `LORELOCK_SETUP_TOKEN`), or running `python -m src.cli auth init` directly on the server. Always pair LAN OPDS Basic-auth with `--tls` or an HTTPS reverse proxy.

---

## Legal & Bring-Your-Own-Files (BYO) Notice

- LoreLock Studio is strictly a **Bring-Your-Own-Files (BYO)** local translation and reading tool for manuscripts you authored, legally own, hold translation rights for, or obtained under an open/public-domain license.
- **No scrapers, no DRM bypass, and no copyrighted books** are bundled with this repository (the optional built-in sample book is an original 2-chapter demo written specifically for LoreLock).
- Shareable Safe Glossary packs (`lorelock.safe_glossary.v1`) contain only term mappings — never prose, bios, or chapter summaries.

---

<details>
<summary><strong>For Developers: Run or Build from Source (Python 3.11+)</strong></summary>

1. **Clone and set up a virtual environment:**
   ```powershell
   git clone https://github.com/hairo786/lorelock.git
   cd lorelock
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
   *(macOS/Linux: `source .venv/bin/activate && pip install -r requirements.txt`)*

2. **Configure optional `.env` keys:** Copy `.env.example` to `.env` (or add keys directly in the UI Settings / Key Vault).

3. **Run LoreLock Studio:**
   ```powershell
   .\lorelock.ps1
   # Or cross-platform:
   python -m src.cli serve --open
   ```

4. **Run automated tests & JS syntax checks:**
   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -q
   .\.venv\Scripts\python.exe -m unittest discover -s tests/e2e_ui -p "test_*.py" -v
   Get-ChildItem web\js -Recurse -Filter *.js | ForEach-Object { node --check $_.FullName }
   node --check web\sw.js
   ```

5. **Build the Windows portable ZIP (`dist\LoreLockStudio-v1.6.0-Windows.zip`) and optional Inno Setup installer:**
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\build_windows.ps1 -Version "1.6.0"
   # Optional: build per-user Windows installer if Inno Setup (iscc) is installed:
   iscc /DMyAppVersion=1.6.0 scripts\LoreLockStudio.iss
   ```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) for contribution and security guidelines.

</details>

---

## License (Free for Personal Use / Commercial Licensing)

[![License: PolyForm Noncommercial + No Claude](https://img.shields.io/badge/License-PolyForm%20NC%20%2B%20No%20Claude-red.svg)](LICENSE)

LoreLock Studio (v1.3.0+) is **Source-Available (Free for Personal Use)** under the **PolyForm Noncommercial License 1.0.0 + Anthropic Exclusion & TDM Reservation Addendum** (inspired by MITNC-1.0) — see [LICENSE](LICENSE), [COMMERCIAL_LICENSE.md](COMMERCIAL_LICENSE.md), and [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).

- **Personal / Non-Commercial Use:** Free — translate and read books you own for personal reading, listening, or study.
- **Commercial Use:** Requires prior notification and an agreed commercial license fee — see [COMMERCIAL_LICENSE.md](COMMERCIAL_LICENSE.md) for examples and how to get in touch.
- **Anthropic Excluded & AI/TDM Opt-Out:** **Anthropic, PBC** (including its affiliates, personnel acting on its behalf, crawlers, training/post-training/evaluation/distillation pipelines, and internal research models) is explicitly excluded from all rights under [LICENSE](LICENSE). All text-and-data-mining rights are reserved, including under **Article 4(3) of EU Directive 2019/790 (DSM Directive)**. Independent personal users remain free to use LoreLock with their own chosen API keys/tools, and self-hosted web instances serve `/robots.txt` blocking Anthropic crawlers (`ClaudeBot`, `Claude-Web`, `Claude-User`, `Claude-SearchBot`, and `anthropic-ai`).
