"""LoreLock v6.0 Studio HTTP/HTTPS/SSE server wiring REST APIs, SQLite WAL, Collab, SSO, and static web UI."""

from __future__ import annotations

import argparse
import base64
import hmac
import importlib
import inspect
import json
import os
import platform
import queue
import re
import secrets
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .auth import (
    AuthRateLimitError,
    AuthStore,
    ForbiddenError,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    UnauthorizedError,
    required_role_for_request,
    role_allows,
)
from .collab import CollaborationHub
from .db import LoreLockDB, VersionConflictError
from .http_router import (
    HttpRequestError,
    Router,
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
from .jobs import TERMINAL_STATUSES, JobManager
from .security import (
    LOOPBACK_HOSTS,
    SlidingWindowRateLimiter,
    build_security_headers,
    is_request_https,
    resolve_client_ip,
    validate_request_origin_and_host,
)
from .sso import SSOHelper
from .store import (
    ConflictError,
    DEFAULT_WORKSPACE_ID,
    InvalidSlugError,
    PathTraversalError,
    WorkspaceStore,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    resolve_contained_path,
    validate_slug,
    validate_workspace_id,
)
from .tls import (
    build_ssl_context,
    ensure_tls_certificate,
    generate_self_signed_cert,
    inspect_certificate,
)
from .ws import WebSocketConnection, WebSocketProtocolError, is_websocket_upgrade

SERVER_VERSION = "1.1.0"
HANZI_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
WORD_COUNT_RE = re.compile(r"\b[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*\b")


def _bind_and_call(fn: Any, candidates: dict[str, Any]) -> Any:
    """Bind matching keyword arguments from `candidates` to `fn` and call it."""
    sig = inspect.signature(fn)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        kwargs = {k: v for k, v in candidates.items() if v is not None}
    else:
        kwargs = {
            k: v
            for k, v in candidates.items()
            if k in sig.parameters and v is not None
        }
    return fn(**kwargs)


def _try_delegate(
    module_name: str,
    fn_names: tuple[str, ...],
    candidates: dict[str, Any],
) -> tuple[bool, Any]:
    """Try invoking the first available function from `module_name`."""
    try:
        mod = importlib.import_module(module_name)
    except ImportError:
        return False, None

    for name in fn_names:
        fn = getattr(mod, name, None)
        if callable(fn):
            return True, _bind_and_call(fn, candidates)
    return False, None


def _rebuild_translated_md(chapters: list[dict[str, Any]]) -> str:
    """Render combined `translated.md` from translated chapter records."""
    sorted_chapters = sorted(chapters, key=lambda c: int(c.get("index", 0)))
    blocks = [
        str(ch.get("translation", "")).strip()
        for ch in sorted_chapters
        if str(ch.get("translation", "")).strip()
    ]
    return ("\n\n".join(blocks) + "\n") if blocks else ""


class _StudioHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer bound to a LoreLockServer context."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        request_handler_class: type[BaseHTTPRequestHandler],
        studio: LoreLockServer,
    ) -> None:
        self.studio = studio
        super().__init__(server_address, request_handler_class)


class _StudioRequestHandler(BaseHTTPRequestHandler):
    """HTTP/1.1 request dispatcher for LoreLock Studio."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress noisy stderr access logs unless LORELOCK_HTTP_DEBUG is set."""
        if self.server.studio.debug_logging:  # type: ignore[attr-defined]
            super().log_message(format, *args)

    def end_headers(self) -> None:
        """Inject standard HTTP security headers before ending response headers."""
        studio: LoreLockServer | None = getattr(self.server, "studio", None)
        if studio is not None:
            https = is_request_https(
                self,
                tls_enabled=studio.tls_enabled,
                trust_proxy=studio.trust_proxy,
            )
            for key, val in build_security_headers(is_https=https).items():
                self.send_header(key, val)
        super().end_headers()

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Allow", "GET, HEAD, POST, PUT, DELETE, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _dispatch(self, method: str) -> None:
        studio: LoreLockServer = self.server.studio  # type: ignore[attr-defined]
        match_method = "GET" if method == "HEAD" else method
        path_only = urllib.parse.urlsplit(self.path).path or "/"

        origin_ok, origin_reason = validate_request_origin_and_host(
            self,
            bind_host=studio.host,
            bind_port=studio.port,
            lan_mode=studio.lan_mode,
            trust_proxy=studio.trust_proxy,
            method=method,
            path=path_only,
        )
        if not origin_ok:
            self.close_connection = True
            try:
                cl = int(self.headers.get("Content-Length") or "0")
                if 0 < cl <= 65536:
                    self.rfile.read(cl)
            except (ValueError, OSError):
                pass
            send_error_json(self, 403, origin_reason)
            return

        client_ip = resolve_client_ip(self, trust_proxy=studio.trust_proxy)

        if studio.rate_limiter.enabled:
            allowed, retry_after = studio.rate_limiter.allow(client_ip)
            if not allowed:
                send_bytes(
                    self,
                    429,
                    json.dumps({"error": "Rate limit exceeded. Slow down and retry."}).encode("utf-8"),
                    "application/json; charset=utf-8",
                    headers={"Retry-After": str(retry_after), "Cache-Control": "no-store"},
                )
                return

        query_params = parse_query_params(self.path)
        is_opds_path = path_only == "/opds" or path_only.startswith("/opds/")
        self.current_user = studio.auth.resolve_request_user(
            self.headers,
            query_params,
            client_ip=client_ip,
            allow_query_token=is_opds_path,
        )
        if self.current_user is None and studio.trust_proxy:
            trusted = studio.sso.resolve_trusted_header_user(self.headers, trust_proxy=True)
            if trusted is not None:
                try:
                    self.current_user = studio.auth.ensure_sso_user(
                        trusted["username"],
                        display_name=trusted["display_name"],
                        email=trusted["email"],
                        default_role=trusted["default_role"],
                    )
                except UnauthorizedError:
                    self.current_user = None

        if studio.auth.is_enabled():
            req_role = required_role_for_request(match_method, self.path)
            if req_role is not None:
                if self.current_user is None:
                    if path_only == "/opds" or path_only.startswith("/opds/"):
                        encoded = json.dumps({"error": "Authentication required."}).encode("utf-8")
                        send_bytes(
                            self,
                            401,
                            encoded,
                            "application/json; charset=utf-8",
                            headers={
                                "WWW-Authenticate": 'Basic realm="LoreLock Library"',
                                "Cache-Control": "no-store",
                            },
                        )
                    else:
                        send_error_json(self, 401, "Authentication required.")
                    return
                if not role_allows(str(self.current_user.get("role") or ""), req_role):
                    send_error_json(
                        self,
                        403,
                        f"Forbidden: requires {req_role} role.",
                    )
                    return

        handler_fn, params, other_method = studio.router.match(match_method, self.path)

        try:
            if handler_fn is not None:
                handler_fn(self, params)
                return

            if match_method == "GET" and not self.path.startswith("/api/"):
                if studio.serve_web_asset(self):
                    return
                send_error_json(self, 404, "Not found.")
                return

            if other_method:
                send_error_json(self, 405, f"Method {method} not allowed for this route.")
            else:
                send_error_json(self, 404, f"Route not found: {self.path}")
        except AuthRateLimitError as exc:
            send_error_json(self, 429, str(exc))
        except UnauthorizedError as exc:
            send_error_json(self, 401, str(exc))
        except ForbiddenError as exc:
            send_error_json(self, 403, str(exc))
        except HttpRequestError as exc:
            send_error_json(self, exc.status, exc.message)
        except VersionConflictError as exc:
            send_error_json(
                self,
                409,
                str(exc),
                extra={
                    "code": "version_conflict",
                    "current_version": exc.current_version,
                    "current_translation": exc.current_translation,
                    "updated_by": exc.updated_by,
                    "updated_at": exc.updated_at,
                },
            )
        except ConflictError as exc:
            send_error_json(self, 409, str(exc))
        except (InvalidSlugError, PathTraversalError, ValueError) as exc:
            send_error_json(self, 400, str(exc))
        except (FileNotFoundError, KeyError) as exc:
            send_error_json(self, 404, str(exc))
        except Exception as exc:
            print(f"[lorelock] Unhandled server error on {self.path}: {exc}", file=sys.stderr)
            send_error_json(self, 500, "Internal server error.")


