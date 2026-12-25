import { escapeHtml, showModal } from "../../api.js";

export const STORAGE_THEME_KEY = "lorelock.reader.theme";
export const STORAGE_FONT_SIZE_KEY = "lorelock.reader.fontSize";
export const STORAGE_FONT_FAMILY_KEY = "lorelock.reader.fontFamily";
export const STORAGE_LINE_HEIGHT_KEY = "lorelock.reader.lineHeight";
export const STORAGE_MAX_WIDTH_KEY = "lorelock.reader.maxWidth";
export const STORAGE_CONTINUOUS_SCROLL_KEY = "lorelock.reader.continuousScroll";
export const STORAGE_SCROLL_POS_PREFIX = "lorelock.reader.scroll.";
export const STORAGE_MODE_KEY = "lorelock.reader.viewMode";
export const STORAGE_TTS_VOICE_KEY = "lorelock.reader.ttsVoice";
export const STORAGE_TTS_RATE_KEY = "lorelock.reader.ttsRate";
export const STORAGE_TTS_AUTO_KEY = "lorelock.reader.ttsAutoChapter";
export const STORAGE_FOCUS_KEY = "lorelock.reader.focusMode";

export const VALID_THEMES = new Set(["dark", "sepia", "light"]);
export const VALID_MODES = new Set(["reading", "bilingual", "edit"]);
export const VALID_FONT_FAMILIES = new Set(["serif", "sans", "dyslexic", "arabic"]);
export const FONT_FAMILY_OPTIONS = [
  { id: "serif", label: "Serif (Georgia)", css: "Georgia, 'Iowan Old Style', 'Times New Roman', serif" },
  { id: "sans", label: "Sans-Serif (System)", css: "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif" },
  {
    id: "dyslexic",
    label: "OpenDyslexic / Readable",
    css: "'OpenDyslexic', 'Lexend', 'Atkinson Hyperlegible', Verdana, sans-serif",
  },
  {
    id: "arabic",
    label: "Arabic Naskh (Amiri)",
    css: "'Amiri', 'Noto Naskh Arabic', 'Traditional Arabic', Georgia, serif",
  },
];

export function getFontFamilyCss(familyKey) {
  const found = FONT_FAMILY_OPTIONS.find((opt) => opt.id === familyKey);
  return found ? found.css : FONT_FAMILY_OPTIONS[0].css;
}

export function readScrollRatio(slug, idx) {
  if (!slug || idx === null || idx === undefined) return 0;
  try {
    const raw = localStorage.getItem(`${STORAGE_SCROLL_POS_PREFIX}${slug}.${idx}`);
    const n = Number(raw);
    if (Number.isFinite(n) && n > 0 && n <= 1) return n;
  } catch {
    // ignore storage errors
  }
  return 0;
}

export function writeScrollRatio(slug, idx, ratio) {
  if (!slug || idx === null || idx === undefined) return;
  const n = Number(ratio);
  if (!Number.isFinite(n)) return;
  const clamped = Math.max(0, Math.min(1, n));
  try {
    localStorage.setItem(`${STORAGE_SCROLL_POS_PREFIX}${slug}.${idx}`, clamped.toFixed(4));
  } catch {
    // ignore storage errors
  }
}
export const RTL_LANGS = new Set(["ar", "he", "fa", "ur"]);
export const WORD_RE = /[\p{L}\p{N}][\p{L}\p{N}\p{M}]*(?:['’\-][\p{L}\p{N}][\p{L}\p{N}\p{M}]*)*/gu;
export const CJK_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/gu;
export const CHAPTER_HEADING_RE = /^##\s+(.+)$/;
export const SYSTEM_LINE_RE = /^\[[^\[\]]+\]$/;
export const SCENE_BREAK_RE = /^(?:\.{3,}|…+|\*{3,}|-{3,}|—{2,})$/;
export const INLINE_TL_RE = /\[TL:\s*([^\[\]]+?)\s*\]/gi;
export const BOLD_RE = /\*\*(?!\s)([^\*\n]+?)(?<!\s)\*\*/g;
export const ITALIC_RE = /(?<!\*)\*(?!\s)([^\*\n]+?)(?<!\s)\*(?!\*)/g;
export const TL_TOKEN_PREFIX = "\u0000TLREF:";
export const TL_TOKEN_SUFFIX = "\u0000";
export const TL_TOKEN_RE = /\u0000TLREF:(\d+)\u0000/g;

export function getStoredSetting(key, fallback, validator) {
  try {
    const val = localStorage.getItem(key);
    if (val !== null && (!validator || validator(val))) return val;
  } catch {
    // Ignore storage access restrictions
  }
  return fallback;
}

export function setStoredSetting(key, value) {
  try {
    localStorage.setItem(key, String(value));
  } catch {
    // Ignore storage access restrictions
  }
}

export function normalizeBooksList(payload) {
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload?.books)) return payload.books;
  if (Array.isArray(payload?.items)) return payload.items;
  return [];
}

