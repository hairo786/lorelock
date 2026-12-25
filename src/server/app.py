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

from .route_helpers import (
    HANZI_CHAR_RE,
    SERVER_VERSION,
    WORD_COUNT_RE,
    _bind_and_call,
    _rebuild_translated_md,
    _try_delegate,
)
from .routes_auth import AuthRoutesMixin
from .routes_bible import BibleRoutesMixin
from .routes_collab import CollabRoutesMixin
from .routes_library import LibraryRoutesMixin
from .routes_ops import OpsRoutesMixin
from .routes_reader import ReaderRoutesMixin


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

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Silence normal client-aborted socket disconnects (e.g. Windows WinError 10053)."""
        _exc_type, exc_val, _tb = sys.exc_info()
        if isinstance(exc_val, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class _StudioRequestHandler(BaseHTTPRequestHandler):
    """HTTP/1.1 request dispatcher for LoreLock Studio."""

    protocol_version = "HTTP/1.1"
    request_timeout = 30.0

    def setup(self) -> None:
        """Apply a read/idle socket timeout to prevent Slowloris and stuck keep-alive threads."""
        try:
            self.request.settimeout(self.request_timeout)
        except OSError:
            pass
        super().setup()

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
                self.close_connection = True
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
            from .security import _is_trusted_proxy_hop, resolve_direct_peer_ip

            if _is_trusted_proxy_hop(resolve_direct_peer_ip(self)):
                trusted = studio.sso.resolve_trusted_header_user(self.headers, trust_proxy=True)
            else:
                trusted = None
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
                    self.close_connection = True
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
                    self.close_connection = True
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
            self.close_connection = True
            send_error_json(self, 429, str(exc))
        except UnauthorizedError as exc:
            self.close_connection = True
            send_error_json(self, 401, str(exc))
        except ForbiddenError as exc:
            self.close_connection = True
            send_error_json(self, 403, str(exc))
        except HttpRequestError as exc:
            if exc.status >= 400:
                self.close_connection = True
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
            if int(self.headers.get("Content-Length") or 0) > 0:
                self.close_connection = True
            send_error_json(self, 400, str(exc))
        except (FileNotFoundError, KeyError) as exc:
            if int(self.headers.get("Content-Length") or 0) > 0:
                self.close_connection = True
            send_error_json(self, 404, str(exc))
        except Exception as exc:
            self.close_connection = True
            print(f"[lorelock] Unhandled server error on {self.path}: {exc}", file=sys.stderr)
            send_error_json(self, 500, "Internal server error.")


class LoreLockServer(
    AuthRoutesMixin,
    BibleRoutesMixin,
    ReaderRoutesMixin,
    LibraryRoutesMixin,
    CollabRoutesMixin,
    OpsRoutesMixin,
):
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

        # Load workspace .env and encrypted secret vault when started directly (e.g. `python -m src.server.app`)
        try:
            from dotenv import load_dotenv

            env_path = self.root_dir / ".env"
            if env_path.is_file():
                load_dotenv(dotenv_path=env_path, override=False)
        except Exception:
            pass
        try:
            import secret_store

            secret_store.load_secrets_into_env(self.root_dir, override=False)
        except Exception:
            pass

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
        """Signal active jobs, inbox watcher, and HTTP server loop to stop."""
        if getattr(self, "jobs", None) is not None and hasattr(self.jobs, "cancel_all_active"):
            try:
                self.jobs.cancel_all_active()
            except Exception:
                pass
        if getattr(self, "watcher", None) is not None and hasattr(self.watcher, "stop"):
            try:
                self.watcher.stop()
            except Exception:
                pass
        self.httpd.shutdown()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def server_close(self) -> None:
        """Close the underlying listening socket and pooled SQLite handles."""
        try:
            self.httpd.server_close()
        finally:
            if getattr(self, "db", None) is not None and hasattr(self.db, "close"):
                try:
                    self.db.close()
                except Exception:
                    pass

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
        if raw_path == "/robots.txt":
            robots_path = self.store.web_dir / "robots.txt"
            if robots_path.is_file():
                send_bytes(
                    handler,
                    200,
                    robots_path.read_bytes(),
                    "text/plain; charset=utf-8",
                    headers={"Cache-Control": "no-cache"},
                )
                return True
        if raw_path == "/sw.js":
            sw_path = self.store.web_dir / "sw.js"
            if sw_path.is_file():
                send_bytes(
                    handler,
                    200,
                    sw_path.read_bytes(),
                    "application/javascript; charset=utf-8",
                    headers={
                        "Cache-Control": "no-cache",
                        "Service-Worker-Allowed": "/",
                    },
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
        r.add("POST", "/api/books/{slug}/append-chapters", self._handle_book_append_chapters)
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
        r.add("POST", "/api/settings/providers/{provider}/test", self._handle_settings_test_key)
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

        # Local Folder Discovery, Open-Folder & Graceful Shutdown
        r.add("GET", "/api/system/paths", self._handle_system_paths)
        r.add("POST", "/api/system/open-folder", self._handle_system_open_folder)
        r.add("POST", "/api/system/shutdown", self._handle_system_shutdown)

        # v1.5.0 Reader, Language-Learner & Commercial Upgrades
        r.add("POST", "/api/demo/install", self._handle_demo_install)
        r.add("GET", "/api/books/{slug}/bible/glossary-tooltips", self._handle_bible_glossary_tooltips)
        r.add("GET", "/api/books/{slug}/bible/graph", self._handle_bible_graph)
        r.add("GET", "/api/books/{slug}/pronunciation", self._handle_pronunciation_get)
        r.add("PUT", "/api/books/{slug}/pronunciation", self._handle_pronunciation_put)
        r.add("POST", "/api/books/{slug}/pronunciation/seed", self._handle_pronunciation_seed)
        r.add("GET", "/api/series", self._handle_series_list)
        r.add("POST", "/api/series", self._handle_series_upsert)
        r.add("DELETE", "/api/series/{series_id}", self._handle_series_delete)
        r.add("POST", "/api/series/{series_id}/sync/{slug}", self._handle_series_sync)
        r.add("POST", "/api/series/{series_id}/apply/{slug}", self._handle_series_apply)
        r.add("POST", "/api/books/{slug}/chapters/{index}/judge", self._handle_chapter_judge)
        r.add("GET", "/api/books/{slug}/export/anki", self._handle_export_anki)
        r.add("GET", "/api/books/{slug}/export/bilingual-epub", self._handle_export_bilingual_epub)
        r.add("GET", "/api/books/{slug}/export/read-along-epub", self._handle_export_read_along_epub)
        r.add("GET", "/api/books/{slug}/audio/chapter/{index}", self._handle_chapter_audio_stream)
        r.add(
            "GET",
            "/api/books/{slug}/audio/chapter/{index}/timings",
            self._handle_chapter_audio_timings,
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
        try:
            server.shutdown()
        except Exception:
            pass
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
