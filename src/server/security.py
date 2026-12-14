"""HTTP security headers, proxy-aware client resolution, and sliding-window rate limiting."""

from __future__ import annotations

import threading
import time
import urllib.parse
from collections import defaultdict, deque
from typing import Any

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; "
    "connect-src 'self' ws: wss:; "
    "frame-ancestors 'self'"
)


def build_security_headers(
    *,
    is_https: bool,
    csp_enabled: bool = True,
    cors_origin: str | None = None,
) -> dict[str, str]:
    """Build standard HTTP security response headers."""
    headers: dict[str, str] = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "SAMEORIGIN",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    }
    if csp_enabled:
        headers["Content-Security-Policy"] = DEFAULT_CSP
    if is_https:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if cors_origin:
        headers["Access-Control-Allow-Origin"] = cors_origin
        headers["Vary"] = "Origin"
    return headers


def resolve_client_ip(handler: Any, *, trust_proxy: bool = False) -> str:
    """Resolve client IP address, honoring `X-Forwarded-For` only when `trust_proxy=True`."""
    if trust_proxy and getattr(handler, "headers", None) is not None:
        xff = (handler.headers.get("X-Forwarded-For") or "").strip()
        if xff:
            first = xff.split(",", 1)[0].strip()
            if first:
                return first
        x_real = (handler.headers.get("X-Real-IP") or "").strip()
        if x_real:
            return x_real

    client_addr = getattr(handler, "client_address", None)
    if isinstance(client_addr, (tuple, list)) and client_addr:
        return str(client_addr[0])
    return "local"


def is_request_https(handler: Any, *, tls_enabled: bool, trust_proxy: bool = False) -> bool:
    """Return True when the client connection arrived over HTTPS directly or via trusted proxy."""
    if tls_enabled:
        return True
    if trust_proxy and getattr(handler, "headers", None) is not None:
        proto = (handler.headers.get("X-Forwarded-Proto") or "").strip().lower()
        if proto == "https":
            return True
    return False


def extract_host_and_port(raw_host: str) -> tuple[str, int | None]:
    """Parse an HTTP `Host` header into `(lowercase_hostname, port_or_none)`."""
    cleaned = (raw_host or "").strip()
    if not cleaned:
        return "", None
    if cleaned.startswith("["):
        end_idx = cleaned.find("]")
        if end_idx != -1:
            host = cleaned[1:end_idx].strip().lower()
            rest = cleaned[end_idx + 1 :].strip()
            if rest.startswith(":"):
                try:
                    return host, int(rest[1:])
                except ValueError:
                    return host, None
            return host, None
    if cleaned.count(":") == 1:
        host_part, port_part = cleaned.rsplit(":", 1)
        try:
            return host_part.strip().lower(), int(port_part.strip())
        except ValueError:
            return host_part.strip().lower(), None
    return cleaned.lower(), None


def validate_request_origin_and_host(
    handler: Any,
    *,
    bind_host: str,
    bind_port: int,
    lan_mode: bool = False,
    trust_proxy: bool = False,
    method: str = "GET",
    path: str = "/",
) -> tuple[bool, str]:
    """Validate `Host`, `Sec-Fetch-Site`, and `Origin` headers to prevent DNS rebinding and CSRF."""
    headers = getattr(handler, "headers", None)
    if headers is None:
        return True, ""

    raw_host = (headers.get("Host") or "").strip()
    req_host, req_port = extract_host_and_port(raw_host)

    bind_clean = (bind_host or "").strip().lower().strip("[]")
    if bind_clean in LOOPBACK_HOSTS and not lan_mode and not trust_proxy:
        if req_host and req_host not in LOOPBACK_HOSTS:
            return False, "Forbidden: untrusted Host header."

    upper_method = (method or "GET").upper()
    is_ws_upgrade = (
        "websocket" in (headers.get("Upgrade") or "").strip().lower()
        or bool((headers.get("Sec-WebSocket-Key") or "").strip())
    )
    if is_ws_upgrade or (
        upper_method in ("POST", "PUT", "DELETE", "PATCH") and (path or "/").startswith("/api/")
    ):
        sec_fetch_site = (headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site == "cross-site":
            return False, "Forbidden: cross-site request blocked."

        origin = (headers.get("Origin") or "").strip()
        if origin:
            if origin.lower() == "null":
                return False, "Forbidden: null Origin blocked."
            parsed = urllib.parse.urlsplit(origin)
            origin_host = (parsed.hostname or "").strip().lower()
            if parsed.scheme not in ("http", "https") or not origin_host:
                return False, "Forbidden: invalid Origin header."

            origin_port = parsed.port
            if origin_port is None:
                origin_port = 443 if parsed.scheme == "https" else 80

            effective_req_port = req_port if req_port is not None else int(bind_port)
            if req_host:
                same_host = origin_host == req_host
                both_loopback = origin_host in LOOPBACK_HOSTS and req_host in LOOPBACK_HOSTS
                if not ((same_host or both_loopback) and origin_port == effective_req_port):
                    return False, "Forbidden: cross-origin request blocked."
            else:
                if origin_host not in LOOPBACK_HOSTS or origin_port != int(bind_port):
                    return False, "Forbidden: cross-origin request blocked."

    return True, ""


class SlidingWindowRateLimiter:
    """Thread-safe per-IP sliding-window request rate limiter."""

    def __init__(self, max_requests: int = 0, window_seconds: float = 60.0) -> None:
        self.max_requests = max(0, int(max_requests))
        self.window_seconds = max(1.0, float(window_seconds))
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    @property
    def enabled(self) -> bool:
        """Return True when rate limiting is active (`max_requests > 0`)."""
        return self.max_requests > 0

    def allow(self, client_ip: str) -> tuple[bool, int]:
        """Check and record one request for `client_ip`.

        Returns `(allowed, retry_after_seconds)`.
        """
        if self.max_requests <= 0:
            return True, 0

        key = (client_ip or "local").strip() or "local"
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            dq = self._hits[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0
