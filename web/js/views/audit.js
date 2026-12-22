import { apiGet, apiPost, apiPut, closeModal, showModal, showToast, escapeHtml, formatNumber } from "../api.js";
import { store } from "../state.js";

function ensureStyles() {
  if (document.getElementById("lorelock-audit-styles")) return;
  const style = document.createElement("style");
  style.id = "lorelock-audit-styles";
  style.textContent = `
    .audit-shell {
      display: flex;
      flex-direction: column;
      gap: 18px;
    }
    .audit-header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 14px 16px;
      background: var(--bg-surface, #171c26);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 10px;
    }
    .audit-header-group {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    .audit-control {
      background: var(--bg-input, #11151d);
      color: var(--text-primary, #e8ecf4);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 6px;
      padding: 7px 11px;
      font-size: 0.88rem;
      max-width: 280px;
    }
    .audit-btn {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      background: var(--bg-elevated, #222938);
      color: var(--text-primary, #e8ecf4);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 6px;
      padding: 7px 12px;
      font-size: 0.85rem;
      font-weight: 500;
      cursor: pointer;
      text-decoration: none;
      white-space: nowrap;
      transition: background 0.15s ease, border-color 0.15s ease;
    }
    .audit-btn:hover:not(:disabled) {
      background: var(--bg-hover, #2a3346);
      border-color: var(--accent-blue, #5c9ce6);
    }
    .audit-btn:disabled {
      opacity: 0.45;
      cursor: not-allowed;
    }
    .audit-btn-primary {
      background: #1d5bbf;
      border-color: #1d5bbf;
      color: #ffffff;
    }
    .audit-btn-primary:hover:not(:disabled) {
      background: #174da3;
      border-color: #174da3;
    }
    .audit-btn-danger {
      background: var(--status-fail-dim, rgba(224, 93, 111, 0.15));
      border-color: rgba(224, 93, 111, 0.45);
      color: var(--status-fail, #e05d6f);
    }
    .audit-btn-danger:hover:not(:disabled) {
      background: rgba(224, 93, 111, 0.25);
      border-color: var(--status-fail, #e05d6f);
    }
    .audit-kpi-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
      gap: 12px;
    }
    .audit-kpi-card {
      background: var(--bg-surface, #171c26);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 10px;
      padding: 14px 16px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .audit-kpi-card.is-pass {
      border-color: rgba(63, 185, 122, 0.55);
      background: linear-gradient(180deg, rgba(63, 185, 122, 0.08), var(--bg-surface, #171c26));
    }
    .audit-kpi-card.is-fail {
      border-color: rgba(224, 93, 111, 0.55);
      background: linear-gradient(180deg, rgba(224, 93, 111, 0.08), var(--bg-surface, #171c26));
    }
    .audit-kpi-label {
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-secondary, #a4aec0);
      font-weight: 600;
    }
    .audit-kpi-value {
      font-size: 1.5rem;
      font-weight: 700;
      line-height: 1.2;
    }
    .audit-kpi-sub {
      font-size: 0.82rem;
      color: var(--text-secondary, #a4aec0);
      line-height: 1.4;
    }
    .audit-section {
      background: var(--bg-surface, #171c26);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 10px;
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .audit-section-title {
      margin: 0;
      font-size: 1.02rem;
      font-weight: 600;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .audit-defect-list {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .audit-defect-row {
      padding: 12px 14px;
      border-radius: 8px;
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-subtle, rgba(232, 236, 244, 0.08));
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .audit-defect-row.critical {
      border-left: 3px solid var(--status-fail, #e05d6f);
    }
    .audit-defect-row.warning {
      border-left: 3px solid var(--status-warn, #e5a93c);
    }
    .audit-defect-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
    }
    .audit-badge {
      display: inline-flex;
      align-items: center;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 600;
    }
    .audit-badge-pass {
      background: var(--status-pass-dim, rgba(63, 185, 122, 0.15));
      color: var(--status-pass, #3fb97a);
    }
    .audit-badge-crit {
      background: var(--status-fail-dim, rgba(224, 93, 111, 0.15));
      color: var(--status-fail, #e05d6f);
    }
    .audit-badge-warn {
      background: var(--status-warn-dim, rgba(229, 169, 60, 0.15));
      color: var(--status-warn, #e5a93c);
    }
    .audit-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .audit-chip {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 3px 9px;
      border-radius: 6px;
      font-size: 0.8rem;
      font-weight: 500;
      text-decoration: none;
      background: var(--bg-elevated, #222938);
      color: var(--accent-blue, #5c9ce6);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      transition: background 0.15s ease, border-color 0.15s ease;
    }
    .audit-chip:hover {
      background: var(--accent-blue-dim, rgba(92, 156, 230, 0.15));
      border-color: var(--accent-blue, #5c9ce6);
    }
    .audit-chip-detail {
      color: var(--text-secondary, #a4aec0);
      font-size: 0.74rem;
    }
    .audit-two-col {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
      gap: 16px;
    }
    .audit-table-wrap {
      overflow-x: auto;
    }
    .audit-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 0.86rem;
    }
    .audit-table th,
    .audit-table td {
      text-align: left;
      padding: 9px 10px;
      border-bottom: 1px solid var(--border-subtle, rgba(232, 236, 244, 0.08));
      vertical-align: top;
    }
    .audit-table th {
      color: var(--text-secondary, #a4aec0);
      font-weight: 600;
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    .audit-coverage-bar {
      width: 70px;
      height: 6px;
      border-radius: 999px;
      background: var(--bg-elevated, #222938);
      overflow: hidden;
      display: inline-block;
      vertical-align: middle;
      margin-right: 6px;
    }
    .audit-coverage-fill {
      height: 100%;
      background: var(--status-warn, #e5a93c);
    }
    .audit-raw-details summary {
      cursor: pointer;
      font-weight: 600;
      font-size: 0.92rem;
      user-select: none;
    }
    .audit-raw-pre {
      margin: 12px 0 0;
      padding: 14px;
      background: var(--bg-input, #11151d);
      border: 1px solid var(--border-strong, rgba(232, 236, 244, 0.16));
      border-radius: 8px;
      font-family: var(--font-mono, monospace);
      font-size: 0.82rem;
      line-height: 1.5;
      overflow-x: auto;
      white-space: pre-wrap;
    }
    .audit-empty {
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
  `;
  document.head.appendChild(style);
}

function normalizeBooksList(payload) {
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload?.books)) return payload.books;
  if (Array.isArray(payload?.items)) return payload.items;
  return [];
}

function normalizeAuditPayload(payload) {
  const report = payload?.report && typeof payload.report === "object" ? payload.report : (payload || {});
  const reportText = payload?.report_text ?? report?.report_text ?? "";
  return { report, reportText };
}

function extractChapterIndex(item) {
  if (typeof item === "number" || typeof item === "string") return Number(item);
  if (item && typeof item === "object" && item.index !== undefined) return Number(item.index);
  return null;
}

