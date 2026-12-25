"""Multi-user authentication, scrypt password hashing, session/token management, and RBAC."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import threading
import time
import urllib.parse
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

from .store import (
    ConflictError,
    DEFAULT_WORKSPACE_ID,
    atomic_write_json,
    resolve_contained_path,
    validate_workspace_id,
)

AUTH_USERS_FILENAME = "_auth_users.json"
AUTH_SESSIONS_FILENAME = "_auth_sessions.json"
AUTH_RESET_TOKENS_FILENAME = "_auth_reset_tokens.json"
SESSION_COOKIE_NAME = "lorelock_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days
DEFAULT_RESET_TTL_MINUTES = 30
TOKEN_PREFIX = "llk_"
RESET_TOKEN_PREFIX = "rst_"

VALID_ROLES = ("reader", "editor", "admin")
ROLE_LEVEL: dict[str, int] = {
    "reader": 1,
    "editor": 2,
    "admin": 3,
}

USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,31}$")
MIN_PASSWORD_LEN = 6

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32

RATE_LIMIT_WINDOW_SECONDS = 300.0
RATE_LIMIT_MAX_FAILURES = 10


class AuthError(ValueError):
    """Base authentication error."""


class AuthRateLimitError(AuthError):
    """Raised when login attempts exceed the sliding-window rate limit."""


class UnauthorizedError(AuthError):
    """Raised when credentials or session token are missing/invalid."""


class ForbiddenError(AuthError):
    """Raised when an authenticated user lacks the required role."""


def _utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    """Format a UTC datetime as ISO-8601 string."""
    target = dt or _utc_now()
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc_iso(raw: str | None) -> datetime | None:
    """Parse an ISO-8601 UTC timestamp string safely."""
    if not raw or not isinstance(raw, str):
        return None
    try:
        cleaned = raw.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _hash_secret(secret_value: str) -> str:
    """Return hex SHA-256 digest for session or API tokens."""
    return hashlib.sha256(secret_value.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """Hash a plaintext password using stdlib scrypt with a 16-byte random salt."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LEN} characters long.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(digest).decode("ascii")
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt_b64}${hash_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val = int(parts[1])
        r_val = int(parts[2])
        p_val = int(parts[3])
        salt = base64.b64decode(parts[4].encode("ascii"))
        expected = base64.b64decode(parts[5].encode("ascii"))
    except (ValueError, TypeError):
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n_val,
        r=r_val,
        p=p_val,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def validate_username(username: str) -> str:
    """Validate and normalize a username."""
    if not isinstance(username, str):
        raise ValueError("Username must be a string.")
    cleaned = username.strip()
    if not USERNAME_RE.match(cleaned):
        raise ValueError(
            "Username must be 2-32 characters (letters, digits, '.', '_', '-') starting with alphanumeric."
        )
    return cleaned


def validate_role(role: str) -> str:
    """Validate an RBAC role name."""
    cleaned = str(role or "").strip().lower()
    if cleaned not in VALID_ROLES:
        raise ValueError(f"Invalid role {role!r}. Must be one of: {', '.join(VALID_ROLES)}.")
    return cleaned


def normalize_user_workspaces(
    workspace: str | None = None,
    workspaces: list[str] | tuple[str, ...] | None = None,
) -> tuple[str, list[str]]:
    """Normalize primary `workspace` and deduplicated `workspaces` list for a user."""
    cleaned: list[str] = []
    if workspaces is not None:
        for item in workspaces:
            raw = str(item or "").strip()
            if not raw:
                continue
            ws_id = validate_workspace_id(raw)
            if ws_id not in cleaned:
                cleaned.append(ws_id)

    raw_primary = str(workspace or "").strip()
    if raw_primary:
        primary = validate_workspace_id(raw_primary)
    elif cleaned:
        primary = cleaned[0]
    else:
        primary = validate_workspace_id(None)

    merged: list[str] = [primary]
    for ws_id in cleaned:
        if ws_id not in merged:
            merged.append(ws_id)
    return primary, merged


def role_allows(user_role: str, required_role: str | None) -> bool:
    """Return True if `user_role` satisfies `required_role`."""
    if required_role is None:
        return True
    user_lvl = ROLE_LEVEL.get(str(user_role or "").lower(), 0)
    req_lvl = ROLE_LEVEL.get(str(required_role or "").lower(), 999)
    return user_lvl >= req_lvl


def required_role_for_request(method: str, raw_path: str) -> str | None:
    """Determine minimum RBAC role (`None`, `'reader'`, `'editor'`, `'admin'`) for a route."""
    upper_method = method.upper()
    path = urllib.parse.urlsplit(raw_path).path or "/"
    if upper_method == "OPTIONS":
        return None

    # Public static web UI assets (SPA handles login modal cleanly)
    if upper_method in ("GET", "HEAD") and not path.startswith("/api/") and not path.startswith("/opds"):
        return None

    # Public auth & health endpoints
    if path in (
        "/api/health",
        "/api/auth/status",
        "/api/auth/setup",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/reset-password",
        "/api/auth/oidc/config",
        "/api/auth/oidc/login",
        "/api/auth/oidc/callback",
    ):
        return None

    # OPDS feeds (read-only e-reader catalog)
    if path == "/opds" or path.startswith("/opds/"):
        return "reader"

    # Self-service auth & workspace listing endpoints
    if path in ("/api/auth/me", "/api/auth/me/password", "/api/auth/tokens", "/api/workspaces") or path.startswith(
        "/api/auth/tokens/"
    ):
        return "reader"

    # WebSocket CRDT collaboration (read-only allowed for readers; write enforced on room ops)
    if path.startswith("/api/ws/collab/"):
        return "reader"

    # Admin-only auth, workspaces CRUD, TLS, DB sync, filesystem sync, Windows Task Scheduler mutation, & provider settings
    if (
        path.startswith("/api/auth/users")
        or (path == "/api/workspaces" and upper_method != "GET")
        or path.startswith("/api/workspaces/")
        or path == "/api/auth/config"
        or path == "/api/auth/reset-token"
        or path == "/api/settings/providers"
        or path.startswith("/api/settings/providers/")
        or path == "/api/library/sync"
        or path == "/api/security/tls"
        or (upper_method == "POST" and path == "/api/security/tls/generate")
        or (upper_method == "POST" and path == "/api/db/sync")
        or path == "/api/system/paths"
        or (upper_method == "POST" and path == "/api/system/shutdown")
        or path == "/api/scheduler/windows"
        or (
            upper_method == "POST"
            and path
            in (
                "/api/scheduler/windows/install",
                "/api/scheduler/windows/remove",
                "/api/scheduler/windows/run-now",
            )
        )
    ):
        return "admin"

    # Personal bookshelf CRUD for logged-in readers (bundle import mutates workspace -> editor)
    if path == "/api/bundles/import":
        return "editor"
    if path == "/api/library" or path.startswith("/api/library/"):
        return "reader"

    # Read-only cost estimation & live collaboration presence heartbeat / comments
    if upper_method == "POST" and path == "/api/estimate":
        return "reader"
    if upper_method == "POST" and path == "/api/collab/presence":
        return "reader"
    if upper_method == "POST" and re.fullmatch(
        r"/api/books/[^/]+/chapters/[^/]+/comments", path
    ):
        return "reader"

    # Read-only API GET/HEAD endpoints (excluding admin/editor endpoints checked above)
    if upper_method in ("GET", "HEAD") and path.startswith("/api/"):
        return "reader"

    if upper_method == "POST" and path == "/api/system/open-folder":
        return "editor"

    # Editor write/job/pipeline endpoints
    editor_prefixes = (
        "/api/acquire/",
        "/api/ocr/",
        "/api/catalog",
        "/api/inbox/",
        "/api/books/",
        "/api/jobs",
        "/api/calques",
        "/api/profiles",
        "/api/watcher",
        "/api/demo/",
        "/api/series",
    )
    if any(path == p or path.startswith(p) for p in editor_prefixes):
        return "editor"

    # Fail-closed default for any unrecognized /api/* path
    if path.startswith("/api/"):
        return "admin"
    return "reader"


class AuthStore:
    """Thread-safe JSON-backed user, session, token, and rate-limit store."""

    def __init__(self, root_dir: Path | str, *, require_auth: bool = False) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.work_dir = self.root_dir / "work"
        self.users_path = resolve_contained_path(self.work_dir, AUTH_USERS_FILENAME)
        self.sessions_path = resolve_contained_path(self.work_dir, AUTH_SESSIONS_FILENAME)
        self.reset_tokens_path = resolve_contained_path(self.work_dir, AUTH_RESET_TOKENS_FILENAME)
        self._require_auth_flag = bool(require_auth)

        self._lock = threading.RLock()
        self._failed_attempts: dict[str, deque[float]] = defaultdict(deque)

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    def _load_users_doc_unlocked(self) -> dict[str, Any]:
        if not self.users_path.is_file():
            return {
                "version": 1,
                "auth_enabled": False,
                "users": [],
            }
        try:
            raw = json.loads(self.users_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "auth_enabled": False, "users": []}
        if not isinstance(raw, dict):
            return {"version": 1, "auth_enabled": False, "users": []}
        users = raw.get("users")
        if not isinstance(users, list):
            users = []
        return {
            "version": int(raw.get("version", 1) or 1),
            "auth_enabled": bool(raw.get("auth_enabled", False)),
            "users": [u for u in users if isinstance(u, dict)],
        }

    def _save_users_doc_unlocked(self, doc: dict[str, Any]) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.users_path, doc, backup=self.users_path.is_file(), mode=0o600)

    def _load_sessions_doc_unlocked(self) -> dict[str, Any]:
        if not self.sessions_path.is_file():
            return {"version": 1, "sessions": {}}
        try:
            raw = json.loads(self.sessions_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "sessions": {}}
        if not isinstance(raw, dict) or not isinstance(raw.get("sessions"), dict):
            return {"version": 1, "sessions": {}}
        return {"version": 1, "sessions": dict(raw["sessions"])}

    def _save_sessions_doc_unlocked(self, doc: dict[str, Any]) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.sessions_path, doc, backup=False, mode=0o600)

    def _load_reset_tokens_doc_unlocked(self) -> dict[str, Any]:
        if not self.reset_tokens_path.is_file():
            return {"version": 1, "tokens": {}}
        try:
            raw = json.loads(self.reset_tokens_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "tokens": {}}
        if not isinstance(raw, dict) or not isinstance(raw.get("tokens"), dict):
            return {"version": 1, "tokens": {}}
        return {"version": 1, "tokens": dict(raw["tokens"])}

    def _save_reset_tokens_doc_unlocked(self, doc: dict[str, Any]) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.reset_tokens_path, doc, backup=False, mode=0o600)

    @staticmethod
    def _sanitize_user(user: dict[str, Any], *, include_tokens: bool = False) -> dict[str, Any]:
        primary_ws, ws_list = normalize_user_workspaces(
            user.get("workspace"),
            user.get("workspaces") if isinstance(user.get("workspaces"), list) else None,
        )
        out: dict[str, Any] = {
            "id": str(user.get("id") or ""),
            "username": str(user.get("username") or ""),
            "display_name": str(user.get("display_name") or user.get("username") or ""),
            "email": str(user.get("email") or ""),
            "workspace": primary_ws,
            "workspaces": ws_list,
            "role": str(user.get("role") or "reader"),
            "active": bool(user.get("active", True)),
            "created_at": str(user.get("created_at") or ""),
            "last_login_at": str(user.get("last_login_at") or ""),
        }
        if include_tokens:
            tokens = user.get("api_tokens") or []
            out["api_tokens"] = [
                {
                    "id": str(t.get("id") or ""),
                    "label": str(t.get("label") or ""),
                    "prefix": str(t.get("prefix") or ""),
                    "created_at": str(t.get("created_at") or ""),
                    "last_used_at": str(t.get("last_used_at") or ""),
                }
                for t in tokens
                if isinstance(t, dict)
            ]
        return out

    # ------------------------------------------------------------------
    # Status & configuration
    # ------------------------------------------------------------------

    def has_users(self) -> bool:
        """Return True if at least one user account exists."""
        with self._lock:
            doc = self._load_users_doc_unlocked()
            return len(doc["users"]) > 0

    def is_enabled(self) -> bool:
        """Return True if authentication is enforced on this workspace."""
        with self._lock:
            doc = self._load_users_doc_unlocked()
            if self._require_auth_flag:
                return True
            return bool(doc.get("auth_enabled", False))

    def get_status(self, current_user: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return public auth configuration status for UI bootstrap."""
        with self._lock:
            doc = self._load_users_doc_unlocked()
            has_users = len(doc["users"]) > 0
            enabled = bool(self._require_auth_flag or doc.get("auth_enabled", False))
            return {
                "auth_enabled": enabled,
                "require_auth_flag": self._require_auth_flag,
                "has_users": has_users,
                "needs_setup": not has_users,
                "authenticated": current_user is not None,
                "user": self._sanitize_user(current_user) if current_user else None,
            }

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        """Enable or disable authentication enforcement."""
        with self._lock:
            doc = self._load_users_doc_unlocked()
            if enabled and not doc["users"]:
                raise ValueError("Create an admin account before enabling authentication.")
            doc["auth_enabled"] = bool(enabled)
            self._save_users_doc_unlocked(doc)
            return {
                "auth_enabled": bool(self._require_auth_flag or doc["auth_enabled"]),
                "has_users": len(doc["users"]) > 0,
            }

    # ------------------------------------------------------------------
    # Bootstrap & user CRUD
    # ------------------------------------------------------------------

    def setup_initial_admin(
        self,
        username: str,
        password: str,
        *,
        display_name: str = "",
        enable_auth: bool = True,
    ) -> dict[str, Any]:
        """Create the very first admin account and optionally enable auth."""
        clean_user = validate_username(username)
        pw_hash = hash_password(password)
        now = _utc_iso()

        with self._lock:
            doc = self._load_users_doc_unlocked()
            if doc["users"]:
                raise ConflictError("Initial admin setup has already been completed.")
            user = {
                "id": f"usr_{secrets.token_hex(8)}",
                "username": clean_user,
                "display_name": (display_name or "").strip() or clean_user,
                "workspace": DEFAULT_WORKSPACE_ID,
                "workspaces": [DEFAULT_WORKSPACE_ID],
                "role": "admin",
                "active": True,
                "password_hash": pw_hash,
                "api_tokens": [],
                "created_at": now,
                "last_login_at": "",
            }
            doc["users"].append(user)
            doc["auth_enabled"] = bool(enable_auth or self._require_auth_flag)
            self._save_users_doc_unlocked(doc)
            return self._sanitize_user(user)

    def list_users(self) -> list[dict[str, Any]]:
        """Return all users without password hashes."""
        with self._lock:
            doc = self._load_users_doc_unlocked()
            return [self._sanitize_user(u, include_tokens=True) for u in doc["users"]]

    def get_user(self, username: str) -> dict[str, Any] | None:
        """Fetch sanitized user record by username (case-insensitive)."""
        target = username.strip().lower()
        with self._lock:
            doc = self._load_users_doc_unlocked()
            for u in doc["users"]:
                if str(u.get("username") or "").lower() == target:
                    return self._sanitize_user(u, include_tokens=True)
        return None

    def create_user(
        self,
        username: str,
        password: str,
        *,
        role: str = "reader",
        display_name: str = "",
        email: str = "",
        workspace: str | None = None,
        workspaces: list[str] | None = None,
        active: bool = True,
    ) -> dict[str, Any]:
        """Create a new user account."""
        clean_user = validate_username(username)
        clean_role = validate_role(role)
        primary_ws, ws_list = normalize_user_workspaces(workspace, workspaces)
        pw_hash = hash_password(password)
        now = _utc_iso()

        with self._lock:
            doc = self._load_users_doc_unlocked()
            if any(str(u.get("username") or "").lower() == clean_user.lower() for u in doc["users"]):
                raise ConflictError(f"Username {clean_user!r} already exists.")
            user = {
                "id": f"usr_{secrets.token_hex(8)}",
                "username": clean_user,
                "display_name": (display_name or "").strip() or clean_user,
                "email": str(email or "").strip(),
                "workspace": primary_ws,
                "workspaces": ws_list,
                "role": clean_role,
                "active": bool(active),
                "password_hash": pw_hash,
                "api_tokens": [],
                "created_at": now,
                "last_login_at": "",
            }
            doc["users"].append(user)
            self._save_users_doc_unlocked(doc)
            return self._sanitize_user(user)

    def ensure_sso_user(
        self,
        username: str,
        *,
        display_name: str = "",
        email: str = "",
        default_role: str = "reader",
        workspace: str = "default",
        sso_sub: str = "",
    ) -> dict[str, Any]:
        """Return an existing SSO-provisioned user or auto-provision a new SSO user."""
        raw_clean = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(username or "").strip()).strip("._-")
        if not raw_clean or not raw_clean[0].isalnum():
            raw_clean = f"sso_{secrets.token_hex(4)}"
        clean_user = validate_username(raw_clean[:32])
        clean_role = validate_role(default_role)
        clean_email = str(email or "").strip()
        clean_display = (display_name or "").strip() or clean_user
        clean_sub = str(sso_sub or "").strip()

        with self._lock:
            doc = self._load_users_doc_unlocked()
            matched_idx: int | None = None
            if clean_sub:
                for idx, existing in enumerate(doc["users"]):
                    if (
                        bool(existing.get("sso_provisioned", False))
                        and str(existing.get("sso_sub") or "").strip() == clean_sub
                    ):
                        matched_idx = idx
                        break
                if matched_idx is None:
                    for existing in doc["users"]:
                        same_user = str(existing.get("username") or "").lower() == clean_user.lower()
                        same_email = (
                            bool(clean_email)
                            and str(existing.get("email") or "").lower() == clean_email.lower()
                        )
                        if same_user or same_email:
                            raise UnauthorizedError(
                                "SSO identity does not match existing account."
                            )
            else:
                for idx, existing in enumerate(doc["users"]):
                    same_user = str(existing.get("username") or "").lower() == clean_user.lower()
                    same_email = (
                        bool(clean_email)
                        and str(existing.get("email") or "").lower() == clean_email.lower()
                    )
                    if same_user or same_email:
                        if not bool(existing.get("sso_provisioned", False)):
                            raise UnauthorizedError(
                                "Account belongs to a local password user; SSO cannot take over local accounts."
                            )
                        if str(existing.get("sso_sub") or "").strip():
                            raise UnauthorizedError(
                                "SSO identity does not match existing OIDC account."
                            )
                        existing_email = str(existing.get("email") or "").strip().lower()
                        if existing_email != clean_email.lower():
                            raise UnauthorizedError(
                                "SSO email does not match existing account."
                            )
                        matched_idx = idx
                        break

            if matched_idx is not None:
                existing = doc["users"][matched_idx]
                if not bool(existing.get("active", True)):
                    raise UnauthorizedError("SSO account is disabled.")
                updated = dict(existing)
                updated["last_login_at"] = _utc_iso()
                if clean_sub and not updated.get("sso_sub"):
                    updated["sso_sub"] = clean_sub
                if clean_email and not updated.get("email"):
                    updated["email"] = clean_email
                if display_name and not updated.get("display_name"):
                    updated["display_name"] = clean_display
                doc["users"][matched_idx] = updated
                self._save_users_doc_unlocked(doc)
                return self._sanitize_user(updated)

            now = _utc_iso()
            # Provision with a high-entropy random password so password login isn't trivially guessed
            pw_hash = hash_password(secrets.token_urlsafe(32))
            primary_ws, ws_list = normalize_user_workspaces(workspace)
            user = {
                "id": f"usr_{secrets.token_hex(8)}",
                "username": clean_user,
                "display_name": clean_display,
                "email": clean_email,
                "workspace": primary_ws,
                "workspaces": ws_list,
                "role": clean_role,
                "active": True,
                "password_hash": pw_hash,
                "api_tokens": [],
                "created_at": now,
                "last_login_at": now,
                "sso_provisioned": True,
                "sso_sub": clean_sub,
            }
            doc["users"].append(user)
            self._save_users_doc_unlocked(doc)
            return self._sanitize_user(user)

    def _count_active_admins_unlocked(self, doc: dict[str, Any]) -> int:
        return sum(
            1
            for u in doc["users"]
            if str(u.get("role") or "").lower() == "admin" and bool(u.get("active", True))
        )

    def update_user(self, username: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update role, active flag, display_name, or password for an existing user."""
        target = username.strip().lower()
        with self._lock:
            doc = self._load_users_doc_unlocked()
            idx = next(
                (i for i, u in enumerate(doc["users"]) if str(u.get("username") or "").lower() == target),
                None,
            )
            if idx is None:
                raise FileNotFoundError(f"User {username!r} not found.")
            user = dict(doc["users"][idx])

            new_role = validate_role(payload["role"]) if "role" in payload and payload["role"] is not None else user["role"]
            new_active = bool(payload["active"]) if "active" in payload and payload["active"] is not None else bool(user.get("active", True))

            was_active_admin = user.get("role") == "admin" and bool(user.get("active", True))
            remains_active_admin = new_role == "admin" and new_active
            if was_active_admin and not remains_active_admin and self._count_active_admins_unlocked(doc) <= 1:
                raise ValueError("Cannot demote or deactivate the last active admin user.")

            user["role"] = new_role
            user["active"] = new_active
            if "display_name" in payload and payload["display_name"] is not None:
                user["display_name"] = str(payload["display_name"]).strip() or user["username"]
            if "email" in payload and payload["email"] is not None:
                user["email"] = str(payload["email"]).strip()
            if "workspace" in payload and payload["workspace"] is not None:
                req_ws_list = payload.get("workspaces") if isinstance(payload.get("workspaces"), list) else None
                primary_ws, ws_list = normalize_user_workspaces(str(payload["workspace"]), req_ws_list)
                user["workspace"] = primary_ws
                user["workspaces"] = ws_list
            elif "workspaces" in payload and isinstance(payload["workspaces"], list):
                primary_ws, ws_list = normalize_user_workspaces(
                    str(user.get("workspace") or DEFAULT_WORKSPACE_ID),
                    payload["workspaces"],
                )
                user["workspace"] = primary_ws
                user["workspaces"] = ws_list
            password_changed = False
            if payload.get("password"):
                user["password_hash"] = hash_password(str(payload["password"]))
                password_changed = True

            doc["users"][idx] = user
            self._save_users_doc_unlocked(doc)
            if password_changed or not new_active:
                self._revoke_user_sessions_unlocked(str(user.get("id") or ""))
            return self._sanitize_user(user, include_tokens=True)

    def reassign_workspace_users(
        self,
        old_workspace: str,
        target_workspace: str = DEFAULT_WORKSPACE_ID,
    ) -> int:
        """Reassign any users referencing `old_workspace` to `target_workspace`."""
        old_ws = validate_workspace_id(old_workspace)
        target_ws = validate_workspace_id(target_workspace)
        if old_ws == target_ws:
            return 0
        updated_count = 0
        with self._lock:
            doc = self._load_users_doc_unlocked()
            changed = False
            for idx, raw_u in enumerate(doc["users"]):
                u = dict(raw_u)
                primary, ws_list = normalize_user_workspaces(
                    u.get("workspace"),
                    u.get("workspaces") if isinstance(u.get("workspaces"), list) else None,
                )
                if primary != old_ws and old_ws not in ws_list:
                    continue
                new_primary = target_ws if primary == old_ws else primary
                new_list = [target_ws if w == old_ws else w for w in ws_list]
                new_primary, new_list = normalize_user_workspaces(new_primary, new_list)
                u["workspace"] = new_primary
                u["workspaces"] = new_list
                doc["users"][idx] = u
                updated_count += 1
                changed = True
            if changed:
                self._save_users_doc_unlocked(doc)
        return updated_count

    def delete_user(self, username: str) -> dict[str, str]:
        """Delete a user account and revoke all their active sessions."""
        target = username.strip().lower()
        with self._lock:
            doc = self._load_users_doc_unlocked()
            victim = next(
                (u for u in doc["users"] if str(u.get("username") or "").lower() == target),
                None,
            )
            if victim is None:
                raise FileNotFoundError(f"User {username!r} not found.")
            if victim.get("role") == "admin" and bool(victim.get("active", True)):
                if self._count_active_admins_unlocked(doc) <= 1:
                    raise ValueError("Cannot delete the last active admin user.")

            victim_id = str(victim.get("id") or "")
            victim_name = str(victim.get("username") or username)
            doc["users"] = [u for u in doc["users"] if str(u.get("username") or "").lower() != target]
            self._save_users_doc_unlocked(doc)

            # Purge sessions belonging to deleted user
            sdoc = self._load_sessions_doc_unlocked()
            sessions = sdoc["sessions"]
            kept = {
                k: v
                for k, v in sessions.items()
                if isinstance(v, dict) and v.get("user_id") != victim_id
            }
            if len(kept) != len(sessions):
                sdoc["sessions"] = kept
                self._save_sessions_doc_unlocked(sdoc)

            return {"deleted": victim_name}

    def change_password(self, username: str, current_password: str, new_password: str) -> None:
        """Allow a user to change their own password after verifying current password."""
        target = username.strip().lower()
        with self._lock:
            doc = self._load_users_doc_unlocked()
            idx = next(
                (i for i, u in enumerate(doc["users"]) if str(u.get("username") or "").lower() == target),
                None,
            )
            if idx is None:
                raise FileNotFoundError(f"User {username!r} not found.")
            user = dict(doc["users"][idx])
            if not verify_password(current_password, str(user.get("password_hash") or "")):
                raise UnauthorizedError("Current password is incorrect.")
            user["password_hash"] = hash_password(new_password)
            doc["users"][idx] = user
            self._save_users_doc_unlocked(doc)
            self._revoke_user_sessions_unlocked(str(user.get("id") or ""))

    def _revoke_user_sessions_unlocked(self, user_id: str) -> None:
        """Remove all persisted sessions belonging to `user_id`."""
        if not user_id:
            return
        sdoc = self._load_sessions_doc_unlocked()
        sessions = sdoc["sessions"]
        kept = {
            k: v
            for k, v in sessions.items()
            if isinstance(v, dict) and str(v.get("user_id") or "") != user_id
        }
        if len(kept) != len(sessions):
            sdoc["sessions"] = kept
            self._save_sessions_doc_unlocked(sdoc)

    # ------------------------------------------------------------------
    # One-time password reset tokens & optional SMTP delivery
    # ------------------------------------------------------------------

    def create_password_reset_token(
        self,
        username: str,
        *,
        ttl_minutes: int = DEFAULT_RESET_TTL_MINUTES,
    ) -> dict[str, Any]:
        """Generate a one-time SHA-256 hashed password reset token for `username`."""
        target = str(username or "").strip().lower()
        ttl = max(1, int(ttl_minutes))
        now = _utc_now()
        expires = now + timedelta(minutes=ttl)
        raw_token = RESET_TOKEN_PREFIX + secrets.token_urlsafe(24)
        token_hash = _hash_secret(raw_token)

        with self._lock:
            doc = self._load_users_doc_unlocked()
            user = next(
                (u for u in doc["users"] if str(u.get("username") or "").lower() == target),
                None,
            )
            if user is None:
                raise FileNotFoundError(f"User {username!r} not found.")

            r_doc = self._load_reset_tokens_doc_unlocked()
            # Prune expired tokens and replace any older tokens for the same user
            r_doc["tokens"] = {
                k: v
                for k, v in r_doc["tokens"].items()
                if isinstance(v, dict)
                and (_parse_utc_iso(v.get("expires_at")) or now) > now
                and str(v.get("user_id") or "") != str(user["id"])
            }
            r_doc["tokens"][token_hash] = {
                "user_id": str(user["id"]),
                "username": str(user["username"]),
                "created_at": _utc_iso(now),
                "expires_at": _utc_iso(expires),
            }
            self._save_reset_tokens_doc_unlocked(r_doc)

            return {
                "username": str(user["username"]),
                "email": str(user.get("email") or ""),
                "reset_token": raw_token,
                "expires_at": _utc_iso(expires),
                "ttl_minutes": ttl,
            }

    def redeem_password_reset_token(self, raw_token: str, new_password: str) -> dict[str, Any]:
        """Verify a one-time reset token, update password, and revoke active sessions."""
        cleaned = str(raw_token or "").strip()
        if not cleaned:
            raise UnauthorizedError("Reset token is required.")
        new_hash = hash_password(new_password)
        token_hash = _hash_secret(cleaned)
        now = _utc_now()

        with self._lock:
            r_doc = self._load_reset_tokens_doc_unlocked()
            entry = r_doc["tokens"].pop(token_hash, None)
            if not isinstance(entry, dict):
                raise UnauthorizedError("Invalid or already-used password reset token.")

            exp_dt = _parse_utc_iso(entry.get("expires_at"))
            if exp_dt is None or exp_dt <= now:
                self._save_reset_tokens_doc_unlocked(r_doc)
                raise UnauthorizedError("Password reset token has expired.")

            user_id = str(entry.get("user_id") or "")
            doc = self._load_users_doc_unlocked()
            idx = next(
                (i for i, u in enumerate(doc["users"]) if str(u.get("id") or "") == user_id),
                None,
            )
            if idx is None:
                self._save_reset_tokens_doc_unlocked(r_doc)
                raise FileNotFoundError("User associated with reset token no longer exists.")

            user = dict(doc["users"][idx])
            user["password_hash"] = new_hash
            doc["users"][idx] = user
            self._save_users_doc_unlocked(doc)
            self._save_reset_tokens_doc_unlocked(r_doc)

            # Revoke all active sessions for security
            sdoc = self._load_sessions_doc_unlocked()
            sdoc["sessions"] = {
                k: v
                for k, v in sdoc["sessions"].items()
                if isinstance(v, dict) and str(v.get("user_id") or "") != user_id
            }
            self._save_sessions_doc_unlocked(sdoc)

            return self._sanitize_user(user)

    @staticmethod
    def send_password_reset_email(
        to_email: str,
        username: str,
        reset_token: str,
        *,
        base_url: str = "",
    ) -> bool:
        """Send a password reset email if `LORELOCK_SMTP_HOST` is configured.

        Returns True if sent, False if SMTP is unconfigured or recipient email is empty.
        """
        recipient = str(to_email or "").strip()
        smtp_host = os.getenv("LORELOCK_SMTP_HOST", "").strip()
        if not recipient or not smtp_host:
            return False

        smtp_port = int(os.getenv("LORELOCK_SMTP_PORT", "587") or "587")
        smtp_user = os.getenv("LORELOCK_SMTP_USER", "").strip()
        smtp_pass = os.getenv("LORELOCK_SMTP_PASSWORD", "").strip()
        smtp_from = os.getenv("LORELOCK_SMTP_FROM", "").strip() or smtp_user or "noreply@lorelock.local"
        use_tls = os.getenv("LORELOCK_SMTP_TLS", "true").strip().lower() not in ("0", "false", "no")

        msg = EmailMessage()
        msg["Subject"] = "LoreLock Studio Password Reset"
        msg["From"] = smtp_from
        msg["To"] = recipient
        link_line = f"\nServer URL: {base_url.rstrip('/')}\n" if base_url else "\n"
        msg.set_content(
            f"Hello {username},\n\n"
            f"A password reset was requested for your LoreLock Studio account.{link_line}\n"
            f"One-time reset token:\n{reset_token}\n\n"
            f"This token expires in {DEFAULT_RESET_TTL_MINUTES} minutes.\n"
        )

        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            if use_tls:
                server.starttls()
            if smtp_user and smtp_pass:
                server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return True

    # ------------------------------------------------------------------
    # Rate limiting & Authentication
    # ------------------------------------------------------------------

    def _rate_limit_keys(self, client_ip: str, username: str) -> tuple[str, str]:
        ip = (client_ip or "local").strip()
        uname = (username or "").strip().lower()
        return f"ip:{ip}", f"ip_user:{ip}:{uname}"

    def _check_rate_limit_unlocked(self, client_ip: str, username: str) -> None:
        now = time.monotonic()
        cutoff = now - RATE_LIMIT_WINDOW_SECONDS
        for key in self._rate_limit_keys(client_ip, username):
            dq = self._failed_attempts[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= RATE_LIMIT_MAX_FAILURES:
                raise AuthRateLimitError(
                    "Too many failed login attempts. Please wait a few minutes and try again."
                )

    def _record_failure_unlocked(self, client_ip: str, username: str) -> None:
        now = time.monotonic()
        cutoff = now - RATE_LIMIT_WINDOW_SECONDS
        if len(self._failed_attempts) >= 4096:
            stale = [k for k, dq in self._failed_attempts.items() if not dq or dq[-1] < cutoff]
            for sk in stale:
                self._failed_attempts.pop(sk, None)
        for key in self._rate_limit_keys(client_ip, username):
            self._failed_attempts[key].append(now)

    def _clear_failures_unlocked(self, client_ip: str, username: str) -> None:
        for key in self._rate_limit_keys(client_ip, username):
            self._failed_attempts.pop(key, None)

    def authenticate(
        self,
        username: str,
        password: str,
        *,
        client_ip: str = "local",
    ) -> dict[str, Any]:
        """Verify username & password (or personal API token), enforcing sliding-window rate limits."""
        clean_user = (username or "").strip()
        with self._lock:
            self._check_rate_limit_unlocked(client_ip, clean_user)
            doc = self._load_users_doc_unlocked()
            idx = next(
                (
                    i
                    for i, u in enumerate(doc["users"])
                    if str(u.get("username") or "").lower() == clean_user.lower()
                ),
                None,
            )
            if idx is None:
                self._record_failure_unlocked(client_ip, clean_user)
                raise UnauthorizedError("Invalid username or password.")

            user = dict(doc["users"][idx])
            if not bool(user.get("active", True)):
                self._record_failure_unlocked(client_ip, clean_user)
                raise UnauthorizedError("Account is disabled.")

            password_ok = verify_password(password, str(user.get("password_hash") or ""))
            if not password_ok and password.startswith(TOKEN_PREFIX):
                tok_hash = _hash_secret(password)
                for tok in user.get("api_tokens") or []:
                    if isinstance(tok, dict) and hmac.compare_digest(
                        str(tok.get("token_hash") or ""), tok_hash
                    ):
                        password_ok = True
                        tok["last_used_at"] = _utc_iso()
                        break

            if not password_ok:
                self._record_failure_unlocked(client_ip, clean_user)
                raise UnauthorizedError("Invalid username or password.")

            self._clear_failures_unlocked(client_ip, clean_user)
            user["last_login_at"] = _utc_iso()
            doc["users"][idx] = user
            self._save_users_doc_unlocked(doc)
            return self._sanitize_user(user)

    # ------------------------------------------------------------------
    # Sessions & Personal API Tokens
    # ------------------------------------------------------------------

    def create_session(
        self,
        user: dict[str, Any],
        *,
        ttl_seconds: int = SESSION_TTL_SECONDS,
    ) -> tuple[str, dict[str, Any]]:
        """Create a persisted session returning `(raw_token, session_record)`."""
        raw_token = secrets.token_urlsafe(32)
        token_hash = _hash_secret(raw_token)
        now = _utc_now()
        expires = now + timedelta(seconds=max(60, int(ttl_seconds)))

        rec = {
            "user_id": str(user["id"]),
            "username": str(user["username"]),
            "role": str(user["role"]),
            "created_at": _utc_iso(now),
            "expires_at": _utc_iso(expires),
        }

        with self._lock:
            sdoc = self._load_sessions_doc_unlocked()
            # Prune expired sessions opportunistically
            sdoc["sessions"] = {
                k: v
                for k, v in sdoc["sessions"].items()
                if isinstance(v, dict)
                and (_parse_utc_iso(v.get("expires_at")) or now) > now
            }
            sdoc["sessions"][token_hash] = rec
            self._save_sessions_doc_unlocked(sdoc)

        return raw_token, rec

    def validate_session(self, raw_token: str) -> dict[str, Any] | None:
        """Validate a session token and return the sanitized active user, or None."""
        if not raw_token or not isinstance(raw_token, str):
            return None
        token_hash = _hash_secret(raw_token.strip())
        now = _utc_now()

        with self._lock:
            sdoc = self._load_sessions_doc_unlocked()
            sess = sdoc["sessions"].get(token_hash)
            if not isinstance(sess, dict):
                return None

            exp_dt = _parse_utc_iso(sess.get("expires_at"))
            if exp_dt is None or exp_dt <= now:
                sdoc["sessions"].pop(token_hash, None)
                self._save_sessions_doc_unlocked(sdoc)
                return None

            doc = self._load_users_doc_unlocked()
            user = next(
                (u for u in doc["users"] if str(u.get("id") or "") == str(sess.get("user_id") or "")),
                None,
            )
            if user is None or not bool(user.get("active", True)):
                sdoc["sessions"].pop(token_hash, None)
                self._save_sessions_doc_unlocked(sdoc)
                return None

            return self._sanitize_user(user)

    def revoke_session(self, raw_token: str | None) -> bool:
        """Invalidate a session token if present."""
        if not raw_token:
            return False
        token_hash = _hash_secret(raw_token.strip())
        with self._lock:
            sdoc = self._load_sessions_doc_unlocked()
            removed = sdoc["sessions"].pop(token_hash, None) is not None
            if removed:
                self._save_sessions_doc_unlocked(sdoc)
            return removed

    def create_api_token(self, username: str, label: str = "CLI / Script Token") -> dict[str, Any]:
        """Issue a personal API token (`llk_...`) for programmatic or OPDS access."""
        target = username.strip().lower()
        clean_label = (label or "").strip() or "API Token"
        raw_token = TOKEN_PREFIX + secrets.token_urlsafe(24)
        tok_hash = _hash_secret(raw_token)
        tok_id = f"tok_{secrets.token_hex(6)}"
        now = _utc_iso()

        with self._lock:
            doc = self._load_users_doc_unlocked()
            idx = next(
                (i for i, u in enumerate(doc["users"]) if str(u.get("username") or "").lower() == target),
                None,
            )
            if idx is None:
                raise FileNotFoundError(f"User {username!r} not found.")
            user = dict(doc["users"][idx])
            tokens = list(user.get("api_tokens") or [])
            tokens.append(
                {
                    "id": tok_id,
                    "label": clean_label,
                    "prefix": raw_token[:10] + "...",
                    "token_hash": tok_hash,
                    "created_at": now,
                    "last_used_at": "",
                }
            )
            user["api_tokens"] = tokens
            doc["users"][idx] = user
            self._save_users_doc_unlocked(doc)

        return {
            "id": tok_id,
            "label": clean_label,
            "prefix": raw_token[:10] + "...",
            "token": raw_token,
            "created_at": now,
        }

    def revoke_api_token(self, username: str, token_id: str) -> dict[str, str]:
        """Revoke a personal API token owned by `username`."""
        target = username.strip().lower()
        with self._lock:
            doc = self._load_users_doc_unlocked()
            idx = next(
                (i for i, u in enumerate(doc["users"]) if str(u.get("username") or "").lower() == target),
                None,
            )
            if idx is None:
                raise FileNotFoundError(f"User {username!r} not found.")
            user = dict(doc["users"][idx])
            tokens = list(user.get("api_tokens") or [])
            remaining = [t for t in tokens if isinstance(t, dict) and t.get("id") != token_id]
            if len(remaining) == len(tokens):
                raise FileNotFoundError(f"API token {token_id!r} not found.")
            user["api_tokens"] = remaining
            doc["users"][idx] = user
            self._save_users_doc_unlocked(doc)
        return {"deleted": token_id}

    def validate_api_token(self, raw_token: str) -> dict[str, Any] | None:
        """Validate a `llk_...` personal API token and return sanitized active user."""
        if not raw_token or not raw_token.startswith(TOKEN_PREFIX):
            return None
        tok_hash = _hash_secret(raw_token.strip())
        with self._lock:
            doc = self._load_users_doc_unlocked()
            for u in doc["users"]:
                if not bool(u.get("active", True)):
                    continue
                for tok in u.get("api_tokens") or []:
                    if isinstance(tok, dict) and hmac.compare_digest(
                        str(tok.get("token_hash") or ""), tok_hash
                    ):
                        now = _utc_now()
                        prev_used = _parse_utc_iso(tok.get("last_used_at"))
                        if prev_used is None or (now - prev_used).total_seconds() >= 300.0:
                            tok["last_used_at"] = _utc_iso(now)
                            self._save_users_doc_unlocked(doc)
                        return self._sanitize_user(u)
        return None

    # ------------------------------------------------------------------
    # HTTP Request credential resolution
    # ------------------------------------------------------------------

    @staticmethod
    def extract_cookie_token(headers: Any) -> str | None:
        """Extract `lorelock_session` cookie value from request headers."""
        raw_cookie = headers.get("Cookie") if headers else None
        if not raw_cookie:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw_cookie)
        except Exception:
            return None
        morsel = jar.get(SESSION_COOKIE_NAME)
        return morsel.value.strip() if morsel and morsel.value else None

    def resolve_request_user(
        self,
        headers: Any,
        query_params: dict[str, list[str]] | None = None,
        *,
        client_ip: str = "local",
        allow_query_token: bool = True,
    ) -> dict[str, Any] | None:
        """Resolve an authenticated user from Bearer header, Cookie, optional query token, or Basic auth."""
        auth_header = (headers.get("Authorization") or "").strip() if headers else ""
        if auth_header:
            lower = auth_header.lower()
            if lower.startswith("bearer "):
                token = auth_header[7:].strip()
                if token.startswith(TOKEN_PREFIX):
                    user = self.validate_api_token(token)
                    if user is not None:
                        return user
                return self.validate_session(token)

            if lower.startswith("basic "):
                b64_part = auth_header[6:].strip()
                try:
                    decoded = base64.b64decode(b64_part).decode("utf-8")
                except Exception:
                    return None
                if ":" in decoded:
                    uname, pw = decoded.split(":", 1)
                    try:
                        return self.authenticate(uname, pw, client_ip=client_ip)
                    except AuthError:
                        return None

        cookie_token = self.extract_cookie_token(headers)
        if cookie_token:
            user = self.validate_session(cookie_token)
            if user is not None:
                return user

        if allow_query_token and query_params:
            q_tokens = query_params.get("token")
            if q_tokens and q_tokens[0]:
                q_tok = q_tokens[0].strip()
                if q_tok.startswith(TOKEN_PREFIX):
                    return self.validate_api_token(q_tok)
                return self.validate_session(q_tok)

        return None
