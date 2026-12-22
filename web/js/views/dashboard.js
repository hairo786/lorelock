/**
 * LoreLock Studio v3.0 — Dashboard View
 */

import {
  apiDelete,
  apiPost,
  apiUpload,
  closeModal,
  escapeHtml,
  formatNumber,
  formatUsd,
  showModal,
  showToast,
} from "../api.js";
import { store } from "../state.js";

const VIEW_MODE_KEY = "lorelock.dashboardViewMode";
const FILTER_KEY = "lorelock.dashFilter";
const SORT_KEY = "lorelock.dashSort";
const DROPZONE_OPEN_KEY = "lorelock.dashDropzoneOpen";

function readSessionValue(key, fallback) {
  try {
    return window.sessionStorage.getItem(key) || fallback;
  } catch {
    return fallback;
  }
}

function writeSessionValue(key, value) {
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    // ignore
  }
}

function readDropzoneOpen() {
  try {
    return window.localStorage.getItem(DROPZONE_OPEN_KEY) === "1";
  } catch {
    return false;
  }
}

function writeDropzoneOpen(open) {
  try {
    window.localStorage.setItem(DROPZONE_OPEN_KEY, open ? "1" : "0");
  } catch {
    // ignore
  }
}

function readViewMode() {
  try {
    return window.localStorage.getItem(VIEW_MODE_KEY) === "table" ? "table" : "cards";
  } catch {
    return "cards";
  }
}

function writeViewMode(mode) {
  try {
    window.localStorage.setItem(VIEW_MODE_KEY, mode);
  } catch {
    // ignore
  }
}

function normalizeBooks(dashboard) {
  const raw = dashboard?.books;
  const list = Array.isArray(raw)
    ? raw
    : raw && typeof raw === "object"
    ? Object.entries(raw).map(([slug, rec]) => ({ slug, ...(rec || {}) }))
    : [];

  return list.map((item) => {
    const meta = item.meta || {};
    const slug = item.slug || meta.slug || "";
    const enTitle = item.en_title || meta.en_title || slug;
    const zhTitle = item.zh_title || meta.zh_title || "";
    const author = item.author || meta.author || "Unknown";
    const genre = item.genre || meta.genre || "Unknown";
    const status = String(item.status || "IDLE").toUpperCase();
    const stages = Array.isArray(item.stages_completed) ? item.stages_completed : [];
    const chaptersCount = Number(item.chapters_count || 0);
    const englishWords = Number(item.english_words || 0);

    const pass2Qa = item.pass2_qa || {};
    const pass1Qa = item.pass1_qa || {};
    const passRate =
      pass2Qa.pass_rate_pct !== undefined && pass2Qa.pass_rate_pct !== null
        ? Number(pass2Qa.pass_rate_pct)
        : pass1Qa.recap_coverage_pct !== undefined && pass1Qa.recap_coverage_pct !== null
        ? Number(pass1Qa.recap_coverage_pct)
        : 0;

    const audit = item.audit || {};
    const auditStatus = String(audit.status || "").toUpperCase();
    const criticalIssues = Number(audit.critical_issues || 0);

    const costs = item.costs || {};
    const pass1Usd = Number(costs.pass1_usd || 0);
    const pass2Usd = Number(costs.pass2_usd || 0);
    const totalUsd = Number(costs.total_usd ?? pass1Usd + pass2Usd);

    const hasEpub = Boolean(
      item.has_epub ||
        item.artifacts?.has_epub ||
        item.exports?.epub ||
        stages.includes("REPORT") ||
        status === "COMPLETED"
    );

    return {
      slug,
      enTitle,
      zhTitle,
      author,
      genre,
      status,
      stages,
      chaptersCount,
      englishWords,
      passRate,
      auditStatus,
      criticalIssues,
      pass1Usd,
      pass2Usd,
      totalUsd,
      hasEpub,
    };
  });
}

function computeKpis(dashboard, books) {
  const kpis = dashboard?.kpis || dashboard || {};
  const totalBooks = Number(kpis.total_books ?? books.length);
  const completedBooks = Number(
    kpis.completed_books ?? books.filter((b) => b.status === "COMPLETED").length
  );
  const totalChapters = Number(
    kpis.total_chapters ?? books.reduce((sum, b) => sum + b.chaptersCount, 0)
  );
  const totalWords = Number(
    kpis.total_english_words ??
      kpis.english_words ??
      books.reduce((sum, b) => sum + b.englishWords, 0)
  );
  const spendUsd = Number(
    kpis.cumulative_spend_usd ??
      kpis.total_spend_usd ??
      books.reduce((sum, b) => sum + b.totalUsd, 0)
  );
  const budgetCapUsd = Number(kpis.budget_cap_usd ?? dashboard?.budget_cap_usd ?? 95);
  return { totalBooks, completedBooks, totalChapters, totalWords, spendUsd, budgetCapUsd };
}

