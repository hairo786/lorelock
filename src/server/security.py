"""HTTP security headers, proxy-aware client resolution, and sliding-window rate limiting."""

from __future__ import annotations

import ipaddress
import threading
import time
import urllib.parse
from collections import defaultdict, deque
from typing import Any

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

_MAX_RATE_LIMIT_TRACKED_IPS = 4096
_METADATA_HOSTS: frozenset[str] = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "metadata.google.internal",
        "metadata.goog",
        "fd00:ec2::254",
    }
)


DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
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


_INTERNAL_PROXY_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _is_trusted_proxy_hop(ip_str: str) -> bool:
    """Return True if `ip_str` is an RFC1918/ULA/loopback/link-local internal proxy address (or in-process 'local')."""
    cleaned = ip_str.strip().strip("[]")
    if cleaned == "local":
        return True
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return any(ip_obj in net for net in _INTERNAL_PROXY_NETS)


def resolve_direct_peer_ip(handler: Any) -> str:
    """Return the raw TCP socket peer IP, never trusting proxy-forwarded headers."""
    client_addr = getattr(handler, "client_address", None)
    if isinstance(client_addr, (tuple, list)) and client_addr:
        return str(client_addr[0])
    return "local"


def resolve_client_ip(handler: Any, *, trust_proxy: bool = False) -> str:
    """Resolve client IP address, honoring forwarded headers only when the direct peer is a trusted proxy."""
    direct_ip = resolve_direct_peer_ip(handler)
    if (
        trust_proxy
        and _is_trusted_proxy_hop(direct_ip)
        and getattr(handler, "headers", None) is not None
    ):
        xff = (handler.headers.get("X-Forwarded-For") or "").strip()
        if xff:
            hops = [part.strip() for part in xff.split(",") if part.strip()]
            # Walk right-to-left past internal proxy hops to find the rightmost external client IP,
            # preventing attackers from spoofing leftmost X-Forwarded-For entries (e.g. 127.0.0.1).
            for hop in reversed(hops):
                if not _is_trusted_proxy_hop(hop):
                    return hop
            # If all hops are internal, prefer the rightmost non-loopback internal IP so a client
            # behind an internal proxy cannot spoof loopback (`127.0.0.1` / `::1`).
            for hop in reversed(hops):
                if hop.strip("[]") not in LOOPBACK_HOSTS:
                    return hop
            return direct_ip
        x_real = (handler.headers.get("X-Real-IP") or "").strip()
        if x_real and x_real.strip("[]") not in LOOPBACK_HOSTS:
            return x_real

    return direct_ip


def validate_outbound_base_url(
    url: str,
    *,
    allow_private: bool = True,
) -> str:
    """Validate an outbound HTTP(S) API base URL against scheme, credential, and metadata SSRF."""
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ValueError("Base URL cannot be empty.")
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme {scheme!r}; only http and https are allowed.")
    host = (parsed.hostname or "").strip().lower().strip("[]")
    if not host:
        raise ValueError("Base URL must include a valid hostname.")
    if parsed.username or parsed.password:
        raise ValueError("Embedded credentials in base URL are not allowed.")
    if host in _METADATA_HOSTS:
        raise ValueError(f"Blocked cloud metadata host in URL: {host!r}.")
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
            raise ValueError(f"Blocked restricted IP address in URL: {host!r}.")
        if not allow_private and (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved):
            raise ValueError(f"Private/loopback URL host is not allowed here: {host!r}.")
    return cleaned


def is_request_https(handler: Any, *, tls_enabled: bool, trust_proxy: bool = False) -> bool:
    """Return True when the client connection arrived over HTTPS directly or via trusted proxy."""
    if tls_enabled:
        return True
    if (
        trust_proxy
        and _is_trusted_proxy_hop(resolve_direct_peer_ip(handler))
        and getattr(handler, "headers", None) is not None
    ):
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

            if req_port is not None:
                effective_req_port = req_port
            elif trust_proxy:
                xf_port_raw = (headers.get("X-Forwarded-Port") or "").strip()
                xf_port: int | None = None
                if xf_port_raw:
                    try:
                        xf_port = int(xf_port_raw.split(",", 1)[0].strip())
                    except ValueError:
                        xf_port = None
                if xf_port is not None and 1 <= xf_port <= 65535:
                    effective_req_port = xf_port
                elif is_request_https(handler, tls_enabled=False, trust_proxy=True):
                    effective_req_port = 443
                else:
                    effective_req_port = 80
            else:
                effective_req_port = int(bind_port)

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
            if len(self._hits) >= _MAX_RATE_LIMIT_TRACKED_IPS and key not in self._hits:
                stale_keys = [
                    k for k, vals in self._hits.items() if not vals or vals[-1] <= cutoff
                ]
                for sk in stale_keys:
                    self._hits.pop(sk, None)
                if len(self._hits) >= _MAX_RATE_LIMIT_TRACKED_IPS:
                    oldest_key = min(
                        self._hits.items(),
                        key=lambda kv: kv[1][-1] if kv[1] else 0.0,
                    )[0]
                    self._hits.pop(oldest_key, None)

            dq = self._hits[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0
