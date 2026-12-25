/**
 * LoreLock Studio v3.0 — REST API Client, SSE Streamer, Modals, Toasts & Formatters
 */

async function requestJson(path, options = {}) {
  const activeWs =
    typeof window !== "undefined" ? String(window.__LORELOCK_ACTIVE_WORKSPACE__ || "").trim() : "";
  const headers = {
    Accept: "application/json",
    ...(activeWs && activeWs.toLowerCase() !== "all" ? { "X-LoreLock-Workspace": activeWs } : {}),
    ...(options.headers || {}),
  };
  const res = await fetch(path, { ...options, headers, credentials: "same-origin" });
  const text = await res.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { raw: text };
    }
  }
  if (!res.ok) {
    if (res.status === 401 && typeof window !== "undefined") {
      window.dispatchEvent(
        new CustomEvent("lorelock:auth-required", { detail: { path, data } })
      );
    }
    const msg =
      (data && (data.error || data.detail || data.message)) ||
      `HTTP ${res.status} ${res.statusText}`;
    const err = new Error(msg);
    err.status = res.status;
    err.payload = data;
    throw err;
  }
  return data;
}

export function apiGet(path, options = {}) {
  return requestJson(path, { ...options, method: "GET" });
}

export function apiPost(path, body) {
  const options = { method: "POST" };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  return requestJson(path, options);
}

export function apiPut(path, body) {
  const options = { method: "PUT" };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  return requestJson(path, options);
}

export function apiDelete(path) {
  return requestJson(path, { method: "DELETE" });
}

export function apiUpload(path, file, extraHeaders = {}) {
  const headers = {
    "Content-Type": file?.type || "application/octet-stream",
    "X-Filename": encodeURIComponent(file?.name || "upload.bin"),
    ...extraHeaders,
  };
  return requestJson(path, {
    method: "POST",
    headers,
    body: file,
  });
}

export function streamJob(jobId, onLog, onStatus, onErrorOrOptions) {
  const url = `/api/jobs/${encodeURIComponent(jobId)}/stream`;
  const source = new EventSource(url);
  const onError =
    typeof onErrorOrOptions === "function"
      ? onErrorOrOptions
      : typeof onErrorOrOptions?.onError === "function"
      ? onErrorOrOptions.onError
      : null;

  const safeParse = (raw) => {
    if (typeof raw !== "string" || !raw) return {};
    try {
      return JSON.parse(raw);
    } catch {
      return { message: raw };
    }
  };

  source.addEventListener("log", (event) => {
    if (typeof onLog === "function") {
      onLog(safeParse(event.data));
    }
  });

  source.addEventListener("status", (event) => {
    if (typeof onStatus === "function") {
      onStatus(safeParse(event.data));
    }
  });

  if (onError) {
    source.addEventListener("error", (event) => {
      onError(event, source);
    });
  }

  return source;
}

export function showToast(message, type = "info") {
  const root = document.getElementById("toast-root");
  if (!root) return;

  const normalized =
    type === "pass"
      ? "success"
      : type === "fail"
      ? "error"
      : type === "warning"
      ? "warn"
      : type;

  const toast = document.createElement("div");
  toast.className = `toast toast-${normalized}`;
  toast.setAttribute("role", "status");
  toast.textContent = String(message ?? "");

  const dismiss = () => {
    if (toast.parentNode) {
      toast.remove();
    }
  };

  toast.addEventListener("click", dismiss);
  root.appendChild(toast);
  window.setTimeout(dismiss, 4200);
}

const MODAL_FOCUSABLE_SELECTOR = [
  "a[href]",
  "area[href]",
  "button:not([disabled])",
  "input:not([disabled]):not([type='hidden'])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "iframe",
  "object",
  "embed",
  "[contenteditable='true']",
  "[tabindex]:not([tabindex='-1'])",
].join(", ");

function getModalFocusableElements(container) {
  if (!container) return [];
  return Array.from(container.querySelectorAll(MODAL_FOCUSABLE_SELECTOR)).filter((el) => {
    if (!(el instanceof HTMLElement)) return false;
    if (el.hasAttribute("disabled") || el.getAttribute("aria-hidden") === "true") return false;
    if (el.closest(".hidden, [hidden], [inert]")) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return false;
    return true;
  });
}

let activeKeyHandler = null;
let activeModalOnClose = null;
let modalTriggerEl = null;
let modalIsOpen = false;

