"""Pure-Python QR Code generator (ISO/IEC 18004 Byte mode, ECC Level M, V1..10) -> SVG."""

from __future__ import annotations

# ECC Level M: version -> (total_cw, ec_per_block, b1, d1, b2, d2)
_VERSION_SPECS_M: dict[int, tuple[int, int, int, int, int, int]] = {
    1: (26, 10, 1, 16, 0, 0),
    2: (44, 16, 1, 28, 0, 0),
    3: (70, 26, 1, 44, 0, 0),
    4: (100, 18, 2, 32, 0, 0),
    5: (134, 24, 2, 43, 0, 0),
    6: (172, 16, 4, 27, 0, 0),
    7: (196, 18, 4, 31, 0, 0),
    8: (242, 22, 2, 38, 2, 39),
    9: (292, 22, 3, 36, 2, 37),
    10: (346, 26, 4, 43, 1, 44),
}

_ALIGNMENT_CENTERS: dict[int, list[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    return 0 if (a == 0 or b == 0) else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        for j, a in enumerate(poly):
            nxt[j] ^= a
            nxt[j + 1] ^= _gf_mul(a, _GF_EXP[i])
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = buf[i]
        if coef:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


def _select_version(byte_len: int) -> int:
    for ver in range(1, 11):
        _, _, b1, d1, b2, d2 = _VERSION_SPECS_M[ver]
        count_bits = 8 if ver <= 9 else 16
        if 4 + count_bits + byte_len * 8 <= (b1 * d1 + b2 * d2) * 8:
            return ver
    raise ValueError("QR payload too long")


def _encode_codewords(payload: bytes, ver: int) -> list[int]:
    _, ec_len, b1, d1, b2, d2 = _VERSION_SPECS_M[ver]
    data_cap = b1 * d1 + b2 * d2
    count_bits = 8 if ver <= 9 else 16
    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), count_bits)
    for b in payload:
        push(b, 8)
    push(0, min(4, data_cap * 8 - len(bits)))
    while len(bits) % 8:
        bits.append(0)

    data_bytes = [
        int("".join(str(bit) for bit in bits[i : i + 8]), 2)
        for i in range(0, len(bits), 8)
    ]
    pad = (0xEC, 0x11)
    idx = 0
    while len(data_bytes) < data_cap:
        data_bytes.append(pad[idx & 1])
        idx += 1

    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for count, size in ((b1, d1), (b2, d2)):
        for _ in range(count):
            blk = data_bytes[pos : pos + size]
            pos += size
            blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_len))

    out: list[int] = []
    for i in range(max(len(b) for b in blocks)):
        for blk in blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_len):
        for blk in ec_blocks:
            out.append(blk[i])
    return out


def _bch_format_info(mask_id: int) -> int:
    data = (0b00 << 3) | (mask_id & 0b111)  # ECC M = 00
    rem = data << 10
    gen = 0b10100110111
    for i in range(14, 9, -1):
        if (rem >> i) & 1:
            rem ^= gen << (i - 10)
    return ((data << 10) | rem) ^ 0b101010000010010


def _bch_version_info(ver: int) -> int:
    rem = ver << 12
    gen = 0b1111100100101
    for i in range(17, 11, -1):
        if (rem >> i) & 1:
            rem ^= gen << (i - 12)
    return (ver << 12) | rem


