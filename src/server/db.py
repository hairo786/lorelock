"""SQLite WAL database engine, FTS5 search, OCC revision history, comments, and offline queue."""

from __future__ import annotations

import html
import json
import os
import re
import sqlite3
import tempfile
import threading
import uuid
import weakref
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

try:
    from .store import ConflictError, SLUG_RE, resolve_contained_path, validate_slug
except ImportError:
    from store import ConflictError, SLUG_RE, resolve_contained_path, validate_slug  # type: ignore[no-redef]

_CHAPTER_HEADER_RE = re.compile(
    r"^##\s+Chapter\s+(\d+)(?:\s*[:：—–\-]\s*(.*)|\s*)$",
    re.IGNORECASE,
)
_FTS_TOKEN_RE = re.compile(r"[\w]+", flags=re.UNICODE)


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_en_title(translation: str) -> str:
    """Extract English chapter subtitle from an opening '## Chapter N: Title' header."""
    for line in (translation or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _CHAPTER_HEADER_RE.match(stripped)
        if match:
            return (match.group(2) or "").strip()
        break
    return ""


def _sanitize_fts_query(query: str) -> str:
    """Convert arbitrary user input into a crash-proof FTS5 MATCH expression."""
    tokens = _FTS_TOKEN_RE.findall(str(query or ""))
    if not tokens:
        return ""
    return " ".join(f'"{token}"' for token in tokens)


class VersionConflictError(ConflictError):
    """Raised when an optimistic concurrency control (OCC) chapter save sees a stale version."""

    def __init__(
        self,
        message: str = "Chapter version conflict.",
        *,
        current_version: int,
        current_translation: str,
        updated_by: str = "",
        updated_at: str = "",
    ) -> None:
        super().__init__(message)
        self.current_version = int(current_version)
        self.current_translation = str(current_translation)
        self.updated_by = str(updated_by)
        self.updated_at = str(updated_at)


class _PooledConnection:
    """Weak-referenceable SQLite connection wrapper closed cleanly on `close()` or GC."""

    __slots__ = ("conn", "closed", "__weakref__")

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.closed = False

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __del__(self) -> None:
        self.close()


class LoreLockDB:
    """Thread-safe SQLite WAL database for books, chapters, revisions, comments, FTS5, and offline jobs."""

    def __init__(
        self,
        root_dir: Path | str,
        *,
        pool_connections: bool | None = None,
    ) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.work_dir = resolve_contained_path(self.root_dir, "work")
        self.db_path = resolve_contained_path(self.work_dir, "lorelock.db")
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._pool_lock = threading.Lock()
        self._pooled_conns: weakref.WeakSet[_PooledConnection] = weakref.WeakSet()
        if pool_connections is None:
            # On Windows, an open SQLite handle blocks TemporaryDirectory cleanup (WinError 32)
            # for callers/tests that don't invoke `db.close()`. Keep pooling enabled for all
            # non-temp workspaces on Windows and everywhere on POSIX (or when opted in explicitly).
            self._pool_enabled = not (os.name == "nt" and self._is_under_tempdir(self.db_path))
        else:
            self._pool_enabled = bool(pool_connections)
        self._init_schema()

    @staticmethod
    def _is_under_tempdir(path: Path) -> bool:
        """Return True if `path` resides inside the OS temporary directory."""
        try:
            temp_root = os.path.normcase(str(Path(tempfile.gettempdir()).resolve()))
            target = os.path.normcase(str(path.resolve()))
            return os.path.commonpath([temp_root, target]) == temp_root
        except (OSError, ValueError):
            return False

    def _open_read_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA query_only=ON;")
        return conn

    def _open_write_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=5.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _register_pooled(self, conn: sqlite3.Connection) -> _PooledConnection:
        entry = _PooledConnection(conn)
        with self._pool_lock:
            self._pooled_conns.add(entry)
        return entry

    @contextmanager
    def _read_conn(self) -> Iterator[sqlite3.Connection]:
        """Yield a read-only WAL connection without acquiring the write RLock."""
        if not self._pool_enabled:
            conn = self._open_read_connection()
            try:
                yield conn
            finally:
                conn.close()
            return

        entry: _PooledConnection | None = getattr(self._local, "read_entry", None)
        if entry is None or entry.closed:
            entry = self._register_pooled(self._open_read_connection())
            self._local.read_entry = entry
        try:
            yield entry.conn
        except (sqlite3.ProgrammingError, sqlite3.DatabaseError):
            entry.close()
            if getattr(self._local, "read_entry", None) is entry:
                self._local.read_entry = None
            raise

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Yield a write connection inside the instance RLock, committing on outermost exit."""
        with self._lock:
            depth = int(getattr(self._local, "tx_depth", 0))
            if not self._pool_enabled:
                if depth > 0:
                    active_conn = getattr(self._local, "active_tx_conn", None)
                    if active_conn is not None:
                        self._local.tx_depth = depth + 1
                        try:
                            yield active_conn
                        finally:
                            self._local.tx_depth = depth
                        return
                conn = self._open_write_connection()
                self._local.active_tx_conn = conn
                self._local.tx_depth = depth + 1
                try:
                    yield conn
                    conn.commit()
                except BaseException:
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
                    raise
                finally:
                    self._local.tx_depth = depth
                    self._local.active_tx_conn = None
                    conn.close()
                return

            entry: _PooledConnection | None = getattr(self._local, "write_entry", None)
            if entry is None or entry.closed:
                entry = self._register_pooled(self._open_write_connection())
                self._local.write_entry = entry
            self._local.tx_depth = depth + 1
            try:
                yield entry.conn
                if depth == 0:
                    entry.conn.commit()
            except BaseException:
                if depth == 0:
                    try:
                        entry.conn.rollback()
                    except sqlite3.Error:
                        entry.close()
                        if getattr(self._local, "write_entry", None) is entry:
                            self._local.write_entry = None
                raise
            finally:
                self._local.tx_depth = depth

    def _init_schema(self) -> None:
        """Create tables, external-content FTS5 virtual table, sync triggers, and indexes if missing."""
        with self._transaction() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS books (
                    slug TEXT PRIMARY KEY,
                    metadata_json TEXT,
                    source_lang TEXT,
                    target_lang TEXT,
                    workspace_id TEXT DEFAULT 'default',
                    updated_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chapters (
                    slug TEXT,
                    chapter_index INTEGER,
                    raw_title TEXT,
                    en_title TEXT,
                    raw_text TEXT,
                    translation TEXT,
                    qa_status TEXT,
                    qa_issues_json TEXT,
                    version INTEGER NOT NULL DEFAULT 1,
                    updated_by TEXT DEFAULT '',
                    updated_at TEXT,
                    PRIMARY KEY (slug, chapter_index)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chapter_revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT,
                    chapter_index INTEGER,
                    version INTEGER,
                    translation TEXT,
                    editor TEXT,
                    comment TEXT,
                    created_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chapter_comments (
                    id TEXT PRIMARY KEY,
                    slug TEXT,
                    chapter_index INTEGER,
                    paragraph_index INTEGER DEFAULT 0,
                    author TEXT,
                    body TEXT,
                    resolved INTEGER DEFAULT 0,
                    created_at TEXT,
                    updated_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS offline_queue (
                    id TEXT PRIMARY KEY,
                    job_type TEXT,
                    slug TEXT,
                    options_json TEXT,
                    status TEXT DEFAULT 'queued',
                    attempts INTEGER DEFAULT 0,
                    last_error TEXT DEFAULT '',
                    created_at TEXT,
                    updated_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_chapter_revisions_lookup
                    ON chapter_revisions (slug, chapter_index, version DESC, id DESC)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_chapter_comments_lookup
                    ON chapter_comments (slug, chapter_index, paragraph_index ASC, created_at ASC)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_offline_queue_status
                    ON offline_queue (status, created_at ASC)
                """
            )

            fts_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'chapters_fts'"
            ).fetchone()
            existing_fts_sql = str(fts_row[0] or "") if fts_row is not None else ""
            normalized_fts_sql = existing_fts_sql.lower().replace(" ", "")
            is_external_content = (
                "content='chapters'" in normalized_fts_sql
                or 'content="chapters"' in normalized_fts_sql
            )

            needs_rebuild = False
            if fts_row is not None and not is_external_content:
                conn.execute("DROP TRIGGER IF EXISTS trg_chapters_fts_insert")
                conn.execute("DROP TRIGGER IF EXISTS trg_chapters_fts_update")
                conn.execute("DROP TRIGGER IF EXISTS trg_chapters_fts_delete")
                conn.execute("DROP TABLE IF EXISTS chapters_fts")
                needs_rebuild = True
            elif fts_row is None:
                has_chapters = (
                    conn.execute("SELECT 1 FROM chapters LIMIT 1").fetchone() is not None
                )
                if has_chapters:
                    needs_rebuild = True

            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts USING fts5(
                    slug,
                    chapter_index UNINDEXED,
                    en_title,
                    translation,
                    content='chapters',
                    content_rowid='rowid'
                )
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_chapters_fts_insert
                AFTER INSERT ON chapters
                BEGIN
                    INSERT INTO chapters_fts(rowid, slug, chapter_index, en_title, translation)
                    VALUES (
                        NEW.rowid,
                        NEW.slug,
                        NEW.chapter_index,
                        COALESCE(NEW.en_title, ''),
                        COALESCE(NEW.translation, '')
                    );
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_chapters_fts_update
                AFTER UPDATE ON chapters
                WHEN OLD.rowid != NEW.rowid
                  OR OLD.slug IS NOT NEW.slug
                  OR OLD.chapter_index IS NOT NEW.chapter_index
                  OR COALESCE(OLD.en_title, '') != COALESCE(NEW.en_title, '')
                  OR COALESCE(OLD.translation, '') != COALESCE(NEW.translation, '')
                BEGIN
                    INSERT INTO chapters_fts(chapters_fts, rowid, slug, chapter_index, en_title, translation)
                    VALUES (
                        'delete',
                        OLD.rowid,
                        OLD.slug,
                        OLD.chapter_index,
                        COALESCE(OLD.en_title, ''),
                        COALESCE(OLD.translation, '')
                    );
                    INSERT INTO chapters_fts(rowid, slug, chapter_index, en_title, translation)
                    VALUES (
                        NEW.rowid,
                        NEW.slug,
                        NEW.chapter_index,
                        COALESCE(NEW.en_title, ''),
                        COALESCE(NEW.translation, '')
                    );
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_chapters_fts_delete
                AFTER DELETE ON chapters
                BEGIN
                    INSERT INTO chapters_fts(chapters_fts, rowid, slug, chapter_index, en_title, translation)
                    VALUES (
                        'delete',
                        OLD.rowid,
                        OLD.slug,
                        OLD.chapter_index,
                        COALESCE(OLD.en_title, ''),
                        COALESCE(OLD.translation, '')
                    );
                END
                """
            )
            if needs_rebuild:
                conn.execute("INSERT INTO chapters_fts(chapters_fts) VALUES('rebuild')")

    def close(self) -> None:
        """Close all cached thread-local SQLite connections cleanly."""
        with self._lock:
            with self._pool_lock:
                entries = list(self._pooled_conns)
                self._pooled_conns.clear()
            for entry in entries:
                entry.close()
            for attr in ("read_entry", "write_entry"):
                if hasattr(self._local, attr):
                    delattr(self._local, attr)

    def __enter__(self) -> LoreLockDB:
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    @staticmethod
    def _row_to_chapter(row: sqlite3.Row) -> dict[str, Any]:
        """Serialize a `chapters` row to a JSON-safe dict."""
        try:
            qa_issues = json.loads(row["qa_issues_json"] or "[]")
            if not isinstance(qa_issues, list):
                qa_issues = []
        except (TypeError, json.JSONDecodeError):
            qa_issues = []
        return {
            "slug": str(row["slug"]),
            "chapter_index": int(row["chapter_index"]),
            "raw_title": str(row["raw_title"] or ""),
            "en_title": str(row["en_title"] or ""),
            "raw_text": str(row["raw_text"] or ""),
            "translation": str(row["translation"] or ""),
            "qa_status": str(row["qa_status"] or ""),
            "qa_issues": qa_issues,
            "version": int(row["version"]),
            "updated_by": str(row["updated_by"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    @staticmethod
    def _row_to_revision(row: sqlite3.Row) -> dict[str, Any]:
        """Serialize a `chapter_revisions` row to a JSON-safe dict."""
        return {
            "id": int(row["id"]),
            "slug": str(row["slug"]),
            "chapter_index": int(row["chapter_index"]),
            "version": int(row["version"]),
            "translation": str(row["translation"] or ""),
            "editor": str(row["editor"] or ""),
            "comment": str(row["comment"] or ""),
            "created_at": str(row["created_at"] or ""),
        }

    @staticmethod
    def _row_to_comment(row: sqlite3.Row) -> dict[str, Any]:
        """Serialize a `chapter_comments` row to a JSON-safe dict."""
        return {
            "id": str(row["id"]),
            "slug": str(row["slug"]),
            "chapter_index": int(row["chapter_index"]),
            "paragraph_index": int(row["paragraph_index"] or 0),
            "author": str(row["author"] or ""),
            "body": str(row["body"] or ""),
            "resolved": bool(row["resolved"]),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    @staticmethod
    def _row_to_offline_job(row: sqlite3.Row) -> dict[str, Any]:
        """Serialize an `offline_queue` row to a JSON-safe dict."""
        try:
            options = json.loads(row["options_json"] or "{}")
            if not isinstance(options, dict):
                options = {}
        except (TypeError, json.JSONDecodeError):
            options = {}
        return {
            "id": str(row["id"]),
            "job_type": str(row["job_type"]),
            "slug": row["slug"],
            "options": options,
            "status": str(row["status"] or "queued"),
            "attempts": int(row["attempts"] or 0),
            "last_error": str(row["last_error"] or ""),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def status(self) -> dict[str, Any]:
        """Return SQLite file metrics, WAL status, and row counts across all core tables."""
        with self._read_conn() as conn:
            jm_row = conn.execute("PRAGMA journal_mode;").fetchone()
            journal_mode = str(jm_row[0]).lower() if jm_row else ""
            counts = {
                "books": int(conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]),
                "chapters": int(conn.execute("SELECT COUNT(*) FROM chapters").fetchone()[0]),
                "revisions": int(conn.execute("SELECT COUNT(*) FROM chapter_revisions").fetchone()[0]),
                "comments": int(conn.execute("SELECT COUNT(*) FROM chapter_comments").fetchone()[0]),
                "offline_queue": int(conn.execute("SELECT COUNT(*) FROM offline_queue").fetchone()[0]),
            }
        size_bytes = self.db_path.stat().st_size if self.db_path.is_file() else 0
        return {
            "db_path": str(self.db_path),
            "size_bytes": size_bytes,
            "journal_mode": journal_mode,
            "wal_active": journal_mode == "wal",
            "counts": counts,
        }

    @staticmethod
    def _read_json_file(path: Path) -> Any:
        """Read JSON from `path` if present, returning None on missing or malformed files."""
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def sync_from_workspace(self, root_dir: Path | None = None) -> dict[str, int]:
        """Idempotently import `catalog.json` and `work/<slug>/{translated,chapters}.json` into SQLite."""
        ws_root = Path(root_dir).resolve() if root_dir is not None else self.root_dir
        ws_work = resolve_contained_path(ws_root, "work")

        catalog_by_slug: dict[str, dict[str, Any]] = {}
        raw_catalog = self._read_json_file(ws_root / "catalog.json")
        catalog_items = (
            raw_catalog.get("books", [])
            if isinstance(raw_catalog, dict)
            else raw_catalog
        )
        if isinstance(catalog_items, list):
            for item in catalog_items:
                if not isinstance(item, dict):
                    continue
                raw_slug = str(item.get("slug", "")).strip()
                if not raw_slug or not SLUG_RE.match(raw_slug):
                    continue
                catalog_by_slug[raw_slug] = dict(item)

        discovered_slugs: set[str] = set(catalog_by_slug.keys())
        if ws_work.is_dir():
            for child in ws_work.iterdir():
                if child.is_dir() and SLUG_RE.match(child.name):
                    discovered_slugs.add(child.name)

        now = _utc_now_iso()
        books_synced = 0
        chapters_synced = 0
        valid_discovered_slugs: set[str] = set()

        with self._transaction() as conn:
            for slug in sorted(discovered_slugs):
                valid_slug = validate_slug(slug)
                valid_discovered_slugs.add(valid_slug)
                book_work = resolve_contained_path(ws_work, valid_slug)

                cat_entry = dict(catalog_by_slug.get(valid_slug, {}))
                raw_chapters_data = self._read_json_file(book_work / "chapters.json")
                raw_translated_data = self._read_json_file(book_work / "translated.json")

                raw_list = (
                    raw_chapters_data.get("chapters", [])
                    if isinstance(raw_chapters_data, dict)
                    else raw_chapters_data
                )
                raw_by_idx: dict[int, dict[str, Any]] = {}
                if isinstance(raw_list, list):
                    for ch in raw_list:
                        if isinstance(ch, dict) and "index" in ch:
                            try:
                                raw_by_idx[int(ch["index"])] = ch
                            except (TypeError, ValueError):
                                continue

                tr_meta: dict[str, Any] = {}
                tr_list: Any = None
                if isinstance(raw_translated_data, dict):
                    if isinstance(raw_translated_data.get("metadata"), dict):
                        tr_meta = dict(raw_translated_data["metadata"])
                    tr_list = raw_translated_data.get("chapters", [])
                elif isinstance(raw_translated_data, list):
                    tr_list = raw_translated_data

                tr_by_idx: dict[int, dict[str, Any]] = {}
                if isinstance(tr_list, list):
                    for ch in tr_list:
                        if isinstance(ch, dict) and "index" in ch:
                            try:
                                tr_by_idx[int(ch["index"])] = ch
                            except (TypeError, ValueError):
                                continue

                merged_meta = {**tr_meta, **cat_entry, "slug": valid_slug}
                source_lang = str(
                    cat_entry.get("source_lang") or tr_meta.get("source_lang") or "zh"
                ).strip() or "zh"
                target_lang = str(
                    cat_entry.get("target_lang") or tr_meta.get("target_lang") or "en"
                ).strip() or "en"
                workspace_id = str(cat_entry.get("workspace_id") or "default").strip() or "default"

                conn.execute(
                    """
                    INSERT INTO books (slug, metadata_json, source_lang, target_lang, workspace_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(slug) DO UPDATE SET
                        metadata_json = excluded.metadata_json,
                        source_lang = excluded.source_lang,
                        target_lang = excluded.target_lang,
                        workspace_id = excluded.workspace_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        valid_slug,
                        json.dumps(merged_meta, ensure_ascii=False),
                        source_lang,
                        target_lang,
                        workspace_id,
                        now,
                    ),
                )
                books_synced += 1

                all_indices = sorted(set(raw_by_idx.keys()) | set(tr_by_idx.keys()))
                for idx in all_indices:
                    raw_ch = raw_by_idx.get(idx, {})
                    tr_ch = tr_by_idx.get(idx, {})

                    raw_title = str(
                        tr_ch.get("source_title")
                        or raw_ch.get("title")
                        or raw_ch.get("source_title")
                        or ""
                    )
                    raw_text = str(raw_ch.get("text") or raw_ch.get("raw_text") or "")
                    translation = str(tr_ch.get("translation") or "")
                    en_title = str(tr_ch.get("en_title") or _extract_en_title(translation))
                    qa_status = str(
                        tr_ch.get("qa_status")
                        or ("passed_first_try" if translation else "pending")
                    )
                    qa_issues = tr_ch.get("qa_issues") or []
                    if not isinstance(qa_issues, list):
                        qa_issues = []
                    qa_issues_json = json.dumps(qa_issues, ensure_ascii=False)

                    conn.execute(
                        """
                        INSERT INTO chapters (
                            slug, chapter_index, raw_title, en_title, raw_text,
                            translation, qa_status, qa_issues_json,
                            version, updated_by, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'workspace_sync', ?)
                        ON CONFLICT(slug, chapter_index) DO UPDATE SET
                            raw_title = excluded.raw_title,
                            en_title = excluded.en_title,
                            raw_text = excluded.raw_text,
                            translation = excluded.translation,
                            qa_status = excluded.qa_status,
                            qa_issues_json = excluded.qa_issues_json,
                            updated_at = excluded.updated_at
                        """,
                        (
                            valid_slug,
                            idx,
                            raw_title,
                            en_title,
                            raw_text,
                            translation,
                            qa_status,
                            qa_issues_json,
                            now,
                        ),
                    )
                    chapters_synced += 1

                # Prune chapters removed from this book's workspace JSON files
                existing_indices = {
                    int(r[0])
                    for r in conn.execute(
                        "SELECT chapter_index FROM chapters WHERE slug = ?",
                        (valid_slug,),
                    ).fetchall()
                }
                stale_indices = existing_indices - set(all_indices)
                if stale_indices:
                    conn.executemany(
                        "DELETE FROM chapters WHERE slug = ? AND chapter_index = ?",
                        [(valid_slug, idx) for idx in sorted(stale_indices)],
                    )

            # Prune books and chapters whose slugs no longer exist in catalog.json or work/<slug>/
            existing_book_slugs = {
                str(r[0]) for r in conn.execute("SELECT slug FROM books").fetchall()
            }
            existing_chapter_slugs = {
                str(r[0]) for r in conn.execute("SELECT DISTINCT slug FROM chapters").fetchall()
            }
            stale_slugs = (existing_book_slugs | existing_chapter_slugs) - valid_discovered_slugs
            for stale_slug in sorted(stale_slugs):
                conn.execute("DELETE FROM chapters WHERE slug = ?", (stale_slug,))
                conn.execute("DELETE FROM books WHERE slug = ?", (stale_slug,))

        return {"books": books_synced, "chapters": chapters_synced}

    def sync_single_book(self, slug: str, root_dir: Path | None = None) -> dict[str, int]:
        """Idempotently sync a single book's chapters from disk into SQLite without scanning the whole workspace."""
        valid_slug = validate_slug(slug)
        ws_root = Path(root_dir).resolve() if root_dir is not None else self.root_dir
        ws_work = resolve_contained_path(ws_root, "work")
        book_work = resolve_contained_path(ws_work, valid_slug)

        cat_entry: dict[str, Any] = {}
        raw_catalog = self._read_json_file(ws_root / "catalog.json")
        catalog_items = (
            raw_catalog.get("books", [])
            if isinstance(raw_catalog, dict)
            else raw_catalog
        )
        if isinstance(catalog_items, list):
            for item in catalog_items:
                if isinstance(item, dict) and str(item.get("slug", "")).strip() == valid_slug:
                    cat_entry = dict(item)
                    break

        raw_chapters_data = self._read_json_file(book_work / "chapters.json")
        raw_translated_data = self._read_json_file(book_work / "translated.json")
        raw_list = (
            raw_chapters_data.get("chapters", [])
            if isinstance(raw_chapters_data, dict)
            else raw_chapters_data
        )
        raw_by_idx: dict[int, dict[str, Any]] = {}
        if isinstance(raw_list, list):
            for ch in raw_list:
                if isinstance(ch, dict) and "index" in ch:
                    try:
                        raw_by_idx[int(ch["index"])] = ch
                    except (TypeError, ValueError):
                        continue

        tr_meta: dict[str, Any] = {}
        tr_list: Any = None
        if isinstance(raw_translated_data, dict):
            if isinstance(raw_translated_data.get("metadata"), dict):
                tr_meta = dict(raw_translated_data["metadata"])
            tr_list = raw_translated_data.get("chapters", [])
        elif isinstance(raw_translated_data, list):
            tr_list = raw_translated_data

        tr_by_idx: dict[int, dict[str, Any]] = {}
        if isinstance(tr_list, list):
            for ch in tr_list:
                if isinstance(ch, dict) and "index" in ch:
                    try:
                        tr_by_idx[int(ch["index"])] = ch
                    except (TypeError, ValueError):
                        continue

        merged_meta = {**tr_meta, **cat_entry, "slug": valid_slug}
        source_lang = str(cat_entry.get("source_lang") or tr_meta.get("source_lang") or "zh").strip() or "zh"
        target_lang = str(cat_entry.get("target_lang") or tr_meta.get("target_lang") or "en").strip() or "en"
        workspace_id = str(cat_entry.get("workspace_id") or "default").strip() or "default"
        now = _utc_now_iso()
        chapters_synced = 0

        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO books (slug, metadata_json, source_lang, target_lang, workspace_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    metadata_json = excluded.metadata_json,
                    source_lang = excluded.source_lang,
                    target_lang = excluded.target_lang,
                    workspace_id = excluded.workspace_id,
                    updated_at = excluded.updated_at
                """,
                (
                    valid_slug,
                    json.dumps(merged_meta, ensure_ascii=False),
                    source_lang,
                    target_lang,
                    workspace_id,
                    now,
                ),
            )
            all_indices = sorted(set(raw_by_idx.keys()) | set(tr_by_idx.keys()))
            for idx in all_indices:
                raw_ch = raw_by_idx.get(idx, {})
                tr_ch = tr_by_idx.get(idx, {})
                raw_title = str(tr_ch.get("source_title") or raw_ch.get("title") or raw_ch.get("source_title") or "")
                raw_text = str(raw_ch.get("text") or raw_ch.get("raw_text") or "")
                translation = str(tr_ch.get("translation") or "")
                en_title = str(tr_ch.get("en_title") or _extract_en_title(translation))
                qa_status = str(tr_ch.get("qa_status") or ("passed_first_try" if translation else "pending"))
                qa_issues = tr_ch.get("qa_issues") or []
                if not isinstance(qa_issues, list):
                    qa_issues = []
                conn.execute(
                    """
                    INSERT INTO chapters (
                        slug, chapter_index, raw_title, en_title, raw_text,
                        translation, qa_status, qa_issues_json,
                        version, updated_by, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'workspace_sync', ?)
                    ON CONFLICT(slug, chapter_index) DO UPDATE SET
                        raw_title = excluded.raw_title,
                        en_title = excluded.en_title,
                        raw_text = excluded.raw_text,
                        translation = excluded.translation,
                        qa_status = excluded.qa_status,
                        qa_issues_json = excluded.qa_issues_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        valid_slug,
                        idx,
                        raw_title,
                        en_title,
                        raw_text,
                        translation,
                        qa_status,
                        json.dumps(qa_issues, ensure_ascii=False),
                        now,
                    ),
                )
                chapters_synced += 1

            existing_indices = {
                int(r[0])
                for r in conn.execute(
                    "SELECT chapter_index FROM chapters WHERE slug = ?",
                    (valid_slug,),
                ).fetchall()
            }
            stale_indices = existing_indices - set(all_indices)
            if stale_indices:
                conn.executemany(
                    "DELETE FROM chapters WHERE slug = ? AND chapter_index = ?",
                    [(valid_slug, idx) for idx in sorted(stale_indices)],
                )
        return {"books": 1, "chapters": chapters_synced}

    def get_chapter(self, slug: str, chapter_index: int) -> dict[str, Any] | None:
        """Fetch a single chapter by `(slug, chapter_index)` or return None."""
        valid_slug = validate_slug(slug)
        idx = int(chapter_index)
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT * FROM chapters WHERE slug = ? AND chapter_index = ?",
                (valid_slug, idx),
            ).fetchone()
            return self._row_to_chapter(row) if row is not None else None

    def _save_chapter_occ_tx(
        self,
        conn: sqlite3.Connection,
        valid_slug: str,
        idx: int,
        translation: str,
        *,
        expected_version: int | None = None,
        editor: str = "anonymous",
        comment: str = "",
        en_title: str = "",
        qa_status: str = "passed_first_try",
        qa_issues: list[str] | None = None,
    ) -> dict[str, Any]:
        """Execute OCC chapter upsert and revision snapshot inside an active transaction."""
        now = _utc_now_iso()
        clean_editor = str(editor or "anonymous").strip() or "anonymous"
        clean_comment = str(comment or "")
        extracted_title = _extract_en_title(translation)
        issues_json = json.dumps(list(qa_issues) if qa_issues is not None else [], ensure_ascii=False)

        existing = conn.execute(
            "SELECT * FROM chapters WHERE slug = ? AND chapter_index = ?",
            (valid_slug, idx),
        ).fetchone()

        if existing is not None:
            current_version = int(existing["version"])
            current_translation = str(existing["translation"] or "")
            current_updated_by = str(existing["updated_by"] or "")
            current_updated_at = str(existing["updated_at"] or "")

            if expected_version is not None and int(expected_version) != current_version:
                raise VersionConflictError(
                    f"Version conflict on {valid_slug} chapter {idx}: "
                    f"expected {expected_version}, found {current_version}.",
                    current_version=current_version,
                    current_translation=current_translation,
                    updated_by=current_updated_by,
                    updated_at=current_updated_at,
                )

            conn.execute(
                """
                INSERT INTO chapter_revisions (
                    slug, chapter_index, version, translation, editor, comment, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    valid_slug,
                    idx,
                    current_version,
                    current_translation,
                    current_updated_by or clean_editor,
                    clean_comment,
                    current_updated_at or now,
                ),
            )

            new_version = current_version + 1
            resolved_title = (
                en_title.strip()
                if en_title.strip()
                else (extracted_title or str(existing["en_title"] or ""))
            )
            conn.execute(
                """
                UPDATE chapters
                SET en_title = ?,
                    translation = ?,
                    qa_status = ?,
                    qa_issues_json = ?,
                    version = ?,
                    updated_by = ?,
                    updated_at = ?
                WHERE slug = ? AND chapter_index = ?
                """,
                (
                    resolved_title,
                    translation,
                    str(qa_status or "passed_first_try"),
                    issues_json,
                    new_version,
                    clean_editor,
                    now,
                    valid_slug,
                    idx,
                ),
            )
        else:
            resolved_title = en_title.strip() if en_title.strip() else extracted_title
            conn.execute(
                """
                INSERT INTO chapters (
                    slug, chapter_index, raw_title, en_title, raw_text,
                    translation, qa_status, qa_issues_json,
                    version, updated_by, updated_at
                )
                VALUES (?, ?, '', ?, '', ?, ?, ?, 1, ?, ?)
                """,
                (
                    valid_slug,
                    idx,
                    resolved_title,
                    translation,
                    str(qa_status or "passed_first_try"),
                    issues_json,
                    clean_editor,
                    now,
                ),
            )

        updated = conn.execute(
            "SELECT * FROM chapters WHERE slug = ? AND chapter_index = ?",
            (valid_slug, idx),
        ).fetchone()
        assert updated is not None
        return self._row_to_chapter(updated)

    def save_chapter_occ(
        self,
        slug: str,
        chapter_index: int,
        translation: str,
        *,
        expected_version: int | None = None,
        editor: str = "anonymous",
        comment: str = "",
        en_title: str = "",
        qa_status: str = "passed_first_try",
        qa_issues: list[str] | None = None,
    ) -> dict[str, Any]:
        """Save chapter translation with OCC version checking and revision snapshotting."""
        valid_slug = validate_slug(slug)
        idx = int(chapter_index)
        with self._transaction() as conn:
            return self._save_chapter_occ_tx(
                conn,
                valid_slug,
                idx,
                translation,
                expected_version=expected_version,
                editor=editor,
                comment=comment,
                en_title=en_title,
                qa_status=qa_status,
                qa_issues=qa_issues,
            )

    def list_revisions(
        self,
        slug: str,
        chapter_index: int,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List archived chapter revisions ordered newest first."""
        valid_slug = validate_slug(slug)
        idx = int(chapter_index)
        safe_limit = max(1, min(500, int(limit)))
        with self._read_conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chapter_revisions
                WHERE slug = ? AND chapter_index = ?
                ORDER BY version DESC, id DESC
                LIMIT ?
                """,
                (valid_slug, idx, safe_limit),
            ).fetchall()
            return [self._row_to_revision(row) for row in rows]

    def restore_revision(
        self,
        slug: str,
        chapter_index: int,
        revision_id: int,
        *,
        editor: str = "anonymous",
    ) -> dict[str, Any]:
        """Restore a historical revision as the new head version, snapshotting the current version."""
        valid_slug = validate_slug(slug)
        idx = int(chapter_index)
        rev_id = int(revision_id)
        with self._transaction() as conn:
            rev = conn.execute(
                """
                SELECT * FROM chapter_revisions
                WHERE id = ? AND slug = ? AND chapter_index = ?
                """,
                (rev_id, valid_slug, idx),
            ).fetchone()
            if rev is None:
                raise FileNotFoundError(
                    f"Revision {rev_id} not found for {valid_slug} chapter {idx}."
                )

            current = conn.execute(
                "SELECT version FROM chapters WHERE slug = ? AND chapter_index = ?",
                (valid_slug, idx),
            ).fetchone()
            expected_ver = int(current["version"]) if current is not None else None

            return self._save_chapter_occ_tx(
                conn,
                valid_slug,
                idx,
                str(rev["translation"] or ""),
                expected_version=expected_ver,
                editor=editor,
                comment=f"Restored from revision {rev_id} (v{int(rev['version'])})",
            )

    def list_comments(self, slug: str, chapter_index: int) -> list[dict[str, Any]]:
        """List all comments for a chapter ordered by paragraph and creation time."""
        valid_slug = validate_slug(slug)
        idx = int(chapter_index)
        with self._read_conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chapter_comments
                WHERE slug = ? AND chapter_index = ?
                ORDER BY paragraph_index ASC, created_at ASC, id ASC
                """,
                (valid_slug, idx),
            ).fetchall()
            return [self._row_to_comment(row) for row in rows]

    def add_comment(
        self,
        slug: str,
        chapter_index: int,
        body: str,
        *,
        author: str = "anonymous",
        paragraph_index: int = 0,
    ) -> dict[str, Any]:
        """Create a new paragraph-anchored comment on a chapter."""
        valid_slug = validate_slug(slug)
        idx = int(chapter_index)
        clean_body = str(body or "").strip()
        if not clean_body:
            raise ValueError("Comment body cannot be empty.")
        clean_author = str(author or "anonymous").strip() or "anonymous"
        para_idx = max(0, int(paragraph_index))
        comment_id = uuid.uuid4().hex[:16]
        now = _utc_now_iso()

        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO chapter_comments (
                    id, slug, chapter_index, paragraph_index, author, body,
                    resolved, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (comment_id, valid_slug, idx, para_idx, clean_author, clean_body, now, now),
            )
            row = conn.execute(
                "SELECT * FROM chapter_comments WHERE id = ?",
                (comment_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_comment(row)

    def update_comment(
        self,
        slug: str,
        chapter_index: int,
        comment_id: str,
        *,
        resolved: bool | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        """Update comment resolved status and/or body text."""
        valid_slug = validate_slug(slug)
        idx = int(chapter_index)
        cid = str(comment_id or "").strip()
        if not cid:
            raise ValueError("comment_id is required.")

        with self._transaction() as conn:
            existing = conn.execute(
                """
                SELECT * FROM chapter_comments
                WHERE id = ? AND slug = ? AND chapter_index = ?
                """,
                (cid, valid_slug, idx),
            ).fetchone()
            if existing is None:
                raise FileNotFoundError(
                    f"Comment {cid!r} not found for {valid_slug} chapter {idx}."
                )

            new_resolved = (
                int(bool(resolved)) if resolved is not None else int(existing["resolved"] or 0)
            )
            if body is not None:
                clean_body = str(body).strip()
                if not clean_body:
                    raise ValueError("Comment body cannot be empty.")
            else:
                clean_body = str(existing["body"] or "")

            now = _utc_now_iso()
            conn.execute(
                """
                UPDATE chapter_comments
                SET resolved = ?, body = ?, updated_at = ?
                WHERE id = ? AND slug = ? AND chapter_index = ?
                """,
                (new_resolved, clean_body, now, cid, valid_slug, idx),
            )
            updated = conn.execute(
                "SELECT * FROM chapter_comments WHERE id = ?",
                (cid,),
            ).fetchone()
            assert updated is not None
            return self._row_to_comment(updated)

    def delete_comment(self, slug: str, chapter_index: int, comment_id: str) -> dict[str, str]:
        """Delete a comment by ID within `(slug, chapter_index)`."""
        valid_slug = validate_slug(slug)
        idx = int(chapter_index)
        cid = str(comment_id or "").strip()
        if not cid:
            raise ValueError("comment_id is required.")

        with self._transaction() as conn:
            cur = conn.execute(
                """
                DELETE FROM chapter_comments
                WHERE id = ? AND slug = ? AND chapter_index = ?
                """,
                (cid, valid_slug, idx),
            )
            if cur.rowcount == 0:
                raise FileNotFoundError(
                    f"Comment {cid!r} not found for {valid_slug} chapter {idx}."
                )
        return {"deleted": cid}

    def set_book_workspace(self, slug: str, workspace_id: str) -> None:
        """Upsert or update a book's `workspace_id` in the `books` table."""
        valid_slug = validate_slug(slug)
        ws_id = str(workspace_id or "default").strip().lower() or "default"
        now = _utc_now_iso()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO books (slug, metadata_json, source_lang, target_lang, workspace_id, updated_at)
                VALUES (?, '{}', 'zh', 'en', ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    workspace_id = excluded.workspace_id,
                    updated_at = excluded.updated_at
                """,
                (valid_slug, ws_id, now),
            )

    def fts_search(
        self,
        query: str,
        *,
        slug: str | None = None,
        limit: int = 50,
        allowed_workspaces: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Run a sanitized FTS5 full-text search across chapters with highlighted snippets."""
        fts_query = _sanitize_fts_query(query)
        if not fts_query:
            return []
        if allowed_workspaces is not None and not allowed_workspaces:
            return []

        valid_slug = validate_slug(slug) if slug is not None and str(slug).strip() else None
        safe_limit = max(1, min(200, int(limit)))

        sql = """
            SELECT
                c.slug,
                c.chapter_index,
                c.raw_title,
                c.en_title,
                c.qa_status,
                c.version,
                snippet(chapters_fts, -1, char(1), char(2), '...', 24) AS snippet,
                bm25(chapters_fts) AS rank
            FROM chapters_fts
            JOIN chapters AS c
              ON c.rowid = chapters_fts.rowid
            LEFT JOIN books AS b
              ON b.slug = c.slug
            WHERE chapters_fts MATCH ?
        """
        params: list[Any] = [fts_query]
        if valid_slug is not None:
            sql += " AND c.slug = ?"
            params.append(valid_slug)
        if allowed_workspaces is not None:
            ws_sorted = sorted(allowed_workspaces)
            placeholders = ", ".join("?" for _ in ws_sorted)
            sql += f" AND COALESCE(b.workspace_id, 'default') IN ({placeholders})"
            params.extend(ws_sorted)
        sql += " ORDER BY rank ASC, c.slug ASC, c.chapter_index ASC LIMIT ?"
        params.append(safe_limit)

        with self._read_conn() as conn:
            rows = conn.execute(sql, params).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                safe_snippet = html.escape(str(row["snippet"] or ""), quote=True)
                safe_snippet = safe_snippet.replace("\x01", "<mark>").replace("\x02", "</mark>")
                out.append(
                    {
                        "slug": str(row["slug"]),
                        "chapter_index": int(row["chapter_index"]),
                        "raw_title": str(row["raw_title"] or ""),
                        "en_title": str(row["en_title"] or ""),
                        "qa_status": str(row["qa_status"] or ""),
                        "version": int(row["version"]),
                        "snippet": safe_snippet,
                        "rank": float(row["rank"]),
                    }
                )
            return out

    def enqueue_offline_job(
        self,
        job_type: str,
        slug: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Insert a queued offline job into `offline_queue`."""
        clean_type = str(job_type or "").strip()
        if not clean_type:
            raise ValueError("job_type is required.")
        valid_slug = validate_slug(slug) if slug is not None and str(slug).strip() else None
        job_id = uuid.uuid4().hex[:16]
        opts_json = json.dumps(options or {}, ensure_ascii=False)
        now = _utc_now_iso()

        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO offline_queue (
                    id, job_type, slug, options_json, status, attempts,
                    last_error, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'queued', 0, '', ?, ?)
                """,
                (job_id, clean_type, valid_slug, opts_json, now, now),
            )
            row = conn.execute(
                "SELECT * FROM offline_queue WHERE id = ?",
                (job_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_offline_job(row)

    def list_offline_jobs(self, *, status: str | None = None) -> list[dict[str, Any]]:
        """List offline queue jobs, optionally filtered by status."""
        with self._read_conn() as conn:
            if status is not None and str(status).strip():
                rows = conn.execute(
                    """
                    SELECT * FROM offline_queue
                    WHERE status = ?
                    ORDER BY created_at ASC, id ASC
                    """,
                    (str(status).strip(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM offline_queue
                    ORDER BY created_at ASC, id ASC
                    """
                ).fetchall()
            return [self._row_to_offline_job(row) for row in rows]

    def mark_offline_job(
        self,
        job_id: str,
        status: str,
        *,
        last_error: str = "",
        increment_attempts: bool = False,
    ) -> dict[str, Any]:
        """Update offline job status, error text, and optional attempt counter."""
        jid = str(job_id or "").strip()
        if not jid:
            raise ValueError("job_id is required.")
        clean_status = str(status or "").strip()
        if not clean_status:
            raise ValueError("status is required.")
        now = _utc_now_iso()

        with self._transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM offline_queue WHERE id = ?",
                (jid,),
            ).fetchone()
            if existing is None:
                raise FileNotFoundError(f"Offline job not found: {jid!r}")

            attempts = int(existing["attempts"] or 0) + (1 if increment_attempts else 0)
            conn.execute(
                """
                UPDATE offline_queue
                SET status = ?, last_error = ?, attempts = ?, updated_at = ?
                WHERE id = ?
                """,
                (clean_status, str(last_error or ""), attempts, now, jid),
            )
            updated = conn.execute(
                "SELECT * FROM offline_queue WHERE id = ?",
                (jid,),
            ).fetchone()
            assert updated is not None
            return self._row_to_offline_job(updated)

    def delete_offline_job(self, job_id: str) -> dict[str, str]:
        """Delete an offline queue job by ID."""
        jid = str(job_id or "").strip()
        if not jid:
            raise ValueError("job_id is required.")

        with self._transaction() as conn:
            cur = conn.execute("DELETE FROM offline_queue WHERE id = ?", (jid,))
            if cur.rowcount == 0:
                raise FileNotFoundError(f"Offline job not found: {jid!r}")
        return {"deleted": jid}

    def delete_book(self, slug: str) -> None:
        """Delete all SQLite database rows for `slug`."""
        valid = validate_slug(slug)
        with self._transaction() as conn:
            conn.execute("DELETE FROM chapter_revisions WHERE slug = ?", (valid,))
            conn.execute("DELETE FROM chapter_comments WHERE slug = ?", (valid,))
            conn.execute("DELETE FROM chapters WHERE slug = ?", (valid,))
            conn.execute("DELETE FROM offline_queue WHERE slug = ?", (valid,))
            conn.execute("DELETE FROM books WHERE slug = ?", (valid,))
