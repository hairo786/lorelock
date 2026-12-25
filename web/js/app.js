/**
 * LoreLock Studio v4.0 — Hash Router & App Shell Controller
 */

import { apiGet, apiPost, showModal, closeModal, showToast, escapeHtml } from "./api.js";
import { store } from "./state.js";
import { initCommandPalette } from "./command_palette.js";
import { clearAllOfflineBooks } from "./offline_store.js";

const THEME_KEY = "lorelock.theme";
const SIDEBAR_KEY = "lorelock.sidebarCollapsed";
const UI_MODE_KEY = "lorelock.uiMode";

const BOOK_SCOPED_ROUTES = new Set(["pipeline", "bible", "reader"]);
const ADVANCED_ROUTES = new Set(["library", "pipeline", "bible", "reader", "settings"]);

const ROUTE_LOADERS = {
  simple: () => import("./views/simple.js"),
  library: () => import("./views/library.js"),
  pipeline: () => import("./views/translate.js"),
  bible: () => import("./views/bible.js"),
  reader: () => import("./views/reader.js"),
  settings: () => import("./views/settings.js"),
};

let currentCleanup = null;
let currentRouteName = "library";
let renderGeneration = 0;
let pollTimer = null;
let authModalOpen = false;
let currentAuthState = { auth_enabled: false, authenticated: false, user: null, needs_setup: false };
const previousJobStatusMap = new Map();
let hasInitializedJobTracker = false;

function updateAuthChrome(authState) {
  currentAuthState = authState || { auth_enabled: false, authenticated: false, user: null };
  window.__LORELOCK_AUTH__ = currentAuthState;
  const pill = document.getElementById("auth-user-pill");
  const label = document.getElementById("auth-user-label");
  const newBtn = document.getElementById("new-novel-btn");
  if (pill && label) {
    if (currentAuthState.auth_enabled && currentAuthState.authenticated && currentAuthState.user) {
      const u = currentAuthState.user;
      const wsTag = u.workspace && u.workspace !== "default" ? ` · ${u.workspace}` : "";
      label.textContent = `${u.username} (${u.role}${wsTag})`;
      pill.classList.remove("hidden");
    } else {
      pill.classList.add("hidden");
    }
  }
  if (newBtn) {
    const isReaderOnly =
      currentAuthState.auth_enabled &&
      currentAuthState.authenticated &&
      currentAuthState.user?.role === "reader";
    newBtn.classList.toggle("hidden", isReaderOnly);
  }
}

