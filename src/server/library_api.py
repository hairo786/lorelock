"""Personal reader library state, folder sync, and portable project bundle import/export."""

from __future__ import annotations

import io
import json
import ntpath
import os
import posixpath
import shutil
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from .store import (
    SLUG_RE,
    ConflictError,
    PathTraversalError,
    WorkspaceStore,
    atomic_write_bytes,
    atomic_write_json,
    replace_file_with_retry,
    resolve_contained_path,
    validate_slug,
)

LIBRARY_STATE_FILENAME = "_reader_library.json"
BUNDLE_MANIFEST_FILENAME = "bundle_manifest.json"

VALID_SHELVES = frozenset({"reading", "toread", "finished", "favorites"})
VALID_SYNC_FORMATS = frozenset({"epub", "html", "bilingual_html"})
BUNDLE_BOOK_FILES: tuple[str, ...] = (
    "story_bible.json",
    "chapters.json",
    "translated.json",
    "cover.png",
    "REPORT.md",
)
ALLOWED_RESTORE_FILES = frozenset(
    {
        "story_bible.json",
        "chapters.json",
        "translated.json",
        "translated.md",
        "cover.png",
        "cover.jpg",
        "cover.jpeg",
        "REPORT.md",
        "calques.json",
    }
)
MAX_BUNDLE_UNCOMPRESSED_BYTES = 256 * 1024 * 1024

_LIBRARY_LOCK = threading.RLock()


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_book_record() -> dict[str, Any]:
    """Return a clean default reader library record for a book."""
    return {
        "shelf": "toread",
        "favorite": False,
        "rating": None,
        "tags": [],
        "current_chapter": 0,
        "scroll_pct": 0.0,
        "last_read_at": "",
        "bookmarks": [],
        "highlights": [],
    }


def _normalize_book_record(raw: Any) -> dict[str, Any]:
    """Normalize a raw persisted book record to the canonical schema."""
    rec = _default_book_record()
    if not isinstance(raw, dict):
        return rec

    shelf = str(raw.get("shelf") or "toread").strip().lower()
    rec["shelf"] = shelf if shelf in VALID_SHELVES else "toread"
    rec["favorite"] = bool(raw.get("favorite", False))

    rating = raw.get("rating")
    if rating is not None and rating != "":
        try:
            r_val = float(rating)
            if 0.0 <= r_val <= 5.0:
                rec["rating"] = int(r_val) if r_val.is_integer() else round(r_val, 2)
        except (TypeError, ValueError):
            pass

    raw_tags = raw.get("tags")
    if isinstance(raw_tags, list):
        seen_tags: set[str] = set()
        clean_tags: list[str] = []
        for item in raw_tags:
            tag = str(item or "").strip()
            if tag and tag not in seen_tags:
                seen_tags.add(tag)
                clean_tags.append(tag)
        rec["tags"] = clean_tags

    try:
        rec["current_chapter"] = max(0, int(raw.get("current_chapter") or 0))
    except (TypeError, ValueError):
        rec["current_chapter"] = 0

    try:
        pct = float(raw.get("scroll_pct") or 0.0)
        rec["scroll_pct"] = round(max(0.0, min(100.0, pct)), 4)
    except (TypeError, ValueError):
        rec["scroll_pct"] = 0.0

    rec["last_read_at"] = str(raw.get("last_read_at") or "").strip()

    if isinstance(raw.get("bookmarks"), list):
        rec["bookmarks"] = [
            {
                "id": str(b.get("id") or "").strip(),
                "chapter_index": int(b.get("chapter_index") or 0),
                "label": str(b.get("label") or "").strip(),
                "note": str(b.get("note") or "").strip(),
                "created_at": str(b.get("created_at") or "").strip(),
            }
            for b in raw["bookmarks"]
            if isinstance(b, dict) and str(b.get("id") or "").strip()
        ]

    if isinstance(raw.get("highlights"), list):
        rec["highlights"] = [
            {
                "id": str(h.get("id") or "").strip(),
                "chapter_index": int(h.get("chapter_index") or 0),
                "text": str(h.get("text") or ""),
                "note": str(h.get("note") or "").strip(),
                "color": str(h.get("color") or "amber").strip() or "amber",
                "created_at": str(h.get("created_at") or "").strip(),
            }
            for h in raw["highlights"]
            if isinstance(h, dict) and str(h.get("id") or "").strip()
        ]

    return rec


