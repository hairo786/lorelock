/**
 * LoreLock Studio v4.0 — Factory Economics, Character Matrix & Global Search
 */

import {
  apiGet,
  escapeHtml,
  formatNumber,
  formatUsd,
  showToast,
} from "../api.js";
import { store } from "../state.js";

function ensureStyles() {
  if (document.getElementById("lorelock-analytics-styles")) return;
  const style = document.createElement("style");
  style.id = "lorelock-analytics-styles";
  style.textContent = `
    .an-stack {
      display: flex;
      flex-direction: column;
      gap: 18px;
    }
    .an-qa-bar {
      display: flex;
      width: 100%;
      height: 14px;
      border-radius: var(--radius-pill);
      overflow: hidden;
      background: var(--bg-elevated);
      border: 1px solid var(--border-subtle);
    }
    .an-qa-seg-first { background: var(--status-pass); }
    .an-qa-seg-healed { background: var(--accent-blue); }
    .an-qa-seg-flagged { background: var(--status-fail); }
    .an-qa-legend {
      display: flex;
      flex-wrap: wrap;
      gap: 16px;
      font-size: 12px;
      color: var(--text-secondary);
    }
    .an-legend-dot {
      display: inline-block;
      width: 9px;
      height: 9px;
      border-radius: 50%;
      margin-right: 6px;
    }
    .an-heatmap-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 12px;
    }
    .an-heatmap-table th,
    .an-heatmap-table td {
      padding: 6px 8px;
      border-bottom: 1px solid var(--border-subtle);
      vertical-align: middle;
    }
    .an-heatmap-bins-cell {
      min-width: 280px;
    }
    .an-bin-grid {
      display: grid;
      grid-template-columns: repeat(20, minmax(10px, 1fr));
      gap: 2px;
      align-items: center;
    }
    .an-bin-cell {
      position: relative;
      height: 18px;
      border-radius: 3px;
      background: var(--bg-elevated);
      border: 1px solid var(--border-subtle);
      overflow: hidden;
    }
    .an-bin-fill {
      position: absolute;
      inset: 0;
      background: var(--accent-gold);
    }
    .an-search-result {
      padding: 13px 15px;
      border-radius: var(--radius-md);
      background: var(--bg-elevated);
      border: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      gap: 7px;
      transition: border-color 0.15s ease;
    }
    .an-search-result:hover {
      border-color: var(--border-strong);
    }
    .an-search-snippet {
      font-size: 13px;
      color: var(--text-secondary);
      line-height: 1.55;
      word-break: break-word;
    }
    .an-search-snippet mark {
      background: var(--accent-gold-dim);
      color: var(--accent-gold);
      padding: 0 3px;
      border-radius: 3px;
      font-weight: 600;
    }
  `;
  document.head.appendChild(style);
}

function normalizeBooksList(booksPayload, dashboardPayload) {
  const raw = Array.isArray(booksPayload)
    ? booksPayload
    : Array.isArray(booksPayload?.books)
    ? booksPayload.books
    : Array.isArray(dashboardPayload?.books)
    ? dashboardPayload.books
    : [];

  return raw
    .map((item) => {
      const meta = item.meta || {};
      const slug = item.slug || meta.slug || "";
      return {
        slug,
        enTitle: item.en_title || meta.en_title || slug,
        zhTitle: item.zh_title || meta.zh_title || "",
        genre: item.genre || meta.genre || "Unknown",
      };
    })
    .filter((b) => b.slug);
}

function highlightSnippet(text, query) {
  const safe = escapeHtml(text || "");
  const q = String(query || "").trim();
  if (!q) return safe;
  try {
    const escaped = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const re = new RegExp(`(${escaped})`, "gi");
    return safe.replace(re, "<mark>$1</mark>");
  } catch {
    return safe;
  }
}

