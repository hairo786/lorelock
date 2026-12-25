/**
 * LoreLock Studio — Unified Library View (My Books, BYO Import Raw, Spend & Search)
 */

import {
  apiGet,
  apiPost,
  apiUpload,
  escapeHtml,
  formatNumber,
  showToast,
} from "../api.js";
import { store } from "../state.js";

const TABS = [
  { id: "books", label: "My Books" },
  { id: "import", label: "Import Raw" },
  { id: "analytics", label: "Spend & Search" },
];

const SUPPORTED_EXTENSIONS = ".txt,.epub,.md,.zip,.docx,.html,.htm,.mhtml,.pdf,.cbz";

function isCbzFile(file) {
  return Boolean(file?.name && String(file.name).toLowerCase().endsWith(".cbz"));
}

function normalizeTab(rawTab) {
  const t = String(rawTab || "").trim().toLowerCase();
  if (t === "import" || t === "acquire") return "import";
  if (t === "analytics" || t === "spend" || t === "search") return "analytics";
  return "books";
}

function deriveSlug(rawTitle, filename) {
  const base = (rawTitle || filename || "novel")
    .replace(/\.[a-z0-9]{1,8}$/i, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 48);
  return base && /^[a-z0-9]/.test(base) ? base : "byo_novel";
}