def _state_path(work_dir: Path) -> Path:
    """Return contained path to `work_dir / _reader_library.json`."""
    return resolve_contained_path(Path(work_dir), LIBRARY_STATE_FILENAME)


def _normalize_books_dict(raw_books: Any) -> dict[str, dict[str, Any]]:
    books_out: dict[str, dict[str, Any]] = {}
    if isinstance(raw_books, dict):
        for slug_key, rec in raw_books.items():
            if isinstance(slug_key, str) and SLUG_RE.match(slug_key):
                books_out[slug_key] = _normalize_book_record(rec)
    return books_out


def _load_state_unlocked(work_dir: Path) -> dict[str, Any]:
    """Load and normalize `_reader_library.json` (caller must hold `_LIBRARY_LOCK`)."""
    path = _state_path(work_dir)
    if not path.is_file():
        return {"books": {}, "sync_targets": []}

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"books": {}, "sync_targets": []}

    if not isinstance(raw, dict):
        return {"books": {}, "sync_targets": []}

    books_out = _normalize_books_dict(raw.get("books"))

    raw_targets = raw.get("sync_targets")
    targets_out: list[dict[str, Any]] = []
    if isinstance(raw_targets, list):
        for item in raw_targets:
            if isinstance(item, dict) and str(item.get("target_dir") or "").strip():
                targets_out.append(dict(item))

    out: dict[str, Any] = {"books": books_out, "sync_targets": targets_out}
    raw_users = raw.get("users")
    if isinstance(raw_users, dict):
        users_out: dict[str, dict[str, Any]] = {}
        for uid, urec in raw_users.items():
            if isinstance(uid, str) and uid.strip() and isinstance(urec, dict):
                users_out[uid.strip()] = {
                    "books": _normalize_books_dict(urec.get("books")),
                }
        if users_out:
            out["users"] = users_out

    return out


def _books_bucket_for_user(state: dict[str, Any], user_id: str | None) -> dict[str, dict[str, Any]]:
    """Return the mutable books dict for `user_id`, or top-level `state['books']` when None."""
    if not user_id:
        return state.setdefault("books", {})
    users_map = state.setdefault("users", {})
    user_bucket = users_map.setdefault(str(user_id), {"books": {}})
    return user_bucket.setdefault("books", {})


def _save_state_unlocked(work_dir: Path, state: dict[str, Any]) -> None:
    """Persist `_reader_library.json` atomically (caller must hold `_LIBRARY_LOCK`)."""
    path = _state_path(work_dir)
    atomic_write_json(path, state, backup=path.is_file())


def get_library_state(work_dir: Path, *, user_id: str | None = None) -> dict[str, Any]:
    """Return normalized personal reader library state (`books` and `sync_targets`)."""
    with _LIBRARY_LOCK:
        state = _load_state_unlocked(work_dir)
        books = dict(_books_bucket_for_user(state, user_id)) if user_id else state["books"]
        return {"books": books, "sync_targets": state["sync_targets"]}


