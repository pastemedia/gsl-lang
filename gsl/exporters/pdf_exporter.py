"""Print-native PDF/X-4 exporter for GSL GIR v0.5 using ReportLab + pypdf.

Preserves:
  - Exact physical MediaBox, BleedBox, and TrimBox in PDF points (1in = 72pt)
  - PDF/X-4 OutputIntent (GTS_PDFX) with embedded CMYK ICC profile & XMP/Info metadata
  - Native CMYK colour commands (no silent conversion to RGB)
  - True PDF /Separation colour spaces & /ExtGState overprint (/OP true /op true /OPM 1) for @plate & spot inks
  - Non-destructive raster filter parity (brightness, contrast, grayscale, blur, clip-radius)
  - Embedded TrueType fonts & trim crop marks
"""

from __future__ import annotations

from ..typography import shaped, outlines

import hashlib
from io import BytesIO
from pathlib import Path
import re
import tempfile
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NumberObject,
    NameObject,
    TextStringObject,
)
from reportlab.lib.colors import CMYKColor, Color
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas

from ..barcodes import encode_code128, encode_qr
from ..color import GSLColor
from ..diagnostics import Diagnostic, ExitCode, GSLError
from ..gir import GIRDocument, GIRNode, GIRPage, GIRPlate
from ..units import mm_to_pt
from .raster_exporter import _apply_image_adjustments, _crop_and_resize, _PATH_TOKEN_RE

_REGISTERED_FONTS: Dict[str, str] = {}
DEFAULT_CMYK_ICC = Path(__file__).resolve().parent.parent / "profiles" / "default_cmyk.icc"


def _ensure_font(font_path: Optional[str], fallback_name: str = "Helvetica") -> str:
    if not font_path or not Path(font_path).exists():
        return fallback_name
    resolved = str(Path(font_path).resolve())
    path_hash = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:12]
    key = f"GSL_{Path(font_path).stem}_{path_hash}"
    if key not in _REGISTERED_FONTS:
        try:
            pdfmetrics.registerFont(TTFont(key, resolved))
            _REGISTERED_FONTS[key] = key
        except Exception:
            return fallback_name
    return _REGISTERED_FONTS[key]


def _color_to_cmyk_01(col: GSLColor) -> Tuple[float, float, float, float]:
    if col.space == "cmyk":
        return tuple(v / 100.0 for v in col.channels)  # type: ignore
    if col.space == "spot" and getattr(col, "fallback", None) is not None:
        return _color_to_cmyk_01(col.fallback)
    r, g, b = (v / 255.0 for v in col.to_rgb_tuple())
    k = 1.0 - max(r, g, b)
    if k >= 0.9999:
        return (0.0, 0.0, 0.0, 1.0)
    c = (1.0 - r - k) / (1.0 - k)
    m = (1.0 - g - k) / (1.0 - k)
    y = (1.0 - b - k) / (1.0 - k)
    return (c, m, y, k)


def _to_rl_color(col: GSLColor, opacity_mul: float = 1.0):
    alpha = max(0.0, min(1.0, col.alpha * opacity_mul))
    if col.space == "cmyk":
        c, m, y, k = (v / 100.0 for v in col.channels)
        return CMYKColor(c, m, y, k, alpha=alpha)
    if col.space == "spot":
        c, m, y, k = _color_to_cmyk_01(col)
        return CMYKColor(c, m, y, k, alpha=alpha)
    r, g, b = col.to_rgb_tuple()
    return Color(r / 255.0, g / 255.0, b / 255.0, alpha=alpha)


def _sanitize_pdf_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name.strip())
    return cleaned or "SpotInk"


def _has_image_filters(node: GIRNode) -> bool:
    return (
        abs(node.brightness - 1.0) > 1e-4
        or abs(node.contrast - 1.0) > 1e-4
        or node.grayscale
        or node.blur_mm > 0.0
        or node.clip_radius_mm > 0.0
    )


def _draw_crop_marks(c: rl_canvas.Canvas, trim_x: float, trim_y: float, trim_w: float, trim_h: float) -> None:
    mark_len = mm_to_pt(4.0)
    offset = mm_to_pt(2.0)
    c.saveState()
    c.setStrokeColor(CMYKColor(0, 0, 0, 1))
    c.setLineWidth(0.35)
    corners = [
        (trim_x, trim_y, -1, -1),
        (trim_x + trim_w, trim_y, 1, -1),
        (trim_x, trim_y + trim_h, -1, 1),
        (trim_x + trim_w, trim_y + trim_h, 1, 1),
    ]
    for cx, cy, dx, dy in corners:
        c.line(cx + dx * offset, cy, cx + dx * (offset + mark_len), cy)
        c.line(cx, cy + dy * offset, cx, cy + dy * (offset + mark_len))
    c.restoreState()


_PDF_BLEND_MODES = {
    "multiply": "Multiply",
    "screen": "Screen",
    "overlay": "Overlay",
    "darken": "Darken",
    "lighten": "Lighten",
}


