# Changelog

All notable changes to **LoreLock Studio** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [1.6.0] — 2026-12-25

### Added
- **Deduplicated Prompt Caching & Google Gemini Prefix Caching:**
  - Enabled per-book static cache prefixes for **Google Gemini** (ahead of Gemini 3.8 Flash's standard pricing shift on 2027-01-01) alongside Anthropic, DeepSeek, OpenAI, and OpenRouter.
  - Eliminated duplicate static `world_profile` and locked glossary repetition inside per-chapter user prompts whenever a cached system prefix is active — sending only the active-chapter delta (character voice/address notes, temporal relationships, recaps, lookahead, TM phrases, calques, and style guidance).
- **2026 Frontier Model Catalog Refresh:**
  - Added pricing and UI selector support for **Google Gemini 4** (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-argon`, `gemini-3.1-flash-lite`), **OpenAI GPT-6** (`gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.3-astra`), **Anthropic Claude Fable 5.2** (`claude-fable-5-2`), and **DeepSeek V4 Pro** (`deepseek-v4-pro`, peak & off-peak), plus `gpt-4.1` on OpenRouter.
- **True Temporal Story Bible Continuity & Rolling 3-Chapter Recaps:**
  - Pass 1 prompts now explicitly extract v1.5+ schema fields (`relationships`, `evolution_notes`, `first_appearance_chapter`, and `pronunciation`).
  - Relationships are now chapter-versioned by `(source, target, chapter)` instead of overwriting earlier states, and Pass 2 filters both relationships and character evolution notes strictly to `<= current_chapter` (selecting the latest active state per pair so late-novel twists never leak into early chapters).
  - Expanded Pass 2 narrative continuity from a single previous-chapter recap to a **rolling 3-chapter recap window**.
  - Wired **Series Translation Memory** locked phrase pairs (`translation_memory`) directly into Pass 2 translation prompts, and wired `--style-guidance` & `--target-lang` end-to-end across `03_translate.py`, `06_factory.py`, and background server jobs.
- **True Any-to-Any Multi-Language Parity:**
  - Extended `01_ingest.py` auto-decoding to **UTF-16 (LE/BE BOM)**, **CP1251 (Cyrillic)**, **CP1256 (Arabic)**, and **CP1252 / Latin-1**, with script-scaled stub filtering.
  - Added target-language-aware completeness thresholds (`get_completeness_min_ratio(source_lang, target_lang)`) and 8-word Latin run leak detection when translating Latin sources into non-Latin targets (`zh`, `ja`, `ko`, `ru`, `ar`).
  - Added multilingual refusal/meta-chatter guards, localized audit checks (gating English-only idiom/filler checks to `target_lang == "en"`), parameterized multilingual literary escalation prompts, and wired inline `[TL: term — explanation]` extraction even without `--subtext-scout`.
- **Gale-Church Bilingual Alignment, Export Options Modal & Illustrated EPUB Round-Trip:**
  - Replaced naive `zip_longest` paragraph pairing in Bilingual EPUB, Bilingual HTML, and Bilingual Markdown with **Gale-Church length-weighted DP paragraph alignment** (`1-1`, `1-2`, `2-1`, `1-0`, `0-1`), preventing off-by-one drift when paragraphs merge or split.
  - Added an interactive **Bilingual EPUB Export Options Modal** in both Simple Mode and Advanced Reader (choose **Interleaved** vs. **Tap-to-Reveal**, toggle **Pinyin/Furigana `<ruby>`**, and toggle **Spoiler-Safe Story Bible Footnotes**).
  - Upgraded EPUB illustration extraction (`<img>` and SVG `<image>` tags with strict extension, zip-slip, and 15 MiB guards) and added XML well-formedness verification (`ET.fromstring`) on generated XHTML chapters.
- **Audiobook Studio Upgrades (10 TTS Backends):**
  - Added **Chatterbox** (`chatterbox`) local zero-shot voice-cloning TTS backend (with OpenAI-compatible `/v1/audio/speech` + `/tts` fallback and multi-voice auto-cast pool).
  - Added bounded **parallel chapter synthesis** (`--workers 1..8`, UI selector `1–4` in Audiobook modal) with thread-safe manifest checkpointing.
  - Completed `qwen3_tts` CLI (`--backend qwen3_tts`) and `audiobook_cast.py` voice-pool wiring, plus `--no-loudnorm` and `--instructions` CLI/job forwarding.
- **Story Bible Editor, Simple Mode & Advanced Studio UX:**
  - Added `first_appearance_chapter`, `pronunciation`, and `evolution_notes` fields to the Character modal, per-tier `Strict` toggles to Hierarchies, an interactive **`+ Add Relationship`** modal on the Graph & Timeline tab, and incremental search without full-view/SVG teardown.
  - Exposed already-built backend tools directly in the UI: **LAN Share, Mobile QR & OPDS Catalog** panel in **Settings → System**, **Local OpenAI-Compatible Server (`LOCAL_BASE_URL`)** config + inline **Test Key / Test Connection** buttons in **Settings**, and **Translation Style Presets** + `local` provider in **Translate / Pipeline**.
  - Upgraded Simple Mode Reader with rich Markdown/`[System]`/`[TL]` formatting, paragraph-chunked multi-language Read-Aloud, windowed chapter dropdowns (>600 chapters), route-aware `Ctrl+K` Command Palette, and compact topbar auth sign-out indicator.
  - Upgraded Advanced Reader Continuous Scroll to append chapters incrementally with per-chapter spoiler-safe tooltips without interrupting active audio.
- **Single-Source Versioning & Automated Winget Manifest:**
  - Added `src/_version.py` as single source of truth across `SERVER_VERSION`, CLI help, CI parity checks, and automated release Winget manifest generation (`dist/hairo786.LoreLockStudio.yaml`).

### Fixed
- **Live Read-Along Audio Bar:** Fixed `segments` vs. `sentences` response-key mismatch between `/api/books/{slug}/audio/chapter/{index}/timings` and `reader.js`, fixed SMIL heading clip (`#h1`) + body sentence start alignment, offset timings by `+0.35s` when `intro_chime=True`, and eliminated nested `<button>` inside `role="button"` controls.
- **Reader `Aa` Typography Persistence:** Escaped font-family quotes and switched font stacks to single quotes so `--reader-line-height` and `--reader-max-width` persist cleanly across page turns and reloads.
- **Offline Mobile PWA:** Precached all static Reader submodules (`tts_player.js`, `collab_panel.js`, `selection_actions.js`, `crdt.js`), stopped caching `/api/health` (eliminating false green "Connected" status offline), wrapped SWR cache updates in `event.waitUntil()`, and cleared API/IndexedDB caches on logout and book deletion.
- **Story Bible Graph Light Mode & Spoiler-Safe Tooltips:** Replaced hardcoded dark-mode SVG fills (`#cbd5e1`/`#e2e8f0`) with theme CSS variables for crisp Warm Parchment contrast; fixed apostrophe/ampersand entity matching (`Heaven's Dao`) and incoming relationship source display on Lore Cards.
- **Series TM, AI Literary Critic & Cost Accounting:** Fixed `series_tm.apply_series_to_book()` writing an invalid empty `world_profile` (which wiped seeded Series TMs on Pass 1 resume), fixed `llm_judge.py` calling nonexistent `count_filler_hits` (now `count_translationese_fillers`), fixed resumed batch 2× cost overstatement (`batch_tokens` preservation), separate `--heal-model` cost tracking, DeepSeek reasoning-token double-counting, Anthropic 1h batch cache-write pricing, GPT-5 prose `temperature` HTTP-400 fallback, and `--max-cost` enforcement across mega-chapters, flagged batch chapters, and literary escalation.
- **Windows Packaging, Scheduler & Exports:** Fixed `.github/workflows/release.yml` signing order so executables are signed **before** zipping AND `Setup.exe` is signed afterward; bundled `Pillow` for Unicode CJK/Arabic cover art; fixed cover `<svg viewBox>` to match real PNG/JPEG dimensions; added `#tags column:5` to Anki `.tsv` exports; decoupled chapter MP3 cache keys from M4B output bitrate; fixed frozen Windows Task Scheduler commands (`windows_scheduler.py`, removing dead `track run-once` and invalid `--check` flags); added `TaskbarCreated` Explorer-restart recovery to `windows_tray.py`; copied license/notice files in `Install-LoreLock.ps1`; and cleaned stale `_internal` files on Inno upgrades.
- **Simple Mode & Studio Reliability:** Fixed Simple Mode job re-attach (`job_id`), `.cbz` routing to `/api/ocr/import`, chapter load error retry panels, OCC `expected_version` / HTTP `409` handling, `beforeunload` dirty-edit guards, SSE disconnect recovery, and CRDT WebSocket exponential-backoff reconnect.

### Security & Performance
- **Security Hardening:** Required trusted internal proxy peers before honoring `X-Forwarded-For`/`X-Forwarded-Proto`/SSO headers and blocked loopback spoofing; enforced fail-closed LAN auth on any non-loopback `--host`; restricted `/api/security/tls`, `/api/scheduler/windows`, and `/api/system/paths` to `admin` and hid filesystem paths from unauthenticated `/api/health`; enforced multi-tenant workspace scoping on Series TM, OCR imports, inbox uploads, and live SSE; closed POSIX `0600` TOCTOU windows on auth/TLS files; throttled API-token `last_used_at` disk writes; validated outbound provider and custom TTS base URLs against SSRF; hardened ReDoS detection and RFC 6455 client frame masking; persisted Docker data cleanly via `/data` with TLS-capable `HEALTHCHECK`; and stripped spoofable client headers in `Caddyfile.example`.
- **Database & CRDT Scaling:** Migrated `chapters_fts` to `O(log N)` external-content SQLite FTS5 with lock-free WAL read queries, thread-local connection caching, and deleted-book/chapter sync pruning; optimized Python and JS RGA CRDT bulk initialization & editing from `O(N²)` to `O(N)` (~5–9 ms for 20,000 chars) with idle dirty-room TTL eviction and single-character/positive-clock op validation.

---

## [1.5.0] — 2026-12-22
- Added **Spoiler-Safe Story Bible Tooltips**, interactive **SVG Character Relationship & Arc Timeline Graph**, and dyadic speech-register prompt injection.
- Added **TTS Pronunciation Lexicon**, local **Qwen3-TTS Voice Design**, **EPUB 3 SMIL Read-Along** export, and Live Read-Along Reader integration.
- Added **Offline Mobile PWA** (Service Worker + IndexedDB book storage), **Aa Typography** controls, and **1-Click Try Sample Book**.
- Added **Bilingual EPUB 3** (Pinyin/Furigana `<ruby>` + footnotes), **Anki Flashcard (`.tsv`)** export, **Series Universe Translation Memory**, **AI Literary Critic (Judge)**, Inno Setup Windows installer, Azure Trusted Signing workflow, and Winget manifest template.

## [1.4.0] — 2026-12-22
- Added **cross-provider prompt caching** (Anthropic 1-hour batch caching, Gemini cached tokens, DeepSeek/OpenAI/OpenRouter prefix caching) and native **OpenAI** provider support.
- Added **multi-language parity**, EPUB 3 Dark Mode CSS & Unicode cover art, audiobook `loudnorm` mastering & resumable segment caching, HTTP `Range` (`206`) streaming, server hardening, and WCAG AA accessibility improvements.

## [1.3.2] — 2026-12-22
- Critical security, translation pipeline, frontend, and Windows packaging hotfixes.

## [1.3.1] — 2026-12-21
- Updated `pypdf` (security fixes) and AI SDK dependencies (`anthropic`, `openai`, `google-genai`).

## [1.3.0] — 2026-12-20
- Switched license to **PolyForm Noncommercial 1.0.0 + Anthropic Exclusion & EU TDM Opt-Out Addendum** with `/robots.txt`.
- Added native Windows system tray icon with **Quit**, **+ Add Chapters** serial workflow, inline **Test Key**, **\$ Spending Safety Cap**, and GitHub Actions Windows release builds.

## [1.2.0] — 2026-12-14
- Optimized runtime performance across Reader, Library scanning, and Translation; modularized server route mixins, `src/translate` package, and Reader JS/CSS; added Playwright browser smoke-test suite and CI job.

## [1.1.0] — 2026-12-13
- Added prose-craft natural cadence pruning, configurable next-chapter lookahead (`10%` default), audit guards, highlight-to-fix Reader tools, zero-cost **Inspect Prompt** modal, and **OpenRouter** 1-key provider support.

## [1.0.0] — 2026-12-13
- Initial public release of **LoreLock Studio**: two-pass Story Bible + Translation workstation, Simple Mode & Advanced 5-Tab Studio, encrypted Windows DPAPI Key Vault, BYO multi-format import, EPUB/HTML/audiobook export, multi-user RBAC/OIDC, and OPDS feeds.