def update_book_progress(
    work_dir: Path, slug: str, payload: dict[str, Any], *, user_id: str | None = None
) -> dict[str, Any]:
    """Update shelf, favorite, rating, tags, reading position, and timestamps for a book."""
    valid = validate_slug(slug)
    if not isinstance(payload, dict):
        raise ValueError("Progress payload must be a JSON object.")

    with _LIBRARY_LOCK:
        state = _load_state_unlocked(work_dir)
        books_bucket = _books_bucket_for_user(state, user_id)
        record = _normalize_book_record(books_bucket.get(valid))

        if "shelf" in payload and payload["shelf"] is not None:
            shelf = str(payload["shelf"]).strip().lower()
            if shelf not in VALID_SHELVES:
                raise ValueError(
                    f"Invalid shelf {payload['shelf']!r}; expected one of {sorted(VALID_SHELVES)}."
                )
            record["shelf"] = shelf

        if "favorite" in payload and payload["favorite"] is not None:
            record["favorite"] = bool(payload["favorite"])

        if "rating" in payload:
            raw_rating = payload["rating"]
            if raw_rating is None or raw_rating == "":
                record["rating"] = None
            else:
                try:
                    val = float(raw_rating)
                except (TypeError, ValueError) as exc:
                    raise ValueError("Rating must be a number between 0 and 5.") from exc
                if not (0.0 <= val <= 5.0):
                    raise ValueError("Rating must be between 0 and 5.")
                record["rating"] = int(val) if val.is_integer() else round(val, 2)

        if "tags" in payload and payload["tags"] is not None:
            if not isinstance(payload["tags"], list):
                raise ValueError("Tags must be a list of strings.")
            seen: set[str] = set()
            tags: list[str] = []
            for item in payload["tags"]:
                cleaned = str(item or "").strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    tags.append(cleaned)
            record["tags"] = tags

        progress_touched = False
        if "current_chapter" in payload and payload["current_chapter"] is not None:
            try:
                ch_idx = int(payload["current_chapter"])
            except (TypeError, ValueError) as exc:
                raise ValueError("current_chapter must be an integer.") from exc
            if ch_idx < 0:
                raise ValueError("current_chapter must be >= 0.")
            record["current_chapter"] = ch_idx
            progress_touched = True

        if "scroll_pct" in payload and payload["scroll_pct"] is not None:
            try:
                pct = float(payload["scroll_pct"])
            except (TypeError, ValueError) as exc:
                raise ValueError("scroll_pct must be a number.") from exc
            if not (0.0 <= pct <= 100.0):
                raise ValueError("scroll_pct must be between 0 and 100.")
            record["scroll_pct"] = round(pct, 4)
            progress_touched = True

        if "last_read_at" in payload and payload["last_read_at"] is not None:
            record["last_read_at"] = str(payload["last_read_at"]).strip()
        elif progress_touched:
            record["last_read_at"] = _utc_now_iso()

        books_bucket[valid] = record
        _save_state_unlocked(work_dir, state)
        return {"slug": valid, **record}


def add_bookmark(
    work_dir: Path, slug: str, payload: dict[str, Any], *, user_id: str | None = None
) -> dict[str, Any]:
    """Add a reader bookmark to a book and persist `_reader_library.json`."""
    valid = validate_slug(slug)
    if not isinstance(payload, dict):
        raise ValueError("Bookmark payload must be a JSON object.")

    try:
        chapter_index = int(payload.get("chapter_index", 1))
    except (TypeError, ValueError) as exc:
        raise ValueError("chapter_index must be an integer.") from exc
    if chapter_index < 0:
        raise ValueError("chapter_index must be >= 0.")

    bookmark_id = str(payload.get("id") or "").strip() or uuid.uuid4().hex[:12]
    label = str(payload.get("label") or f"Chapter {chapter_index}").strip()
    note = str(payload.get("note") or "").strip()
    created_at = str(payload.get("created_at") or "").strip() or _utc_now_iso()

    bookmark = {
        "id": bookmark_id,
        "chapter_index": chapter_index,
        "label": label,
        "note": note,
        "created_at": created_at,
    }

    with _LIBRARY_LOCK:
        state = _load_state_unlocked(work_dir)
        books_bucket = _books_bucket_for_user(state, user_id)
        record = _normalize_book_record(books_bucket.get(valid))
        record["bookmarks"].append(bookmark)
        books_bucket[valid] = record
        _save_state_unlocked(work_dir, state)
        return {
            "slug": valid,
            "bookmark": bookmark,
            "bookmarks": list(record["bookmarks"]),
        }


