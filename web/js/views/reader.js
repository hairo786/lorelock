import { apiDelete, apiGet, apiPost, apiPut, closeModal, escapeHtml, formatNumber, formatUsd, showModal, showToast } from "../api.js";
import { openAudiobookModal } from "../audiobook_modal.js";
import { RGADocument } from "../crdt.js";
import { store } from "../state.js";

const STORAGE_THEME_KEY = "lorelock.reader.theme";
const STORAGE_FONT_SIZE_KEY = "lorelock.reader.fontSize";
const STORAGE_MODE_KEY = "lorelock.reader.viewMode";
const STORAGE_TTS_VOICE_KEY = "lorelock.reader.ttsVoice";
const STORAGE_TTS_RATE_KEY = "lorelock.reader.ttsRate";
const STORAGE_TTS_AUTO_KEY = "lorelock.reader.ttsAutoChapter";
const STORAGE_FOCUS_KEY = "lorelock.reader.focusMode";

const VALID_THEMES = new Set(["dark", "sepia", "light"]);
const VALID_MODES = new Set(["reading", "bilingual", "edit"]);
const RTL_LANGS = new Set(["ar", "he", "fa", "ur"]);
const WORD_RE = /[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*/g;
const CHAPTER_HEADING_RE = /^##\s+(.+)$/;
const SYSTEM_LINE_RE = /^\[[^\[\]]+\]$/;
const SCENE_BREAK_RE = /^(?:\.{3,}|…+|\*{3,}|-{3,}|—{2,})$/;
const INLINE_TL_RE = /\[TL:\s*([^\[\]]+?)\s*\]/gi;
const BOLD_RE = /\*\*(?!\s)([^\*\n]+?)(?<!\s)\*\*/g;
const ITALIC_RE = /(?<!\*)\*(?!\s)([^\*\n]+?)(?<!\s)\*(?!\*)/g;
const TL_TOKEN_PREFIX = "\u0000TLREF:";
const TL_TOKEN_SUFFIX = "\u0000";
const TL_TOKEN_RE = /\u0000TLREF:(\d+)\u0000/g;

function ensureStyles() {
  if (document.getElementById("lorelock-reader-styles")) return;
  const style = document.createElement("style");
  style.id = "lorelock-reader-styles";
  style.textContent = `
    .reader-shell {
      display: flex;
      flex-direction: column;
      gap: 14px;
      min-height: 0;
    }
    .reader-toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
      padding: 12px 14px;
      background: var(--bg-surface, #171c26);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 10px;
      position: sticky;
      top: 0;
      z-index: 20;
    }
    .reader-toolbar-group {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .reader-toolbar-spacer {
      flex: 1 1 auto;
    }
    .reader-control {
      background: var(--bg-input, #11151d);
      color: var(--text-primary, #e8ecf4);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 6px;
      padding: 6px 10px;
      font-size: 0.875rem;
      line-height: 1.3;
    }
    .reader-control:focus {
      outline: 2px solid var(--accent-blue, #5c9ce6);
      outline-offset: 1px;
    }
    .reader-book-select {
      max-width: 240px;
    }
    .reader-chapter-select {
      max-width: 300px;
    }
    .reader-search-input {
      width: 140px;
    }
    .reader-btn {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      background: var(--bg-elevated, #222938);
      color: var(--text-primary, #e8ecf4);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 6px;
      padding: 6px 11px;
      font-size: 0.85rem;
      font-weight: 500;
      cursor: pointer;
      text-decoration: none;
      white-space: nowrap;
      transition: background 0.15s ease, border-color 0.15s ease;
    }
    .reader-btn:hover:not(:disabled) {
      background: var(--bg-hover, #2a3346);
      border-color: var(--accent-blue, #5c9ce6);
    }
    .reader-btn:disabled {
      opacity: 0.45;
      cursor: not-allowed;
    }
    .reader-btn-primary {
      background: var(--accent-blue, #5c9ce6);
      border-color: var(--accent-blue, #5c9ce6);
      color: #ffffff;
    }
    .reader-btn-primary:hover:not(:disabled) {
      filter: brightness(1.1);
    }
    .reader-segmented {
      display: inline-flex;
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 7px;
      overflow: hidden;
      background: var(--bg-input, #11151d);
    }
    .reader-segmented button {
      border: 0;
      background: transparent;
      color: var(--text-secondary, #a4aec0);
      padding: 6px 10px;
      font-size: 0.82rem;
      font-weight: 500;
      cursor: pointer;
    }
    .reader-segmented button.active {
      background: var(--accent-blue, #5c9ce6);
      color: #ffffff;
    }
    .reader-font-wrap {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 0.82rem;
      color: var(--text-secondary, #a4aec0);
    }
    .reader-font-wrap input[type="range"] {
      width: 78px;
      accent-color: var(--accent-blue, #5c9ce6);
    }
    .reader-workspace {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 330px;
      gap: 16px;
      align-items: start;
    }
    @media (max-width: 1120px) {
      .reader-workspace {
        grid-template-columns: 1fr;
      }
    }
    .reader-stage {
      border-radius: 12px;
      border: 1px solid var(--border-color, #30363d);
      padding: 28px 34px;
      min-height: 520px;
      transition: background-color 0.2s ease, color 0.2s ease;
    }
    @media (max-width: 700px) {
      .reader-stage {
        padding: 18px 16px;
      }
    }
    .reader-theme-dark {
      --reader-bg: #12161d;
      --reader-fg: #e4e9f0;
      --reader-muted: #9aa4b2;
      --reader-border: #2a323d;
      --reader-box-bg: #1a2230;
      --reader-box-accent: #58a6ff;
      --reader-note-bg: #18202c;
      --reader-split-alt: rgba(255, 255, 255, 0.02);
    }
    .reader-theme-sepia {
      --reader-bg: #f4ecd8;
      --reader-fg: #3b2f21;
      --reader-muted: #6e5b47;
      --reader-border: #d8c8aa;
      --reader-box-bg: #ebe0c7;
      --reader-box-accent: #8c5a2b;
      --reader-note-bg: #efe4cb;
      --reader-split-alt: rgba(92, 65, 34, 0.04);
    }
    .reader-theme-light {
      --reader-bg: #ffffff;
      --reader-fg: #1f2328;
      --reader-muted: #59636e;
      --reader-border: #d0d7de;
      --reader-box-bg: #f4f6f8;
      --reader-box-accent: #2563eb;
      --reader-note-bg: #f6f8fa;
      --reader-split-alt: rgba(31, 35, 40, 0.025);
    }
    .reader-stage {
      background: var(--reader-bg);
      color: var(--reader-fg);
      border-color: var(--reader-border);
    }
    .reader-prose {
      max-width: 70ch;
      margin: 0 auto;
      font-family: Georgia, "Times New Roman", serif;
      font-size: var(--reader-font-size, 18px);
      line-height: 1.72;
    }
    .reader-chapter-title {
      font-size: 1.48em;
      line-height: 1.3;
      margin: 0 0 1em;
      padding-bottom: 0.45em;
      border-bottom: 1px solid var(--reader-border);
    }
    .reader-source-subtitle {
      font-size: 0.85rem;
      color: var(--reader-muted);
      margin-bottom: 0.4rem;
      font-family: system-ui, -apple-system, sans-serif;
    }
    .reader-prose p {
      margin: 0 0 1em;
      overflow-wrap: anywhere;
    }
    .reader-system-box {
      background: var(--reader-box-bg);
      border-left: 3px solid var(--reader-box-accent);
      padding: 0.75em 1em;
      margin: 1.15em 0;
      border-radius: 4px;
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: 0.88em;
      line-height: 1.5;
    }
    .reader-system-box p {
      margin: 0.25em 0;
    }
    .reader-scene-break {
      border: 0;
      border-top: 1px solid var(--reader-border);
      width: 38%;
      margin: 1.8em auto;
    }
    .reader-tl-ref {
      background: none;
      border: 0;
      padding: 0 2px;
      margin: 0 1px;
      color: var(--reader-box-accent);
      cursor: pointer;
      font: inherit;
      font-weight: 600;
      vertical-align: baseline;
    }
    .reader-tl-ref:hover {
      text-decoration: underline;
    }
    .reader-footnotes-card {
      max-width: 70ch;
      margin: 2rem auto 0;
      padding: 16px 18px;
      background: var(--reader-note-bg);
      border: 1px solid var(--reader-border);
      border-radius: 8px;
      font-family: system-ui, -apple-system, sans-serif;
      font-size: 0.92rem;
    }
    .reader-footnotes-card h3 {
      margin: 0 0 10px;
      font-size: 0.95rem;
      color: var(--reader-muted);
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    .reader-footnote-item {
      padding: 8px 10px;
      border-radius: 6px;
      margin-bottom: 6px;
      transition: background-color 0.25s ease, box-shadow 0.25s ease;
    }
    .reader-footnote-item:last-child {
      margin-bottom: 0;
    }
    .reader-footnote-item.active {
      background: rgba(88, 166, 255, 0.16);
      box-shadow: 0 0 0 1px var(--reader-box-accent);
    }
    .reader-split-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      padding-bottom: 12px;
      margin-bottom: 14px;
      border-bottom: 1px solid var(--reader-border);
      font-size: 0.88rem;
      color: var(--reader-muted);
    }
    .reader-split-grid {
      display: flex;
      flex-direction: column;
      gap: 10px;
      font-size: var(--reader-font-size, 17px);
      line-height: 1.65;
    }
    .reader-split-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
      gap: 18px;
      padding: 10px 12px;
      border-radius: 8px;
      border: 1px solid transparent;
    }
    .reader-split-row:nth-child(even) {
      background: var(--reader-split-alt);
    }
    @media (max-width: 860px) {
      .reader-split-row {
        grid-template-columns: 1fr;
        gap: 8px;
        border-color: var(--reader-border);
      }
    }
    .reader-split-zh {
      font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif;
      color: var(--reader-fg);
      border-right: 1px solid var(--reader-border);
      padding-right: 14px;
      overflow-wrap: anywhere;
    }
    @media (max-width: 860px) {
      .reader-split-zh {
        border-right: 0;
        border-bottom: 1px dashed var(--reader-border);
        padding-right: 0;
        padding-bottom: 8px;
      }
    }
    .reader-split-en {
      font-family: Georgia, "Times New Roman", serif;
      overflow-wrap: anywhere;
    }
    .reader-split-idx {
      display: inline-block;
      font-size: 0.72rem;
      font-family: ui-monospace, monospace;
      color: var(--reader-muted);
      margin-right: 6px;
      user-select: none;
    }
    .reader-edit-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
      gap: 16px;
      align-items: stretch;
    }
    @media (max-width: 920px) {
      .reader-edit-grid {
        grid-template-columns: 1fr;
      }
    }
    .reader-edit-pane {
      display: flex;
      flex-direction: column;
      gap: 8px;
      min-height: 520px;
    }
    .reader-edit-raw {
      flex: 1 1 auto;
      max-height: 68vh;
      overflow-y: auto;
      padding: 14px;
      border: 1px solid var(--reader-border);
      border-radius: 8px;
      background: var(--reader-note-bg);
      font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
      font-size: var(--reader-font-size, 16px);
      line-height: 1.7;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .reader-edit-textarea {
      flex: 1 1 auto;
      min-height: 480px;
      max-height: 68vh;
      width: 100%;
      box-sizing: border-box;
      resize: vertical;
      padding: 14px;
      border: 1px solid var(--reader-border);
      border-radius: 8px;
      background: var(--reader-bg);
      color: var(--reader-fg);
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: max(14px, calc(var(--reader-font-size, 16px) - 2px));
      line-height: 1.6;
    }
    .reader-edit-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .reader-crdt-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 6px 10px;
      border-radius: 8px;
      border: 1px solid var(--reader-border);
      background: var(--reader-note-bg);
      font-size: 0.78rem;
    }
    .reader-crdt-status {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-weight: 600;
    }
    .reader-crdt-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: #9ca3af;
      display: inline-block;
    }
    .reader-crdt-dot.live { background: #3fb950; }
    .reader-crdt-dot.connecting { background: #e5a93c; }
    .reader-crdt-dot.readonly { background: #60a5fa; }
    .reader-crdt-peers {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
    }
    .reader-peer-chip {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--reader-border);
      background: var(--reader-bg);
      font-size: 0.75rem;
    }
    .reader-peer-swatch {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      display: inline-block;
    }
      padding: 8px 10px;
      border: 1px solid var(--reader-border);
      border-radius: 8px;
      background: var(--reader-note-bg);
      font-size: 0.85rem;
    }
    .reader-inspector {
      background: var(--bg-surface, #171c26);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 12px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .reader-panel-section {
      border-top: 1px solid var(--border-subtle, rgba(232, 236, 244, 0.08));
      padding-top: 12px;
    }
    .reader-panel-section:first-child {
      border-top: 0;
      padding-top: 0;
    }
    .reader-panel-title {
      font-size: 0.78rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-secondary, #a4aec0);
      margin: 0 0 8px;
    }
    .reader-metrics-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
    }
    .reader-metric {
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-subtle, rgba(232, 236, 244, 0.08));
      border-radius: 7px;
      padding: 8px 10px;
    }
    .reader-metric-label {
      font-size: 0.74rem;
      color: var(--text-secondary, #a4aec0);
    }
    .reader-metric-val {
      font-size: 1rem;
      font-weight: 600;
      margin-top: 2px;
    }
    .reader-badge {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.76rem;
      font-weight: 600;
      border: 1px solid transparent;
    }
    .reader-badge-pass {
      background: var(--status-pass-dim, rgba(63, 185, 122, 0.15));
      color: var(--status-pass, #3fb97a);
      border-color: rgba(63, 185, 122, 0.4);
    }
    .reader-badge-heal {
      background: var(--status-warn-dim, rgba(229, 169, 60, 0.15));
      color: var(--status-warn, #e5a93c);
      border-color: rgba(229, 169, 60, 0.4);
    }
    .reader-badge-flag {
      background: var(--status-fail-dim, rgba(224, 93, 111, 0.15));
      color: var(--status-fail, #e05d6f);
      border-color: rgba(224, 93, 111, 0.4);
    }
    .reader-badge-info {
      background: var(--accent-blue-dim, rgba(92, 156, 230, 0.15));
      color: var(--accent-blue, #5c9ce6);
      border-color: rgba(92, 156, 230, 0.35);
    }
    .reader-issue-list {
      margin: 0;
      padding-left: 18px;
      font-size: 0.84rem;
      display: flex;
      flex-direction: column;
      gap: 5px;
    }
    .reader-chip-list {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .reader-chip {
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 6px;
      padding: 3px 8px;
      font-size: 0.78rem;
    }
    .reader-empty {
      background: var(--bg-surface, #171c26);
      border: 1px dashed var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 12px;
      padding: 48px 24px;
      text-align: center;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 12px;
    }
    .reader-tts-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
      padding: 10px 14px;
      background: var(--bg-surface, #171c26);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 10px;
      font-size: 0.84rem;
    }
    .reader-tts-active {
      background: rgba(92, 156, 230, 0.14);
      box-shadow: -3px 0 0 var(--reader-box-accent, #5c9ce6);
      border-radius: 4px;
      padding: 4px 8px;
      margin-left: -8px;
      margin-right: -8px;
      transition: background-color 0.2s ease;
    }
    .reader-lib-list {
      display: flex;
      flex-direction: column;
      gap: 7px;
      max-height: 220px;
      overflow-y: auto;
    }
    .reader-lib-item {
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-subtle, rgba(232, 236, 244, 0.08));
      border-radius: 7px;
      padding: 7px 9px;
      font-size: 0.8rem;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .reader-lib-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
    }
    .reader-lib-link {
      background: none;
      border: 0;
      padding: 0;
      color: var(--accent-blue, #5c9ce6);
      font-weight: 600;
      font-size: 0.8rem;
      cursor: pointer;
      text-align: left;
    }
    .reader-lib-link:hover {
      text-decoration: underline;
    }
    .reader-lib-del {
      background: none;
      border: 0;
      color: var(--text-secondary, #a4aec0);
      cursor: pointer;
      font-size: 0.85rem;
      padding: 0 4px;
      line-height: 1;
    }
    .reader-lib-del:hover {
      color: #f87171;
    }
    .reader-diff-box {
      max-height: 360px;
      overflow-y: auto;
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 8px;
      background: var(--bg-input, #11151d);
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: 0.8rem;
      line-height: 1.5;
    }
    .reader-diff-line {
      padding: 2px 10px;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .reader-diff-add {
      background: rgba(63, 185, 122, 0.14);
      color: #7ee787;
    }
    .reader-diff-del {
      background: rgba(224, 93, 111, 0.15);
      color: #ffa198;
    }
    .reader-diff-hunk {
      background: rgba(92, 156, 230, 0.12);
      color: #79c0ff;
      font-weight: 600;
    }
    .reader-diff-split {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }
    .reader-diff-pane {
      max-height: 360px;
      overflow-y: auto;
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 8px;
      background: var(--bg-input, #11151d);
      padding: 10px;
      font-size: 0.82rem;
      line-height: 1.55;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .reader-replace-list {
      max-height: 280px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .reader-replace-item {
      padding: 8px 10px;
      border-radius: 6px;
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      font-size: 0.82rem;
    }
    .reader-replace-snippet {
      margin-top: 4px;
      padding: 4px 8px;
      border-left: 2px solid var(--accent-blue, #5c9ce6);
      color: var(--text-secondary, #a4aec0);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .reader-collab-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 10px;
      border-radius: 999px;
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      font-size: 0.78rem;
      color: var(--text-secondary, #a4aec0);
      white-space: nowrap;
    }
    .reader-collab-dot {
      width: 7px;
      height: 7px;
      border-radius: 999px;
      background: #3fb97a;
      display: inline-block;
      flex-shrink: 0;
    }
    .reader-collab-dot.editing {
      background: #e5a93c;
    }
    .reader-update-banner {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 10px;
      padding: 9px 14px;
      border-radius: 8px;
      background: rgba(92, 156, 230, 0.15);
      border: 1px solid rgba(92, 156, 230, 0.45);
      color: var(--text-primary, #e8ecf4);
      font-size: 0.85rem;
    }
    .reader-stage[dir="rtl"] .reader-prose {
      direction: rtl;
      text-align: right;
    }
    .reader-stage[dir="rtl"] .reader-system-box {
      border-left: 0;
      border-right: 3px solid var(--reader-box-accent);
    }
    .reader-stage[dir="rtl"] .reader-footnotes-card {
      direction: rtl;
      text-align: right;
    }
    .reader-split-en[dir="rtl"],
    .reader-edit-textarea[dir="rtl"] {
      direction: rtl;
      text-align: right;
    }
    .reader-illustration {
      margin: 1.4em auto;
      text-align: center;
    }
    .reader-illustration img {
      max-width: 100%;
      max-height: 540px;
      border-radius: 8px;
      border: 1px solid var(--reader-border);
      background: var(--reader-note-bg);
    }
    .reader-illustration figcaption {
      margin-top: 6px;
      font-size: 0.84rem;
      color: var(--reader-muted);
      font-family: system-ui, -apple-system, sans-serif;
    }
    .reader-illustrations-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
      gap: 12px;
      max-height: 60vh;
      overflow-y: auto;
    }
    .reader-ill-card {
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 8px;
      padding: 8px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      font-size: 0.8rem;
    }
    .reader-ill-card img {
      width: 100%;
      height: 160px;
      object-fit: cover;
      border-radius: 6px;
    }
    .reader-rev-list,
    .reader-comment-list {
      display: flex;
      flex-direction: column;
      gap: 8px;
      max-height: 48vh;
      overflow-y: auto;
    }
    .reader-rev-item,
    .reader-comment-item {
      padding: 10px 12px;
      border-radius: 8px;
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      font-size: 0.84rem;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .reader-workspace.is-focus {
      grid-template-columns: 1fr;
    }
    .reader-progress-track {
      height: 3px;
      width: 100%;
      background: rgba(148, 163, 184, 0.16);
      border-radius: 999px;
      overflow: hidden;
      margin-bottom: 18px;
    }
    .reader-progress-fill {
      height: 100%;
      width: 0%;
      background: var(--reader-box-accent, #5c9ce6);
      transition: width 0.1s linear;
    }
    .reader-bottom-nav {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      margin: 28px auto 0;
      padding-top: 18px;
      border-top: 1px solid var(--reader-border);
      max-width: 70ch;
      font-family: system-ui, -apple-system, sans-serif;
    }
    .reader-comment-item.resolved {
      opacity: 0.68;
      border-style: dashed;
    }
    .reader-sel-popover {
      position: fixed;
      z-index: 60;
      display: none;
      align-items: center;
      gap: 4px;
      padding: 5px;
      background: var(--bg-surface, #171c26);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.24));
      border-radius: 9px;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);
    }
    .reader-sel-popover.visible {
      display: inline-flex;
    }
    .reader-sel-btn {
      background: var(--bg-elevated, #222938);
      color: var(--text-primary, #e8ecf4);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 6px;
      padding: 5px 9px;
      font-size: 0.78rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      transition: background 0.15s ease, border-color 0.15s ease;
    }
    .reader-sel-btn:hover:not(:disabled) {
      background: var(--bg-hover, #2a3346);
      border-color: var(--accent-blue, #5c9ce6);
    }
    .reader-sel-btn:disabled {
      opacity: 0.45;
      cursor: not-allowed;
    }
    .reader-sel-btn-primary {
      background: var(--accent-blue, #5c9ce6);
      border-color: var(--accent-blue, #5c9ce6);
      color: #ffffff;
    }
    .reader-sel-btn-primary:hover:not(:disabled) {
      filter: brightness(1.08);
    }
    .reader-prompt-stats {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .reader-prompt-pre {
      max-height: 240px;
      overflow: auto;
      padding: 10px 12px;
      border-radius: 8px;
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: 0.78rem;
      line-height: 1.5;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      margin: 0;
    }
  `;
  document.head.appendChild(style);
}

function getStoredSetting(key, fallback, validator) {
  try {
    const val = localStorage.getItem(key);
    if (val !== null && (!validator || validator(val))) return val;
  } catch {
    // Ignore storage access restrictions
  }
  return fallback;
}

function setStoredSetting(key, value) {
  try {
    localStorage.setItem(key, String(value));
  } catch {
    // Ignore storage access restrictions
  }
}

function normalizeBooksList(payload) {
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload?.books)) return payload.books;
  if (Array.isArray(payload?.items)) return payload.items;
  return [];
}

