/**
 * LoreLock Studio — Simple Mode (Beginner-friendly 3-step GUI)
 *
 * Routes:
 *   #/simple                             -> Home (Add Book + My Books grid)
 *   #/simple/book/<slug>                 -> Book workspace (defaults to read or translate)
 *   #/simple/book/<slug>/translate       -> AI setup, live cost, translate progress & downloads
 *   #/simple/book/<slug>/read            -> Clean distraction-free reader + side-by-side + inline edit
 *   #/simple/book/<slug>/glossary        -> Character & term names + Rename Across Chapters
 */

import {
  apiDelete,
  apiGet,
  apiPost,
  apiPut,
  apiUpload,
  closeModal,
  escapeHtml,
  formatNumber,
  formatUsd,
  showModal,
  showToast,
  streamJob,
} from "../api.js";
import { store } from "../state.js";
import {
  getOfflineBook,
  getOfflineChapter,
  isBookOffline,
  removeOfflineBook,
  saveBookOffline,
} from "../offline_store.js";
import {
  BOLD_RE,
  ITALIC_RE,
  INLINE_TL_RE,
  SCENE_BREAK_RE,
  SYSTEM_LINE_RE,
  TL_TOKEN_PREFIX,
  TL_TOKEN_SUFFIX,
  TL_TOKEN_RE,
  decorateGlossaryTermsHtml,
  openLoreTermCardModal,
  prepareChapterFootnotes,
  renderFootnotesSection,
} from "./reader/format.js";
import { openBilingualEpubModal } from "./reader.js";

export { openBilingualEpubModal };

const SUPPORTED_EXTENSIONS = ".txt,.epub,.md,.zip,.docx,.html,.htm,.mhtml,.pdf,.cbz";
const FONT_SIZE_KEY = "lorelock.simple.readerFontSize";

function isCbzFile(file) {
  return Boolean(file?.name && String(file.name).toLowerCase().endsWith(".cbz"));
}

const SIMPLE_PROVIDERS = [
  {
    id: "gemini",
    name: "Google Gemini",
    hint: "Fast, reliable, and great value for full novels.",
    models: [
      { id: "gemini-3.8-flash", label: "Gemini 3.8 Flash — Fast & Balanced" },
      { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen — Frontier Fast" },
      { id: "gemini-4-neon", label: "Gemini 4 Neon — Frontier Flagship" },
    ],
  },
  {
    id: "anthropic",
    name: "Anthropic Claude",
    hint: "Rich natural English prose with Haiku, Sonnet, or Opus.",
    models: [
      { id: "claude-haiku-5-5", label: "Claude Haiku 5.5 — Fast & Affordable" },
      { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5 — Best Quality" },
      { id: "claude-sonnet-5-6", label: "Claude Sonnet 5.6 — Late-2026 Frontier" },
      { id: "claude-opus-5-5", label: "Claude Opus 5.5 — Flagship" },
    ],
  },
  {
    id: "deepseek",
    name: "DeepSeek",
    hint: "Lowest-cost option for Chinese/CJK translation.",
    models: [
      { id: "deepseek-flash", label: "DeepSeek Flash — Lowest Cost" },
      { id: "deepseek-v4-pro", label: "DeepSeek V4 Pro — Frontier Literary" },
    ],
  },
  {
    id: "openai",
    name: "OpenAI — GPT-5 / GPT-6 / GPT-4o",
    hint: "High-fluency prose with GPT-5, GPT-6 frontier series, or GPT-4o.",
    models: [
      { id: "gpt-5-mini", label: "GPT-5 Mini — Fast & Balanced" },
      { id: "gpt-5", label: "GPT-5 — Flagship Literary" },
      { id: "gpt-5-nano", label: "GPT-5 Nano — Ultra-Low Cost" },
      { id: "gpt-6-luna", label: "GPT-6 Luna — Frontier Fast" },
      { id: "gpt-6.1-terra", label: "GPT-6.1 Terra — Frontier Literary" },
      { id: "gpt-6.2-sol", label: "GPT-6.2 Sol — Frontier Flagship" },
      { id: "gpt-4o", label: "GPT-4o — Classic Flagship" },
      { id: "gpt-4o-mini", label: "GPT-4o Mini — Budget" },
    ],
  },
  {
    id: "openrouter",
    name: "OpenRouter (1 Key for All Models)",
    hint: "Use one API key for Gemini, Claude, DeepSeek, and OpenAI models.",
    models: [
      { id: "google/gemini-3.8-flash", label: "Gemini 3.8 Flash — Fast & Balanced" },
      { id: "anthropic/claude-haiku-5.5", label: "Claude Haiku 5.5 — Fast & Affordable" },
      { id: "anthropic/claude-sonnet-5.5", label: "Claude Sonnet 5.5 — Best Quality" },
      { id: "anthropic/claude-sonnet-5.6", label: "Claude Sonnet 5.6 — Late-2026 Frontier" },
      { id: "anthropic/claude-opus-5.5", label: "Claude Opus 5.5 — Flagship" },
      { id: "google/gemini-4-hydrogen", label: "Gemini 4 Hydrogen — Frontier Fast" },
      { id: "google/gemini-4-neon", label: "Gemini 4 Neon — Frontier Flagship" },
      { id: "openai/gpt-6.2-sol", label: "GPT-6.2 Sol — Frontier Flagship" },
      { id: "deepseek/deepseek-v4.1-flash", label: "DeepSeek V4.1 Flash — Lowest Cost" },
      { id: "deepseek/deepseek-v4-pro", label: "DeepSeek V4 Pro — Frontier Literary" },
    ],
  },
];

const TARGET_LANGUAGES = [
  { code: "en", label: "English" },
  { code: "es", label: "Spanish (Español)" },
  { code: "fr", label: "French (Français)" },
  { code: "de", label: "German (Deutsch)" },
  { code: "pt", label: "Portuguese (Português)" },
  { code: "it", label: "Italian (Italiano)" },
  { code: "ja", label: "Japanese (日本語)" },
  { code: "ko", label: "Korean (한국어)" },
  { code: "zh", label: "Chinese (中文)" },
  { code: "ar", label: "Arabic (العربية)" },
];

const RTL_LANGS = new Set(["ar", "he", "fa", "ur"]);

function deriveSlug(rawTitle, filename) {
  const base = String(rawTitle || filename || "novel")
    .replace(/\.[a-z0-9]{1,8}$/i, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 48);
  return base && /^[a-z0-9]/.test(base) ? base : "byo_novel";
}

function titleFromFilename(filename) {
  return String(filename || "")
    .replace(/\.[a-z0-9]{1,8}$/i, "")
    .replace(/[_-]+/g, " ")
    .trim();
}

function formatDisplayTitle(title, slug) {
  const raw = String(title || slug || "").trim();
  const cleanSlug = String(slug || "").trim();
  if (raw && cleanSlug && raw === cleanSlug && /[_-]/.test(raw)) {
    return raw
      .replace(/[_-]+/g, " ")
      .replace(/\b[a-z]/g, (ch) => ch.toUpperCase());
  }
  return raw || cleanSlug;
}

function normalizeProviders(res) {
  const state = {
    gemini: { configured: false, masked: "" },
    anthropic: { configured: false, masked: "" },
    deepseek: { configured: false, masked: "" },
    openai: { configured: false, masked: "" },
    openrouter: { configured: false, masked: "" },
  };
  let defaultProvider = "gemini";

  if (!res || typeof res !== "object") {
    return { providers: state, defaultProvider };
  }

  const rawProviders = res.providers || res;
  if (Array.isArray(rawProviders)) {
    for (const item of rawProviders) {
      const id = String(item?.id || item?.provider || item?.name || "").toLowerCase();
      if (state[id]) {
        state[id] = {
          configured: Boolean(item.configured ?? item.is_configured ?? item.masked),
          masked: String(item.masked || item.masked_key || ""),
        };
      }
    }
  } else if (rawProviders && typeof rawProviders === "object") {
    for (const id of Object.keys(state)) {
      const entry = rawProviders[id] || rawProviders[id.toUpperCase()];
      if (entry && typeof entry === "object") {
        state[id] = {
          configured: Boolean(entry.configured ?? entry.is_configured ?? entry.masked),
          masked: String(entry.masked || entry.masked_key || ""),
        };
      } else if (typeof entry === "string" && entry) {
        state[id] = { configured: true, masked: entry };
      }
    }
  }

  const defSrc = res.defaults || res.studio || res;
  const rawDefault = String(defSrc?.default_provider || "").toLowerCase();
  if (state[rawDefault]) {
    defaultProvider = rawDefault;
  } else {
    const firstConfigured = Object.keys(state).find((id) => state[id].configured);
    if (firstConfigured) defaultProvider = firstConfigured;
  }

  return { providers: state, defaultProvider };
}

function hasAnyConfiguredKey(providers) {
  return Object.values(providers || {}).some((p) => Boolean(p?.configured));
}

function syncKeysIndicator(providers) {
  const dot = document.getElementById("simple-keys-dot");
  if (dot) {
    dot.classList.toggle("hidden", hasAnyConfiguredKey(providers));
  }
}

function getEffectiveAuthState(authOverride = null) {
  if (authOverride && typeof authOverride === "object") return authOverride;
  const storeAuth = store.getState()?.auth;
  if (storeAuth && typeof storeAuth === "object") return storeAuth;
  if (typeof window !== "undefined" && window.__LORELOCK_AUTH__ && typeof window.__LORELOCK_AUTH__ === "object") {
    return window.__LORELOCK_AUTH__;
  }
  return null;
}

function syncSimpleAuthSlot(authOverride = null) {
  const slot = document.getElementById("simple-auth-slot");
  if (!slot) return;
  const auth = getEffectiveAuthState(authOverride);
  const enabled = Boolean(auth?.enabled ?? auth?.auth_enabled);
  const user = auth?.user;
  const authenticated = auth?.authenticated !== false && Boolean(user);

  if (!enabled || !authenticated || !user) {
    slot.innerHTML = "";
    slot.classList.add("hidden");
    return;
  }

  const username = String(user.username || user.display_name || "user");
  const role = user.role ? ` (${user.role})` : "";
  slot.innerHTML = `
    <span id="simple-auth-user" class="font-mono" style="font-size:12px;">${escapeHtml(username + role)}</span>
    <button type="button" class="btn btn-ghost btn-sm" id="simple-auth-logout-btn" style="padding:2px 6px; font-size:11px;">Sign Out</button>
  `;
  slot.classList.remove("hidden");

  slot.querySelector("#simple-auth-logout-btn")?.addEventListener("click", async () => {
    const advLogout = document.getElementById("auth-logout-btn");
    if (advLogout && typeof advLogout.click === "function") {
      advLogout.click();
      if (store.getState()?.auth) {
        store.setState({ auth: { ...store.getState().auth, authenticated: false, user: null } });
      }
      syncSimpleAuthSlot({ ...auth, authenticated: false, user: null });
      return;
    }
    try {
      await apiPost("/api/auth/logout", {});
    } catch {
      // ignore
    }
    const nextAuth = { ...auth, authenticated: false, user: null };
    if (typeof window !== "undefined") {
      window.__LORELOCK_AUTH__ = nextAuth;
      window.dispatchEvent(new CustomEvent("lorelock:auth-changed", { detail: nextAuth }));
    }
    if (store.getState()?.auth) {
      store.setState({ auth: nextAuth });
    }
    syncSimpleAuthSlot(nextAuth);
    showToast("Signed out.", "info");
  });
}

function normalizeDashboardBooks(dashboard) {
  const raw = dashboard?.books;
  const list = Array.isArray(raw)
    ? raw
    : raw && typeof raw === "object"
    ? Object.entries(raw).map(([slug, rec]) => ({ slug, ...(rec || {}) }))
    : [];

  return list
    .map((item) => {
      const meta = item.meta || {};
      const slug = item.slug || meta.slug || "";
      const enTitle = item.en_title || meta.en_title || slug;
      const zhTitle = item.zh_title || meta.zh_title || "";
      const status = String(item.status || "IDLE").toUpperCase();
      const chaptersCount = Number(item.chapters_count || 0);
      const englishWords = Number(item.english_words || 0);
      const hasTranslated = Boolean(
        item.has_translated ||
          item.artifacts?.has_translated ||
          status === "COMPLETED" ||
          englishWords > 0
      );
      const hasEpub = Boolean(
        item.has_epub || item.artifacts?.has_epub || item.exports?.epub || status === "COMPLETED"
      );
      const auditStatus = String(item.audit?.status || "").toUpperCase();
      const criticalIssues = Number(item.audit?.critical_issues || 0);
      const needsRepair = status === "FAILED" || auditStatus === "FAIL" || criticalIssues > 0;
      return {
        slug,
        enTitle,
        zhTitle,
        status,
        chaptersCount,
        englishWords,
        hasTranslated,
        hasEpub,
        auditStatus,
        criticalIssues,
        needsRepair,
      };
    })
    .filter((b) => b.slug);
}

function isJobActive(job) {
  const s = String(job?.status || "").toUpperCase();
  return s === "QUEUED" || s === "RUNNING" || s === "PENDING" || s === "IN_PROGRESS";
}

function isJobTerminalSuccess(status) {
  const s = String(status || "").toUpperCase();
  return s === "COMPLETED" || s === "DONE" || s === "SUCCESS" || s === "SUCCEEDED";
}

function isJobTerminalFailure(status) {
  const s = String(status || "").toUpperCase();
  return s === "FAILED" || s === "ERROR" || s === "CANCELLED" || s === "CANCELED";
}

function triggerFileDownload(url, filename) {
  const link = document.createElement("a");
  link.href = url;
  if (filename) link.setAttribute("download", filename);
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

const COVER_THEMES = [
  { id: "auto", label: "Auto (Genre-Matched)" },
  { id: "xianxia", label: "Xianxia & Cultivation" },
  { id: "urban", label: "Urban & Modern" },
  { id: "horror", label: "Horror & Mystery" },
  { id: "romance", label: "Romance & Historical" },
  { id: "scifi", label: "Sci-Fi & LitRPG" },
  { id: "historical", label: "Classic Chronicle" },
  { id: "obsidian", label: "Minimal Obsidian" },
];

async function openLocalFolder(opts = {}) {
  try {
    const res = await apiPost("/api/system/open-folder", opts);
    if (res?.opened) {
      showToast(`Opened folder: ${res.path}`, "success");
    } else if (res?.path) {
      showToast(`Folder path: ${res.path}`, "info");
    }
    return res;
  } catch (err) {
    showToast(err?.message || "Could not open folder.", "error");
    return null;
  }
}

export async function openCoverAndExportModal(slug, bookMeta = {}, onUpdated = null) {
  const slugEnc = encodeURIComponent(slug);
  let titleVal = String(bookMeta.en_title || bookMeta.title || slug);
  let authorVal = String(bookMeta.author || "Unknown");
  let themeVal = "auto";
  let cacheBust = Date.now();
  let busy = false;

  const renderBody = () => `
    <div class="sm-cover-modal-grid">
      <div class="sm-stack" style="gap:10px; align-items:center;">
        <div class="sm-cover-preview-box">
          <img
            id="sm-cov-img"
            src="/api/books/${slugEnc}/cover?auto=1&t=${cacheBust}"
            alt="${escapeHtml(titleVal)}"
            data-cover-fallback="1"
          />
          <div class="sm-cover-fallback" style="display:none; width:100%; height:100%; font-size:24px;">
            ${escapeHtml(titleVal.slice(0, 2).toUpperCase())}
          </div>
        </div>
        <input type="file" id="sm-cov-file" accept=".png,.jpg,.jpeg,image/png,image/jpeg" class="hidden" />
        <button type="button" class="btn btn-secondary btn-sm" id="sm-cov-upload-btn" style="width:100%;">
          Upload Image (PNG / JPG)
        </button>
      </div>

      <div class="sm-stack" style="gap:12px;">
        <p class="text-secondary" style="margin:0; font-size:13px;">
          Customize the cover image and title shown on the first page of your EPUB.
        </p>
        <div class="sm-field">
          <label for="sm-cov-title">Book Title</label>
          <input id="sm-cov-title" class="input" type="text" value="${escapeHtml(titleVal)}" />
        </div>
        <div class="sm-field">
          <label for="sm-cov-author">Author</label>
          <input id="sm-cov-author" class="input" type="text" value="${escapeHtml(authorVal)}" />
        </div>
        <div class="sm-field">
          <label for="sm-cov-theme">Generate Cover Style</label>
          <div style="display:flex; gap:8px;">
            <select id="sm-cov-theme" class="select" style="flex:1;">
              ${COVER_THEMES.map(
                (t) =>
                  `<option value="${t.id}" ${themeVal === t.id ? "selected" : ""}>${escapeHtml(t.label)}</option>`
              ).join("")}
            </select>
            <button type="button" class="btn btn-secondary btn-sm" id="sm-cov-gen-btn">Generate</button>
          </div>
        </div>

        <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:6px;">
          <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Close</button>
          <button type="button" class="btn btn-primary btn-sm" id="sm-cov-dl-btn">
            Download EPUB with This Cover
          </button>
        </div>
      </div>
    </div>
  `;

  showModal({
    title: "Cover & First Page",
    bodyHtml: renderBody(),
    size: "lg",
    onMount: (modalEl) => {
      const imgEl = modalEl.querySelector("#sm-cov-img");
      imgEl?.addEventListener("error", () => {
        imgEl.style.display = "none";
        if (imgEl.nextElementSibling) imgEl.nextElementSibling.style.display = "flex";
      });
      const fileEl = modalEl.querySelector("#sm-cov-file");
      const uploadBtn = modalEl.querySelector("#sm-cov-upload-btn");
      const genBtn = modalEl.querySelector("#sm-cov-gen-btn");
      const dlBtn = modalEl.querySelector("#sm-cov-dl-btn");
      const titleEl = modalEl.querySelector("#sm-cov-title");
      const authorEl = modalEl.querySelector("#sm-cov-author");
      const themeEl = modalEl.querySelector("#sm-cov-theme");

      titleEl?.addEventListener("input", (e) => {
        titleVal = e.target.value;
      });
      authorEl?.addEventListener("input", (e) => {
        authorVal = e.target.value;
      });
      themeEl?.addEventListener("change", (e) => {
        themeVal = e.target.value || "auto";
      });

      const refreshCoverImg = () => {
        cacheBust = Date.now();
        if (imgEl) {
          imgEl.style.display = "block";
          if (imgEl.nextElementSibling) imgEl.nextElementSibling.style.display = "none";
          imgEl.src = `/api/books/${slugEnc}/cover?auto=1&t=${cacheBust}`;
        }
        if (typeof onUpdated === "function") onUpdated(cacheBust);
      };

      uploadBtn?.addEventListener("click", () => fileEl?.click());
      fileEl?.addEventListener("change", async (e) => {
        const file = e.target.files?.[0];
        if (!file || busy) return;
        busy = true;
        uploadBtn.disabled = true;
        uploadBtn.textContent = "Uploading…";
        try {
          await apiUpload(`/api/books/${slugEnc}/cover`, file);
          refreshCoverImg();
          showToast("Cover image updated.", "success");
        } catch (err) {
          showToast(err?.message || "Cover upload failed (PNG/JPG required).", "error");
        } finally {
          busy = false;
          uploadBtn.disabled = false;
          uploadBtn.textContent = "Upload Image (PNG / JPG)";
          fileEl.value = "";
        }
      });

      genBtn?.addEventListener("click", async () => {
        if (busy) return;
        busy = true;
        genBtn.disabled = true;
        genBtn.textContent = "Generating…";
        try {
          await apiPost(`/api/books/${slugEnc}/cover`, {
            mode: "auto",
            theme: themeVal,
            title: titleVal.trim() || slug,
            author: authorVal.trim() || "Unknown",
          });
          refreshCoverImg();
          showToast("Generated new cover image.", "success");
        } catch (err) {
          showToast(err?.message || "Could not generate cover.", "error");
        } finally {
          busy = false;
          genBtn.disabled = false;
          genBtn.textContent = "Generate";
        }
      });

      dlBtn?.addEventListener("click", async () => {
        if (busy) return;
        busy = true;
        dlBtn.disabled = true;
        dlBtn.textContent = "Building EPUB…";
        try {
          await apiPost(`/api/books/${slugEnc}/export`, {
            formats: ["epub"],
            title: titleVal.trim() || slug,
            author: authorVal.trim() || "Unknown",
            auto_cover: true,
          });
          triggerFileDownload(`/api/books/${slugEnc}/download/epub`, `${slug}.epub`);
          showToast("Downloading EPUB with updated cover.", "success");
          closeModal();
        } catch (err) {
          showToast(err?.message || "Could not build EPUB.", "error");
          dlBtn.disabled = false;
          dlBtn.textContent = "Download EPUB with This Cover";
        } finally {
          busy = false;
        }
      });
    },
  });
}

async function exportAndDownload(slug, fmt, buttonEl = null) {
  const originalText = buttonEl ? buttonEl.textContent : "";
  if (buttonEl) {
    buttonEl.disabled = true;
    buttonEl.textContent = "Preparing…";
  }
  try {
    await apiPost(`/api/books/${encodeURIComponent(slug)}/export`, {
      formats: [fmt],
      auto_cover: true,
    });
    const extMap = {
      epub: `${slug}.epub`,
      html: `${slug}.html`,
      bilingual_html: `${slug}_bilingual.html`,
    };
    triggerFileDownload(
      `/api/books/${encodeURIComponent(slug)}/download/${encodeURIComponent(fmt)}`,
      extMap[fmt] || `${slug}.${fmt}`
    );
    showToast(`Downloading ${fmt.toUpperCase()}…`, "success");
  } catch (err) {
    showToast(err?.message || `Could not export ${fmt.toUpperCase()}.`, "error");
  } finally {
    if (buttonEl) {
      buttonEl.disabled = false;
      buttonEl.textContent = originalText;
    }
  }
}

export async function openSimpleApiKeysModal(onSaved = null) {
  let provData = {
    providers: {
      gemini: { configured: false, masked: "" },
      anthropic: { configured: false, masked: "" },
      deepseek: { configured: false, masked: "" },
      openai: { configured: false, masked: "" },
      openrouter: { configured: false, masked: "" },
    },
    defaultProvider: "gemini",
  };
  let isVaultEncrypted = true;
  try {
    const res = await apiGet("/api/settings/providers");
    provData = normalizeProviders(res);
    if (res?.secret_storage && typeof res.secret_storage.encrypted === "boolean") {
      isVaultEncrypted = res.secret_storage.encrypted;
    }
    syncKeysIndicator(provData.providers);
  } catch {
    // Render modal with empty states so user can still enter a key
  }

  const renderModalBody = () => `
    <div style="display:flex; flex-direction:column; gap:14px;">
      <p class="text-secondary" style="margin:0; font-size:13px;">
        ${
          isVaultEncrypted
            ? "Add at least one AI provider key. Keys are encrypted locally on this PC (Windows DPAPI vault)."
            : "Add at least one AI provider key. Keys are stored locally in <code>work/_secrets.vault.json</code> with <code>0600</code> file permissions (OS-level encryption is Windows DPAPI only)."
        }
      </p>

      <div class="sm-field">
        <label for="sm-default-provider-select">Default AI Provider</label>
        <select id="sm-default-provider-select" class="select">
          ${SIMPLE_PROVIDERS.map(
            (p) =>
              `<option value="${p.id}" ${
                provData.defaultProvider === p.id ? "selected" : ""
              }>${escapeHtml(p.name)}</option>`
          ).join("")}
        </select>
      </div>

      ${SIMPLE_PROVIDERS.map((p) => {
        const info = provData.providers[p.id] || { configured: false, masked: "" };
        return `
          <div class="sm-key-row" data-key-row="${p.id}">
            <div class="sm-key-row-head">
              <div>
                <strong>${escapeHtml(p.name)}</strong>
                <div class="text-muted" style="font-size:12px;">${escapeHtml(p.hint)}</div>
              </div>
              <span class="badge ${info.configured ? "badge-pass" : "badge-muted"}" data-key-badge="${p.id}">
                ${info.configured ? `Saved (${escapeHtml(info.masked || "••••")})` : "Not set"}
              </span>
            </div>
            <div class="sm-key-row-inputs">
              <input
                type="password"
                class="input"
                data-key-input="${p.id}"
                placeholder="${info.configured ? "Enter new key to replace…" : "Paste API key here…"}"
                autocomplete="off"
              />
              <button type="button" class="btn btn-secondary btn-sm" data-key-test="${p.id}">Test</button>
              <button type="button" class="btn btn-primary btn-sm" data-key-save="${p.id}">Save</button>
            </div>
            <div data-key-status="${p.id}" style="font-size:12px; min-height:0; margin-top:4px;"></div>
          </div>
        `;
      }).join("")}

      <div style="display:flex; justify-content:flex-end; margin-top:4px;">
        <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Done</button>
      </div>
    </div>
  `;

  showModal({
    title: "AI Provider API Keys",
    bodyHtml: renderModalBody(),
    onMount: (modalEl) => {
      const defSelect = modalEl.querySelector("#sm-default-provider-select");
      defSelect?.addEventListener("change", async () => {
        const nextDef = defSelect.value;
        try {
          const res = await apiPut("/api/settings/providers", { default_provider: nextDef });
          provData = normalizeProviders(res);
          syncKeysIndicator(provData.providers);
          showToast(`Default AI set to ${nextDef}.`, "success");
          if (typeof onSaved === "function") onSaved(provData);
        } catch (err) {
          showToast(err?.message || "Failed to update default provider.", "error");
        }
      });

      modalEl.querySelectorAll("[data-key-save]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const id = btn.getAttribute("data-key-save");
          const input = modalEl.querySelector(`[data-key-input="${id}"]`);
          const badge = modalEl.querySelector(`[data-key-badge="${id}"]`);
          const keyVal = String(input?.value || "").trim();
          if (!keyVal) {
            showToast("Paste an API key first.", "warning");
            return;
          }
          btn.disabled = true;
          btn.textContent = "Saving…";
          try {
            const payload = { providers: { [id]: keyVal }, [id]: keyVal };
            if (!hasAnyConfiguredKey(provData.providers)) {
              payload.default_provider = id;
            }
            const res = await apiPut("/api/settings/providers", payload);
            provData = normalizeProviders(res);
            syncKeysIndicator(provData.providers);
            if (input) input.value = "";
            if (badge) {
              const updated = provData.providers[id];
              badge.className = "badge badge-pass";
              badge.textContent = `Saved (${updated?.masked || "••••"})`;
            }
            if (defSelect && provData.defaultProvider) {
              defSelect.value = provData.defaultProvider;
            }
            showToast(`Saved ${id} API key.`, "success");
            if (typeof onSaved === "function") onSaved(provData);
          } catch (err) {
            showToast(err?.message || "Failed to save key.", "error");
          } finally {
            btn.disabled = false;
            btn.textContent = "Save";
          }
        });
      });

      modalEl.querySelectorAll("[data-key-test]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const id = btn.getAttribute("data-key-test");
          const input = modalEl.querySelector(`[data-key-input="${id}"]`);
          const statusEl = modalEl.querySelector(`[data-key-status="${id}"]`);
          const rawKey = String(input?.value || "").trim();
          if (!rawKey && !provData.providers[id]?.configured) {
            if (statusEl) {
              statusEl.style.color = "var(--status-warn, #f59e0b)";
              statusEl.textContent = "Paste or save an API key first to test.";
            }
            return;
          }
          btn.disabled = true;
          btn.textContent = "Testing…";
          if (statusEl) {
            statusEl.style.color = "var(--text-muted, #94a3b8)";
            statusEl.textContent = "Checking connection…";
          }
          try {
            const payload = rawKey ? { api_key: rawKey } : {};
            const res = await apiPost(`/api/settings/providers/${encodeURIComponent(id)}/test`, payload);
            if (res?.ok) {
              if (statusEl) {
                statusEl.style.color = "var(--status-pass, #22c55e)";
                statusEl.textContent = `✓ ${res.message || "Connected"}`;
              }
            } else {
              if (statusEl) {
                statusEl.style.color = "var(--status-fail, #ef4444)";
                statusEl.textContent = `✗ ${res?.error || "Connection failed."}`;
              }
            }
          } catch (err) {
            if (statusEl) {
              statusEl.style.color = "var(--status-fail, #ef4444)";
              statusEl.textContent = `✗ ${err?.message || "Connection test failed."}`;
            }
          } finally {
            btn.disabled = false;
            btn.textContent = "Test";
          }
        });
      });
    },
  });
}

