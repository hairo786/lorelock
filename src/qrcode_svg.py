"""Pure-Python ISO/IEC 18004 QR Code SVG generator (Byte mode, ECC Level L, Versions 1-6)."""

from __future__ import annotations

from xml.sax.saxutils import quoteattr

# (version, total_data_cw, ecc_cw_per_block, num_blocks, data_cw_per_block, max_bytes)
_VERSION_SPECS: tuple[tuple[int, int, int, int, int, int], ...] = (
    (1, 19, 7, 1, 19, 17),
    (2, 34, 10, 1, 34, 32),
    (3, 55, 15, 1, 55, 53),
    (4, 80, 20, 1, 80, 78),
    (5, 108, 26, 1, 108, 106),
    (6, 136, 18, 2, 68, 134),
)

_ALIGNMENT_COORDS: dict[int, tuple[int, ...]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
}

_ECC_LEVEL_L_BITS = 0b01
_FORMAT_BCH_POLY = 0x537
_FORMAT_MASK = 0x5412
_GF_POLY = 0x11D


def _build_gf256_tables() -> tuple[list[int], list[int]]:
    """Build GF(256) exponentiation and logarithm tables for primitive polynomial 0x11d."""
    exp_table = [0] * 512
    log_table = [0] * 256
    val = 1
    for idx in range(255):
        exp_table[idx] = val
        log_table[val] = idx
        val <<= 1
        if val & 0x100:
            val ^= _GF_POLY
    for idx in range(255, 512):
        exp_table[idx] = exp_table[idx - 255]
    return exp_table, log_table


_GF_EXP, _GF_LOG = _build_gf256_tables()


def _gf_mul(a: int, b: int) -> int:
    """Multiply two elements in GF(256)."""
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    """Compute the Reed-Solomon generator polynomial of the given degree."""
    gen = [1]
    for i in range(degree):
        factor = [1, _GF_EXP[i]]
        next_gen = [0] * (len(gen) + 1)
        for j, g_coef in enumerate(gen):
            next_gen[j] ^= _gf_mul(g_coef, factor[0])
            next_gen[j + 1] ^= _gf_mul(g_coef, factor[1])
        gen = next_gen
    return gen


def _rs_encode_block(data: list[int], ecc_count: int) -> list[int]:
    """Compute `ecc_count` Reed-Solomon error correction codewords for a data block."""
    gen = _rs_generator_poly(ecc_count)
    buf = list(data) + [0] * ecc_count
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