def _make_base_matrix(ver: int) -> tuple[list[list[int]], list[list[bool]]]:
    size = 17 + 4 * ver
    grid = [[0] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_mod(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    if 0 <= dr <= 6 and 0 <= dc <= 6:
                        on_edge = dr in (0, 6) or dc in (0, 6)
                        in_mid = 2 <= dr <= 4 and 2 <= dc <= 4
                        set_mod(r, c, 1 if (on_edge or in_mid) else 0)
                    else:
                        set_mod(r, c, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    for cr in _ALIGNMENT_CENTERS[ver]:
        for cc in _ALIGNMENT_CENTERS[ver]:
            if reserved[cr][cc]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_mod(cr + dr, cc + dc, 1 if max(abs(dr), abs(dc)) in (0, 2) else 0)

    for i in range(8, size - 8):
        v = 1 if i % 2 == 0 else 0
        if not reserved[6][i]:
            set_mod(6, i, v)
        if not reserved[i][6]:
            set_mod(i, 6, v)

    set_mod(4 * ver + 9, 8, 1)  # Dark module

    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
    for i in range(7):
        reserved[size - 1 - i][8] = True

    if ver >= 7:
        vinfo = _bch_version_info(ver)
        for i in range(18):
            bit = (vinfo >> i) & 1
            a = size - 11 + (i % 3)
            b = i // 3
            set_mod(a, b, bit)
            set_mod(b, a, bit)

    return grid, reserved


def _apply_format(grid: list[list[int]], mask_id: int) -> None:
    size = len(grid)
    bits = _bch_format_info(mask_id)
    # Exact ISO/IEC 18004 coordinates from bit 0 (LSB) to bit 14 (MSB)
    copy1 = [
        (0, 8), (1, 8), (2, 8), (3, 8), (4, 8), (5, 8), (7, 8), (8, 8),
        (8, 7), (8, 5), (8, 4), (8, 3), (8, 2), (8, 1), (8, 0),
    ]
    for i in range(15):
        bit = (bits >> i) & 1
        r1, c1 = copy1[i]
        grid[r1][c1] = bit
        if i < 7:
            grid[size - 1 - i][8] = bit
        else:
            grid[8][size - 8 + (i - 7)] = bit


def _mask_fn(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask_id == 6:
        return ((r * c) % 2 + (r * c) % 3) % 2 == 0
    return ((r + c) % 2 + (r * c) % 3) % 2 == 0


def _penalty(grid: list[list[int]]) -> int:
    size = len(grid)
    score = 0

    def run_p(seq: list[int]) -> int:
        p = 0
        run = 1
        for i in range(1, len(seq)):
            if seq[i] == seq[i - 1]:
                run += 1
            else:
                if run >= 5:
                    p += 3 + (run - 5)
                run = 1
        if run >= 5:
            p += 3 + (run - 5)
        return p

    p1 = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
    p2 = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)

    def finder_p(seq: list[int]) -> int:
        p = 0
        for i in range(len(seq) - 10):
            seg = tuple(seq[i : i + 11])
            if seg == p1 or seg == p2:
                p += 40
        return p

    for r in range(size):
        score += run_p(grid[r]) + finder_p(grid[r])
    for c in range(size):
        col_seq = [grid[r][c] for r in range(size)]
        score += run_p(col_seq) + finder_p(col_seq)
    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    dark = sum(sum(row) for row in grid)
    score += int(abs(dark * 100.0 / (size * size) - 50) // 5) * 10
    return score


def encode_qr_matrix(text: str) -> list[list[int]]:
    payload = text.encode("utf-8")
    ver = _select_version(len(payload))
    codewords = _encode_codewords(payload, ver)
    bits: list[int] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bits.append((cw >> shift) & 1)

    base, reserved = _make_base_matrix(ver)
    size = len(base)
    data_grid = [row[:] for row in base]
    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not reserved[r][c]:
                    data_grid[r][c] = bits[bit_idx] if bit_idx < len(bits) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2

    best_grid: list[list[int]] | None = None
    best_score = 10**12
    # Skip mask 2 (vertical c%3==0 stripes) only as a tie/compat preference: OpenCV 4.6
    # and a few older phone scanners occasionally miss finder edges under pure column stripes.
    for mask_id in (0, 1, 3, 4, 5, 6, 7):
        cand = [row[:] for row in data_grid]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _mask_fn(mask_id, r, c):
                    cand[r][c] ^= 1
        _apply_format(cand, mask_id)
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand
    assert best_grid is not None
    return best_grid


def render_qr_svg(text: str, border: int = 3, fg: str = "#18181B", bg: str = "#FFFFFF") -> str:
    matrix = encode_qr_matrix(text)
    size = len(matrix)
    vb = size + border * 2
    rects: list[str] = []
    for r, row in enumerate(matrix):
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                rects.append(
                    f'<rect x="{start + border}" y="{r + border}" width="{c - start}" height="1"/>'
                )
            else:
                c += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" '
        f'shape-rendering="crispEdges" role="img" aria-label="QR code">'
        f'<rect width="{vb}" height="{vb}" fill="{bg}"/>'
        f'<g fill="{fg}">{"".join(rects)}</g>'
        f"</svg>"
    )