function extractEconomics(data) {
  const summary = data?.summary || data?.totals || data?.kpis || data || {};
  const totalSpend = Number(
    summary.total_spend_usd ?? summary.cumulative_spend_usd ?? summary.total_usd ?? 0
  );
  const avgCost100k = Number(
    summary.avg_cost_per_100k_words ??
      summary.cost_per_100k_words ??
      data?.avg_cost_per_100k_words ??
      0
  );
  const avgCostChapter = Number(
    summary.avg_cost_per_chapter ??
      summary.cost_per_chapter ??
      data?.avg_cost_per_chapter ??
      0
  );
  const totalWords = Number(
    summary.total_english_words ?? summary.english_words ?? data?.total_english_words ?? 0
  );
  const totalChapters = Number(
    summary.total_chapters ?? summary.chapters_count ?? data?.total_chapters ?? 0
  );

  const auditPass = Number(
    summary.audit_pass_count ?? summary.audit_pass ?? data?.audit?.pass ?? 0
  );
  const auditFail = Number(
    summary.audit_fail_count ?? summary.audit_fail ?? data?.audit?.fail ?? 0
  );
  const auditTotal = auditPass + auditFail;
  const auditPassRate =
    summary.audit_pass_rate_pct ??
    (auditTotal > 0 ? (auditPass / auditTotal) * 100 : null);

  const qa = data?.qa_distribution || data?.qa_breakdown || data?.qa || summary?.qa_breakdown || {};
  const firstTry = Number(qa.passed_first_try ?? qa.first_try ?? qa.first_try_count ?? summary.qa_first_try ?? 0);
  const autoHealed = Number(qa.auto_healed ?? qa.healed ?? qa.auto_healed_count ?? summary.qa_auto_healed ?? 0);
  const flagged = Number(qa.flagged ?? qa.failed ?? qa.flagged_count ?? summary.qa_flagged ?? 0);
  const qaTotal = firstTry + autoHealed + flagged;

  const firstTryPct =
    qa.first_try_pct ?? (qaTotal > 0 ? (firstTry / qaTotal) * 100 : 0);
  const autoHealedPct =
    qa.auto_healed_pct ?? (qaTotal > 0 ? (autoHealed / qaTotal) * 100 : 0);
  const flaggedPct =
    qa.flagged_pct ?? (qaTotal > 0 ? (flagged / qaTotal) * 100 : 0);

  const rawGenres = data?.genres || data?.genre_breakdown || data?.by_genre || [];
  const genres = Array.isArray(rawGenres)
    ? rawGenres
    : Object.entries(rawGenres || {}).map(([genre, val]) => ({ genre, ...(val || {}) }));

  const rawBooks =
    data?.books || data?.leaderboard || data?.per_book || data?.cost_efficiency || [];
  const books = Array.isArray(rawBooks)
    ? rawBooks
    : Object.entries(rawBooks || {}).map(([slug, val]) => ({ slug, ...(val || {}) }));

  return {
    totalSpend,
    avgCost100k,
    avgCostChapter,
    totalWords,
    totalChapters,
    auditPass,
    auditFail,
    auditPassRate,
    firstTry,
    autoHealed,
    flagged,
    qaTotal,
    firstTryPct,
    autoHealedPct,
    flaggedPct,
    genres,
    books,
  };
}

function normalizeSearchResults(payload) {
  if (!payload) return [];
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload.results)) return payload.results;
  if (Array.isArray(payload.matches)) return payload.matches;

  const out = [];
  for (const [scopeKey, list] of [
    ["bible", payload.bible],
    ["translations", payload.translations],
    ["raw", payload.raw],
  ]) {
    if (Array.isArray(list)) {
      for (const item of list) {
        out.push({ ...(item || {}), scope: item?.scope || item?.type || scopeKey });
      }
    }
  }
  return out;
}

