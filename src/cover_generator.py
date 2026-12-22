"""Editorial PNG cover generator for LoreLock Studio (Pillow Unicode TrueType + pure-Python fallback)."""

from __future__ import annotations

import hashlib
import io
import math
import os
import re
import struct
import threading
import zlib
from pathlib import Path
from typing import Any, Callable

_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
_KANA_RE = re.compile(r"[\u3040-\u30ff\uff66-\uff9f]")
_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
_CJK_CHAR_RE = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef]")

COVER_THEMES: dict[str, dict[str, Any]] = {
    "auto": {
        "label": "Auto (Genre-Matched)",
        "top_rgb": (18, 24, 48),
        "bottom_rgb": (9, 12, 26),
        "accent_rgb": (214, 173, 96),
        "secondary_rgb": (78, 108, 168),
        "text_rgb": (248, 244, 232),
        "muted_rgb": (188, 196, 214),
        "badge_bg_rgb": (32, 44, 82),
        "badge_fg_rgb": (235, 202, 132),
        "motif": "celestial",
    },
    "xianxia": {
        "label": "Xianxia & Cultivation",
        "top_rgb": (16, 46, 54),
        "bottom_rgb": (7, 19, 26),
        "accent_rgb": (222, 184, 104),
        "secondary_rgb": (74, 152, 146),
        "text_rgb": (247, 242, 228),
        "muted_rgb": (176, 206, 202),
        "badge_bg_rgb": (24, 68, 76),
        "badge_fg_rgb": (238, 206, 134),
        "motif": "celestial",
    },
    "urban": {
        "label": "Urban & Modern",
        "top_rgb": (26, 36, 58),
        "bottom_rgb": (12, 16, 28),
        "accent_rgb": (92, 194, 224),
        "secondary_rgb": (118, 140, 186),
        "text_rgb": (242, 246, 252),
        "muted_rgb": (178, 192, 214),
        "badge_bg_rgb": (38, 54, 88),
        "badge_fg_rgb": (140, 220, 245),
        "motif": "lattice",
    },
    "horror": {
        "label": "Horror & Infinite Flow",
        "top_rgb": (42, 12, 18),
        "bottom_rgb": (12, 6, 10),
        "accent_rgb": (198, 56, 66),
        "secondary_rgb": (110, 46, 54),
        "text_rgb": (244, 234, 234),
        "muted_rgb": (192, 162, 166),
        "badge_bg_rgb": (68, 18, 26),
        "badge_fg_rgb": (236, 120, 126),
        "motif": "lattice",
    },
    "romance": {
        "label": "Romance & Drama",
        "top_rgb": (64, 28, 48),
        "bottom_rgb": (26, 12, 24),
        "accent_rgb": (236, 174, 182),
        "secondary_rgb": (166, 98, 132),
        "text_rgb": (252, 244, 246),
        "muted_rgb": (214, 184, 196),
        "badge_bg_rgb": (88, 38, 66),
        "badge_fg_rgb": (248, 206, 214),
        "motif": "celestial",
    },
    "scifi": {
        "label": "Sci-Fi & LitRPG",
        "top_rgb": (14, 34, 62),
        "bottom_rgb": (6, 12, 24),
        "accent_rgb": (74, 222, 196),
        "secondary_rgb": (66, 134, 204),
        "text_rgb": (236, 248, 250),
        "muted_rgb": (164, 202, 214),
        "badge_bg_rgb": (20, 52, 92),
        "badge_fg_rgb": (126, 240, 218),
        "motif": "circuit",
    },
    "historical": {
        "label": "Historical & Court",
        "top_rgb": (58, 36, 24),
        "bottom_rgb": (22, 14, 10),
        "accent_rgb": (216, 168, 92),
        "secondary_rgb": (148, 98, 62),
        "text_rgb": (248, 240, 224),
        "muted_rgb": (206, 188, 162),
        "badge_bg_rgb": (82, 50, 32),
        "badge_fg_rgb": (236, 194, 126),
        "motif": "celestial",
    },
    "obsidian": {
        "label": "Obsidian Gold",
        "top_rgb": (24, 24, 28),
        "bottom_rgb": (10, 10, 13),
        "accent_rgb": (218, 178, 94),
        "secondary_rgb": (96, 96, 112),
        "text_rgb": (246, 244, 238),
        "muted_rgb": (182, 182, 190),
        "badge_bg_rgb": (40, 40, 48),
        "badge_fg_rgb": (232, 198, 122),
        "motif": "lattice",
    },
}