export async function render(container, params = {}) {
  let activeTab = normalizeTab(params?.tab || params?.query?.get("tab"));
  let disposed = false;
  let activeSubCleanup = null;
  let mountGen = 0;
  let useInitialDeepLink = true;

  let selectedFile = null;
  let previewData = null;
  let importing = false;
  let previewing = false;
  let lastImported = null;

  const formState = {
    slug: "",
    en_title: "",
    zh_title: "",
    author: "",
    genre: "",
    source_lang: "auto",
    paste_text: "",
  };

  function cleanupSubView() {
    if (typeof activeSubCleanup === "function") {
      try {
        activeSubCleanup();
      } catch (err) {
        console.error("Library subview cleanup error:", err);
      }
      activeSubCleanup = null;
    }
  }

  function renderShell() {
    if (disposed) return;
    container.innerHTML = `
      <div class="library-shell" style="display:flex; flex-direction:column; gap:1rem;">
        <div class="card" style="padding:0.75rem 1rem; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:0.75rem;">
          <div style="display:flex; gap:0.5rem; flex-wrap:wrap;" role="tablist" aria-label="Library sections">
            ${TABS.map(
              (tab) => `
              <button
                type="button"
                role="tab"
                aria-selected="${activeTab === tab.id ? "true" : "false"}"
                class="btn btn-sm ${activeTab === tab.id ? "btn-primary" : "btn-secondary"}"
                data-lib-tab="${tab.id}"
              >${escapeHtml(tab.label)}</button>
            `
            ).join("")}
          </div>
        </div>
        <div id="lib-subview-host"></div>
      </div>
    `;

    container.querySelectorAll("[data-lib-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = normalizeTab(btn.getAttribute("data-lib-tab"));
        if (next !== activeTab) {
          activeTab = next;
          useInitialDeepLink = false;
          const nextHash =
            next === "import"
              ? "#/library?tab=import"
              : next === "analytics"
              ? "#/library?tab=analytics"
              : "#/library";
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

  function renderImportTab(host) {
    const cbzSelected = isCbzFile(selectedFile);
    const previewHtml = previewData
      ? `
        <div class="card" style="margin-top:0.85rem; background:var(--bg-input, #0f1117);">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
            <strong>Detected Source Preview</strong>
            <span class="badge badge-pass">${escapeHtml(String(previewData.source_lang || previewData.detected_lang || formState.source_lang).toUpperCase())}</span>
          </div>
          <div style="display:flex; gap:1.25rem; flex-wrap:wrap; margin-top:0.5rem; font-size:0.85rem;">
            <span>Chapters: <strong>${escapeHtml(formatNumber(previewData.chapter_count ?? previewData.chapters_count ?? 0))}</strong></span>
            <span>Characters: <strong>${escapeHtml(formatNumber(previewData.char_count ?? previewData.total_chars ?? 0))}</strong></span>
            ${previewData.format ? `<span>Format: <strong>${escapeHtml(previewData.format)}</strong></span>` : ""}
          </div>
        </div>
      `
      : "";

    const successHtml = lastImported
      ? `
        <div class="card" style="border-color:rgba(16,185,129,0.45); background:rgba(16,185,129,0.08);">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem;">
            <div>
              <strong style="color:var(--accent-ok, var(--status-pass));">${
                lastImported.is_ocr
                  ? `OCR Imported "${escapeHtml(lastImported.slug)}"`
                  : `Imported "${escapeHtml(lastImported.slug)}"`
              }</strong>
              <div class="text-muted" style="font-size:0.82rem; margin-top:0.2rem;">
                ${
                  lastImported.is_ocr
                    ? `Vision OCR extracted ${escapeHtml(formatNumber(lastImported.page_count || 0))} page(s) (${escapeHtml(formatNumber(lastImported.total_chars || 0))} chars) — ready for Story Bible extraction &amp; translation.`
                    : "Staged in your private library and ready for Story Bible extraction &amp; translation."
                }
              </div>
            </div>
            <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">
              <a class="btn btn-primary btn-sm" href="#/pipeline/${encodeURIComponent(lastImported.slug)}">Translate</a>
              <a class="btn btn-secondary btn-sm" href="#/bible/${encodeURIComponent(lastImported.slug)}">Story Bible</a>
            </div>
          </div>
        </div>
      `
      : "";

    host.innerHTML = `
      <div style="display:flex; flex-direction:column; gap:1rem;">
        <div class="view-header">
          <div>
            <h1 class="view-title">Import Raw Novel (BYO)</h1>
            <p class="view-subtitle">Upload your own .txt, .epub, .pdf, .docx, .md, .html, .zip, or .cbz (Vision OCR) files, or paste chapters directly.</p>
          </div>
        </div>

        ${successHtml}

        <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(340px, 1fr)); gap:1rem;">
          <section class="card">
            <h2 class="card-title" style="margin-top:0;">1. Upload File</h2>
            <p class="text-muted" style="font-size:0.84rem; margin-top:0.25rem;">
              Supports UTF-8, GB18030, Shift-JIS, EUC-KR, EPUB, DOCX, PDF, ZIP, and CBZ (Vision OCR) archives.
            </p>
            <div class="dropzone" id="byo-dropzone" tabindex="0" role="button" aria-label="Drop raw novel file">
              <div class="dropzone-icon" aria-hidden="true">&#8682;</div>
              <div id="byo-dropzone-label">
                ${
                  selectedFile
                    ? `<strong>${escapeHtml(selectedFile.name)}</strong> (${escapeHtml(formatNumber(selectedFile.size))} bytes)`
                    : "<strong>Drop a raw novel file here</strong> or click to browse"
                }
              </div>
              <input type="file" id="byo-file-input" accept="${SUPPORTED_EXTENSIONS}" class="hidden" />
            </div>
            ${
              cbzSelected
                ? `
                  <div class="text-secondary" style="margin-top:0.65rem; font-size:0.82rem; padding:0.55rem 0.7rem; border-radius:var(--radius-sm); background:var(--bg-input, #0f1117); border:1px solid var(--border-subtle);">
                    <strong>Vision OCR Archive (.cbz):</strong> Pages will be extracted via <code>/api/ocr/import</code> with Vision OCR. Chapter preview is skipped for image archives.
                  </div>
                `
                : ""
            }
            <div style="display:flex; gap:0.5rem; margin-top:0.75rem; flex-wrap:wrap;">
              <button type="button" class="btn btn-secondary btn-sm" id="byo-preview-btn" ${!selectedFile || previewing || cbzSelected ? "disabled" : ""}>
                ${previewing ? "Previewing..." : "Preview Chapters"}
              </button>
              <button type="button" class="btn btn-primary btn-sm" id="byo-import-file-btn" ${!selectedFile || importing ? "disabled" : ""}>
                ${
                  importing
                    ? cbzSelected
                      ? "Running Vision OCR..."
                      : "Importing..."
                    : cbzSelected
                    ? "OCR & Import CBZ"
                    : "Import File"
                }
              </button>
            </div>
            ${previewHtml}
          </section>

          <section class="card">
            <h2 class="card-title" style="margin-top:0;">2. Metadata &amp; Paste Text</h2>
            <div class="form-grid" style="margin-top:0.6rem;">
              <div>
                <label for="byo-slug">Book Slug (optional)</label>
                <input id="byo-slug" class="input" type="text" value="${escapeHtml(formState.slug)}" placeholder="auto_from_title" />
              </div>
              <div>
                <label for="byo-lang">Source Language</label>
                <select id="byo-lang" class="select">
                  <option value="auto" ${formState.source_lang === "auto" ? "selected" : ""}>Auto-detect</option>
                  <option value="zh" ${formState.source_lang === "zh" ? "selected" : ""}>Chinese (zh)</option>
                  <option value="ja" ${formState.source_lang === "ja" ? "selected" : ""}>Japanese (ja)</option>
                  <option value="ko" ${formState.source_lang === "ko" ? "selected" : ""}>Korean (ko)</option>
                  <option value="en" ${formState.source_lang === "en" ? "selected" : ""}>English Polish (en)</option>
                </select>
              </div>
              <div>
                <label for="byo-en-title">Title (English)</label>
                <input id="byo-en-title" class="input" type="text" value="${escapeHtml(formState.en_title)}" placeholder="e.g. My Novel" />
              </div>
              <div>
                <label for="byo-zh-title">Original Title (optional)</label>
                <input id="byo-zh-title" class="input" type="text" value="${escapeHtml(formState.zh_title)}" placeholder="e.g. 原书名" />
              </div>
              <div>
                <label for="byo-author">Author (optional)</label>
                <input id="byo-author" class="input" type="text" value="${escapeHtml(formState.author)}" placeholder="Unknown" />
              </div>
              <div>
                <label for="byo-genre">Genre (optional)</label>
                <input id="byo-genre" class="input" type="text" value="${escapeHtml(formState.genre)}" placeholder="e.g. Xianxia" />
              </div>
            </div>
            <div style="margin-top:0.75rem;">
              <label for="byo-paste-text">Or Paste Raw Text Directly</label>
              <textarea id="byo-paste-text" class="textarea" rows="5" placeholder="Paste raw chapters here...">${escapeHtml(formState.paste_text)}</textarea>
            </div>
            <div style="display:flex; gap:0.5rem; margin-top:0.75rem;">
              <button type="button" class="btn btn-primary btn-sm" id="byo-import-paste-btn" ${importing ? "disabled" : ""}>
                ${importing ? "Importing..." : "Import Pasted Text"}
              </button>
            </div>
          </section>
        </div>
      </div>
    `;

    const fileInput = host.querySelector("#byo-file-input");
    const dropzone = host.querySelector("#byo-dropzone");

    const bindInput = (sel, key) => {
      host.querySelector(sel)?.addEventListener("input", (e) => {
        formState[key] = e.target.value;
      });
    };
    bindInput("#byo-slug", "slug");
    bindInput("#byo-en-title", "en_title");
    bindInput("#byo-zh-title", "zh_title");
    bindInput("#byo-author", "author");
    bindInput("#byo-genre", "genre");
    bindInput("#byo-paste-text", "paste_text");
    host.querySelector("#byo-lang")?.addEventListener("change", (e) => {
      formState.source_lang = e.target.value || "auto";
    });

    const selectFile = (file) => {
      if (!file) return;
      selectedFile = file;
      previewData = null;
      if (!formState.slug) {
        formState.slug = deriveSlug(formState.en_title, file.name);
      }
      renderImportTab(host);
    };

    dropzone?.addEventListener("click", () => fileInput?.click());
    dropzone?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        fileInput?.click();
      }
    });
    dropzone?.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.classList.add("drag-over");
    });
    dropzone?.addEventListener("dragleave", () => {
      dropzone.classList.remove("drag-over");
    });
    dropzone?.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.classList.remove("drag-over");
      const file = e.dataTransfer?.files?.[0];
      if (file) selectFile(file);
    });
    fileInput?.addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (file) selectFile(file);
    });

    host.querySelector("#byo-preview-btn")?.addEventListener("click", async () => {
      if (!selectedFile || previewing) return;
      if (isCbzFile(selectedFile)) {
        showToast("Chapter preview is unavailable for .cbz image archives — use OCR & Import CBZ directly.", "info");
        return;
      }
      previewing = true;
      renderImportTab(host);
      try {
        const qs = new URLSearchParams({ source_lang: formState.source_lang || "auto" });
        previewData = await apiUpload(`/api/acquire/preview?${qs.toString()}`, selectedFile);
        showToast("Preview ready.", "success");
      } catch (err) {
        showToast(err?.message || "Preview failed.", "error");
      } finally {
        previewing = false;
        if (!disposed && activeTab === "import" && host.isConnected) renderImportTab(host);
      }
    });

    host.querySelector("#byo-import-file-btn")?.addEventListener("click", async () => {
      if (!selectedFile || importing) return;
      const cbzUpload = isCbzFile(selectedFile);
      importing = true;
      renderImportTab(host);
      try {
        let res;
        if (cbzUpload) {
          showToast("Running Vision OCR on CBZ pages… this may take a moment.", "info");
          const ocrQs = new URLSearchParams({
            source_lang: formState.source_lang || "auto",
            mode: "novel_page",
          });
          if (formState.slug.trim()) ocrQs.set("slug", formState.slug.trim());
          res = await apiUpload(`/api/ocr/import?${ocrQs.toString()}`, selectedFile);
        } else {
          const qs = new URLSearchParams({
            source_lang: formState.source_lang || "auto",
            register_catalog: "1",
          });
          if (formState.slug.trim()) qs.set("slug", formState.slug.trim());
          if (formState.en_title.trim()) qs.set("en_title", formState.en_title.trim());
          if (formState.zh_title.trim()) qs.set("zh_title", formState.zh_title.trim());
          if (formState.author.trim()) qs.set("author", formState.author.trim());
          if (formState.genre.trim()) qs.set("genre", formState.genre.trim());

          res = await apiUpload(`/api/acquire/import?${qs.toString()}`, selectedFile);
        }
        const slug = String(res?.slug || formState.slug || deriveSlug(formState.en_title, selectedFile.name));
        lastImported = { slug, is_ocr: cbzUpload, ...res };
        store.setSelectedSlug?.(slug);
        await store.refreshDashboard?.().catch(() => {});
        if (cbzUpload) {
          const pageCount = Number(res?.page_count || 0);
          const charCount = Number(res?.total_chars || 0);
          showToast(
            `OCR imported "${slug}" (${formatNumber(pageCount)} page${pageCount === 1 ? "" : "s"}, ${formatNumber(charCount)} chars).`,
            "success"
          );
        } else {
          showToast(`Imported "${slug}" into your private library.`, "success");
        }
      } catch (err) {
        showToast(err?.message || (cbzUpload ? "Vision OCR import failed." : "Import failed."), "error");
      } finally {
        importing = false;
        if (!disposed && activeTab === "import" && host.isConnected) renderImportTab(host);
      }
    });

    host.querySelector("#byo-import-paste-btn")?.addEventListener("click", async () => {
      const text = formState.paste_text.trim();
      if (!text) {
        showToast("Paste some raw novel text first.", "error");
        return;
      }
      if (importing) return;
      importing = true;
      renderImportTab(host);
      try {
        const slug = formState.slug.trim() || deriveSlug(formState.en_title || formState.zh_title, "pasted_novel");
        const res = await apiPost("/api/acquire/import", {
          mode: "paste",
          slug,
          text,
          en_title: formState.en_title.trim() || slug,
          zh_title: formState.zh_title.trim(),
          author: formState.author.trim() || "Unknown",
          genre: formState.genre.trim(),
          source_lang: formState.source_lang || "auto",
          register_catalog: true,
        });
        const finalSlug = String(res?.slug || slug);
        lastImported = { slug: finalSlug, ...res };
        store.setSelectedSlug?.(finalSlug);
        await store.refreshDashboard?.().catch(() => {});
        showToast(`Imported "${finalSlug}" into your private library.`, "success");
      } catch (err) {
        showToast(err?.message || "Paste import failed.", "error");
      } finally {
        importing = false;
        if (!disposed && activeTab === "import" && host.isConnected) renderImportTab(host);
      }
    });
  }

  async function mountCurrentTab() {
    const gen = ++mountGen;
    cleanupSubView();
    renderShell();
    const host = container.querySelector("#lib-subview-host");
    if (!host || disposed || gen !== mountGen) return;

    if (activeTab === "import") {
      renderImportTab(host);
      return;
    }

    let subParams = params;
    if (activeTab === "analytics") {
      const subQuery = useInitialDeepLink && params?.query
        ? new URLSearchParams(params.query.toString())
        : new URLSearchParams();
      const explicitSub = useInitialDeepLink
        ? String(params?.sub || subQuery.get("sub") || "").trim().toLowerCase()
        : "";
      const currentQueryTab = String(subQuery.get("tab") || "").trim().toLowerCase();
      if (explicitSub) {
        subQuery.set("tab", explicitSub);
      } else if (
        useInitialDeepLink &&
        !["economics", "characters", "search"].includes(currentQueryTab) &&
        (params?.q || subQuery.get("q"))
      ) {
        subQuery.set("tab", "search");
      }
      if (useInitialDeepLink && params?.q && !subQuery.get("q")) {
        subQuery.set("q", String(params.q));
      }
      subParams = { ...params, query: subQuery };
    }

    host.innerHTML = `<div class="card">Loading ${activeTab === "analytics" ? "Spend & Search" : "My Books"}...</div>`;
    try {
      const mod =
        activeTab === "analytics"
          ? await import("./analytics.js")
          : await import("./dashboard.js");
      if (disposed || gen !== mountGen) return;
      const cleanup = await mod.render(host, subParams);
      if (disposed || gen !== mountGen) {
        if (typeof cleanup === "function") {
          try {
            cleanup();
          } catch (err) {
            console.error("Stale library subview cleanup error:", err);
          }
        }
        return;
      }
      activeSubCleanup = typeof cleanup === "function" ? cleanup : null;
    } catch (err) {
      if (!disposed && gen === mountGen) {
        host.innerHTML = `<div class="card"><p style="color:var(--accent-err, var(--status-fail));">Failed to load section: ${escapeHtml(err?.message || err)}</p></div>`;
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
