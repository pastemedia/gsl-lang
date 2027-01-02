"""Resolve fonts, wrap lines and measure text frames for source and native GIR."""
from typing import List

from PIL import ImageFont

from .fonts import resolve_font
from .gir import GIRNode


def layout_text(node: GIRNode, report_error) -> None:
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
    max_w_px = node.w_mm * px_per_mm if node.w_mm > 0 else 1e9
    max_h_px = node.h_mm * px_per_mm if node.h_mm > 0 else 1e9

    pil_font = None
    if resolved.path:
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

    overflowed = (node.h_mm > 0 and total_h_px > max_h_px + 1.5) or (
        node.w_mm > 0 and max_line_w_px > max_w_px + 1.5
    )
    node.overflowed = overflowed
    if overflowed and node.overflow == "error":
        report_error(
            "GSL-LAYOUT-001",
            f"Text overflow in node '{node.id}' (required {total_h_px/px_per_mm:.1f}mm height, box is {node.h_mm:.1f}mm)",
            node.source_span,
            node.id,
        )
