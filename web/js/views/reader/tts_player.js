import { escapeHtml } from "../../api.js";
import { extractSpeakableParagraphs } from "./format.js";

export function createTtsController({
  container,
  state,
  getNeighbors,
  loadChapterDetail,
  showToast,
}) {
  let autoAssignedVoiceUri = "";
  let lastTargetLang = "";

  function getRawTargetLang() {
    const chLang = state.currentChapter?.target_lang;
    const detLang =
      state.bookDetail?.target_lang ||
      state.bookDetail?.meta?.target_lang ||
      state.bookDetail?.translated_meta?.target_lang;
    const bookObj = Array.isArray(state.books)
      ? state.books.find((b) => b.slug === state.slug)
      : null;
    const listLang = bookObj?.target_lang || bookObj?.meta?.target_lang;
    return String(chLang || detLang || listLang || "en")
      .trim()
      .toLowerCase()
      .replace(/_/g, "-");
  }

  function getTargetLangPrefix() {
    const raw = getRawTargetLang();
    return raw.split("-")[0] || "en";
  }

  function voiceMatchesLang(voice, langCode) {
    const vLang = String(voice?.lang || "")
      .trim()
      .toLowerCase()
      .replace(/_/g, "-");
    const target = String(langCode || "")
      .trim()
      .toLowerCase()
      .replace(/_/g, "-");
    if (!vLang || !target) return false;
    return vLang === target || vLang.startsWith(`${target}-`);
  }

  function voiceRank(voice, rawTarget, targetPrefix) {
    const vLang = String(voice?.lang || "")
      .trim()
      .toLowerCase()
      .replace(/_/g, "-");
    if (rawTarget && vLang === rawTarget) return 0;
    if (voiceMatchesLang(voice, targetPrefix)) return 1;
    if (targetPrefix !== "en" && voiceMatchesLang(voice, "en")) return 2;
    return 3;
  }

  function loadTtsVoices() {
    if (!state.ttsSupported) return;
    const rawTarget = getRawTargetLang();
    const targetPrefix = getTargetLangPrefix();
    lastTargetLang = rawTarget;
    try {
      const voices = window.speechSynthesis.getVoices() || [];
      const sorted = [...voices].sort((a, b) => {
        const ra = voiceRank(a, rawTarget, targetPrefix);
        const rb = voiceRank(b, rawTarget, targetPrefix);
        if (ra !== rb) return ra - rb;
        return String(a.name || "").localeCompare(String(b.name || ""));
      });
      state.ttsVoices = sorted;
      const currentExists = Boolean(
        state.ttsVoiceUri && sorted.some((v) => (v.voiceURI || v.name) === state.ttsVoiceUri)
      );
      const shouldAutoSelect =
        !state.ttsVoiceUri || !currentExists || state.ttsVoiceUri === autoAssignedVoiceUri;
      if (shouldAutoSelect && sorted.length > 0) {
        const matched =
          sorted.find((v) => voiceMatchesLang(v, rawTarget)) ||
          sorted.find((v) => voiceMatchesLang(v, targetPrefix)) ||
          sorted.find((v) => voiceMatchesLang(v, "en")) ||
          sorted[0];
        state.ttsVoiceUri = matched.voiceURI || matched.name || "";
        autoAssignedVoiceUri = state.ttsVoiceUri;
      }
    } catch {
      state.ttsVoices = [];
    }
  }

  function ensureVoicesForTargetLang() {
    if (!state.ttsSupported) return;
    if (getRawTargetLang() !== lastTargetLang || state.ttsVoices.length === 0) {
      loadTtsVoices();
    }
  }

  function renderVoiceOptionsHtml() {
    ensureVoicesForTargetLang();
    if (!state.ttsVoices.length) {
      return `<option value="">Default System Voice</option>`;
    }
    return state.ttsVoices
      .map((v) => {
        const uri = v.voiceURI || v.name;
        const selected = uri === state.ttsVoiceUri ? "selected" : "";
        return `<option value="${escapeHtml(uri)}" ${selected}>${escapeHtml(`${v.name} (${v.lang})`)}</option>`;
      })
      .join("");
  }

  function onVoicesChanged() {
    loadTtsVoices();
    if (!state.disposed && state.ttsOpen) {
      const sel = container.querySelector("#reader-tts-voice");
      if (sel) {
        sel.innerHTML = renderVoiceOptionsHtml();
      }
    }
  }

  if (state.ttsSupported) {
    loadTtsVoices();
    window.speechSynthesis.addEventListener?.("voiceschanged", onVoicesChanged);
  }

  function syncTtsDomHighlight() {
    container.querySelectorAll("[data-tts-para]").forEach((el) => {
      const idx = Number(el.getAttribute("data-tts-para"));
      const active = state.ttsStatus !== "idle" && idx === state.ttsParaIndex;
      el.classList.toggle("reader-tts-active", active);
      if (active) {
        el.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    });
    const playBtn = container.querySelector("#reader-tts-play");
    if (playBtn) {
      playBtn.textContent =
        state.ttsStatus === "playing" ? "⏸ Pause" : state.ttsStatus === "paused" ? "▶ Resume" : "▶ Play";
    }
    const stopBtn = container.querySelector("#reader-tts-stop");
    if (stopBtn) {
      stopBtn.disabled = state.ttsStatus === "idle";
    }
    const statusEl = container.querySelector("#reader-tts-status");
    if (statusEl) {
      const total = extractSpeakableParagraphs(state.currentChapter).length;
      statusEl.textContent =
        state.ttsStatus === "idle"
          ? `Ready (${total} blocks)`
          : `${state.ttsStatus === "paused" ? "Paused" : "Speaking"} ${Math.min(state.ttsParaIndex + 1, total)} / ${total}`;
    }
  }

  function stopTts(resetIndex = true) {
    state.ttsGen += 1;
    if (state.ttsSupported) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // Ignore browser cancel errors
      }
    }
    state.ttsStatus = "idle";
    if (resetIndex) state.ttsParaIndex = 0;
    syncTtsDomHighlight();
  }

  function speakParagraph(idx) {
    if (!state.ttsSupported || state.disposed || !state.currentChapter) return;
    const paras = extractSpeakableParagraphs(state.currentChapter);
    if (paras.length === 0) {
      stopTts(true);
      return;
    }

    if (idx >= paras.length) {
      if (state.ttsAutoChapter) {
        const { next } = getNeighbors();
        if (next) {
          state.ttsGen += 1;
          try {
            window.speechSynthesis.cancel();
          } catch {
            /* ignore */
          }
          state.ttsParaIndex = 0;
          state.ttsStatus = "playing";
          loadChapterDetail(next.index, true, { keepTts: true }).then(() => {
            if (!state.disposed && state.ttsStatus === "playing") {
              speakParagraph(0);
            }
          });
          return;
        }
      }
      stopTts(true);
      return;
    }

    const text = paras[idx];
    if (!text) {
      speakParagraph(idx + 1);
      return;
    }

    state.ttsGen += 1;
    const myGen = state.ttsGen;
    try {
      window.speechSynthesis.cancel();
    } catch {
      /* ignore */
    }

    state.ttsParaIndex = idx;
    state.ttsStatus = "playing";
    syncTtsDomHighlight();

    ensureVoicesForTargetLang();
    const utt = new window.SpeechSynthesisUtterance(text);
    utt.rate = Math.max(0.8, Math.min(2.0, Number(state.ttsRate) || 1.0));
    let selectedVoice = null;
    if (state.ttsVoiceUri && state.ttsVoices.length > 0) {
      selectedVoice = state.ttsVoices.find((v) => (v.voiceURI || v.name) === state.ttsVoiceUri) || null;
      if (selectedVoice) utt.voice = selectedVoice;
    }
    utt.lang = selectedVoice?.lang || getRawTargetLang() || "en";

    utt.onend = () => {
      if (state.disposed || myGen !== state.ttsGen || state.ttsStatus !== "playing") return;
      speakParagraph(idx + 1);
    };
    utt.onerror = (ev) => {
      if (state.disposed || myGen !== state.ttsGen) return;
      if (ev?.error === "canceled" || ev?.error === "interrupted") return;
      state.ttsStatus = "idle";
      syncTtsDomHighlight();
      showToast?.(`TTS error: ${ev?.error || "playback failed"}`, "warning");
    };

    try {
      window.speechSynthesis.speak(utt);
    } catch (err) {
      state.ttsStatus = "idle";
      syncTtsDomHighlight();
      showToast?.(`TTS failed: ${err?.message || err}`, "warning");
    }
  }

  function toggleTtsPlayPause() {
    if (!state.ttsSupported) return;
    if (state.ttsStatus === "playing") {
      try {
        window.speechSynthesis.pause();
        state.ttsStatus = "paused";
      } catch {
        stopTts(false);
      }
      syncTtsDomHighlight();
      return;
    }
    if (state.ttsStatus === "paused") {
      try {
        window.speechSynthesis.resume();
        state.ttsStatus = "playing";
      } catch {
        speakParagraph(state.ttsParaIndex || 0);
      }
      syncTtsDomHighlight();
      return;
    }
    speakParagraph(state.ttsParaIndex || 0);
  }

  function renderTtsBar() {
    if (!state.ttsOpen) return "";
    if (!state.ttsSupported) {
      return `
        <div class="reader-tts-bar" role="region" aria-label="Audiobook Read-Aloud">
          <strong>Audiobook Read-Aloud:</strong>
          <span style="color:var(--text-secondary, #a4aec0);">Web Speech API (<code>window.speechSynthesis</code>) is not supported in this browser.</span>
        </div>
      `;
    }
    const totalBlocks = state.currentChapter ? extractSpeakableParagraphs(state.currentChapter).length : 0;
    const playLabel =
      state.ttsStatus === "playing" ? "⏸ Pause" : state.ttsStatus === "paused" ? "▶ Resume" : "▶ Play";
    const statusText =
      state.ttsStatus === "idle"
        ? `Ready (${totalBlocks} blocks)`
        : `${state.ttsStatus === "paused" ? "Paused" : "Speaking"} ${Math.min(state.ttsParaIndex + 1, totalBlocks)} / ${totalBlocks}`;

    return `
      <div class="reader-tts-bar" role="region" aria-label="Audiobook Read-Aloud">
        <button type="button" id="reader-tts-play" class="reader-btn reader-btn-primary" ${!state.currentChapter ? "disabled" : ""}>${playLabel}</button>
        <button type="button" id="reader-tts-stop" class="reader-btn" ${state.ttsStatus === "idle" ? "disabled" : ""}>■ Stop</button>
        <label style="display:inline-flex; align-items:center; gap:6px;">
          <span>Voice</span>
          <select id="reader-tts-voice" class="reader-control" style="max-width:220px;">
            ${renderVoiceOptionsHtml()}
          </select>
        </label>
        <label class="reader-font-wrap" title="Speech Speed">
          <span>Speed</span>
          <input id="reader-tts-rate" type="range" min="0.8" max="2.0" step="0.1" value="${state.ttsRate}" />
          <span id="reader-tts-rate-val">${Number(state.ttsRate).toFixed(1)}x</span>
        </label>
        <label style="display:inline-flex; align-items:center; gap:5px; cursor:pointer;">
          <input id="reader-tts-auto" type="checkbox" ${state.ttsAutoChapter ? "checked" : ""} />
          <span>Auto-next chapter</span>
        </label>
        <span id="reader-tts-status" style="margin-left:auto; color:var(--text-secondary, #a4aec0);">${escapeHtml(statusText)}</span>
      </div>
    `;
  }

  function dispose() {
    state.ttsGen += 1;
    if (state.ttsSupported) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // Ignore cleanup errors
      }
      window.speechSynthesis.removeEventListener?.("voiceschanged", onVoicesChanged);
    }
  }

  return {
    loadTtsVoices,
    onVoicesChanged,
    renderVoiceOptionsHtml,
    syncTtsDomHighlight,
    stopTts,
    speakParagraph,
    toggleTtsPlayPause,
    renderTtsBar,
    dispose,
  };
}