def _blurred_shadow(c, node, color, opacity, x, top, width, height):
    """Blur only the shadow at up to 300 ppi, keeping the foreground vector."""
    import math

    radius = mm_to_pt(node.radius_mm)
    if node.kind == "circle":
        x, top = x - radius, top + radius
        width = height = 2 * radius
    if width <= 0 or height <= 0:
        return
    sigma = mm_to_pt(node.shadow.blur_mm) / 2
    pad = 4 * sigma
    outer_w, outer_h = width + 2 * pad, height + 2 * pad
    scale = min(300 / 72, 4096 / max(outer_w, outer_h))
    size = (math.ceil(outer_w * scale), math.ceil(outer_h * scale))
    mask = Image.new("L", size)
    draw = ImageDraw.Draw(mask)
    bounds = (pad * scale, pad * scale, (pad + width) * scale, (pad + height) * scale)
    alpha = round(255 * min(1, max(0, color.alpha * opacity)))
    if node.kind == "rect":
        draw.rounded_rectangle(bounds, radius=radius * scale, fill=alpha)
    else:
        draw.ellipse(bounds, fill=alpha)
    shadow = Image.new("RGB", size, color.to_rgb_tuple())
    shadow.putalpha(mask.filter(ImageFilter.GaussianBlur(sigma * scale)))
    c.setFillAlpha(1)
    c.drawImage(ImageReader(shadow), x - pad, top - height - pad, outer_w, outer_h, mask="auto")


