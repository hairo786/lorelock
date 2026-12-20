# LoreLock Studio v1.3

**A local-first Windows desktop app for consistent novel translation, Story Bible continuity, bilingual reading, and EPUB / audiobook publishing.**

Instead of translating one chapter at a time (where character names, titles, and power systems drift), LoreLock reads your book in **two structured passes**:

1. **Pass 1 — Story Bible:** Maps characters, aliases, cultivation or power tiers, locations, items, and chapter recaps into a locked **Story Bible** before chapter translation begins.
2. **Pass 2 — Translation, Self-Healing QA & Publishing:** Translates chapters consistently against the locked Story Bible, automatically checks and repairs missing lines, leaked source characters, or clunky idioms, and lets you read side-by-side or export to **EPUB 3**, **HTML**, and **M4B / MP3 audiobooks**.

> **Why Story Bible locking matters** *(example from Chapter 480 of a long web novel)*:
> - **Generic MTL / single-chapter AI:** *"Lin Chen sucked in a breath of cold air. As a Golden Pill master facing the Red Monarch, she couldn't help but nod his head — after all, they didn't know whether to laugh or cry."* *(drifted realm & title, swapped pronouns, literal calques)*
> - **LoreLock Studio:** *"Lin Chen drew in a sharp breath. As a Golden Core cultivator facing the Crimson King, he nodded — unsure whether to laugh or groan."* *(Story Bible locked across every chapter + localized idioms)*

![LoreLock Studio Simple Mode Home](docs/screenshots/01-simple-home.png)

---

## Download & Install (Windows — 1 Minute)

