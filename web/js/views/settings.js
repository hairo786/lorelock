/**
 * LoreLock Studio - Settings, API Keys & Anti-Calque Dictionary Editor View.
 */

import {
  apiDelete,
  apiGet,
  apiPost,
  apiPut,
  closeModal,
  escapeHtml,
  showModal,
  showToast,
} from "../api.js";

const PROVIDER_CARDS = [
  {
    id: "gemini",
    name: "Google Gemini",
    envVar: "GEMINI_API_KEY",
    description: "Powers gemini-3.8-flash and Gemini Batch / Flex translation & Pass 1 extraction.",
  },
  {
    id: "anthropic",
    name: "Anthropic Claude",
    envVar: "ANTHROPIC_API_KEY",
    description: "Powers Claude Sonnet 5.5 anchor extraction, Haiku 5.5 translation, and Literary Escalation.",
  },
  {
    id: "deepseek",
    name: "DeepSeek",
    envVar: "DEEPSEEK_API_KEY",
    description: "Low-cost OpenAI-compatible translation and Subtext Scout backend.",
  },
  {
    id: "openrouter",
    name: "OpenRouter (1 Key for All Models)",
    envVar: "OPENROUTER_API_KEY",
    description: "Use a single OpenRouter API key to route across Gemini, Claude, DeepSeek, and more.",
  },
  {
    id: "openai",
    name: "OpenAI — GPT-5 / GPT-6 / GPT-4o & TTS",
    envVar: "OPENAI_API_KEY",
    description: "Powers GPT-5, GPT-6, and GPT-4o novel translation & Story Bible extraction, plus neural TTS audiobooks (gpt-4o-mini-tts / tts-1).",
  },
  {
    id: "local",
    name: "Local OpenAI-Compatible Server",
    envVar: "LOCAL_API_KEY",
    baseUrlEnvVar: "LOCAL_BASE_URL",
    isLocal: true,
    description: "Connect to a local llama.cpp, Ollama, LM Studio, or vLLM OpenAI-compatible endpoint (API key optional).",
  },
];

const CALQUE_LANGS = [
  {
    id: "zh",
    label: "Chinese (ZH)",
    shortName: "Chinese",
    sourceTermLabel: "Chinese idiom",
    placeholderTerm: "画蛇添足",
    placeholderGuide: "overdo it / ruin by adding flourishes",
  },
  {
    id: "ja",
    label: "Japanese (JA)",
    shortName: "Japanese",
    sourceTermLabel: "Japanese expression",
    placeholderTerm: "仕方ない",
    placeholderGuide: "it can't be helped / had no choice",
  },
  {
    id: "ko",
    label: "Korean (KO)",
    shortName: "Korean",
    sourceTermLabel: "Korean expression",
    placeholderTerm: "상태창",
    placeholderGuide: "Status Window",
  },
];

function isSafeAuthorizeUrl(url) {
  if (typeof url !== "string") return false;
  const trimmed = url.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith("/")) return !trimmed.startsWith("//");
  return trimmed.startsWith("https://") || trimmed.startsWith("http://");
}

function normalizeProvidersResponse(res) {
  const providerStates = {
    gemini: { configured: false, has_key: false, masked: "" },
    anthropic: { configured: false, has_key: false, masked: "" },
    deepseek: { configured: false, has_key: false, masked: "" },
    openrouter: { configured: false, has_key: false, masked: "" },
    openai: { configured: false, has_key: false, masked: "" },
    local: { configured: true, has_key: false, masked: "", base_url: "http://127.0.0.1:8080/v1" },
  };
  const defaults = {
    budget_cap_usd: 95.0,
    default_provider: "anthropic",
    default_service_tier: "standard",
    lookahead_pct: 10,
  };
  const secretStorage = {
    backend: String(res?.secret_storage?.backend || ""),
    encrypted: Boolean(res?.secret_storage?.encrypted),
  };

  if (!res || typeof res !== "object") {
    return { providerStates, defaults, secretStorage };
  }

  const rawProviders = res.providers || res;
  if (Array.isArray(rawProviders)) {
    for (const item of rawProviders) {
      const id = String(item?.id || item?.provider || item?.name || "").toLowerCase();
      if (providerStates[id]) {
        const masked = item.masked || item.masked_key || "";
        const hasKey = Boolean(item.has_key ?? masked);
        providerStates[id] = {
          ...providerStates[id],
          configured: Boolean(item.configured ?? item.is_configured ?? hasKey),
          has_key: hasKey,
          masked,
          ...(item.base_url ? { base_url: String(item.base_url) } : {}),
        };
      }
    }
  } else if (rawProviders && typeof rawProviders === "object") {
    for (const id of Object.keys(providerStates)) {
      const cardMeta = PROVIDER_CARDS.find((c) => c.id === id);
      const entry = rawProviders[id] || rawProviders[id.toUpperCase()] || (cardMeta ? rawProviders[cardMeta.envVar] : null);
      if (entry && typeof entry === "object") {
        const masked = entry.masked || entry.masked_key || "";
        const hasKey = Boolean(entry.has_key ?? masked);
        providerStates[id] = {
          ...providerStates[id],
          configured: Boolean(entry.configured ?? entry.is_configured ?? hasKey),
          has_key: hasKey,
          masked,
          ...(entry.base_url ? { base_url: String(entry.base_url) } : {}),
        };
      } else if (typeof entry === "string" && entry) {
        providerStates[id] = { ...providerStates[id], configured: true, has_key: true, masked: entry };
      }
    }
  }

  const defSource = res.defaults || res.studio || res;
  if (defSource.budget_cap_usd !== undefined && defSource.budget_cap_usd !== null) {
    defaults.budget_cap_usd = Number(defSource.budget_cap_usd);
  }
  if (defSource.default_provider) {
    defaults.default_provider = String(defSource.default_provider);
  }
  if (defSource.default_service_tier) {
    defaults.default_service_tier = String(defSource.default_service_tier);
  }
  if (defSource.lookahead_pct !== undefined && defSource.lookahead_pct !== null) {
    const pct = Number(defSource.lookahead_pct);
    if (Number.isFinite(pct)) {
      defaults.lookahead_pct = Math.max(0, Math.min(25, pct));
    }
  }

  return { providerStates, defaults, secretStorage };
}

function normalizeCalquesResponse(res) {
  if (res && typeof res === "object" && res.calques && typeof res.calques === "object" && !Array.isArray(res.calques)) {
    return { wrapped: true, dict: { ...res.calques } };
  }
  if (res && typeof res === "object" && !Array.isArray(res)) {
    return { wrapped: false, dict: { ...res } };
  }
  return { wrapped: false, dict: {} };
}

