# LoreLock Studio v1.3 — User Help Guide

Welcome to **LoreLock Studio**! This plain-English guide walks you through installing the app on Windows, setting up an AI key, translating your first book without surprises, reading or exporting to an e-reader, and keeping your data safe.

---

## Table of Contents

1. [Installing LoreLock on Windows](#1-installing-lorelock-on-windows)
2. [Adding Your AI API Key](#2-adding-your-ai-api-key)
3. [Importing Your First Book](#3-importing-your-first-book)
4. [Translating & Controlling Costs](#4-translating--controlling-costs)
5. [Reading, Editing & Exporting (EPUB, HTML, Audiobooks)](#5-reading-editing--exporting-epub-html-audiobooks)
6. [Keeping Names & Terms Consistent (Story Bible)](#6-keeping-names--terms-consistent-story-bible)
7. [Understanding Quality Audit (QA) Warnings](#7-understanding-quality-audit-qa-warnings)
8. [Advanced Studio Mode](#8-advanced-studio-mode)
9. [Privacy & Security Guarantees](#9-privacy--security-guarantees)
10. [Backups, Updating, Uninstalling & Troubleshooting](#10-backups-updating-uninstalling--troubleshooting)

---

## 1. Installing LoreLock on Windows

1. Go to the [GitHub Releases](https://github.com/hairo786/lorelock/releases) page and download **`LoreLockStudio-v1.3.1-Windows.zip`**.
2. Right-click the downloaded ZIP file and choose **Extract All…** (do **not** run files directly from inside the compressed ZIP preview).
3. Open the extracted folder and double-click **`Install-LoreLock.bat`**.
   - The installer copies the app to `%LOCALAPPDATA%\LoreLock\App` and creates **LoreLock Studio** shortcuts on your **Desktop** and **Start Menu**.
   - All your personal books, Story Bibles, covers, and encrypted keys live in `%LOCALAPPDATA%\LoreLock`.
4. Double-click **LoreLock Studio** on your Desktop to open it.

### Windows SmartScreen ("Windows protected your PC")
Because LoreLock Studio is a free-for-personal-use, community tool without a paid Microsoft Authenticode certificate, Windows SmartScreen may pop up the first time you run `Install-LoreLock.bat` or `LoreLockStudio.exe`:
- Click **More info** → **Run anyway**.
- Want to double-check your download wasn't altered? Download the `.sha256` file from the same release and run in PowerShell:
  ```powershell
  Get-FileHash .\LoreLockStudio-v1.3.1-Windows.zip -Algorithm SHA256
  ```
  Compare the printed hash with the contents of `LoreLockStudio-v1.3.1-Windows.zip.sha256`.

---

## 2. Adding Your AI API Key

LoreLock runs locally on your PC and connects directly to the AI provider **you** choose using your own API key (pay-as-you-go — usually pennies to a couple of dollars per full novel depending on model).

![Encrypted API Key Vault](screenshots/05-api-key-vault.png)

### How to add a key in LoreLock
1. Click **API Keys** in the top bar (or **Set Up API Key** on the home screen).
2. Paste your key next to **Google Gemini**, **Anthropic Claude**, **DeepSeek**, or **OpenRouter (1 Key for All Models)**, click **Save**, and click **Test** to verify your key works before starting a book.
3. Pick your **Default AI Provider** at the top of the window.

### Where to get an API key
- **OpenRouter (Easiest 1-Key Setup):** Create a single key at `openrouter.ai/keys` to access Gemini, Claude, DeepSeek, and more without creating separate billing accounts.
- **Google Gemini (Recommended balance of speed & cost):** Sign in at Google AI Studio (`aistudio.google.com`), click **Get API key → Create API key**, and paste it into LoreLock.
- **Anthropic Claude (Top literary English prose):** Create an account at `console.anthropic.com`, add billing credits, and generate a key under **API Keys**.
- **DeepSeek (Lowest cost for Chinese/CJK):** Create a key at `platform.deepseek.com` and add a small credit balance.

### How your keys are protected
- Your keys are **encrypted at rest** using the official **Windows Data Protection API (DPAPI)** inside `%LOCALAPPDATA%\LoreLock\work\_secrets.vault.json`.
- Only your Windows user account on your PC can decrypt them, and LoreLock never displays full saved keys again (only masked previews like `AIza...1234`).

---

## 3. Importing Your First Book

![LoreLock Studio Simple Mode Home](screenshots/01-simple-home.png)

1. On the **My Books** screen, drag and drop a file onto the **Add a Book** box (or click it to browse).
   - **Supported formats:** `.txt`, `.epub`, `.docx`, `.pdf`, `.md`, `.html`, `.htm`, `.zip`, and `.cbz` (scanned pages/comics for OCR).
   - **Or paste text:** Click **Or paste chapter text** to paste raw chapters directly.
2. Confirm the **Book Title** and **Original Language** (`Auto-detect`, `Chinese`, `Japanese`, `Korean`, or `English` for editorial polish).
3. Click **Add Book →**. Your book appears in the **My Books** grid below.
4. **Following an ongoing novel?** Open the book and click **+ Add Chapters** to append newly released chapters without overwriting or re-translating finished ones.

---

## 4. Translating & Controlling Costs

Click a book card and open the **Translate & Export** tab.

![LoreLock Translate & Cost Estimator](screenshots/02-translate-workspace.png)

### Before you start: Check the Live Cost Estimate & Repeated Lines
- LoreLock automatically calculates an **Estimated Cost** split into:
  - **Names & Glossary (Pass 1):** Reading the book structure to build your Story Bible.
  - **Chapters (Pass 2):** Translating every chapter consistently against the Story Bible.
- Changing the **AI Provider** or **Model** updates the estimate immediately so you know what a run will cost before clicking **Start Translation**.
- **Optional Repeated Lines Review:** If LoreLock detects identical lines repeating across multiple chapters (such as PDF running headers or footers), it lists them for review — nothing is removed unless you explicitly tick the lines and click **Remove Selected**.

### How pausing & resuming works (No double-paying)
- LoreLock writes fast incremental crash-safe checkpoints as chapters finish so even 1,000+ chapter runs stay responsive without losing progress on power loss or interruption.
- If your internet drops, your PC sleeps, or you stop a translation partway through, clicking **Translate** again **skips already-passing chapters** and resumes from where it stopped.
- **Spending Safety Cap ($):** You can also enter an optional dollar cap before starting (for example `$2.00`) — LoreLock pauses cleanly once that run reaches your limit and saves your progress so you can resume anytime.

### Choosing a model
- **Fast / Value models** (e.g., Gemini Flash, Claude Haiku, DeepSeek): Great for fast drafts and long web novels at very low cost.
- **Flagship / Quality models** (e.g., Claude Sonnet, Claude Opus): Best for nuanced literary prose, complex dialogue, and subtle humor.

### Natural Cadence & Next-Chapter Lookahead
- **Natural Cadence (Built-In):** LoreLock automatically trims repetitive Chinese filler phrasing (such as *"after all"*, *"it seemed"*, *"couldn't help but"*, or redundant *"nodded his head"*) when context already conveys it, while keeping every plot beat intact.
- **Next-Chapter Lookahead (%):** By default, LoreLock shares a read-only opening preview (**10%** of the next chapter, clamped safely between 120 and 2,000 characters on clean sentence boundaries) so cliffhanger pronouns and scene transitions stay smooth. You can adjust this anytime from **0% (Off)** up to **25%** in **Advanced Studio → Settings** or **Translate → Advanced Options**.

---

## 5. Reading, Editing & Exporting (EPUB, HTML, Audiobooks)

Open the **Read** tab on any translated book.

![Side-by-Side Bilingual Reader](screenshots/03-bilingual-reader.png)

- **Reading Themes:** Use the top-bar theme button to switch between **Dark Ink** (easy on the eyes at night) and **Warm Parchment** (paper-like daytime reading).
- **Fast Large-Book Reading:** LoreLock caches chapter lists, preloads the next chapter in the background, and filters chapters in place for instant navigation even on 1,000+ chapter novels.
- **Side-by-Side View:** Click **Side-by-Side** in the reader toolbar to see the original text next to your translation paragraph by paragraph.
- **Text Size:** Use **A-** and **A+** to adjust reading comfort.
- **Inline Editing:** Spot an awkward sentence? Click **Edit**, tweak the paragraph right in place, and click **Save Changes**.
- **Highlight-to-Fix Tools (Advanced Reader):** Select any text directly inside a chapter or Side-by-Side pane to:
  - **Lock in Bible** — save a character or lore term straight into the Story Bible.
  - **Add Calque** — add an awkward literal idiom to your anti-calque dictionary.
  - **Re-translate Paragraph** — regenerate just that single paragraph with optional custom instructions, preview the diff, and apply in one click.
- **Zero-Cost Prompt Inspector:** Click **Inspect Prompt** in the Reader toolbar to see the exact system instructions, matched Story Bible entries, calques, Lookahead preview, and approximate token count for any chapter before translating or re-translating.

![Zero-Cost Prompt Inspector](screenshots/07-prompt-inspector.png)

- **Exporting:** From **Translate & Export** (or the Reader / Advanced Studio):
  - **EPUB 3 (`.epub`):** Ready for Kindle (Send to Kindle), Kobo, Apple Books, Calibre, and PocketBook — includes generated cover art, embedded illustrations, and tap-to-peek translator notes.
  - **Standalone HTML:** Single-file web book you can open offline in any browser.
  - **Multi-Voice Neural Audiobooks (`M4B` / `MP3 ZIP`):** Available in **Advanced Studio → Reader** across **8 TTS backends** — free **Microsoft Edge Neural TTS**, offline local engines (**Piper**, **Kokoro**, **Windows SAPI**), and cloud/self-hosted voices (**OpenAI**, **Gemini**, **ElevenLabs**, or OpenAI-compatible servers like Fish Speech, XTTS, or Chatterbox) — with automatic **Story Bible character casting** and chapter markers. If using custom voice cloning (such as ElevenLabs custom voices), ensure you have consent from the person whose voice is cloned.

---

## 6. Keeping Names & Terms Consistent (Story Bible)

Open **Names & Glossary** on your book to see every character, cultivation/power realm, location, and relic LoreLock extracted.

![Story Bible & Glossary](screenshots/04-story-bible-glossary.png)

- **Edit a translation:** Want `"Jade Spire"` changed to `"Emerald Pagoda"`, or a character's name spelled differently? Update it in the glossary.
- **Strict vs. Reference Terms:** By default, Story Bible entries are **Strict** (checked by automated QA). For ambiguous everyday terms or compound-word edge cases, uncheck **Strict** in the Story Bible editor to mark an entry as **Reference** — LoreLock still shows it to the AI as guidance without triggering false QA retries.
- **Rename Across Chapters:** Use **Find & Replace Across Chapters** to preview every match across already-translated chapters and update them all consistently in one click.
- **Safe Glossary Export/Import:** Share glossary-only packs (`lorelock.safe_glossary.v1`) with friends or reuse your terminology across sequels without sharing any copyrighted prose.

---

## 7. Understanding Quality Audit (QA) Warnings

LoreLock automatically inspects translated chapters and flags potential issues so nothing silently breaks:

- **Leaked Source Characters (e.g., leftover Hanzi / Kana / Hangul):** A few untranslated characters slipped into the English output. Usually harmless if it's an intentional title seal, or fixable in one click.
- **Truncated Ending / Completeness Ratio:** The translation looks noticeably shorter than the original chapter (for example, the AI stopped mid-scene). Click **Repair** to heal just that chapter, or **Accept** if the original chapter itself was a short author's note.
- **Calques (Literal Idioms):** Literal machine-translation phrasing caught by LoreLock's `ZH`/`JA`/`KO` anti-calque dictionaries (e.g., *"sucked in a breath of cold air"* → *"gasped"*).
- **Filler Density (Advisory):** Tracks per-100-chapter counts of repetitive translationese fillers (*"after all"*, *"couldn't help"*, *"it seemed"*, *"nodded his/her head"*) so you can gauge prose naturalness.
- **Adjacent-Chapter Duplicates & Stray Scripts:** Flags consecutive chapters that accidentally duplicate one another or leak unexpected third-language scripts (such as stray Cyrillic, Hangul, or Kana in English output).

In **Advanced Studio → Translate / Audit**, you can inspect flagged chapters side-by-side and choose **Auto-Repair**, **Accept**, or **Accept All** for harmless false positives.

---

## 8. Advanced Studio Mode

Click **Advanced Studio ↗** in the top-right corner whenever you want power tools. You can switch back to **Simple Mode** anytime.

![Advanced Studio](screenshots/06-advanced-studio.png)

Advanced Studio unlocks five full tabs:
- **Library:** Multi-book KPI dashboard, cumulative USD spend tracking, full-text search across all books, and bulk import.
- **Translate:** 4-step pipeline stepper, Genre Starter Packs, Translation Style Presets, Quality Audit Inspector, and live streaming job logs.
- **Story Bible:** Full character profiles (aliases, gender, speech style, address notes), cultivation/power ladders, world lore entries, and chapter recaps.
- **Reader:** Multi-voice audiobook synthesis, revision history, collaborative editing, and bilingual HTML/Markdown exports.
- **Settings:** API Key Vault, custom anti-calque dictionaries, LAN & Multi-User RBAC login accounts, built-in HTTPS/TLS, and OPDS e-reader catalog URLs.

---

## 9. Privacy & Security Guarantees

- **100% Local & Zero Telemetry:** LoreLock Studio has zero telemetry, zero external tracking, and never uploads your books, Story Bibles, or analytics anywhere. The only external network requests LoreLock makes are direct calls to the AI provider API, optional voice/TTS service, or single sign-on (OIDC) provider that you explicitly configure.
- **Encrypted Windows Key Vault:** Your API keys are encrypted at rest via Windows DPAPI (`CryptProtectData`) inside `%LOCALAPPDATA%\LoreLock\work\_secrets.vault.json` (when running from source on Linux/macOS, keys are stored with `0600` file permissions; OS-level encryption is Windows DPAPI only).
- **Browser Isolation:** The local server validates `Host`, `Origin`, and `Sec-Fetch-Site` headers on API requests and live-editing WebSockets so external websites open in other tabs cannot read or alter your local library.
- **Shared Server / LAN / Docker Setup:** When exposing LoreLock on a LAN, Docker host, or reverse proxy, creating the first admin user in the browser setup prompt requires entering the **One-Time Setup Token** printed to the server console (or set via `LORELOCK_SETUP_TOKEN`)—or you can run `python -m src.cli auth init` directly on the server before starting. When enabling OPDS Basic-auth for e-readers over LAN, pair it with `--tls` (or an HTTPS reverse proxy) so credentials travel encrypted.

---

## 10. Backups, Updating, Uninstalling & Troubleshooting

### Where your data lives & how to back it up
All your personal data is stored in one folder:
```text
%LOCALAPPDATA%\LoreLock
```
*(To open it quickly: press `Win + R`, paste `%LOCALAPPDATA%\LoreLock`, and press Enter.)*
- `raw/` — Your original imported manuscripts
- `work/` — Story Bibles, chapter progress, covers, and your encrypted `_secrets.vault.json`
- `library/` — Finished `.epub` and exported books
- `catalog.json` — Your personal book list

Back up `%LOCALAPPDATA%\LoreLock` anytime by copying that folder to an external drive or cloud folder.

### Updating to a newer version
Download the new Windows ZIP, extract it, and run **`Install-LoreLock.bat`**. It replaces only the `App/` folder and **preserves all your books, translations, and saved API keys** in `%LOCALAPPDATA%\LoreLock`.

### Uninstalling cleanly
1. Delete the **LoreLock Studio** shortcuts from your Desktop and Start Menu (`%APPDATA%\Microsoft\Windows\Start Menu\Programs`).
2. Delete `%LOCALAPPDATA%\LoreLock\App` (to remove just the program while keeping your books) **or** delete the entire `%LOCALAPPDATA%\LoreLock` folder (to remove both the program and all books/keys).

### Troubleshooting FAQ

- **"Port 8765 is already in use" or the app won't open:**
  Another copy of LoreLock Studio may still be running in the background. Click the **Quit** button in LoreLock Studio (or right-click the **LoreLock Studio** icon in the Windows system tray → **Quit LoreLock Studio**), or end `LoreLockStudio.exe` in Task Manager (`Ctrl + Shift + Esc`) and relaunch.
- **"Invalid API key" or `401 Unauthorized`:**
  Click **API Keys** in the top bar, re-paste your key carefully with no extra spaces, click **Save**, and verify your provider account has API billing/quota enabled.
- **Antivirus flagged `LoreLockStudio.exe`:**
  PyInstaller-bundled Python desktop apps occasionally trigger heuristic false positives on unsigned executables. Always verify the ZIP's SHA-256 hash against the GitHub Release `.sha256` file first; if you prefer not to run unsigned binaries, you can run LoreLock directly from Python source using the instructions in `README.md`.
- **EPUB won't open or audiobook export failed:**
  For M4B/MP3 audiobooks, make sure `ffmpeg` is installed and on your Windows `PATH` (optional — EPUB/HTML exports and built-in Read-Aloud do not require FFmpeg).
