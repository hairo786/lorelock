/**
 * LoreLock Studio - Pipeline Configurator, Cost Estimator & Runner View.
 */

import {
  apiGet,
  apiPost,
  escapeHtml,
  formatNumber,
  formatUsd,
  showToast,
} from "../api.js";
import { store } from "../state.js";
import { openAppendChaptersModal } from "./simple.js";

const PROVIDER_DEFAULT_MODELS = {
  anthropic: "claude-haiku-5-5",
  gemini: "gemini-3.8-flash",
  deepseek: "deepseek-flash",
  openai: "gpt-5-mini",
  openrouter: "google/gemini-3.8-flash",
  local: "qwen3.5-9b",
};

const PROVIDER_ANCHOR_MODELS = {
  anthropic: "claude-sonnet-5-5",
  gemini: "gemini-3.8-flash",
  deepseek: "deepseek-flash",
  openai: "gpt-5",
  openrouter: "google/gemini-3.8-flash",
  local: "qwen3.5-9b",
};

const PROVIDER_MODEL_SUGGESTIONS = {
  anthropic: ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-opus-5-5", "claude-opus-5-6"],
  gemini: ["gemini-3.8-flash", "gemini-4-hydrogen", "gemini-4-neon"],
  deepseek: ["deepseek-flash", "deepseek-v4-pro"],
  openai: ["gpt-5-mini", "gpt-5", "gpt-5-nano", "gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-4o", "gpt-4o-mini"],
  openrouter: [
    "google/gemini-3.8-flash",
    "anthropic/claude-haiku-5.5",
    "anthropic/claude-sonnet-5.5",
    "anthropic/claude-sonnet-5.6",
    "google/gemini-4-hydrogen",
    "google/gemini-4-neon",
    "openai/gpt-6.2-sol",
    "deepseek/deepseek-v4-pro",
  ],
  local: ["qwen3.5-9b", "qwen3.5-27b", "llama-4-scout", "deepseek-r1-distill"],
};

const PIPELINE_PROVIDER_OPTIONS = [
  { id: "anthropic", label: "Anthropic Claude" },
  { id: "gemini", label: "Google Gemini" },
  { id: "deepseek", label: "DeepSeek" },
  { id: "openai", label: "OpenAI — GPT-5 / GPT-6 / GPT-4o" },
  { id: "openrouter", label: "OpenRouter (All Models)" },
  { id: "local", label: "Local OpenAI-Compatible Server" },
];

const QUALITY_MODES = [
  {
    id: "economy",
    label: "Economy",
    description: "Lowest cost — turns on Batch/Flex pricing and skips optional extra polish passes.",
  },
  {
    id: "balanced",
    label: "Balanced (Auto)",
    description: "Recommended — auto-matches genre & tone from the Story Bible with line-fix QA enabled.",
  },
  {
    id: "deluxe",
    label: "Deluxe",
    description: "Highest quality — enables Subtext Scout, Literary Verse Polish, and pop-up Translator Notes on your chosen provider.",
  },
];

const FALLBACK_SOURCE_LANGUAGES = [
  { code: "zh", name: "Chinese", native_name: "中文" },
  { code: "ja", name: "Japanese", native_name: "日本語" },
  { code: "ko", name: "Korean", native_name: "한국어" },
  { code: "en", name: "English", native_name: "English" },
  { code: "es", name: "Spanish", native_name: "Español" },
  { code: "fr", name: "French", native_name: "Français" },
  { code: "de", name: "German", native_name: "Deutsch" },
  { code: "pt", name: "Portuguese", native_name: "Português" },
  { code: "it", name: "Italian", native_name: "Italiano" },
  { code: "ru", name: "Russian", native_name: "Русский" },
  { code: "ar", name: "Arabic", native_name: "العربية" },
  { code: "id", name: "Indonesian", native_name: "Bahasa Indonesia" },
  { code: "vi", name: "Vietnamese", native_name: "Tiếng Việt" },
];

const FALLBACK_TARGET_LANGUAGES = [
  { code: "en", name: "English", native_name: "English", rtl: false },
  { code: "es", name: "Spanish", native_name: "Español", rtl: false },
  { code: "fr", name: "French", native_name: "Français", rtl: false },
  { code: "de", name: "German", native_name: "Deutsch", rtl: false },
  { code: "pt", name: "Portuguese", native_name: "Português", rtl: false },
  { code: "it", name: "Italian", native_name: "Italiano", rtl: false },
  { code: "ar", name: "Arabic", native_name: "العربية", rtl: true },
  { code: "ru", name: "Russian", native_name: "Русский", rtl: false },
  { code: "id", name: "Indonesian", native_name: "Bahasa Indonesia", rtl: false },
  { code: "vi", name: "Vietnamese", native_name: "Tiếng Việt", rtl: false },
  { code: "zh", name: "Chinese", native_name: "中文", rtl: false },
  { code: "ja", name: "Japanese", native_name: "日本語", rtl: false },
  { code: "ko", name: "Korean", native_name: "한국어", rtl: false },
];

const STAGE_DEFS = [
  {
    key: "ingest",
    label: "1. Ingest",
    aliases: ["ingest", "chapters", "stage1"],
  },
  {
    key: "pass1_bible",
    label: "2. Pass 1 Bible",
    aliases: ["pass1_bible", "pass1", "bible", "story_bible", "stage2"],
  },
  {
    key: "pass1_qa",
    label: "3. Pass 1 QA",
    aliases: ["pass1_qa", "bible_qa", "qa", "lint", "stage3"],
  },
  {
    key: "pass2_translate",
    label: "4. Pass 2 Translate",
    aliases: ["pass2_translate", "pass2", "translate", "translation", "stage4"],
  },
  {
    key: "audit",
    label: "5. Audit",
    aliases: ["audit", "stage5"],
  },
  {
    key: "export",
    label: "6. Export",
    aliases: ["export", "epub", "stage6"],
  },
];

const STATUS_STYLE = {
  green: {
    dot: "#10b981",
    bg: "rgba(16, 185, 129, 0.12)",
    border: "rgba(16, 185, 129, 0.35)",
    text: "#34d399",
    badgeText: "Ready",
  },
  amber: {
    dot: "#f59e0b",
    bg: "rgba(245, 158, 11, 0.12)",
    border: "rgba(245, 158, 11, 0.35)",
    text: "#fbbf24",
    badgeText: "Partial / Warning",
  },
  red: {
    dot: "#ef4444",
    bg: "rgba(239, 68, 68, 0.12)",
    border: "rgba(239, 68, 68, 0.35)",
    text: "#f87171",
    badgeText: "Needs Attention",
  },
  gray: {
    dot: "#64748b",
    bg: "rgba(100, 116, 139, 0.10)",
    border: "rgba(100, 116, 139, 0.28)",
    text: "#94a3b8",
    badgeText: "Pending",
  },
};

function getStoreSelectedSlug() {
  if (typeof store?.getSelectedSlug === "function") {
    return store.getSelectedSlug() || "";
  }
  return store?.selectedSlug || "";
}

function setStoreSelectedSlug(slug) {
  if (typeof store?.setSelectedSlug === "function") {
    store.setSelectedSlug(slug);
  } else if (typeof store?.selectBook === "function") {
    store.selectBook(slug);
  } else if (store && typeof store === "object") {
    store.selectedSlug = slug;
  }
}

function extractBooksList(res) {
  if (Array.isArray(res)) return res;
  if (Array.isArray(res?.books)) return res.books;
  if (Array.isArray(res?.items)) return res.items;
  return [];
}