def delete_bookmark(
    work_dir: Path, slug: str, bookmark_id: str, *, user_id: str | None = None
) -> dict[str, Any]:
    """Delete a bookmark by ID from a book's saved bookmarks."""
    valid = validate_slug(slug)
    target_id = str(bookmark_id or "").strip()
    if not target_id:
        raise ValueError("bookmark_id is required.")

    with _LIBRARY_LOCK:
        state = _load_state_unlocked(work_dir)
        books_bucket = _books_bucket_for_user(state, user_id)
        record = _normalize_book_record(books_bucket.get(valid))
        kept = [b for b in record["bookmarks"] if b.get("id") != target_id]
        if len(kept) == len(record["bookmarks"]):
            raise KeyError(f"Bookmark not found: {target_id!r}")
        record["bookmarks"] = kept
        books_bucket[valid] = record
        _save_state_unlocked(work_dir, state)
        return {
            "slug": valid,
            "deleted": target_id,
            "bookmarks": list(record["bookmarks"]),
        }


def add_highlight(
    work_dir: Path, slug: str, payload: dict[str, Any], *, user_id: str | None = None
) -> dict[str, Any]:
    """Add a text highlight and optional note to a book."""
    valid = validate_slug(slug)
    if not isinstance(payload, dict):
        raise ValueError("Highlight payload must be a JSON object.")

    text = str(payload.get("text") or "").strip()
    if not text:
        raise ValueError("Highlight requires non-empty 'text'.")

    try:
        chapter_index = int(payload.get("chapter_index", 1))
    except (TypeError, ValueError) as exc:
        raise ValueError("chapter_index must be an integer.") from exc
    if chapter_index < 0:
        raise ValueError("chapter_index must be >= 0.")

    highlight_id = str(payload.get("id") or "").strip() or uuid.uuid4().hex[:12]
    note = str(payload.get("note") or "").strip()
    color = str(payload.get("color") or "amber").strip() or "amber"
    created_at = str(payload.get("created_at") or "").strip() or _utc_now_iso()

    highlight = {
        "id": highlight_id,
        "chapter_index": chapter_index,
        "text": text,
        "note": note,
        "color": color,
        "created_at": created_at,
    }

    with _LIBRARY_LOCK:
        state = _load_state_unlocked(work_dir)
        books_bucket = _books_bucket_for_user(state, user_id)
        record = _normalize_book_record(books_bucket.get(valid))
        record["highlights"].append(highlight)
        books_bucket[valid] = record
        _save_state_unlocked(work_dir, state)
        return {
            "slug": valid,
            "highlight": highlight,
            "highlights": list(record["highlights"]),
        }


def delete_highlight(
    work_dir: Path, slug: str, highlight_id: str, *, user_id: str | None = None
) -> dict[str, Any]:
    """Delete a highlight by ID from a book's saved highlights."""
    valid = validate_slug(slug)
    target_id = str(highlight_id or "").strip()
    if not target_id:
        raise ValueError("highlight_id is required.")

    with _LIBRARY_LOCK:
        state = _load_state_unlocked(work_dir)
        books_bucket = _books_bucket_for_user(state, user_id)
        record = _normalize_book_record(books_bucket.get(valid))
        kept = [h for h in record["highlights"] if h.get("id") != target_id]
        if len(kept) == len(record["highlights"]):
            raise KeyError(f"Highlight not found: {target_id!r}")
        record["highlights"] = kept
        books_bucket[valid] = record
        _save_state_unlocked(work_dir, state)
        return {
            "slug": valid,
            "deleted": target_id,
            "highlights": list(record["highlights"]),
        }


