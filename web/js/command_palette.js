/**
 * LoreLock Studio v4.0 — Global Command Palette (Ctrl/Cmd+K)
 */

import { apiGet, escapeHtml } from "./api.js";

const STUDIO_VIEWS = [
  {
    id: "view:library",
    group: "Views",
    title: "Library",
    subtitle: "My books, budget KPIs, and workspace overview",
    badge: "View",
    hash: "#/library",
    keywords: "library overview kpi home studio books dashboard",
  },
  {
    id: "view:import",
    group: "Views",
    title: "Import Raw Novel (BYO)",
    subtitle: "Upload TXT/EPUB/PDF/DOCX/ZIP or paste raw chapters",
    badge: "View",
    hash: "#/library?tab=import",
    keywords: "import upload txt epub pdf docx paste new novel acquire",
  },
  {
    id: "view:analytics",
    group: "Views",
    title: "Spend & Search",
    subtitle: "QA heatmaps, cost breakdowns, and full-text corpus search",
    badge: "View",
    hash: "#/library?tab=analytics",
    keywords: "heatmap search analytics stats cost insights spend",
  },
  {
    id: "view:pipeline",
    group: "Views",
    title: "Translate Pipeline",
    subtitle: "Cost estimation and Pass 1 / Pass 2 translation runs",
    badge: "View",
    hash: "#/pipeline",
    keywords: "translate pass1 pass2 estimator cost pipeline",
  },
  {
    id: "view:audit",
    group: "Views",
    title: "QA Audit",
    subtitle: "Quality assurance checks, diffs, and calque audits",
    badge: "View",
    hash: "#/pipeline?tab=audit",
    keywords: "qa check diff calque audit verification",
  },
  {
    id: "view:jobs",
    group: "Views",
    title: "Jobs & Logs",
    subtitle: "Background queue, live job logs, and SSE status",
    badge: "View",
    hash: "#/pipeline?tab=jobs",
    keywords: "queue worker logs stream jobs",
  },
  {
    id: "view:bible",
    group: "Views",
    title: "Story Bible",
    subtitle: "Characters, terms, genre starter packs, and safe glossaries",
    badge: "View",
    hash: "#/bible",
    keywords: "glossary characters lore terminology starter packs bible",
  },
  {
    id: "view:reader",
    group: "Views",
    title: "Bilingual Reader & Audiobooks",
    subtitle: "Side-by-side reader, EPUB export, and neural audiobooks",
    badge: "View",
    hash: "#/reader",
    keywords: "read chapters bilingual chinese english tts audiobook reader",
  },
  {
    id: "view:settings",
    group: "Views",
    title: "Settings & Calques",
    subtitle: "API keys, calque dictionary, and studio preferences",
    badge: "View",
    hash: "#/settings",
    keywords: "config theme calques settings preferences api keys",
  },
];

function normalizeBooks(rawList) {
  if (!Array.isArray(rawList)) return [];
  return rawList
    .map((item) => {
      const meta = item?.meta || {};
      const slug = String(item?.slug || meta.slug || "").trim();
      const enTitle = String(item?.enTitle || item?.en_title || meta.en_title || slug).trim();
      const zhTitle = String(item?.zhTitle || item?.zh_title || meta.zh_title || "").trim();
      const author = String(item?.author || meta.author || "").trim();
      const genre = String(item?.genre || meta.genre || "").trim();
      return { slug, enTitle, zhTitle, author, genre };
    })
    .filter((b) => b.slug);
}