async function openAuthPromptModal(authState, onSuccess) {
  if (authModalOpen) return;
  authModalOpen = true;
  const isSetup = Boolean(authState?.needs_setup);
  const needsSetupToken = isSetup && Boolean(authState?.setup_token_required);
  const title = isSetup ? "Create Admin Account — LoreLock Studio" : "Sign In to LoreLock Studio";

  showModal({
    title,
    onClose: () => {
      authModalOpen = false;
    },
    bodyHtml: `
      <form id="ll-auth-form" class="form-grid" style="display:flex; flex-direction:column; gap:12px;">
        <p class="text-secondary" style="margin:0; font-size:13px;">
          ${
            isSetup
              ? "Authentication is required on this server. Create the initial administrator account to continue."
              : "This LoreLock workspace requires authentication. Enter your username and password."
          }
        </p>
        <div class="form-group">
          <label class="form-label" for="ll-auth-user">Username</label>
          <input id="ll-auth-user" class="input" autocomplete="username" required placeholder="e.g. admin" />
        </div>
        ${
          isSetup
            ? `
              <div class="form-group">
                <label class="form-label" for="ll-auth-display">Display Name (optional)</label>
                <input id="ll-auth-display" class="input" placeholder="e.g. Studio Owner" />
              </div>
            `
            : ""
        }
        <div class="form-group">
          <label class="form-label" for="ll-auth-pass">Password</label>
          <input id="ll-auth-pass" class="input" type="password" autocomplete="${isSetup ? "new-password" : "current-password"}" required minlength="6" />
        </div>
        ${
          needsSetupToken
            ? `
              <div class="form-group">
                <label class="form-label" for="ll-auth-setup-token">One-Time Setup Token</label>
                <input id="ll-auth-setup-token" class="input" autocomplete="off" required placeholder="Paste one-time token from server console" />
                <p class="text-muted" style="margin:4px 0 0; font-size:12px;">
                  Shared/remote server setup requires the one-time token printed to the server console (or <code>LORELOCK_SETUP_TOKEN</code>). Alternatively, run <code>python -m src.cli auth init</code> on the server.
                </p>
              </div>
            `
            : ""
        }
        <div id="ll-auth-err" class="text-fail" style="font-size:12px; min-height:16px;"></div>
        <div style="display:flex; justify-content:flex-end; gap:8px;">
          <button type="submit" class="btn btn-primary" id="ll-auth-submit">
            ${isSetup ? "Create Admin & Sign In" : "Sign In"}
          </button>
        </div>
      </form>
    `,
    onMount: (modalEl) => {
      const form = modalEl.querySelector("#ll-auth-form");
      const userEl = modalEl.querySelector("#ll-auth-user");
      const passEl = modalEl.querySelector("#ll-auth-pass");
      const dispEl = modalEl.querySelector("#ll-auth-display");
      const setupTokEl = modalEl.querySelector("#ll-auth-setup-token");
      const errEl = modalEl.querySelector("#ll-auth-err");
      const submitBtn = modalEl.querySelector("#ll-auth-submit");
      userEl?.focus();

      form?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (errEl) errEl.textContent = "";
        if (submitBtn) submitBtn.disabled = true;
        try {
          const endpoint = isSetup ? "/api/auth/setup" : "/api/auth/login";
          const payload = {
            username: String(userEl?.value || "").trim(),
            password: String(passEl?.value || ""),
          };
          if (isSetup && dispEl) payload.display_name = String(dispEl.value || "").trim();
          if (needsSetupToken && setupTokEl) payload.setup_token = String(setupTokEl.value || "").trim();
          const res = await apiPost(endpoint, payload);
          const nextState = {
            auth_enabled: Boolean(res?.auth_enabled ?? true),
            authenticated: true,
            user: res?.user || null,
            needs_setup: false,
          };
          updateAuthChrome(nextState);
          authModalOpen = false;
          closeModal();
          showToast(`Signed in as ${nextState.user?.username || payload.username}.`, "success");
          if (typeof onSuccess === "function") await onSuccess();
        } catch (err) {
          if (errEl) errEl.textContent = err?.message || "Authentication failed.";
        } finally {
          if (submitBtn) submitBtn.disabled = false;
        }
      });
    },
  });
}

function isJobActive(job) {
  const s = String(job?.status || "").toUpperCase();
  return s === "QUEUED" || s === "RUNNING" || s === "PENDING" || s === "IN_PROGRESS";
}

function safeDecodeURIComponent(str) {
  try {
    return decodeURIComponent(str);
  } catch {
    return str;
  }
}

const FORBIDDEN_QUERY_KEYS = new Set(["__proto__", "constructor", "prototype", "query"]);

function parseHash() {
  const rawHash = window.location.hash || "#/library";
  const stripped = rawHash.startsWith("#") ? rawHash.slice(1) : rawHash;
  const [pathPart, queryPart] = stripped.split("?");
  const segments = pathPart
    .split("/")
    .map((s) => safeDecodeURIComponent(s))
    .filter(Boolean);

  const rawSeg = segments[0] || (readUiMode() === "simple" ? "simple" : "library");
  const query = new URLSearchParams(queryPart || "");
  const params = { query };
  for (const [k, v] of query.entries()) {
    if (!FORBIDDEN_QUERY_KEYS.has(k) && !Object.prototype.hasOwnProperty.call(params, k)) {
      params[k] = v;
    }
  }

  if (rawSeg === "simple") {
    if (segments[1] === "book" && segments[2]) {
      params.slug = segments[2];
      if (segments[3]) {
        params.subtab = segments[3];
      }
    } else if (segments[1] && segments[1] !== "book") {
      params.slug = segments[1];
      if (segments[2]) params.subtab = segments[2];
    }
    return { route: "simple", params };
  }

  if (rawSeg === "dashboard" || rawSeg === "catalog" || rawSeg === "bookshelf") {
    if (segments[1]) params.slug = segments[1];
    params.tab = "books";
    return { route: "library", params };
  }
  if (rawSeg === "acquire") {
    params.tab = "import";
    return { route: "library", params };
  }
  if (rawSeg === "analytics") {
    params.tab = "analytics";
    return { route: "library", params };
  }
  if (rawSeg === "audit") {
    params.tab = "audit";
    if (segments[1]) params.slug = segments[1];
    return { route: "pipeline", params };
  }
  if (rawSeg === "jobs") {
    params.tab = "jobs";
    if (segments[1]) params.jobId = segments[1];
    return { route: "pipeline", params };
  }

  const route = ROUTE_LOADERS[rawSeg] ? rawSeg : "library";
  if (route === "reader") {
    if (segments[1]) params.slug = segments[1];
    if (segments[2]) params.chapter = segments[2];
  } else if (BOOK_SCOPED_ROUTES.has(route)) {
    if (segments[1]) params.slug = segments[1];
  } else if (segments[1]) {
    params.slug = segments[1];
  }

  return { route, params };
}