export async function render(container, params) {
  ensureStyles();

  let disposed = false;
  const queryTab = String(params?.query?.get("tab") || "").toLowerCase();
  let activeTab = ["economics", "characters", "search"].includes(queryTab)
    ? queryTab
    : "economics";

  let booksList = normalizeBooksList(null, store.getState().dashboard);
  let selectedBookSlug =
    params?.query?.get("slug") ||
    params?.slug ||
    store.getSelectedSlug() ||
    booksList[0]?.slug ||
    "";

  // Economics state
  let econLoading = false;
  let econError = "";
  let econData = null;
  let leaderboardSort = "cost_per_100k"; // cost_per_100k | total_usd | words

  // Character analytics state
  let charLoading = false;
  let charError = "";
  let charData = null;

  // Global search state
  let searchQuery = params?.query?.get("q") || "";
  let searchScope = params?.query?.get("scope") || "all";
  let searchBookFilter = params?.query?.get("book") || "";
  let searchLoading = false;
  let searchError = "";
  let searchResults = null;

  async function ensureBooksList() {
    try {
      const res = await apiGet("/api/books");
      if (disposed) return;
      const list = normalizeBooksList(res, store.getState().dashboard);
      if (list.length > 0) booksList = list;
    } catch {
      booksList = normalizeBooksList(null, store.getState().dashboard);
    }
    if (!selectedBookSlug && booksList.length > 0) {
      selectedBookSlug = booksList[0].slug;
    }
  }

  async function loadEconomics() {
    econLoading = true;
    econError = "";
    renderView();
    try {
      const res = await apiGet("/api/analytics");
      if (disposed) return;
      econData = res || {};
    } catch (err) {
      if (disposed) return;
      econError = err.message || "Failed to load factory economics.";
    } finally {
      if (!disposed) {
        econLoading = false;
        renderView();
      }
    }
  }

  async function loadCharacterAnalytics(slug) {
    if (!slug) {
      charData = null;
      charError = "";
      renderView();
      return;
    }
    charLoading = true;
    charError = "";
    renderView();
    try {
      const res = await apiGet(`/api/books/${encodeURIComponent(slug)}/analytics`);
      if (disposed) return;
      charData = res || {};
    } catch (err) {
      if (disposed) return;
      charData = null;
      charError = err.message || "Failed to load character analytics.";
    } finally {
      if (!disposed) {
        charLoading = false;
        renderView();
      }
    }
  }

  async function runGlobalSearch() {
    const q = searchQuery.trim();
    if (!q) {
      showToast("Enter a search term first.", "warn");
      return;
    }
    searchLoading = true;
    searchError = "";
    renderView();

    try {
      const qs = new URLSearchParams({
        q,
        scope: searchScope || "all",
      });
      if (searchBookFilter) {
        qs.set("slug", searchBookFilter);
      }
      const res = await apiGet(`/api/search?${qs.toString()}`);
      if (disposed) return;
      searchResults = normalizeSearchResults(res);
    } catch (err) {
      if (disposed) return;
      searchResults = null;
      searchError = err.message || "Search failed.";
    } finally {
      if (!disposed) {
        searchLoading = false;
        renderView();
      }
    }
  }

  function renderEconomicsTab() {
    if (econLoading) {
      return `
        <div class="card loading-pane">
          <span class="spinner"></span>
          <span>Computing factory economics…</span>
        </div>
      `;
    }
    if (econError && !econData) {
      return `
        <div class="card empty-state">
          <h3>Could not load factory economics</h3>
          <p class="text-secondary">${escapeHtml(econError)}</p>
          <button type="button" class="btn btn-primary btn-sm" id="an-econ-retry">Retry</button>
        </div>
      `;
    }

    const e = extractEconomics(econData || {});
    const sortedBooks = [...e.books].sort((a, b) => {
      if (leaderboardSort === "total_usd") {
        return Number(b.total_usd || 0) - Number(a.total_usd || 0);
      }
      if (leaderboardSort === "words") {
        return Number(b.english_words || 0) - Number(a.english_words || 0);
      }
      const ca = Number(a.cost_per_100k_words ?? a.avg_cost_per_100k_words ?? 999999);
      const cb = Number(b.cost_per_100k_words ?? b.avg_cost_per_100k_words ?? 999999);
      return ca - cb;
    });

    const ratioText =
      e.auditPassRate !== null && e.auditPassRate !== undefined
        ? `${Number(e.auditPassRate).toFixed(0)}% Pass`
        : "N/A";

    return `
      <div class="an-stack">
        <div class="toolbar" style="margin-bottom:0;">
          <div class="text-secondary" style="font-size:13px;">
            Cross-library spend, efficiency telemetry, and QA healing distribution.
          </div>
          <div class="btn-group">
            <button type="button" class="btn btn-secondary btn-sm" id="an-econ-refresh">Refresh</button>
            <a href="/api/analytics/export.csv" download="lorelock_analytics.csv" class="btn btn-primary btn-sm">
              Download CSV
            </a>
          </div>
        </div>

        <section class="kpi-grid" style="margin-bottom:0;">
          <div class="kpi-card">
            <span class="kpi-label">Total Spend USD</span>
            <span class="kpi-value text-gold">${formatUsd(e.totalSpend)}</span>
            <span class="kpi-sub">${formatNumber(e.books.length)} tracked books</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Avg Cost / 100k Words</span>
            <span class="kpi-value">${formatUsd(e.avgCost100k)}</span>
            <span class="kpi-sub">Normalized translation efficiency</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Avg Cost / Chapter</span>
            <span class="kpi-value">${formatUsd(e.avgCostChapter)}</span>
            <span class="kpi-sub">${formatNumber(e.totalChapters)} total chapters</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Total English Words</span>
            <span class="kpi-value">${formatNumber(e.totalWords)}</span>
            <span class="kpi-sub">Translated manuscript output</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Audit Pass / Fail</span>
            <span class="kpi-value">
              <span class="text-pass">${formatNumber(e.auditPass)}</span>
              <span class="text-muted">/</span>
              <span class="text-fail">${formatNumber(e.auditFail)}</span>
            </span>
            <span class="kpi-sub">${escapeHtml(ratioText)}</span>
          </div>
        </section>

        <section class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">QA Outcome Breakdown</h2>
              <p class="text-muted" style="font-size:12px; margin-top:2px;">
                First-try clean translations vs auto-healed chapters vs flagged chapters requiring review.
              </p>
            </div>
            <span class="badge badge-muted font-mono">${formatNumber(e.qaTotal)} chapters evaluated</span>
          </div>
          <div class="card-body">
            <div class="an-qa-bar" role="img" aria-label="QA First-Try vs Auto-Healed vs Flagged breakdown">
              <div class="an-qa-seg-first" style="width:${Math.max(0, e.firstTryPct)}%;" title="First-Try: ${e.firstTryPct.toFixed(1)}%"></div>
              <div class="an-qa-seg-healed" style="width:${Math.max(0, e.autoHealedPct)}%;" title="Auto-Healed: ${e.autoHealedPct.toFixed(1)}%"></div>
              <div class="an-qa-seg-flagged" style="width:${Math.max(0, e.flaggedPct)}%;" title="Flagged: ${e.flaggedPct.toFixed(1)}%"></div>
            </div>
            <div class="an-qa-legend">
              <span><span class="an-legend-dot" style="background:var(--status-pass);"></span><strong>First-Try:</strong> ${formatNumber(e.firstTry)} (${e.firstTryPct.toFixed(1)}%)</span>
              <span><span class="an-legend-dot" style="background:var(--accent-blue);"></span><strong>Auto-Healed:</strong> ${formatNumber(e.autoHealed)} (${e.autoHealedPct.toFixed(1)}%)</span>
              <span><span class="an-legend-dot" style="background:var(--status-fail);"></span><strong>Flagged:</strong> ${formatNumber(e.flagged)} (${e.flaggedPct.toFixed(1)}%)</span>
            </div>
          </div>
        </section>

        <section class="card">
          <div class="card-header">
            <h2 class="card-title">Genre Breakdown</h2>
            <span class="badge badge-muted">${e.genres.length} genres</span>
          </div>
          ${
            e.genres.length === 0
              ? `<div class="text-muted" style="font-size:13px;">No genre analytics data available yet.</div>`
              : `
                <div class="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Genre</th>
                        <th class="numeric">Books</th>
                        <th class="numeric">Chapters</th>
                        <th class="numeric">English Words</th>
                        <th class="numeric">Total Spend</th>
                        <th class="numeric">Avg / 100k Words</th>
                        <th class="numeric">Audit Pass %</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${e.genres
                        .map((g) => {
                          const passPct = g.audit_pass_rate_pct ?? g.avg_pass_rate ?? g.pass_rate_pct;
                          const gWords = Number(g.english_words ?? 0);
                          const gUsd = Number(g.total_spend_usd ?? g.total_usd ?? 0);
                          const gPer100k =
                            g.avg_cost_per_100k_words ??
                            g.cost_per_100k_words ??
                            (gWords > 0 ? (gUsd / gWords) * 100000 : 0);
                          return `
                            <tr>
                              <td><strong>${escapeHtml(g.genre || "Unknown")}</strong></td>
                              <td class="numeric">${formatNumber(g.books_count ?? g.books ?? 0)}</td>
                              <td class="numeric">${formatNumber(g.chapters_count ?? g.chapters ?? 0)}</td>
                              <td class="numeric">${formatNumber(gWords)}</td>
                              <td class="numeric text-gold">${formatUsd(gUsd)}</td>
                              <td class="numeric">${formatUsd(gPer100k)}</td>
                              <td class="numeric">${passPct !== undefined && passPct !== null ? `${Number(passPct).toFixed(1)}%` : "—"}</td>
                            </tr>
                          `;
                        })
                        .join("")}
                    </tbody>
                  </table>
                </div>
              `
          }
        </section>

        <section class="card">
          <div class="card-header">
            <h2 class="card-title">Per-Book Cost Efficiency Leaderboard</h2>
            <div class="chip-group">
              <button type="button" class="chip ${leaderboardSort === "cost_per_100k" ? "active" : ""}" data-econ-sort="cost_per_100k">$/100k Words</button>
              <button type="button" class="chip ${leaderboardSort === "total_usd" ? "active" : ""}" data-econ-sort="total_usd">Total Spend</button>
              <button type="button" class="chip ${leaderboardSort === "words" ? "active" : ""}" data-econ-sort="words">Word Count</button>
            </div>
          </div>
          ${
            sortedBooks.length === 0
              ? `<div class="text-muted" style="font-size:13px;">No books with translation metrics yet.</div>`
              : `
                <div class="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Book</th>
                        <th>Genre</th>
                        <th class="numeric">Chapters</th>
                        <th class="numeric">English Words</th>
                        <th class="numeric">Total Spend</th>
                        <th class="numeric">$ / 100k Words</th>
                        <th class="numeric">$ / Chapter</th>
                        <th>Audit</th>
                        <th>Inspect</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${sortedBooks
                        .map((b, idx) => {
                          const slug = b.slug || "";
                          const slugEnc = encodeURIComponent(slug);
                          const auditStatus = String(b.audit_status || b.audit?.status || "").toUpperCase();
                          const auditCls =
                            auditStatus === "PASS"
                              ? "badge-pass"
                              : auditStatus === "FAIL"
                              ? "badge-fail"
                              : "badge-muted";
                          return `
                            <tr>
                              <td class="numeric text-muted">${idx + 1}</td>
                              <td>
                                <a href="#/pipeline/${slugEnc}" style="font-weight:600;">${escapeHtml(b.en_title || b.title || slug)}</a>
                                ${b.zh_title ? `<div class="text-muted cjk" style="font-size:11px;">${escapeHtml(b.zh_title)}</div>` : ""}
                              </td>
                              <td><span class="badge badge-muted">${escapeHtml(b.genre || "Unknown")}</span></td>
                              <td class="numeric">${formatNumber(b.chapters_count ?? b.chapters ?? 0)}</td>
                              <td class="numeric">${formatNumber(b.english_words ?? 0)}</td>
                              <td class="numeric text-gold">${formatUsd(b.total_usd ?? b.total_spend_usd ?? 0)}</td>
                              <td class="numeric">${formatUsd(b.cost_per_100k_words ?? b.avg_cost_per_100k_words ?? 0)}</td>
                              <td class="numeric">${formatUsd(b.cost_per_chapter ?? b.avg_cost_per_chapter ?? 0)}</td>
                              <td><span class="badge ${auditCls}">${escapeHtml(auditStatus || "N/A")}</span></td>
                              <td>
                                <button type="button" class="btn btn-ghost btn-sm" data-open-char-slug="${escapeHtml(slug)}">
                                  Characters
                                </button>
                              </td>
                            </tr>
                          `;
                        })
                        .join("")}
                    </tbody>
                  </table>
                </div>
              `
          }
        </section>
      </div>
    `;
  }

  function renderCharactersTab() {
    const optionsHtml = booksList.length
      ? booksList
          .map((b) => {
            const label = b.zhTitle ? `${b.enTitle} (${b.zhTitle})` : b.enTitle;
            return `<option value="${escapeHtml(b.slug)}" ${b.slug === selectedBookSlug ? "selected" : ""}>${escapeHtml(label)}</option>`;
          })
          .join("")
      : `<option value="">No books available</option>`;

    const rawChars =
      charData?.characters ||
      charData?.heatmap ||
      charData?.character_heatmap ||
      [];
    const characters = Array.isArray(rawChars) ? rawChars.slice(0, 20) : [];

    let globalMaxBin = 1;
    for (const ch of characters) {
      const bins = Array.isArray(ch.heatmap)
        ? ch.heatmap
        : Array.isArray(ch.bins)
        ? ch.bins
        : Array.isArray(ch.arc_bins)
        ? ch.arc_bins
        : Array.isArray(ch.progression)
        ? ch.progression
        : [];
      for (const v of bins) {
        const num = Number(typeof v === "object" ? v?.count ?? v?.mentions ?? 0 : v || 0);
        if (num > globalMaxBin) globalMaxBin = num;
      }
    }

    const rawCo =
      charData?.co_occurrences ||
      charData?.cooccurrences ||
      charData?.relationships ||
      charData?.edges ||
      [];
    const coOccurrences = Array.isArray(rawCo) ? rawCo : [];
    const maxShared = Math.max(
      1,
      ...coOccurrences.map((c) => Number(c.shared_chapters ?? c.count ?? c.weight ?? 0))
    );

    return `
      <div class="an-stack">
        <section class="toolbar" style="margin-bottom:0;">
          <div class="toolbar-group">
            <label class="form-label" for="an-char-book-select" style="margin:0;">Select Book</label>
            <select id="an-char-book-select" class="select" style="width:auto; min-width:260px;">
              ${optionsHtml}
            </select>
          </div>
          <div class="btn-group">
            ${
              selectedBookSlug
                ? `<a href="#/bible/${encodeURIComponent(selectedBookSlug)}" class="btn btn-secondary btn-sm">Open Story Bible</a>`
                : ""
            }
            <button type="button" class="btn btn-secondary btn-sm" id="an-char-refresh" ${charLoading || !selectedBookSlug ? "disabled" : ""}>
              Refresh
            </button>
          </div>
        </section>

        ${
          !selectedBookSlug
            ? `<div class="card empty-state"><h3>No book selected</h3><p class="text-secondary">Choose a novel with a Story Bible and chapters to view character analytics.</p></div>`
            : charLoading
            ? `<div class="card loading-pane"><span class="spinner"></span><span>Building character appearance matrix…</span></div>`
            : charError
            ? `<div class="card empty-state"><h3>Character analytics unavailable</h3><p class="text-secondary">${escapeHtml(charError)}</p></div>`
            : `
              <section class="card">
                <div class="card-header">
                  <div>
                    <h2 class="card-title">Character Appearance Heatmap (Top ${characters.length} across 20 Story Arc Bins)</h2>
                    <p class="text-muted" style="font-size:12px; margin-top:2px;">
                      Each column represents 5% of total story progression (0% &rarr; 100%). Darker gold indicates higher mention density.
                    </p>
                  </div>
                  <span class="badge badge-gold font-mono">Max ${formatNumber(globalMaxBin)} / bin</span>
                </div>

                ${
                  characters.length === 0
                    ? `<div class="text-muted" style="font-size:13px;">No character mention data found for this book yet.</div>`
                    : `
                      <div class="table-wrap">
                        <table class="an-heatmap-table">
                          <thead>
                            <tr>
                              <th>Character</th>
                              <th>Story Progression (0% &rarr; 100%, 20 &times; 5% bins)</th>
                              <th class="numeric">Mentions</th>
                              <th class="numeric">Chapters</th>
                              <th class="numeric">Span</th>
                            </tr>
                          </thead>
                          <tbody>
                            ${characters
                              .map((ch) => {
                                const enName = ch.en_name || ch.canonical_en || ch.name || ch.en || "Unknown";
                                const zhName = ch.zh_name || ch.zh || "";
                                const role = ch.role || "";
                                const rawBins = Array.isArray(ch.heatmap)
                                  ? ch.heatmap
                                  : Array.isArray(ch.bins)
                                  ? ch.bins
                                  : Array.isArray(ch.arc_bins)
                                  ? ch.arc_bins
                                  : Array.isArray(ch.progression)
                                  ? ch.progression
                                  : [];
                                const bins = Array.from({ length: 20 }, (_, i) => {
                                  const v = rawBins[i];
                                  return Number(typeof v === "object" ? v?.count ?? v?.mentions ?? 0 : v || 0);
                                });
                                const totalMentions =
                                  ch.total_mentions ??
                                  ch.mentions ??
                                  bins.reduce((s, n) => s + n, 0);
                                const chaptersPresent = ch.chapters_present ?? ch.chapter_count ?? 0;
                                const firstCh = ch.first_chapter ?? "—";
                                const lastCh = ch.last_chapter ?? "—";

                                return `
                                  <tr>
                                    <td>
                                      <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                                        <strong>${escapeHtml(enName)}</strong>
                                        ${role ? `<span class="badge badge-muted">${escapeHtml(role)}</span>` : ""}
                                      </div>
                                      ${zhName ? `<div class="text-muted cjk" style="font-size:11px;">${escapeHtml(zhName)}</div>` : ""}
                                    </td>
                                    <td class="an-heatmap-bins-cell">
                                      <div class="an-bin-grid">
                                        ${bins
                                          .map((cnt, idx) => {
                                            const pctStart = idx * 5;
                                            const pctEnd = pctStart + 5;
                                            const alpha =
                                              cnt > 0
                                                ? (0.16 + 0.84 * (cnt / globalMaxBin)).toFixed(3)
                                                : "0";
                                            return `
                                              <div
                                                class="an-bin-cell"
                                                title="${escapeHtml(enName)} · ${pctStart}%-${pctEnd}%: ${formatNumber(cnt)} mentions"
                                              >
                                                ${
                                                  cnt > 0
                                                    ? `<div class="an-bin-fill" style="opacity:${alpha};"></div>`
                                                    : ""
                                                }
                                              </div>
                                            `;
                                          })
                                          .join("")}
                                      </div>
                                    </td>
                                    <td class="numeric">${formatNumber(totalMentions)}</td>
                                    <td class="numeric">${formatNumber(chaptersPresent)}</td>
                                    <td class="numeric" style="white-space:nowrap;">Ch ${escapeHtml(String(firstCh))} &ndash; ${escapeHtml(String(lastCh))}</td>
                                  </tr>
                                `;
                              })
                              .join("")}
                          </tbody>
                        </table>
                      </div>
                    `
                }
              </section>

              <section class="card">
                <div class="card-header">
                  <div>
                    <h2 class="card-title">Top Character Co-Occurrences</h2>
                    <p class="text-muted" style="font-size:12px; margin-top:2px;">
                      Pairs of characters appearing together in the same chapters.
                    </p>
                  </div>
                  <span class="badge badge-muted">${coOccurrences.length} pairs</span>
                </div>

                ${
                  coOccurrences.length === 0
                    ? `<div class="text-muted" style="font-size:13px;">No character co-occurrence pairs recorded yet.</div>`
                    : `
                      <div class="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>Character A</th>
                              <th></th>
                              <th>Character B</th>
                              <th class="numeric">Shared Chapters</th>
                              <th style="width:180px;">Affinity</th>
                            </tr>
                          </thead>
                          <tbody>
                            ${coOccurrences
                              .slice(0, 40)
                              .map((pair) => {
                                const src = pair.source_en || pair.char_a || pair.source || "Unknown";
                                const tgt = pair.target_en || pair.char_b || pair.target || "Unknown";
                                const shared = Number(pair.shared_chapters ?? pair.count ?? pair.weight ?? 0);
                                const pct = Math.max(4, Math.min(100, Math.round((shared / maxShared) * 100)));
                                return `
                                  <tr>
                                    <td><strong>${escapeHtml(src)}</strong></td>
                                    <td class="text-muted" style="text-align:center;">&harr;</td>
                                    <td><strong>${escapeHtml(tgt)}</strong></td>
                                    <td class="numeric text-gold">${formatNumber(shared)}</td>
                                    <td>
                                      <div class="progress-bar">
                                        <div class="progress-fill" style="width:${pct}%;"></div>
                                      </div>
                                    </td>
                                  </tr>
                                `;
                              })
                              .join("")}
                          </tbody>
                        </table>
                      </div>
                    `
                }
              </section>
            `
        }
      </div>
    `;
  }

  function renderSearchTab() {
    const bookOptionsHtml = [
      `<option value="">All Books</option>`,
      ...booksList.map((b) => {
        const label = b.zhTitle ? `${b.enTitle} (${b.zhTitle})` : b.enTitle;
        return `<option value="${escapeHtml(b.slug)}" ${b.slug === searchBookFilter ? "selected" : ""}>${escapeHtml(label)}</option>`;
      }),
    ].join("");

    const results = Array.isArray(searchResults) ? searchResults : [];

    return `
      <div class="an-stack">
        <section class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Global Workspace Search</h2>
              <p class="text-muted" style="font-size:12px; margin-top:2px;">
                Search across Story Bibles, translated English chapters, and raw Chinese manuscripts.
              </p>
            </div>
          </div>

          <form id="an-search-form" class="toolbar" style="margin-bottom:0;">
            <div class="toolbar-group" style="flex:1; min-width:260px;">
              <div class="search-box" style="flex:1; min-width:220px;">
                <input
                  type="search"
                  id="an-search-input"
                  class="input"
                  value="${escapeHtml(searchQuery)}"
                  placeholder="Search character, cultivation realm, English phrase, or Chinese text…"
                  required
                />
              </div>
              <select id="an-search-scope" class="select" style="width:auto; min-width:160px;">
                <option value="all" ${searchScope === "all" ? "selected" : ""}>All Scopes</option>
                <option value="bible" ${searchScope === "bible" ? "selected" : ""}>Story Bible</option>
                <option value="translations" ${searchScope === "translations" ? "selected" : ""}>Translations (EN)</option>
                <option value="raw" ${searchScope === "raw" ? "selected" : ""}>Raw Chinese (ZH)</option>
              </select>
              <select id="an-search-book" class="select" style="width:auto; min-width:190px;">
                ${bookOptionsHtml}
              </select>
            </div>
            <button type="submit" class="btn btn-primary" id="an-search-submit" ${searchLoading ? "disabled" : ""}>
              ${searchLoading ? "Searching…" : "Search"}
            </button>
          </form>
        </section>

        ${
          searchLoading
            ? `<div class="card loading-pane"><span class="spinner"></span><span>Searching workspace…</span></div>`
            : searchError
            ? `<div class="card empty-state"><h3>Search failed</h3><p class="text-secondary">${escapeHtml(searchError)}</p></div>`
            : searchResults === null
            ? `<div class="card empty-state"><h3>Enter a query to search</h3><p class="text-secondary">Jump directly to matching Story Bible entries or chapter passages.</p></div>`
            : results.length === 0
            ? `<div class="card empty-state"><h3>No matches found</h3><p class="text-secondary">Try broadening your scope or checking spelling for “${escapeHtml(searchQuery)}”.</p></div>`
            : `
              <section class="card">
                <div class="card-header">
                  <h2 class="card-title">Search Results (${formatNumber(results.length)})</h2>
                  <span class="badge badge-gold">Query: ${escapeHtml(searchQuery)}</span>
                </div>
                <div class="card-body">
                  ${results
                    .map((hit) => {
                      const rawScope = String(hit.kind || hit.scope || hit.type || hit.source || "translations").toLowerCase();
                      const isBible =
                        rawScope.includes("bible") ||
                        ["character", "hierarchy", "lore", "recap"].includes(rawScope);
                      const isRaw = rawScope.includes("raw");
                      const slug = hit.slug || hit.book_slug || "";
                      const slugEnc = encodeURIComponent(slug);
                      const chapterIdx = hit.chapter_index ?? hit.chapter ?? hit.index ?? 1;
                      const fallbackHref = isBible
                        ? `#/bible/${slugEnc}`
                        : `#/reader/${slugEnc}/${encodeURIComponent(String(chapterIdx))}`;
                      const rawRoute = typeof hit.route === "string" ? hit.route.trim() : "";
                      const normalizedRoute = rawRoute
                        ? rawRoute.startsWith("#")
                          ? rawRoute
                          : `#${rawRoute}`
                        : "";
                      const targetHref = normalizedRoute.startsWith("#/") ? normalizedRoute : fallbackHref;

                      const scopeLabel = isBible
                        ? "Story Bible"
                        : isRaw
                        ? "Raw Chinese"
                        : "Translation";
                      const badgeCls = isBible
                        ? "badge-gold"
                        : isRaw
                        ? "badge-warn"
                        : "badge-info";

                      const bookTitle = hit.book_title || hit.en_title || hit.title || slug;
                      const heading = isBible
                        ? hit.label || hit.entry_title || hit.canonical_en || hit.name || hit.zh || "Bible Entry"
                        : hit.label || hit.chapter_title || `Chapter ${chapterIdx}`;
                      const snippet = hit.snippet || hit.excerpt || hit.text || hit.context || "";

                      return `
                        <article class="an-search-result">
                          <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px;">
                            <div style="display:flex; flex-wrap:wrap; align-items:center; gap:8px;">
                              <span class="badge ${badgeCls}">${escapeHtml(scopeLabel)}</span>
                              <strong>${escapeHtml(bookTitle)}</strong>
                              <span class="text-muted">&middot;</span>
                              <span class="${isRaw ? "cjk" : ""}">${escapeHtml(heading)}</span>
                              ${hit.section ? `<span class="badge badge-muted">${escapeHtml(hit.section)}</span>` : ""}
                            </div>
                            <a href="${escapeHtml(targetHref)}" class="btn btn-secondary btn-sm">
                              ${isBible ? "Open Bible &rarr;" : `Open Ch ${escapeHtml(String(chapterIdx))} &rarr;`}
                            </a>
                          </div>
                          ${
                            snippet
                              ? `<div class="an-search-snippet ${isRaw ? "cjk" : ""}">${highlightSnippet(snippet, searchQuery)}</div>`
                              : ""
                          }
                        </article>
                      `;
                    })
                    .join("")}
                </div>
              </section>
            `
        }
      </div>
    `;
  }

  function bindEvents() {
    container.querySelectorAll("[data-an-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.anTab;
        if (!next || next === activeTab) return;
        activeTab = next;
        if (activeTab === "economics" && !econData && !econLoading) {
          loadEconomics();
        } else if (activeTab === "characters" && selectedBookSlug && !charData && !charLoading) {
          loadCharacterAnalytics(selectedBookSlug);
        } else {
          renderView();
        }
      });
    });

    if (activeTab === "economics") {
      container.querySelector("#an-econ-refresh")?.addEventListener("click", () => loadEconomics());
      container.querySelector("#an-econ-retry")?.addEventListener("click", () => loadEconomics());

      container.querySelectorAll("[data-econ-sort]").forEach((chip) => {
        chip.addEventListener("click", () => {
          leaderboardSort = chip.dataset.econSort || "cost_per_100k";
          renderView();
        });
      });

      container.querySelectorAll("[data-open-char-slug]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const slug = btn.dataset.openCharSlug;
          if (!slug) return;
          selectedBookSlug = slug;
          store.setSelectedSlug(slug);
          activeTab = "characters";
          loadCharacterAnalytics(slug);
        });
      });
    } else if (activeTab === "characters") {
      container.querySelector("#an-char-book-select")?.addEventListener("change", (e) => {
        selectedBookSlug = e.target.value;
        if (selectedBookSlug) store.setSelectedSlug(selectedBookSlug);
        loadCharacterAnalytics(selectedBookSlug);
      });
      container.querySelector("#an-char-refresh")?.addEventListener("click", () => {
        loadCharacterAnalytics(selectedBookSlug);
      });
    } else if (activeTab === "search") {
      const qEl = container.querySelector("#an-search-input");
      const scopeEl = container.querySelector("#an-search-scope");
      const bookEl = container.querySelector("#an-search-book");

      qEl?.addEventListener("input", () => { searchQuery = qEl.value; });
      scopeEl?.addEventListener("change", () => { searchScope = scopeEl.value; });
      bookEl?.addEventListener("change", () => { searchBookFilter = bookEl.value; });

      container.querySelector("#an-search-form")?.addEventListener("submit", (e) => {
        e.preventDefault();
        runGlobalSearch();
      });
    }
  }

  function renderView() {
    if (disposed) return;
    container.innerHTML = `
      <div class="view-header">
        <div>
          <h1 class="view-title">Analytics &amp; Search</h1>
          <p class="view-subtitle">Factory unit economics, character appearance heatmaps, co-occurrence matrices, and full-workspace search.</p>
        </div>
      </div>

      <div class="tabs" role="tablist" aria-label="Analytics sections">
        <button type="button" class="tab-btn ${activeTab === "economics" ? "active" : ""}" data-an-tab="economics" role="tab" aria-selected="${activeTab === "economics"}">
          Factory Economics
        </button>
        <button type="button" class="tab-btn ${activeTab === "characters" ? "active" : ""}" data-an-tab="characters" role="tab" aria-selected="${activeTab === "characters"}">
          Character Analytics
        </button>
        <button type="button" class="tab-btn ${activeTab === "search" ? "active" : ""}" data-an-tab="search" role="tab" aria-selected="${activeTab === "search"}">
          Global Search
        </button>
      </div>

      <div id="an-tab-body">
        ${
          activeTab === "economics"
            ? renderEconomicsTab()
            : activeTab === "characters"
            ? renderCharactersTab()
            : renderSearchTab()
        }
      </div>
    `;

    bindEvents();
  }

  renderView();
  await ensureBooksList();
  if (disposed) return () => { disposed = true; };

  if (activeTab === "economics") {
    await loadEconomics();
  } else if (activeTab === "characters") {
    await loadCharacterAnalytics(selectedBookSlug);
  } else if (activeTab === "search" && searchQuery.trim()) {
    await runGlobalSearch();
  } else {
    renderView();
  }

  return () => {
    disposed = true;
  };
}
