import {
  apiGet,
  apiPost,
  apiPut,
  closeModal,
  escapeHtml,
  formatNumber,
  formatUsd,
  showModal,
  showToast,
} from "../../api.js";

export function createSelectionController({
  container,
  state,
  getSourceLangForCalques,
  getTargetLang,
  renderUI,
  openConflictModal,
  showToast: toastFn,
}) {
  const notify = toastFn || showToast;
  let activeSelection = null;
  let selChangeTimer = null;

  function hideSelectionPopover() {
    activeSelection = null;
    const pop = container.querySelector("#reader-sel-popover");
    if (pop) {
      pop.classList.remove("visible");
      pop.style.left = "-9999px";
      pop.style.top = "-9999px";
    }
  }

  function detectReaderSelection() {
    if (state.disposed || state.viewMode === "edit" || !state.currentChapter) return null;
    const modalRoot = document.getElementById("modal-root");
    if (modalRoot && !modalRoot.classList.contains("hidden")) return null;
    const stageEl = container.querySelector(".reader-stage");
    if (!stageEl) return null;
    const sel = window.getSelection?.();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;
    const text = sel.toString().trim();
    if (!text) return null;

    const anchorNode = sel.anchorNode;
    const anchorEl = anchorNode?.nodeType === 1 ? anchorNode : anchorNode?.parentElement;
    if (!anchorEl || !stageEl.contains(anchorEl)) return null;
    const inReaderBody = anchorEl.closest(".reader-prose") || anchorEl.closest(".reader-split-grid");
    if (!inReaderBody) return null;

    const paraEl = anchorEl.closest("[data-body-para]");
    const paragraphIndex = paraEl ? Number(paraEl.getAttribute("data-body-para")) || 0 : 0;
    const pane = paraEl?.getAttribute("data-pane") || "target";

    let rect = null;
    try {
      rect = sel.getRangeAt(0).getBoundingClientRect();
    } catch {
      return null;
    }
    if (!rect || (rect.width === 0 && rect.height === 0)) return null;

    return { text, paragraphIndex, pane, rect };
  }

  function syncSelectionPopover() {
    const info = detectReaderSelection();
    const pop = container.querySelector("#reader-sel-popover");
    if (!info || !pop) {
      hideSelectionPopover();
      return;
    }
    activeSelection = info;
    state.lastSelectedText = info.text;

    const retrBtn = pop.querySelector("#reader-pop-retranslate");
    if (retrBtn) {
      retrBtn.disabled = !(info.paragraphIndex >= 1 && String(state.currentChapter?.translation || "").trim());
    }

    pop.classList.add("visible");
    const popRect = pop.getBoundingClientRect();
    const vw = window.innerWidth || 1024;
    const vh = window.innerHeight || 768;
    const centerLeft = info.rect.left + info.rect.width / 2 - popRect.width / 2;
    const left = Math.max(8, Math.min(vw - popRect.width - 8, centerLeft));
    let top = info.rect.top - popRect.height - 8;
    if (top < 8) {
      top = Math.min(vh - popRect.height - 8, info.rect.bottom + 8);
    }
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function openLockBibleModal(selectedText, pane = "target") {
    if (!state.slug) return;
    const slugEnc = encodeURIComponent(state.slug);
    const trimmed = String(selectedText || "").trim();
    const looksNonLatin = /[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/.test(trimmed);
    const isSource = pane === "source" || (pane !== "target" && looksNonLatin) || looksNonLatin;

    showModal({
      title: "Lock Term in Story Bible",
      bodyHtml: `
        <form id="reader-bible-lock-form" style="display:flex; flex-direction:column; gap:11px;">
          <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px;">
            <div>
              <label for="rbl-kind" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Entry Type</label>
              <select id="rbl-kind" class="reader-control" style="width:100%;">
                <option value="lore">Lore Term</option>
                <option value="character">Character</option>
              </select>
            </div>
            <div id="rbl-topic-wrap">
              <label for="rbl-topic" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Topic</label>
              <input id="rbl-topic" class="reader-control" type="text" value="lore" style="width:100%; box-sizing:border-box;" placeholder="cultivation, location, artifact..." />
            </div>
            <div id="rbl-gender-wrap" style="display:none;">
              <label for="rbl-gender" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Gender</label>
              <select id="rbl-gender" class="reader-control" style="width:100%;">
                <option value="unknown">unknown</option>
                <option value="male">male</option>
                <option value="female">female</option>
                <option value="neutral">neutral</option>
              </select>
            </div>
          </div>
          <div>
            <label for="rbl-zh" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Source Term *</label>
            <input id="rbl-zh" class="reader-control" type="text" required value="${escapeHtml(isSource ? trimmed : "")}" style="width:100%; box-sizing:border-box;" placeholder="Original source term..." />
          </div>
          <div>
            <label for="rbl-en" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Canonical English *</label>
            <input id="rbl-en" class="reader-control" type="text" required value="${escapeHtml(isSource ? "" : trimmed)}" style="width:100%; box-sizing:border-box;" placeholder="Locked English rendering..." />
          </div>
          <div id="rbl-note-wrap">
            <label for="rbl-note" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Usage Note (optional)</label>
            <input id="rbl-note" class="reader-control" type="text" style="width:100%; box-sizing:border-box;" placeholder="Context or usage rule..." />
          </div>
          <label style="display:inline-flex; align-items:center; gap:6px; font-size:0.84rem; cursor:pointer;">
            <input type="checkbox" id="rbl-strict" checked />
            <span>Strict QA lock (require exact match in QA checks)</span>
          </label>
          <div style="display:flex; justify-content:flex-end; gap:8px;">
            <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
            <button type="submit" class="reader-btn reader-btn-primary" id="rbl-submit">Save to Bible</button>
          </div>
        </form>
      `,
      onMount: (modalEl) => {
        const kindSel = modalEl.querySelector("#rbl-kind");
        const topicWrap = modalEl.querySelector("#rbl-topic-wrap");
        const genderWrap = modalEl.querySelector("#rbl-gender-wrap");
        const noteWrap = modalEl.querySelector("#rbl-note-wrap");
        const zhEl = modalEl.querySelector("#rbl-zh");
        const enEl = modalEl.querySelector("#rbl-en");
        const topicEl = modalEl.querySelector("#rbl-topic");
        const genderEl = modalEl.querySelector("#rbl-gender");
        const noteEl = modalEl.querySelector("#rbl-note");
        const strictEl = modalEl.querySelector("#rbl-strict");
        const submitBtn = modalEl.querySelector("#rbl-submit");

        if (isSource) enEl?.focus();
        else zhEl?.focus();

        kindSel?.addEventListener("change", () => {
          const isChar = kindSel.value === "character";
          if (topicWrap) topicWrap.style.display = isChar ? "none" : "block";
          if (genderWrap) genderWrap.style.display = isChar ? "block" : "none";
          if (noteWrap) noteWrap.style.display = isChar ? "none" : "block";
        });

        modalEl.querySelector("#reader-bible-lock-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const zh = String(zhEl?.value || "").trim();
          const en = String(enEl?.value || "").trim();
          const strict = Boolean(strictEl?.checked);
          if (!zh || !en) {
            notify?.("Both source term and English term are required.", "warning");
            return;
          }
          if (submitBtn) submitBtn.disabled = true;
          try {
            if (kindSel?.value === "character") {
              await apiPost(`/api/books/${slugEnc}/bible/characters`, {
                zh,
                en,
                gender: genderEl?.value || "unknown",
                strict,
              });
            } else {
              const topic = String(topicEl?.value || "lore").trim() || "lore";
              const usageNote = String(noteEl?.value || "").trim();
              await apiPost(`/api/books/${slugEnc}/bible/lore`, {
                topic,
                zh,
                en,
                usage_note: usageNote,
                strict,
              });
            }
            closeModal();
            notify?.(`Locked "${zh} → ${en}" in Story Bible.`, "success");
          } catch (err) {
            notify?.(`Failed to save to Bible: ${err?.message || err}`, "error");
            if (submitBtn) submitBtn.disabled = false;
          }
        });
      },
    });
  }

  function openAddCalqueModal(selectedText, pane = "target") {
    const trimmed = String(selectedText || "").trim();
    const looksNonLatin = /[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/.test(trimmed);
    const isSource = pane === "source" || looksNonLatin;
    const defaultLang = getSourceLangForCalques();

    showModal({
      title: "Add Idiom / Calque Guidance",
      bodyHtml: `
        <form id="reader-calque-form" style="display:flex; flex-direction:column; gap:11px;">
          <div>
            <label for="rcq-lang" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Source Language</label>
            <select id="rcq-lang" class="reader-control" style="width:100%;">
              <option value="zh" ${defaultLang === "zh" ? "selected" : ""}>Chinese (zh)</option>
              <option value="ja" ${defaultLang === "ja" ? "selected" : ""}>Japanese (ja)</option>
              <option value="ko" ${defaultLang === "ko" ? "selected" : ""}>Korean (ko)</option>
            </select>
          </div>
          <div>
            <label for="rcq-term" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Source Phrase *</label>
            <input id="rcq-term" class="reader-control" type="text" required value="${escapeHtml(isSource ? trimmed : "")}" style="width:100%; box-sizing:border-box;" placeholder="Idiom or literal calque in source language..." />
          </div>
          <div>
            <label for="rcq-guide" style="display:block; font-size:0.8rem; font-weight:600; margin-bottom:4px;">Natural Localization Guidance *</label>
            <input id="rcq-guide" class="reader-control" type="text" required value="${escapeHtml(isSource ? "" : trimmed)}" style="width:100%; box-sizing:border-box;" placeholder="How to render naturally in English..." />
          </div>
          <div style="display:flex; justify-content:flex-end; gap:8px;">
            <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
            <button type="submit" class="reader-btn reader-btn-primary" id="rcq-submit">Save Calque</button>
          </div>
        </form>
      `,
      onMount: (modalEl) => {
        const langSel = modalEl.querySelector("#rcq-lang");
        const termEl = modalEl.querySelector("#rcq-term");
        const guideEl = modalEl.querySelector("#rcq-guide");
        const submitBtn = modalEl.querySelector("#rcq-submit");

        if (isSource) guideEl?.focus();
        else termEl?.focus();

        modalEl.querySelector("#reader-calque-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const lang = String(langSel?.value || "zh");
          const term = String(termEl?.value || "").trim();
          const guidance = String(guideEl?.value || "").trim();
          if (!term || !guidance) {
            notify?.("Both source phrase and guidance are required.", "warning");
            return;
          }
          if (submitBtn) submitBtn.disabled = true;
          try {
            const current = await apiGet(`/api/calques?lang=${encodeURIComponent(lang)}`);
            const nextCalques = {
              ...(current?.calques && typeof current.calques === "object" ? current.calques : {}),
              [term]: guidance,
            };
            await apiPut(`/api/calques?lang=${encodeURIComponent(lang)}`, {
              lang,
              calques: nextCalques,
            });
            closeModal();
            notify?.(`Saved calque "${term}" (${lang}).`, "success");
          } catch (err) {
            notify?.(`Failed to save calque: ${err?.message || err}`, "error");
            if (submitBtn) submitBtn.disabled = false;
          }
        });
      },
    });
  }

  function openParagraphRetranslateModal(paragraphIndex) {
    if (!state.slug || !state.currentChapter || !paragraphIndex) return;
    const chIdx = Number(state.currentIndex);
    const slugEnc = encodeURIComponent(state.slug);
    let latestResult = null;

    showModal({
      title: `Re-translate Paragraph ${paragraphIndex} — Chapter ${chIdx}`,
      size: "lg",
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:12px;">
          <div style="display:grid; grid-template-columns:180px 1fr auto; gap:8px; align-items:end;">
            <div>
              <label for="rp-provider" style="display:block; font-size:0.78rem; font-weight:600; margin-bottom:4px;">Provider</label>
              <select id="rp-provider" class="reader-control" style="width:100%;">
                <option value="anthropic">anthropic</option>
                <option value="gemini">gemini</option>
                <option value="openai">openai</option>
                <option value="deepseek">deepseek</option>
                <option value="openrouter">openrouter</option>
                <option value="local">local</option>
              </select>
            </div>
            <div>
              <label for="rp-instruction" style="display:block; font-size:0.78rem; font-weight:600; margin-bottom:4px;">Custom Instruction (optional)</label>
              <input id="rp-instruction" class="reader-control" type="text" style="width:100%; box-sizing:border-box;" placeholder="e.g. Make dialogue punchier, keep exact tone..." />
            </div>
            <button type="button" class="reader-btn" id="rp-retry-btn">Retry</button>
          </div>
          <div id="rp-status" style="font-size:0.82rem; color:var(--text-secondary, #a4aec0);">Re-translating paragraph ${paragraphIndex}...</div>
          <div id="rp-diff-slot"></div>
        </div>
      `,
      onMount: (modalEl) => {
        const provSel = modalEl.querySelector("#rp-provider");
        const instrEl = modalEl.querySelector("#rp-instruction");
        const retryBtn = modalEl.querySelector("#rp-retry-btn");
        const statusEl = modalEl.querySelector("#rp-status");
        const diffSlot = modalEl.querySelector("#rp-diff-slot");

        const runParagraphPreview = async () => {
          if (retryBtn) retryBtn.disabled = true;
          if (statusEl) statusEl.textContent = `Re-translating paragraph ${paragraphIndex}...`;
          if (diffSlot) diffSlot.innerHTML = "";
          try {
            const payload = {
              paragraph_index: paragraphIndex,
              provider: provSel?.value || "anthropic",
              custom_instruction: String(instrEl?.value || "").trim(),
            };
            latestResult = await apiPost(
              `/api/books/${slugEnc}/chapters/${chIdx}/retranslate-paragraph`,
              payload
            );
            const costUsd = Number(latestResult?.estimated_cost_usd ?? 0);
            const toks = latestResult?.tokens || {};
            if (statusEl) {
              statusEl.textContent = `Preview ready (${formatNumber(toks.input || 0)} in / ${formatNumber(toks.output || 0)} out · ${formatUsd(costUsd)}).`;
            }
            if (diffSlot) {
              diffSlot.innerHTML = `
                <div class="reader-diff-split">
                  <div>
                    <div style="font-size:0.76rem; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">Before (Paragraph ${paragraphIndex})</div>
                    <div class="reader-diff-pane">${escapeHtml(latestResult?.before_paragraph || "")}</div>
                  </div>
                  <div>
                    <div style="font-size:0.76rem; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">After (Proposed)</div>
                    <div class="reader-diff-pane" style="border-color:rgba(63,185,122,0.45);">${escapeHtml(latestResult?.after_paragraph || "")}</div>
                  </div>
                </div>
                <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:12px;">
                  <button type="button" class="reader-btn" data-modal-close="1">Cancel</button>
                  <button type="button" class="reader-btn reader-btn-primary" id="rp-apply-btn">Apply</button>
                </div>
              `;
              diffSlot.querySelector("[data-modal-close]")?.addEventListener("click", () => closeModal());
              const applyBtn = diffSlot.querySelector("#rp-apply-btn");
              applyBtn?.addEventListener("click", async () => {
                const nextFull = String(latestResult?.after_full_text || "").trim();
                if (!nextFull) {
                  notify?.("Updated chapter text is empty.", "warning");
                  return;
                }
                applyBtn.disabled = true;
                try {
                  const saved = await apiPut(
                    `/api/books/${slugEnc}/chapters/${chIdx}`,
                    {
                      translation: nextFull,
                      expected_version: state.chapterVersion,
                      comment: `Paragraph ${paragraphIndex} re-translate`,
                    }
                  );
                  const updated = saved?.chapter && typeof saved.chapter === "object" ? saved.chapter : saved;
                  const newVer = Number(saved?.version ?? updated?.version ?? (state.chapterVersion + 1));
                  state.chapterVersion = newVer;
                  state.localSavedVersions.add(newVer);
                  state.remoteChapterUpdate = null;

                  const merged = {
                    ...state.currentChapter,
                    ...(updated && typeof updated === "object" ? updated : {}),
                    translation: updated?.translation ?? nextFull,
                    version: newVer,
                  };
                  state.currentChapter = merged;
                  state.draftText = String(merged.translation || "");
                  state.dirty = false;
                  state.chapterDetailCache?.delete(chIdx);
                  const listIdx = state.chapters.findIndex((c) => Number(c.index) === chIdx);
                  if (listIdx >= 0) {
                    state.chapters[listIdx] = {
                      ...state.chapters[listIdx],
                      qa_status: merged.qa_status,
                      qa_issues: merged.qa_issues,
                      completeness_ratio: merged.completeness_ratio,
                      english_word_count: merged.english_word_count,
                      translation: merged.translation,
                    };
                  }
                  closeModal();
                  if (!state.disposed) renderUI();
                  notify?.(`Applied Paragraph ${paragraphIndex} update (v${newVer}).`, "success");
                } catch (err) {
                  if (err?.status === 409) {
                    notify?.(`Version conflict on Chapter ${chIdx}.`, "warning");
                    openConflictModal(err.payload || {});
                  } else {
                    notify?.(`Apply failed: ${err?.message || err}`, "error");
                    applyBtn.disabled = false;
                  }
                }
              });
            }
          } catch (err) {
            if (statusEl) statusEl.textContent = `Error: ${err?.message || err}`;
            notify?.(`Paragraph re-translate failed: ${err?.message || err}`, "error");
          } finally {
            if (retryBtn) retryBtn.disabled = false;
          }
        };

        retryBtn?.addEventListener("click", runParagraphPreview);
        runParagraphPreview();
      },
    });
  }

  async function openInspectPromptModal() {
    if (!state.slug || state.currentIndex == null) return;
    const slugEnc = encodeURIComponent(state.slug);
    const chIdx = Number(state.currentIndex);
    const targetLang = getTargetLang() || "en";

    showModal({
      title: `Inspect Prompt — Chapter ${chIdx}`,
      size: "lg",
      bodyHtml: `<div id="reader-prompt-body" style="color:var(--text-secondary, #a4aec0); font-size:0.86rem;">Building rendered prompt preview (zero API cost)...</div>`,
      onMount: async (modalEl) => {
        const bodyEl = modalEl.querySelector("#reader-prompt-body");
        if (!bodyEl) return;
        try {
          const data = await apiGet(
            `/api/books/${slugEnc}/chapters/${chIdx}/prompt-preview?target_lang=${encodeURIComponent(targetLang)}`
          );
          const stats = data?.stats || {};
          const sysInst = String(data?.system_instruction || "");
          const userPrompt = String(data?.user_prompt || "");
          const combinedText = `=== SYSTEM INSTRUCTION ===\n${sysInst}\n\n=== USER PROMPT ===\n${userPrompt}`;

          bodyEl.innerHTML = `
            <div style="display:flex; flex-direction:column; gap:12px; color:var(--text-primary, #e8ecf4);">
              <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                <div class="reader-prompt-stats">
                  <span class="reader-chip">~${formatNumber(stats.approx_tokens || 0)} tokens</span>
                  <span class="reader-chip">Characters: ${formatNumber(stats.characters || 0)}</span>
                  <span class="reader-chip">Hierarchies: ${formatNumber(stats.hierarchies || 0)}</span>
                  <span class="reader-chip">Lore: ${formatNumber(stats.lore_entries || 0)}</span>
                  <span class="reader-chip">Calques: ${formatNumber(stats.calques || 0)}</span>
                  <span class="reader-chip">Prev Recap: ${stats.has_prev_recap ? "Yes" : "No"}</span>
                  <span class="reader-chip">Lookahead: ${
                    stats.has_next_lookahead
                      ? `${formatNumber(stats.lookahead_pct ?? 10)}% (${formatNumber(stats.lookahead_chars || 0)} chars)`
                      : Number(stats.lookahead_pct) === 0
                        ? "Off (0%)"
                        : "None"
                  }</span>
                </div>
                <button type="button" class="reader-btn reader-btn-primary" id="reader-prompt-copy-btn">Copy Full Prompt</button>
              </div>
              <div>
                <div style="font-size:0.78rem; font-weight:700; text-transform:uppercase; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">System Instruction</div>
                <pre class="reader-prompt-pre">${escapeHtml(sysInst)}</pre>
              </div>
              <div>
                <div style="font-size:0.78rem; font-weight:700; text-transform:uppercase; color:var(--text-secondary, #a4aec0); margin-bottom:4px;">Rendered Chapter Prompt</div>
                <pre class="reader-prompt-pre" style="max-height:320px;">${escapeHtml(userPrompt)}</pre>
              </div>
            </div>
          `;

          bodyEl.querySelector("#reader-prompt-copy-btn")?.addEventListener("click", async () => {
            try {
              if (navigator.clipboard?.writeText) {
                await navigator.clipboard.writeText(combinedText);
              } else {
                const ta = document.createElement("textarea");
                ta.value = combinedText;
                ta.style.position = "fixed";
                ta.style.opacity = "0";
                document.body.appendChild(ta);
                ta.select();
                document.execCommand("copy");
                ta.remove();
              }
              notify?.("Prompt copied to clipboard.", "success");
            } catch (err) {
              notify?.(`Copy failed: ${err?.message || err}`, "error");
            }
          });
        } catch (err) {
          bodyEl.innerHTML = `<span style="color:#f85149;">Failed to load prompt preview: ${escapeHtml(err?.message || err)}</span>`;
        }
      },
    });
  }

  function onDocSelectionChange() {
    if (selChangeTimer) clearTimeout(selChangeTimer);
    selChangeTimer = setTimeout(() => {
      selChangeTimer = null;
      if (!state.disposed) syncSelectionPopover();
    }, 25);
  }

  function onDocMouseDown(e) {
    if (!activeSelection) return;
    const pop = container.querySelector("#reader-sel-popover");
    if (pop && pop.contains(e.target)) return;
    const stageEl = container.querySelector(".reader-stage");
    if (stageEl && stageEl.contains(e.target)) return;
    hideSelectionPopover();
  }

  function getActiveSelection() {
    return activeSelection;
  }

  function dispose() {
    if (selChangeTimer) {
      clearTimeout(selChangeTimer);
      selChangeTimer = null;
    }
    activeSelection = null;
  }

  return {
    hideSelectionPopover,
    detectReaderSelection,
    syncSelectionPopover,
    getActiveSelection,
    openLockBibleModal,
    openAddCalqueModal,
    openParagraphRetranslateModal,
    openInspectPromptModal,
    onDocSelectionChange,
    onDocMouseDown,
    dispose,
  };
}