export function closeModal() {
  const root = document.getElementById("modal-root");
  if (!root) return;
  const wasOpen = modalIsOpen || !root.classList.contains("hidden");
  modalIsOpen = false;

  root.classList.add("hidden");
  root.setAttribute("aria-hidden", "true");
  root.innerHTML = "";
  if (activeKeyHandler) {
    document.removeEventListener("keydown", activeKeyHandler);
    activeKeyHandler = null;
  }

  const appShell = document.getElementById("app-shell");
  if (appShell) {
    appShell.inert = false;
    appShell.removeAttribute("aria-hidden");
  }

  const triggerToRestore = modalTriggerEl;
  modalTriggerEl = null;
  if (
    wasOpen &&
    triggerToRestore &&
    triggerToRestore.isConnected &&
    typeof triggerToRestore.focus === "function"
  ) {
    try {
      triggerToRestore.focus();
    } catch {
      // ignore focus restoration errors
    }
  }

  const onClose = activeModalOnClose;
  activeModalOnClose = null;
  if (typeof onClose === "function") {
    try {
      onClose();
    } catch (err) {
      console.error("Modal onClose error:", err);
    }
  }
}

export function showModal({ title = "", bodyHtml = "", onMount = null, onClose = null, footerHtml = "", size = "md" } = {}) {
  const root = document.getElementById("modal-root");
  if (!root) return;

  closeModal();
  modalTriggerEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  modalIsOpen = true;
  activeModalOnClose = typeof onClose === "function" ? onClose : null;

  const sizeClass = size === "lg" ? " modal-lg" : "";
  root.innerHTML = `
    <div class="modal-backdrop" data-modal-close="1"></div>
    <div class="modal modal-card${sizeClass}" role="dialog" aria-modal="true" aria-labelledby="modal-title-text" tabindex="-1">
      <div class="modal-header">
        <h2 class="modal-title" id="modal-title-text">${escapeHtml(title)}</h2>
        <button type="button" class="btn btn-ghost btn-icon" data-modal-close="1" aria-label="Close modal">✕</button>
      </div>
      <div class="modal-body">${bodyHtml}</div>
      ${footerHtml ? `<div class="modal-footer">${footerHtml}</div>` : ""}
    </div>
  `;

  const appShell = document.getElementById("app-shell");
  if (appShell) {
    appShell.inert = true;
    appShell.setAttribute("aria-hidden", "true");
  }

  root.classList.remove("hidden");
  root.setAttribute("aria-hidden", "false");

  root.querySelectorAll("[data-modal-close]").forEach((el) => {
    el.addEventListener("click", () => closeModal());
  });

  activeKeyHandler = (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeModal();
      return;
    }
    if (event.key === "Tab") {
      const dialogEl = root.querySelector(".modal-card");
      if (!dialogEl) return;
      const focusables = getModalFocusableElements(dialogEl);
      if (focusables.length === 0) {
        event.preventDefault();
        if (dialogEl instanceof HTMLElement) dialogEl.focus();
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
    }
  };
  document.addEventListener("keydown", activeKeyHandler);

  const modalEl = root.querySelector(".modal-card");
  if (typeof onMount === "function" && modalEl) {
    onMount(modalEl, closeModal);
  }

  if (modalEl instanceof HTMLElement && !modalEl.contains(document.activeElement)) {
    const autoFocusEl = modalEl.querySelector("[autofocus]");
    const bodyInputEl = modalEl.querySelector(
      ".modal-body input:not([disabled]):not([type='hidden']), .modal-body select:not([disabled]), .modal-body textarea:not([disabled])"
    );
    const focusables = getModalFocusableElements(modalEl);
    const initialTarget =
      (autoFocusEl instanceof HTMLElement && focusables.includes(autoFocusEl) && autoFocusEl) ||
      (bodyInputEl instanceof HTMLElement && focusables.includes(bodyInputEl) && bodyInputEl) ||
      focusables[0] ||
      modalEl;
    try {
      initialTarget.focus();
    } catch {
      // ignore initial focus errors
    }
  }
}

export function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function formatUsd(n) {
  const num = Number(n);
  if (!Number.isFinite(num) || num === 0) return "$0.00";
  const abs = Math.abs(num);
  if (abs > 0 && abs < 0.01) {
    return `$${num.toFixed(4)}`;
  }
  return `$${num.toFixed(2)}`;
}

export function formatNumber(n) {
  const num = Number(n);
  if (!Number.isFinite(num)) return "0";
  return Math.round(num).toLocaleString("en-US");
}
