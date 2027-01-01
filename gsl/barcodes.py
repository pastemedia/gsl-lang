"""Code 128B and QR modules shared by all Python exporters."""

from typing import Iterator, List, Tuple

from reportlab.graphics.barcode.qrencoder import QR8bitByte, QRCode, QRErrorCorrectLevel, QRRSBlock


def validate_payload(kind: str, data: str) -> None:
    if not isinstance(data, str) or not data:
        raise ValueError(f"{kind} requires nonempty string data")
    if kind == "barcode":
        if not all(32 <= ord(ch) <= 126 for ch in data):
            raise ValueError("Code 128B requires printable ASCII data")
        if len(data) > 6500:
            raise ValueError("Code 128B exceeds 6500 bytes")
    elif len(data.encode("utf-8")) > 2953:
        raise ValueError("QR data exceeds 2953 UTF-8 bytes (version 40, level L)")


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
    validate_payload("barcode", data)
    codes = [104]  # Start Code B
    checksum = 104
    for idx, ch in enumerate(data, start=1):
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


QR_BORDER = 4
BAR_BORDER = 10


def _qr_version(raw: bytes) -> int:
    level = QRErrorCorrectLevel.L
    # ReportLab's automatic version search can stop at 39.
    for version in range(1, 41):
        capacity = sum(block.dataCount for block in QRRSBlock.getRSBlocks(version, level))
        if len(raw) + (2 if version < 10 else 3) <= capacity:
            return version
    raise ValueError("QR capacity exceeded")


def module_size_mm(kind: str, data: str, width: float, height: float) -> float:
    """Smallest rendered feature, including the frame space reserved for quiet zones."""
    validate_payload(kind, data)
    if kind == "qrcode":
        modules = 17 + 4 * _qr_version(data.encode("utf-8")) + 2 * QR_BORDER
        return min(width, height) / modules
    # Each character, start and checksum uses 11 modules. Stop uses 13.
    modules = (len(data) + 2) * 11 + 13 + 2 * BAR_BORDER
    return min(width / modules, height)


def encode_qr(text: str, border: int = QR_BORDER) -> List[List[bool]]:
    """Encode UTF-8 bytes in the smallest fitting level L QR symbol."""
    validate_payload("qrcode", text)
    if border < 0:
        raise ValueError("QR border must be nonnegative")
    raw = text.encode("utf-8")
    qr = QRCode(_qr_version(raw), QRErrorCorrectLevel.L)
    qr.addData(QR8bitByte(raw))
    qr.make()
    width = len(qr.modules) + 2 * border
    result = [[False] * width for _ in range(width)]
    for y, row in enumerate(qr.modules, border):
        result[y][border:border + len(row)] = map(bool, row)
    return result


def symbol_rects(kind: str, data: str, width: float, height: float) -> Iterator[Tuple[float, float, float, float]]:
    """Yield dark runs as left, top, width, height in the caller's frame units."""
    if kind == "qrcode":
        rows = encode_qr(data)
        side = min(width, height)
        dx, dy = (width - side) / 2, (height - side) / 2
        sx = sy = side / len(rows)
    else:
        bars = encode_code128(data)
        rows = [bars]
        sx, sy = width / (len(bars) + 2 * BAR_BORDER), height
        dx, dy = BAR_BORDER * sx, 0
    for y, row in enumerate(rows):
        start = None
        for x, dark in enumerate(row + [False]):
            if dark and start is None:
                start = x
            elif not dark and start is not None:
                yield dx + start * sx, dy + y * sy, (x - start) * sx, sy
                start = None
