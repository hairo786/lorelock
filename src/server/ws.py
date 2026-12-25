"""Lightweight stdlib RFC 6455 WebSocket server transport for LoreLock Studio."""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler
from typing import Any

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME_BYTES = 4 * 1024 * 1024  # 4 MiB safety cap per frame/message

OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA


class WebSocketClosed(EOFError):
    """Raised when the WebSocket peer closes or drops the connection."""


class WebSocketProtocolError(ValueError):
    """Raised on malformed or oversized RFC 6455 frames."""


def is_websocket_upgrade(headers: Any) -> bool:
    """Return True when HTTP request headers represent an RFC 6455 WebSocket upgrade."""
    if headers is None:
        return False
    upgrade = str(headers.get("Upgrade") or "").strip().lower()
    sec_key = str(headers.get("Sec-WebSocket-Key") or "").strip()
    return "websocket" in upgrade and bool(sec_key)


def compute_accept_key(sec_key: str) -> str:
    """Compute RFC 6455 `Sec-WebSocket-Accept` digest from `Sec-WebSocket-Key`."""
    digest = hashlib.sha1((sec_key.strip() + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    """Read exactly `count` bytes from `sock`, raising `WebSocketClosed` on EOF."""
    chunks: list[bytes] = []
    remaining = count
    while remaining > 0:
        try:
            chunk = sock.recv(remaining)
        except TimeoutError:
            raise
        except OSError as exc:
            raise WebSocketClosed(f"Socket read failed: {exc}") from exc
        if not chunk:
            raise WebSocketClosed("Peer closed socket during WebSocket read.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _unmask_payload(mask_key: bytes, payload: bytes) -> bytes:
    """Apply 4-byte RFC 6455 XOR mask cleanly."""
    if not payload:
        return b""
    m0, m1, m2, m3 = mask_key[0], mask_key[1], mask_key[2], mask_key[3]
    out = bytearray(payload)
    for idx in range(len(out)):
        mod = idx & 3
        if mod == 0:
            out[idx] ^= m0
        elif mod == 1:
            out[idx] ^= m1
        elif mod == 2:
            out[idx] ^= m2
        else:
            out[idx] ^= m3
    return bytes(out)


def _encode_server_frame(opcode: int, payload: bytes = b"") -> bytes:
    """Encode an unmasked server-to-client RFC 6455 frame."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length <= 0xFFFF:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + payload


class WebSocketConnection:
    """Thread-safe RFC 6455 WebSocket connection wrapping a handler's socket."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._write_lock = threading.Lock()
        self._closed = False

    @classmethod
    def handshake(cls, handler: BaseHTTPRequestHandler) -> WebSocketConnection:
        """Complete RFC 6455 HTTP/1.1 101 Switching Protocols upgrade on `handler`."""
        sec_key = str(handler.headers.get("Sec-WebSocket-Key") or "").strip()
        if not sec_key:
            raise WebSocketProtocolError("Missing Sec-WebSocket-Key header.")
        accept = compute_accept_key(sec_key)
        response = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n"
            "\r\n"
        ).encode("ascii")
        handler.connection.sendall(response)
        handler.close_connection = True
        return cls(handler.connection)

    @property
    def closed(self) -> bool:
        """Return True if the WebSocket has been closed."""
        return self._closed

    def _send_frame(self, opcode: int, payload: bytes = b"") -> bool:
        """Send one WebSocket frame safely under `self._write_lock`."""
        frame = _encode_server_frame(opcode, payload)
        with self._write_lock:
            if self._closed:
                return False
            try:
                self._sock.sendall(frame)
                return True
            except OSError:
                self._closed = True
                return False

    def send_text(self, text: str) -> bool:
        """Send a UTF-8 text frame; returns False if the connection is closed."""
        return self._send_frame(OP_TEXT, str(text).encode("utf-8"))

    def send_json(self, payload: Any) -> bool:
        """Serialize `payload` as UTF-8 JSON and send as a text frame."""
        return self.send_text(json.dumps(payload, ensure_ascii=False))

    def send_ping(self, payload: bytes = b"") -> bool:
        """Send an RFC 6455 ping frame for idle keepalive detection."""
        return self._send_frame(OP_PING, payload[:125])

    def send_pong(self, payload: bytes = b"") -> bool:
        """Reply to a client ping frame with an RFC 6455 pong frame."""
        return self._send_frame(OP_PONG, payload[:125])

    def close(self, code: int = 1000, reason: str = "") -> None:
        """Send a close frame once and mark the connection closed."""
        with self._write_lock:
            if self._closed:
                return
            payload = struct.pack("!H", int(code)) + reason.encode("utf-8")[:123]
            try:
                self._sock.sendall(_encode_server_frame(OP_CLOSE, payload))
            except OSError:
                pass
            self._closed = True

    def recv_message(self, timeout: float | None = None) -> str | None:
        """Read one complete UTF-8 text message, handling ping/pong, fragmentation, and close.

        Returns `None` on graceful close or EOF.
        """
        if self._closed:
            return None

        prev_timeout = self._sock.gettimeout()
        if timeout is not None:
            self._sock.settimeout(timeout)

        fragments: list[bytes] = []
        expecting_continuation = False
        total_len = 0

        try:
            while True:
                try:
                    head = _recv_exact(self._sock, 2)
                except WebSocketClosed:
                    self._closed = True
                    return None

                b1, b2 = head[0], head[1]
                fin = bool(b1 & 0x80)
                opcode = b1 & 0x0F
                masked = bool(b2 & 0x80)
                length = b2 & 0x7F

                if not masked:
                    self.close(1002, "Protocol error: client frames must be masked")
                    raise WebSocketProtocolError("Unmasked client-to-server WebSocket frame.")

                if length == 126:
                    length = struct.unpack("!H", _recv_exact(self._sock, 2))[0]
                elif length == 127:
                    length = struct.unpack("!Q", _recv_exact(self._sock, 8))[0]

                if length > MAX_FRAME_BYTES:
                    self.close(1009, "Message too big")
                    raise WebSocketProtocolError(f"WebSocket frame too large: {length} bytes.")

                mask_key = _recv_exact(self._sock, 4) if masked else b""
                raw_payload = _recv_exact(self._sock, length) if length > 0 else b""
                payload = _unmask_payload(mask_key, raw_payload) if masked else raw_payload

                if opcode == OP_CLOSE:
                    self.close(1000, "")
                    return None
                if opcode == OP_PING:
                    self.send_pong(payload)
                    continue
                if opcode == OP_PONG:
                    continue

                if opcode in (OP_TEXT, OP_BINARY):
                    if expecting_continuation:
                        raise WebSocketProtocolError("Unexpected new data frame mid-fragmentation.")
                    fragments = [payload]
                    total_len = len(payload)
                elif opcode == OP_CONTINUATION:
                    if not expecting_continuation:
                        raise WebSocketProtocolError("Unexpected continuation frame.")
                    total_len += len(payload)
                    if total_len > MAX_FRAME_BYTES:
                        self.close(1009, "Message too big")
                        raise WebSocketProtocolError("Fragmented WebSocket message exceeds limit.")
                    fragments.append(payload)
                else:
                    self.close(1002, "Unsupported opcode")
                    raise WebSocketProtocolError(f"Unsupported WebSocket opcode: {opcode:#x}")

                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")
                expecting_continuation = True
        except WebSocketClosed:
            self._closed = True
            return None
        finally:
            if timeout is not None:
                try:
                    self._sock.settimeout(prev_timeout)
                except OSError:
                    pass
