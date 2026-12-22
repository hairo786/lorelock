"""OIDC / OAuth2 authorization-code SSO and trusted-reverse-proxy header authentication."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any

import requests

from .auth import validate_role

STATE_TTL_SECONDS = 600.0
MAX_PENDING_STATES = 1024


@dataclass(frozen=True)
class OIDCProviderConfig:
    """OIDC / OAuth2 provider settings loaded from environment variables."""

    client_id: str
    client_secret: str
    auth_url: str
    token_url: str
    userinfo_url: str
    redirect_uri: str
    scopes: str = "openid profile email"
    default_role: str = "reader"
    provider_name: str = "SSO"

    @classmethod
    def from_env(cls) -> OIDCProviderConfig:
        """Build OIDCProviderConfig from `LORELOCK_OIDC_*` environment variables."""
        raw_role = os.getenv("LORELOCK_OIDC_DEFAULT_ROLE", "reader").strip() or "reader"
        try:
            role = validate_role(raw_role)
        except ValueError:
            role = "reader"

        return cls(
            client_id=os.getenv("LORELOCK_OIDC_CLIENT_ID", "").strip(),
            client_secret=os.getenv("LORELOCK_OIDC_CLIENT_SECRET", "").strip(),
            auth_url=os.getenv("LORELOCK_OIDC_AUTH_URL", "").strip(),
            token_url=os.getenv("LORELOCK_OIDC_TOKEN_URL", "").strip(),
            userinfo_url=os.getenv("LORELOCK_OIDC_USERINFO_URL", "").strip(),
            redirect_uri=os.getenv("LORELOCK_OIDC_REDIRECT_URI", "").strip(),
            scopes=os.getenv("LORELOCK_OIDC_SCOPES", "openid profile email").strip() or "openid profile email",
            default_role=role,
            provider_name=os.getenv("LORELOCK_OIDC_PROVIDER_NAME", "SSO").strip() or "SSO",
        )

    def is_configured(self) -> bool:
        """Return True when all required OIDC endpoints and client credentials are present."""
        return bool(
            self.client_id
            and self.client_secret
            and self.auth_url
            and self.token_url
            and self.userinfo_url
            and self.redirect_uri
        )


class SSOHelper:
    """Coordinates OIDC authorization-code login flows and trusted-proxy SSO headers."""

    def __init__(self, config: OIDCProviderConfig | None = None) -> None:
        self._explicit_config = config
        self._lock = threading.Lock()
        self._pending_states: dict[str, tuple[float, str]] = {}

    @property
    def config(self) -> OIDCProviderConfig:
        """Return explicit config or dynamically read current environment config."""
        if self._explicit_config is not None:
            return self._explicit_config
        return OIDCProviderConfig.from_env()

    def is_oidc_enabled(self) -> bool:
        """Return True if OIDC SSO is configured."""
        return self.config.is_configured()

    @staticmethod
    def trusted_header_name() -> str:
        """Return configured trusted SSO header name (if any)."""
        return os.getenv("LORELOCK_TRUSTED_SSO_HEADER", "").strip()

    def public_config(self, *, trust_proxy: bool = False) -> dict[str, Any]:
        """Return safe public SSO configuration (no client secrets)."""
        cfg = self.config
        trusted_hdr = self.trusted_header_name()
        return {
            "oidc_enabled": cfg.is_configured(),
            "provider_name": cfg.provider_name,
            "authorize_endpoint": "/api/auth/oidc/login" if cfg.is_configured() else "",
            "redirect_uri": cfg.redirect_uri if cfg.is_configured() else "",
            "trusted_header_enabled": bool(trust_proxy and trusted_hdr),
            "trusted_header_name": trusted_hdr if trust_proxy else "",
        }

    def _prune_states_unlocked(self, now: float) -> None:
        cutoff = now - STATE_TTL_SECONDS
        expired = [state for state, (ts, _v) in self._pending_states.items() if ts < cutoff]
        for state in expired:
            self._pending_states.pop(state, None)
        if len(self._pending_states) >= MAX_PENDING_STATES:
            by_age = sorted(self._pending_states.items(), key=lambda kv: kv[1][0])
            for old_state, _ in by_age[: max(1, len(self._pending_states) - MAX_PENDING_STATES + 1)]:
                self._pending_states.pop(old_state, None)

    @staticmethod
    def _pkce_challenge(verifier: str) -> str:
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    def build_authorize_url(self) -> tuple[str, str]:
        """Generate an OIDC authorize URL with an ephemeral CSRF `state` nonce and PKCE S256."""
        cfg = self.config
        if not cfg.is_configured():
            raise ValueError("OIDC SSO is not configured.")

        state = secrets.token_urlsafe(24)
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = self._pkce_challenge(code_verifier)
        now = time.monotonic()
        with self._lock:
            self._prune_states_unlocked(now)
            self._pending_states[state] = (now, code_verifier)

        query = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": cfg.client_id,
                "redirect_uri": cfg.redirect_uri,
                "scope": cfg.scopes,
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        sep = "&" if "?" in cfg.auth_url else "?"
        return f"{cfg.auth_url}{sep}{query}", state

    def _consume_state_with_verifier(self, state: str) -> tuple[bool, str]:
        """Validate and atomically consume an OIDC CSRF state nonce, returning `(ok, verifier)`."""
        cleaned = str(state or "").strip()
        if not cleaned:
            return False, ""
        now = time.monotonic()
        with self._lock:
            self._prune_states_unlocked(now)
            entry = self._pending_states.pop(cleaned, None)
            if entry is None:
                return False, ""
            issued_at, verifier = entry
            if (now - issued_at) > STATE_TTL_SECONDS:
                return False, ""
            return True, verifier

    def consume_state(self, state: str) -> bool:
        """Validate and atomically consume an OIDC CSRF state nonce."""
        ok, _ = self._consume_state_with_verifier(state)
        return ok

    def exchange_code_for_userinfo(
        self,
        code: str,
        state: str,
        *,
        http_post: Any = None,
        http_get: Any = None,
    ) -> dict[str, Any]:
        """Validate state, exchange authorization code (with PKCE verifier) for tokens, and fetch userinfo."""
        cfg = self.config
        if not cfg.is_configured():
            raise ValueError("OIDC SSO is not configured.")
        state_ok, code_verifier = self._consume_state_with_verifier(state)
        if not state_ok:
            raise ValueError("Invalid or expired OIDC state parameter.")
        clean_code = str(code or "").strip()
        if not clean_code:
            raise ValueError("Missing OIDC authorization code.")

        post_fn = http_post or requests.post
        get_fn = http_get or requests.get

        token_payload = {
            "grant_type": "authorization_code",
            "code": clean_code,
            "redirect_uri": cfg.redirect_uri,
            "client_id": cfg.client_id,
            "client_secret": cfg.client_secret,
        }
        if code_verifier:
            token_payload["code_verifier"] = code_verifier

        token_resp = post_fn(
            cfg.token_url,
            data=token_payload,
            headers={"Accept": "application/json"},
            timeout=15,
        )
        if getattr(token_resp, "status_code", 500) >= 400:
            raise ValueError(f"OIDC token exchange failed (HTTP {token_resp.status_code}).")
        token_data = token_resp.json()
        access_token = str(token_data.get("access_token") or "").strip()
        if not access_token:
            raise ValueError("OIDC token response did not contain an access_token.")

        info_resp = get_fn(
            cfg.userinfo_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
            timeout=15,
        )
        if getattr(info_resp, "status_code", 500) >= 400:
            raise ValueError(f"OIDC userinfo request failed (HTTP {info_resp.status_code}).")
        userinfo = info_resp.json()
        if not isinstance(userinfo, dict):
            raise ValueError("OIDC userinfo payload must be a JSON object.")

        verified_email = ""
        raw_email = str(userinfo.get("email") or "").strip()
        if raw_email and userinfo.get("email_verified") is not False:
            verified_email = raw_email

        raw_user = (
            userinfo.get("preferred_username")
            or verified_email
            or userinfo.get("sub")
            or ""
        )
        username = str(raw_user).split("@", 1)[0].strip()
        if not username:
            raise ValueError("OIDC userinfo did not include a usable username or verified email.")

        return {
            "username": username,
            "display_name": str(userinfo.get("name") or username).strip(),
            "email": verified_email,
            "default_role": cfg.default_role,
            "sub": str(userinfo.get("sub") or ""),
        }

    def resolve_trusted_header_user(
        self,
        headers: Any,
        *,
        trust_proxy: bool = False,
    ) -> dict[str, str] | None:
        """Extract authenticated user info from a trusted proxy header when enabled."""
        if not trust_proxy or headers is None:
            return None
        header_name = self.trusted_header_name()
        if not header_name:
            return None

        raw_val = (headers.get(header_name) or "").strip()
        if not raw_val:
            return None

        email = raw_val if "@" in raw_val else ""
        username = raw_val.split("@", 1)[0].strip()
        if not username:
            return None

        display_hdr = os.getenv("LORELOCK_TRUSTED_SSO_NAME_HEADER", "").strip()
        display_name = (headers.get(display_hdr) or "").strip() if display_hdr else ""
        raw_role = os.getenv("LORELOCK_OIDC_DEFAULT_ROLE", "reader").strip() or "reader"
        try:
            default_role = validate_role(raw_role)
        except ValueError:
            default_role = "reader"

        return {
            "username": username,
            "display_name": display_name or username,
            "email": email,
            "default_role": default_role,
        }