function statusBadgeClass(status) {
  switch (status) {
    case "COMPLETED":
      return "badge-pass";
    case "FAILED":
    case "ERROR":
      return "badge-fail";
    case "RUNNING":
    case "IN_PROGRESS":
      return "badge-info";
    case "QUEUED":
    case "PENDING":
      return "badge-warn";
    default:
      return "badge-muted";
  }
}

function auditBadgeHtml(auditStatus, criticalIssues = 0) {
  if (auditStatus === "PASS") {
    return `<span class="badge badge-pass">Audit PASS</span>`;
  }
  if (auditStatus === "FAIL") {
    const suffix = criticalIssues > 0 ? ` · ${formatNumber(criticalIssues)}` : "";
    return `<span class="badge badge-fail">Audit FAIL${suffix}</span>`;
  }
  return `<span class="badge badge-muted">Audit N/A</span>`;
}

function isBookFailing(book) {
  const s = String(book?.status || "").toUpperCase();
  return s === "FAILED" || s === "ERROR" || s === "PASS1_QA_FAILED" || book?.auditStatus === "FAIL";
}

function matchesStatusFilter(book, filter) {
  if (filter === "ALL") return true;
  if (filter === "FAILED") {
    return isBookFailing(book);
  }
  if (filter === "COMPLETED") {
    return book?.status === "COMPLETED" && !isBookFailing(book);
  }
  if (filter === "IDLE") {
    return !isBookFailing(book) && book?.status !== "COMPLETED";
  }
  return true;
}

function renderBookCard(book) {
  const slugEnc = encodeURIComponent(book.slug);
  const coverUrl = `/api/books/${slugEnc}/cover?auto=1`;
  const passPct = Math.max(0, Math.min(100, Number(book.passRate || 0)));
  const fillClass = passPct >= 90 ? "pass" : passPct >= 70 ? "warn" : passPct > 0 ? "fail" : "";
  const epubLink = book.hasEpub
    ? `<a class="btn btn-secondary btn-sm" href="/api/books/${slugEnc}/download/epub" download="${escapeHtml(book.slug)}.epub">EPUB</a>`
    : "";

  const isFailing = isBookFailing(book);
  const repairBtn = isFailing
    ? `<button type="button" class="btn btn-danger btn-sm" data-dash-repair="${escapeHtml(book.slug)}" title="Repair critical chapters with your default AI provider">Repair</button>`
    : "";

  return `
    <article class="book-card" data-slug="${escapeHtml(book.slug)}">
      <div class="book-card-top">
        <div
          class="book-cover-wrap"
          data-dash-cover="${escapeHtml(book.slug)}"
          data-dash-title="${escapeHtml(book.enTitle)}"
          data-dash-author="${escapeHtml(book.author)}"
          title="Change cover / first page"
          style="cursor:pointer;"
        >
          <img
            class="book-cover"
            src="${coverUrl}"
            alt="${escapeHtml(book.enTitle)} cover"
            loading="lazy"
            data-cover-fallback="1"
          />
          <div class="book-cover-fallback" style="display:none;">
            <span>${escapeHtml(book.zhTitle || book.enTitle)}</span>
          </div>
        </div>
        <div class="book-meta">
          <div class="book-en-title" title="${escapeHtml(book.enTitle)}">${escapeHtml(book.enTitle)}</div>
          ${
            book.zhTitle
              ? `<div class="book-zh-title cjk">${escapeHtml(book.zhTitle)}</div>`
              : ""
          }
          <div class="book-byline">${escapeHtml(book.author)} · ${formatNumber(book.chaptersCount)} ch</div>
          <div class="book-pills">
            <span class="badge ${statusBadgeClass(book.status)}">${escapeHtml(book.status)}</span>
            <span class="badge badge-muted">${escapeHtml(book.genre)}</span>
            ${auditBadgeHtml(book.auditStatus, book.criticalIssues)}
          </div>
        </div>
      </div>

      <div class="book-qa-row">
        <div class="book-qa-meta">
          <span>QA Pass Rate</span>
          <span class="font-mono">${passPct.toFixed(1)}%</span>
        </div>
        <div class="progress-bar">
          <div class="progress-fill ${fillClass}" style="width: ${passPct}%;"></div>
        </div>
      </div>

      <div class="book-stats-row">
        <div>
          <span class="book-stat-label">Pass 1</span>
          <span class="book-stat-val">${formatUsd(book.pass1Usd)}</span>
        </div>
        <div>
          <span class="book-stat-label">Pass 2</span>
          <span class="book-stat-val">${formatUsd(book.pass2Usd)}</span>
        </div>
        <div>
          <span class="book-stat-label">Total</span>
          <span class="book-stat-val text-gold">${formatUsd(book.totalUsd)}</span>
        </div>
      </div>

      <div style="display:flex; flex-direction:column; gap:6px;">
        <div class="btn-group">
          <a class="btn btn-primary btn-sm" style="flex:1; justify-content:center;" href="#/reader/${slugEnc}">Read</a>
          ${epubLink}
          ${repairBtn}
        </div>
        <div class="btn-group" style="display:grid; grid-template-columns:repeat(5, minmax(0, 1fr)); gap:6px;">
          <a class="btn btn-secondary btn-sm" style="justify-content:center; padding:5px 6px; font-size:12px;" href="#/bible/${slugEnc}">Bible</a>
          <a class="btn btn-secondary btn-sm" style="justify-content:center; padding:5px 6px; font-size:12px;" href="#/audit/${slugEnc}">Audit</a>
          <a class="btn btn-secondary btn-sm" style="justify-content:center; padding:5px 6px; font-size:12px;" href="#/pipeline/${slugEnc}">Pipeline</a>
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            style="justify-content:center; padding:5px 6px; font-size:12px;"
            data-dash-cover="${escapeHtml(book.slug)}"
            data-dash-title="${escapeHtml(book.enTitle)}"
            data-dash-author="${escapeHtml(book.author)}"
          >Cover</button>
          <button
            type="button"
            class="btn btn-secondary btn-sm text-fail"
            style="justify-content:center; padding:5px 6px; font-size:12px;"
            data-dash-delete="${escapeHtml(book.slug)}"
            data-dash-title="${escapeHtml(book.enTitle)}"
            title="Delete book and its local files"
          >Delete</button>
        </div>
      </div>
    </article>
  `;
}