function buildBookItems(books, hasQuery, isSimpleMode = false) {
  const items = [];
  for (const book of books) {
    const enc = encodeURIComponent(book.slug);
    const metaSubtitle = [book.zhTitle, book.author, book.genre].filter(Boolean).join(" · ") || book.slug;
    const baseKeywords = `${book.slug} ${book.enTitle} ${book.zhTitle} ${book.author} ${book.genre}`;

    items.push({
      id: `book:reader:${book.slug}`,
      group: "Books",
      title: book.enTitle,
      subtitle: metaSubtitle,
      badge: isSimpleMode ? "Read" : "Reader",
      hash: isSimpleMode ? `#/simple/book/${enc}/read` : `#/reader/${enc}`,
      keywords: `${baseKeywords} read reader chapters`,
    });

    if (hasQuery) {
      items.push({
        id: `book:bible:${book.slug}`,
        group: "Books",
        title: `${book.enTitle} — Story Bible`,
        subtitle: book.zhTitle ? `${book.zhTitle} · Glossary & Lore` : `${book.slug} · Glossary & Lore`,
        badge: isSimpleMode ? "Names" : "Bible",
        hash: isSimpleMode ? `#/simple/book/${enc}/glossary` : `#/bible/${enc}`,
        keywords: `${baseKeywords} story bible glossary lore characters names`,
      });
      items.push({
        id: `book:pipeline:${book.slug}`,
        group: "Books",
        title: `${book.enTitle} — Pipeline`,
        subtitle: book.zhTitle ? `${book.zhTitle} · Translate & Estimate` : `${book.slug} · Translate & Estimate`,
        badge: isSimpleMode ? "Translate" : "Pipeline",
        hash: isSimpleMode ? `#/simple/book/${enc}/translate` : `#/pipeline/${enc}`,
        keywords: `${baseKeywords} pipeline translate estimate run`,
      });
    }
  }
  return items;
}

function matchesTokens(item, tokens) {
  if (!tokens.length) return true;
  const haystack = `${item.title} ${item.subtitle || ""} ${item.badge || ""} ${item.keywords || ""}`.toLowerCase();
  return tokens.every((tok) => haystack.includes(tok));
}

function normalizeSearchHit(hit, idx, fallbackQuery, isSimpleMode = false) {
  const slug = String(hit?.slug || hit?.book_slug || hit?.book || "").trim();
  const chapterRaw =
    hit?.chapter_index ?? hit?.chapter ?? hit?.chapter_num ?? hit?.chapter_number ?? hit?.ch;
  const hasChapter =
    chapterRaw !== undefined &&
    chapterRaw !== null &&
    String(chapterRaw).trim() !== "";
  const chapterStr = hasChapter ? String(chapterRaw).trim() : "";

  const kind = String(hit?.kind || hit?.type || hit?.category || "").toLowerCase();
  const isBible =
    kind === "bible" ||
    kind === "glossary" ||
    kind === "entity" ||
    kind === "character" ||
    kind === "hierarchy" ||
    kind === "lore" ||
    kind === "recap" ||
    kind === "term" ||
    (!hasChapter && Boolean(hit?.term || hit?.name || hit?.en_name || hit?.entity || hit?.bible_section));

  let hash = "";
  const rawRoute = typeof hit?.route === "string" && hit.route.trim() ? hit.route : hit?.hash;
  if (typeof rawRoute === "string" && rawRoute.trim()) {
    hash = rawRoute.startsWith("#") ? rawRoute : `#${rawRoute}`;
  } else if (isSimpleMode && slug) {
    hash = isBible
      ? `#/simple/book/${encodeURIComponent(slug)}/glossary`
      : `#/simple/book/${encodeURIComponent(slug)}/read`;
  } else if (isBible && slug) {
    hash = `#/bible/${encodeURIComponent(slug)}`;
  } else if (slug && hasChapter) {
    hash = `#/reader/${encodeURIComponent(slug)}/${encodeURIComponent(chapterStr)}`;
  } else if (slug) {
    hash = `#/bible/${encodeURIComponent(slug)}`;
  } else {
    hash = `#/library?tab=analytics&sub=search&q=${encodeURIComponent(fallbackQuery)}`;
  }

  const bookLabel = hit?.book_title || hit?.en_title || hit?.title || slug;
  const title =
    hit?.label ||
    hit?.chapter_title ||
    hit?.term ||
    hit?.en_name ||
    hit?.name ||
    (hasChapter && bookLabel ? `${bookLabel} · Chapter ${chapterStr}` : bookLabel || "Search Match");

  const snippet =
    hit?.snippet ||
    hit?.excerpt ||
    hit?.text ||
    hit?.match ||
    hit?.description ||
    hit?.en ||
    hit?.zh ||
    [bookLabel, hasChapter ? `Ch. ${chapterStr}` : ""].filter(Boolean).join(" · ");

  const badge = isBible ? "Bible" : hasChapter ? `Ch. ${chapterStr}` : "Match";

  return {
    id: `search:${idx}:${slug}:${chapterStr}:${title}`,
    group: "Search Results",
    title: String(title),
    subtitle: String(snippet || ""),
    badge,
    hash,
    simpleSlug: isSimpleMode && slug && hasChapter ? slug : "",
    simpleChapter: isSimpleMode && slug && hasChapter ? chapterStr : "",
  };
}

