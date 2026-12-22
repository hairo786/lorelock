"""Lightweight stdlib HTTP routing, body parsing, static serving, and SSE helpers."""

from __future__ import annotations

import email.parser
import email.policy
import gzip
import json
import mimetypes
import re
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable

MIME_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".epub": "application/epub+zip",
    ".m4b": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".zip": "application/zip",
    ".json": "application/json; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}

PARAM_PATTERN = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
DEFAULT_MAX_JSON_BYTES = 32 * 1024 * 1024
DEFAULT_MAX_UPLOAD_BYTES = 128 * 1024 * 1024
STATIC_CHUNK_SIZE = 64 * 1024
GZIP_MIN_BYTES = 2048
_COMPRESSIBLE_MIME_PREFIXES = (
    "application/json",
    "text/",
    "application/javascript",
    "application/atom+xml",
    "application/opensearchdescription+xml",
    "image/svg+xml",
)


class HttpRequestError(ValueError):
    """HTTP-mapped validation/request parsing error."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Route:
    """Compiled HTTP route definition."""

    method: str
    pattern: str
    regex: re.Pattern[str]
    handler: Callable[..., None]


def compile_route_regex(pattern: str) -> re.Pattern[str]:
    """Compile a `/path/{param}/...` route pattern into a regex."""
    parts: list[str] = ["^"]
    pos = 0
    for match in PARAM_PATTERN.finditer(pattern):
        parts.append(re.escape(pattern[pos : match.start()]))
        param_name = match.group(1)
        parts.append(f"(?P<{param_name}>[^/]+)")
        pos = match.end()
    parts.append(re.escape(pattern[pos:]))
    parts.append("$")
    return re.compile("".join(parts))


class Router:
    """Minimal regex-based HTTP method + path router with `{param}` decoding."""

    def __init__(self) -> None:
        self._routes: list[Route] = []

    def add(self, method: str, pattern: str, handler: Callable[..., None]) -> None:
        """Register a route handler for an HTTP method and path pattern."""
        self._routes.append(
            Route(
                method=method.upper(),
                pattern=pattern,
                regex=compile_route_regex(pattern),
                handler=handler,
            )
        )

    def get(self, pattern: str) -> Callable[[Callable[..., None]], Callable[..., None]]:
        """Decorator for registering a GET route."""
        return self._decorator("GET", pattern)

    def post(self, pattern: str) -> Callable[[Callable[..., None]], Callable[..., None]]:
        """Decorator for registering a POST route."""
        return self._decorator("POST", pattern)

    def put(self, pattern: str) -> Callable[[Callable[..., None]], Callable[..., None]]:
        """Decorator for registering a PUT route."""
        return self._decorator("PUT", pattern)

    def delete(self, pattern: str) -> Callable[[Callable[..., None]], Callable[..., None]]:
        """Decorator for registering a DELETE route."""
        return self._decorator("DELETE", pattern)

    def _decorator(
        self, method: str, pattern: str
    ) -> Callable[[Callable[..., None]], Callable[..., None]]:
        def _wrap(fn: Callable[..., None]) -> Callable[..., None]:
            self.add(method, pattern, fn)
            return fn

        return _wrap

    def match(
        self, method: str, raw_path: str
    ) -> tuple[Callable[..., None] | None, dict[str, str], bool]:
        """Match request method and URL path.

        Returns `(handler, decoded_params, path_matched_other_method)`.
        """
        split = urllib.parse.urlsplit(raw_path)
        path = split.path or "/"
        upper_method = method.upper()
        other_method = False

        for route in self._routes:
            m = route.regex.match(path)
            if m is None:
                continue
            if route.method != upper_method:
                other_method = True
                continue
            params = {
                key: urllib.parse.unquote(val)
                for key, val in m.groupdict().items()
            }
            return route.handler, params, False

        return None, {}, other_method


def parse_query_params(raw_path: str) -> dict[str, list[str]]:
    """Parse query string parameters from a request URL path."""
    query = urllib.parse.urlsplit(raw_path).query
    return urllib.parse.parse_qs(query, keep_blank_values=True)


def get_query_param(
    params: dict[str, list[str]], key: str, default: str | None = None
) -> str | None:
    """Return the first query value for `key`, or `default` if absent."""
    vals = params.get(key)
    if not vals:
        return default
    return vals[0]


def get_query_bool(
    params: dict[str, list[str]], key: str, default: bool = False
) -> bool:
    """Parse a boolean query parameter (`1/true/yes/on` vs `0/false/no/off`)."""
    val = get_query_param(params, key)
    if val is None:
        return default
    lowered = val.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    return default


def read_body(
    handler: BaseHTTPRequestHandler,
    *,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> bytes:
    """Read raw request body bytes bounded by `max_bytes`."""
    transfer_encoding = (handler.headers.get("Transfer-Encoding") or "").lower()
    if "chunked" in transfer_encoding:
        chunks: list[bytes] = []
        total = 0
        while True:
            size_line = handler.rfile.readline(64)
            if not size_line:
                break
            size_str = size_line.split(b";", 1)[0].strip()
            if not size_str or size_str.startswith((b"-", b"+")):
                raise HttpRequestError(400, "Invalid chunked request encoding.")
            try:
                chunk_size = int(size_str, 16)
            except ValueError as exc:
                raise HttpRequestError(400, "Invalid chunked request encoding.") from exc
            if chunk_size < 0:
                raise HttpRequestError(400, "Invalid negative chunk size.")
            if chunk_size == 0:
                while True:
                    trailer = handler.rfile.readline(1024)
                    if not trailer or trailer in (b"\r\n", b"\n"):
                        break
                break
            total += chunk_size
            if total > max_bytes:
                raise HttpRequestError(413, f"Request body exceeds {max_bytes} bytes.")
            data = handler.rfile.read(chunk_size)
            if len(data) != chunk_size:
                raise HttpRequestError(400, "Unexpected EOF in chunked request body.")
            chunks.append(data)
            crlf = handler.rfile.read(2)
            if crlf != b"\r\n":
                raise HttpRequestError(400, "Malformed chunked terminator.")
        return b"".join(chunks)

    content_len_hdr = handler.headers.get("Content-Length")
    if content_len_hdr is None or not content_len_hdr.strip():
        return b""
    try:
        length = int(content_len_hdr.strip())
    except ValueError as exc:
        raise HttpRequestError(400, "Invalid Content-Length header.") from exc
    if length < 0:
        raise HttpRequestError(400, "Negative Content-Length header.")
    if length > max_bytes:
        raise HttpRequestError(413, f"Request body exceeds {max_bytes} bytes.")
    if length == 0:
        return b""

    data = handler.rfile.read(length)
    if len(data) < length:
        raise HttpRequestError(400, "Incomplete request body.")
    return data


def read_json_body(
    handler: BaseHTTPRequestHandler,
    *,
    allow_empty: bool = False,
    max_bytes: int = DEFAULT_MAX_JSON_BYTES,
) -> Any:
    """Read and parse a UTF-8 JSON request body."""
    raw = read_body(handler, max_bytes=max_bytes)
    if not raw.strip():
        if allow_empty:
            return {}
        raise HttpRequestError(400, "Request body must be valid JSON.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HttpRequestError(400, "Request body must be valid UTF-8.") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HttpRequestError(400, f"Malformed JSON body: {exc.msg}") from exc


def extract_upload_payload(
    handler: BaseHTTPRequestHandler,
    *,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> tuple[str | None, bytes, dict[str, str]]:
    """Extract `(filename, data_bytes, fields)` from multipart or raw binary uploads."""
    content_type = handler.headers.get("Content-Type") or ""
    raw = read_body(handler, max_bytes=max_bytes)

    if content_type.lower().startswith("multipart/form-data"):
        header_block = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode(
            "utf-8"
        )
        msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(
            header_block + raw
        )
        if not msg.is_multipart():
            raise HttpRequestError(400, "Invalid multipart/form-data payload.")

        filename: str | None = None
        file_bytes: bytes | None = None
        fields: dict[str, str] = {}
        for part in msg.iter_parts():
            disp_name = part.get_param("name", header="content-disposition")
            part_filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if part_filename is not None:
                if file_bytes is None:
                    filename = urllib.parse.unquote(part_filename)
                    file_bytes = payload
            elif disp_name:
                fields[str(disp_name)] = payload.decode("utf-8", errors="replace")

        if file_bytes is None:
            raise HttpRequestError(400, "Multipart upload missing file part.")
        return filename, file_bytes, fields

    x_filename = handler.headers.get("X-Filename")
    filename = urllib.parse.unquote(x_filename).strip() if x_filename else None
    return filename or None, raw, {}


def guess_mime_type(path: Path) -> str:
    """Return a UTF-8-aware MIME type string for `path`."""
    suffix = path.suffix.lower()
    if suffix in MIME_TYPES:
        return MIME_TYPES[suffix]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _should_gzip_response(
    handler: BaseHTTPRequestHandler,
    content_type: str,
    data_len: int,
    headers: dict[str, str] | None,
) -> bool:
    """Return True if response should be gzip-encoded for the current request."""
    if data_len < GZIP_MIN_BYTES or handler.command == "HEAD":
        return False
    if headers and any(k.lower() == "content-encoding" for k in headers):
        return False
    mime_lower = (content_type or "").lower()
    if not any(mime_lower.startswith(prefix) for prefix in _COMPRESSIBLE_MIME_PREFIXES):
        return False
    accept_enc = (handler.headers.get("Accept-Encoding") or "").lower()
    return "gzip" in accept_enc


def send_bytes(
    handler: BaseHTTPRequestHandler,
    status: int,
    data: bytes,
    content_type: str,
    *,
    headers: dict[str, str] | None = None,
) -> None:
    """Write a complete HTTP response with explicit Content-Length (and optional gzip)."""
    payload = data
    use_gzip = _should_gzip_response(handler, content_type, len(data), headers)
    if use_gzip:
        payload = gzip.compress(data, compresslevel=5)

    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(payload)))
    if use_gzip:
        handler.send_header("Content-Encoding", "gzip")
    if headers:
        has_vary = False
        for key, value in headers.items():
            if key.lower() == "vary":
                has_vary = True
                if use_gzip and "accept-encoding" not in value.lower():
                    value = f"{value}, Accept-Encoding"
            handler.send_header(key, value)
        if use_gzip and not has_vary:
            handler.send_header("Vary", "Accept-Encoding")
    elif use_gzip:
        handler.send_header("Vary", "Accept-Encoding")
    handler.end_headers()
    if payload and handler.command != "HEAD":
        try:
            handler.wfile.write(payload)
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


def send_json(
    handler: BaseHTTPRequestHandler,
    status: int,
    payload: Any,
    *,
    headers: dict[str, str] | None = None,
) -> None:
    """Serialize `payload` as UTF-8 JSON and write the HTTP response."""
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    merged_headers = {"Cache-Control": "no-store"}
    if headers:
        merged_headers.update(headers)
    send_bytes(
        handler,
        status,
        encoded,
        "application/json; charset=utf-8",
        headers=merged_headers,
    )


def send_error_json(
    handler: BaseHTTPRequestHandler,
    status: int,
    message: str,
    *,
    extra: dict[str, Any] | None = None,
) -> None:
    """Send a structured JSON error payload `{"error": "<message>"}`."""
    payload: dict[str, Any] = {"error": message}
    if extra:
        payload.update(extra)
    send_json(handler, status, payload)


def _content_disposition_header(download_name: str) -> str:
    """Build an RFC 5987 Content-Disposition attachment header."""
    ascii_name = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in ('"', "\\", ";") else "_"
        for ch in download_name
    ).strip() or "download"
    utf8_name = urllib.parse.quote(download_name, safe="")
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}'


def serve_static_file(
    handler: BaseHTTPRequestHandler,
    base_dir: Path,
    rel_path: str | Path,
    *,
    download_name: str | None = None,
    cache_control: str = "no-cache",
    extra_headers: dict[str, str] | None = None,
) -> bool:
    """Serve a file safely confined to `base_dir`, returning False if missing/invalid."""
    base_resolved = base_dir.resolve()
    clean_rel = str(rel_path).lstrip("/\\")
    try:
        candidate = (base_resolved / clean_rel).resolve()
    except OSError:
        return False

    if candidate != base_resolved and not candidate.is_relative_to(base_resolved):
        return False
    if not candidate.is_file():
        return False

    try:
        st = candidate.stat()
        size = st.st_size
    except OSError:
        return False

    etag = f'W/"{st.st_mtime_ns:x}-{size:x}"'
    if not download_name and (handler.headers.get("If-None-Match") or "").strip() == etag:
        handler.send_response(304)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache_control)
        handler.end_headers()
        return True

    mime_type = guess_mime_type(candidate)
    range_hdr = (handler.headers.get("Range") or "").strip() if handler.headers else ""
    start_byte = 0
    end_byte = size - 1
    is_partial = False

    if range_hdr.lower().startswith("bytes=") and size > 0:
        spec = range_hdr[6:].split(",", 1)[0].strip()
        if "-" in spec:
            raw_start, raw_end = spec.split("-", 1)
            try:
                if raw_start == "" and raw_end != "":
                    suffix_len = int(raw_end)
                    if suffix_len <= 0:
                        raise ValueError("Invalid suffix range")
                    start_byte = max(0, size - suffix_len)
                    end_byte = size - 1
                    is_partial = True
                else:
                    start_byte = int(raw_start)
                    end_byte = int(raw_end) if raw_end != "" else size - 1
                    if start_byte < 0 or start_byte >= size or end_byte < start_byte:
                        handler.send_response(416)
                        handler.send_header("Content-Range", f"bytes */{size}")
                        handler.send_header("Content-Length", "0")
                        handler.end_headers()
                        return True
                    end_byte = min(end_byte, size - 1)
                    is_partial = True
            except ValueError:
                is_partial = False
                start_byte = 0
                end_byte = size - 1

    content_len = (end_byte - start_byte + 1) if size > 0 else 0
    handler.send_response(206 if is_partial else 200)
    handler.send_header("Content-Type", mime_type)
    handler.send_header("Accept-Ranges", "bytes")
    if is_partial:
        handler.send_header("Content-Range", f"bytes {start_byte}-{end_byte}/{size}")
    handler.send_header("Content-Length", str(content_len))
    handler.send_header("Cache-Control", cache_control)
    handler.send_header("ETag", etag)
    if download_name:
        handler.send_header(
            "Content-Disposition", _content_disposition_header(download_name)
        )
    if extra_headers:
        for hdr_key, hdr_val in extra_headers.items():
            handler.send_header(hdr_key, hdr_val)
    handler.end_headers()

    if handler.command == "HEAD" or content_len <= 0:
        return True

    try:
        with candidate.open("rb") as fh:
            if start_byte > 0:
                fh.seek(start_byte)
            remaining = content_len
            while remaining > 0:
                chunk = fh.read(min(STATIC_CHUNK_SIZE, remaining))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                remaining -= len(chunk)
        handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    return True


def begin_sse(handler: BaseHTTPRequestHandler) -> None:
    """Write HTTP 200 response headers for Server-Sent Events (SSE)."""
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()
    try:
        handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass


def send_sse_event(
    handler: BaseHTTPRequestHandler, event: str, data: Any
) -> bool:
    """Emit one SSE event frame (`event:` + JSON `data:`). Return False on disconnect."""
    payload = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    frame = f"event: {event}\ndata: {payload}\n\n".encode("utf-8")
    try:
        handler.wfile.write(frame)
        handler.wfile.flush()
        return True
    except (BrokenPipeError, ConnectionResetError, OSError):
        return False


def send_sse_comment(handler: BaseHTTPRequestHandler, comment: str = "keepalive") -> bool:
    """Emit an SSE keepalive comment line. Return False on disconnect."""
    frame = f": {comment}\n\n".encode("utf-8")
    try:
        handler.wfile.write(frame)
        handler.wfile.flush()
        return True
    except (BrokenPipeError, ConnectionResetError, OSError):
        return False
