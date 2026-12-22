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
      border-color: var(--accent, #6366f1);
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
      background: var(--accent, #6366f1);
      border-color: var(--accent, #6366f1);
      color: #ffffff;
    }
    .bb-btn-primary:hover:not(:disabled) {
      background: var(--accent-hover, #5254e6);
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
      background: var(--accent, #6366f1);
      color: #ffffff;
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
      color: var(--accent-light, #818cf8);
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
      border-color: var(--accent, #6366f1);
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
      grid-template-columns: 36px 1fr 1fr auto;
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
      border-left: 2px solid var(--accent, #6366f1);
      color: var(--text-muted, #9aa4b5);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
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

function normalizeBibleResponse(res) {
  if (!res || res.exists === false) {
    return { exists: false, bible: null, health: res?.health || null };
  }
  const src = res.bible && typeof res.bible === 'object' ? res.bible : res;
  const wp = src.world_profile && typeof src.world_profile === 'object' ? src.world_profile : {};
  const bible = {
    world_profile: {
      genre: safeStr(wp.genre),
      tone: safeStr(wp.tone),
      naming_rules: safeStr(wp.naming_rules),
      discovered_topics: Array.isArray(wp.discovered_topics)
        ? wp.discovered_topics.map((t) => safeStr(t).trim()).filter(Boolean)
        : [],
    },
    characters: Array.isArray(src.characters)
      ? src.characters.map((c) => ({
          zh: safeStr(c.zh).trim(),
          en: safeStr(c.en).trim(),
          aliases: Array.isArray(c.aliases) ? c.aliases.map((a) => safeStr(a).trim()).filter(Boolean) : [],
          gender: GENDERS.includes(c.gender) ? c.gender : 'unknown',
          role: safeStr(c.role),
          speech_style: safeStr(c.speech_style),
          address_notes: safeStr(c.address_notes),
          strict: c.strict !== false,
        }))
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
        c.aliases.some((a) => a.toLowerCase().includes(q))
      );
    });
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

  function renderCharactersTab() {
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
                  <div class="bb-chips">${aliasesHtml}</div>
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
          <span class="bb-meta-line">${escapeHtml(formatNumber(filtered.length))} shown</span>
        </div>
        <div class="bb-toolbar-right">
          <button type="button" class="bb-btn" id="bb-char-prop-btn">Propagate Rename Across Translations</button>
          <button type="button" class="bb-btn bb-btn-primary" id="bb-add-char-btn">+ Add Character</button>
        </div>
      </div>
      ${cardsHtml}
      ${paginationHtml}
    `;
  }

  function renderHierarchiesTab() {
    const ladders = state.bible.hierarchies;
    const listHtml = ladders.length
      ? `<div class="bb-ladder-list">
          ${ladders
            .map((ladder, idx) => {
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
      : `<div class="bb-empty">No hierarchy ladders defined yet.</div>`;

    return `
      <div class="bb-toolbar">
        <div class="bb-toolbar-left">
          <span class="bb-meta-line">${escapeHtml(formatNumber(ladders.length))} hierarchy ladders</span>
        </div>
        <div class="bb-toolbar-right">
          <button type="button" class="bb-btn bb-btn-primary" id="bb-add-ladder-btn">+ Add Ladder</button>
        </div>
      </div>
      ${listHtml}
    `;
  }

  function renderLoreTab() {
    const topics = getLoreTopics();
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
          <span class="bb-meta-line">${escapeHtml(formatNumber(filtered.length))} shown</span>
        </div>
        <div class="bb-toolbar-right">
          <button type="button" class="bb-btn" id="bb-lore-prop-btn">Propagate Rename Across Translations</button>
          <button type="button" class="bb-btn bb-btn-primary" id="bb-add-lore-btn">+ Add Lore Term</button>
        </div>
      </div>
      ${tableHtml}
      ${paginationHtml}
    `;
  }

  function renderRecapsTab() {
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
          <span class="bb-meta-line">${escapeHtml(formatNumber(filtered.length))} matching</span>
        </div>
      </div>
      ${listHtml}
      ${paginationHtml}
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
        <div class="bb-field">
          <label class="bb-label" for="bb-m-char-address">Address Notes</label>
          <textarea id="bb-m-char-address" class="bb-textarea" rows="3">${escapeHtml(
            existingChar?.address_notes || ''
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
          const payload = {
            zh,
            en,
            aliases,
            gender: anchor.querySelector('#bb-m-char-gender')?.value || 'unknown',
            speech_style: safeStr(anchor.querySelector('#bb-m-char-speech')?.value).trim(),
            role: safeStr(anchor.querySelector('#bb-m-char-role')?.value).trim(),
            address_notes: safeStr(anchor.querySelector('#bb-m-char-address')?.value).trim(),
            strict: Boolean(anchor.querySelector('#bb-m-char-strict')?.checked),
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
          tiers.push({ order: tiers.length + 1, zh: '', en: '' });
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
      container.querySelector('#bb-char-search')?.addEventListener('input', (e) => {
        state.charSearch = e.target.value;
        state.charPage = 1;
        paint();
      });
      container.querySelector('#bb-char-gender')?.addEventListener('change', (e) => {
        state.charGender = e.target.value;
        state.charPage = 1;
        paint();
      });
      container.querySelector('#bb-add-char-btn')?.addEventListener('click', () => {
        openCharacterModal(null);
      });
      container.querySelector('#bb-char-prop-btn')?.addEventListener('click', () => {
        const last = state.lastRename;
        openPropagateRenameModal(last?.oldEn || '', last?.newEn || '');
      });
      container.querySelectorAll('[data-bb-prop-char]').forEach((btn) => {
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
      container.querySelectorAll('[data-bb-edit-char]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const idx = Number(btn.getAttribute('data-bb-edit-char'));
          const char = state.bible.characters[idx];
          if (char) openCharacterModal(char);
        });
      });
      container.querySelectorAll('[data-bb-del-char]').forEach((btn) => {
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
      container.querySelectorAll('[data-bb-char-page]').forEach((btn) => {
        btn.addEventListener('click', () => {
          state.charPage = Math.max(1, Number(btn.getAttribute('data-bb-char-page')));
          paint();
        });
      });
    }

    // Tab 3: Hierarchies
    if (state.activeTab === 'hierarchies') {
      container.querySelector('#bb-add-ladder-btn')?.addEventListener('click', () => {
        openLadderModal(null);
      });
      container.querySelectorAll('[data-bb-toggle-ladder]').forEach((head) => {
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
          paint();
        });
      });
      container.querySelectorAll('[data-bb-edit-ladder]').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          const idx = Number(btn.getAttribute('data-bb-edit-ladder'));
          const ladder = state.bible.hierarchies[idx];
          if (ladder) openLadderModal(ladder);
        });
      });
      container.querySelectorAll('[data-bb-del-ladder]').forEach((btn) => {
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
    }

    // Tab 4: Lore Glossary
    if (state.activeTab === 'lore') {
      container.querySelector('#bb-lore-search')?.addEventListener('input', (e) => {
        state.loreSearch = e.target.value;
        state.lorePage = 1;
        paint();
      });
      container.querySelector('#bb-lore-topic')?.addEventListener('change', (e) => {
        state.loreTopic = e.target.value;
        state.lorePage = 1;
        paint();
      });
      container.querySelector('#bb-lore-warn-toggle')?.addEventListener('change', (e) => {
        state.loreOnlyWarnings = Boolean(e.target.checked);
        state.lorePage = 1;
        paint();
      });
      container.querySelector('#bb-add-lore-btn')?.addEventListener('click', () => {
        openLoreModal(null);
      });
      container.querySelector('#bb-lore-prop-btn')?.addEventListener('click', () => {
        const last = state.lastRename;
        openPropagateRenameModal(last?.oldEn || '', last?.newEn || '');
      });
      container.querySelectorAll('[data-bb-prop-lore]').forEach((btn) => {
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
      container.querySelectorAll('[data-bb-edit-lore]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const idx = Number(btn.getAttribute('data-bb-edit-lore'));
          const entry = state.bible.lore_entries[idx];
          if (entry) openLoreModal(entry);
        });
      });
      container.querySelectorAll('[data-bb-del-lore]').forEach((btn) => {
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
      container.querySelectorAll('[data-bb-lore-page]').forEach((btn) => {
        btn.addEventListener('click', () => {
          state.lorePage = Math.max(1, Number(btn.getAttribute('data-bb-lore-page')));
          paint();
        });
      });
    }

    // Tab 5: Chapter Recaps
    if (state.activeTab === 'recaps') {
      container.querySelector('#bb-recap-search')?.addEventListener('input', (e) => {
        state.recapSearch = e.target.value;
        state.recapPage = 1;
        paint();
      });
      container.querySelector('#bb-recap-missing-toggle')?.addEventListener('change', (e) => {
        state.recapMissingOnly = Boolean(e.target.checked);
        state.recapPage = 1;
        paint();
      });
      container.querySelectorAll('[data-bb-recap-input]').forEach((ta) => {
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
      container.querySelectorAll('[data-bb-recap-save]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const idx = Number(btn.getAttribute('data-bb-recap-save'));
          const orig = state.bible.chapter_recaps.find((r) => r.index === idx);
          if (!orig) return;
          const ta = container.querySelector(`[data-bb-recap-input="${idx}"]`);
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
      container.querySelectorAll('[data-bb-recap-page]').forEach((btn) => {
        btn.addEventListener('click', () => {
          state.recapPage = Math.max(1, Number(btn.getAttribute('data-bb-recap-page')));
          paint();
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
    if (state.wpDirty) {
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