def _draw_node_pdf(
    c: rl_canvas.Canvas,
    node: GIRNode,
    base_dir: str,
    trim_origin_x: float,
    trim_top_y: float,
    parent_opacity: float,
    font_policy: str,
    plates: Optional[Dict[str, GIRPlate]] = None,
    alpha_shadings: Optional[List[str]] = None,
    plate_ink: Optional[str] = None,
    plate_overprint: bool = False,
    spot_registry: Optional[Dict[str, Tuple[float, float, float, float]]] = None,
    spot_ops: Optional[List[str]] = None,
    blend_registry: Optional[set] = None,
) -> None:
    if not node.visible:
        return
    eff_op = max(0.0, min(1.0, parent_opacity * node.opacity))

    if plates and node.plate in plates:
        plate = plates[node.plate]
        plate_ink = plate.ink_name
        plate_overprint = node.overprint or plate.overprint

    # Track spot inks for PDF /Separation colour spaces
    if spot_registry is not None:
        if plate_ink:
            cmyk = (0.0, 1.0, 0.0, 0.0)
            if node.stroke and not node.stroke.is_none:
                cmyk = _color_to_cmyk_01(node.stroke)
            elif node.fill and not node.fill.is_none:
                cmyk = _color_to_cmyk_01(node.fill)
            spot_registry.setdefault(plate_ink, cmyk)
        for col in (None if node.fill_gradient else node.fill, node.stroke):
            spot_n = getattr(col, "ink_name", None) or getattr(col, "name", None)
            if col and col.space == "spot" and spot_n:
                spot_registry.setdefault(spot_n, _color_to_cmyk_01(col))

    x_pt = trim_origin_x + mm_to_pt(node.x_mm)
    y_top_pt = trim_top_y - mm_to_pt(node.y_mm)
    w_pt = mm_to_pt(node.w_mm)
    h_pt = mm_to_pt(node.h_mm)

    # Determine effective spot ink from @plate or node's spot() colour
    eff_spot_ink = plate_ink
    if not eff_spot_ink:
        if node.stroke and node.stroke.space == "spot" and getattr(node.stroke, "ink_name", None):
            eff_spot_ink = node.stroke.ink_name
        elif not node.fill_gradient and node.fill and node.fill.space == "spot" and getattr(node.fill, "ink_name", None):
            eff_spot_ink = node.fill.ink_name
    eff_overprint = plate_overprint or node.overprint

    # Emit true PDF /Separation + Overprint vector operators inline to preserve layer z-order
    if eff_spot_ink and spot_ops is not None and node.kind in ("rect", "line", "circle", "ellipse"):
        plate_ink = eff_spot_ink
        plate_overprint = eff_overprint
        cs_name = f"/CS_Spot_{_sanitize_pdf_name(plate_ink)}"
        lw = mm_to_pt(node.stroke_width_mm or 0.25)
        op_cmd = "/GS_OP gs " if plate_overprint else ""
        has_fill = node.fill is not None and not node.fill.is_none
        has_stroke = node.stroke is not None and not node.stroke.is_none
        if node.kind == "line":
            x2 = trim_origin_x + mm_to_pt(node.to_x_mm)
            y2 = trim_top_y - mm_to_pt(node.to_y_mm)
            geom_op = f"{x_pt:.3f} {y_top_pt:.3f} m {x2:.3f} {y2:.3f} l"
            paint = "S"
        elif node.kind == "circle":
            r = mm_to_pt(node.radius_mm)
            k = 0.5522847498 * r
            cx, cy = x_pt, y_top_pt
            geom_op = (
                f"{cx + r:.3f} {cy:.3f} m "
                f"{cx + r:.3f} {cy + k:.3f} {cx + k:.3f} {cy + r:.3f} {cx:.3f} {cy + r:.3f} c "
                f"{cx - k:.3f} {cy + r:.3f} {cx - r:.3f} {cy + k:.3f} {cx - r:.3f} {cy:.3f} c "
                f"{cx - r:.3f} {cy - k:.3f} {cx - k:.3f} {cy - r:.3f} {cx:.3f} {cy - r:.3f} c "
                f"{cx + k:.3f} {cy - r:.3f} {cx + r:.3f} {cy - k:.3f} {cx + r:.3f} {cy:.3f} c h"
            )
            paint = "B" if (has_fill and has_stroke) else ("f" if has_fill else "S")
        elif node.kind == "ellipse":
            rx, ry = w_pt / 2.0, h_pt / 2.0
            kx, ky = 0.5522847498 * rx, 0.5522847498 * ry
            cx, cy = x_pt + rx, y_top_pt - ry
            geom_op = (
                f"{cx + rx:.3f} {cy:.3f} m "
                f"{cx + rx:.3f} {cy + ky:.3f} {cx + kx:.3f} {cy + ry:.3f} {cx:.3f} {cy + ry:.3f} c "
                f"{cx - kx:.3f} {cy + ry:.3f} {cx - rx:.3f} {cy + ky:.3f} {cx - rx:.3f} {cy:.3f} c "
                f"{cx - rx:.3f} {cy - ky:.3f} {cx - kx:.3f} {cy - ry:.3f} {cx:.3f} {cy - ry:.3f} c "
                f"{cx + kx:.3f} {cy - ry:.3f} {cx + rx:.3f} {cy - ky:.3f} {cx + rx:.3f} {cy:.3f} c h"
            )
            paint = "B" if (has_fill and has_stroke) else ("f" if has_fill else "S")
        else:
            y_bot = y_top_pt - h_pt
            if node.radius_mm > 0:
                outline = c.beginPath()
                outline.roundRect(x_pt, y_bot, w_pt, h_pt, mm_to_pt(node.radius_mm))
                geom_op = outline.getCode()
            else:
                geom_op = f"{x_pt:.3f} {y_bot:.3f} {w_pt:.3f} {h_pt:.3f} re"
            paint = "B" if (has_fill and has_stroke) else ("f" if has_fill else "S")
        dash = ""
        if node.stroke_dasharray:
            pattern = " ".join(f"{mm_to_pt(v):.4f}" for v in node.stroke_dasharray)
            dash = f"[{pattern}] 0 d "
        ink = node.stroke if has_stroke else node.fill
        tint = ink.tint if ink and ink.space == "spot" else 1.0
        op_line = (f"q {op_cmd}{cs_name} CS {tint:g} SCN {cs_name} cs {tint:g} scn "
                   f"{lw:.3f} w {dash}{geom_op} {paint} Q")
        c._code.append(op_line)
        return

    c.saveState()
    if node.blend in _PDF_BLEND_MODES:
        bm_name = _PDF_BLEND_MODES[node.blend]
        c._code.append(f"/GS_BM_{bm_name} gs")
        if blend_registry is not None:
            blend_registry.add(node.blend)
    if abs(node.rotate_deg) > 1e-4:
        if node.kind in ("circle", "path", "line", "group"):
            rcx, rcy = x_pt, y_top_pt
        else:
            rcx = x_pt + w_pt / 2.0
            rcy = y_top_pt - h_pt / 2.0
        c.translate(rcx, rcy)
        c.rotate(-node.rotate_deg)
        c.translate(-rcx, -rcy)
    if hasattr(c, "setFillAlpha"):
        c.setFillAlpha(eff_op)
        c.setStrokeAlpha(eff_op)

    has_fill = node.fill is not None and not node.fill.is_none
    has_stroke = node.stroke is not None and not node.stroke.is_none
    if has_fill and node.fill is not None:
        c.setFillColor(_to_rl_color(node.fill, eff_op))
    if has_stroke and node.stroke is not None:
        c.setStrokeColor(_to_rl_color(node.stroke, eff_op))
        c.setLineWidth(mm_to_pt(node.stroke_width_mm))
        if node.stroke_dasharray:
            c.setDash([mm_to_pt(v) for v in node.stroke_dasharray])
        cap_map = {"butt": 0, "round": 1, "square": 2}
        join_map = {"miter": 0, "round": 1, "bevel": 2}
        c.setLineCap(cap_map.get(node.stroke_linecap, 0))
        c.setLineJoin(join_map.get(node.stroke_linejoin, 0))

    if node.shadow is not None and node.kind in ("rect", "circle", "ellipse"):
        sh = node.shadow
        sc = sh.color if sh.color else GSLColor.rgb(0, 0, 0, 0.25)
        c.saveState()
        c.setFillColor(_to_rl_color(sc, eff_op))
        dx_pt, dy_pt = mm_to_pt(sh.dx_mm), -mm_to_pt(sh.dy_mm)
        if sh.blur_mm > 0:
            _blurred_shadow(c, node, sc, eff_op, x_pt + dx_pt, y_top_pt + dy_pt, w_pt, h_pt)
        elif node.kind == "rect":
            if node.radius_mm > 0:
                c.roundRect(x_pt + dx_pt, y_top_pt - h_pt + dy_pt, w_pt, h_pt, mm_to_pt(node.radius_mm), stroke=0, fill=1)
            else:
                c.rect(x_pt + dx_pt, y_top_pt - h_pt + dy_pt, w_pt, h_pt, stroke=0, fill=1)
        elif node.kind == "circle":
            c.circle(x_pt + dx_pt, y_top_pt + dy_pt, mm_to_pt(node.radius_mm), stroke=0, fill=1)
        elif node.kind == "ellipse":
            c.ellipse(x_pt + dx_pt, y_top_pt - h_pt + dy_pt, x_pt + w_pt + dx_pt, y_top_pt + dy_pt, stroke=0, fill=1)
        c.restoreState()

    def _paint_pdf_gradient(clip_path, bx: float, by: float, bw: float, bh: float) -> None:
        grad = node.fill_gradient
        if grad is None or not grad.stops:
            return
        import math as _math
        stops = sorted(grad.stops, key=lambda s: s[0])
        if bw <= 0 or bh <= 0:
            return
        # ReportLab requires every stop in a shading to use one colour space.
        if any(col.space in ("cmyk", "spot") for _, col in stops):
            colors = [CMYKColor(*_color_to_cmyk_01(col)) for _, col in stops]
        else:
            colors = [_to_rl_color(col) for _, col in stops]
        positions = [max(0.0, min(1.0, float(off))) for off, _ in stops]
        c.saveState()
        c.clipPath(clip_path, stroke=0, fill=0)
        # Use normalized coordinates so non-square frames follow SVG objectBoundingBox.
        c.translate(bx, by)
        c.scale(bw, bh)
        if grad.kind == "radial":
            coords = (0.5, 0.5, 0.0, 0.5, 0.5, 0.5)
        else:
            ang = _math.radians(grad.angle_deg - 90.0)
            dx, dy = _math.cos(ang) / 2, -_math.sin(ang) / 2
            coords = (0.5 - dx, 0.5 - dy, 0.5 + dx, 0.5 + dy)
        alphas = [col.alpha for _, col in stops]
        if len(set(alphas)) > 1 and alpha_shadings is not None:
            from reportlab.pdfbase.pdfdoc import PDFAxialShading, PDFRadialShading
            from reportlab.pdfgen.canvas import _buildColorFunction, _gradientExtendStr
            shading = PDFRadialShading if grad.kind == "radial" else PDFAxialShading
            mask = shading(*coords, ColorSpace="DeviceGray", Extend=_gradientExtendStr(True),
                           Function=_buildColorFunction([(a,) for a in alphas], positions))
            alpha_shadings.append(c._addShading(mask))
            c.setFillAlpha(eff_op)
            c._code.append(f"/GSLAlpha{len(alpha_shadings)} gs")
        else:
            c.setFillAlpha(eff_op * alphas[0])
        if grad.kind == "radial":
            c.radialGradient(0.5, 0.5, 0.5, colors, positions, extend=True)
        else:
            c.linearGradient(*coords, colors, positions, extend=True)
        c.restoreState()

    has_grad = node.fill_gradient is not None and bool(node.fill_gradient.stops)

    if node.kind == "rect":
        y_bot = y_top_pt - h_pt
        if has_grad:
            cp = c.beginPath()
            if node.radius_mm > 0:
                cp.roundRect(x_pt, y_bot, w_pt, h_pt, mm_to_pt(node.radius_mm))
            else:
                cp.rect(x_pt, y_bot, w_pt, h_pt)
            _paint_pdf_gradient(cp, x_pt, y_bot, w_pt, h_pt)
            if has_stroke:
                if node.radius_mm > 0:
                    c.roundRect(x_pt, y_bot, w_pt, h_pt, mm_to_pt(node.radius_mm), stroke=1, fill=0)
                else:
                    c.rect(x_pt, y_bot, w_pt, h_pt, stroke=1, fill=0)
        elif node.radius_mm > 0:
            c.roundRect(x_pt, y_bot, w_pt, h_pt, mm_to_pt(node.radius_mm), stroke=int(has_stroke), fill=int(has_fill))
        else:
            c.rect(x_pt, y_bot, w_pt, h_pt, stroke=int(has_stroke), fill=int(has_fill))
    elif node.kind == "circle":
        r_pt = mm_to_pt(node.radius_mm)
        if has_grad:
            cp = c.beginPath()
            cp.circle(x_pt, y_top_pt, r_pt)
            _paint_pdf_gradient(cp, x_pt - r_pt, y_top_pt - r_pt, 2 * r_pt, 2 * r_pt)
            if has_stroke:
                c.circle(x_pt, y_top_pt, r_pt, stroke=1, fill=0)
        else:
            c.circle(x_pt, y_top_pt, r_pt, stroke=int(has_stroke), fill=int(has_fill))
    elif node.kind == "ellipse":
        y_bot = y_top_pt - h_pt
        if has_grad:
            cp = c.beginPath()
            cp.ellipse(x_pt, y_bot, w_pt, h_pt)
            _paint_pdf_gradient(cp, x_pt, y_bot, w_pt, h_pt)
            if has_stroke:
                c.ellipse(x_pt, y_bot, x_pt + w_pt, y_top_pt, stroke=1, fill=0)
        else:
            c.ellipse(x_pt, y_bot, x_pt + w_pt, y_top_pt, stroke=int(has_stroke), fill=int(has_fill))
    elif node.kind == "line":
        if has_stroke:
            x2 = trim_origin_x + mm_to_pt(node.to_x_mm)
            y2 = trim_top_y - mm_to_pt(node.to_y_mm)
            c.line(x_pt, y_top_pt, x2, y2)
    elif node.kind == "path" and node.path_d:
        tokens = _PATH_TOKEN_RE.findall(node.path_d)
        p = c.beginPath()
        cmd = ""
        cx, cy = 0.0, 0.0
        i = 0

        def px(val: float) -> float:
            return x_pt + mm_to_pt(val)

        def py(val: float) -> float:
            return y_top_pt - mm_to_pt(val)

        while i < len(tokens):
            t = tokens[i]
            if t.isalpha():
                cmd = t
                i += 1
                if cmd in ("Z", "z"):
                    p.close()
                continue
            if cmd == "M":
                cx, cy = float(tokens[i]), float(tokens[i + 1])
                p.moveTo(px(cx), py(cy))
                i += 2
            elif cmd == "m":
                cx += float(tokens[i]); cy += float(tokens[i + 1])
                p.moveTo(px(cx), py(cy))
                i += 2
            elif cmd == "L":
                cx, cy = float(tokens[i]), float(tokens[i + 1])
                p.lineTo(px(cx), py(cy))
                i += 2
            elif cmd == "l":
                cx += float(tokens[i]); cy += float(tokens[i + 1])
                p.lineTo(px(cx), py(cy))
                i += 2
            elif cmd == "H":
                cx = float(tokens[i]); p.lineTo(px(cx), py(cy)); i += 1
            elif cmd == "h":
                cx += float(tokens[i]); p.lineTo(px(cx), py(cy)); i += 1
            elif cmd == "V":
                cy = float(tokens[i]); p.lineTo(px(cx), py(cy)); i += 1
            elif cmd == "v":
                cy += float(tokens[i]); p.lineTo(px(cx), py(cy)); i += 1
            elif cmd == "C" and i + 5 < len(tokens):
                x1, y1, x2, y2, x3, y3 = (float(tokens[i + k]) for k in range(6))
                p.curveTo(px(x1), py(y1), px(x2), py(y2), px(x3), py(y3))
                cx, cy = x3, y3
                i += 6
            elif cmd == "Q" and i + 3 < len(tokens):
                qx, qy, ex, ey = (float(tokens[i + k]) for k in range(4))
                c1x = cx + (2.0 / 3.0) * (qx - cx)
                c1y = cy + (2.0 / 3.0) * (qy - cy)
                c2x = ex + (2.0 / 3.0) * (qx - ex)
                c2y = ey + (2.0 / 3.0) * (qy - ey)
                p.curveTo(px(c1x), py(c1y), px(c2x), py(c2y), px(ex), py(ey))
                cx, cy = ex, ey
                i += 4
            else:
                i += 1
        c.drawPath(p, stroke=int(has_stroke), fill=int(has_fill))
    elif node.kind == "qrcode":
        matrix = encode_qr(node.code_value, border=2)
        n = len(matrix)
        c.setFillColor(CMYKColor(0, 0, 0, 0, alpha=eff_op))
        c.rect(x_pt, y_top_pt - h_pt, w_pt, h_pt, stroke=0, fill=1)
        cw = w_pt / n if n else 1.0
        ch = h_pt / n if n else 1.0
        fg_col = _to_rl_color(node.fill, eff_op) if (node.fill and not node.fill.is_none) else CMYKColor(0, 0, 0, 1, alpha=eff_op)
        c.setFillColor(fg_col)
        for r, row in enumerate(matrix):
            for col_i, dark in enumerate(row):
                if dark:
                    c.rect(x_pt + col_i * cw, y_top_pt - (r + 1) * ch, cw, ch, stroke=0, fill=1)
    elif node.kind == "barcode":
        mods = encode_code128(node.code_value)
        n = len(mods)
        c.setFillColor(CMYKColor(0, 0, 0, 0, alpha=eff_op))
        c.rect(x_pt, y_top_pt - h_pt, w_pt, h_pt, stroke=0, fill=1)
        mw = w_pt / n if n else 1.0
        fg_col = _to_rl_color(node.fill, eff_op) if (node.fill and not node.fill.is_none) else CMYKColor(0, 0, 0, 1, alpha=eff_op)
        c.setFillColor(fg_col)
        i = 0
        while i < n:
            if mods[i]:
                start = i
                while i < n and mods[i]:
                    i += 1
                c.rect(x_pt + start * mw, y_top_pt - h_pt, (i - start) * mw, h_pt, stroke=0, fill=1)
            else:
                i += 1
    elif node.kind == "image" and node.src:
        base_resolved = Path(base_dir).resolve()
        img_path = (base_resolved / node.src).resolve()
        if not img_path.is_relative_to(base_resolved):
            raise GSLError(
                [Diagnostic("GSL-PDF-002", "error", f"Image path escapes project directory: '{node.src}'", node.source_span, node.id)],
                ExitCode.IO_OR_SECURITY_ERROR,
            )
        if img_path.exists():
            if _has_image_filters(node):
                with Image.open(img_path) as im:
                    # Process at 150 ppi for crisp non-destructive filter parity in PDF
                    ppi = 150.0
                    tw = max(1, int(round(node.w_mm * ppi / 25.4)))
                    th = max(1, int(round(node.h_mm * ppi / 25.4)))
                    fitted = _crop_and_resize(im.convert("RGBA"), tw, th, node.fit, node.crop_anchor)
                    fitted = _apply_image_adjustments(fitted, node, ppi)
                    buf = BytesIO()
                    fitted.save(buf, format="PNG")
                    buf.seek(0)
                    c.drawImage(
                        ImageReader(buf),
                        x_pt,
                        y_top_pt - h_pt,
                        width=w_pt,
                        height=h_pt,
                        mask="auto",
                    )
            else:
                c.drawImage(
                    ImageReader(str(img_path)),
                    x_pt,
                    y_top_pt - h_pt,
                    width=w_pt,
                    height=h_pt,
                    preserveAspectRatio=(node.fit != "fill"),
                    anchor="c",
                    mask="auto",
                )
    elif node.kind == "text" and shaped(node):
        if node.overflow == "clip" and w_pt > 0 and h_pt > 0:
            clip = c.beginPath()
            clip.rect(x_pt, y_top_pt - h_pt, w_pt, h_pt)
            c.clipPath(clip, stroke=0, fill=0)
        path = c.beginPath()
        commands = dict(M=path.moveTo, L=path.lineTo, C=path.curveTo, Z=path.close)
        for op, points in outlines(node):
            commands[op](*(x_pt + v if j % 2 == 0 else y_top_pt - v for j, v in enumerate(points)))
        c.drawPath(path, fill=1, stroke=0, fillMode=1)
    elif node.kind == "text":
        if font_policy == "embed-required" and node.font_is_fallback and not node.resolved_font_path:
            raise GSLError(
                [Diagnostic("GSL-PDF-001", "error", f"Font '{node.font_family}' unavailable under font-policy: embed-required", node.source_span, node.id)],
                ExitCode.RESOURCE_ERROR,
            )
        rl_font = _ensure_font(node.resolved_font_path)
        if font_policy == "embed-required" and rl_font == "Helvetica":
            raise GSLError(
                [Diagnostic("GSL-PDF-001", "error", f"Could not embed TrueType font for '{node.font_family}' under font-policy: embed-required", node.source_span, node.id)],
                ExitCode.RESOURCE_ERROR,
            )
        if node.overflow == "clip" and w_pt > 0 and h_pt > 0:
            cp = c.beginPath()
            cp.rect(x_pt, y_top_pt - h_pt, w_pt, h_pt)
            c.clipPath(cp, stroke=0, fill=0)
        c.setFont(rl_font, node.font_size_pt)
        line_step = node.font_size_pt * node.line_height
        cur_y = y_top_pt - node.font_size_pt * 0.85
        ls_pt = node.letter_spacing_pt if abs(node.letter_spacing_pt) > 0.05 else 0.0
        for ln in (node.wrapped_lines or [node.content]):
            str_w = pdfmetrics.stringWidth(ln, rl_font, node.font_size_pt) + max(0, len(ln) - 1) * ls_pt
            if node.text_align == "center" and w_pt > 0:
                draw_x = x_pt + (w_pt - str_w) / 2.0
            elif node.text_align == "right" and w_pt > 0:
                draw_x = x_pt + w_pt - str_w
            else:
                draw_x = x_pt
            if ls_pt != 0.0:
                to = c.beginText(draw_x, cur_y)
                to.setFont(rl_font, node.font_size_pt)
                to.setCharSpace(ls_pt)
                to.textOut(ln)
                c.drawText(to)
            elif node.text_align == "center" and w_pt > 0:
                c.drawCentredString(x_pt + w_pt / 2.0, cur_y, ln)
            elif node.text_align == "right" and w_pt > 0:
                c.drawRightString(x_pt + w_pt, cur_y, ln)
            else:
                c.drawString(x_pt, cur_y, ln)
            if node.text_decoration in ("underline", "line-through"):
                ly = cur_y - node.font_size_pt * 0.12 if node.text_decoration == "underline" else cur_y + node.font_size_pt * 0.3
                c.setLineWidth(max(0.4, node.font_size_pt * 0.05))
                if node.fill and not node.fill.is_none:
                    c.setStrokeColor(_to_rl_color(node.fill, eff_op))
                c.line(draw_x, ly, draw_x + str_w, ly)
            cur_y -= line_step
    elif node.kind == "group":
        for ch in node.children:
            _draw_node_pdf(
                c, ch, base_dir, x_pt, y_top_pt, eff_op, font_policy,
                plates=plates, alpha_shadings=alpha_shadings,
                plate_ink=plate_ink, plate_overprint=plate_overprint,
                spot_registry=spot_registry, spot_ops=spot_ops,
                blend_registry=blend_registry,
            )

    c.restoreState()


