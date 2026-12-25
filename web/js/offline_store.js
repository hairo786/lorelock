/**
 * LoreLock Studio v1.5 — IndexedDB Offline Book Store (`lorelock-offline-v1`)
 *
 * Stores translated books and chapters locally in IndexedDB for offline mobile PWA reading.
 * Gracefully degrades to empty/false when IndexedDB is unavailable or blocked.
 */

const DB_NAME = "lorelock-offline-v1";
const DB_VERSION = 1;
const STORE_BOOKS = "books";
const STORE_CHAPTERS = "chapters";

let dbPromise = null;

function hasIndexedDb() {
  try {
    return typeof indexedDB !== "undefined" && indexedDB !== null;
  } catch {
    return false;
  }
}

function openOfflineDb() {
  if (!hasIndexedDb()) return Promise.resolve(null);
  if (dbPromise) return dbPromise;

  dbPromise = new Promise((resolve) => {
    try {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = (event) => {
        const db = event.target.result;
        if (!db.objectStoreNames.contains(STORE_BOOKS)) {
          db.createObjectStore(STORE_BOOKS, { keyPath: "slug" });
        }
        if (!db.objectStoreNames.contains(STORE_CHAPTERS)) {
          const chStore = db.createObjectStore(STORE_CHAPTERS, { keyPath: "key" });
          chStore.createIndex("by_slug", "slug", { unique: false });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => {
        dbPromise = null;
        resolve(null);
      };
    } catch {
      dbPromise = null;
      resolve(null);
    }
  });

  return dbPromise;
}

function chapterKey(slug, idx) {
  return `${String(slug)}::${Number(idx)}`;
}

/**
 * Save a book's metadata and translated chapters to IndexedDB for offline reading.
 * @param {string} slug
 * @param {object} bookMeta
 * @param {Array<object>} chapters
 * @returns {Promise<{ ok: boolean, slug: string, chapters_saved: number }>}
 */
export async function saveBookOffline(slug, bookMeta = {}, chapters = []) {
  const cleanSlug = String(slug || "").trim();
  if (!cleanSlug) return { ok: false, slug: "", chapters_saved: 0 };

  const db = await openOfflineDb();
  if (!db) return { ok: false, slug: cleanSlug, chapters_saved: 0 };

  const normalizedChapters = Array.isArray(chapters)
    ? chapters
        .filter((c) => c && Number.isFinite(Number(c.index)))
        .map((c) => ({ ...c, index: Number(c.index) }))
        .sort((a, b) => a.index - b.index)
    : [];

  const meta = bookMeta && typeof bookMeta === "object" ? bookMeta : {};
  const bookRecord = {
    slug: cleanSlug,
    title: String(meta.en_title || meta.title || meta.meta?.en_title || cleanSlug),
    zh_title: String(meta.zh_title || meta.meta?.zh_title || ""),
    author: String(meta.author || meta.meta?.author || ""),
    genre: String(meta.genre || meta.meta?.genre || ""),
    source_lang: String(meta.source_lang || meta.meta?.source_lang || "zh"),
    target_lang: String(meta.target_lang || meta.meta?.target_lang || "en"),
    chapter_count: normalizedChapters.length,
    saved_at: new Date().toISOString(),
    meta,
  };

  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_BOOKS, STORE_CHAPTERS], "readwrite");
      const bookStore = tx.objectStore(STORE_BOOKS);
      const chStore = tx.objectStore(STORE_CHAPTERS);

      bookStore.put(bookRecord);

      // Remove stale chapters for this slug before inserting fresh ones
      const idx = chStore.index("by_slug");
      const cursorReq = idx.openCursor(IDBKeyRange.only(cleanSlug));
      cursorReq.onsuccess = (ev) => {
        const cursor = ev.target.result;
        if (cursor) {
          cursor.delete();
          cursor.continue();
        } else {
          for (const ch of normalizedChapters) {
            chStore.put({
              key: chapterKey(cleanSlug, ch.index),
              slug: cleanSlug,
              index: ch.index,
              chapter: ch,
            });
          }
        }
      };

      tx.oncomplete = () =>
        resolve({ ok: true, slug: cleanSlug, chapters_saved: normalizedChapters.length });
      tx.onerror = () => resolve({ ok: false, slug: cleanSlug, chapters_saved: 0 });
      tx.onabort = () => resolve({ ok: false, slug: cleanSlug, chapters_saved: 0 });
    } catch {
      resolve({ ok: false, slug: cleanSlug, chapters_saved: 0 });
    }
  });
}

/**
 * Retrieve a cached book record and all of its chapters from IndexedDB.
 * @param {string} slug
 * @returns {Promise<{ slug: string, meta: object, chapters: Array<object>, saved_at: string } | null>}
 */
