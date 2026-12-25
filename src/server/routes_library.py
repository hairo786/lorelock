"""Health, dashboard, catalog, books, covers, exports, library sync, analytics, search, and OPDS handlers."""

from __future__ import annotations

import base64
import hmac
import importlib
import json
import os
import platform
import queue
import re
import secrets
import sys
import tempfile
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from .auth import (
    ForbiddenError,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    UnauthorizedError,
    role_allows,
)
from .db import LoreLockDB
from .http_router import (
    HttpRequestError,
    _content_disposition_header,
    begin_sse,
    extract_upload_payload,
    get_query_bool,
    get_query_param,
    guess_mime_type,
    parse_query_params,
    read_body,
    read_json_body,
    send_bytes,
    send_error_json,
    send_json,
    send_sse_comment,
    send_sse_event,
    serve_static_file,
)
from .jobs import TERMINAL_STATUSES
from .route_helpers import (
    HANZI_CHAR_RE,
    SERVER_VERSION,
    WORD_COUNT_RE,
    _bind_and_call,
    _rebuild_translated_md,
    _try_delegate,
)
from .security import is_request_https, resolve_client_ip
from .store import (
    ConflictError,
    DEFAULT_WORKSPACE_ID,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    resolve_contained_path,
    validate_slug,
    validate_workspace_id,
)
from .tls import generate_self_signed_cert, inspect_certificate
from .ws import WebSocketConnection, WebSocketProtocolError, is_websocket_upgrade