def _attach_pdfx4_output_intent(writer: PdfWriter, icc_path: Optional[Path] = None) -> None:
    """Stamp ISO 15930-7 PDF/X-4 OutputIntent with embedded CMYK ICC profile & metadata."""
    from ..icc import profile
    profile_file = icc_path or DEFAULT_CMYK_ICC
    description = profile(profile_file)
    icc_bytes = profile_file.read_bytes()
    icc_stream = DecodedStreamObject()
    icc_stream.set_data(icc_bytes)
    icc_stream[NameObject("/N")] = NumberObject(4)
    icc_stream[NameObject("/Alternate")] = NameObject("/DeviceCMYK")
    icc_ref = writer._add_object(icc_stream)

    intent = DictionaryObject({
        NameObject("/Type"): NameObject("/OutputIntent"),
        NameObject("/S"): NameObject("/GTS_PDFX"),
        NameObject("/OutputConditionIdentifier"): TextStringObject(description),
        NameObject("/OutputCondition"): TextStringObject(description),
        NameObject("/RegistryName"): TextStringObject("http://www.color.org"),
        NameObject("/Info"): TextStringObject("GSL Print-Native PDF/X-4 OutputIntent"),
        NameObject("/DestOutputProfile"): icc_ref,
    })
    intent_ref = writer._add_object(intent)
    writer._root_object[NameObject("/OutputIntents")] = ArrayObject([intent_ref])
    writer.add_metadata({
        "/GTS_PDFXVersion": "PDF/X-4",
        "/Trapped": "False",
    })
    xmp_xml = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" '
        'xmlns:pdfxid="http://www.npes.org/pdfx/ns/id/" '
        'xmlns:pdf="http://ns.adobe.com/pdf/1.3/">'
        '<pdfxid:GTS_PDFXVersion>PDF/X-4</pdfxid:GTS_PDFXVersion>'
        '<pdf:Trapped>False</pdf:Trapped>'
        '</rdf:Description>'
        '</rdf:RDF>'
        '</x:xmpmeta>'
        '<?xpacket end="w"?>'
    ).encode("utf-8")
    xmp_stream = DecodedStreamObject()
    xmp_stream.set_data(xmp_xml)
    xmp_stream[NameObject("/Type")] = NameObject("/Metadata")
    xmp_stream[NameObject("/Subtype")] = NameObject("/XML")
    writer._root_object[NameObject("/Metadata")] = writer._add_object(xmp_stream)