function updateNavActive(route) {
  document.querySelectorAll("#sidebar-nav .nav-item").forEach((link) => {
    const isActive = link.dataset.route === route;
    link.classList.toggle("active", isActive);
    if (isActive) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  });
}

function closeMobileSidebar() {
  const shell = document.getElementById("app-shell");
  if (shell) shell.classList.remove("sidebar-mobile-open");
  const mobileBtn = document.getElementById("mobile-menu-btn");
  if (mobileBtn) mobileBtn.setAttribute("aria-expanded", "false");
}

function readUiMode() {
  try {
    return window.localStorage.getItem(UI_MODE_KEY) === "advanced" ? "advanced" : "simple";
  } catch {
    return "simple";
  }
}

function writeUiMode(mode) {
  try {
    window.localStorage.setItem(UI_MODE_KEY, mode === "advanced" ? "advanced" : "simple");
  } catch {
    // ignore
  }
}

function applyUiMode(mode) {
  const isSimple = mode !== "advanced";
  const shell = document.getElementById("app-shell");
  const simpleBar = document.getElementById("simple-topbar");
  const advBar = document.getElementById("advanced-topbar");
  if (shell) shell.classList.toggle("ui-simple", isSimple);
  if (simpleBar) simpleBar.classList.toggle("hidden", !isSimple);
  if (advBar) advBar.classList.toggle("hidden", isSimple);
  writeUiMode(isSimple ? "simple" : "advanced");
}

function mapSimpleToAdvancedHash() {
  const { route, params } = parseHash();
  if (route === "simple" && params.slug) {
    const slugEnc = encodeURIComponent(params.slug);
    if (params.subtab === "read") return `#/reader/${slugEnc}`;
    if (params.subtab === "glossary") return `#/bible/${slugEnc}`;
    return `#/pipeline/${slugEnc}`;
  }
  return "#/library";
}

function mapAdvancedToSimpleHash() {
  const { route, params } = parseHash();
  const slug = params.slug || store.getSelectedSlug();
  if (slug) {
    const slugEnc = encodeURIComponent(slug);
    if (route === "reader") return `#/simple/book/${slugEnc}/read`;
    if (route === "bible") return `#/simple/book/${slugEnc}/glossary`;
    if (route === "pipeline") return `#/simple/book/${slugEnc}/translate`;
  }
  return "#/simple";
}