def _validate_sync_target_dir(root_dir: Path, target_dir: str) -> Path:
    """Validate and resolve a safe absolute sync destination directory."""
    if not isinstance(target_dir, str) or not target_dir.strip():
        raise ValueError("target_dir must be a non-empty path.")
    cleaned = target_dir.strip()
    if "\x00" in cleaned:
        raise ValueError("target_dir contains invalid null bytes.")

    raw_path = Path(cleaned)
    if not raw_path.is_absolute():
        raise ValueError(f"target_dir must be an absolute path: {target_dir!r}")

    resolved = raw_path.resolve()
    if resolved == Path(resolved.anchor):
        raise ValueError(f"Refusing to sync into filesystem root: {resolved}")

    if os.name == "nt":
        win_root = Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve()
        blocked_win = [
            win_root,
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")).resolve(),
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")).resolve(),
            Path(os.environ.get("ProgramData", r"C:\ProgramData")).resolve(),
        ]
        for sys_dir in blocked_win:
            if resolved == sys_dir or resolved.is_relative_to(sys_dir):
                raise ValueError(f"Refusing to sync into protected system path: {resolved}")
    else:
        blocked_posix = (
            Path("/bin"),
            Path("/sbin"),
            Path("/usr"),
            Path("/etc"),
            Path("/boot"),
            Path("/dev"),
            Path("/proc"),
            Path("/sys"),
            Path("/System"),
        )
        for sys_dir in blocked_posix:
            if resolved == sys_dir or resolved.is_relative_to(sys_dir):
                raise ValueError(f"Refusing to sync into protected system path: {resolved}")

    root_resolved = root_dir.resolve()
    if resolved == root_resolved:
        raise ValueError(
            f"Refusing to sync directly into LoreLock root directory: {resolved}"
        )
    protected_trees = (
        root_resolved / "web",
        root_resolved / "src",
        root_resolved / "raw",
        root_resolved / "work",
        root_resolved / "library",
        root_resolved / "scripts",
        root_resolved / ".git",
        root_resolved / ".venv",
        root_resolved / "dist",
        root_resolved / "build",
    )
    for tree in protected_trees:
        if resolved == tree or resolved.is_relative_to(tree):
            raise ValueError(
                f"Refusing to sync inside protected LoreLock directory: {resolved}"
            )

    return resolved


def _resolve_sync_source(root_dir: Path, slug: str, fmt: str) -> tuple[Path, str] | None:
    """Resolve source artifact path and destination filename for `(slug, fmt)`."""
    work_book = resolve_contained_path(root_dir / "work", slug)
    if fmt == "epub":
        lib_epub = resolve_contained_path(root_dir / "library", f"{slug}.epub")
        if lib_epub.is_file():
            return lib_epub, f"{slug}.epub"
        work_epub = resolve_contained_path(work_book, f"{slug}.epub")
        if work_epub.is_file():
            return work_epub, f"{slug}.epub"
        return None
    if fmt == "html":
        for candidate_name in (f"{slug}.html", "translated.html", "reader.html"):
            candidate = resolve_contained_path(work_book, candidate_name)
            if candidate.is_file():
                return candidate, f"{slug}.html"
        return None
    if fmt == "bilingual_html":
        for candidate_name in (f"{slug}_bilingual.html", "bilingual.html"):
            candidate = resolve_contained_path(work_book, candidate_name)
            if candidate.is_file():
                return candidate, f"{slug}_bilingual.html"
        return None
    raise ValueError(f"Unsupported sync format: {fmt!r}")


def _discover_sync_slugs(root_dir: Path) -> list[str]:
    """Collect valid book slugs from `library/*.epub` and `work/*/`."""
    slugs: set[str] = set()
    lib_dir = root_dir / "library"
    if lib_dir.is_dir():
        for child in lib_dir.iterdir():
            if child.is_file() and child.suffix.lower() == ".epub" and SLUG_RE.match(child.stem):
                slugs.add(child.stem)
    work_dir = root_dir / "work"
    if work_dir.is_dir():
        for child in work_dir.iterdir():
            if child.is_dir() and SLUG_RE.match(child.name):
                slugs.add(child.name)
    return sorted(slugs)


