import {
  apiDelete,
  apiGet,
  apiPost,
  apiPut,
  closeModal,
  escapeHtml,
  showModal,
  showToast,
} from "../../api.js";
import { RGADocument } from "../../crdt.js";

const SAFE_HEX_COLOR_RE = /^#[0-9a-f]{3,8}$/i;

function sanitizePeerColor(rawColor) {
  const candidate = String(rawColor || "").trim();
  return SAFE_HEX_COLOR_RE.test(candidate) ? candidate : "#d4a853";
}

export function utf16ToCodePointOffset(text, utf16Offset) {
  const str = String(text ?? "");
  const clamped = Math.max(0, Math.min(str.length, Math.floor(Number(utf16Offset) || 0)));
  let cp = 0;
  let i = 0;
  while (i < clamped) {
    const code = str.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff && i + 1 < str.length) {
      const next = str.charCodeAt(i + 1);
      if (next >= 0xdc00 && next <= 0xdfff) {
        i += 2;
        cp += 1;
        continue;
      }
    }
    i += 1;
    cp += 1;
  }
  return cp;
}

export function codePointToUtf16Offset(text, cpOffset) {
  const str = String(text ?? "");
  const target = Math.max(0, Math.floor(Number(cpOffset) || 0));
  let cp = 0;
  let i = 0;
  while (i < str.length && cp < target) {
    const code = str.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff && i + 1 < str.length) {
      const next = str.charCodeAt(i + 1);
      if (next >= 0xdc00 && next <= 0xdfff) {
        i += 2;
        cp += 1;
        continue;
      }
    }
    i += 1;
    cp += 1;
  }
  return i;
}

