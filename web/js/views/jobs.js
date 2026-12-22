/**
 * LoreLock Studio - Jobs Queue & Live Streaming Console View.
 */

import {
  apiGet,
  apiPost,
  escapeHtml,
  showToast,
  streamJob,
} from "../api.js";

const MAX_LOG_LINES = 2000;

const STATUS_BADGE_STYLE = {
  running: "background:rgba(245,158,11,0.16); color:#fbbf24; border:1px solid rgba(245,158,11,0.4);",
  queued: "background:rgba(59,130,246,0.16); color:#60a5fa; border:1px solid rgba(59,130,246,0.4);",
  pending: "background:rgba(59,130,246,0.16); color:#60a5fa; border:1px solid rgba(59,130,246,0.4);",
  completed: "background:rgba(16,185,129,0.16); color:#34d399; border:1px solid rgba(16,185,129,0.4);",
  succeeded: "background:rgba(16,185,129,0.16); color:#34d399; border:1px solid rgba(16,185,129,0.4);",
  failed: "background:rgba(239,68,68,0.16); color:#f87171; border:1px solid rgba(239,68,68,0.4);",
  cancelled: "background:rgba(100,116,139,0.18); color:#cbd5e1; border:1px solid rgba(100,116,139,0.4);",
};

function extractJobsList(res) {
  if (Array.isArray(res)) return res;
  if (Array.isArray(res?.jobs)) return res.jobs;
  if (Array.isArray(res?.items)) return res.items;
  return [];
}

function getJobId(job) {
  return String(job?.id || job?.job_id || "");
}

function normalizeStatus(status) {
  const s = String(status || "unknown").trim().toLowerCase();
  if (s === "succeeded" || s === "success" || s === "done") return "completed";
  if (s === "canceled") return "cancelled";
  return s;
}

function isJobActive(status) {
  const s = normalizeStatus(status);
  return s === "running" || s === "queued" || s === "pending";
}

function parseTimestampMs(val) {
  if (val === null || val === undefined || val === "") return null;
  if (typeof val === "number") {
    return val > 1e12 ? val : val * 1000;
  }
  const ms = Date.parse(val);
  return Number.isNaN(ms) ? null : ms;
}