function applyTheme(theme) {
  const isLight = theme === "light";
  if (isLight) {
    document.documentElement.setAttribute("data-theme", "light");
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
  const icon = document.getElementById("theme-toggle-icon");
  const label = document.getElementById("theme-toggle-label");
  const sIcon = document.getElementById("simple-theme-icon");
  const sLabel = document.getElementById("simple-theme-label");
  const nextIcon = isLight ? "☾" : "☀";
  const nextLabel = isLight ? "Dark Ink" : "Warm Parchment";
  if (icon) icon.textContent = nextIcon;
  if (label) label.textContent = nextLabel;
  if (sIcon) sIcon.textContent = nextIcon;
  if (sLabel) sLabel.textContent = nextLabel;
}

function initThemeToggle() {
  let saved = "dark";
  try {
    saved = window.localStorage.getItem(THEME_KEY) || "dark";
  } catch {
    saved = "dark";
  }
  applyTheme(saved);

  const toggleTheme = () => {
    const currentlyLight = document.documentElement.getAttribute("data-theme") === "light";
    const next = currentlyLight ? "dark" : "light";
    applyTheme(next);
    try {
      window.localStorage.setItem(THEME_KEY, next);
    } catch {
      // ignore
    }
  };

  document.getElementById("theme-toggle-btn")?.addEventListener("click", toggleTheme);
  document.getElementById("simple-theme-btn")?.addEventListener("click", toggleTheme);
}

function initUiModeControls() {
  document.getElementById("simple-to-advanced-btn")?.addEventListener("click", () => {
    const nextHash = mapSimpleToAdvancedHash();
    applyUiMode("advanced");
    if (window.location.hash === nextHash) {
      renderCurrentRoute();
    } else {
      window.location.hash = nextHash;
    }
  });

  document.getElementById("advanced-to-simple-btn")?.addEventListener("click", () => {
    const nextHash = mapAdvancedToSimpleHash();
    applyUiMode("simple");
    if (window.location.hash === nextHash) {
      renderCurrentRoute();
    } else {
      window.location.hash = nextHash;
    }
  });

  document.getElementById("simple-keys-btn")?.addEventListener("click", async () => {
    try {
      const mod = await import("./views/simple.js");
      if (typeof mod.openSimpleApiKeysModal === "function") {
        mod.openSimpleApiKeysModal();
      }
    } catch (err) {
      showToast(`Could not open API Keys: ${err?.message || err}`, "error");
    }
  });

  const openQuitModal = () => {
    const activeCount = (store.getState().jobs || []).filter(isJobActive).length;
    showModal({
      title: "Quit LoreLock Studio?",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <p style="margin:0; font-size:14px;">
            ${
              activeCount > 0
                ? `<strong style="color:var(--status-warn, #f59e0b);">${activeCount} background job(s) are still running.</strong> Quitting now will stop those jobs (finished chapters stay saved in your checkpoint) and shut down the local server.`
                : "This will cleanly stop the LoreLock Studio background server so no process keeps running."
            }
          </p>
          <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
            <button type="button" class="btn btn-secondary btn-sm" id="ll-quit-cancel" data-modal-close="1">Cancel</button>
            <button type="button" class="btn btn-primary btn-sm" id="ll-quit-confirm">Quit LoreLock</button>
          </div>
        </div>
      `,
      onMount: (modalEl) => {
        const confirmBtn = modalEl.querySelector("#ll-quit-confirm");
        confirmBtn?.addEventListener("click", async () => {
          confirmBtn.disabled = true;
          confirmBtn.textContent = "Stopping…";
          try {
            await apiPost("/api/system/shutdown", { force: activeCount > 0 });
            if (pollTimer) {
              window.clearTimeout(pollTimer);
              pollTimer = null;
            }
            closeModal();
            const viewRoot = document.getElementById("view-root");
            if (viewRoot) {
              viewRoot.innerHTML = `
                <div class="card" style="max-width:520px; margin:48px auto; padding:28px; text-align:center;">
                  <h2 style="margin-top:0;">LoreLock Studio Stopped</h2>
                  <p class="text-secondary">LoreLock Studio has stopped cleanly. You can safely close this window.</p>
                </div>
              `;
            }
            try {
              window.close();
            } catch {
              // ignore browser window.close restriction
            }
          } catch (err) {
            confirmBtn.disabled = false;
            confirmBtn.textContent = "Quit LoreLock";
            showToast(err?.message || "Failed to stop LoreLock Studio.", "error");
          }
        });
      },
    });
  };

  document.getElementById("simple-quit-btn")?.addEventListener("click", openQuitModal);
  document.getElementById("advanced-quit-btn")?.addEventListener("click", openQuitModal);
}

function initSidebarControls() {
  const shell = document.getElementById("app-shell");
  const collapseBtn = document.getElementById("sidebar-collapse-btn");
  const mobileBtn = document.getElementById("mobile-menu-btn");
  const backdrop = document.getElementById("sidebar-backdrop");

  try {
    if (window.localStorage.getItem(SIDEBAR_KEY) === "1" && shell) {
      shell.classList.add("sidebar-collapsed");
    }
  } catch {
    // ignore
  }

  if (collapseBtn && shell) {
    collapseBtn.setAttribute(
      "aria-expanded",
      String(!shell.classList.contains("sidebar-collapsed"))
    );
    collapseBtn.addEventListener("click", () => {
      const collapsed = shell.classList.toggle("sidebar-collapsed");
      collapseBtn.setAttribute("aria-expanded", String(!collapsed));
      try {
        window.localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
      } catch {
        // ignore
      }
    });
  }

  if (mobileBtn && shell) {
    mobileBtn.setAttribute(
      "aria-expanded",
      String(shell.classList.contains("sidebar-mobile-open"))
    );
    mobileBtn.addEventListener("click", () => {
      const isOpen = shell.classList.toggle("sidebar-mobile-open");
      mobileBtn.setAttribute("aria-expanded", String(isOpen));
    });
  }

  if (backdrop) {
    backdrop.addEventListener("click", closeMobileSidebar);
  }

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && shell?.classList.contains("sidebar-mobile-open")) {
      closeMobileSidebar();
      mobileBtn?.focus();
    }
  });

  document.querySelectorAll("#sidebar-nav .nav-item").forEach((el) => {
    el.addEventListener("click", closeMobileSidebar);
  });
}

function normalizeDashboardBooks(dashboard) {
  if (!dashboard || !dashboard.books) return [];
  const raw = dashboard.books;
  const list = Array.isArray(raw)
    ? raw
    : Object.entries(raw).map(([slug, rec]) => ({ slug, ...(rec || {}) }));

  return list
    .map((item) => {
      const meta = item.meta || {};
      const slug = item.slug || meta.slug || "";
      const enTitle = item.en_title || meta.en_title || slug;
      const zhTitle = item.zh_title || meta.zh_title || "";
      const author = item.author || meta.author || "";
      const genre = item.genre || meta.genre || "";
      return { slug, enTitle, zhTitle, author, genre };
    })
    .filter((b) => b.slug);
}

function syncChromeFromState(state) {
  // 1. Active Jobs Badge & Completion Tracker
  const jobsList = Array.isArray(state.jobs) ? state.jobs : [];
  if (hasInitializedJobTracker) {
    let anyFinished = false;
    for (const job of jobsList) {
      const id = String(job?.job_id || job?.id || "");
      if (!id) continue;
      const prevStatus = previousJobStatusMap.get(id);
      const currStatus = String(job?.status || "");
      if (prevStatus && isJobActive({ status: prevStatus }) && !isJobActive({ status: currStatus })) {
        anyFinished = true;
        const norm = currStatus.toLowerCase();
        const jType = String(job?.job_type || job?.type || "job");
        const jSlug = String(job?.slug || "");
        const target = jSlug ? ` for ${jSlug}` : "";
        const exitCode = job?.exit_code ?? job?.returncode;
        const ok = norm === "completed" && (exitCode === undefined || exitCode === null || Number(exitCode) === 0);
        showToast(
          ok ? `${jType} completed${target}.` : `${jType} ${norm}${target}.`,
          ok ? "success" : "error"
        );
        window.dispatchEvent(new CustomEvent("lorelock:job-finished", { detail: job }));
      }
    }
    if (anyFinished) {
      store.refreshDashboard().catch(() => {});
    }
  }
  previousJobStatusMap.clear();
  for (const job of jobsList) {
    const id = String(job?.job_id || job?.id || "");
    if (id) previousJobStatusMap.set(id, String(job?.status || ""));
  }
  if (Array.isArray(state.jobs)) {
    hasInitializedJobTracker = true;
  }

  const badge = document.getElementById("nav-jobs-badge");
  const activeCount = jobsList.filter(isJobActive).length;
  if (badge) {
    badge.textContent = String(activeCount);
    badge.classList.toggle("hidden", activeCount === 0);
  }

  // 2. Server Health Indicator
  const dot = document.getElementById("server-status-dot");
  const sideDot = document.getElementById("sidebar-status-dot");
  const label = document.getElementById("server-status-label");
  const sideText = document.getElementById("sidebar-status-text");
  const isOk = Boolean(state.health?.ok);
  const statusClass = !isOk ? "offline" : activeCount > 0 ? "busy" : "online";

  for (const el of [dot, sideDot]) {
    if (!el) continue;
    el.classList.remove("online", "offline", "busy");
    el.classList.add(statusClass);
  }
  if (label) {
    label.textContent = !isOk
      ? "Offline"
      : activeCount > 0
      ? `${activeCount} Active Job${activeCount > 1 ? "s" : ""}`
      : "Connected";
  }
  if (sideText) {
    sideText.textContent = !isOk ? "Server Offline" : "Studio Ready";
  }

  const pill = document.getElementById("server-status-pill");
  if (pill) {
    pill.style.cursor = activeCount > 0 ? "pointer" : "";
    pill.title = activeCount > 0 ? "Click to open Jobs & Logs" : "Backend connection status";
  }
  document.title = activeCount > 0 ? `(${activeCount} running) LoreLock Studio` : "LoreLock Studio";

  // 3. Topbar Active Book Selector
  const select = document.getElementById("active-book-select");
  if (select) {
    const books = normalizeDashboardBooks(state.dashboard);
    const currentVal = state.selectedSlug || "";
    const optionsHtml = books.length
      ? books
          .map((b) => {
            const title = b.zhTitle ? `${b.enTitle} (${b.zhTitle})` : b.enTitle;
            return `<option value="${escapeHtml(b.slug)}">${escapeHtml(title)}</option>`;
          })
          .join("")
      : `<option value="">No books in library</option>`;

    if (select.dataset.renderedOptions !== optionsHtml) {
      select.innerHTML = optionsHtml;
      select.dataset.renderedOptions = optionsHtml;
    }
    if (currentVal && Array.from(select.options).some((o) => o.value === currentVal)) {
      select.value = currentVal;
    }
  }
}

function initTopbarControls() {
  const select = document.getElementById("active-book-select");
  if (select) {
    select.addEventListener("change", (event) => {
      const slug = event.target.value;
      store.setSelectedSlug(slug);
      if (slug && BOOK_SCOPED_ROUTES.has(currentRouteName)) {
        const parsed = parseHash();
        if (currentRouteName === "pipeline" && parsed.params?.tab === "jobs") {
          return;
        }
        const routePrefix =
          currentRouteName === "pipeline" && parsed.params?.tab === "audit"
            ? "audit"
            : currentRouteName;
        const targetHash = `#/${routePrefix}/${encodeURIComponent(slug)}`;
        if (window.location.hash !== targetHash) {
          window.location.hash = targetHash;
        }
      }
    });
  }

  const newNovelBtn = document.getElementById("new-novel-btn");
  if (newNovelBtn) {
    newNovelBtn.addEventListener("click", () => {
      window.location.hash = "#/library?tab=import";
    });
  }

  const serverPill = document.getElementById("server-status-pill");
  if (serverPill) {
    serverPill.addEventListener("click", () => {
      const jobs = store.getState().jobs || [];
      if (jobs.some(isJobActive)) {
        window.location.hash = "#/jobs";
      }
    });
  }
}