function extractChapterIndices(items) {
  const seen = new Set();
  const out = [];
  for (const item of items || []) {
    const idx = extractChapterIndex(item);
    if (Number.isFinite(idx) && idx >= 1 && !seen.has(idx)) {
      seen.add(idx);
      out.push(idx);
    }
  }
  return out;
}

function formatChapterTooltip(item, kind) {
  if (!item || typeof item !== "object") return "";
  if (kind === "ratio") {
    return `ratio ${Number(item.ratio || 0).toFixed(2)} (${formatNumber(item.hanzi_count || 0)} hz)`;
  }
  if (kind === "hanzi") {
    return `${item.count ?? ""} chars${item.sample ? `: ${item.sample}` : ""}`;
  }
  if (kind === "phrase") {
    return String(item.phrase || "");
  }
  if (kind === "deficit") {
    return `${item.translated_paragraphs ?? "?"}/${item.raw_paragraphs ?? "?"} paras`;
  }
  if (kind === "tail") {
    return String(item.tail || "").slice(0, 60);
  }
  if (kind === "adjacent_dupe") {
    const pct = (Number(item.similarity || 0) * 100).toFixed(0);
    return `vs Ch ${item.prev_index ?? "?"} (${pct}%)`;
  }
  if (kind === "stray_script") {
    const entries = item.scripts && typeof item.scripts === "object" ? Object.entries(item.scripts) : [];
    return entries.map(([k, v]) => `${k}:${v}`).join(", ");
  }
  return "";
}