function normalizeStageColor(rawStatus) {
  const s = String(rawStatus || "").trim().toLowerCase();
  if (!s || s === "pending" || s === "none" || s === "gray" || s === "grey" || s === "not_started") {
    return "gray";
  }
  if (["green", "done", "complete", "completed", "passed", "pass", "ok", "ready", "success"].includes(s)) {
    return "green";
  }
  if (["amber", "yellow", "warning", "warn", "partial", "running", "in_progress", "queued", "active"].includes(s)) {
    return "amber";
  }
  if (["red", "failed", "fail", "error", "critical", "blocked"].includes(s)) {
    return "red";
  }
  return "gray";
}

function findExplicitStage(book, def) {
  const stagesObj = book?.stages || book?.pipeline_stages || book?.progress;
  if (Array.isArray(stagesObj)) {
    const match = stagesObj.find(
      (item) =>
        def.aliases.includes(String(item?.key || item?.id || item?.name || "").toLowerCase())
    );
    if (match) return match;
  } else if (stagesObj && typeof stagesObj === "object") {
    for (const alias of def.aliases) {
      if (stagesObj[alias] !== undefined) {
        return stagesObj[alias];
      }
    }
  }
  return null;
}

function deriveStageStates(book) {
  if (!book) {
    return STAGE_DEFS.map((def) => ({
      ...def,
      color: "gray",
      statusText: "No book",
      detail: "Select a book",
    }));
  }

  const artifacts = book.artifacts || book.files || {};
  const audit = book.audit || book.report || {};
  const p1qa = book.pass1_qa || {};
  const p2qa = book.pass2_qa || {};
  const p2sum = p2qa.qa_summary || {};
  const totalChapters = Number(book.chapters_count ?? book.chapter_count ?? book.total_chapters ?? 0);
  const translatedCount = Number(
    book.translated_count ?? book.translated_chapters ?? p2qa.total_chapters ?? 0
  );
  const flaggedCount = Number(
    book.flagged_count ?? book.flagged_chapters ?? p2sum.flagged ?? 0
  );
  const criticalCount = Number(
    audit.critical_issues ?? audit.critical_defects ?? audit.critical_count ?? book.critical_defects ?? 0
  );

  return STAGE_DEFS.map((def) => {
    const explicit = findExplicitStage(book, def);
    if (explicit !== null) {
      if (typeof explicit === "string") {
        const color = normalizeStageColor(explicit);
        return {
          ...def,
          color,
          statusText: explicit,
          detail: STATUS_STYLE[color].badgeText,
        };
      }
      const color = normalizeStageColor(explicit.color || explicit.status || explicit.state);
      const detail =
        explicit.detail ||
        explicit.summary ||
        explicit.message ||
        STATUS_STYLE[color].badgeText;
      const statusText = explicit.label || explicit.status || STATUS_STYLE[color].badgeText;
      return { ...def, color, statusText, detail };
    }

    // Fallback inference from book metadata / artifact flags
    if (def.key === "ingest") {
      const ok = Boolean(
        book.has_chapters || artifacts.has_chapters || artifacts.chapters || totalChapters > 0
      );
      return {
        ...def,
        color: ok ? "green" : "gray",
        statusText: ok ? "Ingested" : "Pending",
        detail: ok ? `${formatNumber(totalChapters)} ch` : "chapters.json missing",
      };
    }

    if (def.key === "pass1_bible") {
      const ok = Boolean(
        book.has_bible || book.has_story_bible || artifacts.has_bible || artifacts.story_bible
      );
      return {
        ...def,
        color: ok ? "green" : "gray",
        statusText: ok ? "Extracted" : "Pending",
        detail: ok ? "story_bible.json ready" : "Not extracted",
      };
    }

    if (def.key === "pass1_qa") {
      const hasBible = Boolean(
        book.has_bible || book.has_story_bible || artifacts.has_bible || artifacts.story_bible
      );
      const coverage = p1qa.recap_coverage_pct ?? book.recap_coverage_pct ?? book.bible_coverage_pct;
      const lintOk = p1qa.passed ?? book.bible_lint_passed ?? book.pass1_qa_passed;
      if (!hasBible && lintOk === undefined) {
        return { ...def, color: "gray", statusText: "Pending", detail: "Awaiting Pass 1" };
      }
      if (lintOk === false) {
        return { ...def, color: "red", statusText: "Failed", detail: "Lint / coverage errors" };
      }
      if (typeof coverage === "number" && coverage < 95) {
        return { ...def, color: "amber", statusText: "Warning", detail: `${coverage.toFixed(1)}% coverage` };
      }
      return {
        ...def,
        color: "green",
        statusText: "Passed",
        detail: typeof coverage === "number" ? `${coverage.toFixed(1)}% coverage` : "QA clean",
      };
    }

    if (def.key === "pass2_translate") {
      const hasTranslated = Boolean(
        book.has_translated || artifacts.has_translated || artifacts.translated || translatedCount > 0
      );
      if (!hasTranslated) {
        return { ...def, color: "gray", statusText: "Pending", detail: "Not translated" };
      }
      if (flaggedCount > 0 || (totalChapters > 0 && translatedCount < totalChapters)) {
        const detail =
          totalChapters > 0
            ? `${formatNumber(translatedCount)}/${formatNumber(totalChapters)} ch`
            : `${formatNumber(flaggedCount)} flagged`;
        return { ...def, color: "amber", statusText: "Partial", detail };
      }
      return {
        ...def,
        color: "green",
        statusText: "Translated",
        detail: totalChapters > 0 ? `${formatNumber(totalChapters)} ch` : "translated.json ready",
      };
    }

    if (def.key === "audit") {
      const hasAudit = Boolean(
        book.has_audit || book.has_report || artifacts.has_report || artifacts.report || audit.status
      );
      if (!hasAudit) {
        return { ...def, color: "gray", statusText: "Pending", detail: "No REPORT.md" };
      }
      if (criticalCount > 0 || String(audit.status || "").toLowerCase() === "fail") {
        return {
          ...def,
          color: "red",
          statusText: "Critical",
          detail: `${criticalCount} critical`,
        };
      }
      const warnings = Number(audit.warnings ?? audit.minor_defects ?? 0);
      if (warnings > 0) {
        return { ...def, color: "amber", statusText: "Warnings", detail: `${warnings} warning(s)` };
      }
      return { ...def, color: "green", statusText: "Passed", detail: "0 critical defects" };
    }

    // export
    const hasEpub = Boolean(
      book.has_epub || book.epub_path || artifacts.has_epub || artifacts.epub || book.in_library
    );
    return {
      ...def,
      color: hasEpub ? "green" : "gray",
      statusText: hasEpub ? "Exported" : "Pending",
      detail: hasEpub ? "EPUB + HTML ready" : "Not exported",
    };
  });
}