export function createCollabController({
  container,
  state,
  loadChapterDetail,
  renderUI,
  refreshEditMetaDom,
  showToast: toastFn,
}) {
  const notify = toastFn || showToast;
  let collabSource = null;
  let presenceTimer = null;
  let crdtWs = null;
  let crdtDoc = null;
  let crdtWsTarget = "";
  let crdtCursorTimer = null;
  let crdtPingTimer = null;
  let crdtReconnectTimer = null;
  let crdtReconnectAttempts = 0;
  const CRDT_MAX_RECONNECT_ATTEMPTS = 5;
  let pendingWsSaveResolve = null;
  let pendingWsSaveReject = null;
  let pendingWsSaveTimer = null;

  function clearPendingWsSaveTimer() {
    if (pendingWsSaveTimer) {
      clearTimeout(pendingWsSaveTimer);
      pendingWsSaveTimer = null;
    }
  }

  function resolvePendingWsSave(value) {
    clearPendingWsSaveTimer();
    if (pendingWsSaveResolve) {
      const resolveFn = pendingWsSaveResolve;
      pendingWsSaveResolve = null;
      pendingWsSaveReject = null;
      resolveFn(value);
      return true;
    }
    return false;
  }

  function rejectPendingWsSave(reason) {
    clearPendingWsSaveTimer();
    if (pendingWsSaveReject) {
      const rejectFn = pendingWsSaveReject;
      pendingWsSaveResolve = null;
      pendingWsSaveReject = null;
      rejectFn(reason instanceof Error ? reason : new Error(String(reason || "WebSocket save failed")));
      return true;
    }
    return false;
  }

  function clearCrdtReconnectTimer() {
    if (crdtReconnectTimer) {
      clearTimeout(crdtReconnectTimer);
      crdtReconnectTimer = null;
    }
  }

  function renderCollabPillHtml() {
    const active = (state.presence || []).filter((p) => {
      if (!p || typeof p !== "object") return false;
      if (!state.slug) return true;
      return !p.slug || p.slug === state.slug;
    });
    if (active.length === 0) {
      return `<span id="reader-collab-pill" class="reader-collab-pill" title="Live collaboration connected"><span class="reader-collab-dot"></span><span>Solo</span></span>`;
    }
    const anyEditing = active.some(
      (p) => p.editing && (p.chapter_index == null || Number(p.chapter_index) === Number(state.currentIndex))
    );
    const tooltip = active
      .map((p) => {
        const name = p.display_name || p.user_id || "User";
        const ch = p.chapter_index != null ? `Ch ${p.chapter_index}` : "Book";
        const mode = p.editing ? "editing" : "reading";
        return `${name} — ${ch} (${mode})`;
      })
      .join("\n");
    const summary =
      active.length <= 2
        ? active.map((p) => p.display_name || p.user_id || "User").join(", ")
        : `${active.length} active`;
    return `<span id="reader-collab-pill" class="reader-collab-pill" title="${escapeHtml(tooltip)}"><span class="reader-collab-dot${anyEditing ? " editing" : ""}"></span><span>👥 ${escapeHtml(summary)}</span></span>`;
  }

  function updateCollabPillDom() {
    const existing = container.querySelector("#reader-collab-pill");
    if (!existing) return;
    const tmp = document.createElement("div");
    tmp.innerHTML = renderCollabPillHtml();
    const nextEl = tmp.firstElementChild;
    if (nextEl) existing.replaceWith(nextEl);
  }

  function renderUpdateBannerHtml() {
    const upd = state.remoteChapterUpdate;
    if (!upd) return "";
    return `
      <div id="reader-update-banner" class="reader-update-banner" role="status">
        <span>
          <strong>Chapter ${escapeHtml(String(state.currentIndex))}</strong> was updated to
          <strong>v${escapeHtml(String(upd.version))}</strong> by <strong>${escapeHtml(upd.editor || "another editor")}</strong>.
        </span>
        <div class="reader-toolbar-group">
          <button type="button" class="reader-btn reader-btn-primary" id="reader-reload-latest-btn">Reload Latest</button>
          <button type="button" class="reader-btn" id="reader-dismiss-update-btn">Dismiss</button>
        </div>
      </div>
    `;
  }

  function updateRemoteBannerDom() {
    const slot = container.querySelector("#reader-update-banner-slot");
    if (!slot) return;
    slot.innerHTML = renderUpdateBannerHtml();
    slot.querySelector("#reader-reload-latest-btn")?.addEventListener("click", () => {
      state.remoteChapterUpdate = null;
      loadChapterDetail(state.currentIndex, false, { forceReload: true });
    });
    slot.querySelector("#reader-dismiss-update-btn")?.addEventListener("click", () => {
      state.remoteChapterUpdate = null;
      updateRemoteBannerDom();
    });
  }

  function renderCrdtBarHtml() {
    const statusMap = {
      live: { label: "Live CRDT Sync", cls: "live" },
      connecting: { label: "Connecting CRDT...", cls: "connecting" },
      readonly: { label: "Live CRDT (Read-Only)", cls: "readonly" },
      disconnected: { label: "Local Draft (CRDT Offline)", cls: "" },
    };
    const info = statusMap[state.crdtStatus] || statusMap.disconnected;
    const peers = Array.isArray(state.crdtPeers) ? state.crdtPeers : [];
    const peerHtml = peers.map((p) => {
      const isSelf = p.site_id && p.site_id === state.crdtSiteId;
      const name = String(p.display_name || p.user_id || "Editor") + (isSelf ? " (you)" : "");
      const color = sanitizePeerColor(p.color);
      const pos = Number.isFinite(Number(p.cursor_start)) && Number(p.cursor_start) >= 0
        ? ` @${Number(p.cursor_start)}`
        : "";
      return `<span class="reader-peer-chip" title="${escapeHtml(name + (p.readonly ? " [read-only]" : ""))}"><span class="reader-peer-swatch" style="background:${escapeHtml(color)};"></span><span>${escapeHtml(name + pos)}</span></span>`;
    }).join("");
    return `
      <div id="reader-crdt-bar" class="reader-crdt-bar">
        <span class="reader-crdt-status">
          <span class="reader-crdt-dot ${info.cls}"></span>
          <span>${escapeHtml(info.label)}</span>
        </span>
        <div class="reader-crdt-peers">${peerHtml || `<span style="color:var(--reader-muted);">No peers in room</span>`}</div>
      </div>
    `;
  }

  function updateCrdtBarDom() {
    const existing = container.querySelector("#reader-crdt-bar");
    if (!existing) return;
    const tmp = document.createElement("div");
    tmp.innerHTML = renderCrdtBarHtml();
    const nextEl = tmp.firstElementChild;
    if (nextEl) existing.replaceWith(nextEl);
  }

  function disconnectCrdtWs(opts = {}) {
    clearCrdtReconnectTimer();
    if (!opts?.keepReconnectCount) {
      crdtReconnectAttempts = 0;
    }
    if (crdtCursorTimer) {
      clearTimeout(crdtCursorTimer);
      crdtCursorTimer = null;
    }
    if (crdtPingTimer) {
      clearInterval(crdtPingTimer);
      crdtPingTimer = null;
    }
    rejectPendingWsSave(new Error("WebSocket disconnected"));
    if (crdtWs) {
      const prevWs = crdtWs;
      crdtWs = null;
      try {
        prevWs.close(1000, "Leaving editor");
      } catch {
        // Ignore close error
      }
    }
    crdtDoc = null;
    crdtWsTarget = "";
    state.crdtStatus = "disconnected";
    state.crdtSiteId = "";
    state.crdtReadonly = false;
    state.crdtPeers = [];
    updateCrdtBarDom();
  }

  function sendCrdtCursorNow() {
    if (!crdtWs || crdtWs.readyState !== WebSocket.OPEN) return;
    const ta = container.querySelector("#reader-edit-textarea");
    if (!ta) return;
    const taText = String(ta.value || "");
    try {
      crdtWs.send(JSON.stringify({
        type: "cursor",
        start: utf16ToCodePointOffset(taText, Number(ta.selectionStart || 0)),
        end: utf16ToCodePointOffset(taText, Number(ta.selectionEnd || 0)),
      }));
    } catch {
      // Ignore send failure
    }
  }

  function scheduleCrdtCursor() {
    if (!crdtWs || crdtWs.readyState !== WebSocket.OPEN) return;
    if (crdtCursorTimer) return;
    crdtCursorTimer = setTimeout(() => {
      crdtCursorTimer = null;
      sendCrdtCursorNow();
    }, 90);
  }

  function isCrdtWritable() {
    return Boolean(crdtWs && crdtWs.readyState === WebSocket.OPEN && !state.crdtReadonly);
  }

  function sendCrdtOpsForText(nextText) {
    if (!crdtDoc || !isCrdtWritable()) return false;
    const ops = crdtDoc.diffAndApply(nextText);
    if (ops.length > 0) {
      try {
        crdtWs.send(JSON.stringify({ type: "ops", epoch: state.crdtEpoch, ops }));
      } catch {
        // Ignore WS send failure
      }
    }
    return true;
  }

  function saveViaCrdtWs() {
    return new Promise((resolve, reject) => {
      clearPendingWsSaveTimer();
      pendingWsSaveResolve = resolve;
      pendingWsSaveReject = reject;
      try {
        crdtWs.send(JSON.stringify({ type: "save", comment: "Reader live edit" }));
      } catch (sendErr) {
        rejectPendingWsSave(sendErr);
        return;
      }
      pendingWsSaveTimer = setTimeout(() => {
        pendingWsSaveTimer = null;
        rejectPendingWsSave(new Error("WebSocket save timed out"));
      }, 6000);
    });
  }

  function connectCrdtWs(opts = {}) {
    if (state.disposed || state.viewMode !== "edit" || !state.slug || state.currentIndex == null) {
      disconnectCrdtWs();
      return;
    }
    if (typeof WebSocket === "undefined") return;
    const target = `${state.slug}::${state.currentIndex}`;
    if (crdtWs && crdtWsTarget === target && (crdtWs.readyState === WebSocket.OPEN || crdtWs.readyState === WebSocket.CONNECTING)) {
      return;
    }
    disconnectCrdtWs({ keepReconnectCount: Boolean(opts?.isReconnect) });
    crdtWsTarget = target;
    state.crdtStatus = "connecting";
    updateCrdtBarDom();

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/api/ws/collab/${encodeURIComponent(state.slug)}/${encodeURIComponent(String(state.currentIndex))}`;
    let ws;
    try {
      ws = new WebSocket(wsUrl);
    } catch {
      state.crdtStatus = "disconnected";
      updateCrdtBarDom();
      return;
    }
    crdtWs = ws;

    ws.onopen = () => {
      if (state.disposed || crdtWs !== ws) return;
      crdtPingTimer = setInterval(() => {
        if (crdtWs === ws && ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ type: "ping" }));
          } catch {
            // Ignore ping error
          }
        }
      }, 25000);
    };

    ws.onmessage = (ev) => {
      if (state.disposed || crdtWs !== ws) return;
      let msg = null;
      try {
        msg = JSON.parse(String(ev.data || "{}"));
      } catch {
        return;
      }
      if (!msg || typeof msg !== "object") return;

      if (msg.type === "init") {
        crdtReconnectAttempts = 0;
        clearCrdtReconnectTimer();
        state.crdtSiteId = String(msg.site_id || "");
        state.crdtEpoch = Number(msg.epoch || 1);
        state.crdtReadonly = Boolean(msg.readonly);
        state.crdtStatus = state.crdtReadonly ? "readonly" : "live";
        state.crdtPeers = Array.isArray(msg.peers) ? msg.peers : [];
        if (Number.isFinite(Number(msg.version))) {
          state.chapterVersion = Number(msg.version);
        }
        crdtDoc = RGADocument.fromSnapshot(msg.snapshot || { clock: 0, nodes: [] }, state.crdtSiteId || "local");
        const crdtText = crdtDoc.text();
        state.draftText = crdtText;
        state.dirty = Boolean(msg.dirty) || crdtText !== String(state.currentChapter?.translation || "");
        const ta = container.querySelector("#reader-edit-textarea");
        if (ta) {
          if (ta.value !== crdtText) ta.value = crdtText;
          ta.readOnly = state.crdtReadonly;
        }
        updateCrdtBarDom();
        refreshEditMetaDom();
      } else if (msg.type === "ops") {
        if (!crdtDoc || Number(msg.epoch || 0) !== Number(state.crdtEpoch || 1)) return;
        if (msg.from && msg.from === state.crdtSiteId) return;
        const ta = container.querySelector("#reader-edit-textarea");
        const hadFocus = Boolean(ta && document.activeElement === ta);
        const prevText = ta ? String(ta.value || "") : "";
        const startAnchor = ta
          ? crdtDoc.anchorForOffset(utf16ToCodePointOffset(prevText, Number(ta.selectionStart || 0)))
          : null;
        const endAnchor = ta
          ? crdtDoc.anchorForOffset(utf16ToCodePointOffset(prevText, Number(ta.selectionEnd || 0)))
          : null;

        crdtDoc.applyOps(Array.isArray(msg.ops) ? msg.ops : []);
        const nextText = crdtDoc.text();
        state.draftText = nextText;
        state.dirty = nextText !== String(state.currentChapter?.translation || "");
        if (ta) {
          if (ta.value !== nextText) {
            ta.value = nextText;
          }
          if (hadFocus && startAnchor && endAnchor) {
            const nextStart = codePointToUtf16Offset(nextText, crdtDoc.offsetForAnchor(startAnchor));
            const nextEnd = codePointToUtf16Offset(nextText, crdtDoc.offsetForAnchor(endAnchor));
            try {
              ta.setSelectionRange(nextStart, nextEnd);
            } catch {
              // Ignore selection range error
            }
          }
        }
        refreshEditMetaDom();
      } else if (msg.type === "peer_joined" || msg.type === "peer_left") {
        state.crdtPeers = Array.isArray(msg.peers) ? msg.peers : [];
        updateCrdtBarDom();
      } else if (msg.type === "peer_cursor") {
        const sid = String(msg.site_id || "");
        state.crdtPeers = (state.crdtPeers || []).map((p) => (
          p.site_id === sid
            ? { ...p, cursor_start: Number(msg.cursor_start ?? -1), cursor_end: Number(msg.cursor_end ?? -1) }
            : p
        ));
        updateCrdtBarDom();
      } else if (msg.type === "saved") {
        const newVer = Number(msg.version || state.chapterVersion);
        state.chapterVersion = newVer;
        state.localSavedVersions.add(newVer);
        state.remoteChapterUpdate = null;
        if (state.currentChapter) {
          state.currentChapter.translation = state.draftText;
          state.currentChapter.version = newVer;
        }
        state.dirty = false;
        refreshEditMetaDom();
        updateRemoteBannerDom();
        if (!resolvePendingWsSave(msg)) {
          notify?.(`Saved Chapter ${state.currentIndex} v${newVer} by ${msg.editor || "collaborator"}.`, "info");
        }
      } else if (msg.type === "doc_reset") {
        state.crdtEpoch = Number(msg.epoch || (state.crdtEpoch + 1));
        if (Number.isFinite(Number(msg.version))) {
          state.chapterVersion = Number(msg.version);
        }
        crdtDoc = RGADocument.fromSnapshot(msg.snapshot || { clock: 0, nodes: [] }, state.crdtSiteId || "local");
        const nextText = crdtDoc.text();
        state.draftText = nextText;
        if (state.currentChapter) {
          state.currentChapter.translation = nextText;
          state.currentChapter.version = state.chapterVersion;
        }
        state.dirty = false;
        state.remoteChapterUpdate = null;
        const ta = container.querySelector("#reader-edit-textarea");
        if (ta) ta.value = nextText;
        refreshEditMetaDom();
        updateRemoteBannerDom();
        notify?.(`Chapter ${state.currentIndex} reloaded to v${state.chapterVersion} by ${msg.editor || "collaborator"}.`, "info");
      } else if (msg.type === "error") {
        const errMsg = String(msg.error || "CRDT room error");
        if (!rejectPendingWsSave(new Error(errMsg))) {
          notify?.(errMsg, "warning");
        }
      }
    };

    ws.onclose = () => {
      if (crdtWs !== ws) return;
      if (crdtPingTimer) {
        clearInterval(crdtPingTimer);
        crdtPingTimer = null;
      }
      if (crdtCursorTimer) {
        clearTimeout(crdtCursorTimer);
        crdtCursorTimer = null;
      }
      rejectPendingWsSave(new Error("WebSocket connection closed"));
      crdtWs = null;
      crdtDoc = null;
      crdtWsTarget = "";
      state.crdtStatus = "disconnected";
      state.crdtPeers = [];
      updateCrdtBarDom();

      const stillEditing =
        !state.disposed &&
        state.viewMode === "edit" &&
        Boolean(state.slug) &&
        state.currentIndex != null &&
        `${state.slug}::${state.currentIndex}` === target;
      if (stillEditing && crdtReconnectAttempts < CRDT_MAX_RECONNECT_ATTEMPTS) {
        const delayMs = Math.min(16000, 1000 * Math.pow(2, crdtReconnectAttempts));
        crdtReconnectAttempts += 1;
        clearCrdtReconnectTimer();
        crdtReconnectTimer = setTimeout(() => {
          crdtReconnectTimer = null;
          if (
            state.disposed ||
            state.viewMode !== "edit" ||
            `${state.slug}::${state.currentIndex}` !== target
          ) {
            return;
          }
          connectCrdtWs({ isReconnect: true });
        }, delayMs);
      }
    };
  }

  function sendPresenceHeartbeat(leave = false) {
    if (leave) {
      apiPost("/api/collab/presence", { leave: true }).catch(() => {});
      return;
    }
    if (state.disposed) return;
    apiPost("/api/collab/presence", {
      slug: state.slug || "",
      chapter_index: state.currentIndex,
      view: "reader",
      editing: state.viewMode === "edit",
    })
      .then((res) => {
        if (!state.disposed && Array.isArray(res?.presence)) {
          state.presence = res.presence;
          updateCollabPillDom();
        }
      })
      .catch(() => {});
  }

  function connectCollabSse() {
    if (typeof EventSource === "undefined") return;
    try {
      collabSource = new EventSource("/api/collab/events");
      collabSource.addEventListener("presence_update", (ev) => {
        if (state.disposed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          if (Array.isArray(data?.presence)) {
            state.presence = data.presence;
            updateCollabPillDom();
          }
        } catch {
          // Ignore malformed SSE payload
        }
      });
      collabSource.addEventListener("chapter_updated", (ev) => {
        if (state.disposed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          const ver = Number(data?.version || 0);
          if (
            data?.slug === state.slug &&
            Number(data?.index) === Number(state.currentIndex) &&
            ver > Number(state.chapterVersion || 0) &&
            !state.localSavedVersions.has(ver)
          ) {
            state.remoteChapterUpdate = {
              version: ver,
              editor: String(data?.editor || "collaborator"),
            };
            updateRemoteBannerDom();
            notify?.(
              `Chapter ${state.currentIndex} updated to v${ver} by ${state.remoteChapterUpdate.editor}.`,
              "info"
            );
          }
        } catch {
          // Ignore malformed SSE payload
        }
      });
    } catch {
      collabSource = null;
    }
  }

  function openConflictModal(conflictPayload = {}) {
    const serverVer = Number(conflictPayload.current_version ?? 0) || "?";
    const updatedBy = String(conflictPayload.updated_by || "another editor");
    const updatedAt = String(conflictPayload.updated_at || "");
    const serverText = typeof conflictPayload.current_translation === "string"
      ? conflictPayload.current_translation
      : "";

    showModal({
      title: `Version Conflict — Chapter ${state.currentIndex}`,
      size: "lg",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <div style="padding:10px 12px; border-radius:8px; background:rgba(229,169,60,0.14); border:1px solid rgba(229,169,60,0.45); font-size:0.86rem;">
            Your edit was based on <strong>v${escapeHtml(String(state.chapterVersion))}</strong>, but
            <strong>${escapeHtml(updatedBy)}</strong> saved <strong>v${escapeHtml(String(serverVer))}</strong>${updatedAt ? ` (${escapeHtml(updatedAt)})` : ""}.
          </div>
          ${
            serverText
              ? `
                <div>
                  <div style="font-size:0.8rem; font-weight:600; margin-bottom:4px;">Latest Server Version Preview</div>
                  <div class="reader-diff-pane" style="max-height:240px;">${escapeHtml(serverText)}</div>
                </div>
              `
              : ""
          }
          <div style="display:flex; justify-content:flex-end; flex-wrap:wrap; gap:8px;">
            <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
            ${
              Number.isFinite(Number(conflictPayload.current_version))
                ? `<button type="button" class="reader-btn" id="reader-conflict-rebase-btn">Keep My Draft (Rebase to v${escapeHtml(String(conflictPayload.current_version))})</button>`
                : ""
            }
            <button type="button" class="reader-btn reader-btn-primary" id="reader-conflict-reload-btn">Reload Latest Text</button>
          </div>
        </div>
      `,
      onMount: (modalEl) => {
        modalEl.querySelector("#reader-conflict-reload-btn")?.addEventListener("click", async () => {
          closeModal();
          await loadChapterDetail(state.currentIndex, false, { forceReload: true, skipDirtyCheck: true });
          notify?.(`Reloaded latest Chapter ${state.currentIndex}.`, "info");
        });
        modalEl.querySelector("#reader-conflict-rebase-btn")?.addEventListener("click", () => {
          const nextVer = Number(conflictPayload.current_version);
          if (Number.isFinite(nextVer)) {
            state.chapterVersion = nextVer;
          }
          state.remoteChapterUpdate = null;
          closeModal();
          renderUI();
          notify?.(`Rebased draft onto v${state.chapterVersion}. Click Save Translation again to overwrite.`, "warning");
        });
      },
    });
  }

  async function openRevisionHistoryModal() {
    if (!state.slug || state.currentIndex == null) return;
    const slugEnc = encodeURIComponent(state.slug);
    const chIdx = Number(state.currentIndex);

    showModal({
      title: `Revision History — Chapter ${chIdx} (Current v${state.chapterVersion})`,
      size: "lg",
      bodyHtml: `<div id="reader-rev-body"><span style="color:var(--text-secondary, #a4aec0);">Loading revisions...</span></div>`,
      onMount: async (modalEl) => {
        const bodyEl = modalEl.querySelector("#reader-rev-body");
        if (!bodyEl) return;
        try {
          const res = await apiGet(`/api/books/${slugEnc}/chapters/${chIdx}/revisions?limit=50`);
          const revisions = Array.isArray(res?.revisions) ? res.revisions : [];
          if (revisions.length === 0) {
            bodyEl.innerHTML = `<p style="margin:0; color:var(--text-secondary, #a4aec0);">No archived revisions yet for Chapter ${chIdx}. Save an edit to create the first snapshot.</p>`;
            return;
          }
          bodyEl.innerHTML = `
            <div class="reader-rev-list">
              ${revisions
                .map((rev) => {
                  const preview = String(rev?.translation || "").slice(0, 260);
                  return `
                    <div class="reader-rev-item">
                      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                          <span class="reader-badge reader-badge-info">v${escapeHtml(String(rev.version ?? "?"))}</span>
                          <strong>${escapeHtml(rev.editor || "studio")}</strong>
                          <span style="font-size:0.78rem; color:var(--text-secondary, #a4aec0);">${escapeHtml(rev.created_at || "")}</span>
                          ${rev.comment ? `<span style="font-size:0.78rem; color:var(--text-secondary, #a4aec0);">— ${escapeHtml(rev.comment)}</span>` : ""}
                        </div>
                        <div style="display:flex; gap:6px;">
                          <button type="button" class="reader-btn" data-rev-toggle="${escapeHtml(String(rev.id))}">View</button>
                          <button type="button" class="reader-btn reader-btn-primary" data-rev-restore="${escapeHtml(String(rev.id))}" data-rev-ver="${escapeHtml(String(rev.version ?? ""))}">Restore</button>
                        </div>
                      </div>
                      <div style="font-size:0.78rem; color:var(--text-secondary, #a4aec0); white-space:pre-wrap; overflow-wrap:anywhere;">${escapeHtml(preview)}${String(rev?.translation || "").length > 260 ? "…" : ""}</div>
                      <div id="reader-rev-full-${escapeHtml(String(rev.id))}" style="display:none; max-height:220px; overflow-y:auto; padding:8px; border-radius:6px; background:var(--bg-surface, #171c26); border:1px solid var(--border-strong, rgba(232,236,244,0.16)); white-space:pre-wrap; overflow-wrap:anywhere; font-size:0.8rem;">${escapeHtml(rev.translation || "")}</div>
                    </div>
                  `;
                })
                .join("")}
            </div>
          `;

          bodyEl.querySelectorAll("[data-rev-toggle]").forEach((btn) => {
            btn.addEventListener("click", () => {
              const revId = btn.getAttribute("data-rev-toggle");
              const fullEl = bodyEl.querySelector(`#reader-rev-full-${CSS.escape(revId || "")}`);
              if (!fullEl) return;
              const open = fullEl.style.display !== "none";
              fullEl.style.display = open ? "none" : "block";
              btn.textContent = open ? "View" : "Hide";
            });
          });

          bodyEl.querySelectorAll("[data-rev-restore]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              const revId = btn.getAttribute("data-rev-restore");
              const revVer = btn.getAttribute("data-rev-ver") || revId;
              if (!revId) return;
              btn.disabled = true;
              try {
                const restoreRes = await apiPost(
                  `/api/books/${slugEnc}/chapters/${chIdx}/revisions/${encodeURIComponent(revId)}/restore`,
                  {}
                );
                const restored = restoreRes?.chapter && typeof restoreRes.chapter === "object"
                  ? restoreRes.chapter
                  : restoreRes;
                const newVer = Number(restored?.version ?? (state.chapterVersion + 1));
                state.chapterVersion = newVer;
                state.localSavedVersions.add(newVer);
                state.remoteChapterUpdate = null;

                state.currentChapter = {
                  ...state.currentChapter,
                  ...(restored || {}),
                  version: newVer,
                };
                state.draftText = String(state.currentChapter?.translation || "");
                state.dirty = false;
                const listIdx = state.chapters.findIndex((c) => Number(c.index) === chIdx);
                if (listIdx >= 0) {
                  state.chapters[listIdx] = {
                    ...state.chapters[listIdx],
                    translation: state.currentChapter.translation,
                  };
                }
                closeModal();
                if (!state.disposed) renderUI();
                notify?.(`Restored revision v${revVer} as v${newVer}.`, "success");
              } catch (err) {
                notify?.(`Restore failed: ${err?.message || err}`, "error");
                btn.disabled = false;
              }
            });
          });
        } catch (err) {
          bodyEl.innerHTML = `<span style="color:var(--accent-err, var(--status-fail));">Failed to load revisions: ${escapeHtml(err?.message || err)}</span>`;
        }
      },
    });
  }

  async function openCommentsModal() {
    if (!state.slug || state.currentIndex == null) return;
    const slugEnc = encodeURIComponent(state.slug);
    const chIdx = Number(state.currentIndex);

    showModal({
      title: `Chapter Comments — Chapter ${chIdx}`,
      size: "lg",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <form id="reader-comment-form" style="display:flex; flex-direction:column; gap:8px; padding:10px; border-radius:8px; background:var(--bg-input, #11151d); border:1px solid var(--border-strong, rgba(232,236,244,0.16));">
            <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
              <label for="reader-comment-para" style="font-size:0.82rem; font-weight:600;">Paragraph # (0 = general):</label>
              <input id="reader-comment-para" class="reader-control" type="number" min="0" value="0" style="width:84px;" />
            </div>
            <textarea id="reader-comment-body" class="reader-control" rows="2" required placeholder="Add an editorial note or discussion comment..." style="width:100%; box-sizing:border-box; resize:vertical;"></textarea>
            <div style="display:flex; justify-content:flex-end;">
              <button type="submit" class="reader-btn reader-btn-primary" id="reader-comment-submit">Post Comment</button>
            </div>
          </form>
          <div id="reader-comments-list" class="reader-comment-list">
            <span style="color:var(--text-secondary, #a4aec0);">Loading comments...</span>
          </div>
        </div>
      `,
      onMount: (modalEl) => {
        const listEl = modalEl.querySelector("#reader-comments-list");
        const formEl = modalEl.querySelector("#reader-comment-form");
        const paraInput = modalEl.querySelector("#reader-comment-para");
        const bodyInput = modalEl.querySelector("#reader-comment-body");
        const submitBtn = modalEl.querySelector("#reader-comment-submit");

        const refreshComments = async () => {
          if (!listEl) return;
          try {
            const res = await apiGet(`/api/books/${slugEnc}/chapters/${chIdx}/comments`);
            const comments = Array.isArray(res?.comments) ? res.comments : [];
            if (comments.length === 0) {
              listEl.innerHTML = `<div style="color:var(--text-secondary, #a4aec0); font-size:0.84rem;">No comments on Chapter ${chIdx} yet.</div>`;
              return;
            }
            listEl.innerHTML = comments
              .map((c) => {
                const pIdx = Number(c?.paragraph_index || 0);
                const resolved = Boolean(c?.resolved);
                return `
                  <div class="reader-comment-item${resolved ? " resolved" : ""}">
                    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                      <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                        <span class="reader-badge reader-badge-info">${pIdx > 0 ? `Para ${pIdx}` : "General"}</span>
                        <strong>${escapeHtml(c.author || "studio")}</strong>
                        <span style="font-size:0.76rem; color:var(--text-secondary, #a4aec0);">${escapeHtml(c.created_at || "")}</span>
                        ${resolved ? `<span class="reader-badge reader-badge-pass">Resolved</span>` : ""}
                      </div>
                      <div style="display:flex; gap:6px;">
                        <button type="button" class="reader-btn" data-comment-resolve="${escapeHtml(String(c.id))}" data-comment-next="${resolved ? "0" : "1"}">${resolved ? "Reopen" : "Resolve"}</button>
                        <button type="button" class="reader-btn" data-comment-del="${escapeHtml(String(c.id))}" style="color:var(--accent-err, var(--status-fail));">Delete</button>
                      </div>
                    </div>
                    <div style="white-space:pre-wrap; overflow-wrap:anywhere;">${escapeHtml(c.body || "")}</div>
                  </div>
                `;
              })
              .join("");

            listEl.querySelectorAll("[data-comment-resolve]").forEach((btn) => {
              btn.addEventListener("click", async () => {
                const cid = btn.getAttribute("data-comment-resolve");
                const nextResolved = btn.getAttribute("data-comment-next") === "1";
                if (!cid) return;
                btn.disabled = true;
                try {
                  await apiPut(`/api/books/${slugEnc}/chapters/${chIdx}/comments/${encodeURIComponent(cid)}`, {
                    resolved: nextResolved,
                  });
                  await refreshComments();
                } catch (err) {
                  notify?.(`Failed to update comment: ${err?.message || err}`, "error");
                  btn.disabled = false;
                }
              });
            });

            listEl.querySelectorAll("[data-comment-del]").forEach((btn) => {
              btn.addEventListener("click", async () => {
                const cid = btn.getAttribute("data-comment-del");
                if (!cid) return;
                btn.disabled = true;
                try {
                  await apiDelete(`/api/books/${slugEnc}/chapters/${chIdx}/comments/${encodeURIComponent(cid)}`);
                  await refreshComments();
                  notify?.("Comment deleted.", "success");
                } catch (err) {
                  notify?.(`Failed to delete comment: ${err?.message || err}`, "error");
                  btn.disabled = false;
                }
              });
            });
          } catch (err) {
            listEl.innerHTML = `<span style="color:var(--accent-err, var(--status-fail));">Failed to load comments: ${escapeHtml(err?.message || err)}</span>`;
          }
        };

        formEl?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const bodyText = String(bodyInput?.value || "").trim();
          if (!bodyText) {
            notify?.("Comment text is required.", "warning");
            return;
          }
          const paraIdx = Math.max(0, Number(paraInput?.value) || 0);
          if (submitBtn) submitBtn.disabled = true;
          try {
            await apiPost(`/api/books/${slugEnc}/chapters/${chIdx}/comments`, {
              paragraph_index: paraIdx,
              body: bodyText,
            });
            if (bodyInput) bodyInput.value = "";
            await refreshComments();
            notify?.("Comment posted.", "success");
          } catch (err) {
            notify?.(`Failed to post comment: ${err?.message || err}`, "error");
          } finally {
            if (submitBtn) submitBtn.disabled = false;
          }
        });

        refreshComments();
      },
    });
  }

  function start() {
    connectCollabSse();
    presenceTimer = setInterval(() => sendPresenceHeartbeat(false), 20000);
  }

  function dispose() {
    disconnectCrdtWs();
    if (presenceTimer) {
      clearInterval(presenceTimer);
      presenceTimer = null;
    }
    if (collabSource) {
      try {
        collabSource.close();
      } catch {
        // Ignore cleanup errors
      }
      collabSource = null;
    }
    sendPresenceHeartbeat(true);
  }

  return {
    renderCollabPillHtml,
    updateCollabPillDom,
    renderUpdateBannerHtml,
    updateRemoteBannerDom,
    renderCrdtBarHtml,
    updateCrdtBarDom,
    disconnectCrdtWs,
    sendCrdtCursorNow,
    scheduleCrdtCursor,
    connectCrdtWs,
    sendPresenceHeartbeat,
    connectCollabSse,
    sendCrdtOpsForText,
    saveViaCrdtWs,
    isCrdtWritable,
    openConflictModal,
    openRevisionHistoryModal,
    openCommentsModal,
    start,
    dispose,
  };
}