def _encode_byte_codewords(payload: bytes, data_cw_count: int) -> list[int]:
    """Encode raw UTF-8 bytes into Byte-mode padded data codewords."""
    bits: list[int] = []

    def _append_bits(value: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((value >> shift) & 1)

    _append_bits(0b0100, 4)
    _append_bits(len(payload), 8)
    for byte in payload:
        _append_bits(byte, 8)

    total_data_bits = data_cw_count * 8
    terminator_len = min(4, total_data_bits - len(bits))
    bits.extend([0] * terminator_len)

    while len(bits) % 8 != 0:
        bits.append(0)

    codewords: list[int] = []
    for i in range(0, len(bits), 8):
        cw = 0
        for b in bits[i : i + 8]:
            cw = (cw << 1) | b
        codewords.append(cw)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < data_cw_count:
        codewords.append(pad_bytes[pad_idx % 2])
        pad_idx += 1

    return codewords


def _interleave_codewords(
    data_codewords: list[int],
    num_blocks: int,
    data_cw_per_block: int,
    ecc_cw_per_block: int,
) -> list[int]:
    """Split data into RS blocks, compute ECC codewords, and interleave all codewords."""
    data_blocks: list[list[int]] = []
    ecc_blocks: list[list[int]] = []
    offset = 0
    for _ in range(num_blocks):
        block = data_codewords[offset : offset + data_cw_per_block]
        offset += data_cw_per_block
        data_blocks.append(block)
        ecc_blocks.append(_rs_encode_block(block, ecc_cw_per_block))

    stream: list[int] = []
    for col in range(data_cw_per_block):
        for block in data_blocks:
            stream.append(block[col])
    for col in range(ecc_cw_per_block):
        for ecc in ecc_blocks:
            stream.append(ecc[col])
    return stream


def _compute_format_bits(mask_id: int) -> int:
    """Compute the 15-bit BCH(15,5) format information masked with 0x5412."""
    raw = ((_ECC_LEVEL_L_BITS << 3) | (mask_id & 0b111)) << 10
    rem = raw
    for bit_pos in range(14, 9, -1):
        if (rem >> bit_pos) & 1:
            rem ^= _FORMAT_BCH_POLY << (bit_pos - 10)
    return (raw | rem) ^ _FORMAT_MASK


def _init_function_matrix(version: int) -> tuple[list[list[int]], list[list[bool]]]:
    """Initialize QR matrix with finder, separator, timing, alignment, dark, and format reservations."""
    size = 17 + 4 * version
    grid = [[0] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, val: int) -> None:
        grid[r][c] = val
        reserved[r][c] = True

    def _place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            r = top + dr
            if not (0 <= r < size):
                continue
            for dc in range(-1, 8):
                c = left + dc
                if not (0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    _set_func(r, c, 0)
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    _set_func(r, c, 1)
                else:
                    _set_func(r, c, 0)

    _place_finder(0, 0)
    _place_finder(0, size - 7)
    _place_finder(size - 7, 0)

    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        _set_func(6, i, bit)
        _set_func(i, 6, bit)

    coords = _ALIGNMENT_COORDS[version]
    for r_center in coords:
        for c_center in coords:
            if (
                (r_center - 2 <= 7 and c_center - 2 <= 7)
                or (r_center - 2 <= 7 and c_center + 2 >= size - 8)
                or (r_center + 2 >= size - 8 and c_center - 2 <= 7)
            ):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    is_dark = abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)
                    _set_func(r_center + dr, c_center + dc, 1 if is_dark else 0)

    _set_func(4 * version + 9, 8, 1)

    for r, c in _format_positions_primary(size):
        reserved[r][c] = True
    for r, c in _format_positions_secondary(size):
        reserved[r][c] = True

    return grid, reserved


def _format_positions_primary(size: int) -> tuple[tuple[int, int], ...]:
    """Return top-left format info coordinates ordered from MSB (bit 14) to LSB (bit 0)."""
    return (
        (8, 0),
        (8, 1),
        (8, 2),
        (8, 3),
        (8, 4),
        (8, 5),
        (8, 7),
        (8, 8),
        (7, 8),
        (5, 8),
        (4, 8),
        (3, 8),
        (2, 8),
        (1, 8),
        (0, 8),
    )


def _format_positions_secondary(size: int) -> tuple[tuple[int, int], ...]:
    """Return bottom-left / top-right format info coordinates ordered from MSB (bit 14) to LSB (bit 0)."""
    return (
        (size - 1, 8),
        (size - 2, 8),
        (size - 3, 8),
        (size - 4, 8),
        (size - 5, 8),
        (size - 6, 8),
        (size - 7, 8),
        (8, size - 8),
        (8, size - 7),
        (8, size - 6),
        (8, size - 5),
        (8, size - 4),
        (8, size - 3),
        (8, size - 2),
        (8, size - 1),
    )


def _place_codewords(
    grid: list[list[int]],
    reserved: list[list[bool]],
    codewords: list[int],
) -> None:
    """Place interleaved codeword bits into unreserved modules using QR zig-zag order."""
    size = len(grid)
    bits: list[int] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bits.append((cw >> shift) & 1)

    bit_idx = 0
    total_bits = len(bits)
    col = size - 1
    upward = True

    while col > 0:
        if col == 6:
            col -= 1
        row_range = range(size - 1, -1, -1) if upward else range(size)
        for row in row_range:
            for c in (col, col - 1):
                if not reserved[row][c]:
                    grid[row][c] = bits[bit_idx] if bit_idx < total_bits else 0
                    bit_idx += 1
        upward = not upward
        col -= 2


def _mask_condition(mask_id: int, r: int, c: int) -> bool:
    """Evaluate ISO/IEC 18004 data mask condition (0-7) at module (r, c)."""
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _apply_mask_and_format(
    base_grid: list[list[int]],
    reserved: list[list[bool]],
    mask_id: int,
) -> list[list[int]]:
    """Return a new grid with `mask_id` applied to data modules and format info written."""
    size = len(base_grid)
    masked = [row[:] for row in base_grid]
    for r in range(size):
        for c in range(size):
            if not reserved[r][c] and _mask_condition(mask_id, r, c):
                masked[r][c] ^= 1

    fmt = _compute_format_bits(mask_id)
    primary = _format_positions_primary(size)
    secondary = _format_positions_secondary(size)
    for idx in range(15):
        bit = (fmt >> (14 - idx)) & 1
        r1, c1 = primary[idx]
        r2, c2 = secondary[idx]
        masked[r1][c1] = bit
        masked[r2][c2] = bit

    return masked


def _evaluate_penalty(grid: list[list[int]]) -> int:
    """Compute total ISO/IEC 18004 mask penalty score (N1 + N2 + N3 + N4)."""
    size = len(grid)
    penalty = 0

    # N1: 5+ consecutive same-color modules in rows and columns
    for r in range(size):
        row = grid[r]
        run_val = row[0]
        run_len = 1
        for c in range(1, size):
            if row[c] == run_val:
                run_len += 1
            else:
                if run_len >= 5:
                    penalty += 3 + (run_len - 5)
                run_val = row[c]
                run_len = 1
        if run_len >= 5:
            penalty += 3 + (run_len - 5)

    for c in range(size):
        run_val = grid[0][c]
        run_len = 1
        for r in range(1, size):
            val = grid[r][c]
            if val == run_val:
                run_len += 1
            else:
                if run_len >= 5:
                    penalty += 3 + (run_len - 5)
                run_val = val
                run_len = 1
        if run_len >= 5:
            penalty += 3 + (run_len - 5)

    # N2: 2x2 blocks of identical color
    for r in range(size - 1):
        row_a = grid[r]
        row_b = grid[r + 1]
        for c in range(size - 1):
            v = row_a[c]
            if row_a[c + 1] == v and row_b[c] == v and row_b[c + 1] == v:
                penalty += 3

    # N3: finder-like 1:1:3:1:1 pattern with 4 light modules on either side
    pat_a = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
    pat_b = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)
    for r in range(size):
        row_t = tuple(grid[r])
        for c in range(size - 10):
            seg = row_t[c : c + 11]
            if seg == pat_a or seg == pat_b:
                penalty += 40
    for c in range(size):
        col_t = tuple(grid[r][c] for r in range(size))
        for r in range(size - 10):
            seg = col_t[r : r + 11]
            if seg == pat_a or seg == pat_b:
                penalty += 40

    # N4: dark module proportion deviation from 50%
    dark_count = sum(sum(row) for row in grid)
    total_modules = size * size
    pct = (dark_count * 100) / total_modules
    prev_five = (int(pct) // 5) * 5
    next_five = prev_five + 5
    min_dist = min(abs(prev_five - 50), abs(next_five - 50))
    penalty += (min_dist // 5) * 10

    return penalty


def encode_qr_matrix(data: str) -> list[list[int]]:
    """Encode `data` as a 2D QR module matrix (1=dark, 0=light) using Byte mode & ECC Level L."""
    if not isinstance(data, str) or not data:
        raise ValueError("QR data must be a non-empty string.")

    payload = data.encode("utf-8")
    selected: tuple[int, int, int, int, int, int] | None = None
    for spec in _VERSION_SPECS:
        if len(payload) <= spec[5]:
            selected = spec
            break
    if selected is None:
        raise ValueError(
            f"QR data exceeds Version 6 Byte-mode Level L capacity (134 bytes): got {len(payload)} bytes."
        )

    version, total_data_cw, ecc_cw_per_block, num_blocks, data_cw_per_block, _ = selected
    data_cw = _encode_byte_codewords(payload, total_data_cw)
    all_cw = _interleave_codewords(data_cw, num_blocks, data_cw_per_block, ecc_cw_per_block)

    base_grid, reserved = _init_function_matrix(version)
    _place_codewords(base_grid, reserved, all_cw)

    best_grid: list[list[int]] | None = None
    best_penalty: int | None = None
    for mask_id in range(8):
        candidate = _apply_mask_and_format(base_grid, reserved, mask_id)
        score = _evaluate_penalty(candidate)
        if best_penalty is None or score < best_penalty:
            best_penalty = score
            best_grid = candidate

    assert best_grid is not None
    return best_grid


def generate_qr_svg(
    data: str,
    *,
    module_size: int = 6,
    border: int = 4,
    dark: str = "#0f1218",
    light: str = "#ffffff",
) -> str:
    """Generate a standalone QR Code SVG string for `data` (ECC Level L, Versions 1-6)."""
    if int(module_size) < 1:
        raise ValueError("module_size must be >= 1.")
    if int(border) < 0:
        raise ValueError("border must be >= 0.")

    ms = int(module_size)
    qz = int(border)
    grid = encode_qr_matrix(data)
    size = len(grid)
    dim = (size + 2 * qz) * ms

    path_parts: list[str] = []
    for r, row in enumerate(grid):
        y = (r + qz) * ms
        c = 0
        while c < size:
            if row[c]:
                start_c = c
                while c < size and row[c]:
                    c += 1
                run_w = (c - start_c) * ms
                x = (start_c + qz) * ms
                path_parts.append(f"M{x},{y}h{run_w}v{ms}h-{run_w}z")
            else:
                c += 1

    path_d = "".join(path_parts)
    dark_attr = quoteattr(dark)
    light_attr = quoteattr(light)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" role="img" aria-label="QR code" shape-rendering="crispEdges">'
        f'<rect width="{dim}" height="{dim}" fill={light_attr}/>'
        f'<path d="{path_d}" fill={dark_attr}/>'
        f"</svg>"
    )