async function renderCurrentRoute() {
  const generation = ++renderGeneration;
  const { route, params } = parseHash();
  currentRouteName = route;

  if (route === "simple") {
    applyUiMode("simple");
  } else if (ADVANCED_ROUTES.has(route)) {
    applyUiMode("advanced");
  }

  updateNavActive(route);

  if (params.slug && params.slug !== store.getSelectedSlug()) {
    store.setSelectedSlug(params.slug);
  } else if (!params.slug && BOOK_SCOPED_ROUTES.has(route)) {
    const fallbackSlug = store.getSelectedSlug();
    if (fallbackSlug) {
      params.slug = fallbackSlug;
    }
  }

  const viewRoot = document.getElementById("view-root");
  if (!viewRoot) return;

  if (typeof currentCleanup === "function") {
    try {
      currentCleanup();
    } catch (err) {
      console.error("View cleanup error:", err);
    }
    currentCleanup = null;
  }

  viewRoot.innerHTML = `
    <div class="loading-pane">
      <span class="spinner"></span>
      <span>Loading ${escapeHtml(route)}…</span>
    </div>
  `;

  try {
    const mod = await ROUTE_LOADERS[route]();
    if (generation !== renderGeneration) return;
    if (typeof mod.render !== "function") {
      throw new Error(`View "${route}" does not export render(container, params).`);
    }
    viewRoot.innerHTML = "";
    const cleanup = await mod.render(viewRoot, params);
    if (generation !== renderGeneration) {
      if (typeof cleanup === "function") cleanup();
      return;
    }
    currentCleanup = typeof cleanup === "function" ? cleanup : null;
  } catch (err) {
    if (generation !== renderGeneration) return;
    console.error(`Failed to render route "${route}":`, err);
    viewRoot.innerHTML = `
      <div class="card">
        <div class="empty-state">
          <h3>Could not load view: ${escapeHtml(route)}</h3>
          <p class="text-secondary">${escapeHtml(err.message || "Unexpected error")}</p>
          <a href="#/library" class="btn btn-secondary btn-sm">Back to Library</a>
        </div>
      </div>
    `;
    showToast(`Failed to load ${route}: ${err.message}`, "error");
  }
}

