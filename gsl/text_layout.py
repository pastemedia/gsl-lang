"""Resolve fonts, wrap lines and measure text frames for source and native GIR."""
from typing import List

from PIL import ImageFont

from .fonts import resolve_font
from .gir import GIRNode


def layout_text(node: GIRNode, report_error, *, precise=False) -> None:
    from .typography import wrap, shaped, layout
    if node.font_size_pt <= 0:
        report_error("GSL-TEXT-002", "Font size must be positive", node.source_span)
        return
    fonts = [resolve_font(name.strip(), node.font_weight) for name in node.font_family.split(",")]
    resolved = next((font for font in fonts if not font.is_fallback), fonts[0])
    node.resolved_font_path = resolved.path
    node.font_is_fallback = resolved.is_fallback

    # The composer measured this slice in context. Rewrapping its isolated
    # letters at the slice width can duplicate the whole word on import.
    if node.reading_text is not None or node.shape_context:
        # Keep only the exact display-only elongation on a GIR round trip.
        from .typography import elongate
        if not (len(node.wrapped_lines) == 1 and "ـ" in node.wrapped_lines[0]
                and node.wrapped_lines[0] == elongate(node.content)):
            node.wrapped_lines = [node.content]
        return

    px_per_mm = 96.0 / 25.4
    font_px = max(6, int(round(node.font_size_pt * (96.0 / 72.0))))
    if precise:
        font_px = node.font_size_pt * 96 / 72
    max_w_px = node.w_mm * px_per_mm if node.w_mm > 0 else 1e9
    max_h_px = node.h_mm * px_per_mm if node.h_mm > 0 else 1e9

    pil_font = None
    if resolved.path and not shaped(node):
        try:
            pil_font = ImageFont.truetype(resolved.path, font_px)
        except Exception:
            pil_font = None

    def measure_width(txt: str) -> float:
        if shaped(node):
            return layout(node, txt)[1].get_size()[0] * font_px / 131072
        if pil_font is not None:
            return float(pil_font.getlength(txt))
        return len(txt) * font_px * 0.56

    wrapped: List[str] = []
    if shaped(node):
        wrapped = wrap(node)
    for para in ([] if shaped(node) else node.content.split("\n")):
        words = para.split(" ")
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip() if cur else w
            if measure_width(cand) <= max_w_px or not cur:
                cur = cand
            else:
                wrapped.append(cur)
                cur = w
        wrapped.append(cur)

    node.wrapped_lines = wrapped
    line_h_px = font_px * node.line_height
    total_h_px = len(wrapped) * line_h_px
    max_line_w_px = max((measure_width(ln) for ln in wrapped), default=0.0)

    tolerance = 1e-8 if precise else 1.5
    overflowed = (node.h_mm > 0 and total_h_px > max_h_px + tolerance) or (
        node.w_mm > 0 and max_line_w_px > max_w_px + tolerance
    )
    node.overflowed = overflowed
    if overflowed and node.overflow == "error":
        report_error(
            "GSL-LAYOUT-001",
            f"Text overflow in node '{node.id}' (required {total_h_px/px_per_mm:.1f}mm height, box is {node.h_mm:.1f}mm)",
            node.source_span,
            node.id,
        )


def fit_text(node, decl):
    """Find a fitting point size without changing the content or frame."""
    from math import isfinite
    from .ast_nodes import NumberValue
    from .diagnostics import Diagnostic, GSLError

    def reject(message):
        raise GSLError([Diagnostic("GSL-FIT-001", "error", message, decl.span, node.id)])

    values = decl.values
    if (len(values) not in (1, 2) or not isinstance(values[0], NumberValue)
            or values[0].unit != "pt" or not isfinite(node.font_size_pt)
            or not 0 < values[0].value <= node.font_size_pt):
        reject("Expected fit-text minimum in pt above zero and no larger than font-size")
    minimum, preferred = values[0].value, node.font_size_pt
    limit = None
    if len(values) == 2:
        count = values[1]
        if (not isinstance(count, NumberValue) or count.unit or not count.raw.isdecimal()
                or not 1 <= count.value <= 10000):
            reject("Expected fit-text line limit from 1 to 10000")
        limit = int(count.value)
    if node.w_mm <= 0 or node.h_mm <= 0:
        reject("fit-text requires positive final width and height")

    # Use the same shaped layout for measurement and export, including Latin.
    node.font_features = node.font_features or "kern=1"
    overflow = node.overflow
    node.overflow = "visible"

    def fits(size):
        node.font_size_pt = size
        layout_text(node, lambda *args: reject(args[1]), precise=True)
        return not node.overflowed and (limit is None or len(node.wrapped_lines) <= limit)

    try:
        if fits(preferred):
            return
        if not fits(minimum):
            reject(f"Text '{node.id}' cannot fit at {minimum:g}pt. Enlarge the frame or allow more lines")
        low, high = minimum, preferred
        for _ in range(24):
            if high - low <= .01:
                break
            mid = (low + high) / 2
            if fits(mid):
                low = mid
            else:
                high = mid
        fits(low)
    finally:
        node.overflow = overflow