export function normalizeChaptersList(payload) {
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload?.chapters)) return payload.chapters;
  return [];
}

export function splitParagraphs(text) {
  const normalized = String(text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
  if (!normalized) return [];
  return normalized.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
}

export function countUnicodeWords(text) {
  const s = String(text || "");
  if (!s) return 0;
  const cjkMatches = s.match(CJK_CHAR_RE);
  const cjkCount = cjkMatches ? cjkMatches.length : 0;
  const nonCjkText = cjkCount > 0 ? s.replace(CJK_CHAR_RE, " ") : s;
  const wordMatches = nonCjkText.match(WORD_RE);
  const wordCount = wordMatches ? wordMatches.length : 0;
  return cjkCount + wordCount;
}

export function computeBodyWordsAndRatio(translation, hanziCount) {
  const lines = String(translation || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
  const body = lines.length > 0 && lines[0].trimStart().startsWith("## ")
    ? lines.slice(1).join("\n").trim()
    : lines.join("\n").trim();
  const words = countUnicodeWords(body);
  const hc = Number(hanziCount) || 0;
  const ratio = hc > 0 ? words / hc : 1.0;
  return { words, ratio };
}

export function extractHeadingAndBody(chapter) {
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

export function getChapterShortTitle(chapter) {
  if (chapter?.en_title) return String(chapter.en_title).trim();
  const { heading } = extractHeadingAndBody(chapter);
  const cleaned = heading.replace(/^Chapter\s+\d+\s*[:：—–\-]?\s*/i, "").trim();
  if (cleaned) return cleaned;
  return String(chapter?.source_title || `Chapter ${chapter?.index ?? ""}`).trim();
}

export function statusShortLabel(status) {
  if (status === "passed_first_try") return "passed";
  if (status === "auto_healed") return "auto-healed";
  if (status === "flagged") return "flagged";
  return status || "unknown";
}

export function statusBadgeHtml(status) {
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

export function ratioClassColor(ratio, hanziCount) {
  const hc = Number(hanziCount) || 0;
  const minRatio = hc >= 400 ? 0.58 : 0.38;
  if (ratio < 0.38 && hc >= 100) return "#f85149";
  if (ratio < minRatio && hc >= 100) return "#d29922";
  return "#3fb950";
}

export function prepareChapterFootnotes(body, structuredNotes) {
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

export function formatInlineMarkup(text, footnotes) {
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

export function isSystemLine(line) {
  const trimmed = line.trim();
  if (!trimmed) return false;
  if (INLINE_TL_RE.test(trimmed)) {
    INLINE_TL_RE.lastIndex = 0;
    return false;
  }
  INLINE_TL_RE.lastIndex = 0;
  return SYSTEM_LINE_RE.test(trimmed) || /^\[System(?:\s+[^\]]*)?\]\s*:/i.test(trimmed);
}

export function renderReadingBodyHtml(body, footnotes, activeTtsIndex = -1) {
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

export function cleanSpeechText(text) {
  return String(text || "")
    .replace(TL_TOKEN_RE, "")
    .replace(INLINE_TL_RE, "")
    .replace(BOLD_RE, "$1")
    .replace(ITALIC_RE, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

export function extractSpeakableParagraphs(chapter) {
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

export function normalizeLibraryRecord(payload, slug) {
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

export function buildFallbackDiffLines(oldText, newText) {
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

export function renderFootnotesSection(footnotes, activeFnId) {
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

export function renderBilingualHtml(chapter, footnotes, isRtl = false) {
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

export function renderContextChips(label, items) {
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

function escapeRegExp(str) {
  return String(str || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function isWordBoundaryChar(ch) {
  return Boolean(ch) && /[\p{L}\p{N}]/u.test(ch);
}

/**
 * Safely annotate Story Bible glossary terms inside rendered HTML without touching
 * HTML tags, attributes, entities, or interactive elements (<button>, <a>, <code>).
 *
 * @param {string} html
 * @param {Array<object>} terms
 * @returns {string}
 */
export function decorateGlossaryTermsHtml(html, terms) {
  const input = String(html || "");
  if (!input || !Array.isArray(terms) || terms.length === 0) return input;

  const candidates = [];
  const seenLower = new Set();
  for (let i = 0; i < terms.length; i += 1) {
    const item = terms[i];
    if (!item || typeof item !== "object") continue;
    const rawTerm = String(item.term || item.en || "").trim();
    if (rawTerm.length < 2) continue;
    const key = rawTerm.toLowerCase();
    if (seenLower.has(key)) continue;
    seenLower.add(key);
    candidates.push({
      idx: i,
      raw: rawTerm,
      escaped: escapeHtml(rawTerm),
      category: String(item.category || "lore"),
      exactCase: rawTerm.length <= 3 && /^[A-Za-z0-9_-]+$/.test(rawTerm),
    });
  }
  if (candidates.length === 0) return input;

  candidates.sort((a, b) => b.escaped.length - a.escaped.length);

  // Build lookup by lowercase escaped text
  const byLower = new Map();
  const byExact = new Map();
  for (const c of candidates) {
    if (c.exactCase) byExact.set(c.escaped, c);
    else byLower.set(c.escaped.toLowerCase(), c);
  }

  const patternParts = candidates.map((c) => {
    const esc = escapeRegExp(c.escaped);
    const left = isWordBoundaryChar(c.raw[0]) ? "(?<![\\p{L}\\p{N}])" : "";
    const right = isWordBoundaryChar(c.raw[c.raw.length - 1]) ? "(?![\\p{L}\\p{N}])" : "";
    return `${left}${esc}${right}`;
  });

  let matcher;
  try {
    matcher = new RegExp(`(${patternParts.join("|")})`, "giu");
  } catch {
    return input;
  }

  const SKIP_TAGS = new Set(["button", "a", "code", "pre", "script", "style", "textarea", "input", "select"]);
  const tagStack = [];
  const parts = input.split(/(<[^>]+>)/g);

  for (let p = 0; p < parts.length; p += 1) {
    const part = parts[p];
    if (!part) continue;
    if (part.startsWith("<") && part.endsWith(">")) {
      const m = part.match(/^<\s*(\/?)\s*([a-zA-Z0-9-]+)/);
      if (m) {
        const isClosing = m[1] === "/";
        const tagName = m[2].toLowerCase();
        const isSelfClosing = part.endsWith("/>") || tagName === "br" || tagName === "hr" || tagName === "img";
        if (SKIP_TAGS.has(tagName) && !isSelfClosing) {
          if (isClosing) {
            const lastIdx = tagStack.lastIndexOf(tagName);
            if (lastIdx >= 0) tagStack.splice(lastIdx, 1);
          } else {
            tagStack.push(tagName);
          }
        }
      }
      continue;
    }

    if (tagStack.length > 0) continue;

    // Collect HTML entity spans so terms containing entities (e.g. Heaven&#39;s Dao)
    // match across whole entities without ever matching mid-entity (e.g. "amp" inside &amp;).
    const entitySpans = [];
    const entityRe = /&(?:[a-zA-Z][a-zA-Z0-9]*|#\d+|#x[0-9a-fA-F]+);/g;
    let entMatch;
    while ((entMatch = entityRe.exec(part)) !== null) {
      entitySpans.push([entMatch.index, entMatch.index + entMatch[0].length]);
    }

    let out = "";
    let cursor = 0;
    matcher.lastIndex = 0;
    let m;
    while ((m = matcher.exec(part)) !== null) {
      const matched = m[0];
      const matchStart = m.index;
      const matchEnd = matchStart + matched.length;
      if (matchEnd === matchStart) {
        matcher.lastIndex = matchStart + 1;
        continue;
      }

      let blockedNextIndex = -1;
      for (let e = 0; e < entitySpans.length; e += 1) {
        const [entStart, entEnd] = entitySpans[e];
        if (entEnd <= matchStart) continue;
        if (entStart >= matchEnd) break;
        if (!(matchStart <= entStart && entEnd <= matchEnd)) {
          blockedNextIndex = matchStart >= entStart && matchStart < entEnd ? entEnd : matchStart + 1;
          break;
        }
      }
      if (blockedNextIndex >= 0) {
        matcher.lastIndex = blockedNextIndex;
        continue;
      }

      const entry = byExact.get(matched) || byLower.get(matched.toLowerCase());
      if (!entry) continue;

      const cat = escapeHtml(entry.category);
      out += part.slice(cursor, matchStart);
      out += `<button type="button" class="lore-term-chip" data-lore-term-idx="${entry.idx}" data-lore-cat="${cat}" title="Story Bible (${cat}): ${escapeHtml(entry.raw)}">${matched}</button>`;
      cursor = matchEnd;
    }

    if (cursor > 0) {
      parts[p] = out + part.slice(cursor);
    }
  }

  return parts.join("");
}

/**
 * Wrap matched read-along audio timing segments in clickable spans without disturbing HTML tags.
 *
 * @param {string} html
 * @param {Array<{ id?: string, text?: string, start_sec?: number, end_sec?: number }>} segments
 * @returns {string}
 */
export function decorateReadAlongSentencesHtml(html, segments) {
  const input = String(html || "");
  if (!input || !Array.isArray(segments) || segments.length === 0) return input;

  const SKIP_TAGS = new Set(["button", "a", "code", "pre", "script", "style"]);
  const parts = input.split(/(<[^>]+>)/g);
  let startPart = 0;
  let startTagStack = [];

  for (let segIdx = 0; segIdx < segments.length; segIdx += 1) {
    const seg = segments[segIdx];
    const cleanText = String(seg?.text || "").trim();
    if (cleanText.length < 4) continue;
    const escapedSeg = escapeHtml(cleanText);
    const startSec = Number(seg?.start_sec ?? 0);
    const endSec = Number(seg?.end_sec ?? startSec);

    const tagStack = startTagStack.slice();
    for (let p = startPart; p < parts.length; p += 1) {
      const part = parts[p];
      if (!part) continue;
      if (part.startsWith("<") && part.endsWith(">")) {
        const m = part.match(/^<\s*(\/?)\s*([a-zA-Z0-9-]+)/);
        if (m) {
          const isClosing = m[1] === "/";
          const tagName = m[2].toLowerCase();
          const isSelfClosing = part.endsWith("/>") || tagName === "br" || tagName === "hr" || tagName === "img";
          if (SKIP_TAGS.has(tagName) && !isSelfClosing) {
            if (isClosing) {
              const li = tagStack.lastIndexOf(tagName);
              if (li >= 0) tagStack.splice(li, 1);
            } else {
              tagStack.push(tagName);
            }
          }
        }
        continue;
      }
      if (tagStack.length > 0) continue;
      const pos = part.indexOf(escapedSeg);
      if (pos >= 0) {
        const before = part.slice(0, pos);
        const match = part.slice(pos, pos + escapedSeg.length);
        const after = part.slice(pos + escapedSeg.length);
        const wrapped = `<span class="reader-ral-seg" data-ral-idx="${segIdx}" data-ral-start="${escapeHtml(String(startSec))}" data-ral-end="${escapeHtml(String(endSec))}" title="Jump read-along audio here">${match}</span>`;
        parts.splice(p, 1, before, wrapped, after);
        startPart = p + 2;
        startTagStack = tagStack.slice();
        break;
      }
    }
  }

  return parts.join("");
}

/**
 * Open a sleek floating/modal Spoiler-Safe Story Bible Lore Card showing information
 * known ONLY up to `currentChapter`.
 *
 * @param {object} termObj
 * @param {number|string} currentChapter
 */
export function openLoreTermCardModal(termObj, currentChapter = 1) {
  if (!termObj || typeof termObj !== "object") return;
  const term = String(termObj.term || termObj.en || "Story Bible Term");
  const source = String(termObj.source || termObj.zh || "").trim();
  const category = String(termObj.category || "lore").trim();
  const summary = String(termObj.summary || "").trim();
  const gender = String(termObj.gender || "").trim();
  const speechStyle = String(termObj.speech_style || "").trim();
  const pronunciation = String(termObj.pronunciation || "").trim();
  const firstCh = termObj.first_appearance_chapter;
  const aliases = Array.isArray(termObj.aliases) ? termObj.aliases.filter(Boolean) : [];
  const relationships = Array.isArray(termObj.relationships) ? termObj.relationships : [];
  const evolution = Array.isArray(termObj.evolution) ? termObj.evolution : [];

  const metaPills = [];
  if (category) {
    metaPills.push(`<span class="lore-card-pill lore-card-pill-cat">${escapeHtml(category)}</span>`);
  }
  if (gender && gender !== "unknown") {
    metaPills.push(`<span class="lore-card-pill">${escapeHtml(gender)}</span>`);
  }
  if (firstCh !== null && firstCh !== undefined && Number(firstCh) > 0) {
    metaPills.push(`<span class="lore-card-pill">First seen: Ch. ${escapeHtml(String(firstCh))}</span>`);
  }
  metaPills.push(
    `<span class="lore-card-pill lore-card-pill-safe">Spoiler-Safe · Up to Ch. ${escapeHtml(String(currentChapter || 1))}</span>`
  );

  const relsHtml = relationships.length
    ? `
      <div class="lore-card-section">
        <div class="lore-card-label">Known Relationships</div>
        <ul class="lore-card-list">
          ${relationships
            .map((rel) => {
              if (typeof rel === "string") return `<li>${escapeHtml(rel)}</li>`;
              const rawTarget = String(rel?.target || rel?.to || rel?.other || rel?.character || "").trim();
              const rawSource = String(rel?.source || rel?.from || "").trim();
              const termLower = term.trim().toLowerCase();
              const isIncoming =
                Boolean(rawTarget && termLower && rawTarget.toLowerCase() === termLower) &&
                Boolean(rawSource && rawSource.toLowerCase() !== termLower);
              const otherParty = isIncoming ? rawSource : (rawTarget || rawSource);
              const dirPrefix = isIncoming
                ? `<span class="lore-card-muted" title="Incoming relationship">&larr;</span> `
                : "";
              const label = String(rel?.relation || rel?.type || rel?.label || "").trim();
              const addr = String(rel?.address_form || rel?.register || "").trim();
              const ch = rel?.since_chapter ?? rel?.chapter;
              const bits = [
                otherParty ? `${dirPrefix}<strong>${escapeHtml(otherParty)}</strong>` : "",
                label ? `<span>${escapeHtml(label)}</span>` : "",
                addr ? `<span class="lore-card-muted">(${escapeHtml(addr)})</span>` : "",
                ch ? `<span class="lore-card-muted">· Ch. ${escapeHtml(String(ch))}</span>` : "",
              ].filter(Boolean);
              return `<li>${bits.join(" — ") || escapeHtml(JSON.stringify(rel))}</li>`;
            })
            .join("")}
        </ul>
      </div>
    `
    : "";

  const evoHtml = evolution.length
    ? `
      <div class="lore-card-section">
        <div class="lore-card-label">Story Arc Notes (Up to Ch. ${escapeHtml(String(currentChapter || 1))})</div>
        <ul class="lore-card-list">
          ${evolution
            .map((ev) => {
              if (typeof ev === "string") return `<li>${escapeHtml(ev)}</li>`;
              const ch = ev?.chapter ?? ev?.index;
              const note = String(ev?.note || ev?.summary || ev?.text || "").trim();
              return `<li>${ch ? `<strong>Ch. ${escapeHtml(String(ch))}:</strong> ` : ""}${escapeHtml(note)}</li>`;
            })
            .join("")}
        </ul>
      </div>
    `
    : "";

  showModal({
    title: term,
    bodyHtml: `
      <div class="lore-card-body">
        <div class="lore-card-pills">${metaPills.join("")}</div>

        ${
          source || pronunciation
            ? `
              <div class="lore-card-meta-bar">
                ${source ? `<div><span class="lore-card-label-inline">Original:</span> <strong class="lore-card-source">${escapeHtml(source)}</strong></div>` : ""}
                ${pronunciation ? `<div><span class="lore-card-label-inline">Pronunciation:</span> <code class="lore-card-pron">${escapeHtml(pronunciation)}</code></div>` : ""}
              </div>
            `
            : ""
        }

        ${
          summary
            ? `
              <div class="lore-card-section">
                <div class="lore-card-label">Overview</div>
                <p class="lore-card-summary">${escapeHtml(summary)}</p>
              </div>
            `
            : ""
        }

        ${
          speechStyle
            ? `
              <div class="lore-card-section">
                <div class="lore-card-label">Speech &amp; Voice</div>
                <p class="lore-card-summary">${escapeHtml(speechStyle)}</p>
              </div>
            `
            : ""
        }

        ${
          aliases.length
            ? `
              <div class="lore-card-section">
                <div class="lore-card-label">Known Aliases</div>
                <div class="lore-card-pills">
                  ${aliases.map((a) => `<span class="lore-card-pill">${escapeHtml(String(a))}</span>`).join("")}
                </div>
              </div>
            `
            : ""
        }

        ${relsHtml}
        ${evoHtml}

        <div style="display:flex; justify-content:flex-end; margin-top:6px;">
          <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Close</button>
        </div>
      </div>
    `,
  });
}
