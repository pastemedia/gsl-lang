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

from .image_layout import placement
from ..typography import shaped, outlines

import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
from dataclasses import replace
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, FloatObject, NameObject
from .pdf_resources import PageResources, _PDF_BLEND_MODES, _sanitize_pdf_name, _attach_pdfx4_output_intent
from reportlab.lib.colors import CMYKColor, Color
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas

from ..display import display_list, rotation_center
from ..barcodes import symbol_rects
from ..color import GSLColor
from ..diagnostics import Diagnostic, ExitCode, GSLError
from ..gir import GIRDocument, GIRNode, GIRPage, GIRPlate
from ..units import mm_to_pt
from .raster_exporter import _apply_image_adjustments, _crop_and_resize, _PATH_TOKEN_RE

_REGISTERED_FONTS: Dict[str, str] = {}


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
    if col.space == "spot" and len(col.channels) == 4:
        return tuple(v * col.tint / 100.0 for v in col.channels)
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
    blend_registry: Optional[set] = None,
) -> None:
    if not node.visible:
        return
    eff_op = max(0.0, min(1.0, parent_opacity * node.opacity))

    if plates and node.plate in plates:
        plate = plates[node.plate]
        plate_ink = plate.ink_name
        plate_overprint = node.overprint or plate.overprint

    x_pt = trim_origin_x + mm_to_pt(node.x_mm)
    y_top_pt = trim_top_y - mm_to_pt(node.y_mm)
    w_pt = mm_to_pt(node.w_mm)
    h_pt = mm_to_pt(node.h_mm)

    c.saveState()
    if node.blend in _PDF_BLEND_MODES:
        bm_name = _PDF_BLEND_MODES[node.blend]
        c._code.append(f"/GS_BM_{bm_name} gs")
        if blend_registry is not None:
            blend_registry.add(node.blend)
    if abs(node.rotate_deg) > 1e-4:
        cx, cy = rotation_center(node)
        rcx, rcy = trim_origin_x + mm_to_pt(cx), trim_top_y - mm_to_pt(cy)
        c.translate(rcx, rcy)
        c.rotate(-node.rotate_deg)
        c.translate(-rcx, -rcy)
    if hasattr(c, "setFillAlpha"):
        c.setFillAlpha(eff_op)
        c.setStrokeAlpha(eff_op)

    has_fill = node.fill is not None and not node.fill.is_none
    has_stroke = node.stroke is not None and not node.stroke.is_none
    def paint(col, stroke=False):
        setter = c.setStrokeColor if stroke else c.setFillColor
        ink = plate_ink or (col.ink_name if col.space == "spot" else None)
        if not ink or spot_registry is None:
            setter(_to_rl_color(col, eff_op))
            return
        full = replace(col, tint=1.) if col.space == "spot" else col
        spot_registry.setdefault(ink, _color_to_cmyk_01(full))
        tint = col.tint if col.space == "spot" else 1.
        (c.setStrokeAlpha if stroke else c.setFillAlpha)(eff_op * col.alpha)
        select, apply = ("CS", "SCN") if stroke else ("cs", "scn")
        c._code.append(f"/CS_Spot_{_sanitize_pdf_name(ink)} {select} {tint:g} {apply}")

    if plate_overprint or node.overprint:
        c._code.append("/GS_OP gs")
    if has_fill and not node.fill_gradient:
        paint(node.fill)
    if has_stroke:
        paint(node.stroke, stroke=True)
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
    elif node.kind in ("qrcode", "barcode"):
        c.setFillColor(CMYKColor(0, 0, 0, 0, alpha=eff_op))
        c.rect(x_pt, y_top_pt - h_pt, w_pt, h_pt, stroke=0, fill=1)
        paint(node.fill if has_fill else GSLColor.cmyk(0, 0, 0, 100))
        for x, y, w, h in symbol_rects(node.kind, node.code_value, w_pt, h_pt):
            c.rect(x_pt + x, y_top_pt - y - h, w, h, stroke=0, fill=1)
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
                reader = ImageReader(str(img_path))
                left, top, dw, dh = placement(reader.getSize(), w_pt, h_pt, node.fit, node.crop_anchor)
                if node.fit == "cover":
                    frame = c.beginPath()
                    frame.rect(x_pt, y_top_pt - h_pt, w_pt, h_pt)
                    c.clipPath(frame, stroke=0, fill=0)
                c.drawImage(reader, x_pt + left, y_top_pt - top - dh, width=dw, height=dh, mask="auto")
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
                    paint(node.fill, stroke=True)
                c.line(draw_x, ly, draw_x + str_w, ly)
            cur_y -= line_step
    elif node.kind == "group":
        for ch in node.children:
            _draw_node_pdf(
                c, ch, base_dir, x_pt, y_top_pt, eff_op, font_policy,
                plates=plates, alpha_shadings=alpha_shadings,
                plate_ink=plate_ink, plate_overprint=plate_overprint,
                spot_registry=spot_registry,
                blend_registry=blend_registry,
            )

    c.restoreState()


def draw_page(c, gir, page, trim_x, trim_top_y, font_policy, resources):
    """Standalone pages and imposed placements use the same paints and resources."""
    for layer in display_list(page):
        c.saveState()
        mode = _PDF_BLEND_MODES.get(layer.blend)
        if mode:
            c._code.append(f"/GS_BM_{mode} gs")
            resources.blends.add(layer.blend)
        for node in layer.nodes:
            _draw_node_pdf(c, node, gir.base_dir, trim_x, trim_top_y, layer.opacity, font_policy,
                           plates=gir.plates, alpha_shadings=resources.masks,
                           spot_registry=resources.inks, blend_registry=resources.blends)
        c.restoreState()


def export_pdf(
    gir: GIRDocument,
    out_path: str | Path,
    include_bleed: bool = True,
    crop_marks: Optional[bool] = None,
    validator: Optional[str] = None,
) -> Path:
    from ..icc import output_profile
    from ..preflight import enforce_output
    gir.page_at(0)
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

            resources = PageResources()
            draw_page(c, gir, page, trim_x, trim_top_y, font_policy, resources)

            if use_crop_marks:
                _draw_crop_marks(c, trim_x, trim_y, trim_w, trim_h)

            page_box_specs.append(
                (
                    (trim_x, trim_y, trim_x + trim_w, trim_y + trim_h),
                    (bleed_x, bleed_y, bleed_x + bleed_w, bleed_y + bleed_h),
                )
            )
            page_spot_data.append(resources)
            c.showPage()

        c.save()

        # Stamp TrimBox, BleedBox, PDF/X-4 OutputIntent, /Separation spot plates, and /BM blend modes via pypdf
        reader = PdfReader(str(tmp_out))
        writer = PdfWriter()
        writer.pdf_header = reader.pdf_header
        for p, (trim_rect, bleed_rect), resources in zip(reader.pages, page_box_specs, page_spot_data):
            p[NameObject("/TrimBox")] = ArrayObject([FloatObject(v) for v in trim_rect])
            p[NameObject("/BleedBox")] = ArrayObject([FloatObject(v) for v in bleed_rect])
            added_page = writer.add_page(p)
            resources.attach(writer, added_page)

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