function extractSearchList(payload) {
  if (Array.isArray(payload)) return payload;
  if (payload && Array.isArray(payload.results)) return payload.results;
  if (payload && Array.isArray(payload.items)) return payload.items;
  if (payload && Array.isArray(payload.hits)) return payload.hits;
  if (payload && Array.isArray(payload.matches)) return payload.matches;
  return [];
}

/**
 * Mounts the global Ctrl/Cmd+K command palette and returns a cleanup function.
 */
export function initCommandPalette({ getBooks, navigate } = {}) {
  const backdrop = document.createElement("div");
  backdrop.id = "cmd-palette-backdrop";
  backdrop.className = "cmd-backdrop hidden";
  backdrop.setAttribute("aria-hidden", "true");
  backdrop.innerHTML = `
    <div class="cmd-dialog" role="dialog" aria-modal="true" aria-label="Command Palette">
      <div class="cmd-input-wrap">
        <span class="cmd-search-icon" aria-hidden="true">⌕</span>
        <input
          type="search"
          class="cmd-input"
          id="cmd-palette-input"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded="true"
          aria-controls="cmd-palette-list"
          placeholder="Jump to a view, book, chapter, or search corpus (min 2 chars)…"
          autocomplete="off"
          spellcheck="false"
        />
        <kbd class="cmd-kbd">Esc</kbd>
      </div>
      <div class="cmd-results" id="cmd-palette-list" role="listbox" aria-label="Command palette results"></div>
      <div class="cmd-footer">
        <span><kbd class="cmd-kbd">↑</kbd> <kbd class="cmd-kbd">↓</kbd> Navigate</span>
        <span><kbd class="cmd-kbd">↵</kbd> Open</span>
        <span id="cmd-palette-status" class="cmd-status"></span>
      </div>
    </div>
  `;
  document.body.appendChild(backdrop);

  const inputEl = backdrop.querySelector("#cmd-palette-input");
  const resultsEl = backdrop.querySelector("#cmd-palette-list");
  const statusEl = backdrop.querySelector("#cmd-palette-status");

  let isOpen = false;
  let activeIndex = 0;
  let flatItems = [];
  let liveResults = [];
  let isSearching = false;
  let debounceTimer = null;
  let activeAbort = null;
  let lastFocused = null;
  let querySeq = 0;

  function setStatus(text) {
    if (statusEl) statusEl.textContent = text || "";
  }

  function computeItems() {
    const rawQuery = inputEl ? inputEl.value.trim() : "";
    const tokens = rawQuery
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean);
    const isSimpleMode = String(window.location.hash || "").startsWith("#/simple");

    const viewMatches = STUDIO_VIEWS.filter((v) => matchesTokens(v, tokens));
    const books = normalizeBooks(typeof getBooks === "function" ? getBooks() : []);
    const bookItems = buildBookItems(books, tokens.length > 0, isSimpleMode).filter((b) =>
      matchesTokens(b, tokens)
    );

    const combined = [...viewMatches, ...bookItems, ...liveResults];
    return { combined, rawQuery };
  }

  function syncActiveDescendant() {
    if (!inputEl) return;
    if (flatItems.length === 0 || activeIndex < 0 || activeIndex >= flatItems.length) {
      inputEl.removeAttribute("aria-activedescendant");
    } else {
      inputEl.setAttribute("aria-activedescendant", `cmd-palette-opt-${activeIndex}`);
    }
  }

  function renderResults() {
    if (!resultsEl) return;
    const { combined, rawQuery } = computeItems();
    flatItems = combined;

    if (flatItems.length === 0) {
      activeIndex = 0;
      const msg = isSearching
        ? "Searching LoreLock corpus…"
        : rawQuery
        ? `No matches for "${rawQuery}".`
        : "Type to filter views, books, or chapters.";
      resultsEl.innerHTML = `<div class="cmd-empty">${escapeHtml(msg)}</div>`;
      syncActiveDescendant();
      return;
    }

    if (activeIndex < 0) activeIndex = 0;
    if (activeIndex >= flatItems.length) activeIndex = flatItems.length - 1;

    let html = "";
    let lastGroup = "";
    flatItems.forEach((item, idx) => {
      if (item.group !== lastGroup) {
        lastGroup = item.group;
        html += `<div class="cmd-group-label">${escapeHtml(lastGroup)}</div>`;
      }
      const isActive = idx === activeIndex;
      html += `
        <button
          type="button"
          id="cmd-palette-opt-${idx}"
          class="cmd-item${isActive ? " active" : ""}"
          role="option"
          aria-selected="${isActive ? "true" : "false"}"
          data-cmd-index="${idx}"
        >
          <span class="cmd-item-main">
            <span class="cmd-item-title">${escapeHtml(item.title)}</span>
            ${
              item.subtitle
                ? `<span class="cmd-item-sub">${escapeHtml(item.subtitle)}</span>`
                : ""
            }
          </span>
          <span class="badge badge-muted cmd-item-badge">${escapeHtml(item.badge || "")}</span>
        </button>
      `;
    });

    resultsEl.innerHTML = html;
    syncActiveDescendant();

    const activeEl = resultsEl.querySelector(`.cmd-item[data-cmd-index="${activeIndex}"]`);
    if (activeEl) {
      activeEl.scrollIntoView({ block: "nearest" });
    }
  }

  function updateActiveClass() {
    if (!resultsEl) return;
    const buttons = resultsEl.querySelectorAll(".cmd-item");
    buttons.forEach((btn) => {
      const idx = Number(btn.dataset.cmdIndex);
      const isActive = idx === activeIndex;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-selected", isActive ? "true" : "false");
      if (isActive) {
        btn.scrollIntoView({ block: "nearest" });
      }
    });
    syncActiveDescendant();
  }

  function cancelPendingSearch() {
    if (debounceTimer) {
      window.clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    if (activeAbort) {
      activeAbort.abort();
      activeAbort = null;
    }
    isSearching = false;
  }

  function open() {
    if (isOpen) return;
    isOpen = true;
    lastFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    backdrop.classList.remove("hidden");
    backdrop.setAttribute("aria-hidden", "false");
    if (inputEl) inputEl.setAttribute("aria-expanded", "true");
    activeIndex = 0;
    liveResults = [];
    setStatus("");
    renderResults();
    window.requestAnimationFrame(() => {
      if (inputEl) {
        inputEl.focus();
        inputEl.select();
      }
    });
  }

  function close({ restoreFocus = true } = {}) {
    if (!isOpen) return;
    isOpen = false;
    cancelPendingSearch();
    backdrop.classList.add("hidden");
    backdrop.setAttribute("aria-hidden", "true");
    if (inputEl) {
      inputEl.setAttribute("aria-expanded", "false");
      inputEl.removeAttribute("aria-activedescendant");
    }
    if (
      restoreFocus &&
      lastFocused &&
      lastFocused.isConnected &&
      typeof lastFocused.focus === "function"
    ) {
      lastFocused.focus();
    }
    lastFocused = null;
  }

  function activateIndex(idx) {
    const item = flatItems[idx];
    if (!item) return;
    if (item.simpleSlug && item.simpleChapter) {
      try {
        window.localStorage.setItem(`lorelock.simple.ch.${item.simpleSlug}`, String(item.simpleChapter));
      } catch {
        // ignore
      }
    }
    close({ restoreFocus: false });
    if (typeof navigate === "function") {
      navigate(item.hash);
    } else if (item.hash) {
      window.location.hash = item.hash;
    }
  }

  function scheduleLiveSearch(query) {
    cancelPendingSearch();
    const trimmed = query.trim();
    const seq = ++querySeq;

    if (trimmed.length < 2) {
      liveResults = [];
      setStatus("");
      renderResults();
      return;
    }

    isSearching = true;
    setStatus("Searching…");

    debounceTimer = window.setTimeout(async () => {
      const controller = new AbortController();
      activeAbort = controller;
      try {
        const payload = await apiGet(
          `/api/search?q=${encodeURIComponent(trimmed)}&limit=12`,
          { signal: controller.signal }
        );
        if (seq !== querySeq) return;
        const hits = extractSearchList(payload);
        const isSimpleMode = String(window.location.hash || "").startsWith("#/simple");
        liveResults = hits.map((hit, idx) => normalizeSearchHit(hit, idx, trimmed, isSimpleMode));
        setStatus(liveResults.length ? `${liveResults.length} corpus hit${liveResults.length === 1 ? "" : "s"}` : "");
      } catch (err) {
        if (err?.name === "AbortError") return;
        if (seq !== querySeq) return;
        liveResults = [];
        setStatus("");
      } finally {
        if (seq === querySeq) {
          isSearching = false;
          activeAbort = null;
          renderResults();
        }
      }
    }, 180);
  }

  const handleInput = () => {
    activeIndex = 0;
    const val = inputEl ? inputEl.value : "";
    renderResults();
    scheduleLiveSearch(val);
  };

  const handleResultsClick = (event) => {
    const btn = event.target.closest(".cmd-item");
    if (!btn) return;
    const idx = Number(btn.dataset.cmdIndex);
    if (Number.isInteger(idx)) {
      activateIndex(idx);
    }
  };

  const handleResultsFocus = (event) => {
    const btn = event.target?.closest?.(".cmd-item");
    if (!btn) return;
    const idx = Number(btn.dataset.cmdIndex);
    if (Number.isInteger(idx) && idx !== activeIndex) {
      activeIndex = idx;
      updateActiveClass();
    }
  };

  const handleBackdropClick = (event) => {
    if (event.target === backdrop) {
      close();
    }
  };

  const handleKeyDown = (event) => {
    const isModK = (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k";
    if (isModK) {
      event.preventDefault();
      if (isOpen) {
        close();
      } else {
        open();
      }
      return;
    }

    if (!isOpen) return;

    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }

    if (event.key === "Tab") {
      const dialogEl = backdrop.querySelector(".cmd-dialog");
      const focusables = dialogEl
        ? Array.from(
            dialogEl.querySelectorAll(
              'input:not([disabled]), button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])'
            )
          ).filter((el) => {
            if (!(el instanceof HTMLElement)) return false;
            const style = window.getComputedStyle(el);
            return style.display !== "none" && style.visibility !== "hidden";
          })
        : [];
      if (focusables.length === 0) {
        event.preventDefault();
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const active = document.activeElement;
      if (event.shiftKey) {
        if (active === first || !dialogEl.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last || !dialogEl.contains(active)) {
        event.preventDefault();
        first.focus();
      }
      return;
    }

    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (flatItems.length > 0) {
        activeIndex = (activeIndex + 1) % flatItems.length;
        updateActiveClass();
      }
      return;
    }

    if (event.key === "ArrowUp") {
      event.preventDefault();
      if (flatItems.length > 0) {
        activeIndex = (activeIndex - 1 + flatItems.length) % flatItems.length;
        updateActiveClass();
      }
      return;
    }

    if (event.key === "Enter") {
      if (flatItems.length > 0) {
        event.preventDefault();
        activateIndex(activeIndex);
      }
    }
  };

  const handleTriggerClick = () => {
    if (isOpen) {
      close();
    } else {
      open();
    }
  };

  if (inputEl) inputEl.addEventListener("input", handleInput);
  if (resultsEl) {
    resultsEl.addEventListener("click", handleResultsClick);
    resultsEl.addEventListener("focusin", handleResultsFocus);
  }
  backdrop.addEventListener("click", handleBackdropClick);
  window.addEventListener("keydown", handleKeyDown, true);

  const triggerBtn = document.getElementById("cmd-palette-btn");
  if (triggerBtn) {
    triggerBtn.addEventListener("click", handleTriggerClick);
  }

  return () => {
    cancelPendingSearch();
    if (inputEl) inputEl.removeEventListener("input", handleInput);
    if (resultsEl) {
      resultsEl.removeEventListener("click", handleResultsClick);
      resultsEl.removeEventListener("focusin", handleResultsFocus);
    }
    backdrop.removeEventListener("click", handleBackdropClick);
    window.removeEventListener("keydown", handleKeyDown, true);
    if (triggerBtn) triggerBtn.removeEventListener("click", handleTriggerClick);
    if (backdrop.parentNode) backdrop.remove();
  };
}