export async function getOfflineBook(slug) {
  const cleanSlug = String(slug || "").trim();
  if (!cleanSlug) return null;

  const db = await openOfflineDb();
  if (!db) return null;

  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_BOOKS, STORE_CHAPTERS], "readonly");
      const bookStore = tx.objectStore(STORE_BOOKS);
      const chStore = tx.objectStore(STORE_CHAPTERS);

      let bookRecord = null;
      const chapters = [];

      const bookReq = bookStore.get(cleanSlug);
      bookReq.onsuccess = () => {
        bookRecord = bookReq.result || null;
      };

      const chIdx = chStore.index("by_slug");
      const cursorReq = chIdx.openCursor(IDBKeyRange.only(cleanSlug));
      cursorReq.onsuccess = (ev) => {
        const cursor = ev.target.result;
        if (cursor) {
          if (cursor.value && cursor.value.chapter) {
            chapters.push(cursor.value.chapter);
          }
          cursor.continue();
        }
      };

      tx.oncomplete = () => {
        if (!bookRecord && chapters.length === 0) {
          resolve(null);
          return;
        }
        chapters.sort((a, b) => Number(a.index) - Number(b.index));
        resolve({
          ...(bookRecord || { slug: cleanSlug, title: cleanSlug, meta: {} }),
          chapters,
        });
      };
      tx.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

/**
 * Retrieve a single cached chapter from IndexedDB.
 * @param {string} slug
 * @param {number|string} idx
 * @returns {Promise<object | null>}
 */
export async function getOfflineChapter(slug, idx) {
  const cleanSlug = String(slug || "").trim();
  const numIdx = Number(idx);
  if (!cleanSlug || !Number.isFinite(numIdx)) return null;

  const db = await openOfflineDb();
  if (!db) return null;

  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_CHAPTERS], "readonly");
      const req = tx.objectStore(STORE_CHAPTERS).get(chapterKey(cleanSlug, numIdx));
      req.onsuccess = () => resolve(req.result?.chapter || null);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

/**
 * List all books currently saved in offline storage.
 * @returns {Promise<Array<object>>}
 */
export async function listOfflineBooks() {
  const db = await openOfflineDb();
  if (!db) return [];

  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_BOOKS], "readonly");
      const req = tx.objectStore(STORE_BOOKS).getAll();
      req.onsuccess = () => {
        const list = Array.isArray(req.result) ? req.result : [];
        list.sort((a, b) => String(b?.saved_at || "").localeCompare(String(a?.saved_at || "")));
        resolve(list);
      };
      req.onerror = () => resolve([]);
    } catch {
      resolve([]);
    }
  });
}

/**
 * Delete a book and all its cached chapters from IndexedDB.
 * @param {string} slug
 * @returns {Promise<boolean>}
 */
export async function removeOfflineBook(slug) {
  const cleanSlug = String(slug || "").trim();
  if (!cleanSlug) return false;

  const db = await openOfflineDb();
  if (!db) return false;

  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_BOOKS, STORE_CHAPTERS], "readwrite");
      tx.objectStore(STORE_BOOKS).delete(cleanSlug);
      const chIdx = tx.objectStore(STORE_CHAPTERS).index("by_slug");
      const cursorReq = chIdx.openCursor(IDBKeyRange.only(cleanSlug));
      cursorReq.onsuccess = (ev) => {
        const cursor = ev.target.result;
        if (cursor) {
          cursor.delete();
          cursor.continue();
        }
      };
      tx.oncomplete = () => resolve(true);
      tx.onerror = () => resolve(false);
    } catch {
      resolve(false);
    }
  });
}

/**
 * Check whether a book is cached offline in IndexedDB.
 * @param {string} slug
 * @returns {Promise<boolean>}
 */
export async function isBookOffline(slug) {
  const cleanSlug = String(slug || "").trim();
  if (!cleanSlug) return false;

  const db = await openOfflineDb();
  if (!db) return false;

  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_BOOKS], "readonly");
      const req = tx.objectStore(STORE_BOOKS).getKey(cleanSlug);
      req.onsuccess = () => resolve(Boolean(req.result));
      req.onerror = () => resolve(false);
    } catch {
      resolve(false);
    }
  });
}

/**
 * Wipe all offline cached books and chapters from IndexedDB (e.g. on sign-out).
 * @returns {Promise<boolean>}
 */
export async function clearAllOfflineBooks() {
  const db = await openOfflineDb();
  if (!db) return false;

  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_BOOKS, STORE_CHAPTERS], "readwrite");
      tx.objectStore(STORE_BOOKS).clear();
      tx.objectStore(STORE_CHAPTERS).clear();
      tx.oncomplete = () => resolve(true);
      tx.onerror = () => resolve(false);
      tx.onabort = () => resolve(false);
    } catch {
      resolve(false);
    }
  });
}