def sync_library_to_folder(
    root_dir: Path,
    target_dir: str,
    *,
    slugs: list[str] | None = None,
    formats: list[str] | None = None,
    allowed_slugs: set[str] | None = None,
) -> dict[str, Any]:
    """Copy exported EPUB/HTML artifacts to a target folder and record the sync target."""
    root_resolved = Path(root_dir).resolve()
    target_path = _validate_sync_target_dir(root_resolved, target_dir)

    raw_formats = ["epub"] if formats is None else list(formats)
    if not raw_formats:
        raise ValueError("At least one sync format is required.")
    normalized_formats: list[str] = []
    for fmt in raw_formats:
        clean_fmt = str(fmt or "").strip().lower()
        if clean_fmt not in VALID_SYNC_FORMATS:
            raise ValueError(
                f"Unsupported sync format {fmt!r}; expected one of {sorted(VALID_SYNC_FORMATS)}."
            )
        if clean_fmt not in normalized_formats:
            normalized_formats.append(clean_fmt)

    if slugs is not None:
        target_slugs = [validate_slug(s) for s in slugs]
        if allowed_slugs is not None:
            target_slugs = [s for s in target_slugs if s in allowed_slugs]
    else:
        target_slugs = _discover_sync_slugs(root_resolved)
        if allowed_slugs is not None:
            target_slugs = [s for s in target_slugs if s in allowed_slugs]

    target_path.mkdir(parents=True, exist_ok=True)

    copied: list[dict[str, Any]] = []
    skipped: list[str] = []
    total_bytes = 0

    for slug in target_slugs:
        for fmt in normalized_formats:
            resolved_src = _resolve_sync_source(root_resolved, slug, fmt)
            if resolved_src is None:
                skipped.append(f"{slug}:{fmt}")
                continue
            src_path, dest_name = resolved_src
            dest_path = resolve_contained_path(target_path, dest_name)
            tmp_dest = dest_path.with_name(
                f"{dest_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
            )
            try:
                shutil.copy2(src_path, tmp_dest)
                replace_file_with_retry(tmp_dest, dest_path)
            finally:
                if tmp_dest.exists():
                    try:
                        tmp_dest.unlink()
                    except OSError:
                        pass
            size_bytes = dest_path.stat().st_size
            total_bytes += size_bytes
            copied.append(
                {
                    "slug": slug,
                    "format": fmt,
                    "source": str(src_path),
                    "dest": str(dest_path),
                    "filename": dest_name,
                    "bytes": size_bytes,
                }
            )

    work_dir = root_resolved / "work"
    with _LIBRARY_LOCK:
        state = _load_state_unlocked(work_dir)
        sync_entry = {
            "target_dir": str(target_path),
            "formats": normalized_formats,
            "last_synced_at": _utc_now_iso(),
            "copied_count": len(copied),
            "total_bytes": total_bytes,
        }
        targets = [
            item
            for item in state["sync_targets"]
            if item.get("target_dir") != str(target_path)
        ]
        targets.append(sync_entry)
        state["sync_targets"] = targets
        _save_state_unlocked(work_dir, state)

    return {
        "target_dir": str(target_path),
        "copied": copied,
        "skipped": skipped,
        "total_bytes": total_bytes,
    }