def _attach_gradient_masks(writer: PdfWriter, page, names: List[str]) -> None:
    """Use the matching grey shading as a vector luminosity mask in unit coordinates."""
    if not names:
        return
    resources = page["/Resources"]
    if "/ExtGState" not in resources:
        resources[NameObject("/ExtGState")] = DictionaryObject()
    for index, name in enumerate(names, 1):
        form = DecodedStreamObject()
        form.set_data(b"/Alpha sh")
        form.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject([NumberObject(i) for i in (0, 0, 1, 1)]),
            NameObject("/Group"): DictionaryObject({
                NameObject("/S"): NameObject("/Transparency"),
                NameObject("/CS"): NameObject("/DeviceGray"),
                NameObject("/I"): BooleanObject(True),
            }),
            NameObject("/Resources"): DictionaryObject({
                NameObject("/Shading"): DictionaryObject({
                    NameObject("/Alpha"): resources["/Shading"].raw_get("/" + name)
                })
            }),
        })
        resources["/ExtGState"][NameObject(f"/GSLAlpha{index}")] = DictionaryObject({
            NameObject("/SMask"): DictionaryObject({
                NameObject("/S"): NameObject("/Luminosity"),
                NameObject("/G"): writer._add_object(form),
            })
        })


def _attach_spot_separations(
    writer: PdfWriter,
    page_obj,
    spot_registry: Dict[str, Tuple[float, float, float, float]],
    spot_ops: List[str],
    blend_registry: Optional[set] = None,
) -> None:
    """Inject true PDF /Separation colour spaces, /GS_OP overprint state, /GS_BM_* blend modes, and vector spot ops."""
    if not spot_registry and not spot_ops and not blend_registry:
        return

    resources = page_obj.get("/Resources")
    if resources is None:
        resources = DictionaryObject()
        page_obj[NameObject("/Resources")] = resources
    else:
        resources = resources.get_object()

    cs_dict = resources.get("/ColorSpace")
    if cs_dict is None:
        cs_dict = DictionaryObject()
        resources[NameObject("/ColorSpace")] = cs_dict
    else:
        cs_dict = cs_dict.get_object()

    for ink_name, (cv, mv, yv, kv) in spot_registry.items():
        safe_key = f"/CS_Spot_{_sanitize_pdf_name(ink_name)}"
        tint_fn = DictionaryObject({
            NameObject("/FunctionType"): NumberObject(2),
            NameObject("/Domain"): ArrayObject([FloatObject(0.0), FloatObject(1.0)]),
            NameObject("/C0"): ArrayObject([FloatObject(0.0), FloatObject(0.0), FloatObject(0.0), FloatObject(0.0)]),
            NameObject("/C1"): ArrayObject([FloatObject(cv), FloatObject(mv), FloatObject(yv), FloatObject(kv)]),
            NameObject("/N"): FloatObject(1.0),
        })
        sep_cs = ArrayObject([
            NameObject("/Separation"),
            NameObject(f"/{_sanitize_pdf_name(ink_name)}"),
            NameObject("/DeviceCMYK"),
            tint_fn,
        ])
        cs_dict[NameObject(safe_key)] = writer._add_object(sep_cs)

    extg = resources.get("/ExtGState")
    if extg is None:
        extg = DictionaryObject()
        resources[NameObject("/ExtGState")] = extg
    else:
        extg = extg.get_object()

    if spot_registry or spot_ops:
        gs_op = DictionaryObject({
            NameObject("/Type"): NameObject("/ExtGState"),
            NameObject("/OP"): BooleanObject(True),
            NameObject("/op"): BooleanObject(True),
            NameObject("/OPM"): NumberObject(1),
        })
        extg[NameObject("/GS_OP")] = writer._add_object(gs_op)

    for mode in sorted(blend_registry or ()):
        if mode in _PDF_BLEND_MODES:
            bm_name = _PDF_BLEND_MODES[mode]
            gs_bm = DictionaryObject({
                NameObject("/Type"): NameObject("/ExtGState"),
                NameObject("/BM"): NameObject(f"/{bm_name}"),
            })
            extg[NameObject(f"/GS_BM_{bm_name}")] = writer._add_object(gs_bm)

    if spot_ops:
        extra_stream = DecodedStreamObject()
        extra_stream.set_data(("\n" + "\n".join(spot_ops) + "\n").encode("ascii"))
        extra_ref = writer._add_object(extra_stream)
        existing = page_obj.get("/Contents")
        if isinstance(existing, ArrayObject):
            existing.append(extra_ref)
        elif existing is not None:
            page_obj[NameObject("/Contents")] = ArrayObject([existing, extra_ref])
        else:
            page_obj[NameObject("/Contents")] = extra_ref


