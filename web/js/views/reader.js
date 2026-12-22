import { apiDelete, apiGet, apiPost, apiPut, closeModal, escapeHtml, formatNumber, formatUsd, showModal, showToast } from "../api.js";
import { openAudiobookModal } from "../audiobook_modal.js";
import { store } from "../state.js";
import {
  STORAGE_THEME_KEY,
  STORAGE_FONT_SIZE_KEY,
  STORAGE_MODE_KEY,
  STORAGE_TTS_VOICE_KEY,
  STORAGE_TTS_RATE_KEY,
  STORAGE_TTS_AUTO_KEY,
  STORAGE_FOCUS_KEY,
  VALID_THEMES,
  VALID_MODES,
  RTL_LANGS,
  TL_TOKEN_RE,
  getStoredSetting,
  setStoredSetting,
  normalizeBooksList,
  normalizeChaptersList,
  computeBodyWordsAndRatio,
  extractHeadingAndBody,
  getChapterShortTitle,
  statusShortLabel,
  statusBadgeHtml,
  ratioClassColor,
  prepareChapterFootnotes,
  renderReadingBodyHtml,
  normalizeLibraryRecord,
  buildFallbackDiffLines,
  renderFootnotesSection,
  renderBilingualHtml,
  renderContextChips,
} from "./reader/format.js";
import { createTtsController } from "./reader/tts_player.js";
import { createCollabController } from "./reader/collab_panel.js";
import { createSelectionController } from "./reader/selection_actions.js";