function renderBooksTable(books) {
  return `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Novel</th>
            <th>Genre</th>
            <th>Status</th>
            <th class="numeric">Chapters</th>
            <th class="numeric">QA %</th>
            <th>Audit</th>
            <th class="numeric">Pass 1</th>
            <th class="numeric">Pass 2</th>
            <th class="numeric">Total USD</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          ${books
            .map((b) => {
              const slugEnc = encodeURIComponent(b.slug);
              return `
                <tr>
                  <td>
                    <div style="font-weight:600;">${escapeHtml(b.enTitle)}</div>
                    <div class="text-muted cjk" style="font-size:12px;">${escapeHtml(b.zhTitle)} · ${escapeHtml(b.author)}</div>
                  </td>
                  <td><span class="badge badge-muted">${escapeHtml(b.genre)}</span></td>
                  <td><span class="badge ${statusBadgeClass(b.status)}">${escapeHtml(b.status)}</span></td>
                  <td class="numeric">${formatNumber(b.chaptersCount)}</td>
                  <td class="numeric">${Number(b.passRate || 0).toFixed(1)}%</td>
                  <td>${auditBadgeHtml(b.auditStatus, b.criticalIssues)}</td>
                  <td class="numeric">${formatUsd(b.pass1Usd)}</td>
                  <td class="numeric">${formatUsd(b.pass2Usd)}</td>
                  <td class="numeric text-gold">${formatUsd(b.totalUsd)}</td>
                  <td>
                    <div class="btn-group">
                      <a class="btn btn-ghost btn-sm" href="#/reader/${slugEnc}">Read</a>
                      <a class="btn btn-ghost btn-sm" href="#/bible/${slugEnc}">Bible</a>
                      <a class="btn btn-ghost btn-sm" href="#/audit/${slugEnc}">Audit</a>
                      <a class="btn btn-ghost btn-sm" href="#/pipeline/${slugEnc}">Pipeline</a>
                      ${
                        b.hasEpub
                          ? `<a class="btn btn-ghost btn-sm" href="/api/books/${slugEnc}/download/epub" download="${escapeHtml(b.slug)}.epub">EPUB</a>`
                          : ""
                      }
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm text-fail"
                        data-dash-delete="${escapeHtml(b.slug)}"
                        data-dash-title="${escapeHtml(b.enTitle)}"
                        title="Delete book and its local files"
                      >Delete</button>
                    </div>
                  </td>
                </tr>
              `;
            })
            .join("")}
        </tbody>
      </table>
    </div>
  `;
}

