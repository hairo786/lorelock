import {
  apiGet,
  apiPost,
  apiPut,
  apiDelete,
  showToast,
  showModal,
  closeModal,
  escapeHtml,
  formatNumber,
} from '../api.js';
import { store } from '../state.js';

const STYLE_ID = 'lorelock-bible-view-styles';
const RECAPS_PAGE_SIZE = 50;
const GLOSSARY_PAGE_SIZE = 100;
const GENDERS = ['male', 'female', 'neutral', 'unknown'];

function ensureStyles() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = `
    .bb-root {
      display: flex;
      flex-direction: column;
      gap: 16px;
      color: var(--text-primary, #e6eaf2);
    }
    .bb-card {
      background: var(--bg-surface, #171a21);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 10px;
      padding: 16px;
    }
    .bb-header-top {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }
    .bb-title-group {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    .bb-title {
      margin: 0;
      font-size: 1.25rem;
      font-weight: 600;
      letter-spacing: -0.01em;
    }
    .bb-controls {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .bb-select,
    .bb-input,
    .bb-textarea {
      background: var(--bg-input, #0f1117);
      color: var(--text-primary, #e6eaf2);
      border: 1px solid var(--border-subtle, #2e3442);
      border-radius: 6px;
      padding: 7px 10px;
      font-size: 0.875rem;
      font-family: inherit;
      outline: none;
      transition: border-color 0.15s ease;
    }
    .bb-select:focus,
    .bb-input:focus,
    .bb-textarea:focus {
      border-color: var(--accent-gold, #d4a853);
    }
    .bb-textarea {
      width: 100%;
      resize: vertical;
      line-height: 1.45;
      box-sizing: border-box;
    }
    .bb-input-full {
      width: 100%;
      box-sizing: border-box;
    }
    .bb-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      padding: 7px 13px;
      font-size: 0.85rem;
      font-weight: 500;
      font-family: inherit;
      border-radius: 6px;
      border: 1px solid var(--border-subtle, #2e3442);
      background: var(--bg-elevated, #212632);
      color: var(--text-primary, #e6eaf2);
      cursor: pointer;
      transition: background 0.15s ease, border-color 0.15s ease, opacity 0.15s ease;
      text-decoration: none;
      white-space: nowrap;
    }
    .bb-btn:hover:not(:disabled) {
      background: var(--bg-hover, #2b3140);
    }
    .bb-btn:disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }
    .bb-btn-primary {
      background: var(--accent-gold, #d4a853);
      border-color: var(--accent-gold, #d4a853);
      color: var(--text-inverse, #0f1218);
    }
    .bb-btn-primary:hover:not(:disabled) {
      background: var(--accent-gold-hover, #e0b868);
    }
    .bb-btn-danger {
      background: rgba(239, 68, 68, 0.12);
      border-color: rgba(239, 68, 68, 0.35);
      color: #f87171;
    }
    .bb-btn-danger:hover:not(:disabled) {
      background: rgba(239, 68, 68, 0.22);
    }
    .bb-btn-sm {
      padding: 4px 9px;
      font-size: 0.78rem;
    }
    .bb-health-strip {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
      margin-top: 14px;
      padding-top: 14px;
      border-top: 1px solid var(--border-subtle, #2a2f3b);
    }
    .bb-stat-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 10px;
      border-radius: 6px;
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      font-size: 0.8rem;
    }
    .bb-stat-label {
      color: var(--text-muted, #9aa4b5);
    }
    .bb-stat-value {
      font-weight: 600;
      color: var(--text-primary, #e6eaf2);
    }
    .bb-qa-badge {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 600;
      border: 1px solid transparent;
    }
    .bb-qa-badge-btn {
      cursor: pointer;
    }
    .bb-qa-ok {
      background: rgba(16, 185, 129, 0.14);
      border-color: rgba(16, 185, 129, 0.35);
      color: #34d399;
    }
    .bb-qa-warn {
      background: rgba(245, 158, 11, 0.14);
      border-color: rgba(245, 158, 11, 0.38);
      color: #fbbf24;
    }
    .bb-qa-fail {
      background: rgba(239, 68, 68, 0.14);
      border-color: rgba(239, 68, 68, 0.4);
      color: #f87171;
    }
    .bb-tabs {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      border-bottom: 1px solid var(--border-subtle, #2a2f3b);
      padding-bottom: 10px;
    }
    .bb-tab-btn {
      padding: 7px 14px;
      border-radius: 6px;
      border: 1px solid transparent;
      background: transparent;
      color: var(--text-muted, #9aa4b5);
      font-size: 0.875rem;
      font-weight: 500;
      font-family: inherit;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .bb-tab-btn:hover {
      color: var(--text-primary, #e6eaf2);
      background: var(--bg-elevated, #212632);
    }
    .bb-tab-btn.active {
      background: var(--accent-gold, #d4a853);
      color: var(--text-inverse, #0f1218);
    }
    .bb-tab-count {
      font-size: 0.72rem;
      padding: 1px 6px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.14);
    }
    .bb-toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 14px;
    }
    .bb-toolbar-left,
    .bb-toolbar-right {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    .bb-form-grid {
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .bb-field {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .bb-label {
      font-size: 0.8rem;
      font-weight: 600;
      color: var(--text-muted, #9aa4b5);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .bb-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .bb-chip {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 0.78rem;
      background: var(--bg-elevated, #222734);
      border: 1px solid var(--border-subtle, #313849);
      color: var(--text-primary, #e6eaf2);
    }
    .bb-chip-warn {
      background: rgba(245, 158, 11, 0.15);
      border-color: rgba(245, 158, 11, 0.45);
      color: #fbbf24;
    }
    .bb-chip-ref {
      background: rgba(148, 163, 184, 0.14);
      border-color: rgba(148, 163, 184, 0.35);
      color: var(--text-muted, #9aa4b5);
      font-size: 0.72rem;
      padding: 2px 7px;
    }
    .bb-chip-remove {
      background: none;
      border: none;
      color: var(--text-muted, #9aa4b5);
      cursor: pointer;
      padding: 0 2px;
      font-size: 0.9rem;
      line-height: 1;
    }
    .bb-chip-remove:hover {
      color: #f87171;
    }
    .bb-char-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
      gap: 12px;
    }
    .bb-char-card {
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 8px;
      padding: 13px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .bb-char-card.bb-has-collision {
      border-color: rgba(239, 68, 68, 0.65);
      background: rgba(239, 68, 68, 0.05);
    }
    .bb-char-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 8px;
    }
    .bb-char-names {
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .bb-zh {
      font-size: 1rem;
      font-weight: 700;
      color: var(--text-primary, #e6eaf2);
    }
    .bb-en {
      font-size: 0.9rem;
      font-weight: 600;
      color: var(--accent-blue, #60a5fa);
    }
    .bb-meta-line {
      font-size: 0.8rem;
      color: var(--text-muted, #9aa4b5);
      line-height: 1.4;
    }
    .bb-meta-line strong {
      color: var(--text-primary, #d5dbe7);
      font-weight: 600;
    }
    .bb-ladder-list {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .bb-ladder-card {
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 8px;
      overflow: hidden;
    }
    .bb-ladder-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 11px 14px;
      background: var(--bg-elevated, #1c202a);
      cursor: pointer;
      user-select: none;
    }
    .bb-ladder-title {
      display: flex;
      align-items: center;
      gap: 8px;
      font-weight: 600;
      font-size: 0.95rem;
    }
    .bb-ladder-body {
      padding: 10px 14px;
      border-top: 1px solid var(--border-subtle, #2a2f3b);
    }
    .bb-table-wrap {
      overflow-x: auto;
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 8px;
      background: var(--bg-input, #0f1117);
    }
    .bb-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 0.85rem;
      text-align: left;
    }
    .bb-table th {
      padding: 10px 12px;
      font-size: 0.76rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-muted, #9aa4b5);
      background: var(--bg-elevated, #1c202a);
      border-bottom: 1px solid var(--border-subtle, #2a2f3b);
    }
    .bb-table td {
      padding: 9px 12px;
      border-bottom: 1px solid var(--border-subtle, #232833);
      vertical-align: top;
    }
    .bb-table tr:last-child td {
      border-bottom: none;
    }
    .bb-table tr.bb-row-collision {
      background: rgba(239, 68, 68, 0.09);
    }
    .bb-table tr.bb-row-collision td:first-child {
      box-shadow: inset 3px 0 0 #ef4444;
    }
    .bb-table tr.bb-row-warn {
      background: rgba(245, 158, 11, 0.08);
    }
    .bb-table tr.bb-row-warn td:first-child {
      box-shadow: inset 3px 0 0 #f59e0b;
    }
    .bb-recap-list {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .bb-recap-row {
      display: grid;
      grid-template-columns: 88px 1fr auto;
      gap: 10px;
      align-items: start;
      padding: 10px 12px;
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 8px;
    }
    .bb-recap-row.bb-dirty {
      border-color: var(--accent-gold, #d4a853);
    }
    .bb-recap-idx {
      font-weight: 700;
      font-size: 0.85rem;
      padding: 6px 8px;
      border-radius: 6px;
      background: var(--bg-elevated, #1c202a);
      text-align: center;
    }
    .bb-pagination {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-top: 12px;
      font-size: 0.82rem;
      color: var(--text-muted, #9aa4b5);
    }
    .bb-empty {
      text-align: center;
      padding: 40px 20px;
      color: var(--text-muted, #9aa4b5);
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 12px;
    }
    .bb-tier-editor-row {
      display: grid;
      grid-template-columns: 36px 1fr 1fr auto auto;
      gap: 8px;
      align-items: center;
      padding: 6px 8px;
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 6px;
    }
    .bb-modal-actions {
      display: flex;
      justify-content: flex-end;
      gap: 8px;
      margin-top: 16px;
      padding-top: 12px;
      border-top: 1px solid var(--border-subtle, #2a2f3b);
    }
    .bb-modal-warn-banner {
      padding: 8px 10px;
      border-radius: 6px;
      background: rgba(239, 68, 68, 0.12);
      border: 1px solid rgba(239, 68, 68, 0.35);
      color: #fca5a5;
      font-size: 0.8rem;
    }
    .bb-fallback-overlay {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.65);
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 9999;
      padding: 16px;
    }
    .bb-fallback-dialog {
      background: var(--bg-surface, #171a21);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 10px;
      width: min(640px, 100%);
      max-height: 90vh;
      overflow-y: auto;
      padding: 18px;
      color: var(--text-primary, #e6eaf2);
    }
    .bb-fallback-dialog.bb-modal-lg {
      width: min(880px, 100%);
    }
    .bb-prop-summary {
      padding: 8px 12px;
      border-radius: 6px;
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      font-size: 0.85rem;
    }
    .bb-prop-list {
      max-height: 280px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .bb-prop-item {
      padding: 8px 10px;
      border-radius: 6px;
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      font-size: 0.82rem;
    }
    .bb-prop-snippet {
      margin-top: 4px;
      padding: 4px 8px;
      border-left: 2px solid var(--accent-gold, #d4a853);
      color: var(--text-muted, #9aa4b5);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .bb-graph-layout {
      display: grid;
      grid-template-columns: minmax(0, 1.45fr) minmax(260px, 0.85fr);
      gap: 14px;
      align-items: start;
    }
    .bb-graph-svg-wrap {
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 10px;
      padding: 10px;
      overflow: hidden;
    }
    .bb-graph-svg {
      width: 100%;
      height: auto;
      display: block;
      user-select: none;
    }
    .bb-graph-node {
      cursor: pointer;
    }
    .bb-graph-node:hover circle {
      filter: brightness(1.18);
    }
    .bb-graph-inspector {
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 10px;
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .bb-timeline-list {
      position: relative;
      display: flex;
      flex-direction: column;
      gap: 10px;
      padding-left: 18px;
      border-left: 2px solid var(--border-subtle, #2a2f3b);
      margin-left: 6px;
    }
    .bb-timeline-item {
      position: relative;
      padding: 10px 12px;
      border-radius: 8px;
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      display: flex;
      flex-direction: column;
      gap: 5px;
    }
    .bb-timeline-item::before {
      content: '';
      position: absolute;
      left: -25px;
      top: 14px;
      width: 10px;
      height: 10px;
      border-radius: 999px;
      background: var(--accent-gold, #d4a853);
      border: 2px solid var(--bg-surface, #171a21);
    }
    .bb-series-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
      gap: 12px;
    }
    .bb-series-card {
      background: var(--bg-input, #0f1117);
      border: 1px solid var(--border-subtle, #2a2f3b);
      border-radius: 8px;
      padding: 13px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    @media (max-width: 880px) {
      .bb-graph-layout {
        grid-template-columns: 1fr;
      }
    }
    @media (max-width: 680px) {
      .bb-recap-row {
        grid-template-columns: 1fr;
      }
      .bb-tier-editor-row {
        grid-template-columns: 1fr;
      }
      .bb-char-grid {
        grid-template-columns: 1fr;
      }
    }
  `;
  document.head.appendChild(style);
}

function safeStr(val) {
  return val == null ? '' : String(val);
}

function countWords(text) {
  const trimmed = safeStr(text).trim();
  if (!trimmed) return 0;
  return trimmed.split(/\s+/).filter(Boolean).length;
}

function parseEvolutionNotesText(rawText, fallbackChapter = 1) {
  const lines = safeStr(rawText).replace(/\r\n/g, '\n').split('\n');
  const out = [];
  const defaultCh = Math.max(1, Math.floor(Number(fallbackChapter) || 1));
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    let m = line.match(/^(?:ch\.?|chapter)\s*(\d+)\s*[:\-–—]\s*(.+)$/i);
    if (m) {
      const ch = Math.max(1, parseInt(m[1], 10) || defaultCh);
      const note = m[2].trim();
      if (note) out.push({ chapter: ch, note });
      continue;
    }
    m = line.match(/^(\d+)\s*[:\-–—]\s*(.+)$/);
    if (m) {
      const ch = Math.max(1, parseInt(m[1], 10) || defaultCh);
      const note = m[2].trim();
      if (note) out.push({ chapter: ch, note });
      continue;
    }
    out.push({ chapter: defaultCh, note: line });
  }
  return out;
}

function formatEvolutionNotesText(notes) {
  if (!Array.isArray(notes) || notes.length === 0) return '';
  return notes
    .map((item) => {
      if (!item) return '';
      if (typeof item === 'string') return item.trim();
      const ch = Math.max(1, Math.floor(Number(item.chapter) || 1));
      const note = safeStr(item.note || item.text || '').trim();
      return note ? `Ch ${ch}: ${note}` : '';
    })
    .filter(Boolean)
    .join('\n');
}

function normalizeBibleResponse(res) {
  if (!res || res.exists === false) {
    return { exists: false, bible: null, health: res?.health || null };
  }
  const src = res.bible && typeof res.bible === 'object' ? res.bible : res;
  const wp = src.world_profile && typeof src.world_profile === 'object' ? src.world_profile : {};
  const bible = {
    ...(src.schema_version !== undefined ? { schema_version: src.schema_version } : {}),
    ...(src.source_lang !== undefined ? { source_lang: src.source_lang } : {}),
    ...(src.target_lang !== undefined ? { target_lang: src.target_lang } : {}),
    world_profile: {
      genre: safeStr(wp.genre),
      tone: safeStr(wp.tone),
      naming_rules: safeStr(wp.naming_rules),
      discovered_topics: Array.isArray(wp.discovered_topics)
        ? wp.discovered_topics.map((t) => safeStr(t).trim()).filter(Boolean)
        : [],
    },
    characters: Array.isArray(src.characters)
      ? src.characters.map((c) => {
          const firstCh = Math.max(1, Math.floor(Number(c.first_appearance_chapter) || 1));
          const rawEvo = Array.isArray(c.evolution_notes) ? c.evolution_notes : [];
          const evoNotes = rawEvo
            .map((ev) => {
              if (!ev) return null;
              if (typeof ev === 'string') {
                const parsed = parseEvolutionNotesText(ev, firstCh);
                return parsed[0] || null;
              }
              const note = safeStr(ev.note || ev.text).trim();
              if (!note) return null;
              return { chapter: Math.max(1, Math.floor(Number(ev.chapter) || firstCh)), note };
            })
            .filter(Boolean);
          return {
            zh: safeStr(c.zh).trim(),
            en: safeStr(c.en).trim(),
            aliases: Array.isArray(c.aliases) ? c.aliases.map((a) => safeStr(a).trim()).filter(Boolean) : [],
            gender: GENDERS.includes(c.gender) ? c.gender : 'unknown',
            role: safeStr(c.role),
            speech_style: safeStr(c.speech_style),
            address_notes: safeStr(c.address_notes),
            strict: c.strict !== false,
            first_appearance_chapter: firstCh,
            pronunciation: safeStr(c.pronunciation).trim(),
            evolution_notes: evoNotes,
          };
        })
      : [],
    hierarchies: Array.isArray(src.hierarchies)
      ? src.hierarchies.map((h) => ({
          name: safeStr(h.name).trim(),
          tiers: Array.isArray(h.tiers)
            ? [...h.tiers]
                .map((t, idx) => ({
                  order: Number.isFinite(Number(t.order)) ? Number(t.order) : idx + 1,
                  zh: safeStr(t.zh).trim(),
                  en: safeStr(t.en).trim(),
                  strict: t.strict !== false,
                }))
                .sort((a, b) => a.order - b.order)
            : [],
        }))
      : [],
    lore_entries: Array.isArray(src.lore_entries)
      ? src.lore_entries.map((l) => ({
          topic: safeStr(l.topic).trim(),
          zh: safeStr(l.zh).trim(),
          en: safeStr(l.en).trim(),
          usage_note: safeStr(l.usage_note),
          strict: l.strict !== false,
          first_appearance_chapter: Math.max(1, Math.floor(Number(l.first_appearance_chapter) || 1)),
          pronunciation: safeStr(l.pronunciation).trim(),
        }))
      : [],
    chapter_recaps: Array.isArray(src.chapter_recaps)
      ? [...src.chapter_recaps]
          .map((r) => ({
            index: Number(r.index),
            recap: safeStr(r.recap),
          }))
          .sort((a, b) => a.index - b.index)
      : [],
    relationships: Array.isArray(src.relationships)
      ? src.relationships
          .filter((r) => r && typeof r === 'object')
          .map((r) => ({
            source: safeStr(r.source).trim(),
            target: safeStr(r.target).trim(),
            relation: safeStr(r.relation).trim(),
            address_form: safeStr(r.address_form).trim(),
            register: safeStr(r.register).trim(),
            chapter: Math.max(1, Math.floor(Number(r.chapter) || 1)),
          }))
          .filter((r) => r.source && r.target && r.relation)
      : [],
  };
  return {
    exists: res.exists !== false,
    bible,
    health: res.health || src.health || null,
  };
}