function formatDurationSeconds(sec) {
  if (sec === null || sec === undefined || Number.isNaN(sec)) return "-";
  const total = Math.max(0, Math.floor(sec));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${m}m ${s}s`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function computeElapsedText(job) {
  if (!job) return "-";
  const status = normalizeStatus(job.status);
  if (!isJobActive(status) && typeof job.elapsed_seconds === "number") {
    return formatDurationSeconds(job.elapsed_seconds);
  }
  if (!isJobActive(status) && typeof job.duration_seconds === "number") {
    return formatDurationSeconds(job.duration_seconds);
  }
  const startMs = parseTimestampMs(job.started_at || job.created_at);
  const endMs = isJobActive(status)
    ? Date.now()
    : parseTimestampMs(job.finished_at || job.completed_at || job.ended_at);

  if (startMs !== null && endMs !== null) {
    return formatDurationSeconds((endMs - startMs) / 1000);
  }
  if (typeof job.elapsed_seconds === "number") {
    return formatDurationSeconds(job.elapsed_seconds);
  }
  return "-";
}

function normalizeLogLines(rawLogs) {
  if (!rawLogs) return [];
  if (Array.isArray(rawLogs)) {
    return rawLogs
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          return item.line ?? item.text ?? item.message ?? JSON.stringify(item);
        }
        return String(item ?? "");
      })
      .filter((line) => line !== undefined);
  }
  if (typeof rawLogs === "string") {
    return rawLogs.split(/\r?\n/);
  }
  return [];
}

function formatLogEvent(ev) {
  if (typeof ev === "string") return ev;
  if (ev && typeof ev === "object") {
    return String(ev.line ?? ev.text ?? ev.message ?? ev.data ?? JSON.stringify(ev));
  }
  return String(ev ?? "");
}

function classifyLogLineColor(line) {
  const s = String(line || "");
  if (/(?:\bERROR\b|\bFAIL(?:ED)?\b|Traceback|Job failed|exit_code=[1-9])/i.test(s)) {
    return "#f87171";
  }
  if (/(\[API Retry|\bWARN(?:ING)?\b|\bflagged\b)/i.test(s)) {
    return "#fbbf24";
  }
  if (/(\[Repair Surgery\].*fixed|This run cost:|\bPASS\b|Job completed|passed_first_try|status=COMPLETED|exit_code=0)/i.test(s)) {
    return "#34d399";
  }
  if (/(\[Progress\s+|\[Chunk\s+\d+\/\d+\]|\[Repair Surgery\]|This run:|^\s*\[\d+\/3\]|\[Repair Critical\])/i.test(s)) {
    return "#93c5fd";
  }
  return "";
}

function parseJobProgress(lines) {
  let done = 0;
  let total = 0;
  let unit = "";
  let stage = 0;
  let stageText = "";
  let chunkDone = 0;
  let chunkTotal = 0;
  let chunkChapter = 0;
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    const ln = String(lines[i] || "");
    if (!total && !chunkTotal) {
      const chunkMatch = ln.match(/\[Chunk\s+(\d+)\/(\d+)\]\s+Chapter\s+(\d+):/);
      if (chunkMatch) {
        chunkDone = Number(chunkMatch[1]);
        chunkTotal = Number(chunkMatch[2]);
        chunkChapter = Number(chunkMatch[3]);
      }
    }
    if (!total) {
      const progMatch = ln.match(/\[Progress\s+(\d+)\/(\d+)\]/);
      if (progMatch) {
        done = Number(progMatch[1]);
        total = Number(progMatch[2]);
        unit = "chapters";
      } else {
        const batchMatch = ln.match(/\[Batch\s+(\d+)\/(\d+)\]/);
        if (batchMatch) {
          done = Number(batchMatch[1]);
          total = Number(batchMatch[2]);
          unit = "batches";
        }
      }
    }
    if (!stage) {
      const stageMatch = ln.match(/^\s*\[(\d+)\/3\]\s+(.+)$/);
      if (stageMatch) {
        stage = Number(stageMatch[1]);
        stageText = stageMatch[2].trim();
      }
    }
    if (total && stage) break;
  }
  if (!total && !stage && !chunkTotal) return null;
  return { done, total, unit, stage, stageText, chunkDone, chunkTotal, chunkChapter };
}

export async function render(container, params = {}) {
  let aborted = false;
  let jobs = [];
  let selectedJobId = params?.jobId ? String(params.jobId) : "";
  let selectedJob = null;
  let statusFilter = "all";
  let logLines = [];
  let preloadedLines = null;
  let replayCheckIdx = 0;
  let checkingReplayPrefix = false;
  let logSearch = "";
  let autoScroll = true;
  let activeStream = null;
  let selectSeq = 0;
  let progressRenderTimer = null;
  let lastProgressHtml = "";
  let pollTimer = null;
  let tickTimer = null;
  let cancellingIds = new Set();
  let clearingHistory = false;

  function clearProgressTimer() {
    if (progressRenderTimer !== null) {
      clearTimeout(progressRenderTimer);
      progressRenderTimer = null;
    }
  }

  function scheduleProgressBarRender() {
    if (aborted || progressRenderTimer !== null) return;
    progressRenderTimer = setTimeout(() => {
      progressRenderTimer = null;
      if (!aborted) renderProgressBar();
    }, 120);
  }

  function closeActiveStream() {
    if (!activeStream) return;
    try {
      if (typeof activeStream.close === "function") {
        activeStream.close();
      } else if (typeof activeStream === "function") {
        activeStream();
      }
    } catch {
      // Ignore close errors on already-closed EventSource
    }
    activeStream = null;
  }

  function filteredJobs() {
    if (statusFilter === "all") return jobs;
    return jobs.filter((j) => {
      const s = normalizeStatus(j.status);
      if (statusFilter === "running") return isJobActive(s);
      return s === statusFilter;
    });
  }

  function getFilteredLogLines() {
    const query = logSearch.trim().toLowerCase();
    if (!query) return logLines;
    return logLines.filter((line) => line.toLowerCase().includes(query));
  }

  function renderJobListItems() {
    const list = filteredJobs();
    if (list.length === 0) {
      return `
        <div style="padding:1.25rem; text-align:center; color:var(--text-muted, #94a3b8); font-size:0.88rem;">
          No ${statusFilter === "all" ? "" : escapeHtml(statusFilter) + " "}jobs found.
        </div>
      `;
    }

    return list
      .map((job) => {
        const id = getJobId(job);
        const status = normalizeStatus(job.status);
        const badgeStyle = STATUS_BADGE_STYLE[status] || STATUS_BADGE_STYLE.cancelled;
        const active = isJobActive(status);
        const isSelected = id === selectedJobId;
        const jobType = job.type || job.job_type || "job";
        const slug = job.slug || (jobType === "smoke" ? "Provider Connection Test" : "All Books (Factory)");
        const elapsed = computeElapsedText(job);
        const isCancelling = cancellingIds.has(id);

        return `
          <div
            class="job-list-item"
            data-select-job="${escapeHtml(id)}"
            style="
              padding:0.75rem 0.85rem;
              border-radius:8px;
              cursor:pointer;
              border:1px solid ${
                isSelected ? "rgba(99,102,241,0.75)" : "var(--border-color, rgba(148,163,184,0.18))"
              };
              background:${isSelected ? "rgba(99,102,241,0.12)" : "transparent"};
              display:flex;
              flex-direction:column;
              gap:0.4rem;
            "
          >
            <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
              <strong style="font-size:0.9rem;">${escapeHtml(jobType)}</strong>
              <span class="badge" style="${badgeStyle}">${escapeHtml(status)}</span>
            </div>
            <div style="font-size:0.82rem; color:var(--text-muted, #cbd5e1); overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
              ${escapeHtml(slug)}
            </div>
            <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; margin-top:0.15rem;">
              <span
                data-job-elapsed="${escapeHtml(id)}"
                style="font-size:0.76rem; color:var(--text-muted, #94a3b8); font-family:monospace;"
              >
                ${escapeHtml(elapsed)}
              </span>
              ${
                active
                  ? `<button
                      class="btn btn-danger"
                      data-cancel-job="${escapeHtml(id)}"
                      style="padding:0.2rem 0.55rem; font-size:0.75rem;"
                      ${isCancelling ? "disabled" : ""}
                    >
                      ${isCancelling ? "Cancelling..." : "Cancel"}
                    </button>`
                  : `<span style="font-size:0.74rem; color:var(--text-muted, #64748b); font-family:monospace;">#${escapeHtml(
                      id.slice(0, 8)
                    )}</span>`
              }
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderCompletionBanner() {
    if (!selectedJob) return "";
    const status = normalizeStatus(selectedJob.status);
    if (isJobActive(status)) return "";

    const exitCode = selectedJob.exit_code ?? selectedJob.returncode;
    const isSuccess = status === "completed" && (exitCode === undefined || exitCode === null || Number(exitCode) === 0);
    const bg = isSuccess ? "rgba(16,185,129,0.12)" : "rgba(239,68,68,0.12)";
    const border = isSuccess ? "rgba(16,185,129,0.38)" : "rgba(239,68,68,0.38)";
    const text = isSuccess ? "#34d399" : "#f87171";

    const slugActionHtml =
      isSuccess && selectedJob.slug
        ? `
          <a class="btn btn-secondary btn-sm" href="#/audit/${encodeURIComponent(selectedJob.slug)}" style="padding:0.2rem 0.55rem; font-size:0.76rem;">Open Audit</a>
          <a class="btn btn-primary btn-sm" href="#/reader/${encodeURIComponent(selectedJob.slug)}" style="padding:0.2rem 0.55rem; font-size:0.76rem;">Read Book</a>
        `
        : "";

    return `
      <div style="
        padding:0.6rem 0.85rem;
        border-radius:6px;
        background:${bg};
        border:1px solid ${border};
        color:${text};
        font-size:0.86rem;
        display:flex;
        justify-content:space-between;
        align-items:center;
        flex-wrap:wrap;
        gap:0.5rem;
        margin-bottom:0.75rem;
      ">
        <div>
          <strong>Job ${escapeHtml(status.toUpperCase())}</strong>
          ${
            exitCode !== undefined && exitCode !== null
              ? ` · Exit Code: <code>${escapeHtml(String(exitCode))}</code>`
              : ""
          }
          ${selectedJob.error ? ` — ${escapeHtml(selectedJob.error)}` : ""}
        </div>
        <div style="display:flex; align-items:center; gap:0.5rem; flex-wrap:wrap;">
          ${slugActionHtml}
          <span style="font-family:monospace; font-size:0.8rem;">
            Duration: ${escapeHtml(computeElapsedText(selectedJob))}
          </span>
        </div>
      </div>
    `;
  }

  function renderTerminalLines() {
    const term = container.querySelector("#jobs-terminal-output");
    const countEl = container.querySelector("#jobs-log-count");
    if (!term) return;

    const visible = getFilteredLogLines();
    if (countEl) {
      countEl.textContent = logSearch.trim()
        ? `${visible.length} / ${logLines.length} lines`
        : `${logLines.length} lines`;
    }

    if (visible.length === 0) {
      term.innerHTML = `<div data-placeholder="1" style="color:#64748b;">${
        selectedJobId
          ? logLines.length === 0
            ? "Waiting for log output..."
            : "No log lines match your filter."
          : "Select a job from the left queue to view live logs."
      }</div>`;
      return;
    }

    const rendered = visible.length > MAX_LOG_LINES ? visible.slice(-MAX_LOG_LINES) : visible;
    term.innerHTML = rendered
      .map((line) => {
        const color = classifyLogLineColor(line);
        const colorStyle = color ? ` color:${color};` : "";
        return `<div style="white-space:pre-wrap; word-break:break-word;${colorStyle}">${escapeHtml(line) || "&nbsp;"}</div>`;
      })
      .join("");

    renderProgressBar();

    if (autoScroll) {
      term.scrollTop = term.scrollHeight;
    }
  }

  function renderProgressBar() {
    const wrap = container.querySelector("#jobs-progress-wrap");
    if (!wrap) return;
    if (!selectedJob || !isJobActive(normalizeStatus(selectedJob.status))) {
      if (lastProgressHtml !== "") {
        wrap.innerHTML = "";
        lastProgressHtml = "";
      }
      return;
    }
    const prog = parseJobProgress(logLines);
    if (!prog) {
      if (lastProgressHtml !== "") {
        wrap.innerHTML = "";
        lastProgressHtml = "";
      }
      return;
    }
    const hasCount = prog.total > 0;
    const hasChunks = prog.chunkTotal > 0;
    const pct = hasCount
      ? Math.min(100, Math.round((prog.done / prog.total) * 100))
      : hasChunks
      ? Math.min(100, Math.round((prog.chunkDone / prog.chunkTotal) * 100))
      : prog.stage
      ? Math.round((prog.stage / 3) * 100)
      : 0;
    let etaText = "";
    if (hasCount && prog.done > 0 && prog.done < prog.total) {
      const startMs = parseTimestampMs(selectedJob.started_at || selectedJob.created_at);
      if (startMs !== null) {
        const elapsedSec = Math.max(1, (Date.now() - startMs) / 1000);
        const etaSec = Math.round((elapsedSec / prog.done) * (prog.total - prog.done));
        etaText = ` · ~${formatDurationSeconds(etaSec)} left`;
      }
    }
    const chunkSuffix = hasChunks
      ? ` · Ch ${prog.chunkChapter} chunk ${prog.chunkDone}/${prog.chunkTotal}`
      : "";
    const leftTitle = (prog.stage ? `Stage ${prog.stage}/3 · ${prog.stageText}` : "Live Progress") + chunkSuffix;
    const labelText = hasCount
      ? `${prog.done} / ${prog.total} ${prog.unit} (${pct}%)${etaText}`
      : hasChunks
      ? `Ch ${prog.chunkChapter}: ${prog.chunkDone} / ${prog.chunkTotal} chunks (${pct}%)`
      : prog.stage
      ? `${pct}%`
      : "";
    const nextHtml = `
      <div style="margin-bottom:0.7rem; padding:0.55rem 0.75rem; border-radius:6px; background:rgba(99,102,241,0.08); border:1px solid rgba(99,102,241,0.28);">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; font-size:0.78rem; margin-bottom:0.35rem; color:var(--text-secondary, #cbd5e1);">
          <span>${escapeHtml(leftTitle)}</span>
          <span style="font-family:monospace;">${escapeHtml(labelText)}</span>
        </div>
        <div style="height:6px; border-radius:999px; background:rgba(148,163,184,0.2); overflow:hidden;">
          <div style="height:100%; width:${pct}%; background:var(--accent-blue, #5c9ce6); transition:width 0.25s ease;"></div>
        </div>
      </div>
    `;
    if (nextHtml !== lastProgressHtml) {
      wrap.innerHTML = nextHtml;
      lastProgressHtml = nextHtml;
    }
  }

  function appendLogLine(lineText) {
    // Guard against duplicate history lines if GET /api/jobs/{id} preloaded logs and SSE replays from 0
    if (checkingReplayPrefix && preloadedLines && replayCheckIdx < preloadedLines.length) {
      if (preloadedLines[replayCheckIdx] === lineText) {
        replayCheckIdx += 1;
        if (replayCheckIdx >= preloadedLines.length) {
          checkingReplayPrefix = false;
          preloadedLines = null;
        }
        return;
      }
      checkingReplayPrefix = false;
      preloadedLines = null;
    }

    logLines.push(lineText);
    if (logLines.length > MAX_LOG_LINES) {
      logLines.splice(0, logLines.length - MAX_LOG_LINES);
    }
    const term = container.querySelector("#jobs-terminal-output");
    const countEl = container.querySelector("#jobs-log-count");
    if (!term) return;

    const query = logSearch.trim().toLowerCase();
    if (countEl) {
      const visibleCount = query ? getFilteredLogLines().length : logLines.length;
      countEl.textContent = query ? `${visibleCount} / ${logLines.length} lines` : `${logLines.length} lines`;
    }

    if (!query || lineText.toLowerCase().includes(query)) {
      if (
        term.childElementCount === 1 &&
        (term.firstElementChild?.dataset?.placeholder === "1" ||
          term.firstElementChild?.textContent === "Waiting for log output...")
      ) {
        term.innerHTML = "";
      }
      const div = document.createElement("div");
      div.style.whiteSpace = "pre-wrap";
      div.style.wordBreak = "break-word";
      const color = classifyLogLineColor(lineText);
      if (color) div.style.color = color;
      div.textContent = lineText || "\u00a0";
      term.appendChild(div);
      while (term.childElementCount > MAX_LOG_LINES) {
        term.removeChild(term.firstElementChild);
      }
      if (autoScroll) {
        term.scrollTop = term.scrollHeight;
      }
    }
    scheduleProgressBarRender();
  }

  function renderConsoleHeaderAndBanner() {
    const headerWrap = container.querySelector("#jobs-console-header");
    const bannerWrap = container.querySelector("#jobs-completion-banner");
    if (headerWrap) {
      const status = selectedJob ? normalizeStatus(selectedJob.status) : "";
      const badgeStyle = STATUS_BADGE_STYLE[status] || STATUS_BADGE_STYLE.cancelled;
      headerWrap.innerHTML = selectedJob
        ? `
          <div>
            <div style="display:flex; align-items:center; gap:0.55rem; flex-wrap:wrap;">
              <h2 style="margin:0; font-size:1.05rem;">${escapeHtml(selectedJob.type || selectedJob.job_type || "Job Console")}</h2>
              <span class="badge" style="${badgeStyle}">${escapeHtml(status)}</span>
            </div>
            <div style="font-size:0.82rem; color:var(--text-muted, #94a3b8); margin-top:0.2rem;">
              Book: <strong>${escapeHtml(
                selectedJob.slug ||
                  ((selectedJob.type || selectedJob.job_type) === "smoke"
                    ? "Provider Connection Test"
                    : "All Books (Factory)")
              )}</strong>
              · ID: <code>${escapeHtml(selectedJobId)}</code>
            </div>
          </div>
          ${
            isJobActive(status)
              ? `<button class="btn btn-danger" id="btn-console-cancel" ${
                  cancellingIds.has(selectedJobId) ? "disabled" : ""
                }>${cancellingIds.has(selectedJobId) ? "Cancelling..." : "Cancel Job"}</button>`
              : ""
          }
        `
        : `<h2 style="margin:0; font-size:1.05rem;">Live Streaming Console</h2>`;

      headerWrap.querySelector("#btn-console-cancel")?.addEventListener("click", () => {
        cancelJob(selectedJobId);
      });
    }
    renderProgressBar();
    if (bannerWrap) {
      bannerWrap.innerHTML = renderCompletionBanner();
    }
  }

  function updateLeftListOnly() {
    const listWrap = container.querySelector("#jobs-list-items");
    if (!listWrap) return;
    listWrap.innerHTML = renderJobListItems();
    bindLeftListEvents();
  }

  async function refreshJobsList() {
    try {
      const res = await apiGet("/api/jobs");
      if (aborted) return;
      jobs = extractJobsList(res);
      if (selectedJobId) {
        const updated = jobs.find((j) => getJobId(j) === selectedJobId);
        if (updated) {
          selectedJob = { ...selectedJob, ...updated };
          renderConsoleHeaderAndBanner();
        }
      }
      updateLeftListOnly();
    } catch {
      // Quiet background poll failure
    }
  }

  async function cancelJob(jobId) {
    if (!jobId || cancellingIds.has(jobId)) return;
    cancellingIds.add(jobId);
    updateLeftListOnly();
    renderConsoleHeaderAndBanner();

    try {
      await apiPost(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {});
      if (aborted) return;
      showToast(`Cancelled job ${jobId.slice(0, 8)}`, "info");
      await refreshJobsList();
    } catch (err) {
      if (!aborted) {
        showToast(`Failed to cancel job: ${err?.message || err}`, "error");
      }
    } finally {
      cancellingIds.delete(jobId);
      if (!aborted) {
        updateLeftListOnly();
        renderConsoleHeaderAndBanner();
      }
    }
  }

  async function clearJobHistory() {
    if (clearingHistory) return;
    clearingHistory = true;
    const clearBtn = container.querySelector("#btn-jobs-clear-history");
    if (clearBtn) {
      clearBtn.disabled = true;
      clearBtn.textContent = "Clearing...";
    }
    try {
      const res = await apiPost("/api/jobs/clear", {});
      if (aborted) return;
      const listRes = await apiGet("/api/jobs");
      if (aborted) return;
      jobs = extractJobsList(listRes);
      const cleared = Number(res?.cleared || 0);
      showToast(
        cleared > 0 ? `Cleared ${cleared} finished job(s).` : "No finished jobs to clear.",
        cleared > 0 ? "success" : "info"
      );
      if (selectedJobId && !jobs.some((j) => getJobId(j) === selectedJobId)) {
        await selectJob(jobs.length > 0 ? getJobId(jobs[0]) : "");
      } else {
        updateLeftListOnly();
      }
    } catch (err) {
      if (!aborted) {
        showToast(`Failed to clear job history: ${err?.message || err}`, "error");
      }
    } finally {
      clearingHistory = false;
      const btn = container.querySelector("#btn-jobs-clear-history");
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Clear";
      }
    }
  }

  async function selectJob(jobId) {
    const mySeq = ++selectSeq;
    closeActiveStream();
    clearProgressTimer();
    lastProgressHtml = "";
    selectedJobId = jobId || "";
    logLines = [];
    preloadedLines = null;
    replayCheckIdx = 0;
    checkingReplayPrefix = false;

    selectedJob = jobs.find((j) => getJobId(j) === selectedJobId) || null;
    updateLeftListOnly();
    renderConsoleHeaderAndBanner();
    renderTerminalLines();

    if (!selectedJobId) return;
    const targetJobId = selectedJobId;

    let detail = selectedJob;
    try {
      const fetched = await apiGet(`/api/jobs/${encodeURIComponent(targetJobId)}`);
      if (aborted || mySeq !== selectSeq) return;
      if (fetched && typeof fetched === "object") {
        detail = fetched.job || fetched;
        selectedJob = detail;
        renderConsoleHeaderAndBanner();
      }
    } catch {
      if (aborted || mySeq !== selectSeq) return;
      // Fall back to list entry + SSE
    }

    if (aborted || mySeq !== selectSeq) return;

    const existingLogs = normalizeLogLines(detail?.logs || detail?.output);
    if (existingLogs.length > 0) {
      preloadedLines = existingLogs;
      logLines = existingLogs.length > MAX_LOG_LINES ? existingLogs.slice(-MAX_LOG_LINES) : [...existingLogs];
      replayCheckIdx = 0;
      checkingReplayPrefix = true;
      renderTerminalLines();
    }

    const active = !detail || isJobActive(detail.status) || existingLogs.length === 0;
    if (active && typeof streamJob === "function") {
      closeActiveStream();
      activeStream = streamJob(
        targetJobId,
        (logEvent) => {
          if (aborted || mySeq !== selectSeq) return;
          appendLogLine(formatLogEvent(logEvent));
        },
        (statusEvent) => {
          if (aborted || mySeq !== selectSeq) return;
          const nextStatus =
            typeof statusEvent === "string"
              ? statusEvent
              : statusEvent?.status || selectedJob?.status || "completed";
          const exitCode =
            typeof statusEvent === "object" && statusEvent !== null
              ? statusEvent.exit_code ?? statusEvent.returncode
              : undefined;
          const errorMsg =
            typeof statusEvent === "object" && statusEvent !== null ? statusEvent.error : undefined;

          selectedJob = {
            ...(selectedJob || { id: targetJobId }),
            status: nextStatus,
            ...(exitCode !== undefined ? { exit_code: exitCode } : {}),
            ...(errorMsg !== undefined ? { error: errorMsg } : {}),
          };

          const idx = jobs.findIndex((j) => getJobId(j) === targetJobId);
          if (idx >= 0) {
            jobs[idx] = { ...jobs[idx], ...selectedJob };
          }

          renderConsoleHeaderAndBanner();
          updateLeftListOnly();

          if (!isJobActive(nextStatus)) {
            closeActiveStream();
            refreshJobsList();
          }
        }
      );
    }
  }

  function bindLeftListEvents() {
    container.querySelectorAll("[data-select-job]").forEach((el) => {
      el.addEventListener("click", () => {
        const id = el.getAttribute("data-select-job");
        if (id && id !== selectedJobId) {
          selectJob(id);
        }
      });
    });

    container.querySelectorAll("[data-cancel-job]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const id = btn.getAttribute("data-cancel-job");
        if (id) cancelJob(id);
      });
    });
  }

  function renderScaffold() {
    container.innerHTML = `
      <div class="jobs-view" style="display:grid; grid-template-columns: minmax(280px, 360px) 1fr; gap:1rem; align-items:start;">
        <!-- Left Column: Job Queue & History -->
        <div class="card" style="display:flex; flex-direction:column; gap:0.75rem;">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
            <h1 style="margin:0; font-size:1.15rem;">Job Queue & History</h1>
            <div style="display:flex; gap:0.35rem; align-items:center;">
              <button
                class="btn btn-secondary"
                id="btn-jobs-clear-history"
                style="padding:0.3rem 0.65rem; font-size:0.8rem;"
                title="Clear completed, failed, and cancelled jobs (keeps running jobs)"
              >
                Clear
              </button>
              <button class="btn btn-secondary" id="btn-jobs-refresh" style="padding:0.3rem 0.65rem; font-size:0.8rem;">
                Refresh
              </button>
            </div>
          </div>

          <div class="tabs" style="display:flex; gap:0.35rem; flex-wrap:wrap;">
            ${[
              ["all", "All"],
              ["running", "Running"],
              ["completed", "Completed"],
              ["failed", "Failed"],
            ]
              .map(
                ([val, label]) => `
                  <button
                    class="btn ${statusFilter === val ? "btn-primary" : "btn-secondary"}"
                    data-job-filter="${val}"
                    style="padding:0.25rem 0.6rem; font-size:0.78rem;"
                  >
                    ${label}
                  </button>
                `
              )
              .join("")}
          </div>

          <div id="jobs-list-items" style="display:flex; flex-direction:column; gap:0.5rem; max-height:70vh; overflow-y:auto;">
            ${renderJobListItems()}
          </div>
        </div>

        <!-- Right Column: Live Streaming Console -->
        <div class="card" style="display:flex; flex-direction:column; min-width:0;">
          <div
            id="jobs-console-header"
            style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem; margin-bottom:0.75rem;"
          >
            <h2 style="margin:0; font-size:1.05rem;">Live Streaming Console</h2>
          </div>

          <div id="jobs-progress-wrap"></div>

          <div id="jobs-completion-banner"></div>

          <!-- Console Toolbar -->
          <div style="display:flex; align-items:center; flex-wrap:wrap; gap:0.6rem; margin-bottom:0.65rem;">
            <input
              id="jobs-log-search"
              class="input"
              type="text"
              value="${escapeHtml(logSearch)}"
              placeholder="Search / filter logs..."
              style="flex:1; min-width:180px;"
            />
            <span id="jobs-log-count" style="font-size:0.78rem; color:var(--text-muted, #94a3b8); font-family:monospace;">
              0 lines
            </span>
            <label style="display:flex; align-items:center; gap:0.35rem; font-size:0.82rem; cursor:pointer;">
              <input id="jobs-autoscroll" type="checkbox" ${autoScroll ? "checked" : ""} />
              <span>Auto-scroll</span>
            </label>
            <button class="btn btn-secondary" id="btn-clear-log" style="padding:0.3rem 0.65rem; font-size:0.8rem;">
              Clear Log
            </button>
            <button class="btn btn-secondary" id="btn-copy-log" style="padding:0.3rem 0.65rem; font-size:0.8rem;">
              Copy Log
            </button>
          </div>

          <!-- Dark Monospace Terminal -->
          <div
            id="jobs-terminal-output"
            class="terminal"
            style="
              background:#0b1020;
              color:#e2e8f0;
              font-family:ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
              font-size:0.82rem;
              line-height:1.45;
              padding:0.85rem;
              border-radius:8px;
              height:62vh;
              min-height:360px;
              overflow-y:auto;
              border:1px solid rgba(148,163,184,0.2);
            "
          ></div>
        </div>
      </div>
    `;

    container.querySelector("#btn-jobs-clear-history")?.addEventListener("click", clearJobHistory);
    container.querySelector("#btn-jobs-refresh")?.addEventListener("click", refreshJobsList);

    container.querySelectorAll("[data-job-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        statusFilter = btn.getAttribute("data-job-filter") || "all";
        container.querySelectorAll("[data-job-filter]").forEach((b) => {
          const active = b.getAttribute("data-job-filter") === statusFilter;
          b.className = `btn ${active ? "btn-primary" : "btn-secondary"}`;
        });
        updateLeftListOnly();
      });
    });

    container.querySelector("#jobs-log-search")?.addEventListener("input", (e) => {
      logSearch = e.target.value;
      renderTerminalLines();
    });

    container.querySelector("#jobs-autoscroll")?.addEventListener("change", (e) => {
      autoScroll = e.target.checked;
      if (autoScroll) {
        const term = container.querySelector("#jobs-terminal-output");
        if (term) term.scrollTop = term.scrollHeight;
      }
    });

    container.querySelector("#btn-clear-log")?.addEventListener("click", () => {
      logLines = [];
      preloadedLines = null;
      checkingReplayPrefix = false;
      renderTerminalLines();
    });

    container.querySelector("#btn-copy-log")?.addEventListener("click", async () => {
      const text = getFilteredLogLines().join("\n");
      if (!text) {
        showToast("No log lines to copy.", "info");
        return;
      }
      try {
        await navigator.clipboard.writeText(text);
        showToast("Copied log output to clipboard.", "success");
      } catch {
        showToast("Clipboard permission denied.", "error");
      }
    });

    bindLeftListEvents();
  }

  container.innerHTML = `<div class="card">Loading jobs console...</div>`;

  try {
    const res = await apiGet("/api/jobs");
    if (aborted) return null;
    jobs = extractJobsList(res);

    if (!selectedJobId && jobs.length > 0) {
      const firstRunning = jobs.find((j) => isJobActive(j.status));
      selectedJobId = getJobId(firstRunning || jobs[0]);
    }

    renderScaffold();

    if (selectedJobId) {
      await selectJob(selectedJobId);
    } else {
      renderTerminalLines();
    }

    // Periodic list refresh and 1s live elapsed-time ticker
    pollTimer = setInterval(refreshJobsList, 4000);
    tickTimer = setInterval(() => {
      if (aborted) return;
      for (const job of jobs) {
        if (!isJobActive(job.status)) continue;
        const id = getJobId(job);
        const el = container.querySelector(`[data-job-elapsed="${CSS.escape(id)}"]`);
        if (el) {
          el.textContent = computeElapsedText(job);
        }
      }
    }, 1000);
  } catch (err) {
    if (!aborted) {
      container.innerHTML = `
        <div class="card">
          <h2>Jobs Console</h2>
          <p style="color:#f87171;">Failed to load jobs: ${escapeHtml(err?.message || err)}</p>
        </div>
      `;
    }
  }

  return () => {
    aborted = true;
    closeActiveStream();
    clearProgressTimer();
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (tickTimer) {
      clearInterval(tickTimer);
      tickTimer = null;
    }
  };
}