# Crisp 5x7 pixel bitmap font (each row is a 5-bit integer, MSB on the left).
_FONT_5X7: dict[str, tuple[int, int, int, int, int, int, int]] = {
    " ": (0, 0, 0, 0, 0, 0, 0),
    "!": (4, 4, 4, 4, 4, 0, 4),
    '"': (10, 10, 10, 0, 0, 0, 0),
    "#": (10, 10, 31, 10, 31, 10, 10),
    "$": (4, 15, 20, 14, 5, 30, 4),
    "%": (24, 25, 2, 4, 8, 19, 3),
    "&": (12, 18, 20, 8, 21, 18, 13),
    "'": (4, 4, 8, 0, 0, 0, 0),
    "(": (2, 4, 8, 8, 8, 4, 2),
    ")": (8, 4, 2, 2, 2, 4, 8),
    "*": (0, 4, 21, 14, 21, 4, 0),
    "+": (0, 4, 4, 31, 4, 4, 0),
    ",": (0, 0, 0, 0, 4, 4, 8),
    "-": (0, 0, 0, 31, 0, 0, 0),
    ".": (0, 0, 0, 0, 0, 12, 12),
    "/": (1, 2, 2, 4, 8, 8, 16),
    "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 6, 8, 16, 31),
    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (6, 8, 16, 30, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 2, 12),
    ":": (0, 12, 12, 0, 12, 12, 0),
    ";": (0, 12, 12, 0, 4, 4, 8),
    "<": (2, 4, 8, 16, 8, 4, 2),
    "=": (0, 0, 31, 0, 31, 0, 0),
    ">": (8, 4, 2, 1, 2, 4, 8),
    "?": (14, 17, 1, 2, 4, 0, 4),
    "@": (14, 17, 23, 21, 23, 16, 14),
    "A": (14, 17, 17, 31, 17, 17, 17),
    "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (14, 17, 16, 16, 16, 17, 14),
    "D": (28, 18, 17, 17, 17, 18, 28),
    "E": (31, 16, 16, 30, 16, 16, 31),
    "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15),
    "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (14, 4, 4, 4, 4, 4, 14),
    "J": (7, 2, 2, 2, 18, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17),
    "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17),
    "N": (17, 25, 21, 19, 17, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13),
    "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30),
    "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14),
    "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 27, 17),
    "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4),
    "Z": (31, 1, 2, 4, 8, 16, 31),
    "[": (14, 8, 8, 8, 8, 8, 14),
    "\\": (16, 8, 8, 4, 2, 2, 1),
    "]": (14, 2, 2, 2, 2, 2, 14),
    "^": (4, 10, 17, 0, 0, 0, 0),
    "_": (0, 0, 0, 0, 0, 0, 31),
    "`": (8, 4, 2, 0, 0, 0, 0),
    "a": (0, 0, 14, 1, 15, 17, 15),
    "b": (16, 16, 22, 25, 17, 17, 30),
    "c": (0, 0, 14, 16, 16, 17, 14),
    "d": (1, 1, 13, 19, 17, 17, 15),
    "e": (0, 0, 14, 17, 31, 16, 14),
    "f": (6, 9, 8, 28, 8, 8, 8),
    "g": (0, 15, 17, 17, 15, 1, 14),
    "h": (16, 16, 22, 25, 17, 17, 17),
    "i": (4, 0, 12, 4, 4, 4, 14),
    "j": (2, 0, 6, 2, 2, 18, 12),
    "k": (16, 16, 18, 20, 24, 20, 18),
    "l": (12, 4, 4, 4, 4, 4, 14),
    "m": (0, 0, 26, 21, 21, 17, 17),
    "n": (0, 0, 22, 25, 17, 17, 17),
    "o": (0, 0, 14, 17, 17, 17, 14),
    "p": (0, 0, 30, 17, 30, 16, 16),
    "q": (0, 0, 13, 19, 15, 1, 1),
    "r": (0, 0, 22, 25, 16, 16, 16),
    "s": (0, 0, 14, 16, 14, 1, 30),
    "t": (8, 8, 28, 8, 8, 9, 6),
    "u": (0, 0, 17, 17, 17, 19, 13),
    "v": (0, 0, 17, 17, 17, 10, 4),
    "w": (0, 0, 17, 17, 21, 21, 10),
    "x": (0, 0, 17, 10, 4, 10, 17),
    "y": (0, 0, 17, 17, 15, 1, 14),
    "z": (0, 0, 31, 2, 4, 8, 31),
    "{": (6, 8, 8, 16, 8, 8, 6),
    "|": (4, 4, 4, 4, 4, 4, 4),
    "}": (12, 2, 2, 1, 2, 2, 12),
    "~": (0, 0, 8, 21, 2, 0, 0),
}


