/**
 * LoreLock Studio v3.0 — Shared Reactive Store
 */

import { apiGet } from "./api.js";

const SELECTED_SLUG_KEY = "lorelock.selectedSlug";

function readPersistedSlug() {
  try {
    return window.localStorage.getItem(SELECTED_SLUG_KEY) || "";
  } catch {
    return "";
  }
}

function writePersistedSlug(slug) {
  try {
    if (slug) {
      window.localStorage.setItem(SELECTED_SLUG_KEY, slug);
    } else {
      window.localStorage.removeItem(SELECTED_SLUG_KEY);
    }
  } catch {
    // Ignore storage errors in restricted contexts.
  }
}

const state = {
  dashboard: null,
  jobs: [],
  selectedSlug: readPersistedSlug(),
  health: { status: "unknown", ok: false },
};

const listeners = new Set();

function notify() {
  const snapshot = getState();
  for (const fn of listeners) {
    try {
      fn(snapshot);
    } catch (err) {
      console.error("Store subscriber error:", err);
    }
  }
}

function extractBookSlugs(dashboard) {
  if (!dashboard) return [];
  const books = dashboard.books;
  if (Array.isArray(books)) {
    return books.map((b) => b?.slug || b?.meta?.slug).filter(Boolean);
  }
  if (books && typeof books === "object") {
    return Object.entries(books)
      .map(([key, rec]) => rec?.slug || rec?.meta?.slug || key)
      .filter(Boolean);
  }
  return [];
}

function getState() {
  return {
    dashboard: state.dashboard,
    jobs: state.jobs,
    selectedSlug: state.selectedSlug,
    health: state.health,
  };
}

function setState(patch) {
  if (!patch || typeof patch !== "object") return;
  Object.assign(state, patch);
  notify();
}

function subscribe(fn) {
  if (typeof fn !== "function") return () => {};
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function getSelectedSlug() {
  return state.selectedSlug || "";
}

function setSelectedSlug(slug) {
  const next = slug ? String(slug).trim() : "";
  if (state.selectedSlug === next) return;
  state.selectedSlug = next;
  writePersistedSlug(next);
  notify();
}

async function refreshDashboard() {
  const data = await apiGet("/api/dashboard");
  const slugs = extractBookSlugs(data);
  let nextSlug = state.selectedSlug;

  if (slugs.length === 0 && nextSlug) {
    nextSlug = "";
    writePersistedSlug("");
  } else if (slugs.length > 0 && (!nextSlug || !slugs.includes(nextSlug))) {
    const booksList = Array.isArray(data.books)
      ? data.books
      : Object.entries(data.books || {}).map(([k, v]) => ({ slug: k, ...v }));
    const completed = booksList.find((b) => b?.status === "COMPLETED");
    nextSlug =
      completed?.slug ||
      completed?.meta?.slug ||
      slugs[0];
    writePersistedSlug(nextSlug);
  }

  state.dashboard = data;
  state.selectedSlug = nextSlug;
  state.health = { ...(state.health || {}), ok: true, status: "ok" };
  notify();
  return data;
}

async function refreshJobs() {
  const data = await apiGet("/api/jobs");
  const list = Array.isArray(data) ? data : Array.isArray(data?.jobs) ? data.jobs : [];
  state.jobs = list;
  notify();
  return list;
}

async function refreshHealth() {
  try {
    const data = await apiGet("/api/health");
    state.health = { ...(data || {}), ok: true };
  } catch (err) {
    state.health = { ok: false, status: "offline", error: err.message };
  }
  notify();
  return state.health;
}

export const store = {
  getState,
  setState,
  subscribe,
  refreshDashboard,
  refreshJobs,
  refreshHealth,
  getSelectedSlug,
  setSelectedSlug,
};