export async function render(container) {
  let aborted = false;

  const onBeforeUnload = (event) => {
    if (calqueDirty) {
      event.preventDefault();
      event.returnValue = "";
    }
  };
  window.addEventListener("beforeunload", onBeforeUnload);

  let providerStates = {
    gemini: { configured: false, has_key: false, masked: "" },
    anthropic: { configured: false, has_key: false, masked: "" },
    deepseek: { configured: false, has_key: false, masked: "" },
    openrouter: { configured: false, has_key: false, masked: "" },
    openai: { configured: false, has_key: false, masked: "" },
    local: { configured: true, has_key: false, masked: "", base_url: "http://127.0.0.1:8080/v1" },
  };
  let defaults = {
    budget_cap_usd: 95.0,
    default_provider: "anthropic",
    default_service_tier: "standard",
    lookahead_pct: 10,
  };
  let secretStorage = { backend: "", encrypted: false };
  const keyInputs = { gemini: "", anthropic: "", deepseek: "", openrouter: "", openai: "", local: "" };
  const keyVisible = { gemini: false, anthropic: false, deepseek: false, openrouter: false, openai: false, local: false };
  let localBaseUrlInput = "http://127.0.0.1:8080/v1";
  const providerTestStatus = {}; // id -> { state: "testing"|"pass"|"fail", message: string }

  let activeCalqueLang = "zh";
  let calquesWrapped = false;
  let calqueEntries = []; // Array of { id, key, value }
  let nextEntryId = 1;
  let calqueSearch = "";
  let calqueDirty = false;
  let newIdiom = "";
  let newGuidance = "";

  // v5.0 Auth & RBAC state
  let authStatus = { auth_enabled: false, has_users: false, needs_setup: true, setup_token_required: false, authenticated: false, user: null };
  let authUsers = [];
  let workspacesList = [{ id: "default", name: "Default Workspace", book_count: 0, is_default: true }];
  let newWorkspaceForm = { id: "", name: "" };
  let authSetupForm = { username: "admin", display_name: "Studio Admin", password: "", setup_token: "" };
  let newUserForm = { username: "", display_name: "", password: "", role: "reader", workspace: "default" };
  let tokenLabel = "OPDS / CLI Token";
  let lastCreatedToken = "";
  let lastResetTokenInfo = null;
  let authBusy = false;

  // v6.0 System, Security & Database state
  let tlsState = null;
  let tlsHostnamesInput = "";
  let tlsBusy = false;
  let oidcConfig = null;
  let winSchedulerState = null;
  let winSchedulerInterval = "60";
  let winSchedulerBusy = false;
  let dbStatus = null;
  let dbSyncBusy = false;
  let networkShare = null;
  let networkShareRefreshing = false;

  let activeSettingsTab = "ai"; // "ai" | "calques" | "system"
  let calquesLoaded = false;
  let calquesLoading = false;
  let systemLoaded = false;
  let systemLoading = false;

  let savingProviderId = "";
  let removingProviderId = "";
  let savingDefaults = false;
  let savingCalques = false;
  let runningSmokeFor = "";

  function getActiveCalqueLangMeta() {
    return CALQUE_LANGS.find((l) => l.id === activeCalqueLang) || CALQUE_LANGS[0];
  }

  function getFilteredCalques() {
    const q = calqueSearch.trim().toLowerCase();
    if (!q) return calqueEntries;
    return calqueEntries.filter(
      (row) => row.key.toLowerCase().includes(q) || row.value.toLowerCase().includes(q)
    );
  }

  function renderCalqueTable() {
    const tbody = container.querySelector("#calque-table-body");
    const countEl = container.querySelector("#calque-count");
    const dirtyBadge = container.querySelector("#calque-dirty-badge");
    const activeLangMeta = getActiveCalqueLangMeta();
    if (dirtyBadge) {
      dirtyBadge.style.display = calqueDirty ? "inline-flex" : "none";
    }

    const filtered = getFilteredCalques();
    if (countEl) {
      countEl.textContent = calqueSearch.trim()
        ? `Showing ${filtered.length} of ${calqueEntries.length} rules`
        : `${calqueEntries.length} rules`;
    }
    if (!tbody) return;

    if (filtered.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="3" style="text-align:center; color:var(--text-muted, #94a3b8); padding:1rem;">
            ${calqueEntries.length === 0 ? "No anti-calque rules defined yet." : "No rules match your search."}
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = filtered
      .map(
        (row) => `
          <tr data-calque-id="${row.id}">
            <td style="width:28%; font-weight:600; vertical-align:middle;">
              <input
                type="text"
                class="input calque-key-input"
                data-entry-id="${row.id}"
                value="${escapeHtml(row.key)}"
                aria-label="${escapeHtml(activeLangMeta.sourceTermLabel)}"
                placeholder="${escapeHtml(activeLangMeta.placeholderTerm)}"
                style="width:100%; font-weight:600;"
              />
            </td>
            <td style="vertical-align:middle;">
              <input
                type="text"
                class="input calque-value-input"
                data-entry-id="${row.id}"
                value="${escapeHtml(row.value)}"
                aria-label="Natural English guidance"
                placeholder="${escapeHtml(activeLangMeta.placeholderGuide)}"
                style="width:100%;"
              />
            </td>
            <td style="width:90px; text-align:right; vertical-align:middle;">
              <button
                class="btn btn-danger calque-delete-btn"
                data-entry-id="${row.id}"
                style="padding:0.3rem 0.65rem; font-size:0.8rem;"
              >
                Delete
              </button>
            </td>
          </tr>
        `
      )
      .join("");

    tbody.querySelectorAll(".calque-key-input").forEach((input) => {
      input.addEventListener("input", (e) => {
        const id = Number(e.target.getAttribute("data-entry-id"));
        const entry = calqueEntries.find((item) => item.id === id);
        if (entry) {
          entry.key = e.target.value;
          markCalquesDirty();
        }
      });
    });

    tbody.querySelectorAll(".calque-value-input").forEach((input) => {
      input.addEventListener("input", (e) => {
        const id = Number(e.target.getAttribute("data-entry-id"));
        const entry = calqueEntries.find((item) => item.id === id);
        if (entry) {
          entry.value = e.target.value;
          markCalquesDirty();
        }
      });
    });

    tbody.querySelectorAll(".calque-delete-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = Number(btn.getAttribute("data-entry-id"));
        calqueEntries = calqueEntries.filter((item) => item.id !== id);
        calqueDirty = true;
        renderCalqueTable();
      });
    });
  }

  function markCalquesDirty() {
    calqueDirty = true;
    const dirtyBadge = container.querySelector("#calque-dirty-badge");
    if (dirtyBadge) dirtyBadge.style.display = "inline-flex";
  }

  async function saveProviderKey(providerId) {
    const newKey = String(keyInputs[providerId] || "").trim();
    const isLocal = providerId === "local";
    const localUrl = isLocal ? String(localBaseUrlInput || "").trim() : "";

    if (isLocal) {
      if (!localUrl && !newKey) {
        showToast("Enter a LOCAL_BASE_URL (or optional LOCAL_API_KEY) first.", "info");
        return;
      }
    } else if (!newKey) {
      showToast("Enter a new API key first — leaving blank keeps the existing key untouched.", "info");
      return;
    }

    savingProviderId = providerId;
    renderView();

    try {
      const payload = isLocal
        ? {
            providers: {
              local: {
                ...(localUrl ? { base_url: localUrl } : {}),
                ...(newKey ? { api_key: newKey } : {}),
              },
            },
            ...(localUrl ? { LOCAL_BASE_URL: localUrl } : {}),
            ...(newKey ? { LOCAL_API_KEY: newKey } : {}),
          }
        : {
            providers: {
              [providerId]: newKey,
            },
            [providerId]: newKey,
          };
      const res = await apiPut("/api/settings/providers", payload);
      if (aborted) return;

      keyInputs[providerId] = "";
      if (res && typeof res === "object") {
        const normalized = normalizeProvidersResponse(res);
        providerStates = normalized.providerStates;
        secretStorage = normalized.secretStorage;
        if (normalized.providerStates.local?.base_url) {
          localBaseUrlInput = normalized.providerStates.local.base_url;
        }
      } else {
        await reloadProviders();
      }
      showToast(isLocal ? "Saved Local OpenAI-Compatible server settings." : `Saved ${providerId.toUpperCase()} API key.`, "success");
    } catch (err) {
      if (!aborted) {
        showToast(`Failed to save ${providerId} settings: ${err?.message || err}`, "error");
      }
    } finally {
      if (!aborted) {
        savingProviderId = "";
        renderView();
      }
    }
  }

  async function testProviderKeyInline(providerId) {
    const isLocal = providerId === "local";
    const rawKey = String(keyInputs[providerId] || "").trim();
    const baseUrl = isLocal ? String(localBaseUrlInput || providerStates.local?.base_url || "").trim() : "";
    const statusEl = container.querySelector(`[data-provider-test-status="${providerId}"]`);
    const testBtn = container.querySelector(`[data-test-provider="${providerId}"]`);

    if (!isLocal && !rawKey && !providerStates[providerId]?.configured) {
      providerTestStatus[providerId] = { state: "fail", message: "Enter or save an API key first." };
      if (statusEl) {
        statusEl.style.color = "var(--status-warn, #f59e0b)";
        statusEl.textContent = "Enter or save an API key first.";
      }
      return;
    }

    providerTestStatus[providerId] = { state: "testing", message: "Testing connection..." };
    if (testBtn) {
      testBtn.disabled = true;
      testBtn.textContent = "Testing...";
    }
    if (statusEl) {
      statusEl.style.color = "var(--text-muted, #94a3b8)";
      statusEl.textContent = "Testing connection...";
    }

    try {
      const payload = {};
      if (rawKey) payload.api_key = rawKey;
      if (isLocal && baseUrl) payload.base_url = baseUrl;
      const res = await apiPost(`/api/settings/providers/${encodeURIComponent(providerId)}/test`, payload);
      if (aborted) return;
      if (res?.ok) {
        const msg = `✓ ${res.message || "Connected"}`;
        providerTestStatus[providerId] = { state: "pass", message: msg };
        if (statusEl) {
          statusEl.style.color = "var(--status-pass, #22c55e)";
          statusEl.textContent = msg;
        }
      } else {
        const msg = `✗ ${res?.error || "Connection failed."}`;
        providerTestStatus[providerId] = { state: "fail", message: msg };
        if (statusEl) {
          statusEl.style.color = "var(--status-fail, #ef4444)";
          statusEl.textContent = msg;
        }
      }
    } catch (err) {
      if (aborted) return;
      const msg = `✗ ${err?.message || "Connection test failed."}`;
      providerTestStatus[providerId] = { state: "fail", message: msg };
      if (statusEl) {
        statusEl.style.color = "var(--status-fail, #ef4444)";
        statusEl.textContent = msg;
      }
    } finally {
      if (!aborted && testBtn) {
        testBtn.disabled = false;
        testBtn.textContent = isLocal ? "Test Connection" : "Test Key";
      }
    }
  }

  async function removeProviderKey(providerId) {
    if (removingProviderId || savingProviderId) return;
    removingProviderId = providerId;
    renderView();
    try {
      const res = await apiDelete(`/api/settings/providers/${encodeURIComponent(providerId)}`);
      if (aborted) return;
      keyInputs[providerId] = "";
      if (res && typeof res === "object") {
        const normalized = normalizeProvidersResponse(res);
        providerStates = normalized.providerStates;
        secretStorage = normalized.secretStorage;
      }
      const card = PROVIDER_CARDS.find((c) => c.id === providerId);
      showToast(`Removed API key for ${card ? card.name : providerId.toUpperCase()}.`, "info");
    } catch (err) {
      if (!aborted) {
        showToast(`Failed to remove ${providerId} key: ${err?.message || err}`, "error");
      }
    } finally {
      if (!aborted) {
        removingProviderId = "";
        renderView();
      }
    }
  }

  async function saveStudioDefaults() {
    savingDefaults = true;
    renderView();

    try {
      const rawPct = Number(defaults.lookahead_pct);
      const safePct = Number.isFinite(rawPct) ? Math.max(0, Math.min(25, rawPct)) : 10;
      const payload = {
        budget_cap_usd: Math.max(0, Number(defaults.budget_cap_usd) || 0),
        default_provider: defaults.default_provider,
        default_service_tier: defaults.default_service_tier,
        lookahead_pct: safePct,
      };
      const res = await apiPut("/api/settings/providers", payload);
      if (aborted) return;
      if (res && typeof res === "object") {
        const normalized = normalizeProvidersResponse(res);
        providerStates = normalized.providerStates;
        defaults = normalized.defaults;
      }
      showToast("Saved studio defaults.", "success");
    } catch (err) {
      if (!aborted) {
        showToast(`Failed to save defaults: ${err?.message || err}`, "error");
      }
    } finally {
      if (!aborted) {
        savingDefaults = false;
        renderView();
      }
    }
  }

  async function runSmokeTest(providerId) {
    if (runningSmokeFor) return;
    runningSmokeFor = providerId;
    renderView();

    try {
      const res = await apiPost("/api/jobs", {
        type: "smoke",
        provider: providerId,
      });
      if (aborted) return;
      const jobId = res?.id || res?.job_id || res?.job?.id;
      showToast(`Started ${providerId} smoke test.`, "success");
      if (jobId) {
        window.location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
      }
    } catch (err) {
      if (!aborted) {
        showToast(`Smoke test failed to launch: ${err?.message || err}`, "error");
      }
    } finally {
      if (!aborted) {
        runningSmokeFor = "";
        renderView();
      }
    }
  }

  async function saveAllCalques() {
    const activeLangMeta = getActiveCalqueLangMeta();
    const dict = {};
    for (const row of calqueEntries) {
      const k = row.key.trim();
      const v = row.value.trim();
      if (!k) {
        showToast(`All anti-calque rules must have a non-empty ${activeLangMeta.sourceTermLabel} key.`, "warning");
        return;
      }
      if (!v) {
        showToast(`Guidance for "${k}" cannot be empty.`, "warning");
        return;
      }
      if (Object.prototype.hasOwnProperty.call(dict, k)) {
        showToast(`Duplicate ${activeLangMeta.sourceTermLabel} key "${k}" found. Please keep keys unique.`, "warning");
        return;
      }
      dict[k] = v;
    }

    savingCalques = true;
    renderView();

    try {
      const payload = calquesWrapped ? { calques: dict } : dict;
      const res = await apiPut(`/api/calques?lang=${encodeURIComponent(activeCalqueLang)}`, payload);
      if (aborted) return;
      if (res && typeof res === "object" && Object.keys(res).length > 0) {
        const parsed = normalizeCalquesResponse(res);
        calquesWrapped = parsed.wrapped;
        calqueEntries = Object.entries(parsed.dict).map(([key, value]) => ({
          id: nextEntryId++,
          key,
          value: String(value ?? ""),
        }));
      }
      calqueDirty = false;
      showToast(`Saved ${Object.keys(dict).length} ${activeCalqueLang.toUpperCase()} anti-calque rules.`, "success");
    } catch (err) {
      if (!aborted) {
        showToast(`Failed to save calques: ${err?.message || err}`, "error");
      }
    } finally {
      if (!aborted) {
        savingCalques = false;
        renderView();
      }
    }
  }

  async function reloadProviders() {
    const res = await apiGet("/api/settings/providers");
    if (aborted) return;
    const parsed = normalizeProvidersResponse(res);
    providerStates = parsed.providerStates;
    defaults = parsed.defaults;
    if (parsed.providerStates.local?.base_url) {
      localBaseUrlInput = parsed.providerStates.local.base_url;
    }
  }

  async function loadCalquesForLang(lang) {
    activeCalqueLang = lang;
    calqueDirty = false;
    try {
      const calquesRes = await apiGet(`/api/calques?lang=${encodeURIComponent(lang)}`);
      if (aborted) return;
      const parsedCalques = normalizeCalquesResponse(calquesRes);
      calquesWrapped = parsedCalques.wrapped;
      calqueEntries = Object.entries(parsedCalques.dict).map(([key, value]) => ({
        id: nextEntryId++,
        key,
        value: String(value ?? ""),
      }));
    } catch (err) {
      if (!aborted) showToast(`Failed to load ${lang.toUpperCase()} calques: ${err?.message || err}`, "error");
    }
    renderView();
  }

  async function reloadAuthState() {
    try {
      const [st, wsRes] = await Promise.all([
        apiGet("/api/auth/status"),
        apiGet("/api/workspaces").catch(() => null),
      ]);
      if (aborted) return;
      authStatus = st || authStatus;
      if (typeof window !== "undefined") {
        window.__LORELOCK_AUTH__ = authStatus;
        window.dispatchEvent(new CustomEvent("lorelock:auth-changed", { detail: authStatus }));
      }
      if (wsRes && Array.isArray(wsRes.workspaces)) {
        workspacesList = wsRes.workspaces;
      }
      if (!authStatus.auth_enabled || authStatus.user?.role === "admin") {
        try {
          const uRes = await apiGet("/api/auth/users");
          if (!aborted) authUsers = Array.isArray(uRes?.users) ? uRes.users : [];
        } catch {
          authUsers = [];
        }
      } else {
        authUsers = [];
      }
    } catch {
      // ignore
    }
  }

  function settleResult(settled) {
    if (settled.status === "fulfilled") {
      return settled.value ?? {};
    }
    return {
      _error: settled.reason?.message || "Unavailable",
      _status: settled.reason?.status || 0,
    };
  }

  async function loadV6SystemData() {
    const [oidcRes, tlsRes, winRes, dbRes, shareRes] = await Promise.allSettled([
      apiGet("/api/auth/oidc/config"),
      apiGet("/api/security/tls"),
      apiGet("/api/scheduler/windows"),
      apiGet("/api/db/status"),
      apiGet("/api/network/share"),
    ]);
    if (aborted) return;
    oidcConfig = settleResult(oidcRes);
    tlsState = settleResult(tlsRes);
    winSchedulerState = settleResult(winRes);
    dbStatus = settleResult(dbRes);
    networkShare = settleResult(shareRes);
  }

  async function copyTextToClipboard(text, label = "URL") {
    const val = String(text || "").trim();
    if (!val) return;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(val);
      } else {
        const ta = document.createElement("textarea");
        ta.value = val;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      showToast(`Copied ${label} to clipboard.`, "success");
    } catch {
      showToast(`Could not copy ${label}.`, "warning");
    }
  }

  function formatSizeBytes(bytes) {
    const n = Number(bytes || 0);
    if (!Number.isFinite(n) || n <= 0) return "0 B";
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  }

  function renderUnavailableNotice(state, fallbackLabel) {
    const status = state?._status;
    const msg =
      status === 401 || status === 403
        ? "Administrator privileges are required to view or manage this section."
        : state?._error || fallbackLabel;
    return `<p style="margin:0; font-size:0.83rem; color:var(--text-muted, #94a3b8);">${escapeHtml(msg)}</p>`;
  }

  function renderOidcSummary() {
    if (!oidcConfig || oidcConfig._error) {
      return `
        <div style="padding:0.65rem 0.85rem; border-radius:6px; border:1px solid var(--border-subtle, #334155); font-size:0.82rem;">
          <strong>OIDC SSO Status:</strong>
          <span style="color:var(--text-muted, #94a3b8);">${escapeHtml(oidcConfig?._error || "Not loaded")}</span>
        </div>
      `;
    }
    const enabled = Boolean(oidcConfig.oidc_enabled);
    const trusted = Boolean(oidcConfig.trusted_header_enabled);
    return `
      <div style="padding:0.65rem 0.85rem; border-radius:6px; border:1px solid var(--border-subtle, #334155); font-size:0.82rem; display:flex; flex-direction:column; gap:0.35rem;">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
          <div>
            <strong>OIDC Single Sign-On</strong>
            ${oidcConfig.provider_name ? `<span style="color:var(--text-muted, #94a3b8);"> · Provider: <code>${escapeHtml(oidcConfig.provider_name)}</code></span>` : ""}
          </div>
          <span class="badge ${enabled ? "badge-pass" : "badge-muted"}">${enabled ? "OIDC Configured" : "OIDC Disabled"}</span>
        </div>
        <div style="color:var(--text-muted, #94a3b8); display:flex; flex-wrap:wrap; gap:0.75rem;">
          ${enabled && oidcConfig.redirect_uri ? `<span>Redirect URI: <code>${escapeHtml(oidcConfig.redirect_uri)}</code></span>` : "<span>Set <code>LORELOCK_OIDC_*</code> env vars to enable OIDC login.</span>"}
          <span>Trusted Proxy Header: <code>${trusted ? escapeHtml(oidcConfig.trusted_header_name || "enabled") : "off"}</code></span>
          ${enabled && isSafeAuthorizeUrl(oidcConfig.authorize_endpoint) ? `<a href="${escapeHtml(oidcConfig.authorize_endpoint.trim())}" style="color:var(--accent-gold);">Sign in with SSO &rarr;</a>` : ""}
        </div>
      </div>
    `;
  }

  function renderAuthSection() {
    const isEnabled = Boolean(authStatus?.auth_enabled);
    const needsSetup = Boolean(authStatus?.needs_setup);
    const isAdmin = !isEnabled || authStatus?.user?.role === "admin";

    return `
      <div class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem; margin-bottom:0.85rem;">
          <div>
            <h2 style="margin:0; font-size:1.05rem;">Security &amp; Multi-User Access (RBAC)</h2>
            <p style="margin:0.2rem 0 0; font-size:0.83rem; color:var(--text-muted, #94a3b8);">
              Protect LAN &amp; OPDS access with scrypt-hashed accounts (<code>admin</code>, <code>editor</code>, <code>reader</code>), OIDC SSO, and personal API tokens.
            </p>
          </div>
          <span class="badge ${isEnabled ? "badge-pass" : "badge-muted"}">
            ${isEnabled ? "Auth Enabled" : "Local Single-User Mode"}
          </span>
        </div>

        <div style="margin-bottom:0.85rem;">
          ${renderOidcSummary()}
        </div>

        ${
          needsSetup
            ? `
              <form id="auth-setup-form" class="form-grid" style="margin-top:0.5rem;">
                <div>
                  <label for="auth-setup-user">Initial Admin Username</label>
                  <input id="auth-setup-user" class="input" value="${escapeHtml(authSetupForm.username)}" required />
                </div>
                <div>
                  <label for="auth-setup-display">Display Name</label>
                  <input id="auth-setup-display" class="input" value="${escapeHtml(authSetupForm.display_name)}" />
                </div>
                <div>
                  <label for="auth-setup-pass">Admin Password (min 6 chars)</label>
                  <input id="auth-setup-pass" class="input" type="password" minlength="6" value="${escapeHtml(authSetupForm.password)}" required />
                </div>
                ${
                  authStatus?.setup_token_required
                    ? `
                      <div>
                        <label for="auth-setup-token">One-Time Setup Token</label>
                        <input id="auth-setup-token" class="input" autocomplete="off" placeholder="Paste token from server console" value="${escapeHtml(authSetupForm.setup_token)}" required />
                        <p style="margin:0.25rem 0 0; font-size:0.76rem; color:var(--text-muted, #94a3b8);">
                          Printed to the server console (or <code>LORELOCK_SETUP_TOKEN</code>). Or run <code>python -m src.cli auth init</code>.
                        </p>
                      </div>
                    `
                    : ""
                }
                <div style="display:flex; align-items:flex-end;">
                  <button type="submit" class="btn btn-primary" ${authBusy ? "disabled" : ""}>Create Admin &amp; Enable Auth</button>
                </div>
              </form>
            `
            : !isAdmin
            ? `<p style="font-size:0.85rem; color:var(--text-muted, #94a3b8); margin:0;">Signed in as <strong>${escapeHtml(authStatus?.user?.username || "")}</strong> (${escapeHtml(authStatus?.user?.role || "")}). Administrator privileges are required to manage users.</p>`
            : `
              <div style="display:flex; flex-direction:column; gap:1rem;">
                <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:0.75rem;">
                  <label class="checkbox-row">
                    <input type="checkbox" id="auth-toggle-enabled" ${isEnabled ? "checked" : ""} ${authBusy ? "disabled" : ""} />
                    <span>Require login for API, Studio UI &amp; OPDS feeds</span>
                  </label>
                </div>

                <div class="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Username</th>
                        <th>Display Name</th>
                        <th>Role</th>
                        <th>Workspace</th>
                        <th>Active</th>
                        <th style="text-align:right;">Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${authUsers
                        .map(
                          (u) => `
                            <tr>
                              <td class="font-mono">${escapeHtml(u.username)}</td>
                              <td>${escapeHtml(u.display_name || u.username)}</td>
                              <td>
                                <select class="select auth-role-select" data-username="${escapeHtml(u.username)}" style="padding:0.25rem 0.45rem; font-size:0.82rem;">
                                  ${["reader", "editor", "admin"]
                                    .map((r) => `<option value="${r}" ${u.role === r ? "selected" : ""}>${r}</option>`)
                                    .join("")}
                                </select>
                              </td>
                              <td>
                                <select class="select auth-ws-select font-mono" data-username="${escapeHtml(u.username)}" style="padding:0.25rem 0.45rem; font-size:0.82rem;">
                                  ${Array.from(new Set([...workspacesList.map((w) => w.id), u.workspace || "default"]))
                                    .map((wsId) => `<option value="${escapeHtml(wsId)}" ${(u.workspace || "default") === wsId ? "selected" : ""}>${escapeHtml(wsId)}</option>`)
                                    .join("")}
                                </select>
                              </td>
                              <td>${u.active ? "Yes" : "No"}</td>
                              <td style="text-align:right; white-space:nowrap;">
                                <button type="button" class="btn btn-secondary auth-reset-token-user" data-username="${escapeHtml(u.username)}" ${authBusy ? "disabled" : ""} style="padding:0.25rem 0.55rem; font-size:0.78rem; margin-right:0.35rem;">Reset Token</button>
                                <button type="button" class="btn btn-danger auth-delete-user" data-username="${escapeHtml(u.username)}" ${authBusy ? "disabled" : ""} style="padding:0.25rem 0.6rem; font-size:0.78rem;">Delete</button>
                              </td>
                            </tr>
                          `
                        )
                        .join("")}
                    </tbody>
                  </table>
                </div>

                ${
                  lastResetTokenInfo
                    ? `<div style="padding:0.65rem 0.85rem; border-radius:6px; background:rgba(245,158,11,0.12); border:1px solid rgba(245,158,11,0.35); font-size:0.82rem;"><strong>One-Time Reset Token for <code>${escapeHtml(lastResetTokenInfo.username)}</code>:</strong> <code class="font-mono">${escapeHtml(lastResetTokenInfo.reset_token)}</code> <span style="color:var(--text-muted, #94a3b8);">(expires ${escapeHtml(lastResetTokenInfo.expires_at || "in 30m")})</span></div>`
                    : ""
                }

                <form id="auth-add-user-form" class="form-grid">
                  <div>
                    <label for="auth-new-user">New Username</label>
                    <input id="auth-new-user" class="input" value="${escapeHtml(newUserForm.username)}" placeholder="e.g. reader1" required />
                  </div>
                  <div>
                    <label for="auth-new-display">Display Name</label>
                    <input id="auth-new-display" class="input" value="${escapeHtml(newUserForm.display_name)}" placeholder="Reader Name" />
                  </div>
                  <div>
                    <label for="auth-new-role">Role</label>
                    <select id="auth-new-role" class="select">
                      <option value="reader" ${newUserForm.role === "reader" ? "selected" : ""}>reader</option>
                      <option value="editor" ${newUserForm.role === "editor" ? "selected" : ""}>editor</option>
                      <option value="admin" ${newUserForm.role === "admin" ? "selected" : ""}>admin</option>
                    </select>
                  </div>
                  <div>
                    <label for="auth-new-ws">Workspace</label>
                    <select id="auth-new-ws" class="select font-mono">
                      ${workspacesList
                        .map((w) => `<option value="${escapeHtml(w.id)}" ${newUserForm.workspace === w.id ? "selected" : ""}>${escapeHtml(w.id)}</option>`)
                        .join("")}
                    </select>
                  </div>
                  <div style="display:flex; gap:0.5rem; align-items:flex-end;">
                    <div style="flex:1;">
                      <label for="auth-new-pass">Password</label>
                      <input id="auth-new-pass" class="input" type="password" minlength="6" value="${escapeHtml(newUserForm.password)}" required />
                    </div>
                    <button type="submit" class="btn btn-secondary" ${authBusy ? "disabled" : ""}>Add User</button>
                  </div>
                </form>

                <div style="padding-top:0.75rem; border-top:1px solid var(--border-subtle, #334155); display:flex; flex-direction:column; gap:0.65rem;">
                  <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
                    <strong style="font-size:0.9rem;">Workspaces / Tenant Groups</strong>
                    <span style="font-size:0.78rem; color:var(--text-muted, #94a3b8);">Isolate catalog, search, OPDS &amp; reader access per user group.</span>
                  </div>
                  <div style="display:flex; flex-wrap:wrap; gap:0.45rem;">
                    ${workspacesList
                      .map(
                        (w) => `
                          <span class="badge ${w.is_default ? "badge-muted" : "badge-info"}" style="display:inline-flex; align-items:center; gap:6px; padding:0.3rem 0.55rem;">
                            <span class="font-mono">${escapeHtml(w.id)}</span>
                            <span>(${escapeHtml(String(w.book_count ?? 0))})</span>
                            ${
                              w.is_default
                                ? ""
                                : `<button type="button" class="btn btn-ghost btn-sm ws-delete-btn" data-ws-id="${escapeHtml(w.id)}" style="padding:0 3px; font-size:0.8rem;" title="Delete workspace">&times;</button>`
                            }
                          </span>
                        `
                      )
                      .join("")}
                  </div>
                  <form id="ws-create-form" style="display:flex; flex-wrap:wrap; gap:0.5rem; align-items:flex-end;">
                    <div style="flex:1; min-width:140px;">
                      <label for="ws-new-id" style="font-size:0.78rem;">Workspace ID</label>
                      <input id="ws-new-id" class="input font-mono" value="${escapeHtml(newWorkspaceForm.id)}" placeholder="e.g. team_alpha" required />
                    </div>
                    <div style="flex:1.4; min-width:160px;">
                      <label for="ws-new-name" style="font-size:0.78rem;">Display Name</label>
                      <input id="ws-new-name" class="input" value="${escapeHtml(newWorkspaceForm.name)}" placeholder="Team Alpha" />
                    </div>
                    <button type="submit" class="btn btn-secondary" ${authBusy ? "disabled" : ""}>Add Workspace</button>
                  </form>
                </div>

                <div style="display:flex; flex-wrap:wrap; align-items:flex-end; gap:0.5rem; padding-top:0.5rem; border-top:1px solid var(--border-subtle, #334155);">
                  <div style="flex:1; min-width:200px;">
                    <label for="auth-token-label" style="font-size:0.8rem;">Personal API / OPDS Token Label</label>
                    <input id="auth-token-label" class="input" value="${escapeHtml(tokenLabel)}" />
                  </div>
                  <button type="button" class="btn btn-secondary" id="auth-create-token-btn" ${authBusy ? "disabled" : ""}>Generate API Token</button>
                </div>
                ${
                  lastCreatedToken
                    ? `<div style="padding:0.65rem 0.85rem; border-radius:6px; background:rgba(16,185,129,0.12); border:1px solid rgba(16,185,129,0.35); font-size:0.82rem;"><strong>New API Token (copy now):</strong> <code class="font-mono">${escapeHtml(lastCreatedToken)}</code></div>`
                    : ""
                }
              </div>
            `
        }
      </div>
    `;
  }

  function renderTlsCard() {
    const err = tlsState?._error;
    const cert = tlsState?.certificate;
    const sans = Array.isArray(cert?.sans) ? cert.sans.join(", ") : "";
    return `
      <div class="card" style="display:flex; flex-direction:column; gap:0.75rem;">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
          <div>
            <h3 style="margin:0; font-size:1rem;">HTTPS / TLS Certificate</h3>
            <p style="margin:0.15rem 0 0; font-size:0.8rem; color:var(--text-muted, #94a3b8);">
              Transport encryption, reverse-proxy trust, and API rate limiting.
            </p>
          </div>
          ${
            err
              ? `<span class="badge badge-muted">Restricted</span>`
              : `<span class="badge ${tlsState?.tls_enabled ? "badge-pass" : "badge-muted"}">${escapeHtml(String(tlsState?.scheme || "http").toUpperCase())}</span>`
          }
        </div>
        ${
          err
            ? renderUnavailableNotice(tlsState, "TLS status unavailable.")
            : `
              <div style="display:flex; flex-wrap:wrap; gap:0.4rem; font-size:0.78rem;">
                <span class="badge ${tlsState?.tls_enabled ? "badge-pass" : "badge-muted"}">tls_enabled: ${tlsState?.tls_enabled ? "true" : "false"}</span>
                <span class="badge ${tlsState?.trust_proxy ? "badge-info" : "badge-muted"}">trust_proxy: ${tlsState?.trust_proxy ? "true" : "false"}</span>
                <span class="badge badge-muted">rate_limit_rpm: ${escapeHtml(String(tlsState?.rate_limit_rpm ?? "—"))}</span>
                <span class="badge ${tlsState?.cert_exists ? "badge-pass" : "badge-muted"}">cert_exists: ${tlsState?.cert_exists ? "yes" : "no"}</span>
              </div>
              ${
                cert
                  ? `
                    <div style="font-size:0.79rem; padding:0.55rem 0.7rem; border-radius:6px; background:var(--bg-elevated, rgba(15,23,42,0.5)); border:1px solid var(--border-subtle, #334155); display:flex; flex-direction:column; gap:0.25rem;">
                      <div><strong>Subject:</strong> <code class="font-mono">${escapeHtml(cert.subject || "—")}</code></div>
                      <div><strong>Expires:</strong> <code class="font-mono">${escapeHtml(cert.not_after || "—")}</code></div>
                      <div><strong>SANs:</strong> <code class="font-mono">${escapeHtml(sans || "—")}</code></div>
                      <div style="word-break:break-all;"><strong>SHA-256:</strong> <code class="font-mono">${escapeHtml(cert.fingerprint_sha256 || "—")}</code></div>
                    </div>
                  `
                  : `<div style="font-size:0.8rem; color:var(--text-muted, #94a3b8);">No local TLS certificate found in <code>work/_tls/</code> yet.</div>`
              }
              <div style="display:flex; flex-wrap:wrap; gap:0.5rem; align-items:flex-end; margin-top:auto;">
                <div style="flex:1; min-width:180px;">
                  <label for="v6-tls-hostnames" style="font-size:0.78rem;">Extra Hostnames / IPs (optional, comma-separated)</label>
                  <input id="v6-tls-hostnames" class="input font-mono" value="${escapeHtml(tlsHostnamesInput)}" placeholder="e.g. lorelock.local, 192.168.1.50" />
                </div>
                <button type="button" class="btn btn-primary" id="v6-tls-generate-btn" ${tlsBusy ? "disabled" : ""}>
                  ${tlsBusy ? "Generating..." : "Generate Self-Signed TLS Cert"}
                </button>
              </div>
            `
        }
      </div>
    `;
  }

  function renderWindowsTaskRow(label, task, targetKey) {
    const installed = Boolean(task?.installed);
    const badgeCls = installed ? "badge-pass" : "badge-muted";
    return `
      <div style="padding:0.55rem 0.7rem; border-radius:6px; background:var(--bg-elevated, rgba(15,23,42,0.5)); border:1px solid var(--border-subtle, #334155); display:flex; flex-direction:column; gap:0.35rem;">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.4rem;">
          <div>
            <strong style="font-size:0.84rem;">${escapeHtml(label)}</strong>
            <code class="font-mono" style="font-size:0.74rem; margin-left:0.35rem;">${escapeHtml(task?.task_name || "")}</code>
          </div>
          <span class="badge ${badgeCls}">${installed ? escapeHtml(task?.status || "Installed") : "Not Installed"}</span>
        </div>
        <div style="font-size:0.76rem; color:var(--text-muted, #94a3b8); display:flex; flex-wrap:wrap; gap:0.65rem;">
          <span>Next: <code>${escapeHtml(task?.next_run_time || "—")}</code></span>
          <span>Last: <code>${escapeHtml(task?.last_run_time || "—")}</code></span>
        </div>
        ${task?.error && !installed ? `<div style="font-size:0.74rem; color:var(--text-muted, #94a3b8);">${escapeHtml(task.error)}</div>` : ""}
        <div style="display:flex; flex-wrap:wrap; gap:0.4rem; align-items:center; margin-top:0.2rem;">
          ${
            targetKey === "tracker"
              ? `
                <label for="v6-win-interval" style="font-size:0.76rem; margin:0;">Interval (min):</label>
                <input id="v6-win-interval" type="number" min="1" class="input font-mono" value="${escapeHtml(winSchedulerInterval)}" style="width:76px; padding:0.2rem 0.45rem; font-size:0.8rem;" />
                <button type="button" class="btn btn-primary btn-sm" id="v6-win-tracker-install" ${winSchedulerBusy ? "disabled" : ""}>Install</button>
                <button type="button" class="btn btn-secondary btn-sm" id="v6-win-tracker-run" ${winSchedulerBusy || !installed ? "disabled" : ""}>Run Now</button>
                <button type="button" class="btn btn-danger btn-sm" id="v6-win-tracker-remove" ${winSchedulerBusy || !installed ? "disabled" : ""}>Remove</button>
              `
              : `
                <button type="button" class="btn btn-primary btn-sm" id="v6-win-server-install" ${winSchedulerBusy ? "disabled" : ""}>Install</button>
                <button type="button" class="btn btn-danger btn-sm" id="v6-win-server-remove" ${winSchedulerBusy || !installed ? "disabled" : ""}>Remove</button>
              `
          }
        </div>
      </div>
    `;
  }

  function renderWindowsSchedulerCard() {
    const err = winSchedulerState?._error;
    return `
      <div class="card" style="display:flex; flex-direction:column; gap:0.75rem;">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
          <div>
            <h3 style="margin:0; font-size:1rem;">Windows Task Scheduler</h3>
            <p style="margin:0.15rem 0 0; font-size:0.8rem; color:var(--text-muted, #94a3b8);">
              Background ongoing-novel polling and auto-start Studio server tasks.
            </p>
          </div>
          ${
            err
              ? `<span class="badge badge-muted">Restricted</span>`
              : `<span class="badge ${winSchedulerState?.windows_available ? "badge-pass" : "badge-muted"}">${winSchedulerState?.windows_available ? "Windows Ready" : escapeHtml(String(winSchedulerState?.platform || "Unavailable"))}</span>`
          }
        </div>
        ${
          err
            ? renderUnavailableNotice(winSchedulerState, "Windows scheduler status unavailable.")
            : `
              <div style="display:flex; flex-direction:column; gap:0.6rem;">
                ${renderWindowsTaskRow("Background Tracker", winSchedulerState?.tracker_task || { task_name: "LoreLockOngoingTracker" }, "tracker")}
                ${renderWindowsTaskRow("Sign-In Server", winSchedulerState?.server_task || { task_name: "LoreLockStudioServer" }, "server")}
              </div>
            `
        }
      </div>
    `;
  }

  function renderDbCard() {
    const err = dbStatus?._error;
    const counts = dbStatus?.counts || {};
    return `
      <div class="card" style="display:flex; flex-direction:column; gap:0.75rem;">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
          <div>
            <h3 style="margin:0; font-size:1rem;">SQLite WAL &amp; FTS5 Search Index</h3>
            <p style="margin:0.15rem 0 0; font-size:0.8rem; color:var(--text-muted, #94a3b8);">
              Workspace full-text search index, chapter revisions, comments, and queue persistence.
            </p>
          </div>
          ${
            err
              ? `<span class="badge badge-muted">Unavailable</span>`
              : `<span class="badge ${dbStatus?.wal_active ? "badge-pass" : "badge-warn"}">${dbStatus?.wal_active ? "WAL Active" : escapeHtml(String(dbStatus?.journal_mode || "Non-WAL"))}</span>`
          }
        </div>
        ${
          err
            ? renderUnavailableNotice(dbStatus, "Database status unavailable.")
            : `
              <div style="display:flex; flex-wrap:wrap; gap:0.4rem; font-size:0.78rem;">
                <span class="badge badge-muted">journal_mode: ${escapeHtml(String(dbStatus?.journal_mode || "—"))}</span>
                <span class="badge badge-muted">size: ${escapeHtml(formatSizeBytes(dbStatus?.size_bytes))}</span>
              </div>
              <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(95px, 1fr)); gap:0.45rem; font-size:0.79rem;">
                ${[
                  ["Books", counts.books],
                  ["Chapters", counts.chapters],
                  ["Revisions", counts.revisions],
                  ["Comments", counts.comments],
                ]
                  .map(
                    ([k, v]) => `
                      <div style="padding:0.4rem 0.55rem; border-radius:6px; background:var(--bg-elevated, rgba(15,23,42,0.5)); border:1px solid var(--border-subtle, #334155);">
                        <div style="font-size:0.7rem; color:var(--text-muted, #94a3b8);">${escapeHtml(k)}</div>
                        <div class="font-mono" style="font-weight:700;">${escapeHtml(String(v ?? 0))}</div>
                      </div>
                    `
                  )
                  .join("")}
              </div>
              <div style="display:flex; justify-content:flex-end; margin-top:auto;">
                <button type="button" class="btn btn-primary" id="v6-db-sync-btn" ${dbSyncBusy ? "disabled" : ""}>
                  ${dbSyncBusy ? "Syncing..." : "Sync Workspace -> SQLite FTS5"}
                </button>
              </div>
            `
        }
      </div>
    `;
  }

  function renderNetworkShareCard() {
    const err = networkShare?._error;
    const localUrl = String(networkShare?.local_url || "");
    const lanUrl = String(networkShare?.lan_url || "");
    const opdsUrl = String(networkShare?.opds_url || "");
    const epubCount = Number(networkShare?.epub_count ?? 0);
    const qrLanUrl = String(networkShare?.qr_lan_url || (lanUrl ? `/api/network/qr?text=${encodeURIComponent(lanUrl)}` : "/api/network/qr"));
    const qrOpdsUrl = String(networkShare?.qr_opds_url || (opdsUrl ? `/api/network/qr?text=${encodeURIComponent(opdsUrl)}` : ""));

    const renderUrlRow = (id, label, value) => `
      <div style="display:flex; flex-direction:column; gap:0.2rem;">
        <span style="font-size:0.75rem; color:var(--text-muted, #94a3b8);">${escapeHtml(label)}</span>
        <div style="display:flex; gap:0.4rem; align-items:center;">
          <input
            id="${escapeHtml(id)}"
            class="input font-mono"
            type="text"
            readonly
            value="${escapeHtml(value)}"
            style="flex:1; font-size:0.8rem; padding:0.35rem 0.55rem;"
          />
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            data-copy-share-url="${escapeHtml(value)}"
            data-copy-share-label="${escapeHtml(label)}"
          >Copy</button>
        </div>
      </div>
    `;

    return `
      <div class="card" id="settings-lan-share-card" style="display:flex; flex-direction:column; gap:0.85rem; margin-bottom:1rem;">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
          <div>
            <h2 style="margin:0; font-size:1.05rem;">LAN Share, Mobile QR &amp; OPDS Catalog</h2>
            <p style="margin:0.2rem 0 0; font-size:0.82rem; color:var(--text-muted, #94a3b8);">
              Read on phones/tablets over local Wi-Fi or subscribe from OPDS e-readers (KOReader, Moon+ Reader, Calibre, KyBook).
            </p>
          </div>
          <div style="display:flex; align-items:center; gap:0.5rem;">
            ${
              !err && networkShare
                ? `<span class="badge badge-pass">${escapeHtml(String(epubCount))} EPUB${epubCount === 1 ? "" : "s"} in OPDS</span>`
                : ""
            }
            <button type="button" class="btn btn-secondary btn-sm" id="btn-refresh-network-share" ${networkShareRefreshing ? "disabled" : ""}>
              ${networkShareRefreshing ? "Refreshing..." : "Refresh"}
            </button>
          </div>
        </div>

        ${
          err
            ? renderUnavailableNotice(networkShare, "LAN Share & OPDS info unavailable.")
            : !networkShare
            ? `<p style="margin:0; font-size:0.83rem; color:var(--text-muted, #94a3b8);">Loading network share URLs...</p>`
            : `
              <div style="display:grid; grid-template-columns: minmax(260px, 1.4fr) auto; gap:1rem; align-items:center;">
                <div style="display:flex; flex-direction:column; gap:0.65rem;">
                  ${renderUrlRow("share-local-url", "Local URL (This PC)", localUrl)}
                  ${renderUrlRow("share-lan-url", "LAN URL (Phone / Tablet PWA)", lanUrl)}
                  ${renderUrlRow("share-opds-url", "OPDS Catalog URL (/opds)", opdsUrl)}
                </div>
                <div style="display:flex; gap:0.85rem; flex-wrap:wrap; justify-content:center;">
                  <div style="display:flex; flex-direction:column; align-items:center; gap:0.3rem;">
                    <img
                      id="share-qr-lan-img"
                      src="${escapeHtml(qrLanUrl)}"
                      alt="Mobile LAN Reader QR code"
                      style="width:128px; height:128px; background:#ffffff; padding:6px; border-radius:8px; border:1px solid var(--border-subtle, #334155); display:block;"
                    />
                    <span style="font-size:0.74rem; color:var(--text-muted, #94a3b8);">Scan: Mobile Reader</span>
                  </div>
                  ${
                    qrOpdsUrl
                      ? `
                        <div style="display:flex; flex-direction:column; align-items:center; gap:0.3rem;">
                          <img
                            id="share-qr-opds-img"
                            src="${escapeHtml(qrOpdsUrl)}"
                            alt="OPDS Catalog QR code"
                            style="width:128px; height:128px; background:#ffffff; padding:6px; border-radius:8px; border:1px solid var(--border-subtle, #334155); display:block;"
                          />
                          <span style="font-size:0.74rem; color:var(--text-muted, #94a3b8);">Scan: OPDS Feed</span>
                        </div>
                      `
                      : ""
                  }
                </div>
              </div>
            `
        }
      </div>
    `;
  }

  function renderV6SystemSection() {
    return `
      ${renderNetworkShareCard()}
      <div>
        <h2 style="margin:0 0 0.65rem; font-size:1.05rem;">System, Security &amp; Database</h2>
        <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap:1rem;">
          ${renderTlsCard()}
          ${renderWindowsSchedulerCard()}
          ${renderDbCard()}
        </div>
      </div>
    `;
  }

  function renderAiSection() {
    return `
        <!-- Provider & API Key Manager -->
        <div>
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem; margin-bottom:0.65rem;">
            <h2 style="margin:0; font-size:1.05rem;">Provider & API Key Manager</h2>
            ${
              secretStorage.backend
                ? `<span class="badge ${secretStorage.encrypted ? "badge-pass" : "badge-muted"}" title="API keys are stored securely outside plaintext .env">
                    ${secretStorage.encrypted ? "Encrypted Vault (Windows DPAPI)" : "Local Key Store (0600 permissions, not OS-encrypted)"}
                  </span>`
                : ""
            }
          </div>
          <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:1rem;">
            ${PROVIDER_CARDS.map((card) => {
              const state = providerStates[card.id] || { configured: false, has_key: false, masked: "" };
              const isLocal = Boolean(card.isLocal);
              const badgeClass = isLocal
                ? (state.base_url ? "badge-pass" : "badge-muted")
                : (state.configured ? "badge-pass" : "badge-muted");
              const badgeText = isLocal
                ? (state.base_url ? "Endpoint Set" : "Default")
                : (state.configured ? "Configured" : "Not Configured");
              const isSaving = savingProviderId === card.id;
              const isRemoving = removingProviderId === card.id;
              const isTesting = runningSmokeFor === card.id;
              const testInfo = providerTestStatus[card.id] || null;
              const testColor =
                testInfo?.state === "pass"
                  ? "var(--status-pass, #22c55e)"
                  : testInfo?.state === "fail"
                  ? "var(--status-fail, #ef4444)"
                  : "var(--text-muted, #94a3b8)";

              return `
                <div class="card" style="display:flex; flex-direction:column; justify-content:space-between; gap:0.75rem;">
                  <div>
                    <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
                      <h3 style="margin:0; font-size:1rem;">${escapeHtml(card.name)}</h3>
                      <span class="badge ${badgeClass}">
                        ${escapeHtml(badgeText)}
                      </span>
                    </div>
                    <div style="font-size:0.76rem; color:var(--text-muted, #94a3b8); margin-top:0.2rem;">
                      ${
                        isLocal
                          ? `<code>LOCAL_BASE_URL</code>: <code>${escapeHtml(state.base_url || "http://127.0.0.1:8080/v1")}</code> · <code>LOCAL_API_KEY</code>: <code>${escapeHtml(state.masked || (state.has_key ? "••••••" : "Optional"))}</code>`
                          : `<code>${escapeHtml(card.envVar)}</code> · Current: <code>${escapeHtml(state.masked || (state.configured ? "••••••" : "Not set"))}</code>`
                      }
                    </div>
                    <p style="font-size:0.82rem; color:var(--text-muted, #94a3b8); margin:0.5rem 0 0.75rem;">
                      ${escapeHtml(card.description)}
                    </p>

                    ${
                      isLocal
                        ? `
                          <label for="local-base-url-input" style="font-size:0.82rem; display:block; margin-bottom:0.3rem;">
                            Server Base URL (<code>LOCAL_BASE_URL</code>)
                          </label>
                          <input
                            id="local-base-url-input"
                            class="input font-mono"
                            type="url"
                            value="${escapeHtml(localBaseUrlInput)}"
                            autocomplete="off"
                            placeholder="http://127.0.0.1:8080/v1"
                            style="width:100%; margin-bottom:0.6rem;"
                          />
                        `
                        : ""
                    }

                    <label for="key-input-${card.id}" style="font-size:0.82rem; display:block; margin-bottom:0.3rem;">
                      ${
                        isLocal
                          ? "Optional API Key (<code>LOCAL_API_KEY</code> — leave blank if not required)"
                          : "Enter / Rotate Key (leave blank to keep existing)"
                      }
                    </label>
                    <div style="display:flex; gap:0.4rem;">
                      <input
                        id="key-input-${card.id}"
                        class="input"
                        data-provider-key="${card.id}"
                        type="${keyVisible[card.id] ? "text" : "password"}"
                        value="${escapeHtml(keyInputs[card.id])}"
                        autocomplete="off"
                        placeholder="${isLocal ? "Optional local server bearer key" : "Leave blank to keep existing key"}"
                        style="flex:1;"
                      />
                      <button
                        type="button"
                        class="btn btn-secondary"
                        data-toggle-key-vis="${card.id}"
                        style="padding:0.3rem 0.6rem; font-size:0.78rem;"
                      >
                        ${keyVisible[card.id] ? "Hide" : "Show"}
                      </button>
                    </div>
                    <div
                      data-provider-test-status="${card.id}"
                      style="font-size:0.78rem; margin-top:0.4rem; min-height:1.1em; color:${testColor};"
                    >${testInfo ? escapeHtml(testInfo.message) : ""}</div>
                  </div>

                  <div style="display:flex; gap:0.5rem; flex-wrap:wrap; margin-top:0.25rem;">
                    <button
                      type="button"
                      class="btn btn-primary"
                      data-save-provider="${card.id}"
                      ${isSaving || isRemoving ? "disabled" : ""}
                    >
                      ${isSaving ? "Saving..." : "Save"}
                    </button>
                    <button
                      type="button"
                      class="btn btn-secondary"
                      data-test-provider="${card.id}"
                      ${isSaving || isRemoving ? "disabled" : ""}
                    >
                      ${isLocal ? "Test Connection" : "Test Key"}
                    </button>
                    <button
                      type="button"
                      class="btn btn-danger"
                      data-remove-provider="${card.id}"
                      ${!(isLocal ? state.has_key : state.configured) || isSaving || isRemoving ? "disabled" : ""}
                    >
                      ${isRemoving ? "Removing..." : isLocal ? "Clear Key" : "Remove"}
                    </button>
                    <button
                      type="button"
                      class="btn btn-secondary"
                      data-smoke-test="${card.id}"
                      ${runningSmokeFor ? "disabled" : ""}
                    >
                      ${isTesting ? "Starting..." : "Run Smoke Test"}
                    </button>
                  </div>
                </div>
              `;
            }).join("")}
          </div>
        </div>

        <!-- Studio Defaults Card -->
        <div class="card">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem; margin-bottom:0.85rem;">
            <div>
              <h2 style="margin:0; font-size:1.05rem;">Studio Defaults</h2>
              <p style="margin:0.2rem 0 0; font-size:0.83rem; color:var(--text-muted, #94a3b8);">
                Default budget cap, translation provider, and Gemini service tier preloaded in the Pipeline view.
              </p>
            </div>
            <button class="btn btn-primary" id="btn-save-defaults" ${savingDefaults ? "disabled" : ""}>
              ${savingDefaults ? "Saving..." : "Save Defaults"}
            </button>
          </div>
          <div class="form-grid">
            <div>
              <label for="def-budget-cap">Budget Cap USD</label>
              <input
                id="def-budget-cap"
                class="input"
                type="number"
                min="0"
                step="0.5"
                value="${escapeHtml(String(defaults.budget_cap_usd))}"
              />
            </div>
            <div>
              <label for="def-provider">Default Provider</label>
              <select id="def-provider" class="select">
                ${[
                  ["anthropic", "Anthropic Claude"],
                  ["gemini", "Google Gemini"],
                  ["deepseek", "DeepSeek"],
                  ["openai", "OpenAI — GPT-5 / GPT-6 / GPT-4o"],
                  ["openrouter", "OpenRouter (1-Key All Models)"],
                  ["local", "Local OpenAI-Compatible Server"],
                ]
                  .map(
                    ([p, label]) =>
                      `<option value="${p}" ${defaults.default_provider === p ? "selected" : ""}>${escapeHtml(label)}</option>`
                  )
                  .join("")}
              </select>
            </div>
            <div>
              <label for="def-service-tier">Default Service Tier</label>
              <select id="def-service-tier" class="select">
                <option value="standard" ${defaults.default_service_tier === "standard" ? "selected" : ""}>standard</option>
                <option value="flex" ${defaults.default_service_tier === "flex" ? "selected" : ""}>flex</option>
              </select>
            </div>
            <div>
              <label for="def-lookahead-pct">Next-Chapter Lookahead (%)</label>
              <input
                id="def-lookahead-pct"
                class="input"
                type="number"
                min="0"
                max="25"
                step="1"
                value="${escapeHtml(String(defaults.lookahead_pct ?? 10))}"
              />
              <p style="margin:0.25rem 0 0; font-size:0.76rem; color:var(--text-muted, #94a3b8);">
                0% = Off, default 10% (120–2,000 chars)
              </p>
            </div>
          </div>
        </div>
    `;
  }

  function renderCalquesSection() {
    if (calquesLoading && !calquesLoaded) {
      return `<div class="card">Loading Anti-Calque dictionary...</div>`;
    }
    const activeLangMeta = getActiveCalqueLangMeta();
    return `
        <!-- Anti-Calque Dictionary Editor -->
        <div class="card">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem; margin-bottom:0.85rem;">
            <div style="display:flex; align-items:center; gap:0.6rem; flex-wrap:wrap;">
              <h2 style="margin:0; font-size:1.05rem;">Anti-Calque Dictionary Editor</h2>
              <span id="calque-count" style="font-size:0.82rem; color:var(--text-muted, #94a3b8);"></span>
              <span
                id="calque-dirty-badge"
                class="badge badge-warn"
                style="display:${calqueDirty ? "inline-flex" : "none"};"
              >
                Unsaved changes
              </span>
            </div>
            <button class="btn btn-primary" id="btn-save-calques" ${savingCalques ? "disabled" : ""}>
              ${savingCalques ? "Saving..." : "Save All Changes"}
            </button>
          </div>

          <div class="tabs" role="tablist" aria-label="Calque Dictionary Language" style="margin-bottom:0.85rem;">
            ${CALQUE_LANGS.map(
              (lang) => `
                <button
                  type="button"
                  role="tab"
                  aria-selected="${activeCalqueLang === lang.id ? "true" : "false"}"
                  class="tab-btn ${activeCalqueLang === lang.id ? "active" : ""}"
                  data-calque-lang="${lang.id}"
                >
                  ${escapeHtml(lang.label)}
                </button>
              `
            ).join("")}
          </div>

          <!-- Search + Add New Rule -->
          <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap:0.65rem; margin-bottom:0.85rem;">
            <div>
              <label for="calque-search" style="font-size:0.8rem;">Search Dictionary</label>
              <input
                id="calque-search"
                class="input"
                type="text"
                value="${escapeHtml(calqueSearch)}"
                placeholder="Filter by ${escapeHtml(activeLangMeta.sourceTermLabel)} or English guidance..."
              />
            </div>
            <div>
              <label for="calque-new-idiom" style="font-size:0.8rem;">${escapeHtml(activeLangMeta.shortName)} Idiom / Term (${escapeHtml(activeCalqueLang.toUpperCase())})</label>
              <input
                id="calque-new-idiom"
                class="input"
                type="text"
                value="${escapeHtml(newIdiom)}"
                placeholder="e.g. ${escapeHtml(activeLangMeta.placeholderTerm)}"
              />
            </div>
            <div style="display:flex; gap:0.5rem; align-items:flex-end;">
              <div style="flex:1;">
                <label for="calque-new-guidance" style="font-size:0.8rem;">Natural English Guidance</label>
                <input
                  id="calque-new-guidance"
                  class="input"
                  type="text"
                  value="${escapeHtml(newGuidance)}"
                  placeholder="e.g. ${escapeHtml(activeLangMeta.placeholderGuide)}"
                />
              </div>
              <button class="btn btn-secondary" id="btn-add-calque" type="button">Add Rule</button>
            </div>
          </div>

          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>${escapeHtml(activeLangMeta.shortName)} Idiom / Term</th>
                  <th>Natural English Guidance</th>
                  <th style="text-align:right;">Action</th>
                </tr>
              </thead>
              <tbody id="calque-table-body"></tbody>
            </table>
          </div>
        </div>
    `;
  }

  function renderView() {
    if (aborted) return;
    const bodyHtml =
      activeSettingsTab === "calques"
        ? renderCalquesSection()
        : activeSettingsTab === "system"
        ? systemLoading && !systemLoaded
          ? `<div class="card">Loading Security &amp; System diagnostics...</div>`
          : `${renderAuthSection()}${renderV6SystemSection()}`
        : renderAiSection();

    container.innerHTML = `
      <div class="settings-view" style="display:flex; flex-direction:column; gap:1rem;">
        <div class="card">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem;">
            <div>
              <h1 style="margin:0; font-size:1.3rem;">Settings & Anti-Calque Dictionary</h1>
              <p style="margin:0.25rem 0 0; font-size:0.86rem; color:var(--text-muted, #94a3b8);">
                Manage provider API keys, default studio pipeline settings, anti-calque rules, and system security.
              </p>
            </div>
          </div>
          <div class="tabs" role="tablist" aria-label="Settings Sections" style="margin-top:0.85rem; display:flex; gap:0.45rem; flex-wrap:wrap;">
            <button type="button" role="tab" aria-selected="${activeSettingsTab === "ai" ? "true" : "false"}" class="tab-btn ${activeSettingsTab === "ai" ? "active" : ""}" data-settings-tab="ai">AI &amp; Defaults</button>
            <button type="button" role="tab" aria-selected="${activeSettingsTab === "calques" ? "true" : "false"}" class="tab-btn ${activeSettingsTab === "calques" ? "active" : ""}" data-settings-tab="calques">Anti-Calques</button>
            <button type="button" role="tab" aria-selected="${activeSettingsTab === "system" ? "true" : "false"}" class="tab-btn ${activeSettingsTab === "system" ? "active" : ""}" data-settings-tab="system">Security, LAN &amp; System</button>
          </div>
        </div>

        ${bodyHtml}
      </div>
    `;

    bindEvents();
    if (activeSettingsTab === "calques" && calquesLoaded) {
      renderCalqueTable();
    }
  }

  function bindEvents() {
    const switchSettingsTab = async (nextTab) => {
      activeSettingsTab = nextTab;
      renderView();
      if (nextTab === "calques" && !calquesLoaded && !calquesLoading) {
        calquesLoading = true;
        renderView();
        try {
          const calquesRes = await apiGet(`/api/calques?lang=${encodeURIComponent(activeCalqueLang)}`);
          if (aborted) return;
          const parsedCalques = normalizeCalquesResponse(calquesRes);
          calquesWrapped = parsedCalques.wrapped;
          calqueEntries = Object.entries(parsedCalques.dict).map(([key, value]) => ({
            id: nextEntryId++,
            key,
            value: String(value ?? ""),
          }));
          calquesLoaded = true;
        } catch (err) {
          if (!aborted) showToast(`Failed to load calques: ${err?.message || err}`, "error");
        } finally {
          calquesLoading = false;
          if (!aborted) renderView();
        }
      } else if (nextTab === "system" && !systemLoaded && !systemLoading) {
        systemLoading = true;
        renderView();
        try {
          await Promise.allSettled([reloadAuthState(), loadV6SystemData()]);
          if (aborted) return;
          systemLoaded = true;
        } finally {
          systemLoading = false;
          if (!aborted) renderView();
        }
      }
    };

    container.querySelectorAll("[data-settings-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTab = btn.getAttribute("data-settings-tab") || "ai";
        if (nextTab === activeSettingsTab) return;
        if (calqueDirty) {
          const currentMeta = getActiveCalqueLangMeta();
          const targetTabLabel = btn.textContent?.trim() || nextTab;
          showModal({
            title: "Discard Unsaved Calque Changes?",
            bodyHtml: `
              <div style="display:flex; flex-direction:column; gap:12px;">
                <p style="margin:0; font-size:0.9rem;">
                  You have unsaved edits in the <strong>${escapeHtml(currentMeta.label)}</strong> anti-calque dictionary.
                  Switch to <strong>${escapeHtml(targetTabLabel)}</strong> and discard those edits?
                </p>
                <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                  <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Keep Editing</button>
                  <button type="button" class="btn btn-danger btn-sm" id="settings-tab-discard-confirm-btn">Discard &amp; Switch</button>
                </div>
              </div>
            `,
            onMount: (modalEl) => {
              modalEl.querySelector("#settings-tab-discard-confirm-btn")?.addEventListener("click", () => {
                closeModal();
                calqueDirty = false;
                calquesLoaded = false;
                switchSettingsTab(nextTab);
              });
            },
          });
          return;
        }
        switchSettingsTab(nextTab);
      });
    });

    container.querySelector("#local-base-url-input")?.addEventListener("input", (e) => {
      localBaseUrlInput = e.target.value;
    });

    container.querySelectorAll("[data-provider-key]").forEach((input) => {
      input.addEventListener("input", (e) => {
        const id = e.target.getAttribute("data-provider-key");
        if (id) keyInputs[id] = e.target.value;
      });
    });

    container.querySelectorAll("[data-toggle-key-vis]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-toggle-key-vis");
        if (!id) return;
        keyVisible[id] = !keyVisible[id];
        const input = container.querySelector(`#key-input-${id}`);
        if (input) input.type = keyVisible[id] ? "text" : "password";
        btn.textContent = keyVisible[id] ? "Hide" : "Show";
      });
    });

    container.querySelectorAll("[data-save-provider]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-save-provider");
        if (id) saveProviderKey(id);
      });
    });

    container.querySelectorAll("[data-test-provider]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-test-provider");
        if (id) testProviderKeyInline(id);
      });
    });

    container.querySelectorAll("[data-remove-provider]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-remove-provider");
        if (id) removeProviderKey(id);
      });
    });

    container.querySelectorAll("[data-smoke-test]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-smoke-test");
        if (id) runSmokeTest(id);
      });
    });

    container.querySelector("#def-budget-cap")?.addEventListener("input", (e) => {
      defaults.budget_cap_usd = Number(e.target.value) || 0;
    });
    container.querySelector("#def-provider")?.addEventListener("change", (e) => {
      defaults.default_provider = e.target.value;
    });
    container.querySelector("#def-service-tier")?.addEventListener("change", (e) => {
      defaults.default_service_tier = e.target.value;
    });
    container.querySelector("#def-lookahead-pct")?.addEventListener("input", (e) => {
      const val = Number(e.target.value);
      defaults.lookahead_pct = Number.isFinite(val) ? Math.max(0, Math.min(25, val)) : 10;
    });
    container.querySelector("#btn-save-defaults")?.addEventListener("click", saveStudioDefaults);

    container.querySelector("#calque-search")?.addEventListener("input", (e) => {
      calqueSearch = e.target.value;
      renderCalqueTable();
    });

    container.querySelector("#calque-new-idiom")?.addEventListener("input", (e) => {
      newIdiom = e.target.value;
    });
    container.querySelector("#calque-new-guidance")?.addEventListener("input", (e) => {
      newGuidance = e.target.value;
    });

    const addRule = () => {
      const k = newIdiom.trim();
      const v = newGuidance.trim();
      const activeLangMeta = getActiveCalqueLangMeta();
      if (!k || !v) {
        showToast(`Enter both a ${activeLangMeta.sourceTermLabel} and English guidance.`, "warning");
        return;
      }
      const existing = calqueEntries.find((item) => item.key.trim() === k);
      if (existing) {
        existing.value = v;
        showToast(`Updated existing rule for "${k}". Click Save All Changes to persist.`, "info");
      } else {
        calqueEntries.unshift({ id: nextEntryId++, key: k, value: v });
      }
      newIdiom = "";
      newGuidance = "";
      calqueDirty = true;
      const idiomEl = container.querySelector("#calque-new-idiom");
      const guidanceEl = container.querySelector("#calque-new-guidance");
      if (idiomEl) idiomEl.value = "";
      if (guidanceEl) guidanceEl.value = "";
      renderCalqueTable();
    };

    container.querySelector("#btn-add-calque")?.addEventListener("click", addRule);
    container.querySelector("#calque-new-guidance")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        addRule();
      }
    });

    container.querySelector("#btn-save-calques")?.addEventListener("click", saveAllCalques);

    container.querySelectorAll("[data-calque-lang]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const lang = btn.getAttribute("data-calque-lang");
        if (!lang || lang === activeCalqueLang) return;
        if (!calqueDirty) {
          loadCalquesForLang(lang);
          return;
        }
        const currentMeta = getActiveCalqueLangMeta();
        const targetMeta = CALQUE_LANGS.find((l) => l.id === lang);
        showModal({
          title: "Discard Unsaved Calque Changes?",
          bodyHtml: `
            <div style="display:flex; flex-direction:column; gap:12px;">
              <p style="margin:0; font-size:0.9rem;">
                You have unsaved edits in the <strong>${escapeHtml(currentMeta.label)}</strong> anti-calque dictionary.
                Switch to <strong>${escapeHtml(targetMeta?.label || lang.toUpperCase())}</strong> and discard those edits?
              </p>
              <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Keep Editing</button>
                <button type="button" class="btn btn-danger btn-sm" id="calque-discard-confirm-btn">Discard &amp; Switch</button>
              </div>
            </div>
          `,
          onMount: (modalEl) => {
            modalEl.querySelector("#calque-discard-confirm-btn")?.addEventListener("click", () => {
              closeModal();
              loadCalquesForLang(lang);
            });
          },
        });
      });
    });

    container.querySelector("#auth-setup-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      authSetupForm.username = String(container.querySelector("#auth-setup-user")?.value || "").trim();
      authSetupForm.display_name = String(container.querySelector("#auth-setup-display")?.value || "").trim();
      authSetupForm.password = String(container.querySelector("#auth-setup-pass")?.value || "");
      const setupTokEl = container.querySelector("#auth-setup-token");
      authSetupForm.setup_token = setupTokEl ? String(setupTokEl.value || "").trim() : "";
      authBusy = true;
      renderView();
      try {
        const body = {
          username: authSetupForm.username,
          display_name: authSetupForm.display_name,
          password: authSetupForm.password,
          enable_auth: true,
        };
        if (authSetupForm.setup_token) body.setup_token = authSetupForm.setup_token;
        await apiPost("/api/auth/setup", body);
        authSetupForm.password = "";
        authSetupForm.setup_token = "";
        await reloadAuthState();
        showToast("Admin created and authentication enabled.", "success");
      } catch (err) {
        showToast(`Auth setup failed: ${err?.message || err}`, "error");
      } finally {
        authBusy = false;
        renderView();
      }
    });

    container.querySelector("#auth-toggle-enabled")?.addEventListener("change", async (e) => {
      const checked = Boolean(e.target.checked);
      authBusy = true;
      renderView();
      try {
        await apiPut("/api/auth/config", { auth_enabled: checked });
        await reloadAuthState();
        showToast(`Authentication ${checked ? "enabled" : "disabled"}.`, "success");
      } catch (err) {
        showToast(`Failed to update auth config: ${err?.message || err}`, "error");
      } finally {
        authBusy = false;
        renderView();
      }
    });

    container.querySelectorAll(".auth-role-select").forEach((sel) => {
      sel.addEventListener("change", async () => {
        const uname = sel.getAttribute("data-username");
        if (!uname) return;
        try {
          await apiPut(`/api/auth/users/${encodeURIComponent(uname)}`, { role: sel.value });
          await reloadAuthState();
          showToast(`Updated role for ${uname} to ${sel.value}.`, "success");
          renderView();
        } catch (err) {
          showToast(`Failed to update role: ${err?.message || err}`, "error");
        }
      });
    });

    container.querySelectorAll(".auth-delete-user").forEach((btn) => {
      btn.addEventListener("click", () => {
        const uname = btn.getAttribute("data-username");
        if (!uname || authBusy) return;
        showModal({
          title: "Delete User Account?",
          bodyHtml: `
            <div style="display:flex; flex-direction:column; gap:12px;">
              <p style="margin:0; font-size:0.9rem;">
                Permanently delete user <strong class="font-mono">${escapeHtml(uname)}</strong> and revoke their active sessions and API tokens?
              </p>
              <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Cancel</button>
                <button type="button" class="btn btn-danger btn-sm" id="settings-confirm-del-user">Delete User</button>
              </div>
            </div>
          `,
          onMount: (modalEl) => {
            const confirmBtn = modalEl.querySelector("#settings-confirm-del-user");
            confirmBtn?.addEventListener("click", async () => {
              confirmBtn.disabled = true;
              confirmBtn.textContent = "Deleting...";
              authBusy = true;
              try {
                await apiDelete(`/api/auth/users/${encodeURIComponent(uname)}`);
                closeModal();
                await reloadAuthState();
                showToast(`Deleted user ${uname}.`, "success");
              } catch (err) {
                showToast(`Delete failed: ${err?.message || err}`, "error");
                confirmBtn.disabled = false;
                confirmBtn.textContent = "Delete User";
              } finally {
                authBusy = false;
                if (!aborted) renderView();
              }
            });
          },
        });
      });
    });

    container.querySelectorAll(".auth-ws-select").forEach((sel) => {
      sel.addEventListener("change", async () => {
        const uname = sel.getAttribute("data-username");
        if (!uname) return;
        try {
          await apiPut(`/api/auth/users/${encodeURIComponent(uname)}`, { workspace: sel.value });
          await reloadAuthState();
          showToast(`Assigned ${uname} to workspace ${sel.value}.`, "success");
          renderView();
        } catch (err) {
          showToast(`Failed to update workspace: ${err?.message || err}`, "error");
        }
      });
    });

    container.querySelector("#ws-create-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const wsId = String(container.querySelector("#ws-new-id")?.value || "").trim().toLowerCase();
      const wsName = String(container.querySelector("#ws-new-name")?.value || "").trim();
      authBusy = true;
      renderView();
      try {
        await apiPost("/api/workspaces", { id: wsId, name: wsName || wsId });
        newWorkspaceForm = { id: "", name: "" };
        await reloadAuthState();
        showToast(`Workspace "${wsId}" created.`, "success");
      } catch (err) {
        showToast(`Workspace creation failed: ${err?.message || err}`, "error");
      } finally {
        authBusy = false;
        renderView();
      }
    });

    container.querySelectorAll(".ws-delete-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const wsId = btn.getAttribute("data-ws-id");
        if (!wsId || authBusy) return;
        showModal({
          title: "Delete Workspace?",
          bodyHtml: `
            <div style="display:flex; flex-direction:column; gap:12px;">
              <p style="margin:0; font-size:0.9rem;">
                Delete workspace <strong class="font-mono">${escapeHtml(wsId)}</strong>? Books and users assigned to it will be moved to <code>default</code>.
              </p>
              <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
                <button type="button" class="btn btn-secondary btn-sm" data-modal-close="1">Cancel</button>
                <button type="button" class="btn btn-danger btn-sm" id="settings-confirm-del-ws">Delete Workspace</button>
              </div>
            </div>
          `,
          onMount: (modalEl) => {
            const confirmBtn = modalEl.querySelector("#settings-confirm-del-ws");
            confirmBtn?.addEventListener("click", async () => {
              confirmBtn.disabled = true;
              confirmBtn.textContent = "Deleting...";
              authBusy = true;
              try {
                await apiDelete(`/api/workspaces/${encodeURIComponent(wsId)}`);
                closeModal();
                await reloadAuthState();
                showToast(`Deleted workspace "${wsId}" (reassigned to default).`, "success");
              } catch (err) {
                showToast(`Workspace delete failed: ${err?.message || err}`, "error");
                confirmBtn.disabled = false;
                confirmBtn.textContent = "Delete Workspace";
              } finally {
                authBusy = false;
                if (!aborted) renderView();
              }
            });
          },
        });
      });
    });

    container.querySelector("#auth-add-user-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      newUserForm.username = String(container.querySelector("#auth-new-user")?.value || "").trim();
      newUserForm.display_name = String(container.querySelector("#auth-new-display")?.value || "").trim();
      newUserForm.role = String(container.querySelector("#auth-new-role")?.value || "reader");
      newUserForm.workspace = String(container.querySelector("#auth-new-ws")?.value || "default");
      newUserForm.password = String(container.querySelector("#auth-new-pass")?.value || "");
      authBusy = true;
      renderView();
      try {
        await apiPost("/api/auth/users", newUserForm);
        newUserForm = { username: "", display_name: "", password: "", role: "reader", workspace: "default" };
        await reloadAuthState();
        showToast("User created.", "success");
      } catch (err) {
        showToast(`Create user failed: ${err?.message || err}`, "error");
      } finally {
        authBusy = false;
        renderView();
      }
    });

    container.querySelector("#auth-token-label")?.addEventListener("input", (e) => {
      tokenLabel = e.target.value;
    });
    container.querySelector("#auth-create-token-btn")?.addEventListener("click", async () => {
      authBusy = true;
      renderView();
      try {
        const res = await apiPost("/api/auth/tokens", { label: tokenLabel.trim() || "Studio Token" });
        lastCreatedToken = res?.token?.token || "";
        showToast("API token created.", "success");
      } catch (err) {
        showToast(`Token creation failed: ${err?.message || err}`, "error");
      } finally {
        authBusy = false;
        renderView();
      }
    });
    container.querySelectorAll(".auth-reset-token-user").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const uname = btn.getAttribute("data-username");
        if (!uname) return;
        authBusy = true;
        renderView();
        try {
          const res = await apiPost("/api/auth/reset-token", { username: uname, ttl_minutes: 30 });
          if (aborted) return;
          lastResetTokenInfo = res || null;
          showToast(`Generated password reset token for ${uname}.`, "success");
        } catch (err) {
          if (!aborted) showToast(`Reset token failed: ${err?.message || err}`, "error");
        } finally {
          if (!aborted) {
            authBusy = false;
            renderView();
          }
        }
      });
    });

    container.querySelector("#v6-tls-hostnames")?.addEventListener("input", (e) => {
      tlsHostnamesInput = e.target.value;
    });

    container.querySelector("#v6-tls-generate-btn")?.addEventListener("click", async () => {
      tlsBusy = true;
      renderView();
      try {
        const rawItems = tlsHostnamesInput
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
        const hostnames = [];
        const ip_addresses = [];
        for (const item of rawItems) {
          if (/^\d{1,3}(\.\d{1,3}){3}$/.test(item) || item.includes(":")) {
            ip_addresses.push(item);
          } else {
            hostnames.push(item);
          }
        }
        const payload = {};
        if (hostnames.length) payload.hostnames = hostnames;
        if (ip_addresses.length) payload.ip_addresses = ip_addresses;
        const genRes = await apiPost("/api/security/tls/generate", payload);
        if (aborted) return;
        try {
          tlsState = await apiGet("/api/security/tls");
        } catch {
          // ignore refresh failure
        }
        showToast(
          genRes?.restart_required
            ? "Self-signed TLS cert generated. Restart LoreLockServer with --tls to enable HTTPS."
            : "Self-signed TLS cert generated.",
          "success"
        );
      } catch (err) {
        if (!aborted) showToast(`TLS cert generation failed: ${err?.message || err}`, "error");
      } finally {
        if (!aborted) {
          tlsBusy = false;
          renderView();
        }
      }
    });

    container.querySelector("#v6-win-interval")?.addEventListener("input", (e) => {
      winSchedulerInterval = e.target.value;
    });

    async function runWinSchedulerAction(endpoint, payload, successMsg) {
      winSchedulerBusy = true;
      renderView();
      try {
        const res = await apiPost(endpoint, payload);
        if (aborted) return;
        if (res && res.ok === false && res.error) {
          showToast(res.error, "error");
        } else {
          showToast(successMsg, "success");
        }
        try {
          winSchedulerState = await apiGet("/api/scheduler/windows");
        } catch {
          // ignore
        }
      } catch (err) {
        if (!aborted) showToast(`Scheduler action failed: ${err?.message || err}`, "error");
      } finally {
        if (!aborted) {
          winSchedulerBusy = false;
          renderView();
        }
      }
    }

    container.querySelector("#v6-win-tracker-install")?.addEventListener("click", () => {
      const interval = Math.max(1, Number(winSchedulerInterval) || 60);
      runWinSchedulerAction(
        "/api/scheduler/windows/install",
        { target: "tracker", interval_minutes: interval },
        `Installed LoreLockOngoingTracker (${interval} min).`
      );
    });
    container.querySelector("#v6-win-tracker-run")?.addEventListener("click", () => {
      runWinSchedulerAction(
        "/api/scheduler/windows/run-now",
        { target: "tracker" },
        "Triggered LoreLockOngoingTracker now."
      );
    });
    container.querySelector("#v6-win-tracker-remove")?.addEventListener("click", () => {
      runWinSchedulerAction(
        "/api/scheduler/windows/remove",
        { target: "tracker" },
        "Removed LoreLockOngoingTracker task."
      );
    });
    container.querySelector("#v6-win-server-install")?.addEventListener("click", () => {
      runWinSchedulerAction(
        "/api/scheduler/windows/install",
        { target: "server" },
        "Installed LoreLockStudioServer sign-in task."
      );
    });
    container.querySelector("#v6-win-server-remove")?.addEventListener("click", () => {
      runWinSchedulerAction(
        "/api/scheduler/windows/remove",
        { target: "server" },
        "Removed LoreLockStudioServer task."
      );
    });

    container.querySelectorAll("[data-copy-share-url]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.getAttribute("data-copy-share-url") || "";
        const lbl = btn.getAttribute("data-copy-share-label") || "URL";
        copyTextToClipboard(val, lbl);
      });
    });

    container.querySelector("#btn-refresh-network-share")?.addEventListener("click", async () => {
      if (networkShareRefreshing) return;
      networkShareRefreshing = true;
      renderView();
      try {
        networkShare = await apiGet("/api/network/share");
      } catch (err) {
        networkShare = { _error: err?.message || "Unavailable", _status: err?.status || 0 };
      } finally {
        networkShareRefreshing = false;
        if (!aborted) renderView();
      }
    });

    container.querySelector("#v6-db-sync-btn")?.addEventListener("click", async () => {
      dbSyncBusy = true;
      renderView();
      try {
        const res = await apiPost("/api/db/sync", {});
        if (aborted) return;
        if (res?.status) {
          dbStatus = res.status;
        } else {
          dbStatus = await apiGet("/api/db/status");
        }
        const booksSynced = res?.summary?.books_synced ?? 0;
        const chaptersSynced = res?.summary?.chapters_synced ?? 0;
        showToast(`Synced ${booksSynced} books and ${chaptersSynced} chapters to SQLite FTS5.`, "success");
      } catch (err) {
        if (!aborted) showToast(`DB sync failed: ${err?.message || err}`, "error");
      } finally {
        if (!aborted) {
          dbSyncBusy = false;
          renderView();
        }
      }
    });
  }

  container.innerHTML = `<div class="card">Loading settings...</div>`;

  try {
    const providersRes = await apiGet("/api/settings/providers");
    if (aborted) {
      window.removeEventListener("beforeunload", onBeforeUnload);
      return null;
    }

    const parsedProviders = normalizeProvidersResponse(providersRes);
    providerStates = parsedProviders.providerStates;
    defaults = parsedProviders.defaults;
    secretStorage = parsedProviders.secretStorage;
    if (parsedProviders.providerStates.local?.base_url) {
      localBaseUrlInput = parsedProviders.providerStates.local.base_url;
    }

    renderView();
  } catch (err) {
    if (!aborted) {
      container.innerHTML = `
        <div class="card">
          <h2>Settings</h2>
          <p style="color:var(--accent-err, var(--status-fail));">Failed to load settings: ${escapeHtml(err?.message || err)}</p>
        </div>
      `;
    }
  }

  return () => {
    aborted = true;
    window.removeEventListener("beforeunload", onBeforeUnload);
  };
}
