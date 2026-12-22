/**
 * LoreLock Studio — Unified Translate View (Pipeline & Estimator, QA Audit, Jobs & Logs)
 */

import { escapeHtml } from "../api.js";
import { store } from "../state.js";

const TABS = [
  { id: "pipeline", label: "Pipeline & Estimator" },
  { id: "audit", label: "QA Audit" },
  { id: "jobs", label: "Jobs & Logs" },
];

function normalizeTab(rawTab) {
  const t = String(rawTab || "").trim().toLowerCase();
  if (t === "audit" || t === "qa") return "audit";
  if (t === "jobs" || t === "logs") return "jobs";
  return "pipeline";
}

export async function render(container, params = {}) {
  let activeTab = normalizeTab(params?.tab || params?.query?.get("tab"));
  let disposed = false;
  let activeSubCleanup = null;
  let mountGen = 0;

  function cleanupSubView() {
    if (typeof activeSubCleanup === "function") {
      try {
        activeSubCleanup();
      } catch (err) {
        console.error("Translate subview cleanup error:", err);
      }
      activeSubCleanup = null;
    }
  }

  function renderShell() {
    if (disposed) return;
    container.innerHTML = `
      <div class="translate-shell" style="display:flex; flex-direction:column; gap:1rem;">
        <div class="card" style="padding:0.75rem 1rem; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:0.75rem;">
          <div style="display:flex; gap:0.5rem; flex-wrap:wrap;" role="tablist" aria-label="Translation studio sections">
            ${TABS.map(
              (tab) => `
              <button
                type="button"
                role="tab"
                aria-selected="${activeTab === tab.id ? "true" : "false"}"
                class="btn btn-sm ${activeTab === tab.id ? "btn-primary" : "btn-secondary"}"
                data-tr-tab="${tab.id}"
              >${escapeHtml(tab.label)}</button>
            `
            ).join("")}
          </div>
          <span class="text-muted" style="font-size:0.8rem;">
            Translate, QA Audit &amp; Live Logs
          </span>
        </div>
        <div id="tr-subview-host"></div>
      </div>
    `;

    container.querySelectorAll("[data-tr-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = normalizeTab(btn.getAttribute("data-tr-tab"));
        if (next !== activeTab) {
          activeTab = next;
          const activeSlug = store.getSelectedSlug?.() || params?.slug || "";
          const slugSuffix = activeSlug ? `/${encodeURIComponent(activeSlug)}` : "";
          const nextHash =
            next === "audit"
              ? `#/audit${slugSuffix}`
              : next === "jobs"
              ? "#/jobs"
              : `#/pipeline${slugSuffix}`;
          try {
            window.history.replaceState(null, "", nextHash);
          } catch {
            // ignore
          }
          mountCurrentTab();
        }
      });
    });
  }

  async function mountCurrentTab() {
    const gen = ++mountGen;
    cleanupSubView();
    renderShell();
    const host = container.querySelector("#tr-subview-host");
    if (!host || disposed || gen !== mountGen) return;

    const subParams = {
      ...params,
      slug: store.getSelectedSlug?.() || params?.slug || "",
      jobId: params?.jobId || params?.query?.get("jobId") || undefined,
    };

    host.innerHTML = `<div class="card">Loading ${escapeHtml(activeTab)}...</div>`;
    try {
      let mod;
      if (activeTab === "audit") {
        mod = await import("./audit.js");
      } else if (activeTab === "jobs") {
        mod = await import("./jobs.js");
      } else {
        mod = await import("./pipeline.js");
      }
      if (disposed || gen !== mountGen) return;
      const cleanup = await mod.render(host, subParams);
      if (disposed || gen !== mountGen) {
        if (typeof cleanup === "function") {
          try {
            cleanup();
          } catch (err) {
            console.error("Stale translate subview cleanup error:", err);
          }
        }
        return;
      }
      activeSubCleanup = typeof cleanup === "function" ? cleanup : null;
    } catch (err) {
      if (!disposed && gen === mountGen) {
        host.innerHTML = `<div class="card"><p style="color:var(--accent-err, var(--status-fail));">Failed to load ${escapeHtml(activeTab)}: ${escapeHtml(err?.message || err)}</p></div>`;
      }
    }
  }

  await mountCurrentTab();

  return () => {
    disposed = true;
    mountGen += 1;
    cleanupSubView();
  };
}