export function openAppendChaptersModal(slug, bookTitle = "", onAppended = null) {
  let mode = "file";
  let selectedFile = null;
  let submitting = false;

  const displayTitle = bookTitle || slug;
  showModal({
    title: `Add Chapters — ${displayTitle}`,
    bodyHtml: `
      <div style="display:flex; flex-direction:column; gap:14px;">
        <p class="text-secondary" style="margin:0; font-size:13px;">
          Append newly released chapters to this ongoing book. Existing chapters and finished translations stay untouched; clicking Resume later will extend the Story Bible and translate only the new chapters.
        </p>

        <div style="display:flex; gap:8px;">
          <button type="button" class="btn btn-primary btn-sm" id="sm-append-tab-file">Upload File</button>
          <button type="button" class="btn btn-secondary btn-sm" id="sm-append-tab-paste">Paste Text</button>
        </div>

        <div id="sm-append-file-pane" style="display:flex; flex-direction:column; gap:8px;">
          <label class="form-label" for="sm-append-file-input">Chapter File (.txt, .epub, .docx, .pdf, .md, .html, .zip)</label>
          <input id="sm-append-file-input" type="file" class="input" accept="${SUPPORTED_EXTENSIONS}" />
          <div id="sm-append-file-name" class="text-muted" style="font-size:12px;">No file selected.</div>
        </div>

        <div id="sm-append-paste-pane" class="hidden" style="display:flex; flex-direction:column; gap:8px;">
          <label class="form-label" for="sm-append-paste-text">Paste New Chapters</label>
          <textarea
            id="sm-append-paste-text"
            class="textarea"
            rows="8"
            placeholder="Paste one or more new chapters here (e.g. 第501章 ... or Chapter 501 ...)"
          ></textarea>
        </div>

        <label class="sm-checkbox-row" style="margin:0;">
          <input type="checkbox" id="sm-append-skip-dupes" checked />
          <span>Skip duplicate chapters already in this book</span>
        </label>

        <div id="sm-append-err" class="text-fail" style="font-size:12px; min-height:16px;"></div>

        <div style="display:flex; justify-content:flex-end; gap:8px;">
          <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Cancel</button>
          <button type="button" class="btn btn-primary btn-sm" id="sm-append-submit-btn">Add Chapters</button>
        </div>
      </div>
    `,
    onMount: (modalEl) => {
      const tabFile = modalEl.querySelector("#sm-append-tab-file");
      const tabPaste = modalEl.querySelector("#sm-append-tab-paste");
      const filePane = modalEl.querySelector("#sm-append-file-pane");
      const pastePane = modalEl.querySelector("#sm-append-paste-pane");
      const fileInput = modalEl.querySelector("#sm-append-file-input");
      const fileNameEl = modalEl.querySelector("#sm-append-file-name");
      const pasteEl = modalEl.querySelector("#sm-append-paste-text");
      const skipDupesEl = modalEl.querySelector("#sm-append-skip-dupes");
      const errEl = modalEl.querySelector("#sm-append-err");
      const submitBtn = modalEl.querySelector("#sm-append-submit-btn");

      const syncTabs = () => {
        if (mode === "file") {
          tabFile?.classList.replace("btn-secondary", "btn-primary");
          tabPaste?.classList.replace("btn-primary", "btn-secondary");
          filePane?.classList.remove("hidden");
          pastePane?.classList.add("hidden");
        } else {
          tabPaste?.classList.replace("btn-secondary", "btn-primary");
          tabFile?.classList.replace("btn-primary", "btn-secondary");
          pastePane?.classList.remove("hidden");
          filePane?.classList.add("hidden");
        }
      };

      tabFile?.addEventListener("click", () => {
        mode = "file";
        syncTabs();
      });
      tabPaste?.addEventListener("click", () => {
        mode = "paste";
        syncTabs();
        pasteEl?.focus();
      });

      fileInput?.addEventListener("change", () => {
        selectedFile = fileInput.files?.[0] || null;
        if (fileNameEl) {
          fileNameEl.textContent = selectedFile ? `Selected: ${selectedFile.name}` : "No file selected.";
        }
      });

      submitBtn?.addEventListener("click", async () => {
        if (submitting) return;
        if (errEl) errEl.textContent = "";
        const skipDupes = Boolean(skipDupesEl?.checked ?? true);

        if (mode === "file" && !selectedFile) {
          if (errEl) errEl.textContent = "Choose a file first, or switch to Paste Text.";
          return;
        }
        const pasted = String(pasteEl?.value || "").trim();
        if (mode === "paste" && !pasted) {
          if (errEl) errEl.textContent = "Paste at least one chapter first.";
          return;
        }

        submitting = true;
        submitBtn.disabled = true;
        submitBtn.textContent = "Adding…";
        try {
          let res;
          if (mode === "file" && selectedFile) {
            const qs = new URLSearchParams({
              skip_duplicates: skipDupes ? "1" : "0",
            });
            res = await apiUpload(
              `/api/books/${encodeURIComponent(slug)}/append-chapters?${qs.toString()}`,
              selectedFile
            );
          } else {
            res = await apiPost(`/api/books/${encodeURIComponent(slug)}/append-chapters`, {
              text: pasted,
              skip_duplicates: skipDupes,
            });
          }

          const added = Number(res?.added_chapters || 0);
          const skipped = Number(res?.skipped_duplicates || 0);
          const startIdx = res?.start_index;
          const endIdx = res?.end_index;
          closeModal();

          if (added > 0) {
            const rangeText =
              startIdx && endIdx
                ? startIdx === endIdx
                  ? ` (Ch. ${startIdx})`
                  : ` (Ch. ${startIdx}–${endIdx})`
                : "";
            const skipNote = skipped > 0 ? ` Skipped ${skipped} duplicate(s).` : "";
            showToast(
              `Added ${added} new chapter(s)${rangeText}.${skipNote} Click Resume to extend Story Bible and translate them.`,
              "success"
            );
          } else {
            showToast(
              skipped > 0
                ? `No new chapters added — all ${skipped} chapter(s) matched existing chapters.`
                : "No new chapters were added.",
              "info"
            );
          }

          await store.refreshDashboard().catch(() => {});
          if (typeof onAppended === "function") await onAppended(res);
        } catch (err) {
          if (errEl) errEl.textContent = err?.message || "Failed to append chapters.";
          submitting = false;
          submitBtn.disabled = false;
          submitBtn.textContent = "Add Chapters";
        }
      });
    },
  });
}

function isSimpleSystemLine(line) {
  const trimmed = String(line || "").trim();
  if (!trimmed) return false;
  INLINE_TL_RE.lastIndex = 0;
  if (INLINE_TL_RE.test(trimmed)) {
    INLINE_TL_RE.lastIndex = 0;
    return false;
  }
  INLINE_TL_RE.lastIndex = 0;
  if (/^\[System(?:\s+[^\]]*)?\](?:\s*:|\s+)/i.test(trimmed)) return true;
  return SYSTEM_LINE_RE.test(trimmed);
}

function formatSimpleInlineHtml(text, footnotes) {
  let html = escapeHtml(String(text || ""));
  html = html.replace(BOLD_RE, "<strong>$1</strong>");
  html = html.replace(ITALIC_RE, "<em>$1</em>");
  html = html.replace(TL_TOKEN_RE, (_m, rawIdx) => {
    const idx = Number(rawIdx);
    const fn = footnotes[idx];
    if (!fn) return "";
    return `<button type="button" class="reader-tl-ref" data-fn-id="${escapeHtml(fn.id)}" title="${escapeHtml(fn.note)}"><sup>[${escapeHtml(fn.num)}]</sup></button>`;
  });
  return html;
}