def export_pdf(
    gir: GIRDocument,
    out_path: str | Path,
    include_bleed: bool = True,
    crop_marks: Optional[bool] = None,
    validator: Optional[str] = None,
) -> Path:
    from ..icc import output_profile
    from ..preflight import enforce_output
    icc_path, _ = output_profile(gir)
    enforce_output(gir)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_fh = tempfile.NamedTemporaryFile(dir=out.parent, prefix=".gsl_", suffix=".tmp.pdf", delete=False)
    tmp_out = Path(tmp_fh.name)
    tmp_fh.close()

    try:
        press_prof = gir.outputs.get("press") or (next(iter(gir.outputs.values())) if gir.outputs else None)
        use_crop_marks = crop_marks if crop_marks is not None else (press_prof.crop_marks if press_prof else False)
        font_policy = press_prof.font_policy if press_prof else "allow-fallback"

        margin_mm = 8.0 if use_crop_marks else 0.0
        c = rl_canvas.Canvas(str(tmp_out), pdfVersion=(1, 4))
        c.setTitle(gir.id)
        c.setAuthor("GSL Compiler v0.5")

        page_box_specs = []
        page_spot_data = []

        for page in gir.pages:
            bleed = page.bleed_mm if include_bleed else 0.0
            pad_mm = bleed + margin_mm
            media_w_pt = mm_to_pt(page.trim_box.w_mm + 2 * pad_mm)
            media_h_pt = mm_to_pt(page.trim_box.h_mm + 2 * pad_mm)
            c.setPageSize((media_w_pt, media_h_pt))

            trim_x = mm_to_pt(pad_mm)
            trim_y = mm_to_pt(pad_mm)
            trim_w = mm_to_pt(page.trim_box.w_mm)
            trim_h = mm_to_pt(page.trim_box.h_mm)
            trim_top_y = trim_y + trim_h

            bleed_x = mm_to_pt(margin_mm)
            bleed_y = mm_to_pt(margin_mm)
            bleed_w = mm_to_pt(page.trim_box.w_mm + 2 * bleed)
            bleed_h = mm_to_pt(page.trim_box.h_mm + 2 * bleed)

            spot_registry: Dict[str, Tuple[float, float, float, float]] = {}
            spot_ops: List[str] = []
            blend_registry: set = set()
            alpha_shadings: List[str] = []

            for layer in page.layers:
                if not layer.visible:
                    continue
                is_plate = getattr(layer, "kind", "layer") == "plate" or bool(getattr(layer, "ink_name", None))
                p_ink = layer.ink_name if is_plate else None
                p_op = bool(getattr(layer, "overprint", False)) if is_plate else False
                layer_bm = _PDF_BLEND_MODES.get(getattr(layer, "blend", "normal"))
                if layer_bm:
                    c.saveState()
                    c._code.append(f"/GS_BM_{layer_bm} gs")
                    blend_registry.add(layer.blend)
                for node in layer.nodes:
                    _draw_node_pdf(
                        c, node, gir.base_dir, trim_x, trim_top_y, layer.opacity, font_policy,
                        plates=gir.plates, alpha_shadings=alpha_shadings,
                        plate_ink=p_ink, plate_overprint=p_op,
                        spot_registry=spot_registry, spot_ops=spot_ops,
                        blend_registry=blend_registry,
                    )
                if layer_bm:
                    c.restoreState()

            if use_crop_marks:
                _draw_crop_marks(c, trim_x, trim_y, trim_w, trim_h)

            page_box_specs.append(
                (
                    (trim_x, trim_y, trim_x + trim_w, trim_y + trim_h),
                    (bleed_x, bleed_y, bleed_x + bleed_w, bleed_y + bleed_h),
                )
            )
            page_spot_data.append((spot_registry, spot_ops, blend_registry, alpha_shadings))
            c.showPage()

        c.save()

        # Stamp TrimBox, BleedBox, PDF/X-4 OutputIntent, /Separation spot plates, and /BM blend modes via pypdf
        reader = PdfReader(str(tmp_out))
        writer = PdfWriter()
        writer.pdf_header = reader.pdf_header
        for p, (trim_rect, bleed_rect), (s_reg, s_ops, b_reg, alpha_shadings) in zip(reader.pages, page_box_specs, page_spot_data):
            p[NameObject("/TrimBox")] = ArrayObject([FloatObject(v) for v in trim_rect])
            p[NameObject("/BleedBox")] = ArrayObject([FloatObject(v) for v in bleed_rect])
            added_page = writer.add_page(p)
            _attach_spot_separations(writer, added_page, s_reg, s_ops, blend_registry=b_reg)
            _attach_gradient_masks(writer, added_page, alpha_shadings)

        _attach_pdfx4_output_intent(writer, icc_path=icc_path)

        # Stage on the destination filesystem so rejection leaves prior artwork intact.
        with tempfile.TemporaryDirectory(dir=out.parent) as stage:
            candidate = Path(stage) / "output.pdf"
            with candidate.open("wb") as fh:
                writer.write(fh)
            if validator:
                import subprocess
                try:
                    subprocess.run([validator, str(candidate.resolve())], check=True, timeout=120)
                except (OSError, subprocess.SubprocessError) as exc:
                    raise GSLError([Diagnostic("GSL-PDF-VALIDATION", "error", str(exc))],
                                   ExitCode.PREFLIGHT_FAILURE) from exc
            candidate.replace(out)
    finally:
        tmp_out.unlink(missing_ok=True)
    return out