function analyzeBibleQA(bible, serverHealth) {
  const termByEn = new Map();
  const zhVariants = new Map();

  const recordZhEn = (zh, en, section) => {
    if (!zh || !en) return;
    if (!zhVariants.has(zh)) zhVariants.set(zh, new Map());
    zhVariants.get(zh).set(en.toLowerCase(), { en, section });
  };

  for (const c of bible.characters) {
    recordZhEn(c.zh, c.en, 'character');
  }

  for (const h of bible.hierarchies) {
    for (const t of h.tiers) {
      if (!t.zh || !t.en) continue;
      const enLower = t.en.toLowerCase();
      if (!termByEn.has(enLower)) termByEn.set(enLower, new Set());
      termByEn.get(enLower).add(t.zh);
      recordZhEn(t.zh, t.en, 'hierarchy');
    }
  }

  for (const l of bible.lore_entries) {
    if (!l.zh || !l.en) continue;
    const enLower = l.en.toLowerCase();
    if (!termByEn.has(enLower)) termByEn.set(enLower, new Set());
    termByEn.get(enLower).add(l.zh);
    recordZhEn(l.zh, l.en, 'lore');
  }

  const collidingEnLower = new Set();
  for (const [enLower, zhSet] of termByEn.entries()) {
    if (zhSet.size > 1) collidingEnLower.add(enLower);
  }

  const conflictingZh = new Set();
  for (const [zh, enMap] of zhVariants.entries()) {
    if (enMap.size > 1) conflictingZh.add(zh);
  }

  const charByEn = new Map();
  for (const c of bible.characters) {
    if (!c.zh || !c.en) continue;
    const enLower = c.en.toLowerCase();
    if (!charByEn.has(enLower)) charByEn.set(enLower, new Set());
    charByEn.get(enLower).add(c.zh);
  }
  const collidingCharEnLower = new Set();
  for (const [enLower, zhSet] of charByEn.entries()) {
    if (zhSet.size > 1) collidingCharEnLower.add(enLower);
  }

  const oneCharLoreZh = new Set();
  const wordyLoreZh = new Set();
  for (const l of bible.lore_entries) {
    if (l.zh.length > 0 && l.zh.length <= 1) oneCharLoreZh.add(l.zh);
    if (countWords(l.en) >= 4) wordyLoreZh.add(l.zh);
  }

  const serverOneChar =
    typeof serverHealth?.one_char_total === 'number'
      ? serverHealth.one_char_total
      : typeof serverHealth?.one_char_traps === 'number'
      ? serverHealth.one_char_traps
      : Array.isArray(serverHealth?.one_char_traps)
      ? serverHealth.one_char_traps.length
      : serverHealth?.one_char_traps_count;

  const serverWordy =
    typeof serverHealth?.wordy_lore === 'number'
      ? serverHealth.wordy_lore
      : typeof serverHealth?.wordy_lore_entries === 'number'
      ? serverHealth.wordy_lore_entries
      : Array.isArray(serverHealth?.wordy_lore_entries)
      ? serverHealth.wordy_lore_entries.length
      : serverHealth?.wordy_lore_count;

  const serverCollisions =
    typeof serverHealth?.en_collisions === 'number'
      ? serverHealth.en_collisions
      : typeof serverHealth?.english_collisions === 'number'
      ? serverHealth.english_collisions
      : typeof serverHealth?.collisions === 'number'
      ? serverHealth.collisions
      : Array.isArray(serverHealth?.collisions)
      ? serverHealth.collisions.length
      : serverHealth?.collisions_count;

  const totalRecaps = serverHealth?.chapters_total ?? serverHealth?.total_chapters ?? bible.chapter_recaps.length;
  const coveredRecaps =
    serverHealth?.covered_recaps ??
    bible.chapter_recaps.filter((r) => r.recap.trim().length > 0).length;
  const coveragePct = totalRecaps > 0 ? Math.min(100, (coveredRecaps / totalRecaps) * 100) : 0;

  const charCount = serverHealth?.characters_count ?? serverHealth?.character_count ?? bible.characters.length;
  const ladderCount = serverHealth?.hierarchies_count ?? serverHealth?.hierarchy_count ?? bible.hierarchies.length;
  const tierCount =
    serverHealth?.tiers_count ??
    serverHealth?.tier_count ??
    bible.hierarchies.reduce((sum, h) => sum + h.tiers.length, 0);
  const loreCount = serverHealth?.lore_count ?? serverHealth?.lore_entries_count ?? bible.lore_entries.length;

  const oneCharTrapCount = serverOneChar ?? oneCharLoreZh.size;
  const wordyLoreCount = serverWordy ?? wordyLoreZh.size;
  const collisionCount =
    serverCollisions ?? collidingEnLower.size + collidingCharEnLower.size + conflictingZh.size;

  const hardFailuresCount =
    typeof serverHealth?.hard_failures === 'number'
      ? serverHealth.hard_failures
      : Array.isArray(serverHealth?.hard_failures)
      ? serverHealth.hard_failures.length
      : serverHealth?.hard_failures_count ?? collisionCount + oneCharTrapCount;

  const warningsCount =
    typeof serverHealth?.warnings === 'number'
      ? serverHealth.warnings
      : Array.isArray(serverHealth?.warnings)
      ? serverHealth.warnings.length
      : serverHealth?.warnings_count ?? wordyLoreCount;

  return {
    collidingEnLower,
    collidingCharEnLower,
    conflictingZh,
    oneCharLoreZh,
    wordyLoreZh,
    termByEn,
    totalRecaps,
    coveredRecaps,
    coveragePct,
    charCount,
    ladderCount,
    tierCount,
    loreCount,
    oneCharTrapCount,
    wordyLoreCount,
    collisionCount,
    hardFailuresCount,
    warningsCount,
  };
}