export async function render(container, params = {}) {
  const ttsSupported =
    typeof window !== "undefined" &&
    "speechSynthesis" in window &&
    typeof window.SpeechSynthesisUtterance === "function";

  const storedRate = Number(getStoredSetting(STORAGE_TTS_RATE_KEY, "1.0", (v) => Number(v) >= 0.8 && Number(v) <= 2.0));

  const state = {
    books: [],
    slug: params?.slug || store?.getSelectedSlug?.() || "",
    bookTitle: "",
    chapters: [],
    currentIndex: params?.chapter !== undefined && params?.chapter !== null && params?.chapter !== ""
      ? Number(params.chapter)
      : null,
    currentChapter: null,
    chapterReqSeq: 0,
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

  const collab = createCollabController({
    container,
    state,
    loadChapterDetail: (...args) => loadChapterDetail(...args),
    renderUI: () => renderUI(),
    refreshEditMetaDom: () => refreshEditMetaDom(),
    showToast,
  });

  const CHAPTER_CACHE_MAX = 20;
  const chapterDetailCache = new Map();
  state.chapterDetailCache = chapterDetailCache;
  let prefetchTimer = null;

  function cacheChapterDetail(idx, detailObj) {
    const key = Number(idx);
    if (!Number.isFinite(key) || !detailObj) return;
    if (chapterDetailCache.has(key)) chapterDetailCache.delete(key);
    chapterDetailCache.set(key, detailObj);
    while (chapterDetailCache.size > CHAPTER_CACHE_MAX) {
      const oldest = chapterDetailCache.keys().next().value;
      chapterDetailCache.delete(oldest);
    }
  }

  function clearPrefetchTimer() {
    if (prefetchTimer !== null) {
      clearTimeout(prefetchTimer);
      prefetchTimer = null;
    }
  }

  function scheduleNeighborPrefetch() {
    clearPrefetchTimer();
    if (state.disposed || !state.slug || state.noTranslation) return;
    const activeSlug = state.slug;
    const { prev, next } = getNeighbors();
    const targets = [next, prev].filter((c) => c && !chapterDetailCache.has(Number(c.index)));
    if (targets.length === 0) return;
    prefetchTimer = setTimeout(() => {
      prefetchTimer = null;
      if (state.disposed || state.slug !== activeSlug) return;
      for (const ch of targets) {
        const targetIdx = Number(ch.index);
        if (chapterDetailCache.has(targetIdx)) continue;
        apiGet(`/api/books/${encodeURIComponent(activeSlug)}/chapters/${targetIdx}`)
          .then((detail) => {
            if (state.disposed || state.slug !== activeSlug) return;
            const chObj = detail?.chapter && typeof detail.chapter === "object" ? detail.chapter : detail;
            if (chObj) {
              cacheChapterDetail(targetIdx, {
                chapter: chObj,
                version: Number(detail?.version ?? chObj?.version ?? 1),
              });
            }
          })
          .catch(() => {});
      }
    }, 120);
  }
  const tts = createTtsController({
    container,
    state,
    getNeighbors: () => getNeighbors(),
    loadChapterDetail: (...args) => loadChapterDetail(...args),
    showToast,
  });
  const selection = createSelectionController({
    container,
    state,
    getSourceLangForCalques: () => getSourceLangForCalques(),
    getTargetLang: () => getTargetLang(),
    renderUI: () => renderUI(),
    openConflictModal: (payload) => collab.openConflictModal(payload),
    showToast,
  });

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

  function getWindowedChapters(filteredChapters) {
    const WINDOW_THRESHOLD = 600;
    const WINDOW_SIZE = 400;
    if (filteredChapters.length <= WINDOW_THRESHOLD) {
      return { items: filteredChapters, beforeCount: 0, afterCount: 0 };
    }
    let anchor = filteredChapters.findIndex((c) => Number(c.index) === Number(state.currentIndex));
    if (anchor < 0) anchor = 0;
    const half = Math.floor(WINDOW_SIZE / 2);
    let start = Math.max(0, anchor - half);
    let end = start + WINDOW_SIZE;
    if (end > filteredChapters.length) {
      end = filteredChapters.length;
      start = Math.max(0, end - WINDOW_SIZE);
    }
    return {
      items: filteredChapters.slice(start, end),
      beforeCount: start,
      afterCount: filteredChapters.length - end,
    };
  }

  function renderChapterSelectOptionsHtml(filteredChapters) {
    if (filteredChapters.length === 0) {
      return `<option value="">No matching chapters</option>`;
    }
    const { items, beforeCount, afterCount } = getWindowedChapters(filteredChapters);
    const parts = [];
    if (beforeCount > 0) {
      parts.push(`<option value="" disabled>&hellip; ${beforeCount} earlier chapters (use search to jump) &hellip;</option>`);
    }
    for (const ch of items) {
      const title = getChapterShortTitle(ch);
      const label = `Ch ${ch.index} — ${title} [${statusShortLabel(ch.qa_status)}]`;
      const selected = Number(ch.index) === Number(state.currentIndex) ? "selected" : "";
      parts.push(`<option value="${ch.index}" ${selected}>${escapeHtml(label)}</option>`);
    }
    if (afterCount > 0) {
      parts.push(`<option value="" disabled>&hellip; ${afterCount} more chapters (use search to jump) &hellip;</option>`);
    }
    return parts.join("");
  }

  function updateChapterPickerDom() {
    const chapterSel = container.querySelector("#reader-chapter-select");
    if (chapterSel) {
      chapterSel.innerHTML = renderChapterSelectOptionsHtml(getFilteredChapters());
    }
    const filterSel = container.querySelector("#reader-filter-select");
    if (filterSel) {
      const counts = {
        all: state.chapters.length,
        flagged: state.chapters.filter((c) => c.qa_status === "flagged").length,
        auto_healed: state.chapters.filter((c) => c.qa_status === "auto_healed").length,
        passed_first_try: state.chapters.filter((c) => c.qa_status === "passed_first_try").length,
      };
      for (const [val, label] of [
        ["all", `All (${counts.all})`],
        ["flagged", `Flagged (${counts.flagged})`],
        ["auto_healed", `Auto-Healed (${counts.auto_healed})`],
        ["passed_first_try", `Passed First Try (${counts.passed_first_try})`],
      ]) {
        const opt = filterSel.querySelector(`option[value="${val}"]`);
        if (opt) opt.textContent = label;
      }
    }
    const { prev, next } = getNeighbors();
    const prevBtn = container.querySelector("#reader-prev-btn");
    const nextBtn = container.querySelector("#reader-next-btn");
    if (prevBtn) prevBtn.disabled = !prev;
    if (nextBtn) nextBtn.disabled = !next;
  }

  function resolveBookTitle() {
    const det = state.bookDetail;
    const fromDetail = det?.en_title || det?.meta?.en_title || det?.title || "";
    if (fromDetail) return String(fromDetail).trim();
    const bookObj = state.books.find((b) => b.slug === state.slug);
    const fromList = bookObj?.en_title || bookObj?.meta?.en_title || bookObj?.title || "";
    if (fromList) return String(fromList).trim();
    return "";
  }

  async function loadBooks() {
    try {
      const payload = await apiGet("/api/books");
      if (state.disposed) return;
      state.books = normalizeBooksList(payload);
      if (!state.slug && state.books.length > 0) {
        const translatedBook = state.books.find(
          (b) => b.has_translation || b.artifacts?.has_translated || Number(b.translated_count) > 0
        );
        state.slug = (translatedBook || state.books[0]).slug;
      }
      state.bookTitle = resolveBookTitle();
      if (state.slug && typeof store?.setSelectedSlug === "function") {
        store.setSelectedSlug(state.slug);
      }
    } catch (err) {
      showToast?.(`Failed to load books: ${err.message || err}`, "error");
    }
  }

  async function loadBookChapters(libraryPromise = null) {
    state.chapterReqSeq += 1;
    collab.disconnectCrdtWs();
    clearPrefetchTimer();
    chapterDetailCache.clear();
    state.chapters = [];
    state.currentChapter = null;
    state.noTranslation = false;
    state.bookDetail = null;
    state.bookTitle = "";
    state.illustrations = [];
    state.remoteChapterUpdate = null;
    if (!state.slug) return;

    try {
      const activeSlug = state.slug;
      const slugEnc = encodeURIComponent(activeSlug);
      const pageSize = 2000;
      const knownInitialIdx = state.currentIndex !== null && Number.isFinite(Number(state.currentIndex))
        ? Number(state.currentIndex)
        : null;
      const initialDetailPromise = knownInitialIdx !== null
        ? apiGet(`/api/books/${slugEnc}/chapters/${knownInitialIdx}`).catch(() => null)
        : null;

      const [first, detailRes, illRes] = await Promise.all([
        apiGet(`/api/books/${slugEnc}/chapters?page=1&page_size=${pageSize}`),
        apiGet(`/api/books/${slugEnc}`).catch(() => null),
        apiGet(`/api/books/${slugEnc}/illustrations`).catch(() => null),
      ]);
      if (state.disposed || state.slug !== activeSlug) return;
      state.bookDetail = detailRes || null;
      state.bookTitle = resolveBookTitle();
      state.illustrations = Array.isArray(illRes?.illustrations) ? illRes.illustrations : [];

      const list = [...normalizeChaptersList(first)];
      const total = Number(first?.total || list.length);
      list.sort((a, b) => Number(a.index) - Number(b.index));
      state.chapters = list;
      if (list.length === 0) {
        state.noTranslation = true;
        return;
      }

      if (total > list.length) {
        const totalPages = Math.ceil(total / pageSize);
        const pagePromises = [];
        for (let p = 2; p <= totalPages; p += 1) {
          pagePromises.push(apiGet(`/api/books/${slugEnc}/chapters?page=${p}&page_size=${pageSize}`));
        }
        Promise.all(pagePromises)
          .then((pages) => {
            if (state.disposed || state.slug !== activeSlug) return;
            const merged = [...list];
            for (const pg of pages) {
              merged.push(...normalizeChaptersList(pg));
            }
            merged.sort((a, b) => Number(a.index) - Number(b.index));
            state.chapters = merged;
            updateChapterPickerDom();
          })
          .catch(() => {});
      }

      const targetExists = knownInitialIdx !== null && list.some((c) => Number(c.index) === knownInitialIdx);
      if (knownInitialIdx !== null && (targetExists || total > list.length)) {
        state.currentIndex = knownInitialIdx;
      } else {
        if (libraryPromise) {
          await libraryPromise;
          if (state.disposed || state.slug !== activeSlug) return;
        }
        const libCh = state.library?.current_chapter;
        const libNum = Number(libCh);
        const libValid = libCh !== null && libCh !== undefined && Number.isFinite(libNum) && libNum >= 1;
        const libExists = libValid && (list.some((c) => Number(c.index) === libNum) || total > list.length);
        state.currentIndex = libExists ? libNum : Number(list[0].index);
      }

      if (initialDetailPromise && Number(state.currentIndex) === knownInitialIdx) {
        const prefetched = await initialDetailPromise;
        if (state.disposed || state.slug !== activeSlug) return;
        if (prefetched && (prefetched.chapter || prefetched.translation !== undefined)) {
          const chObj = prefetched?.chapter && typeof prefetched.chapter === "object" ? prefetched.chapter : prefetched;
          cacheChapterDetail(knownInitialIdx, {
            chapter: chObj,
            version: Number(prefetched?.version ?? chObj?.version ?? 1),
          });
        }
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
      tts.stopTts(true);
    }
    collab.disconnectCrdtWs();
    clearPrefetchTimer();

    const reqSeq = ++state.chapterReqSeq;
    const activeSlug = state.slug;
    const targetIdx = Number(chapterIndex);
    const cachedEntry = !opts?.forceReload ? chapterDetailCache.get(targetIdx) : null;
    state.currentIndex = targetIdx;
    state.activeFnId = "";
    state.remoteChapterUpdate = null;

    trackCurrentChapter(targetIdx);
    collab.sendPresenceHeartbeat(false);

    if (syncUrl) {
      const targetHash = `#/reader/${encodeURIComponent(activeSlug)}/${targetIdx}`;
      if (window.location.hash !== targetHash) {
        window.history.replaceState(null, "", targetHash);
      }
      window.scrollTo?.({ top: 0, behavior: "smooth" });
    }

    const listItem = state.chapters.find((c) => Number(c.index) === targetIdx) || null;
    if (cachedEntry) {
      state.loadingChapter = false;
      state.currentChapter = { ...(listItem || {}), ...(cachedEntry.chapter || {}) };
      state.chapterVersion = Number(cachedEntry.version ?? 1);
      state.draftText = String(state.currentChapter?.translation || "");
      state.dirty = false;
      renderUI();
      if (state.viewMode === "edit") {
        collab.connectCrdtWs();
      }
      scheduleNeighborPrefetch();
      return;
    }

    state.loadingChapter = true;
    renderUI();

    try {
      const detail = await apiGet(`/api/books/${encodeURIComponent(activeSlug)}/chapters/${targetIdx}`);
      if (state.disposed || reqSeq !== state.chapterReqSeq || state.slug !== activeSlug) return;
      const chapterObj = detail?.chapter && typeof detail.chapter === "object" ? detail.chapter : detail;
      const version = Number(detail?.version ?? chapterObj?.version ?? 1);
      if (chapterObj) {
        cacheChapterDetail(targetIdx, { chapter: chapterObj, version });
      }
      state.currentChapter = { ...(listItem || {}), ...(chapterObj || {}) };
      state.chapterVersion = version;
    } catch (err) {
      if (state.disposed || reqSeq !== state.chapterReqSeq || state.slug !== activeSlug) return;
      if (listItem) {
        state.currentChapter = { ...listItem };
        state.chapterVersion = Number(listItem?.version ?? 1);
      } else {
        showToast?.(`Failed to load chapter ${targetIdx}: ${err.message || err}`, "error");
      }
    } finally {
      if (!state.disposed && reqSeq === state.chapterReqSeq && state.slug === activeSlug) {
        state.loadingChapter = false;
        state.draftText = String(state.currentChapter?.translation || "");
        state.dirty = false;
        renderUI();
        if (state.viewMode === "edit") {
          collab.connectCrdtWs();
        }
        scheduleNeighborPrefetch();
      }
    }
  }

  async function handleSaveEdit() {
    if (!state.currentChapter || state.saving) return;
    state.saving = true;
    renderUI();
    try {
      let merged = null;
      let newVer = state.chapterVersion;

      if (collab.isCrdtWritable()) {
        const wsResult = await collab.saveViaCrdtWs();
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
      cacheChapterDetail(state.currentIndex, { chapter: merged, version: newVer });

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
        collab.openConflictModal(conflictPayload);
      } else {
        showToast?.(`Save failed: ${err.message || err}`, "error");
      }
    } finally {
      state.saving = false;
      renderUI();
    }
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
                <option value="openrouter">OpenRouter (1-Key All Models)</option>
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
              cacheChapterDetail(chIdx, { chapter: merged, version: newVer });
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
                collab.openConflictModal(err.payload || {});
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
            ${collab.renderCrdtBarHtml()}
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
              ${renderChapterSelectOptionsHtml(filteredChapters)}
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
            ${collab.renderCollabPillHtml()}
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

        ${tts.renderTtsBar()}
        <div id="reader-update-banner-slot">${collab.renderUpdateBannerHtml()}</div>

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

    selection.hideSelectionPopover();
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
      state.searchQuery = e.target.value;
      updateChapterPickerDom();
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
        collab.sendPresenceHeartbeat(false);
        if (mode === "edit") {
          collab.connectCrdtWs();
        } else {
          collab.disconnectCrdtWs();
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
    container.querySelector("#reader-tts-play")?.addEventListener("click", tts.toggleTtsPlayPause);
    container.querySelector("#reader-tts-stop")?.addEventListener("click", () => tts.stopTts(true));
    container.querySelector("#reader-tts-voice")?.addEventListener("change", (e) => {
      state.ttsVoiceUri = e.target.value;
      setStoredSetting(STORAGE_TTS_VOICE_KEY, state.ttsVoiceUri);
      if (state.ttsStatus === "playing") {
        tts.speakParagraph(state.ttsParaIndex);
      }
    });
    container.querySelector("#reader-tts-rate")?.addEventListener("input", (e) => {
      const rate = Number(e.target.value);
      state.ttsRate = rate;
      setStoredSetting(STORAGE_TTS_RATE_KEY, rate);
      const lbl = container.querySelector("#reader-tts-rate-val");
      if (lbl) lbl.textContent = `${rate.toFixed(1)}x`;
      if (state.ttsStatus === "playing") {
        tts.speakParagraph(state.ttsParaIndex);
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
      setTimeout(selection.syncSelectionPopover, 0);
    };
    stageEl?.addEventListener("mouseup", captureSelection);
    stageEl?.addEventListener("keyup", captureSelection);

    const selPopover = container.querySelector("#reader-sel-popover");
    selPopover?.addEventListener("mousedown", (e) => {
      e.preventDefault();
    });
    selPopover?.querySelector("#reader-pop-bible")?.addEventListener("click", () => {
      const info = selection.getActiveSelection() || selection.detectReaderSelection();
      selection.hideSelectionPopover();
      if (info?.text) selection.openLockBibleModal(info.text, info.pane);
    });
    selPopover?.querySelector("#reader-pop-calque")?.addEventListener("click", () => {
      const info = selection.getActiveSelection() || selection.detectReaderSelection();
      selection.hideSelectionPopover();
      if (info?.text) selection.openAddCalqueModal(info.text, info.pane);
    });
    selPopover?.querySelector("#reader-pop-retranslate")?.addEventListener("click", () => {
      const info = selection.getActiveSelection() || selection.detectReaderSelection();
      selection.hideSelectionPopover();
      if (info?.paragraphIndex >= 1) {
        selection.openParagraphRetranslateModal(info.paragraphIndex);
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
    container.querySelector("#reader-inspect-prompt-btn")?.addEventListener("click", selection.openInspectPromptModal);
    container.querySelector("#reader-inspector-ai-btn")?.addEventListener("click", openAiWorkbenchModal);
    container.querySelector("#reader-history-btn")?.addEventListener("click", collab.openRevisionHistoryModal);
    container.querySelector("#reader-edit-history-btn")?.addEventListener("click", collab.openRevisionHistoryModal);
    container.querySelector("#reader-comments-btn")?.addEventListener("click", collab.openCommentsModal);
    container.querySelector("#reader-illustrations-btn")?.addEventListener("click", openIllustrationsModal);
    container.querySelector("#reader-reload-latest-btn")?.addEventListener("click", () => {
      state.remoteChapterUpdate = null;
      loadChapterDetail(state.currentIndex, false, { forceReload: true });
    });
    container.querySelector("#reader-dismiss-update-btn")?.addEventListener("click", () => {
      state.remoteChapterUpdate = null;
      collab.updateRemoteBannerDom();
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
        if (collab.sendCrdtOpsForText(nextVal)) {
          collab.scheduleCrdtCursor();
        }
        refreshEditMetaDom();
      });
      ["keyup", "click", "select"].forEach((evName) => {
        editTextarea.addEventListener(evName, collab.scheduleCrdtCursor);
      });
    }

    container.querySelector("#reader-edit-reset")?.addEventListener("click", () => {
      const origText = String(state.currentChapter?.translation || "");
      state.draftText = origText;
      state.dirty = false;
      collab.sendCrdtOpsForText(origText);
      renderUI();
    });

    container.querySelector("#reader-edit-save")?.addEventListener("click", handleSaveEdit);
  }

  function onKeyDown(e) {
    if (e.key === "Escape" && selection.getActiveSelection()) {
      selection.hideSelectionPopover();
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



  window.addEventListener("keydown", onKeyDown);
  window.addEventListener("scroll", updateReadProgressBar, { passive: true });
  document.addEventListener("selectionchange", selection.onDocSelectionChange);
  document.addEventListener("mousedown", selection.onDocMouseDown);

  container.innerHTML = `<div class="reader-stage reader-theme-${state.theme}"><p>Loading LoreLock Reader...</p></div>`;
  collab.start();

  const cachedDashBooks = store?.getState?.()?.dashboard?.books;
  if (Array.isArray(cachedDashBooks) && cachedDashBooks.length > 0) {
    state.books = normalizeBooksList(cachedDashBooks);
    if (!state.slug && state.books.length > 0) {
      const translatedBook = state.books.find(
        (b) => b.has_translation || b.artifacts?.has_translated || Number(b.translated_count) > 0
      );
      state.slug = (translatedBook || state.books[0]).slug;
    }
    state.bookTitle = resolveBookTitle();
  }

  if (state.slug) {
    if (typeof store?.setSelectedSlug === "function") {
      store.setSelectedSlug(state.slug);
    }
    if (state.books.length === 0) {
      loadBooks().catch(() => {});
    }
    const libPromise = loadLibraryState();
    await Promise.all([libPromise, loadBookChapters(libPromise)]);
  } else {
    await loadBooks();
    if (!state.disposed && state.slug) {
      const libPromise = loadLibraryState();
      await Promise.all([libPromise, loadBookChapters(libPromise)]);
    }
  }
  if (!state.disposed) {
    renderUI();
    collab.sendPresenceHeartbeat(false);
  }

  return () => {
    state.disposed = true;
    clearPrefetchTimer();
    chapterDetailCache.clear();
    collab.dispose();
    tts.dispose();
    selection.dispose();
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("scroll", updateReadProgressBar);
    document.removeEventListener("selectionchange", selection.onDocSelectionChange);
    document.removeEventListener("mousedown", selection.onDocMouseDown);
  };
}