1. Download **`LoreLockStudio-v1.3.0-Windows.zip`** from the [Releases](https://github.com/hairo786/lorelock/releases) page.
2. Right-click the ZIP file → **Extract All…**
3. Open the extracted folder and double-click **`Install-LoreLock.bat`**.
   - This installs the app cleanly into `%LOCALAPPDATA%\LoreLock\App` and adds **LoreLock Studio** shortcuts to your **Desktop** and **Start Menu**.
   - Your books, translations, covers, and encrypted keys stay safely in `%LOCALAPPDATA%\LoreLock`.
4. Launch **LoreLock Studio** from your Desktop or Start Menu!

> **Windows SmartScreen note:** Because LoreLock is a free-for-personal-use, unsigned desktop app, Windows Defender SmartScreen may show *"Windows protected your PC"* on first run. Click **More info → Run anyway**. You can also verify the download integrity against the `.sha256` file included in the release:
> ```powershell
> Get-FileHash .\LoreLockStudio-v1.3.0-Windows.zip -Algorithm SHA256
> ```

---

## How It Works (3 Simple Steps)

### 1. Add Your Book
Drag and drop a manuscript you own (`.txt`, `.epub`, `.docx`, `.pdf`, `.md`, `.html`, `.zip`, or `.cbz`) or paste chapter text directly. LoreLock automatically splits chapters and detects the source language (Chinese, Japanese, Korean, or English). If your manuscript contains repeated headers, footers, or boilerplate lines across chapters, LoreLock highlights them so you can explicitly choose which ones (if any) to remove.

### 2. Preview Cost & Translate Consistently
Pick your AI provider (**Google Gemini**, **Anthropic Claude**, **DeepSeek**, **OpenRouter** *(1 key for Gemini, Claude, DeepSeek, and more)*, or a local OpenAI-compatible model), review the **Live Cost Estimate** before spending a cent, and click **Translate**. If you pause or stop midway, LoreLock resumes right where it left off without re-paying for finished chapters.

![LoreLock Translate & Cost Estimator](docs/screenshots/02-translate-workspace.png)

### 3. Read, Edit, Fix Names & Export
Read in distraction-free **Dark Ink** or **Warm Parchment** mode, toggle **Side-by-Side** to compare against the original text, edit any paragraph inline, rename any character or term across every chapter in one click, and export clean **EPUB 3**, **HTML**, or single- and multi-voice **M4B / MP3 audiobooks** (free Edge Neural, offline Piper/Kokoro/Windows SAPI, or cloud voices).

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

- **Simple Mode + Advanced Studio:** Start in beginner-friendly 3-step Simple Mode, or switch anytime to **Advanced Studio** for full Story Bible editing, batch/Flex API tiers, Quality Audit inspection, custom calque dictionaries, LAN access with RBAC login, and OPDS feeds for e-readers.
- **Prose Craft & Configurable Lookahead:** Automatic natural-cadence filler pruning (stripping repetitive Chinese qualifiers while preserving every plot beat), compound-word & **Strict / Reference** glossary handling, and configurable read-only next-chapter lookahead (`10%` default, adjustable `0%`–`25%`).
- **Interactive Reader & Prompt Inspector:** Highlight any phrase in the reader or side-by-side panes to **Lock in Bible**, **Add Calque**, or **Re-translate Paragraph** with diff preview — plus a zero-cost **Inspect Prompt** modal (`--dump-prompt` on CLI).
- **1-Key OpenRouter + Encrypted Key Vault:** Use **OpenRouter** to try Gemini, Claude, and DeepSeek with one API key, or connect providers directly. Keys are encrypted at rest using **Windows DPAPI** (`CryptProtectData`) tied to your Windows login — never stored in plain text or sent anywhere except your chosen AI provider.
- **Multi-Language Support:** Supports **Chinese**, **Japanese**, **Korean**, and **English**, with multi-language output including right-to-left (**Arabic**).
- **Self-Healing QA & Audit Guards:** Automatically detects truncated endings, leaked source characters, literal idiom calques, **Filler Density**, **adjacent-chapter duplicates**, and **stray third-language scripts**, repairing flagged paragraphs surgically.
- **Multi-Voice Audiobooks (8 TTS Backends):** Export chaptered **M4B / MP3** audiobooks using **free Microsoft Edge Neural TTS**, **offline local TTS** (**Piper**, **Kokoro**, **Windows SAPI**), or cloud/self-hosted voices (**OpenAI**, **Gemini**, **ElevenLabs**, and OpenAI-compatible servers like Fish Speech, XTTS, or Chatterbox) — with automatic **Story Bible character casting** and dialogue speaker attribution.
- **Built for Long Novels, Ongoing Series & Large Libraries (v1.3):** Desktop Windows system tray icon with one-click **Quit**, **+ Add Chapters** workflow for appending new chapters to ongoing books without re-translating finished ones, **Test API Key** check in Simple Mode, optional per-run **\$ Spending Cap**, cached large-book Reader with neighbor chapter prefetch, windowed chapter picker, HTTP gzip & ETag caching, single-pass multi-book Library scanning, and crash-safe incremental translation checkpointing.
- **100% Local Library:** Your manuscripts, Story Bibles, covers, and exports stay on your own PC with zero telemetry or external uploads.

---

## Help & User Guide

New to LoreLock or API keys? Read the step-by-step plain-English guide:

👉 **[LoreLock Studio Help Guide](docs/HELP_GUIDE.md)** — Covers installation, getting an AI API key, controlling costs, exporting to Kindle/Kobo, fixing QA warnings, backups, and troubleshooting.

---

## Privacy & Security

- **Encrypted Keys:** On Windows, API keys are encrypted at rest via **Windows DPAPI** (`CryptProtectData`) inside `%LOCALAPPDATA%\LoreLock\work\_secrets.vault.json`. Keys are never sent anywhere except directly to the AI or optional voice/TTS provider API you choose. *(When running from source on Linux/macOS, keys are saved in `work/_secrets.vault.json` with `0600` file permissions; OS-level keyring encryption is Windows DPAPI only.)*
- **Zero Telemetry or Uploads:** LoreLock never phones home, never collects analytics, and never uploads your books or Story Bibles anywhere.
- **Localhost & WebSocket Anti-Hijacking:** The built-in local server validates `Host`, `Origin`, and `Sec-Fetch-Site` headers on API mutations and WebSocket upgrades so external websites open in other browser tabs cannot interact with your local LoreLock session. See [SECURITY.md](SECURITY.md) for details.
- **Shared Server / LAN / Docker First-Time Setup:** When running on a shared LAN, Docker, or reverse-proxy server, creating the initial admin account in the browser setup form requires the **One-Time Setup Token** printed to the server console (or configured via `LORELOCK_SETUP_TOKEN`). You can also initialize the first admin directly on the server with `python -m src.cli auth init`. Always pair LAN OPDS Basic-auth with `--tls` or an HTTPS reverse proxy.

---

## Legal & Bring-Your-Own-Files (BYO) Notice

- LoreLock Studio is strictly a **Bring-Your-Own-Files (BYO)** local translation and reading tool for manuscripts you authored, legally own, hold translation rights for, or obtained under an open/public-domain license.
- **No scrapers, no DRM bypass, and no copyrighted books** are bundled with this repository.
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
   ```

5. **Build the Windows portable ZIP (`dist\LoreLockStudio-v1.3.0-Windows.zip`):**
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\build_windows.ps1 -Version "1.3.0"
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