class LibraryRoutesMixin:
    """Health, dashboard, catalog, books, covers, exports, library sync, analytics, search, and OPDS handlers."""

    def _handle_health(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        db_status = self.db.status()
        auth_enabled = self.auth.is_enabled()
        user = getattr(handler, "current_user", None)
        is_admin = (not auth_enabled) or (
            isinstance(user, dict) and role_allows(str(user.get("role") or ""), "admin")
        )
        payload: dict[str, Any] = {
            "status": "ok",
            "version": SERVER_VERSION,
            "python": platform.python_version(),
            "active_jobs": self.jobs.active_count(),
            "auth_enabled": auth_enabled,
            "tracker_running": False,
            "tls_enabled": self.tls_enabled,
            "scheme": self.scheme,
            "db_wal": bool(db_status.get("wal_active", False)),
            "byo_only": self.byo_only,
        }
        if is_admin:
            payload["workspace"] = str(self.root_dir)
            payload["books_count"] = self.store.count_books()
        send_json(handler, 200, payload)

    def _handle_dashboard(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        allowed = self._effective_workspaces(handler)
        send_json(handler, 200, self.store.get_dashboard(allowed_workspaces=allowed))

    def _handle_books_list(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        allowed = self._effective_workspaces(handler)
        books = self.store.get_dashboard(allowed_workspaces=allowed).get("books", [])
        send_json(handler, 200, {"books": books, "count": len(books)})

    def _handle_catalog_list(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        allowed = self._effective_workspaces(handler)
        books = self.store.list_catalog(workspaces=allowed)
        send_json(handler, 200, {"books": books, "count": len(books)})

    def _handle_catalog_create(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Catalog entry payload must be a JSON object.")
        target_ws = self._resolve_write_workspace(
            handler, payload.get("workspace_id") or payload.get("workspace")
        )
        scoped_payload = dict(payload)
        scoped_payload["workspace_id"] = target_ws
        entry = self.store.add_catalog_entry(scoped_payload)
        self.db.set_book_workspace(entry["slug"], entry["workspace_id"])
        send_json(handler, 201, {"book": entry})

    def _handle_catalog_update(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Catalog update payload must be a JSON object.")
        scoped_payload = dict(payload)
        if "workspace_id" in scoped_payload or "workspace" in scoped_payload:
            target_ws = self._resolve_write_workspace(
                handler, scoped_payload.get("workspace_id") or scoped_payload.get("workspace")
            )
            scoped_payload["workspace_id"] = target_ws
        entry = self.store.update_catalog_entry(slug, scoped_payload)
        self.db.set_book_workspace(entry["slug"], entry.get("workspace_id", DEFAULT_WORKSPACE_ID))
        send_json(handler, 200, {"book": entry})

    def _handle_catalog_delete(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        result = self.store.delete_catalog_entry(slug)
        send_json(handler, 200, result)

    def _handle_inbox_upload(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        content_type = (handler.headers.get("Content-Type") or "").lower()

        if "application/json" in content_type:
            payload = read_json_body(handler)
            if not isinstance(payload, dict):
                raise ValueError("JSON upload body must be an object.")
            filename = str(payload.get("filename") or "").strip()
            content = payload.get("content")
            if content is None:
                raise ValueError("JSON upload body requires 'content'.")
            data_bytes = str(content).encode("utf-8")
            slug = payload.get("slug") or get_query_param(q, "slug")
            overwrite = bool(payload.get("overwrite", get_query_bool(q, "overwrite", True)))
        else:
            filename, data_bytes, fields = extract_upload_payload(handler)
            filename = filename or get_query_param(q, "filename") or ""
            slug = fields.get("slug") or get_query_param(q, "slug")
            overwrite = get_query_bool(q, "overwrite", True)

        if slug and str(slug).strip():
            valid_slug = validate_slug(str(slug).strip())
            if self.store.work_book_dir(valid_slug).exists() or self.store.raw_book_dir(valid_slug).exists():
                self._assert_book_access(handler, valid_slug)
        elif filename:
            derived = re.sub(r"[^a-z0-9_-]+", "_", Path(filename).stem.lower()).strip("_-")[:64]
            if derived and (
                self.store.work_book_dir(derived).exists() or self.store.raw_book_dir(derived).exists()
            ):
                self._assert_book_access(handler, derived)

        result = self.store.save_inbox_upload(
            filename, data_bytes, slug=slug, overwrite=overwrite
        )
        send_json(handler, 201, result)

    def _handle_book_detail(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        detail = self.store.get_book_detail(slug)
        send_json(handler, 200, detail)

    def _handle_book_delete(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        if self.jobs.has_active_job_for_slug(slug):
            raise ConflictError(
                f"Cannot delete {slug!r} while a job is running for it. Cancel the active job first."
            )
        result = self.store.delete_book(slug)
        try:
            self.db.delete_book(slug)
        except Exception:
            pass
        try:
            reader_api_mod = self._import_module("server.reader_api")
            reader_api_mod.invalidate_book_cache(self.store.work_dir, slug)
        except Exception:
            pass
        send_json(handler, 200, result)

    def _handle_book_log(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        q = parse_query_params(handler.path)
        raw_lines = get_query_param(q, "lines", "200")
        try:
            lines = int(raw_lines or "200")
        except ValueError as exc:
            raise ValueError("Query parameter 'lines' must be an integer.") from exc
        send_json(handler, 200, self.store.get_book_log(slug, lines=lines))

    def _handle_book_cover_get(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        q = parse_query_params(handler.path)
        auto = get_query_bool(q, "auto", True)
        theme = get_query_param(q, "theme", "auto") or "auto"

        cover_path = self.store.find_cover_file(slug)

        if cover_path is None and auto:
            detail = self.store.get_book_detail(slug)
            meta = detail.get("meta") or {}
            title = str(meta.get("en_title") or meta.get("zh_title") or slug)
            author = str(meta.get("author") or "Unknown")
            genre = str(meta.get("genre") or "Unknown")
            zh_title = str(meta.get("zh_title") or "")
            try:
                cover_path = self.jobs._generate_cover(
                    slug,
                    title=title,
                    author=author,
                    genre=genre,
                    zh_title=zh_title,
                    theme=theme,
                )
            except ImportError as exc:
                raise HttpRequestError(501, f"Cover generator unavailable: {exc}") from exc

        if cover_path is None or not cover_path.is_file():
            raise FileNotFoundError(f"Cover not found for slug {slug!r}.")

        serve_static_file(
            handler,
            self.store.work_book_dir(slug),
            cover_path.name,
            cache_control="no-cache",
        )

    def _handle_book_cover_post(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        detail = self.store.get_book_detail(slug)
        work_dir = self.store.work_book_dir(slug)
        work_dir.mkdir(parents=True, exist_ok=True)
        content_type = (handler.headers.get("Content-Type") or "").lower()

        if "application/json" in content_type:
            payload = read_json_body(handler, allow_empty=True)
            if not isinstance(payload, dict):
                raise ValueError("Cover generation payload must be a JSON object.")
            mode = str(payload.get("mode") or "auto").strip().lower()
            if mode != "auto":
                raise ValueError(f"Unsupported cover mode: {mode!r}")
            meta = detail.get("meta") or {}
            title = str(payload.get("title") or meta.get("en_title") or meta.get("zh_title") or slug)
            author = str(payload.get("author") or meta.get("author") or "Unknown")
            genre = str(payload.get("genre") or meta.get("genre") or "Unknown")
            zh_title = str(payload.get("zh_title") or meta.get("zh_title") or "")
            theme = str(payload.get("theme") or "auto")
            cover_path = self.jobs._generate_cover(
                slug,
                title=title,
                author=author,
                genre=genre,
                zh_title=zh_title,
                theme=theme,
            )
            send_json(
                handler,
                200,
                {
                    "slug": slug,
                    "cover_url": f"/api/books/{slug}/cover",
                    "path": str(cover_path.relative_to(self.root_dir)).replace("\\", "/"),
                },
            )
            return

        _filename, data_bytes, _fields = extract_upload_payload(handler)
        if not data_bytes:
            raise ValueError("Cover upload body is empty.")

        if data_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            ext = ".png"
        elif data_bytes.startswith(b"\xff\xd8\xff"):
            ext = ".jpg"
        else:
            raise ValueError("Cover image must be valid PNG or JPEG binary data.")

        for old_ext in (".png", ".jpg", ".jpeg"):
            if old_ext != ext:
                old_file = resolve_contained_path(work_dir, f"cover{old_ext}")
                if old_file.is_file():
                    old_file.unlink()

        target = resolve_contained_path(work_dir, f"cover{ext}")
        atomic_write_bytes(target, data_bytes, backup=False)
        send_json(
            handler,
            200,
            {
                "slug": slug,
                "cover_url": f"/api/books/{slug}/cover",
                "path": str(target.relative_to(self.root_dir)).replace("\\", "/"),
                "size_bytes": len(data_bytes),
            },
        )

    def _handle_book_export(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Export payload must be a JSON object.")
        result = self.jobs.run_export_formats(slug, payload)
        send_json(handler, 200, result)

    def _handle_book_download(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        fmt = params["fmt"]
        resolved = self.store.resolve_download_path(slug, fmt)
        if resolved is None:
            raise FileNotFoundError(f"Format {fmt!r} not available for slug {slug!r}.")
        file_path, download_name = resolved
        if not serve_static_file(
            handler,
            file_path.parent,
            file_path.name,
            download_name=download_name,
        ):
            raise FileNotFoundError(f"Download file not found: {file_path.name}")

    def _library_user_id(self, handler: BaseHTTPRequestHandler) -> str | None:
        if not self.auth.is_enabled():
            return None
        user = getattr(handler, "current_user", None)
        return str(user["id"]) if isinstance(user, dict) and user.get("id") else None

    def _handle_library_get(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        allowed_slugs = self._allowed_slugs_for_request(handler)
        result = self._call_module(
            "server.library_api",
            ("get_library_state", "list_library", "get_library"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "user_id": self._library_user_id(handler),
                "query": get_query_param(q, "q"),
                "q": get_query_param(q, "q"),
                "genre": get_query_param(q, "genre"),
                "status": get_query_param(q, "status"),
                "favorite": get_query_param(q, "favorite"),
            },
        )
        if allowed_slugs is not None and isinstance(result, dict):
            if isinstance(result.get("books"), dict):
                result["books"] = {
                    k: v for k, v in result["books"].items() if k in allowed_slugs
                }
            elif isinstance(result.get("books"), list):
                result["books"] = [
                    b for b in result["books"] if isinstance(b, dict) and b.get("slug") in allowed_slugs
                ]
        send_json(handler, 200, result)

    def _handle_library_put(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Library update payload must be a JSON object.")
        result = self._call_module(
            "server.library_api",
            ("update_book_progress", "update_reading_state", "update_library_entry", "put_library_entry", "save_book_state"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "user_id": self._library_user_id(handler),
                "slug": slug,
                "payload": payload,
                "data": payload,
                "state": payload,
            },
        )
        send_json(handler, 200, result)

    def _handle_library_bookmark_add(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Bookmark payload must be a JSON object.")
        result = self._call_module(
            "server.library_api",
            ("add_bookmark", "create_bookmark"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "user_id": self._library_user_id(handler),
                "slug": slug,
                "payload": payload,
                "bookmark": payload,
                "chapter_index": payload.get("chapter_index") or payload.get("chapter") or payload.get("index"),
                "chapter": payload.get("chapter") or payload.get("chapter_index") or payload.get("index"),
                "label": payload.get("label") or payload.get("title") or payload.get("note"),
                "note": payload.get("note") or payload.get("label"),
                "excerpt": payload.get("excerpt") or payload.get("quote"),
                "scroll_pct": payload.get("scroll_pct"),
            },
        )
        send_json(handler, 201, result)

    def _handle_library_bookmark_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bookmark_id = params["bookmark_id"].strip()
        result = self._call_module(
            "server.library_api",
            ("delete_bookmark", "remove_bookmark"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "user_id": self._library_user_id(handler),
                "slug": slug,
                "bookmark_id": bookmark_id,
                "id": bookmark_id,
            },
        )
        send_json(handler, 200, result)

    def _handle_library_highlight_add(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Highlight payload must be a JSON object.")
        result = self._call_module(
            "server.library_api",
            ("add_highlight", "create_highlight"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "user_id": self._library_user_id(handler),
                "slug": slug,
                "payload": payload,
                "highlight": payload,
                "chapter_index": payload.get("chapter_index") or payload.get("chapter") or payload.get("index"),
                "chapter": payload.get("chapter") or payload.get("chapter_index") or payload.get("index"),
                "text": payload.get("text") or payload.get("quote") or payload.get("excerpt"),
                "quote": payload.get("quote") or payload.get("text"),
                "note": payload.get("note") or payload.get("comment"),
                "color": payload.get("color"),
            },
        )
        send_json(handler, 201, result)

    def _handle_library_highlight_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        highlight_id = params["highlight_id"].strip()
        result = self._call_module(
            "server.library_api",
            ("delete_highlight", "remove_highlight"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "user_id": self._library_user_id(handler),
                "slug": slug,
                "highlight_id": highlight_id,
                "id": highlight_id,
            },
        )
        send_json(handler, 200, result)

    def _handle_library_sync(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Library sync payload must be a JSON object.")
        target = (
            payload.get("target_dir")
            or payload.get("target")
            or payload.get("destination")
            or payload.get("dest")
            or payload.get("path")
        )
        allowed_slugs = self._allowed_slugs_for_request(handler)
        raw_slugs = payload.get("slugs")
        if raw_slugs is not None and allowed_slugs is not None:
            for item in (raw_slugs if isinstance(raw_slugs, list) else [raw_slugs]):
                if str(item or "").strip():
                    self._assert_book_access(handler, str(item).strip())
        result = self._call_module(
            "server.library_api",
            ("sync_library_to_folder", "sync_library_folder", "sync_to_folder", "sync_library"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "target_dir": str(target or ""),
                "target": str(target or ""),
                "dest_dir": str(target or ""),
                "slugs": raw_slugs,
                "slug": payload.get("slug"),
                "formats": payload.get("formats"),
                "allowed_slugs": allowed_slugs,
            },
        )
        send_json(handler, 200, result)

    def _handle_book_bundle_export(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_zip = Path(tmpdir) / f"{slug}.lorelock.zip"
            res = self._call_module(
                "server.library_api",
                ("export_project_bundle",),
                {
                    "root_dir": self.root_dir,
                    "work_dir": self.store.work_dir,
                    "store": self.store,
                    "slug": slug,
                    "out_zip_path": tmp_zip,
                    "out_path": tmp_zip,
                    "output_path": tmp_zip,
                    "dest_path": tmp_zip,
                    "zip_path": tmp_zip,
                },
            )
            bundle_path = Path(res) if isinstance(res, (str, Path)) else tmp_zip
            if not bundle_path.is_file():
                raise FileNotFoundError(f"Exported bundle file not created for slug {slug!r}.")
            data = bundle_path.read_bytes()
        send_bytes(
            handler,
            200,
            data,
            "application/zip",
            headers={
                "Content-Disposition": _content_disposition_header(f"{slug}.lorelock.zip"),
                "Cache-Control": "no-store",
            },
        )

    def _handle_bundle_import(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        overwrite = get_query_bool(q, "overwrite", False)
        content_type = (handler.headers.get("Content-Type") or "").lower()
        if "multipart/form-data" in content_type:
            _filename, data_bytes, fields = extract_upload_payload(handler)
            if "overwrite" in fields:
                overwrite = str(fields["overwrite"]).strip().lower() in ("1", "true", "yes", "on")
        else:
            data_bytes = read_body(handler)
        if not data_bytes:
            raise ValueError("Bundle zip payload is empty.")

        target_ws = self._resolve_write_workspace(handler, get_query_param(q, "workspace"))
        allowed_ws = self._effective_workspaces(handler)
        user = getattr(handler, "current_user", None)
        allow_global_calques = (not self.auth.is_enabled()) or (
            isinstance(user, dict) and role_allows(str(user.get("role") or ""), "admin")
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_zip = Path(tmpdir) / "import.lorelock.zip"
            tmp_zip.write_bytes(data_bytes)
            try:
                result = self._call_module(
                    "server.library_api",
                    ("import_project_bundle",),
                    {
                        "root_dir": self.root_dir,
                        "work_dir": self.store.work_dir,
                        "store": self.store,
                        "zip_bytes": data_bytes,
                        "zip_path": tmp_zip,
                        "bundle_path": tmp_zip,
                        "in_path": tmp_zip,
                        "path": tmp_zip,
                        "overwrite": overwrite,
                        "workspace_id": target_ws,
                        "allowed_workspaces": allowed_ws,
                        "allow_global_calques": allow_global_calques,
                    },
                )
            except PermissionError as exc:
                raise ForbiddenError(str(exc)) from exc
        if isinstance(result, dict) and result.get("slug"):
            imported_slug = str(result["slug"])
            self.db.set_book_workspace(imported_slug, target_ws)
            try:
                self.db.sync_single_book(imported_slug, self.root_dir)
            except Exception:
                pass
            try:
                reader_api_mod = self._import_module("server.reader_api")
                reader_api_mod.invalidate_book_cache(self.store.work_dir, imported_slug)
            except Exception:
                pass
        send_json(handler, 201, result)

    def _handle_analytics_global(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        allowed_slugs = self._allowed_slugs_for_request(handler)
        result = self._call_module(
            "analytics",
            ("get_factory_analytics", "compute_factory_analytics", "get_analytics", "build_analytics"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "allowed_slugs": allowed_slugs,
            },
        )
        send_json(handler, 200, result)

    def _handle_analytics_csv(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        allowed_slugs = self._allowed_slugs_for_request(handler)
        csv_res = self._call_module(
            "analytics",
            ("export_analytics_csv", "render_analytics_csv", "analytics_to_csv"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "allowed_slugs": allowed_slugs,
            },
        )
        csv_bytes = csv_res if isinstance(csv_res, (bytes, bytearray)) else str(csv_res).encode("utf-8")
        send_bytes(
            handler,
            200,
            bytes(csv_bytes),
            "text/csv; charset=utf-8",
            headers={
                "Content-Disposition": _content_disposition_header("lorelock_analytics.csv"),
                "Cache-Control": "no-store",
            },
        )

    def _handle_analytics_book(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        result = self._call_module(
            "analytics",
            (
                "get_book_character_analytics",
                "compute_book_analytics",
                "get_book_analytics",
                "book_analytics",
            ),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "slug": slug,
            },
        )
        send_json(handler, 200, result)

    def _handle_global_search(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        query = (get_query_param(q, "q") or "").strip()
        scope = (get_query_param(q, "scope", "all") or "all").strip()
        slug = get_query_param(q, "slug")
        if slug:
            slug = self._assert_book_access(handler, slug)
        allowed_slugs = self._allowed_slugs_for_request(handler)
        raw_limit = get_query_param(q, "limit", "50") or "50"
        try:
            limit = max(1, min(500, int(raw_limit)))
        except ValueError as exc:
            raise ValueError("Query parameter 'limit' must be an integer.") from exc

        result = self._call_module(
            "analytics",
            ("global_search", "search_workspace", "search"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "query": query,
                "q": query,
                "scope": scope,
                "slug": slug,
                "limit": limit,
                "allowed_slugs": allowed_slugs,
            },
        )
        send_json(handler, 200, result)

    def _opds_base_url(self, handler: BaseHTTPRequestHandler) -> str:
        """Derive the HTTP/HTTPS base URL for OPDS self/acquisition links from the request Host."""
        scheme = "https" if is_request_https(handler, tls_enabled=self.tls_enabled, trust_proxy=self.trust_proxy) else "http"
        host_hdr = (handler.headers.get("Host") or "").strip()
        if host_hdr:
            return f"{scheme}://{host_hdr}"
        fallback_host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        return f"{scheme}://{fallback_host}:{self.port}"

    def _handle_network_share(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        opds_mod = self._import_module("server.opds")
        get_lan_ip = getattr(opds_mod, "get_lan_ip", None)
        if not callable(get_lan_ip):
            raise HttpRequestError(501, "server.opds.get_lan_ip unavailable.")
        lan_ip = str(get_lan_ip())
        port = self.port
        scheme = "https" if is_request_https(handler, tls_enabled=self.tls_enabled, trust_proxy=self.trust_proxy) else "http"
        local_url = f"{scheme}://127.0.0.1:{port}"
        lan_url = f"{scheme}://{lan_ip}:{port}"
        opds_url = f"{scheme}://{lan_ip}:{port}/opds"
        allowed_ws = self._effective_workspaces(handler)
        epub_count = int(
            self.store.get_dashboard(allowed_workspaces=allowed_ws).get("totals", {}).get("epub_count", 0)
        )
        send_json(
            handler,
            200,
            {
                "lan_ip": lan_ip,
                "port": port,
                "local_url": local_url,
                "lan_url": lan_url,
                "opds_url": opds_url,
                "epub_count": epub_count,
                "qr_lan_url": f"/api/network/qr?text={urllib.parse.quote(lan_url, safe='')}",
                "qr_opds_url": f"/api/network/qr?text={urllib.parse.quote(opds_url, safe='')}",
            },
        )

    def _handle_network_qr(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        text = get_query_param(q, "text")
        if not text:
            try:
                opds_mod = importlib.import_module("server.opds")
                lan_ip = opds_mod.get_lan_ip()
            except Exception:
                lan_ip = "127.0.0.1"
            text = f"http://{lan_ip}:{self.port}"
        svg = self._call_module(
            "qrcode_svg",
            ("generate_qr_svg", "render_qr_svg", "qr_svg"),
            {"text": text, "data": text, "content": text},
        )
        svg_bytes = svg if isinstance(svg, (bytes, bytearray)) else str(svg).encode("utf-8")
        send_bytes(
            handler,
            200,
            bytes(svg_bytes),
            "image/svg+xml; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    def _handle_opds_root(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        allowed = self._effective_workspaces(handler)
        xml_text = self._call_module(
            "server.opds",
            ("render_opds_root",),
            {
                "base_url": self._opds_base_url(handler),
                "root_dir": self.root_dir,
                "store": self.store,
                "books": self.store.get_dashboard(allowed_workspaces=allowed).get("books", []),
            },
        )
        xml_bytes = xml_text if isinstance(xml_text, (bytes, bytearray)) else str(xml_text).encode("utf-8")
        send_bytes(
            handler,
            200,
            bytes(xml_bytes),
            "application/atom+xml;profile=opds-catalog;kind=navigation; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    def _handle_opds_all(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        allowed = self._effective_workspaces(handler)
        xml_text = self._call_module(
            "server.opds",
            ("render_opds_acquisition",),
            {
                "base_url": self._opds_base_url(handler),
                "books": self.store.get_dashboard(allowed_workspaces=allowed).get("books", []),
                "feed_id": "urn:lorelock:opds:all",
                "title": "All Books — LoreLock Library",
                "self_href": "/opds/all",
            },
        )
        xml_bytes = xml_text if isinstance(xml_text, (bytes, bytearray)) else str(xml_text).encode("utf-8")
        send_bytes(
            handler,
            200,
            bytes(xml_bytes),
            "application/atom+xml;profile=opds-catalog;kind=acquisition; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    def _handle_opds_genres(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        allowed = self._effective_workspaces(handler)
        xml_text = self._call_module(
            "server.opds",
            ("render_opds_genres",),
            {
                "base_url": self._opds_base_url(handler),
                "books": self.store.get_dashboard(allowed_workspaces=allowed).get("books", []),
            },
        )
        xml_bytes = xml_text if isinstance(xml_text, (bytes, bytearray)) else str(xml_text).encode("utf-8")
        send_bytes(
            handler,
            200,
            bytes(xml_bytes),
            "application/atom+xml;profile=opds-catalog;kind=navigation; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    def _handle_opds_genre_feed(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        genre = params["genre"].strip()
        allowed = self._effective_workspaces(handler)
        all_books = self.store.get_dashboard(allowed_workspaces=allowed).get("books", [])
        filtered = [
            b
            for b in all_books
            if (str((b.get("meta") or {}).get("genre") or b.get("genre") or "Unknown").strip() or "Unknown").lower()
            == genre.lower()
        ]
        genre_enc = urllib.parse.quote(genre, safe="")
        xml_text = self._call_module(
            "server.opds",
            ("render_opds_genre_books", "render_opds_acquisition"),
            {
                "base_url": self._opds_base_url(handler),
                "books": filtered,
                "feed_id": f"urn:lorelock:opds:genre:{genre_enc}",
                "title": f"{genre} — LoreLock Library",
                "self_href": f"/opds/genres/{genre_enc}",
            },
        )
        xml_bytes = xml_text if isinstance(xml_text, (bytes, bytearray)) else str(xml_text).encode("utf-8")
        send_bytes(
            handler,
            200,
            bytes(xml_bytes),
            "application/atom+xml;profile=opds-catalog;kind=acquisition; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    def _handle_opds_search(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        query = (get_query_param(q, "q") or "").strip()
        allowed = self._effective_workspaces(handler)
        all_books = self.store.get_dashboard(allowed_workspaces=allowed).get("books", [])
        if query:
            needle = query.lower()
            filtered = []
            for b in all_books:
                meta = b.get("meta") if isinstance(b.get("meta"), dict) else {}
                hay = " ".join(
                    str(v or "")
                    for v in (
                        b.get("slug"),
                        meta.get("en_title"),
                        meta.get("zh_title"),
                        meta.get("author"),
                        meta.get("genre"),
                    )
                ).lower()
                if needle in hay:
                    filtered.append(b)
        else:
            filtered = all_books
        q_enc = urllib.parse.quote(query, safe="")
        xml_text = self._call_module(
            "server.opds",
            ("render_opds_search", "render_opds_acquisition"),
            {
                "base_url": self._opds_base_url(handler),
                "books": filtered,
                "feed_id": "urn:lorelock:opds:search",
                "title": f"Search: {query}" if query else "Search — LoreLock Library",
                "self_href": f"/opds/search?q={q_enc}" if query else "/opds/search",
            },
        )
        xml_bytes = xml_text if isinstance(xml_text, (bytes, bytearray)) else str(xml_text).encode("utf-8")
        send_bytes(
            handler,
            200,
            bytes(xml_bytes),
            "application/atom+xml;profile=opds-catalog;kind=acquisition; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    def _handle_opds_opensearch(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        xml_text = self._call_module(
            "server.opds",
            ("render_opensearch_xml",),
            {"base_url": self._opds_base_url(handler)},
        )
        xml_bytes = xml_text if isinstance(xml_text, (bytes, bytearray)) else str(xml_text).encode("utf-8")
        send_bytes(
            handler,
            200,
            bytes(xml_bytes),
            "application/opensearchdescription+xml; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

