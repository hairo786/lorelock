/**
 * Shared Neural Audiobook Export Modal for Reader & Bookshelf views (LoreLock v5.0).
 */

import {
  apiGet,
  apiPost,
  apiPut,
  closeModal,
  escapeHtml,
  formatNumber,
  showModal,
  showToast,
} from "./api.js";

const FALLBACK_BACKENDS = [
  "edge",
  "openai",
  "gemini",
  "sapi",
  "silent",
  "piper",
  "kokoro",
  "qwen3_tts",
  "chatterbox",
  "elevenlabs",
  "openai_compat",
];

const QWEN3_TTS_DEFAULT_SPEC = {
  id: "qwen3_tts",
  label: "Qwen3-TTS Local Voice Design",
  offline: true,
  free: true,
  available: true,
  default_voice: "narrator_calm",
  voices: [
    "narrator_calm",
    "narrator_dramatic",
    "male_heroic",
    "female_warm",
    "elder_sage",
    "youth_spirited",
  ],
  note: "Local Qwen3-TTS Voice Design server (set QWEN3_TTS_BASE_URL or install qwen-tts for custom voice cloning/design).",
};

const CHATTERBOX_DEFAULT_SPEC = {
  id: "chatterbox",
  label: "Chatterbox Local Zero-Shot Voice Cloning",
  offline: true,
  free: true,
  available: true,
  default_voice: "narrator_default",
  voices: [
    "narrator_default",
    "warm_storyteller",
    "deep_male",
    "clear_female",
    "elder_calm",
  ],
  note: "Local zero-shot voice cloning via Chatterbox (install chatterbox-tts or set CHATTERBOX_BASE_URL; supports expressive narration & reference-clip cloning).",
};

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function parseFirstChapterNum(chaptersExpr) {
  const m = String(chaptersExpr || "").match(/\d+/);
  const n = m ? Number(m[0]) : 1;
  return Number.isFinite(n) && n >= 1 ? n : 1;
}