def resolve_theme(theme: str, genre: str = "") -> str:
    """Resolve 'auto' or explicit theme name to a concrete COVER_THEMES key."""
    cleaned = (theme or "auto").strip().lower()
    if cleaned in COVER_THEMES and cleaned != "auto":
        return cleaned

    g = (genre or "").lower()
    if any(
        kw in g
        for kw in (
            "horror",
            "ghost",
            "suspense",
            "death game",
            "cthulhu",
            "apocalypse",
            "thriller",
            "mystery",
        )
    ):
        return "horror"
    if any(
        kw in g
        for kw in (
            "xianxia",
            "wuxia",
            "cultivat",
            "immortal",
            "martial",
            "mythology",
            "godhood",
            "fantasy",
            "feng shui",
        )
    ):
        return "xianxia"
    if any(kw in g for kw in ("sci-fi", "scifi", "cyber", "space", "litrpg", "game", "system")):
        return "scifi"
    if any(kw in g for kw in ("romance", "marriage", "love", "midsummer", "sweet")):
        return "romance"
    if any(kw in g for kw in ("histor", "dynasty", "palace", "court", "ancient", "republic")):
        return "historical"
    if any(kw in g for kw in ("urban", "modern", "comedy", "business", "campus")):
        return "urban"
    return "obsidian"


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    """Build a valid PNG chunk with length, type, payload, and CRC32."""
    return (
        struct.pack("!I", len(data))
        + tag
        + data
        + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


class _FastCanvas:
    """Scanline-backed RGB PNG canvas optimized for fast pure-Python rendering."""

    def __init__(
        self,
        width: int,
        height: int,
        top_rgb: tuple[int, int, int],
        bottom_rgb: tuple[int, int, int],
    ) -> None:
        self.width = width
        self.height = height
        self.stride = 1 + width * 3
        self.buf = bytearray(height * self.stride)

        r0, g0, b0 = top_rgb
        r1, g1, b1 = bottom_rgb
        denom = max(1, height - 1)
        for y in range(height):
            t = y / denom
            r = int(r0 + (r1 - r0) * t)
            g = int(g0 + (g1 - g0) * t)
            b = int(b0 + (b1 - b0) * t)
            row_start = y * self.stride
            self.buf[row_start] = 0  # PNG filter type 0 (None)
            self.buf[row_start + 1 : row_start + self.stride] = bytes((r, g, b)) * width

    def blend_pixel(self, x: int, y: int, rgb: tuple[int, int, int], alpha: float) -> None:
        """Alpha-blend a single pixel safely within bounds."""
        if not (0 <= x < self.width and 0 <= y < self.height):
            return
        idx = y * self.stride + 1 + x * 3
        inv = 1.0 - alpha
        buf = self.buf
        buf[idx] = int(buf[idx] * inv + rgb[0] * alpha)
        buf[idx + 1] = int(buf[idx + 1] * inv + rgb[1] * alpha)
        buf[idx + 2] = int(buf[idx + 2] * inv + rgb[2] * alpha)

    def fill_rect(
        self, x0: int, y0: int, x1: int, y1: int, rgb: tuple[int, int, int], alpha: float = 1.0
    ) -> None:
        """Fill an axis-aligned rectangle using fast row slice assignment when opaque."""
        cx0 = max(0, x0)
        cy0 = max(0, y0)
        cx1 = min(self.width, x1)
        cy1 = min(self.height, y1)
        if cx0 >= cx1 or cy0 >= cy1:
            return

        if alpha >= 0.999:
            span = cx1 - cx0
            row_bytes = bytes(rgb) * span
            for y in range(cy0, cy1):
                start = y * self.stride + 1 + cx0 * 3
                self.buf[start : start + span * 3] = row_bytes
            return

        inv = 1.0 - alpha
        r_a = rgb[0] * alpha
        g_a = rgb[1] * alpha
        b_a = rgb[2] * alpha
        buf = self.buf
        for y in range(cy0, cy1):
            base = y * self.stride + 1 + cx0 * 3
            for off in range(0, (cx1 - cx0) * 3, 3):
                idx = base + off
                buf[idx] = int(buf[idx] * inv + r_a)
                buf[idx + 1] = int(buf[idx + 1] * inv + g_a)
                buf[idx + 2] = int(buf[idx + 2] * inv + b_a)

    def draw_rect_outline(
        self,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        rgb: tuple[int, int, int],
        thickness: int = 1,
        alpha: float = 1.0,
    ) -> None:
        """Draw a rectangular frame outline."""
        t = max(1, thickness)
        self.fill_rect(x0, y0, x1, y0 + t, rgb, alpha)
        self.fill_rect(x0, y1 - t, x1, y1, rgb, alpha)
        self.fill_rect(x0, y0 + t, x0 + t, y1 - t, rgb, alpha)
        self.fill_rect(x1 - t, y0 + t, x1, y1 - t, rgb, alpha)

    def draw_line(
        self,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        rgb: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        """Draw a crisp integer Bresenham line."""
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        x, y = x0, y0
        while True:
            self.blend_pixel(x, y, rgb, alpha)
            if x == x1 and y == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x += sx
            if e2 <= dx:
                err += dx
                y += sy

    def draw_circle(
        self,
        cx: int,
        cy: int,
        radius: int,
        rgb: tuple[int, int, int],
        alpha: float = 1.0,
        thickness: int = 1,
    ) -> None:
        """Draw concentric thin circle rings efficiently using 8-way symmetry."""
        for dr in range(max(1, thickness)):
            r = radius - dr
            if r <= 0:
                continue
            x = r
            y = 0
            err = 1 - r
            pts: set[tuple[int, int]] = set()
            while x >= y:
                for px, py in (
                    (cx + x, cy + y),
                    (cx + y, cy + x),
                    (cx - y, cy + x),
                    (cx - x, cy + y),
                    (cx - x, cy - y),
                    (cx - y, cy - x),
                    (cx + y, cy - x),
                    (cx + x, cy - y),
                ):
                    pts.add((px, py))
                y += 1
                if err < 0:
                    err += 2 * y + 1
                else:
                    x -= 1
                    err += 2 * (y - x + 1)
            for px, py in pts:
                self.blend_pixel(px, py, rgb, alpha)

    def draw_diamond(
        self,
        cx: int,
        cy: int,
        rx: int,
        ry: int,
        rgb: tuple[int, int, int],
        alpha: float = 1.0,
        filled: bool = False,
    ) -> None:
        """Draw a diamond outline or filled diamond."""
        if filled:
            for dy in range(-ry, ry + 1):
                span = int(rx * (1.0 - abs(dy) / max(1, ry)))
                self.fill_rect(cx - span, cy + dy, cx + span + 1, cy + dy + 1, rgb, alpha)
            return
        self.draw_line(cx, cy - ry, cx + rx, cy, rgb, alpha)
        self.draw_line(cx + rx, cy, cx, cy + ry, rgb, alpha)
        self.draw_line(cx, cy + ry, cx - rx, cy, rgb, alpha)
        self.draw_line(cx - rx, cy, cx, cy - ry, rgb, alpha)

    def draw_text(
        self,
        text: str,
        x: int,
        y: int,
        scale: int,
        rgb: tuple[int, int, int],
        *,
        shadow_rgb: tuple[int, int, int] | None = None,
        letter_spacing: int = 1,
    ) -> None:
        """Render ASCII text with the 5x7 bitmap font at integer pixel scale."""
        s = max(1, scale)
        step = (5 + letter_spacing) * s
        cursor_x = x
        for ch in text:
            glyph = _FONT_5X7.get(ch) or _FONT_5X7.get(ch.upper())
            if glyph is None:
                glyph = _FONT_5X7[" "]
            if shadow_rgb is not None:
                sh_off = max(1, s // 3)
                for row_idx, bits in enumerate(glyph):
                    if bits == 0:
                        continue
                    py = y + row_idx * s + sh_off
                    for col_idx in range(5):
                        if bits & (16 >> col_idx):
                            px = cursor_x + col_idx * s + sh_off
                            self.fill_rect(px, py, px + s, py + s, shadow_rgb, 0.55)
            for row_idx, bits in enumerate(glyph):
                if bits == 0:
                    continue
                py = y + row_idx * s
                for col_idx in range(5):
                    if bits & (16 >> col_idx):
                        px = cursor_x + col_idx * s
                        self.fill_rect(px, py, px + s, py + s, rgb, 1.0)
            cursor_x += step

    def to_rgb_bytes(self) -> bytes:
        """Return tightly packed RGB bytes (height * width * 3) without PNG filter bytes."""
        row_rgb_len = self.width * 3
        out = bytearray(self.height * row_rgb_len)
        for y in range(self.height):
            src_start = y * self.stride + 1
            dst_start = y * row_rgb_len
            out[dst_start : dst_start + row_rgb_len] = self.buf[
                src_start : src_start + row_rgb_len
            ]
        return bytes(out)

    def from_rgb_bytes(self, rgb_bytes: bytes | bytearray) -> None:
        """Load tightly packed RGB bytes (height * width * 3) back into scanline buffer."""
        row_rgb_len = self.width * 3
        expected = self.height * row_rgb_len
        if len(rgb_bytes) != expected:
            raise ValueError(f"Expected {expected} RGB bytes, got {len(rgb_bytes)}")
        for y in range(self.height):
            src_start = y * row_rgb_len
            dst_start = y * self.stride
            self.buf[dst_start] = 0
            self.buf[dst_start + 1 : dst_start + self.stride] = rgb_bytes[
                src_start : src_start + row_rgb_len
            ]

    def to_png_bytes(self) -> bytes:
        """Compress scanlines and emit complete PNG bytes."""
        ihdr = struct.pack("!IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        compressed = zlib.compress(bytes(self.buf), level=6)
        return (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", compressed)
            + _png_chunk(b"IEND", b"")
        )


def _sanitize_unicode(text: str, fallback: str = "") -> str:
    """Clean control characters and collapse whitespace while preserving full Unicode text."""
    cleaned = " ".join(_CTRL_CHARS_RE.sub(" ", text or "").split())
    return cleaned or fallback


def _import_pillow() -> tuple[Any, Any, Any] | None:
    """Import PIL.Image, PIL.ImageDraw, and PIL.ImageFont if Pillow is installed."""
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore[import-not-found]

        return Image, ImageDraw, ImageFont
    except ImportError:
        return None


def _default_system_font_dirs() -> list[Path]:
    """Return standard Windows, macOS, and Linux font search directories."""
    dirs: list[Path] = []
    windir = os.environ.get("WINDIR", "").strip()
    if windir:
        dirs.append(Path(windir) / "Fonts")
    dirs.append(Path(r"C:\Windows\Fonts"))
    dirs.extend(
        [
            Path("/System/Library/Fonts"),
            Path("/System/Library/Fonts/Supplemental"),
            Path("/Library/Fonts"),
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".local" / "share" / "fonts",
            Path.home() / "Library" / "Fonts",
        ]
    )
    seen: set[str] = set()
    unique: list[Path] = []
    for d in dirs:
        key = str(d).lower()
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def _font_candidates_for_text(text: str, *, bold: bool = False) -> list[str]:
    """Order TrueType/OpenType font filenames/subpaths best matching Unicode scripts in `text`."""
    has_hangul = bool(_HANGUL_RE.search(text))
    has_kana = bool(_KANA_RE.search(text))
    has_han = bool(_HAN_RE.search(text))
    has_arabic = bool(_ARABIC_RE.search(text))

    ko_fonts = (
        ["malgunbd.ttf", "malgun.ttf", "AppleSDGothicNeo.ttc", "NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc", "opentype/noto/NotoSansCJK-Regular.ttc", "truetype/noto/NotoSansCJK-Regular.ttc"]
        if bold
        else ["malgun.ttf", "malgunbd.ttf", "AppleSDGothicNeo.ttc", "NotoSansCJK-Regular.ttc", "opentype/noto/NotoSansCJK-Regular.ttc", "truetype/noto/NotoSansCJK-Regular.ttc"]
    )
    ja_fonts = (
        ["meiryob.ttc", "meiryo.ttc", "YuGothB.ttc", "YuGothM.ttc", "msgothic.ttc", "Hiragino Sans GB.ttc", "NotoSansCJK-Bold.ttc", "opentype/noto/NotoSansCJK-Regular.ttc"]
        if bold
        else ["meiryo.ttc", "meiryob.ttc", "YuGothM.ttc", "YuGothR.ttc", "msgothic.ttc", "Hiragino Sans GB.ttc", "NotoSansCJK-Regular.ttc", "opentype/noto/NotoSansCJK-Regular.ttc"]
    )
    zh_fonts = (
        ["msyhbd.ttc", "msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc", "PingFang.ttc", "Songti.ttc", "Arial Unicode.ttf", "opentype/noto/NotoSansCJK-Bold.ttc", "opentype/noto/NotoSansCJK-Regular.ttc", "truetype/wqy/wqy-zenhei.ttc"]
        if bold
        else ["msyh.ttc", "msyh.ttf", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "PingFang.ttc", "Songti.ttc", "Arial Unicode.ttf", "opentype/noto/NotoSansCJK-Regular.ttc", "truetype/wqy/wqy-zenhei.ttc"]
    )
    ar_fonts = (
        ["segoeuib.ttf", "segoeui.ttf", "arialbd.ttf", "arial.ttf", "tahomabd.ttf", "tahoma.ttf", "GeezaPro.ttc", "Arial Unicode.ttf", "truetype/noto/NotoSansArabic-Bold.ttf", "truetype/noto/NotoSansArabic-Regular.ttf", "truetype/dejavu/DejaVuSans-Bold.ttf", "truetype/dejavu/DejaVuSans.ttf", "truetype/freefont/FreeSansBold.ttf", "truetype/freefont/FreeSans.ttf"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "tahoma.ttf", "GeezaPro.ttc", "Arial Unicode.ttf", "truetype/noto/NotoSansArabic-Regular.ttf", "truetype/dejavu/DejaVuSans.ttf", "truetype/freefont/FreeSans.ttf"]
    )
    general_fonts = (
        [
            "georgiab.ttf",
            "georgia.ttf",
            "segoeuib.ttf",
            "segoeui.ttf",
            "arialbd.ttf",
            "arial.ttf",
            "msyhbd.ttc",
            "msyh.ttc",
            "malgunbd.ttf",
            "malgun.ttf",
            "meiryo.ttc",
            "Georgia Bold.ttf",
            "Georgia.ttf",
            "Arial Bold.ttf",
            "Arial.ttf",
            "Arial Unicode.ttf",
            "Helvetica.ttc",
            "truetype/noto/NotoSerif-Bold.ttf",
            "truetype/noto/NotoSerif-Regular.ttf",
            "truetype/noto/NotoSans-Bold.ttf",
            "truetype/noto/NotoSans-Regular.ttf",
            "truetype/dejavu/DejaVuSerif-Bold.ttf",
            "truetype/dejavu/DejaVuSerif.ttf",
            "truetype/dejavu/DejaVuSans-Bold.ttf",
            "truetype/dejavu/DejaVuSans.ttf",
            "truetype/liberation/LiberationSerif-Bold.ttf",
            "truetype/liberation/LiberationSerif-Regular.ttf",
            "truetype/freefont/FreeSerifBold.ttf",
            "truetype/freefont/FreeSerif.ttf",
        ]
        if bold
        else [
            "georgia.ttf",
            "segoeui.ttf",
            "arial.ttf",
            "msyh.ttc",
            "malgun.ttf",
            "meiryo.ttc",
            "Georgia.ttf",
            "Arial.ttf",
            "Arial Unicode.ttf",
            "Helvetica.ttc",
            "truetype/noto/NotoSerif-Regular.ttf",
            "truetype/noto/NotoSans-Regular.ttf",
            "truetype/dejavu/DejaVuSerif.ttf",
            "truetype/dejavu/DejaVuSans.ttf",
            "truetype/liberation/LiberationSerif-Regular.ttf",
            "truetype/freefont/FreeSerif.ttf",
        ]
    )

    ordered: list[str] = []
    if has_hangul:
        ordered.extend(ko_fonts)
    if has_kana:
        ordered.extend(ja_fonts)
    if has_han:
        ordered.extend(zh_fonts)
    if has_arabic:
        ordered.extend(ar_fonts)
    ordered.extend(general_fonts)
    ordered.extend(zh_fonts)
    ordered.extend(ko_fonts)
    ordered.extend(ja_fonts)
    ordered.extend(ar_fonts)

    deduped: list[str] = []
    seen: set[str] = set()
    for name in ordered:
        low = name.lower()
        if low not in seen:
            seen.add(low)
            deduped.append(name)
    return deduped


def _find_unicode_font(
    text: str = "",
    *,
    bold: bool = False,
    font_dirs: list[Path] | None = None,
) -> Path | None:
    """Locate a Unicode-capable system TrueType/OpenType font for `text`."""
    search_dirs = font_dirs if font_dirs is not None else _default_system_font_dirs()
    existing_dirs = [d for d in search_dirs if d.is_dir()]
    if not existing_dirs:
        return None

    candidates = _font_candidates_for_text(text, bold=bold)
    for rel_name in candidates:
        for base_dir in existing_dirs:
            cand = base_dir / rel_name
            if cand.is_file():
                return cand
            # Also allow flat lookup by basename inside font_dirs
            if "/" in rel_name:
                flat = base_dir / Path(rel_name).name
                if flat.is_file():
                    return flat
    return None


def _measure_pillow_text(draw: Any, text: str, font: Any) -> tuple[int, int]:
    """Measure rendered `(width, height)` in pixels for a Pillow font safely."""
    if not text:
        return 0, 0
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        return max(0, int(bbox[2] - bbox[0])), max(1, int(bbox[3] - bbox[1]))
    except Exception:
        pass
    try:
        bbox = font.getbbox(text)
        return max(0, int(bbox[2] - bbox[0])), max(1, int(bbox[3] - bbox[1]))
    except Exception:
        size = int(getattr(font, "size", 16) or 16)
        return max(1, int(len(text) * size * 0.6)), max(1, size)


def _wrap_unicode_text(
    text: str,
    measure_width: Callable[[str], float],
    max_width: float,
    max_lines: int = 5,
) -> list[str]:
    """Wrap Unicode text cleanly by pixel width (word-aware + CJK char-level fallback)."""
    cleaned = _sanitize_unicode(text)
    if not cleaned:
        return []

    def _split_long_token(token: str, remaining_slots: int) -> list[str]:
        parts: list[str] = []
        buf = ""
        is_cjk = bool(_CJK_CHAR_RE.search(token))
        for ch in token:
            cand = buf + ch
            if buf and measure_width(cand) > max_width:
                if not is_cjk and len(buf) > 2:
                    parts.append(buf[:-1] + "-")
                    buf = buf[-1] + ch
                else:
                    parts.append(buf)
                    buf = ch
                if len(parts) >= remaining_slots:
                    return parts
            else:
                buf = cand
        if buf and len(parts) < remaining_slots:
            parts.append(buf)
        return parts

    words = cleaned.split(" ")
    lines: list[str] = []
    current = ""
    truncated = False

    for idx, word in enumerate(words):
        if measure_width(word) > max_width:
            if current:
                lines.append(current)
                current = ""
                if len(lines) >= max_lines:
                    truncated = True
                    break
            pieces = _split_long_token(word, max_lines - len(lines))
            if not pieces:
                truncated = True
                break
            lines.extend(pieces[:-1])
            current = pieces[-1]
            if len(lines) >= max_lines:
                truncated = True
                break
            continue

        candidate = f"{current} {word}".strip() if current else word
        if measure_width(candidate) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
            if len(lines) >= max_lines:
                truncated = idx < len(words)
                current = ""
                break

    if current and len(lines) < max_lines:
        lines.append(current)
    elif current:
        truncated = True

    if truncated and lines:
        last = lines[-1].rstrip()
        while len(last) > 1 and measure_width(last + "...") > max_width:
            last = last[:-1].rstrip()
        lines[-1] = (last + "...") if last else "..."

    return lines[:max_lines]


def _render_cover_pillow(
    *,
    palette: dict[str, Any],
    title: str,
    author: str,
    genre: str,
    zh_title: str,
    width: int,
    height: int,
) -> bytes | None:
    """Render editorial Unicode book cover via Pillow + TrueType fonts; return None to fall back."""
    pil_mods = _import_pillow()
    if pil_mods is None:
        return None
    Image, ImageDraw, ImageFont = pil_mods

    safe_title = _sanitize_unicode(title, "Untitled Novel")
    safe_author = _sanitize_unicode(author, "Unknown")
    safe_genre = _sanitize_unicode(genre, "TRANSLATED EDITION").upper()

    title_font_path = _find_unicode_font(safe_title, bold=True)
    author_font_path = _find_unicode_font(safe_author, bold=False) or title_font_path
    genre_font_path = _find_unicode_font(safe_genre, bold=True) or title_font_path
    footer_font_path = _find_unicode_font("LORELOCK EDITION", bold=False) or title_font_path
    if title_font_path is None:
        return None

    def _load_font(font_path: Path | None, px_size: int) -> Any:
        target_path = font_path or title_font_path
        return ImageFont.truetype(str(target_path), max(8, int(px_size)))

    try:
        # Verify font loading works before drawing
        _load_font(title_font_path, max(12, width // 14))
    except Exception:
        return None

    accent = palette["accent_rgb"]
    secondary = palette["secondary_rgb"]
    text_rgb = palette["text_rgb"]
    muted_rgb = palette["muted_rgb"]

    canvas = _FastCanvas(width, height, palette["top_rgb"], palette["bottom_rgb"])
    _draw_background_motif(canvas, palette, width, height)

    outer_m = max(10, int(min(width, height) * 0.04))
    inner_m = outer_m + max(6, int(min(width, height) * 0.018))
    canvas.draw_rect_outline(
        outer_m,
        outer_m,
        width - outer_m,
        height - outer_m,
        accent,
        thickness=max(1, width // 450),
        alpha=0.88,
    )
    canvas.draw_rect_outline(
        inner_m,
        inner_m,
        width - inner_m,
        height - inner_m,
        secondary,
        thickness=1,
        alpha=0.72,
    )
    c_size = max(4, min(width, height) // 90)
    for cx, cy in (
        (inner_m, inner_m),
        (width - inner_m, inner_m),
        (inner_m, height - inner_m),
        (width - inner_m, height - inner_m),
    ):
        canvas.draw_diamond(cx, cy, c_size, c_size, accent, alpha=0.92, filled=True)

    # Measure genre pill using Pillow font before drawing box on canvas
    probe_img = Image.frombytes("RGB", (width, height), canvas.to_rgb_bytes())
    probe_draw = ImageDraw.Draw(probe_img)

    if len(safe_genre) > 34:
        safe_genre = safe_genre[:31].rstrip() + "..."
    max_pill_w = max(40, width - inner_m * 2 - 28)
    pill_px = max(10, int(round(width / 34)))
    pill_font = _load_font(genre_font_path, pill_px)
    pill_text_w, pill_text_h = _measure_pillow_text(probe_draw, safe_genre, pill_font)
    while pill_text_w > max_pill_w and pill_px > 9:
        pill_px -= 2
        pill_font = _load_font(genre_font_path, pill_px)
        pill_text_w, pill_text_h = _measure_pillow_text(probe_draw, safe_genre, pill_font)

    pill_pad_x = max(12, int(width * 0.032))
    pill_pad_y = max(7, int(height * 0.012))
    pill_w = min(width - inner_m * 2 - 12, pill_text_w + pill_pad_x * 2)
    pill_h = pill_text_h + pill_pad_y * 2
    pill_x0 = (width - pill_w) // 2
    pill_y0 = inner_m + max(18, int(height * 0.045))
    canvas.fill_rect(
        pill_x0, pill_y0, pill_x0 + pill_w, pill_y0 + pill_h, palette["badge_bg_rgb"], 0.90
    )
    canvas.draw_rect_outline(
        pill_x0, pill_y0, pill_x0 + pill_w, pill_y0 + pill_h, accent, thickness=1, alpha=0.75
    )

    # Compute title layout
    usable_w = int(width * 0.80)
    if len(safe_title) <= 14:
        title_px = max(18, int(round(width / 10.5)))
    elif len(safe_title) <= 28:
        title_px = max(16, int(round(width / 12.8)))
    else:
        title_px = max(14, int(round(width / 15.5)))

    title_font = _load_font(title_font_path, title_px)
    lines = _wrap_unicode_text(
        safe_title,
        lambda s: _measure_pillow_text(probe_draw, s, title_font)[0],
        usable_w,
        max_lines=5,
    )
    while len(lines) > 4 and title_px > 16:
        title_px = max(14, int(title_px * 0.88))
        title_font = _load_font(title_font_path, title_px)
        lines = _wrap_unicode_text(
            safe_title,
            lambda s: _measure_pillow_text(probe_draw, s, title_font)[0],
            usable_w,
            max_lines=5,
        )

    line_metrics = [_measure_pillow_text(probe_draw, ln, title_font) for ln in lines]
    line_h = max([m[1] for m in line_metrics] or [title_px])
    line_gap = max(8, int(line_h * 0.36))
    block_h = len(lines) * line_h + max(0, len(lines) - 1) * line_gap
    title_start_y = max(
        pill_y0 + pill_h + max(24, int(height * 0.08)),
        int(height * 0.42) - block_h // 2,
    )

    # Ornamental divider below title
    div_y = title_start_y + block_h + max(20, int(height * 0.045))
    div_half_w = int(width * 0.24)
    canvas.fill_rect(width // 2 - div_half_w, div_y, width // 2 - 12, div_y + 2, accent, 0.85)
    canvas.fill_rect(width // 2 + 12, div_y, width // 2 + div_half_w, div_y + 2, accent, 0.85)
    canvas.draw_diamond(width // 2, div_y + 1, 6, 6, accent, alpha=0.95, filled=True)

    # Author byline
    byline = f"by {safe_author}"
    author_px = max(12, int(round(width / 23.0)))
    author_font = _load_font(author_font_path, author_px)
    author_w, author_h = _measure_pillow_text(probe_draw, byline, author_font)
    while author_w > usable_w and author_px > 11:
        author_px -= 2
        author_font = _load_font(author_font_path, author_px)
        author_w, author_h = _measure_pillow_text(probe_draw, byline, author_font)
    author_y = div_y + max(16, int(height * 0.032))

    # Optional editorial seal stamp
    if zh_title and zh_title.strip():
        seal_size = max(24, int(min(width, height) * 0.068))
        seal_y = min(
            height - inner_m - max(44, int(height * 0.12)),
            author_y + author_h + max(28, int(height * 0.055)),
        )
        _draw_seal_stamp(canvas, zh_title.strip(), width // 2, seal_y, seal_size, accent)

    # Footer lines on canvas
    footer = "LORELOCK EDITION"
    footer_px = max(10, int(round(width / 38.0)))
    footer_font = _load_font(footer_font_path, footer_px)
    footer_w, footer_h = _measure_pillow_text(probe_draw, footer, footer_font)
    footer_y = height - inner_m - max(18, int(height * 0.045)) - footer_h
    rule_pad = max(10, int(width * 0.03))
    rule_w = max(16, int(width * 0.08))
    fx = (width - footer_w) // 2
    mid_fy = footer_y + footer_h // 2
    canvas.fill_rect(fx - rule_pad - rule_w, mid_fy, fx - rule_pad, mid_fy + 1, accent, 0.55)
    canvas.fill_rect(
        fx + footer_w + rule_pad, mid_fy, fx + footer_w + rule_pad + rule_w, mid_fy + 1, accent, 0.55
    )

    # Render crisp antialiased Unicode text onto Pillow image backed by canvas RGB
    img = Image.frombytes("RGB", (width, height), canvas.to_rgb_bytes())
    draw = ImageDraw.Draw(img)

    # Genre text
    draw.text(
        ((width - pill_text_w) // 2, pill_y0 + (pill_h - pill_text_h) // 2),
        safe_genre,
        font=pill_font,
        fill=palette["badge_fg_rgb"],
    )

    # Title lines with drop shadow
    sh_off = max(2, title_px // 18)
    for idx, (line, (lw, _lh)) in enumerate(zip(lines, line_metrics)):
        lx = (width - lw) // 2
        ly = title_start_y + idx * (line_h + line_gap)
        draw.text((lx + sh_off, ly + sh_off), line, font=title_font, fill=(0, 0, 0))
        draw.text((lx, ly), line, font=title_font, fill=text_rgb)

    # Author text with subtle shadow
    ax = (width - author_w) // 2
    a_off = max(1, author_px // 20)
    draw.text((ax + a_off, author_y + a_off), byline, font=author_font, fill=(0, 0, 0))
    draw.text((ax, author_y), byline, font=author_font, fill=muted_rgb)

    # Footer text
    draw.text((fx, footer_y), footer, font=footer_font, fill=accent)

    try:
        rgb_out = img.tobytes()
        if isinstance(rgb_out, (bytes, bytearray)) and len(rgb_out) == width * height * 3:
            canvas.from_rgb_bytes(rgb_out)
            return canvas.to_png_bytes()
    except Exception:
        pass

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _sanitize_ascii(text: str, fallback: str = "") -> str:
    """Keep printable ASCII characters suitable for the 5x7 font."""
    cleaned = " ".join(
        "".join(ch if 32 <= ord(ch) <= 126 else " " for ch in (text or "")).split()
    )
    return cleaned or fallback


def _measure_text_width(text: str, scale: int, letter_spacing: int = 1) -> int:
    """Compute exact pixel width of rendered text."""
    if not text:
        return 0
    s = max(1, scale)
    return len(text) * (5 * s) + max(0, len(text) - 1) * (letter_spacing * s)


def _wrap_text(text: str, max_chars: int, max_lines: int = 5) -> list[str]:
    """Word-wrap text cleanly to fit within max_chars per line."""
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = ""
    for word in words:
        if len(word) > max_chars:
            if current:
                lines.append(current)
                current = ""
            while len(word) > max_chars and len(lines) < max_lines:
                lines.append(word[: max_chars - 1] + "-")
                word = word[max_chars - 1 :]
            current = word
            continue
        candidate = f"{current} {word}".strip() if current else word
        if len(candidate) <= max_chars:
            current = candidate
        else:
            lines.append(current)
            current = word
            if len(lines) >= max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(current)
    if len(lines) == max_lines and len(" ".join(words)) > sum(len(ln) for ln in lines) + max_lines:
        if len(lines[-1]) > 3:
            lines[-1] = lines[-1][: max(1, max_chars - 3)].rstrip() + "..."
    return lines


def _draw_background_motif(
    canvas: _FastCanvas,
    palette: dict[str, Any],
    width: int,
    height: int,
) -> None:
    """Render subtle editorial geometric/celestial motif in the cover background."""
    accent = palette["accent_rgb"]
    secondary = palette["secondary_rgb"]
    motif = palette.get("motif", "celestial")

    cx = width // 2
    cy = int(height * 0.43)
    base_r = max(24, int(min(width, height) * 0.30))

    if motif == "celestial":
        canvas.draw_circle(cx, cy, base_r, secondary, alpha=0.28, thickness=2)
        canvas.draw_circle(cx, cy, int(base_r * 0.78), accent, alpha=0.22, thickness=1)
        canvas.draw_circle(cx, cy, int(base_r * 0.56), secondary, alpha=0.20, thickness=1)
        canvas.draw_diamond(cx, cy, int(base_r * 1.12), int(base_r * 1.12), accent, alpha=0.14)
        for deg in range(0, 360, 30):
            rad = math.radians(deg)
            x0 = cx + int(math.cos(rad) * base_r * 0.82)
            y0 = cy + int(math.sin(rad) * base_r * 0.82)
            x1 = cx + int(math.cos(rad) * base_r * 1.04)
            y1 = cy + int(math.sin(rad) * base_r * 1.04)
            canvas.draw_line(x0, y0, x1, y1, accent, alpha=0.22)
    elif motif == "circuit":
        step = max(28, width // 14)
        for gx in range(step, width - step, step * 2):
            canvas.fill_rect(gx, int(height * 0.14), gx + 1, int(height * 0.86), secondary, 0.10)
        for gy in range(int(height * 0.18), int(height * 0.84), step * 2):
            canvas.fill_rect(int(width * 0.12), gy, int(width * 0.88), gy + 1, secondary, 0.10)
        canvas.draw_diamond(cx, cy, base_r, base_r, accent, alpha=0.20)
        canvas.draw_diamond(cx, cy, int(base_r * 0.72), int(base_r * 0.72), secondary, alpha=0.24)
        canvas.draw_circle(cx, cy, int(base_r * 0.48), accent, alpha=0.22, thickness=2)
    else:
        step = max(36, min(width, height) // 10)
        for offset in range(-height, width + height, step):
            canvas.draw_line(offset, 0, offset + height // 2, height, secondary, alpha=0.09)
            canvas.draw_line(offset + height // 2, 0, offset, height, secondary, alpha=0.09)
        canvas.draw_diamond(cx, cy, base_r, int(base_r * 1.15), accent, alpha=0.22)
        canvas.draw_circle(cx, cy, int(base_r * 0.65), secondary, alpha=0.24, thickness=1)


def _draw_seal_stamp(
    canvas: _FastCanvas,
    zh_title: str,
    cx: int,
    cy: int,
    size: int,
    accent: tuple[int, int, int],
) -> None:
    """Draw a deterministic vermilion/gold editorial chop seal representing the Chinese title."""
    if not zh_title or size < 16:
        return
    half = size // 2
    seal_red = (158, 38, 36)
    seal_bg = (92, 22, 24)
    canvas.fill_rect(cx - half, cy - half, cx + half, cy + half, seal_bg, 0.82)
    canvas.draw_rect_outline(cx - half, cy - half, cx + half, cy + half, seal_red, thickness=2, alpha=0.95)
    canvas.draw_rect_outline(
        cx - half + 4, cy - half + 4, cx + half - 4, cy + half - 4, accent, thickness=1, alpha=0.55
    )

    digest = hashlib.sha256(zh_title.encode("utf-8")).digest()
    grid_n = 4
    inner = max(8, size - 14)
    cell = max(2, inner // grid_n)
    ox = cx - (grid_n * cell) // 2
    oy = cy - (grid_n * cell) // 2
    for row in range(grid_n):
        for col in range(grid_n):
            bit_idx = row * grid_n + col
            if digest[bit_idx % len(digest)] & (1 << (bit_idx % 8)):
                x0 = ox + col * cell + 1
                y0 = oy + row * cell + 1
                canvas.fill_rect(x0, y0, x0 + cell - 1, y0 + cell - 1, (242, 214, 158), 0.88)


def generate_cover_png(
    output_path: Path,
    title: str,
    author: str = "Unknown",
    genre: str = "",
    zh_title: str = "",
    theme: str = "auto",
    width: int = 900,
    height: int = 1350,
) -> Path:
    """Generate an editorial RGB PNG book cover (Unicode Pillow if installed, pure-Python fallback)."""
    if width < 64 or height < 64:
        raise ValueError("Cover dimensions must be at least 64x64 pixels.")

    resolved_theme = resolve_theme(theme, genre)
    palette = COVER_THEMES[resolved_theme]

    pillow_png = _render_cover_pillow(
        palette=palette,
        title=title,
        author=author,
        genre=genre,
        zh_title=zh_title,
        width=width,
        height=height,
    )
    if pillow_png is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = output_path.with_name(
            f"{output_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
        )
        try:
            tmp_path.write_bytes(pillow_png)
            os.replace(tmp_path, output_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return output_path

    canvas = _FastCanvas(width, height, palette["top_rgb"], palette["bottom_rgb"])
    accent = palette["accent_rgb"]
    secondary = palette["secondary_rgb"]
    text_rgb = palette["text_rgb"]
    muted_rgb = palette["muted_rgb"]

    _draw_background_motif(canvas, palette, width, height)

    # Double ornamental frame border
    outer_m = max(10, int(min(width, height) * 0.04))
    inner_m = outer_m + max(6, int(min(width, height) * 0.018))
    canvas.draw_rect_outline(
        outer_m,
        outer_m,
        width - outer_m,
        height - outer_m,
        accent,
        thickness=max(1, width // 450),
        alpha=0.88,
    )
    canvas.draw_rect_outline(
        inner_m,
        inner_m,
        width - inner_m,
        height - inner_m,
        secondary,
        thickness=1,
        alpha=0.72,
    )

    # Corner diamond accents on inner frame
    c_size = max(4, min(width, height) // 90)
    for cx, cy in (
        (inner_m, inner_m),
        (width - inner_m, inner_m),
        (inner_m, height - inner_m),
        (width - inner_m, height - inner_m),
    ):
        canvas.draw_diamond(cx, cy, c_size, c_size, accent, alpha=0.92, filled=True)

    # Top genre pill/banner
    genre_label = _sanitize_ascii(genre, "TRANSLATED EDITION").upper()
    if len(genre_label) > 34:
        genre_label = genre_label[:31].rstrip() + "..."
    pill_scale = max(1, int(round(width / 360)))
    pill_text_w = _measure_text_width(genre_label, pill_scale)
    max_pill_w = width - inner_m * 2 - 24
    while pill_text_w > max_pill_w and pill_scale > 1:
        pill_scale -= 1
        pill_text_w = _measure_text_width(genre_label, pill_scale)
    if pill_text_w > max_pill_w:
        max_chars = max(6, max_pill_w // (6 * pill_scale))
        genre_label = genre_label[: max_chars - 3].rstrip() + "..."
        pill_text_w = _measure_text_width(genre_label, pill_scale)

    pill_pad_x = max(10, int(width * 0.032))
    pill_pad_y = max(6, int(height * 0.011))
    pill_w = pill_text_w + pill_pad_x * 2
    pill_h = 7 * pill_scale + pill_pad_y * 2
    pill_x0 = (width - pill_w) // 2
    pill_y0 = inner_m + max(18, int(height * 0.045))
    canvas.fill_rect(
        pill_x0, pill_y0, pill_x0 + pill_w, pill_y0 + pill_h, palette["badge_bg_rgb"], 0.90
    )
    canvas.draw_rect_outline(
        pill_x0, pill_y0, pill_x0 + pill_w, pill_y0 + pill_h, accent, thickness=1, alpha=0.75
    )
    canvas.draw_text(
        genre_label,
        (width - pill_text_w) // 2,
        pill_y0 + pill_pad_y,
        pill_scale,
        palette["badge_fg_rgb"],
    )

    # Title block
    safe_title = _sanitize_ascii(title, "Untitled Novel")
    usable_w = int(width * 0.78)
    if len(safe_title) <= 18:
        title_scale = max(2, int(round(width / 95)))
    elif len(safe_title) <= 36:
        title_scale = max(2, int(round(width / 115)))
    else:
        title_scale = max(1, int(round(width / 138)))

    max_chars_per_line = max(8, usable_w // (6 * title_scale))
    lines = _wrap_text(safe_title, max_chars=max_chars_per_line, max_lines=5)
    while len(lines) > 4 and title_scale > 2:
        title_scale -= 1
        max_chars_per_line = max(8, usable_w // (6 * title_scale))
        lines = _wrap_text(safe_title, max_chars=max_chars_per_line, max_lines=5)

    line_h = 7 * title_scale
    line_gap = max(6, int(line_h * 0.52))
    block_h = len(lines) * line_h + max(0, len(lines) - 1) * line_gap
    title_start_y = max(
        pill_y0 + pill_h + max(24, int(height * 0.08)),
        int(height * 0.42) - block_h // 2,
    )

    for idx, line in enumerate(lines):
        lw = _measure_text_width(line, title_scale)
        lx = (width - lw) // 2
        ly = title_start_y + idx * (line_h + line_gap)
        canvas.draw_text(
            line,
            lx,
            ly,
            title_scale,
            text_rgb,
            shadow_rgb=(0, 0, 0),
        )

    # Ornamental divider below title
    div_y = title_start_y + block_h + max(18, int(height * 0.045))
    div_half_w = int(width * 0.24)
    canvas.fill_rect(
        width // 2 - div_half_w, div_y, width // 2 - 12, div_y + 2, accent, 0.85
    )
    canvas.fill_rect(
        width // 2 + 12, div_y, width // 2 + div_half_w, div_y + 2, accent, 0.85
    )
    canvas.draw_diamond(width // 2, div_y + 1, 6, 6, accent, alpha=0.95, filled=True)

    # Author byline
    safe_author = _sanitize_ascii(author, "Unknown")
    if zh_title and safe_author == "Unknown" and author and author.strip():
        safe_author = "Chinese Web Novel"
    byline = f"by {safe_author}"
    author_scale = max(1, int(round(width / 260)))
    author_w = _measure_text_width(byline, author_scale)
    while author_w > usable_w and author_scale > 1:
        author_scale -= 1
        author_w = _measure_text_width(byline, author_scale)
    if author_w > usable_w:
        max_a = max(6, usable_w // (6 * author_scale))
        byline = byline[: max_a - 3].rstrip() + "..."
        author_w = _measure_text_width(byline, author_scale)
    author_y = div_y + max(16, int(height * 0.032))
    canvas.draw_text(
        byline,
        (width - author_w) // 2,
        author_y,
        author_scale,
        muted_rgb,
        shadow_rgb=(0, 0, 0),
    )

    # Optional editorial seal stamp for Chinese original title
    if zh_title and zh_title.strip():
        seal_size = max(24, int(min(width, height) * 0.068))
        seal_y = min(
            height - inner_m - max(44, int(height * 0.12)),
            author_y + 7 * author_scale + max(24, int(height * 0.055)),
        )
        _draw_seal_stamp(canvas, zh_title.strip(), width // 2, seal_y, seal_size, accent)

    # Footer: LORELOCK EDITION
    footer = "LORELOCK EDITION"
    footer_scale = max(1, int(round(width / 380)))
    footer_w = _measure_text_width(footer, footer_scale)
    footer_y = height - inner_m - max(18, int(height * 0.045)) - 7 * footer_scale
    rule_pad = max(10, int(width * 0.03))
    rule_w = max(16, int(width * 0.08))
    fx = (width - footer_w) // 2
    mid_fy = footer_y + (7 * footer_scale) // 2
    canvas.fill_rect(fx - rule_pad - rule_w, mid_fy, fx - rule_pad, mid_fy + 1, accent, 0.55)
    canvas.fill_rect(
        fx + footer_w + rule_pad, mid_fy, fx + footer_w + rule_pad + rule_w, mid_fy + 1, accent, 0.55
    )
    canvas.draw_text(footer, fx, footer_y, footer_scale, accent)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(
        f"{output_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    )
    try:
        tmp_path.write_bytes(canvas.to_png_bytes())
        os.replace(tmp_path, output_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return output_path