function normalizeEstimateResponse(res) {
  if (!res || typeof res !== "object") return null;
  const current = res.estimate || res.current || res.selected || res;
  const costs = current.costs_usd || {};
  const toks = current.tokens || {};

  const pass1Usd = Number(
    costs.pass1 ?? current.pass1_usd ?? current.pass1_cost_usd ?? current.pass1_cost ?? current.pass1 ?? 0
  );
  const pass2Usd = Number(
    costs.pass2 ?? current.pass2_usd ?? current.pass2_cost_usd ?? current.pass2_cost ?? current.pass2 ?? 0
  );
  const extrasUsd = Number(
    (costs.subtext_scout != null || costs.literary_escalation != null
      ? Number(costs.subtext_scout || 0) + Number(costs.literary_escalation || 0)
      : null) ??
      current.extras_usd ??
      current.extras_cost_usd ??
      current.extras_cost ??
      current.extras ??
      0
  );
  const totalUsd = Number(
    costs.total ??
      current.total_usd ??
      current.total_cost_usd ??
      current.total_cost ??
      current.total ??
      pass1Usd + pass2Usd + extrasUsd
  );
  const inputTokens = Number(
    (toks.pass1_input != null || toks.pass2_input != null || toks.extras_input != null
      ? Number(toks.pass1_input || 0) + Number(toks.pass2_input || 0) + Number(toks.extras_input || 0)
      : null) ??
      current.input_tokens ??
      current.estimated_input_tokens ??
      current.tokens_in ??
      0
  );
  const outputTokens = Number(
    (toks.pass1_output != null || toks.pass2_output != null || toks.extras_output != null
      ? Number(toks.pass1_output || 0) + Number(toks.pass2_output || 0) + Number(toks.extras_output || 0)
      : null) ??
      current.output_tokens ??
      current.estimated_output_tokens ??
      current.tokens_out ??
      0
  );

  let profiles = [];
  const rawCompare = res.compare_all || res.profiles || res.comparisons || res.comparison;
  if (Array.isArray(rawCompare)) {
    profiles = rawCompare;
  } else if (rawCompare && typeof rawCompare === "object") {
    profiles = Object.entries(rawCompare).map(([name, val]) => ({
      profile: name,
      ...(typeof val === "object" && val ? val : { total_usd: val }),
    }));
  }

  return {
    pass1Usd,
    pass2Usd,
    extrasUsd,
    totalUsd,
    inputTokens,
    outputTokens,
    notes: current.notes || res.notes || "",
    profiles,
  };
}

