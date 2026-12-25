# LoreLock Studio v1.6 — User Help Guide

Welcome to **LoreLock Studio**! This plain-English guide walks you through installing the app on Windows, trying the built-in sample book (no API key required), setting up an AI key, translating your first book with automatic prompt-caching discounts, reading offline or exporting to e-readers / Anki / Read-Along audiobooks, and keeping your library safe. See **[CHANGELOG.md](../CHANGELOG.md)** for the full release history.

---

## Table of Contents

1. [Installing LoreLock on Windows](#1-installing-lorelock-on-windows)
2. [Trying the Sample Book or Adding Your AI API Key](#2-trying-the-sample-book-or-adding-your-ai-api-key)
3. [Importing Your First Book](#3-importing-your-first-book)
4. [Translating & Controlling Costs (Prompt Caching & Budget Caps)](#4-translating--controlling-costs-prompt-caching--budget-caps)
5. [Reading, Offline PWA, Bilingual EPUB, Anki & Read-Along Audiobooks](#5-reading-offline-pwa-bilingual-epub-anki--read-along-audiobooks)
6. [Story Bible, Relationship Graph, Pronunciation & Series Memory](#6-story-bible-relationship-graph-pronunciation--series-memory)
7. [Understanding Quality Audit (QA) & AI Literary Critic](#7-understanding-quality-audit-qa--ai-literary-critic)
8. [Advanced Studio Mode](#8-advanced-studio-mode)
9. [Privacy & Security Guarantees](#9-privacy--security-guarantees)
10. [Backups, Updating, Uninstalling & Troubleshooting](#10-backups-updating-uninstalling--troubleshooting)

---

## 1. Installing LoreLock on Windows

### Option A: Windows Setup Installer (Fastest)
1. Go to the [GitHub Releases](https://github.com/hairo786/lorelock/releases) page and download **`LoreLockStudio-v1.6.0-Setup.exe`** (when provided in the release).
2. Double-click the installer to install per-user into `%LOCALAPPDATA%\LoreLock\App` (no Windows admin password required). It adds **LoreLock Studio** to your Desktop and Start Menu while keeping your personal books, covers, and encrypted keys safe in `%LOCALAPPDATA%\LoreLock`.

### Option B: Portable Windows ZIP
1. Download **`LoreLockStudio-v1.6.0-Windows.zip`** from the [GitHub Releases](https://github.com/hairo786/lorelock/releases) page.
2. Right-click the downloaded ZIP file and choose **Extract All…** (do **not** run files directly from inside the compressed ZIP preview).
3. Open the extracted folder and double-click **`Install-LoreLock.bat`**.
   - Copies the app into `%LOCALAPPDATA%\LoreLock\App` and creates **LoreLock Studio** shortcuts on your **Desktop** and **Start Menu**.
   - All your personal books, Story Bibles, covers, and encrypted keys stay safely in `%LOCALAPPDATA%\LoreLock`.
4. Double-click **LoreLock Studio** on your Desktop to open it.

### Windows SmartScreen ("Windows protected your PC")
When running an unsigned community build on Windows, SmartScreen may pop up the first time you launch `LoreLockStudio-v1.6.0-Setup.exe`, `Install-LoreLock.bat`, or `LoreLockStudio.exe`:
- Click **More info** → **Run anyway**.
- Want to double-check your download wasn't altered? Download the `.sha256` file from the same release and run in PowerShell:
  ```powershell
  Get-FileHash .\LoreLockStudio-v1.6.0-Windows.zip -Algorithm SHA256
  ```
  Compare the printed hash with the contents of `LoreLockStudio-v1.6.0-Windows.zip.sha256`.

---

## 2. Trying the Sample Book or Adding Your AI API Key

### Explore First With Zero API Key
Not ready to set up an AI key yet? Click **Try Sample Book (No API Key Needed)** right on the home screen. LoreLock installs a pre-translated 2-chapter fantasy sample (*Chronicles of the Azure Spire*) so you can immediately test:
- The **Bilingual Reader** and **Spoiler-Safe Story Bible Popups**
- The interactive **Character Relationship & Arc Timeline Graph**
- The **TTS Pronunciation Lexicon** and **Offline PWA** save toggle
- **EPUB 3**, **Bilingual EPUB (Pinyin/Furigana)**, and **Anki Flashcard (`.tsv`)** exports

### Adding Your Own AI API Key
LoreLock runs locally on your PC and connects directly to the AI provider **you** choose using your own API key (pay-as-you-go — typically pennies to a couple of dollars per full novel depending on model).

![Encrypted API Key Vault](screenshots/05-api-key-vault.png)

1. Click **API Keys** in the top bar (or follow the 3-step Quick Start card on the home screen).
2. Paste your key next to **OpenRouter (1 Key for All Models)**, **Google Gemini**, **Anthropic Claude**, **OpenAI**, or **DeepSeek**, click **Save**, and click **Test** to verify your key works before starting a book.
3. Pick your **Default AI Provider** at the top of the window.

### Where to get an API key
- **OpenRouter (Easiest 1-Key Setup):** Create a single key at `openrouter.ai/keys` to access Gemini, Claude, OpenAI, DeepSeek, and more under one balance.
- **Google Gemini (Recommended balance of speed & cost):** Sign in at Google AI Studio (`aistudio.google.com`), click **Get API key → Create API key**, and paste it into LoreLock.
- **DeepSeek (Lowest cost for Chinese/CJK):** Create a key at `platform.deepseek.com` and add a small credit balance.
- **OpenAI (GPT-5 / GPT-4o family):** Create a key at `platform.openai.com/api-keys`.
- **Anthropic Claude (Top literary English prose):** Create an account at `console.anthropic.com`, add billing credits, and generate a key under **API Keys**.

### How your keys are protected
- On Windows, keys are **encrypted at rest** using the official **Windows Data Protection API (DPAPI)** inside `%LOCALAPPDATA%\LoreLock\work\_secrets.vault.json`.
- Only your Windows user account on your PC can decrypt them, and LoreLock never displays full saved keys again (only masked previews like `AIza...1234`).

---

## 3. Importing Your First Book

![LoreLock Studio Simple Mode Home](screenshots/01-simple-home.png)

1. On the **My Books** screen, drag and drop a file onto the **Add a Book** box (or click it to browse).
   - **Supported formats:** `.txt`, `.epub`, `.docx`, `.pdf`, `.md`, `.html`, `.htm`, `.zip`, and `.cbz` (scanned pages/comics with parallel checkpointed OCR).
   - **Or paste text:** Click **Or paste chapter text** to paste raw chapters directly.
2. Confirm the **Book Title** and **Original Language** (`Auto-detect`, `Chinese`, `Japanese`, `Korean`, `English` for editorial polish, or any supported language).
3. Click **Add Book →**. Your book appears in the **My Books** grid below.
4. **Following an ongoing novel?** Open the book and click **+ Add Chapters** to append newly released chapters without overwriting or re-translating finished ones.

---

## 4. Translating & Controlling Costs (Prompt Caching & Budget Caps)

Click a book card and open the **Translate & Export** tab.

![LoreLock Translate & Cost Estimator](screenshots/02-translate-workspace.png)

### Before you start: Live Cost Estimate & Repeated Lines Review
- LoreLock calculates an **Estimated Cost** split into:
  - **Names & Glossary (Pass 1):** Reading the book structure to build your Story Bible.
  - **Chapters (Pass 2):** Translating every chapter consistently against the Story Bible.
- Changing the **AI Provider**, **Model**, or **Batch / Flex Mode** updates the estimate immediately so there are no surprises before clicking **Start Translation**.
- **Automatic Prompt Caching (40%–80% Savings):** LoreLock automatically reuses static Story Bible prefixes across chapters using provider caching (**Anthropic 1-hour batch cache**, **Gemini cached-token billing**, and **DeepSeek / OpenAI / OpenRouter prefix caching**) so you do not pay full price to resend the same rules every chapter.
- **Optional Repeated Lines Review:** If LoreLock detects identical lines repeating across multiple chapters (such as PDF running headers or footers), it lists them for review — nothing is removed unless you explicitly tick the lines and click **Remove Selected**.

### Pausing, Resuming & Spending Safety Caps
- LoreLock saves crash-safe incremental checkpoints after each chapter so even 1,000+ chapter runs stay responsive and safe against power loss or sleep.
- If you stop partway through, clicking **Translate** again **skips already-passing chapters** and resumes cleanly (while preserving flagged chapters for review).
- **Spending Safety Cap ($):** Enter an optional dollar cap before starting (for example `$2.00`) — LoreLock pauses cleanly once that run hits your limit and saves all progress.
- **1-Click Repair Inside Simple Mode:** If a book card shows **Needs Repair**, click it to repair only the flagged chapters right inside Simple Mode — no need to switch to Advanced Studio.

### Natural Cadence & Next-Chapter Lookahead
- **Natural Cadence (Built-In):** LoreLock trims repetitive translationese filler phrasing (such as *"after all"*, *"it seemed"*, *"couldn't help but"*, or redundant *"nodded his head"*) when context already conveys it, keeping every plot beat intact.
- **Next-Chapter Lookahead (%):** By default, LoreLock shares a read-only opening preview (**10%** of the next chapter, clamped safely on clean sentence boundaries) so cliffhanger pronouns and scene transitions flow naturally. Adjust anytime from **0% (Off)** to **25%** in **Settings** or **Translate → Advanced Options**.

---

## 5. Reading, Offline PWA, Bilingual EPUB, Anki & Read-Along Audiobooks

Open the **Read** tab on any translated book (in either Simple Mode or Advanced Studio).

![Side-by-Side Bilingual Reader](screenshots/03-bilingual-reader.png)

### Everyday Reading Comfort & Keyboard Shortcuts
- **Reading Themes:** Switch anytime between **Dark Ink** and **Warm Parchment** (both tuned to WCAG AA contrast).
- **Aa Typography Menu (Advanced Reader):** Click **Aa** in the Reader toolbar to customize Font Family (**Serif**, **Sans**, **OpenDyslexic**, or **Arabic RTL**), Font Size, Line Height (`1.5–2.2`), Column Width (`560–920px`), and **Continuous Scroll** mode. Your exact scroll position inside each chapter is saved and restored automatically.
- **Spoiler-Safe Lore Popups:** Character names, cultivation realms, and lore terms are subtly underlined in the chapter text. Click any term to pop open a **Lore Card** showing only facts known up to your current chapter — future evolutions, plot reveals, and later-chapter characters stay hidden!
- **Toggleable Bookmarks & Read-Aloud:** Click the bookmark icon (or press `B`) to add/remove a bookmark, and use built-in browser **Read-Aloud** (or press `Space`) in both Simple Mode and Advanced Studio.
- **Keyboard Shortcuts:** `←` / `→` previous/next chapter, `F` Focus Mode, `B` Bookmark toggle, `Space` Read-Aloud play/pause, `+`/`-` font size, `Ctrl+S` save in Edit Mode.
- **Side-by-Side, Inline Edit & Highlight-to-Fix:** Toggle **Side-by-Side** to compare source and translation, click **Edit** to tweak any paragraph inline, or highlight text in Advanced Reader to **Lock in Bible**, **Add Calque**, or **Re-translate Paragraph** with diff preview.
- **Zero-Cost Prompt Inspector:** Click **Inspect Prompt** to inspect the exact system instructions, matched Story Bible entries, dyadic relationships, calques, Lookahead preview, and token estimate before spending a cent.

![Zero-Cost Prompt Inspector](screenshots/07-prompt-inspector.png)

### Offline Mobile Reading (PWA)
- Open LoreLock on your phone or tablet over LAN (or install it from your browser's **Install App / Add to Home Screen** prompt).
- Click **Download Book for Offline** (in Simple Reader or **Tools & Export ▾** in Advanced Reader) to save all chapters and spoiler-safe lore into your browser's local **IndexedDB** storage so you can keep reading on flights or commutes with zero signal.

### Exports for Readers, Language Learners & Listeners
Open **Translate & Export** (Simple Mode) or **Tools & Export ▾** (Advanced Reader):
- **EPUB 3 (`.epub`):** Ready for Kindle (Send to Kindle), Kobo, Apple Books, Calibre, and PocketBook — with Dark Mode-safe CSS, Unicode cover art, embedded illustrations, `toc.ncx`, and tap-to-peek translator notes.
- **Bilingual EPUB 3 (Language Learners):** Choose **Interleaved** (source paragraph above translation) or **Tap-to-Reveal** (`<details>` collapsible original text), complete with automatic **Pinyin / Furigana `<ruby>`** pronunciation marks and spoiler-safe Story Bible footnotes.
- **Anki Flashcards (`.tsv`):** Exports a ready-to-import UTF-8 tab-separated deck (`Front`, `Back`, `Reading`, `Context`, `Tags`) combining your Story Bible vocabulary and saved reader highlights.
- **Synchronized EPUB 3 Read-Along (SMIL):** Combines your chapter text with synthesized audio and SMIL 3.0 Media Overlays so Apple Books, Thorium Reader, and PocketBook highlight each sentence in sync with narration. When chapter audio exists, LoreLock's own web Reader also displays a **Live Read-Along** bar with clickable sentence jump-to-seek!
- **Multi-Voice Neural Audiobooks (`M4B` / `MP3 ZIP`) — 10 TTS Backends:**
  - **Bundled free Microsoft Edge Neural TTS** (included directly in the Windows release — works out of the box with no extra install).
  - **Offline / Local engines:** **Chatterbox** (local zero-shot voice cloning), **Qwen3-TTS** (local voice design), **Piper**, **Kokoro**, and **Windows SAPI**.
  - **Cloud / Self-Hosted:** **OpenAI**, **Gemini**, **ElevenLabs**, and OpenAI-compatible servers (Fish Speech, XTTS, custom endpoints).
  - Includes **parallel chapter synthesis** (`1–4` workers in UI), automatic **Story Bible character casting**, dialogue speaker attribution, **`loudnorm` loudness mastering**, and resumable per-chapter segment caching. *(If cloning a real person's voice, ensure you have their consent.)*

---

## 6. Story Bible, Relationship Graph, Pronunciation & Series Memory

Open **Names & Glossary** (Simple Mode) or the **Story Bible** tab (Advanced Studio) to manage every character, cultivation/power realm, location, and relic LoreLock extracted.

![Story Bible & Glossary](screenshots/04-story-bible-glossary.png)

- **Edit & Lock Terms:** Change `"Jade Spire"` to `"Emerald Pagoda"`, adjust gender/speech style/address notes, or uncheck **Strict** to mark an ambiguous word as a **Reference** hint instead of a hard QA rule.
- **Rename Across Chapters:** Use **Find & Replace Across Chapters** to preview every match and update finished chapters consistently in one click.
- **Character Relationship Graph & Arc Timeline (`Graph & Timeline` sub-tab):** Click any character node in the interactive SVG graph to highlight their relationships, honorifics, and speech registers across the novel, or filter the chronological timeline of chapter recaps and character milestones. LoreLock automatically injects active speaker-to-addressee relationships into translation prompts so formal/casual tone never drifts.
- **TTS Pronunciation Lexicon (`Pronunciation & Series` sub-tab):** Click **Auto-Seed from Story Bible** to generate phonetic hints for tricky Pinyin, Japanese, and Korean proper nouns (e.g., `Xiao → Sh-yow`, `Qi → Chee`, `Dantian → Dahn-tyen`), then fine-tune any term so audiobooks pronounce names accurately.
- **Series Universe / Shared Translation Memory (`Pronunciation & Series` sub-tab):** Translating a trilogy or shared-universe sequel? Create a **Series**, click **Sync Book → Series** on Book 1, and click **Apply Series → Book** on Book 2 so every character, sect, realm, and term stays 100% locked across the entire series.
- **Safe Glossary Export/Import:** Share glossary-only packs (`lorelock.safe_glossary.v1`) without sharing any copyrighted prose.

---

## 7. Understanding Quality Audit (QA) & AI Literary Critic

LoreLock inspects translated chapters automatically so nothing silently breaks:

- **Leaked Source Characters (e.g., leftover Hanzi / Kana / Hangul):** Untranslated source characters slipped into the output — fixable in one click.
- **Truncated Ending / Completeness Ratio:** The translation looks noticeably shorter than the original chapter. Click **Repair** to heal just that chapter, or **Accept** if the source itself was a brief author's note.
- **Calques (Literal Idioms):** Literal machine-translation phrasing caught by LoreLock's `ZH`/`JA`/`KO` anti-calque dictionaries (e.g., *"sucked in a breath of cold air"* → *"gasped"*).
- **Filler Density (Advisory):** Tracks per-100-chapter counts of repetitive translationese fillers (*"after all"*, *"couldn't help"*, *"it seemed"*, *"nodded his/her head"*).
- **Adjacent-Chapter Duplicates & Stray Scripts:** Flags accidentally duplicated consecutive chapters or stray third-language scripts.
- **AI Literary Critic (Judge):** In Advanced Reader (**Tools & Export ▾ → AI Literary Critic**), score any chapter from `1–5` across **Voice Distinction**, **Pronoun Accuracy**, **Subtext Fidelity**, and **Natural Flow** — using either the instant **Offline Heuristic** analyzer (zero cost) or an LLM critic (**Gemini**, **Claude**, **OpenAI**, **DeepSeek**, or **OpenRouter**) for actionable line-level suggestions.

---

## 8. Advanced Studio Mode

Click **Advanced Studio ↗** in the top-right corner whenever you want power tools. You can switch back to **Simple Mode** anytime.

![Advanced Studio](screenshots/06-advanced-studio.png)

Advanced Studio unlocks five full tabs:
- **Library:** Multi-book KPI dashboard, cumulative USD spend tracking, full-text SQLite FTS5 search across all books, and bulk import.
- **Translate:** 4-step pipeline stepper, Genre Starter Packs, Translation Style Presets, Quality Audit Inspector, and live streaming job logs.
- **Story Bible:** Full character profiles, **Graph & Timeline**, **Pronunciation Lexicon & Series Universe**, cultivation/power ladders, world lore entries, and chapter recaps.
- **Reader:** **Aa Typography**, **Spoiler-Safe Lore Popups**, **Live Read-Along**, **AI Literary Critic**, **Bilingual / SMIL / Anki exports**, **Offline PWA save**, multi-voice audiobook studio, revision history, and live collaborative editing.
- **Settings:** API Key Vault, custom anti-calque dictionaries, LAN & Multi-User RBAC/OIDC login accounts, built-in HTTPS/TLS, Windows Task Scheduler status, SQLite Database status, and OPDS e-reader catalog URLs.

---

## 9. Privacy & Security Guarantees

- **100% Local & Zero Telemetry:** LoreLock Studio has zero telemetry, zero external tracking, and never uploads your books, Story Bibles, or analytics anywhere. The only outbound network calls are directly to the AI provider, optional voice/TTS service, or single sign-on (OIDC) provider you explicitly configure.
- **Encrypted Windows Key Vault:** API keys are encrypted at rest via Windows DPAPI (`CryptProtectData`) inside `%LOCALAPPDATA%\LoreLock\work\_secrets.vault.json` (on Linux/macOS from source, keys are written atomically with `0600` permissions).
- **Strict Browser & Server Isolation:** Enforces a strict non-inline `script-src 'self'` CSP, validates `Host`, `Origin`, and `Sec-Fetch-Site` on mutations and live-editing WebSockets, uses PKCE + cookie-bound state for OIDC SSO, blocks non-admin SSRF/path escapes, and sandboxes uploaded `.svg` images.
- **Shared Server / LAN / Docker Setup:** When exposing LoreLock on a LAN, Docker host, or reverse proxy, creating the first admin account requires the **One-Time Setup Token** printed to the server console (or set via `LORELOCK_SETUP_TOKEN`)—or running `python -m src.cli auth init` directly on the server. Always pair LAN OPDS Basic-auth with `--tls` or an HTTPS reverse proxy.

---

## 10. Backups, Updating, Uninstalling & Troubleshooting

### Where your data lives & how to back it up
All your personal data is stored in one folder:
```text
%LOCALAPPDATA%\LoreLock
```
*(To open it quickly: press `Win + R`, paste `%LOCALAPPDATA%\LoreLock`, and press Enter.)*
- `raw/` — Your original imported manuscripts
- `work/` — Story Bibles, chapter progress, covers, pronunciation lexicons, Series Translation Memory, and your encrypted `_secrets.vault.json`
- `library/` — Finished `.epub` and exported books
- `catalog.json` — Your personal book list

Back up `%LOCALAPPDATA%\LoreLock` anytime by copying that folder to an external drive or cloud folder.

### Updating to a newer version
Run the new **`LoreLockStudio-v1.6.0-Setup.exe`** installer (or extract the new ZIP and run **`Install-LoreLock.bat`**). Both replace only the `App/` folder and **preserve all your books, translations, Story Bibles, and saved API keys** in `%LOCALAPPDATA%\LoreLock`.

### Uninstalling cleanly
- If installed via **Setup.exe**, uninstall normally via **Windows Settings → Apps → Installed apps → LoreLock Studio** (your personal books in `%LOCALAPPDATA%\LoreLock` stay safe unless you delete them manually).
- If installed via the portable ZIP, delete the Desktop/Start Menu shortcuts and delete `%LOCALAPPDATA%\LoreLock\App` (to keep your books) or the entire `%LOCALAPPDATA%\LoreLock` folder (to remove everything).

### Troubleshooting FAQ

- **"Port 8765 is already in use" or the app won't open:**
  Another copy of LoreLock Studio may still be running in the background. Click **Quit** in LoreLock Studio (or right-click the **LoreLock Studio** icon in the Windows system tray → **Quit LoreLock Studio**), or end `LoreLockStudio.exe` in Task Manager (`Ctrl + Shift + Esc`) and relaunch.
- **"Invalid API key" or `401 Unauthorized`:**
  Click **API Keys** in the top bar, re-paste your key carefully with no extra spaces, click **Save**, and click **Test** to verify billing/quota is active.
- **Antivirus flagged `LoreLockStudio.exe`:**
  Unsigned PyInstaller desktop apps occasionally trigger heuristic false positives. Always verify the release SHA-256 hash against the `.sha256` file on GitHub Releases first; if you prefer not to run unsigned binaries, you can run LoreLock directly from Python source using the instructions in `README.md`.
- **Audiobook export says FFmpeg is missing:**
  For `M4B` / `MP3` audiobooks and `loudnorm` mastering, make sure `ffmpeg` is installed and on your Windows `PATH` (optional — EPUB 3, Bilingual EPUB, Anki exports, and built-in browser Read-Aloud do not require FFmpeg).