export async function openAudiobookModal(slug, title = "") {
  if (!slug) return;
  const slugEnc = encodeURIComponent(slug);

  let backendsInfo = { ffmpeg_available: false, backends: {} };
  let statusInfo = {};
  try {
    const [bRes, sRes] = await Promise.allSettled([
      apiGet("/api/audiobook/backends"),
      apiGet(`/api/books/${slugEnc}/audiobook`),
    ]);
    if (bRes.status === "fulfilled" && bRes.value) backendsInfo = bRes.value;
    if (sRes.status === "fulfilled" && sRes.value) statusInfo = sRes.value;
  } catch {
    // fallback defaults
  }

  const rawBackendsMap = backendsInfo?.backends || {};
  const backendsMap = {
    ...rawBackendsMap,
    ...(rawBackendsMap.qwen3_tts ? {} : { qwen3_tts: QWEN3_TTS_DEFAULT_SPEC }),
    ...(rawBackendsMap.chatterbox ? {} : { chatterbox: CHATTERBOX_DEFAULT_SPEC }),
  };
  const backendKeys = Object.keys(rawBackendsMap).length
    ? [
        ...Object.keys(rawBackendsMap),
        ...(rawBackendsMap.qwen3_tts ? [] : ["qwen3_tts"]),
        ...(rawBackendsMap.chatterbox ? [] : ["chatterbox"]),
      ]
    : FALLBACK_BACKENDS;

  let selectedBackend = backendKeys.find((k) => backendsMap[k]?.available && k !== "silent") || backendKeys[0] || "edge";
  const ffmpegOk = Boolean(backendsInfo?.ffmpeg_available ?? statusInfo?.ffmpeg_available);

  let voiceCast = null;
  let castLoaded = false;

  const getBackendVoices = (bk) => {
    const spec = backendsMap[bk] || {};
    return Array.isArray(spec.voices) && spec.voices.length
      ? spec.voices
      : [spec.default_voice || "default"];
  };

  const renderVoiceOptions = (bk) => {
    const voices = getBackendVoices(bk);
    return voices
      .map((v) => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`)
      .join("");
  };

  const renderBackendBadges = (bk) => {
    const spec = backendsMap[bk] || {};
    const parts = [];
    if (spec.offline) {
      parts.push(`<span class="badge badge-pass">Offline</span>`);
    } else {
      parts.push(`<span class="badge badge-muted">Cloud</span>`);
    }
    if (spec.free) {
      parts.push(`<span class="badge badge-info">Free</span>`);
    } else if (spec.requires_api_key) {
      parts.push(`<span class="badge badge-gold">API Key</span>`);
    }
    if (spec.available === false) {
      parts.push(`<span class="badge badge-warn">Unavailable</span>`);
    }
    return parts.join(" ");
  };

  const renderBackendHintText = (bk) => {
    const spec = backendsMap[bk] || {};
    if (spec.note) return spec.note;
    if (spec.offline && spec.available === false) {
      return "Offline backend not yet configured on this machine.";
    }
    if (spec.requires_api_key && spec.api_key_set === false && spec.env_key) {
      return `Requires ${spec.env_key} in Settings (API Key Vault or .env).`;
    }
    if (spec.offline) {
      return "Runs locally offline with no external TTS API calls.";
    }
    return "";
  };

  const existingHtml = (statusInfo?.has_m4b || statusInfo?.has_mp3_zip)
    ? `
      <div style="padding:10px 12px; border-radius:var(--radius-sm); background:var(--bg-elevated); border:1px solid var(--border-subtle); display:flex; flex-direction:column; gap:8px;">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
          <strong style="font-size:12px;">Ready Audiobook Downloads</strong>
          <span class="badge badge-pass">${formatNumber(statusInfo.cached_chapters || 0)} / ${formatNumber(statusInfo.total_chapters || 0)} ch cached</span>
        </div>
        <div class="btn-group">
          ${
            statusInfo.has_m4b
              ? `<a href="/api/books/${slugEnc}/download/m4b" download="${escapeHtml(slug)}.m4b" class="btn btn-primary btn-sm">Download .M4B (${escapeHtml(formatBytes(statusInfo.m4b_size_bytes))})</a>`
              : ""
          }
          ${
            statusInfo.has_mp3_zip
              ? `<a href="/api/books/${slugEnc}/download/mp3_zip" download="${escapeHtml(slug)}_mp3.zip" class="btn btn-secondary btn-sm">Download MP3 ZIP (${escapeHtml(formatBytes(statusInfo.mp3_zip_size_bytes))})</a>`
              : ""
          }
        </div>
      </div>
    `
    : "";

  showModal({
    title: `Neural Audiobook Export — ${title || slug}`,
    size: "lg",
    bodyHtml: `
      <div style="display:flex; flex-direction:column; gap:14px;">
        ${existingHtml}
        <form id="ll-ab-form" class="form-grid">
          <div class="form-group">
            <label class="form-label" for="ll-ab-backend">TTS Backend</label>
            <select id="ll-ab-backend" class="select">
              ${backendKeys
                .map((k) => {
                  const spec = backendsMap[k] || {};
                  const offlineTag = spec.offline ? " [Offline]" : "";
                  const avail = spec.available === false ? " (unavailable)" : "";
                  const label = spec.label || k;
                  return `<option value="${escapeHtml(k)}" ${k === selectedBackend ? "selected" : ""}>${escapeHtml(label + offlineTag + avail)}</option>`;
                })
                .join("")}
            </select>
            <div style="display:flex; align-items:center; flex-wrap:wrap; gap:6px; margin-top:2px;">
              <span id="ll-ab-backend-badges" style="display:inline-flex; gap:4px; flex-wrap:wrap;">${renderBackendBadges(selectedBackend)}</span>
              <span id="ll-ab-backend-note" class="form-hint">${escapeHtml(renderBackendHintText(selectedBackend))}</span>
            </div>
          </div>

          <div class="form-group">
            <label class="form-label" for="ll-ab-voice">Voice</label>
            <select id="ll-ab-voice" class="select">
              ${renderVoiceOptions(selectedBackend)}
            </select>
            <datalist id="ll-ab-voice-datalist">
              ${renderVoiceOptions(selectedBackend)}
            </datalist>
          </div>

          <div class="form-group">
            <label class="form-label" for="ll-ab-format">Output Format</label>
            <select id="ll-ab-format" class="select">
              <option value="both" ${ffmpegOk ? "selected" : ""}>Both M4B + MP3 ZIP</option>
              <option value="m4b" ${!ffmpegOk ? "disabled" : ""}>Chaptered M4B Audiobook (.m4b)</option>
              <option value="mp3_zip" ${!ffmpegOk ? "selected" : ""}>Chapter MP3 Archive (.zip)</option>
            </select>
            <span class="form-hint">${ffmpegOk ? "FFmpeg detected: chapter markers & cover embedding enabled." : "FFmpeg not found: use MP3 ZIP or install FFmpeg for M4B."}</span>
          </div>

          <div class="form-group">
            <label class="form-label" for="ll-ab-chapters">Chapters</label>
            <input id="ll-ab-chapters" class="input font-mono" value="all" placeholder="all or 1-10" />
            <span class="form-hint">Use <code>all</code> or a range like <code>1-5,10</code>.</span>
          </div>

          <div class="form-group">
            <label class="form-label" for="ll-ab-rate">Speech Rate</label>
            <select id="ll-ab-rate" class="select">
              <option value="-15%">0.85x (-15%)</option>
              <option value="-5%">0.95x (-5%)</option>
              <option value="+0%" selected>1.0x (+0%)</option>
              <option value="+10%">1.1x (+10%)</option>
              <option value="+20%">1.2x (+20%)</option>
            </select>
          </div>

          <div class="form-group">
            <label class="form-label" for="ll-ab-workers">Parallel Chapters</label>
            <select id="ll-ab-workers" class="select">
              <option value="1" selected>1 (Sequential / Lowest RAM)</option>
              <option value="2">2 (Balanced)</option>
              <option value="3">3 (Fast)</option>
              <option value="4">4 (Max Parallel)</option>
            </select>
            <span class="form-hint">Concurrent chapter synthesis workers (1–4).</span>
          </div>

          <div class="form-group full" style="justify-content:flex-end;">
            <label class="checkbox-row" style="padding:4px 0;">
              <input type="checkbox" id="ll-ab-force" />
              <span>Force re-synthesize cached chapters</span>
            </label>
          </div>

          <!-- Multi-Voice Character Casting -->
          <div class="form-group full" style="padding:12px; border-radius:var(--radius-sm); background:var(--bg-elevated); border:1px solid var(--border-subtle); gap:10px;">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
              <label class="checkbox-row" style="font-weight:600;">
                <input type="checkbox" id="ll-ab-multivoice" />
                <span>Multi-Voice Character Casting (Dialogue Attribution)</span>
              </label>
              <span class="form-hint">Assigns distinct voices per Story Bible speaker &amp; system lines.</span>
            </div>

            <div id="ll-ab-cast-panel" style="display:none; flex-direction:column; gap:10px; border-top:1px solid var(--border-subtle); padding-top:10px;">
              <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px;">
                <div class="btn-group">
                  <button type="button" class="btn btn-secondary btn-sm" id="ll-ab-autocast-btn">Auto-Cast from Story Bible</button>
                  <button type="button" class="btn btn-primary btn-sm" id="ll-ab-savecast-btn">Save Cast</button>
                </div>
                <div style="display:flex; align-items:center; gap:6px;">
                  <label class="form-hint" for="ll-ab-preview-ch">Ch:</label>
                  <input id="ll-ab-preview-ch" class="input font-mono" type="number" min="1" value="1" style="width:68px; padding:4px 8px;" />
                  <button type="button" class="btn btn-secondary btn-sm" id="ll-ab-preview-script-btn">Preview Script</button>
                </div>
              </div>
              <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; padding:6px 8px; border-radius:var(--radius-sm); background:var(--bg-surface); border:1px solid var(--border-subtle);">
                <label class="checkbox-row" style="font-size:12px;">
                  <input type="checkbox" id="ll-ab-llm-tagger" />
                  <span>LLM Dialogue Tagger (99% Speaker Accuracy)</span>
                </label>
                <div id="ll-ab-tagger-opts" style="display:none; align-items:center; gap:6px;">
                  <label class="form-hint" for="ll-ab-tagger-provider">Tagger LLM:</label>
                  <select id="ll-ab-tagger-provider" class="select" style="padding:3px 8px; font-size:12px; width:auto;">
                    <option value="anthropic" selected>Anthropic (Claude Haiku 5.5)</option>
                    <option value="gemini">Gemini (3.8 Flash)</option>
                    <option value="deepseek">DeepSeek (Flash)</option>
                    <option value="openai">OpenAI (GPT-5 Mini)</option>
                    <option value="local">Local OpenAI-Compatible</option>
                  </select>
                </div>
              </div>
              <div id="ll-ab-cast-editor" style="display:flex; flex-direction:column; gap:8px;">
                <span class="form-hint">Loading voice cast...</span>
              </div>
              <div id="ll-ab-script-preview" style="display:none;"></div>
            </div>
          </div>

          <!-- Ambient & Chapter Chime -->
          <div class="form-group full" style="padding:12px; border-radius:var(--radius-sm); background:var(--bg-elevated); border:1px solid var(--border-subtle); gap:10px;">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
              <strong style="font-size:12px; color:var(--text-secondary);">Ambient &amp; Chapter Chime</strong>
              <label class="checkbox-row">
                <input type="checkbox" id="ll-ab-chime" />
                <span>Prepend Chapter Intro Chime</span>
              </label>
            </div>
            <div class="form-grid" style="gap:10px;">
              <div class="form-group">
                <label class="form-label" for="ll-ab-ambient">Ambient Background Audio (optional)</label>
                <input id="ll-ab-ambient" class="input font-mono" type="text" placeholder="Path to ambient .mp3 / .wav (optional)" />
              </div>
              <div class="form-group">
                <label class="form-label" for="ll-ab-ambient-vol">Ambient Volume (0.0 – 1.0)</label>
                <input id="ll-ab-ambient-vol" class="input font-mono" type="number" min="0" max="1" step="0.02" value="0.12" />
              </div>
            </div>
          </div>

          <div class="form-group full" style="display:flex; flex-direction:row; justify-content:flex-end; gap:8px; margin-top:4px;">
            <button type="button" class="btn btn-secondary" data-modal-close="1">Cancel</button>
            <button type="submit" class="btn btn-primary" id="ll-ab-submit">Generate Audiobook</button>
          </div>
        </form>
      </div>
    `,
    onMount: (modalEl) => {
      const bkSel = modalEl.querySelector("#ll-ab-backend");
      const vSel = modalEl.querySelector("#ll-ab-voice");
      const vDatalist = modalEl.querySelector("#ll-ab-voice-datalist");
      const badgesEl = modalEl.querySelector("#ll-ab-backend-badges");
      const noteEl = modalEl.querySelector("#ll-ab-backend-note");
      const fmtSel = modalEl.querySelector("#ll-ab-format");
      const chEl = modalEl.querySelector("#ll-ab-chapters");
      const rateSel = modalEl.querySelector("#ll-ab-rate");
      const workersSel = modalEl.querySelector("#ll-ab-workers");
      const forceEl = modalEl.querySelector("#ll-ab-force");
      const multiVoiceEl = modalEl.querySelector("#ll-ab-multivoice");
      const castPanel = modalEl.querySelector("#ll-ab-cast-panel");
      const llmTaggerEl = modalEl.querySelector("#ll-ab-llm-tagger");
      const taggerOptsEl = modalEl.querySelector("#ll-ab-tagger-opts");
      const taggerProviderEl = modalEl.querySelector("#ll-ab-tagger-provider");
      const castEditorEl = modalEl.querySelector("#ll-ab-cast-editor");
      const autoCastBtn = modalEl.querySelector("#ll-ab-autocast-btn");
      const saveCastBtn = modalEl.querySelector("#ll-ab-savecast-btn");
      const previewChEl = modalEl.querySelector("#ll-ab-preview-ch");
      const previewScriptBtn = modalEl.querySelector("#ll-ab-preview-script-btn");
      const scriptPreviewEl = modalEl.querySelector("#ll-ab-script-preview");
      const chimeEl = modalEl.querySelector("#ll-ab-chime");
      const ambientEl = modalEl.querySelector("#ll-ab-ambient");
      const ambientVolEl = modalEl.querySelector("#ll-ab-ambient-vol");
      const submitBtn = modalEl.querySelector("#ll-ab-submit");

      const ensureCastShape = (raw) => {
        const base = raw && typeof raw === "object" ? raw : {};
        return {
          backend: base.backend || bkSel?.value || "edge",
          target_lang: base.target_lang || "en",
          narrator: {
            voice: base.narrator?.voice || vSel?.value || getBackendVoices(selectedBackend)[0] || "default",
            rate: base.narrator?.rate || "+0%",
            pitch: base.narrator?.pitch || "+0Hz",
          },
          system: {
            voice: base.system?.voice || vSel?.value || getBackendVoices(selectedBackend)[0] || "default",
            rate: base.system?.rate || "+5%",
            pitch: base.system?.pitch || "-2Hz",
          },
          characters: base.characters && typeof base.characters === "object" ? { ...base.characters } : {},
        };
      };

      const readCastFromDom = () => {
        if (!voiceCast) return null;
        const next = ensureCastShape(voiceCast);
        const navInput = castEditorEl?.querySelector("#ll-ab-cast-narrator");
        const sysInput = castEditorEl?.querySelector("#ll-ab-cast-system");
        if (navInput) next.narrator.voice = String(navInput.value || "").trim() || next.narrator.voice;
        if (sysInput) next.system.voice = String(sysInput.value || "").trim() || next.system.voice;
        next.backend = bkSel?.value || next.backend;

        const updatedChars = {};
        castEditorEl?.querySelectorAll("[data-cast-speaker]").forEach((rowEl) => {
          const speaker = rowEl.getAttribute("data-cast-speaker") || "";
          const voiceInput = rowEl.querySelector("[data-cast-voice]");
          if (!speaker) return;
          const prev = next.characters[speaker] || {};
          updatedChars[speaker] = {
            ...prev,
            voice: String(voiceInput?.value || prev.voice || "").trim(),
          };
        });
        next.characters = updatedChars;
        voiceCast = next;
        return next;
      };

      const renderCastEditor = () => {
        if (!castEditorEl) return;
        const cast = ensureCastShape(voiceCast);
        voiceCast = cast;
        const charEntries = Object.entries(cast.characters || {});

        castEditorEl.innerHTML = `
          <div class="form-grid" style="gap:10px;">
            <div class="form-group">
              <label class="form-label" for="ll-ab-cast-narrator">Narrator Voice</label>
              <input id="ll-ab-cast-narrator" class="input" list="ll-ab-voice-datalist" value="${escapeHtml(cast.narrator?.voice || "")}" placeholder="Narrator voice ID" />
            </div>
            <div class="form-group">
              <label class="form-label" for="ll-ab-cast-system">System / LitRPG Box Voice</label>
              <input id="ll-ab-cast-system" class="input" list="ll-ab-voice-datalist" value="${escapeHtml(cast.system?.voice || "")}" placeholder="System voice ID" />
            </div>
          </div>

          <div style="display:flex; justify-content:space-between; align-items:center; margin-top:2px;">
            <span class="form-label">Character Voices (${charEntries.length})</span>
            <div style="display:flex; gap:6px; align-items:center;">
              <input id="ll-ab-cast-add-name" class="input" type="text" placeholder="Add speaker..." style="width:150px; padding:4px 8px; font-size:12px;" />
              <button type="button" class="btn btn-secondary btn-sm" id="ll-ab-cast-add-btn">+ Add</button>
            </div>
          </div>

          <div style="display:flex; flex-direction:column; gap:6px; max-height:200px; overflow-y:auto; padding-right:2px;">
            ${
              charEntries.length === 0
                ? `<div class="form-hint">No character cast entries yet. Click "Auto-Cast from Story Bible" or add a speaker above.</div>`
                : charEntries
                    .map(([speaker, info]) => {
                      const voiceVal = typeof info === "string" ? info : info?.voice || "";
                      const genderVal = typeof info === "object" && info?.gender ? info.gender : "";
                      return `
                        <div data-cast-speaker="${escapeHtml(speaker)}" style="display:grid; grid-template-columns:minmax(120px, 1fr) minmax(160px, 1.4fr) auto; gap:8px; align-items:center; padding:6px 8px; border-radius:var(--radius-sm); background:var(--bg-surface); border:1px solid var(--border-subtle);">
                          <div style="display:flex; align-items:center; gap:6px; min-width:0;">
                            <strong style="font-size:12px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeHtml(speaker)}">${escapeHtml(speaker)}</strong>
                            ${genderVal ? `<span class="badge badge-muted">${escapeHtml(genderVal)}</span>` : ""}
                          </div>
                          <input data-cast-voice="1" class="input" list="ll-ab-voice-datalist" value="${escapeHtml(voiceVal)}" placeholder="Voice ID" style="padding:4px 8px; font-size:12px;" />
                          <button type="button" class="btn btn-ghost btn-sm" data-cast-remove="${escapeHtml(speaker)}" title="Remove speaker">&times;</button>
                        </div>
                      `;
                    })
                    .join("")
            }
          </div>
        `;

        castEditorEl.querySelectorAll("[data-cast-remove]").forEach((btn) => {
          btn.addEventListener("click", () => {
            readCastFromDom();
            const target = btn.getAttribute("data-cast-remove");
            if (target && voiceCast?.characters) {
              delete voiceCast.characters[target];
              renderCastEditor();
            }
          });
        });

        castEditorEl.querySelector("#ll-ab-cast-add-btn")?.addEventListener("click", () => {
          readCastFromDom();
          const nameInput = castEditorEl.querySelector("#ll-ab-cast-add-name");
          const newName = String(nameInput?.value || "").trim();
          if (!newName) {
            showToast("Enter a speaker name first.", "warning");
            return;
          }
          if (!voiceCast.characters[newName]) {
            voiceCast.characters[newName] = {
              voice: vSel?.value || getBackendVoices(selectedBackend)[0] || "default",
              gender: "unknown",
              rate: "+0%",
              pitch: "+0Hz",
            };
          }
          renderCastEditor();
        });
      };

      const loadOrAutoCast = async () => {
        if (!castEditorEl) return;
        castEditorEl.innerHTML = `<span class="form-hint">Loading voice cast...</span>`;
        try {
          const res = await apiGet(`/api/books/${slugEnc}/audiobook/cast`);
          if (res?.cast && typeof res.cast === "object") {
            voiceCast = res.cast;
            castLoaded = true;
            renderCastEditor();
            return;
          }
        } catch {
          // Fall through to auto-cast
        }
        try {
          const autoRes = await apiPost(`/api/books/${slugEnc}/audiobook/cast/auto`, {
            backend: bkSel?.value || selectedBackend,
            narrator_voice: vSel?.value || undefined,
            save: false,
          });
          voiceCast = autoRes?.cast || ensureCastShape(null);
          castLoaded = true;
          renderCastEditor();
        } catch (err) {
          voiceCast = ensureCastShape(null);
          castLoaded = true;
          renderCastEditor();
          showToast(`Could not load cast: ${err?.message || err}`, "warning");
        }
      };

      bkSel?.addEventListener("change", () => {
        selectedBackend = bkSel.value;
        const optsHtml = renderVoiceOptions(selectedBackend);
        if (vSel) vSel.innerHTML = optsHtml;
        if (vDatalist) vDatalist.innerHTML = optsHtml;
        if (badgesEl) badgesEl.innerHTML = renderBackendBadges(selectedBackend);
        if (noteEl) noteEl.textContent = renderBackendHintText(selectedBackend);
      });

      chEl?.addEventListener("input", () => {
        if (previewChEl && !previewChEl.dataset.edited) {
          previewChEl.value = String(parseFirstChapterNum(chEl.value));
        }
      });

      previewChEl?.addEventListener("input", () => {
        previewChEl.dataset.edited = "1";
      });

      multiVoiceEl?.addEventListener("change", () => {
        const enabled = Boolean(multiVoiceEl.checked);
        if (castPanel) {
          castPanel.style.display = enabled ? "flex" : "none";
        }
        if (enabled && !castLoaded) {
          loadOrAutoCast();
        }
      });

      llmTaggerEl?.addEventListener("change", () => {
        if (taggerOptsEl) {
          taggerOptsEl.style.display = llmTaggerEl.checked ? "flex" : "none";
        }
      });

      autoCastBtn?.addEventListener("click", async () => {
        autoCastBtn.disabled = true;
        try {
          const res = await apiPost(`/api/books/${slugEnc}/audiobook/cast/auto`, {
            backend: bkSel?.value || selectedBackend,
            narrator_voice: vSel?.value || undefined,
            save: true,
          });
          voiceCast = res?.cast || ensureCastShape(null);
          castLoaded = true;
          renderCastEditor();
          showToast("Auto-cast generated from Story Bible.", "success");
        } catch (err) {
          showToast(`Auto-cast failed: ${err?.message || err}`, "error");
        } finally {
          autoCastBtn.disabled = false;
        }
      });

      saveCastBtn?.addEventListener("click", async () => {
        const currentCast = readCastFromDom();
        if (!currentCast) return;
        saveCastBtn.disabled = true;
        try {
          await apiPut(`/api/books/${slugEnc}/audiobook/cast`, { cast: currentCast });
          showToast("Voice cast saved.", "success");
        } catch (err) {
          showToast(`Failed to save voice cast: ${err?.message || err}`, "error");
        } finally {
          saveCastBtn.disabled = false;
        }
      });

      previewScriptBtn?.addEventListener("click", async () => {
        if (!scriptPreviewEl) return;
        const chIdx = Math.max(1, Number(previewChEl?.value) || parseFirstChapterNum(chEl?.value));
        previewScriptBtn.disabled = true;
        scriptPreviewEl.style.display = "block";
        scriptPreviewEl.innerHTML = `<span class="form-hint">Parsing chapter ${chIdx} dialogue segments...</span>`;
        try {
          const useLlmTagger = Boolean(llmTaggerEl?.checked);
          const taggerProvider = String(taggerProviderEl?.value || "anthropic");
          const res = await apiPost(`/api/books/${slugEnc}/audiobook/script-preview`, {
            chapter_index: chIdx,
            use_llm_tagger: useLlmTagger,
            tagger_provider: taggerProvider,
          });
          const segments = Array.isArray(res?.segments) ? res.segments : [];
          const llmCount = Number(res?.llm_tagged_count || 0);
          const taggerBadge =
            res?.tagger_mode === "llm"
              ? `<span class="badge badge-pass">LLM Tagged (${formatNumber(llmCount)})</span>`
              : `<span class="badge badge-muted">Heuristic</span>`;
          if (segments.length === 0) {
            scriptPreviewEl.innerHTML = `<span class="form-hint">No dialogue/narration segments detected in chapter ${chIdx}.</span>`;
          } else {
            scriptPreviewEl.innerHTML = `
              <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; font-size:12px; font-weight:600; margin-bottom:6px;">
                <span>Chapter ${chIdx} Script Preview (${formatNumber(segments.length)} segments)</span>
                ${taggerBadge}
              </div>
              <div style="max-height:200px; overflow-y:auto; display:flex; flex-direction:column; gap:5px; padding:8px; border-radius:var(--radius-sm); background:var(--bg-surface); border:1px solid var(--border-subtle);">
                ${segments
                  .slice(0, 120)
                  .map((seg) => {
                    const kind = String(seg?.kind || "narration");
                    const speaker = String(seg?.speaker || "narrator");
                    const segText = String(seg?.text || "");
                    const badgeCls =
                      kind === "dialogue"
                        ? "badge-info"
                        : kind === "system"
                        ? "badge-gold"
                        : "badge-muted";
                    return `
                      <div style="font-size:12px; line-height:1.45; display:flex; gap:6px; align-items:flex-start;">
                        <span class="badge ${badgeCls}" style="flex-shrink:0;">${escapeHtml(speaker)}</span>
                        <span style="color:var(--text-primary); overflow-wrap:anywhere;">${escapeHtml(segText)}</span>
                      </div>
                    `;
                  })
                  .join("")}
                ${
                  segments.length > 120
                    ? `<div class="form-hint">Showing first 120 of ${formatNumber(segments.length)} segments.</div>`
                    : ""
                }
              </div>
            `;
          }
        } catch (err) {
          scriptPreviewEl.innerHTML = `<span class="form-hint" style="color:var(--status-fail);">Script preview failed: ${escapeHtml(err?.message || err)}</span>`;
        } finally {
          previewScriptBtn.disabled = false;
        }
      });

      modalEl.querySelector("#ll-ab-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (submitBtn) submitBtn.disabled = true;
        try {
          const isMultiVoice = Boolean(multiVoiceEl?.checked);
          const castPayload = isMultiVoice && voiceCast ? readCastFromDom() : null;
          const ambientPath = String(ambientEl?.value || "").trim();
          const parsedVol = Number(ambientVolEl?.value);
          const ambientVolume = Number.isFinite(parsedVol) ? Math.max(0, Math.min(1, parsedVol)) : 0.12;
          const parsedWorkers = Number(workersSel?.value);
          const workers = Number.isFinite(parsedWorkers) ? Math.max(1, Math.min(4, Math.floor(parsedWorkers))) : 1;

          const res = await apiPost("/api/jobs", {
            job_type: "audiobook",
            slug,
            options: {
              backend: bkSel?.value || "edge",
              voice: vSel?.value || "",
              format: fmtSel?.value || "both",
              chapters: (chEl?.value || "all").trim() || "all",
              rate: rateSel?.value || "+0%",
              workers,
              force: Boolean(forceEl?.checked),
              multi_voice: isMultiVoice,
              voice_cast: castPayload,
              llm_dialogue_tagger: isMultiVoice && Boolean(llmTaggerEl?.checked),
              tagger_provider: String(taggerProviderEl?.value || "anthropic"),
              ambient_audio: ambientPath || null,
              ambient_volume: ambientVolume,
              intro_chime: Boolean(chimeEl?.checked),
            },
          });
          const jobId = res?.job_id || res?.id || "";
          closeModal();
          showToast(`Started audiobook export job for "${slug}".`, "success");
          window.location.hash = jobId ? `#/jobs/${encodeURIComponent(jobId)}` : "#/jobs";
        } catch (err) {
          showToast(`Audiobook export failed: ${err?.message || err}`, "error");
          if (submitBtn) submitBtn.disabled = false;
        }
      });
    },
  });
}