function renderChapterChips(slug, items, kind, options = {}) {
  const seen = new Set();
  const chips = [];
  const { allowAccept = false, allowUndo = false, busyChapter = null } = options;
  for (const item of items) {
    const idx = extractChapterIndex(item);
    if (idx === null || Number.isNaN(idx)) continue;
    const key = `${idx}:${kind}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const detail = formatChapterTooltip(item, kind);
    const isBulkBusy = busyChapter !== null && Number(busyChapter) === -1;
    const isRowBusy = busyChapter !== null && Number(busyChapter) === idx;
    const isDisabled = isBulkBusy || isRowBusy;
    const chipHtml = `
      <a class="audit-chip" href="#/reader/${encodeURIComponent(slug)}/${idx}" title="${escapeHtml(detail || `Open Chapter ${idx} in Reader`)}">
        <span>Ch ${idx}</span>
        ${detail ? `<span class="audit-chip-detail">(${escapeHtml(detail.length > 26 ? `${detail.slice(0, 26)}…` : detail)})</span>` : ""}
      </a>
    `;
    if (allowAccept || allowUndo) {
      const overrideKind = kind === "tail" ? "truncated" : "hanzi";
      const acceptTitle =
        overrideKind === "truncated"
          ? `Accept intentional ending in Ch ${idx} (only if the chapter ends naturally with symbols, emoticons, or a signature)`
          : `Accept intentional wordplay/character puzzle in Ch ${idx}`;
      const undoTitle =
        overrideKind === "truncated"
          ? `Restore Ch ${idx} as a critical truncated-ending check`
          : `Restore Ch ${idx} as a critical Hanzi leak`;
      const extraHanziAttr =
        overrideKind === "hanzi"
          ? allowAccept
            ? ` data-accept-hanzi="${idx}"`
            : ` data-undo-hanzi="${idx}"`
          : "";
      const btnHtml = allowAccept
        ? `<button type="button" class="audit-btn" data-accept-override="${idx}" data-override-kind="${overrideKind}"${extraHanziAttr} style="padding:2px 7px; font-size:0.74rem;" title="${escapeHtml(acceptTitle)}" ${isDisabled ? "disabled" : ""}>${isRowBusy ? "..." : "Accept"}</button>`
        : `<button type="button" class="audit-btn" data-undo-override="${idx}" data-override-kind="${overrideKind}"${extraHanziAttr} style="padding:2px 7px; font-size:0.74rem;" title="${escapeHtml(undoTitle)}" ${isDisabled ? "disabled" : ""}>${isRowBusy ? "..." : "Undo"}</button>`;
      chips.push(
        `<span style="display:inline-flex; align-items:center; gap:4px;">${chipHtml}${btnHtml}</span>`
      );
    } else {
      chips.push(chipHtml);
    }
  }
  return chips.join("");
}

function computeRepairEstimate(m) {
  if (!m) return null;
  const criticalIndices = new Set();
  const buckets = [
    m.hanziLeakChapters,
    m.refusalChapters,
    m.aiChatterChapters,
    m.missingHeaderChapters,
    m.lowRatioChapters,
    m.paragraphDeficitChapters,
    m.truncatedChapters,
  ];
  for (const bucket of buckets) {
    for (const item of bucket || []) {
      const idx = extractChapterIndex(item);
      if (idx !== null && !Number.isNaN(idx)) criticalIndices.add(idx);
    }
  }
  const count = criticalIndices.size;
  if (count === 0) return null;
  const estCost = Math.max(0.01, count * 0.0012);
  const minMins = Math.max(1, Math.round((count / 6) * 0.25));
  const maxMins = Math.max(minMins + 1, Math.round((count / 6) * 0.75) + 1);
  return {
    count,
    costText: `~$${estCost.toFixed(2)}`,
    timeText: `~${minMins}-${maxMins} min`,
  };
}

export async function render(container, params = {}) {
  ensureStyles();

  const state = {
    books: [],
    slug: params?.slug || store?.getSelectedSlug?.() || "",
    report: null,
    reportText: "",
    loading: false,
    repairing: false,
    batchRepairing: false,
    exporting: false,
    overrideBusyChapter: null,
    overrideBulkBusyKind: null,
    expandedCategories: new Set(),
    noAudit: false,
    disposed: false,
  };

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

  async function runAudit(showDoneToast = false, forceRefresh = false) {
    if (!state.slug) return;
    state.loading = true;
    state.noAudit = false;
    renderUI();
    try {
      const qs = forceRefresh ? "?refresh=1" : "";
      const payload = await apiGet(`/api/books/${encodeURIComponent(state.slug)}/audit${qs}`);
      if (state.disposed) return;
      const { report, reportText } = normalizeAuditPayload(payload);
      state.report = report;
      state.reportText = reportText;
      if (forceRefresh) {
        store?.refreshDashboard?.().catch(() => {});
      }
      if (showDoneToast) {
        showToast?.(report.has_critical ? "Audit complete: critical defects found." : "Audit complete: PASS.", report.has_critical ? "warning" : "success");
      }
    } catch (err) {
      if (state.disposed) return;
      const msg = String(err?.message || err || "");
      if (err?.status === 404 || /404|not found|translated\.json/i.test(msg)) {
        state.noAudit = true;
        state.report = null;
      } else {
        showToast?.(`Audit failed: ${msg}`, "error");
      }
    } finally {
      if (!state.disposed) {
        state.loading = false;
        renderUI();
      }
    }
  }

  async function handleRepair() {
    if (!state.slug || state.repairing) return;
    state.repairing = true;
    renderUI();
    try {
      const res = await apiPost("/api/jobs", { type: "repair", slug: state.slug });
      const jobId = res?.job_id || res?.id || res?.job?.id;
      if (!jobId) {
        throw new Error("Server did not return a job ID.");
      }
      showToast?.("Repair job started.", "success");
      window.location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
    } catch (err) {
      showToast?.(`Failed to start repair job: ${err.message || err}`, "error");
      state.repairing = false;
      renderUI();
    }
  }

  function isBookAuditFailing(book) {
    if (!book || typeof book !== "object") return null;
    const audit = book.audit || {};
    if (audit.has_critical === true || book.has_critical === true) return true;
    if (audit.passed === false) return true;
    const auditStatus = String(audit.status || book.audit_status || "").trim().toLowerCase();
    if (auditStatus === "fail" || auditStatus === "failed" || auditStatus === "critical") return true;
    const critCount = Number(
      audit.critical_issues ??
      audit.critical_defects ??
      audit.critical_count ??
      book.critical_defects ??
      0
    );
    if (critCount > 0) return true;
    if (audit.has_critical === false || audit.passed === true || auditStatus === "pass" || auditStatus === "passed") {
      return false;
    }
    if (String(book.status || "").toUpperCase() === "FAILED") return true;
    return null;
  }

  async function handleBatchRepair() {
    if (state.batchRepairing) return;
    state.batchRepairing = true;
    renderUI();
    try {
      const payload = await apiGet("/api/books");
      if (state.disposed) return;
      const booksList = normalizeBooksList(payload);
      const failingSlugs = [];
      const needsCheck = [];

      for (const b of booksList) {
        if (!b?.slug) continue;
        if (b.slug === state.slug && state.report) {
          if (state.report.has_critical) failingSlugs.push(b.slug);
          continue;
        }
        const explicit = isBookAuditFailing(b);
        if (explicit === true) {
          failingSlugs.push(b.slug);
        } else if (explicit === null) {
          const hasTranslated = Boolean(
            b.has_translation ||
            b.artifacts?.has_translated ||
            Number(b.translated_count) > 0 ||
            Number(b.pass2_qa?.total_chapters) > 0
          );
          if (hasTranslated) needsCheck.push(b.slug);
        }
      }

      if (needsCheck.length > 0) {
        const checks = await Promise.allSettled(
          needsCheck.map((slug) => apiGet(`/api/books/${encodeURIComponent(slug)}/audit`))
        );
        if (state.disposed) return;
        checks.forEach((res, idx) => {
          if (res.status === "fulfilled") {
            const { report } = normalizeAuditPayload(res.value);
            if (report?.has_critical) {
              failingSlugs.push(needsCheck[idx]);
            }
          }
        });
      }

      const uniqueSlugs = Array.from(new Set(failingSlugs));
      if (uniqueSlugs.length === 0) {
        showToast?.("No books with failing audits found.", "info");
        state.batchRepairing = false;
        renderUI();
        return;
      }

      state.batchRepairing = false;
      renderUI();

      const titleBySlug = new Map(booksList.map((b) => [b.slug, b.en_title || b.title || b.slug]));
      const listHtml = uniqueSlugs
        .map(
          (slug) =>
            `<li><strong>${escapeHtml(titleBySlug.get(slug) || slug)}</strong> <span class="text-muted">(${escapeHtml(slug)})</span></li>`
        )
        .join("");

      showModal({
        title: "Confirm Batch Repair",
        bodyHtml: `
          <div style="display:flex; flex-direction:column; gap:12px;">
            <p style="margin:0; font-size:0.9rem;">
              Queue sequential repair for <strong>${formatNumber(uniqueSlugs.length)}</strong> book(s) with failing audits?
            </p>
            <ul style="margin:0; padding-left:1.25rem; max-height:220px; overflow-y:auto; font-size:0.84rem; display:flex; flex-direction:column; gap:4px;">
              ${listHtml}
            </ul>
            <p class="text-muted" style="margin:0; font-size:0.8rem;">
              Only critical chapters are re-translated using your default AI provider, and each book exports an updated EPUB once fixed.
            </p>
            <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
              <button type="button" class="btn btn-secondary btn-sm" id="audit-batch-cancel-btn">Cancel</button>
              <button type="button" class="btn btn-danger btn-sm" id="audit-batch-confirm-btn">Start Batch Repair (${formatNumber(uniqueSlugs.length)} Books)</button>
            </div>
          </div>
        `,
        onMount: (modalEl) => {
          modalEl.querySelector("#audit-batch-cancel-btn")?.addEventListener("click", () => {
            closeModal();
          });
          const confirmBtn = modalEl.querySelector("#audit-batch-confirm-btn");
          confirmBtn?.addEventListener("click", async () => {
            confirmBtn.disabled = true;
            confirmBtn.textContent = "Starting...";
            state.batchRepairing = true;
            renderUI();
            try {
              const jobRes = await apiPost("/api/jobs", {
                type: "repair_batch",
                options: { slugs: uniqueSlugs },
              });
              const jobId = jobRes?.job_id || jobRes?.id || jobRes?.job?.id;
              if (!jobId) {
                throw new Error("Server did not return a job ID.");
              }
              closeModal();
              showToast?.(`Batch repair started for ${uniqueSlugs.length} failing book(s).`, "success");
              window.location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
            } catch (err) {
              if (!state.disposed) {
                showToast?.(`Batch repair failed: ${err.message || err}`, "error");
                state.batchRepairing = false;
                confirmBtn.disabled = false;
                confirmBtn.textContent = `Start Batch Repair (${formatNumber(uniqueSlugs.length)} Books)`;
                renderUI();
              }
            }
          });
        },
      });
    } catch (err) {
      if (!state.disposed) {
        showToast?.(`Batch repair failed: ${err.message || err}`, "error");
        state.batchRepairing = false;
        renderUI();
      }
    }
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
        showToast?.("Export job started.", "success");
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

  function extractMetrics(r) {
    const hanziLeakChapters = r.hanzi_leak_chapters || [];
    const acceptedHanziChapters = r.accepted_hanzi_chapters || [];
    const hanziLeakChars = r.hanzi_leak_chars ?? r.total_hanzi_leaked ?? 0;
    const refusalChapters = r.refusal_chapters || r.refusal_hits || [];
    const aiChatterChapters = r.ai_chatter_chapters || r.ai_chatter_hits || [];
    const missingHeaderChapters = r.missing_header_chapters || [];
    const lowRatioChapters = r.low_ratio_chapters || [];
    const severeLowRatioChapters = r.severe_low_ratio_chapters || [];
    const lowRatioCount = r.low_ratio_count ?? lowRatioChapters.length;
    const severeLowRatioCount = r.severe_low_ratio_count ?? severeLowRatioChapters.length;
    const paragraphDeficitChapters = r.paragraph_deficit_chapters || [];
    const truncatedChapters = r.truncated_chapters || r.truncated_endings || [];
    const acceptedTruncatedChapters = r.accepted_truncated_chapters || [];

    const midBodyHeaderChapters = r.mid_body_header_chapters || [];
    const doubledTitleChapters = r.doubled_title_chapters || [];
    const untitledChapters = r.untitled_chapters || [];
    const mixedBracketChapters = r.mixed_bracket_chapters || [];
    const duplicateParagraphChapters = r.duplicate_paragraph_chapters || [];
    const trailingPromoHits = r.trailing_promo_chapters || r.trailing_promo_hits || [];
    const seamOutliers = r.seam_outlier_chapters || r.seam_outliers || [];
    const literalIdiomCount = r.literal_idiom_count ?? 0;
    const literalIdiomChapters = r.literal_idiom_chapters || [];
    const fillerDensity = r.filler_density || { total: 0, per_100_chapters: 0, breakdown: {} };
    const adjacentDuplicateChapters = r.adjacent_duplicate_chapters || [];
    const strayScriptChapters = r.stray_script_chapters || [];

    const criticalCount =
      hanziLeakChapters.length +
      refusalChapters.length +
      aiChatterChapters.length +
      missingHeaderChapters.length +
      lowRatioCount +
      paragraphDeficitChapters.length +
      truncatedChapters.length;

    const glitchCount =
      missingHeaderChapters.length +
      midBodyHeaderChapters.length +
      doubledTitleChapters.length +
      untitledChapters.length +
      mixedBracketChapters.length +
      duplicateParagraphChapters.length;

    return {
      hanziLeakChapters,
      acceptedHanziChapters,
      hanziLeakChars,
      refusalChapters,
      aiChatterChapters,
      missingHeaderChapters,
      lowRatioChapters,
      severeLowRatioChapters,
      lowRatioCount,
      severeLowRatioCount,
      paragraphDeficitChapters,
      truncatedChapters,
      acceptedTruncatedChapters,
      midBodyHeaderChapters,
      doubledTitleChapters,
      untitledChapters,
      mixedBracketChapters,
      duplicateParagraphChapters,
      trailingPromoHits,
      seamOutliers,
      literalIdiomCount,
      literalIdiomChapters,
      fillerDensity,
      adjacentDuplicateChapters,
      strayScriptChapters,
      criticalCount,
      glitchCount,
    };
  }

  function renderDefectExplorer(m) {
    const categories = [
      { title: "Hanzi Leaks", severity: "critical", items: m.hanziLeakChapters, kind: "hanzi" },
      { title: "Refusals / Summary Fallbacks", severity: "critical", items: m.refusalChapters, kind: "phrase" },
      { title: "AI Chatter / Prompt Leakage", severity: "critical", items: m.aiChatterChapters, kind: "phrase" },
      { title: "Low Completeness Ratio", severity: "critical", items: m.lowRatioChapters, kind: "ratio" },
      { title: "Severe Low Ratio (< 0.38)", severity: "critical", items: m.severeLowRatioChapters, kind: "ratio" },
      { title: "Missing Chapter Headers", severity: "critical", items: m.missingHeaderChapters, kind: "plain" },
      { title: "Paragraph Deficits", severity: "critical", items: m.paragraphDeficitChapters, kind: "deficit" },
      { title: "Truncated Endings", severity: "critical", items: m.truncatedChapters, kind: "tail" },
      { title: "Mid-Body Chapter Headers", severity: "warning", items: m.midBodyHeaderChapters, kind: "plain" },
      { title: "Doubled Chapter Titles", severity: "warning", items: m.doubledTitleChapters, kind: "plain" },
      { title: "Untitled Chapters", severity: "warning", items: m.untitledChapters, kind: "plain" },
      { title: "Full-Width Brackets (【】)", severity: "warning", items: m.mixedBracketChapters, kind: "plain" },
      { title: "Duplicate Paragraphs", severity: "warning", items: m.duplicateParagraphChapters, kind: "plain" },
      { title: "Trailing Promos / Author Notes", severity: "warning", items: m.trailingPromoHits, kind: "phrase" },
      { title: "Healed Paragraph-Seam Outliers", severity: "warning", items: m.seamOutliers, kind: "deficit" },
      { title: "Literal Idiom Calques", severity: "warning", items: m.literalIdiomChapters, kind: "phrase" },
      { title: "Adjacent Duplicate Chapters", severity: "warning", items: m.adjacentDuplicateChapters, kind: "adjacent_dupe" },
      { title: "Stray Third-Language Scripts", severity: "warning", items: m.strayScriptChapters, kind: "stray_script" },
    ];

    const nonEmpty = categories.filter((c) => Array.isArray(c.items) && c.items.length > 0);
    const cleanCount = categories.length - nonEmpty.length;

    return `
      <section class="audit-section">
        <div class="audit-section-title">
          <span>Interactive Defect Explorer</span>
          <span style="font-size:0.82rem; font-weight:400; color:var(--text-secondary, #8b949e);">
            ${nonEmpty.length} active categories &bull; ${cleanCount} clean categories
          </span>
        </div>
        ${
          nonEmpty.length === 0
            ? `<div style="color:var(--accent-ok); font-size:0.92rem;">Zero chapter-level defects detected across all categories.</div>`
            : `
              <div class="audit-defect-list">
                ${nonEmpty
                  .map((cat) => {
                    const isExpanded = state.expandedCategories.has(cat.title);
                    const totalItems = cat.items.length;
                    const visibleItems =
                      totalItems > 30 && !isExpanded ? cat.items.slice(0, 30) : cat.items;
                    const guidanceHtml =
                      cat.kind === "tail"
                        ? `<div style="font-size:0.78rem; color:var(--text-secondary, #94a3b8); margin-bottom:0.45rem; line-height:1.45;"><strong>How to check:</strong> Click a chapter chip to view its ending in the Reader. <span style="color:var(--accent-ok);"><strong>Good (Accept):</strong></span> intentional endings like emoticons (<code>·ࡇ·</code>), comic symbols (<code>#@%#</code>), sound effects (<code>"Wow~~" xN</code>), or a signature (<code>—Name</code>). <span style="color:var(--accent-err);"><strong>Bad (Repair):</strong></span> a sentence cut off mid-thought or missing the end of the Chinese chapter.</div>`
                        : cat.kind === "hanzi"
                        ? `<div style="font-size:0.78rem; color:var(--text-secondary, #94a3b8); margin-bottom:0.45rem; line-height:1.45;"><strong>How to check:</strong> Click a chapter chip to inspect the characters in the Reader. <span style="color:var(--accent-ok);"><strong>Good (Accept):</strong></span> intentional Chinese character riddles or wordplay puns. <span style="color:var(--accent-err);"><strong>Bad (Repair):</strong></span> normal untranslated words or sentences accidentally left in Chinese.</div>`
                        : "";
                    const overrideKind = cat.kind === "tail" ? "truncated" : "hanzi";
                    const canBulkAccept = (cat.kind === "hanzi" || cat.kind === "tail") && totalItems > 1;
                    const bulkAcceptDisabled =
                      state.overrideBulkBusyKind !== null || state.overrideBusyChapter !== null;
                    return `
                      <div class="audit-defect-row ${cat.severity}">
                        <div class="audit-defect-head">
                          <strong>${escapeHtml(cat.title)}</strong>
                          <div style="display:flex; align-items:center; gap:6px;">
                            <span class="audit-badge ${cat.severity === "critical" ? "audit-badge-crit" : "audit-badge-warn"}">
                              ${totalItems} chapter${totalItems === 1 ? "" : "s"}
                            </span>
                            ${
                              canBulkAccept
                                ? `<button type="button" class="audit-btn" data-accept-all-override="${overrideKind}" ${
                                    bulkAcceptDisabled ? "disabled" : ""
                                  } style="padding:2px 8px; font-size:0.74rem; color:var(--accent-ok); border-color:var(--accent-ok);">${
                                    state.overrideBulkBusyKind === overrideKind
                                      ? "Accepting..."
                                      : `Accept All (${totalItems})`
                                  }</button>`
                                : ""
                            }
                            ${
                              totalItems > 30
                                ? `<button type="button" class="audit-btn" data-expand-cat="${escapeHtml(cat.title)}" style="padding:2px 8px; font-size:0.74rem;">${
                                    isExpanded ? "Show first 30" : `Show all ${totalItems}`
                                  }</button>`
                                : ""
                            }
                          </div>
                        </div>
                        ${guidanceHtml}
                        <div class="audit-chips">
                          ${renderChapterChips(state.slug, visibleItems, cat.kind, {
                            allowAccept: cat.kind === "hanzi" || cat.kind === "tail",
                            busyChapter: state.overrideBulkBusyKind !== null ? -1 : state.overrideBusyChapter,
                          })}
                        </div>
                      </div>
                    `;
                  })
                  .join("")}
              </div>
            `
        }
        ${
          Array.isArray(m.acceptedHanziChapters) && m.acceptedHanziChapters.length > 0
            ? (() => {
                const items = m.acceptedHanziChapters;
                const catKey = "__accepted_hanzi__";
                const isExpanded = state.expandedCategories.has(catKey);
                const visible = items.length > 30 && !isExpanded ? items.slice(0, 30) : items;
                const bulkUndoDisabled =
                  state.overrideBulkBusyKind !== null || state.overrideBusyChapter !== null;
                return `
                  <div class="audit-defect-row" style="border-left: 3px solid var(--status-pass, #3fb97a); margin-top: 4px;">
                    <div class="audit-defect-head">
                      <strong>Accepted Wordplay Chapters (Hanzi Override)</strong>
                      <div style="display:flex; align-items:center; gap:6px;">
                        <span class="audit-badge audit-badge-pass">
                          ${items.length} chapter${items.length === 1 ? "" : "s"}
                        </span>
                        ${
                          items.length > 1
                            ? `<button type="button" class="audit-btn" data-undo-all-override="hanzi" ${
                                bulkUndoDisabled ? "disabled" : ""
                              } style="padding:2px 8px; font-size:0.74rem;">${
                                state.overrideBulkBusyKind === "hanzi" ? "Updating..." : "Undo All"
                              }</button>`
                            : ""
                        }
                        ${
                          items.length > 30
                            ? `<button type="button" class="audit-btn" data-expand-cat="${catKey}" style="padding:2px 8px; font-size:0.74rem;">${
                                isExpanded ? "Show first 30" : `Show all ${items.length}`
                              }</button>`
                            : ""
                        }
                      </div>
                    </div>
                    <div class="audit-chips">
                      ${renderChapterChips(state.slug, visible, "hanzi", {
                        allowUndo: true,
                        busyChapter: state.overrideBulkBusyKind !== null ? -1 : state.overrideBusyChapter,
                      })}
                    </div>
                  </div>
                `;
              })()
            : ""
        }
        ${
          Array.isArray(m.acceptedTruncatedChapters) && m.acceptedTruncatedChapters.length > 0
            ? (() => {
                const items = m.acceptedTruncatedChapters;
                const catKey = "__accepted_truncated__";
                const isExpanded = state.expandedCategories.has(catKey);
                const visible = items.length > 30 && !isExpanded ? items.slice(0, 30) : items;
                const bulkUndoDisabled =
                  state.overrideBulkBusyKind !== null || state.overrideBusyChapter !== null;
                return `
                  <div class="audit-defect-row" style="border-left: 3px solid var(--status-pass, #3fb97a); margin-top: 4px;">
                    <div class="audit-defect-head">
                      <strong>Accepted Ending Chapters (Truncated Ending Override)</strong>
                      <div style="display:flex; align-items:center; gap:6px;">
                        <span class="audit-badge audit-badge-pass">
                          ${items.length} chapter${items.length === 1 ? "" : "s"}
                        </span>
                        ${
                          items.length > 1
                            ? `<button type="button" class="audit-btn" data-undo-all-override="truncated" ${
                                bulkUndoDisabled ? "disabled" : ""
                              } style="padding:2px 8px; font-size:0.74rem;">${
                                state.overrideBulkBusyKind === "truncated" ? "Updating..." : "Undo All"
                              }</button>`
                            : ""
                        }
                        ${
                          items.length > 30
                            ? `<button type="button" class="audit-btn" data-expand-cat="${catKey}" style="padding:2px 8px; font-size:0.74rem;">${
                                isExpanded ? "Show first 30" : `Show all ${items.length}`
                              }</button>`
                            : ""
                        }
                      </div>
                    </div>
                    <div class="audit-chips">
                      ${renderChapterChips(state.slug, visible, "tail", {
                        allowUndo: true,
                        busyChapter: state.overrideBulkBusyKind !== null ? -1 : state.overrideBusyChapter,
                      })}
                    </div>
                  </div>
                `;
              })()
            : ""
        }
      </section>
    `;
  }

  function renderTables(r) {
    const drift = Array.isArray(r.term_drift_suspects) ? r.term_drift_suspects : [];
    const flagged = Array.isArray(r.top_flagged_issues) ? r.top_flagged_issues : [];
    const totalFlagged = r.total_flagged_issues ?? flagged.length;

    return `
      <div class="audit-two-col">
        <section class="audit-section">
          <div class="audit-section-title">
            <span>Core-Term Drift Suspects (${drift.length})</span>
          </div>
          ${
            drift.length === 0
              ? `<div style="font-size:0.88rem; color:var(--text-secondary, #8b949e);">No high-frequency Story Bible term drift detected.</div>`
              : `
                <div class="audit-table-wrap">
                  <table class="audit-table">
                    <thead>
                      <tr>
                        <th>ZH Term</th>
                        <th>Locked EN</th>
                        <th>EN</th>
                        <th>Raw</th>
                        <th>Coverage</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${drift
                        .map((item) => {
                          const pct = Math.max(0, Math.min(100, Number(item.coverage_pct) || 0));
                          return `
                            <tr>
                              <td>${escapeHtml(item.zh || "")}</td>
                              <td>${escapeHtml(item.en || "")}</td>
                              <td>${formatNumber(item.en_count || 0)}</td>
                              <td>${formatNumber(item.raw_count || 0)}</td>
                              <td>
                                <span class="audit-coverage-bar"><span class="audit-coverage-fill" style="width:${pct}%;"></span></span>
                                ${pct.toFixed(1)}%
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

        <section class="audit-section">
          <div class="audit-section-title">
            <span>Top Flagged QA Issues (${flagged.length}${totalFlagged > flagged.length ? ` of ${formatNumber(totalFlagged)}` : ""})</span>
          </div>
          ${
            flagged.length === 0
              ? `<div style="font-size:0.88rem; color:var(--accent-ok);">No flagged chapter QA issues.</div>`
              : `
                <div class="audit-table-wrap">
                  <table class="audit-table">
                    <thead>
                      <tr>
                        <th>Chapter</th>
                        <th>Issue</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${flagged
                        .map(
                          (item) => `
                            <tr>
                              <td>
                                <a class="audit-chip" href="#/reader/${encodeURIComponent(state.slug)}/${Number(item.index)}">Ch ${Number(item.index)}</a>
                              </td>
                              <td>${escapeHtml(String(item.issue || ""))}</td>
                              <td>
                                <a class="audit-btn" style="padding:3px 8px; font-size:0.78rem;" href="#/reader/${encodeURIComponent(state.slug)}/${Number(item.index)}">Inspect</a>
                              </td>
                            </tr>
                          `
                        )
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

  function renderUI() {
    if (state.disposed) return;

    const r = state.report;
    const m = r ? extractMetrics(r) : null;
    const verdictPass = r ? !r.has_critical : false;
    const repairEst = m ? computeRepairEstimate(m) : null;

    container.innerHTML = `
      <div class="audit-shell">
        <div class="audit-header">
          <div class="audit-header-group">
            <button type="button" id="audit-refresh-btn" class="audit-btn audit-btn-primary" ${!state.slug || state.loading ? "disabled" : ""}>
              ${state.loading ? "Auditing..." : "Run / Refresh Audit"}
            </button>

            <button type="button" id="audit-repair-btn" class="audit-btn audit-btn-danger" ${!state.slug || state.repairing || state.noAudit ? "disabled" : ""}>
              ${state.repairing ? "Starting Repair..." : "Repair Critical Defects"}
            </button>
            ${
              repairEst
                ? `<span class="audit-badge audit-badge-warn" title="Estimated chapters, cost, and duration at 6 workers">${escapeHtml(`${repairEst.count} ch · Est. ${repairEst.costText} · ${repairEst.timeText}`)}</span>`
                : ""
            }

            <button type="button" id="audit-batch-repair-btn" class="audit-btn audit-btn-danger" ${state.batchRepairing || state.books.length === 0 ? "disabled" : ""} title="Inspect all books for failing audits and launch a batch repair job">
              ${state.batchRepairing ? "Scanning Books..." : "Batch Repair All Failing Books"}
            </button>
          </div>

          <div class="audit-header-group">
            <button type="button" id="audit-export-btn" class="audit-btn" ${!state.slug || state.exporting || state.noAudit ? "disabled" : ""}>
              ${state.exporting ? "Exporting..." : "Re-Export EPUB"}
            </button>
            <a class="audit-btn" href="#/reader/${encodeURIComponent(state.slug || "")}">Open Reader</a>
          </div>
        </div>

        ${
          !state.slug
            ? `
              <div class="audit-empty">
                <h2 style="margin:0;">No Book Selected</h2>
                <p style="margin:0; color:var(--text-secondary, #8b949e);">Choose a book to inspect its translation quality audit.</p>
              </div>
            `
            : state.loading && !r
              ? `
                <div class="audit-empty">
                  <p style="margin:0;">Running post-translation audit for <strong>${escapeHtml(state.slug)}</strong>...</p>
                </div>
              `
              : state.noAudit || !r
                ? `
                  <div class="audit-empty">
                    <h2 style="margin:0;">No Translation Available to Audit</h2>
                    <p style="margin:0; color:var(--text-secondary, #8b949e);">
                      <code>${escapeHtml(state.slug)}</code> has no <code>translated.json</code> yet.
                    </p>
                    <button type="button" id="audit-open-pipeline" class="audit-btn audit-btn-primary">Open Pipeline Runner</button>
                  </div>
                `
                : `
                  <div class="audit-kpi-grid">
                    <div class="audit-kpi-card ${verdictPass ? "is-pass" : "is-fail"}">
                      <div class="audit-kpi-label">Overall Verdict</div>
                      <div class="audit-kpi-value" style="color:${verdictPass ? "var(--accent-ok)" : "var(--accent-err)"};">
                        ${verdictPass ? "PASS" : "FAIL"}
                      </div>
                      <div class="audit-kpi-sub">
                        Critical Issues: <strong>${formatNumber(m.criticalCount)}</strong> &bull;
                        Chapters: ${formatNumber(r.chapter_count || 0)}
                        ${r.min_index != null && r.max_index != null ? `(${r.min_index}..${r.max_index})` : ""}
                      </div>
                    </div>

                    <div class="audit-kpi-card">
                      <div class="audit-kpi-label">Completeness Ratio</div>
                      <div class="audit-kpi-value">${Number(r.ratio_median || 0).toFixed(3)}</div>
                      <div class="audit-kpi-sub">
                        Min: ${Number(r.ratio_min || 0).toFixed(3)} &bull;
                        Low: <strong>${formatNumber(m.lowRatioCount)}</strong> &bull;
                        Severe: <strong style="color:${m.severeLowRatioCount > 0 ? "var(--accent-err)" : "inherit"};">${formatNumber(m.severeLowRatioCount)}</strong>
                      </div>
                    </div>

                    <div class="audit-kpi-card">
                      <div class="audit-kpi-label">Hanzi Leaks</div>
                      <div class="audit-kpi-value" style="color:${m.hanziLeakChapters.length > 0 ? "var(--accent-err)" : "var(--accent-ok)"};">
                        ${formatNumber(m.hanziLeakChapters.length)} ch
                      </div>
                      <div class="audit-kpi-sub">
                        Total leaked characters: <strong>${formatNumber(m.hanziLeakChars)}</strong>
                      </div>
                    </div>

                    <div class="audit-kpi-card">
                      <div class="audit-kpi-label">Refusals &amp; AI Chatter</div>
                      <div class="audit-kpi-value" style="color:${m.refusalChapters.length + m.aiChatterChapters.length > 0 ? "var(--accent-err)" : "var(--accent-ok)"};">
                        ${formatNumber(m.refusalChapters.length)} / ${formatNumber(m.aiChatterChapters.length)}
                      </div>
                      <div class="audit-kpi-sub">
                        Refusals: ${formatNumber(m.refusalChapters.length)} &bull;
                        AI-chatter: ${formatNumber(m.aiChatterChapters.length)}
                      </div>
                    </div>

                    <div class="audit-kpi-card">
                      <div class="audit-kpi-label">Missing Headers &amp; Glitches</div>
                      <div class="audit-kpi-value">${formatNumber(m.glitchCount)}</div>
                      <div class="audit-kpi-sub">
                        Missing: ${m.missingHeaderChapters.length}, Mid-body: ${m.midBodyHeaderChapters.length},
                        Doubled: ${m.doubledTitleChapters.length}, Untitled: ${m.untitledChapters.length},
                        Brackets: ${m.mixedBracketChapters.length}, Dupes: ${m.duplicateParagraphChapters.length}
                      </div>
                    </div>

                    <div class="audit-kpi-card">
                      <div class="audit-kpi-label">Deficits &amp; Truncated Endings</div>
                      <div class="audit-kpi-value" style="color:${m.paragraphDeficitChapters.length + m.truncatedChapters.length > 0 ? "var(--accent-err)" : "var(--accent-ok)"};">
                        ${formatNumber(m.paragraphDeficitChapters.length)} / ${formatNumber(m.truncatedChapters.length)}
                      </div>
                      <div class="audit-kpi-sub">
                        Paragraph deficits: ${formatNumber(m.paragraphDeficitChapters.length)} &bull;
                        Truncated endings: ${formatNumber(m.truncatedChapters.length)}
                      </div>
                    </div>

                    <div class="audit-kpi-card">
                      <div class="audit-kpi-label">Promos, Seams &amp; Calques</div>
                      <div class="audit-kpi-value">${formatNumber(m.trailingPromoHits.length + m.seamOutliers.length + m.literalIdiomCount)}</div>
                      <div class="audit-kpi-sub">
                        Trailing promos: ${formatNumber(m.trailingPromoHits.length)} &bull;
                        Seam outliers: ${formatNumber(m.seamOutliers.length)} &bull;
                        Idiom calques: ${formatNumber(m.literalIdiomCount)}
                      </div>
                    </div>

                    <div class="audit-kpi-card">
                      <div class="audit-kpi-label">Filler Density</div>
                      <div class="audit-kpi-value">${Number(m.fillerDensity?.per_100_chapters || 0).toFixed(1)} <span style="font-size:0.85rem; font-weight:500; color:var(--text-secondary, #a4aec0);">/ 100 ch</span></div>
                      <div class="audit-kpi-sub">
                        Total: <strong>${formatNumber(m.fillerDensity?.total || 0)}</strong>
                        ${(() => {
                          const entries = Object.entries(m.fillerDensity?.breakdown || {}).filter(([, v]) => Number(v) > 0);
                          return entries.length > 0
                            ? ` &bull; ${entries.map(([k, v]) => `${escapeHtml(k)}: ${formatNumber(v)}`).join(", ")}`
                            : " &bull; No translationese fillers";
                        })()}
                      </div>
                    </div>

                    <div class="audit-kpi-card">
                      <div class="audit-kpi-label">Adjacent Dupes &amp; Stray Scripts</div>
                      <div class="audit-kpi-value" style="color:${m.adjacentDuplicateChapters.length + m.strayScriptChapters.length > 0 ? "var(--accent-warn)" : "var(--accent-ok)"};">
                        ${formatNumber(m.adjacentDuplicateChapters.length)} / ${formatNumber(m.strayScriptChapters.length)}
                      </div>
                      <div class="audit-kpi-sub">
                        Adjacent dupes: ${formatNumber(m.adjacentDuplicateChapters.length)} &bull;
                        Stray scripts: ${formatNumber(m.strayScriptChapters.length)}
                      </div>
                    </div>
                  </div>

                  ${renderDefectExplorer(m)}
                  ${renderTables(r)}

                  <section class="audit-section">
                    <div class="audit-section-title">
                      <span>Raw Audit Report Text</span>
                      ${state.reportText ? `<button type="button" id="audit-copy-report" class="audit-btn" style="padding:3px 9px; font-size:0.78rem;">Copy Report</button>` : ""}
                    </div>
                    <details class="audit-raw-details">
                      <summary>Show Full Audit Report</summary>
                      <pre class="audit-raw-pre">${escapeHtml(state.reportText || "No raw report_text returned by server.")}</pre>
                    </details>
                  </section>
                `
        }
      </div>
    `;

    bindEvents();
  }

  function bindEvents() {
    container.querySelector("#audit-refresh-btn")?.addEventListener("click", () => {
      runAudit(true, true);
    });

    container.querySelector("#audit-repair-btn")?.addEventListener("click", handleRepair);
    container.querySelector("#audit-batch-repair-btn")?.addEventListener("click", handleBatchRepair);
    container.querySelector("#audit-export-btn")?.addEventListener("click", handleReExport);

    async function toggleAuditOverride(chapterIndex, accepted, kind = "hanzi") {
      if (!state.slug || state.overrideBusyChapter !== null || state.overrideBulkBusyKind !== null) return;
      const cleanKind = kind === "truncated" ? "truncated" : "hanzi";
      state.overrideBusyChapter = chapterIndex;
      renderUI();
      try {
        const res = await apiPost(
          `/api/books/${encodeURIComponent(state.slug)}/audit/overrides`,
          {
            chapter_index: Number(chapterIndex),
            accepted,
            kind: cleanKind,
            reason: cleanKind === "truncated" ? "intentional_ending" : "wordplay",
          }
        );
        if (state.disposed) return;
        const { report, reportText } = normalizeAuditPayload(res);
        state.report = report;
        state.reportText = reportText;
        showToast?.(
          cleanKind === "truncated"
            ? accepted
              ? `Accepted Ch ${chapterIndex} as an intentional chapter ending.`
              : `Restored Ch ${chapterIndex} truncated-ending audit check.`
            : accepted
            ? `Accepted Ch ${chapterIndex} as intentional wordplay.`
            : `Restored Ch ${chapterIndex} Hanzi audit check.`,
          accepted ? "success" : "info"
        );
        store?.refreshDashboard?.().catch(() => {});
      } catch (err) {
        if (!state.disposed) {
          showToast?.(`Override update failed: ${err?.message || err}`, "error");
        }
      } finally {
        if (!state.disposed) {
          state.overrideBusyChapter = null;
          renderUI();
        }
      }
    }

    async function toggleBulkAuditOverride(chapterIndices, accepted, kind = "hanzi") {
      if (
        !state.slug ||
        !Array.isArray(chapterIndices) ||
        chapterIndices.length === 0 ||
        state.overrideBusyChapter !== null ||
        state.overrideBulkBusyKind !== null
      ) {
        return;
      }
      const cleanKind = kind === "truncated" ? "truncated" : "hanzi";
      state.overrideBulkBusyKind = cleanKind;
      renderUI();
      try {
        const res = await apiPost(
          `/api/books/${encodeURIComponent(state.slug)}/audit/overrides`,
          {
            chapter_indices: chapterIndices,
            accepted,
            kind: cleanKind,
            reason: cleanKind === "truncated" ? "intentional_ending" : "wordplay",
          }
        );
        if (state.disposed) return;
        const { report, reportText } = normalizeAuditPayload(res);
        state.report = report;
        state.reportText = reportText;
        const n = chapterIndices.length;
        showToast?.(
          cleanKind === "truncated"
            ? accepted
              ? `Accepted ${n} chapters as intentional chapter endings.`
              : `Restored ${n} truncated-ending audit checks.`
            : accepted
            ? `Accepted ${n} chapters as intentional wordplay.`
            : `Restored ${n} Hanzi audit checks.`,
          accepted ? "success" : "info"
        );
        store?.refreshDashboard?.().catch(() => {});
      } catch (err) {
        if (!state.disposed) {
          showToast?.(`Bulk override update failed: ${err?.message || err}`, "error");
        }
      } finally {
        if (!state.disposed) {
          state.overrideBulkBusyKind = null;
          renderUI();
        }
      }
    }

    container.querySelectorAll("[data-accept-override]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-accept-override"));
        const kind = btn.getAttribute("data-override-kind") || "hanzi";
        if (idx > 0) toggleAuditOverride(idx, true, kind);
      });
    });

    container.querySelectorAll("[data-undo-override]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-undo-override"));
        const kind = btn.getAttribute("data-override-kind") || "hanzi";
        if (idx > 0) toggleAuditOverride(idx, false, kind);
      });
    });

    container.querySelectorAll("[data-accept-all-override]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const kind = btn.getAttribute("data-accept-all-override") === "truncated" ? "truncated" : "hanzi";
        const m = state.report ? extractMetrics(state.report) : null;
        if (!m) return;
        const items = kind === "truncated" ? m.truncatedChapters : m.hanziLeakChapters;
        const indices = extractChapterIndices(items);
        if (indices.length === 0) return;
        const label = kind === "truncated" ? "Truncated Endings" : "Hanzi Leaks";
        showModal({
          title: `Accept All ${indices.length} ${label}?`,
          bodyHtml: `
            <div style="display:flex; flex-direction:column; gap:12px;">
              <p style="margin:0; font-size:0.9rem; line-height:1.45;">
                Accept all <strong>${formatNumber(indices.length)}</strong> chapters in <strong>${escapeHtml(label)}</strong> as intentional?
              </p>
              <p class="text-muted" style="margin:0; font-size:0.82rem;">
                You can undo any single chapter or click <strong>Undo All</strong> at any time.
              </p>
              <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                <button type="button" class="btn btn-secondary btn-sm" id="audit-bulk-cancel-btn">Cancel</button>
                <button type="button" class="btn btn-primary btn-sm" id="audit-bulk-confirm-btn">Accept All (${formatNumber(indices.length)})</button>
              </div>
            </div>
          `,
          onMount: (modalEl) => {
            modalEl.querySelector("#audit-bulk-cancel-btn")?.addEventListener("click", () => closeModal());
            modalEl.querySelector("#audit-bulk-confirm-btn")?.addEventListener("click", () => {
              closeModal();
              toggleBulkAuditOverride(indices, true, kind);
            });
          },
        });
      });
    });

    container.querySelectorAll("[data-undo-all-override]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const kind = btn.getAttribute("data-undo-all-override") === "truncated" ? "truncated" : "hanzi";
        const m = state.report ? extractMetrics(state.report) : null;
        if (!m) return;
        const items = kind === "truncated" ? m.acceptedTruncatedChapters : m.acceptedHanziChapters;
        const indices = extractChapterIndices(items);
        if (indices.length === 0) return;
        const label = kind === "truncated" ? "Accepted Ending Chapters" : "Accepted Wordplay Chapters";
        showModal({
          title: `Undo All ${indices.length} ${label}?`,
          bodyHtml: `
            <div style="display:flex; flex-direction:column; gap:12px;">
              <p style="margin:0; font-size:0.9rem; line-height:1.45;">
                Restore audit checks for all <strong>${formatNumber(indices.length)}</strong> chapters in <strong>${escapeHtml(label)}</strong>?
              </p>
              <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                <button type="button" class="btn btn-secondary btn-sm" id="audit-bulk-cancel-btn">Cancel</button>
                <button type="button" class="btn btn-danger btn-sm" id="audit-bulk-confirm-btn">Undo All (${formatNumber(indices.length)})</button>
              </div>
            </div>
          `,
          onMount: (modalEl) => {
            modalEl.querySelector("#audit-bulk-cancel-btn")?.addEventListener("click", () => closeModal());
            modalEl.querySelector("#audit-bulk-confirm-btn")?.addEventListener("click", () => {
              closeModal();
              toggleBulkAuditOverride(indices, false, kind);
            });
          },
        });
      });
    });

    container.querySelectorAll("[data-expand-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const title = btn.getAttribute("data-expand-cat");
        if (!title) return;
        if (state.expandedCategories.has(title)) {
          state.expandedCategories.delete(title);
        } else {
          state.expandedCategories.add(title);
        }
        renderUI();
      });
    });

    container.querySelector("#audit-open-pipeline")?.addEventListener("click", () => {
      if (state.slug) store?.setSelectedSlug?.(state.slug);
      window.location.hash = state.slug ? `#/pipeline/${encodeURIComponent(state.slug)}` : "#/pipeline";
    });

    container.querySelector("#audit-copy-report")?.addEventListener("click", async (e) => {
      e.preventDefault();
      e.stopPropagation();
      try {
        await navigator.clipboard.writeText(state.reportText || "");
        showToast?.("Audit report copied to clipboard.", "success");
      } catch {
        showToast?.("Failed to copy report to clipboard.", "error");
      }
    });
  }

  const onJobFinished = (event) => {
    if (state.disposed || !state.slug) return;
    const job = event?.detail || {};
    const jobSlugs = Array.isArray(job?.options?.slugs) ? job.options.slugs : [];
    if (job.slug === state.slug || jobSlugs.includes(state.slug)) {
      runAudit(false, true);
    }
  };
  window.addEventListener("lorelock:job-finished", onJobFinished);

  await loadBooks();
  if (!state.disposed && state.slug) {
    await runAudit(false);
  } else if (!state.disposed) {
    renderUI();
  }

  return () => {
    state.disposed = true;
    window.removeEventListener("lorelock:job-finished", onJobFinished);
  };
}