function normalizeChaptersList(payload) {
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload?.chapters)) return payload.chapters;
  return [];
}

function splitParagraphs(text) {
  const normalized = String(text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
  if (!normalized) return [];
  return normalized.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
}

function computeBodyWordsAndRatio(translation, hanziCount) {
  const lines = String(translation || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
  const body = lines.length > 0 && lines[0].trimStart().startsWith("## ")
    ? lines.slice(1).join("\n").trim()
    : lines.join("\n").trim();
  const matches = body.match(WORD_RE);
  const words = matches ? matches.length : 0;
  const hc = Number(hanziCount) || 0;
  const ratio = hc > 0 ? words / hc : 1.0;
  return { words, ratio };
}

function extractHeadingAndBody(chapter) {
  const index = chapter?.index ?? "";
  const sourceTitle = String(chapter?.source_title || "").trim();
  const raw = String(chapter?.translation || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
  const lines = raw ? raw.split("\n") : [];
  if (lines.length > 0) {
    const m = lines[0].trim().match(CHAPTER_HEADING_RE);
    if (m) {
      return {
        heading: m[1].trim(),
        body: lines.slice(1).join("\n").trim(),
      };
    }
  }
  const fallbackTitle = sourceTitle ? `Chapter ${index}: ${sourceTitle}` : `Chapter ${index}`;
  return { heading: fallbackTitle, body: raw };
}

function getChapterShortTitle(chapter) {
  if (chapter?.en_title) return String(chapter.en_title).trim();
  const { heading } = extractHeadingAndBody(chapter);
  const cleaned = heading.replace(/^Chapter\s+\d+\s*[:：—–\-]?\s*/i, "").trim();
  if (cleaned) return cleaned;
  return String(chapter?.source_title || `Chapter ${chapter?.index ?? ""}`).trim();
}

function statusShortLabel(status) {
  if (status === "passed_first_try") return "passed";
  if (status === "auto_healed") return "auto-healed";
  if (status === "flagged") return "flagged";
  return status || "unknown";
}

function statusBadgeHtml(status) {
  if (status === "passed_first_try") {
    return `<span class="reader-badge reader-badge-pass">Passed 1st Try</span>`;
  }
  if (status === "auto_healed") {
    return `<span class="reader-badge reader-badge-heal">Auto-Healed</span>`;
  }
  if (status === "flagged") {
    return `<span class="reader-badge reader-badge-flag">Flagged</span>`;
  }
  return `<span class="reader-badge reader-badge-info">${escapeHtml(String(status || "Unknown"))}</span>`;
}

function ratioClassColor(ratio, hanziCount) {
  const hc = Number(hanziCount) || 0;
  const minRatio = hc >= 400 ? 0.58 : 0.38;
  if (ratio < 0.38 && hc >= 100) return "#f85149";
  if (ratio < minRatio && hc >= 100) return "#d29922";
  return "#3fb950";
}

function prepareChapterFootnotes(body, structuredNotes) {
  const footnotes = [];
  const usedIds = new Set();

  const allocId = (preferred = "") => {
    const num = String(footnotes.length + 1);
    const cand = String(preferred || "").trim();
    let fnId = cand && /^[A-Za-z][A-Za-z0-9_.:-]*$/.test(cand) && !usedIds.has(cand) ? cand : "";
    if (!fnId) {
      let suffix = footnotes.length + 1;
      fnId = `fn-${suffix}`;
      while (usedIds.has(fnId)) {
        suffix += 1;
        fnId = `fn-${suffix}`;
      }
    }
    usedIds.add(fnId);
    return { id: fnId, num };
  };

  let workingBody = String(body || "").replace(INLINE_TL_RE, (_m, rawNote) => {
    const noteText = String(rawNote || "").trim();
    if (!noteText) return "";
    const { id, num } = allocId();
    const tokenIdx = footnotes.length;
    footnotes.push({ id, num, note: noteText, anchor_text: "" });
    return `${TL_TOKEN_PREFIX}${tokenIdx}${TL_TOKEN_SUFFIX}`;
  });

  if (Array.isArray(structuredNotes)) {
    for (const item of structuredNotes) {
      if (!item || typeof item !== "object") continue;
      const noteText = String(item.note || "").trim();
      if (!noteText) continue;
      const { id, num } = allocId(item.id);
      const tokenIdx = footnotes.length;
      const anchor = String(item.anchor_text || "").trim();
      footnotes.push({ id, num, note: noteText, anchor_text: anchor });
      const placeholder = `${TL_TOKEN_PREFIX}${tokenIdx}${TL_TOKEN_SUFFIX}`;

      let inserted = false;
      if (anchor) {
        const escapedAnchor = anchor.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const anchorRe = new RegExp(escapedAnchor, "i");
        const match = anchorRe.exec(workingBody);
        if (match) {
          const pos = match.index + match[0].length;
          workingBody = workingBody.slice(0, pos) + placeholder + workingBody.slice(pos);
          inserted = true;
        }
      }
      if (!inserted) {
        workingBody = workingBody.trim() ? `${workingBody.trimEnd()}${placeholder}` : placeholder;
      }
    }
  }

  return { workingBody, footnotes };
}

function formatInlineMarkup(text, footnotes) {
  let htmlText = escapeHtml(String(text || ""));
  htmlText = htmlText.replace(BOLD_RE, "<strong>$1</strong>");
  htmlText = htmlText.replace(ITALIC_RE, "<em>$1</em>");
  htmlText = htmlText.replace(TL_TOKEN_RE, (_m, rawIdx) => {
    const idx = Number(rawIdx);
    const fn = footnotes[idx];
    if (!fn) return "";
    return `<button type="button" class="reader-tl-ref" data-fn-id="${escapeHtml(fn.id)}" title="${escapeHtml(fn.note)}"><sup>[${escapeHtml(fn.num)}]</sup></button>`;
  });
  return htmlText;
}

function isSystemLine(line) {
  const trimmed = line.trim();
  if (!trimmed) return false;
  if (INLINE_TL_RE.test(trimmed)) {
    INLINE_TL_RE.lastIndex = 0;
    return false;
  }
  INLINE_TL_RE.lastIndex = 0;
  return SYSTEM_LINE_RE.test(trimmed) || /^\[System(?:\s+[^\]]*)?\]\s*:/i.test(trimmed);
}

function renderReadingBodyHtml(body, footnotes, activeTtsIndex = -1) {
  const blocks = splitParagraphs(body);
  if (blocks.length === 0) {
    return `<p class="reader-muted"><em>No translated content available for this chapter yet.</em></p>`;
  }

  const out = [];
  let pendingSystemLines = [];
  let pendingSysBodyPara = 1;
  let paraIdx = 1; // 0 is reserved for chapter heading

  const flushSystemBox = () => {
    if (pendingSystemLines.length === 0) return;
    const ttsCls = activeTtsIndex === paraIdx ? " reader-tts-active" : "";
    out.push(`<div class="reader-system-box${ttsCls}" data-tts-para="${paraIdx}" data-body-para="${pendingSysBodyPara}" data-pane="target">`);
    for (const sysLine of pendingSystemLines) {
      out.push(`<p>${formatInlineMarkup(sysLine, footnotes)}</p>`);
    }
    out.push(`</div>`);
    pendingSystemLines = [];
    paraIdx += 1;
  };

  for (let blockIdx = 0; blockIdx < blocks.length; blockIdx += 1) {
    const block = blocks[blockIdx];
    const bodyParaNum = blockIdx + 1;
    const subLines = block.split("\n").map((ln) => ln.trim()).filter(Boolean);
    if (subLines.length > 0 && subLines.every((ln) => isSystemLine(ln))) {
      if (pendingSystemLines.length === 0) {
        pendingSysBodyPara = bodyParaNum;
      }
      pendingSystemLines.push(...subLines);
      continue;
    }
    flushSystemBox();

    if (SCENE_BREAK_RE.test(block)) {
      out.push(`<hr class="reader-scene-break">`);
      continue;
    }

    const renderedLines = subLines.map((ln) => formatInlineMarkup(ln, footnotes)).join("<br>");
    const ttsCls = activeTtsIndex === paraIdx ? ` class="reader-tts-active"` : "";
    out.push(`<p${ttsCls} data-tts-para="${paraIdx}" data-body-para="${bodyParaNum}" data-pane="target">${renderedLines}</p>`);
    paraIdx += 1;
  }
  flushSystemBox();

  return out.join("\n");
}

function cleanSpeechText(text) {
  return String(text || "")
    .replace(TL_TOKEN_RE, "")
    .replace(INLINE_TL_RE, "")
    .replace(BOLD_RE, "$1")
    .replace(ITALIC_RE, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

function extractSpeakableParagraphs(chapter) {
  if (!chapter) return [];
  const { heading, body } = extractHeadingAndBody(chapter);
  const prep = prepareChapterFootnotes(body, chapter.tl_notes);
  const blocks = splitParagraphs(prep.workingBody);
  const result = [];
  const cleanHead = cleanSpeechText(heading);
  if (cleanHead) {
    result.push(cleanHead);
  } else {
    result.push(`Chapter ${chapter.index ?? ""}`);
  }

  let pendingSystemLines = [];
  const flushSys = () => {
    if (pendingSystemLines.length === 0) return;
    const joined = pendingSystemLines.map(cleanSpeechText).filter(Boolean).join(". ");
    result.push(joined || "System notice.");
    pendingSystemLines = [];
  };

  for (const block of blocks) {
    const subLines = block.split("\n").map((ln) => ln.trim()).filter(Boolean);
    if (subLines.length > 0 && subLines.every((ln) => isSystemLine(ln))) {
      pendingSystemLines.push(...subLines);
      continue;
    }
    flushSys();
    if (SCENE_BREAK_RE.test(block)) continue;
    const cleaned = cleanSpeechText(subLines.join(" "));
    result.push(cleaned);
  }
  flushSys();
  return result;
}

function normalizeLibraryRecord(payload, slug) {
  const empty = { current_chapter: null, bookmarks: [], highlights: [] };
  if (!payload || !slug) return empty;
  let rec = null;

  if (Array.isArray(payload)) {
    rec = payload.find((item) => item?.slug === slug) || null;
  } else if (typeof payload === "object") {
    const list =
      (Array.isArray(payload.books) && payload.books) ||
      (Array.isArray(payload.items) && payload.items) ||
      (Array.isArray(payload.entries) && payload.entries) ||
      (Array.isArray(payload.library) && payload.library) ||
      null;
    if (list) {
      rec = list.find((item) => item?.slug === slug) || null;
    } else if (payload.books && typeof payload.books === "object") {
      rec = payload.books[slug] || null;
    } else if (payload.library && typeof payload.library === "object") {
      rec = payload.library[slug] || null;
    } else if (payload[slug] && typeof payload[slug] === "object") {
      rec = payload[slug];
    } else if (payload.slug === slug) {
      rec = payload;
    }
  }

  if (!rec || typeof rec !== "object") return empty;
  const bookmarksRaw = Array.isArray(rec.bookmarks) ? rec.bookmarks : [];
  const highlightsRaw = Array.isArray(rec.highlights) ? rec.highlights : [];

  const bookmarks = bookmarksRaw.map((b, i) => {
    if (typeof b === "number" || typeof b === "string") {
      const chIdx = Number(b);
      return { id: String(chIdx), chapter_index: chIdx, label: `Chapter ${chIdx}`, note: "" };
    }
    const chIdx = Number(b?.chapter_index ?? b?.chapter ?? b?.index ?? 0);
    return {
      id: String(b?.id ?? b?.bookmark_id ?? chIdx ?? i),
      chapter_index: chIdx,
      label: String(b?.label || b?.title || `Chapter ${chIdx}`),
      note: String(b?.note || ""),
      created_at: String(b?.created_at || ""),
    };
  });

  const highlights = highlightsRaw.map((h, i) => ({
    id: String(h?.id ?? h?.highlight_id ?? i),
    chapter_index: Number(h?.chapter_index ?? h?.chapter ?? h?.index ?? 0),
    text: String(h?.text ?? h?.quote ?? ""),
    note: String(h?.note || ""),
    created_at: String(h?.created_at || ""),
  }));

  return {
    current_chapter: rec.current_chapter != null ? Number(rec.current_chapter) : null,
    bookmarks,
    highlights,
  };
}

function buildFallbackDiffLines(oldText, newText) {
  const a = String(oldText || "").replace(/\r\n/g, "\n").split("\n");
  const b = String(newText || "").replace(/\r\n/g, "\n").split("\n");
  const lines = [];
  const maxLen = Math.max(a.length, b.length);
  for (let i = 0; i < maxLen; i += 1) {
    const al = a[i];
    const bl = b[i];
    if (al === bl) {
      if (al !== undefined) lines.push(` ${al}`);
    } else {
      if (al !== undefined) lines.push(`-${al}`);
      if (bl !== undefined) lines.push(`+${bl}`);
    }
  }
  return lines;
}

function renderFootnotesSection(footnotes, activeFnId) {
  if (!footnotes || footnotes.length === 0) return "";
  return `
    <section class="reader-footnotes-card" id="reader-footnotes-section">
      <h3>Translator's Notes (${footnotes.length})</h3>
      ${footnotes
        .map((fn) => {
          const isActive = activeFnId && activeFnId === fn.id;
          return `
            <div class="reader-footnote-item${isActive ? " active" : ""}" data-footnote-id="${escapeHtml(fn.id)}">
              <strong>[${escapeHtml(fn.num)}]</strong>
              ${fn.anchor_text ? `<em>${escapeHtml(fn.anchor_text)}</em> — ` : ""}
              <span>${escapeHtml(fn.note)}</span>
            </div>
          `;
        })
        .join("")}
    </section>
  `;
}

function renderBilingualHtml(chapter, footnotes, isRtl = false) {
  const { heading, body } = extractHeadingAndBody(chapter);
  const cleanBody = body.replace(TL_TOKEN_RE, "");
  const zhTitle = String(chapter?.source_title || "").trim();
  const zhParagraphs = splitParagraphs(chapter?.raw_text || "");
  const enParagraphs = splitParagraphs(cleanBody);
  const rowCount = Math.max(zhParagraphs.length, enParagraphs.length);
  const rtlAttr = isRtl ? ' dir="rtl"' : "";

  const rows = [];
  for (let i = 0; i < rowCount; i += 1) {
    const zhPara = zhParagraphs[i] || "";
    const enPara = enParagraphs[i] || "";
    rows.push(`
      <div class="reader-split-row">
        <div class="reader-split-zh"${zhPara ? ` data-body-para="${i + 1}" data-pane="source"` : ""}>
          <span class="reader-split-idx">${i + 1}</span>${zhPara ? escapeHtml(zhPara).replace(/\n/g, "<br>") : '<span style="opacity:0.4">—</span>'}
        </div>
        <div class="reader-split-en"${rtlAttr}${enPara ? ` data-body-para="${i + 1}" data-pane="target"` : ""}>
          <span class="reader-split-idx">${i + 1}</span>${enPara ? formatInlineMarkup(enPara, footnotes).replace(/\n/g, "<br>") : '<span style="opacity:0.4">—</span>'}
        </div>
      </div>
    `);
  }

  return `
    <div class="reader-split-header">
      <div>
        <strong>${escapeHtml(zhTitle || `Chapter ${chapter?.index ?? ""}`)}</strong>
        <span style="margin:0 8px;">|</span>
        <strong>${escapeHtml(heading)}</strong>
      </div>
      <div>ZH: ${zhParagraphs.length} paras &nbsp;|&nbsp; EN: ${enParagraphs.length} paras</div>
    </div>
    ${
      rowCount === 0
        ? `<p><em>No raw or translated paragraphs available for side-by-side comparison.</em></p>`
        : `<div class="reader-split-grid">${rows.join("")}</div>`
    }
  `;
}

function renderContextChips(label, items) {
  if (!Array.isArray(items) || items.length === 0) return "";
  return `
    <div style="margin-bottom: 8px;">
      <div style="font-size: 0.76rem; color: var(--text-secondary, #8b949e); margin-bottom: 4px;">${escapeHtml(label)}</div>
      <div class="reader-chip-list">
        ${items.map((item) => `<span class="reader-chip">${escapeHtml(typeof item === "string" ? item : JSON.stringify(item))}</span>`).join("")}
      </div>
    </div>
  `;
}

export async function render(container, params = {}) {
  ensureStyles();

  const ttsSupported =
    typeof window !== "undefined" &&
    "speechSynthesis" in window &&
    typeof window.SpeechSynthesisUtterance === "function";

  const storedRate = Number(getStoredSetting(STORAGE_TTS_RATE_KEY, "1.0", (v) => Number(v) >= 0.8 && Number(v) <= 2.0));

  const state = {
    books: [],
    slug: params?.slug || store?.getSelectedSlug?.() || "",
    chapters: [],
    currentIndex: params?.chapter !== undefined && params?.chapter !== null && params?.chapter !== ""
      ? Number(params.chapter)
      : null,
    currentChapter: null,
    filterStatus: "all",
    searchQuery: "",
    viewMode: getStoredSetting(STORAGE_MODE_KEY, "reading", (v) => VALID_MODES.has(v)),
    theme: getStoredSetting(STORAGE_THEME_KEY, "dark", (v) => VALID_THEMES.has(v)),
    fontSize: Number(getStoredSetting(STORAGE_FONT_SIZE_KEY, "18", (v) => Number(v) >= 14 && Number(v) <= 24)),
    focusMode: getStoredSetting(STORAGE_FOCUS_KEY, "0") === "1",
    activeFnId: "",
    draftText: "",
    dirty: false,
    saving: false,
    exporting: false,
    noTranslation: false,
    loadingChapter: false,
    disposed: false,
    // v4.0 TTS Audiobook state
    ttsSupported,
    ttsOpen: false,
    ttsStatus: "idle", // "idle" | "playing" | "paused"
    ttsParaIndex: 0,
    ttsVoices: [],
    ttsVoiceUri: getStoredSetting(STORAGE_TTS_VOICE_KEY, ""),
    ttsRate: Number.isFinite(storedRate) ? storedRate : 1.0,
    ttsAutoChapter: getStoredSetting(STORAGE_TTS_AUTO_KEY, "1") !== "0",
    ttsGen: 0,
    // v4.0 Library bookmarks & highlights
    library: { current_chapter: null, bookmarks: [], highlights: [] },
    lastSelectedText: "",
    // v6.0 OCC, Collab SSE, RTL & Illustrations
    chapterVersion: 1,
    bookDetail: null,
    illustrations: [],
    presence: [],
    remoteChapterUpdate: null,
    localSavedVersions: new Set(),
    // v7.0 True CRDT WebSocket co-editing
    crdtStatus: "disconnected",
    crdtSiteId: "",
    crdtEpoch: 1,
    crdtReadonly: false,
    crdtPeers: [],
  };

  let collabSource = null;
  let presenceTimer = null;
  let crdtWs = null;
  let crdtDoc = null;
  let crdtWsTarget = "";
  let crdtCursorTimer = null;
  let crdtPingTimer = null;
  let pendingWsSaveResolve = null;
  let pendingWsSaveReject = null;
  let activeSelection = null;
  let selChangeTimer = null;

  function getSourceLangForCalques() {
    const raw = String(
      state.currentChapter?.source_lang ||
      state.bookDetail?.source_lang ||
      state.bookDetail?.meta?.source_lang ||
      "zh"
    ).trim().toLowerCase();
    if (raw === "ja" || raw === "jp") return "ja";
    if (raw === "ko" || raw === "kr") return "ko";
    return "zh";
  }

  function getTargetLang() {
    const chLang = state.currentChapter?.target_lang;
    const detLang =
      state.bookDetail?.target_lang ||
      state.bookDetail?.meta?.target_lang ||
      state.bookDetail?.translated_meta?.target_lang;
    const bookObj = state.books.find((b) => b.slug === state.slug);
    const listLang = bookObj?.target_lang || bookObj?.meta?.target_lang;
    return String(chLang || detLang || listLang || "en").trim().toLowerCase();
  }

  function isRtlTarget() {
    const code = getTargetLang().split("-")[0];
    return RTL_LANGS.has(code);
  }

  function renderCollabPillHtml() {
    const active = (state.presence || []).filter((p) => {
      if (!p || typeof p !== "object") return false;
      if (!state.slug) return true;
      return !p.slug || p.slug === state.slug;
    });
    if (active.length === 0) {
      return `<span id="reader-collab-pill" class="reader-collab-pill" title="Live collaboration connected"><span class="reader-collab-dot"></span><span>Solo</span></span>`;
    }
    const anyEditing = active.some(
      (p) => p.editing && (p.chapter_index == null || Number(p.chapter_index) === Number(state.currentIndex))
    );
    const tooltip = active
      .map((p) => {
        const name = p.display_name || p.user_id || "User";
        const ch = p.chapter_index != null ? `Ch ${p.chapter_index}` : "Book";
        const mode = p.editing ? "editing" : "reading";
        return `${name} — ${ch} (${mode})`;
      })
      .join("\n");
    const summary =
      active.length <= 2
        ? active.map((p) => p.display_name || p.user_id || "User").join(", ")
        : `${active.length} active`;
    return `<span id="reader-collab-pill" class="reader-collab-pill" title="${escapeHtml(tooltip)}"><span class="reader-collab-dot${anyEditing ? " editing" : ""}"></span><span>👥 ${escapeHtml(summary)}</span></span>`;
  }

  function updateCollabPillDom() {
    const existing = container.querySelector("#reader-collab-pill");
    if (!existing) return;
    const tmp = document.createElement("div");
    tmp.innerHTML = renderCollabPillHtml();
    const nextEl = tmp.firstElementChild;
    if (nextEl) existing.replaceWith(nextEl);
  }

  function renderUpdateBannerHtml() {
    const upd = state.remoteChapterUpdate;
    if (!upd) return "";
    return `
      <div id="reader-update-banner" class="reader-update-banner" role="status">
        <span>
          <strong>Chapter ${escapeHtml(String(state.currentIndex))}</strong> was updated to
          <strong>v${escapeHtml(String(upd.version))}</strong> by <strong>${escapeHtml(upd.editor || "another editor")}</strong>.
        </span>
        <div class="reader-toolbar-group">
          <button type="button" class="reader-btn reader-btn-primary" id="reader-reload-latest-btn">Reload Latest</button>
          <button type="button" class="reader-btn" id="reader-dismiss-update-btn">Dismiss</button>
        </div>
      </div>
    `;
  }

  function updateRemoteBannerDom() {
    const slot = container.querySelector("#reader-update-banner-slot");
    if (!slot) return;
    slot.innerHTML = renderUpdateBannerHtml();
    slot.querySelector("#reader-reload-latest-btn")?.addEventListener("click", () => {
      state.remoteChapterUpdate = null;
      loadChapterDetail(state.currentIndex, false);
    });
    slot.querySelector("#reader-dismiss-update-btn")?.addEventListener("click", () => {
      state.remoteChapterUpdate = null;
      updateRemoteBannerDom();
    });
  }

  function renderCrdtBarHtml() {
    const statusMap = {
      live: { label: "Live CRDT Sync", cls: "live" },
      connecting: { label: "Connecting CRDT...", cls: "connecting" },
      readonly: { label: "Live CRDT (Read-Only)", cls: "readonly" },
      disconnected: { label: "Local Draft (CRDT Offline)", cls: "" },
    };
    const info = statusMap[state.crdtStatus] || statusMap.disconnected;
    const peers = Array.isArray(state.crdtPeers) ? state.crdtPeers : [];
    const peerHtml = peers.map((p) => {
      const isSelf = p.site_id && p.site_id === state.crdtSiteId;
      const name = String(p.display_name || p.user_id || "Editor") + (isSelf ? " (you)" : "");
      const color = String(p.color || "#60a5fa");
      const pos = Number.isFinite(Number(p.cursor_start)) && Number(p.cursor_start) >= 0
        ? ` @${Number(p.cursor_start)}`
        : "";
      return `<span class="reader-peer-chip" title="${escapeHtml(name + (p.readonly ? " [read-only]" : ""))}"><span class="reader-peer-swatch" style="background:${escapeHtml(color)};"></span><span>${escapeHtml(name + pos)}</span></span>`;
    }).join("");
    return `
      <div id="reader-crdt-bar" class="reader-crdt-bar">
        <span class="reader-crdt-status">
          <span class="reader-crdt-dot ${info.cls}"></span>
          <span>${escapeHtml(info.label)}</span>
        </span>
        <div class="reader-crdt-peers">${peerHtml || `<span style="color:var(--reader-muted);">No peers in room</span>`}</div>
      </div>
    `;
  }

  function updateCrdtBarDom() {
    const existing = container.querySelector("#reader-crdt-bar");
    if (!existing) return;
    const tmp = document.createElement("div");
    tmp.innerHTML = renderCrdtBarHtml();
    const nextEl = tmp.firstElementChild;
    if (nextEl) existing.replaceWith(nextEl);
  }

  function refreshEditMetaDom() {
    const { words, ratio } = computeBodyWordsAndRatio(state.draftText, state.currentChapter?.hanzi_count);
    const wordsEl = container.querySelector("#reader-edit-words");
    const ratioEl = container.querySelector("#reader-edit-ratio");
    if (wordsEl) wordsEl.textContent = formatNumber(words);
    if (ratioEl) {
      ratioEl.textContent = ratio.toFixed(3);
      ratioEl.style.color = ratioClassColor(ratio, state.currentChapter?.hanzi_count);
    }
    const verEl = container.querySelector("#reader-edit-version-label");
    if (verEl) verEl.textContent = `Translation (v${state.chapterVersion})`;
    const dirtyEl = container.querySelector("#reader-edit-dirty-badge");
    if (dirtyEl) dirtyEl.style.display = state.dirty ? "inline-flex" : "none";
    const resetBtn = container.querySelector("#reader-edit-reset");
    if (resetBtn) resetBtn.disabled = !state.dirty || state.saving || state.crdtReadonly;
    const saveBtn = container.querySelector("#reader-edit-save");
    if (saveBtn) saveBtn.disabled = state.saving || state.crdtReadonly;
  }

  function disconnectCrdtWs() {
    if (crdtCursorTimer) {
      clearTimeout(crdtCursorTimer);
      crdtCursorTimer = null;
    }
    if (crdtPingTimer) {
      clearInterval(crdtPingTimer);
      crdtPingTimer = null;
    }
    if (pendingWsSaveReject) {
      pendingWsSaveReject(new Error("WebSocket disconnected"));
      pendingWsSaveResolve = null;
      pendingWsSaveReject = null;
    }
    if (crdtWs) {
      try {
        crdtWs.close(1000, "Leaving editor");
      } catch {
        // Ignore close error
      }
      crdtWs = null;
    }
    crdtDoc = null;
    crdtWsTarget = "";
    state.crdtStatus = "disconnected";
    state.crdtSiteId = "";
    state.crdtReadonly = false;
    state.crdtPeers = [];
    updateCrdtBarDom();
  }

  function sendCrdtCursorNow() {
    if (!crdtWs || crdtWs.readyState !== WebSocket.OPEN) return;
    const ta = container.querySelector("#reader-edit-textarea");
    if (!ta) return;
    try {
      crdtWs.send(JSON.stringify({
        type: "cursor",
        start: Number(ta.selectionStart || 0),
        end: Number(ta.selectionEnd || 0),
      }));
    } catch {
      // Ignore send failure
    }
  }

  function scheduleCrdtCursor() {
    if (!crdtWs || crdtWs.readyState !== WebSocket.OPEN) return;
    if (crdtCursorTimer) return;
    crdtCursorTimer = setTimeout(() => {
      crdtCursorTimer = null;
      sendCrdtCursorNow();
    }, 90);
  }

  function connectCrdtWs() {
    if (state.disposed || state.viewMode !== "edit" || !state.slug || state.currentIndex == null) {
      disconnectCrdtWs();
      return;
    }
    if (typeof WebSocket === "undefined") return;
    const target = `${state.slug}::${state.currentIndex}`;
    if (crdtWs && crdtWsTarget === target && (crdtWs.readyState === WebSocket.OPEN || crdtWs.readyState === WebSocket.CONNECTING)) {
      return;
    }
    disconnectCrdtWs();
    crdtWsTarget = target;
    state.crdtStatus = "connecting";
    updateCrdtBarDom();

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/api/ws/collab/${encodeURIComponent(state.slug)}/${encodeURIComponent(String(state.currentIndex))}`;
    let ws;
    try {
      ws = new WebSocket(wsUrl);
    } catch {
      state.crdtStatus = "disconnected";
      updateCrdtBarDom();
      return;
    }
    crdtWs = ws;

    ws.onopen = () => {
      if (state.disposed || crdtWs !== ws) return;
      crdtPingTimer = setInterval(() => {
        if (crdtWs === ws && ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ type: "ping" }));
          } catch {
            // Ignore ping error
          }
        }
      }, 25000);
    };

    ws.onmessage = (ev) => {
      if (state.disposed || crdtWs !== ws) return;
      let msg = null;
      try {
        msg = JSON.parse(String(ev.data || "{}"));
      } catch {
        return;
      }
      if (!msg || typeof msg !== "object") return;

      if (msg.type === "init") {
        state.crdtSiteId = String(msg.site_id || "");
        state.crdtEpoch = Number(msg.epoch || 1);
        state.crdtReadonly = Boolean(msg.readonly);
        state.crdtStatus = state.crdtReadonly ? "readonly" : "live";
        state.crdtPeers = Array.isArray(msg.peers) ? msg.peers : [];
        if (Number.isFinite(Number(msg.version))) {
          state.chapterVersion = Number(msg.version);
        }
        crdtDoc = RGADocument.fromSnapshot(msg.snapshot || { clock: 0, nodes: [] }, state.crdtSiteId || "local");
        const crdtText = crdtDoc.text();
        state.draftText = crdtText;
        state.dirty = Boolean(msg.dirty) || crdtText !== String(state.currentChapter?.translation || "");
        const ta = container.querySelector("#reader-edit-textarea");
        if (ta) {
          if (ta.value !== crdtText) ta.value = crdtText;
          ta.readOnly = state.crdtReadonly;
        }
        updateCrdtBarDom();
        refreshEditMetaDom();
      } else if (msg.type === "ops") {
        if (!crdtDoc || Number(msg.epoch || 0) !== Number(state.crdtEpoch || 1)) return;
        if (msg.from && msg.from === state.crdtSiteId) return;
        const ta = container.querySelector("#reader-edit-textarea");
        const hadFocus = Boolean(ta && document.activeElement === ta);
        const startAnchor = ta ? crdtDoc.anchorForOffset(Number(ta.selectionStart || 0)) : null;
        const endAnchor = ta ? crdtDoc.anchorForOffset(Number(ta.selectionEnd || 0)) : null;

        crdtDoc.applyOps(Array.isArray(msg.ops) ? msg.ops : []);
        const nextText = crdtDoc.text();
        state.draftText = nextText;
        state.dirty = nextText !== String(state.currentChapter?.translation || "");
        if (ta) {
          if (ta.value !== nextText) {
            ta.value = nextText;
          }
          if (hadFocus && startAnchor && endAnchor) {
            const nextStart = crdtDoc.offsetForAnchor(startAnchor);
            const nextEnd = crdtDoc.offsetForAnchor(endAnchor);
            try {
              ta.setSelectionRange(nextStart, nextEnd);
            } catch {
              // Ignore selection range error
            }
          }
        }
        refreshEditMetaDom();
      } else if (msg.type === "peer_joined" || msg.type === "peer_left") {
        state.crdtPeers = Array.isArray(msg.peers) ? msg.peers : [];
        updateCrdtBarDom();
      } else if (msg.type === "peer_cursor") {
        const sid = String(msg.site_id || "");
        state.crdtPeers = (state.crdtPeers || []).map((p) => (
          p.site_id === sid
            ? { ...p, cursor_start: Number(msg.cursor_start ?? -1), cursor_end: Number(msg.cursor_end ?? -1) }
            : p
        ));
        updateCrdtBarDom();
      } else if (msg.type === "saved") {
        const newVer = Number(msg.version || state.chapterVersion);
        state.chapterVersion = newVer;
        state.localSavedVersions.add(newVer);
        state.remoteChapterUpdate = null;
        if (state.currentChapter) {
          state.currentChapter.translation = state.draftText;
          state.currentChapter.version = newVer;
        }
        state.dirty = false;
        refreshEditMetaDom();
        updateRemoteBannerDom();
        if (pendingWsSaveResolve) {
          const resolveFn = pendingWsSaveResolve;
          pendingWsSaveResolve = null;
          pendingWsSaveReject = null;
          resolveFn(msg);
        } else {
          showToast?.(`Saved Chapter ${state.currentIndex} v${newVer} by ${msg.editor || "collaborator"}.`, "info");
        }
      } else if (msg.type === "doc_reset") {
        state.crdtEpoch = Number(msg.epoch || (state.crdtEpoch + 1));
        if (Number.isFinite(Number(msg.version))) {
          state.chapterVersion = Number(msg.version);
        }
        crdtDoc = RGADocument.fromSnapshot(msg.snapshot || { clock: 0, nodes: [] }, state.crdtSiteId || "local");
        const nextText = crdtDoc.text();
        state.draftText = nextText;
        if (state.currentChapter) {
          state.currentChapter.translation = nextText;
          state.currentChapter.version = state.chapterVersion;
        }
        state.dirty = false;
        state.remoteChapterUpdate = null;
        const ta = container.querySelector("#reader-edit-textarea");
        if (ta) ta.value = nextText;
        refreshEditMetaDom();
        updateRemoteBannerDom();
        showToast?.(`Chapter ${state.currentIndex} reloaded to v${state.chapterVersion} by ${msg.editor || "collaborator"}.`, "info");
      } else if (msg.type === "error") {
        const errMsg = String(msg.error || "CRDT room error");
        if (pendingWsSaveReject) {
          const rejectFn = pendingWsSaveReject;
          pendingWsSaveResolve = null;
          pendingWsSaveReject = null;
          rejectFn(new Error(errMsg));
        } else {
          showToast?.(errMsg, "warning");
        }
      }
    };

    ws.onclose = () => {
      if (crdtWs !== ws) return;
      if (crdtPingTimer) {
        clearInterval(crdtPingTimer);
        crdtPingTimer = null;
      }
      crdtWs = null;
      crdtDoc = null;
      crdtWsTarget = "";
      state.crdtStatus = "disconnected";
      state.crdtPeers = [];
      updateCrdtBarDom();
    };
  }

  function sendPresenceHeartbeat(leave = false) {
    if (leave) {
      apiPost("/api/collab/presence", { leave: true }).catch(() => {});
      return;
    }
    if (state.disposed) return;
    apiPost("/api/collab/presence", {
      slug: state.slug || "",
      chapter_index: state.currentIndex,
      view: "reader",
      editing: state.viewMode === "edit",
    })
      .then((res) => {
        if (!state.disposed && Array.isArray(res?.presence)) {
          state.presence = res.presence;
          updateCollabPillDom();
        }
      })
      .catch(() => {});
  }

  function connectCollabSse() {
    if (typeof EventSource === "undefined") return;
    try {
      collabSource = new EventSource("/api/collab/events");
      collabSource.addEventListener("presence_update", (ev) => {
        if (state.disposed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          if (Array.isArray(data?.presence)) {
            state.presence = data.presence;
            updateCollabPillDom();
          }
        } catch {
          // Ignore malformed SSE payload
        }
      });
      collabSource.addEventListener("chapter_updated", (ev) => {
        if (state.disposed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          const ver = Number(data?.version || 0);
          if (
            data?.slug === state.slug &&
            Number(data?.index) === Number(state.currentIndex) &&
            ver > Number(state.chapterVersion || 0) &&
            !state.localSavedVersions.has(ver)
          ) {
            state.remoteChapterUpdate = {
              version: ver,
              editor: String(data?.editor || "collaborator"),
            };
            updateRemoteBannerDom();
            showToast?.(
              `Chapter ${state.currentIndex} updated to v${ver} by ${state.remoteChapterUpdate.editor}.`,
              "info"
            );
          }
        } catch {
          // Ignore malformed SSE payload
        }
      });
    } catch {
      collabSource = null;
    }
  }

  function loadTtsVoices() {
    if (!state.ttsSupported) return;
    try {
      const voices = window.speechSynthesis.getVoices() || [];
      const sorted = [...voices].sort((a, b) => {
        const aEn = String(a.lang || "").toLowerCase().startsWith("en") ? 0 : 1;
        const bEn = String(b.lang || "").toLowerCase().startsWith("en") ? 0 : 1;
        if (aEn !== bEn) return aEn - bEn;
        return String(a.name || "").localeCompare(String(b.name || ""));
      });
      state.ttsVoices = sorted;
      if (!state.ttsVoiceUri && sorted.length > 0) {
        const defaultEn = sorted.find((v) => String(v.lang || "").toLowerCase().startsWith("en")) || sorted[0];
        state.ttsVoiceUri = defaultEn.voiceURI || defaultEn.name || "";
      }
    } catch {
      state.ttsVoices = [];
    }
  }

  function onVoicesChanged() {
    loadTtsVoices();
    if (!state.disposed && state.ttsOpen) {
      const sel = container.querySelector("#reader-tts-voice");
      if (sel) {
        sel.innerHTML = renderVoiceOptionsHtml();
      }
    }
  }

  if (state.ttsSupported) {
    loadTtsVoices();
    window.speechSynthesis.addEventListener?.("voiceschanged", onVoicesChanged);
  }

  function renderVoiceOptionsHtml() {
    if (!state.ttsVoices.length) {
      return `<option value="">Default System Voice</option>`;
    }
    return state.ttsVoices
      .map((v) => {
        const uri = v.voiceURI || v.name;
        const selected = uri === state.ttsVoiceUri ? "selected" : "";
        return `<option value="${escapeHtml(uri)}" ${selected}>${escapeHtml(`${v.name} (${v.lang})`)}</option>`;
      })
      .join("");
  }

  function syncTtsDomHighlight() {
    container.querySelectorAll("[data-tts-para]").forEach((el) => {
      const idx = Number(el.getAttribute("data-tts-para"));
      const active = state.ttsStatus !== "idle" && idx === state.ttsParaIndex;
      el.classList.toggle("reader-tts-active", active);
      if (active) {
        el.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    });
    const playBtn = container.querySelector("#reader-tts-play");
    if (playBtn) {
      playBtn.textContent =
        state.ttsStatus === "playing" ? "⏸ Pause" : state.ttsStatus === "paused" ? "▶ Resume" : "▶ Play";
    }
    const stopBtn = container.querySelector("#reader-tts-stop");
    if (stopBtn) {
      stopBtn.disabled = state.ttsStatus === "idle";
    }
    const statusEl = container.querySelector("#reader-tts-status");
    if (statusEl) {
      const total = extractSpeakableParagraphs(state.currentChapter).length;
      statusEl.textContent =
        state.ttsStatus === "idle"
          ? `Ready (${total} blocks)`
          : `${state.ttsStatus === "paused" ? "Paused" : "Speaking"} ${Math.min(state.ttsParaIndex + 1, total)} / ${total}`;
    }
  }

  function stopTts(resetIndex = true) {
    state.ttsGen += 1;
    if (state.ttsSupported) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // Ignore browser cancel errors
      }
    }
    state.ttsStatus = "idle";
    if (resetIndex) state.ttsParaIndex = 0;
    syncTtsDomHighlight();
  }

  function speakParagraph(idx) {
    if (!state.ttsSupported || state.disposed || !state.currentChapter) return;
    const paras = extractSpeakableParagraphs(state.currentChapter);
    if (paras.length === 0) {
      stopTts(true);
      return;
    }

    if (idx >= paras.length) {
      if (state.ttsAutoChapter) {
        const { next } = getNeighbors();
        if (next) {
          state.ttsGen += 1;
          try {
            window.speechSynthesis.cancel();
          } catch {
            /* ignore */
          }
          state.ttsParaIndex = 0;
          state.ttsStatus = "playing";
          loadChapterDetail(next.index, true, { keepTts: true }).then(() => {
            if (!state.disposed && state.ttsStatus === "playing") {
              speakParagraph(0);
            }
          });
          return;
        }
      }
      stopTts(true);
      return;
    }

    const text = paras[idx];
    if (!text) {
      speakParagraph(idx + 1);
      return;
    }

    state.ttsGen += 1;
    const myGen = state.ttsGen;
    try {
      window.speechSynthesis.cancel();
    } catch {
      /* ignore */
    }

    state.ttsParaIndex = idx;
    state.ttsStatus = "playing";
    syncTtsDomHighlight();

    const utt = new window.SpeechSynthesisUtterance(text);
    utt.rate = Math.max(0.8, Math.min(2.0, Number(state.ttsRate) || 1.0));
    if (state.ttsVoiceUri && state.ttsVoices.length > 0) {
      const voice = state.ttsVoices.find((v) => (v.voiceURI || v.name) === state.ttsVoiceUri);
      if (voice) utt.voice = voice;
    }

    utt.onend = () => {
      if (state.disposed || myGen !== state.ttsGen || state.ttsStatus !== "playing") return;
      speakParagraph(idx + 1);
    };
    utt.onerror = (ev) => {
      if (state.disposed || myGen !== state.ttsGen) return;
      if (ev?.error === "canceled" || ev?.error === "interrupted") return;
      state.ttsStatus = "idle";
      syncTtsDomHighlight();
      showToast?.(`TTS error: ${ev?.error || "playback failed"}`, "warning");
    };

    try {
      window.speechSynthesis.speak(utt);
    } catch (err) {
      state.ttsStatus = "idle";
      syncTtsDomHighlight();
      showToast?.(`TTS failed: ${err?.message || err}`, "warning");
    }
  }

  function toggleTtsPlayPause() {
    if (!state.ttsSupported) return;
    if (state.ttsStatus === "playing") {
      try {
        window.speechSynthesis.pause();
        state.ttsStatus = "paused";
      } catch {
        stopTts(false);
      }
      syncTtsDomHighlight();
      return;
    }
    if (state.ttsStatus === "paused") {
      try {
        window.speechSynthesis.resume();
        state.ttsStatus = "playing";
      } catch {
        speakParagraph(state.ttsParaIndex || 0);
      }
      syncTtsDomHighlight();
      return;
    }
    speakParagraph(state.ttsParaIndex || 0);
  }

  async function loadLibraryState() {
    if (!state.slug) {
      state.library = { current_chapter: null, bookmarks: [], highlights: [] };
      return;
    }
    try {
      const payload = await apiGet("/api/library");
      if (state.disposed) return;
      state.library = normalizeLibraryRecord(payload, state.slug);
    } catch {
      if (!state.disposed) {
        state.library = { current_chapter: null, bookmarks: [], highlights: [] };
      }
    }
  }

  function trackCurrentChapter(chapterIndex) {
    if (!state.slug || chapterIndex === null || chapterIndex === undefined) return;
    const chNum = Number(chapterIndex);
    if (!Number.isFinite(chNum)) return;
    state.library.current_chapter = chNum;
    apiPut(`/api/library/${encodeURIComponent(state.slug)}`, { current_chapter: chNum }).catch(() => {});
  }

  function getFilteredChapters() {
    const q = state.searchQuery.trim().toLowerCase();
    return state.chapters.filter((ch) => {
      if (state.filterStatus !== "all" && ch.qa_status !== state.filterStatus) {
        return false;
      }
      if (!q) return true;
      const idxStr = String(ch.index ?? "");
      const title = getChapterShortTitle(ch).toLowerCase();
      const src = String(ch.source_title || "").toLowerCase();
      return idxStr.includes(q) || `ch ${idxStr}`.includes(q) || title.includes(q) || src.includes(q);
    });
  }

  function getNeighbors() {
    const filtered = getFilteredChapters();
    const list = filtered.some((ch) => Number(ch.index) === Number(state.currentIndex))
      ? filtered
      : state.chapters;
    const pos = list.findIndex((ch) => Number(ch.index) === Number(state.currentIndex));
    return {
      prev: pos > 0 ? list[pos - 1] : null,
      next: pos >= 0 && pos < list.length - 1 ? list[pos + 1] : null,
      pos,
      list,
    };
  }

  async function loadBooks() {
    try {
      const payload = await apiGet("/api/books");
      state.books = normalizeBooksList(payload);
      if (!state.slug && state.books.length > 0) {
        const translatedBook = state.books.find(
          (b) => b.has_translation || b.artifacts?.has_translated || Number(b.translated_count) > 0
        );
        state.slug = (translatedBook || state.books[0]).slug;
      }
      if (state.slug && typeof store?.setSelectedSlug === "function") {
        store.setSelectedSlug(state.slug);
      }
    } catch (err) {
      showToast?.(`Failed to load books: ${err.message || err}`, "error");
    }
  }

  async function loadBookChapters() {
    disconnectCrdtWs();
    state.chapters = [];
    state.currentChapter = null;
    state.noTranslation = false;
    state.bookDetail = null;
    state.illustrations = [];
    state.remoteChapterUpdate = null;
    if (!state.slug) return;

    try {
      const slugEnc = encodeURIComponent(state.slug);
      const pageSize = 500;
      const [first, detailRes, illRes] = await Promise.all([
        apiGet(`/api/books/${slugEnc}/chapters?page=1&page_size=${pageSize}`),
        apiGet(`/api/books/${slugEnc}`).catch(() => null),
        apiGet(`/api/books/${slugEnc}/illustrations`).catch(() => null),
      ]);
      if (state.disposed) return;
      state.bookDetail = detailRes || null;
      state.illustrations = Array.isArray(illRes?.illustrations) ? illRes.illustrations : [];

      const list = [...normalizeChaptersList(first)];
      const total = Number(first?.total || list.length);
      if (total > list.length) {
        const totalPages = Math.ceil(total / pageSize);
        for (let p = 2; p <= totalPages; p += 1) {
          const nextPage = await apiGet(`/api/books/${slugEnc}/chapters?page=${p}&page_size=${pageSize}`);
          list.push(...normalizeChaptersList(nextPage));
        }
      }
      list.sort((a, b) => Number(a.index) - Number(b.index));
      state.chapters = list;
      if (list.length === 0) {
        state.noTranslation = true;
        return;
      }
      const targetExists = state.currentIndex !== null && list.some((c) => Number(c.index) === Number(state.currentIndex));
      if (!targetExists) {
        const libCh = state.library?.current_chapter;
        const libExists = libCh !== null && libCh !== undefined && list.some((c) => Number(c.index) === Number(libCh));
        state.currentIndex = libExists ? Number(libCh) : Number(list[0].index);
      }
      await loadChapterDetail(state.currentIndex, false);
    } catch (err) {
      const msg = String(err?.message || err || "");
      if (state.chapters.length === 0 && (err?.status === 404 || /404|not found|no translation|translated\.json/i.test(msg))) {
        state.noTranslation = true;
      } else {
        showToast?.(`Failed to load chapters: ${msg}`, "error");
        if (state.chapters.length === 0) {
          state.noTranslation = true;
        }
      }
    }
  }

  async function loadChapterDetail(chapterIndex, syncUrl = true, opts = {}) {
    if (!state.slug || chapterIndex === null || chapterIndex === undefined) return;
    if (!opts?.keepTts) {
      stopTts(true);
    }
    disconnectCrdtWs();
    state.loadingChapter = true;
    state.currentIndex = Number(chapterIndex);
    state.activeFnId = "";
    state.remoteChapterUpdate = null;
    renderUI();

    trackCurrentChapter(state.currentIndex);
    sendPresenceHeartbeat(false);

    if (syncUrl) {
      const targetHash = `#/reader/${encodeURIComponent(state.slug)}/${state.currentIndex}`;
      if (window.location.hash !== targetHash) {
        window.history.replaceState(null, "", targetHash);
      }
      window.scrollTo?.({ top: 0, behavior: "smooth" });
    }

    const listItem = state.chapters.find((c) => Number(c.index) === state.currentIndex) || null;
    try {
      const detail = await apiGet(`/api/books/${encodeURIComponent(state.slug)}/chapters/${state.currentIndex}`);
      if (state.disposed) return;
      const chapterObj = detail?.chapter && typeof detail.chapter === "object" ? detail.chapter : detail;
      state.currentChapter = { ...(listItem || {}), ...(chapterObj || {}) };
      state.chapterVersion = Number(detail?.version ?? chapterObj?.version ?? 1);
    } catch (err) {
      if (state.disposed) return;
      if (listItem) {
        state.currentChapter = { ...listItem };
        state.chapterVersion = Number(listItem?.version ?? 1);
      } else {
        showToast?.(`Failed to load chapter ${chapterIndex}: ${err.message || err}`, "error");
      }
    } finally {
      if (!state.disposed) {
        state.loadingChapter = false;
        state.draftText = String(state.currentChapter?.translation || "");
        state.dirty = false;
        renderUI();
        if (state.viewMode === "edit") {
          connectCrdtWs();
        }
      }
    }
  }

  function openConflictModal(conflictPayload = {}) {
    const serverVer = Number(conflictPayload.current_version ?? 0) || "?";
    const updatedBy = String(conflictPayload.updated_by || "another editor");
    const updatedAt = String(conflictPayload.updated_at || "");
    const serverText = typeof conflictPayload.current_translation === "string"
      ? conflictPayload.current_translation
      : "";

    showModal({
      title: `Version Conflict — Chapter ${state.currentIndex}`,
      size: "lg",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <div style="padding:10px 12px; border-radius:8px; background:rgba(229,169,60,0.14); border:1px solid rgba(229,169,60,0.45); font-size:0.86rem;">
            Your edit was based on <strong>v${escapeHtml(String(state.chapterVersion))}</strong>, but
            <strong>${escapeHtml(updatedBy)}</strong> saved <strong>v${escapeHtml(String(serverVer))}</strong>${updatedAt ? ` (${escapeHtml(updatedAt)})` : ""}.
          </div>
          ${
            serverText
              ? `
                <div>
                  <div style="font-size:0.8rem; font-weight:600; margin-bottom:4px;">Latest Server Version Preview</div>
                  <div class="reader-diff-pane" style="max-height:240px;">${escapeHtml(serverText)}</div>
                </div>
              `
              : ""
          }
          <div style="display:flex; justify-content:flex-end; flex-wrap:wrap; gap:8px;">
            <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
            ${
              Number.isFinite(Number(conflictPayload.current_version))
                ? `<button type="button" class="reader-btn" id="reader-conflict-rebase-btn">Keep My Draft (Rebase to v${escapeHtml(String(conflictPayload.current_version))})</button>`
                : ""
            }
            <button type="button" class="reader-btn reader-btn-primary" id="reader-conflict-reload-btn">Reload Latest Text</button>
          </div>
        </div>
      `,
      onMount: (modalEl) => {
        modalEl.querySelector("#reader-conflict-reload-btn")?.addEventListener("click", async () => {
          closeModal();
          await loadChapterDetail(state.currentIndex, false);
          showToast?.(`Reloaded latest Chapter ${state.currentIndex}.`, "info");
        });
        modalEl.querySelector("#reader-conflict-rebase-btn")?.addEventListener("click", () => {
          const nextVer = Number(conflictPayload.current_version);
          if (Number.isFinite(nextVer)) {
            state.chapterVersion = nextVer;
          }
          state.remoteChapterUpdate = null;
          closeModal();
          renderUI();
          showToast?.(`Rebased draft onto v${state.chapterVersion}. Click Save Translation again to overwrite.`, "warning");
        });
      },
    });
  }

  async function handleSaveEdit() {
    if (!state.currentChapter || state.saving) return;
    state.saving = true;
    renderUI();
    try {
      let merged = null;
      let newVer = state.chapterVersion;

      if (crdtWs && crdtWs.readyState === WebSocket.OPEN && !state.crdtReadonly) {
        const wsResult = await new Promise((resolve, reject) => {
          pendingWsSaveResolve = resolve;
          pendingWsSaveReject = reject;
          try {
            crdtWs.send(JSON.stringify({ type: "save", comment: "Reader live edit" }));
          } catch (sendErr) {
            pendingWsSaveResolve = null;
            pendingWsSaveReject = null;
            reject(sendErr);
            return;
          }
          setTimeout(() => {
            if (pendingWsSaveReject) {
              const rej = pendingWsSaveReject;
              pendingWsSaveResolve = null;
              pendingWsSaveReject = null;
              rej(new Error("WebSocket save timed out"));
            }
          }, 6000);
        });
        newVer = Number(wsResult?.version ?? state.chapterVersion);
        const detail = await apiGet(
          `/api/books/${encodeURIComponent(state.slug)}/chapters/${state.currentIndex}`
        ).catch(() => null);
        const chapterObj = detail?.chapter && typeof detail.chapter === "object" ? detail.chapter : detail;
        merged = {
          ...state.currentChapter,
          ...(chapterObj && typeof chapterObj === "object" ? chapterObj : {}),
          translation: chapterObj?.translation ?? state.draftText,
          version: newVer,
        };
      } else {
        const res = await apiPut(
          `/api/books/${encodeURIComponent(state.slug)}/chapters/${state.currentIndex}`,
          {
            translation: state.draftText,
            expected_version: state.chapterVersion,
          }
        );
        const updated = res?.chapter && typeof res.chapter === "object" ? res.chapter : res;
        newVer = Number(res?.version ?? updated?.version ?? (state.chapterVersion + 1));
        merged = {
          ...state.currentChapter,
          ...(updated && typeof updated === "object" ? updated : {}),
          translation: updated?.translation ?? state.draftText,
          version: newVer,
        };
      }

      state.chapterVersion = newVer;
      state.localSavedVersions.add(newVer);
      state.remoteChapterUpdate = null;
      state.currentChapter = merged;
      state.draftText = String(merged.translation || "");
      state.dirty = false;

      const listIdx = state.chapters.findIndex((c) => Number(c.index) === Number(state.currentIndex));
      if (listIdx >= 0) {
        state.chapters[listIdx] = {
          ...state.chapters[listIdx],
          qa_status: merged.qa_status,
          qa_issues: merged.qa_issues,
          completeness_ratio: merged.completeness_ratio,
          english_word_count: merged.english_word_count,
          translation: merged.translation,
        };
      }
      showToast?.(`Saved Chapter ${state.currentIndex} v${newVer} (${statusShortLabel(merged.qa_status)})`, "success");
    } catch (err) {
      if (err?.status === 409) {
        const conflictPayload = err.payload || {};
        showToast?.(
          `Save conflict: Chapter ${state.currentIndex} is at v${conflictPayload.current_version ?? "?"} (updated by ${conflictPayload.updated_by || "another editor"}).`,
          "warning"
        );
        openConflictModal(conflictPayload);
      } else {
        showToast?.(`Save failed: ${err.message || err}`, "error");
      }
    } finally {
      state.saving = false;
      renderUI();
    }
  }

  async function openRevisionHistoryModal() {
    if (!state.slug || state.currentIndex == null) return;
    const slugEnc = encodeURIComponent(state.slug);
    const chIdx = Number(state.currentIndex);

    showModal({
      title: `Revision History — Chapter ${chIdx} (Current v${state.chapterVersion})`,
      size: "lg",
      bodyHtml: `<div id="reader-rev-body"><span style="color:var(--text-secondary, #a4aec0);">Loading revisions...</span></div>`,
      onMount: async (modalEl) => {
        const bodyEl = modalEl.querySelector("#reader-rev-body");
        if (!bodyEl) return;
        try {
          const res = await apiGet(`/api/books/${slugEnc}/chapters/${chIdx}/revisions?limit=50`);
          const revisions = Array.isArray(res?.revisions) ? res.revisions : [];
          if (revisions.length === 0) {
            bodyEl.innerHTML = `<p style="margin:0; color:var(--text-secondary, #a4aec0);">No archived revisions yet for Chapter ${chIdx}. Save an edit to create the first snapshot.</p>`;
            return;
          }
          bodyEl.innerHTML = `
            <div class="reader-rev-list">
              ${revisions
                .map((rev) => {
                  const preview = String(rev?.translation || "").slice(0, 260);
                  return `
                    <div class="reader-rev-item">
                      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                          <span class="reader-badge reader-badge-info">v${escapeHtml(String(rev.version ?? "?"))}</span>
                          <strong>${escapeHtml(rev.editor || "studio")}</strong>
                          <span style="font-size:0.78rem; color:var(--text-secondary, #a4aec0);">${escapeHtml(rev.created_at || "")}</span>
                          ${rev.comment ? `<span style="font-size:0.78rem; color:var(--text-secondary, #a4aec0);">— ${escapeHtml(rev.comment)}</span>` : ""}
                        </div>
                        <div style="display:flex; gap:6px;">
                          <button type="button" class="reader-btn" data-rev-toggle="${escapeHtml(String(rev.id))}">View</button>
                          <button type="button" class="reader-btn reader-btn-primary" data-rev-restore="${escapeHtml(String(rev.id))}" data-rev-ver="${escapeHtml(String(rev.version ?? ""))}">Restore</button>
                        </div>
                      </div>
                      <div style="font-size:0.78rem; color:var(--text-secondary, #a4aec0); white-space:pre-wrap; overflow-wrap:anywhere;">${escapeHtml(preview)}${String(rev?.translation || "").length > 260 ? "…" : ""}</div>
                      <div id="reader-rev-full-${escapeHtml(String(rev.id))}" style="display:none; max-height:220px; overflow-y:auto; padding:8px; border-radius:6px; background:var(--bg-surface, #171c26); border:1px solid var(--border-strong, rgba(232,236,244,0.16)); white-space:pre-wrap; overflow-wrap:anywhere; font-size:0.8rem;">${escapeHtml(rev.translation || "")}</div>
                    </div>
                  `;
                })
                .join("")}
            </div>
          `;

          bodyEl.querySelectorAll("[data-rev-toggle]").forEach((btn) => {
            btn.addEventListener("click", () => {
              const revId = btn.getAttribute("data-rev-toggle");
              const fullEl = bodyEl.querySelector(`#reader-rev-full-${CSS.escape(revId || "")}`);
              if (!fullEl) return;
              const open = fullEl.style.display !== "none";
              fullEl.style.display = open ? "none" : "block";
              btn.textContent = open ? "View" : "Hide";
            });
          });

          bodyEl.querySelectorAll("[data-rev-restore]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              const revId = btn.getAttribute("data-rev-restore");
              const revVer = btn.getAttribute("data-rev-ver") || revId;
              if (!revId) return;
              btn.disabled = true;
              try {
                const restoreRes = await apiPost(
                  `/api/books/${slugEnc}/chapters/${chIdx}/revisions/${encodeURIComponent(revId)}/restore`,
                  {}
                );
                const restored = restoreRes?.chapter && typeof restoreRes.chapter === "object"
                  ? restoreRes.chapter
                  : restoreRes;
                const newVer = Number(restored?.version ?? (state.chapterVersion + 1));
                state.chapterVersion = newVer;
                state.localSavedVersions.add(newVer);
                state.remoteChapterUpdate = null;

                state.currentChapter = {
                  ...state.currentChapter,
                  ...(restored || {}),
                  version: newVer,
                };
                state.draftText = String(state.currentChapter?.translation || "");
                state.dirty = false;
                const listIdx = state.chapters.findIndex((c) => Number(c.index) === chIdx);
                if (listIdx >= 0) {
                  state.chapters[listIdx] = {
                    ...state.chapters[listIdx],
                    translation: state.currentChapter.translation,
                  };
                }
                closeModal();
                if (!state.disposed) renderUI();
                showToast?.(`Restored revision v${revVer} as v${newVer}.`, "success");
              } catch (err) {
                showToast?.(`Restore failed: ${err?.message || err}`, "error");
                btn.disabled = false;
              }
            });
          });
        } catch (err) {
          bodyEl.innerHTML = `<span style="color:#f85149;">Failed to load revisions: ${escapeHtml(err?.message || err)}</span>`;
        }
      },
    });
  }

  async function openCommentsModal() {
    if (!state.slug || state.currentIndex == null) return;
    const slugEnc = encodeURIComponent(state.slug);
    const chIdx = Number(state.currentIndex);

    showModal({
      title: `Chapter Comments — Chapter ${chIdx}`,
      size: "lg",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <form id="reader-comment-form" style="display:flex; flex-direction:column; gap:8px; padding:10px; border-radius:8px; background:var(--bg-input, #11151d); border:1px solid var(--border-strong, rgba(232,236,244,0.16));">
            <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
              <label for="reader-comment-para" style="font-size:0.82rem; font-weight:600;">Paragraph # (0 = general):</label>
              <input id="reader-comment-para" class="reader-control" type="number" min="0" value="0" style="width:84px;" />
            </div>
            <textarea id="reader-comment-body" class="reader-control" rows="2" required placeholder="Add an editorial note or discussion comment..." style="width:100%; box-sizing:border-box; resize:vertical;"></textarea>
            <div style="display:flex; justify-content:flex-end;">
              <button type="submit" class="reader-btn reader-btn-primary" id="reader-comment-submit">Post Comment</button>
            </div>
          </form>
          <div id="reader-comments-list" class="reader-comment-list">
            <span style="color:var(--text-secondary, #a4aec0);">Loading comments...</span>
          </div>
        </div>
      `,
      onMount: (modalEl) => {
        const listEl = modalEl.querySelector("#reader-comments-list");
        const formEl = modalEl.querySelector("#reader-comment-form");
        const paraInput = modalEl.querySelector("#reader-comment-para");
        const bodyInput = modalEl.querySelector("#reader-comment-body");
        const submitBtn = modalEl.querySelector("#reader-comment-submit");

        const refreshComments = async () => {
          if (!listEl) return;
          try {
            const res = await apiGet(`/api/books/${slugEnc}/chapters/${chIdx}/comments`);
            const comments = Array.isArray(res?.comments) ? res.comments : [];
            if (comments.length === 0) {
              listEl.innerHTML = `<div style="color:var(--text-secondary, #a4aec0); font-size:0.84rem;">No comments on Chapter ${chIdx} yet.</div>`;
              return;
            }
            listEl.innerHTML = comments
              .map((c) => {
                const pIdx = Number(c?.paragraph_index || 0);
                const resolved = Boolean(c?.resolved);
                return `
                  <div class="reader-comment-item${resolved ? " resolved" : ""}">
                    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                      <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                        <span class="reader-badge reader-badge-info">${pIdx > 0 ? `Para ${pIdx}` : "General"}</span>
                        <strong>${escapeHtml(c.author || "studio")}</strong>
                        <span style="font-size:0.76rem; color:var(--text-secondary, #a4aec0);">${escapeHtml(c.created_at || "")}</span>
                        ${resolved ? `<span class="reader-badge reader-badge-pass">Resolved</span>` : ""}
                      </div>
                      <div style="display:flex; gap:6px;">
                        <button type="button" class="reader-btn" data-comment-resolve="${escapeHtml(String(c.id))}" data-comment-next="${resolved ? "0" : "1"}">${resolved ? "Reopen" : "Resolve"}</button>
                        <button type="button" class="reader-btn" data-comment-del="${escapeHtml(String(c.id))}" style="color:#f87171;">Delete</button>
                      </div>
                    </div>
                    <div style="white-space:pre-wrap; overflow-wrap:anywhere;">${escapeHtml(c.body || "")}</div>
                  </div>
                `;
              })
              .join("");

            listEl.querySelectorAll("[data-comment-resolve]").forEach((btn) => {
              btn.addEventListener("click", async () => {
                const cid = btn.getAttribute("data-comment-resolve");
                const nextResolved = btn.getAttribute("data-comment-next") === "1";
                if (!cid) return;
                btn.disabled = true;
                try {
                  await apiPut(`/api/books/${slugEnc}/chapters/${chIdx}/comments/${encodeURIComponent(cid)}`, {
                    resolved: nextResolved,
                  });
                  await refreshComments();
                } catch (err) {
                  showToast?.(`Failed to update comment: ${err?.message || err}`, "error");
                  btn.disabled = false;
                }
              });
            });

            listEl.querySelectorAll("[data-comment-del]").forEach((btn) => {
              btn.addEventListener("click", async () => {
                const cid = btn.getAttribute("data-comment-del");
                if (!cid) return;
                btn.disabled = true;
                try {
                  await apiDelete(`/api/books/${slugEnc}/chapters/${chIdx}/comments/${encodeURIComponent(cid)}`);
                  await refreshComments();
                  showToast?.("Comment deleted.", "success");
                } catch (err) {
                  showToast?.(`Failed to delete comment: ${err?.message || err}`, "error");
                  btn.disabled = false;
                }
              });
            });
          } catch (err) {
            listEl.innerHTML = `<span style="color:#f85149;">Failed to load comments: ${escapeHtml(err?.message || err)}</span>`;
          }
        };

        formEl?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const bodyText = String(bodyInput?.value || "").trim();
          if (!bodyText) {
            showToast?.("Comment text is required.", "warning");
            return;
          }
          const paraIdx = Math.max(0, Number(paraInput?.value) || 0);
          if (submitBtn) submitBtn.disabled = true;
          try {
            await apiPost(`/api/books/${slugEnc}/chapters/${chIdx}/comments`, {
              paragraph_index: paraIdx,
              body: bodyText,
            });
            if (bodyInput) bodyInput.value = "";
            await refreshComments();
            showToast?.("Comment posted.", "success");
          } catch (err) {
            showToast?.(`Failed to post comment: ${err?.message || err}`, "error");
          } finally {
            if (submitBtn) submitBtn.disabled = false;
          }
        });

        refreshComments();
      },
    });
  }

  function openIllustrationsModal() {
    if (!state.slug || state.illustrations.length === 0) return;
    showModal({
      title: `Book Illustrations (${state.illustrations.length})`,
      size: "lg",
      bodyHtml: `
        <div class="reader-illustrations-grid">
          ${state.illustrations
            .map((ill) => {
              const chIdx = Number(ill?.chapter_index ?? 0);
              const url = String(ill?.url || "");
              const caption = String(ill?.alt || ill?.caption || ill?.filename || "Illustration");
              return `
                <div class="reader-ill-card">
                  ${url ? `<img src="${escapeHtml(url)}" alt="${escapeHtml(caption)}" loading="lazy" />` : ""}
                  <div style="display:flex; justify-content:space-between; align-items:center; gap:6px;">
                    <span class="reader-badge reader-badge-info">${chIdx > 0 ? `Ch ${chIdx}` : "Frontmatter"}</span>
                    ${
                      chIdx > 0
                        ? `<button type="button" class="reader-lib-link" data-ill-jump="${chIdx}">Go to Ch ${chIdx}</button>`
                        : ""
                    }
                  </div>
                  <div style="color:var(--text-secondary, #a4aec0); overflow-wrap:anywhere;">${escapeHtml(caption)}</div>
                </div>
              `;
            })
            .join("")}
        </div>
      `,
      onMount: (modalEl) => {
        modalEl.querySelectorAll("[data-ill-jump]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const idx = Number(btn.getAttribute("data-ill-jump"));
            closeModal();
            if (Number.isFinite(idx)) loadChapterDetail(idx);
          });
        });
      },
    });
  }

  async function handleBookmarkChapter() {
    if (!state.slug || !state.currentChapter) return;
    const chIdx = Number(state.currentIndex);
    const title = getChapterShortTitle(state.currentChapter);
    try {
      await apiPost(`/api/library/${encodeURIComponent(state.slug)}/bookmarks`, {
        chapter_index: chIdx,
        label: `Ch ${chIdx}: ${title}`,
      });
      await loadLibraryState();
      if (!state.disposed) renderUI();
      showToast?.(`Bookmarked Chapter ${chIdx}.`, "success");
    } catch (err) {
      showToast?.(`Bookmark failed: ${err?.message || err}`, "error");
    }
  }

  async function handleDeleteBookmark(bmId) {
    if (!state.slug || !bmId) return;
    try {
      await apiDelete(`/api/library/${encodeURIComponent(state.slug)}/bookmarks/${encodeURIComponent(bmId)}`);
      await loadLibraryState();
      if (!state.disposed) renderUI();
      showToast?.("Bookmark removed.", "success");
    } catch (err) {
      showToast?.(`Failed to delete bookmark: ${err?.message || err}`, "error");
    }
  }

  function openHighlightModal(prefillText = "") {
    if (!state.slug || !state.currentChapter) return;
    const chIdx = Number(state.currentIndex);
    showModal({
      title: `Save Highlight — Chapter ${chIdx}`,
      bodyHtml: `
        <form id="reader-hl-form" style="display:flex; flex-direction:column; gap:12px;">
          <div>
            <label for="reader-hl-quote" style="display:block; font-size:0.84rem; font-weight:600; margin-bottom:4px;">Highlighted Quote / Passage *</label>
            <textarea id="reader-hl-quote" class="reader-control" rows="4" required style="width:100%; box-sizing:border-box; resize:vertical;" placeholder="Paste or select prose from the chapter...">${escapeHtml(prefillText)}</textarea>
          </div>
          <div>
            <label for="reader-hl-note" style="display:block; font-size:0.84rem; font-weight:600; margin-bottom:4px;">Note (optional)</label>
            <input id="reader-hl-note" class="reader-control" type="text" style="width:100%; box-sizing:border-box;" placeholder="Why this passage matters..." />
          </div>
          <div style="display:flex; justify-content:flex-end; gap:8px;">
            <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
            <button type="submit" class="reader-btn reader-btn-primary" id="reader-hl-submit">Save Highlight</button>
          </div>
        </form>
      `,
      onMount: (modalEl) => {
        const quoteEl = modalEl.querySelector("#reader-hl-quote");
        const noteEl = modalEl.querySelector("#reader-hl-note");
        const submitBtn = modalEl.querySelector("#reader-hl-submit");
        if (prefillText) noteEl?.focus();
        else quoteEl?.focus();

        modalEl.querySelector("#reader-hl-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const quote = String(quoteEl?.value || "").trim();
          const note = String(noteEl?.value || "").trim();
          if (!quote) {
            showToast?.("Quote text is required.", "warning");
            return;
          }
          if (submitBtn) submitBtn.disabled = true;
          try {
            await apiPost(`/api/library/${encodeURIComponent(state.slug)}/highlights`, {
              chapter_index: chIdx,
              text: quote,
              quote,
              note,
            });
            state.lastSelectedText = "";
            await loadLibraryState();
            closeModal();
            if (!state.disposed) renderUI();
            showToast?.(`Highlight saved in Chapter ${chIdx}.`, "success");
          } catch (err) {
            showToast?.(`Failed to save highlight: ${err?.message || err}`, "error");
            if (submitBtn) submitBtn.disabled = false;
          }
        });
      },
    });
  }

  async function handleDeleteHighlight(hlId) {
    if (!state.slug || !hlId) return;
    try {
      await apiDelete(`/api/library/${encodeURIComponent(state.slug)}/highlights/${encodeURIComponent(hlId)}`);
      await loadLibraryState();
      if (!state.disposed) renderUI();
      showToast?.("Highlight removed.", "success");
    } catch (err) {
      showToast?.(`Failed to delete highlight: ${err?.message || err}`, "error");
    }
  }

  async function openAiWorkbenchModal() {
    if (!state.slug || !state.currentChapter) return;
    const chIdx = Number(state.currentIndex);
    const originalTranslation = String(state.currentChapter.translation || "");
    const hanziCount = Number(state.currentChapter.hanzi_count) || 0;

    let profilesList = [];
    try {
      const pRes = await apiGet("/api/profiles");
      profilesList = Array.isArray(pRes) ? pRes : Array.isArray(pRes?.profiles) ? pRes.profiles : Array.isArray(pRes?.items) ? pRes.items : [];
    } catch {
      profilesList = [];
    }
    if (state.disposed) return;

    let aiResult = null;
    let diffViewMode = "unified"; // "unified" | "side"

    showModal({
      title: `AI Chapter Workbench — Chapter ${chIdx}`,
      size: "lg",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(170px, 1fr)); gap:10px;">
            <div>
              <label for="ai-wb-mode" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Mode</label>
              <select id="ai-wb-mode" class="reader-control" style="width:100%;">
                <option value="retranslate">Retranslate</option>
                <option value="heal">Heal QA Defects</option>
                <option value="polish">Literary Polish</option>
              </select>
            </div>
            <div>
              <label for="ai-wb-provider" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Provider</label>
              <select id="ai-wb-provider" class="reader-control" style="width:100%;">
                <option value="anthropic">anthropic</option>
                <option value="gemini">gemini</option>
                <option value="deepseek">deepseek</option>
                <option value="local">local</option>
              </select>
            </div>
            <div>
              <label for="ai-wb-profile" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Style Preset</label>
              <select id="ai-wb-profile" class="reader-control" style="width:100%;">
                <option value="">-- Default Style --</option>
                ${profilesList
                  .map((p) => {
                    const id = String(p?.id ?? p?.profile_id ?? p?.name ?? "");
                    const label = String(p?.label || p?.name || id);
                    return `<option value="${escapeHtml(id)}">${escapeHtml(label)}</option>`;
                  })
                  .join("")}
              </select>
            </div>
          </div>
          <div>
            <label for="ai-wb-instruction" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Custom Instruction (optional)</label>
            <textarea id="ai-wb-instruction" class="reader-control" rows="2" style="width:100%; box-sizing:border-box; resize:vertical;" placeholder="e.g. Preserve exact martial terminology, tighten dialogue cadence..."></textarea>
          </div>
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
            <span id="ai-wb-status" style="font-size:0.82rem; color:var(--text-secondary, #a4aec0);">Configure options and run to preview changes before saving.</span>
            <button type="button" class="reader-btn reader-btn-primary" id="ai-wb-run-btn">Run AI Workbench</button>
          </div>
          <div id="ai-wb-preview"></div>
        </div>
      `,
      onMount: (modalEl) => {
        const modeSel = modalEl.querySelector("#ai-wb-mode");
        const provSel = modalEl.querySelector("#ai-wb-provider");
        const profSel = modalEl.querySelector("#ai-wb-profile");
        const instrEl = modalEl.querySelector("#ai-wb-instruction");
        const runBtn = modalEl.querySelector("#ai-wb-run-btn");
        const statusEl = modalEl.querySelector("#ai-wb-status");
        const previewEl = modalEl.querySelector("#ai-wb-preview");

        const renderPreview = () => {
          if (!previewEl || !aiResult) return;
          const proposed = String(
            aiResult.after ??
            aiResult.translation ??
            aiResult.new_translation ??
            aiResult.proposed_translation ??
            aiResult.text ??
            ""
          );
          const normalizeQaMeta = (rawQa, fallbackStatus, fallbackIssues, fallbackWords) => {
            if (Array.isArray(rawQa)) {
              return {
                qa_status: rawQa.length === 0 ? "passed_first_try" : "flagged",
                qa_issues: rawQa,
                english_word_count: fallbackWords,
              };
            }
            if (rawQa && typeof rawQa === "object") {
              return {
                qa_status: rawQa.qa_status || fallbackStatus,
                qa_issues: Array.isArray(rawQa.qa_issues) ? rawQa.qa_issues : fallbackIssues,
                english_word_count: rawQa.english_word_count ?? fallbackWords,
              };
            }
            return {
              qa_status: fallbackStatus,
              qa_issues: fallbackIssues,
              english_word_count: fallbackWords,
            };
          };
          const fallbackBeforeWords = computeBodyWordsAndRatio(originalTranslation, hanziCount).words;
          const fallbackAfterWords = computeBodyWordsAndRatio(proposed, hanziCount).words;
          const qaBefore = normalizeQaMeta(
            aiResult.qa_before,
            state.currentChapter?.qa_status || "unknown",
            state.currentChapter?.qa_issues || [],
            aiResult.word_count_before ?? state.currentChapter?.english_word_count ?? fallbackBeforeWords
          );
          const qaAfter = normalizeQaMeta(
            aiResult.qa_after,
            aiResult.qa_status || "unknown",
            aiResult.qa_issues || [],
            aiResult.word_count_after ?? aiResult.english_word_count ?? fallbackAfterWords
          );
          const wordsBefore = Number(
            aiResult.word_count_before ??
            qaBefore.english_word_count ??
            aiResult.words_before ??
            fallbackBeforeWords
          );
          const wordsAfter = Number(
            aiResult.word_count_after ??
            qaAfter.english_word_count ??
            aiResult.words_after ??
            fallbackAfterWords
          );
          const costUsd = Number(aiResult.estimated_cost_usd ?? aiResult.cost_usd ?? aiResult.cost ?? 0);
          const rawDiff = Array.isArray(aiResult.diff_lines) && aiResult.diff_lines.length > 0
            ? aiResult.diff_lines
            : buildFallbackDiffLines(originalTranslation, proposed);

          const diffHtml = rawDiff
            .map((lineObj) => {
              let txt = "";
              let cls = "";
              if (typeof lineObj === "string") {
                txt = lineObj;
                if (txt.startsWith("+") && !txt.startsWith("+++")) cls = " reader-diff-add";
                else if (txt.startsWith("-") && !txt.startsWith("---")) cls = " reader-diff-del";
                else if (txt.startsWith("@@")) cls = " reader-diff-hunk";
              } else if (lineObj && typeof lineObj === "object") {
                const t = String(lineObj.type || lineObj.op || "").toLowerCase();
                txt = String(lineObj.text ?? lineObj.line ?? "");
                if (t === "add" || t === "+" || t === "insert") cls = " reader-diff-add";
                else if (t === "del" || t === "remove" || t === "-") cls = " reader-diff-del";
                else if (t === "hunk" || t === "@@") cls = " reader-diff-hunk";
              }
              return `<div class="reader-diff-line${cls}">${escapeHtml(txt)}</div>`;
            })
            .join("");

          previewEl.innerHTML = `
            <div style="border-top:1px solid var(--border-strong, rgba(232,236,244,0.16)); padding-top:12px; display:flex; flex-direction:column; gap:10px;">
              <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px;">
                <div style="display:flex; flex-wrap:wrap; align-items:center; gap:8px; font-size:0.82rem;">
                  <span>QA: ${statusBadgeHtml(qaBefore.qa_status || "unknown")} &rarr; ${statusBadgeHtml(qaAfter.qa_status || "unknown")}</span>
                  <span>Words: <strong>${formatNumber(wordsBefore)}</strong> &rarr; <strong>${formatNumber(wordsAfter)}</strong></span>
                  <span>Est. Cost: <strong>${escapeHtml(formatUsd(costUsd))}</strong></span>
                </div>
                <div class="reader-segmented">
                  <button type="button" data-wb-diff="unified" class="${diffViewMode === "unified" ? "active" : ""}">Unified Diff</button>
                  <button type="button" data-wb-diff="side" class="${diffViewMode === "side" ? "active" : ""}">Side-by-Side</button>
                </div>
              </div>
              ${
                diffViewMode === "unified"
                  ? `<div class="reader-diff-box">${diffHtml || `<div class="reader-diff-line">No textual differences.</div>`}</div>`
                  : `
                    <div class="reader-diff-split">
                      <div>
                        <div style="font-size:0.76rem; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">Current</div>
                        <div class="reader-diff-pane">${escapeHtml(originalTranslation)}</div>
                      </div>
                      <div>
                        <div style="font-size:0.76rem; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">Proposed</div>
                        <div class="reader-diff-pane">${escapeHtml(proposed)}</div>
                      </div>
                    </div>
                  `
              }
              <div style="display:flex; justify-content:flex-end; gap:8px;">
                <button type="button" class="reader-btn" id="ai-wb-discard-btn">Discard</button>
                <button type="button" class="reader-btn reader-btn-primary" id="ai-wb-accept-btn">Accept &amp; Save</button>
              </div>
            </div>
          `;

          previewEl.querySelectorAll("[data-wb-diff]").forEach((btn) => {
            btn.addEventListener("click", () => {
              diffViewMode = btn.getAttribute("data-wb-diff") || "unified";
              renderPreview();
            });
          });

          previewEl.querySelector("#ai-wb-discard-btn")?.addEventListener("click", () => {
            aiResult = null;
            previewEl.innerHTML = "";
            if (statusEl) statusEl.textContent = "Preview discarded.";
          });

          const acceptBtn = previewEl.querySelector("#ai-wb-accept-btn");
          acceptBtn?.addEventListener("click", async () => {
            if (!proposed.trim()) {
              showToast?.("Proposed translation is empty.", "warning");
              return;
            }
            acceptBtn.disabled = true;
            try {
              const saveBody = {
                translation: proposed,
                expected_version: state.chapterVersion,
              };
              if (Array.isArray(aiResult.tl_notes)) saveBody.tl_notes = aiResult.tl_notes;
              const saved = await apiPut(
                `/api/books/${encodeURIComponent(state.slug)}/chapters/${chIdx}`,
                saveBody
              );
              const updated = saved?.chapter && typeof saved.chapter === "object" ? saved.chapter : saved;
              const newVer = Number(saved?.version ?? updated?.version ?? (state.chapterVersion + 1));
              state.chapterVersion = newVer;
              state.localSavedVersions.add(newVer);
              state.remoteChapterUpdate = null;

              const merged = {
                ...state.currentChapter,
                ...(updated && typeof updated === "object" ? updated : {}),
                translation: updated?.translation ?? proposed,
                version: newVer,
              };
              state.currentChapter = merged;
              state.draftText = String(merged.translation || "");
              state.dirty = false;
              const listIdx = state.chapters.findIndex((c) => Number(c.index) === chIdx);
              if (listIdx >= 0) {
                state.chapters[listIdx] = {
                  ...state.chapters[listIdx],
                  qa_status: merged.qa_status,
                  qa_issues: merged.qa_issues,
                  completeness_ratio: merged.completeness_ratio,
                  english_word_count: merged.english_word_count,
                  translation: merged.translation,
                };
              }
              closeModal();
              if (!state.disposed) renderUI();
              showToast?.(`Saved AI changes for Chapter ${chIdx} (v${newVer}).`, "success");
            } catch (err) {
              if (err?.status === 409) {
                showToast?.(`Version conflict: Chapter ${chIdx} was modified by another editor.`, "warning");
                openConflictModal(err.payload || {});
              } else {
                showToast?.(`Save failed: ${err?.message || err}`, "error");
                acceptBtn.disabled = false;
              }
            }
          });
        };

        runBtn?.addEventListener("click", async () => {
          const payload = {
            mode: modeSel?.value || "retranslate",
            provider: provSel?.value || "anthropic",
          };
          const profVal = String(profSel?.value || "").trim();
          const instrVal = String(instrEl?.value || "").trim();
          if (profVal) payload.profile_id = profVal;
          if (instrVal) payload.instruction = instrVal;

          runBtn.disabled = true;
          if (statusEl) statusEl.textContent = "Running AI workbench...";
          if (previewEl) previewEl.innerHTML = "";

          try {
            aiResult = await apiPost(
              `/api/books/${encodeURIComponent(state.slug)}/chapters/${chIdx}/retranslate`,
              payload
            );
            if (statusEl) statusEl.textContent = "Preview ready. Review diff and Accept & Save or Discard.";
            renderPreview();
          } catch (err) {
            if (statusEl) statusEl.textContent = `Error: ${err?.message || err}`;
            showToast?.(`AI Workbench failed: ${err?.message || err}`, "error");
          } finally {
            runBtn.disabled = false;
          }
        });
      },
    });
  }

  function hideSelectionPopover() {
    activeSelection = null;
    const pop = container.querySelector("#reader-sel-popover");
    if (pop) {
      pop.classList.remove("visible");
      pop.style.left = "-9999px";
      pop.style.top = "-9999px";
    }
  }

  function detectReaderSelection() {
    if (state.disposed || state.viewMode === "edit" || !state.currentChapter) return null;
    const modalRoot = document.getElementById("modal-root");
    if (modalRoot && !modalRoot.classList.contains("hidden")) return null;
    const stageEl = container.querySelector(".reader-stage");
    if (!stageEl) return null;
    const sel = window.getSelection?.();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;
    const text = sel.toString().trim();
    if (!text) return null;

    const anchorNode = sel.anchorNode;
    const anchorEl = anchorNode?.nodeType === 1 ? anchorNode : anchorNode?.parentElement;
    if (!anchorEl || !stageEl.contains(anchorEl)) return null;
    const inReaderBody = anchorEl.closest(".reader-prose") || anchorEl.closest(".reader-split-grid");
    if (!inReaderBody) return null;

    const paraEl = anchorEl.closest("[data-body-para]");
    const paragraphIndex = paraEl ? Number(paraEl.getAttribute("data-body-para")) || 0 : 0;
    const pane = paraEl?.getAttribute("data-pane") || "target";

    let rect = null;
    try {
      rect = sel.getRangeAt(0).getBoundingClientRect();
    } catch {
      return null;
    }
    if (!rect || (rect.width === 0 && rect.height === 0)) return null;

    return { text, paragraphIndex, pane, rect };
  }

  function syncSelectionPopover() {
    const info = detectReaderSelection();
    const pop = container.querySelector("#reader-sel-popover");
    if (!info || !pop) {
      hideSelectionPopover();
      return;
    }
    activeSelection = info;
    state.lastSelectedText = info.text;

    const retrBtn = pop.querySelector("#reader-pop-retranslate");
    if (retrBtn) {
      retrBtn.disabled = !(info.paragraphIndex >= 1 && String(state.currentChapter?.translation || "").trim());
    }

    pop.classList.add("visible");
    const popRect = pop.getBoundingClientRect();
    const vw = window.innerWidth || 1024;
    const vh = window.innerHeight || 768;
    const centerLeft = info.rect.left + info.rect.width / 2 - popRect.width / 2;
    const left = Math.max(8, Math.min(vw - popRect.width - 8, centerLeft));
    let top = info.rect.top - popRect.height - 8;
    if (top < 8) {
      top = Math.min(vh - popRect.height - 8, info.rect.bottom + 8);
    }
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function openLockBibleModal(selectedText, pane = "target") {
    if (!state.slug) return;
    const slugEnc = encodeURIComponent(state.slug);
    const trimmed = String(selectedText || "").trim();
    const looksNonLatin = /[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/.test(trimmed);
    const isSource = pane === "source" || (pane !== "target" && looksNonLatin) || looksNonLatin;

    showModal({
      title: "Lock Term in Story Bible",
      bodyHtml: `
        <form id="reader-bible-lock-form" style="display:flex; flex-direction:column; gap:11px;">
          <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px;">
            <div>
              <label for="rbl-kind" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Entry Type</label>
              <select id="rbl-kind" class="reader-control" style="width:100%;">
                <option value="lore">Lore Term</option>
                <option value="character">Character</option>
              </select>
            </div>
            <div id="rbl-topic-wrap">
              <label for="rbl-topic" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Topic</label>
              <input id="rbl-topic" class="reader-control" type="text" value="lore" style="width:100%; box-sizing:border-box;" placeholder="cultivation, location, artifact..." />
            </div>
            <div id="rbl-gender-wrap" style="display:none;">
              <label for="rbl-gender" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Gender</label>
              <select id="rbl-gender" class="reader-control" style="width:100%;">
                <option value="unknown">unknown</option>
                <option value="male">male</option>
                <option value="female">female</option>
                <option value="neutral">neutral</option>
              </select>
            </div>
          </div>
          <div>
            <label for="rbl-zh" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Source Term *</label>
            <input id="rbl-zh" class="reader-control" type="text" required value="${escapeHtml(isSource ? trimmed : "")}" style="width:100%; box-sizing:border-box;" placeholder="Original source term..." />
          </div>
          <div>
            <label for="rbl-en" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Canonical English *</label>
            <input id="rbl-en" class="reader-control" type="text" required value="${escapeHtml(isSource ? "" : trimmed)}" style="width:100%; box-sizing:border-box;" placeholder="Locked English rendering..." />
          </div>
          <div id="rbl-note-wrap">
            <label for="rbl-note" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Usage Note (optional)</label>
            <input id="rbl-note" class="reader-control" type="text" style="width:100%; box-sizing:border-box;" placeholder="Context or usage rule..." />
          </div>
          <label style="display:inline-flex; align-items:center; gap:6px; font-size:0.84rem; cursor:pointer;">
            <input type="checkbox" id="rbl-strict" checked />
            <span>Strict QA lock (require exact match in QA checks)</span>
          </label>
          <div style="display:flex; justify-content:flex-end; gap:8px;">
            <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
            <button type="submit" class="reader-btn reader-btn-primary" id="rbl-submit">Save to Bible</button>
          </div>
        </form>
      `,
      onMount: (modalEl) => {
        const kindSel = modalEl.querySelector("#rbl-kind");
        const topicWrap = modalEl.querySelector("#rbl-topic-wrap");
        const genderWrap = modalEl.querySelector("#rbl-gender-wrap");
        const noteWrap = modalEl.querySelector("#rbl-note-wrap");
        const zhEl = modalEl.querySelector("#rbl-zh");
        const enEl = modalEl.querySelector("#rbl-en");
        const topicEl = modalEl.querySelector("#rbl-topic");
        const genderEl = modalEl.querySelector("#rbl-gender");
        const noteEl = modalEl.querySelector("#rbl-note");
        const strictEl = modalEl.querySelector("#rbl-strict");
        const submitBtn = modalEl.querySelector("#rbl-submit");

        if (isSource) enEl?.focus();
        else zhEl?.focus();

        kindSel?.addEventListener("change", () => {
          const isChar = kindSel.value === "character";
          if (topicWrap) topicWrap.style.display = isChar ? "none" : "block";
          if (genderWrap) genderWrap.style.display = isChar ? "block" : "none";
          if (noteWrap) noteWrap.style.display = isChar ? "none" : "block";
        });

        modalEl.querySelector("#reader-bible-lock-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const zh = String(zhEl?.value || "").trim();
          const en = String(enEl?.value || "").trim();
          const strict = Boolean(strictEl?.checked);
          if (!zh || !en) {
            showToast?.("Both source term and English term are required.", "warning");
            return;
          }
          if (submitBtn) submitBtn.disabled = true;
          try {
            if (kindSel?.value === "character") {
              await apiPost(`/api/books/${slugEnc}/bible/characters`, {
                zh,
                en,
                gender: genderEl?.value || "unknown",
                strict,
              });
            } else {
              const topic = String(topicEl?.value || "lore").trim() || "lore";
              const usageNote = String(noteEl?.value || "").trim();
              await apiPost(`/api/books/${slugEnc}/bible/lore`, {
                topic,
                zh,
                en,
                usage_note: usageNote,
                strict,
              });
            }
            closeModal();
            showToast?.(`Locked "${zh} → ${en}" in Story Bible.`, "success");
          } catch (err) {
            showToast?.(`Failed to save to Bible: ${err?.message || err}`, "error");
            if (submitBtn) submitBtn.disabled = false;
          }
        });
      },
    });
  }

  function openAddCalqueModal(selectedText, pane = "target") {
    const trimmed = String(selectedText || "").trim();
    const looksNonLatin = /[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/.test(trimmed);
    const isSource = pane === "source" || looksNonLatin;
    const defaultLang = getSourceLangForCalques();

    showModal({
      title: "Add Idiom / Calque Guidance",
      bodyHtml: `
        <form id="reader-calque-form" style="display:flex; flex-direction:column; gap:11px;">
          <div>
            <label for="rcq-lang" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Source Language</label>
            <select id="rcq-lang" class="reader-control" style="width:100%;">
              <option value="zh" ${defaultLang === "zh" ? "selected" : ""}>Chinese (zh)</option>
              <option value="ja" ${defaultLang === "ja" ? "selected" : ""}>Japanese (ja)</option>
              <option value="ko" ${defaultLang === "ko" ? "selected" : ""}>Korean (ko)</option>
            </select>
          </div>
          <div>
            <label for="rcq-term" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Source Phrase *</label>
            <input id="rcq-term" class="reader-control" type="text" required value="${escapeHtml(isSource ? trimmed : "")}" style="width:100%; box-sizing:border-box;" placeholder="Idiom or literal calque in source language..." />
          </div>
          <div>
            <label for="rcq-guide" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Natural Localization Guidance *</label>
            <input id="rcq-guide" class="reader-control" type="text" required value="${escapeHtml(isSource ? "" : trimmed)}" style="width:100%; box-sizing:border-box;" placeholder="How to render naturally in English..." />
          </div>
          <div style="display:flex; justify-content:flex-end; gap:8px;">
            <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
            <button type="submit" class="reader-btn reader-btn-primary" id="rcq-submit">Save Calque</button>
          </div>
        </form>
      `,
      onMount: (modalEl) => {
        const langSel = modalEl.querySelector("#rcq-lang");
        const termEl = modalEl.querySelector("#rcq-term");
        const guideEl = modalEl.querySelector("#rcq-guide");
        const submitBtn = modalEl.querySelector("#rcq-submit");

        if (isSource) guideEl?.focus();
        else termEl?.focus();

        modalEl.querySelector("#reader-calque-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const lang = String(langSel?.value || "zh");
          const term = String(termEl?.value || "").trim();
          const guidance = String(guideEl?.value || "").trim();
          if (!term || !guidance) {
            showToast?.("Both source phrase and guidance are required.", "warning");
            return;
          }
          if (submitBtn) submitBtn.disabled = true;
          try {
            const current = await apiGet(`/api/calques?lang=${encodeURIComponent(lang)}`);
            const nextCalques = {
              ...(current?.calques && typeof current.calques === "object" ? current.calques : {}),
              [term]: guidance,
            };
            await apiPut(`/api/calques?lang=${encodeURIComponent(lang)}`, {
              lang,
              calques: nextCalques,
            });
            closeModal();
            showToast?.(`Saved calque "${term}" (${lang}).`, "success");
          } catch (err) {
            showToast?.(`Failed to save calque: ${err?.message || err}`, "error");
            if (submitBtn) submitBtn.disabled = false;
          }
        });
      },
    });
  }

  function openParagraphRetranslateModal(paragraphIndex) {
    if (!state.slug || !state.currentChapter || !paragraphIndex) return;
    const chIdx = Number(state.currentIndex);
    const slugEnc = encodeURIComponent(state.slug);
    let latestResult = null;

    showModal({
      title: `Re-translate Paragraph ${paragraphIndex} — Chapter ${chIdx}`,
      size: "lg",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <div style="display:grid; grid-template-columns:180px 1fr auto; gap:8px; align-items:end;">
            <div>
              <label for="rp-provider" style="display:block; font-size:0.78rem; font-weight:600; margin-bottom:4px;">Provider</label>
              <select id="rp-provider" class="reader-control" style="width:100%;">
                <option value="anthropic">anthropic</option>
                <option value="gemini">gemini</option>
                <option value="deepseek">deepseek</option>
                <option value="openrouter">openrouter</option>
                <option value="local">local</option>
              </select>
            </div>
            <div>
              <label for="rp-instruction" style="display:block; font-size:0.78rem; font-weight:600; margin-bottom:4px;">Custom Instruction (optional)</label>
              <input id="rp-instruction" class="reader-control" type="text" style="width:100%; box-sizing:border-box;" placeholder="e.g. Make dialogue punchier, keep exact tone..." />
            </div>
            <button type="button" class="reader-btn" id="rp-retry-btn">Retry</button>
          </div>
          <div id="rp-status" style="font-size:0.82rem; color:var(--text-secondary, #a4aec0);">Re-translating paragraph ${paragraphIndex}...</div>
          <div id="rp-diff-slot"></div>
        </div>
      `,
      onMount: (modalEl) => {
        const provSel = modalEl.querySelector("#rp-provider");
        const instrEl = modalEl.querySelector("#rp-instruction");
        const retryBtn = modalEl.querySelector("#rp-retry-btn");
        const statusEl = modalEl.querySelector("#rp-status");
        const diffSlot = modalEl.querySelector("#rp-diff-slot");

        const runParagraphPreview = async () => {
          if (retryBtn) retryBtn.disabled = true;
          if (statusEl) statusEl.textContent = `Re-translating paragraph ${paragraphIndex}...`;
          if (diffSlot) diffSlot.innerHTML = "";
          try {
            const payload = {
              paragraph_index: paragraphIndex,
              provider: provSel?.value || "anthropic",
              custom_instruction: String(instrEl?.value || "").trim(),
            };
            latestResult = await apiPost(
              `/api/books/${slugEnc}/chapters/${chIdx}/retranslate-paragraph`,
              payload
            );
            const costUsd = Number(latestResult?.estimated_cost_usd ?? 0);
            const toks = latestResult?.tokens || {};
            if (statusEl) {
              statusEl.textContent = `Preview ready (${formatNumber(toks.input || 0)} in / ${formatNumber(toks.output || 0)} out · ${formatUsd(costUsd)}).`;
            }
            if (diffSlot) {
              diffSlot.innerHTML = `
                <div class="reader-diff-split">
                  <div>
                    <div style="font-size:0.76rem; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">Before (Paragraph ${paragraphIndex})</div>
                    <div class="reader-diff-pane">${escapeHtml(latestResult?.before_paragraph || "")}</div>
                  </div>
                  <div>
                    <div style="font-size:0.76rem; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">After (Proposed)</div>
                    <div class="reader-diff-pane" style="border-color:rgba(63,185,122,0.45);">${escapeHtml(latestResult?.after_paragraph || "")}</div>
                  </div>
                </div>
                <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:12px;">
                  <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
                  <button type="button" class="reader-btn reader-btn-primary" id="rp-apply-btn">Apply</button>
                </div>
              `;
              diffSlot.querySelector("[data-modal-close]")?.addEventListener("click", () => closeModal());
              const applyBtn = diffSlot.querySelector("#rp-apply-btn");
              applyBtn?.addEventListener("click", async () => {
                const nextFull = String(latestResult?.after_full_text || "").trim();
                if (!nextFull) {
                  showToast?.("Updated chapter text is empty.", "warning");
                  return;
                }
                applyBtn.disabled = true;
                try {
                  const saved = await apiPut(
                    `/api/books/${slugEnc}/chapters/${chIdx}`,
                    {
                      translation: nextFull,
                      expected_version: state.chapterVersion,
                      comment: `Paragraph ${paragraphIndex} re-translate`,
                    }
                  );
                  const updated = saved?.chapter && typeof saved.chapter === "object" ? saved.chapter : saved;
                  const newVer = Number(saved?.version ?? updated?.version ?? (state.chapterVersion + 1));
                  state.chapterVersion = newVer;
                  state.localSavedVersions.add(newVer);
                  state.remoteChapterUpdate = null;

                  const merged = {
                    ...state.currentChapter,
                    ...(updated && typeof updated === "object" ? updated : {}),
                    translation: updated?.translation ?? nextFull,
                    version: newVer,
                  };
                  state.currentChapter = merged;
                  state.draftText = String(merged.translation || "");
                  state.dirty = false;
                  const listIdx = state.chapters.findIndex((c) => Number(c.index) === chIdx);
                  if (listIdx >= 0) {
                    state.chapters[listIdx] = {
                      ...state.chapters[listIdx],
                      qa_status: merged.qa_status,
                      qa_issues: merged.qa_issues,
                      completeness_ratio: merged.completeness_ratio,
                      english_word_count: merged.english_word_count,
                      translation: merged.translation,
                    };
                  }
                  closeModal();
                  if (!state.disposed) renderUI();
                  showToast?.(`Applied Paragraph ${paragraphIndex} update (v${newVer}).`, "success");
                } catch (err) {
                  if (err?.status === 409) {
                    showToast?.(`Version conflict on Chapter ${chIdx}.`, "warning");
                    openConflictModal(err.payload || {});
                  } else {
                    showToast?.(`Apply failed: ${err?.message || err}`, "error");
                    applyBtn.disabled = false;
                  }
                }
              });
            }
          } catch (err) {
            if (statusEl) statusEl.textContent = `Error: ${err?.message || err}`;
            showToast?.(`Paragraph re-translate failed: ${err?.message || err}`, "error");
          } finally {
            if (retryBtn) retryBtn.disabled = false;
          }
        };

        retryBtn?.addEventListener("click", runParagraphPreview);
        runParagraphPreview();
      },
    });
  }

  async function openInspectPromptModal() {
    if (!state.slug || state.currentIndex == null) return;
    const slugEnc = encodeURIComponent(state.slug);
    const chIdx = Number(state.currentIndex);
    const targetLang = getTargetLang() || "en";

    showModal({
      title: `Inspect Prompt — Chapter ${chIdx}`,
      size: "lg",
      bodyHtml: `<div id="reader-prompt-body" style="color:var(--text-secondary, #a4aec0); font-size:0.86rem;">Building rendered prompt preview (zero API cost)...</div>`,
      onMount: async (modalEl) => {
        const bodyEl = modalEl.querySelector("#reader-prompt-body");
        if (!bodyEl) return;
        try {
          const data = await apiGet(
            `/api/books/${slugEnc}/chapters/${chIdx}/prompt-preview?target_lang=${encodeURIComponent(targetLang)}`
          );
          const stats = data?.stats || {};
          const sysInst = String(data?.system_instruction || "");
          const userPrompt = String(data?.user_prompt || "");
          const combinedText = `=== SYSTEM INSTRUCTION ===\n${sysInst}\n\n=== USER PROMPT ===\n${userPrompt}`;

          bodyEl.innerHTML = `
            <div style="display:flex; flex-direction:column; gap:12px; color:var(--text-primary, #e8ecf4);">
              <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                <div class="reader-prompt-stats">
                  <span class="reader-chip">~${formatNumber(stats.approx_tokens || 0)} tokens</span>
                  <span class="reader-chip">Characters: ${formatNumber(stats.characters || 0)}</span>
                  <span class="reader-chip">Hierarchies: ${formatNumber(stats.hierarchies || 0)}</span>
                  <span class="reader-chip">Lore: ${formatNumber(stats.lore_entries || 0)}</span>
                  <span class="reader-chip">Calques: ${formatNumber(stats.calques || 0)}</span>
                  <span class="reader-chip">Prev Recap: ${stats.has_prev_recap ? "Yes" : "No"}</span>
                  <span class="reader-chip">Lookahead: ${
                    stats.has_next_lookahead
                      ? `${formatNumber(stats.lookahead_pct ?? 10)}% (${formatNumber(stats.lookahead_chars || 0)} chars)`
                      : Number(stats.lookahead_pct) === 0
                        ? "Off (0%)"
                        : "None"
                  }</span>
                </div>
                <button type="button" class="reader-btn reader-btn-primary" id="reader-prompt-copy-btn">Copy Full Prompt</button>
              </div>
              <div>
                <div style="font-size:0.78rem; font-weight:700; text-transform:uppercase; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">System Instruction</div>
                <pre class="reader-prompt-pre">${escapeHtml(sysInst)}</pre>
              </div>
              <div>
                <div style="font-size:0.78rem; font-weight:700; text-transform:uppercase; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">Rendered Chapter Prompt</div>
                <pre class="reader-prompt-pre" style="max-height:320px;">${escapeHtml(userPrompt)}</pre>
              </div>
            </div>
          `;

          bodyEl.querySelector("#reader-prompt-copy-btn")?.addEventListener("click", async () => {
            try {
              if (navigator.clipboard?.writeText) {
                await navigator.clipboard.writeText(combinedText);
              } else {
                const ta = document.createElement("textarea");
                ta.value = combinedText;
                ta.style.position = "fixed";
                ta.style.opacity = "0";
                document.body.appendChild(ta);
                ta.select();
                document.execCommand("copy");
                ta.remove();
              }
              showToast?.("Prompt copied to clipboard.", "success");
            } catch (err) {
              showToast?.(`Copy failed: ${err?.message || err}`, "error");
            }
          });
        } catch (err) {
          bodyEl.innerHTML = `<span style="color:#f85149;">Failed to load prompt preview: ${escapeHtml(err?.message || err)}</span>`;
        }
      },
    });
  }

  function openBookReplaceModal() {
    if (!state.slug) return;
    showModal({
      title: "Find & Replace Across Book",
      size: "lg",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px;">
            <div>
              <label for="br-find" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Find *</label>
              <input id="br-find" class="reader-control" type="text" style="width:100%; box-sizing:border-box;" placeholder="Term or pattern to find..." />
            </div>
            <div>
              <label for="br-replace" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Replace With</label>
              <input id="br-replace" class="reader-control" type="text" style="width:100%; box-sizing:border-box;" placeholder="Replacement text..." />
            </div>
          </div>
          <div style="display:flex; flex-wrap:wrap; align-items:center; gap:12px; font-size:0.84rem;">
            <label style="display:inline-flex; align-items:center; gap:5px; cursor:pointer;">
              <input type="checkbox" id="br-case" checked />
              <span>Case-sensitive</span>
            </label>
            <label style="display:inline-flex; align-items:center; gap:5px; cursor:pointer;">
              <input type="checkbox" id="br-whole" />
              <span>Whole-word</span>
            </label>
            <label style="display:inline-flex; align-items:center; gap:5px; cursor:pointer;">
              <input type="checkbox" id="br-regex" />
              <span>Regex</span>
            </label>
            <label style="display:inline-flex; align-items:center; gap:5px;">
              <span>Start Ch:</span>
              <input type="number" id="br-start" class="reader-control" style="width:78px;" min="1" placeholder="1" />
            </label>
            <label style="display:inline-flex; align-items:center; gap:5px;">
              <span>End Ch:</span>
              <input type="number" id="br-end" class="reader-control" style="width:78px;" min="1" placeholder="All" />
            </label>
          </div>
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
            <button type="button" class="reader-btn" id="br-preview-btn">Preview Matches</button>
            <div style="display:flex; gap:8px;">
              <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
              <button type="button" class="reader-btn reader-btn-primary" id="br-apply-btn">Apply to All Chapters</button>
            </div>
          </div>
          <div id="br-results" style="font-size:0.84rem; color:var(--text-secondary, #a4aec0);">
            Enter search criteria and click <strong>Preview Matches</strong>.
          </div>
        </div>
      `,
      onMount: (modalEl) => {
        const findEl = modalEl.querySelector("#br-find");
        const repEl = modalEl.querySelector("#br-replace");
        const caseEl = modalEl.querySelector("#br-case");
        const wholeEl = modalEl.querySelector("#br-whole");
        const regexEl = modalEl.querySelector("#br-regex");
        const startEl = modalEl.querySelector("#br-start");
        const endEl = modalEl.querySelector("#br-end");
        const previewBtn = modalEl.querySelector("#br-preview-btn");
        const applyBtn = modalEl.querySelector("#br-apply-btn");
        const resultsEl = modalEl.querySelector("#br-results");

        findEl?.focus();

        const buildPayload = () => {
          const body = {
            find: String(findEl?.value || ""),
            replace: String(repEl?.value || ""),
            case_sensitive: Boolean(caseEl?.checked),
            whole_word: Boolean(wholeEl?.checked),
            regex: Boolean(regexEl?.checked),
          };
          const sVal = String(startEl?.value || "").trim();
          const eVal = String(endEl?.value || "").trim();
          if (sVal !== "" && Number.isFinite(Number(sVal))) body.start_chapter = Number(sVal);
          if (eVal !== "" && Number.isFinite(Number(eVal))) body.end_chapter = Number(eVal);
          return body;
        };

        previewBtn?.addEventListener("click", async () => {
          const payload = buildPayload();
          if (!payload.find) {
            showToast?.("Enter text or pattern to find.", "warning");
            return;
          }
          previewBtn.disabled = true;
          if (resultsEl) resultsEl.textContent = "Searching chapters...";
          try {
            const res = await apiPost(
              `/api/books/${encodeURIComponent(state.slug)}/replace/preview`,
              payload
            );
            const matches = Array.isArray(res?.matches)
              ? res.matches
              : Array.isArray(res?.chapters)
              ? res.chapters
              : Array.isArray(res?.results)
              ? res.results
              : [];
            const totalMatches =
              res?.total_matches ??
              res?.total_replacements ??
              matches.reduce((sum, m) => sum + Number(m?.count ?? m?.matches ?? 1), 0);
            const chMatched = res?.chapters_matched ?? matches.length;

            if (!resultsEl) return;
            if (matches.length === 0 || Number(totalMatches) === 0) {
              resultsEl.innerHTML = `<span>0 matches found across chapters.</span>`;
            } else {
              resultsEl.innerHTML = `
                <div style="margin-bottom:8px; color:var(--text-primary, #e8ecf4);">
                  Found <strong>${formatNumber(totalMatches)}</strong> match${totalMatches === 1 ? "" : "es"} in <strong>${formatNumber(chMatched)}</strong> chapter${chMatched === 1 ? "" : "s"}:
                </div>
                <div class="reader-replace-list">
                  ${matches
                    .slice(0, 60)
                    .map((m) => {
                      const idx = m?.index ?? m?.chapter_index ?? m?.chapter ?? "?";
                      const cnt = m?.count ?? m?.matches ?? (Array.isArray(m?.snippets) ? m.snippets.length : 1);
                      const snippets = Array.isArray(m?.snippets)
                        ? m.snippets
                        : m?.snippet
                        ? [m.snippet]
                        : [];
                      return `
                        <div class="reader-replace-item">
                          <div><strong>Chapter ${escapeHtml(String(idx))}</strong> &mdash; ${escapeHtml(String(cnt))} match${cnt === 1 ? "" : "es"}</div>
                          ${snippets
                            .slice(0, 3)
                            .map((sn) => {
                              const text = typeof sn === "string" ? sn : sn?.before || sn?.line || sn?.text || JSON.stringify(sn);
                              return `<div class="reader-replace-snippet">${escapeHtml(text)}</div>`;
                            })
                            .join("")}
                        </div>
                      `;
                    })
                    .join("")}
                </div>
              `;
            }
          } catch (err) {
            if (resultsEl) {
              resultsEl.innerHTML = `<span style="color:#f85149;">Preview failed: ${escapeHtml(err?.message || err)}</span>`;
            }
          } finally {
            previewBtn.disabled = false;
          }
        });

        applyBtn?.addEventListener("click", async () => {
          const payload = buildPayload();
          if (!payload.find) {
            showToast?.("Enter text or pattern to find.", "warning");
            return;
          }
          applyBtn.disabled = true;
          try {
            const res = await apiPost(
              `/api/books/${encodeURIComponent(state.slug)}/replace/apply`,
              payload
            );
            const chCount = res?.chapters_updated ?? res?.updated_chapters ?? res?.chapters_matched ?? 0;
            const repCount = res?.replacements ?? res?.total_replacements ?? res?.total_matches ?? 0;
            closeModal();
            showToast?.(`Replaced ${repCount} match(es) across ${chCount} chapter(s).`, "success");
            await loadBookChapters();
            if (!state.disposed) renderUI();
          } catch (err) {
            showToast?.(`Replace failed: ${err?.message || err}`, "error");
            applyBtn.disabled = false;
          }
        });
      },
    });
  }

  async function handleReExport() {
    if (!state.slug || state.exporting) return;
    state.exporting = true;
    renderUI();
    try {
      const res = await apiPost(`/api/books/${encodeURIComponent(state.slug)}/export`, {
        formats: ["epub", "html"],
      });
      const jobId = res?.job_id || res?.id || res?.job?.id;
      if (jobId) {
        showToast?.("Export started — opening job monitor", "success");
        window.location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
        return;
      }
      showToast?.("EPUB & HTML re-exported successfully.", "success");
    } catch (err) {
      showToast?.(`Export failed: ${err.message || err}`, "error");
    } finally {
      state.exporting = false;
      renderUI();
    }
  }

  function renderInspector(ch, footnotes) {
    if (!ch) return "";
    const ratio = ch.completeness_ratio !== undefined && ch.completeness_ratio !== null
      ? Number(ch.completeness_ratio)
      : computeBodyWordsAndRatio(ch.translation, ch.hanzi_count).ratio;
    const hanziCount = Number(ch.hanzi_count) || 0;
    const enWords = Number(ch.english_word_count) || computeBodyWordsAndRatio(ch.translation, hanziCount).words;
    const retries = Number(ch.retries) || 0;
    const qaIssues = Array.isArray(ch.qa_issues) ? ch.qa_issues : [];
    const initIssues = Array.isArray(ch.initial_qa_issues) ? ch.initial_qa_issues : [];
    const ctx = ch.matched_context && typeof ch.matched_context === "object" ? ch.matched_context : {};
    const structuredNotes = Array.isArray(ch.tl_notes) ? ch.tl_notes : [];
    const bookmarks = state.library?.bookmarks || [];
    const highlights = state.library?.highlights || [];
    const isBookmarked = bookmarks.some((b) => Number(b.chapter_index) === Number(ch.index));

    return `
      <aside class="reader-inspector">
        <div class="reader-panel-section">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:10px;">
            <span class="reader-panel-title" style="margin:0;">Chapter QA</span>
            <div style="display:flex; align-items:center; gap:6px;">
              ${statusBadgeHtml(ch.qa_status)}
              <button type="button" class="reader-btn" id="reader-inspector-ai-btn" style="padding:3px 8px; font-size:0.76rem;" title="Open AI Chapter Workbench">AI Actions</button>
            </div>
          </div>
          <div class="reader-metrics-grid">
            <div class="reader-metric">
              <div class="reader-metric-label">Completeness</div>
              <div class="reader-metric-val" style="color:${ratioClassColor(ratio, hanziCount)};">${ratio.toFixed(3)}</div>
            </div>
            <div class="reader-metric">
              <div class="reader-metric-label">Retries</div>
              <div class="reader-metric-val">${formatNumber(retries)}</div>
            </div>
            <div class="reader-metric">
              <div class="reader-metric-label">Hanzi Count</div>
              <div class="reader-metric-val">${formatNumber(hanziCount)}</div>
            </div>
            <div class="reader-metric">
              <div class="reader-metric-label">EN Words</div>
              <div class="reader-metric-val">${formatNumber(enWords)}</div>
            </div>
          </div>
        </div>

        <div class="reader-panel-section">
          <h4 class="reader-panel-title">Active QA Issues (${qaIssues.length})</h4>
          ${
            qaIssues.length === 0
              ? `<div style="font-size:0.84rem; color:#3fb950;">No active QA issues.</div>`
              : `<ul class="reader-issue-list" style="color:#f85149;">${qaIssues.map((i) => `<li>${escapeHtml(String(i))}</li>`).join("")}</ul>`
          }
        </div>

        ${
          initIssues.length > 0
            ? `
              <div class="reader-panel-section">
                <h4 class="reader-panel-title">Initial QA Issues (Pre-Heal)</h4>
                <ul class="reader-issue-list" style="color:var(--text-secondary, #8b949e);">
                  ${initIssues.map((i) => `<li>${escapeHtml(String(i))}</li>`).join("")}
                </ul>
              </div>
            `
            : ""
        }

        <div class="reader-panel-section">
          <h4 class="reader-panel-title">Matched Story Bible Context</h4>
          ${renderContextChips("Characters", ctx.characters)}
          ${renderContextChips("Hierarchies", ctx.hierarchies)}
          ${renderContextChips("Lore Terms", ctx.lore_entries)}
          ${
            !ctx.characters?.length && !ctx.hierarchies?.length && !ctx.lore_entries?.length
              ? `<div style="font-size:0.84rem; color:var(--text-secondary, #8b949e);">No Story Bible context matched.</div>`
              : ""
          }
        </div>

        <div class="reader-panel-section">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:8px;">
            <h4 class="reader-panel-title" style="margin:0;">Bookmarks (${bookmarks.length})</h4>
            <button type="button" class="reader-btn" id="reader-inspector-bm-btn" style="padding:3px 8px; font-size:0.76rem;">
              ${isBookmarked ? "Bookmarked ★" : "+ Bookmark"}
            </button>
          </div>
          ${
            bookmarks.length === 0
              ? `<div style="font-size:0.82rem; color:var(--text-secondary, #8b949e);">No bookmarks saved for this book yet.</div>`
              : `
                <div class="reader-lib-list">
                  ${bookmarks
                    .map(
                      (bm) => `
                        <div class="reader-lib-item">
                          <div class="reader-lib-head">
                            <button type="button" class="reader-lib-link" data-jump-chapter="${bm.chapter_index}">
                              ${escapeHtml(bm.label || `Chapter ${bm.chapter_index}`)}
                            </button>
                            <button type="button" class="reader-lib-del" data-del-bookmark="${escapeHtml(bm.id)}" title="Delete bookmark">&times;</button>
                          </div>
                          ${bm.note ? `<div style="color:var(--text-secondary, #8b949e);">${escapeHtml(bm.note)}</div>` : ""}
                        </div>
                      `
                    )
                    .join("")}
                </div>
              `
          }
        </div>

        <div class="reader-panel-section">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:8px;">
            <h4 class="reader-panel-title" style="margin:0;">Highlights (${highlights.length})</h4>
            <button type="button" class="reader-btn" id="reader-inspector-hl-btn" style="padding:3px 8px; font-size:0.76rem;">+ Highlight</button>
          </div>
          ${
            highlights.length === 0
              ? `<div style="font-size:0.82rem; color:var(--text-secondary, #8b949e);">Select prose or click + Highlight to save quotes &amp; notes.</div>`
              : `
                <div class="reader-lib-list">
                  ${highlights
                    .map(
                      (hl) => `
                        <div class="reader-lib-item">
                          <div class="reader-lib-head">
                            <button type="button" class="reader-lib-link" data-jump-chapter="${hl.chapter_index}">
                              Ch ${escapeHtml(String(hl.chapter_index))}
                            </button>
                            <button type="button" class="reader-lib-del" data-del-highlight="${escapeHtml(hl.id)}" title="Delete highlight">&times;</button>
                          </div>
                          <div style="font-style:italic; overflow-wrap:anywhere;">&ldquo;${escapeHtml(hl.text.length > 140 ? `${hl.text.slice(0, 140)}…` : hl.text)}&rdquo;</div>
                          ${hl.note ? `<div style="color:var(--text-secondary, #8b949e);">${escapeHtml(hl.note)}</div>` : ""}
                        </div>
                      `
                    )
                    .join("")}
                </div>
              `
          }
        </div>

        <div class="reader-panel-section">
          <h4 class="reader-panel-title">Translator's Notes (${structuredNotes.length || footnotes.length})</h4>
          ${
            footnotes.length === 0
              ? `<div style="font-size:0.84rem; color:var(--text-secondary, #8b949e);">No translator's notes in this chapter.</div>`
              : `
                <div style="display:flex; flex-direction:column; gap:8px;">
                  ${footnotes
                    .map(
                      (fn) => `
                        <div style="font-size:0.82rem; padding:7px 9px; border-radius:6px; background:var(--bg-input, #0d1117); border:1px solid var(--border-color, #30363d);">
                          <strong>[${escapeHtml(fn.num)}]</strong>
                          ${fn.anchor_text ? `<em>${escapeHtml(fn.anchor_text)}</em>: ` : ""}
                          <span>${escapeHtml(fn.note)}</span>
                        </div>
                      `
                    )
                    .join("")}
                </div>
              `
          }
        </div>
      </aside>
    `;
  }

  function renderMainStage(ch, footnotes, workingBody) {
    if (state.loadingChapter) {
      return `<div class="reader-stage reader-theme-${state.theme}"><p>Loading chapter ${state.currentIndex}...</p></div>`;
    }
    if (!ch) {
      return `<div class="reader-stage reader-theme-${state.theme}"><p>Select a chapter to begin reading.</p></div>`;
    }

    const { heading } = extractHeadingAndBody(ch);
    const rtl = isRtlTarget();
    const rtlAttr = rtl ? ' dir="rtl"' : "";
    const chapterIllustrations = (state.illustrations || []).filter(
      (ill) => Number(ill?.chapter_index) === Number(ch.index) && ill?.url
    );
    const illustrationsHtml = chapterIllustrations.length > 0
      ? chapterIllustrations
          .map((ill) => {
            const cap = String(ill?.alt || ill?.caption || "");
            return `
              <figure class="reader-illustration">
                <img src="${escapeHtml(String(ill.url))}" alt="${escapeHtml(cap || `Chapter ${ch.index} illustration`)}" loading="lazy" />
                ${cap ? `<figcaption>${escapeHtml(cap)}</figcaption>` : ""}
              </figure>
            `;
          })
          .join("")
      : "";

    if (state.viewMode === "reading") {
      const activeTtsIdx = state.ttsStatus !== "idle" ? state.ttsParaIndex : -1;
      const { prev, next, pos = -1, list = [] } = getNeighbors();
      const { words: chapterWords } = computeBodyWordsAndRatio(workingBody, ch.hanzi_count);
      const readMins = Math.max(1, Math.round((chapterWords || 0) / 230));
      const metaLine = [
        ch.source_title ? escapeHtml(ch.source_title) : "",
        `~${formatNumber(readMins)} min read (${formatNumber(chapterWords)} words)`,
      ]
        .filter(Boolean)
        .join(" · ");
      return `
        <div class="reader-stage reader-theme-${state.theme}"${rtlAttr} style="--reader-font-size: ${state.fontSize}px;">
          <div class="reader-progress-track" aria-hidden="true">
            <div class="reader-progress-fill" id="reader-progress-fill"></div>
          </div>
          <article class="reader-prose">
            <div class="reader-source-subtitle">${metaLine}</div>
            <h1 class="reader-chapter-title${activeTtsIdx === 0 ? " reader-tts-active" : ""}" data-tts-para="0">${escapeHtml(heading)}</h1>
            ${illustrationsHtml}
            ${renderReadingBodyHtml(workingBody, footnotes, activeTtsIdx)}
          </article>
          ${renderFootnotesSection(footnotes, state.activeFnId)}
          <div class="reader-bottom-nav">
            <button type="button" class="reader-btn" id="reader-bottom-prev-btn" ${!prev ? "disabled" : ""}>← Previous Chapter</button>
            <span style="font-size:0.84rem; color:var(--reader-muted);">Ch ${escapeHtml(String(ch.index))} (${pos >= 0 ? pos + 1 : "?"} of ${list.length})</span>
            <button type="button" class="reader-btn reader-btn-primary" id="reader-bottom-next-btn" ${!next ? "disabled" : ""}>Next Chapter →</button>
          </div>
        </div>
      `;
    }

    if (state.viewMode === "bilingual") {
      return `
        <div class="reader-stage reader-theme-${state.theme}" style="--reader-font-size: ${state.fontSize}px;">
          ${renderBilingualHtml(ch, footnotes, rtl)}
          ${renderFootnotesSection(footnotes, state.activeFnId)}
        </div>
      `;
    }

    const { words, ratio } = computeBodyWordsAndRatio(state.draftText, ch.hanzi_count);
    const ratioColor = ratioClassColor(ratio, ch.hanzi_count);

    return `
      <div class="reader-stage reader-theme-${state.theme}" style="--reader-font-size: ${state.fontSize}px;">
        <div class="reader-edit-grid">
          <div class="reader-edit-pane">
            <div style="display:flex; justify-content:space-between; align-items:center;">
              <strong>Raw Source Reference</strong>
              <span style="font-size:0.82rem; color:var(--reader-muted);">${escapeHtml(ch.source_title || "")} (${formatNumber(ch.hanzi_count || 0)} chars)</span>
            </div>
            <div class="reader-edit-raw">${escapeHtml(ch.raw_text || "Raw source text not available.")}</div>
          </div>
          <div class="reader-edit-pane">
            <div class="reader-edit-bar">
              <div>
                <strong id="reader-edit-version-label">Translation (v${escapeHtml(String(state.chapterVersion))})</strong>
                <span id="reader-edit-dirty-badge" class="reader-badge reader-badge-heal" style="margin-left:6px; display:${state.dirty ? "inline-flex" : "none"};">Unsaved</span>
              </div>
              <div style="display:flex; align-items:center; gap:12px;">
                <span>Words: <strong id="reader-edit-words">${formatNumber(words)}</strong></span>
                <span>Ratio: <strong id="reader-edit-ratio" style="color:${ratioColor};">${ratio.toFixed(3)}</strong></span>
              </div>
            </div>
            ${renderCrdtBarHtml()}
            <textarea id="reader-edit-textarea" class="reader-edit-textarea"${rtlAttr}${state.crdtReadonly ? " readonly" : ""} spellcheck="true">${escapeHtml(state.draftText)}</textarea>
            <div style="display:flex; justify-content:flex-end; gap:8px;">
              <button type="button" class="reader-btn" id="reader-edit-history-btn">History</button>
              <button type="button" class="reader-btn" id="reader-edit-reset" ${!state.dirty || state.saving || state.crdtReadonly ? "disabled" : ""}>Reset</button>
              <button type="button" class="reader-btn reader-btn-primary" id="reader-edit-save" ${state.saving || state.crdtReadonly ? "disabled" : ""}>
                ${state.saving ? "Saving..." : "Save Translation"}
              </button>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  function renderTtsBar() {
    if (!state.ttsOpen) return "";
    if (!state.ttsSupported) {
      return `
        <div class="reader-tts-bar" role="region" aria-label="Audiobook Read-Aloud">
          <strong>Audiobook Read-Aloud:</strong>
          <span style="color:var(--text-secondary, #a4aec0);">Web Speech API (<code>window.speechSynthesis</code>) is not supported in this browser.</span>
        </div>
      `;
    }
    const totalBlocks = state.currentChapter ? extractSpeakableParagraphs(state.currentChapter).length : 0;
    const playLabel =
      state.ttsStatus === "playing" ? "⏸ Pause" : state.ttsStatus === "paused" ? "▶ Resume" : "▶ Play";
    const statusText =
      state.ttsStatus === "idle"
        ? `Ready (${totalBlocks} blocks)`
        : `${state.ttsStatus === "paused" ? "Paused" : "Speaking"} ${Math.min(state.ttsParaIndex + 1, totalBlocks)} / ${totalBlocks}`;

    return `
      <div class="reader-tts-bar" role="region" aria-label="Audiobook Read-Aloud">
        <button type="button" id="reader-tts-play" class="reader-btn reader-btn-primary" ${!state.currentChapter ? "disabled" : ""}>${playLabel}</button>
        <button type="button" id="reader-tts-stop" class="reader-btn" ${state.ttsStatus === "idle" ? "disabled" : ""}>■ Stop</button>
        <label style="display:inline-flex; align-items:center; gap:6px;">
          <span>Voice</span>
          <select id="reader-tts-voice" class="reader-control" style="max-width:220px;">
            ${renderVoiceOptionsHtml()}
          </select>
        </label>
        <label class="reader-font-wrap" title="Speech Speed">
          <span>Speed</span>
          <input id="reader-tts-rate" type="range" min="0.8" max="2.0" step="0.1" value="${state.ttsRate}" />
          <span id="reader-tts-rate-val">${Number(state.ttsRate).toFixed(1)}x</span>
        </label>
        <label style="display:inline-flex; align-items:center; gap:5px; cursor:pointer;">
          <input id="reader-tts-auto" type="checkbox" ${state.ttsAutoChapter ? "checked" : ""} />
          <span>Auto-next chapter</span>
        </label>
        <span id="reader-tts-status" style="margin-left:auto; color:var(--text-secondary, #a4aec0);">${escapeHtml(statusText)}</span>
      </div>
    `;
  }

  function renderUI() {
    if (state.disposed) return;

    const counts = {
      all: state.chapters.length,
      flagged: state.chapters.filter((c) => c.qa_status === "flagged").length,
      auto_healed: state.chapters.filter((c) => c.qa_status === "auto_healed").length,
      passed_first_try: state.chapters.filter((c) => c.qa_status === "passed_first_try").length,
    };

    const filteredChapters = getFilteredChapters();
    const { prev, next } = getNeighbors();

    let workingBody = "";
    let footnotes = [];
    if (state.currentChapter) {
      const parsed = extractHeadingAndBody(state.currentChapter);
      const prep = prepareChapterFootnotes(parsed.body, state.currentChapter.tl_notes);
      workingBody = prep.workingBody;
      footnotes = prep.footnotes;
    }

    container.innerHTML = `
      <div class="reader-shell">
        <div class="reader-toolbar">
          <div class="reader-toolbar-group">
            <select id="reader-filter-select" class="reader-control" title="Filter chapters by QA status">
              <option value="all" ${state.filterStatus === "all" ? "selected" : ""}>All (${counts.all})</option>
              <option value="flagged" ${state.filterStatus === "flagged" ? "selected" : ""}>Flagged (${counts.flagged})</option>
              <option value="auto_healed" ${state.filterStatus === "auto_healed" ? "selected" : ""}>Auto-Healed (${counts.auto_healed})</option>
              <option value="passed_first_try" ${state.filterStatus === "passed_first_try" ? "selected" : ""}>Passed First Try (${counts.passed_first_try})</option>
            </select>

            <input
              id="reader-chapter-search"
              type="search"
              class="reader-control reader-search-input"
              placeholder="Search ch / title..."
              value="${escapeHtml(state.searchQuery)}"
              title="Filter chapter picker by number or title"
            />

            <select id="reader-chapter-select" class="reader-control reader-chapter-select" title="Jump to chapter">
              ${
                filteredChapters.length === 0
                  ? `<option value="">No matching chapters</option>`
                  : filteredChapters
                      .map((ch) => {
                        const title = getChapterShortTitle(ch);
                        const label = `Ch ${ch.index} — ${title} [${statusShortLabel(ch.qa_status)}]`;
                        const selected = Number(ch.index) === Number(state.currentIndex) ? "selected" : "";
                        return `<option value="${ch.index}" ${selected}>${escapeHtml(label)}</option>`;
                      })
                      .join("")
              }
            </select>

            <button type="button" id="reader-prev-btn" class="reader-btn" ${!prev ? "disabled" : ""} title="Previous chapter (Left Arrow)">&larr; Prev</button>
            <button type="button" id="reader-next-btn" class="reader-btn" ${!next ? "disabled" : ""} title="Next chapter (Right Arrow)">Next &rarr;</button>
          </div>

          <div class="reader-toolbar-group">
            <div class="reader-segmented" role="tablist" aria-label="View Mode">
              <button type="button" data-mode="reading" class="${state.viewMode === "reading" ? "active" : ""}">Reading (EN)</button>
              <button type="button" data-mode="bilingual" class="${state.viewMode === "bilingual" ? "active" : ""}">Bilingual Split (ZH | EN)</button>
              <button type="button" data-mode="edit" class="${state.viewMode === "edit" ? "active" : ""}">Edit Mode</button>
            </div>

            <select id="reader-theme-select" class="reader-control" title="Reader Theme">
              <option value="dark" ${state.theme === "dark" ? "selected" : ""}>Dark</option>
              <option value="sepia" ${state.theme === "sepia" ? "selected" : ""}>Sepia</option>
              <option value="light" ${state.theme === "light" ? "selected" : ""}>Light</option>
            </select>

            <label class="reader-font-wrap" title="Font Size">
              <span>Size</span>
              <input id="reader-font-slider" type="range" min="14" max="24" step="1" value="${state.fontSize}" />
              <span id="reader-font-value">${state.fontSize}px</span>
            </label>
          </div>

          <div class="reader-toolbar-spacer"></div>

          <div class="reader-toolbar-group">
            ${renderCollabPillHtml()}
            <button type="button" id="reader-focus-btn" class="reader-btn ${state.focusMode ? "reader-btn-primary" : ""}" title="Hide or show the side inspector panel">
              ${state.focusMode ? "Show Inspector" : "Focus Mode"}
            </button>
            <button type="button" id="reader-tts-toggle" class="reader-btn ${state.ttsOpen ? "reader-btn-primary" : ""}" ${!state.slug || state.noTranslation ? "disabled" : ""} title="Toggle Audiobook Read-Aloud Bar">
              🔊 Read Aloud
            </button>
            <button type="button" id="reader-history-btn" class="reader-btn" ${!state.currentChapter ? "disabled" : ""} title="View Chapter Revision History &amp; Restore">
              History (v${escapeHtml(String(state.chapterVersion))})
            </button>
            <button type="button" id="reader-comments-btn" class="reader-btn" ${!state.currentChapter ? "disabled" : ""} title="Open Chapter Comments">
              Comments
            </button>
            ${
              state.illustrations.length > 0
                ? `<button type="button" id="reader-illustrations-btn" class="reader-btn" title="View Book Illustrations">🖼 Illustrations (${state.illustrations.length})</button>`
                : ""
            }
            <button type="button" id="reader-bookmark-btn" class="reader-btn" ${!state.currentChapter ? "disabled" : ""} title="Bookmark Current Chapter">
              ${(state.library?.bookmarks || []).some((b) => Number(b.chapter_index) === Number(state.currentIndex)) ? "★ Bookmarked" : "Bookmark Chapter"}
            </button>
            <button type="button" id="reader-highlight-btn" class="reader-btn" ${!state.currentChapter ? "disabled" : ""} title="Save selected prose or manual quote + note">
              Save Highlight
            </button>
            <button type="button" id="reader-ai-btn" class="reader-btn" ${!state.currentChapter ? "disabled" : ""} title="AI Retranslate / Heal / Polish">
              AI Actions
            </button>
            <button type="button" id="reader-inspect-prompt-btn" class="reader-btn" ${!state.currentChapter ? "disabled" : ""} title="Inspect rendered system &amp; chapter prompt (zero API cost)">
              Inspect Prompt
            </button>
            <button type="button" id="reader-replace-btn" class="reader-btn" ${!state.slug || state.noTranslation ? "disabled" : ""} title="Find & Replace Across Book">
              Find &amp; Replace Across Book
            </button>
            <button type="button" id="reader-export-btn" class="reader-btn" ${!state.slug || state.noTranslation || state.exporting ? "disabled" : ""}>
              ${state.exporting ? "Exporting..." : "Re-Export EPUB"}
            </button>
            <button type="button" id="reader-audiobook-btn" class="reader-btn" ${!state.slug || state.noTranslation ? "disabled" : ""} title="Export Neural Audiobook (M4B / MP3 ZIP)">
              🎧 Export Audiobook
            </button>
            <a class="reader-btn" href="#/audit/${encodeURIComponent(state.slug || "")}">View Audit</a>
          </div>
        </div>

        ${renderTtsBar()}
        <div id="reader-update-banner-slot">${renderUpdateBannerHtml()}</div>

        ${
          !state.slug
            ? `
              <div class="reader-empty">
                <h2 style="margin:0;">No Book Selected</h2>
                <p style="margin:0; color:var(--text-secondary, #8b949e);">Select a book from the catalog or run the translation pipeline to start reading.</p>
                <a class="reader-btn reader-btn-primary" href="#/pipeline">Open Pipeline Runner</a>
              </div>
            `
            : state.noTranslation
              ? `
                <div class="reader-empty">
                  <h2 style="margin:0;">No Translated Chapters Found</h2>
                  <p style="margin:0; color:var(--text-secondary, #8b949e);">
                    <code>${escapeHtml(state.slug)}</code> does not have a <code>translated.json</code> file yet.
                  </p>
                  <button type="button" id="reader-open-pipeline" class="reader-btn reader-btn-primary">Open Pipeline Runner</button>
                </div>
              `
              : `
                <div class="reader-workspace ${state.focusMode ? "is-focus" : ""}">
                  ${renderMainStage(state.currentChapter, footnotes, workingBody)}
                  ${state.focusMode ? "" : renderInspector(state.currentChapter, footnotes)}
                </div>
              `
        }
      </div>
      <div id="reader-sel-popover" class="reader-sel-popover" role="toolbar" aria-label="Selection actions">
        <button type="button" class="reader-sel-btn" id="reader-pop-bible">Lock in Bible</button>
        <button type="button" class="reader-sel-btn" id="reader-pop-calque">Add Calque</button>
        <button type="button" class="reader-sel-btn reader-sel-btn-primary" id="reader-pop-retranslate">Re-translate Paragraph</button>
      </div>
    `;

    hideSelectionPopover();
    bindEvents();
  }

  function bindEvents() {
    const filterSel = container.querySelector("#reader-filter-select");
    filterSel?.addEventListener("change", (e) => {
      state.filterStatus = e.target.value;
      renderUI();
    });

    const searchInput = container.querySelector("#reader-chapter-search");
    searchInput?.addEventListener("input", (e) => {
      const selStart = e.target.selectionStart;
      state.searchQuery = e.target.value;
      renderUI();
      const restored = container.querySelector("#reader-chapter-search");
      if (restored) {
        restored.focus();
        if (typeof selStart === "number") restored.setSelectionRange(selStart, selStart);
      }
    });
    searchInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        const matches = getFilteredChapters();
        if (matches.length > 0) {
          loadChapterDetail(matches[0].index);
        }
      }
    });

    const chapterSel = container.querySelector("#reader-chapter-select");
    chapterSel?.addEventListener("change", (e) => {
      if (e.target.value) loadChapterDetail(Number(e.target.value));
    });

    container.querySelector("#reader-prev-btn")?.addEventListener("click", () => {
      const { prev } = getNeighbors();
      if (prev) loadChapterDetail(prev.index);
    });

    container.querySelector("#reader-next-btn")?.addEventListener("click", () => {
      const { next } = getNeighbors();
      if (next) loadChapterDetail(next.index);
    });

    container.querySelector("#reader-bottom-prev-btn")?.addEventListener("click", () => {
      const { prev } = getNeighbors();
      if (prev) loadChapterDetail(prev.index);
    });

    container.querySelector("#reader-bottom-next-btn")?.addEventListener("click", () => {
      const { next } = getNeighbors();
      if (next) loadChapterDetail(next.index);
    });

    container.querySelector("#reader-focus-btn")?.addEventListener("click", () => {
      state.focusMode = !state.focusMode;
      setStoredSetting(STORAGE_FOCUS_KEY, state.focusMode ? "1" : "0");
      renderUI();
    });

    container.querySelectorAll("[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.getAttribute("data-mode");
        if (!VALID_MODES.has(mode)) return;
        state.viewMode = mode;
        setStoredSetting(STORAGE_MODE_KEY, mode);
        renderUI();
        sendPresenceHeartbeat(false);
        if (mode === "edit") {
          connectCrdtWs();
        } else {
          disconnectCrdtWs();
        }
      });
    });

    container.querySelector("#reader-theme-select")?.addEventListener("change", (e) => {
      const theme = e.target.value;
      if (!VALID_THEMES.has(theme)) return;
      state.theme = theme;
      setStoredSetting(STORAGE_THEME_KEY, theme);
      renderUI();
    });

    const fontSlider = container.querySelector("#reader-font-slider");
    fontSlider?.addEventListener("input", (e) => {
      const size = Number(e.target.value);
      state.fontSize = size;
      setStoredSetting(STORAGE_FONT_SIZE_KEY, size);
      const valLabel = container.querySelector("#reader-font-value");
      if (valLabel) valLabel.textContent = `${size}px`;
      const stage = container.querySelector(".reader-stage");
      if (stage) stage.style.setProperty("--reader-font-size", `${size}px`);
    });

    container.querySelector("#reader-export-btn")?.addEventListener("click", handleReExport);

    // v4.0 TTS bar controls
    container.querySelector("#reader-tts-toggle")?.addEventListener("click", () => {
      state.ttsOpen = !state.ttsOpen;
      renderUI();
    });
    container.querySelector("#reader-tts-play")?.addEventListener("click", toggleTtsPlayPause);
    container.querySelector("#reader-tts-stop")?.addEventListener("click", () => stopTts(true));
    container.querySelector("#reader-tts-voice")?.addEventListener("change", (e) => {
      state.ttsVoiceUri = e.target.value;
      setStoredSetting(STORAGE_TTS_VOICE_KEY, state.ttsVoiceUri);
      if (state.ttsStatus === "playing") {
        speakParagraph(state.ttsParaIndex);
      }
    });
    container.querySelector("#reader-tts-rate")?.addEventListener("input", (e) => {
      const rate = Number(e.target.value);
      state.ttsRate = rate;
      setStoredSetting(STORAGE_TTS_RATE_KEY, rate);
      const lbl = container.querySelector("#reader-tts-rate-val");
      if (lbl) lbl.textContent = `${rate.toFixed(1)}x`;
      if (state.ttsStatus === "playing") {
        speakParagraph(state.ttsParaIndex);
      }
    });
    container.querySelector("#reader-tts-auto")?.addEventListener("change", (e) => {
      state.ttsAutoChapter = Boolean(e.target.checked);
      setStoredSetting(STORAGE_TTS_AUTO_KEY, state.ttsAutoChapter ? "1" : "0");
    });

    // v4.0 Capture selection inside reader stage for highlights & floating popover
    const stageEl = container.querySelector(".reader-stage");
    const captureSelection = () => {
      const sel = window.getSelection?.()?.toString().trim() || "";
      if (sel) state.lastSelectedText = sel;
      setTimeout(syncSelectionPopover, 0);
    };
    stageEl?.addEventListener("mouseup", captureSelection);
    stageEl?.addEventListener("keyup", captureSelection);

    const selPopover = container.querySelector("#reader-sel-popover");
    selPopover?.addEventListener("mousedown", (e) => {
      e.preventDefault();
    });
    selPopover?.querySelector("#reader-pop-bible")?.addEventListener("click", () => {
      const info = activeSelection || detectReaderSelection();
      hideSelectionPopover();
      if (info?.text) openLockBibleModal(info.text, info.pane);
    });
    selPopover?.querySelector("#reader-pop-calque")?.addEventListener("click", () => {
      const info = activeSelection || detectReaderSelection();
      hideSelectionPopover();
      if (info?.text) openAddCalqueModal(info.text, info.pane);
    });
    selPopover?.querySelector("#reader-pop-retranslate")?.addEventListener("click", () => {
      const info = activeSelection || detectReaderSelection();
      hideSelectionPopover();
      if (info?.paragraphIndex >= 1) {
        openParagraphRetranslateModal(info.paragraphIndex);
      } else {
        showToast?.("Select text inside a translated paragraph to re-translate.", "warning");
      }
    });

    // v4.0 Bookmarks, Highlights, AI Workbench, Book-Wide Replace
    container.querySelector("#reader-bookmark-btn")?.addEventListener("click", handleBookmarkChapter);
    container.querySelector("#reader-inspector-bm-btn")?.addEventListener("click", handleBookmarkChapter);

    const triggerHighlightModal = () => {
      const liveSel = window.getSelection?.()?.toString().trim() || "";
      const prefill = liveSel || state.lastSelectedText || "";
      openHighlightModal(prefill);
    };
    container.querySelector("#reader-highlight-btn")?.addEventListener("mousedown", () => {
      const liveSel = window.getSelection?.()?.toString().trim() || "";
      if (liveSel) state.lastSelectedText = liveSel;
    });
    container.querySelector("#reader-highlight-btn")?.addEventListener("click", triggerHighlightModal);
    container.querySelector("#reader-inspector-hl-btn")?.addEventListener("mousedown", () => {
      const liveSel = window.getSelection?.()?.toString().trim() || "";
      if (liveSel) state.lastSelectedText = liveSel;
    });
    container.querySelector("#reader-inspector-hl-btn")?.addEventListener("click", triggerHighlightModal);

    container.querySelectorAll("[data-jump-chapter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-jump-chapter"));
        if (Number.isFinite(idx)) loadChapterDetail(idx);
      });
    });
    container.querySelectorAll("[data-del-bookmark]").forEach((btn) => {
      btn.addEventListener("click", () => handleDeleteBookmark(btn.getAttribute("data-del-bookmark")));
    });
    container.querySelectorAll("[data-del-highlight]").forEach((btn) => {
      btn.addEventListener("click", () => handleDeleteHighlight(btn.getAttribute("data-del-highlight")));
    });

    container.querySelector("#reader-ai-btn")?.addEventListener("click", openAiWorkbenchModal);
    container.querySelector("#reader-inspect-prompt-btn")?.addEventListener("click", openInspectPromptModal);
    container.querySelector("#reader-inspector-ai-btn")?.addEventListener("click", openAiWorkbenchModal);
    container.querySelector("#reader-history-btn")?.addEventListener("click", openRevisionHistoryModal);
    container.querySelector("#reader-edit-history-btn")?.addEventListener("click", openRevisionHistoryModal);
    container.querySelector("#reader-comments-btn")?.addEventListener("click", openCommentsModal);
    container.querySelector("#reader-illustrations-btn")?.addEventListener("click", openIllustrationsModal);
    container.querySelector("#reader-reload-latest-btn")?.addEventListener("click", () => {
      state.remoteChapterUpdate = null;
      loadChapterDetail(state.currentIndex, false);
    });
    container.querySelector("#reader-dismiss-update-btn")?.addEventListener("click", () => {
      state.remoteChapterUpdate = null;
      updateRemoteBannerDom();
    });
    container.querySelector("#reader-replace-btn")?.addEventListener("click", openBookReplaceModal);
    container.querySelector("#reader-audiobook-btn")?.addEventListener("click", () => {
      if (state.slug) openAudiobookModal(state.slug, state.bookTitle || state.slug);
    });

    container.querySelector("#reader-open-pipeline")?.addEventListener("click", () => {
      if (state.slug) store?.setSelectedSlug?.(state.slug);
      window.location.hash = state.slug ? `#/pipeline/${encodeURIComponent(state.slug)}` : "#/pipeline";
    });

    container.querySelectorAll(".reader-tl-ref").forEach((btn) => {
      btn.addEventListener("click", () => {
        const fnId = btn.getAttribute("data-fn-id");
        if (!fnId) return;
        state.activeFnId = fnId;
        container.querySelectorAll(".reader-footnote-item").forEach((card) => {
          const match = card.getAttribute("data-footnote-id") === fnId;
          card.classList.toggle("active", match);
          if (match) {
            card.scrollIntoView({ behavior: "smooth", block: "nearest" });
          }
        });
      });
    });

    const editTextarea = container.querySelector("#reader-edit-textarea");
    if (editTextarea) {
      editTextarea.addEventListener("input", (e) => {
        const nextVal = e.target.value;
        state.draftText = nextVal;
        state.dirty = state.draftText !== String(state.currentChapter?.translation || "");
        if (crdtDoc && crdtWs && crdtWs.readyState === WebSocket.OPEN && !state.crdtReadonly) {
          const ops = crdtDoc.diffAndApply(nextVal);
          if (ops.length > 0) {
            try {
              crdtWs.send(JSON.stringify({ type: "ops", epoch: state.crdtEpoch, ops }));
            } catch {
              // Ignore WS send failure
            }
          }
          scheduleCrdtCursor();
        }
        refreshEditMetaDom();
      });
      ["keyup", "click", "select"].forEach((evName) => {
        editTextarea.addEventListener(evName, scheduleCrdtCursor);
      });
    }

    container.querySelector("#reader-edit-reset")?.addEventListener("click", () => {
      const origText = String(state.currentChapter?.translation || "");
      state.draftText = origText;
      state.dirty = false;
      if (crdtDoc && crdtWs && crdtWs.readyState === WebSocket.OPEN && !state.crdtReadonly) {
        const ops = crdtDoc.diffAndApply(origText);
        if (ops.length > 0) {
          try {
            crdtWs.send(JSON.stringify({ type: "ops", epoch: state.crdtEpoch, ops }));
          } catch {
            // Ignore WS send failure
          }
        }
      }
      renderUI();
    });

    container.querySelector("#reader-edit-save")?.addEventListener("click", handleSaveEdit);
  }

  function onKeyDown(e) {
    if (e.key === "Escape" && activeSelection) {
      hideSelectionPopover();
    }
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const modalRoot = document.getElementById("modal-root");
    if (modalRoot && !modalRoot.classList.contains("hidden")) return;
    const active = document.activeElement;
    const tag = active?.tagName ? active.tagName.toUpperCase() : "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || active?.isContentEditable) {
      return;
    }
    if (e.key === "ArrowLeft") {
      const { prev } = getNeighbors();
      if (prev) {
        e.preventDefault();
        loadChapterDetail(prev.index);
      }
    } else if (e.key === "ArrowRight") {
      const { next } = getNeighbors();
      if (next) {
        e.preventDefault();
        loadChapterDetail(next.index);
      }
    }
  }

  function updateReadProgressBar() {
    const fill = container.querySelector("#reader-progress-fill");
    const stage = container.querySelector(".reader-stage");
    if (!fill || !stage) return;
    const rect = stage.getBoundingClientRect();
    const totalScrollable = Math.max(1, stage.offsetHeight - window.innerHeight * 0.65);
    const scrolled = Math.max(0, -rect.top + window.innerHeight * 0.15);
    const pct = Math.min(100, Math.max(0, Math.round((scrolled / totalScrollable) * 100)));
    fill.style.width = `${pct}%`;
  }

  function onDocSelectionChange() {
    if (selChangeTimer) clearTimeout(selChangeTimer);
    selChangeTimer = setTimeout(() => {
      selChangeTimer = null;
      if (!state.disposed) syncSelectionPopover();
    }, 25);
  }

  function onDocMouseDown(e) {
    if (!activeSelection) return;
    const pop = container.querySelector("#reader-sel-popover");
    if (pop && pop.contains(e.target)) return;
    const stageEl = container.querySelector(".reader-stage");
    if (stageEl && stageEl.contains(e.target)) return;
    hideSelectionPopover();
  }

  window.addEventListener("keydown", onKeyDown);
  window.addEventListener("scroll", updateReadProgressBar, { passive: true });
  document.addEventListener("selectionchange", onDocSelectionChange);
  document.addEventListener("mousedown", onDocMouseDown);

  container.innerHTML = `<div class="reader-stage reader-theme-${state.theme}"><p>Loading LoreLock Reader...</p></div>`;
  connectCollabSse();
  presenceTimer = setInterval(() => sendPresenceHeartbeat(false), 20000);

  await loadBooks();
  if (!state.disposed) {
    await loadLibraryState();
    await loadBookChapters();
    if (!state.disposed) {
      renderUI();
      sendPresenceHeartbeat(false);
    }
  }

  return () => {
    state.disposed = true;
    state.ttsGen += 1;
    disconnectCrdtWs();
    if (presenceTimer) {
      clearInterval(presenceTimer);
      presenceTimer = null;
    }
    if (collabSource) {
      try {
        collabSource.close();
      } catch {
        // Ignore cleanup errors
      }
      collabSource = null;
    }
    sendPresenceHeartbeat(true);
    if (state.ttsSupported) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // Ignore cleanup errors
      }
      window.speechSynthesis.removeEventListener?.("voiceschanged", onVoicesChanged);
    }
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("scroll", updateReadProgressBar);
    document.removeEventListener("selectionchange", onDocSelectionChange);
    document.removeEventListener("mousedown", onDocMouseDown);
    if (selChangeTimer) {
      clearTimeout(selChangeTimer);
      selChangeTimer = null;
    }
  };
}
