import { escapeHtml } from "../../api.js";

export const STORAGE_THEME_KEY = "lorelock.reader.theme";
export const STORAGE_FONT_SIZE_KEY = "lorelock.reader.fontSize";
export const STORAGE_MODE_KEY = "lorelock.reader.viewMode";
export const STORAGE_TTS_VOICE_KEY = "lorelock.reader.ttsVoice";
export const STORAGE_TTS_RATE_KEY = "lorelock.reader.ttsRate";
export const STORAGE_TTS_AUTO_KEY = "lorelock.reader.ttsAutoChapter";
export const STORAGE_FOCUS_KEY = "lorelock.reader.focusMode";

export const VALID_THEMES = new Set(["dark", "sepia", "light"]);
export const VALID_MODES = new Set(["reading", "bilingual", "edit"]);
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