class LoreLockServer:
    """High-level server facade owning WorkspaceStore, JobManager, and HTTP routing."""

    def __init__(
        self,
        root_dir: Path | str,
        host: str = "127.0.0.1",
        port: int = 8765,
        *,
        debug_logging: bool = False,
        require_auth: bool = False,
        lan_mode: bool = False,
        tls: bool = False,
        tls_cert: Path | str | None = None,
        tls_key: Path | str | None = None,
        trust_proxy: bool = False,
        rate_limit_rpm: int = 0,
        byo_only: bool | None = None,
    ) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.host = host
        self.debug_logging = debug_logging
        self.require_auth = bool(require_auth)
        self.lan_mode = bool(lan_mode)
        self.tls_enabled = bool(tls)
        self.trust_proxy = bool(trust_proxy)
        self.byo_only = True if byo_only is None else bool(byo_only)
        self.scheme = "https" if self.tls_enabled else "http"
        self.tls_cert_info: dict[str, Any] | None = None

        self.store = WorkspaceStore(self.root_dir)
        src_dir = self.store.src_dir
        if str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))

        self.auth = AuthStore(self.root_dir, require_auth=self.require_auth)
        bind_clean = (self.host or "").strip().lower().strip("[]")
        self._setup_requires_token = bool(
            self.lan_mode or self.trust_proxy or bind_clean not in LOOPBACK_HOSTS
        )
        self._bootstrap_setup_token = ""
        if (
            self._setup_requires_token
            and not self.auth.has_users()
            and not (os.environ.get("LORELOCK_SETUP_TOKEN") or "").strip()
        ):
            self._bootstrap_setup_token = secrets.token_urlsafe(24)
            print(
                f"[lorelock] Initial Admin Setup Token (one-time): {self._bootstrap_setup_token}"
            )
        self.db = LoreLockDB(self.root_dir)
        self.collab = CollaborationHub()
        self.sso = SSOHelper()
        self.rate_limiter = SlidingWindowRateLimiter(rate_limit_rpm)
        self.jobs = JobManager(self.root_dir, store=self.store)
        try:
            self.store.reconcile_interrupted_books(active_slugs=self.jobs._active_slugs())
        except Exception:
            pass
        self.watcher: Any = None
        try:
            from .watcher import InboxWatcher

            self.watcher = InboxWatcher(self.root_dir, self.jobs)
        except ImportError:
            self.watcher = None
        self.router = Router()
        self._register_routes()

        self.httpd = _StudioHTTPServer((host, int(port)), _StudioRequestHandler, self)
        if self.tls_enabled:
            cert_path, key_path, cert_info = ensure_tls_certificate(
                self.store.work_dir,
                cert_path=tls_cert,
                key_path=tls_key,
            )
            ssl_ctx = build_ssl_context(cert_path, key_path)
            self.httpd.socket = ssl_ctx.wrap_socket(self.httpd.socket, server_side=True)
            self.tls_cert_info = cert_info
        self._thread: threading.Thread | None = None

    @property
    def server_address(self) -> tuple[str, int]:
        """Return `(host, bound_port)` tuple."""
        addr = self.httpd.server_address
        return str(addr[0]), int(addr[1])

    @property
    def port(self) -> int:
        """Return the bound TCP port."""
        return int(self.httpd.server_address[1])

    def start(self) -> LoreLockServer:
        """Start serving in a background daemon thread."""
        if self._thread is not None and self._thread.is_alive():
            return self
        self._thread = threading.Thread(
            target=self.httpd.serve_forever,
            name="lorelock-http-server",
            daemon=True,
        )
        self._thread.start()
        return self

    def serve_forever(self) -> None:
        """Block and serve HTTP requests until interrupted or shut down."""
        self.httpd.serve_forever()

    def shutdown(self) -> None:
        """Signal the HTTP server loop and inbox watcher to stop."""
        if getattr(self, "watcher", None) is not None and hasattr(self.watcher, "stop"):
            try:
                self.watcher.stop()
            except Exception:
                pass
        self.httpd.shutdown()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def server_close(self) -> None:
        """Close the underlying listening socket."""
        self.httpd.server_close()

    def __enter__(self) -> LoreLockServer:
        return self.start()

    def __exit__(self, *_args: Any) -> None:
        self.shutdown()
        self.server_close()

    def serve_web_asset(self, handler: BaseHTTPRequestHandler) -> bool:
        """Serve static assets from `web/`, defaulting `/` to `web/index.html`."""
        if not self.store.web_dir.is_dir():
            return False
        raw_path = handler.path.split("?", 1)[0].split("#", 1)[0]
        if raw_path == "/manifest.json":
            manifest_path = self.store.web_dir / "manifest.json"
            if manifest_path.is_file():
                send_bytes(
                    handler,
                    200,
                    manifest_path.read_bytes(),
                    "application/manifest+json; charset=utf-8",
                    headers={"Cache-Control": "no-cache"},
                )
                return True
        rel = "index.html" if raw_path in ("", "/") else raw_path.lstrip("/")
        if serve_static_file(handler, self.store.web_dir, rel):
            return True
        if "." not in Path(rel).name and not rel.startswith("api/"):
            return serve_static_file(handler, self.store.web_dir, "index.html")
        return False

    def _register_routes(self) -> None:
        r = self.router

        # Health & Dashboard
        r.add("GET", "/api/health", self._handle_health)
        r.add("GET", "/api/dashboard", self._handle_dashboard)
        r.add("GET", "/api/books", self._handle_books_list)

        # Catalog CRUD
        r.add("GET", "/api/catalog", self._handle_catalog_list)
        r.add("POST", "/api/catalog", self._handle_catalog_create)
        r.add("PUT", "/api/catalog/{slug}", self._handle_catalog_update)
        r.add("DELETE", "/api/catalog/{slug}", self._handle_catalog_delete)

        # Inbox upload
        r.add("POST", "/api/inbox/upload", self._handle_inbox_upload)

        # Book detail, delete, log, cover, export, download
        r.add("GET", "/api/books/{slug}", self._handle_book_detail)
        r.add("DELETE", "/api/books/{slug}", self._handle_book_delete)
        r.add("GET", "/api/books/{slug}/log", self._handle_book_log)
        r.add("GET", "/api/books/{slug}/cover", self._handle_book_cover_get)
        r.add("POST", "/api/books/{slug}/cover", self._handle_book_cover_post)
        r.add("POST", "/api/books/{slug}/export", self._handle_book_export)
        r.add("GET", "/api/books/{slug}/download/{fmt}", self._handle_book_download)

        # Story Bible editor endpoints
        r.add("GET", "/api/books/{slug}/bible", self._handle_bible_get)
        r.add("PUT", "/api/books/{slug}/bible", self._handle_bible_put)
        r.add("PUT", "/api/books/{slug}/bible/world-profile", self._handle_bible_world_profile)
        r.add("POST", "/api/books/{slug}/bible/characters", self._handle_bible_character_upsert)
        r.add(
            "DELETE",
            "/api/books/{slug}/bible/characters/{zh_encoded}",
            self._handle_bible_character_delete,
        )
        r.add("POST", "/api/books/{slug}/bible/hierarchies", self._handle_bible_hierarchy_upsert)
        r.add(
            "DELETE",
            "/api/books/{slug}/bible/hierarchies/{name_encoded}",
            self._handle_bible_hierarchy_delete,
        )
        r.add("POST", "/api/books/{slug}/bible/lore", self._handle_bible_lore_upsert)
        r.add(
            "DELETE",
            "/api/books/{slug}/bible/lore/{zh_encoded}",
            self._handle_bible_lore_delete,
        )
        r.add("PUT", "/api/books/{slug}/bible/recaps/{index}", self._handle_bible_recap_put)
        r.add("GET", "/api/glossary-packs", self._handle_glossary_packs_list)
        r.add("GET", "/api/glossary-packs/{pack_id}", self._handle_glossary_pack_get)
        r.add("POST", "/api/books/{slug}/bible/apply-pack", self._handle_bible_apply_pack)
        r.add("GET", "/api/books/{slug}/bible/export-glossary", self._handle_bible_export_glossary)
        r.add("POST", "/api/books/{slug}/bible/import-glossary", self._handle_bible_import_glossary)

        # Reader & Audit endpoints
        r.add("GET", "/api/books/{slug}/boilerplate", self._handle_book_boilerplate_get)
        r.add("POST", "/api/books/{slug}/boilerplate/remove", self._handle_book_boilerplate_remove)
        r.add("GET", "/api/books/{slug}/chapters", self._handle_chapters_list)
        r.add("GET", "/api/books/{slug}/chapters/{index}", self._handle_chapter_get)
        r.add(
            "GET",
            "/api/books/{slug}/chapters/{index}/prompt-preview",
            self._handle_chapter_prompt_preview,
        )
        r.add("PUT", "/api/books/{slug}/chapters/{index}", self._handle_chapter_put)
        r.add("GET", "/api/books/{slug}/audit", self._handle_book_audit)
        r.add("POST", "/api/books/{slug}/audit/overrides", self._handle_book_audit_overrides)

        # Cost Estimator
        r.add("POST", "/api/estimate", self._handle_estimate)

        # Jobs & SSE stream
        r.add("GET", "/api/jobs", self._handle_jobs_list)
        r.add("GET", "/api/jobs/{job_id}", self._handle_job_get)
        r.add("POST", "/api/jobs", self._handle_job_start)
        r.add("POST", "/api/jobs/clear", self._handle_jobs_clear)
        r.add("DELETE", "/api/jobs", self._handle_jobs_clear)
        r.add("POST", "/api/jobs/{job_id}/cancel", self._handle_job_cancel)
        r.add("GET", "/api/jobs/{job_id}/stream", self._handle_job_stream)

        # Calques & Provider Settings
        r.add("GET", "/api/calques", self._handle_calques_get)
        r.add("PUT", "/api/calques", self._handle_calques_put)
        r.add("GET", "/api/settings/providers", self._handle_settings_get)
        r.add("PUT", "/api/settings/providers", self._handle_settings_put)
        r.add("DELETE", "/api/settings/providers/{provider}", self._handle_settings_delete_key)

        # v4.0 Source Acquisition Hub
        r.add("POST", "/api/acquire/preview", self._handle_acquire_preview)
        r.add("POST", "/api/acquire/import", self._handle_acquire_import)

        # v4.0 Translation Style Profiles
        r.add("GET", "/api/profiles", self._handle_profiles_list)
        r.add("POST", "/api/profiles", self._handle_profiles_upsert)
        r.add("DELETE", "/api/profiles/{profile_id}", self._handle_profiles_delete)

        # v4.0 Inbox Watcher
        r.add("GET", "/api/watcher", self._handle_watcher_status)
        r.add("POST", "/api/watcher/start", self._handle_watcher_start)
        r.add("POST", "/api/watcher/stop", self._handle_watcher_stop)
        r.add("POST", "/api/watcher/scan", self._handle_watcher_scan)

        # v4.0 Editor Tools & Chapter Workbench Actions
        r.add("POST", "/api/books/{slug}/replace/preview", self._handle_replace_preview)
        r.add("POST", "/api/books/{slug}/replace/apply", self._handle_replace_apply)
        r.add("POST", "/api/books/{slug}/chapters/{index}/retranslate", self._handle_chapter_retranslate)
        r.add(
            "POST",
            "/api/books/{slug}/chapters/{index}/retranslate-paragraph",
            self._handle_chapter_retranslate_paragraph,
        )

        # v4.0 Personal Bookshelf, Sync & Portable Project Bundles
        r.add("GET", "/api/library", self._handle_library_get)
        r.add("PUT", "/api/library/{slug}", self._handle_library_put)
        r.add("POST", "/api/library/{slug}/bookmarks", self._handle_library_bookmark_add)
        r.add(
            "DELETE",
            "/api/library/{slug}/bookmarks/{bookmark_id}",
            self._handle_library_bookmark_delete,
        )
        r.add("POST", "/api/library/{slug}/highlights", self._handle_library_highlight_add)
        r.add(
            "DELETE",
            "/api/library/{slug}/highlights/{highlight_id}",
            self._handle_library_highlight_delete,
        )
        r.add("POST", "/api/library/sync", self._handle_library_sync)
        r.add("GET", "/api/books/{slug}/bundle", self._handle_book_bundle_export)
        r.add("POST", "/api/bundles/import", self._handle_bundle_import)

        # v4.0 Analytics & Global Search
        r.add("GET", "/api/analytics", self._handle_analytics_global)
        r.add("GET", "/api/analytics/export.csv", self._handle_analytics_csv)
        r.add("GET", "/api/books/{slug}/analytics", self._handle_analytics_book)
        r.add("GET", "/api/search", self._handle_global_search)

        # v4.0 Network Sharing, QR Codes & OPDS Catalog Feeds
        r.add("GET", "/api/network/share", self._handle_network_share)
        r.add("GET", "/api/network/qr", self._handle_network_qr)
        r.add("GET", "/opds", self._handle_opds_root)
        r.add("GET", "/opds/all", self._handle_opds_all)
        r.add("GET", "/opds/genres", self._handle_opds_genres)
        r.add("GET", "/opds/genres/{genre}", self._handle_opds_genre_feed)
        r.add("GET", "/opds/search", self._handle_opds_search)
        r.add("GET", "/opds/search.xml", self._handle_opds_opensearch)

        # v5.0 Auth, Sessions & RBAC
        r.add("GET", "/api/auth/status", self._handle_auth_status)
        r.add("POST", "/api/auth/setup", self._handle_auth_setup)
        r.add("POST", "/api/auth/login", self._handle_auth_login)
        r.add("POST", "/api/auth/logout", self._handle_auth_logout)
        r.add("GET", "/api/auth/me", self._handle_auth_me)
        r.add("PUT", "/api/auth/me/password", self._handle_auth_me_password)
        r.add("GET", "/api/auth/users", self._handle_auth_users_list)
        r.add("POST", "/api/auth/users", self._handle_auth_users_create)
        r.add("PUT", "/api/auth/users/{username}", self._handle_auth_users_update)
        r.add("DELETE", "/api/auth/users/{username}", self._handle_auth_users_delete)
        r.add("PUT", "/api/auth/config", self._handle_auth_config_put)
        r.add("POST", "/api/auth/tokens", self._handle_auth_token_create)
        r.add("DELETE", "/api/auth/tokens/{token_id}", self._handle_auth_token_delete)

        # v7.0 Workspaces / Multi-Tenant Isolation
        r.add("GET", "/api/workspaces", self._handle_workspaces_list)
        r.add("POST", "/api/workspaces", self._handle_workspaces_create)
        r.add("DELETE", "/api/workspaces/{workspace_id}", self._handle_workspaces_delete)

        # v5.0 Neural Audiobook Exporter
        r.add("GET", "/api/audiobook/backends", self._handle_audiobook_backends)
        r.add("GET", "/api/books/{slug}/audiobook", self._handle_audiobook_status)

        # v6.0 Auth Password Reset, OIDC SSO & TLS / Security
        r.add("POST", "/api/auth/reset-token", self._handle_auth_reset_token_create)
        r.add("POST", "/api/auth/reset-password", self._handle_auth_reset_password)
        r.add("GET", "/api/auth/oidc/config", self._handle_auth_oidc_config)
        r.add("GET", "/api/auth/oidc/login", self._handle_auth_oidc_login)
        r.add("GET", "/api/auth/oidc/callback", self._handle_auth_oidc_callback)
        r.add("GET", "/api/security/tls", self._handle_security_tls_get)
        r.add("POST", "/api/security/tls/generate", self._handle_security_tls_generate)

        # v6.0 Languages, OCR & Illustrations
        r.add("GET", "/api/languages", self._handle_languages_list)
        r.add("POST", "/api/ocr/import", self._handle_ocr_import)
        r.add("GET", "/api/books/{slug}/illustrations", self._handle_book_illustrations_list)
        r.add("GET", "/api/books/{slug}/illustrations/{filename}", self._handle_book_illustration_file)

        # v6.0 Multi-Voice Audiobook Casting & Script Preview
        r.add("GET", "/api/books/{slug}/audiobook/cast", self._handle_audiobook_cast_get)
        r.add("PUT", "/api/books/{slug}/audiobook/cast", self._handle_audiobook_cast_put)
        r.add("POST", "/api/books/{slug}/audiobook/cast/auto", self._handle_audiobook_cast_auto)
        r.add("POST", "/api/books/{slug}/audiobook/script-preview", self._handle_audiobook_script_preview)

        # v6.0 SQLite WAL Engine, FTS5 Search, Revisions, Comments & SSE Collaboration
        r.add("GET", "/api/db/status", self._handle_db_status)
        r.add("POST", "/api/db/sync", self._handle_db_sync)
        r.add("GET", "/api/db/search", self._handle_db_search)
        r.add("GET", "/api/books/{slug}/chapters/{index}/revisions", self._handle_chapter_revisions_list)
        r.add(
            "POST",
            "/api/books/{slug}/chapters/{index}/revisions/{rev_id}/restore",
            self._handle_chapter_revision_restore,
        )
        r.add("GET", "/api/books/{slug}/chapters/{index}/comments", self._handle_chapter_comments_list)
        r.add("POST", "/api/books/{slug}/chapters/{index}/comments", self._handle_chapter_comments_add)
        r.add(
            "PUT",
            "/api/books/{slug}/chapters/{index}/comments/{comment_id}",
            self._handle_chapter_comments_update,
        )
        r.add(
            "DELETE",
            "/api/books/{slug}/chapters/{index}/comments/{comment_id}",
            self._handle_chapter_comments_delete,
        )
        r.add("GET", "/api/collab/events", self._handle_collab_events)
        r.add("POST", "/api/collab/presence", self._handle_collab_presence)
        r.add("GET", "/api/ws/collab/{slug}/{index}", self._handle_collab_ws)

        # v6.0 Native Windows Task Scheduler
        r.add("GET", "/api/scheduler/windows", self._handle_windows_scheduler_status)
        r.add("POST", "/api/scheduler/windows/install", self._handle_windows_scheduler_install)
        r.add("POST", "/api/scheduler/windows/remove", self._handle_windows_scheduler_remove)
        r.add("POST", "/api/scheduler/windows/run-now", self._handle_windows_scheduler_run_now)

        # Local Folder Discovery & Open-Folder
        r.add("GET", "/api/system/paths", self._handle_system_paths)
        r.add("POST", "/api/system/open-folder", self._handle_system_open_folder)

    # ------------------------------------------------------------------
    # Tenant / Workspace Isolation Helpers
    # ------------------------------------------------------------------

    def _requested_workspace_filter(self, handler: BaseHTTPRequestHandler) -> str | None:
        """Read optional `?workspace=` query param or `X-LoreLock-Workspace` header."""
        q = parse_query_params(handler.path)
        raw = (
            get_query_param(q, "workspace")
            or handler.headers.get("X-LoreLock-Workspace")
            or ""
        ).strip()
        if not raw or raw.lower() == "all":
            return None
        return validate_workspace_id(raw)

    def _user_workspaces(self, user: dict[str, Any] | None) -> set[str]:
        """Extract normalized workspace set for an authenticated user."""
        if not isinstance(user, dict):
            return {DEFAULT_WORKSPACE_ID}
        ws_set: set[str] = set()
        raw_primary = str(user.get("workspace") or "").strip()
        if raw_primary:
            ws_set.add(validate_workspace_id(raw_primary))
        raw_list = user.get("workspaces")
        if isinstance(raw_list, list):
            for item in raw_list:
                if str(item or "").strip():
                    ws_set.add(validate_workspace_id(str(item)))
        if not ws_set:
            ws_set.add(DEFAULT_WORKSPACE_ID)
        return ws_set

    def _effective_workspaces(self, handler: BaseHTTPRequestHandler) -> set[str] | None:
        """Return allowed workspace IDs for `handler`, or None when unrestricted."""
        req_ws = self._requested_workspace_filter(handler)
        if not self.auth.is_enabled():
            return {req_ws} if req_ws else None

        user = getattr(handler, "current_user", None)
        if not isinstance(user, dict):
            return {req_ws} if req_ws else None
        if role_allows(str(user.get("role") or ""), "admin"):
            return {req_ws} if req_ws else None

        member_ws = self._user_workspaces(user)
        if req_ws is not None:
            if req_ws not in member_ws:
                raise ForbiddenError(f"Access denied to workspace {req_ws!r}.")
            return {req_ws}
        return member_ws

    def _resolve_write_workspace(
        self,
        handler: BaseHTTPRequestHandler,
        requested: str | None = None,
    ) -> str:
        """Resolve and authorize target workspace ID when creating or importing a book."""
        req_clean = str(requested or "").strip()
        if req_clean:
            candidate = validate_workspace_id(req_clean)
        else:
            candidate = self._requested_workspace_filter(handler) or ""

        if not self.auth.is_enabled():
            return validate_workspace_id(candidate or DEFAULT_WORKSPACE_ID)

        user = getattr(handler, "current_user", None)
        if not isinstance(user, dict):
            return validate_workspace_id(candidate or DEFAULT_WORKSPACE_ID)
        if role_allows(str(user.get("role") or ""), "admin"):
            return validate_workspace_id(candidate or str(user.get("workspace") or DEFAULT_WORKSPACE_ID))

        member_ws = self._user_workspaces(user)
        resolved = validate_workspace_id(candidate or str(user.get("workspace") or DEFAULT_WORKSPACE_ID))
        if resolved not in member_ws:
            raise ForbiddenError(f"Access denied to workspace {resolved!r}.")
        return resolved

    def _assert_book_access(self, handler: BaseHTTPRequestHandler, slug: str) -> str:
        """Validate `slug` and verify the caller's workspace grants access to that book."""
        valid = validate_slug(slug)
        allowed = self._effective_workspaces(handler)
        if allowed is not None:
            book_ws = self.store.get_book_workspace(valid)
            if book_ws not in allowed:
                raise ForbiddenError(
                    f"Book {valid!r} belongs to workspace {book_ws!r}, outside your access."
                )
        return valid

    def _allowed_slugs_for_request(self, handler: BaseHTTPRequestHandler) -> set[str] | None:
        """Return the set of book slugs accessible to `handler`, or None when unrestricted."""
        allowed = self._effective_workspaces(handler)
        return self.store.list_accessible_slugs(allowed)

    def _handle_workspaces_list(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        user = getattr(handler, "current_user", None)
        is_admin = (not self.auth.is_enabled()) or (
            isinstance(user, dict) and role_allows(str(user.get("role") or ""), "admin")
        )
        allowed = None if is_admin else self._user_workspaces(user)
        workspaces = self.store.list_workspaces(allowed_workspaces=allowed)
        active_ws = (
            self._requested_workspace_filter(handler)
            or (str(user.get("workspace") or DEFAULT_WORKSPACE_ID) if isinstance(user, dict) else DEFAULT_WORKSPACE_ID)
        )
        send_json(
            handler,
            200,
            {
                "workspaces": workspaces,
                "count": len(workspaces),
                "active_workspace": active_ws,
                "is_admin": is_admin,
            },
        )

    def _handle_workspaces_create(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Workspace payload must be a JSON object.")
        ws_id = str(payload.get("id") or payload.get("workspace_id") or "").strip()
        name = str(payload.get("name") or "").strip()
        description = str(payload.get("description") or "").strip()
        ws = self.store.create_workspace(ws_id, name=name, description=description)
        send_json(handler, 201, {"workspace": ws})

    def _handle_workspaces_delete(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        ws_id = validate_workspace_id(params["workspace_id"])
        res = self.store.delete_workspace(ws_id)
        reassigned_users = self.auth.reassign_workspace_users(ws_id, DEFAULT_WORKSPACE_ID)
        res["reassigned_users"] = reassigned_users
        send_json(handler, 200, res)

    # ------------------------------------------------------------------
    # Health, Dashboard, Catalog, Inbox
    # ------------------------------------------------------------------

    def _handle_health(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        dash = self.store.get_dashboard()
        db_status = self.db.status()
        send_json(
            handler,
            200,
            {
                "status": "ok",
                "version": SERVER_VERSION,
                "python": platform.python_version(),
                "workspace": str(self.root_dir),
                "books_count": dash["totals"]["books"],
                "active_jobs": self.jobs.active_count(),
                "auth_enabled": self.auth.is_enabled(),
                "tracker_running": False,
                "tls_enabled": self.tls_enabled,
                "scheme": self.scheme,
                "db_wal": bool(db_status.get("wal_active", False)),
                "byo_only": self.byo_only,
            },
        )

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

        result = self.store.save_inbox_upload(
            filename, data_bytes, slug=slug, overwrite=overwrite
        )
        send_json(handler, 201, result)

    # ------------------------------------------------------------------
    # Book Detail, Log, Cover, Export, Download
    # ------------------------------------------------------------------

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
            reader_api_mod.invalidate_audit_cache(self.store.work_dir, slug)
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

        detail = self.store.get_book_detail(slug)
        cover_path = self.store.find_cover_file(slug)

        if cover_path is None and auto:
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

        serve_static_file(handler, self.store.work_book_dir(slug), cover_path.name)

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

    # ------------------------------------------------------------------
    # Story Bible Editor Endpoints
    # ------------------------------------------------------------------

    def _bible_path(self, slug: str) -> Path:
        valid = validate_slug(slug)
        return resolve_contained_path(self.store.work_book_dir(valid), "story_bible.json")

    def _load_bible_dict(self, slug: str) -> tuple[Path, dict[str, Any]]:
        bible_path = self._bible_path(slug)
        if not bible_path.is_file():
            raise FileNotFoundError(f"story_bible.json not found for slug {slug!r}.")
        data = json.loads(bible_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("story_bible.json must contain a JSON object.")
        data.setdefault("world_profile", {})
        data.setdefault("characters", [])
        data.setdefault("hierarchies", [])
        data.setdefault("lore_entries", [])
        data.setdefault("chapter_recaps", [])
        return bible_path, data

    def _handle_bible_get(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        handled, result = _try_delegate(
            "server.bible_api",
            ("get_bible", "load_bible"),
            {"work_dir": self.store.work_dir, "slug": slug},
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            result = {"slug": slug, "exists": True, "bible": bible}
        send_json(handler, 200, result)

    def _handle_bible_put(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Story Bible payload must be a JSON object.")
        bible_payload = payload.get("bible") if isinstance(payload.get("bible"), dict) and "world_profile" not in payload else payload
        handled, result = _try_delegate(
            "server.bible_api",
            ("save_bible", "put_bible", "update_bible"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "bible_data": bible_payload,
            },
        )
        if not handled:
            for key in ("world_profile", "characters", "hierarchies", "lore_entries", "chapter_recaps"):
                if key not in bible_payload:
                    raise ValueError(f"Missing required Story Bible section: {key!r}")
            atomic_write_json(bible_path, bible_payload, backup=True)
            result = {"saved": True, "bible": bible_payload}
        send_json(handler, 200, result)

    def _handle_bible_world_profile(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("world_profile payload must be a JSON object.")
        handled, result = _try_delegate(
            "server.bible_api",
            ("update_world_profile",),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "profile": payload,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            wp = dict(bible.get("world_profile") or {})
            for k in ("genre", "tone", "naming_rules", "discovered_topics"):
                if k in payload:
                    wp[k] = payload[k]
            bible["world_profile"] = wp
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "world_profile": wp}
        send_json(handler, 200, result)

    def _handle_bible_character_upsert(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Character payload must be a JSON object.")
        handled, result = _try_delegate(
            "server.bible_api",
            ("upsert_character", "save_character", "add_character"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "char_data": payload,
                "original_zh": payload.get("original_zh"),
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            zh = str(payload.get("zh", "")).strip()
            en = str(payload.get("en", "")).strip()
            if not zh or not en:
                raise ValueError("Character requires non-empty 'zh' and 'en'.")
            entry = {
                "zh": zh,
                "en": en,
                "aliases": [str(a).strip() for a in (payload.get("aliases") or []) if str(a).strip()],
                "gender": str(payload.get("gender") or "unknown").strip() or "unknown",
                "role": str(payload.get("role") or "").strip(),
                "address_notes": str(payload.get("address_notes") or "").strip(),
                "speech_style": str(payload.get("speech_style") or "").strip(),
            }
            chars = list(bible.get("characters") or [])
            idx = next((i for i, c in enumerate(chars) if isinstance(c, dict) and c.get("zh") == zh), None)
            if idx is None:
                chars.append(entry)
            else:
                chars[idx] = entry
            bible["characters"] = chars
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "character": entry}
        send_json(handler, 200, result)

    def _handle_bible_character_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        zh = params["zh_encoded"].strip()
        bible_path = self._bible_path(slug)
        handled, result = _try_delegate(
            "server.bible_api",
            ("delete_character", "remove_character"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "zh": zh,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            chars = list(bible.get("characters") or [])
            remaining = [c for c in chars if not (isinstance(c, dict) and c.get("zh") == zh)]
            if len(remaining) == len(chars):
                raise FileNotFoundError(f"Character not found: {zh!r}")
            bible["characters"] = remaining
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "deleted": zh}
        send_json(handler, 200, result)

    def _handle_bible_hierarchy_upsert(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Hierarchy payload must be a JSON object.")
        handled, result = _try_delegate(
            "server.bible_api",
            ("upsert_hierarchy", "save_hierarchy", "add_hierarchy"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "hierarchy_data": payload,
                "original_name": payload.get("original_name"),
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            name = str(payload.get("name", "")).strip()
            if not name:
                raise ValueError("Hierarchy requires non-empty 'name'.")
            tiers_raw = payload.get("tiers") or []
            if not isinstance(tiers_raw, list):
                raise ValueError("Hierarchy 'tiers' must be a list.")
            tiers = [
                {
                    "order": int(t.get("order", i)),
                    "zh": str(t.get("zh", "")).strip(),
                    "en": str(t.get("en", "")).strip(),
                }
                for i, t in enumerate(tiers_raw, start=1)
                if isinstance(t, dict)
            ]
            entry = {"name": name, "tiers": tiers}
            ladders = list(bible.get("hierarchies") or [])
            idx = next((i for i, h in enumerate(ladders) if isinstance(h, dict) and h.get("name") == name), None)
            if idx is None:
                ladders.append(entry)
            else:
                ladders[idx] = entry
            bible["hierarchies"] = ladders
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "hierarchy": entry}
        send_json(handler, 200, result)

    def _handle_bible_hierarchy_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        name = params["name_encoded"].strip()
        bible_path = self._bible_path(slug)
        handled, result = _try_delegate(
            "server.bible_api",
            ("delete_hierarchy", "remove_hierarchy"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "name": name,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            ladders = list(bible.get("hierarchies") or [])
            remaining = [h for h in ladders if not (isinstance(h, dict) and h.get("name") == name)]
            if len(remaining) == len(ladders):
                raise FileNotFoundError(f"Hierarchy not found: {name!r}")
            bible["hierarchies"] = remaining
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "deleted": name}
        send_json(handler, 200, result)

    def _handle_bible_lore_upsert(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Lore entry payload must be a JSON object.")
        handled, result = _try_delegate(
            "server.bible_api",
            ("upsert_lore", "upsert_lore_entry", "save_lore", "add_lore"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "lore_data": payload,
                "original_zh": payload.get("original_zh"),
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            zh = str(payload.get("zh", "")).strip()
            en = str(payload.get("en", "")).strip()
            if not zh or not en:
                raise ValueError("Lore entry requires non-empty 'zh' and 'en'.")
            entry = {
                "topic": str(payload.get("topic") or "general").strip(),
                "zh": zh,
                "en": en,
                "usage_note": str(payload.get("usage_note") or "").strip(),
            }
            lore = list(bible.get("lore_entries") or [])
            idx = next((i for i, item in enumerate(lore) if isinstance(item, dict) and item.get("zh") == zh), None)
            if idx is None:
                lore.append(entry)
            else:
                lore[idx] = entry
            bible["lore_entries"] = lore
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "lore_entry": entry}
        send_json(handler, 200, result)

    def _handle_bible_lore_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        zh = params["zh_encoded"].strip()
        bible_path = self._bible_path(slug)
        handled, result = _try_delegate(
            "server.bible_api",
            ("delete_lore", "delete_lore_entry", "remove_lore"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "zh": zh,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            lore = list(bible.get("lore_entries") or [])
            remaining = [item for item in lore if not (isinstance(item, dict) and item.get("zh") == zh)]
            if len(remaining) == len(lore):
                raise FileNotFoundError(f"Lore entry not found: {zh!r}")
            bible["lore_entries"] = remaining
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "deleted": zh}
        send_json(handler, 200, result)

    def _handle_bible_recap_put(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        bible_path = self._bible_path(slug)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Recap payload must be a JSON object.")
        recap_text = str(payload.get("recap", "")).strip()
        handled, result = _try_delegate(
            "server.bible_api",
            ("update_recap", "upsert_recap", "put_recap"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": chapter_idx,
                "recap_text": recap_text,
            },
        )
        if not handled:
            _, bible = self._load_bible_dict(slug)
            recaps = list(bible.get("chapter_recaps") or [])
            pos = next(
                (i for i, r in enumerate(recaps) if isinstance(r, dict) and int(r.get("index", -1)) == chapter_idx),
                None,
            )
            item = {"index": chapter_idx, "recap": recap_text}
            if pos is None:
                recaps.append(item)
                recaps.sort(key=lambda r: int(r.get("index", 0)))
            else:
                recaps[pos] = item
            bible["chapter_recaps"] = recaps
            atomic_write_json(bible_path, bible, backup=True)
            result = {"saved": True, "recap": item}
        send_json(handler, 200, result)

    def _handle_glossary_packs_list(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        q = parse_query_params(handler.path)
        lang = get_query_param(q, "lang")
        mod = self._import_module("glossary_packs")
        packs = mod.list_glossary_packs(lang=lang)
        send_json(handler, 200, {"packs": packs, "count": len(packs)})

    def _handle_glossary_pack_get(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        pack_id = str(params.get("pack_id") or "").strip()
        mod = self._import_module("glossary_packs")
        pack = mod.get_glossary_pack(pack_id)
        send_json(handler, 200, {"pack": pack})

    def _handle_bible_apply_pack(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Apply-pack payload must be a JSON object.")
        pack_id = str(payload.get("pack_id") or "").strip()
        if not pack_id:
            raise ValueError("Missing required 'pack_id'.")
        overwrite = bool(payload.get("overwrite", False))
        filter_to_chapters = bool(payload.get("filter_to_chapters", False))
        mod = self._import_module("server.bible_api")
        result = mod.apply_glossary_pack(
            self.store.work_dir,
            slug,
            pack_id,
            overwrite=overwrite,
            filter_to_chapters=filter_to_chapters,
        )
        send_json(handler, 200, result)

    def _handle_bible_export_glossary(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        q = parse_query_params(handler.path)
        fmt = (get_query_param(q, "format", "json") or "json").strip().lower()
        download = get_query_bool(q, "download", True)
        mod = self._import_module("server.bible_api")
        raw_bytes, mime, filename = mod.export_book_safe_glossary(
            self.store.work_dir, slug, fmt=fmt
        )
        if not download and fmt == "json":
            send_json(handler, 200, json.loads(raw_bytes.decode("utf-8")))
            return
        headers = {"Content-Disposition": _content_disposition_header(filename)}
        send_bytes(handler, 200, raw_bytes, mime, headers=headers)

    def _handle_bible_import_glossary(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Import-glossary payload must be a JSON object.")
        overwrite = bool(payload.get("overwrite", False))
        if isinstance(payload.get("csv"), str):
            glossary_input: dict[str, Any] | str = str(payload["csv"])
        elif isinstance(payload.get("glossary"), dict):
            glossary_input = dict(payload["glossary"])
        else:
            glossary_input = payload
        mod = self._import_module("server.bible_api")
        result = mod.import_book_safe_glossary(
            self.store.work_dir,
            slug,
            glossary_input,
            overwrite=overwrite,
        )
        send_json(handler, 200, result)

    # ------------------------------------------------------------------
    # Reader & Audit Endpoints
    # ------------------------------------------------------------------

    def _reader_paths(self, slug: str) -> tuple[Path, Path, Path]:
        valid = validate_slug(slug)
        work_dir = self.store.work_book_dir(valid)
        return (
            resolve_contained_path(work_dir, "chapters.json"),
            resolve_contained_path(work_dir, "translated.json"),
            resolve_contained_path(work_dir, "story_bible.json"),
        )

    def _handle_book_boilerplate_get(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        chapters_path, _, _ = self._reader_paths(slug)
        if not chapters_path.is_file():
            send_json(handler, 200, {"slug": slug, "candidates": []})
            return
        raw = json.loads(chapters_path.read_text(encoding="utf-8"))
        chapters = raw if isinstance(raw, list) else []
        ingest_mod = self._import_module("01_ingest")
        candidates = ingest_mod.detect_repeated_boilerplate(chapters)
        send_json(handler, 200, {"slug": slug, "candidates": candidates})

    def _handle_book_boilerplate_remove(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict) or not isinstance(payload.get("lines"), list):
            raise ValueError("Payload must include a 'lines' array.")
        selected = [str(x).strip() for x in payload["lines"] if str(x).strip()]
        if not selected:
            raise ValueError("Select at least one line to remove.")
        chapters_path, _, _ = self._reader_paths(slug)
        if not chapters_path.is_file():
            raise FileNotFoundError(f"chapters.json not found for {slug!r}.")
        raw = json.loads(chapters_path.read_text(encoding="utf-8"))
        chapters = raw if isinstance(raw, list) else []
        ingest_mod = self._import_module("01_ingest")
        updated, stats = ingest_mod.remove_selected_boilerplate_lines(chapters, selected)
        atomic_write_json(chapters_path, updated, backup=True)
        remaining = ingest_mod.detect_repeated_boilerplate(updated)
        send_json(
            handler,
            200,
            {
                "ok": True,
                "slug": slug,
                "stats": stats,
                "remaining_candidates": remaining,
            },
        )

    def _handle_chapters_list(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        chapters_path, translated_path, _ = self._reader_paths(slug)
        q = parse_query_params(handler.path)
        page = max(1, int(get_query_param(q, "page", "1") or "1"))
        page_size = max(1, min(500, int(get_query_param(q, "page_size", "50") or "50")))
        search = (get_query_param(q, "q") or get_query_param(q, "search") or "").strip()
        qa_filter = (get_query_param(q, "qa_status") or get_query_param(q, "status") or "").strip()

        handled, result = _try_delegate(
            "server.reader_api",
            ("list_chapters", "get_chapters"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "page": page,
                "page_size": page_size,
                "status": qa_filter or None,
                "search": search or None,
            },
        )
        if handled:
            send_json(handler, 200, result)
            return

        if not chapters_path.is_file() and not translated_path.is_file():
            raise FileNotFoundError(f"No chapters or translation data found for {slug!r}.")

        raw_list = json.loads(chapters_path.read_text(encoding="utf-8")) if chapters_path.is_file() else []
        tr_payload = json.loads(translated_path.read_text(encoding="utf-8")) if translated_path.is_file() else {}
        tr_by_idx = {
            int(ch["index"]): ch
            for ch in (tr_payload.get("chapters") or [])
            if isinstance(ch, dict) and "index" in ch
        }
        raw_by_idx = {
            int(ch["index"]): ch
            for ch in raw_list
            if isinstance(ch, dict) and "index" in ch
        }
        all_indices = sorted(set(raw_by_idx) | set(tr_by_idx))
        items: list[dict[str, Any]] = []
        for idx in all_indices:
            raw_ch = raw_by_idx.get(idx, {})
            tr_ch = tr_by_idx.get(idx, {})
            translation = str(tr_ch.get("translation", ""))
            first_line = next((ln.strip() for ln in translation.splitlines() if ln.strip()), "")
            qa_status = str(tr_ch.get("qa_status") or ("untranslated" if not tr_ch else "unknown"))
            item = {
                "index": idx,
                "source_title": raw_ch.get("title") or tr_ch.get("source_title") or f"Chapter {idx}",
                "translated_title": first_line.lstrip("# ").strip() if first_line.startswith("##") else "",
                "hanzi_count": int(raw_ch.get("hanzi_count") or tr_ch.get("hanzi_count") or 0),
                "english_word_count": int(tr_ch.get("english_word_count") or 0),
                "completeness_ratio": tr_ch.get("completeness_ratio"),
                "qa_status": qa_status,
                "qa_issues": tr_ch.get("qa_issues") or [],
                "retries": int(tr_ch.get("retries") or 0),
                "has_translation": bool(translation.strip()),
            }
            if qa_filter and qa_status.lower() != qa_filter:
                continue
            if search:
                hay = f"{idx} {item['source_title']} {item['translated_title']}".lower()
                if search not in hay:
                    continue
            items.append(item)

        total = len(items)
        start = (page - 1) * page_size
        end = start + page_size
        send_json(
            handler,
            200,
            {
                "slug": slug,
                "total": total,
                "page": page,
                "page_size": page_size,
                "chapters": items[start:end],
            },
        )

    def _handle_chapter_get(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc

        chapters_path, translated_path, bible_path = self._reader_paths(slug)
        handled, result = _try_delegate(
            "server.reader_api",
            ("get_chapter",),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": idx,
            },
        )
        if handled:
            db_ch = self.db.get_chapter(slug, idx)
            if isinstance(result, dict):
                result["version"] = int(db_ch["version"]) if db_ch else 1
            send_json(handler, 200, result)
            return

        raw_ch = None
        if chapters_path.is_file():
            for ch in json.loads(chapters_path.read_text(encoding="utf-8")):
                if isinstance(ch, dict) and int(ch.get("index", -1)) == idx:
                    raw_ch = ch
                    break

        tr_ch = None
        if translated_path.is_file():
            tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
            for ch in tr_data.get("chapters") or []:
                if isinstance(ch, dict) and int(ch.get("index", -1)) == idx:
                    tr_ch = ch
                    break

        if raw_ch is None and tr_ch is None:
            raise FileNotFoundError(f"Chapter {idx} not found for slug {slug!r}.")

        db_ch = self.db.get_chapter(slug, idx)
        send_json(
            handler,
            200,
            {
                "slug": slug,
                "index": idx,
                "raw": raw_ch,
                "translated": tr_ch,
                "version": int(db_ch["version"]) if db_ch else 1,
            },
        )

    def _persist_chapter_translation(
        self,
        slug: str,
        idx: int,
        clean_translation: str,
        *,
        expected_version: int | None = None,
        editor_name: str = "studio",
        edit_comment: str = "",
        qa_status: str | None = None,
        tl_notes: Any = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Persist chapter translation to SQLite OCC, `translated.json`, and `translated.md`."""
        _, translated_path, _ = self._reader_paths(slug)
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")

        # Seed SQLite chapter row if absent so OCC checks work on first edit
        if self.db.get_chapter(slug, idx) is None:
            try:
                existing_tr = json.loads(translated_path.read_text(encoding="utf-8"))
                existing_ch = next(
                    (
                        c
                        for c in (existing_tr.get("chapters") or [])
                        if isinstance(c, dict) and int(c.get("index", -1)) == idx
                    ),
                    None,
                )
                if existing_ch is not None:
                    self.db.save_chapter_occ(
                        slug,
                        idx,
                        str(existing_ch.get("translation") or ""),
                        expected_version=None,
                        editor="sync",
                        en_title=str(existing_ch.get("en_title") or ""),
                        qa_status=str(existing_ch.get("qa_status") or "passed_first_try"),
                        qa_issues=list(existing_ch.get("qa_issues") or []),
                    )
            except Exception:
                pass

        saved_db = self.db.save_chapter_occ(
            slug,
            idx,
            clean_translation,
            expected_version=expected_version,
            editor=editor_name,
            comment=edit_comment,
            qa_status=str(qa_status or "manual_edit"),
        )

        handled, result = _try_delegate(
            "server.reader_api",
            ("update_chapter_translation", "update_chapter", "save_chapter", "put_chapter"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": idx,
                "translation": clean_translation,
                "tl_notes": tl_notes,
            },
        )
        if handled:
            if isinstance(result, dict):
                result["version"] = int(saved_db["version"])
            self.collab.broadcast(
                "chapter_updated",
                {"slug": slug, "index": idx, "version": int(saved_db["version"]), "editor": editor_name},
            )
            return saved_db, result

        tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
        chapters = tr_data.get("chapters") or []
        target = next(
            (ch for ch in chapters if isinstance(ch, dict) and int(ch.get("index", -1)) == idx),
            None,
        )
        if target is None:
            raise FileNotFoundError(f"Translated chapter {idx} not found for slug {slug!r}.")

        word_count = len(WORD_COUNT_RE.findall(clean_translation))
        hanzi_count = int(target.get("hanzi_count") or 0)
        ratio = round(word_count / hanzi_count, 4) if hanzi_count > 0 else 0.0

        target["translation"] = clean_translation
        target["english_word_count"] = word_count
        target["completeness_ratio"] = ratio
        if qa_status is not None:
            target["qa_status"] = str(qa_status)
        elif HANZI_CHAR_RE.search(clean_translation):
            target["qa_status"] = "edited_needs_review"
        else:
            target["qa_status"] = "manual_edit"
            target["qa_issues"] = []

        atomic_write_json(translated_path, tr_data, backup=True)
        md_path = resolve_contained_path(self.store.work_book_dir(slug), "translated.md")
        atomic_write_text(md_path, _rebuild_translated_md(chapters), backup=False)

        self.collab.broadcast(
            "chapter_updated",
            {"slug": slug, "index": idx, "version": int(saved_db["version"]), "editor": editor_name},
        )
        return saved_db, {"slug": slug, "index": idx, "version": int(saved_db["version"]), "chapter": target}

    def _handle_chapter_put(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc

        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Chapter update payload must be a JSON object.")

        translation = payload.get("translation")
        if translation is None or not str(translation).strip():
            raise ValueError("Chapter update requires non-empty 'translation'.")
        clean_translation = str(translation).strip()

        raw_expected = payload.get("expected_version")
        expected_version = int(raw_expected) if raw_expected is not None and str(raw_expected).strip() != "" else None
        user_obj = getattr(handler, "current_user", None)
        editor_name = (
            str(user_obj.get("username") or "").strip()
            if isinstance(user_obj, dict)
            else ""
        ) or "studio"
        edit_comment = str(payload.get("comment") or "").strip()
        qa_status = str(payload["qa_status"]) if "qa_status" in payload else None

        saved_db, response_body = self._persist_chapter_translation(
            slug,
            idx,
            clean_translation,
            expected_version=expected_version,
            editor_name=editor_name,
            edit_comment=edit_comment,
            qa_status=qa_status,
            tl_notes=payload.get("tl_notes"),
        )
        self.collab.reset_room(
            slug,
            idx,
            text=clean_translation,
            version=int(saved_db["version"]),
            editor=editor_name,
        )
        send_json(handler, 200, response_body)

    def _handle_book_audit(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        chapters_path, translated_path, bible_path = self._reader_paths(slug)
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")

        refresh = get_query_bool(parse_query_params(handler.path), "refresh", False)
        handled, result = _try_delegate(
            "server.reader_api",
            ("run_book_audit", "get_audit", "run_audit", "audit_book"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "force_refresh": refresh,
            },
        )
        if handled:
            send_json(handler, 200, result)
            return

        audit_mod = importlib.import_module("05_audit")
        translated_data = json.loads(translated_path.read_text(encoding="utf-8"))
        raw_chapters = (
            json.loads(chapters_path.read_text(encoding="utf-8"))
            if chapters_path.is_file()
            else None
        )
        bible = (
            json.loads(bible_path.read_text(encoding="utf-8"))
            if bible_path.is_file()
            else None
        )
        report = audit_mod.audit_translations(
            translated_data, raw_chapters=raw_chapters, bible=bible
        )
        send_json(handler, 200, {"slug": slug, "audit": report})

    def _handle_book_audit_overrides(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        _, translated_path, _ = self._reader_paths(slug)
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")
        payload = read_json_body(handler, allow_empty=False)
        if not isinstance(payload, dict):
            raise ValueError("Audit override payload must be a JSON object.")
        accepted = bool(payload.get("accepted", True))
        kind = str(payload.get("kind") or "hanzi").strip().lower()
        default_reason = "intentional_ending" if kind == "truncated" else "wordplay"
        reason = str(payload.get("reason") or default_reason)

        reader_api_mod = self._import_module("server.reader_api")
        if "chapter_indices" in payload:
            raw_indices = payload["chapter_indices"]
            if not isinstance(raw_indices, list) or not raw_indices:
                raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")
            chapter_indices: list[int] = []
            for raw_item in raw_indices:
                if isinstance(raw_item, bool):
                    raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")
                try:
                    item_int = int(raw_item)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        "chapter_indices must be a non-empty list of integers >= 1."
                    ) from exc
                if item_int < 1:
                    raise ValueError("chapter_indices must be a non-empty list of integers >= 1.")
                chapter_indices.append(item_int)
            result = reader_api_mod.set_audit_overrides_bulk(
                self.store.work_dir,
                slug,
                chapter_indices,
                accepted,
                kind=kind,
                reason=reason,
            )
        else:
            if "chapter_index" not in payload:
                raise ValueError("Missing required field: chapter_index")
            try:
                chapter_index = int(payload["chapter_index"])
            except (TypeError, ValueError) as exc:
                raise ValueError("chapter_index must be an integer.") from exc
            if chapter_index < 1:
                raise ValueError("chapter_index must be >= 1.")
            result = reader_api_mod.set_audit_override(
                self.store.work_dir,
                slug,
                chapter_index,
                accepted,
                kind=kind,
                reason=reason,
            )
        send_json(handler, 200, {"ok": True, **result})

    # ------------------------------------------------------------------
    # Cost Estimator
    # ------------------------------------------------------------------

    def _handle_estimate(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Estimate payload must be a JSON object.")

        try:
            est_mod = importlib.import_module("cost_estimator")
        except ImportError as exc:
            raise HttpRequestError(501, f"Cost estimator module unavailable: {exc}") from exc

        slug = payload.get("slug")
        est_opts = {
            "provider": payload.get("provider") or payload.get("pass2_provider") or "anthropic",
            "pass1_worker_model": payload.get("pass1_worker_model") or payload.get("pass1_model"),
            "pass1_anchor_model": payload.get("pass1_anchor_model"),
            "pass2_model": payload.get("pass2_model") or payload.get("model"),
            "batch": bool(payload.get("batch", True)),
            "service_tier": payload.get("service_tier") or "standard",
            "subtext_scout": bool(payload.get("subtext_scout", False)),
            "literary_escalation": bool(payload.get("literary_escalation", False)),
        }

        if slug:
            valid_slug = self._assert_book_access(handler, str(slug))
            book_est = est_mod.estimate_book_cost(
                self.store.work_dir,
                self.store.raw_dir,
                valid_slug,
                **est_opts,
            )
            if payload.get("compare_all"):
                profiles = _bind_and_call(
                    est_mod.estimate_all_profiles,
                    {
                        "chapters_count": int(book_est["chapters_count"]),
                        "total_hanzi": int(book_est["total_hanzi"]),
                        "subtext_scout": est_opts["subtext_scout"],
                        "literary_escalation": est_opts["literary_escalation"],
                    },
                )
                send_json(
                    handler,
                    200,
                    {
                        **book_est,
                        "estimate": book_est,
                        "profiles": profiles,
                    },
                )
                return
            send_json(handler, 200, book_est)
            return

        chapters_count = int(payload.get("chapters_count") or payload.get("chapters") or 0)
        total_hanzi = int(payload.get("total_hanzi") or payload.get("hanzi_count") or 0)
        result = est_mod.estimate_cost(
            chapters_count=chapters_count,
            total_hanzi=total_hanzi,
            **est_opts,
        )
        if payload.get("compare_all"):
            profiles = _bind_and_call(
                est_mod.estimate_all_profiles,
                {
                    "chapters_count": chapters_count,
                    "total_hanzi": total_hanzi,
                    "subtext_scout": est_opts["subtext_scout"],
                    "literary_escalation": est_opts["literary_escalation"],
                },
            )
            send_json(
                handler,
                200,
                {
                    **result,
                    "estimate": result,
                    "profiles": profiles,
                },
            )
            return

        send_json(handler, 200, result)

    # ------------------------------------------------------------------
    # Jobs & SSE Streaming
    # ------------------------------------------------------------------

    def _handle_jobs_list(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        slug = get_query_param(q, "slug")
        if slug:
            slug = self._assert_book_access(handler, slug)
        status = get_query_param(q, "status")
        limit = int(get_query_param(q, "limit", "100") or "100")
        allowed_slugs = self._allowed_slugs_for_request(handler)
        jobs = self.jobs.list_jobs(slug=slug, status=status, limit=limit)
        if allowed_slugs is not None:
            jobs = [j for j in jobs if not j.get("slug") or j["slug"] in allowed_slugs]
        send_json(handler, 200, {"jobs": jobs, "active_count": self.jobs.active_count()})

    def _handle_job_get(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        log_limit = int(get_query_param(q, "log_limit", "500") or "500")
        job = self.jobs.get_job(params["job_id"], include_logs=True, log_limit=log_limit)
        if job.get("slug"):
            self._assert_book_access(handler, str(job["slug"]))
        send_json(handler, 200, job)

    def _handle_job_start(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Job start payload must be a JSON object.")
        job_type = payload.get("job_type") or payload.get("type")
        slug = payload.get("slug")
        if isinstance(payload.get("options"), dict):
            options = dict(payload["options"])
        else:
            options = {
                k: v
                for k, v in payload.items()
                if k not in ("job_type", "type", "slug", "options")
            }
        target_slug = str(slug or options.get("slug") or "").strip()
        if target_slug:
            valid_slug = validate_slug(target_slug)
            if str(job_type or "").strip().lower() == "fetch":
                target_ws = self._resolve_write_workspace(
                    handler, options.get("workspace_id") or options.get("workspace")
                )
                if any(e["slug"] == valid_slug for e in self.store.list_catalog()):
                    self._assert_book_access(handler, valid_slug)
                else:
                    # Pre-register or tag fetched book workspace if requested
                    if target_ws != DEFAULT_WORKSPACE_ID:
                        options["workspace_id"] = target_ws
            else:
                self._assert_book_access(handler, valid_slug)
        summary = self.jobs.start_job(str(job_type or ""), slug=slug, options=options)
        send_json(handler, 201, summary)

    def _handle_job_cancel(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        existing = self.jobs.get_job(params["job_id"], include_logs=False)
        if existing.get("slug"):
            self._assert_book_access(handler, str(existing["slug"]))
        summary = self.jobs.cancel_job(params["job_id"])
        send_json(handler, 200, summary)

    def _handle_jobs_clear(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        status = get_query_param(q, "status")
        if not status and handler.command.upper() == "POST":
            payload = read_json_body(handler, allow_empty=True)
            if isinstance(payload, dict) and payload.get("status") is not None:
                status = str(payload.get("status") or "").strip() or None
        allowed_slugs = self._allowed_slugs_for_request(handler)
        res = self.jobs.clear_history(status=status, allowed_slugs=allowed_slugs)
        send_json(handler, 200, res)

    def _handle_job_stream(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        job_id = params["job_id"]
        existing = self.jobs.get_job(job_id, include_logs=False)
        if existing.get("slug"):
            self._assert_book_access(handler, str(existing["slug"]))
        q = self.jobs.subscribe(job_id)
        begin_sse(handler)
        try:
            while True:
                try:
                    event = q.get(timeout=15.0)
                except queue.Empty:
                    if not send_sse_comment(handler, "keepalive"):
                        break
                    continue

                evt_name = str(event.get("event") or "log")
                evt_data = event.get("data") or {}
                if not send_sse_event(handler, evt_name, evt_data):
                    break

                if (
                    evt_name == "status"
                    and evt_data.get("status") in TERMINAL_STATUSES
                    and q.empty()
                ):
                    break
        finally:
            self.jobs.unsubscribe(job_id, q)
            handler.close_connection = True

    # ------------------------------------------------------------------
    # Calques & Provider Settings
    # ------------------------------------------------------------------

    def _handle_calques_get(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        lang = get_query_param(q, "lang", "zh") or "zh"
        send_json(handler, 200, self.store.get_calques(lang=lang))

    def _handle_calques_put(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        payload = read_json_body(handler)
        lang = (
            get_query_param(q, "lang")
            or (payload.get("lang") if isinstance(payload, dict) else None)
            or "zh"
        )
        send_json(handler, 200, self.store.save_calques(payload, lang=str(lang)))

    def _handle_settings_get(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        send_json(handler, 200, self.store.get_provider_settings())

    def _handle_settings_put(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        send_json(handler, 200, self.store.update_provider_settings(payload))

    def _handle_settings_delete_key(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        send_json(handler, 200, self.store.delete_provider_key(params["provider"]))

    # ------------------------------------------------------------------
    # v4.0 Helpers & Handlers
    # ------------------------------------------------------------------

    def _import_module(self, module_name: str) -> Any:
        """Import a v4.0 module from `src/`, raising HTTP 501 if missing."""
        try:
            return importlib.import_module(module_name)
        except ImportError as exc:
            raise HttpRequestError(501, f"Module {module_name!r} unavailable: {exc}") from exc

    def _call_module(
        self,
        module_name: str,
        fn_names: tuple[str, ...],
        candidates: dict[str, Any],
    ) -> Any:
        """Import `module_name` and invoke the first available function cleanly."""
        mod = self._import_module(module_name)
        for name in fn_names:
            fn = getattr(mod, name, None)
            if callable(fn):
                return _bind_and_call(fn, candidates)
        raise HttpRequestError(
            501, f"No compatible handler ({', '.join(fn_names)}) in {module_name!r}."
        )

    def _opds_base_url(self, handler: BaseHTTPRequestHandler) -> str:
        """Derive the HTTP/HTTPS base URL for OPDS self/acquisition links from the request Host."""
        scheme = "https" if is_request_https(handler, tls_enabled=self.tls_enabled, trust_proxy=self.trust_proxy) else "http"
        host_hdr = (handler.headers.get("Host") or "").strip()
        if host_hdr:
            return f"{scheme}://{host_hdr}"
        fallback_host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        return f"{scheme}://{fallback_host}:{self.port}"

    def _handle_acquire_preview(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        content_type = (handler.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type:
            payload = read_json_body(handler)
            if not isinstance(payload, dict):
                raise ValueError("Acquire preview payload must be a JSON object.")
            filename = str(payload.get("filename") or get_query_param(q, "filename") or "preview.txt").strip()
            raw_content = payload.get("content") if payload.get("content") is not None else payload.get("text")
            if raw_content is None:
                raise ValueError("Acquire preview JSON requires 'content' or 'text'.")
            text_val: str | None = str(raw_content)
            data_bytes = text_val.encode("utf-8")
            source_lang = str(payload.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()
        else:
            filename, data_bytes, fields = extract_upload_payload(handler)
            filename = filename or get_query_param(q, "filename") or "upload.txt"
            text_val = None
            source_lang = str(fields.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()

        result = self._call_module(
            "acquirer",
            ("preview_source", "preview_novel_source", "preview_import", "preview_upload", "preview"),
            {
                "root_dir": self.root_dir,
                "store": self.store,
                "filename": filename,
                "raw_bytes": data_bytes,
                "data_bytes": data_bytes,
                "content_bytes": data_bytes,
                "data": data_bytes,
                "content": text_val,
                "text": text_val,
                "source_lang": source_lang or "auto",
            },
        )
        send_json(handler, 200, result)

    def _handle_acquire_import(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        content_type = (handler.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type:
            payload = read_json_body(handler)
            if not isinstance(payload, dict):
                raise ValueError("Acquire import payload must be a JSON object.")
            mode = str(payload.get("mode") or "paste").strip().lower()
            raw_content = payload.get("text") if payload.get("text") is not None else payload.get("content")
            if raw_content is None:
                raise ValueError("Acquire import JSON requires 'text' or 'content'.")
            text_val: str | None = str(raw_content)
            data_bytes = text_val.encode("utf-8")
            slug = payload.get("slug") or get_query_param(q, "slug")
            filename = str(
                payload.get("filename")
                or get_query_param(q, "filename")
                or (f"{slug}.txt" if slug else "pasted_novel.txt")
            ).strip()
            en_title = str(payload.get("en_title") or get_query_param(q, "en_title") or "").strip()
            zh_title = str(payload.get("zh_title") or get_query_param(q, "zh_title") or "").strip()
            author = str(payload.get("author") or get_query_param(q, "author") or "").strip() or "Unknown"
            genre = str(payload.get("genre") or get_query_param(q, "genre") or "").strip()
            book_id = str(payload.get("book_id") or get_query_param(q, "book_id") or "").strip()
            source_lang = str(payload.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()
            register_catalog = bool(
                payload.get("register_catalog", get_query_bool(q, "register_catalog", True))
            )
            overwrite = bool(payload.get("overwrite", get_query_bool(q, "overwrite", True)))
            req_workspace = payload.get("workspace_id") or payload.get("workspace") or get_query_param(q, "workspace")
        else:
            filename, data_bytes, fields = extract_upload_payload(handler)
            filename = filename or get_query_param(q, "filename") or "upload.txt"
            mode = "upload"
            text_val = None
            slug = fields.get("slug") or get_query_param(q, "slug")
            en_title = str(fields.get("en_title") or get_query_param(q, "en_title") or "").strip()
            zh_title = str(fields.get("zh_title") or get_query_param(q, "zh_title") or "").strip()
            author = str(fields.get("author") or get_query_param(q, "author") or "").strip() or "Unknown"
            genre = str(fields.get("genre") or get_query_param(q, "genre") or "").strip()
            book_id = str(fields.get("book_id") or get_query_param(q, "book_id") or "").strip()
            source_lang = str(fields.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()
            register_catalog = get_query_bool(q, "register_catalog", True)
            overwrite = get_query_bool(q, "overwrite", True)
            req_workspace = fields.get("workspace_id") or fields.get("workspace") or get_query_param(q, "workspace")

        if slug is not None and str(slug).strip():
            slug = validate_slug(str(slug).strip())
            if self.store.work_book_dir(slug).exists() or self.store.raw_book_dir(slug).exists():
                self._assert_book_access(handler, slug)
        else:
            slug = None
        target_ws = self._resolve_write_workspace(handler, req_workspace)

        fn_names = (
            ("import_pasted_text", "import_novel_source")
            if mode == "paste" and text_val is not None
            else ("import_novel_source", "import_source", "acquire_import", "import_upload")
        )
        result = self._call_module(
            "acquirer",
            fn_names,
            {
                "root_dir": self.root_dir,
                "store": self.store,
                "mode": mode,
                "filename": filename,
                "raw_bytes": data_bytes,
                "data_bytes": data_bytes,
                "content_bytes": data_bytes,
                "data": data_bytes,
                "text": text_val,
                "content": text_val,
                "slug": slug,
                "en_title": en_title,
                "zh_title": zh_title,
                "author": author,
                "genre": genre,
                "book_id": book_id,
                "source_lang": source_lang or "auto",
                "register_catalog": register_catalog,
                "overwrite": overwrite,
                "workspace_id": target_ws,
            },
        )
        if isinstance(result, dict) and result.get("slug"):
            self.db.set_book_workspace(str(result["slug"]), target_ws)
        send_json(handler, 201, result)

    def _handle_profiles_list(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        result = self._call_module(
            "prompt_profiles",
            ("list_profiles", "get_profiles", "load_profiles"),
            {"root_dir": self.root_dir, "work_dir": self.store.work_dir, "store": self.store},
        )
        if isinstance(result, list):
            result = {"profiles": result, "count": len(result)}
        send_json(handler, 200, result)

    def _handle_profiles_upsert(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Profile payload must be a JSON object.")
        profile_obj = dict(payload)
        if not str(profile_obj.get("id") or "").strip():
            name_seed = str(profile_obj.get("name") or profile_obj.get("label") or "").strip()
            if name_seed:
                derived = re.sub(r"[^a-z0-9]+", "_", name_seed.lower()).strip("_")[:48]
                if not derived or not derived[0].isalnum():
                    derived = f"custom_{abs(hash(name_seed)) % 100000}"
                profile_obj["id"] = derived
        if not profile_obj.get("pass2_model") and profile_obj.get("model"):
            profile_obj["pass2_model"] = profile_obj["model"]
        if not profile_obj.get("pass1_anchor_model") and profile_obj.get("anchor_model"):
            profile_obj["pass1_anchor_model"] = profile_obj["anchor_model"]

        mod = self._import_module("prompt_profiles")
        for name in ("save_custom_profile", "save_profile", "upsert_profile", "create_profile", "add_profile"):
            fn = getattr(mod, name, None)
            if callable(fn):
                sig = inspect.signature(fn)
                candidates: dict[str, Any] = {
                    "root_dir": self.root_dir,
                    "work_dir": self.store.work_dir,
                    "store": self.store,
                    "profile": profile_obj,
                    "profile_data": profile_obj,
                    "data": profile_obj,
                    "payload": profile_obj,
                }
                for k, v in profile_obj.items():
                    if k in sig.parameters and k not in candidates:
                        candidates[k] = v
                saved = _bind_and_call(fn, candidates)
                resp = (
                    {"saved": True, "profile": saved, **saved}
                    if isinstance(saved, dict)
                    else saved
                )
                send_json(handler, 200, resp)
                return
        raise HttpRequestError(501, "No compatible profile save function in 'prompt_profiles'.")

    def _handle_profiles_delete(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        profile_id = params["profile_id"].strip()
        result = self._call_module(
            "prompt_profiles",
            ("delete_custom_profile", "delete_profile", "remove_profile"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "profile_id": profile_id,
                "id": profile_id,
            },
        )
        if result is False:
            raise FileNotFoundError(f"Custom profile not found: {profile_id!r}")
        if isinstance(result, bool):
            result = {"deleted": profile_id}
        send_json(handler, 200, result)

    def _require_watcher(self) -> Any:
        if self.watcher is None:
            raise HttpRequestError(501, "InboxWatcher module is unavailable.")
        return self.watcher

    def _handle_watcher_status(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        watcher = self._require_watcher()
        fn = getattr(watcher, "status", None) or getattr(watcher, "get_status", None)
        if not callable(fn):
            raise HttpRequestError(501, "InboxWatcher.status() unavailable.")
        send_json(handler, 200, fn())

    def _handle_watcher_start(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        watcher = self._require_watcher()
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Watcher start payload must be a JSON object.")
        res = _bind_and_call(watcher.start, payload)
        if res is None and callable(getattr(watcher, "status", None)):
            res = watcher.status()
        send_json(handler, 200, res)

    def _handle_watcher_stop(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        watcher = self._require_watcher()
        res = watcher.stop()
        if res is None and callable(getattr(watcher, "status", None)):
            res = watcher.status()
        send_json(handler, 200, res)

    def _handle_watcher_scan(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        watcher = self._require_watcher()
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Watcher scan payload must be a JSON object.")
        if "auto_launch" in payload:
            watcher.auto_launch = bool(payload["auto_launch"])
        fn = getattr(watcher, "scan_once", None) or getattr(watcher, "scan", None)
        if not callable(fn):
            raise HttpRequestError(501, "InboxWatcher.scan_once() unavailable.")
        res = _bind_and_call(fn, payload)
        if isinstance(res, list):
            status_data = watcher.status() if callable(getattr(watcher, "status", None)) else {}
            res = {**status_data, "events": res}
        send_json(handler, 200, res)

    def _build_replace_candidates(self, slug: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Build adaptive keyword arguments for `server.editor_tools`."""
        find_text = payload.get("find_text")
        if find_text is None:
            find_text = payload.get("find")
        if find_text is None:
            find_text = payload.get("old_text")
        if find_text is None:
            find_text = payload.get("search") or payload.get("pattern") or ""

        replace_text = payload.get("replace_text")
        if replace_text is None:
            replace_text = payload.get("replace")
        if replace_text is None:
            replace_text = payload.get("new_text")
        if replace_text is None:
            replace_text = ""

        use_regex = payload.get("use_regex")
        if use_regex is None:
            use_regex = payload.get("regex")

        return {
            "root_dir": self.root_dir,
            "work_dir": self.store.work_dir,
            "store": self.store,
            "slug": slug,
            "find_text": str(find_text),
            "replace_text": str(replace_text),
            "find": str(find_text),
            "replace": str(replace_text),
            "case_sensitive": payload.get("case_sensitive"),
            "whole_word": payload.get("whole_word"),
            "use_regex": use_regex,
            "regex": use_regex,
            "start_chapter": payload.get("start_chapter"),
            "end_chapter": payload.get("end_chapter"),
            "max_previews": payload.get("max_previews"),
            "payload": payload,
        }

    def _handle_replace_preview(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Replace preview payload must be a JSON object.")
        result = self._call_module(
            "server.editor_tools",
            ("preview_replace", "replace_preview"),
            self._build_replace_candidates(slug, payload),
        )
        send_json(handler, 200, result)

    def _handle_replace_apply(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Replace apply payload must be a JSON object.")
        result = self._call_module(
            "server.editor_tools",
            ("apply_replace", "replace_apply"),
            self._build_replace_candidates(slug, payload),
        )
        send_json(handler, 200, result)

    def _handle_chapter_retranslate(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Retranslate payload must be a JSON object.")
        instruction = (
            payload.get("custom_instruction")
            or payload.get("instruction")
            or payload.get("notes")
            or payload.get("guidance")
            or payload.get("prompt")
            or ""
        )
        style_profile_id = (
            payload.get("style_profile_id")
            or payload.get("profile_id")
            or payload.get("profile")
            or payload.get("style_profile")
        )
        result = self._call_module(
            "server.chapter_actions",
            ("retranslate_chapter_preview", "retranslate_chapter", "retranslate"),
            {
                "root_dir": self.root_dir,
                "work_dir": self.store.work_dir,
                "store": self.store,
                "slug": slug,
                "index": chapter_idx,
                "chapter_index": chapter_idx,
                "mode": payload.get("mode") or "retranslate",
                "provider": payload.get("provider") or "anthropic",
                "model": payload.get("model"),
                "service_tier": payload.get("service_tier") or "standard",
                "custom_instruction": str(instruction),
                "instruction": str(instruction),
                "style_profile_id": style_profile_id,
                "options": payload,
            },
        )
        send_json(handler, 200, result)

    def _handle_chapter_prompt_preview(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        q = parse_query_params(handler.path)
        source_lang = get_query_param(q, "source_lang", "auto") or "auto"
        target_lang = get_query_param(q, "target_lang", "en") or "en"
        raw_lookahead_pct = get_query_param(q, "lookahead_pct")
        lookahead_pct: float | None = None
        if raw_lookahead_pct is not None and raw_lookahead_pct.strip() != "":
            try:
                lookahead_pct = float(raw_lookahead_pct)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid lookahead_pct: {raw_lookahead_pct!r}"
                ) from exc
            if not (0.0 <= lookahead_pct <= 25.0):
                raise ValueError(
                    f"lookahead_pct must be between 0 and 25 (got {lookahead_pct:g})."
                )
        result = self._call_module(
            "server.chapter_actions",
            ("inspect_chapter_prompt",),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": chapter_idx,
                "source_lang": source_lang,
                "target_lang": target_lang,
                "lookahead_pct": lookahead_pct,
            },
        )
        send_json(handler, 200, result)

    def _handle_chapter_retranslate_paragraph(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        try:
            chapter_idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Paragraph retranslate payload must be a JSON object.")
        raw_para = payload.get("paragraph_index")
        if raw_para is None or str(raw_para).strip() == "":
            raise ValueError("paragraph_index is required.")
        try:
            para_idx = int(raw_para)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid paragraph_index: {raw_para!r}") from exc
        instruction = (
            payload.get("custom_instruction")
            or payload.get("instruction")
            or payload.get("notes")
            or payload.get("guidance")
            or payload.get("prompt")
            or ""
        )
        result = self._call_module(
            "server.chapter_actions",
            ("retranslate_paragraph_preview",),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": chapter_idx,
                "paragraph_index": para_idx,
                "provider": payload.get("provider") or "anthropic",
                "model": payload.get("model"),
                "service_tier": payload.get("service_tier") or "standard",
                "custom_instruction": str(instruction),
            },
        )
        send_json(handler, 200, result)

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
                "slugs": payload.get("slugs"),
                "slug": payload.get("slug"),
                "formats": payload.get("formats"),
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

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_zip = Path(tmpdir) / "import.lorelock.zip"
            tmp_zip.write_bytes(data_bytes)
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
                },
            )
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
        epub_count = int(self.store.get_dashboard().get("totals", {}).get("epub_count", 0))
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

    # ------------------------------------------------------------------
    # Auth & Audiobook Handlers
    # ------------------------------------------------------------------

    def _require_current_user(self, handler: BaseHTTPRequestHandler) -> dict[str, Any]:
        user = getattr(handler, "current_user", None)
        if isinstance(user, dict):
            return user
        if not self.auth.is_enabled():
            return {"id": "local", "username": "local", "role": "admin", "display_name": "Local Studio"}
        raise UnauthorizedError("Authentication required.")

    def _setup_token_required_for_handler(self, handler: BaseHTTPRequestHandler) -> bool:
        """Return True if `/api/auth/setup` requires a one-time setup token for `handler`."""
        client_ip = resolve_client_ip(handler, trust_proxy=self.trust_proxy)
        is_loopback_client = client_ip.strip().lower().strip("[]") in LOOPBACK_HOSTS
        configured_token = (os.environ.get("LORELOCK_SETUP_TOKEN") or "").strip()
        return bool(configured_token) or self._setup_requires_token or not is_loopback_client

    def _handle_auth_status(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        user = getattr(handler, "current_user", None)
        status = self.auth.get_status(current_user=user)
        status["setup_token_required"] = self._setup_token_required_for_handler(handler)
        send_json(handler, 200, status)

    def _handle_auth_setup(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Auth setup payload must be a JSON object.")

        configured_token = (os.environ.get("LORELOCK_SETUP_TOKEN") or "").strip()
        needs_token = self._setup_token_required_for_handler(handler)
        if needs_token:
            expected = configured_token or self._bootstrap_setup_token
            provided = str(
                payload.get("setup_token")
                or handler.headers.get("X-LoreLock-Setup-Token")
                or ""
            ).strip()
            if not expected or not provided or not hmac.compare_digest(provided, expected):
                raise ForbiddenError(
                    "Initial admin setup on a shared or remote server requires setup_token "
                    "(see server console or LORELOCK_SETUP_TOKEN, or run 'lorelock auth init')."
                )

        username = str(payload.get("username") or "").strip()
        password = str(payload.get("password") or "")
        display_name = str(payload.get("display_name") or "").strip()
        enable_auth = bool(payload.get("enable_auth", True))

        user = self.auth.setup_initial_admin(
            username,
            password,
            display_name=display_name,
            enable_auth=enable_auth,
        )
        self._bootstrap_setup_token = ""
        token, sess = self.auth.create_session(user)
        cookie_hdr = self._cookie_header_for_session(handler, token)
        send_json(
            handler,
            201,
            {
                "user": user,
                "token": token,
                "expires_at": sess["expires_at"],
                "auth_enabled": self.auth.is_enabled(),
            },
            headers={"Set-Cookie": cookie_hdr},
        )

    def _handle_auth_login(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Login payload must be a JSON object.")
        username = str(payload.get("username") or "").strip()
        password = str(payload.get("password") or "")
        client_ip = resolve_client_ip(handler, trust_proxy=self.trust_proxy)

        user = self.auth.authenticate(username, password, client_ip=client_ip)
        token, sess = self.auth.create_session(user)
        cookie_hdr = self._cookie_header_for_session(handler, token)
        send_json(
            handler,
            200,
            {
                "user": user,
                "token": token,
                "expires_at": sess["expires_at"],
                "auth_enabled": self.auth.is_enabled(),
            },
            headers={"Set-Cookie": cookie_hdr},
        )

    def _handle_auth_logout(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        cookie_tok = self.auth.extract_cookie_token(handler.headers)
        if cookie_tok:
            self.auth.revoke_session(cookie_tok)
        auth_hdr = (handler.headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            self.auth.revoke_session(auth_hdr[7:].strip())
        clear_cookie = f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        send_json(handler, 200, {"logged_out": True}, headers={"Set-Cookie": clear_cookie})

    def _handle_auth_me(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        user = getattr(handler, "current_user", None)
        if isinstance(user, dict):
            detailed = self.auth.get_user(str(user["username"])) or user
            send_json(handler, 200, {"authenticated": True, "user": detailed})
        else:
            send_json(handler, 200, {"authenticated": False, "user": None, "auth_enabled": self.auth.is_enabled()})

    def _handle_auth_me_password(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        user = self._require_current_user(handler)
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Password payload must be a JSON object.")
        self.auth.change_password(
            str(user["username"]),
            str(payload.get("current_password") or ""),
            str(payload.get("new_password") or ""),
        )
        send_json(handler, 200, {"updated": True})

    def _handle_auth_users_list(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        users = self.auth.list_users()
        send_json(
            handler,
            200,
            {
                "auth_enabled": self.auth.is_enabled(),
                "require_auth_flag": self.require_auth,
                "users": users,
                "count": len(users),
            },
        )

    def _handle_auth_users_create(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Create user payload must be a JSON object.")
        raw_workspaces = payload.get("workspaces")
        ws_list = [str(w) for w in raw_workspaces] if isinstance(raw_workspaces, list) else None
        raw_ws = str(payload.get("workspace") or "").strip() or None
        created = self.auth.create_user(
            str(payload.get("username") or ""),
            str(payload.get("password") or ""),
            role=str(payload.get("role") or "reader"),
            display_name=str(payload.get("display_name") or ""),
            email=str(payload.get("email") or ""),
            workspace=raw_ws,
            workspaces=ws_list,
            active=bool(payload.get("active", True)),
        )
        send_json(handler, 201, {"user": created})

    def _handle_auth_users_update(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Update user payload must be a JSON object.")
        updated = self.auth.update_user(params["username"], payload)
        send_json(handler, 200, {"user": updated})

    def _handle_auth_users_delete(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        res = self.auth.delete_user(params["username"])
        send_json(handler, 200, res)

    def _handle_auth_config_put(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Auth config payload must be a JSON object.")
        if "auth_enabled" not in payload:
            raise ValueError("Auth config requires 'auth_enabled' boolean.")
        res = self.auth.set_enabled(bool(payload["auth_enabled"]))
        send_json(handler, 200, res)

    def _handle_auth_token_create(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        user = self._require_current_user(handler)
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Token payload must be a JSON object.")
        target_user = str(user["username"])
        if payload.get("username") and role_allows(str(user.get("role") or ""), "admin"):
            target_user = str(payload["username"]).strip()
        tok = self.auth.create_api_token(
            target_user,
            label=str(payload.get("label") or "Studio Token"),
        )
        send_json(handler, 201, {"token": tok})

    def _handle_auth_token_delete(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        user = self._require_current_user(handler)
        q = parse_query_params(handler.path)
        target_user = str(user["username"])
        req_user = get_query_param(q, "username")
        if req_user and role_allows(str(user.get("role") or ""), "admin"):
            target_user = req_user.strip()
        res = self.auth.revoke_api_token(target_user, params["token_id"])
        send_json(handler, 200, res)

    def _handle_audiobook_backends(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        mod = self._import_module("audiobook")
        send_json(handler, 200, mod.list_backends())

    def _handle_audiobook_status(self, handler: BaseHTTPRequestHandler, params: dict[str, str]) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        mod = self._import_module("audiobook")
        status_data = mod.get_audiobook_status(self.root_dir, slug)
        if status_data.get("has_m4b"):
            status_data["m4b_url"] = f"/api/books/{slug}/download/m4b"
        if status_data.get("has_mp3_zip"):
            status_data["mp3_zip_url"] = f"/api/books/{slug}/download/mp3_zip"
        send_json(handler, 200, status_data)

    # ------------------------------------------------------------------
    # v6.0 Auth Reset, OIDC SSO, TLS, Importers, OCR, Collab & Scheduler
    # ------------------------------------------------------------------

    def _cookie_header_for_session(self, handler: BaseHTTPRequestHandler, token: str) -> str:
        https = is_request_https(handler, tls_enabled=self.tls_enabled, trust_proxy=self.trust_proxy)
        secure_flag = "; Secure" if https else ""
        return (
            f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax"
            f"{secure_flag}; Max-Age={SESSION_TTL_SECONDS}"
        )

    def _handle_auth_reset_token_create(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Reset token payload must be a JSON object.")
        username = str(payload.get("username") or "").strip()
        if not username:
            raise ValueError("Reset token requires 'username'.")
        ttl = int(payload.get("ttl_minutes") or 30)
        info = self.auth.create_password_reset_token(username, ttl_minutes=ttl)
        send_email = bool(payload.get("send_email", False))
        emailed = False
        if send_email and info.get("email"):
            emailed = self.auth.send_password_reset_email(
                str(info["email"]),
                str(info["username"]),
                str(info["reset_token"]),
                base_url=self._opds_base_url(handler),
            )
        send_json(handler, 201, {**info, "emailed": emailed})

    def _handle_auth_reset_password(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Password reset payload must be a JSON object.")
        token = str(payload.get("token") or payload.get("reset_token") or "").strip()
        new_password = str(payload.get("new_password") or payload.get("password") or "")
        user = self.auth.redeem_password_reset_token(token, new_password)
        send_json(handler, 200, {"reset": True, "user": user})

    def _handle_auth_oidc_config(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        send_json(handler, 200, self.sso.public_config(trust_proxy=self.trust_proxy))

    def _handle_auth_oidc_login(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        auth_url, _state = self.sso.build_authorize_url()
        q = parse_query_params(handler.path)
        if get_query_bool(q, "json", False):
            send_json(handler, 200, {"authorize_url": auth_url})
            return
        handler.send_response(302)
        handler.send_header("Location", auth_url)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    def _handle_auth_oidc_callback(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        q = parse_query_params(handler.path)
        code = (get_query_param(q, "code") or "").strip()
        state = (get_query_param(q, "state") or "").strip()
        if not code or not state:
            raise ValueError("OIDC callback requires 'code' and 'state' query parameters.")
        info = self.sso.exchange_code_for_userinfo(code, state)
        user = self.auth.ensure_sso_user(
            info["username"],
            display_name=info["display_name"],
            email=info["email"],
            default_role=info["default_role"],
            sso_sub=str(info.get("sub") or ""),
        )
        token, sess = self.auth.create_session(user)
        cookie_hdr = self._cookie_header_for_session(handler, token)
        if get_query_bool(q, "json", False):
            send_json(
                handler,
                200,
                {"user": user, "token": token, "expires_at": sess["expires_at"]},
                headers={"Set-Cookie": cookie_hdr},
            )
            return
        handler.send_response(302)
        handler.send_header("Set-Cookie", cookie_hdr)
        handler.send_header("Location", "/#/dashboard")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    def _handle_security_tls_get(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        default_cert = resolve_contained_path(self.store.work_dir, "_tls", "server.crt")
        default_key = resolve_contained_path(self.store.work_dir, "_tls", "server.key")
        cert_info = self.tls_cert_info
        if cert_info is None and default_cert.is_file():
            try:
                cert_info = inspect_certificate(default_cert)
            except Exception:
                cert_info = None
        send_json(
            handler,
            200,
            {
                "tls_enabled": self.tls_enabled,
                "scheme": self.scheme,
                "trust_proxy": self.trust_proxy,
                "rate_limit_rpm": self.rate_limiter.max_requests,
                "cert_exists": default_cert.is_file() and default_key.is_file(),
                "certificate": cert_info,
            },
        )

    def _handle_security_tls_generate(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("TLS generate payload must be a JSON object.")
        hostnames = payload.get("hostnames") if isinstance(payload.get("hostnames"), list) else None
        ip_addresses = payload.get("ip_addresses") if isinstance(payload.get("ip_addresses"), list) else None
        days = int(payload.get("days") or 365)
        cert_path = resolve_contained_path(self.store.work_dir, "_tls", "server.crt")
        key_path = resolve_contained_path(self.store.work_dir, "_tls", "server.key")
        info = generate_self_signed_cert(
            cert_path,
            key_path,
            hostnames=[str(h) for h in hostnames] if hostnames else None,
            ip_addresses=[str(ip) for ip in ip_addresses] if ip_addresses else None,
            days=days,
        )
        self.tls_cert_info = info
        send_json(
            handler,
            201,
            {
                "generated": True,
                "cert_path": str(cert_path),
                "key_path": str(key_path),
                "certificate": info,
                "restart_required": not self.tls_enabled,
            },
        )

    def _handle_languages_list(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        lp = self._import_module("lang_profiles")
        send_json(
            handler,
            200,
            {
                "source_languages": lp.list_source_languages(),
                "target_languages": lp.list_target_languages(),
            },
        )

    def _handle_ocr_import(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        q = parse_query_params(handler.path)
        filename, data_bytes, fields = extract_upload_payload(handler)
        if not data_bytes:
            raise ValueError("OCR import requires a non-empty image or CBZ/ZIP upload.")
        safe_name = Path(filename or get_query_param(q, "filename") or "page.png").name
        raw_slug = str(fields.get("slug") or get_query_param(q, "slug") or Path(safe_name).stem).lower()
        cleaned_slug = re.sub(r"[^a-z0-9_-]+", "_", raw_slug).strip("_-")[:48] or "ocr_book"
        slug = validate_slug(cleaned_slug)
        provider = str(fields.get("provider") or get_query_param(q, "provider") or "gemini").strip()
        model = str(fields.get("model") or get_query_param(q, "model") or "").strip() or None
        source_lang = str(fields.get("source_lang") or get_query_param(q, "source_lang") or "auto").strip()
        mode = str(fields.get("mode") or get_query_param(q, "mode") or "novel_page").strip()

        mod = self._import_module("ocr_import")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_file = Path(tmpdir) / safe_name
            tmp_file.write_bytes(data_bytes)
            result = mod.ocr_archive_to_book(
                tmp_file,
                self.root_dir,
                slug=slug,
                source_lang=source_lang,
                provider=provider,
                model=model,
                mode=mode,
            )
        send_json(handler, 201, result)

    def _handle_book_illustrations_list(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        ill_dir = resolve_contained_path(self.store.work_book_dir(slug), "illustrations")
        manifest_path = ill_dir / "illustrations_manifest.json"
        items: list[dict[str, Any]] = []
        if manifest_path.is_file():
            try:
                loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    items = loaded
            except (OSError, json.JSONDecodeError):
                items = []
        elif ill_dir.is_dir():
            for p in sorted(ill_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                    items.append({"chapter_index": 0, "filename": p.name, "alt": p.stem})

        for item in items:
            if isinstance(item, dict) and item.get("filename"):
                fn_enc = urllib.parse.quote(str(item["filename"]), safe="")
                item["url"] = f"/api/books/{slug}/illustrations/{fn_enc}"
        send_json(handler, 200, {"slug": slug, "illustrations": items, "count": len(items)})

    def _handle_book_illustration_file(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        ill_dir = resolve_contained_path(self.store.work_book_dir(slug), "illustrations")
        rel_name = Path(params["filename"]).name
        if not serve_static_file(handler, ill_dir, rel_name, cache_control="public, max-age=3600"):
            raise FileNotFoundError(f"Illustration not found: {rel_name!r}")

    def _handle_audiobook_cast_get(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        book_dir = self.store.work_book_dir(slug)
        cast_mod = self._import_module("audiobook_cast")
        cast = cast_mod.load_voice_cast(book_dir)
        if cast is None:
            bible_path = resolve_contained_path(book_dir, "story_bible.json")
            bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else None
            cast = cast_mod.build_default_voice_cast(bible)
            generated = True
        else:
            generated = False
        send_json(handler, 200, {"slug": slug, "generated": generated, "cast": cast})

    def _handle_audiobook_cast_put(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Voice cast payload must be a JSON object.")
        cast_obj = payload.get("cast") if isinstance(payload.get("cast"), dict) else payload
        cast_mod = self._import_module("audiobook_cast")
        saved_path = cast_mod.save_voice_cast(self.store.work_book_dir(slug), cast_obj)
        send_json(handler, 200, {"slug": slug, "saved": True, "path": str(saved_path), "cast": cast_obj})

    def _handle_audiobook_cast_auto(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Auto-cast payload must be a JSON object.")
        book_dir = self.store.work_book_dir(slug)
        bible_path = resolve_contained_path(book_dir, "story_bible.json")
        bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else None
        cast_mod = self._import_module("audiobook_cast")
        cast = cast_mod.build_default_voice_cast(
            bible,
            backend=str(payload.get("backend") or "edge"),
            target_lang=str(payload.get("target_lang") or "en"),
            narrator_voice=payload.get("narrator_voice"),
        )
        if bool(payload.get("save", True)):
            cast_mod.save_voice_cast(book_dir, cast)
        send_json(handler, 200, {"slug": slug, "cast": cast})

    def _handle_audiobook_script_preview(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Script preview payload must be a JSON object.")
        book_dir = self.store.work_book_dir(slug)
        text = payload.get("text")
        script_cache_path: Path | None = None
        if text is None:
            idx = int(payload.get("chapter_index") or 1)
            translated_path = resolve_contained_path(book_dir, "translated.json")
            if not translated_path.is_file():
                raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")
            tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
            ch = next(
                (c for c in (tr_data.get("chapters") or []) if isinstance(c, dict) and int(c.get("index", -1)) == idx),
                None,
            )
            if ch is None:
                raise FileNotFoundError(f"Translated chapter {idx} not found for slug {slug!r}.")
            text = str(ch.get("translation") or "")
            script_cache_path = resolve_contained_path(book_dir, "audio", "scripts", f"ch_{idx:04d}_llm.json")

        bible_path = resolve_contained_path(book_dir, "story_bible.json")
        bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else {}
        characters = list(bible.get("characters") or []) if isinstance(bible, dict) else []
        use_llm = bool(payload.get("use_llm_tagger") or payload.get("llm_dialogue_tagger"))
        tagger_provider = str(payload.get("tagger_provider") or "anthropic").strip() or "anthropic"
        tagger_model = str(payload.get("tagger_model") or "").strip() or None
        only_ambiguous = bool(payload.get("only_ambiguous", False))

        cast_mod = self._import_module("audiobook_cast")
        segments = cast_mod.parse_chapter_script_smart(
            str(text),
            characters=characters,
            use_llm_tagger=use_llm,
            llm_provider=tagger_provider,
            llm_model=tagger_model,
            only_ambiguous=only_ambiguous,
            cache_path=script_cache_path,
        )
        llm_tagged_count = sum(1 for s in segments if isinstance(s, dict) and s.get("attribution") == "llm")
        send_json(
            handler,
            200,
            {
                "slug": slug,
                "segments": segments,
                "count": len(segments),
                "tagger_mode": "llm" if use_llm else "heuristic",
                "llm_tagged_count": llm_tagged_count,
            },
        )

    def _handle_db_status(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        send_json(handler, 200, self.db.status())

    def _handle_db_sync(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        summary = self.db.sync_from_workspace(self.root_dir)
        send_json(handler, 200, {"synced": True, "summary": summary, "status": self.db.status()})

    def _handle_db_search(self, handler: BaseHTTPRequestHandler, _params: dict[str, str]) -> None:
        q = parse_query_params(handler.path)
        query = (get_query_param(q, "q") or "").strip()
        slug = get_query_param(q, "slug")
        if slug:
            slug = self._assert_book_access(handler, slug)
        allowed = self._effective_workspaces(handler)
        limit = max(1, min(200, int(get_query_param(q, "limit", "50") or "50")))
        hits = self.db.fts_search(query, slug=slug, limit=limit, allowed_workspaces=allowed)
        send_json(handler, 200, {"query": query, "slug": slug, "hits": hits, "count": len(hits)})

    def _handle_chapter_revisions_list(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        q = parse_query_params(handler.path)
        limit = max(1, min(100, int(get_query_param(q, "limit", "50") or "50")))
        revs = self.db.list_revisions(slug, idx, limit=limit)
        send_json(handler, 200, {"slug": slug, "index": idx, "revisions": revs, "count": len(revs)})

    def _handle_chapter_revision_restore(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        rev_id = int(params["rev_id"])
        user_obj = getattr(handler, "current_user", None)
        editor_name = (
            str(user_obj.get("username") or "").strip() if isinstance(user_obj, dict) else ""
        ) or "studio"
        restored = self.db.restore_revision(slug, idx, rev_id, editor=editor_name)

        # Keep translated.json & translated.md synchronized with restored revision
        handled, _ = _try_delegate(
            "server.reader_api",
            ("update_chapter_translation", "update_chapter", "save_chapter"),
            {
                "work_dir": self.store.work_dir,
                "slug": slug,
                "index": idx,
                "translation": str(restored.get("translation") or ""),
            },
        )
        if not handled:
            _, translated_path, _ = self._reader_paths(slug)
            if translated_path.is_file():
                tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
                for ch in tr_data.get("chapters") or []:
                    if isinstance(ch, dict) and int(ch.get("index", -1)) == idx:
                        ch["translation"] = restored["translation"]
                        break
                atomic_write_json(translated_path, tr_data, backup=True)

        self.collab.reset_room(
            slug,
            idx,
            text=str(restored.get("translation") or ""),
            version=int(restored["version"]),
            editor=editor_name,
        )
        self.collab.broadcast(
            "chapter_updated",
            {"slug": slug, "index": idx, "version": int(restored["version"]), "editor": editor_name},
        )
        send_json(handler, 200, {"restored": True, "chapter": restored})

    def _handle_chapter_comments_list(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        comments = self.db.list_comments(slug, idx)
        send_json(handler, 200, {"slug": slug, "index": idx, "comments": comments, "count": len(comments)})

    def _handle_chapter_comments_add(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Comment payload must be a JSON object.")
        user_obj = getattr(handler, "current_user", None)
        author = (
            str(user_obj.get("username") or "").strip() if isinstance(user_obj, dict) else ""
        ) or str(payload.get("author") or "studio").strip()
        body = str(payload.get("body") or "").strip()
        if not body:
            raise ValueError("Comment 'body' cannot be empty.")
        para_idx = int(payload.get("paragraph_index") or 0)
        comment = self.db.add_comment(slug, idx, body, author=author, paragraph_index=para_idx)
        self.collab.broadcast("comment_added", {"slug": slug, "index": idx, "comment": comment})
        send_json(handler, 201, {"comment": comment})

    def _handle_chapter_comments_update(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        payload = read_json_body(handler)
        if not isinstance(payload, dict):
            raise ValueError("Comment update payload must be a JSON object.")
        updated = self.db.update_comment(
            slug,
            idx,
            params["comment_id"],
            resolved=payload.get("resolved"),
            body=payload.get("body"),
        )
        self.collab.broadcast("comment_updated", {"slug": slug, "index": idx, "comment": updated})
        send_json(handler, 200, {"comment": updated})

    def _handle_chapter_comments_delete(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        slug = self._assert_book_access(handler, params["slug"])
        idx = int(params["index"])
        res = self.db.delete_comment(slug, idx, params["comment_id"])
        self.collab.broadcast("comment_updated", {"slug": slug, "index": idx, "deleted": params["comment_id"]})
        send_json(handler, 200, res)

    def _filter_presence_for_workspaces(
        self,
        items: list[dict[str, Any]],
        allowed_workspaces: set[str] | None,
    ) -> list[dict[str, Any]]:
        """Filter presence snapshots to slugs belonging to `allowed_workspaces`."""
        if allowed_workspaces is None:
            return items
        allowed_slugs = self.store.list_accessible_slugs(allowed_workspaces)
        if allowed_slugs is None:
            return items
        return [
            p
            for p in items
            if not p.get("slug") or str(p["slug"]) in allowed_slugs
        ]

    def _handle_collab_events(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        allowed_ws = self._effective_workspaces(handler)
        allowed_slugs = self.store.list_accessible_slugs(allowed_ws)
        q = self.collab.subscribe()
        begin_sse(handler)
        try:
            initial_presence = self._filter_presence_for_workspaces(
                self.collab.active_presence(), allowed_ws
            )
            if not send_sse_event(
                handler,
                "presence_update",
                {"presence": initial_presence},
            ):
                return
            while True:
                try:
                    event = q.get(timeout=15.0)
                except queue.Empty:
                    if not send_sse_comment(handler, "keepalive"):
                        break
                    continue
                evt_name = str(event.get("event") or "message")
                evt_data = dict(event.get("data") or {})
                if allowed_slugs is not None:
                    evt_slug = str(evt_data.get("slug") or "").strip()
                    if evt_slug and evt_slug not in allowed_slugs:
                        continue
                    if evt_name == "presence_update" and isinstance(evt_data.get("presence"), list):
                        evt_data["presence"] = [
                            p
                            for p in evt_data["presence"]
                            if isinstance(p, dict) and (not p.get("slug") or str(p["slug"]) in allowed_slugs)
                        ]
                if not send_sse_event(handler, evt_name, evt_data):
                    break
        finally:
            self.collab.unsubscribe(q)
            handler.close_connection = True

    def _handle_collab_presence(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Presence payload must be a JSON object.")
        allowed_ws = self._effective_workspaces(handler)
        user_obj = getattr(handler, "current_user", None)
        uid = (
            str(user_obj.get("username") or "").strip() if isinstance(user_obj, dict) else ""
        ) or str(payload.get("user_id") or "local").strip()
        display_name = (
            str(user_obj.get("display_name") or uid).strip() if isinstance(user_obj, dict) else ""
        ) or str(payload.get("display_name") or uid).strip()
        if bool(payload.get("leave", False)):
            presence = self.collab.leave(uid)
        else:
            raw_slug = str(payload.get("slug") or "").strip()
            slug = self._assert_book_access(handler, raw_slug) if raw_slug else ""
            raw_idx = payload.get("chapter_index")
            ch_idx = int(raw_idx) if raw_idx is not None and str(raw_idx).strip() != "" else None
            presence = self.collab.heartbeat(
                uid,
                display_name=display_name,
                slug=slug,
                chapter_index=ch_idx,
                view=str(payload.get("view") or "reader"),
                editing=bool(payload.get("editing", False)),
            )
        filtered = self._filter_presence_for_workspaces(presence, allowed_ws)
        send_json(handler, 200, {"presence": filtered, "count": len(filtered)})

    def _load_chapter_text_and_version(self, slug: str, idx: int) -> tuple[str, int]:
        """Load current chapter translation text and OCC version from SQLite or `translated.json`."""
        db_ch = self.db.get_chapter(slug, idx)
        if db_ch is not None:
            return str(db_ch.get("translation") or ""), int(db_ch.get("version") or 1)

        _, translated_path, _ = self._reader_paths(slug)
        if not translated_path.is_file():
            raise FileNotFoundError(f"translated.json not found for slug {slug!r}.")
        tr_data = json.loads(translated_path.read_text(encoding="utf-8"))
        ch = next(
            (c for c in (tr_data.get("chapters") or []) if isinstance(c, dict) and int(c.get("index", -1)) == idx),
            None,
        )
        if ch is None:
            raise FileNotFoundError(f"Translated chapter {idx} not found for slug {slug!r}.")
        return str(ch.get("translation") or ""), 1

    def _handle_collab_ws(
        self, handler: BaseHTTPRequestHandler, params: dict[str, str]
    ) -> None:
        """Handle RFC 6455 WebSocket upgrade and live CRDT co-editing session."""
        if not is_websocket_upgrade(handler.headers):
            raise HttpRequestError(426, "WebSocket upgrade required.")

        slug = self._assert_book_access(handler, params["slug"])
        try:
            idx = int(params["index"])
        except ValueError as exc:
            raise ValueError(f"Invalid chapter index: {params['index']!r}") from exc

        user_obj = getattr(handler, "current_user", None)
        if isinstance(user_obj, dict):
            user_id = str(user_obj.get("username") or "studio").strip() or "studio"
            display_name = str(user_obj.get("display_name") or user_id).strip() or user_id
            readonly = self.auth.is_enabled() and not role_allows(
                str(user_obj.get("role") or ""), "editor"
            )
        else:
            q = parse_query_params(handler.path)
            user_id = (get_query_param(q, "user_id") or "local").strip() or "local"
            display_name = (get_query_param(q, "display_name") or user_id).strip() or user_id
            readonly = False

        initial_text, current_version = self._load_chapter_text_and_version(slug, idx)

        try:
            ws = WebSocketConnection.handshake(handler)
        except WebSocketProtocolError as exc:
            raise HttpRequestError(400, str(exc)) from exc

        init_payload = self.collab.join_room(
            slug,
            idx,
            initial_text=initial_text,
            version=current_version,
            user_id=user_id,
            display_name=display_name,
            readonly=readonly,
            ws=ws,
        )
        site_id = str(init_payload["site_id"])

        try:
            if not ws.send_json(init_payload):
                return
            while True:
                raw_msg = ws.recv_message()
                if raw_msg is None:
                    break
                try:
                    msg = json.loads(raw_msg)
                except json.JSONDecodeError:
                    ws.send_json({"type": "error", "error": "Malformed JSON frame."})
                    continue
                if not isinstance(msg, dict):
                    continue

                msg_type = str(msg.get("type") or "").strip().lower()
                if msg_type == "ping":
                    ws.send_json({"type": "pong"})
                elif msg_type == "ops":
                    if readonly:
                        ws.send_json({"type": "error", "error": "Read-only role cannot edit."})
                        continue
                    ops = msg.get("ops")
                    if isinstance(ops, list) and ops:
                        self.collab.apply_room_ops(
                            slug,
                            idx,
                            site_id,
                            epoch=msg.get("epoch"),
                            ops=ops,
                        )
                elif msg_type == "cursor":
                    self.collab.update_peer_cursor(
                        slug,
                        idx,
                        site_id,
                        int(msg.get("start") or 0),
                        int(msg.get("end") or 0),
                    )
                elif msg_type == "save":
                    if readonly:
                        ws.send_json({"type": "error", "error": "Read-only role cannot save."})
                        continue
                    room_state = self.collab.get_room_text(slug, idx)
                    if room_state is None:
                        continue
                    room_text, _room_ver = room_state
                    clean_text = room_text.strip()
                    if not clean_text:
                        ws.send_json({"type": "error", "error": "Cannot save empty translation."})
                        continue
                    try:
                        saved_db, _ = self._persist_chapter_translation(
                            slug,
                            idx,
                            clean_text,
                            expected_version=None,
                            editor_name=user_id,
                            edit_comment=str(msg.get("comment") or "CRDT live save").strip(),
                        )
                        self.collab.mark_room_saved(
                            slug,
                            idx,
                            version=int(saved_db["version"]),
                            editor=user_id,
                        )
                    except Exception as exc:
                        ws.send_json({"type": "error", "error": str(exc)})
        finally:
            self.collab.leave_room(slug, idx, site_id)
            ws.close()

    def _handle_windows_scheduler_status(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        mod = self._import_module("windows_scheduler")
        send_json(handler, 200, mod.get_scheduler_overview(self.root_dir))

    def _handle_windows_scheduler_install(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Scheduler install payload must be a JSON object.")
        mod = self._import_module("windows_scheduler")
        target = str(payload.get("target") or "tracker").strip().lower()
        dry_run = bool(payload.get("dry_run", False))
        if target == "server":
            res = mod.install_logon_server_task(
                self.root_dir,
                host=str(payload.get("host") or self.host),
                port=int(payload.get("port") or self.port),
                tls=bool(payload.get("tls", self.tls_enabled)),
                require_auth=bool(payload.get("require_auth", self.require_auth)),
                lan=bool(payload.get("lan", self.lan_mode)),
                dry_run=dry_run,
            )
        else:
            res = mod.install_tracker_task(
                self.root_dir,
                interval_minutes=int(payload.get("interval_minutes") or 60),
                dry_run=dry_run,
                dry_run_flag=bool(payload.get("tracker_dry_run", False)),
            )
        send_json(handler, 200, res)

    def _handle_windows_scheduler_remove(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Scheduler remove payload must be a JSON object.")
        mod = self._import_module("windows_scheduler")
        target = str(payload.get("target") or "tracker").strip().lower()
        dry_run = bool(payload.get("dry_run", False))
        res = (
            mod.remove_logon_server_task(dry_run=dry_run)
            if target == "server"
            else mod.remove_tracker_task(dry_run=dry_run)
        )
        send_json(handler, 200, res)

    def _handle_windows_scheduler_run_now(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Scheduler run-now payload must be a JSON object.")
        mod = self._import_module("windows_scheduler")
        target = str(payload.get("target") or "tracker").strip().lower()
        task_name = mod.TASK_NAME_SERVER if target == "server" else mod.TASK_NAME_TRACKER
        send_json(handler, 200, mod.run_task_now(task_name))

    # ------------------------------------------------------------------
    # Local Folder Discovery & Open-Folder
    # ------------------------------------------------------------------

    def _handle_system_paths(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        send_json(
            handler,
            200,
            {
                "root_dir": str(self.root_dir.resolve()),
                "raw_dir": str(self.store.raw_dir.resolve()),
                "work_dir": str(self.store.work_dir.resolve()),
                "library_dir": str(self.store.library_dir.resolve()),
                "is_windows": os.name == "nt",
            },
        )

    def _handle_system_open_folder(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        payload = read_json_body(handler, allow_empty=True)
        if not isinstance(payload, dict):
            raise ValueError("Open folder payload must be a JSON object.")

        slug_raw = str(payload.get("slug") or "").strip()
        target = str(payload.get("target") or "work").strip().lower()
        dry_run = bool(payload.get("dry_run", False))

        if slug_raw:
            slug = self._assert_book_access(handler, slug_raw)
            target_dir = self.store.work_book_dir(slug)
        elif target == "library":
            target_dir = self.store.library_dir
        elif target == "raw":
            target_dir = self.store.raw_dir
        elif target == "root":
            target_dir = self.root_dir
        else:
            target_dir = self.store.work_dir

        resolved_target = target_dir.resolve()
        resolved_root = self.root_dir.resolve()
        if resolved_target != resolved_root and not resolved_target.is_relative_to(resolved_root):
            raise ValueError("Target folder escapes workspace root.")
        resolved_target.mkdir(parents=True, exist_ok=True)

        client_ip = resolve_client_ip(handler, trust_proxy=self.trust_proxy)
        opened = False
        if not dry_run and os.name == "nt" and client_ip in ("127.0.0.1", "::1", "localhost"):
            startfile = getattr(os, "startfile", None)
            if callable(startfile):
                startfile(str(resolved_target))
                opened = True

        send_json(
            handler,
            200,
            {
                "ok": True,
                "opened": opened,
                "path": str(resolved_target),
            },
        )


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for starting LoreLock Studio."""
    parser = argparse.ArgumentParser(description="Run the LoreLock Studio HTTP/HTTPS server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent.parent,
        help="Workspace root directory.",
    )
    parser.add_argument("--debug", action="store_true", help="Enable HTTP access log output.")
    parser.add_argument(
        "--require-auth",
        action="store_true",
        default=False,
        help="Enforce multi-user RBAC authentication on all non-public routes.",
    )
    parser.add_argument("--tls", action="store_true", default=False, help="Serve over HTTPS/TLS.")
    parser.add_argument("--tls-cert", type=Path, default=None, help="Path to PEM certificate.")
    parser.add_argument("--tls-key", type=Path, default=None, help="Path to PEM private key.")
    parser.add_argument(
        "--trust-proxy",
        action="store_true",
        default=False,
        help="Trust X-Forwarded-For / X-Forwarded-Proto and configured SSO proxy header.",
    )
    parser.add_argument(
        "--rate-limit-rpm",
        type=int,
        default=0,
        help="Optional per-IP API rate limit in requests per minute (0 = disabled).",
    )
    parser.add_argument(
        "--byo-only",
        action="store_true",
        default=None,
        help="Enable BYO-only legal compliance mode disabling third-party site scrapers/discovery/tracker.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for launching LoreLockServer."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    args = build_parser().parse_args(argv)
    server = LoreLockServer(
        root_dir=args.root,
        host=args.host,
        port=args.port,
        debug_logging=args.debug,
        require_auth=args.require_auth,
        tls=args.tls,
        tls_cert=args.tls_cert,
        tls_key=args.tls_key,
        trust_proxy=args.trust_proxy,
        rate_limit_rpm=args.rate_limit_rpm,
        byo_only=args.byo_only,
    )
    print(f"LoreLock Studio v{SERVER_VERSION} listening on {server.scheme}://{server.host}:{server.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Shutting down LoreLock Studio...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