export async function render(container, params = {}) {
  let aborted = false;
  let estimateTimer = null;

  let books = [];
  let selectedSlug = params?.slug || getStoreSelectedSlug() || "";
  let bookDetail = null;
  let qualityMode = "balanced";
  let glossaryPacks = [];
  let styleProfiles = [];
  let sourceLanguages = [...FALLBACK_SOURCE_LANGUAGES];
  let targetLanguages = [...FALLBACK_TARGET_LANGUAGES];
  let estimateData = null;
  let estimateLoading = false;
  let estimateError = "";
  let launchingAction = "";
  let advancedOpen = false;
  let singleStepsOpen = false;
  let compareOpen = false;

  const config = {
    provider: "anthropic",
    model: "",
    anchor_model: "",
    source_lang: "auto",
    target_lang: "en",
    batch: false,
    service_tier: "standard",
    workers: 6,
    max_retries: 2,
    paragraph_surgery: true,
    subtext_scout: false,
    scout_provider: "deepseek",
    literary_escalation: false,
    escalation_provider: "anthropic",
    tl_notes: false,
    auto_cover: true,
    lookahead_pct: 10,
    glossary_pack: "",
    style_profile: "",
    slice: "",
    max_cost: "",
  };

  function getJobOptionsPayload() {
    const rawLookahead = Number(config.lookahead_pct);
    const safeLookahead = Number.isFinite(rawLookahead)
      ? Math.max(0, Math.min(25, rawLookahead))
      : 10;
    const payload = {
      provider: config.provider,
      source_lang: config.source_lang || "auto",
      target_lang: config.target_lang || "en",
      batch: Boolean(config.batch),
      service_tier: config.service_tier,
      workers: Math.max(1, Number(config.workers) || 6),
      max_retries: Math.max(0, Number(config.max_retries) ?? 2),
      paragraph_surgery: Boolean(config.paragraph_surgery),
      subtext_scout: Boolean(config.subtext_scout),
      scout_provider: config.scout_provider,
      literary_escalation: Boolean(config.literary_escalation),
      escalation_provider: config.escalation_provider,
      tl_notes: Boolean(config.tl_notes),
      auto_cover: Boolean(config.auto_cover),
      lookahead_pct: safeLookahead,
    };
    if (config.model.trim()) payload.model = config.model.trim();
    if (config.anchor_model.trim()) payload.anchor_model = config.anchor_model.trim();
    if (config.glossary_pack.trim()) payload.glossary_pack = config.glossary_pack.trim();
    if (config.style_profile.trim()) {
      payload.style_profile = config.style_profile.trim();
      payload.profile = config.style_profile.trim();
    }
    if (config.slice.trim()) payload.slice = config.slice.trim();
    const parsedMaxCost = Number(config.max_cost);
    if (String(config.max_cost || "").trim() && Number.isFinite(parsedMaxCost) && parsedMaxCost > 0) {
      payload.max_cost = parsedMaxCost;
    }
    return payload;
  }

  function combineStep(a, b, fallbackLabel) {
    if (!a) return b;
    if (!b) return a;
    if (a.color === "red" || b.color === "red") {
      return {
        label: fallbackLabel,
        color: "red",
        statusText: a.color === "red" ? a.statusText : b.statusText,
        detail: b.color === "red" ? b.detail : a.detail,
      };
    }
    if (a.color === "green" && b.color === "green") {
      return {
        label: fallbackLabel,
        color: "green",
        statusText: a.statusText,
        detail: `${a.detail} · ${b.statusText}`,
      };
    }
    if (a.color === "green" || a.color === "amber" || b.color === "amber") {
      return {
        label: fallbackLabel,
        color: a.color === "green" && b.color === "gray" ? "green" : "amber",
        statusText: a.statusText,
        detail: b.statusText !== "Pending" ? `${a.detail} · ${b.statusText}` : a.detail,
      };
    }
    return {
      label: fallbackLabel,
      color: "gray",
      statusText: "Pending",
      detail: a.detail,
    };
  }

  function renderPipelineStrip() {
    const rawStages = deriveStageStates(bookDetail);
    const steps = [
      { ...rawStages[0], label: "1. Prepare" },
      combineStep(rawStages[1], rawStages[2], "2. Story Bible"),
      combineStep(rawStages[3], rawStages[4], "3. Translate"),
      { ...rawStages[5], label: "4. Export" },
    ];
    const meta = bookDetail?.meta || {};
    const dispEn = bookDetail?.en_title || meta.en_title || bookDetail?.title || selectedSlug;
    const dispZh = bookDetail?.zh_title || meta.zh_title || "";
    const rawGenre = String(bookDetail?.genre || meta.genre || "").trim();
    const dispGenre = rawGenre && rawGenre.toLowerCase() !== "unknown" ? rawGenre : "";
    const chCount = bookDetail?.chapters_count ?? bookDetail?.chapter_count;
    return `
      <div class="card" style="margin-bottom: 1rem;">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem; margin-bottom:0.85rem;">
          <div>
            <h2 style="margin:0; font-size:1.05rem;">
              ${
                bookDetail
                  ? `${escapeHtml(dispEn)}${dispZh ? ` <span class="text-muted" style="font-weight:400;">(${escapeHtml(dispZh)})</span>` : ""}`
                  : "No book selected"
              }
            </h2>
            <div style="font-size:0.8rem; color:var(--text-muted, #94a3b8); margin-top:0.15rem;">
              ${selectedSlug ? "Stage progress for the active book in the top bar" : "Choose a book from Active Book in the top bar"}
            </div>
          </div>
          ${
            bookDetail
              ? `<div style="display:flex; gap:0.5rem; flex-wrap:wrap; align-items:center;">
                  ${dispGenre ? `<span class="badge">${escapeHtml(dispGenre)}</span>` : ""}
                  ${
                    chCount
                      ? `<span class="badge">${escapeHtml(String(chCount))} chapters</span>`
                      : ""
                  }
                  <button type="button" class="btn btn-secondary btn-sm" id="pl-append-chapters-btn" title="Append new chapters to this book">+ Add Chapters</button>
                </div>`
              : ""
          }
        </div>
        <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap:0.65rem;">
          ${steps
            .map((st) => {
              const palette = STATUS_STYLE[st.color] || STATUS_STYLE.gray;
              return `
                <div style="
                  padding:0.7rem 0.8rem;
                  border-radius:8px;
                  background:${palette.bg};
                  border:1px solid ${palette.border};
                  display:flex;
                  flex-direction:column;
                  gap:0.28rem;
                ">
                  <div style="display:flex; align-items:center; justify-content:space-between; gap:0.4rem;">
                    <span style="font-weight:600; font-size:0.85rem;">${escapeHtml(st.label)}</span>
                    <span style="
                      width:9px;
                      height:9px;
                      border-radius:999px;
                      background:${palette.dot};
                      flex-shrink:0;
                      box-shadow:0 0 0 2px rgba(0,0,0,0.2);
                    " title="${escapeHtml(st.statusText)}"></span>
                  </div>
                  <div style="font-size:0.78rem; font-weight:600; color:${palette.text};">
                    ${escapeHtml(st.statusText)}
                  </div>
                  <div style="font-size:0.74rem; color:var(--text-muted, #94a3b8); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${escapeHtml(st.detail)}">
                    ${escapeHtml(st.detail)}
                  </div>
                </div>
              `;
            })
            .join("")}
        </div>
      </div>
    `;
  }

  function renderCostCardInner() {
    if (!selectedSlug) {
      return `
        <p style="color:var(--text-muted, #94a3b8); margin:0.25rem 0 0; font-size:0.85rem;">
          Select a book in the top bar to estimate translation cost.
        </p>
      `;
    }
    if (estimateLoading && !estimateData) {
      return `<p style="color:var(--text-muted, #94a3b8); margin:0.25rem 0 0; font-size:0.85rem;">Calculating cost estimate...</p>`;
    }
    if (estimateError) {
      return `
        <div style="padding:0.6rem 0.75rem; border-radius:6px; background:rgba(239,68,68,0.12); border:1px solid rgba(239,68,68,0.35); color:#f87171; font-size:0.84rem;">
          Estimate unavailable: ${escapeHtml(estimateError)}
        </div>
      `;
    }
    if (!estimateData) {
      return `<p style="color:var(--text-muted, #94a3b8); margin:0.25rem 0 0; font-size:0.85rem;">Click Recalculate to compute pricing.</p>`;
    }

    const profilesList = estimateData.profiles || [];

    return `
      <div style="display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:0.55rem;">
        <div style="padding:0.65rem 0.75rem; border-radius:8px; background:var(--bg-input, #0f1117); border:1px solid rgba(212,168,83,0.45);">
          <div style="font-size:0.74rem; color:var(--text-muted, #94a3b8);">Estimated Total</div>
          <div style="font-size:1.2rem; font-weight:700; color:var(--accent-gold, #fbbf24);">${escapeHtml(formatUsd(estimateData.totalUsd))}</div>
        </div>
        <div style="padding:0.65rem 0.75rem; border-radius:8px; background:var(--bg-input, #0f1117); border:1px solid var(--border-color, rgba(148,163,184,0.2));">
          <div style="font-size:0.74rem; color:var(--text-muted, #94a3b8);">Story Bible (Pass 1)</div>
          <div style="font-size:1.05rem; font-weight:600;">${escapeHtml(formatUsd(estimateData.pass1Usd))}</div>
        </div>
        <div style="padding:0.65rem 0.75rem; border-radius:8px; background:var(--bg-input, #0f1117); border:1px solid var(--border-color, rgba(148,163,184,0.2));">
          <div style="font-size:0.74rem; color:var(--text-muted, #94a3b8);">Translation (Pass 2)</div>
          <div style="font-size:1.05rem; font-weight:600;">${escapeHtml(formatUsd(estimateData.pass2Usd + (estimateData.extrasUsd || 0)))}</div>
        </div>
        <div style="padding:0.65rem 0.75rem; border-radius:8px; background:var(--bg-input, #0f1117); border:1px solid var(--border-color, rgba(148,163,184,0.2));">
          <div style="font-size:0.74rem; color:var(--text-muted, #94a3b8);">Est. Tokens (In / Out)</div>
          <div style="font-size:0.9rem; font-weight:600;">${escapeHtml(formatNumber(estimateData.inputTokens))} / ${escapeHtml(formatNumber(estimateData.outputTokens))}</div>
        </div>
      </div>

      ${
        profilesList.length > 0
          ? `
            <details id="cfg-compare-details" ${compareOpen ? "open" : ""} style="margin-top:0.75rem;">
              <summary style="cursor:pointer; font-size:0.84rem; font-weight:600; color:var(--text-secondary, #cbd5e1);">
                Compare provider pricing (${escapeHtml(String(profilesList.length))})
              </summary>
              <div class="table-wrap" style="margin-top:0.6rem;">
                <table>
                  <thead>
                    <tr>
                      <th>Profile</th>
                      <th>Provider</th>
                      <th>Mode</th>
                      <th>Total USD</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${profilesList
                      .map((p) => {
                        const label = p.label || p.profile || p.name || p.id || "Profile";
                        const prov = p.provider || "-";
                        const modeBits = [p.batch ? "Batch" : "Sync", p.service_tier || ""]
                          .filter(Boolean)
                          .join(" / ");
                        const pCosts = p.costs_usd || {};
                        const p1 = Number(pCosts.pass1 ?? p.pass1_usd ?? p.pass1_cost ?? p.pass1 ?? 0);
                        const p2 = Number(pCosts.pass2 ?? p.pass2_usd ?? p.pass2_cost ?? p.pass2 ?? 0);
                        const ex = Number(
                          (pCosts.subtext_scout != null || pCosts.literary_escalation != null
                            ? Number(pCosts.subtext_scout || 0) + Number(pCosts.literary_escalation || 0)
                            : null) ??
                            p.extras_usd ??
                            p.extras_cost ??
                            p.extras ??
                            0
                        );
                        const tot = Number(pCosts.total ?? p.total_usd ?? p.total_cost ?? p.total ?? p1 + p2 + ex);
                        const isActive =
                          String(prov).toLowerCase() === config.provider &&
                          Boolean(p.batch) === Boolean(config.batch) &&
                          (!p.service_tier || p.service_tier === config.service_tier);

                        return `
                          <tr style="${isActive ? "background:rgba(99,102,241,0.12); font-weight:600;" : ""}">
                            <td>${escapeHtml(label)}${isActive ? ` <span class="badge">Active</span>` : ""}</td>
                            <td>${escapeHtml(prov)}</td>
                            <td>${escapeHtml(modeBits || "-")}</td>
                            <td><strong>${escapeHtml(formatUsd(tot))}</strong></td>
                          </tr>
                        `;
                      })
                      .join("")}
                  </tbody>
                </table>
              </div>
            </details>
          `
          : ""
      }
    `;
  }

  function updateEstimatePanelOnly() {
    const panel = container.querySelector("#pipeline-estimate-body");
    const statusEl = container.querySelector("#pipeline-estimate-spinner");
    if (panel) {
      panel.innerHTML = renderCostCardInner();
    }
    if (statusEl) {
      statusEl.textContent = estimateLoading ? "Updating..." : "";
    }
  }

  async function runEstimate() {
    if (!selectedSlug) {
      estimateData = null;
      estimateError = "";
      updateEstimatePanelOnly();
      return;
    }
    estimateLoading = true;
    estimateError = "";
    updateEstimatePanelOnly();

    try {
      const estBody = {
        slug: selectedSlug,
        provider: config.provider,
        batch: Boolean(config.batch),
        service_tier: config.service_tier,
        subtext_scout: Boolean(config.subtext_scout),
        literary_escalation: Boolean(config.literary_escalation),
        compare_all: true,
      };
      if (config.model.trim()) estBody.pass2_model = config.model.trim();
      if (config.anchor_model.trim()) estBody.pass1_anchor_model = config.anchor_model.trim();
      const res = await apiPost("/api/estimate", estBody);
      if (aborted) return;
      estimateData = normalizeEstimateResponse(res);
      estimateError = "";
    } catch (err) {
      if (aborted) return;
      estimateError = err?.message || "Failed to estimate cost.";
    } finally {
      if (!aborted) {
        estimateLoading = false;
        updateEstimatePanelOnly();
      }
    }
  }

  function scheduleEstimate() {
    if (estimateTimer) clearTimeout(estimateTimer);
    estimateTimer = setTimeout(() => {
      estimateTimer = null;
      runEstimate();
    }, 250);
  }

  async function loadBookDetail(slug) {
    if (!slug) {
      bookDetail = null;
      return;
    }
    try {
      const detail = await apiGet(`/api/books/${encodeURIComponent(slug)}`);
      if (!aborted) {
        bookDetail = detail;
      }
    } catch (err) {
      if (!aborted) {
        bookDetail = books.find((b) => b.slug === slug) || null;
        showToast(`Could not load full status for ${slug}: ${err?.message || err}`, "warning");
      }
    }
  }

  function applyQualityMode(modeId) {
    qualityMode = modeId;
    if (modeId === "economy") {
      config.batch = true;
      config.service_tier = "flex";
      config.model = "";
      config.anchor_model = "";
      config.workers = 4;
      config.max_retries = 2;
      config.paragraph_surgery = false;
      config.subtext_scout = false;
      config.literary_escalation = false;
      config.tl_notes = false;
    } else if (modeId === "deluxe") {
      config.batch = false;
      config.service_tier = "standard";
      config.model = config.provider === "anthropic" ? PROVIDER_ANCHOR_MODELS.anthropic : "";
      config.anchor_model = "";
      config.workers = 2;
      config.max_retries = 3;
      config.paragraph_surgery = true;
      config.subtext_scout = true;
      config.scout_provider = config.provider;
      config.literary_escalation = true;
      config.escalation_provider = config.provider;
      config.tl_notes = true;
    } else {
      qualityMode = "balanced";
      config.batch = false;
      config.service_tier = "standard";
      config.model = "";
      config.anchor_model = "";
      config.workers = 6;
      config.max_retries = 2;
      config.paragraph_surgery = true;
      config.subtext_scout = false;
      config.literary_escalation = false;
      config.tl_notes = false;
    }
  }

  async function launchJob(actionKey, payload) {
    if (launchingAction) return;
    launchingAction = actionKey;
    renderView();

    try {
      const res = await apiPost("/api/jobs", payload);
      if (aborted) return;
      const jobId = res?.id || res?.job_id || res?.job?.id;
      showToast(`Started job: ${payload.type}${payload.slug ? ` (${payload.slug})` : ""}`, "success");
      if (jobId) {
        window.location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
      } else {
        window.location.hash = "#/jobs";
      }
    } catch (err) {
      if (!aborted) {
        showToast(`Failed to start ${payload.type}: ${err?.message || err}`, "error");
        launchingAction = "";
        renderView();
      }
    }
  }

  function renderView() {
    if (aborted) return;
    const modelPlaceholder = PROVIDER_DEFAULT_MODELS[config.provider] || "model-name";
    const anchorPlaceholder = PROVIDER_ANCHOR_MODELS[config.provider] || "anchor-model";
    const modelSuggestions = PROVIDER_MODEL_SUGGESTIONS[config.provider] || [];
    const selectedProfileObj = styleProfiles.find(
      (p) => String(p?.id ?? p?.profile_id ?? p?.name ?? "").trim() === config.style_profile
    );
    const noBook = !selectedSlug;
    const busy = Boolean(launchingAction);
    const activeQuality = QUALITY_MODES.find((m) => m.id === qualityMode) || null;

    container.innerHTML = `
      <div class="pipeline-view">
        <!-- 4-Step Pipeline Progress Strip -->
        ${renderPipelineStrip()}

        <!-- Two-Column Workspace: Setup (left) + Run & Estimate (right) -->
        <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap:1rem; align-items:start;">
          <!-- Left Card: Translation Setup -->
          <div class="card" style="display:flex; flex-direction:column; gap:0.9rem;">
            <h2 style="margin:0; font-size:1.05rem;">Translation Setup</h2>

            <div>
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.35rem;">
                <span style="font-size:0.82rem; font-weight:600;">Translation Quality</span>
                <span style="font-size:0.75rem; color:var(--text-muted, #94a3b8);">Provider: <strong>${escapeHtml(config.provider)}</strong></span>
              </div>
              <div id="cfg-quality-group" role="group" aria-label="Translation Quality" style="display:grid; grid-template-columns:repeat(3, 1fr); gap:0.4rem;">
                ${QUALITY_MODES.map((m) => {
                  const active = qualityMode === m.id;
                  return `
                    <button
                      type="button"
                      class="btn btn-sm ${active ? "btn-primary" : "btn-secondary"}"
                      data-quality-mode="${m.id}"
                      aria-pressed="${active ? "true" : "false"}"
                      style="justify-content:center; padding:0.45rem 0.4rem; font-size:0.8rem;"
                    >${escapeHtml(m.label)}</button>
                  `;
                }).join("")}
              </div>
              <div style="margin-top:0.35rem; font-size:0.78rem; color:var(--text-muted, #94a3b8);">
                ${escapeHtml(
                  activeQuality
                    ? activeQuality.description
                    : "Custom settings active — click a quality level above to reset."
                )}
              </div>
            </div>

            <div class="form-grid">
              <div>
                <label for="cfg-source-lang">Source Language</label>
                <select id="cfg-source-lang" class="select">
                  <option value="auto" ${config.source_lang === "auto" ? "selected" : ""}>Auto-detect</option>
                  ${sourceLanguages
                    .map((lang) => {
                      const code = String(lang?.code || "").trim();
                      if (!code || code === "auto") return "";
                      const name = String(lang?.name || code);
                      const nativeName = String(lang?.native_name || "");
                      const label =
                        nativeName && nativeName !== name
                          ? `${name} (${code}) — ${nativeName}`
                          : `${name} (${code})`;
                      return `<option value="${escapeHtml(code)}" ${
                        config.source_lang === code ? "selected" : ""
                      }>${escapeHtml(label)}</option>`;
                    })
                    .join("")}
                </select>
              </div>

              <div>
                <label for="cfg-target-lang">Target Language</label>
                <select id="cfg-target-lang" class="select">
                  ${targetLanguages
                    .map((lang) => {
                      const code = String(lang?.code || "").trim();
                      if (!code) return "";
                      const name = String(lang?.name || code);
                      const nativeName = String(lang?.native_name || "");
                      const rtlTag = lang?.rtl ? " [RTL]" : "";
                      const label =
                        nativeName && nativeName !== name
                          ? `${name} (${code}) — ${nativeName}${rtlTag}`
                          : `${name} (${code})${rtlTag}`;
                      return `<option value="${escapeHtml(code)}" ${
                        config.target_lang === code ? "selected" : ""
                      }>${escapeHtml(label)}</option>`;
                    })
                    .join("")}
                </select>
              </div>
            </div>

            <div
              id="cfg-polish-mode-badge"
              class="text-muted"
              style="font-size:0.78rem; display:${
                config.source_lang && config.source_lang !== "auto" && config.source_lang === config.target_lang ? "block" : "none"
              };"
            >
              <span class="badge badge-info">Editorial Polish Mode: ${escapeHtml(
                String(config.source_lang || "").toUpperCase()
              )} &rarr; ${escapeHtml(String(config.target_lang || "").toUpperCase())}</span>
            </div>

            <div>
              <label for="cfg-glossary-pack">Genre Starter Pack (Pass 1 Seed)</label>
              <select id="cfg-glossary-pack" class="select">
                <option value="">None (extract fresh)</option>
                ${glossaryPacks
                  .map((p) => {
                    const pid = String(p?.id || "").trim();
                    if (!pid) return "";
                    const label = `${String(p?.name || pid)} (${Number(p?.tier_count || 0) + Number(p?.lore_count || 0)} terms)`;
                    return `<option value="${escapeHtml(pid)}" ${
                      config.glossary_pack === pid ? "selected" : ""
                    }>${escapeHtml(label)}</option>`;
                  })
                  .join("")}
              </select>
            </div>

            <div>
              <label for="cfg-style-profile">Translation Style Preset</label>
              <select id="cfg-style-profile" class="select">
                <option value="">Default (Auto-matched from Story Bible)</option>
                ${styleProfiles
                  .map((p) => {
                    const pid = String(p?.id ?? p?.profile_id ?? p?.name ?? "").trim();
                    if (!pid) return "";
                    const label = String(p?.label || p?.name || pid);
                    return `<option value="${escapeHtml(pid)}" ${
                      config.style_profile === pid ? "selected" : ""
                    }>${escapeHtml(label)}</option>`;
                  })
                  .join("")}
              </select>
              ${
                selectedProfileObj?.description
                  ? `<div style="margin-top:0.25rem; font-size:0.76rem; color:var(--text-muted, #94a3b8);">${escapeHtml(
                      String(selectedProfileObj.description)
                    )}</div>`
                  : ""
              }
            </div>

            <label style="display:flex; align-items:center; gap:0.5rem; cursor:pointer; font-size:0.86rem;">
              <input id="cfg-batch" type="checkbox" ${config.batch ? "checked" : ""} />
              <span>Batch Mode (50% cheaper, runs async)</span>
            </label>

            <details id="cfg-advanced-details" ${advancedOpen ? "open" : ""} style="padding-top:0.65rem; border-top:1px solid var(--border-color, rgba(148,163,184,0.2));">
              <summary style="cursor:pointer; font-size:0.86rem; font-weight:600; color:var(--text-secondary, #cbd5e1);">
                Advanced Settings
              </summary>
              <div style="display:flex; flex-direction:column; gap:0.85rem; margin-top:0.85rem;">
                <div class="form-grid">
                  <div>
                    <label for="cfg-provider">AI Provider</label>
                    <select id="cfg-provider" class="select">
                      ${PIPELINE_PROVIDER_OPTIONS
                        .map(
                          (p) =>
                            `<option value="${p.id}" ${config.provider === p.id ? "selected" : ""}>${escapeHtml(p.label)}</option>`
                        )
                        .join("")}
                    </select>
                  </div>

                  <div>
                    <label for="cfg-service-tier">Gemini Service Tier</label>
                    <select id="cfg-service-tier" class="select">
                      <option value="standard" ${config.service_tier === "standard" ? "selected" : ""}>standard</option>
                      <option value="flex" ${config.service_tier === "flex" ? "selected" : ""}>flex (50% discount)</option>
                    </select>
                  </div>

                  <div>
                    <label for="cfg-model">Model Override (optional)</label>
                    <input
                      id="cfg-model"
                      class="input"
                      type="text"
                      list="cfg-model-suggestions"
                      value="${escapeHtml(config.model)}"
                      placeholder="${escapeHtml(modelPlaceholder)}"
                    />
                    <datalist id="cfg-model-suggestions">
                      ${modelSuggestions
                        .map((m) => `<option value="${escapeHtml(m)}"></option>`)
                        .join("")}
                    </datalist>
                    ${
                      modelSuggestions.length > 0
                        ? `<div style="margin-top:0.2rem; font-size:0.73rem; color:var(--text-muted, #94a3b8);">Suggestions: <code>${escapeHtml(
                            modelSuggestions.join(", ")
                          )}</code></div>`
                        : ""
                    }
                  </div>

                  <div>
                    <label for="cfg-anchor-model">Anchor Model Override (optional)</label>
                    <input
                      id="cfg-anchor-model"
                      class="input"
                      type="text"
                      list="cfg-model-suggestions"
                      value="${escapeHtml(config.anchor_model)}"
                      placeholder="${escapeHtml(anchorPlaceholder)}"
                    />
                  </div>

                  <div>
                    <label for="cfg-workers">Parallel Workers</label>
                    <input id="cfg-workers" class="input" type="number" min="1" max="32" value="${escapeHtml(String(config.workers))}" />
                  </div>

                  <div>
                    <label for="cfg-max-retries">Max Retries</label>
                    <input id="cfg-max-retries" class="input" type="number" min="0" max="10" value="${escapeHtml(String(config.max_retries))}" />
                  </div>

                  <div>
                    <label for="cfg-slice">Chapter Slice (optional)</label>
                    <input
                      id="cfg-slice"
                      class="input"
                      type="text"
                      value="${escapeHtml(config.slice)}"
                      placeholder="all or 1-15,500-510"
                    />
                  </div>

                  <div>
                    <label for="cfg-max-cost">Spending Safety Cap (USD, optional)</label>
                    <input
                      id="cfg-max-cost"
                      class="input"
                      type="number"
                      min="0.01"
                      step="0.25"
                      value="${escapeHtml(String(config.max_cost))}"
                      placeholder="No limit (e.g. 2.00)"
                    />
                  </div>
                </div>

                <div style="display:flex; flex-direction:column; gap:0.6rem; padding-top:0.5rem; border-top:1px solid var(--border-color, rgba(148,163,184,0.16));">
                  <label style="display:flex; align-items:center; gap:0.45rem; cursor:pointer; font-size:0.84rem;">
                    <input id="cfg-paragraph-surgery" type="checkbox" ${config.paragraph_surgery ? "checked" : ""} />
                    <span>Paragraph Surgery (auto-fix missing lines)</span>
                  </label>

                  <div class="form-grid">
                    <div>
                      <label style="display:flex; align-items:center; gap:0.45rem; cursor:pointer; margin-bottom:0.35rem; font-size:0.84rem;">
                        <input id="cfg-subtext-scout" type="checkbox" ${config.subtext_scout ? "checked" : ""} />
                        <span>Subtext &amp; Pun Scout</span>
                      </label>
                      <select id="cfg-scout-provider" class="select" aria-label="Scout Provider">
                        ${["deepseek", "gemini", "anthropic", "openai", "openrouter", "local"]
                          .map(
                            (p) =>
                              `<option value="${p}" ${
                                config.scout_provider === p ? "selected" : ""
                              }>Scout: ${p}</option>`
                          )
                          .join("")}
                      </select>
                    </div>

                    <div>
                      <label style="display:flex; align-items:center; gap:0.45rem; cursor:pointer; margin-bottom:0.35rem; font-size:0.84rem;">
                        <input id="cfg-literary-escalation" type="checkbox" ${config.literary_escalation ? "checked" : ""} />
                        <span>Literary Verse Polish</span>
                      </label>
                      <select id="cfg-escalation-provider" class="select" aria-label="Escalation Provider">
                        ${["anthropic", "gemini", "deepseek", "openai", "openrouter", "local"]
                          .map(
                            (p) =>
                              `<option value="${p}" ${
                                config.escalation_provider === p ? "selected" : ""
                              }>Polish: ${p}</option>`
                          )
                          .join("")}
                      </select>
                    </div>

                    <label style="display:flex; align-items:center; gap:0.45rem; cursor:pointer; font-size:0.84rem;">
                      <input id="cfg-tl-notes" type="checkbox" ${config.tl_notes ? "checked" : ""} />
                      <span>Pop-up Translator Notes</span>
                    </label>

                    <label style="display:flex; align-items:center; gap:0.45rem; cursor:pointer; font-size:0.84rem;">
                      <input id="cfg-auto-cover" type="checkbox" ${config.auto_cover ? "checked" : ""} />
                      <span>Auto-Generate Cover</span>
                    </label>
                  </div>

                  <div style="display:flex; flex-direction:column; gap:0.3rem; margin-top:0.2rem;">
                    <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.84rem;">
                      <label for="cfg-lookahead-pct">Next-Chapter Lookahead (%)</label>
                      <span id="cfg-lookahead-pct-val" class="font-mono" style="font-size:0.82rem; color:var(--text-muted, #94a3b8);">${
                        Number(config.lookahead_pct) <= 0 ? "Off (0%)" : `${escapeHtml(String(config.lookahead_pct))}%`
                      }</span>
                    </div>
                    <input
                      id="cfg-lookahead-pct"
                      type="range"
                      min="0"
                      max="25"
                      step="1"
                      value="${escapeHtml(String(config.lookahead_pct ?? 10))}"
                    />
                  </div>
                </div>
              </div>
            </details>
          </div>

          <!-- Right Card: Run & Cost Estimate -->
          <div class="card" style="display:flex; flex-direction:column; gap:1rem;">
            <div>
              <h2 style="margin:0 0 0.5rem; font-size:1.05rem;">Run &amp; Cost Estimate</h2>
              <button class="btn btn-primary" id="btn-factory-book" style="width:100%; padding:0.75rem 1rem; font-size:0.95rem;" ${noBook || busy ? "disabled" : ""}>
                ${launchingAction === "factory_book" ? "Launching..." : "▶ Translate Book (Full Pipeline)"}
              </button>
              <p style="margin:0.45rem 0 0; font-size:0.8rem; color:var(--text-muted, #94a3b8);">
                Automatically slices chapters, builds the Story Bible, translates, and exports EPUB.
              </p>
            </div>

            <div style="padding-top:0.85rem; border-top:1px solid var(--border-color, rgba(148,163,184,0.2));">
              <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; margin-bottom:0.65rem;">
                <div style="display:flex; align-items:center; gap:0.5rem;">
                  <strong style="font-size:0.9rem;">Cost Estimate</strong>
                  <span id="pipeline-estimate-spinner" style="font-size:0.78rem; color:var(--text-muted, #94a3b8);">
                    ${estimateLoading ? "Updating..." : ""}
                  </span>
                </div>
                <button class="btn btn-secondary btn-sm" id="btn-estimate-cost" ${noBook ? "disabled" : ""}>
                  Recalculate
                </button>
              </div>
              <div id="pipeline-estimate-body">
                ${renderCostCardInner()}
              </div>
            </div>

            <details id="cfg-single-steps-details" ${singleStepsOpen ? "open" : ""} style="padding-top:0.75rem; border-top:1px solid var(--border-color, rgba(148,163,184,0.2));">
              <summary style="cursor:pointer; font-size:0.86rem; font-weight:600; color:var(--text-secondary, #cbd5e1);">
                Run Individual Steps
              </summary>
              <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap:0.5rem; margin-top:0.75rem;">
                <button class="btn btn-secondary btn-sm" data-stage-action="ingest" ${noBook || busy ? "disabled" : ""}>
                  ${launchingAction === "ingest" ? "Starting..." : "Prepare / Ingest"}
                </button>
                <button class="btn btn-secondary btn-sm" data-stage-action="bible" ${noBook || busy ? "disabled" : ""}>
                  ${launchingAction === "bible" ? "Starting..." : "Extract Story Bible"}
                </button>
                <button class="btn btn-secondary btn-sm" data-stage-action="translate" ${noBook || busy ? "disabled" : ""}>
                  ${launchingAction === "translate" ? "Starting..." : "Translate (Pass 2)"}
                </button>
                <button class="btn btn-secondary btn-sm" data-stage-action="repair" ${noBook || busy ? "disabled" : ""}>
                  ${launchingAction === "repair" ? "Starting..." : "Repair Defects"}
                </button>
                <button class="btn btn-secondary btn-sm" data-stage-action="audit" ${noBook || busy ? "disabled" : ""}>
                  ${launchingAction === "audit" ? "Starting..." : "Run QA Audit"}
                </button>
                <button class="btn btn-secondary btn-sm" data-stage-action="export" ${noBook || busy ? "disabled" : ""}>
                  ${launchingAction === "export" ? "Starting..." : "Export EPUB + HTML"}
                </button>
              </div>
            </details>
          </div>
        </div>
      </div>
    `;

    bindEvents();
  }

  function bindEvents() {
    container.querySelector("#cfg-advanced-details")?.addEventListener("toggle", (e) => {
      advancedOpen = Boolean(e.currentTarget?.open);
    });
    container.querySelector("#cfg-single-steps-details")?.addEventListener("toggle", (e) => {
      singleStepsOpen = Boolean(e.currentTarget?.open);
    });

    container.querySelector("#pl-append-chapters-btn")?.addEventListener("click", () => {
      if (!selectedSlug) return;
      const title = bookDetail?.en_title || bookDetail?.meta?.en_title || selectedSlug;
      openAppendChaptersModal(selectedSlug, title, async (res) => {
        if (aborted) return;
        if (Number(res?.added_chapters || 0) > 0) {
          await loadBookDetail(selectedSlug);
          renderView();
          runEstimate();
        }
      });
    });

    container.querySelectorAll("[data-quality-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const modeId = btn.getAttribute("data-quality-mode");
        if (!modeId) return;
        applyQualityMode(modeId);
        renderView();
        runEstimate();
      });
    });

    const onProviderChange = (e) => {
      config.provider = e.target.value;
      if (qualityMode === "deluxe") {
        config.scout_provider = config.provider;
        config.escalation_provider = config.provider;
        config.model = config.provider === "anthropic" ? PROVIDER_ANCHOR_MODELS.anthropic : "";
      }
      renderView();
      scheduleEstimate();
    };
    container.querySelector("#cfg-provider")?.addEventListener("change", onProviderChange);

    container.querySelector("#cfg-service-tier")?.addEventListener("change", (e) => {
      config.service_tier = e.target.value;
      qualityMode = "";
      renderView();
      scheduleEstimate();
    });
    const updatePolishBadge = () => {
      const badgeHost = container.querySelector("#cfg-polish-mode-badge");
      if (!badgeHost) return;
      const isPolish = Boolean(
        config.source_lang && config.source_lang !== "auto" && config.source_lang === config.target_lang
      );
      badgeHost.style.display = isPolish ? "block" : "none";
      if (isPolish) {
        badgeHost.innerHTML = `<span class="badge badge-info">Editorial Polish / MTL-Rescue Mode: ${escapeHtml(
          String(config.source_lang).toUpperCase()
        )} &rarr; ${escapeHtml(String(config.target_lang).toUpperCase())}</span>`;
      }
    };
    container.querySelector("#cfg-source-lang")?.addEventListener("change", (e) => {
      config.source_lang = e.target.value || "auto";
      updatePolishBadge();
    });
    container.querySelector("#cfg-target-lang")?.addEventListener("change", (e) => {
      config.target_lang = e.target.value || "en";
      updatePolishBadge();
    });
    container.querySelector("#cfg-model")?.addEventListener("input", (e) => {
      config.model = e.target.value;
      scheduleEstimate();
    });
    container.querySelector("#cfg-anchor-model")?.addEventListener("input", (e) => {
      config.anchor_model = e.target.value;
      scheduleEstimate();
    });
    container.querySelector("#cfg-workers")?.addEventListener("input", (e) => {
      config.workers = Number(e.target.value) || 6;
    });
    container.querySelector("#cfg-max-retries")?.addEventListener("input", (e) => {
      config.max_retries = Math.max(0, Number(e.target.value) || 0);
    });
    container.querySelector("#cfg-slice")?.addEventListener("input", (e) => {
      config.slice = e.target.value;
    });
    container.querySelector("#cfg-max-cost")?.addEventListener("input", (e) => {
      config.max_cost = String(e.target.value || "").trim();
    });
    container.querySelector("#cfg-glossary-pack")?.addEventListener("change", (e) => {
      config.glossary_pack = e.target.value || "";
    });
    container.querySelector("#cfg-style-profile")?.addEventListener("change", (e) => {
      config.style_profile = e.target.value || "";
      renderView();
    });

    container.querySelector("#cfg-batch")?.addEventListener("change", (e) => {
      config.batch = e.target.checked;
      qualityMode = "";
      renderView();
      scheduleEstimate();
    });
    container.querySelector("#cfg-paragraph-surgery")?.addEventListener("change", (e) => {
      config.paragraph_surgery = e.target.checked;
      qualityMode = "";
      renderView();
    });

    container.querySelector("#cfg-subtext-scout")?.addEventListener("change", (e) => {
      config.subtext_scout = e.target.checked;
      qualityMode = "";
      renderView();
      scheduleEstimate();
    });
    container.querySelector("#cfg-scout-provider")?.addEventListener("change", (e) => {
      config.scout_provider = e.target.value;
    });

    container.querySelector("#cfg-literary-escalation")?.addEventListener("change", (e) => {
      config.literary_escalation = e.target.checked;
      qualityMode = "";
      renderView();
      scheduleEstimate();
    });
    container.querySelector("#cfg-escalation-provider")?.addEventListener("change", (e) => {
      config.escalation_provider = e.target.value;
    });

    container.querySelector("#cfg-tl-notes")?.addEventListener("change", (e) => {
      config.tl_notes = e.target.checked;
      qualityMode = "";
      renderView();
    });
    container.querySelector("#cfg-auto-cover")?.addEventListener("change", (e) => {
      config.auto_cover = e.target.checked;
    });
    container.querySelector("#cfg-lookahead-pct")?.addEventListener("input", (e) => {
      const val = Math.max(0, Math.min(25, Number(e.target.value) || 0));
      config.lookahead_pct = val;
      const labelEl = container.querySelector("#cfg-lookahead-pct-val");
      if (labelEl) {
        labelEl.textContent = val <= 0 ? "Off (0%)" : `${val}%`;
      }
    });

    container.querySelector("#btn-estimate-cost")?.addEventListener("click", () => {
      runEstimate();
    });

    container.querySelectorAll("[data-stage-action]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const type = btn.getAttribute("data-stage-action");
        if (!selectedSlug) {
          showToast("Select a book first.", "warning");
          return;
        }
        const options = getJobOptionsPayload();
        if (type === "repair") {
          options.repair_critical = true;
        }
        launchJob(type, {
          type,
          slug: selectedSlug,
          ...options,
        });
      });
    });

    container.querySelector("#btn-factory-book")?.addEventListener("click", () => {
      if (!selectedSlug) {
        showToast("Select a book first.", "warning");
        return;
      }
      launchJob("factory_book", {
        type: "factory",
        slug: selectedSlug,
        ...getJobOptionsPayload(),
      });
    });
  }

  const onContainerToggle = (e) => {
    if (e.target?.id === "cfg-compare-details") {
      compareOpen = Boolean(e.target.open);
    }
  };
  container.addEventListener("toggle", onContainerToggle, true);

  // Initial load: fetch books and default studio settings in parallel
  container.innerHTML = `<div class="card">Loading pipeline studio...</div>`;

  try {
    const [booksRes, settingsRes, langsRes, packsRes, profilesRes] = await Promise.all([
      apiGet("/api/books").catch(() => []),
      apiGet("/api/settings/providers").catch(() => null),
      apiGet("/api/languages").catch(() => null),
      apiGet("/api/glossary-packs").catch(() => ({ packs: [] })),
      apiGet("/api/profiles").catch(() => ({ profiles: [] })),
    ]);
    if (aborted) {
      container.removeEventListener("toggle", onContainerToggle, true);
      return null;
    }

    books = extractBooksList(booksRes);
    glossaryPacks = Array.isArray(packsRes?.packs) ? packsRes.packs : [];
    styleProfiles = Array.isArray(profilesRes)
      ? profilesRes
      : Array.isArray(profilesRes?.profiles)
      ? profilesRes.profiles
      : Array.isArray(profilesRes?.items)
      ? profilesRes.items
      : [];
    if (langsRes && typeof langsRes === "object") {
      if (Array.isArray(langsRes.source_languages) && langsRes.source_languages.length > 0) {
        sourceLanguages = langsRes.source_languages;
      }
      if (Array.isArray(langsRes.target_languages) && langsRes.target_languages.length > 0) {
        targetLanguages = langsRes.target_languages;
      }
    }

    if (settingsRes && typeof settingsRes === "object") {
      const def = settingsRes.defaults || settingsRes;
      if (def.default_provider && PROVIDER_DEFAULT_MODELS[def.default_provider]) {
        config.provider = def.default_provider;
      }
      if (def.default_service_tier === "standard" || def.default_service_tier === "flex") {
        config.service_tier = def.default_service_tier;
      }
      if (def.lookahead_pct !== undefined && def.lookahead_pct !== null) {
        const pct = Number(def.lookahead_pct);
        if (Number.isFinite(pct)) {
          config.lookahead_pct = Math.max(0, Math.min(25, pct));
        }
      }
    }

    if (!selectedSlug && books.length > 0) {
      selectedSlug = books[0].slug || "";
      if (selectedSlug) setStoreSelectedSlug(selectedSlug);
    }

    if (selectedSlug) {
      await loadBookDetail(selectedSlug);
    }
    if (aborted) {
      container.removeEventListener("toggle", onContainerToggle, true);
      return null;
    }

    renderView();
    if (selectedSlug) {
      runEstimate();
    }
  } catch (err) {
    if (!aborted) {
      container.innerHTML = `
        <div class="card">
          <h2>Pipeline Studio</h2>
          <p style="color:#f87171;">Failed to initialize pipeline view: ${escapeHtml(err?.message || err)}</p>
        </div>
      `;
    }
  }

  return () => {
    aborted = true;
    container.removeEventListener("toggle", onContainerToggle, true);
    if (estimateTimer) {
      clearTimeout(estimateTimer);
      estimateTimer = null;
    }
  };
}