function renderParagraphsHtml(text, structuredNotes = null) {
  const lines = String(text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
  let heading = "";
  const bodyLines = [...lines];

  while (bodyLines.length && !bodyLines[0].trim()) {
    bodyLines.shift();
  }
  if (bodyLines.length && /^#{1,3}\s+/.test(bodyLines[0].trim())) {
    heading = bodyLines.shift().trim().replace(/^#{1,3}\s+/, "");
  }

  const rawBody = bodyLines.join("\n").trim();
  const { workingBody, footnotes } = prepareChapterFootnotes(rawBody, structuredNotes);

  // Also strip/extract any inline [TL: ...] that might appear inside the heading itself
  const cleanHeading = heading.replace(INLINE_TL_RE, (_m, rawNote) => {
    const noteText = String(rawNote || "").trim();
    if (!noteText) return "";
    const num = String(footnotes.length + 1);
    const id = `fn-h-${num}`;
    const idx = footnotes.length;
    footnotes.push({ id, num, note: noteText, anchor_text: "" });
    return `${TL_TOKEN_PREFIX}${idx}${TL_TOKEN_SUFFIX}`;
  });

  const out = [];
  let paraBuffer = [];
  let sysBuffer = [];

  const flushPara = () => {
    if (!paraBuffer.length) return;
    const html = paraBuffer.map((ln) => formatSimpleInlineHtml(ln, footnotes)).join("<br>");
    out.push(`<p>${html}</p>`);
    paraBuffer = [];
  };

  const flushSys = () => {
    if (!sysBuffer.length) return;
    const inner = sysBuffer.map((ln) => `<p>${formatSimpleInlineHtml(ln, footnotes)}</p>`).join("");
    out.push(`<div class="reader-system-box">${inner}</div>`);
    sysBuffer = [];
  };

  const workingLines = workingBody ? workingBody.split("\n") : [];
  for (const line of workingLines) {
    const trimmed = line.trim();
    if (!trimmed) {
      flushPara();
      flushSys();
      continue;
    }
    if (SCENE_BREAK_RE.test(trimmed) || /^_{3,}$/.test(trimmed)) {
      flushPara();
      flushSys();
      out.push(`<hr class="reader-scene-break" />`);
      continue;
    }
    if (isSimpleSystemLine(trimmed)) {
      flushPara();
      sysBuffer.push(trimmed);
      continue;
    }
    flushSys();
    paraBuffer.push(trimmed);
  }
  flushPara();
  flushSys();

  const headHtml = cleanHeading ? `<h2>${formatSimpleInlineHtml(cleanHeading, footnotes)}</h2>` : "";
  const bodyHtml = out.length ? out.join("") : `<p class="text-muted">(Empty chapter)</p>`;
  const notesHtml = renderFootnotesSection(footnotes, "");
  return `${headHtml}${bodyHtml}${notesHtml}`;
}

function readReaderFontSize() {
  try {
    const n = Number(window.localStorage.getItem(FONT_SIZE_KEY));
    if (Number.isFinite(n) && n >= 14 && n <= 26) return n;
  } catch {
    // ignore
  }
  return 18;
}

function writeReaderFontSize(size) {
  try {
    window.localStorage.setItem(FONT_SIZE_KEY, String(size));
  } catch {
    // ignore
  }
}

export async function render(container, params = {}) {
  let disposed = false;
  let activeStream = null;
  let storeUnsub = null;
  let extraCleanup = null;

  syncSimpleAuthSlot();
  const onAuthChanged = (ev) => {
    if (!disposed) syncSimpleAuthSlot(ev?.detail || null);
  };
  window.addEventListener("lorelock:auth-changed", onAuthChanged);
  const authStoreUnsub = store.subscribe((nextState) => {
    if (!disposed) syncSimpleAuthSlot(nextState?.auth || null);
  });

  function closeStream() {
    if (activeStream) {
      try {
        activeStream.close();
      } catch {
        // ignore
      }
      activeStream = null;
    }
  }

  const cleanup = () => {
    disposed = true;
    closeStream();
    window.removeEventListener("lorelock:auth-changed", onAuthChanged);
    if (typeof authStoreUnsub === "function") {
      authStoreUnsub();
    }
    if (typeof storeUnsub === "function") {
      storeUnsub();
      storeUnsub = null;
    }
    if (typeof extraCleanup === "function") {
      extraCleanup();
      extraCleanup = null;
    }
  };

  if (params?.slug) {
    await renderBookWorkspace(container, params.slug, params.subtab || "", params);
  } else {
    await renderHome(container);
  }

  return cleanup;

  // =========================================================================
  // HOME SCREEN: Add Book + My Books
  // =========================================================================
  async function renderHome(host) {
    let provData = {
      providers: {
        gemini: { configured: false, masked: "" },
        anthropic: { configured: false, masked: "" },
        deepseek: { configured: false, masked: "" },
        openai: { configured: false, masked: "" },
        openrouter: { configured: false, masked: "" },
      },
      defaultProvider: "gemini",
    };
    let selectedFile = null;
    let fileTitle = "";
    let fileLang = "auto";
    let showPaste = false;
    let pasteTitle = "";
    let pasteText = "";
    let pasteLang = "auto";
    let importing = false;
    let installingDemo = false;
    let showGuide = false;
    let searchQuery = "";
    let statusFilter = "all";
    let sortBy = "title";

    try {
      const provRes = await apiGet("/api/settings/providers");
      if (disposed) return;
      if (provRes) {
        provData = normalizeProviders(provRes);
        syncKeysIndicator(provData.providers);
      }
    } catch {
      if (disposed) return;
    }

    let lastBooksSnap = "";
    let lastJobsSnap = "";
    let pendingHomePaint = false;
    let homeFocusFlushTimer = null;

    const buildStatusPillHtml = (b, isTranslating) => {
      return isTranslating
        ? `<span class="sm-status-pill is-busy">Translating…</span>`
        : b.needsRepair
        ? `<button type="button" class="sm-status-pill is-repair" data-card-repair="${escapeHtml(b.slug)}" title="Launch 1-Click Repair right inside Simple Mode">Needs Repair${
            b.criticalIssues > 0 ? ` (${formatNumber(b.criticalIssues)})` : ""
          } — 1-Click Fix</button>`
        : b.hasTranslated
        ? `<span class="sm-status-pill is-done">Translated${
            b.chaptersCount ? ` · ${formatNumber(b.chaptersCount)} ch` : ""
          }</span>`
        : `<span class="sm-status-pill is-ready">Ready to translate</span>`;
    };

    const computeHomeSnapshots = (st) => {
      const books = normalizeDashboardBooks(st?.dashboard);
      const activeJobs = (st?.jobs || []).filter(isJobActive);
      const activeBySlug = new Set(activeJobs.map((j) => j.slug).filter(Boolean));
      const booksSnap = JSON.stringify(
        books.map((b) => [
          b.slug,
          b.enTitle,
          b.zhTitle,
          b.status,
          b.chaptersCount,
          b.hasTranslated,
          b.hasEpub,
          b.needsRepair,
          b.criticalIssues,
        ])
      );
      const jobsSnap = Array.from(activeBySlug).sort().join(",");
      return { books, activeBySlug, booksSnap, jobsSnap };
    };

    const isFocusedInHomeForm = () => {
      const active = document.activeElement;
      if (!active || !host.contains(active)) return false;
      const tag = String(active.tagName || "").toUpperCase();
      return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(active.isContentEditable);
    };

    const updateJobStatusBadgesOnly = (books, activeBySlug) => {
      const bySlug = new Map(books.map((b) => [b.slug, b]));
      host.querySelectorAll("[data-sm-status-slot]").forEach((slot) => {
        const bSlug = slot.getAttribute("data-sm-status-slot");
        const book = bSlug ? bySlug.get(bSlug) : null;
        if (!book) return;
        const nextHtml = buildStatusPillHtml(book, activeBySlug.has(bSlug));
        if (slot.innerHTML !== nextHtml) {
          slot.innerHTML = nextHtml;
          slot.querySelectorAll("[data-card-repair]").forEach((btn) => {
            btn.addEventListener("click", () => {
              const targetSlug = btn.getAttribute("data-card-repair");
              if (!targetSlug) return;
              store.setSelectedSlug(targetSlug);
              window.location.hash = `#/simple/book/${encodeURIComponent(targetSlug)}/translate?repair=1`;
            });
          });
        }
      });
    };

    const paint = () => {
      if (disposed) return;
      const state = store.getState();
      const { books, activeBySlug, booksSnap, jobsSnap } = computeHomeSnapshots(state);
      lastBooksSnap = booksSnap;
      lastJobsSnap = jobsSnap;
      pendingHomePaint = false;
      const needsKey = !hasAnyConfiguredKey(provData.providers);

      const q = searchQuery.trim().toLowerCase();
      const repairCount = books.filter((b) => b.needsRepair).length;
      const savedChBySlug = new Map();
      for (const b of books) {
        const saved = Number(window.localStorage.getItem(`lorelock.simple.ch.${b.slug}`) || 0);
        savedChBySlug.set(b.slug, Number.isFinite(saved) && saved > 0 ? saved : 0);
      }

      const filtered = books
        .filter((b) => {
          if (statusFilter === "translated" && !b.hasTranslated) return false;
          if (statusFilter === "repair" && !b.needsRepair) return false;
          if (statusFilter === "ready" && (b.hasTranslated || b.needsRepair)) return false;
          if (!q) return true;
          return (
            b.enTitle.toLowerCase().includes(q) ||
            b.zhTitle.toLowerCase().includes(q) ||
            b.slug.toLowerCase().includes(q)
          );
        })
        .sort((a, b) => {
          if (sortBy === "chapters") {
            return (b.chaptersCount || 0) - (a.chaptersCount || 0);
          }
          if (sortBy === "recent") {
            const aHas = (savedChBySlug.get(a.slug) || 0) > 0 ? 1 : 0;
            const bHas = (savedChBySlug.get(b.slug) || 0) > 0 ? 1 : 0;
            if (bHas !== aHas) return bHas - aHas;
            return (savedChBySlug.get(b.slug) || 0) - (savedChBySlug.get(a.slug) || 0);
          }
          return formatDisplayTitle(a.enTitle, a.slug).localeCompare(
            formatDisplayTitle(b.enTitle, b.slug)
          );
        });

      const showOnboardingChecklist = needsKey || books.length === 0 || showGuide;

      host.innerHTML = `
        <div class="sm-stack">
          <div class="sm-hero">
            <div>
              <h1 class="sm-hero-title">Translate &amp; Read Your Books</h1>
              <p class="sm-hero-sub">Drop in a novel file, translate it with your AI key, and read or export to EPUB.</p>
            </div>
            <div class="sm-hero-actions">
              <button type="button" class="btn btn-primary btn-sm" id="sm-install-demo-btn" ${installingDemo ? "disabled" : ""}>
                ${installingDemo ? "Installing Sample…" : "✨ Try Sample Book (No API Key Needed)"}
              </button>
              ${
                !needsKey && books.length > 0
                  ? `<button type="button" class="btn btn-ghost btn-sm" id="sm-toggle-guide-btn">${showGuide ? "Hide Quick Guide" : "Quick Start Guide"}</button>`
                  : ""
              }
            </div>
          </div>

          ${
            needsKey
              ? `
                <div class="sm-banner" id="sm-setup-banner">
                  <div class="sm-banner-text">
                    <span class="sm-banner-title">Step 1: Add an AI API key to start translating (or try the sample book first!)</span>
                    <span class="sm-banner-desc">Works with OpenRouter (1 key), Google Gemini, DeepSeek, OpenAI (GPT-5/4o), or Anthropic Claude.</span>
                  </div>
                  <button type="button" class="btn btn-primary btn-sm" id="sm-banner-key-btn">Set Up API Key</button>
                </div>
              `
              : ""
          }

          ${
            showOnboardingChecklist
              ? `
                <section class="sm-onboarding-card" id="sm-onboarding-card">
                  <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
                    <strong style="font-size:14.5px;">Quick Start — 3 Easy Steps</strong>
                    <span class="text-muted" style="font-size:12px;">Typical cost: ~$0.05–$0.80 per 100 chapters depending on model</span>
                  </div>
                  <div class="sm-onboarding-steps">
                    <div class="sm-onboarding-step">
                      <div class="sm-onboarding-step-head">
                        <span class="sm-onboarding-num">1</span>
                        <span>Get 1 AI Key (or Try the Sample)</span>
                      </div>
                      <p class="text-secondary" style="margin:0; font-size:12.5px;">
                        Pick any provider below — keys stay encrypted locally on your PC:
                      </p>
                      <div class="sm-provider-links">
                        <a class="sm-provider-link" href="https://openrouter.ai/keys" target="_blank" rel="noopener noreferrer" title="~$0.10–$0.80 per 100 ch">OpenRouter ↗</a>
                        <a class="sm-provider-link" href="https://aistudio.google.com/apikey" target="_blank" rel="noopener noreferrer" title="Free tier / ~$0.15 per 100 ch">Google AI Studio ↗</a>
                        <a class="sm-provider-link" href="https://platform.deepseek.com/api_keys" target="_blank" rel="noopener noreferrer" title="~$0.05–$0.15 per 100 ch">DeepSeek ↗</a>
                        <a class="sm-provider-link" href="https://platform.openai.com/api-keys" target="_blank" rel="noopener noreferrer" title="~$0.20–$1.00 per 100 ch">OpenAI ↗</a>
                      </div>
                    </div>
                    <div class="sm-onboarding-step">
                      <div class="sm-onboarding-step-head">
                        <span class="sm-onboarding-num">2</span>
                        <span>Drop a Novel File or Paste Text</span>
                      </div>
                      <p class="text-secondary" style="margin:0; font-size:12.5px;">
                        Upload <code>.epub</code>, <code>.txt</code>, <code>.pdf</code>, <code>.docx</code>, or <code>.zip</code>. LoreLock splits chapters and learns every character name automatically.
                      </p>
                    </div>
                    <div class="sm-onboarding-step">
                      <div class="sm-onboarding-step-head">
                        <span class="sm-onboarding-num">3</span>
                        <span>Read, Save Offline &amp; Export</span>
                      </div>
                      <p class="text-secondary" style="margin:0; font-size:12.5px;">
                        Click highlighted names for spoiler-safe Story Bible cards, save books for offline phone reading, or export Bilingual EPUB &amp; Anki flashcards.
                      </p>
                    </div>
                  </div>
                </section>
              `
              : ""
          }

          <section class="sm-add-card">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
              <strong style="font-size:15px;">Add a Book</strong>
              <button type="button" class="btn btn-ghost btn-sm" id="sm-toggle-paste-btn">
                ${showPaste ? "Hide Paste Box" : "Or paste chapter text"}
              </button>
            </div>

            <div class="sm-dropzone" id="sm-dropzone" tabindex="0" role="button" aria-label="Drop a book file">
              <div class="sm-dropzone-icon" aria-hidden="true">＋</div>
              <div class="sm-dropzone-title">
                ${
                  selectedFile
                    ? escapeHtml(selectedFile.name)
                    : "Drop a book file here, or click to browse"
                }
              </div>
              <div class="sm-dropzone-hint">
                Supports .txt, .epub, .pdf, .docx, .md, .html, .zip, and .cbz (Vision OCR)
              </div>
              <input type="file" id="sm-file-input" accept="${SUPPORTED_EXTENSIONS}" class="hidden" />
            </div>

            ${
              selectedFile
                ? `
                  ${
                    isCbzFile(selectedFile)
                      ? `
                        <div class="text-secondary" style="font-size:12.5px; padding:8px 10px; border-radius:var(--radius-sm); background:var(--bg-elevated); border:1px solid var(--border-subtle);">
                          <strong>Vision OCR Archive (.cbz):</strong> Pages will be extracted with Vision OCR via <code>/api/ocr/import</code>. This may take a moment depending on page count.
                        </div>
                      `
                      : ""
                  }
                  <div class="sm-file-row">
                    <div class="sm-field">
                      <label for="sm-file-title">Book Title</label>
                      <input id="sm-file-title" class="input" type="text" value="${escapeHtml(fileTitle)}" placeholder="Enter book title" />
                    </div>
                    <div class="sm-field">
                      <label for="sm-file-lang">Original Language</label>
                      <select id="sm-file-lang" class="select">
                        <option value="auto" ${fileLang === "auto" ? "selected" : ""}>Auto-detect</option>
                        <option value="zh" ${fileLang === "zh" ? "selected" : ""}>Chinese</option>
                        <option value="ja" ${fileLang === "ja" ? "selected" : ""}>Japanese</option>
                        <option value="ko" ${fileLang === "ko" ? "selected" : ""}>Korean</option>
                        <option value="en" ${fileLang === "en" ? "selected" : ""}>English (Polish)</option>
                      </select>
                    </div>
                    <button type="button" class="btn btn-primary" id="sm-import-file-btn" ${importing ? "disabled" : ""}>
                      ${
                        importing
                          ? isCbzFile(selectedFile)
                            ? "Running OCR…"
                            : "Adding…"
                          : isCbzFile(selectedFile)
                          ? "OCR & Add Book →"
                          : "Add Book →"
                      }
                    </button>
                  </div>
                `
                : ""
            }

            ${
              showPaste
                ? `
                  <div class="sm-paste-panel">
                    <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px;">
                      <div class="sm-field">
                        <label for="sm-paste-title">Book Title</label>
                        <input id="sm-paste-title" class="input" type="text" value="${escapeHtml(pasteTitle)}" placeholder="e.g. My Novel" />
                      </div>
                      <div class="sm-field">
                        <label for="sm-paste-lang">Original Language</label>
                        <select id="sm-paste-lang" class="select">
                          <option value="auto" ${pasteLang === "auto" ? "selected" : ""}>Auto-detect</option>
                          <option value="zh" ${pasteLang === "zh" ? "selected" : ""}>Chinese</option>
                          <option value="ja" ${pasteLang === "ja" ? "selected" : ""}>Japanese</option>
                          <option value="ko" ${pasteLang === "ko" ? "selected" : ""}>Korean</option>
                          <option value="en" ${pasteLang === "en" ? "selected" : ""}>English (Polish)</option>
                        </select>
                      </div>
                    </div>
                    <div class="sm-field">
                      <label for="sm-paste-text">Chapter Text</label>
                      <textarea id="sm-paste-text" class="textarea" rows="5" placeholder="Paste chapters here...">${escapeHtml(pasteText)}</textarea>
                    </div>
                    <div style="display:flex; justify-content:flex-end;">
                      <button type="button" class="btn btn-primary btn-sm" id="sm-import-paste-btn" ${importing ? "disabled" : ""}>
                        ${importing ? "Adding…" : "Add Pasted Book →"}
                      </button>
                    </div>
                  </div>
                `
                : ""
            }
          </section>

          <section class="sm-stack" style="gap:12px;">
            <div class="sm-section-head">
              <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
                <h2 class="sm-section-title">My Books (${formatNumber(books.length)})</h2>
                <button type="button" class="btn btn-ghost btn-sm" id="sm-open-books-folder-btn" title="Open the local folder where your books are stored">
                  Open Books Folder
                </button>
              </div>
              <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                ${
                  books.length > 0
                    ? `
                      <div class="chip-group" id="sm-status-filters">
                        <button type="button" class="chip ${statusFilter === "all" ? "active" : ""}" data-sm-filter="all">All</button>
                        <button type="button" class="chip ${statusFilter === "translated" ? "active" : ""}" data-sm-filter="translated">Translated</button>
                        ${
                          repairCount > 0
                            ? `<button type="button" class="chip ${statusFilter === "repair" ? "active" : ""}" data-sm-filter="repair">Needs Repair (${repairCount})</button>`
                            : ""
                        }
                        <button type="button" class="chip ${statusFilter === "ready" ? "active" : ""}" data-sm-filter="ready">Ready</button>
                      </div>
                      <select id="sm-sort-select" class="select" aria-label="Sort books" style="width:auto; min-width:140px; padding:5px 10px; font-size:13px;">
                        <option value="title" ${sortBy === "title" ? "selected" : ""}>Sort: A–Z</option>
                        <option value="chapters" ${sortBy === "chapters" ? "selected" : ""}>Sort: Most Chapters</option>
                        <option value="recent" ${sortBy === "recent" ? "selected" : ""}>Sort: Recently Read</option>
                      </select>
                    `
                    : ""
                }
                ${
                  books.length > 4
                    ? `<input type="search" id="sm-book-search" class="input sm-search-input" value="${escapeHtml(searchQuery)}" placeholder="Search books…" />`
                    : ""
                }
              </div>
            </div>

            ${
              filtered.length === 0
                ? `
                  <div class="card" style="text-align:center; padding:32px 20px;">
                    <p class="text-secondary" style="margin:0;">
                      ${
                        books.length === 0
                          ? "No books yet. Drop a file above to get started."
                          : "No books match your search."
                      }
                    </p>
                  </div>
                `
                : `
                  <div class="sm-books-grid">
                    ${filtered
                      .map((b) => {
                        const slugEnc = encodeURIComponent(b.slug);
                        const isTranslating = activeBySlug.has(b.slug);
                        const displayTitle = formatDisplayTitle(b.enTitle, b.slug);
                        const showOrig =
                          Boolean(b.zhTitle) &&
                          b.zhTitle.trim().toLowerCase() !== displayTitle.trim().toLowerCase() &&
                          b.zhTitle.trim().toLowerCase() !== b.slug.trim().toLowerCase();
                        const initials = escapeHtml((displayTitle || b.slug).slice(0, 2).toUpperCase());
                        const savedCh = savedChBySlug.get(b.slug) || 0;
                        const statusPill = buildStatusPillHtml(b, isTranslating);

                        return `
                          <article class="sm-book-card">
                            <div class="sm-book-top">
                              <button
                                type="button"
                                class="sm-cover-box sm-cover-thumb-btn"
                                data-card-cover="${escapeHtml(b.slug)}"
                                data-card-title="${escapeHtml(displayTitle)}"
                                title="Change cover / first page"
                              >
                                <img
                                  class="sm-cover-img"
                                  src="/api/books/${slugEnc}/cover?auto=1"
                                  alt="${escapeHtml(displayTitle)}"
                                  data-cover-fallback="1"
                                />
                                <div class="sm-cover-fallback" style="display:none;">${initials}</div>
                              </button>
                              <div class="sm-book-info">
                                <div class="sm-book-title" title="${escapeHtml(displayTitle)}">${escapeHtml(displayTitle)}</div>
                                ${
                                  showOrig
                                    ? `<div class="sm-book-orig" title="${escapeHtml(b.zhTitle)}">${escapeHtml(b.zhTitle)}</div>`
                                    : ""
                                }
                                <span data-sm-status-slot="${escapeHtml(b.slug)}">${statusPill}</span>
                              </div>
                            </div>
                            <div class="sm-book-footer">
                              <div class="sm-book-primary-actions">
                                ${
                                  b.needsRepair
                                    ? `
                                      <button type="button" class="btn btn-primary btn-sm sm-btn-grow" data-card-repair="${escapeHtml(b.slug)}">1-Click Repair</button>
                                      ${
                                        b.hasTranslated
                                          ? `<a class="btn btn-secondary btn-sm" href="#/simple/book/${slugEnc}/read">Read</a>`
                                          : ""
                                      }
                                    `
                                    : b.hasTranslated
                                    ? `
                                      <a class="btn btn-primary btn-sm sm-btn-grow" href="#/simple/book/${slugEnc}/read">${
                                        savedCh > 1 ? `Continue · Ch ${formatNumber(savedCh)}` : "Read"
                                      }</a>
                                      <button type="button" class="btn btn-secondary btn-sm" data-card-epub="${escapeHtml(b.slug)}">EPUB</button>
                                    `
                                    : `
                                      <a class="btn btn-primary btn-sm sm-btn-grow" href="#/simple/book/${slugEnc}/translate">Translate</a>
                                    `
                                }
                              </div>
                              <div class="sm-book-utility-bar ${b.hasTranslated ? "sm-cols-4" : "sm-cols-3"}">
                                <button
                                  type="button"
                                  class="sm-util-btn"
                                  data-card-cover="${escapeHtml(b.slug)}"
                                  data-card-title="${escapeHtml(displayTitle)}"
                                >Cover</button>
                                <a class="sm-util-btn" href="#/simple/book/${slugEnc}/glossary">Names</a>
                                ${
                                  b.hasTranslated
                                    ? `<a class="sm-util-btn" href="#/simple/book/${slugEnc}/translate">Translate</a>`
                                    : ""
                                }
                                <button
                                  type="button"
                                  class="sm-util-btn is-danger"
                                  data-card-delete="${escapeHtml(b.slug)}"
                                  data-card-title="${escapeHtml(displayTitle)}"
                                  title="Delete book and its local files"
                                >Delete</button>
                              </div>
                            </div>
                          </article>
                        `;
                      })
                      .join("")}
                  </div>
                `
            }
          </section>
        </div>
      `;

      // Wire home events
      host.querySelectorAll('img[data-cover-fallback="1"]').forEach((img) => {
        img.addEventListener(
          "error",
          () => {
            img.style.display = "none";
            if (img.nextElementSibling) img.nextElementSibling.style.display = "flex";
          },
          { once: true }
        );
      });

      host.querySelector("#sm-banner-key-btn")?.addEventListener("click", () => {
        openSimpleApiKeysModal((next) => {
          provData = next;
          paint();
        });
      });

      host.querySelector("#sm-toggle-guide-btn")?.addEventListener("click", () => {
        showGuide = !showGuide;
        paint();
      });

      host.querySelector("#sm-install-demo-btn")?.addEventListener("click", async () => {
        if (installingDemo) return;
        installingDemo = true;
        paint();
        try {
          const res = await apiPost("/api/demo/install");
          const demoSlug = String(res?.slug || "demo_azure_spire");
          store.setSelectedSlug(demoSlug);
          await store.refreshDashboard().catch(() => {});
          showToast(`Installed "${res?.title || "Sample Book"}" — opening Reader!`, "success");
          if (!disposed) {
            window.location.hash = `#/simple/book/${encodeURIComponent(demoSlug)}/read`;
          }
        } catch (err) {
          showToast(err?.message || "Could not install sample book.", "error");
          installingDemo = false;
          if (!disposed) paint();
        }
      });

      host.querySelectorAll("[data-card-repair]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const targetSlug = btn.getAttribute("data-card-repair");
          if (!targetSlug) return;
          store.setSelectedSlug(targetSlug);
          window.location.hash = `#/simple/book/${encodeURIComponent(targetSlug)}/translate?repair=1`;
        });
      });

      host.querySelector("#sm-toggle-paste-btn")?.addEventListener("click", () => {
        showPaste = !showPaste;
        paint();
      });

      const dropzone = host.querySelector("#sm-dropzone");
      const fileInput = host.querySelector("#sm-file-input");

      const handleChosenFile = (file) => {
        if (!file) return;
        selectedFile = file;
        fileTitle = titleFromFilename(file.name) || "My Novel";
        paint();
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
      dropzone?.addEventListener("dragleave", () => dropzone.classList.remove("drag-over"));
      dropzone?.addEventListener("drop", (e) => {
        e.preventDefault();
        dropzone.classList.remove("drag-over");
        const f = e.dataTransfer?.files?.[0];
        if (f) handleChosenFile(f);
      });
      fileInput?.addEventListener("change", (e) => {
        const f = e.target.files?.[0];
        if (f) handleChosenFile(f);
      });

      host.querySelector("#sm-file-title")?.addEventListener("input", (e) => {
        fileTitle = e.target.value;
      });
      host.querySelector("#sm-file-lang")?.addEventListener("change", (e) => {
        fileLang = e.target.value || "auto";
      });

      host.querySelector("#sm-import-file-btn")?.addEventListener("click", async () => {
        if (!selectedFile || importing) return;
        const cbzUpload = isCbzFile(selectedFile);
        importing = true;
        paint();
        try {
          const cleanTitle = fileTitle.trim() || titleFromFilename(selectedFile.name) || "My Novel";
          const slug = deriveSlug(cleanTitle, selectedFile.name);
          let res;
          if (cbzUpload) {
            showToast("Running Vision OCR on CBZ pages… this may take a moment.", "info");
            const ocrQs = new URLSearchParams({
              slug,
              source_lang: fileLang || "auto",
              mode: "novel_page",
            });
            const defaultProv = String(provData?.defaultProvider || "").trim().toLowerCase();
            if (
              defaultProv &&
              ["gemini", "anthropic", "openai", "deepseek"].includes(defaultProv) &&
              provData?.providers?.[defaultProv]?.configured
            ) {
              ocrQs.set("provider", defaultProv);
            }
            res = await apiUpload(`/api/ocr/import?${ocrQs.toString()}`, selectedFile);
          } else {
            const qs = new URLSearchParams({
              source_lang: fileLang || "auto",
              register_catalog: "1",
              slug,
              en_title: cleanTitle,
            });
            res = await apiUpload(`/api/acquire/import?${qs.toString()}`, selectedFile);
          }
          const finalSlug = String(res?.slug || slug);
          store.setSelectedSlug(finalSlug);
          await store.refreshDashboard().catch(() => {});
          if (cbzUpload) {
            const pageCount = Number(res?.page_count || 0);
            const charCount = Number(res?.total_chars || 0);
            showToast(
              `OCR imported "${cleanTitle}" (${formatNumber(pageCount)} page${pageCount === 1 ? "" : "s"}, ${formatNumber(charCount)} chars).`,
              "success"
            );
          } else {
            showToast(`Added "${cleanTitle}".`, "success");
          }
          if (!disposed) {
            window.location.hash = `#/simple/book/${encodeURIComponent(finalSlug)}/translate`;
          }
        } catch (err) {
          showToast(
            err?.message || (cbzUpload ? "Vision OCR import failed." : "Could not add book."),
            "error"
          );
          importing = false;
          if (!disposed) paint();
        }
      });

      host.querySelector("#sm-paste-title")?.addEventListener("input", (e) => {
        pasteTitle = e.target.value;
      });
      host.querySelector("#sm-paste-lang")?.addEventListener("change", (e) => {
        pasteLang = e.target.value || "auto";
      });
      host.querySelector("#sm-paste-text")?.addEventListener("input", (e) => {
        pasteText = e.target.value;
      });

      host.querySelector("#sm-import-paste-btn")?.addEventListener("click", async () => {
        const text = pasteText.trim();
        if (!text) {
          showToast("Paste some chapter text first.", "warning");
          return;
        }
        if (importing) return;
        importing = true;
        paint();
        try {
          const cleanTitle = pasteTitle.trim() || "Pasted Novel";
          const slug = deriveSlug(cleanTitle, "pasted_novel");
          const res = await apiPost("/api/acquire/import", {
            mode: "paste",
            slug,
            text,
            en_title: cleanTitle,
            source_lang: pasteLang || "auto",
            register_catalog: true,
          });
          const finalSlug = String(res?.slug || slug);
          store.setSelectedSlug(finalSlug);
          await store.refreshDashboard().catch(() => {});
          showToast(`Added "${cleanTitle}".`, "success");
          if (!disposed) {
            window.location.hash = `#/simple/book/${encodeURIComponent(finalSlug)}/translate`;
          }
        } catch (err) {
          showToast(err?.message || "Could not import pasted text.", "error");
          importing = false;
          if (!disposed) paint();
        }
      });

      host.querySelectorAll("[data-sm-filter]").forEach((btn) => {
        btn.addEventListener("click", () => {
          statusFilter = btn.getAttribute("data-sm-filter") || "all";
          paint();
        });
      });

      host.querySelector("#sm-sort-select")?.addEventListener("change", (e) => {
        sortBy = e.target.value || "title";
        paint();
      });

      const searchEl = host.querySelector("#sm-book-search");
      searchEl?.addEventListener("input", (e) => {
        const pos = e.target.selectionStart;
        searchQuery = e.target.value;
        paint();
        const nextInput = host.querySelector("#sm-book-search");
        if (nextInput) {
          nextInput.focus();
          if (typeof pos === "number") nextInput.setSelectionRange(pos, pos);
        }
      });

      host.querySelector("#sm-open-books-folder-btn")?.addEventListener("click", () => {
        openLocalFolder({ target: "work" });
      });

      host.querySelectorAll("[data-card-cover]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const slug = btn.getAttribute("data-card-cover");
          const title = btn.getAttribute("data-card-title") || slug;
          if (slug) {
            openCoverAndExportModal(slug, { en_title: title }, () => {
              if (!disposed) paint();
            });
          }
        });
      });

      host.querySelectorAll("[data-card-epub]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const slug = btn.getAttribute("data-card-epub");
          if (slug) exportAndDownload(slug, "epub", btn);
        });
      });

      host.querySelectorAll("[data-card-delete]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const slug = btn.getAttribute("data-card-delete");
          if (!slug) return;
          const title = btn.getAttribute("data-card-title") || slug;
          showModal({
            title: "Delete Book",
            bodyHtml: `
              <div style="display:flex; flex-direction:column; gap:12px;">
                <p style="margin:0; font-size:0.9rem;">
                  Permanently delete <strong>${escapeHtml(title)}</strong> <span class="text-muted">(${escapeHtml(slug)})</span>?
                </p>
                <p class="text-muted" style="margin:0; font-size:0.82rem;">
                  This removes the book from your library and deletes its local Story Bible, chapter files, translations, cover, and exported EPUB/HTML/audio files. This cannot be undone.
                </p>
                <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                  <button type="button" class="btn btn-secondary btn-sm" id="sm-del-cancel-btn">Cancel</button>
                  <button type="button" class="btn btn-danger btn-sm" id="sm-del-confirm-btn">Delete Book Permanently</button>
                </div>
              </div>
            `,
            onMount: (modalEl) => {
              modalEl.querySelector("#sm-del-cancel-btn")?.addEventListener("click", () => {
                closeModal();
              });
              const confirmBtn = modalEl.querySelector("#sm-del-confirm-btn");
              confirmBtn?.addEventListener("click", async () => {
                confirmBtn.disabled = true;
                confirmBtn.textContent = "Deleting...";
                try {
                  await apiDelete(`/api/books/${encodeURIComponent(slug)}`);
                  if (store.getSelectedSlug() === slug) {
                    store.setSelectedSlug("");
                  }
                  await removeOfflineBook(slug).catch(() => {});
                  try {
                    window.localStorage.removeItem(`lorelock.simple.ch.${slug}`);
                    const scrollPrefix = `lorelock.reader.scroll.${slug}.`;
                    const keysToRemove = [];
                    for (let i = 0; i < window.localStorage.length; i += 1) {
                      const key = window.localStorage.key(i);
                      if (key && key.startsWith(scrollPrefix)) {
                        keysToRemove.push(key);
                      }
                    }
                    for (const key of keysToRemove) {
                      window.localStorage.removeItem(key);
                    }
                  } catch {
                    // ignore
                  }
                  closeModal();
                  await store.refreshDashboard();
                  showToast(`Deleted "${title}".`, "success");
                } catch (err) {
                  showToast(err?.message || "Could not delete book.", "error");
                  confirmBtn.disabled = false;
                  confirmBtn.textContent = "Delete Book Permanently";
                }
              });
            },
          });
        });
      });
    };

    paint();

    const onHomeFocusOut = () => {
      if (!pendingHomePaint || disposed || importing) return;
      if (homeFocusFlushTimer) window.clearTimeout(homeFocusFlushTimer);
      homeFocusFlushTimer = window.setTimeout(() => {
        homeFocusFlushTimer = null;
        if (!disposed && pendingHomePaint && !importing && !isFocusedInHomeForm()) {
          paint();
        }
      }, 250);
    };
    host.addEventListener("focusout", onHomeFocusOut);
    extraCleanup = () => {
      if (homeFocusFlushTimer) {
        window.clearTimeout(homeFocusFlushTimer);
        homeFocusFlushTimer = null;
      }
      host.removeEventListener("focusout", onHomeFocusOut);
    };

    storeUnsub = store.subscribe((nextState) => {
      if (disposed) return;
      const { books, activeBySlug, booksSnap, jobsSnap } = computeHomeSnapshots(nextState);
      const booksChanged = booksSnap !== lastBooksSnap;
      const jobsChanged = jobsSnap !== lastJobsSnap;
      if (!booksChanged && !jobsChanged) return;

      if (importing || isFocusedInHomeForm()) {
        if (jobsChanged || booksChanged) {
          updateJobStatusBadgesOnly(books, activeBySlug);
          lastJobsSnap = jobsSnap;
        }
        if (booksChanged) {
          pendingHomePaint = true;
        }
        return;
      }

      if (!booksChanged && jobsChanged) {
        updateJobStatusBadgesOnly(books, activeBySlug);
        lastJobsSnap = jobsSnap;
        return;
      }

      paint();
    });
  }

  // =========================================================================
  // BOOK WORKSPACE: Translate & Export | Read | Names & Glossary
  // =========================================================================
  async function renderBookWorkspace(host, slug, requestedSubtab, routeParams = {}) {
    host.innerHTML = `<div class="card" style="padding:24px; text-align:center;">Loading book…</div>`;

    let bookDetail = null;
    let provData = {
      providers: {
        gemini: { configured: false, masked: "" },
        anthropic: { configured: false, masked: "" },
        deepseek: { configured: false, masked: "" },
        openai: { configured: false, masked: "" },
        openrouter: { configured: false, masked: "" },
      },
      defaultProvider: "gemini",
    };

    const [detailRes, provRes] = await Promise.allSettled([
      apiGet(`/api/books/${encodeURIComponent(slug)}`),
      apiGet("/api/settings/providers"),
    ]);
    if (disposed) return;

    if (detailRes.status === "fulfilled" && detailRes.value) {
      bookDetail = detailRes.value;
    } else {
      const fallback = normalizeDashboardBooks(store.getState().dashboard).find((b) => b.slug === slug);
      bookDetail = fallback
        ? {
            slug: fallback.slug,
            en_title: fallback.enTitle,
            zh_title: fallback.zhTitle,
            chapters_count: fallback.chaptersCount,
            has_translated: fallback.hasTranslated,
            status: fallback.status,
          }
        : { slug, en_title: slug };
    }

    if (provRes.status === "fulfilled" && provRes.value) {
      provData = normalizeProviders(provRes.value);
      syncKeysIndicator(provData.providers);
    }

    const hasTranslated = Boolean(
      bookDetail.has_translated ||
        bookDetail.artifacts?.has_translated ||
        String(bookDetail.status || "").toUpperCase() === "COMPLETED" ||
        Number(bookDetail.english_words || 0) > 0
    );

    const normSub = String(requestedSubtab || "").toLowerCase();
    const activeTab =
      normSub === "read" || normSub === "glossary" || normSub === "translate"
        ? normSub
        : hasTranslated
        ? "read"
        : "translate";

    const meta = bookDetail.meta || {};
    const bookTitle = bookDetail.en_title || meta.en_title || slug;
    const origTitle = bookDetail.zh_title || meta.zh_title || "";
    const chCount = Number(bookDetail.chapters_count ?? bookDetail.chapter_count ?? 0);
    const slugEnc = encodeURIComponent(slug);

    host.innerHTML = `
      <div class="sm-stack">
        <div class="sm-book-header">
          <div class="sm-book-header-left">
            <a href="#/simple" class="btn btn-secondary btn-sm">← My Books</a>
            <div>
              <div class="sm-book-header-title">
                ${escapeHtml(bookTitle)}
                ${origTitle ? `<span class="text-muted" style="font-weight:400; font-size:14px;">(${escapeHtml(origTitle)})</span>` : ""}
              </div>
              <div class="sm-book-header-sub">
                ${chCount > 0 ? `${formatNumber(chCount)} chapters` : "Imported manuscript"}
              </div>
            </div>
          </div>

          <div class="sm-tabs" role="tablist" aria-label="Book sections">
            <a href="#/simple/book/${slugEnc}/translate" class="sm-tab-btn ${activeTab === "translate" ? "active" : ""}">Translate &amp; Export</a>
            <a href="#/simple/book/${slugEnc}/read" class="sm-tab-btn ${activeTab === "read" ? "active" : ""}">Read</a>
            <a href="#/simple/book/${slugEnc}/glossary" class="sm-tab-btn ${activeTab === "glossary" ? "active" : ""}">Names &amp; Glossary</a>
            <button type="button" class="btn btn-secondary btn-sm" id="sm-append-chapters-btn" title="Append new chapters to this ongoing book">+ Add Chapters</button>
          </div>
        </div>

        <div id="sm-workspace-body"></div>
      </div>
    `;

    host.querySelector("#sm-append-chapters-btn")?.addEventListener("click", () => {
      openAppendChaptersModal(slug, bookTitle, async (res) => {
        if (disposed) return;
        const subEl = host.querySelector(".sm-book-header-sub");
        if (subEl && Number(res?.total_chapters || 0) > 0) {
          subEl.textContent = `${formatNumber(Number(res.total_chapters))} chapters`;
        }
        if (Number(res?.added_chapters || 0) > 0) {
          await renderBookWorkspace(host, slug, activeTab);
        }
      });
    });

    const bodyEl = host.querySelector("#sm-workspace-body");
    if (!bodyEl) return;

    if (activeTab === "read") {
      await renderReadTab(bodyEl, slug, bookDetail);
    } else if (activeTab === "glossary") {
      await renderGlossaryTab(bodyEl, slug, bookDetail, provData);
    } else {
      await renderTranslateTab(bodyEl, slug, bookDetail, provData, {
        autoRepair: String(routeParams?.repair || "") === "1",
      });
    }
  }

  // =========================================================================
  // SUBTAB 1: Translate & Export
  // =========================================================================
  async function renderTranslateTab(bodyEl, slug, bookDetail, provData, opts = {}) {
    let selectedProvider = provData.defaultProvider || "gemini";
    let selectedModel =
      SIMPLE_PROVIDERS.find((p) => p.id === selectedProvider)?.models[0]?.id || "gemini-3.8-flash";
    let targetLang = "en";
    let batchMode = true;
    let maxCostUsd = "";

    let estimateLoading = false;
    let estimateCost = null;
    let estimateErr = "";

    let boilerplateCandidates = [];
    const selectedBoilerplate = new Set();
    let removingBoilerplate = false;

    let activeJobId = "";
    let jobStatus = "";
    let jobLogs = [];
    let currentStep = 0; // 0=idle, 1=prepare, 2=names, 3=translate, 4=export, 5=done, -1=failed

    let bookHasTranslated = Boolean(
      bookDetail.has_translated ||
        bookDetail.artifacts?.has_translated ||
        String(bookDetail.status || "").toUpperCase() === "COMPLETED" ||
        Number(bookDetail.english_words || 0) > 0
    );
    const bookNeedsRepair = Boolean(
      String(bookDetail?.status || "").toUpperCase() === "FAILED" ||
        String(bookDetail?.audit?.status || "").toUpperCase() === "FAIL" ||
        Number(bookDetail?.audit?.critical_issues || 0) > 0 ||
        Number(bookDetail?.flagged_count || 0) > 0
    );

    const existingJob = (store.getState().jobs || []).find(
      (j) => j.slug === slug && isJobActive(j)
    );

    const inferStepFromLine = (line) => {
      const lower = String(line || "").toLowerCase();
      if (lower.includes("export") || lower.includes("epub") || lower.includes("stage 4")) {
        currentStep = Math.max(currentStep, 4);
      } else if (
        lower.includes("pass 2") ||
        lower.includes("translat") ||
        lower.includes("chapter")
      ) {
        currentStep = Math.max(currentStep, 3);
      } else if (lower.includes("bible") || lower.includes("pass 1") || lower.includes("character")) {
        currentStep = Math.max(currentStep, 2);
      } else if (lower.includes("ingest") || lower.includes("split") || lower.includes("prepar")) {
        currentStep = Math.max(currentStep, 1);
      }
    };

    const attachToJob = (jobId) => {
      closeStream();
      activeJobId = jobId;
      jobStatus = "RUNNING";
      if (currentStep < 1) currentStep = 1;
      paint();

      let sseErrorCount = 0;
      let checkingStatus = false;

      const handleTerminalSuccess = async () => {
        currentStep = 5;
        jobStatus = "COMPLETED";
        bookHasTranslated = true;
        closeStream();
        await store.refreshDashboard().catch(() => {});
        await store.refreshJobs().catch(() => {});
        showToast("Translation complete! Ready to read and download.", "success");
        if (!disposed) paint();
      };

      const handleTerminalFailure = async (msg) => {
        currentStep = -1;
        jobStatus = "FAILED";
        closeStream();
        await store.refreshJobs().catch(() => {});
        showToast(
          msg || "Translation stopped with an error. Check the technical log below.",
          "error"
        );
        if (!disposed) paint();
      };

      activeStream = streamJob(
        jobId,
        (logPayload) => {
          if (disposed) return;
          sseErrorCount = 0;
          const line =
            typeof logPayload === "string"
              ? logPayload
              : logPayload?.line || logPayload?.message || "";
          if (line) {
            jobLogs.push(line);
            if (jobLogs.length > 200) jobLogs = jobLogs.slice(-200);
            inferStepFromLine(line);
            updateProgressUi();
          }
        },
        async (statusPayload) => {
          if (disposed) return;
          sseErrorCount = 0;
          const nextStatus = String(statusPayload?.status || statusPayload || "").toUpperCase();
          jobStatus = nextStatus;
          if (isJobTerminalSuccess(nextStatus)) {
            await handleTerminalSuccess();
          } else if (isJobTerminalFailure(nextStatus)) {
            await handleTerminalFailure();
          } else {
            updateProgressUi();
          }
        },
        async (_errEvent, source) => {
          if (disposed || activeJobId !== jobId || checkingStatus) return;
          checkingStatus = true;
          sseErrorCount += 1;
          try {
            const jobInfo = await apiGet(`/api/jobs/${encodeURIComponent(jobId)}`);
            if (disposed || activeJobId !== jobId) return;
            const latestStatus = String(
              jobInfo?.status || jobInfo?.job?.status || ""
            ).toUpperCase();
            if (latestStatus) {
              jobStatus = latestStatus;
              if (isJobTerminalSuccess(latestStatus)) {
                await handleTerminalSuccess();
                return;
              }
              if (isJobTerminalFailure(latestStatus)) {
                await handleTerminalFailure();
                return;
              }
            }
            const isClosed =
              typeof EventSource !== "undefined" && source?.readyState === EventSource.CLOSED;
            if (isClosed || sseErrorCount >= 3) {
              closeStream();
              activeJobId = "";
              jobStatus = "";
              currentStep = 0;
              await store.refreshJobs().catch(() => {});
              showToast(
                "Lost live progress stream. The job may still be running in the background — refresh or check Jobs.",
                "warning"
              );
              if (!disposed) paint();
            }
          } catch {
            if (disposed || activeJobId !== jobId) return;
            const isClosed =
              typeof EventSource !== "undefined" && source?.readyState === EventSource.CLOSED;
            if (isClosed || sseErrorCount >= 2) {
              closeStream();
              activeJobId = "";
              jobStatus = "";
              currentStep = -1;
              showToast(
                "Lost connection to the LoreLock server while streaming job progress.",
                "error"
              );
              if (!disposed) paint();
            }
          } finally {
            checkingStatus = false;
          }
        }
      );
    };

    const runEstimate = async () => {
      estimateLoading = true;
      estimateErr = "";
      updateEstimateUi();
      try {
        const res = await apiPost("/api/estimate", {
          slug,
          provider: selectedProvider,
          pass2_model: selectedModel,
          batch: Boolean(batchMode),
          service_tier: batchMode ? "flex" : "standard",
          compare_all: false,
        });
        if (disposed) return;
        const est = res?.estimate || res?.current || res || {};
        const costs = est.costs_usd || {};
        const pass1 = Number(costs.pass1 ?? est.pass1_usd ?? 0);
        const pass2 = Number(costs.pass2 ?? est.pass2_usd ?? 0);
        const total = Number(costs.total ?? est.total_usd ?? pass1 + pass2);
        estimateCost = { pass1, pass2, total };
      } catch (err) {
        if (disposed) return;
        estimateCost = null;
        estimateErr = err?.message || "Cost estimate unavailable before chapter prep.";
      } finally {
        if (!disposed) {
          estimateLoading = false;
          updateEstimateUi();
        }
      }
    };

    const updateEstimateUi = () => {
      const box = bodyEl.querySelector("#sm-cost-box");
      if (!box) return;
      if (estimateLoading) {
        box.innerHTML = `<span class="text-secondary">Estimating cost…</span>`;
        return;
      }
      if (estimateCost) {
        box.innerHTML = `
          <div>
            <div class="sm-cost-label">Estimated Cost</div>
            <div class="sm-cost-breakdown">
              Names &amp; Glossary: ${escapeHtml(formatUsd(estimateCost.pass1))} · Chapters: ${escapeHtml(formatUsd(estimateCost.pass2))}
            </div>
          </div>
          <div class="sm-cost-value">~${escapeHtml(formatUsd(estimateCost.total))}</div>
        `;
        return;
      }
      box.innerHTML = `
        <span class="text-muted" style="font-size:13px;">
          ${escapeHtml(estimateErr || "Estimate will calculate once chapters are ready.")}
        </span>
      `;
    };

    const loadBoilerplate = async () => {
      try {
        const res = await apiGet(`/api/books/${encodeURIComponent(slug)}/boilerplate`);
        if (disposed) return;
        boilerplateCandidates = Array.isArray(res?.candidates) ? res.candidates : [];
        const validSet = new Set(boilerplateCandidates.map((c) => c.line));
        for (const existing of [...selectedBoilerplate]) {
          if (!validSet.has(existing)) selectedBoilerplate.delete(existing);
        }
        updateBoilerplateUi();
      } catch {
        // ignore if chapters not ingested yet
      }
    };

    const updateBoilerplateUi = () => {
      const hostBox = bodyEl.querySelector("#sm-boilerplate-wrap");
      if (!hostBox) return;
      if (!boilerplateCandidates.length) {
        hostBox.innerHTML = "";
        return;
      }
      hostBox.innerHTML = `
        <section class="sm-panel" style="margin-top:16px;">
          <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap;">
            <div>
              <h2 class="sm-panel-title" style="margin-bottom:4px;">Repeated Lines Detected (Review &amp; Accept to Remove)</h2>
              <p class="text-muted" style="margin:0; font-size:13px;">
                LoreLock noticed lines repeating across multiple chapters (such as PDF running headers/footers or site banners). Nothing is removed automatically — tick the lines you want stripped and click Remove Selected.
              </p>
            </div>
            <button
              type="button"
              class="btn btn-primary btn-sm"
              id="sm-bp-remove-btn"
              ${removingBoilerplate || selectedBoilerplate.size === 0 ? "disabled" : ""}
            >
              ${removingBoilerplate ? "Removing…" : `Remove Selected (${selectedBoilerplate.size})`}
            </button>
          </div>
          <div class="sm-stack" style="gap:8px; margin-top:12px; max-height:240px; overflow-y:auto;">
            ${boilerplateCandidates
              .map((item, idx) => {
                const checked = selectedBoilerplate.has(item.line) ? "checked" : "";
                return `
                  <label class="sm-checkbox-row" style="justify-content:space-between; padding:8px 10px; border:1px solid var(--border-subtle); border-radius:8px; background:var(--bg-elevated, rgba(255,255,255,0.02));">
                    <span style="display:flex; align-items:flex-start; gap:8px; min-width:0; flex:1;">
                      <input type="checkbox" class="sm-bp-check" data-bp-idx="${idx}" ${checked} />
                      <code style="font-size:12px; word-break:break-word; white-space:pre-wrap;">${escapeHtml(item.line)}</code>
                    </span>
                    <span class="badge badge-muted" style="flex-shrink:0;">in ${escapeHtml(String(item.chapter_count))} / ${escapeHtml(String(item.total_chapters))} ch</span>
                  </label>
                `;
              })
              .join("")}
          </div>
        </section>
      `;

      hostBox.querySelectorAll(".sm-bp-check").forEach((cb) => {
        cb.addEventListener("change", (e) => {
          const idx = Number(cb.getAttribute("data-bp-idx"));
          const item = boilerplateCandidates[idx];
          if (!item) return;
          if (e.target.checked) selectedBoilerplate.add(item.line);
          else selectedBoilerplate.delete(item.line);
          const btn = hostBox.querySelector("#sm-bp-remove-btn");
          if (btn) {
            btn.disabled = removingBoilerplate || selectedBoilerplate.size === 0;
            btn.textContent = `Remove Selected (${selectedBoilerplate.size})`;
          }
        });
      });

      hostBox.querySelector("#sm-bp-remove-btn")?.addEventListener("click", async () => {
        if (selectedBoilerplate.size === 0 || removingBoilerplate) return;
        removingBoilerplate = true;
        updateBoilerplateUi();
        try {
          const lines = [...selectedBoilerplate];
          const res = await apiPost(`/api/books/${encodeURIComponent(slug)}/boilerplate/remove`, { lines });
          if (disposed) return;
          selectedBoilerplate.clear();
          boilerplateCandidates = Array.isArray(res?.remaining_candidates) ? res.remaining_candidates : [];
          const stats = res?.stats || {};
          showToast(
            `Removed ${stats.removed_occurrences || 0} repeated line(s) across ${stats.chapters_modified || 0} chapter(s).`,
            "success"
          );
          runEstimate();
        } catch (err) {
          showToast(err?.message || "Failed to remove selected lines.", "error");
        } finally {
          removingBoilerplate = false;
          if (!disposed) updateBoilerplateUi();
        }
      });
    };

    const updateProgressUi = () => {
      const wrap = bodyEl.querySelector("#sm-progress-wrap");
      if (!wrap) return;
      const steps = [
        { n: 1, label: "1. Preparing chapters" },
        { n: 2, label: "2. Learning character names & terms" },
        { n: 3, label: "3. Translating chapters" },
        { n: 4, label: "4. Building EPUB & reader files" },
      ];
      wrap.innerHTML = `
        <div class="sm-progress-steps">
          ${steps
            .map((s) => {
              const isDone = currentStep === 5 || (currentStep > s.n && currentStep !== -1);
              const isActive = currentStep === s.n;
              const isFail = currentStep === -1 && s.n === 3;
              const cls = isDone ? "is-done" : isFail ? "is-fail" : isActive ? "is-active" : "";
              const icon = isDone ? "✓" : isFail ? "✕" : isActive ? "●" : "○";
              return `
                <div class="sm-step-row ${cls}">
                  <span class="sm-step-icon">${icon}</span>
                  <span>${escapeHtml(s.label)}</span>
                </div>
              `;
            })
            .join("")}
        </div>
        ${
          jobLogs.length
            ? `
              <details class="sm-log-details" ${currentStep === -1 ? "open" : ""}>
                <summary>Technical log (${jobLogs.length} lines)</summary>
                <div class="sm-log-box">${escapeHtml(jobLogs.slice(-60).join("\n"))}</div>
              </details>
            `
            : ""
        }
      `;
    };

    const paint = () => {
      if (disposed) return;
      const providerDef =
        SIMPLE_PROVIDERS.find((p) => p.id === selectedProvider) || SIMPLE_PROVIDERS[0];
      const providerHasKey = Boolean(provData.providers[selectedProvider]?.configured);
      const isRunning = Boolean(activeJobId && !isJobTerminalSuccess(jobStatus) && !isJobTerminalFailure(jobStatus));
      const slugEnc = encodeURIComponent(slug);

      bodyEl.innerHTML = `
        <div class="sm-translate-grid">
          <section class="sm-panel">
            <h2 class="sm-panel-title">1. Translation Settings</h2>

            <div class="sm-field">
              <div style="display:flex; justify-content:space-between; align-items:center;">
                <label for="sm-provider-select">AI Provider</label>
                ${
                  !providerHasKey
                    ? `<button type="button" class="btn btn-ghost btn-sm" id="sm-inline-key-btn" style="padding:2px 6px; font-size:12px; color:var(--status-warn);">+ Add API Key</button>`
                    : ""
                }
              </div>
              <select id="sm-provider-select" class="select" ${isRunning ? "disabled" : ""}>
                ${SIMPLE_PROVIDERS.map((p) => {
                  const hasKey = Boolean(provData.providers[p.id]?.configured);
                  return `<option value="${p.id}" ${selectedProvider === p.id ? "selected" : ""}>${escapeHtml(
                    p.name
                  )}${hasKey ? "" : " (no key yet)"}</option>`;
                }).join("")}
              </select>
            </div>

            <div class="sm-field">
              <label for="sm-model-select">Model &amp; Quality</label>
              <select id="sm-model-select" class="select" ${isRunning ? "disabled" : ""}>
                ${providerDef.models
                  .map(
                    (m) =>
                      `<option value="${m.id}" ${selectedModel === m.id ? "selected" : ""}>${escapeHtml(
                        m.label
                      )}</option>`
                  )
                  .join("")}
              </select>
            </div>

            <div class="sm-field">
              <label for="sm-target-lang">Translate Into</label>
              <select id="sm-target-lang" class="select" ${isRunning ? "disabled" : ""}>
                ${TARGET_LANGUAGES.map(
                  (l) =>
                    `<option value="${l.code}" ${targetLang === l.code ? "selected" : ""}>${escapeHtml(
                      l.label
                    )}</option>`
                ).join("")}
              </select>
            </div>

            <label class="sm-checkbox-row">
              <input type="checkbox" id="sm-batch-check" ${batchMode ? "checked" : ""} ${isRunning ? "disabled" : ""} />
              <span>Use Batch / Flex mode (up to 50% cheaper, may take longer)</span>
            </label>

            <div class="sm-field">
              <label for="sm-max-cost-input">Spending Safety Cap (USD, optional)</label>
              <input
                type="number"
                id="sm-max-cost-input"
                class="input"
                min="0.01"
                step="0.25"
                placeholder="No limit (e.g. 2.00)"
                value="${escapeHtml(maxCostUsd)}"
                ${isRunning ? "disabled" : ""}
              />
              <span class="text-muted" style="font-size:12px;">If set, LoreLock pauses cleanly once this run hits your dollar cap so you never overspend.</span>
            </div>

            <div class="sm-cost-box" id="sm-cost-box"></div>
          </section>

          <section class="sm-panel">
            <h2 class="sm-panel-title">2. Translate &amp; Download</h2>

            <button
              type="button"
              class="btn btn-primary sm-cta-btn"
              id="sm-start-translate-btn"
              ${isRunning ? "disabled" : ""}
            >
              ${
                isRunning
                  ? "Translating Book…"
                  : bookHasTranslated
                  ? "Resume / Re-translate Book"
                  : "Translate Book Now"
              }
            </button>

            ${
              bookHasTranslated || bookNeedsRepair || opts?.autoRepair
                ? `
                  <button
                    type="button"
                    class="btn ${bookNeedsRepair || opts?.autoRepair ? "btn-primary" : "btn-secondary"} btn-sm"
                    id="sm-start-repair-btn"
                    style="width:100%; justify-content:center;"
                    ${isRunning ? "disabled" : ""}
                  >
                    🔧 1-Click Repair Flagged Chapters
                  </button>
                `
                : ""
            }

            <div id="sm-progress-wrap"></div>

            ${
              bookHasTranslated
                ? `
                  <div style="border-top:1px solid var(--border-subtle); padding-top:14px; display:flex; flex-direction:column; gap:10px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                      <strong style="font-size:14px;">Read or Download</strong>
                      <div style="display:flex; gap:6px; flex-wrap:wrap;">
                        <button type="button" class="btn btn-secondary btn-sm" id="sm-open-book-folder-btn">Open Book Folder</button>
                        <a href="#/simple/book/${slugEnc}/read" class="btn btn-primary btn-sm">Open Reader →</a>
                      </div>
                    </div>
                    <div class="sm-download-row">
                      <button type="button" class="btn btn-secondary btn-sm" id="sm-change-cover-btn">Change Cover / First Page</button>
                      <button type="button" class="btn btn-secondary btn-sm" data-sm-dl="epub">Download EPUB</button>
                      <button type="button" class="btn btn-secondary btn-sm" id="sm-dl-bilingual-epub">Bilingual EPUB</button>
                      <button type="button" class="btn btn-secondary btn-sm" id="sm-dl-anki">Anki Flashcards (.tsv)</button>
                      <button type="button" class="btn btn-secondary btn-sm" data-sm-dl="html">Download HTML</button>
                      <button type="button" class="btn btn-secondary btn-sm" data-sm-dl="bilingual_html">Bilingual HTML</button>
                    </div>
                  </div>
                `
                : `
                  <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                    <p class="text-muted" style="margin:0; font-size:13px;">
                      Once translation finishes, you can read right in the app or download an EPUB.
                    </p>
                    <button type="button" class="btn btn-ghost btn-sm" id="sm-open-book-folder-btn">Open Book Folder</button>
                  </div>
                `
            }
          </section>
        </div>
        <div id="sm-boilerplate-wrap"></div>
      `;

      updateEstimateUi();
      updateBoilerplateUi();
      if (currentStep !== 0 || jobLogs.length > 0) {
        updateProgressUi();
      }

      bodyEl.querySelector("#sm-inline-key-btn")?.addEventListener("click", () => {
        openSimpleApiKeysModal((next) => {
          provData = next;
          paint();
        });
      });

      bodyEl.querySelector("#sm-provider-select")?.addEventListener("change", (e) => {
        selectedProvider = e.target.value;
        const pDef = SIMPLE_PROVIDERS.find((p) => p.id === selectedProvider);
        selectedModel = pDef?.models[0]?.id || "";
        paint();
        runEstimate();
      });

      bodyEl.querySelector("#sm-model-select")?.addEventListener("change", (e) => {
        selectedModel = e.target.value;
        runEstimate();
      });

      bodyEl.querySelector("#sm-target-lang")?.addEventListener("change", (e) => {
        targetLang = e.target.value || "en";
      });

      bodyEl.querySelector("#sm-batch-check")?.addEventListener("change", (e) => {
        batchMode = Boolean(e.target.checked);
        runEstimate();
      });

      bodyEl.querySelector("#sm-max-cost-input")?.addEventListener("input", (e) => {
        maxCostUsd = String(e.target.value || "").trim();
      });

      bodyEl.querySelector("#sm-start-translate-btn")?.addEventListener("click", async () => {
        if (!provData.providers[selectedProvider]?.configured) {
          showToast(`Please add your ${selectedProvider} API key first.`, "warning");
          openSimpleApiKeysModal((next) => {
            provData = next;
            paint();
          });
          return;
        }
        try {
          jobLogs = [];
          currentStep = 1;
          const jobPayload = {
            type: "factory",
            slug,
            provider: selectedProvider,
            model: selectedModel,
            source_lang: "auto",
            target_lang: targetLang,
            batch: Boolean(batchMode),
            service_tier: batchMode ? "flex" : "standard",
            auto_cover: true,
            workers: 4,
          };
          const parsedCap = Number(maxCostUsd);
          if (maxCostUsd && Number.isFinite(parsedCap) && parsedCap > 0) {
            jobPayload.max_cost = parsedCap;
          }
          const res = await apiPost("/api/jobs", jobPayload);
          const jobId = res?.id || res?.job_id || res?.job?.id;
          if (!jobId) {
            showToast("Translation started.", "success");
            return;
          }
          attachToJob(jobId);
        } catch (err) {
          currentStep = 0;
          showToast(err?.message || "Could not start translation.", "error");
          paint();
        }
      });

      const launchRepairJob = async () => {
        if (!provData.providers[selectedProvider]?.configured) {
          showToast(`Please add your ${selectedProvider} API key first.`, "warning");
          openSimpleApiKeysModal((next) => {
            provData = next;
            paint();
          });
          return;
        }
        try {
          jobLogs = [];
          currentStep = 3;
          const repairPayload = {
            type: "repair",
            slug,
            provider: selectedProvider,
            model: selectedModel,
            target_lang: targetLang,
            repair_critical: true,
            workers: 4,
          };
          const parsedCap = Number(maxCostUsd);
          if (maxCostUsd && Number.isFinite(parsedCap) && parsedCap > 0) {
            repairPayload.max_cost = parsedCap;
          }
          const res = await apiPost("/api/jobs", repairPayload);
          const jobId = res?.id || res?.job_id || res?.job?.id;
          if (!jobId) {
            showToast("Repair job started.", "success");
            return;
          }
          attachToJob(jobId);
        } catch (err) {
          currentStep = 0;
          showToast(err?.message || "Could not start repair job.", "error");
          paint();
        }
      };

      bodyEl.querySelector("#sm-start-repair-btn")?.addEventListener("click", launchRepairJob);

      bodyEl.querySelector("#sm-open-book-folder-btn")?.addEventListener("click", () => {
        openLocalFolder({ slug });
      });

      bodyEl.querySelector("#sm-change-cover-btn")?.addEventListener("click", () => {
        const meta = bookDetail?.meta || {};
        openCoverAndExportModal(slug, {
          en_title: bookDetail?.en_title || meta.en_title || slug,
          author: bookDetail?.author || meta.author || "Unknown",
        });
      });

      bodyEl.querySelector("#sm-dl-bilingual-epub")?.addEventListener("click", () => {
        const title = bookDetail?.en_title || bookDetail?.meta?.en_title || slug;
        openBilingualEpubModal(slug, title);
      });

      bodyEl.querySelector("#sm-dl-anki")?.addEventListener("click", () => {
        triggerFileDownload(
          `/api/books/${encodeURIComponent(slug)}/export/anki`,
          `${slug}_anki.tsv`
        );
        showToast("Downloading Anki Flashcards (.tsv)…", "success");
      });

      bodyEl.querySelectorAll("[data-sm-dl]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const fmt = btn.getAttribute("data-sm-dl");
          if (fmt) exportAndDownload(slug, fmt, btn);
        });
      });
    };

    paint();
    runEstimate();
    loadBoilerplate();
    const activeId = existingJob?.job_id || existingJob?.id;
    if (activeId) {
      attachToJob(activeId);
    } else if (opts?.autoRepair) {
      // Clear query param cleanly so reloads do not auto-retrigger
      const cleanHash = `#/simple/book/${encodeURIComponent(slug)}/translate`;
      if (window.location.hash !== cleanHash) {
        window.history.replaceState(null, "", cleanHash);
      }
      if (provData.providers[selectedProvider]?.configured) {
        bodyEl.querySelector("#sm-start-repair-btn")?.click();
      } else {
        showToast("Add an AI API key to run 1-Click Repair.", "info");
      }
    }
  }

  // =========================================================================
  // SUBTAB 2: Read (Clean Single-Column + Side-by-Side + Simple Edit)
  // =========================================================================
  async function renderReadTab(bodyEl, slug, bookDetail = null) {
    bodyEl.innerHTML = `<div class="card" style="padding:24px; text-align:center;">Loading chapters…</div>`;

    let chapters = [];
    let totalChapters = 0;
    let readingFromOffline = false;
    let isOfflineCached = await isBookOffline(slug).catch(() => false);
    let offlineSaving = false;
    const chapterCache = new Map();
    const SIMPLE_CACHE_MAX = 15;
    const tooltipCache = new Map();
    let glossaryTerms = [];

    const formatSimpleChapterOption = (c, activeIdx) => {
      const idx = Number(c.index);
      const label = c.en_title
        ? `Ch ${idx}: ${c.en_title}`
        : c.source_title
        ? `Ch ${idx}: ${c.source_title}`
        : `Chapter ${idx}`;
      return `<option value="${idx}" ${idx === Number(activeIdx) ? "selected" : ""}>${escapeHtml(label)}</option>`;
    };

    const renderSimpleChapterOptionsHtml = (chaptersList, activeIdx) => {
      const WINDOW_THRESHOLD = 600;
      const WINDOW_RADIUS = 250;
      if (chaptersList.length <= WINDOW_THRESHOLD) {
        return chaptersList.map((c) => formatSimpleChapterOption(c, activeIdx)).join("");
      }
      let anchor = chaptersList.findIndex((c) => Number(c.index) === Number(activeIdx));
      if (anchor < 0) anchor = 0;
      const start = Math.max(0, anchor - WINDOW_RADIUS);
      const end = Math.min(chaptersList.length - 1, anchor + WINDOW_RADIUS);
      const parts = [];
      if (start > 0) {
        parts.push(formatSimpleChapterOption(chaptersList[0], activeIdx));
        if (start > 1) {
          parts.push(`<option value="" disabled>&hellip; ${start - 1} earlier chapters &hellip;</option>`);
        }
      }
      for (let i = start; i <= end; i += 1) {
        parts.push(formatSimpleChapterOption(chaptersList[i], activeIdx));
      }
      if (end < chaptersList.length - 1) {
        const skippedAfter = chaptersList.length - 2 - end;
        if (skippedAfter > 0) {
          parts.push(`<option value="" disabled>&hellip; ${skippedAfter} more chapters &hellip;</option>`);
        }
        parts.push(formatSimpleChapterOption(chaptersList[chaptersList.length - 1], activeIdx));
      }
      return parts.join("");
    };

    try {
      const pageSize = 2000;
      const firstPage = await apiGet(`/api/books/${encodeURIComponent(slug)}/chapters?page=1&page_size=${pageSize}`);
      if (disposed) return;
      chapters = Array.isArray(firstPage?.chapters) ? [...firstPage.chapters] : [];
      const total = Number(firstPage?.total || chapters.length);
      totalChapters = total;
      if (chapters.length < total) {
        const totalPages = Math.min(25, Math.ceil(total / pageSize));
        const pageReqs = [];
        for (let p = 2; p <= totalPages; p += 1) {
          pageReqs.push(apiGet(`/api/books/${encodeURIComponent(slug)}/chapters?page=${p}&page_size=${pageSize}`));
        }
        Promise.all(pageReqs)
          .then((pages) => {
            if (disposed) return;
            for (const nextPage of pages) {
              const batch = Array.isArray(nextPage?.chapters) ? nextPage.chapters : [];
              if (batch.length) chapters.push(...batch);
            }
            const sel = bodyEl.querySelector("#sm-ch-select");
            if (sel) {
              sel.innerHTML = renderSimpleChapterOptionsHtml(chapters, currentIndex);
            }
          })
          .catch(() => {});
      }
    } catch {
      const offlineBook = await getOfflineBook(slug).catch(() => null);
      if (offlineBook && Array.isArray(offlineBook.chapters) && offlineBook.chapters.length > 0) {
        chapters = offlineBook.chapters;
        totalChapters = chapters.length;
        readingFromOffline = true;
        isOfflineCached = true;
        for (const ch of chapters) {
          chapterCache.set(Number(ch.index), ch);
        }
      } else {
        chapters = [];
      }
    }

    if (disposed) return;

    if (!chapters.length) {
      bodyEl.innerHTML = `
        <div class="card" style="text-align:center; padding:36px 20px;">
          <h3 style="margin-bottom:8px;">No translated chapters yet</h3>
          <p class="text-secondary" style="margin:0 0 16px;">Translate this book first, then come back here to read it.</p>
          <a href="#/simple/book/${encodeURIComponent(slug)}/translate" class="btn btn-primary">Go to Translate</a>
        </div>
      `;
      return;
    }

    let bookmarks = [];
    const loadBookmarks = async () => {
      try {
        const libRes = await apiGet("/api/library");
        if (disposed) return;
        const entries = Array.isArray(libRes?.books)
          ? libRes.books
          : Array.isArray(libRes)
          ? libRes
          : libRes?.books && typeof libRes.books === "object"
          ? Object.entries(libRes.books).map(([k, v]) => ({ slug: k, ...(v || {}) }))
          : [];
        const match = entries.find((e) => e?.slug === slug);
        const rawBms = Array.isArray(match?.bookmarks) ? match.bookmarks : [];
        bookmarks = rawBms.map((b, i) =>
          typeof b === "number" || typeof b === "string"
            ? { id: String(b), chapter_index: Number(b) }
            : {
                id: String(b?.id ?? b?.bookmark_id ?? b?.chapter_index ?? i),
                chapter_index: Number(b?.chapter_index ?? b?.chapter ?? b?.index ?? 0),
              }
        );
      } catch {
        // ignore offline library error
      }
    };

    let currentIndex = Number(chapters[0].index);
    try {
      const hasMorePages = totalChapters > chapters.length;
      const savedLocal = Number(window.localStorage.getItem(`lorelock.simple.ch.${slug}`));
      const libRes = await apiGet("/api/library").catch(() => null);
      if (disposed) return;
      const entries = Array.isArray(libRes?.books)
        ? libRes.books
        : Array.isArray(libRes)
        ? libRes
        : libRes?.books && typeof libRes.books === "object"
        ? Object.entries(libRes.books).map(([k, v]) => ({ slug: k, ...(v || {}) }))
        : [];
      const match = entries.find((e) => e?.slug === slug);
      const rawBms = Array.isArray(match?.bookmarks) ? match.bookmarks : [];
      bookmarks = rawBms.map((b, i) =>
        typeof b === "number" || typeof b === "string"
          ? { id: String(b), chapter_index: Number(b) }
          : {
              id: String(b?.id ?? b?.bookmark_id ?? b?.chapter_index ?? i),
              chapter_index: Number(b?.chapter_index ?? b?.chapter ?? b?.index ?? 0),
            }
      );

      if (
        Number.isFinite(savedLocal) &&
        savedLocal >= 1 &&
        (chapters.some((c) => Number(c.index) === savedLocal) || hasMorePages)
      ) {
        currentIndex = savedLocal;
      } else {
        const libCh = Number(match?.current_chapter);
        if (
          Number.isFinite(libCh) &&
          libCh >= 1 &&
          (chapters.some((c) => Number(c.index) === libCh) || hasMorePages)
        ) {
          currentIndex = libCh;
        }
      }
    } catch {
      // ignore
    }
    if (disposed) return;

    const ttsSupported =
      typeof window !== "undefined" &&
      "speechSynthesis" in window &&
      typeof window.SpeechSynthesisUtterance === "function";

    let sideBySide = false;
    let editMode = false;
    let fontSize = readReaderFontSize();
    let chapterData = null;
    let draftText = "";
    let saving = false;
    let ttsSpeaking = false;
    let ttsGen = 0;
    let ttsChunks = [];
    let ttsChunkIdx = 0;
    let chapterReqSeq = 0;

    const getTargetLangCode = () => {
      const rawLang =
        chapterData?.target_lang ||
        bookDetail?.target_lang ||
        bookDetail?.meta?.target_lang ||
        bookDetail?.translated_meta?.target_lang ||
        "en";
      return String(rawLang || "en").trim().replace(/_/g, "-") || "en";
    };

    const extractSpeechChunks = (text) => {
      const normalized = String(text || "")
        .replace(/\r\n/g, "\n")
        .replace(/\r/g, "\n")
        .replace(INLINE_TL_RE, "")
        .replace(/^#+\s*/gm, "")
        .replace(BOLD_RE, "$1")
        .replace(ITALIC_RE, "$1");
      const rawBlocks = normalized.split(/\n\s*\n+/);
      const chunks = [];
      for (const block of rawBlocks) {
        const cleaned = block
          .split("\n")
          .map((l) => l.trim())
          .filter((l) => l && !SCENE_BREAK_RE.test(l) && !/^_{3,}$/.test(l))
          .join(" ")
          .replace(/\s+/g, " ")
          .trim();
        if (!cleaned) continue;
        if (cleaned.length <= 280) {
          chunks.push(cleaned);
        } else {
          const sentences = cleaned.split(/(?<=[.!?。！？])\s+/);
          let cur = "";
          for (const sent of sentences) {
            const s = sent.trim();
            if (!s) continue;
            if (cur && cur.length + 1 + s.length > 280) {
              chunks.push(cur);
              cur = s;
            } else {
              cur = cur ? `${cur} ${s}` : s;
            }
          }
          if (cur) chunks.push(cur);
        }
      }
      return chunks;
    };

    const stopSimpleTts = () => {
      ttsGen += 1;
      ttsSpeaking = false;
      ttsChunks = [];
      ttsChunkIdx = 0;
      if (ttsSupported) {
        try {
          window.speechSynthesis.cancel();
        } catch {
          // ignore
        }
      }
      const ttsBtn = bodyEl.querySelector("#sm-tts-btn");
      if (ttsBtn) {
        ttsBtn.textContent = "🔊 Read Aloud";
        ttsBtn.classList.remove("btn-primary");
        ttsBtn.classList.add("btn-secondary");
      }
    };

    const speakNextChunk = (gen, langCode, matchedVoice) => {
      if (disposed || !ttsSpeaking || gen !== ttsGen) return;
      if (ttsChunkIdx >= ttsChunks.length) {
        stopSimpleTts();
        return;
      }
      const textChunk = ttsChunks[ttsChunkIdx];
      try {
        const utter = new window.SpeechSynthesisUtterance(textChunk);
        utter.lang = langCode;
        if (matchedVoice) utter.voice = matchedVoice;
        utter.onend = () => {
          if (disposed || !ttsSpeaking || gen !== ttsGen) return;
          ttsChunkIdx += 1;
          speakNextChunk(gen, langCode, matchedVoice);
        };
        utter.onerror = (ev) => {
          const errCode = String(ev?.error || "").toLowerCase();
          if (errCode === "canceled" || errCode === "interrupted") return;
          if (!disposed && gen === ttsGen) stopSimpleTts();
        };
        window.speechSynthesis.speak(utter);
      } catch {
        if (!disposed && gen === ttsGen) stopSimpleTts();
      }
    };

    const speakChapter = () => {
      if (!ttsSupported) return;
      const chunks = extractSpeechChunks(chapterData?.translation || "");
      if (chunks.length === 0) {
        showToast("Nothing to read aloud in this chapter.", "info");
        return;
      }
      const langCode = getTargetLangCode();
      const langPrefix = langCode.toLowerCase().split("-")[0];
      let matchedVoice = null;
      try {
        const voices = window.speechSynthesis.getVoices() || [];
        matchedVoice =
          voices.find((v) => String(v?.lang || "").toLowerCase().replace(/_/g, "-") === langCode.toLowerCase()) ||
          voices.find((v) => String(v?.lang || "").toLowerCase().replace(/_/g, "-").startsWith(`${langPrefix}-`)) ||
          voices.find((v) => String(v?.lang || "").toLowerCase() === langPrefix) ||
          null;
      } catch {
        matchedVoice = null;
      }

      try {
        window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
      ttsGen += 1;
      const gen = ttsGen;
      ttsChunks = chunks;
      ttsChunkIdx = 0;
      ttsSpeaking = true;

      const ttsBtn = bodyEl.querySelector("#sm-tts-btn");
      if (ttsBtn) {
        ttsBtn.textContent = "⏹ Stop Audio";
        ttsBtn.classList.remove("btn-secondary");
        ttsBtn.classList.add("btn-primary");
      }
      speakNextChunk(gen, langCode, matchedVoice);
    };

    const toggleSimpleTts = () => {
      if (!ttsSupported) return;
      if (ttsSpeaking) {
        stopSimpleTts();
        return;
      }
      speakChapter();
    };

    const isRtlTarget = () => {
      const rawLang =
        chapterData?.target_lang ||
        bookDetail?.target_lang ||
        bookDetail?.meta?.target_lang ||
        bookDetail?.translated_meta?.target_lang ||
        "en";
      const code = String(rawLang || "en").trim().toLowerCase().split(/[-_]/)[0];
      return RTL_LANGS.has(code);
    };

    const putChapterCache = (idx, data) => {
      const key = Number(idx);
      if (!Number.isFinite(key) || !data) return;
      if (chapterCache.has(key)) chapterCache.delete(key);
      chapterCache.set(key, data);
      while (chapterCache.size > SIMPLE_CACHE_MAX) {
        chapterCache.delete(chapterCache.keys().next().value);
      }
    };

    const prefetchNextChapter = (nextIdx) => {
      const key = Number(nextIdx);
      if (!Number.isFinite(key) || chapterCache.has(key) || disposed) return;
      apiGet(`/api/books/${encodeURIComponent(slug)}/chapters/${encodeURIComponent(key)}`)
        .then((data) => {
          if (!disposed && data) putChapterCache(key, data);
        })
        .catch(() => {});
    };

    const loadTooltipsForChapter = async (targetIdx, reqSeq) => {
      if (tooltipCache.has(targetIdx)) {
        glossaryTerms = tooltipCache.get(targetIdx) || [];
        return;
      }
      try {
        const res = await apiGet(
          `/api/books/${encodeURIComponent(slug)}/bible/glossary-tooltips?chapter=${encodeURIComponent(targetIdx)}`
        );
        if (disposed || reqSeq !== chapterReqSeq) return;
        const terms = Array.isArray(res?.terms) ? res.terms : [];
        tooltipCache.set(targetIdx, terms);
        glossaryTerms = terms;
        if (terms.length > 0 && !editMode) {
          paint();
        }
      } catch {
        if (!disposed && reqSeq === chapterReqSeq) {
          glossaryTerms = [];
        }
      }
    };

    const getChapterNavBounds = () => {
      let prevIdx = chapterData?.prev_index;
      let nextIdx = chapterData?.next_index;
      if ((prevIdx === undefined || prevIdx === null) && chapters.length > 0) {
        const pos = chapters.findIndex((c) => Number(c.index) === Number(currentIndex));
        if (pos > 0) prevIdx = Number(chapters[pos - 1].index);
      }
      if ((nextIdx === undefined || nextIdx === null) && chapters.length > 0) {
        const pos = chapters.findIndex((c) => Number(c.index) === Number(currentIndex));
        if (pos >= 0 && pos < chapters.length - 1) nextIdx = Number(chapters[pos + 1].index);
      }
      return { prevIdx, nextIdx };
    };

    const toggleBookmark = async () => {
      const existing = bookmarks.find((b) => Number(b.chapter_index) === Number(currentIndex));
      try {
        if (existing && existing.id) {
          await apiDelete(
            `/api/library/${encodeURIComponent(slug)}/bookmarks/${encodeURIComponent(existing.id)}`
          );
          await loadBookmarks();
          showToast(`Removed bookmark for Chapter ${currentIndex}.`, "info");
        } else {
          await apiPost(`/api/library/${encodeURIComponent(slug)}/bookmarks`, {
            chapter_index: Number(currentIndex),
            label: `Chapter ${currentIndex}`,
          });
          await loadBookmarks();
          showToast(`Bookmarked Chapter ${currentIndex}.`, "success");
        }
        if (!disposed) paint();
      } catch (err) {
        showToast(err?.message || "Could not update bookmark.", "error");
      }
    };

    const toggleOfflineSave = async () => {
      if (offlineSaving) return;
      if (isOfflineCached) {
        const removed = await removeOfflineBook(slug);
        if (removed) {
          isOfflineCached = false;
          showToast("Removed offline copy from this device.", "info");
          if (!disposed) paint();
        }
        return;
      }

      offlineSaving = true;
      paint();
      showToast("Saving chapters for offline reading…", "info");
      try {
        const slugEnc = encodeURIComponent(slug);
        const fullChapters = [];
        const BATCH_SIZE = 6;
        for (let i = 0; i < chapters.length; i += BATCH_SIZE) {
          if (disposed) return;
          const batch = chapters.slice(i, i + BATCH_SIZE);
          const loaded = await Promise.all(
            batch.map(async (c) => {
              const idx = Number(c.index);
              const cached = chapterCache.get(idx);
              if (cached && cached.translation) return { ...c, ...cached };
              try {
                const fetched = await apiGet(`/api/books/${slugEnc}/chapters/${idx}`);
                return { ...c, ...(fetched || {}) };
              } catch {
                return c;
              }
            })
          );
          fullChapters.push(...loaded);
        }
        const res = await saveBookOffline(slug, bookDetail || { slug }, fullChapters);
        if (res?.ok) {
          isOfflineCached = true;
          showToast(`Saved ${formatNumber(res.chapters_saved)} chapter(s) offline.`, "success");
        } else {
          showToast("Offline storage is not available in this browser.", "warning");
        }
      } catch (err) {
        showToast(err?.message || "Failed to save offline.", "error");
      } finally {
        offlineSaving = false;
        if (!disposed) paint();
      }
    };

    const loadChapter = async (idx, { forceReload = false } = {}) => {
      stopSimpleTts();
      const reqSeq = ++chapterReqSeq;
      const targetIdx = Number(idx);
      currentIndex = targetIdx;
      editMode = false;
      glossaryTerms = tooltipCache.get(targetIdx) || [];
      try {
        window.localStorage.setItem(`lorelock.simple.ch.${slug}`, String(targetIdx));
      } catch {
        // ignore
      }
      apiPut(`/api/library/${encodeURIComponent(slug)}`, { current_chapter: targetIdx }).catch(
        () => {}
      );

      loadTooltipsForChapter(targetIdx, reqSeq);

      const cached = !forceReload ? chapterCache.get(targetIdx) : null;
      if (cached) {
        chapterData = cached;
        if (!disposed && reqSeq === chapterReqSeq) {
          paint();
          prefetchNextChapter(chapterData?.next_index);
        }
        return;
      }

      const surface = bodyEl.querySelector("#sm-reader-surface");
      if (surface) {
        surface.innerHTML = `<div style="text-align:center; padding:32px;">Loading chapter…</div>`;
      }
      try {
        const fetched = await apiGet(
          `/api/books/${encodeURIComponent(slug)}/chapters/${encodeURIComponent(targetIdx)}`
        );
        if (disposed || reqSeq !== chapterReqSeq) return;
        chapterData = fetched;
        readingFromOffline = false;
        if (chapterData) putChapterCache(targetIdx, chapterData);
      } catch (err) {
        if (disposed || reqSeq !== chapterReqSeq) return;
        const offlineCh = await getOfflineChapter(slug, targetIdx).catch(() => null);
        if (offlineCh) {
          chapterData = offlineCh;
          readingFromOffline = true;
        } else {
          chapterData = {
            index: targetIdx,
            translation: "",
            raw_text: "",
            error: err?.message || "Could not load chapter.",
          };
        }
      }
      if (!disposed && reqSeq === chapterReqSeq) {
        paint();
        prefetchNextChapter(chapterData?.next_index);
      }
    };

    const paint = () => {
      if (disposed) return;
      const { prevIdx, nextIdx } = getChapterNavBounds();
      const trText = String(chapterData?.translation || "");
      const rawText = String(chapterData?.raw_text || "");
      const chapterError = chapterData?.error ? String(chapterData.error) : "";
      const rtl = isRtlTarget();
      const rtlAttrs = rtl ? ' dir="rtl" style="direction:rtl; text-align:right;"' : "";
      const isBookmarked = bookmarks.some((b) => Number(b.chapter_index) === Number(currentIndex));
      const formattedTranslationHtml = renderParagraphsHtml(trText, chapterData?.tl_notes);
      const renderedTranslationHtml =
        glossaryTerms.length > 0
          ? decorateGlossaryTermsHtml(formattedTranslationHtml, glossaryTerms)
          : formattedTranslationHtml;

      bodyEl.innerHTML = `
        <div class="sm-stack" style="gap:14px;">
          ${
            readingFromOffline
              ? `<div class="sm-offline-notice" role="status"><strong>Offline Mode:</strong> Reading locally cached chapters from this device.</div>`
              : ""
          }
          <div class="sm-reader-toolbar">
            <div class="sm-reader-nav">
              <button type="button" class="btn btn-secondary btn-sm" id="sm-ch-prev" ${
                prevIdx === null || prevIdx === undefined ? "disabled" : ""
              } title="Previous chapter (Left Arrow)">◀ Prev</button>
              <select id="sm-ch-select" class="select sm-reader-select" aria-label="Choose chapter">
                ${renderSimpleChapterOptionsHtml(chapters, currentIndex)}
              </select>
              <button type="button" class="btn btn-secondary btn-sm" id="sm-ch-next" ${
                nextIdx === null || nextIdx === undefined ? "disabled" : ""
              } title="Next chapter (Right Arrow)">Next ▶</button>
            </div>

            <div class="sm-reader-tools">
              <button type="button" class="btn btn-secondary btn-sm" id="sm-font-dec" title="Smaller text">A-</button>
              <button type="button" class="btn btn-secondary btn-sm" id="sm-font-inc" title="Larger text">A+</button>
              ${
                ttsSupported
                  ? `<button type="button" class="btn btn-sm ${ttsSpeaking ? "btn-primary" : "btn-secondary"}" id="sm-tts-btn" title="Listen to this chapter aloud">${
                      ttsSpeaking ? "⏹ Stop Audio" : "🔊 Read Aloud"
                    }</button>`
                  : ""
              }
              <button type="button" class="btn btn-sm ${isBookmarked ? "btn-primary" : "btn-secondary"}" id="sm-bookmark-btn" title="${
                isBookmarked ? "Remove bookmark" : "Bookmark this chapter"
              }">
                ${isBookmarked ? "★ Bookmarked" : "☆ Bookmark"}
              </button>
              <button type="button" class="btn btn-sm ${isOfflineCached ? "btn-primary" : "btn-secondary"}" id="sm-offline-btn" ${
                offlineSaving ? "disabled" : ""
              } title="Save or remove book for offline mobile reading">
                ${offlineSaving ? "Saving…" : isOfflineCached ? "✓ Offline" : "⬇ Offline"}
              </button>
              <button type="button" class="btn btn-sm ${sideBySide ? "btn-primary" : "btn-secondary"}" id="sm-split-toggle">
                Side-by-Side
              </button>
              <button type="button" class="btn btn-sm ${editMode ? "btn-primary" : "btn-secondary"}" id="sm-edit-toggle" ${
                chapterError ? "disabled" : ""
              }>
                ${editMode ? "Editing" : "Edit"}
              </button>
            </div>
          </div>

          <div
            class="sm-reader-surface"
            id="sm-reader-surface"
            style="font-size:${fontSize}px; --reader-box-bg: var(--bg-elevated); --reader-box-accent: var(--accent-gold); --reader-border: var(--border-strong); --reader-note-bg: var(--bg-elevated); --reader-muted: var(--text-muted);"
          >
            ${
              chapterError && !editMode
                ? `
                  <div class="empty-state" style="padding:32px 20px; text-align:center;">
                    <h3 style="margin:0 0 8px;">Could not load Chapter ${escapeHtml(String(currentIndex))}</h3>
                    <p class="text-secondary" style="margin:0 0 16px;">${escapeHtml(chapterError)}</p>
                    <button type="button" class="btn btn-primary btn-sm" id="sm-ch-retry">Retry</button>
                  </div>
                `
                : editMode
                ? `
                  <div class="sm-reader-edit">
                    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                      <strong>Editing Chapter ${escapeHtml(String(currentIndex))}</strong>
                      <div style="display:flex; gap:8px;">
                        <button type="button" class="btn btn-secondary btn-sm" id="sm-edit-cancel" ${saving ? "disabled" : ""}>Cancel</button>
                        <button type="button" class="btn btn-primary btn-sm" id="sm-edit-save" ${saving ? "disabled" : ""}>
                          ${saving ? "Saving…" : "Save Changes"}
                        </button>
                      </div>
                    </div>
                    <textarea id="sm-edit-textarea" class="textarea sm-reader-textarea"${rtlAttrs}>${escapeHtml(draftText)}</textarea>
                  </div>
                `
                : sideBySide
                ? `
                  <div class="sm-reader-split">
                    <div class="sm-reader-pane is-source">
                      <div class="sm-reader-pane-label">Original Text</div>
                      ${
                        rawText
                          ? renderParagraphsHtml(rawText)
                          : `<p class="text-muted">Original text is not available for this chapter.</p>`
                      }
                    </div>
                    <div class="sm-reader-pane"${rtlAttrs}>
                      <div class="sm-reader-pane-label">Translation</div>
                      ${renderedTranslationHtml}
                    </div>
                  </div>
                `
                : `
                  <article class="sm-reader-single"${rtlAttrs}>
                    ${renderedTranslationHtml}
                  </article>
                `
            }
          </div>
        </div>
      `;

      bodyEl.querySelector("#sm-ch-prev")?.addEventListener("click", () => {
        if (prevIdx !== null && prevIdx !== undefined) loadChapter(prevIdx);
      });
      bodyEl.querySelector("#sm-ch-next")?.addEventListener("click", () => {
        if (nextIdx !== null && nextIdx !== undefined) loadChapter(nextIdx);
      });
      bodyEl.querySelector("#sm-ch-select")?.addEventListener("change", (e) => {
        if (e.target.value) loadChapter(e.target.value);
      });

      bodyEl.querySelector("#sm-font-dec")?.addEventListener("click", () => {
        fontSize = Math.max(14, fontSize - 1);
        writeReaderFontSize(fontSize);
        paint();
      });
      bodyEl.querySelector("#sm-font-inc")?.addEventListener("click", () => {
        fontSize = Math.min(26, fontSize + 1);
        writeReaderFontSize(fontSize);
        paint();
      });

      bodyEl.querySelector("#sm-tts-btn")?.addEventListener("click", toggleSimpleTts);
      bodyEl.querySelector("#sm-bookmark-btn")?.addEventListener("click", toggleBookmark);
      bodyEl.querySelector("#sm-offline-btn")?.addEventListener("click", toggleOfflineSave);

      bodyEl.querySelectorAll(".lore-term-chip").forEach((chip) => {
        chip.addEventListener("click", (e) => {
          e.stopPropagation();
          const idx = Number(chip.getAttribute("data-lore-term-idx"));
          const termObj = Number.isFinite(idx) ? glossaryTerms[idx] : null;
          if (termObj) openLoreTermCardModal(termObj, currentIndex);
        });
      });

      bodyEl.querySelectorAll(".reader-tl-ref").forEach((btn) => {
        btn.addEventListener("click", () => {
          const fnId = btn.getAttribute("data-fn-id");
          if (!fnId) return;
          bodyEl.querySelectorAll(".reader-footnote-item").forEach((card) => {
            const match = card.getAttribute("data-footnote-id") === fnId;
            card.classList.toggle("active", match);
            if (match) {
              card.scrollIntoView({ behavior: "smooth", block: "nearest" });
            }
          });
        });
      });

      bodyEl.querySelector("#sm-split-toggle")?.addEventListener("click", () => {
        sideBySide = !sideBySide;
        editMode = false;
        paint();
      });

      bodyEl.querySelector("#sm-ch-retry")?.addEventListener("click", () => {
        loadChapter(currentIndex, { forceReload: true });
      });

      bodyEl.querySelector("#sm-edit-toggle")?.addEventListener("click", () => {
        if (chapterError) return;
        stopSimpleTts();
        editMode = !editMode;
        if (editMode) draftText = trText;
        paint();
      });

      bodyEl.querySelector("#sm-edit-cancel")?.addEventListener("click", () => {
        editMode = false;
        paint();
      });

      bodyEl.querySelector("#sm-edit-textarea")?.addEventListener("input", (e) => {
        draftText = e.target.value;
      });

      bodyEl.querySelector("#sm-edit-save")?.addEventListener("click", async () => {
        if (saving) return;
        saving = true;
        paint();
        try {
          const payload = { translation: draftText };
          const expectedVer = Number(chapterData?.version);
          if (Number.isFinite(expectedVer) && expectedVer > 0) {
            payload.expected_version = expectedVer;
          }
          const saved = await apiPut(
            `/api/books/${encodeURIComponent(slug)}/chapters/${encodeURIComponent(currentIndex)}`,
            payload
          );
          if (chapterData) {
            chapterData.translation = draftText;
            const nextVer = Number(saved?.version ?? saved?.chapter?.version);
            if (Number.isFinite(nextVer) && nextVer > 0) {
              chapterData.version = nextVer;
            }
          }
          chapterCache.delete(currentIndex);
          editMode = false;
          showToast("Saved chapter changes.", "success");
        } catch (err) {
          if (err?.status === 409) {
            const conflictPayload = err?.payload || {};
            const currentVer = conflictPayload.current_version;
            const updatedBy = conflictPayload.updated_by || "another editor";
            showToast(
              `Save conflict: Chapter ${currentIndex} was updated${
                currentVer ? ` to v${currentVer}` : ""
              } by ${updatedBy}.`,
              "warning"
            );
            showModal({
              title: "Chapter Changed by Another Editor",
              bodyHtml: `
                <div style="display:flex; flex-direction:column; gap:12px;">
                  <p style="margin:0; font-size:0.9rem;">
                    Chapter <strong>${escapeHtml(String(currentIndex))}</strong> was modified${
                      currentVer ? ` (now v${escapeHtml(String(currentVer))})` : ""
                    } by <strong>${escapeHtml(String(updatedBy))}</strong> since you opened it.
                  </p>
                  <p class="text-muted" style="margin:0; font-size:0.84rem;">
                    Reload the latest chapter to avoid overwriting those changes, or choose Keep Editing to copy your text first.
                  </p>
                  <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                    <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Keep Editing</button>
                    <button type="button" class="btn btn-primary btn-sm" id="sm-conflict-reload-btn">Reload Latest Chapter</button>
                  </div>
                </div>
              `,
              onMount: (modalEl) => {
                modalEl.querySelector("#sm-conflict-reload-btn")?.addEventListener("click", () => {
                  closeModal();
                  chapterCache.delete(currentIndex);
                  editMode = false;
                  loadChapter(currentIndex, { forceReload: true });
                });
              },
            });
          } else {
            showToast(err?.message || "Failed to save chapter.", "error");
          }
        } finally {
          saving = false;
          if (!disposed) paint();
        }
      });
    };

    const onSimpleReadKeyDown = (e) => {
      if (editMode || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      const modalRoot = document.getElementById("modal-root");
      if (modalRoot && !modalRoot.classList.contains("hidden")) return;
      const active = document.activeElement;
      const tag = active?.tagName ? active.tagName.toUpperCase() : "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || active?.isContentEditable) {
        return;
      }
      const { prevIdx, nextIdx } = getChapterNavBounds();
      if (e.key === "ArrowLeft" && prevIdx !== null && prevIdx !== undefined) {
        e.preventDefault();
        loadChapter(prevIdx);
      } else if (e.key === "ArrowRight" && nextIdx !== null && nextIdx !== undefined) {
        e.preventDefault();
        loadChapter(nextIdx);
      }
    };

    window.addEventListener("keydown", onSimpleReadKeyDown);
    const prevCleanup = extraCleanup;
    extraCleanup = () => {
      stopSimpleTts();
      window.removeEventListener("keydown", onSimpleReadKeyDown);
      if (typeof prevCleanup === "function") prevCleanup();
    };

    await loadChapter(currentIndex);
  }

  // =========================================================================
  // SUBTAB 3: Names & Glossary (Story Bible + Rename Across Chapters)
  // =========================================================================
  async function renderGlossaryTab(bodyEl, slug, bookDetail, provData) {
    let bibleState = { exists: false, bible: null };
    let search = "";
    let extracting = false;

    const loadBible = async () => {
      bodyEl.innerHTML = `<div class="card" style="padding:24px; text-align:center;">Loading names &amp; glossary…</div>`;
      try {
        bibleState = await apiGet(`/api/books/${encodeURIComponent(slug)}/bible`);
      } catch {
        bibleState = { exists: false, bible: null };
      }
      if (!disposed) paint();
    };

    const runOneJobAndWait = (payload) =>
      new Promise(async (resolve, reject) => {
        let settled = false;
        let sseErrorCount = 0;
        let checkingStatus = false;
        const finishResolve = () => {
          if (settled) return;
          settled = true;
          closeStream();
          resolve();
        };
        const finishReject = (err) => {
          if (settled) return;
          settled = true;
          closeStream();
          reject(err instanceof Error ? err : new Error(String(err || "Job failed.")));
        };
        try {
          const res = await apiPost("/api/jobs", payload);
          const jobId = res?.id || res?.job_id || res?.job?.id;
          if (!jobId) {
            finishResolve();
            return;
          }
          closeStream();
          activeStream = streamJob(
            jobId,
            () => {
              sseErrorCount = 0;
            },
            (statusPayload) => {
              sseErrorCount = 0;
              const s = String(statusPayload?.status || statusPayload || "").toUpperCase();
              if (isJobTerminalSuccess(s)) {
                finishResolve();
              } else if (isJobTerminalFailure(s)) {
                finishReject(new Error("Job failed. Check your API key in API Keys."));
              }
            },
            async (_errEvent, source) => {
              if (settled || checkingStatus) return;
              if (disposed) {
                finishReject(new Error("View closed while waiting for job."));
                return;
              }
              checkingStatus = true;
              sseErrorCount += 1;
              try {
                const jobInfo = await apiGet(`/api/jobs/${encodeURIComponent(jobId)}`);
                if (settled) return;
                const s = String(jobInfo?.status || jobInfo?.job?.status || "").toUpperCase();
                if (isJobTerminalSuccess(s)) {
                  finishResolve();
                  return;
                }
                if (isJobTerminalFailure(s)) {
                  finishReject(new Error("Job failed. Check your API key in API Keys."));
                  return;
                }
                const isClosed =
                  typeof EventSource !== "undefined" && source?.readyState === EventSource.CLOSED;
                if (isClosed || sseErrorCount >= 3) {
                  finishReject(new Error("Lost live connection to job stream. Please retry."));
                }
              } catch (err) {
                if (settled) return;
                const isClosed =
                  typeof EventSource !== "undefined" && source?.readyState === EventSource.CLOSED;
                if (isClosed || sseErrorCount >= 2) {
                  finishReject(
                    new Error(err?.message || "Lost connection to server while running job.")
                  );
                }
              } finally {
                checkingStatus = false;
              }
            }
          );
        } catch (err) {
          finishReject(err);
        }
      });

    const openCharacterModal = (existing = null) => {
      const isEdit = Boolean(existing);
      showModal({
        title: isEdit ? "Edit Character" : "Add Character",
        bodyHtml: `
          <form id="sm-char-form" class="sm-stack" style="gap:12px;">
            <div class="sm-field">
              <label for="sm-char-zh">Original Name *</label>
              <input id="sm-char-zh" class="input" required value="${escapeHtml(existing?.zh || "")}" placeholder="e.g. 林七夜" />
            </div>
            <div class="sm-field">
              <label for="sm-char-en">English Name *</label>
              <input id="sm-char-en" class="input" required value="${escapeHtml(existing?.en || "")}" placeholder="e.g. Lin Qiye" />
            </div>
            <div class="sm-field">
              <label for="sm-char-gender">Gender</label>
              <select id="sm-char-gender" class="select">
                ${["unknown", "male", "female", "neutral"]
                  .map(
                    (g) =>
                      `<option value="${g}" ${
                        (existing?.gender || "unknown") === g ? "selected" : ""
                      }>${g}</option>`
                  )
                  .join("")}
              </select>
            </div>
            <div class="sm-field">
              <label for="sm-char-notes">Role / Notes (optional)</label>
              <input id="sm-char-notes" class="input" value="${escapeHtml(existing?.address_notes || existing?.role || "")}" placeholder="e.g. Protagonist, addressed as Senior Brother" />
            </div>
            <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
              <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Cancel</button>
              <button type="submit" class="btn btn-primary btn-sm" id="sm-char-submit">Save</button>
            </div>
          </form>
        `,
        onMount: (modalEl) => {
          const form = modalEl.querySelector("#sm-char-form");
          const submitBtn = modalEl.querySelector("#sm-char-submit");
          form?.addEventListener("submit", async (e) => {
            e.preventDefault();
            const zh = String(modalEl.querySelector("#sm-char-zh")?.value || "").trim();
            const en = String(modalEl.querySelector("#sm-char-en")?.value || "").trim();
            const gender = String(modalEl.querySelector("#sm-char-gender")?.value || "unknown");
            const notes = String(modalEl.querySelector("#sm-char-notes")?.value || "").trim();
            if (!zh || !en) {
              showToast("Both Original Name and English Name are required.", "warning");
              return;
            }
            if (submitBtn) submitBtn.disabled = true;
            try {
              const payload = {
                zh,
                en,
                gender,
                role: existing?.role || "",
                address_notes: notes,
                aliases: Array.isArray(existing?.aliases) ? existing.aliases : [],
                speech_style: existing?.speech_style || "",
              };
              if (isEdit && existing?.zh) payload.original_zh = existing.zh;
              await apiPost(`/api/books/${encodeURIComponent(slug)}/bible/characters`, payload);
              closeModal();
              showToast(`Saved "${en}".`, "success");
              await loadBible();
            } catch (err) {
              showToast(err?.message || "Failed to save character.", "error");
              if (submitBtn) submitBtn.disabled = false;
            }
          });
        },
      });
    };

    const openLoreModal = (existing = null) => {
      const isEdit = Boolean(existing);
      showModal({
        title: isEdit ? "Edit Term" : "Add Term",
        bodyHtml: `
          <form id="sm-lore-form" class="sm-stack" style="gap:12px;">
            <div class="sm-field">
              <label for="sm-lore-topic">Category *</label>
              <input id="sm-lore-topic" class="input" required value="${escapeHtml(existing?.topic || "Cultivation & Lore")}" placeholder="e.g. Places, Skills, Items" />
            </div>
            <div class="sm-field">
              <label for="sm-lore-zh">Original Term *</label>
              <input id="sm-lore-zh" class="input" required value="${escapeHtml(existing?.zh || "")}" placeholder="e.g. 斩神" />
            </div>
            <div class="sm-field">
              <label for="sm-lore-en">English Term *</label>
              <input id="sm-lore-en" class="input" required value="${escapeHtml(existing?.en || "")}" placeholder="e.g. Godslayer" />
            </div>
            <div class="sm-field">
              <label for="sm-lore-note">Usage Note (optional)</label>
              <input id="sm-lore-note" class="input" value="${escapeHtml(existing?.usage_note || "")}" placeholder="How to use this term" />
            </div>
            <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
              <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Cancel</button>
              <button type="submit" class="btn btn-primary btn-sm" id="sm-lore-submit">Save</button>
            </div>
          </form>
        `,
        onMount: (modalEl) => {
          const form = modalEl.querySelector("#sm-lore-form");
          const submitBtn = modalEl.querySelector("#sm-lore-submit");
          form?.addEventListener("submit", async (e) => {
            e.preventDefault();
            const topic = String(modalEl.querySelector("#sm-lore-topic")?.value || "").trim();
            const zh = String(modalEl.querySelector("#sm-lore-zh")?.value || "").trim();
            const en = String(modalEl.querySelector("#sm-lore-en")?.value || "").trim();
            const usage_note = String(modalEl.querySelector("#sm-lore-note")?.value || "").trim();
            if (!topic || !zh || !en) {
              showToast("Category, Original Term, and English Term are required.", "warning");
              return;
            }
            if (submitBtn) submitBtn.disabled = true;
            try {
              const payload = { topic, zh, en, usage_note };
              if (isEdit && existing?.zh) payload.original_zh = existing.zh;
              await apiPost(`/api/books/${encodeURIComponent(slug)}/bible/lore`, payload);
              closeModal();
              showToast(`Saved "${en}".`, "success");
              await loadBible();
            } catch (err) {
              showToast(err?.message || "Failed to save term.", "error");
              if (submitBtn) submitBtn.disabled = false;
            }
          });
        },
      });
    };

    const openRenameModal = () => {
      showModal({
        title: "Rename Across Chapters",
        bodyHtml: `
          <div class="sm-stack" style="gap:12px;">
            <p class="text-secondary" style="margin:0; font-size:13px;">
              Replace an already-translated name or phrase across all translated chapters.
            </p>
            <div class="sm-field">
              <label for="sm-rep-find">Find</label>
              <input id="sm-rep-find" class="input" placeholder="Old name or phrase" />
            </div>
            <div class="sm-field">
              <label for="sm-rep-with">Replace with</label>
              <input id="sm-rep-with" class="input" placeholder="New name or phrase" />
            </div>
            <div id="sm-rep-preview" class="text-secondary" style="font-size:13px; min-height:20px;"></div>
            <div style="display:flex; justify-content:flex-end; gap:8px;">
              <button type="button" class="btn btn-secondary btn-sm" id="sm-rep-preview-btn">Preview</button>
              <button type="button" class="btn btn-primary btn-sm" id="sm-rep-apply-btn">Apply to All Chapters</button>
            </div>
          </div>
        `,
        onMount: (modalEl) => {
          const findEl = modalEl.querySelector("#sm-rep-find");
          const withEl = modalEl.querySelector("#sm-rep-with");
          const prevEl = modalEl.querySelector("#sm-rep-preview");
          const prevBtn = modalEl.querySelector("#sm-rep-preview-btn");
          const applyBtn = modalEl.querySelector("#sm-rep-apply-btn");

          prevBtn?.addEventListener("click", async () => {
            const find_text = String(findEl?.value || "");
            const replace_text = String(withEl?.value || "");
            if (!find_text) {
              showToast("Enter text to find first.", "warning");
              return;
            }
            prevBtn.disabled = true;
            try {
              const res = await apiPost(`/api/books/${encodeURIComponent(slug)}/replace/preview`, {
                find_text,
                replace_text,
              });
              const matches = Number(
                res?.total_matches ??
                  (Array.isArray(res?.matches)
                    ? res.matches.reduce((sum, m) => sum + Number(m?.count ?? m?.matches ?? 1), 0)
                    : res?.matches) ??
                  res?.count ??
                  0
              );
              const chs = Number(
                res?.chapters_matched ??
                  res?.chapters_affected ??
                  res?.chapter_count ??
                  (Array.isArray(res?.matches) ? res.matches.length : 0)
              );
              if (prevEl) {
                prevEl.textContent = `Found ${formatNumber(matches)} match(es) across ${formatNumber(chs)} chapter(s).`;
              }
            } catch (err) {
              if (prevEl) prevEl.textContent = err?.message || "Preview failed.";
            } finally {
              prevBtn.disabled = false;
            }
          });

          applyBtn?.addEventListener("click", async () => {
            const find_text = String(findEl?.value || "");
            const replace_text = String(withEl?.value || "");
            if (!find_text) {
              showToast("Enter text to find first.", "warning");
              return;
            }
            applyBtn.disabled = true;
            try {
              const res = await apiPost(`/api/books/${encodeURIComponent(slug)}/replace/apply`, {
                find_text,
                replace_text,
              });
              const updated = Number(res?.total_replacements ?? res?.replacements ?? res?.count ?? 0);
              closeModal();
              showToast(`Updated ${formatNumber(updated)} occurrence(s).`, "success");
            } catch (err) {
              showToast(err?.message || "Replace failed.", "error");
              applyBtn.disabled = false;
            }
          });
        },
      });
    };

    const paint = () => {
      if (disposed) return;

      if (!bibleState?.exists || !bibleState?.bible) {
        bodyEl.innerHTML = `
          <div class="card" style="text-align:center; padding:36px 20px;">
            <h3 style="margin-bottom:8px;">No Character &amp; Term Glossary Yet</h3>
            <p class="text-secondary" style="max-width:520px; margin:0 auto 18px;">
              LoreLock builds a Story Bible automatically when you translate a book so character names and terms stay consistent across every chapter.
            </p>
            <button type="button" class="btn btn-primary" id="sm-extract-bible-btn" ${extracting ? "disabled" : ""}>
              ${extracting ? "Extracting Names…" : "Extract Names Now"}
            </button>
          </div>
        `;

        bodyEl.querySelector("#sm-extract-bible-btn")?.addEventListener("click", async () => {
          const provider = provData.defaultProvider || "gemini";
          if (!provData.providers[provider]?.configured) {
            showToast("Add an AI API key first.", "warning");
            openSimpleApiKeysModal((next) => {
              provData = next;
            });
            return;
          }
          extracting = true;
          paint();
          try {
            const hasChapters = Boolean(
              bookDetail?.has_chapters ||
                bookDetail?.artifacts?.has_chapters ||
                Number(bookDetail?.chapters_count || 0) > 0
            );
            if (!hasChapters) {
              await runOneJobAndWait({ type: "ingest", slug, source_lang: "auto" });
            }
            await runOneJobAndWait({ type: "bible", slug, provider });
            showToast("Extracted names and glossary.", "success");
            await loadBible();
          } catch (err) {
            showToast(err?.message || "Could not extract names.", "error");
          } finally {
            extracting = false;
            if (!disposed) paint();
          }
        });
        return;
      }

      const bible = bibleState.bible;
      const q = search.trim().toLowerCase();
      const chars = (bible.characters || []).filter(
        (c) =>
          !q ||
          String(c.en || "").toLowerCase().includes(q) ||
          String(c.zh || "").toLowerCase().includes(q) ||
          String(c.role || "").toLowerCase().includes(q)
      );
      const lore = (bible.lore_entries || []).filter(
        (l) =>
          !q ||
          String(l.en || "").toLowerCase().includes(q) ||
          String(l.zh || "").toLowerCase().includes(q) ||
          String(l.topic || "").toLowerCase().includes(q)
      );

      bodyEl.innerHTML = `
        <div class="sm-stack" style="gap:16px;">
          <div class="sm-glossary-toolbar">
            <input type="search" id="sm-glossary-search" class="input sm-search-input" value="${escapeHtml(search)}" placeholder="Filter characters or terms…" />
            <div style="display:flex; gap:8px; flex-wrap:wrap;">
              <button type="button" class="btn btn-secondary btn-sm" id="sm-add-char-btn">+ Add Character</button>
              <button type="button" class="btn btn-secondary btn-sm" id="sm-add-lore-btn">+ Add Term</button>
              <button type="button" class="btn btn-primary btn-sm" id="sm-rename-chapters-btn">Rename Across Chapters</button>
            </div>
          </div>

          <section class="sm-panel">
            <h3 class="sm-panel-title">Characters (${formatNumber(chars.length)})</h3>
            ${
              chars.length === 0
                ? `<p class="text-muted" style="margin:0;">No characters match.</p>`
                : `
                  <div class="sm-glossary-table-wrap">
                    <table class="sm-glossary-table">
                      <thead>
                        <tr>
                          <th>Original</th>
                          <th>English Name</th>
                          <th>Gender</th>
                          <th>Notes</th>
                          <th style="width:120px;">Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        ${chars
                          .map(
                            (c, idx) => `
                            <tr>
                              <td class="cjk">${escapeHtml(c.zh)}</td>
                              <td><strong>${escapeHtml(c.en)}</strong></td>
                              <td>${escapeHtml(c.gender || "unknown")}</td>
                              <td class="text-secondary">${escapeHtml(c.address_notes || c.role || "")}</td>
                              <td>
                                <div style="display:flex; gap:6px;">
                                  <button type="button" class="btn btn-ghost btn-sm" data-edit-char="${idx}">Edit</button>
                                  <button type="button" class="btn btn-ghost btn-sm text-fail" data-del-char="${escapeHtml(c.zh)}">Delete</button>
                                </div>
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

          <section class="sm-panel">
            <h3 class="sm-panel-title">Terms &amp; Lore (${formatNumber(lore.length)})</h3>
            ${
              lore.length === 0
                ? `<p class="text-muted" style="margin:0;">No terms match.</p>`
                : `
                  <div class="sm-glossary-table-wrap">
                    <table class="sm-glossary-table">
                      <thead>
                        <tr>
                          <th>Original</th>
                          <th>English</th>
                          <th>Category</th>
                          <th>Note</th>
                          <th style="width:120px;">Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        ${lore
                          .map(
                            (l, idx) => `
                            <tr>
                              <td class="cjk">${escapeHtml(l.zh)}</td>
                              <td><strong>${escapeHtml(l.en)}</strong></td>
                              <td class="text-secondary">${escapeHtml(l.topic || "")}</td>
                              <td class="text-secondary">${escapeHtml(l.usage_note || "")}</td>
                              <td>
                                <div style="display:flex; gap:6px;">
                                  <button type="button" class="btn btn-ghost btn-sm" data-edit-lore="${idx}">Edit</button>
                                  <button type="button" class="btn btn-ghost btn-sm text-fail" data-del-lore="${escapeHtml(l.zh)}">Delete</button>
                                </div>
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

      const searchInput = bodyEl.querySelector("#sm-glossary-search");
      searchInput?.addEventListener("input", (e) => {
        const pos = e.target.selectionStart;
        search = e.target.value;
        paint();
        const nextEl = bodyEl.querySelector("#sm-glossary-search");
        if (nextEl) {
          nextEl.focus();
          if (typeof pos === "number") nextEl.setSelectionRange(pos, pos);
        }
      });

      bodyEl.querySelector("#sm-add-char-btn")?.addEventListener("click", () => openCharacterModal());
      bodyEl.querySelector("#sm-add-lore-btn")?.addEventListener("click", () => openLoreModal());
      bodyEl.querySelector("#sm-rename-chapters-btn")?.addEventListener("click", () => openRenameModal());

      bodyEl.querySelectorAll("[data-edit-char]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const idx = Number(btn.getAttribute("data-edit-char"));
          if (chars[idx]) openCharacterModal(chars[idx]);
        });
      });

      bodyEl.querySelectorAll("[data-del-char]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const zh = btn.getAttribute("data-del-char");
          if (!zh) return;
          try {
            await apiDelete(`/api/books/${encodeURIComponent(slug)}/bible/characters/${encodeURIComponent(zh)}`);
            showToast("Deleted character.", "success");
            await loadBible();
          } catch (err) {
            showToast(err?.message || "Failed to delete character.", "error");
          }
        });
      });

      bodyEl.querySelectorAll("[data-edit-lore]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const idx = Number(btn.getAttribute("data-edit-lore"));
          if (lore[idx]) openLoreModal(lore[idx]);
        });
      });

      bodyEl.querySelectorAll("[data-del-lore]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const zh = btn.getAttribute("data-del-lore");
          if (!zh) return;
          try {
            await apiDelete(`/api/books/${encodeURIComponent(slug)}/bible/lore/${encodeURIComponent(zh)}`);
            showToast("Deleted term.", "success");
            await loadBible();
          } catch (err) {
            showToast(err?.message || "Failed to delete term.", "error");
          }
        });
      });
    };

    await loadBible();
  }
}
