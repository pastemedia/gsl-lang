"""Zero-dependency pure-Python Code 128B barcode and QR Code matrix generators.

Produces crisp boolean module matrices suitable for exact vector rendering in SVG, PDF, and Raster.
- Code 128B: ISO/IEC 15417 compliant ASCII 32..126 encoding with checksum and stop pattern.
- QR Code: ISO/IEC 18004 Byte-mode Versions 1–4 (21x21 to 33x33) with Reed-Solomon GF(256) ECC (Level L).
"""

from __future__ import annotations

from typing import List, Tuple

# ---------------------------------------------------------------------------
# Code 128B (ISO/IEC 15417) — module widths (alternating bar, space, ...)
# ---------------------------------------------------------------------------
_CODE128_PATTERNS: List[str] = [
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131", "211412",
    "211214", "211232",
]
_CODE128_STOP = "2331112"


def encode_code128(data: str) -> List[bool]:
    """Encode printable ASCII string using Code 128B and return bar/space booleans (True=dark)."""
    sanitized = "".join(ch if 32 <= ord(ch) <= 126 else "?" for ch in (data or "0"))
    codes = [104]  # Start Code B
    checksum = 104
    for idx, ch in enumerate(sanitized, start=1):
        val = ord(ch) - 32
        codes.append(val)
        checksum += idx * val
    codes.append(checksum % 103)

    modules: List[bool] = []
    for code in codes:
        pat = _CODE128_PATTERNS[code]
        is_bar = True
        for w_ch in pat:
            modules.extend([is_bar] * int(w_ch))
            is_bar = not is_bar
    is_bar = True
    for w_ch in _CODE128_STOP:
        modules.extend([is_bar] * int(w_ch))
        is_bar = not is_bar
    return modules


# ---------------------------------------------------------------------------
# QR Code (ISO/IEC 18004) — Byte mode, EC Level L, Versions 1..4
# ---------------------------------------------------------------------------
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
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        new_poly = [0] * (len(poly) + 1)
        root = _GF_EXP[i]
        for j, coef in enumerate(poly):
            new_poly[j] ^= coef
            new_poly[j + 1] ^= _gf_mul(coef, root)
        poly = new_poly
    return poly


def _rs_encode(data: List[int], ec_count: int) -> List[int]:
    gen = _rs_generator(ec_count)
    rem = list(data) + [0] * ec_count
    for i in range(len(data)):
        factor = rem[i]
        if factor != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], factor)
    return rem[len(data):]


# (version, total_data_codewords, ec_codewords, alignment_centers) for EC Level L (single block)
_QR_SPECS: List[Tuple[int, int, int, List[int]]] = [
    (1, 19, 7, []),
    (2, 34, 10, [6, 18]),
    (3, 55, 15, [6, 22]),
    (4, 80, 20, [6, 26]),
]


def _format_bits_l(mask: int) -> int:
    data = (0b01 << 3) | (mask & 0b111)  # EC Level L = 01
    v = data << 10
    gen = 0b10100110111
    for i in range(14, 9, -1):
        if (v >> i) & 1:
            v ^= gen << (i - 10)
    return ((data << 10) | v) ^ 0b101010000010010


def encode_qr(text: str, border: int = 2) -> List[List[bool]]:
    """Encode UTF-8 text into a scannable QR Code boolean matrix (Versions 1..4, EC Level L)."""
    raw = (text or "GSL").encode("utf-8")
    spec = None
    for s in _QR_SPECS:
        # 4 bits mode + 8 bits len + 8*len(raw) bits data <= total_data_codewords * 8
        if len(raw) + 2 <= s[1]:
            spec = s
            break
    if spec is None:
        raw = raw[: _QR_SPECS[-1][1] - 2]
        spec = _QR_SPECS[-1]

    version, data_cw, ec_cw, align = spec
    size = 17 + 4 * version

    # Build bit stream: Byte mode (0100), 8-bit char count, payload bytes, terminator, pad
    bits: List[int] = []
    def push_bits(val: int, count: int) -> None:
        for i in range(count - 1, -1, -1):
            bits.append((val >> i) & 1)

    push_bits(0b0100, 4)
    push_bits(len(raw), 8)
    for b in raw:
        push_bits(b, 8)
    push_bits(0, min(4, data_cw * 8 - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords: List[int] = []
    for i in range(0, len(bits), 8):
        byte = 0
        for j in range(8):
            byte = (byte << 1) | bits[i + j]
        codewords.append(byte)

    pad_bytes = (0xEC, 0x11)
    p_idx = 0
    while len(codewords) < data_cw:
        codewords.append(pad_bytes[p_idx % 2])
        p_idx += 1

    ec = _rs_encode(codewords, ec_cw)
    all_cw = codewords + ec

    all_bits: List[int] = []
    for cw in all_cw:
        for i in range(7, -1, -1):
            all_bits.append((cw >> i) & 1)

    modules: List[List[bool]] = [[False] * size for _ in range(size)]
    reserved: List[List[bool]] = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = val
            reserved[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_center))

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = (i % 2 == 0)
        set_fn(6, i, val)
        set_fn(i, 6, val)

    # Alignment patterns
    for ar in align:
        for ac in align:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == size - 7) or (ar == size - 7 and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) in (0, 2)
                    set_fn(ar + dr, ac + dc, val)

    # Dark module
    set_fn(size - 8, 8, True)

    # Reserve format info strips
    for i in range(9):
        reserved[8][i] = True
        reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Place data bits in zig-zag columns (mask 0: (r + c) % 2 == 0)
    mask_id = 0
    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        row_iter = range(size - 1, -1, -1) if upward else range(size)
        for row in row_iter:
            for dc in (0, -1):
                c = col + dc
                if not reserved[row][c]:
                    b = all_bits[bit_idx] if bit_idx < len(all_bits) else 0
                    bit_idx += 1
                    masked = bool(b ^ (1 if (row + c) % 2 == 0 else 0))
                    modules[row][c] = masked
        col -= 2
        upward = not upward

    # Write format info bits
    fmt = _format_bits_l(mask_id)
    for i in range(6):
        modules[8][i] = bool((fmt >> (14 - i)) & 1)
    modules[8][7] = bool((fmt >> 8) & 1)
    modules[8][8] = bool((fmt >> 7) & 1)
    modules[7][8] = bool((fmt >> 6) & 1)
    for i in range(6):
        modules[5 - i][8] = bool((fmt >> (5 - i)) & 1)
    for i in range(7):
        modules[size - 1 - i][8] = bool((fmt >> (14 - i)) & 1)
    for i in range(8):
        modules[8][size - 8 + i] = bool((fmt >> (7 - i)) & 1)

    if border <= 0:
        return modules
    full = size + 2 * border
    padded = [[False] * full for _ in range(full)]
    for r in range(size):
        for c in range(size):
            padded[r + border][c + border] = modules[r][c]
    return padded