function schedulePolling() {
  if (pollTimer) window.clearTimeout(pollTimer);

  const activeCount = (store.getState().jobs || []).filter(isJobActive).length;
  const delayMs = activeCount > 0 ? 5000 : 20000;

  pollTimer = window.setTimeout(async () => {
    try {
      if (!document.hidden && navigator.onLine) {
        await Promise.allSettled([store.refreshJobs(), store.refreshHealth()]);
      }
    } finally {
      schedulePolling();
    }
  }, delayMs);
}

async function bootstrap() {
  applyUiMode(readUiMode());
  initThemeToggle();
  initUiModeControls();
  initSidebarControls();
  initTopbarControls();
  initCommandPalette({
    getBooks: () => normalizeDashboardBooks(store.getState().dashboard),
    navigate: (hash) => {
      if (!hash) return;
      const target = hash.startsWith("#") ? hash : `#${hash}`;
      if (window.location.hash === target) {
        renderCurrentRoute();
      } else {
        window.location.hash = target;
      }
    },
  });

  store.subscribe(syncChromeFromState);
  syncChromeFromState(store.getState());

  window.addEventListener("hashchange", () => {
    renderCurrentRoute();
  });

  window.addEventListener("beforeunload", (event) => {
    const jobs = store.getState().jobs || [];
    if (jobs.some(isJobActive)) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  if (!window.location.hash || window.location.hash === "#" || window.location.hash === "#/") {
    const defaultRoute = readUiMode() === "simple" ? "#/simple" : "#/library";
    window.history.replaceState(null, "", defaultRoute);
  }

  const logoutBtn = document.getElementById("auth-logout-btn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", async () => {
      try {
        await apiPost("/api/auth/logout", {});
      } catch {
        // ignore
      }
      if (typeof window !== "undefined" && "caches" in window && window.caches) {
        try {
          const cacheKeys = await window.caches.keys();
          await Promise.all(
            cacheKeys
              .filter((key) => String(key).startsWith("lorelock-api-"))
              .map((key) => window.caches.delete(key))
          );
        } catch {
          // ignore cache cleanup errors
        }
      }
      try {
        await clearAllOfflineBooks();
      } catch {
        // ignore offline IndexedDB cleanup errors
      }
      previousJobStatusMap.clear();
      hasInitializedJobTracker = false;
      store.setState({ dashboard: null, jobs: [] });
      store.setSelectedSlug("");
      const next = { ...currentAuthState, authenticated: false, user: null };
      updateAuthChrome(next);
      showToast("Signed out.", "info");
      if (next.auth_enabled) {
        openAuthPromptModal(next, async () => {
          await Promise.allSettled([store.refreshDashboard(), store.refreshJobs()]);
          await renderCurrentRoute();
        });
      }
    });
  }

  window.addEventListener("lorelock:auth-changed", (event) => {
    if (event?.detail && typeof event.detail === "object") {
      updateAuthChrome(event.detail);
    }
  });

  window.addEventListener("lorelock:auth-required", async () => {
    try {
      const status = await apiGet("/api/auth/status");
      updateAuthChrome(status);
      if (status?.auth_enabled && !status?.authenticated) {
        openAuthPromptModal(status, async () => {
          await Promise.allSettled([store.refreshDashboard(), store.refreshJobs()]);
          await renderCurrentRoute();
        });
      }
    } catch {
      // ignore
    }
  });

  let authStatus = { auth_enabled: false, authenticated: false, user: null, needs_setup: false };
  try {
    authStatus = await apiGet("/api/auth/status");
  } catch {
    authStatus = { auth_enabled: false, authenticated: false, user: null, needs_setup: false };
  }
  updateAuthChrome(authStatus);

  if (authStatus?.auth_enabled && !authStatus?.authenticated) {
    await store.refreshHealth().catch(() => {});
    openAuthPromptModal(authStatus, async () => {
      await Promise.allSettled([
        store.refreshHealth(),
        store.refreshDashboard(),
        store.refreshJobs(),
      ]);
      await renderCurrentRoute();
    });
    schedulePolling();
    return;
  }

  await Promise.allSettled([
    store.refreshHealth(),
    store.refreshDashboard(),
    store.refreshJobs(),
  ]);

  await renderCurrentRoute();
  schedulePolling();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
}

bootstrap();