def export_project_bundle(root_dir: Path, slug: str, out_zip_path: Path) -> Path:
    """Package a book's LoreLock project files into a portable `.lorelock.zip` bundle."""
    root_resolved = Path(root_dir).resolve()
    valid = validate_slug(slug)
    work_book = resolve_contained_path(root_resolved / "work", valid)
    if not work_book.is_dir():
        raise FileNotFoundError(f"Book work directory not found: {work_book}")

    store = WorkspaceStore(root_resolved)
    catalog_by_slug = {entry["slug"]: entry for entry in store.list_catalog()}
    cat = catalog_by_slug.get(valid, {})
    factory_state = store._load_factory_state()
    state_rec = (factory_state.get("books") or {}).get(valid)
    state_meta = state_rec.get("meta") if isinstance(state_rec, dict) and isinstance(state_rec.get("meta"), dict) else {}

    meta = {
        "slug": valid,
        "zh_title": str(cat.get("zh_title") or state_meta.get("zh_title") or valid).strip(),
        "en_title": str(cat.get("en_title") or state_meta.get("en_title") or valid).strip(),
        "author": str(cat.get("author") or state_meta.get("author") or "Unknown").strip(),
        "genre": str(cat.get("genre") or state_meta.get("genre") or "Unknown").strip(),
        "book_id": str(cat.get("book_id") or state_meta.get("book_id") or "").strip(),
    }

    files_to_pack: list[tuple[str, Path]] = []
    for filename in BUNDLE_BOOK_FILES:
        candidate = resolve_contained_path(work_book, filename)
        if candidate.is_file():
            files_to_pack.append((filename, candidate))

    if not any(arc == "cover.png" for arc, _ in files_to_pack):
        for alt_cover in ("cover.jpg", "cover.jpeg"):
            candidate = resolve_contained_path(work_book, alt_cover)
            if candidate.is_file():
                files_to_pack.append((alt_cover, candidate))
                break

    calques_path = resolve_contained_path(root_resolved, "calques.json")
    if calques_path.is_file():
        files_to_pack.append(("calques.json", calques_path))

    manifest = {
        "version": 1,
        "format": "lorelock-bundle",
        "slug": valid,
        "meta": meta,
        "exported_at": _utc_now_iso(),
        "files": [arc for arc, _ in files_to_pack],
    }

    out_path = Path(out_zip_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_path.with_name(f"{out_path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                BUNDLE_MANIFEST_FILENAME,
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            )
            for arc_name, src_file in files_to_pack:
                zf.write(src_file, arcname=arc_name)
        os.replace(tmp_zip, out_path)
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass

    return out_path


def _validate_zip_member(info: zipfile.ZipInfo) -> str:
    """Validate a zip entry against zip-slip, absolute paths, and symlink attacks."""
    name = info.filename
    if not name or "\x00" in name:
        raise PathTraversalError(f"Unsafe zip entry name: {name!r}")

    if (
        name.startswith(("/", "\\"))
        or ":" in name
        or Path(name).is_absolute()
        or ntpath.isabs(name)
        or posixpath.isabs(name)
        or PureWindowsPath(name).is_absolute()
        or PurePosixPath(name).is_absolute()
    ):
        raise PathTraversalError(f"Absolute path rejected in zip bundle: {name!r}")

    normalized = name.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise PathTraversalError(f"Parent traversal rejected in zip bundle: {name!r}")

    unix_mode = (info.external_attr >> 16) & 0o170000
    if unix_mode == 0o120000:
        raise PathTraversalError(f"Symlink entry rejected in zip bundle: {name!r}")

    return "/".join(parts)


def _merge_calques_from_bundle(store: WorkspaceStore, raw_bytes: bytes) -> None:
    """Merge non-conflicting calque guidance entries into workspace `calques.json`."""
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return
    if not isinstance(parsed, dict):
        return

    existing = store.get_calques()["calques"]
    merged = dict(existing)
    changed = False
    for k, v in parsed.items():
        zh = str(k).strip()
        guide = str(v).strip()
        if zh and guide and zh not in merged:
            merged[zh] = guide
            changed = True
    if changed or (not store.calques_path.is_file() and merged):
        store.save_calques(merged)


def import_project_bundle(
    root_dir: Path,
    zip_bytes: bytes,
    *,
    overwrite: bool = False,
    workspace_id: str | None = None,
    allowed_workspaces: set[str] | None = None,
    allow_global_calques: bool = True,
) -> dict[str, Any]:
    """Validate and restore a `.lorelock.zip` bundle into `work/<slug>/` and `catalog.json`."""
    if not zip_bytes:
        raise ValueError("Uploaded bundle is empty.")

    root_resolved = Path(root_dir).resolve()

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid zip bundle.") from exc

    with zf:
        total_uncompressed = 0
        member_map: dict[str, zipfile.ZipInfo] = {}
        for info in zf.infolist():
            clean_name = _validate_zip_member(info)
            if info.is_dir() or not clean_name:
                continue
            total_uncompressed += max(0, int(info.file_size))
            if total_uncompressed > MAX_BUNDLE_UNCOMPRESSED_BYTES:
                raise ValueError("Project bundle exceeds maximum allowed uncompressed size.")
            member_map[clean_name] = info

        if BUNDLE_MANIFEST_FILENAME not in member_map:
            raise ValueError(f"Missing {BUNDLE_MANIFEST_FILENAME} in project bundle.")

        try:
            manifest_raw = zf.read(member_map[BUNDLE_MANIFEST_FILENAME]).decode("utf-8")
            manifest = json.loads(manifest_raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid {BUNDLE_MANIFEST_FILENAME}: {exc}") from exc

        if not isinstance(manifest, dict):
            raise ValueError(f"{BUNDLE_MANIFEST_FILENAME} must be a JSON object.")

        raw_meta = manifest.get("meta") if isinstance(manifest.get("meta"), dict) else {}
        slug_candidate = str(manifest.get("slug") or raw_meta.get("slug") or "").strip()
        slug = validate_slug(slug_candidate)

        store = WorkspaceStore(root_resolved)
        work_book = resolve_contained_path(root_resolved / "work", slug)
        if allowed_workspaces is not None and (
            work_book.exists() or any(e["slug"] == slug for e in store.list_catalog())
        ):
            existing_ws = store.get_book_workspace(slug)
            if existing_ws not in allowed_workspaces:
                raise PermissionError(
                    f"Book {slug!r} belongs to workspace {existing_ws!r}, outside your access."
                )

        if work_book.exists() and not overwrite:
            raise ConflictError(f"Project workspace already exists for slug {slug!r}.")

        work_book.mkdir(parents=True, exist_ok=True)
        restored_files: list[str] = []
        calques_bytes: bytes | None = None
        actual_bytes_read = 0

        for clean_name, info in sorted(member_map.items()):
            if clean_name == BUNDLE_MANIFEST_FILENAME:
                continue
            if clean_name not in ALLOWED_RESTORE_FILES:
                continue
            dest_file = resolve_contained_path(work_book, clean_name)
            with zf.open(info, "r") as zfh:
                remaining = MAX_BUNDLE_UNCOMPRESSED_BYTES - actual_bytes_read + 1
                data = zfh.read(remaining)
            actual_bytes_read += len(data)
            if actual_bytes_read > MAX_BUNDLE_UNCOMPRESSED_BYTES:
                raise ValueError("Project bundle exceeds maximum allowed uncompressed size.")
            atomic_write_bytes(dest_file, data, backup=dest_file.is_file())
            restored_files.append(clean_name)
            if clean_name == "calques.json":
                calques_bytes = data

    if calques_bytes is not None and allow_global_calques:
        _merge_calques_from_bundle(store, calques_bytes)

    catalog_payload: dict[str, Any] = {
        "slug": slug,
        "zh_title": str(raw_meta.get("zh_title") or "").strip() or slug,
        "en_title": str(raw_meta.get("en_title") or "").strip() or slug,
        "author": str(raw_meta.get("author") or "").strip() or "Unknown",
        "genre": str(raw_meta.get("genre") or "").strip() or "Unknown",
        "book_id": str(raw_meta.get("book_id") or "").strip(),
    }
    if workspace_id:
        catalog_payload["workspace_id"] = workspace_id

    existing_slugs = {entry["slug"] for entry in store.list_catalog()}
    if slug in existing_slugs:
        catalog_entry = store.update_catalog_entry(slug, catalog_payload)
    else:
        catalog_entry = store.add_catalog_entry(catalog_payload)

    return {
        "slug": slug,
        "restored_files": restored_files,
        "catalog_entry": catalog_entry,
    }
