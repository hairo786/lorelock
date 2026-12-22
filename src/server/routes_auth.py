"""Authentication, RBAC, workspace isolation, OIDC SSO, and TLS route handlers."""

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
from .security import LOOPBACK_HOSTS, is_request_https, resolve_client_ip
from .store import (
    DEFAULT_WORKSPACE_ID,
    atomic_write_json,
    atomic_write_text,
    resolve_contained_path,
    validate_slug,
    validate_workspace_id,
)
from .tls import generate_self_signed_cert, inspect_certificate
from .ws import WebSocketConnection, WebSocketProtocolError, is_websocket_upgrade


class AuthRoutesMixin:
    """Authentication, RBAC, workspace isolation, OIDC SSO, and TLS route handlers."""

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

    def _oidc_state_cookie_header(
        self, handler: BaseHTTPRequestHandler, state: str, *, clear: bool = False
    ) -> str:
        https = is_request_https(handler, tls_enabled=self.tls_enabled, trust_proxy=self.trust_proxy)
        secure_flag = "; Secure" if https else ""
        if clear:
            return f"lorelock_oidc_state=; Path=/api/auth/oidc; HttpOnly; SameSite=Lax{secure_flag}; Max-Age=0"
        return (
            f"lorelock_oidc_state={state}; Path=/api/auth/oidc; HttpOnly; SameSite=Lax"
            f"{secure_flag}; Max-Age=600"
        )

    @staticmethod
    def _extract_oidc_state_cookie(headers: Any) -> str:
        raw_cookie = headers.get("Cookie") if headers else None
        if not raw_cookie:
            return ""
        from http.cookies import SimpleCookie

        jar = SimpleCookie()
        try:
            jar.load(raw_cookie)
        except Exception:
            return ""
        morsel = jar.get("lorelock_oidc_state")
        return morsel.value.strip() if morsel and morsel.value else ""

    def _handle_auth_oidc_login(
        self, handler: BaseHTTPRequestHandler, _params: dict[str, str]
    ) -> None:
        auth_url, state = self.sso.build_authorize_url()
        state_cookie = self._oidc_state_cookie_header(handler, state)
        q = parse_query_params(handler.path)
        if get_query_bool(q, "json", False):
            send_json(
                handler,
                200,
                {"authorize_url": auth_url},
                headers={"Set-Cookie": state_cookie},
            )
            return
        handler.send_response(302)
        handler.send_header("Set-Cookie", state_cookie)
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
        cookie_state = self._extract_oidc_state_cookie(handler.headers)
        if not cookie_state or not hmac.compare_digest(cookie_state, state):
            raise UnauthorizedError("OIDC state cookie missing or mismatched (possible Login CSRF).")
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
        clear_state_cookie = self._oidc_state_cookie_header(handler, "", clear=True)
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
        handler.send_header("Set-Cookie", clear_state_cookie)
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