function openStudioModal(title, innerHtml, onMount, size = 'md') {
  const wrapped = `<div id="bb-modal-anchor">${innerHtml}</div>`;
  let fallbackOverlay = null;

  const closeActive = () => {
    if (fallbackOverlay) {
      fallbackOverlay.remove();
      fallbackOverlay = null;
    }
    try {
      closeModal();
    } catch {
      /* ignore */
    }
  };

  if (typeof showModal === 'function') {
    const fnSrc = showModal.toString();
    const takesPositionalArgs = /^\s*(?:async\s+)?(?:function\s+[\w$]*\s*)?\(\s*[a-zA-Z_$][\w$]*\s*,/.test(
      fnSrc
    );
    try {
      if (takesPositionalArgs) {
        showModal(title, wrapped);
      } else {
        showModal({ title, bodyHtml: wrapped, content: wrapped, body: wrapped, html: wrapped, size });
      }
    } catch {
      /* fallback below */
    }
  }

  let anchor = document.getElementById('bb-modal-anchor');
  if (!anchor) {
    fallbackOverlay = document.createElement('div');
    fallbackOverlay.className = 'bb-fallback-overlay';
    fallbackOverlay.innerHTML = `
      <div class="bb-fallback-dialog${size === 'lg' ? ' bb-modal-lg' : ''}" role="dialog" aria-modal="true" aria-label="${escapeHtml(title)}">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;">
          <h3 style="margin:0;font-size:1.05rem;">${escapeHtml(title)}</h3>
          <button type="button" class="bb-btn bb-btn-sm" data-bb-fallback-close>&times;</button>
        </div>
        ${wrapped}
      </div>
    `;
    document.body.appendChild(fallbackOverlay);
    fallbackOverlay
      .querySelector('[data-bb-fallback-close]')
      ?.addEventListener('click', closeActive);
    fallbackOverlay.addEventListener('click', (e) => {
      if (e.target === fallbackOverlay) closeActive();
    });
    anchor = fallbackOverlay.querySelector('#bb-modal-anchor');
  }

  if (anchor && typeof onMount === 'function') {
    onMount(anchor, closeActive);
  }
  return closeActive;
}

export async function render(container, params = {}) {
  ensureStyles();

  let isDestroyed = false;
  let closeFallbackModal = null;

  const state = {
    books: [],
    slug: safeStr(params?.slug || store.getSelectedSlug?.() || ''),
    loading: true,
    error: null,
    exists: true,
    bible: null,
    health: null,
    qa: null,
    activeTab: 'world',
    // World Profile draft
    wpDraft: null,
    wpDirty: false,
    wpSaving: false,
    // Characters
    charSearch: '',
    charGender: 'all',
    charPage: 1,
    // Hierarchies
    hierarchySearch: '',
    collapsedLadders: new Set(),
    // Lore
    loreSearch: '',
    loreTopic: 'all',
    loreOnlyWarnings: false,
    lorePage: 1,
    // Recaps
    recapSearch: '',
    recapMissingOnly: false,
    recapPage: 1,
    recapDrafts: new Map(), // index -> string
    recapSaving: new Set(),
    lastRenames: new Map(), // zh -> { oldEn, newEn }
    lastRename: null,
    // v1.5 Relationship Graph & Timeline
    graphLoaded: false,
    graphLoading: false,
    graphError: '',
    graphData: { nodes: [], edges: [], timeline: [] },
    selectedGraphNodeId: '',
    timelineSearch: '',
    // v1.5 Pronunciation Lexicon & Series Universe
    pronLoaded: false,
    pronLoading: false,
    pronSaving: false,
    pronSeeding: false,
    pronDirty: false,
    pronEntries: [],
    seriesLoaded: false,
    seriesLoading: false,
    seriesBusy: false,
    seriesList: [],
    newSeriesName: '',
    newSeriesDesc: '',
    newSeriesIncludeBook: true,
  };

  function bookDisplayName(book) {
    if (!book) return state.slug;
    const en = safeStr(book.en_title || book.title).trim();
    const zh = safeStr(book.zh_title).trim();
    if (en && zh) return `${en} (${zh})`;
    return en || zh || book.slug;
  }

  async function fetchBooks() {
    try {
      const raw = await apiGet('/api/books');
      const list = Array.isArray(raw) ? raw : Array.isArray(raw?.books) ? raw.books : [];
      state.books = list;
    } catch (err) {
      if (Array.isArray(store.books)) {
        state.books = store.books;
      } else if (typeof store.getBooks === 'function') {
        state.books = store.getBooks() || [];
      } else {
        throw err;
      }
    }
    if (!state.slug && state.books.length > 0) {
      state.slug = state.books[0].slug;
      store.setSelectedSlug?.(state.slug);
    }
  }

  async function loadBible(targetSlug) {
    state.slug = targetSlug;
    store.setSelectedSlug?.(targetSlug);
    state.loading = true;
    state.error = null;
    paint();

    if (!targetSlug) {
      state.loading = false;
      state.exists = false;
      state.bible = null;
      paint();
      return;
    }

    try {
      const res = await apiGet(`/api/books/${encodeURIComponent(targetSlug)}/bible`);
      if (isDestroyed) return;
      const normalized = normalizeBibleResponse(res);
      state.exists = normalized.exists;
      state.bible = normalized.bible;
      state.health = normalized.health;
      state.qa = normalized.bible ? analyzeBibleQA(normalized.bible, normalized.health) : null;
      if (normalized.bible) {
        state.wpDraft = {
          genre: normalized.bible.world_profile.genre,
          tone: normalized.bible.world_profile.tone,
          naming_rules: normalized.bible.world_profile.naming_rules,
          discovered_topics: [...normalized.bible.world_profile.discovered_topics],
        };
        state.wpDirty = false;
      } else {
        state.wpDraft = null;
        state.wpDirty = false;
      }
      state.recapDrafts.clear();
      state.charPage = 1;
      state.lorePage = 1;
      state.recapPage = 1;
      state.graphLoaded = false;
      state.graphError = '';
      state.graphData = { nodes: [], edges: [], timeline: [] };
      state.selectedGraphNodeId = '';
      state.pronLoaded = false;
      state.pronDirty = false;
      state.pronEntries = [];
      state.seriesLoaded = false;
    } catch (err) {
      if (isDestroyed) return;
      state.error = err?.message || 'Failed to load Story Bible';
    } finally {
      if (!isDestroyed) {
        state.loading = false;
        paint();
      }
    }
  }

  function refreshClientQA() {
    if (!state.bible) return;
    state.qa = analyzeBibleQA(state.bible, state.health);
  }

  function getFilteredCharacters() {
    if (!state.bible) return [];
    const q = state.charSearch.trim().toLowerCase();
    const g = state.charGender;
    return state.bible.characters.filter((c) => {
      if (g !== 'all' && c.gender !== g) return false;
      if (!q) return true;
      return (
        c.zh.toLowerCase().includes(q) ||
        c.en.toLowerCase().includes(q) ||
        c.role.toLowerCase().includes(q) ||
        c.speech_style.toLowerCase().includes(q) ||
        c.address_notes.toLowerCase().includes(q) ||
        (c.pronunciation || '').toLowerCase().includes(q) ||
        c.aliases.some((a) => a.toLowerCase().includes(q))
      );
    });
  }

  function getFilteredHierarchies() {
    if (!state.bible) return [];
    const q = state.hierarchySearch.trim().toLowerCase();
    if (!q) return state.bible.hierarchies;
    return state.bible.hierarchies.filter(
      (h) =>
        h.name.toLowerCase().includes(q) ||
        h.tiers.some((t) => t.zh.toLowerCase().includes(q) || t.en.toLowerCase().includes(q))
    );
  }

  function getLoreTopics() {
    if (!state.bible) return [];
    const seen = new Set(state.bible.world_profile.discovered_topics);
    for (const l of state.bible.lore_entries) {
      if (l.topic) seen.add(l.topic);
    }
    return Array.from(seen);
  }

  function getLoreDiagnostics(entry) {
    const qa = state.qa;
    const isOneChar = entry.zh.length > 0 && entry.zh.length <= 1;
    const isEnCollision = qa ? qa.collidingEnLower.has(entry.en.toLowerCase()) : false;
    const isZhConflict = qa ? qa.conflictingZh.has(entry.zh) : false;
    const isWordy = countWords(entry.en) >= 4;
    return {
      isOneChar,
      isEnCollision,
      isZhConflict,
      isWordy,
      hasIssue: isOneChar || isEnCollision || isZhConflict || isWordy,
    };
  }

  function getFilteredLore() {
    if (!state.bible) return [];
    const q = state.loreSearch.trim().toLowerCase();
    const topic = state.loreTopic;
    return state.bible.lore_entries.filter((l) => {
      if (topic !== 'all' && l.topic !== topic) return false;
      if (state.loreOnlyWarnings && !getLoreDiagnostics(l).hasIssue) return false;
      if (!q) return true;
      return (
        l.zh.toLowerCase().includes(q) ||
        l.en.toLowerCase().includes(q) ||
        l.topic.toLowerCase().includes(q) ||
        l.usage_note.toLowerCase().includes(q)
      );
    });
  }

  function getFilteredRecaps() {
    if (!state.bible) return [];
    const rawQ = state.recapSearch.trim().toLowerCase();
    const exactIdx = rawQ.startsWith('#') ? Number(rawQ.slice(1)) : NaN;
    return state.bible.chapter_recaps.filter((r) => {
      const text = state.recapDrafts.has(r.index) ? state.recapDrafts.get(r.index) : r.recap;
      if (state.recapMissingOnly && text.trim().length > 0) return false;
      if (!rawQ) return true;
      if (!Number.isNaN(exactIdx)) return r.index === exactIdx;
      return String(r.index).includes(rawQ) || text.toLowerCase().includes(rawQ);
    });
  }

  function renderHeader() {
    let healthHtml = '';
    if (!state.loading && !state.error && state.exists && state.qa) {
      const qa = state.qa;
      const pctText = `${qa.coveragePct.toFixed(1)}% (${formatNumber(qa.coveredRecaps)} / ${formatNumber(
        qa.totalRecaps
      )})`;
      const hardClass = qa.hardFailuresCount > 0 ? 'bb-qa-fail' : 'bb-qa-ok';
      const warnClass = qa.warningsCount > 0 ? 'bb-qa-warn' : 'bb-qa-ok';

      healthHtml = `
        <div class="bb-health-strip">
          <div class="bb-stat-pill">
            <span class="bb-stat-label">Recap Coverage</span>
            <span class="bb-stat-value">${escapeHtml(pctText)}</span>
          </div>
          <div class="bb-stat-pill">
            <span class="bb-stat-label">Characters</span>
            <span class="bb-stat-value">${escapeHtml(formatNumber(qa.charCount))}</span>
          </div>
          <div class="bb-stat-pill">
            <span class="bb-stat-label">Hierarchies</span>
            <span class="bb-stat-value">${escapeHtml(formatNumber(qa.ladderCount))} (${escapeHtml(
              formatNumber(qa.tierCount)
            )} tiers)</span>
          </div>
          <div class="bb-stat-pill">
            <span class="bb-stat-label">Lore Entries</span>
            <span class="bb-stat-value">${escapeHtml(formatNumber(qa.loreCount))}</span>
          </div>
          <span class="bb-qa-badge ${hardClass}" title="Hard QA failures">
            Hard Failures: ${escapeHtml(formatNumber(qa.hardFailuresCount))}
          </span>
          <span class="bb-qa-badge ${warnClass}" title="QA warnings">
            Warnings: ${escapeHtml(formatNumber(qa.warningsCount))}
          </span>
          <button type="button" class="bb-qa-badge bb-qa-badge-btn ${
            qa.oneCharTrapCount > 0 ? 'bb-qa-fail' : 'bb-qa-ok'
          }" data-bb-jump-lore-warn title="Click to inspect in Lore Glossary">
            1-Char Traps: ${escapeHtml(formatNumber(qa.oneCharTrapCount))}
          </button>
          <button type="button" class="bb-qa-badge bb-qa-badge-btn ${
            qa.wordyLoreCount > 0 ? 'bb-qa-warn' : 'bb-qa-ok'
          }" data-bb-jump-lore-warn title="Click to inspect in Lore Glossary">
            Wordy Lore: ${escapeHtml(formatNumber(qa.wordyLoreCount))}
          </button>
          <button type="button" class="bb-qa-badge bb-qa-badge-btn ${
            qa.collisionCount > 0 ? 'bb-qa-fail' : 'bb-qa-ok'
          }" data-bb-jump-lore-warn title="Click to inspect English term collisions">
            EN Collisions: ${escapeHtml(formatNumber(qa.collisionCount))}
          </button>
        </div>
      `;
    }

    return `
      <div class="bb-card">
        <div class="bb-header-top">
          <div class="bb-title-group">
            <h2 class="bb-title">Story Bible Studio</h2>
          </div>
          <div class="bb-controls">
            <button type="button" class="bb-btn" id="bb-packs-btn" ${
              !state.slug ? 'disabled' : ''
            } title="Seed with legal genre starter terminology">
              Starter Packs
            </button>
            <button type="button" class="bb-btn" id="bb-export-glossary-btn" ${
              !state.slug || !state.exists ? 'disabled' : ''
            } title="Export pure source->target terminology (no recaps, bios, or prose)">
              Export Safe Glossary
            </button>
            <button type="button" class="bb-btn" id="bb-import-glossary-btn" ${
              !state.slug ? 'disabled' : ''
            } title="Import safe glossary JSON or CSV">
              Import Glossary
            </button>
            <button type="button" class="bb-btn" id="bb-reload-btn" ${
              state.loading || !state.slug ? 'disabled' : ''
            }>
              ${state.loading ? 'Loading...' : 'Reload'}
            </button>
          </div>
        </div>
        ${healthHtml}
      </div>
    `;
  }

  function renderTabsBar() {
    const b = state.bible;
    const tabs = [
      { id: 'world', label: 'World Profile', count: null },
      { id: 'characters', label: 'Characters', count: b.characters.length },
      { id: 'hierarchies', label: 'Hierarchies', count: b.hierarchies.length },
      { id: 'lore', label: 'Lore Glossary', count: b.lore_entries.length },
      { id: 'recaps', label: 'Chapter Recaps', count: b.chapter_recaps.length },
      { id: 'graph', label: 'Graph & Timeline', count: null },
      { id: 'pronunciation', label: 'Pronunciation & Series', count: null },
    ];
    return `
      <div class="bb-tabs" role="tablist">
        ${tabs
          .map(
            (t) => `
          <button
            type="button"
            role="tab"
            aria-selected="${state.activeTab === t.id ? 'true' : 'false'}"
            class="bb-tab-btn ${state.activeTab === t.id ? 'active' : ''}"
            data-bb-tab="${t.id}"
          >
            ${escapeHtml(t.label)}
            ${t.count !== null ? `<span class="bb-tab-count">${escapeHtml(formatNumber(t.count))}</span>` : ''}
          </button>
        `
          )
          .join('')}
      </div>
    `;
  }

  function renderWorldProfileTab() {
    const draft = state.wpDraft || { genre: '', tone: '', naming_rules: '', discovered_topics: [] };
    const topicsHtml = draft.discovered_topics.length
      ? draft.discovered_topics
          .map(
            (topic, idx) => `
          <span class="bb-chip">
            <span>${escapeHtml(topic)}</span>
            <button type="button" class="bb-chip-remove" data-bb-remove-topic="${idx}" aria-label="Remove topic ${escapeHtml(
              topic
            )}">&times;</button>
          </span>
        `
          )
          .join('')
      : `<span class="bb-meta-line">No topics yet. Add worldbuilding categories below.</span>`;

    return `
      <div class="bb-form-grid">
        <div class="bb-field">
          <label class="bb-label" for="bb-wp-genre">Genre</label>
          <input id="bb-wp-genre" class="bb-input bb-input-full" type="text" value="${escapeHtml(
            draft.genre
          )}" placeholder="e.g. Urban Fantasy / High Martial" />
        </div>
        <div class="bb-field">
          <label class="bb-label" for="bb-wp-tone">Tone &amp; Narrative Voice</label>
          <textarea id="bb-wp-tone" class="bb-textarea" rows="3" placeholder="Narrative voice, pacing, register...">${escapeHtml(
            draft.tone
          )}</textarea>
        </div>
        <div class="bb-field">
          <label class="bb-label" for="bb-wp-naming">Naming Rules</label>
          <textarea id="bb-wp-naming" class="bb-textarea" rows="5" placeholder="How names, titles, terms, and idioms are localized...">${escapeHtml(
            draft.naming_rules
          )}</textarea>
        </div>
        <div class="bb-field">
          <div class="bb-label">
            <span>Discovered Topics</span>
            <span>${escapeHtml(String(draft.discovered_topics.length))} topics</span>
          </div>
          <div class="bb-chips" id="bb-wp-topics-list">${topicsHtml}</div>
          <div class="bb-controls" style="margin-top:4px;">
            <input id="bb-wp-new-topic" class="bb-input" type="text" placeholder="Add topic (e.g. realms, factions)..." style="min-width:240px;" />
            <button type="button" class="bb-btn" id="bb-wp-add-topic-btn">+ Add Topic</button>
          </div>
        </div>
        <div style="display:flex;align-items:center;justify-content:flex-end;gap:10px;">
          <span id="bb-wp-dirty-hint" class="bb-meta-line" style="display:${state.wpDirty ? 'inline' : 'none'};">Unsaved changes · Ctrl+S to save</span>
          <button type="button" class="bb-btn bb-btn-primary" id="bb-wp-save-btn" ${
            state.wpSaving ? 'disabled' : ''
          }>
            ${state.wpSaving ? 'Saving...' : 'Save World Profile'}
          </button>
        </div>
      </div>
    `;
  }

  function renderCharactersListHtml() {
    const filtered = getFilteredCharacters();
    const totalPages = Math.max(1, Math.ceil(filtered.length / GLOSSARY_PAGE_SIZE));
    if (state.charPage > totalPages) state.charPage = totalPages;
    const startIdx = (state.charPage - 1) * GLOSSARY_PAGE_SIZE;
    const visible = filtered.slice(startIdx, startIdx + GLOSSARY_PAGE_SIZE);

    const cardsHtml = visible.length
      ? `<div class="bb-char-grid">
          ${visible
            .map((c) => {
              const originalIndex = state.bible.characters.indexOf(c);
              const hasCharCollision =
                state.qa?.collidingCharEnLower.has(c.en.toLowerCase()) ||
                state.qa?.conflictingZh.has(c.zh);
              const aliasesHtml = c.aliases.length
                ? c.aliases
                    .map(
                      (a) =>
                        `<span class="bb-chip ${a.length <= 1 ? 'bb-chip-warn' : ''}">${escapeHtml(a)}</span>`
                    )
                    .join('')
                : `<span class="bb-meta-line">No aliases</span>`;
              const evoList = Array.isArray(c.evolution_notes) ? c.evolution_notes : [];
              return `
                <div class="bb-char-card ${hasCharCollision ? 'bb-has-collision' : ''}">
                  <div class="bb-char-head">
                    <div class="bb-char-names">
                      <span class="bb-zh">${escapeHtml(c.zh)}</span>
                      <span class="bb-en">${escapeHtml(c.en)}</span>
                    </div>
                    <div class="bb-controls">
                      ${c.strict === false ? '<span class="bb-chip bb-chip-ref" title="Reference only (strict=false): not strictly enforced by QA">Reference</span>' : ''}
                      <span class="bb-chip">${escapeHtml(c.gender)}</span>
                      <button type="button" class="bb-btn bb-btn-sm" data-bb-prop-char="${originalIndex}" title="Propagate Rename Across Translations">Propagate</button>
                      <button type="button" class="bb-btn bb-btn-sm" data-bb-edit-char="${originalIndex}">Edit</button>
                      <button type="button" class="bb-btn bb-btn-sm bb-btn-danger" data-bb-del-char="${originalIndex}">Delete</button>
                    </div>
                  </div>
                  ${
                    hasCharCollision
                      ? `<div><span class="bb-qa-badge bb-qa-fail">Name / Term Collision</span></div>`
                      : ''
                  }
                  <div class="bb-chips">
                    ${aliasesHtml}
                    ${c.first_appearance_chapter > 1 ? `<span class="bb-chip">First: Ch. ${escapeHtml(String(c.first_appearance_chapter))}</span>` : ''}
                    ${c.pronunciation ? `<span class="bb-chip">Pron: ${escapeHtml(c.pronunciation)}</span>` : ''}
                  </div>
                  ${
                    c.role
                      ? `<div class="bb-meta-line"><strong>Role:</strong> ${escapeHtml(c.role)}</div>`
                      : ''
                  }
                  ${
                    c.speech_style
                      ? `<div class="bb-meta-line"><strong>Speech:</strong> ${escapeHtml(c.speech_style)}</div>`
                      : ''
                  }
                  ${
                    c.address_notes
                      ? `<div class="bb-meta-line"><strong>Address:</strong> ${escapeHtml(c.address_notes)}</div>`
                      : ''
                  }
                  ${
                    evoList.length > 0
                      ? `<div class="bb-meta-line"><strong>Evolution:</strong> ${escapeHtml(
                          evoList.map((e) => `Ch ${e.chapter}: ${e.note}`).join(' · ')
                        )}</div>`
                      : ''
                  }
                </div>
              `;
            })
            .join('')}
        </div>`
      : `<div class="bb-empty">No characters match the current filter.</div>`;

    const paginationHtml =
      filtered.length > GLOSSARY_PAGE_SIZE
        ? `
        <div class="bb-pagination">
          <span>Showing ${formatNumber(startIdx + 1)}–${formatNumber(
            Math.min(startIdx + GLOSSARY_PAGE_SIZE, filtered.length)
          )} of ${formatNumber(filtered.length)} characters</span>
          <div class="bb-controls">
            <button type="button" class="bb-btn bb-btn-sm" data-bb-char-page="${state.charPage - 1}" ${
              state.charPage <= 1 ? 'disabled' : ''
            }>Prev</button>
            <span>Page ${state.charPage} / ${totalPages}</span>
            <button type="button" class="bb-btn bb-btn-sm" data-bb-char-page="${state.charPage + 1}" ${
              state.charPage >= totalPages ? 'disabled' : ''
            }>Next</button>
          </div>
        </div>
      `
        : '';

    return { html: `${cardsHtml}${paginationHtml}`, count: filtered.length };
  }

  function renderCharactersTab() {
    const { html, count } = renderCharactersListHtml();
    return `
      <div class="bb-toolbar">
        <div class="bb-toolbar-left">
          <input
            id="bb-char-search"
            class="bb-input"
            type="search"
            placeholder="Search zh, en, alias, role..."
            value="${escapeHtml(state.charSearch)}"
            style="min-width:240px;"
          />
          <select id="bb-char-gender" class="bb-select" aria-label="Filter by gender">
            <option value="all" ${state.charGender === 'all' ? 'selected' : ''}>All Genders</option>
            ${GENDERS.map(
              (g) =>
                `<option value="${g}" ${state.charGender === g ? 'selected' : ''}>${escapeHtml(g)}</option>`
            ).join('')}
          </select>
          <span class="bb-meta-line" id="bb-char-count">${escapeHtml(formatNumber(count))} shown</span>
        </div>
        <div class="bb-toolbar-right">
          <button type="button" class="bb-btn" id="bb-char-prop-btn">Propagate Rename Across Translations</button>
          <button type="button" class="bb-btn bb-btn-primary" id="bb-add-char-btn">+ Add Character</button>
        </div>
      </div>
      <div id="bb-char-list-wrap">${html}</div>
    `;
  }

  function renderHierarchiesListHtml() {
    const ladders = getFilteredHierarchies();
    const listHtml = ladders.length
      ? `<div class="bb-ladder-list">
          ${ladders
            .map((ladder) => {
              const idx = state.bible.hierarchies.indexOf(ladder);
              const collapsed = state.collapsedLadders.has(ladder.name);
              const tiersRows = ladder.tiers.length
                ? `<div class="bb-table-wrap">
                    <table class="bb-table">
                      <thead>
                        <tr>
                          <th style="width:72px;">Order</th>
                          <th>Chinese (zh)</th>
                          <th>English (en)</th>
                        </tr>
                      </thead>
                      <tbody>
                        ${ladder.tiers
                          .map((t) => {
                            const hasCollision =
                              state.qa?.collidingEnLower.has(t.en.toLowerCase()) ||
                              state.qa?.conflictingZh.has(t.zh);
                            return `
                              <tr class="${hasCollision ? 'bb-row-collision' : ''}">
                                <td>${escapeHtml(String(t.order))}</td>
                                <td class="bb-zh">${escapeHtml(t.zh)}</td>
                                <td>
                                  ${escapeHtml(t.en)}
                                  ${
                                    t.strict === false
                                      ? ' <span class="bb-chip bb-chip-ref" title="Reference only (strict=false)">Reference</span>'
                                      : ''
                                  }
                                  ${
                                    hasCollision
                                      ? ' <span class="bb-qa-badge bb-qa-fail">Collision</span>'
                                      : ''
                                  }
                                </td>
                              </tr>
                            `;
                          })
                          .join('')}
                      </tbody>
                    </table>
                  </div>`
                : `<div class="bb-meta-line">No tiers in this ladder yet.</div>`;

              return `
                <div class="bb-ladder-card">
                  <div class="bb-ladder-head" data-bb-toggle-ladder="${idx}">
                    <div class="bb-ladder-title">
                      <span>${collapsed ? '&#9654;' : '&#9660;'}</span>
                      <span>${escapeHtml(ladder.name)}</span>
                      <span class="bb-chip">${escapeHtml(String(ladder.tiers.length))} tiers</span>
                    </div>
                    <div class="bb-controls">
                      <button type="button" class="bb-btn bb-btn-sm" data-bb-edit-ladder="${idx}">Edit Ladder</button>
                      <button type="button" class="bb-btn bb-btn-sm bb-btn-danger" data-bb-del-ladder="${idx}">Delete</button>
                    </div>
                  </div>
                  ${collapsed ? '' : `<div class="bb-ladder-body">${tiersRows}</div>`}
                </div>
              `;
            })
            .join('')}
        </div>`
      : `<div class="bb-empty">${state.bible.hierarchies.length ? 'No hierarchy ladders match the current filter.' : 'No hierarchy ladders defined yet.'}</div>`;

    return { html: listHtml, count: ladders.length };
  }

  function renderHierarchiesTab() {
    const { html, count } = renderHierarchiesListHtml();
    return `
      <div class="bb-toolbar">
        <div class="bb-toolbar-left">
          <input
            id="bb-hierarchy-search"
            class="bb-input"
            type="search"
            placeholder="Filter ladders or tiers (zh / en)..."
            value="${escapeHtml(state.hierarchySearch)}"
            style="min-width:240px;"
          />
          <span class="bb-meta-line" id="bb-hierarchy-count">${escapeHtml(formatNumber(count))} hierarchy ladders</span>
        </div>
        <div class="bb-toolbar-right">
          <button type="button" class="bb-btn bb-btn-primary" id="bb-add-ladder-btn">+ Add Ladder</button>
        </div>
      </div>
      <div id="bb-hierarchies-list-wrap">${html}</div>
    `;
  }

  function renderLoreListHtml() {
    const filtered = getFilteredLore();
    const totalPages = Math.max(1, Math.ceil(filtered.length / GLOSSARY_PAGE_SIZE));
    if (state.lorePage > totalPages) state.lorePage = totalPages;
    const startIdx = (state.lorePage - 1) * GLOSSARY_PAGE_SIZE;
    const visible = filtered.slice(startIdx, startIdx + GLOSSARY_PAGE_SIZE);

    const tableHtml = visible.length
      ? `<div class="bb-table-wrap">
          <table class="bb-table">
            <thead>
              <tr>
                <th>Chinese (zh)</th>
                <th>English (en)</th>
                <th>Topic</th>
                <th>Usage Note</th>
                <th style="width:220px;">Actions</th>
              </tr>
            </thead>
            <tbody>
              ${visible
                .map((entry) => {
                  const originalIdx = state.bible.lore_entries.indexOf(entry);
                  const diag = getLoreDiagnostics(entry);
                  const rowClass =
                    diag.isEnCollision || diag.isZhConflict
                      ? 'bb-row-collision'
                      : diag.isOneChar || diag.isWordy
                      ? 'bb-row-warn'
                      : '';
                  const badges = [
                    entry.strict === false
                      ? '<span class="bb-chip bb-chip-ref" title="Reference only (strict=false): not strictly enforced by QA">Reference</span>'
                      : '',
                    diag.isEnCollision
                      ? '<span class="bb-qa-badge bb-qa-fail">EN Collision</span>'
                      : '',
                    diag.isZhConflict
                      ? '<span class="bb-qa-badge bb-qa-fail">ZH Conflict</span>'
                      : '',
                    diag.isOneChar
                      ? '<span class="bb-qa-badge bb-qa-warn">1-Char Trap</span>'
                      : '',
                    diag.isWordy
                      ? '<span class="bb-qa-badge bb-qa-warn">Wordy EN</span>'
                      : '',
                  ]
                    .filter(Boolean)
                    .join(' ');

                  return `
                    <tr class="${rowClass}">
                      <td class="bb-zh">${escapeHtml(entry.zh)}</td>
                      <td>
                        <div>${escapeHtml(entry.en)}</div>
                        ${badges ? `<div style="margin-top:4px;display:flex;flex-wrap:wrap;gap:4px;">${badges}</div>` : ''}
                      </td>
                      <td><span class="bb-chip">${escapeHtml(entry.topic || 'uncategorized')}</span></td>
                      <td class="bb-meta-line">${escapeHtml(entry.usage_note)}</td>
                      <td>
                        <div class="bb-controls">
                          <button type="button" class="bb-btn bb-btn-sm" data-bb-prop-lore="${originalIdx}" title="Propagate Rename Across Translations">Propagate</button>
                          <button type="button" class="bb-btn bb-btn-sm" data-bb-edit-lore="${originalIdx}">Edit</button>
                          <button type="button" class="bb-btn bb-btn-sm bb-btn-danger" data-bb-del-lore="${originalIdx}">Delete</button>
                        </div>
                      </td>
                    </tr>
                  `;
                })
                .join('')}
            </tbody>
          </table>
        </div>`
      : `<div class="bb-empty">No lore entries match the current filters.</div>`;

    const paginationHtml =
      filtered.length > GLOSSARY_PAGE_SIZE
        ? `
        <div class="bb-pagination">
          <span>Showing ${formatNumber(startIdx + 1)}–${formatNumber(
            Math.min(startIdx + GLOSSARY_PAGE_SIZE, filtered.length)
          )} of ${formatNumber(filtered.length)} entries</span>
          <div class="bb-controls">
            <button type="button" class="bb-btn bb-btn-sm" data-bb-lore-page="${state.lorePage - 1}" ${
              state.lorePage <= 1 ? 'disabled' : ''
            }>Prev</button>
            <span>Page ${state.lorePage} / ${totalPages}</span>
            <button type="button" class="bb-btn bb-btn-sm" data-bb-lore-page="${state.lorePage + 1}" ${
              state.lorePage >= totalPages ? 'disabled' : ''
            }>Next</button>
          </div>
        </div>
      `
        : '';

    return { html: `${tableHtml}${paginationHtml}`, count: filtered.length };
  }

  function renderLoreTab() {
    const topics = getLoreTopics();
    const { html, count } = renderLoreListHtml();
    return `
      <div class="bb-toolbar">
        <div class="bb-toolbar-left">
          <input
            id="bb-lore-search"
            class="bb-input"
            type="search"
            placeholder="Search zh, en, topic, note..."
            value="${escapeHtml(state.loreSearch)}"
            style="min-width:220px;"
          />
          <select id="bb-lore-topic" class="bb-select" aria-label="Filter by topic">
            <option value="all" ${state.loreTopic === 'all' ? 'selected' : ''}>All Topics</option>
            ${topics
              .map(
                (t) =>
                  `<option value="${escapeHtml(t)}" ${state.loreTopic === t ? 'selected' : ''}>${escapeHtml(t)}</option>`
              )
              .join('')}
          </select>
          <label class="bb-btn bb-btn-sm" style="gap:6px;">
            <input type="checkbox" id="bb-lore-warn-toggle" ${state.loreOnlyWarnings ? 'checked' : ''} />
            <span>Collisions / Warnings Only</span>
          </label>
          <span class="bb-meta-line" id="bb-lore-count">${escapeHtml(formatNumber(count))} shown</span>
        </div>
        <div class="bb-toolbar-right">
          <button type="button" class="bb-btn" id="bb-lore-prop-btn">Propagate Rename Across Translations</button>
          <button type="button" class="bb-btn bb-btn-primary" id="bb-add-lore-btn">+ Add Lore Term</button>
        </div>
      </div>
      <div id="bb-lore-list-wrap">${html}</div>
    `;
  }

  function renderRecapsListHtml() {
    const filtered = getFilteredRecaps();
    const totalPages = Math.max(1, Math.ceil(filtered.length / RECAPS_PAGE_SIZE));
    if (state.recapPage > totalPages) state.recapPage = totalPages;
    const startIdx = (state.recapPage - 1) * RECAPS_PAGE_SIZE;
    const visible = filtered.slice(startIdx, startIdx + RECAPS_PAGE_SIZE);

    const listHtml = visible.length
      ? `<div class="bb-recap-list">
          ${visible
            .map((r) => {
              const currentText = state.recapDrafts.has(r.index) ? state.recapDrafts.get(r.index) : r.recap;
              const isDirty = currentText !== r.recap;
              const isSaving = state.recapSaving.has(r.index);
              return `
                <div class="bb-recap-row ${isDirty ? 'bb-dirty' : ''}" data-bb-recap-row="${r.index}">
                  <div class="bb-recap-idx">Ch. ${escapeHtml(String(r.index))}</div>
                  <textarea
                    class="bb-textarea"
                    rows="2"
                    data-bb-recap-input="${r.index}"
                    placeholder="Concise 2-sentence chapter recap..."
                  >${escapeHtml(currentText)}</textarea>
                  <button
                    type="button"
                    class="bb-btn ${isDirty ? 'bb-btn-primary' : ''}"
                    data-bb-recap-save="${r.index}"
                    ${isSaving ? 'disabled' : ''}
                  >
                    ${isSaving ? 'Saving...' : 'Save'}
                  </button>
                </div>
              `;
            })
            .join('')}
        </div>`
      : `<div class="bb-empty">No chapter recaps match the current filter.</div>`;

    const paginationHtml =
      filtered.length > RECAPS_PAGE_SIZE
        ? `
        <div class="bb-pagination">
          <span>Showing ${formatNumber(startIdx + 1)}–${formatNumber(
            Math.min(startIdx + RECAPS_PAGE_SIZE, filtered.length)
          )} of ${formatNumber(filtered.length)} recaps</span>
          <div class="bb-controls">
            <button type="button" class="bb-btn bb-btn-sm" data-bb-recap-page="${state.recapPage - 1}" ${
              state.recapPage <= 1 ? 'disabled' : ''
            }>Prev</button>
            <span>Page ${state.recapPage} / ${totalPages}</span>
            <button type="button" class="bb-btn bb-btn-sm" data-bb-recap-page="${state.recapPage + 1}" ${
              state.recapPage >= totalPages ? 'disabled' : ''
            }>Next</button>
          </div>
        </div>
      `
        : '';

    return { html: `${listHtml}${paginationHtml}`, count: filtered.length };
  }

  function renderRecapsTab() {
    const { html, count } = renderRecapsListHtml();
    return `
      <div class="bb-toolbar">
        <div class="bb-toolbar-left">
          <input
            id="bb-recap-search"
            class="bb-input"
            type="search"
            placeholder="Filter by chapter # (e.g. 42 or #42) or text..."
            value="${escapeHtml(state.recapSearch)}"
            style="min-width:280px;"
          />
          <label class="bb-btn bb-btn-sm" style="gap:6px;">
            <input type="checkbox" id="bb-recap-missing-toggle" ${state.recapMissingOnly ? 'checked' : ''} />
            <span>Missing Recaps Only</span>
          </label>
          <span class="bb-meta-line" id="bb-recap-count">${escapeHtml(formatNumber(count))} matching</span>
        </div>
      </div>
      <div id="bb-recaps-list-wrap">${html}</div>
    `;
  }

  function normalizeGraphPayload(raw) {
    const rawNodes = Array.isArray(raw?.nodes) ? raw.nodes : [];
    const rawEdges = Array.isArray(raw?.edges) ? raw.edges : [];
    const rawTimeline = Array.isArray(raw?.timeline) ? raw.timeline : [];

    const nodes = rawNodes.length > 0
      ? rawNodes.map((n, idx) => ({
          id: safeStr(n?.id || n?.en || n?.name || n?.zh || `node_${idx}`).trim(),
          label: safeStr(n?.label || n?.en || n?.name || n?.id || `Char ${idx + 1}`).trim(),
          source: safeStr(n?.source || n?.zh || '').trim(),
          gender: safeStr(n?.gender || 'unknown').trim().toLowerCase(),
          role: safeStr(n?.role || '').trim(),
          speech_style: safeStr(n?.speech_style || '').trim(),
          address_notes: safeStr(n?.address_notes || '').trim(),
          pronunciation: safeStr(n?.pronunciation || '').trim(),
          first_appearance_chapter: n?.first_appearance_chapter ?? null,
        }))
      : (state.bible?.characters || []).map((c, idx) => ({
          id: safeStr(c.en || c.zh || `char_${idx}`).trim(),
          label: safeStr(c.en || c.zh || `Char ${idx + 1}`).trim(),
          source: safeStr(c.zh || '').trim(),
          gender: safeStr(c.gender || 'unknown').trim().toLowerCase(),
          role: safeStr(c.role || '').trim(),
          speech_style: safeStr(c.speech_style || '').trim(),
          address_notes: safeStr(c.address_notes || '').trim(),
          pronunciation: '',
          first_appearance_chapter: null,
        }));

    const edges = rawEdges
      .map((e, idx) => ({
        id: safeStr(e?.id || `edge_${idx}`),
        source: safeStr(e?.source || e?.from || e?.from_id || '').trim(),
        target: safeStr(e?.target || e?.to || e?.to_id || '').trim(),
        relation: safeStr(e?.relation || e?.type || e?.label || 'related').trim(),
        address_form: safeStr(e?.address_form || e?.notes || '').trim(),
        register: safeStr(e?.register || '').trim(),
        since_chapter: e?.since_chapter ?? e?.chapter ?? null,
      }))
      .filter((e) => e.source && e.target);

    const timeline = rawTimeline.length > 0
      ? rawTimeline
          .map((t, idx) => ({
            chapter: Number(t?.chapter ?? t?.index ?? idx + 1),
            title: safeStr(t?.title || '').trim(),
            recap: safeStr(t?.recap || t?.summary || t?.note || '').trim(),
            events: Array.isArray(t?.events)
              ? t.events
              : Array.isArray(t?.milestones)
              ? t.milestones
              : [],
          }))
          .sort((a, b) => a.chapter - b.chapter)
      : (state.bible?.chapter_recaps || []).map((r) => ({
          chapter: Number(r.index),
          title: '',
          recap: safeStr(r.recap).trim(),
          events: [],
        }));

    return { nodes, edges, timeline };
  }

  async function loadGraphData(force = false) {
    if (!state.slug || (state.graphLoaded && !force) || state.graphLoading) return;
    state.graphLoading = true;
    state.graphError = '';
    paint();
    try {
      const res = await apiGet(`/api/books/${encodeURIComponent(state.slug)}/bible/graph`);
      if (isDestroyed) return;
      state.graphData = normalizeGraphPayload(res);
      state.graphLoaded = true;
    } catch {
      if (isDestroyed) return;
      state.graphData = normalizeGraphPayload(null);
      state.graphLoaded = true;
    } finally {
      if (!isDestroyed) {
        state.graphLoading = false;
        paint();
      }
    }
  }

  async function loadPronunciationAndSeries(force = false) {
    if (!state.slug) return;
    const needPron = !state.pronLoaded || force;
    const needSeries = !state.seriesLoaded || force;
    if (!needPron && !needSeries) return;

    if (needPron) state.pronLoading = true;
    if (needSeries) state.seriesLoading = true;
    paint();

    const tasks = [];
    if (needPron) {
      tasks.push(
        apiGet(`/api/books/${encodeURIComponent(state.slug)}/pronunciation`)
          .then((res) => {
            if (isDestroyed) return;
            const raw = Array.isArray(res?.entries) ? res.entries : [];
            state.pronEntries = raw.map((e) => ({
              term: safeStr(e?.term).trim(),
              phonetic: safeStr(e?.phonetic).trim(),
              ipa: safeStr(e?.ipa).trim(),
              source: safeStr(e?.source).trim(),
              notes: safeStr(e?.notes).trim(),
              enabled: e?.enabled !== false,
            }));
            state.pronLoaded = true;
            state.pronDirty = false;
          })
          .catch(() => {
            if (!isDestroyed) {
              state.pronEntries = [];
              state.pronLoaded = true;
              state.pronDirty = false;
            }
          })
          .finally(() => {
            state.pronLoading = false;
          })
      );
    }
    if (needSeries) {
      tasks.push(
        apiGet('/api/series')
          .then((res) => {
            if (isDestroyed) return;
            state.seriesList = Array.isArray(res?.series) ? res.series : [];
            state.seriesLoaded = true;
          })
          .catch(() => {
            if (!isDestroyed) {
              state.seriesList = [];
              state.seriesLoaded = true;
            }
          })
          .finally(() => {
            state.seriesLoading = false;
          })
      );
    }

    await Promise.allSettled(tasks);
    if (!isDestroyed) paint();
  }

  function renderGraphTab() {
    if (state.graphLoading && !state.graphLoaded) {
      return `<div class="bb-empty">Loading relationship graph &amp; timeline...</div>`;
    }
    const { nodes, edges, timeline } = state.graphData || { nodes: [], edges: [], timeline: [] };
    const W = 760;
    const H = 440;
    const cx = W / 2;
    const cy = H / 2;
    const visibleNodes = nodes.slice(0, 32);

    // Compute deterministic circular layout (highest-degree node near center when >= 5 nodes & edges exist)
    const degreeById = new Map();
    for (const n of visibleNodes) degreeById.set(n.id, 0);
    for (const e of edges) {
      if (degreeById.has(e.source)) degreeById.set(e.source, degreeById.get(e.source) + 1);
      if (degreeById.has(e.target)) degreeById.set(e.target, degreeById.get(e.target) + 1);
    }

    const posById = new Map();
    if (visibleNodes.length === 1) {
      posById.set(visibleNodes[0].id, { x: cx, y: cy });
    } else if (visibleNodes.length > 1) {
      let hubNode = null;
      if (visibleNodes.length >= 5 && edges.length > 0) {
        let bestDeg = 0;
        for (const n of visibleNodes) {
          const d = degreeById.get(n.id) || 0;
          if (d > bestDeg) {
            bestDeg = d;
            hubNode = n;
          }
        }
      }
      const ringNodes = hubNode ? visibleNodes.filter((n) => n.id !== hubNode.id) : visibleNodes;
      if (hubNode) posById.set(hubNode.id, { x: cx, y: cy });
      const radiusX = Math.min(285, Math.max(130, 125 + ringNodes.length * 10));
      const radiusY = Math.min(165, Math.max(105, 95 + ringNodes.length * 5));
      ringNodes.forEach((n, idx) => {
        const angle = (2 * Math.PI * idx) / ringNodes.length - Math.PI / 2;
        posById.set(n.id, {
          x: Math.round(cx + radiusX * Math.cos(angle)),
          y: Math.round(cy + radiusY * Math.sin(angle)),
        });
      });
    }

    const selectedId = state.selectedGraphNodeId || '';
    const selectedNode = visibleNodes.find((n) => n.id === selectedId) || null;
    const connectedEdges = selectedNode
      ? edges.filter((e) => e.source === selectedNode.id || e.target === selectedNode.id)
      : [];
    const connectedIds = new Set();
    if (selectedNode) {
      connectedIds.add(selectedNode.id);
      for (const e of connectedEdges) {
        connectedIds.add(e.source);
        connectedIds.add(e.target);
      }
    }

    const genderFill = (g) => {
      if (g === 'male') return '#3b82f6';
      if (g === 'female') return '#ec4899';
      if (g === 'neutral') return '#14b8a6';
      return '#d4a853';
    };

    const svgEdgesHtml = edges
      .map((e) => {
        const p1 = posById.get(e.source);
        const p2 = posById.get(e.target);
        if (!p1 || !p2) return '';
        const isHighlighted = !selectedNode || e.source === selectedNode.id || e.target === selectedNode.id;
        const opacity = selectedNode ? (isHighlighted ? 0.95 : 0.14) : 0.55;
        const stroke = isHighlighted && selectedNode ? 'var(--accent-gold, #d4a853)' : 'var(--text-muted, #64748b)';
        const strokeWidth = isHighlighted && selectedNode ? 2.4 : 1.5;
        const mx = Math.round((p1.x + p2.x) / 2);
        const my = Math.round((p1.y + p2.y) / 2);
        const labelHtml =
          isHighlighted && (selectedNode || edges.length <= 14) && e.relation
            ? `<text x="${mx}" y="${my - 5}" text-anchor="middle" fill="var(--text-secondary, #cbd5e1)" font-size="10.5" font-family="system-ui, sans-serif">${escapeHtml(
                e.relation.length > 22 ? `${e.relation.slice(0, 21)}…` : e.relation
              )}</text>`
            : '';
        return `
          <g opacity="${opacity}">
            <line x1="${p1.x}" y1="${p1.y}" x2="${p2.x}" y2="${p2.y}" stroke="${stroke}" stroke-width="${strokeWidth}" />
            ${labelHtml}
          </g>
        `;
      })
      .join('');

    const svgNodesHtml = visibleNodes
      .map((n) => {
        const p = posById.get(n.id);
        if (!p) return '';
        const isSelected = selectedNode && selectedNode.id === n.id;
        const isDimmed = selectedNode && !connectedIds.has(n.id);
        const r = isSelected ? 23 : 19;
        const color = genderFill(n.gender);
        const initials = (n.label || '?')
          .split(/\s+/)
          .map((w) => w[0] || '')
          .join('')
          .slice(0, 2)
          .toUpperCase();
        const shortName = n.label.length > 18 ? `${n.label.slice(0, 17)}…` : n.label;
        return `
          <g class="bb-graph-node" data-bb-graph-node="${escapeHtml(n.id)}" opacity="${isDimmed ? '0.28' : '1'}" tabindex="0" role="button" aria-label="${escapeHtml(n.label)}">
            <circle cx="${p.x}" cy="${p.y}" r="${r}" fill="var(--bg-surface, #171c26)" stroke="${isSelected ? 'var(--text-primary, #f8fafc)' : color}" stroke-width="${isSelected ? 3.5 : 2.2}" />
            <text x="${p.x}" y="${p.y + 4}" text-anchor="middle" fill="var(--text-primary, #f1f5f9)" font-size="11" font-weight="700" font-family="system-ui, sans-serif">${escapeHtml(initials)}</text>
            <text x="${p.x}" y="${p.y + r + 14}" text-anchor="middle" fill="var(--text-primary, #e2e8f0)" font-size="11.5" font-weight="${isSelected ? '700' : '500'}" font-family="system-ui, sans-serif">${escapeHtml(shortName)}</text>
          </g>
        `;
      })
      .join('');

    const nodeNameById = new Map(visibleNodes.map((n) => [n.id, n.label]));

    const inspectorHtml = selectedNode
      ? `
        <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px;">
          <div>
            <div class="bb-en" style="font-size:1.05rem;">${escapeHtml(selectedNode.label)}</div>
            ${selectedNode.source ? `<div class="bb-meta-line">${escapeHtml(selectedNode.source)}</div>` : ''}
          </div>
          <button type="button" class="bb-btn bb-btn-sm" id="bb-graph-clear-sel">Clear</button>
        </div>
        <div class="bb-chips">
          <span class="bb-chip">${escapeHtml(selectedNode.gender || 'unknown')}</span>
          ${selectedNode.first_appearance_chapter ? `<span class="bb-chip">First seen: Ch. ${escapeHtml(String(selectedNode.first_appearance_chapter))}</span>` : ''}
          ${selectedNode.pronunciation ? `<span class="bb-chip">Pron: ${escapeHtml(selectedNode.pronunciation)}</span>` : ''}
        </div>
        ${selectedNode.role ? `<div class="bb-meta-line"><strong>Role:</strong> ${escapeHtml(selectedNode.role)}</div>` : ''}
        ${selectedNode.speech_style ? `<div class="bb-meta-line"><strong>Speech:</strong> ${escapeHtml(selectedNode.speech_style)}</div>` : ''}
        ${selectedNode.address_notes ? `<div class="bb-meta-line"><strong>Address:</strong> ${escapeHtml(selectedNode.address_notes)}</div>` : ''}
        <div style="border-top:1px solid var(--border-subtle, #2a2f3b); padding-top:8px;">
          <div class="bb-label" style="margin-bottom:6px;">Connected Relationships (${connectedEdges.length})</div>
          ${
            connectedEdges.length === 0
              ? `<div class="bb-meta-line">No explicit relationship edges recorded for this character yet.</div>`
              : `<div style="display:flex; flex-direction:column; gap:6px;">
                  ${connectedEdges
                    .map((e) => {
                      const isOutgoing = e.source === selectedNode.id;
                      const otherId = isOutgoing ? e.target : e.source;
                      const otherName = nodeNameById.get(otherId) || otherId;
                      return `
                        <div style="padding:6px 8px; border-radius:6px; background:var(--bg-elevated, #1c202a); font-size:0.8rem;">
                          <div>
                            <strong>${escapeHtml(otherName)}</strong>
                            <span class="bb-chip" style="margin-left:6px; font-size:0.72rem;">${escapeHtml(e.relation)}</span>
                          </div>
                          ${e.address_form ? `<div class="bb-meta-line" style="margin-top:2px;">Address: ${escapeHtml(e.address_form)}</div>` : ''}
                          ${e.register ? `<div class="bb-meta-line">Register: ${escapeHtml(e.register)}</div>` : ''}
                          ${e.since_chapter ? `<div class="bb-meta-line">Since Ch. ${escapeHtml(String(e.since_chapter))}</div>` : ''}
                        </div>
                      `;
                    })
                    .join('')}
                </div>`
          }
        </div>
      `
      : `
        <div style="font-weight:600; font-size:0.95rem;">Character Relationship Inspector</div>
        <p class="bb-meta-line" style="margin:0;">
          Click any character node in the SVG graph to highlight their connections, address forms, and speech registers.
        </p>
        <div class="bb-chips">
          <span class="bb-chip">${escapeHtml(formatNumber(nodes.length))} characters</span>
          <span class="bb-chip">${escapeHtml(formatNumber(edges.length))} links</span>
          <span class="bb-chip">${escapeHtml(formatNumber(timeline.length))} timeline beats</span>
        </div>
      `;

    const { html: timelineHtml, count: timelineCount } = renderTimelineListHtml(timeline);

    return `
      <div class="bb-form-grid">
        <div class="bb-toolbar" style="margin-bottom:0;">
          <div class="bb-toolbar-left">
            <strong>Character Relationship Graph</strong>
            <span class="bb-meta-line">(${escapeHtml(formatNumber(visibleNodes.length))} shown · ${escapeHtml(formatNumber(edges.length))} relationships)</span>
          </div>
          <div class="bb-toolbar-right">
            <button type="button" class="bb-btn bb-btn-primary bb-btn-sm" id="bb-add-rel-btn">+ Add Relationship</button>
            <button type="button" class="bb-btn bb-btn-sm" id="bb-graph-refresh-btn">Refresh Graph</button>
          </div>
        </div>

        ${
          visibleNodes.length === 0
            ? `<div class="bb-empty">No characters in the Story Bible yet to plot.</div>`
            : `
              <div class="bb-graph-layout">
                <div class="bb-graph-svg-wrap">
                  <svg class="bb-graph-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Character Relationship Graph">
                    <circle cx="${cx}" cy="${cy}" r="155" fill="none" stroke="var(--border-subtle, rgba(148,163,184,0.16))" stroke-dasharray="4 6" />
                    ${svgEdgesHtml}
                    ${svgNodesHtml}
                  </svg>
                </div>
                <div class="bb-graph-inspector">${inspectorHtml}</div>
              </div>
            `
        }

        <div style="border-top:1px solid var(--border-subtle, #2a2f3b); padding-top:16px; display:flex; flex-direction:column; gap:12px;">
          <div class="bb-toolbar" style="margin-bottom:0;">
            <div class="bb-toolbar-left">
              <strong>Chronological Arc Timeline</strong>
              <input
                id="bb-timeline-search"
                class="bb-input"
                type="search"
                placeholder="Filter chapters, characters, milestones..."
                value="${escapeHtml(state.timelineSearch)}"
                style="min-width:240px;"
              />
              <span class="bb-meta-line" id="bb-timeline-count">${escapeHtml(formatNumber(timelineCount))} chapters</span>
            </div>
          </div>

          <div id="bb-timeline-list-wrap">${timelineHtml}</div>
        </div>
      </div>
    `;
  }

  function renderTimelineListHtml(timelineInput = null) {
    const timeline = Array.isArray(timelineInput)
      ? timelineInput
      : state.graphData?.timeline || [];
    const tq = state.timelineSearch.trim().toLowerCase();
    const filteredTimeline = timeline.filter((t) => {
      if (!tq) return true;
      const evText = (t.events || [])
        .map((ev) => (typeof ev === 'string' ? ev : `${ev?.character || ''} ${ev?.note || ev?.text || ''}`))
        .join(' ')
        .toLowerCase();
      return (
        String(t.chapter).includes(tq) ||
        t.title.toLowerCase().includes(tq) ||
        t.recap.toLowerCase().includes(tq) ||
        evText.includes(tq)
      );
    });

    const html =
      filteredTimeline.length === 0
        ? `<div class="bb-empty">No timeline entries match the current filter.</div>`
        : `
            <div class="bb-timeline-list">
              ${filteredTimeline
                .slice(0, 120)
                .map(
                  (item) => `
                    <div class="bb-timeline-item">
                      <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
                        <div>
                          <strong style="color:var(--accent-blue, #60a5fa);">Chapter ${escapeHtml(String(item.chapter))}</strong>
                          ${item.title ? `<span style="margin-left:6px; font-weight:600;">${escapeHtml(item.title)}</span>` : ''}
                        </div>
                        <a href="#/reader/${encodeURIComponent(state.slug)}/${encodeURIComponent(String(item.chapter))}" class="bb-btn bb-btn-sm">Read Ch. ${escapeHtml(String(item.chapter))} &rarr;</a>
                      </div>
                      ${item.recap ? `<div class="bb-meta-line" style="color:var(--text-primary, #d5dbe7);">${escapeHtml(item.recap)}</div>` : ''}
                      ${
                        item.events && item.events.length > 0
                          ? `<div class="bb-chips" style="margin-top:2px;">
                              ${item.events
                                .map((ev) => {
                                  const txt =
                                    typeof ev === 'string'
                                      ? ev
                                      : [ev?.character || ev?.entity, ev?.note || ev?.text || ev?.label]
                                          .filter(Boolean)
                                          .join(': ');
                                  return `<span class="bb-chip">${escapeHtml(txt)}</span>`;
                                })
                                .join('')}
                            </div>`
                          : ''
                      }
                    </div>
                  `
                )
                .join('')}
            </div>
          `;
    return { html, count: filteredTimeline.length };
  }

  function updateTimelineList() {
    const wrap = container.querySelector('#bb-timeline-list-wrap');
    const countEl = container.querySelector('#bb-timeline-count');
    if (!wrap) return;
    const { html, count } = renderTimelineListHtml();
    wrap.innerHTML = html;
    if (countEl) countEl.textContent = `${formatNumber(count)} chapters`;
  }

  function openRelationshipModal(prefillSource = '') {
    if (!state.slug || !state.bible) return;
    const charNames = Array.from(
      new Set(
        (state.bible.characters || [])
          .flatMap((c) => [safeStr(c.en).trim(), safeStr(c.zh).trim()])
          .filter(Boolean)
      )
    );

    const html = `
      <form id="bb-rel-form" class="bb-form-grid">
        <datalist id="bb-rel-char-list">
          ${charNames.map((n) => `<option value="${escapeHtml(n)}"></option>`).join('')}
        </datalist>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
          <div class="bb-field">
            <label class="bb-label" for="bb-m-rel-source">Source Character (Speaker) *</label>
            <input id="bb-m-rel-source" class="bb-input bb-input-full" list="bb-rel-char-list" required value="${escapeHtml(prefillSource)}" placeholder="e.g. Lin Xiao" />
          </div>
          <div class="bb-field">
            <label class="bb-label" for="bb-m-rel-target">Target Character (Addressee) *</label>
            <input id="bb-m-rel-target" class="bb-input bb-input-full" list="bb-rel-char-list" required placeholder="e.g. Elder Shen" />
          </div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 120px;gap:10px;">
          <div class="bb-field">
            <label class="bb-label" for="bb-m-rel-relation">Relationship *</label>
            <input id="bb-m-rel-relation" class="bb-input bb-input-full" required placeholder="e.g. disciple -> master, rival, sworn sister" />
          </div>
          <div class="bb-field">
            <label class="bb-label" for="bb-m-rel-chapter">Chapter</label>
            <input id="bb-m-rel-chapter" class="bb-input bb-input-full" type="number" min="1" step="1" value="1" />
          </div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
          <div class="bb-field">
            <label class="bb-label" for="bb-m-rel-address">Address Form (how source calls target)</label>
            <input id="bb-m-rel-address" class="bb-input bb-input-full" placeholder="e.g. Senior Brother, Master Shen" />
          </div>
          <div class="bb-field">
            <label class="bb-label" for="bb-m-rel-register">Speech Register</label>
            <input id="bb-m-rel-register" class="bb-input bb-input-full" placeholder="e.g. formal deferential, casual blunt" />
          </div>
        </div>
        <div class="bb-modal-actions">
          <button type="button" class="bb-btn" data-bb-modal-cancel>Cancel</button>
          <button type="submit" class="bb-btn bb-btn-primary" id="bb-m-rel-save">Save Relationship</button>
        </div>
      </form>
    `;

    closeFallbackModal = openStudioModal(
      'Add Character Relationship',
      html,
      (anchor, close) => {
        anchor.querySelector('[data-bb-modal-cancel]')?.addEventListener('click', close);
        const form = anchor.querySelector('#bb-rel-form');
        const saveBtn = anchor.querySelector('#bb-m-rel-save');

        form?.addEventListener('submit', async (e) => {
          e.preventDefault();
          const source = safeStr(anchor.querySelector('#bb-m-rel-source')?.value).trim();
          const target = safeStr(anchor.querySelector('#bb-m-rel-target')?.value).trim();
          const relation = safeStr(anchor.querySelector('#bb-m-rel-relation')?.value).trim();
          const address_form = safeStr(anchor.querySelector('#bb-m-rel-address')?.value).trim();
          const register = safeStr(anchor.querySelector('#bb-m-rel-register')?.value).trim();
          const chapter = Math.max(1, Math.floor(Number(anchor.querySelector('#bb-m-rel-chapter')?.value) || 1));

          if (!source || !target || !relation) {
            showToast('Source, Target, and Relationship are required.', 'error');
            return;
          }
          if (source.toLowerCase() === target.toLowerCase()) {
            showToast('Source and Target characters must be different.', 'warning');
            return;
          }

          if (saveBtn) saveBtn.disabled = true;
          try {
            const newRel = { source, target, relation, address_form, register, chapter };
            const existingRels = Array.isArray(state.bible.relationships) ? [...state.bible.relationships] : [];
            const dupIdx = existingRels.findIndex(
              (r) =>
                safeStr(r.source).toLowerCase() === source.toLowerCase() &&
                safeStr(r.target).toLowerCase() === target.toLowerCase() &&
                Number(r.chapter || 1) === chapter
            );
            if (dupIdx >= 0) {
              existingRels[dupIdx] = newRel;
            } else {
              existingRels.push(newRel);
            }
            const updatedBible = {
              ...state.bible,
              relationships: existingRels,
            };
            await apiPut(`/api/books/${encodeURIComponent(state.slug)}/bible`, updatedBible);
            state.bible.relationships = existingRels;
            showToast(`Saved relationship: ${source} → ${target} (${relation}).`, 'success');
            close();
            await loadGraphData(true);
          } catch (err) {
            showToast(err?.message || 'Failed to save relationship.', 'error');
            if (saveBtn) saveBtn.disabled = false;
          }
        });
      }
    );
  }

  function renderPronunciationAndSeriesTab() {
    const pronRowsHtml = state.pronEntries.length
      ? `
        <div class="bb-table-wrap">
          <table class="bb-table">
            <thead>
              <tr>
                <th style="width:52px;">On</th>
                <th>Term</th>
                <th>Phonetic Respelling (TTS)</th>
                <th>IPA (Optional)</th>
                <th>Source</th>
                <th>Notes</th>
                <th style="width:76px;">Action</th>
              </tr>
            </thead>
            <tbody>
              ${state.pronEntries
                .map(
                  (row, idx) => `
                    <tr data-pron-row="${idx}">
                      <td style="text-align:center;">
                        <input type="checkbox" data-pron-field="enabled" data-pron-idx="${idx}" ${row.enabled !== false ? 'checked' : ''} aria-label="Enable pronunciation rule" />
                      </td>
                      <td>
                        <input type="text" class="bb-input bb-input-full" data-pron-field="term" data-pron-idx="${idx}" value="${escapeHtml(row.term)}" placeholder="e.g. Lin Xiao" />
                      </td>
                      <td>
                        <input type="text" class="bb-input bb-input-full" data-pron-field="phonetic" data-pron-idx="${idx}" value="${escapeHtml(row.phonetic)}" placeholder="e.g. Lin Sh-yow" />
                      </td>
                      <td>
                        <input type="text" class="bb-input bb-input-full" data-pron-field="ipa" data-pron-idx="${idx}" value="${escapeHtml(row.ipa)}" placeholder="/ɕjɑʊ/" />
                      </td>
                      <td>
                        <input type="text" class="bb-input bb-input-full" data-pron-field="source" data-pron-idx="${idx}" value="${escapeHtml(row.source)}" placeholder="林霄" />
                      </td>
                      <td>
                        <input type="text" class="bb-input bb-input-full" data-pron-field="notes" data-pron-idx="${idx}" value="${escapeHtml(row.notes)}" placeholder="Role / context" />
                      </td>
                      <td>
                        <button type="button" class="bb-btn bb-btn-sm bb-btn-danger" data-pron-del="${idx}" title="Remove entry">&times;</button>
                      </td>
                    </tr>
                  `
                )
                .join('')}
            </tbody>
          </table>
        </div>
      `
      : `<div class="bb-empty">No pronunciation overrides yet. Click <strong>Auto-Seed from Story Bible</strong> to generate phonetic guides for Pinyin &amp; cultivation terms.</div>`;

    const seriesCardsHtml = state.seriesList.length
      ? `
        <div class="bb-series-grid">
          ${state.seriesList
            .map((s) => {
              const sId = safeStr(s.id);
              const linkedBooks = Array.isArray(s.books) ? s.books : [];
              const isLinked = linkedBooks.includes(state.slug);
              return `
                <div class="bb-series-card">
                  <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px;">
                    <div>
                      <div style="font-weight:700; font-size:0.98rem;">${escapeHtml(s.name || sId)}</div>
                      <div class="bb-meta-line">ID: <code>${escapeHtml(sId)}</code></div>
                    </div>
                    ${isLinked ? `<span class="bb-qa-badge bb-qa-ok">Linked</span>` : ''}
                  </div>
                  ${s.description ? `<div class="bb-meta-line">${escapeHtml(s.description)}</div>` : ''}
                  <div class="bb-chips">
                    <span class="bb-chip">${escapeHtml(formatNumber(s.character_count || 0))} chars</span>
                    <span class="bb-chip">${escapeHtml(formatNumber(s.lore_count || 0))} lore</span>
                    <span class="bb-chip">${escapeHtml(formatNumber(s.tm_count || 0))} TM entries</span>
                  </div>
                  <div class="bb-meta-line">
                    <strong>Books:</strong>
                    ${
                      linkedBooks.length
                        ? linkedBooks.map((b) => `<code>${escapeHtml(b)}</code>`).join(', ')
                        : 'None linked yet'
                    }
                  </div>
                  <div class="bb-controls" style="margin-top:auto; padding-top:4px;">
                    <button type="button" class="bb-btn bb-btn-sm bb-btn-primary" data-series-sync="${escapeHtml(sId)}" ${state.seriesBusy ? 'disabled' : ''} title="Push this book's Story Bible terms into the Series TM">
                      Sync Book &rarr; Series
                    </button>
                    <button type="button" class="bb-btn bb-btn-sm" data-series-apply="${escapeHtml(sId)}" ${state.seriesBusy ? 'disabled' : ''} title="Import Series TM terms into this book's Story Bible">
                      Apply Series &rarr; Book
                    </button>
                    <button type="button" class="bb-btn bb-btn-sm bb-btn-danger" data-series-del="${escapeHtml(sId)}" data-series-name="${escapeHtml(s.name || sId)}" ${state.seriesBusy ? 'disabled' : ''}>
                      Delete
                    </button>
                  </div>
                </div>
              `;
            })
            .join('')}
        </div>
      `
      : `<div class="bb-empty">No Series Universes created yet. Create one below to share characters, realms, and terms across multi-book sequels.</div>`;

    return `
      <div class="bb-form-grid" style="gap:24px;">
        <!-- Section 1: TTS Pronunciation Lexicon -->
        <section style="display:flex; flex-direction:column; gap:12px;">
          <div class="bb-toolbar" style="margin-bottom:0;">
            <div class="bb-toolbar-left">
              <strong>TTS Pronunciation Lexicon</strong>
              <span class="bb-meta-line">Phonetic overrides applied automatically during audiobook synthesis (e.g. Xiao &rarr; Sh-yow, Qi &rarr; Chee).</span>
              ${state.pronDirty ? `<span class="bb-qa-badge bb-qa-warn">Unsaved</span>` : ''}
            </div>
            <div class="bb-toolbar-right">
              <button type="button" class="bb-btn" id="bb-pron-seed-btn" ${state.pronSeeding || state.pronLoading ? 'disabled' : ''}>
                ${state.pronSeeding ? 'Seeding...' : 'Auto-Seed from Story Bible'}
              </button>
              <button type="button" class="bb-btn" id="bb-pron-add-btn">+ Add Entry</button>
              <button type="button" class="bb-btn bb-btn-primary" id="bb-pron-save-btn" ${state.pronSaving || state.pronLoading ? 'disabled' : ''}>
                ${state.pronSaving ? 'Saving...' : 'Save Lexicon'}
              </button>
            </div>
          </div>
          ${state.pronLoading && !state.pronLoaded ? `<div class="bb-empty">Loading pronunciation lexicon...</div>` : pronRowsHtml}
        </section>

        <!-- Section 2: Series Universe (Translation Memory) -->
        <section style="border-top:1px solid var(--border-subtle, #2a2f3b); padding-top:18px; display:flex; flex-direction:column; gap:14px;">
          <div>
            <strong>Series Universe (Shared Translation Memory)</strong>
            <div class="bb-meta-line" style="margin-top:2px;">
              Keep character names, cultivation ladders, and world lore locked consistently across sequels or spin-offs.
            </div>
          </div>

          <form id="bb-series-create-form" style="display:grid; grid-template-columns:minmax(180px, 1fr) minmax(200px, 1.4fr) auto auto; gap:8px; align-items:end; padding:12px; border-radius:8px; background:var(--bg-input, #0f1117); border:1px solid var(--border-subtle, #2a2f3b);">
            <div class="bb-field">
              <label class="bb-label" for="bb-series-name">New Series Name *</label>
              <input id="bb-series-name" class="bb-input bb-input-full" required value="${escapeHtml(state.newSeriesName)}" placeholder="e.g. Azure Spire Chronicles" />
            </div>
            <div class="bb-field">
              <label class="bb-label" for="bb-series-desc">Description (optional)</label>
              <input id="bb-series-desc" class="bb-input bb-input-full" value="${escapeHtml(state.newSeriesDesc)}" placeholder="Shared trilogy glossary &amp; terms" />
            </div>
            <label class="bb-btn bb-btn-sm" style="gap:6px; height:34px;">
              <input type="checkbox" id="bb-series-include-book" ${state.newSeriesIncludeBook ? 'checked' : ''} />
              <span>Link active book</span>
            </label>
            <button type="submit" class="bb-btn bb-btn-primary" style="height:34px;" ${state.seriesBusy ? 'disabled' : ''}>
              + Create Series
            </button>
          </form>

          ${state.seriesLoading && !state.seriesLoaded ? `<div class="bb-empty">Loading series universes...</div>` : seriesCardsHtml}
        </section>
      </div>
    `;
  }

  function renderMainContent() {
    if (state.loading) {
      return `<div class="bb-card"><div class="bb-empty">Loading Story Bible...</div></div>`;
    }
    if (state.error) {
      return `
        <div class="bb-card">
          <div class="bb-empty">
            <div style="color:#f87171;font-weight:600;">${escapeHtml(state.error)}</div>
            <button type="button" class="bb-btn" id="bb-retry-btn">Retry</button>
          </div>
        </div>
      `;
    }
    if (!state.slug) {
      return `<div class="bb-card"><div class="bb-empty">No books available in the workspace yet.</div></div>`;
    }
    if (!state.exists || !state.bible) {
      return `
        <div class="bb-card">
          <div class="bb-empty">
            <h3 style="margin:0;color:var(--text-primary,#e6eaf2);">No Story Bible Yet</h3>
            <p style="margin:0;max-width:460px;">
              <strong>${escapeHtml(state.slug)}</strong> does not have a <code>story_bible.json</code> yet.
              Run Pass 1 Story Bible extraction to generate characters, hierarchies, lore terms, and chapter recaps.
            </p>
            <a class="bb-btn bb-btn-primary" href="#/pipeline/${encodeURIComponent(
              state.slug
            )}" id="bb-go-pipeline-btn">
              Run Story Bible Extraction &rarr;
            </a>
          </div>
        </div>
      `;
    }

    let tabBody = '';
    if (state.activeTab === 'world') tabBody = renderWorldProfileTab();
    else if (state.activeTab === 'characters') tabBody = renderCharactersTab();
    else if (state.activeTab === 'hierarchies') tabBody = renderHierarchiesTab();
    else if (state.activeTab === 'lore') tabBody = renderLoreTab();
    else if (state.activeTab === 'recaps') tabBody = renderRecapsTab();
    else if (state.activeTab === 'graph') tabBody = renderGraphTab();
    else if (state.activeTab === 'pronunciation') tabBody = renderPronunciationAndSeriesTab();

    return `
      <div class="bb-card">
        ${renderTabsBar()}
        <div style="margin-top:16px;">${tabBody}</div>
      </div>
    `;
  }

  function paint() {
    if (isDestroyed) return;
    // Preserve focus and cursor position inside search/filter inputs across incremental re-paints
    const activeEl = document.activeElement;
    const activeId = activeEl && activeEl.id ? activeEl.id : null;
    const selStart = activeEl && typeof activeEl.selectionStart === 'number' ? activeEl.selectionStart : null;
    const selEnd = activeEl && typeof activeEl.selectionEnd === 'number' ? activeEl.selectionEnd : null;

    container.innerHTML = `
      <div class="bb-root">
        ${renderHeader()}
        ${renderMainContent()}
      </div>
    `;
    bindEvents();

    if (activeId) {
      const restored = document.getElementById(activeId);
      if (restored && typeof restored.focus === 'function') {
        restored.focus();
        if (selStart !== null && typeof restored.setSelectionRange === 'function') {
          try {
            restored.setSelectionRange(selStart, selEnd ?? selStart);
          } catch {
            /* ignore for non-text inputs */
          }
        }
      }
    }
  }

  function openConfirmModal(title, message, confirmLabel, onConfirm) {
    closeFallbackModal = openStudioModal(
      title,
      `
        <p style="margin:0 0 12px 0;line-height:1.5;">${escapeHtml(message)}</p>
        <div class="bb-modal-actions">
          <button type="button" class="bb-btn" data-bb-modal-cancel>Cancel</button>
          <button type="button" class="bb-btn bb-btn-danger" data-bb-modal-confirm>${escapeHtml(confirmLabel)}</button>
        </div>
      `,
      (anchor, close) => {
        anchor.querySelector('[data-bb-modal-cancel]')?.addEventListener('click', close);
        const confirmBtn = anchor.querySelector('[data-bb-modal-confirm]');
        confirmBtn?.addEventListener('click', async () => {
          confirmBtn.disabled = true;
          try {
            await onConfirm();
            close();
          } catch (err) {
            showToast(err?.message || 'Action failed', 'error');
            confirmBtn.disabled = false;
          }
        });
      }
    );
  }

  function openPropagateRenameModal(prefillOld = '', prefillNew = '') {
    const html = `
      <div class="bb-form-grid">
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
          <div class="bb-field">
            <label class="bb-label" for="bb-prop-find">Old English Term (Find) *</label>
            <input id="bb-prop-find" class="bb-input bb-input-full" value="${escapeHtml(prefillOld)}" placeholder="e.g. Qi Condensation" />
          </div>
          <div class="bb-field">
            <label class="bb-label" for="bb-prop-replace">New English Term (Replace) *</label>
            <input id="bb-prop-replace" class="bb-input bb-input-full" value="${escapeHtml(prefillNew)}" placeholder="e.g. Qi Refining" />
          </div>
        </div>
        <div class="bb-controls">
          <label class="bb-btn bb-btn-sm" style="gap:6px;">
            <input type="checkbox" id="bb-prop-whole" checked />
            <span>Whole-word match</span>
          </label>
          <label class="bb-btn bb-btn-sm" style="gap:6px;">
            <input type="checkbox" id="bb-prop-case" checked />
            <span>Case-sensitive</span>
          </label>
          <button type="button" class="bb-btn" id="bb-prop-preview-btn">Preview Matches</button>
        </div>
        <div id="bb-prop-results" class="bb-prop-summary">
          Enter old and new English terms, then click <strong>Preview Matches</strong>.
        </div>
        <div class="bb-modal-actions">
          <button type="button" class="bb-btn" data-bb-modal-cancel>Cancel</button>
          <button type="button" class="bb-btn bb-btn-primary" id="bb-prop-apply-btn">Apply to All Chapters</button>
        </div>
      </div>
    `;

    closeFallbackModal = openStudioModal(
      'Propagate Rename Across Translations',
      html,
      (anchor, close) => {
        const findInput = anchor.querySelector('#bb-prop-find');
        const replaceInput = anchor.querySelector('#bb-prop-replace');
        const wholeChk = anchor.querySelector('#bb-prop-whole');
        const caseChk = anchor.querySelector('#bb-prop-case');
        const previewBtn = anchor.querySelector('#bb-prop-preview-btn');
        const applyBtn = anchor.querySelector('#bb-prop-apply-btn');
        const resultsEl = anchor.querySelector('#bb-prop-results');

        const getPayload = () => ({
          find: safeStr(findInput?.value),
          replace: safeStr(replaceInput?.value),
          whole_word: Boolean(wholeChk?.checked),
          case_sensitive: Boolean(caseChk?.checked),
          regex: false,
        });

        const renderPreview = (res) => {
          if (!resultsEl) return;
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
          const chaptersMatched = res?.chapters_matched ?? matches.length;

          if (matches.length === 0 || Number(totalMatches) === 0) {
            resultsEl.innerHTML = `<span class="bb-meta-line">0 matches found across translated chapters.</span>`;
            return;
          }

          resultsEl.innerHTML = `
            <div style="margin-bottom:8px;">
              <strong>${escapeHtml(formatNumber(totalMatches))}</strong> match${totalMatches === 1 ? '' : 'es'} across
              <strong>${escapeHtml(formatNumber(chaptersMatched))}</strong> chapter${chaptersMatched === 1 ? '' : 's'}:
            </div>
            <div class="bb-prop-list">
              ${matches
                .slice(0, 50)
                .map((m) => {
                  const chIdx = m?.index ?? m?.chapter_index ?? m?.chapter ?? '?';
                  const count = m?.count ?? m?.matches ?? (Array.isArray(m?.snippets) ? m.snippets.length : 1);
                  const snippets = Array.isArray(m?.snippets)
                    ? m.snippets
                    : m?.snippet
                    ? [m.snippet]
                    : [];
                  return `
                    <div class="bb-prop-item">
                      <div><strong>Chapter ${escapeHtml(String(chIdx))}</strong> &mdash; ${escapeHtml(String(count))} match${count === 1 ? '' : 'es'}</div>
                      ${snippets
                        .slice(0, 3)
                        .map((sn) => {
                          const text = typeof sn === 'string' ? sn : sn?.before || sn?.line || sn?.text || JSON.stringify(sn);
                          return `<div class="bb-prop-snippet">${escapeHtml(text)}</div>`;
                        })
                        .join('')}
                    </div>
                  `;
                })
                .join('')}
            </div>
          `;
        };

        const runPreview = async () => {
          const payload = getPayload();
          if (!payload.find) {
            showToast('Enter the old English term to find.', 'warning');
            return;
          }
          if (previewBtn) previewBtn.disabled = true;
          if (resultsEl) resultsEl.textContent = 'Scanning translated chapters...';
          try {
            const res = await apiPost(
              `/api/books/${encodeURIComponent(state.slug)}/replace/preview`,
              payload
            );
            renderPreview(res);
          } catch (err) {
            if (resultsEl) {
              resultsEl.innerHTML = `<span style="color:#f87171;">Preview failed: ${escapeHtml(err?.message || err)}</span>`;
            }
          } finally {
            if (previewBtn) previewBtn.disabled = false;
          }
        };

        previewBtn?.addEventListener('click', runPreview);
        anchor.querySelector('[data-bb-modal-cancel]')?.addEventListener('click', close);

        applyBtn?.addEventListener('click', async () => {
          const payload = getPayload();
          if (!payload.find) {
            showToast('Enter the old English term to find.', 'warning');
            return;
          }
          if (applyBtn) applyBtn.disabled = true;
          try {
            const res = await apiPost(
              `/api/books/${encodeURIComponent(state.slug)}/replace/apply`,
              payload
            );
            const chCount = res?.chapters_updated ?? res?.updated_chapters ?? res?.chapters_matched ?? 0;
            const repCount = res?.replacements ?? res?.total_replacements ?? res?.total_matches ?? 0;
            showToast(
              `Propagated "${payload.find}" -> "${payload.replace}" (${repCount} replacements in ${chCount} chapters).`,
              'success'
            );
            close();
          } catch (err) {
            showToast(`Failed to apply rename: ${err?.message || err}`, 'error');
            if (applyBtn) applyBtn.disabled = false;
          }
        });

        if (prefillOld && prefillNew && prefillOld !== prefillNew) {
          runPreview();
        } else if (!prefillNew) {
          replaceInput?.focus();
        }
      },
      'lg'
    );
  }

  function openCharacterModal(existingChar = null) {
    const isEdit = Boolean(existingChar);
    const originalZh = existingChar ? existingChar.zh : '';
    const originalEn = existingChar ? existingChar.en : '';
    let aliases = existingChar ? [...existingChar.aliases] : [];

    const html = `
      <form id="bb-char-form" class="bb-form-grid">
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
          <div class="bb-field">
            <label class="bb-label" for="bb-m-char-zh">Chinese Name (zh) *</label>
            <input id="bb-m-char-zh" class="bb-input bb-input-full" required value="${escapeHtml(
              existingChar?.zh || ''
            )}" />
          </div>
          <div class="bb-field">
            <label class="bb-label" for="bb-m-char-en">English Name (en) *</label>
            <input id="bb-m-char-en" class="bb-input bb-input-full" required value="${escapeHtml(
              existingChar?.en || ''
            )}" />
          </div>
        </div>
        <div style="display:grid;grid-template-columns:160px 1fr;gap:10px;">
          <div class="bb-field">
            <label class="bb-label" for="bb-m-char-gender">Gender</label>
            <select id="bb-m-char-gender" class="bb-select">
              ${GENDERS.map(
                (g) =>
                  `<option value="${g}" ${(existingChar?.gender || 'unknown') === g ? 'selected' : ''}>${escapeHtml(
                    g
                  )}</option>`
              ).join('')}
            </select>
          </div>
          <div class="bb-field">
            <label class="bb-label" for="bb-m-char-speech">Speech Style</label>
            <input id="bb-m-char-speech" class="bb-input bb-input-full" placeholder="e.g. aloof, formal" value="${escapeHtml(
              existingChar?.speech_style || ''
            )}" />
          </div>
        </div>
        <div class="bb-field">
          <label class="bb-label">Chinese Aliases</label>
          <div class="bb-chips" id="bb-m-char-aliases"></div>
          <div class="bb-controls">
            <input id="bb-m-char-alias-input" class="bb-input" style="flex:1;" placeholder="Add alias (or comma-separated list)..." />
            <button type="button" class="bb-btn" id="bb-m-char-alias-add">+ Add</button>
          </div>
        </div>
        <div class="bb-field">
          <label class="bb-label" for="bb-m-char-role">Role</label>
          <input id="bb-m-char-role" class="bb-input bb-input-full" value="${escapeHtml(
            existingChar?.role || ''
          )}" />
        </div>
        <div style="display:grid;grid-template-columns:160px 1fr;gap:10px;">
          <div class="bb-field">
            <label class="bb-label" for="bb-m-char-first-ch">First Appearance Ch.</label>
            <input id="bb-m-char-first-ch" class="bb-input bb-input-full" type="number" min="1" step="1" value="${escapeHtml(
              String(existingChar?.first_appearance_chapter || 1)
            )}" />
          </div>
          <div class="bb-field">
            <label class="bb-label" for="bb-m-char-pron">Pronunciation Hint</label>
            <input id="bb-m-char-pron" class="bb-input bb-input-full" type="text" placeholder="e.g. Lin Sh-yow" value="${escapeHtml(
              existingChar?.pronunciation || ''
            )}" />
          </div>
        </div>
        <div class="bb-field">
          <label class="bb-label" for="bb-m-char-address">Address Notes</label>
          <textarea id="bb-m-char-address" class="bb-textarea" rows="3">${escapeHtml(
            existingChar?.address_notes || ''
          )}</textarea>
        </div>
        <div class="bb-field">
          <label class="bb-label" for="bb-m-char-evolution">Evolution Notes (one per line, e.g. Ch 5: Breakthrough to Foundation)</label>
          <textarea id="bb-m-char-evolution" class="bb-textarea" rows="3" placeholder="Ch 5: Breakthrough to Foundation&#10;Ch 24: Joined Azure Spire">${escapeHtml(
            formatEvolutionNotesText(existingChar?.evolution_notes)
          )}</textarea>
        </div>
        <div class="bb-field">
          <label class="bb-btn bb-btn-sm" style="gap:8px;justify-content:flex-start;width:fit-content;cursor:pointer;" for="bb-m-char-strict">
            <input type="checkbox" id="bb-m-char-strict" ${existingChar?.strict !== false ? 'checked' : ''} />
            <span>Strict QA Lock</span>
            <span class="bb-meta-line">(uncheck for Reference-only)</span>
          </label>
        </div>
        <div class="bb-modal-actions">
          <button type="button" class="bb-btn" data-bb-modal-cancel>Cancel</button>
          ${isEdit ? '<button type="button" class="bb-btn" id="bb-m-char-save-prop">Save &amp; Propagate Rename</button>' : ''}
          <button type="submit" class="bb-btn bb-btn-primary" id="bb-m-char-save">
            ${isEdit ? 'Save Character' : 'Add Character'}
          </button>
        </div>
      </form>
    `;

    closeFallbackModal = openStudioModal(
      isEdit ? `Edit Character: ${existingChar.zh}` : 'Add Character',
      html,
      (anchor, close) => {
        const chipsBox = anchor.querySelector('#bb-m-char-aliases');
        const aliasInput = anchor.querySelector('#bb-m-char-alias-input');

        const renderAliasChips = () => {
          if (!chipsBox) return;
          chipsBox.innerHTML = aliases.length
            ? aliases
                .map(
                  (a, idx) => `
                  <span class="bb-chip">
                    <span>${escapeHtml(a)}</span>
                    <button type="button" class="bb-chip-remove" data-bb-rm-alias="${idx}">&times;</button>
                  </span>
                `
                )
                .join('')
            : '<span class="bb-meta-line">No aliases</span>';
          chipsBox.querySelectorAll('[data-bb-rm-alias]').forEach((btn) => {
            btn.addEventListener('click', () => {
              const i = Number(btn.getAttribute('data-bb-rm-alias'));
              aliases.splice(i, 1);
              renderAliasChips();
            });
          });
        };

        const commitAliasInput = () => {
          const raw = safeStr(aliasInput?.value).trim();
          if (!raw) return;
          for (const part of raw.split(/[,，、]/)) {
            const cleaned = part.trim();
            if (cleaned && !aliases.includes(cleaned)) {
              aliases.push(cleaned);
            }
          }
          if (aliasInput) aliasInput.value = '';
          renderAliasChips();
        };

        renderAliasChips();
        anchor.querySelector('#bb-m-char-alias-add')?.addEventListener('click', commitAliasInput);
        aliasInput?.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            commitAliasInput();
          }
        });

        anchor.querySelector('[data-bb-modal-cancel]')?.addEventListener('click', close);
        const form = anchor.querySelector('#bb-char-form');
        const saveBtn = anchor.querySelector('#bb-m-char-save');
        const savePropBtn = anchor.querySelector('#bb-m-char-save-prop');

        const submitCharacter = async (openPropagateAfter = false) => {
          commitAliasInput();
          const zh = safeStr(anchor.querySelector('#bb-m-char-zh')?.value).trim();
          const en = safeStr(anchor.querySelector('#bb-m-char-en')?.value).trim();
          if (!zh || !en) {
            showToast('Both Chinese (zh) and English (en) names are required.', 'error');
            return;
          }
          const firstCh = Math.max(
            1,
            Math.floor(Number(anchor.querySelector('#bb-m-char-first-ch')?.value) || 1)
          );
          const pronunciation = safeStr(anchor.querySelector('#bb-m-char-pron')?.value).trim();
          const evolutionRaw = safeStr(anchor.querySelector('#bb-m-char-evolution')?.value);
          const payload = {
            zh,
            en,
            aliases,
            gender: anchor.querySelector('#bb-m-char-gender')?.value || 'unknown',
            speech_style: safeStr(anchor.querySelector('#bb-m-char-speech')?.value).trim(),
            role: safeStr(anchor.querySelector('#bb-m-char-role')?.value).trim(),
            address_notes: safeStr(anchor.querySelector('#bb-m-char-address')?.value).trim(),
            strict: Boolean(anchor.querySelector('#bb-m-char-strict')?.checked),
            first_appearance_chapter: firstCh,
            pronunciation,
            evolution_notes: parseEvolutionNotesText(evolutionRaw, firstCh),
          };
          if (isEdit) payload.original_zh = originalZh;

          if (saveBtn) saveBtn.disabled = true;
          if (savePropBtn) savePropBtn.disabled = true;
          try {
            await apiPost(`/api/books/${encodeURIComponent(state.slug)}/bible/characters`, payload);
            if (isEdit && originalEn && en !== originalEn) {
              state.lastRenames.set(zh, { oldEn: originalEn, newEn: en });
              state.lastRename = { oldEn: originalEn, newEn: en };
            }
            showToast(isEdit ? 'Character updated.' : 'Character added.', 'success');
            close();
            await loadBible(state.slug);
            if (openPropagateAfter) {
              openPropagateRenameModal(originalEn, en === originalEn ? '' : en);
            }
          } catch (err) {
            showToast(err?.message || 'Failed to save character', 'error');
            if (saveBtn) saveBtn.disabled = false;
            if (savePropBtn) savePropBtn.disabled = false;
          }
        };

        form?.addEventListener('submit', (e) => {
          e.preventDefault();
          submitCharacter(false);
        });
        savePropBtn?.addEventListener('click', () => submitCharacter(true));
      }
    );
  }

  function openLadderModal(existingLadder = null) {
    const isEdit = Boolean(existingLadder);
    const originalName = existingLadder ? existingLadder.name : '';
    let tiers = existingLadder
      ? existingLadder.tiers.map((t, i) => ({
          order: i + 1,
          zh: t.zh,
          en: t.en,
          strict: t.strict !== false,
        }))
      : [{ order: 1, zh: '', en: '', strict: true }];

    const html = `
      <form id="bb-ladder-form" class="bb-form-grid">
        <div class="bb-field">
          <label class="bb-label" for="bb-m-ladder-name">Ladder Name *</label>
          <input id="bb-m-ladder-name" class="bb-input bb-input-full" required placeholder="e.g. Cultivation Realms" value="${escapeHtml(
            existingLadder?.name || ''
          )}" />
        </div>
        <div class="bb-field">
          <div class="bb-label">
            <span>Ordered Tiers (Lowest &rarr; Highest)</span>
            <button type="button" class="bb-btn bb-btn-sm" id="bb-m-tier-add">+ Add Tier</button>
          </div>
          <div id="bb-m-tiers-list" style="display:flex;flex-direction:column;gap:6px;max-height:320px;overflow-y:auto;"></div>
        </div>
        <div class="bb-modal-actions">
          <button type="button" class="bb-btn" data-bb-modal-cancel>Cancel</button>
          <button type="submit" class="bb-btn bb-btn-primary" id="bb-m-ladder-save">
            ${isEdit ? 'Save Ladder' : 'Add Ladder'}
          </button>
        </div>
      </form>
    `;

    closeFallbackModal = openStudioModal(
      isEdit ? `Edit Ladder: ${existingLadder.name}` : 'Add Hierarchy Ladder',
      html,
      (anchor, close) => {
        const tiersBox = anchor.querySelector('#bb-m-tiers-list');

        const syncInputsToState = () => {
          if (!tiersBox) return;
          tiersBox.querySelectorAll('[data-bb-tier-idx]').forEach((row) => {
            const idx = Number(row.getAttribute('data-bb-tier-idx'));
            if (!tiers[idx]) return;
            tiers[idx].zh = safeStr(row.querySelector('[data-bb-tier-zh]')?.value);
            tiers[idx].en = safeStr(row.querySelector('[data-bb-tier-en]')?.value);
            const strictChk = row.querySelector('[data-bb-tier-strict]');
            if (strictChk) tiers[idx].strict = Boolean(strictChk.checked);
          });
        };

        const renderTiers = () => {
          if (!tiersBox) return;
          tiersBox.innerHTML = tiers.length
            ? tiers
                .map(
                  (t, idx) => `
                  <div class="bb-tier-editor-row" data-bb-tier-idx="${idx}">
                    <span class="bb-meta-line" style="text-align:center;font-weight:700;">#${idx + 1}</span>
                    <input class="bb-input" data-bb-tier-zh placeholder="Chinese (zh)" value="${escapeHtml(t.zh)}" />
                    <input class="bb-input" data-bb-tier-en placeholder="English (en)" value="${escapeHtml(t.en)}" />
                    <label class="bb-btn bb-btn-sm" style="gap:4px;cursor:pointer;" title="Strict QA lock (uncheck for Reference-only)">
                      <input type="checkbox" data-bb-tier-strict ${t.strict !== false ? 'checked' : ''} />
                      <span>Strict</span>
                    </label>
                    <div class="bb-controls">
                      <button type="button" class="bb-btn bb-btn-sm" data-bb-tier-up="${idx}" ${
                        idx === 0 ? 'disabled' : ''
                      } title="Move up">&uarr;</button>
                      <button type="button" class="bb-btn bb-btn-sm" data-bb-tier-down="${idx}" ${
                        idx === tiers.length - 1 ? 'disabled' : ''
                      } title="Move down">&darr;</button>
                      <button type="button" class="bb-btn bb-btn-sm bb-btn-danger" data-bb-tier-rm="${idx}" title="Remove">&times;</button>
                    </div>
                  </div>
                `
                )
                .join('')
            : '<div class="bb-meta-line">No tiers. Click "+ Add Tier" to create one.</div>';

          tiersBox.querySelectorAll('[data-bb-tier-up]').forEach((btn) => {
            btn.addEventListener('click', () => {
              syncInputsToState();
              const idx = Number(btn.getAttribute('data-bb-tier-up'));
              if (idx > 0) {
                [tiers[idx - 1], tiers[idx]] = [tiers[idx], tiers[idx - 1]];
                renderTiers();
              }
            });
          });
          tiersBox.querySelectorAll('[data-bb-tier-down]').forEach((btn) => {
            btn.addEventListener('click', () => {
              syncInputsToState();
              const idx = Number(btn.getAttribute('data-bb-tier-down'));
              if (idx < tiers.length - 1) {
                [tiers[idx + 1], tiers[idx]] = [tiers[idx], tiers[idx + 1]];
                renderTiers();
              }
            });
          });
          tiersBox.querySelectorAll('[data-bb-tier-rm]').forEach((btn) => {
            btn.addEventListener('click', () => {
              syncInputsToState();
              const idx = Number(btn.getAttribute('data-bb-tier-rm'));
              tiers.splice(idx, 1);
              renderTiers();
            });
          });
        };

        renderTiers();
        anchor.querySelector('#bb-m-tier-add')?.addEventListener('click', () => {
          syncInputsToState();
          tiers.push({ order: tiers.length + 1, zh: '', en: '', strict: true });
          renderTiers();
        });
        anchor.querySelector('[data-bb-modal-cancel]')?.addEventListener('click', close);

        const form = anchor.querySelector('#bb-ladder-form');
        const saveBtn = anchor.querySelector('#bb-m-ladder-save');
        form?.addEventListener('submit', async (e) => {
          e.preventDefault();
          syncInputsToState();
          const name = safeStr(anchor.querySelector('#bb-m-ladder-name')?.value).trim();
          if (!name) {
            showToast('Ladder name is required.', 'error');
            return;
          }
          const normalizedTiers = tiers
            .map((t) => ({ zh: t.zh.trim(), en: t.en.trim(), strict: t.strict !== false }))
            .filter((t) => t.zh || t.en)
            .map((t, i) => ({ order: i + 1, zh: t.zh, en: t.en, strict: t.strict }));

          if (normalizedTiers.some((t) => !t.zh || !t.en)) {
            showToast('Every tier must have both Chinese (zh) and English (en) values.', 'error');
            return;
          }

          const payload = { name, tiers: normalizedTiers };
          if (isEdit) payload.original_name = originalName;

          if (saveBtn) saveBtn.disabled = true;
          try {
            await apiPost(`/api/books/${encodeURIComponent(state.slug)}/bible/hierarchies`, payload);
            showToast(isEdit ? 'Hierarchy ladder updated.' : 'Hierarchy ladder added.', 'success');
            close();
            await loadBible(state.slug);
          } catch (err) {
            showToast(err?.message || 'Failed to save hierarchy ladder', 'error');
            if (saveBtn) saveBtn.disabled = false;
          }
        });
      }
    );
  }

  function openLoreModal(existingEntry = null) {
    const isEdit = Boolean(existingEntry);
    const originalZh = existingEntry ? existingEntry.zh : '';
    const originalEn = existingEntry ? existingEntry.en : '';
    const topics = getLoreTopics();
    const initialTopic = existingEntry?.topic || topics[0] || 'general';

    const html = `
      <form id="bb-lore-form" class="bb-form-grid">
        <div id="bb-m-lore-collision-warn" class="bb-modal-warn-banner" style="display:none;"></div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
          <div class="bb-field">
            <label class="bb-label" for="bb-m-lore-zh">Chinese Term (zh) *</label>
            <input id="bb-m-lore-zh" class="bb-input bb-input-full" required value="${escapeHtml(
              existingEntry?.zh || ''
            )}" />
          </div>
          <div class="bb-field">
            <label class="bb-label" for="bb-m-lore-en">English Translation (en) *</label>
            <input id="bb-m-lore-en" class="bb-input bb-input-full" required value="${escapeHtml(
              existingEntry?.en || ''
            )}" />
          </div>
        </div>
        <div class="bb-field">
          <label class="bb-label" for="bb-m-lore-topic">Topic</label>
          <input id="bb-m-lore-topic" class="bb-input bb-input-full" list="bb-m-lore-topic-list" value="${escapeHtml(
            initialTopic
          )}" placeholder="Select or enter topic..." />
          <datalist id="bb-m-lore-topic-list">
            ${topics.map((t) => `<option value="${escapeHtml(t)}"></option>`).join('')}
          </datalist>
        </div>
        <div class="bb-field">
          <label class="bb-label" for="bb-m-lore-note">Usage Note</label>
          <textarea id="bb-m-lore-note" class="bb-textarea" rows="3">${escapeHtml(
            existingEntry?.usage_note || ''
          )}</textarea>
        </div>
        <div class="bb-field">
          <label class="bb-btn bb-btn-sm" style="gap:8px;justify-content:flex-start;width:fit-content;cursor:pointer;" for="bb-m-lore-strict">
            <input type="checkbox" id="bb-m-lore-strict" ${existingEntry?.strict !== false ? 'checked' : ''} />
            <span>Strict QA Lock</span>
            <span class="bb-meta-line">(uncheck for Reference-only)</span>
          </label>
        </div>
        <div class="bb-modal-actions">
          <button type="button" class="bb-btn" data-bb-modal-cancel>Cancel</button>
          ${isEdit ? '<button type="button" class="bb-btn" id="bb-m-lore-save-prop">Save &amp; Propagate Rename</button>' : ''}
          <button type="submit" class="bb-btn bb-btn-primary" id="bb-m-lore-save">
            ${isEdit ? 'Save Lore Term' : 'Add Lore Term'}
          </button>
        </div>
      </form>
    `;

    closeFallbackModal = openStudioModal(
      isEdit ? `Edit Lore Term: ${existingEntry.zh}` : 'Add Lore Term',
      html,
      (anchor, close) => {
        const zhInput = anchor.querySelector('#bb-m-lore-zh');
        const enInput = anchor.querySelector('#bb-m-lore-en');
        const warnBanner = anchor.querySelector('#bb-m-lore-collision-warn');

        const checkLiveWarnings = () => {
          if (!warnBanner) return;
          const curZh = safeStr(zhInput?.value).trim();
          const curEn = safeStr(enInput?.value).trim();
          const msgs = [];
          if (curZh && curZh.length <= 1) {
            msgs.push('1-character Chinese keys risk false-matching common prose.');
          }
          if (curEn && state.qa?.termByEn) {
            const set = state.qa.termByEn.get(curEn.toLowerCase());
            if (set) {
              const others = Array.from(set).filter((z) => z !== curZh && z !== originalZh);
              if (others.length > 0) {
                msgs.push(`English term collides with: ${others.join(', ')}`);
              }
            }
          }
          if (msgs.length > 0) {
            warnBanner.textContent = msgs.join(' ');
            warnBanner.style.display = 'block';
          } else {
            warnBanner.style.display = 'none';
          }
        };

        checkLiveWarnings();
        zhInput?.addEventListener('input', checkLiveWarnings);
        enInput?.addEventListener('input', checkLiveWarnings);

        anchor.querySelector('[data-bb-modal-cancel]')?.addEventListener('click', close);
        const form = anchor.querySelector('#bb-lore-form');
        const saveBtn = anchor.querySelector('#bb-m-lore-save');
        const savePropBtn = anchor.querySelector('#bb-m-lore-save-prop');

        const submitLore = async (openPropagateAfter = false) => {
          const zh = safeStr(zhInput?.value).trim();
          const en = safeStr(enInput?.value).trim();
          const topic = safeStr(anchor.querySelector('#bb-m-lore-topic')?.value).trim() || 'general';
          const usage_note = safeStr(anchor.querySelector('#bb-m-lore-note')?.value).trim();
          const strict = Boolean(anchor.querySelector('#bb-m-lore-strict')?.checked);
          if (!zh || !en) {
            showToast('Both Chinese (zh) and English (en) terms are required.', 'error');
            return;
          }
          const payload = { zh, en, topic, usage_note, strict };
          if (isEdit) payload.original_zh = originalZh;

          if (saveBtn) saveBtn.disabled = true;
          if (savePropBtn) savePropBtn.disabled = true;
          try {
            await apiPost(`/api/books/${encodeURIComponent(state.slug)}/bible/lore`, payload);
            if (isEdit && originalEn && en !== originalEn) {
              state.lastRenames.set(zh, { oldEn: originalEn, newEn: en });
              state.lastRename = { oldEn: originalEn, newEn: en };
            }
            showToast(isEdit ? 'Lore term updated.' : 'Lore term added.', 'success');
            close();
            await loadBible(state.slug);
            if (openPropagateAfter) {
              openPropagateRenameModal(originalEn, en === originalEn ? '' : en);
            }
          } catch (err) {
            showToast(err?.message || 'Failed to save lore term', 'error');
            if (saveBtn) saveBtn.disabled = false;
            if (savePropBtn) savePropBtn.disabled = false;
          }
        };

        form?.addEventListener('submit', (e) => {
          e.preventDefault();
          submitLore(false);
        });
        savePropBtn?.addEventListener('click', () => submitLore(true));
      }
    );
  }

  function bindEvents() {
    // Header
    container.querySelector('#bb-reload-btn')?.addEventListener('click', () => {
      loadBible(state.slug);
    });

    container.querySelector('#bb-packs-btn')?.addEventListener('click', () => {
      if (!state.slug) return;
      openStarterPacksModal();
    });

    container.querySelector('#bb-export-glossary-btn')?.addEventListener('click', () => {
      if (!state.slug || !state.exists) return;
      openExportGlossaryModal();
    });

    container.querySelector('#bb-import-glossary-btn')?.addEventListener('click', () => {
      if (!state.slug) return;
      openImportGlossaryModal();
    });

    container.querySelector('#bb-retry-btn')?.addEventListener('click', () => {
      loadBible(state.slug);
    });

    container.querySelectorAll('[data-bb-jump-lore-warn]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.activeTab = 'lore';
        state.loreOnlyWarnings = true;
        state.lorePage = 1;
        paint();
      });
    });

    // Sub-tabs
    container.querySelectorAll('[data-bb-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextTab = btn.getAttribute('data-bb-tab');
        if (nextTab && nextTab !== state.activeTab) {
          state.activeTab = nextTab;
          paint();
          if (nextTab === 'graph' && !state.graphLoaded) {
            loadGraphData();
          } else if (nextTab === 'pronunciation' && (!state.pronLoaded || !state.seriesLoaded)) {
            loadPronunciationAndSeries();
          }
        }
      });
    });

    // Tab 1: World Profile
    if (state.activeTab === 'world' && state.wpDraft) {
      const syncWpField = (id, key) => {
        container.querySelector(id)?.addEventListener('input', (e) => {
          state.wpDraft[key] = e.target.value;
          state.wpDirty = true;
          const hintEl = container.querySelector('#bb-wp-dirty-hint');
          if (hintEl) hintEl.style.display = 'inline';
        });
      };
      syncWpField('#bb-wp-genre', 'genre');
      syncWpField('#bb-wp-tone', 'tone');
      syncWpField('#bb-wp-naming', 'naming_rules');

      container.querySelectorAll('[data-bb-remove-topic]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const idx = Number(btn.getAttribute('data-bb-remove-topic'));
          state.wpDraft.discovered_topics.splice(idx, 1);
          state.wpDirty = true;
          paint();
        });
      });

      const addTopic = () => {
        const input = container.querySelector('#bb-wp-new-topic');
        const val = safeStr(input?.value).trim();
        if (!val) return;
        const exists = state.wpDraft.discovered_topics.some(
          (t) => t.toLowerCase() === val.toLowerCase()
        );
        if (exists) {
          showToast('Topic already exists.', 'info');
          return;
        }
        state.wpDraft.discovered_topics.push(val);
        state.wpDirty = true;
        paint();
      };

      container.querySelector('#bb-wp-add-topic-btn')?.addEventListener('click', addTopic);
      container.querySelector('#bb-wp-new-topic')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          addTopic();
        }
      });

      container.querySelector('#bb-wp-save-btn')?.addEventListener('click', saveWorldProfile);
    }

    // Tab 2: Characters
    if (state.activeTab === 'characters') {
      const bindCharListEvents = () => {
        const listRoot = container.querySelector('#bb-char-list-wrap');
        if (!listRoot) return;
        listRoot.querySelectorAll('[data-bb-prop-char]').forEach((btn) => {
          btn.addEventListener('click', () => {
            const idx = Number(btn.getAttribute('data-bb-prop-char'));
            const char = state.bible.characters[idx];
            if (!char) return;
            const recent = state.lastRenames.get(char.zh);
            if (recent) {
              openPropagateRenameModal(recent.oldEn, recent.newEn);
            } else {
              openPropagateRenameModal(char.en, '');
            }
          });
        });
        listRoot.querySelectorAll('[data-bb-edit-char]').forEach((btn) => {
          btn.addEventListener('click', () => {
            const idx = Number(btn.getAttribute('data-bb-edit-char'));
            const char = state.bible.characters[idx];
            if (char) openCharacterModal(char);
          });
        });
        listRoot.querySelectorAll('[data-bb-del-char]').forEach((btn) => {
          btn.addEventListener('click', () => {
            const idx = Number(btn.getAttribute('data-bb-del-char'));
            const char = state.bible.characters[idx];
            if (!char) return;
            openConfirmModal(
              'Delete Character',
              `Delete character "${char.zh}" (${char.en}) from the Story Bible?`,
              'Delete',
              async () => {
                await apiDelete(
                  `/api/books/${encodeURIComponent(state.slug)}/bible/characters/${encodeURIComponent(char.zh)}`
                );
                showToast(`Deleted character ${char.zh}.`, 'success');
                await loadBible(state.slug);
              }
            );
          });
        });
        listRoot.querySelectorAll('[data-bb-char-page]').forEach((btn) => {
          btn.addEventListener('click', () => {
            state.charPage = Math.max(1, Number(btn.getAttribute('data-bb-char-page')));
            updateCharList();
          });
        });
      };

      const updateCharList = () => {
        const listRoot = container.querySelector('#bb-char-list-wrap');
        const countEl = container.querySelector('#bb-char-count');
        if (!listRoot) return;
        const { html, count } = renderCharactersListHtml();
        listRoot.innerHTML = html;
        if (countEl) countEl.textContent = `${formatNumber(count)} shown`;
        bindCharListEvents();
      };

      container.querySelector('#bb-char-search')?.addEventListener('input', (e) => {
        state.charSearch = e.target.value;
        state.charPage = 1;
        updateCharList();
      });
      container.querySelector('#bb-char-gender')?.addEventListener('change', (e) => {
        state.charGender = e.target.value;
        state.charPage = 1;
        updateCharList();
      });
      container.querySelector('#bb-add-char-btn')?.addEventListener('click', () => {
        openCharacterModal(null);
      });
      container.querySelector('#bb-char-prop-btn')?.addEventListener('click', () => {
        const last = state.lastRename;
        openPropagateRenameModal(last?.oldEn || '', last?.newEn || '');
      });
      bindCharListEvents();
    }

    // Tab 3: Hierarchies
    if (state.activeTab === 'hierarchies') {
      const bindHierarchyListEvents = () => {
        const listRoot = container.querySelector('#bb-hierarchies-list-wrap');
        if (!listRoot) return;
        listRoot.querySelectorAll('[data-bb-toggle-ladder]').forEach((head) => {
          head.addEventListener('click', (e) => {
            if (e.target.closest('button')) return;
            const idx = Number(head.getAttribute('data-bb-toggle-ladder'));
            const ladder = state.bible.hierarchies[idx];
            if (!ladder) return;
            if (state.collapsedLadders.has(ladder.name)) {
              state.collapsedLadders.delete(ladder.name);
            } else {
              state.collapsedLadders.add(ladder.name);
            }
            updateHierarchyList();
          });
        });
        listRoot.querySelectorAll('[data-bb-edit-ladder]').forEach((btn) => {
          btn.addEventListener('click', (e) => {
            e.stopPropagation();
            const idx = Number(btn.getAttribute('data-bb-edit-ladder'));
            const ladder = state.bible.hierarchies[idx];
            if (ladder) openLadderModal(ladder);
          });
        });
        listRoot.querySelectorAll('[data-bb-del-ladder]').forEach((btn) => {
          btn.addEventListener('click', (e) => {
            e.stopPropagation();
            const idx = Number(btn.getAttribute('data-bb-del-ladder'));
            const ladder = state.bible.hierarchies[idx];
            if (!ladder) return;
            openConfirmModal(
              'Delete Hierarchy Ladder',
              `Delete hierarchy ladder "${ladder.name}" (${ladder.tiers.length} tiers)?`,
              'Delete',
              async () => {
                await apiDelete(
                  `/api/books/${encodeURIComponent(state.slug)}/bible/hierarchies/${encodeURIComponent(
                    ladder.name
                  )}`
                );
                showToast(`Deleted ladder "${ladder.name}".`, 'success');
                await loadBible(state.slug);
              }
            );
          });
        });
      };

      const updateHierarchyList = () => {
        const listRoot = container.querySelector('#bb-hierarchies-list-wrap');
        const countEl = container.querySelector('#bb-hierarchy-count');
        if (!listRoot) return;
        const { html, count } = renderHierarchiesListHtml();
        listRoot.innerHTML = html;
        if (countEl) countEl.textContent = `${formatNumber(count)} hierarchy ladders`;
        bindHierarchyListEvents();
      };

      container.querySelector('#bb-hierarchy-search')?.addEventListener('input', (e) => {
        state.hierarchySearch = e.target.value;
        updateHierarchyList();
      });
      container.querySelector('#bb-add-ladder-btn')?.addEventListener('click', () => {
        openLadderModal(null);
      });
      bindHierarchyListEvents();
    }

    // Tab 4: Lore Glossary
    if (state.activeTab === 'lore') {
      const bindLoreListEvents = () => {
        const listRoot = container.querySelector('#bb-lore-list-wrap');
        if (!listRoot) return;
        listRoot.querySelectorAll('[data-bb-prop-lore]').forEach((btn) => {
          btn.addEventListener('click', () => {
            const idx = Number(btn.getAttribute('data-bb-prop-lore'));
            const entry = state.bible.lore_entries[idx];
            if (!entry) return;
            const recent = state.lastRenames.get(entry.zh);
            if (recent) {
              openPropagateRenameModal(recent.oldEn, recent.newEn);
            } else {
              openPropagateRenameModal(entry.en, '');
            }
          });
        });
        listRoot.querySelectorAll('[data-bb-edit-lore]').forEach((btn) => {
          btn.addEventListener('click', () => {
            const idx = Number(btn.getAttribute('data-bb-edit-lore'));
            const entry = state.bible.lore_entries[idx];
            if (entry) openLoreModal(entry);
          });
        });
        listRoot.querySelectorAll('[data-bb-del-lore]').forEach((btn) => {
          btn.addEventListener('click', () => {
            const idx = Number(btn.getAttribute('data-bb-del-lore'));
            const entry = state.bible.lore_entries[idx];
            if (!entry) return;
            openConfirmModal(
              'Delete Lore Term',
              `Delete lore term "${entry.zh}" (${entry.en})?`,
              'Delete',
              async () => {
                await apiDelete(
                  `/api/books/${encodeURIComponent(state.slug)}/bible/lore/${encodeURIComponent(entry.zh)}`
                );
                showToast(`Deleted lore term ${entry.zh}.`, 'success');
                await loadBible(state.slug);
              }
            );
          });
        });
        listRoot.querySelectorAll('[data-bb-lore-page]').forEach((btn) => {
          btn.addEventListener('click', () => {
            state.lorePage = Math.max(1, Number(btn.getAttribute('data-bb-lore-page')));
            updateLoreList();
          });
        });
      };

      const updateLoreList = () => {
        const listRoot = container.querySelector('#bb-lore-list-wrap');
        const countEl = container.querySelector('#bb-lore-count');
        if (!listRoot) return;
        const { html, count } = renderLoreListHtml();
        listRoot.innerHTML = html;
        if (countEl) countEl.textContent = `${formatNumber(count)} shown`;
        bindLoreListEvents();
      };

      container.querySelector('#bb-lore-search')?.addEventListener('input', (e) => {
        state.loreSearch = e.target.value;
        state.lorePage = 1;
        updateLoreList();
      });
      container.querySelector('#bb-lore-topic')?.addEventListener('change', (e) => {
        state.loreTopic = e.target.value;
        state.lorePage = 1;
        updateLoreList();
      });
      container.querySelector('#bb-lore-warn-toggle')?.addEventListener('change', (e) => {
        state.loreOnlyWarnings = Boolean(e.target.checked);
        state.lorePage = 1;
        updateLoreList();
      });
      container.querySelector('#bb-add-lore-btn')?.addEventListener('click', () => {
        openLoreModal(null);
      });
      container.querySelector('#bb-lore-prop-btn')?.addEventListener('click', () => {
        const last = state.lastRename;
        openPropagateRenameModal(last?.oldEn || '', last?.newEn || '');
      });
      bindLoreListEvents();
    }

    // Tab 5: Chapter Recaps
    if (state.activeTab === 'recaps') {
      const bindRecapListEvents = () => {
        const listRoot = container.querySelector('#bb-recaps-list-wrap');
        if (!listRoot) return;
        listRoot.querySelectorAll('[data-bb-recap-input]').forEach((ta) => {
          ta.addEventListener('input', () => {
            const idx = Number(ta.getAttribute('data-bb-recap-input'));
            const orig = state.bible.chapter_recaps.find((r) => r.index === idx);
            if (!orig) return;
            if (ta.value === orig.recap) {
              state.recapDrafts.delete(idx);
            } else {
              state.recapDrafts.set(idx, ta.value);
            }
            const row = ta.closest('[data-bb-recap-row]');
            const saveBtn = row?.querySelector('[data-bb-recap-save]');
            const dirty = ta.value !== orig.recap;
            row?.classList.toggle('bb-dirty', dirty);
            saveBtn?.classList.toggle('bb-btn-primary', dirty);
          });
        });
        listRoot.querySelectorAll('[data-bb-recap-save]').forEach((btn) => {
          btn.addEventListener('click', async () => {
            const idx = Number(btn.getAttribute('data-bb-recap-save'));
            const orig = state.bible.chapter_recaps.find((r) => r.index === idx);
            if (!orig) return;
            const ta = listRoot.querySelector(`[data-bb-recap-input="${idx}"]`);
            const newRecap = safeStr(ta ? ta.value : state.recapDrafts.get(idx) ?? orig.recap);

            state.recapSaving.add(idx);
            btn.disabled = true;
            btn.textContent = 'Saving...';
            try {
              await apiPut(
                `/api/books/${encodeURIComponent(state.slug)}/bible/recaps/${encodeURIComponent(idx)}`,
                { index: idx, recap: newRecap }
              );
              orig.recap = newRecap;
              state.recapDrafts.delete(idx);
              if (state.health && typeof state.health.covered_recaps === 'number') {
                delete state.health.covered_recaps;
              }
              refreshClientQA();
              showToast(`Saved recap for Chapter ${idx}.`, 'success');
            } catch (err) {
              showToast(err?.message || `Failed to save Chapter ${idx} recap`, 'error');
            } finally {
              state.recapSaving.delete(idx);
              if (!isDestroyed) paint();
            }
          });
        });
        listRoot.querySelectorAll('[data-bb-recap-page]').forEach((btn) => {
          btn.addEventListener('click', () => {
            state.recapPage = Math.max(1, Number(btn.getAttribute('data-bb-recap-page')));
            updateRecapList();
          });
        });
      };

      const updateRecapList = () => {
        const listRoot = container.querySelector('#bb-recaps-list-wrap');
        const countEl = container.querySelector('#bb-recap-count');
        if (!listRoot) return;
        const { html, count } = renderRecapsListHtml();
        listRoot.innerHTML = html;
        if (countEl) countEl.textContent = `${formatNumber(count)} matching`;
        bindRecapListEvents();
      };

      container.querySelector('#bb-recap-search')?.addEventListener('input', (e) => {
        state.recapSearch = e.target.value;
        state.recapPage = 1;
        updateRecapList();
      });
      container.querySelector('#bb-recap-missing-toggle')?.addEventListener('change', (e) => {
        state.recapMissingOnly = Boolean(e.target.checked);
        state.recapPage = 1;
        updateRecapList();
      });
      bindRecapListEvents();
    }

    // Tab 6: Relationship Graph & Timeline
    if (state.activeTab === 'graph') {
      container.querySelector('#bb-add-rel-btn')?.addEventListener('click', () => {
        const selNode = (state.graphData?.nodes || []).find((n) => n.id === state.selectedGraphNodeId);
        openRelationshipModal(selNode?.label || '');
      });
      container.querySelector('#bb-graph-refresh-btn')?.addEventListener('click', () => {
        loadGraphData(true);
      });
      container.querySelector('#bb-graph-clear-sel')?.addEventListener('click', () => {
        state.selectedGraphNodeId = '';
        paint();
      });
      container.querySelectorAll('[data-bb-graph-node]').forEach((nodeEl) => {
        const selectNode = () => {
          const id = nodeEl.getAttribute('data-bb-graph-node') || '';
          state.selectedGraphNodeId = state.selectedGraphNodeId === id ? '' : id;
          paint();
        };
        nodeEl.addEventListener('click', selectNode);
        nodeEl.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            selectNode();
          }
        });
      });
      container.querySelector('#bb-timeline-search')?.addEventListener('input', (e) => {
        state.timelineSearch = e.target.value;
        updateTimelineList();
      });
    }

    // Tab 7: Pronunciation Lexicon & Series Universe
    if (state.activeTab === 'pronunciation') {
      container.querySelectorAll('[data-pron-field]').forEach((el) => {
        const eventName = el.type === 'checkbox' ? 'change' : 'input';
        el.addEventListener(eventName, (e) => {
          const idx = Number(el.getAttribute('data-pron-idx'));
          const field = el.getAttribute('data-pron-field');
          if (!state.pronEntries[idx] || !field) return;
          state.pronEntries[idx][field] = el.type === 'checkbox' ? Boolean(e.target.checked) : e.target.value;
          state.pronDirty = true;
        });
      });

      container.querySelectorAll('[data-pron-del]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const idx = Number(btn.getAttribute('data-pron-del'));
          if (Number.isFinite(idx)) {
            state.pronEntries.splice(idx, 1);
            state.pronDirty = true;
            paint();
          }
        });
      });

      container.querySelector('#bb-pron-add-btn')?.addEventListener('click', () => {
        state.pronEntries.push({
          term: '',
          phonetic: '',
          ipa: '',
          source: '',
          notes: '',
          enabled: true,
        });
        state.pronDirty = true;
        paint();
      });

      container.querySelector('#bb-pron-seed-btn')?.addEventListener('click', async () => {
        if (!state.slug || state.pronSeeding) return;
        state.pronSeeding = true;
        paint();
        try {
          const res = await apiPost(`/api/books/${encodeURIComponent(state.slug)}/pronunciation/seed`);
          if (isDestroyed) return;
          const entries = Array.isArray(res?.entries) ? res.entries : [];
          state.pronEntries = entries.map((e) => ({
            term: safeStr(e?.term).trim(),
            phonetic: safeStr(e?.phonetic).trim(),
            ipa: safeStr(e?.ipa).trim(),
            source: safeStr(e?.source).trim(),
            notes: safeStr(e?.notes).trim(),
            enabled: e?.enabled !== false,
          }));
          state.pronLoaded = true;
          state.pronDirty = false;
          showToast(`Auto-seeded ${state.pronEntries.length} pronunciation entry(ies) from Story Bible.`, 'success');
        } catch (err) {
          showToast(err?.message || 'Auto-seed failed.', 'error');
        } finally {
          if (!isDestroyed) {
            state.pronSeeding = false;
            paint();
          }
        }
      });

      container.querySelector('#bb-pron-save-btn')?.addEventListener('click', async () => {
        if (!state.slug || state.pronSaving) return;
        const cleaned = state.pronEntries
          .map((e) => ({
            term: safeStr(e.term).trim(),
            phonetic: safeStr(e.phonetic).trim(),
            ipa: safeStr(e.ipa).trim(),
            source: safeStr(e.source).trim(),
            notes: safeStr(e.notes).trim(),
            enabled: e.enabled !== false,
          }))
          .filter((e) => e.term);
        state.pronSaving = true;
        paint();
        try {
          const res = await apiPut(`/api/books/${encodeURIComponent(state.slug)}/pronunciation`, {
            entries: cleaned,
          });
          if (isDestroyed) return;
          if (Array.isArray(res?.entries)) {
            state.pronEntries = res.entries;
          } else {
            state.pronEntries = cleaned;
          }
          state.pronDirty = false;
          showToast(`Saved ${state.pronEntries.length} pronunciation rule(s).`, 'success');
        } catch (err) {
          showToast(err?.message || 'Failed to save pronunciation lexicon.', 'error');
        } finally {
          if (!isDestroyed) {
            state.pronSaving = false;
            paint();
          }
        }
      });

      container.querySelector('#bb-series-name')?.addEventListener('input', (e) => {
        state.newSeriesName = e.target.value;
      });
      container.querySelector('#bb-series-desc')?.addEventListener('input', (e) => {
        state.newSeriesDesc = e.target.value;
      });
      container.querySelector('#bb-series-include-book')?.addEventListener('change', (e) => {
        state.newSeriesIncludeBook = Boolean(e.target.checked);
      });

      container.querySelector('#bb-series-create-form')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const name = safeStr(state.newSeriesName).trim();
        if (!name || state.seriesBusy) {
          showToast('Enter a Series name first.', 'warning');
          return;
        }
        state.seriesBusy = true;
        paint();
        try {
          const payload = {
            name,
            description: safeStr(state.newSeriesDesc).trim(),
            books: state.newSeriesIncludeBook && state.slug ? [state.slug] : [],
          };
          await apiPost('/api/series', payload);
          state.newSeriesName = '';
          state.newSeriesDesc = '';
          showToast(`Created series "${name}".`, 'success');
          state.seriesLoaded = false;
          await loadPronunciationAndSeries(true);
        } catch (err) {
          showToast(err?.message || 'Failed to create series.', 'error');
        } finally {
          if (!isDestroyed) {
            state.seriesBusy = false;
            paint();
          }
        }
      });

      container.querySelectorAll('[data-series-sync]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const seriesId = btn.getAttribute('data-series-sync');
          if (!seriesId || !state.slug || state.seriesBusy) return;
          state.seriesBusy = true;
          paint();
          try {
            await apiPost(`/api/series/${encodeURIComponent(seriesId)}/sync/${encodeURIComponent(state.slug)}`);
            showToast(`Synced "${state.slug}" Story Bible into series "${seriesId}".`, 'success');
            await loadPronunciationAndSeries(true);
          } catch (err) {
            showToast(err?.message || 'Series sync failed.', 'error');
          } finally {
            if (!isDestroyed) {
              state.seriesBusy = false;
              paint();
            }
          }
        });
      });

      container.querySelectorAll('[data-series-apply]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const seriesId = btn.getAttribute('data-series-apply');
          if (!seriesId || !state.slug || state.seriesBusy) return;
          state.seriesBusy = true;
          paint();
          try {
            await apiPost(`/api/series/${encodeURIComponent(seriesId)}/apply/${encodeURIComponent(state.slug)}`, {
              overwrite: false,
            });
            showToast(`Applied series "${seriesId}" terms to "${state.slug}".`, 'success');
            await loadBible(state.slug);
          } catch (err) {
            showToast(err?.message || 'Failed to apply series terms.', 'error');
          } finally {
            if (!isDestroyed) {
              state.seriesBusy = false;
              paint();
            }
          }
        });
      });

      container.querySelectorAll('[data-series-del]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const seriesId = btn.getAttribute('data-series-del');
          const seriesName = btn.getAttribute('data-series-name') || seriesId;
          if (!seriesId) return;
          openConfirmModal(
            'Delete Series Universe',
            `Delete series "${seriesName}" (${seriesId})? Individual books and their Story Bibles will NOT be affected.`,
            'Delete',
            async () => {
              await apiDelete(`/api/series/${encodeURIComponent(seriesId)}`);
              showToast(`Deleted series "${seriesName}".`, 'success');
              await loadPronunciationAndSeries(true);
            }
          );
        });
      });
    }
  }

  async function openStarterPacksModal() {
    let packs = [];
    try {
      const res = await apiGet('/api/glossary-packs');
      packs = Array.isArray(res?.packs) ? res.packs : [];
    } catch (err) {
      showToast(err?.message || 'Failed to load starter packs.', 'error');
      return;
    }

    const listHtml = packs.length
      ? packs
          .map(
            (p) => `
          <div style="border:1px solid var(--border-subtle, #2a2f3b);border-radius:8px;padding:10px 12px;display:flex;justify-content:space-between;align-items:center;gap:12px;">
            <div>
              <div style="font-weight:600;font-size:0.9rem;">
                ${escapeHtml(p.name)}
                <span style="margin-left:6px;font-size:0.74rem;padding:2px 6px;border-radius:999px;background:rgba(99,102,241,0.16);color:#a5b4fc;text-transform:uppercase;">${escapeHtml(p.lang || '')}</span>
              </div>
              <div style="font-size:0.8rem;color:var(--text-muted,#9aa4b5);margin-top:2px;">${escapeHtml(p.description || '')}</div>
              <div style="font-size:0.76rem;color:var(--text-muted,#9aa4b5);margin-top:4px;">
                ${escapeHtml(formatNumber(p.hierarchy_count || 0))} ladder(s) (${escapeHtml(formatNumber(p.tier_count || 0))} tiers) &middot; ${escapeHtml(formatNumber(p.lore_count || 0))} lore terms
              </div>
            </div>
            <button type="button" class="bb-btn bb-btn-primary bb-btn-sm" data-bb-apply-pack="${escapeHtml(p.id)}">Apply Pack</button>
          </div>
        `
          )
          .join('')
      : '<p style="color:var(--text-muted,#9aa4b5);">No starter packs available.</p>';

    closeFallbackModal = openStudioModal(
      'Legal Genre Starter Packs',
      `
      <div style="display:flex;flex-direction:column;gap:12px;">
        <p style="margin:0;font-size:0.84rem;color:var(--text-muted,#9aa4b5);">
          Pre-seed your Story Bible with curated genre terminology (no copyrighted novel text, bios, or recaps).
        </p>
        <div style="display:flex;flex-wrap:wrap;gap:14px;font-size:0.84rem;">
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer;">
            <input type="checkbox" id="bb-pack-filter-chapters" checked />
            <span>Only include terms found in chapters</span>
          </label>
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer;">
            <input type="checkbox" id="bb-pack-overwrite" />
            <span>Overwrite existing entries</span>
          </label>
        </div>
        <div style="display:flex;flex-direction:column;gap:8px;max-height:360px;overflow:auto;">
          ${listHtml}
        </div>
      </div>
      `,
      (anchor, close) => {
        anchor.querySelectorAll('[data-bb-apply-pack]').forEach((btn) => {
          btn.addEventListener('click', async () => {
            const packId = btn.getAttribute('data-bb-apply-pack');
            const filterToChapters = Boolean(
              anchor.querySelector('#bb-pack-filter-chapters')?.checked
            );
            const overwrite = Boolean(
              anchor.querySelector('#bb-pack-overwrite')?.checked
            );
            btn.disabled = true;
            try {
              const res = await apiPost(
                `/api/books/${encodeURIComponent(state.slug)}/bible/apply-pack`,
                {
                  pack_id: packId,
                  filter_to_chapters: filterToChapters,
                  overwrite,
                }
              );
              const stats = res?.stats || {};
              const added =
                Number(stats.added_tiers || 0) +
                Number(stats.added_lore || 0) +
                Number(stats.added_characters || 0);
              showToast(
                `Applied starter pack "${packId}" (+${added} terms, skipped ${Number(
                  stats.skipped_existing || 0
                )} existing).`,
                'success'
              );
              close();
              await loadBible(state.slug);
            } catch (err) {
              btn.disabled = false;
              showToast(err?.message || 'Failed to apply starter pack.', 'error');
            }
          });
        });
      },
      'lg'
    );
  }

  function openExportGlossaryModal() {
    const slugEnc = encodeURIComponent(state.slug);
    closeFallbackModal = openStudioModal(
      'Export Safe Glossary',
      `
      <div style="display:flex;flex-direction:column;gap:12px;">
        <p style="margin:0;font-size:0.85rem;color:var(--text-muted,#9aa4b5);">
          Exports pure source &rarr; target terminology only. Chapter recaps, character bios, address notes, and prose notes are automatically stripped for safe portability.
        </p>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <a class="bb-btn bb-btn-primary" href="/api/books/${slugEnc}/bible/export-glossary?format=json" download>
            Download Safe JSON
          </a>
          <a class="bb-btn" href="/api/books/${slugEnc}/bible/export-glossary?format=csv" download>
            Download Safe CSV
          </a>
        </div>
      </div>
      `,
      null,
      'md'
    );
  }

  function openImportGlossaryModal() {
    closeFallbackModal = openStudioModal(
      'Import Safe Glossary',
      `
      <div style="display:flex;flex-direction:column;gap:12px;">
        <p style="margin:0;font-size:0.84rem;color:var(--text-muted,#9aa4b5);">
          Upload or paste a <code>lorelock.safe_glossary.v1</code> JSON or CSV file. Existing locked entries are preserved unless overwrite is checked.
        </p>
        <input type="file" id="bb-import-glossary-file" accept=".json,.csv,text/csv,application/json" class="bb-input" />
        <textarea id="bb-import-glossary-text" class="bb-textarea" rows="8" placeholder="Paste safe glossary JSON or CSV here..."></textarea>
        <label style="display:flex;align-items:center;gap:6px;font-size:0.84rem;cursor:pointer;">
          <input type="checkbox" id="bb-import-glossary-overwrite" />
          <span>Overwrite existing entries</span>
        </label>
        <div style="display:flex;justify-content:flex-end;gap:8px;">
          <button type="button" class="bb-btn" id="bb-import-glossary-cancel">Cancel</button>
          <button type="button" class="bb-btn bb-btn-primary" id="bb-import-glossary-submit">Import Glossary</button>
        </div>
      </div>
      `,
      (anchor, close) => {
        const fileInput = anchor.querySelector('#bb-import-glossary-file');
        const textArea = anchor.querySelector('#bb-import-glossary-text');
        const overwriteBox = anchor.querySelector('#bb-import-glossary-overwrite');
        const submitBtn = anchor.querySelector('#bb-import-glossary-submit');

        fileInput?.addEventListener('change', async (e) => {
          const file = e.target.files?.[0];
          if (!file || !textArea) return;
          textArea.value = await file.text();
        });

        anchor.querySelector('#bb-import-glossary-cancel')?.addEventListener('click', close);

        submitBtn?.addEventListener('click', async () => {
          const raw = String(textArea?.value || '').trim();
          if (!raw) {
            showToast('Provide safe glossary JSON or CSV content first.', 'error');
            return;
          }
          const overwrite = Boolean(overwriteBox?.checked);
          let body;
          if (raw.startsWith('{')) {
            try {
              body = { glossary: JSON.parse(raw), overwrite };
            } catch {
              showToast('Invalid JSON syntax.', 'error');
              return;
            }
          } else {
            body = { csv: raw, overwrite };
          }
          submitBtn.disabled = true;
          try {
            const res = await apiPost(
              `/api/books/${encodeURIComponent(state.slug)}/bible/import-glossary`,
              body
            );
            const stats = res?.stats || {};
            const added =
              Number(stats.added_characters || 0) +
              Number(stats.added_tiers || 0) +
              Number(stats.added_lore || 0);
            showToast(
              `Imported glossary (+${added} added, ${Number(
                stats.skipped_collisions || 0
              )} collision(s) skipped).`,
              'success'
            );
            close();
            await loadBible(state.slug);
          } catch (err) {
            submitBtn.disabled = false;
            showToast(err?.message || 'Failed to import glossary.', 'error');
          }
        });
      },
      'lg'
    );
  }

  async function saveWorldProfile() {
    if (!state.slug || !state.wpDraft || state.wpSaving) return;
    state.wpSaving = true;
    paint();
    try {
      const payload = {
        genre: state.wpDraft.genre.trim(),
        tone: state.wpDraft.tone.trim(),
        naming_rules: state.wpDraft.naming_rules.trim(),
        discovered_topics: state.wpDraft.discovered_topics,
      };
      await apiPut(`/api/books/${encodeURIComponent(state.slug)}/bible/world-profile`, payload);
      state.bible.world_profile = { ...payload, discovered_topics: [...payload.discovered_topics] };
      state.wpDirty = false;
      showToast('World profile saved.', 'success');
    } catch (err) {
      showToast(err?.message || 'Failed to save world profile', 'error');
    } finally {
      if (!isDestroyed) {
        state.wpSaving = false;
        paint();
      }
    }
  }

  const onBibleKeyDown = (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      if (state.activeTab === 'world' && state.wpDraft) {
        e.preventDefault();
        saveWorldProfile();
      }
    }
  };
  const onBibleBeforeUnload = (e) => {
    const hasRecapDrafts = state.recapDrafts instanceof Map && state.recapDrafts.size > 0;
    if (state.wpDirty || state.pronDirty || hasRecapDrafts) {
      e.preventDefault();
      e.returnValue = '';
    }
  };
  window.addEventListener('keydown', onBibleKeyDown);
  window.addEventListener('beforeunload', onBibleBeforeUnload);

  paint();
  try {
    await fetchBooks();
    if (!isDestroyed) {
      await loadBible(state.slug);
    }
  } catch (err) {
    if (!isDestroyed) {
      state.loading = false;
      state.error = err?.message || 'Failed to load books';
      paint();
    }
  }

  return () => {
    isDestroyed = true;
    window.removeEventListener('keydown', onBibleKeyDown);
    window.removeEventListener('beforeunload', onBibleBeforeUnload);
    if (closeFallbackModal) {
      try {
        closeFallbackModal();
      } catch {
        /* ignore */
      }
      closeFallbackModal = null;
    }
  };
}