export async function render(container) {
  let searchTerm = "";
  let statusFilter = readSessionValue(FILTER_KEY, "ALL");
  let sortBy = readSessionValue(SORT_KEY, "title");
  let dropzoneOpen = readDropzoneOpen();
  let viewMode = readViewMode();
  let lastUploadResult = null;
  let isUploading = false;

  container.innerHTML = `
    <div class="view-header">
      <div>
        <h1 class="view-title">Studio Dashboard</h1>
        <p class="view-subtitle">Pipeline overview, budget telemetry, and quick novel ingestion.</p>
      </div>
      <div class="view-actions">
        <button type="button" class="btn btn-secondary btn-sm" id="dash-open-folder-btn">Open Folder</button>
        <button type="button" class="btn btn-secondary btn-sm" id="dash-refresh-btn">Refresh</button>
        <a href="#/pipeline" class="btn btn-primary btn-sm">Open Pipeline</a>
      </div>
    </div>

    <section class="kpi-grid" id="dash-kpis"></section>

    <section class="card" id="dash-dropzone-card" style="margin-bottom:16px; padding:12px 16px;">
      <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
        <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
          <strong style="font-size:14px;">Quick Inbox</strong>
          <span class="text-muted" style="font-size:12px;" id="dash-dropzone-summary">Drop a <code>.txt</code> novel here or click Expand to import</span>
        </div>
        <div style="display:flex; align-items:center; gap:8px;">
          <div id="dash-upload-jump"></div>
          <button type="button" class="btn btn-secondary btn-sm" id="dash-dropzone-toggle">${dropzoneOpen ? "Collapse" : "Expand"}</button>
        </div>
      </div>
      <div class="dropzone ${dropzoneOpen ? "" : "hidden"}" id="dash-dropzone" tabindex="0" role="button" aria-label="Upload novel txt file" style="margin-top:12px;">
        <div class="dropzone-icon" aria-hidden="true">⇪</div>
        <div id="dash-dropzone-text"><strong>Drop a .txt novel here</strong> or click to browse</div>
        <div class="text-muted" style="font-size:12px;">Automatically matches against <code>catalog.json</code> or derives a safe slug.</div>
        <input type="file" id="dash-file-input" accept=".txt,text/plain" class="hidden" />
      </div>
    </section>

    <section class="toolbar">
      <div class="toolbar-group">
        <div class="search-box">
          <input type="search" class="input" id="dash-search-input" placeholder="Search title, author, genre, slug…" />
        </div>
        <div class="chip-group" id="dash-status-chips">
          <button type="button" class="chip ${statusFilter === "ALL" ? "active" : ""}" data-status="ALL">All</button>
          <button type="button" class="chip ${statusFilter === "COMPLETED" ? "active" : ""}" data-status="COMPLETED">Completed</button>
          <button type="button" class="chip ${statusFilter === "FAILED" ? "active" : ""}" data-status="FAILED">Failed</button>
          <button type="button" class="chip ${statusFilter === "IDLE" ? "active" : ""}" data-status="IDLE">Idle / Queued</button>
        </div>
        <span id="dash-repair-failed-slot"></span>
      </div>

      <div class="toolbar-group">
        <select id="dash-sort-select" class="select" aria-label="Sort books" style="width:auto; min-width:140px; padding:5px 10px; font-size:12.5px;">
          <option value="title" ${sortBy === "title" ? "selected" : ""}>Sort: Title</option>
          <option value="status" ${sortBy === "status" ? "selected" : ""}>Sort: Failed First</option>
          <option value="chapters" ${sortBy === "chapters" ? "selected" : ""}>Sort: Chapters</option>
          <option value="qa" ${sortBy === "qa" ? "selected" : ""}>Sort: Lowest QA %</option>
          <option value="spend" ${sortBy === "spend" ? "selected" : ""}>Sort: Spend</option>
        </select>
        <div class="chip-group" id="dash-view-toggle">
          <button type="button" class="chip ${viewMode === "cards" ? "active" : ""}" data-mode="cards">Cards</button>
          <button type="button" class="chip ${viewMode === "table" ? "active" : ""}" data-mode="table">Table</button>
        </div>
      </div>
    </section>

    <section id="dash-books-region"></section>
  `;

  const kpiRoot = container.querySelector("#dash-kpis");
  const booksRoot = container.querySelector("#dash-books-region");
  const dropzoneCard = container.querySelector("#dash-dropzone-card");
  const dropzone = container.querySelector("#dash-dropzone");
  const dropzoneToggleBtn = container.querySelector("#dash-dropzone-toggle");
  const dropzoneText = container.querySelector("#dash-dropzone-text");
  const dropzoneSummary = container.querySelector("#dash-dropzone-summary");
  const fileInput = container.querySelector("#dash-file-input");
  const jumpRoot = container.querySelector("#dash-upload-jump");
  const searchInput = container.querySelector("#dash-search-input");
  const repairFailedSlot = container.querySelector("#dash-repair-failed-slot");
  let startingBatchRepair = false;
  let lastDashboardSnap = "";
  let pendingDashboardRefresh = false;
  let focusFlushTimer = null;
  let disposed = false;

  function computeDashboardSnapshot(st) {
    const dash = st?.dashboard;
    const list = normalizeBooks(dash);
    const kpis = computeKpis(dash, list);
    return JSON.stringify({
      kpis,
      books: list.map((b) => [
        b.slug,
        b.enTitle,
        b.zhTitle,
        b.author,
        b.genre,
        b.status,
        b.chaptersCount,
        b.passRate,
        b.pass1Usd,
        b.pass2Usd,
        b.totalUsd,
        b.hasEpub,
        b.auditStatus,
        b.criticalIssues,
        b.englishWords,
      ]),
    });
  }

  function isFocusedInDashboardForm() {
    const active = document.activeElement;
    if (!active || !container.contains(active)) return false;
    const tag = String(active.tagName || "").toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(active.isContentEditable);
  }

  function renderKpisAndBooks() {
    if (disposed) return;
    const currentState = store.getState();
    lastDashboardSnap = computeDashboardSnapshot(currentState);
    pendingDashboardRefresh = false;
    const { dashboard } = currentState;
    const books = normalizeBooks(dashboard);
    const failedBooks = books.filter((b) => isBookFailing(b));
    if (repairFailedSlot) {
      repairFailedSlot.innerHTML =
        failedBooks.length > 0
          ? `<button type="button" class="btn btn-danger btn-sm" id="dash-repair-all-failed-btn" ${
              startingBatchRepair ? "disabled" : ""
            }>${
              startingBatchRepair
                ? "Queuing..."
                : `Repair All Failed (${failedBooks.length})`
            }</button>`
          : "";
      repairFailedSlot
        .querySelector("#dash-repair-all-failed-btn")
        ?.addEventListener("click", () => {
          if (startingBatchRepair || failedBooks.length === 0) return;
          const slugs = failedBooks.map((b) => b.slug).filter(Boolean);
          const listHtml = failedBooks
            .map(
              (b) =>
                `<li><strong>${escapeHtml(b.enTitle || b.slug)}</strong> <span class="text-muted">(${escapeHtml(b.slug)}${
                  b.criticalIssues > 0 ? ` · ${formatNumber(b.criticalIssues)} issues` : ""
                })</span></li>`
            )
            .join("");

          showModal({
            title: "Confirm Batch Repair",
            bodyHtml: `
              <div style="display:flex; flex-direction:column; gap:12px;">
                <p style="margin:0; font-size:0.9rem;">
                  Queue sequential repair for <strong>${formatNumber(slugs.length)}</strong> book(s) using your default AI provider?
                </p>
                <ul style="margin:0; padding-left:1.25rem; max-height:220px; overflow-y:auto; font-size:0.84rem; display:flex; flex-direction:column; gap:4px;">
                  ${listHtml}
                </ul>
                <p class="text-muted" style="margin:0; font-size:0.8rem;">
                  Only critical broken chapters are re-translated. Already passing chapters are skipped, and each book exports an updated EPUB once fixed.
                </p>
                <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                  <button type="button" class="btn btn-secondary btn-sm" id="dash-batch-cancel-btn">Cancel</button>
                  <button type="button" class="btn btn-danger btn-sm" id="dash-batch-confirm-btn">Start Batch Repair (${formatNumber(slugs.length)} Books)</button>
                </div>
              </div>
            `,
            onMount: (modalEl) => {
              modalEl.querySelector("#dash-batch-cancel-btn")?.addEventListener("click", () => {
                closeModal();
              });
              const confirmBtn = modalEl.querySelector("#dash-batch-confirm-btn");
              confirmBtn?.addEventListener("click", async () => {
                if (startingBatchRepair) return;
                startingBatchRepair = true;
                confirmBtn.disabled = true;
                confirmBtn.textContent = "Starting...";
                renderKpisAndBooks();
                try {
                  const res = await apiPost("/api/jobs", {
                    type: "repair_batch",
                    options: { slugs },
                  });
                  const jobId = res?.job_id || res?.id || res?.job?.id;
                  if (!jobId) {
                    throw new Error("Server did not return a job ID.");
                  }
                  closeModal();
                  showToast(`Queued repair for ${slugs.length} failed book(s).`, "success");
                  store.refreshJobs?.().catch(() => {});
                  window.location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
                } catch (err) {
                  showToast(`Failed to queue batch repair: ${err?.message || err}`, "error");
                  startingBatchRepair = false;
                  confirmBtn.disabled = false;
                  confirmBtn.textContent = `Start Batch Repair (${formatNumber(slugs.length)} Books)`;
                  renderKpisAndBooks();
                }
              });
            },
          });
        });
    }
    const kpis = computeKpis(dashboard, books);
    const translatedCount = books.filter((b) => (b.englishWords || 0) > 0 || b.totalUsd > 0).length;
    const withinBudgetCap = kpis.budgetCapUsd > 0 && kpis.spendUsd <= kpis.budgetCapUsd;
    const budgetPct = withinBudgetCap ? Math.min(100, (kpis.spendUsd / kpis.budgetCapUsd) * 100) : 0;
    const budgetBarClass = budgetPct >= 90 ? "fail" : budgetPct >= 75 ? "warn" : "gold";

    kpiRoot.innerHTML = `
      <div class="kpi-card">
        <span class="kpi-label">Total Books</span>
        <span class="kpi-value">${formatNumber(kpis.totalBooks)}</span>
        <span class="kpi-sub">Tracked in studio</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">Completed Books</span>
        <span class="kpi-value text-pass">${formatNumber(kpis.completedBooks)}</span>
        <span class="kpi-sub">${kpis.totalBooks ? Math.round((kpis.completedBooks / kpis.totalBooks) * 100) : 0}% completion</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">Total Chapters</span>
        <span class="kpi-value">${formatNumber(kpis.totalChapters)}</span>
        <span class="kpi-sub">Ingested &amp; indexed</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">Total English Words</span>
        <span class="kpi-value">${formatNumber(kpis.totalWords)}</span>
        <span class="kpi-sub">Translated output</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">Lifetime Est. Spend</span>
        ${
          withinBudgetCap
            ? `
              <span class="kpi-value text-gold">${formatUsd(kpis.spendUsd)} <span class="text-muted" style="font-size:13px;font-weight:500;">/ ${formatUsd(kpis.budgetCapUsd)}</span></span>
              <div class="progress-bar" style="margin-top:4px;">
                <div class="progress-fill ${budgetBarClass}" style="width:${budgetPct.toFixed(1)}%;"></div>
              </div>
            `
            : `
              <span class="kpi-value text-gold">${formatUsd(kpis.spendUsd)}</span>
              <span class="kpi-sub">Across ${formatNumber(translatedCount)} translated books${
                kpis.budgetCapUsd > 0
                  ? ` &middot; <a href="#/settings" style="color:var(--text-muted); text-decoration:underline;">Run cap: ${formatUsd(kpis.budgetCapUsd)}</a>`
                  : ""
              }</span>
            `
        }
      </div>
    `;

    const query = searchTerm.trim().toLowerCase();
    const filtered = books
      .filter((b) => {
        if (!matchesStatusFilter(b, statusFilter)) return false;
        if (!query) return true;
        const hay = `${b.slug} ${b.enTitle} ${b.zhTitle} ${b.author} ${b.genre}`.toLowerCase();
        return hay.includes(query);
      })
      .sort((a, b) => {
        if (sortBy === "chapters") return (b.chaptersCount || 0) - (a.chaptersCount || 0);
        if (sortBy === "qa") return (a.passRate || 0) - (b.passRate || 0);
        if (sortBy === "spend") return (b.totalUsd || 0) - (a.totalUsd || 0);
        if (sortBy === "status") {
          const af = isBookFailing(a) ? 0 : 1;
          const bf = isBookFailing(b) ? 0 : 1;
          if (af !== bf) return af - bf;
        }
        return String(a.enTitle || a.slug).localeCompare(String(b.enTitle || b.slug));
      });

    if (filtered.length === 0) {
      booksRoot.innerHTML = `
        <div class="card empty-state">
          <h3>No matching novels found</h3>
          <p class="text-secondary">
            ${
              books.length === 0
                ? "Drop a .txt novel above or add one in Library & Catalog to begin."
                : "Adjust your search query or status filter."
            }
          </p>
        </div>
      `;
      return;
    }

    booksRoot.innerHTML =
      viewMode === "table"
        ? renderBooksTable(filtered)
        : `<div class="books-grid">${filtered.map(renderBookCard).join("")}</div>`;

    booksRoot.querySelectorAll('img[data-cover-fallback="1"]').forEach((img) => {
      img.addEventListener(
        "error",
        () => {
          img.style.display = "none";
          if (img.nextElementSibling) img.nextElementSibling.style.display = "flex";
        },
        { once: true }
      );
    });

    booksRoot.querySelectorAll("[data-dash-repair]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const slug = btn.getAttribute("data-dash-repair");
        if (!slug) return;
        btn.disabled = true;
        btn.textContent = "Starting...";
        try {
          const res = await apiPost("/api/jobs", { type: "repair", slug });
          const jobId = res?.job_id || res?.id || res?.job?.id;
          if (!jobId) throw new Error("Server did not return a job ID.");
          showToast(`Repair started for ${slug}.`, "success");
          store.refreshJobs?.().catch(() => {});
          window.location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
        } catch (err) {
          showToast(`Failed to start repair: ${err?.message || err}`, "error");
          btn.disabled = false;
          btn.textContent = "Repair";
        }
      });
    });

    booksRoot.querySelectorAll("[data-dash-cover]").forEach((el) => {
      el.addEventListener("click", async () => {
        const slug = el.getAttribute("data-dash-cover");
        if (!slug) return;
        const en_title = el.getAttribute("data-dash-title") || slug;
        const author = el.getAttribute("data-dash-author") || "Unknown";
        try {
          const mod = await import("./simple.js");
          if (typeof mod.openCoverAndExportModal === "function") {
            mod.openCoverAndExportModal(slug, { en_title, author }, () => {
              renderKpisAndBooks();
            });
          }
        } catch (err) {
          showToast(`Could not open Cover editor: ${err?.message || err}`, "error");
        }
      });
    });

    booksRoot.querySelectorAll("[data-dash-delete]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const slug = btn.getAttribute("data-dash-delete");
        if (!slug) return;
        const title = btn.getAttribute("data-dash-title") || slug;
        showModal({
          title: "Delete Book",
          bodyHtml: `
            <div style="display:flex; flex-direction:column; gap:12px;">
              <p style="margin:0; font-size:0.9rem;">
                Permanently delete <strong>${escapeHtml(title)}</strong> <span class="text-muted">(${escapeHtml(slug)})</span>?
              </p>
              <p class="text-muted" style="margin:0; font-size:0.82rem;">
                This removes the book from your catalog and tracking state, and deletes its local <code>work/${escapeHtml(slug)}/</code> files (Story Bible, chapters, translations, cover, reports), <code>raw/${escapeHtml(slug)}/</code> source files, and exported files in <code>library/</code>. This cannot be undone.
              </p>
              <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                <button type="button" class="btn btn-secondary btn-sm" id="dash-del-cancel-btn">Cancel</button>
                <button type="button" class="btn btn-danger btn-sm" id="dash-del-confirm-btn">Delete Book Permanently</button>
              </div>
            </div>
          `,
          onMount: (modalEl) => {
            modalEl.querySelector("#dash-del-cancel-btn")?.addEventListener("click", () => {
              closeModal();
            });
            const confirmBtn = modalEl.querySelector("#dash-del-confirm-btn");
            confirmBtn?.addEventListener("click", async () => {
              confirmBtn.disabled = true;
              confirmBtn.textContent = "Deleting...";
              try {
                await apiDelete(`/api/books/${encodeURIComponent(slug)}`);
                if (store.getSelectedSlug() === slug) {
                  store.setSelectedSlug("");
                }
                try {
                  window.localStorage.removeItem(`lorelock.simple.ch.${slug}`);
                } catch {
                  // ignore
                }
                closeModal();
                await store.refreshDashboard();
                showToast(`Deleted "${title}".`, "success");
              } catch (err) {
                showToast(`Delete failed: ${err?.message || err}`, "error");
                confirmBtn.disabled = false;
                confirmBtn.textContent = "Delete Book Permanently";
              }
            });
          },
        });
      });
    });
  }

  async function handleFileUpload(file) {
    if (!file || isUploading) return;
    if (!file.name.toLowerCase().endsWith(".txt")) {
      showToast("Please select a .txt novel file.", "warn");
      return;
    }

    isUploading = true;
    dropzoneText.innerHTML = `<strong>Uploading ${escapeHtml(file.name)}…</strong>`;
    if (dropzoneSummary) {
      dropzoneSummary.innerHTML = `<strong>Uploading ${escapeHtml(file.name)}…</strong>`;
    }

    try {
      const res = await apiUpload("/api/inbox/upload", file);
      lastUploadResult = res;
      const slug = res?.slug || res?.meta?.slug || "";
      if (slug) {
        store.setSelectedSlug(slug);
      }
      showToast(`Uploaded ${file.name}${slug ? ` as ${slug}` : ""}`, "success");
      dropzoneText.innerHTML = `<strong>Staged ${escapeHtml(file.name)}</strong>${
        slug ? ` → <code>${escapeHtml(slug)}</code>` : ""
      }`;
      if (dropzoneSummary) {
        dropzoneSummary.innerHTML = `<strong>Staged ${escapeHtml(file.name)}</strong>${
          slug ? ` → <code>${escapeHtml(slug)}</code>` : ""
        }`;
      }
      jumpRoot.innerHTML = slug
        ? `<a href="#/pipeline/${encodeURIComponent(slug)}" class="btn btn-primary btn-sm">Run Pipeline for ${escapeHtml(slug)} →</a>`
        : `<a href="#/pipeline" class="btn btn-primary btn-sm">Go to Pipeline →</a>`;

      await store.refreshDashboard();
    } catch (err) {
      showToast(`Upload failed: ${err.message}`, "error");
      dropzoneText.innerHTML = `<strong>Drop a .txt novel here</strong> or click to browse`;
    } finally {
      isUploading = false;
      fileInput.value = "";
    }
  }

  dropzoneToggleBtn?.addEventListener("click", () => {
    dropzoneOpen = !dropzoneOpen;
    writeDropzoneOpen(dropzoneOpen);
    dropzone?.classList.toggle("hidden", !dropzoneOpen);
    dropzoneToggleBtn.textContent = dropzoneOpen ? "Collapse" : "Expand";
  });

  dropzoneCard?.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (!dropzoneOpen) {
      dropzoneOpen = true;
      writeDropzoneOpen(true);
      dropzone?.classList.remove("hidden");
      if (dropzoneToggleBtn) dropzoneToggleBtn.textContent = "Collapse";
    }
    dropzone?.classList.add("dragover");
  });
  dropzoneCard?.addEventListener("dragleave", (e) => {
    if (!dropzoneCard.contains(e.relatedTarget)) {
      dropzone?.classList.remove("dragover");
    }
  });
  dropzoneCard?.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone?.classList.remove("dragover");
    const file = e.dataTransfer?.files?.[0];
    if (file) handleFileUpload(file);
  });

  // Wire dropzone events
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => {
    dropzone.classList.remove("dragover");
  });
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    const file = e.dataTransfer?.files?.[0];
    if (file) handleFileUpload(file);
  });
  fileInput.addEventListener("change", () => {
    const file = fileInput.files?.[0];
    if (file) handleFileUpload(file);
  });

  // Search & filters
  searchInput.addEventListener("input", (e) => {
    searchTerm = e.target.value;
    renderKpisAndBooks();
  });

  container.querySelectorAll("#dash-status-chips .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      statusFilter = chip.dataset.status || "ALL";
      writeSessionValue(FILTER_KEY, statusFilter);
      container.querySelectorAll("#dash-status-chips .chip").forEach((c) => {
        c.classList.toggle("active", c === chip);
      });
      renderKpisAndBooks();
    });
  });

  container.querySelector("#dash-sort-select")?.addEventListener("change", (e) => {
    sortBy = e.target.value || "title";
    writeSessionValue(SORT_KEY, sortBy);
    renderKpisAndBooks();
  });

  container.querySelectorAll("#dash-view-toggle .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      viewMode = chip.dataset.mode === "table" ? "table" : "cards";
      writeViewMode(viewMode);
      container.querySelectorAll("#dash-view-toggle .chip").forEach((c) => {
        c.classList.toggle("active", c === chip);
      });
      renderKpisAndBooks();
    });
  });

  container.querySelector("#dash-open-folder-btn")?.addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/system/open-folder", { target: "work" });
      if (res?.opened) {
        showToast(`Opened folder: ${res.path}`, "success");
      } else if (res?.path) {
        showToast(`Books folder: ${res.path}`, "info");
      }
    } catch (err) {
      showToast(`Could not open folder: ${err?.message || err}`, "error");
    }
  });

  container.querySelector("#dash-refresh-btn").addEventListener("click", async () => {
    try {
      await store.refreshDashboard();
      showToast("Dashboard refreshed.", "success");
    } catch (err) {
      showToast(`Refresh failed: ${err.message}`, "error");
    }
  });

  // Restore upload CTA if refreshed within same mount
  if (lastUploadResult?.slug) {
    jumpRoot.innerHTML = `<a href="#/pipeline/${encodeURIComponent(lastUploadResult.slug)}" class="btn btn-primary btn-sm">Run Pipeline →</a>`;
  }

  const onFocusOut = () => {
    if (!pendingDashboardRefresh || disposed) return;
    if (focusFlushTimer) window.clearTimeout(focusFlushTimer);
    focusFlushTimer = window.setTimeout(() => {
      focusFlushTimer = null;
      if (!disposed && pendingDashboardRefresh && !isFocusedInDashboardForm()) {
        renderKpisAndBooks();
      }
    }, 250);
  };
  container.addEventListener("focusout", onFocusOut);

  const unsubscribe = store.subscribe((nextState) => {
    if (disposed) return;
    const nextSnap = computeDashboardSnapshot(nextState);
    if (nextSnap === lastDashboardSnap) return;
    if (isFocusedInDashboardForm()) {
      pendingDashboardRefresh = true;
      return;
    }
    renderKpisAndBooks();
  });

  renderKpisAndBooks();
  store.refreshDashboard().catch((err) => {
    showToast(`Failed to load dashboard: ${err.message}`, "error");
  });

  return () => {
    disposed = true;
    if (focusFlushTimer) {
      window.clearTimeout(focusFlushTimer);
      focusFlushTimer = null;
    }
    container.removeEventListener("focusout", onFocusOut);
    unsubscribe();
  };
}
