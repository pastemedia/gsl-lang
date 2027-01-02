"""Native CPU raster renderer for GSL GIR v0.2+ (PNG, JPEG, TIFF).

Supports:
  - Non-destructive image adjustments & rounded masks
  - Linear & radial gradients (NumPy)
  - Drop shadows (Gaussian blur)
  - Blend modes (normal, multiply, screen, overlay, darken, lighten)
  - Cubic (C/c) & quadratic (Q/q) Bezier path curves
  - Vector QR Code & Code 128B barcode rendering
  - HarfBuzz / FriBidi (libraqm) complex-script shaping & text decoration
"""

from __future__ import annotations

from ..typography import shaped, raster

import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, features as pil_features

_HAS_RAQM = bool(pil_features.check("raqm"))

from ..barcodes import symbol_rects
from ..diagnostics import Diagnostic, ExitCode, GSLError
from ..preflight import check_page_codes, validate_resolution
from ..gir import GIRDocument, GIRGradient, GIRNode, GIRPage
from ..units import Length, mm_to_px_float, page_pixel_dimensions


def _crop_and_resize(im: Image.Image, target_w: int, target_h: int, fit: str, anchor: str) -> Image.Image:
    src_w, src_h = im.size
    if target_w <= 0 or target_h <= 0:
        return im
    if fit == "fill":
        return im.resize((target_w, target_h), Image.Resampling.LANCZOS)

    src_ratio = src_w / src_h
    tgt_ratio = target_w / target_h

    if fit == "cover":
        if src_ratio > tgt_ratio:
            new_h = target_h
            new_w = max(1, int(round(target_h * src_ratio)))
        else:
            new_w = target_w
            new_h = max(1, int(round(target_w / src_ratio)))
        resized = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
        left = 0 if "left" in anchor else (new_w - target_w if "right" in anchor else (new_w - target_w) // 2)
        top = 0 if "top" in anchor else (new_h - target_h if "bottom" in anchor else (new_h - target_h) // 2)
        return resized.crop((left, top, left + target_w, top + target_h))

    if src_ratio > tgt_ratio:
        new_w = target_w
        new_h = max(1, int(round(target_w / src_ratio)))
    else:
        new_h = target_h
        new_w = max(1, int(round(target_h * src_ratio)))
    resized = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    canvas.paste(resized, ((target_w - new_w) // 2, (target_h - new_h) // 2))
    return canvas


def _apply_image_adjustments(im: Image.Image, node: GIRNode, ppi: float) -> Image.Image:
    """Non-destructive raster effect pipeline (grayscale, brightness, contrast, blur, rounded mask)."""
    out = im.convert("RGBA")
    alpha = out.getchannel("A")
    rgb = out.convert("RGB")

    if node.grayscale:
        rgb = ImageOps.grayscale(rgb).convert("RGB")
    if abs(node.brightness - 1.0) > 1e-4:
        rgb = ImageEnhance.Brightness(rgb).enhance(node.brightness)
    if abs(node.contrast - 1.0) > 1e-4:
        rgb = ImageEnhance.Contrast(rgb).enhance(node.contrast)
    if node.blur_mm > 0:
        rad_px = max(0.5, mm_to_px_float(node.blur_mm, ppi))
        rgb = rgb.filter(ImageFilter.GaussianBlur(radius=rad_px))

    out = rgb.convert("RGBA")
    out.putalpha(alpha)

    if node.clip_radius_mm > 0:
        r_px = mm_to_px_float(node.clip_radius_mm, ppi)
        mask = Image.new("L", out.size, 0)
        md = ImageDraw.Draw(mask)
        md.rounded_rectangle([0, 0, out.size[0] - 1, out.size[1] - 1], radius=r_px, fill=255)
        existing_a = out.getchannel("A")
        combined = Image.composite(existing_a, Image.new("L", out.size, 0), mask)
        out.putalpha(combined)

    return out


_PATH_TOKEN_RE = re.compile(r"[MLHVCQZmlhvcqz]|-?\d+(?:\.\d+)?")


def _parse_simple_polygon_mm(d: str, ox: float, oy: float) -> List[Tuple[float, float]]:
    """Parse SVG path data including M/L/H/V/Z and cubic (C/c) / quadratic (Q/q) Bezier curves."""
    tokens = _PATH_TOKEN_RE.findall(d)
    pts: List[Tuple[float, float]] = []
    cmd = ""
    cx, cy = 0.0, 0.0
    i = 0

    def sample_cubic(p0, p1, p2, p3, steps=16):
        for s in range(1, steps + 1):
            t = s / steps
            u = 1.0 - t
            x = u**3 * p0[0] + 3 * u**2 * t * p1[0] + 3 * u * t**2 * p2[0] + t**3 * p3[0]
            y = u**3 * p0[1] + 3 * u**2 * t * p1[1] + 3 * u * t**2 * p2[1] + t**3 * p3[1]
            pts.append((ox + x, oy + y))

    def sample_quad(p0, p1, p2, steps=12):
        for s in range(1, steps + 1):
            t = s / steps
            u = 1.0 - t
            x = u**2 * p0[0] + 2 * u * t * p1[0] + t**2 * p2[0]
            y = u**2 * p0[1] + 2 * u * t * p1[1] + t**2 * p2[1]
            pts.append((ox + x, oy + y))

    while i < len(tokens):
        t = tokens[i]
        if t.isalpha():
            cmd = t
            i += 1
            if cmd in ("Z", "z") and pts:
                pts.append(pts[0])
            continue
        if cmd in ("M", "L"):
            cx, cy = float(tokens[i]), float(tokens[i + 1])
            pts.append((ox + cx, oy + cy))
            i += 2
        elif cmd in ("m", "l"):
            cx += float(tokens[i])
            cy += float(tokens[i + 1])
            pts.append((ox + cx, oy + cy))
            i += 2
        elif cmd == "H":
            cx = float(tokens[i])
            pts.append((ox + cx, oy + cy))
            i += 1
        elif cmd == "h":
            cx += float(tokens[i])
            pts.append((ox + cx, oy + cy))
            i += 1
        elif cmd == "V":
            cy = float(tokens[i])
            pts.append((ox + cx, oy + cy))
            i += 1
        elif cmd == "v":
            cy += float(tokens[i])
            pts.append((ox + cx, oy + cy))
            i += 1
        elif cmd == "C" and i + 5 < len(tokens):
            p0 = (cx, cy)
            p1 = (float(tokens[i]), float(tokens[i + 1]))
            p2 = (float(tokens[i + 2]), float(tokens[i + 3]))
            p3 = (float(tokens[i + 4]), float(tokens[i + 5]))
            sample_cubic(p0, p1, p2, p3)
            cx, cy = p3
            i += 6
        elif cmd == "c" and i + 5 < len(tokens):
            p0 = (cx, cy)
            p1 = (cx + float(tokens[i]), cy + float(tokens[i + 1]))
            p2 = (cx + float(tokens[i + 2]), cy + float(tokens[i + 3]))
            p3 = (cx + float(tokens[i + 4]), cy + float(tokens[i + 5]))
            sample_cubic(p0, p1, p2, p3)
            cx, cy = p3
            i += 6
        elif cmd == "Q" and i + 3 < len(tokens):
            p0 = (cx, cy)
            p1 = (float(tokens[i]), float(tokens[i + 1]))
            p2 = (float(tokens[i + 2]), float(tokens[i + 3]))
            sample_quad(p0, p1, p2)
            cx, cy = p2
            i += 4
        elif cmd == "q" and i + 3 < len(tokens):
            p0 = (cx, cy)
            p1 = (cx + float(tokens[i]), cy + float(tokens[i + 1]))
            p2 = (cx + float(tokens[i + 2]), cy + float(tokens[i + 3]))
            sample_quad(p0, p1, p2)
            cx, cy = p2
            i += 4
        else:
            i += 1
    return pts


def _render_gradient_image(w: int, h: int, grad: GIRGradient, eff_op: float) -> Image.Image:
    w = max(1, w)
    h = max(1, h)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = xx / max(1.0, w - 1.0)
    ny = yy / max(1.0, h - 1.0)

    if grad.kind == "radial":
        t = np.sqrt((nx - 0.5) ** 2 + (ny - 0.5) ** 2) * 2.0
    else:
        rad = math.radians(grad.angle_deg - 90.0)
        dx = math.cos(rad)
        dy = math.sin(rad)
        t = (nx - 0.5) * dx + (ny - 0.5) * dy + 0.5
    t = np.clip(t, 0.0, 1.0)

    stops = sorted(grad.stops, key=lambda s: s[0])
    offsets = np.array([s[0] for s in stops], dtype=np.float32)
    rgba_stops = np.array([list(s[1].to_rgba_tuple(eff_op)) for s in stops], dtype=np.float32)

    out = np.zeros((h, w, 4), dtype=np.uint8)
    for ch in range(4):
        out[:, :, ch] = np.clip(np.interp(t, offsets, rgba_stops[:, ch]), 0, 255).astype(np.uint8)
    return Image.fromarray(out, mode="RGBA")


def _composite_blend(base: Image.Image, overlay: Image.Image, mode: str) -> Image.Image:
    """Alpha-composite overlay onto base using the specified blend mode."""
    if not mode or mode == "normal":
        return Image.alpha_composite(base, overlay)

    b = np.asarray(base, dtype=np.float32) / 255.0
    s = np.asarray(overlay, dtype=np.float32) / 255.0
    brgb, ba = b[:, :, :3], b[:, :, 3:4]
    srgb, sa = s[:, :, :3], s[:, :, 3:4]

    if mode == "multiply":
        blended = brgb * srgb
    elif mode == "screen":
        blended = 1.0 - (1.0 - brgb) * (1.0 - srgb)
    elif mode == "overlay":
        blended = np.where(brgb <= 0.5, 2.0 * brgb * srgb, 1.0 - 2.0 * (1.0 - brgb) * (1.0 - srgb))
    elif mode == "darken":
        blended = np.minimum(brgb, srgb)
    elif mode == "lighten":
        blended = np.maximum(brgb, srgb)
    else:
        blended = srgb

    out_a = sa + ba * (1.0 - sa)
    safe_a = np.where(out_a > 1e-6, out_a, 1.0)
    out_rgb = ((1.0 - sa) * ba * brgb + (1.0 - ba) * sa * srgb + ba * sa * blended) / safe_a
    out = np.concatenate([np.clip(out_rgb, 0.0, 1.0), np.clip(out_a, 0.0, 1.0)], axis=2)
    return Image.fromarray((out * 255.0).astype(np.uint8), mode="RGBA")


def _patterned_stroke(overlay, node, color, ppi, offset_x, offset_y):
    """Rasterize the continuous dash phase around a shape in local millimetres."""
    import cairocffi as cairo

    surface = cairo.ImageSurface(cairo.FORMAT_A8, *overlay.size)
    ctx = cairo.Context(surface)
    ctx.scale(ppi / 25.4, ppi / 25.4)
    ctx.translate(-offset_x, -offset_y)
    ctx.set_line_width(node.stroke_width_mm)
    ctx.set_line_cap({"round": cairo.LINE_CAP_ROUND, "square": cairo.LINE_CAP_SQUARE}.get(
        node.stroke_linecap, cairo.LINE_CAP_BUTT))
    ctx.set_line_join({"round": cairo.LINE_JOIN_ROUND, "bevel": cairo.LINE_JOIN_BEVEL}.get(
        node.stroke_linejoin, cairo.LINE_JOIN_MITER))
    ctx.set_dash(node.stroke_dasharray)
    x, y, w, h = node.x_mm, node.y_mm, node.w_mm, node.h_mm
    if node.kind == "line":
        ctx.move_to(x, y)
        ctx.line_to(node.to_x_mm, node.to_y_mm)
    elif node.kind == "path":
        points = _parse_simple_polygon_mm(node.path_d, x, y)
        if not points:
            return
        ctx.move_to(*points[0])
        for pt in points[1:]:
            ctx.line_to(*pt)
        if node.path_d.rstrip().lower().endswith("z"):
            ctx.close_path()
    elif node.kind == "circle":
        ctx.arc(x, y, node.radius_mm, 0, math.tau)
    elif node.kind == "ellipse":
        if min(w, h) <= 0:
            return
        ctx.save()
        ctx.translate(x + w / 2, y + h / 2)
        ctx.scale(w / 2, h / 2)
        ctx.arc(0, 0, 1, 0, math.tau)
        ctx.restore()
    else:
        r = min(node.radius_mm, w / 2, h / 2)
        if r > 0:
            ctx.move_to(x + r, y)
            for i, (cx, cy) in enumerate(((x+w-r, y+r), (x+w-r, y+h-r),
                                          (x+r, y+h-r), (x+r, y+r))):
                ctx.arc(cx, cy, r, (i-1)*math.pi/2, i*math.pi/2)
            ctx.close_path()
        else:
            ctx.rectangle(x, y, w, h)
    ctx.set_source_rgba(0, 0, 0, color[3] / 255)
    ctx.stroke()
    surface.flush()
    mask = Image.frombytes("L", overlay.size, bytes(surface.get_data()), "raw", "L", surface.get_stride())
    stroke = Image.new("RGBA", overlay.size, color)
    stroke.putalpha(mask)
    overlay.alpha_composite(stroke)


def _draw_node(
    canvas: Image.Image,
    node: GIRNode,
    base_dir: str,
    offset_x_mm: float,
    offset_y_mm: float,
    ppi: float,
    parent_opacity: float,
) -> None:
    if not node.visible:
        return

    eff_op = max(0.0, min(1.0, parent_opacity * node.opacity))
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    def tx(mm_val: float) -> float:
        return mm_to_px_float(mm_val - offset_x_mm, ppi)

    def ty(mm_val: float) -> float:
        return mm_to_px_float(mm_val - offset_y_mm, ppi)

    fill_rgba = node.fill.to_rgba_tuple(eff_op) if (node.fill and not node.fill.is_none) else None
    stroke_rgba = node.stroke.to_rgba_tuple(eff_op) if (node.stroke and not node.stroke.is_none) else None
    patterned = None
    if (stroke_rgba and node.kind in ("rect", "ellipse", "circle", "line", "path")
            and node.stroke_dasharray and min(node.stroke_dasharray) >= 0 and max(node.stroke_dasharray) > 0):
        patterned, stroke_rgba = stroke_rgba, None
    stroke_w = max(1, int(round(mm_to_px_float(node.stroke_width_mm, ppi)))) if stroke_rgba else 0

    def paste_gradient_clipped(mask_img: Image.Image, gx: int, gy: int, gw: int, gh: int) -> None:
        if node.fill_gradient is None or not node.fill_gradient.stops:
            return
        g_img = _render_gradient_image(gw, gh, node.fill_gradient, eff_op)
        full_g = Image.new("RGBA", overlay.size, (0, 0, 0, 0))
        full_g.paste(g_img, (gx, gy))
        full_g.putalpha(Image.composite(full_g.getchannel("A"), Image.new("L", overlay.size, 0), mask_img))
        overlay.alpha_composite(full_g)

    if node.kind == "rect":
        x0, y0 = tx(node.x_mm), ty(node.y_mm)
        x1, y1 = tx(node.x_mm + node.w_mm), ty(node.y_mm + node.h_mm)
        if node.fill_gradient is not None and node.fill_gradient.stops:
            mask = Image.new("L", overlay.size, 0)
            md = ImageDraw.Draw(mask)
            if node.radius_mm > 0:
                md.rounded_rectangle([x0, y0, x1, y1], radius=mm_to_px_float(node.radius_mm, ppi), fill=255)
            else:
                md.rectangle([x0, y0, x1, y1], fill=255)
            paste_gradient_clipped(mask, int(round(x0)), int(round(y0)), max(1, int(round(x1 - x0))), max(1, int(round(y1 - y0))))
            if stroke_rgba:
                if node.radius_mm > 0:
                    draw.rounded_rectangle([x0, y0, x1, y1], radius=mm_to_px_float(node.radius_mm, ppi), outline=stroke_rgba, width=stroke_w)
                else:
                    draw.rectangle([x0, y0, x1, y1], outline=stroke_rgba, width=stroke_w)
        else:
            if node.radius_mm > 0:
                r_px = mm_to_px_float(node.radius_mm, ppi)
                draw.rounded_rectangle([x0, y0, x1, y1], radius=r_px, fill=fill_rgba, outline=stroke_rgba, width=stroke_w)
            else:
                draw.rectangle([x0, y0, x1, y1], fill=fill_rgba, outline=stroke_rgba, width=stroke_w)
    elif node.kind == "circle":
        cx, cy = tx(node.x_mm), ty(node.y_mm)
        r = mm_to_px_float(node.radius_mm, ppi)
        if node.fill_gradient is not None and node.fill_gradient.stops:
            mask = Image.new("L", overlay.size, 0)
            ImageDraw.Draw(mask).ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
            paste_gradient_clipped(mask, int(round(cx - r)), int(round(cy - r)), max(1, int(round(2 * r))), max(1, int(round(2 * r))))
            if stroke_rgba:
                draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=stroke_rgba, width=stroke_w)
        else:
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill_rgba, outline=stroke_rgba, width=stroke_w)
    elif node.kind == "ellipse":
        x0, y0 = tx(node.x_mm), ty(node.y_mm)
        x1, y1 = tx(node.x_mm + node.w_mm), ty(node.y_mm + node.h_mm)
        if node.fill_gradient is not None and node.fill_gradient.stops:
            mask = Image.new("L", overlay.size, 0)
            ImageDraw.Draw(mask).ellipse([x0, y0, x1, y1], fill=255)
            paste_gradient_clipped(mask, int(round(x0)), int(round(y0)), max(1, int(round(x1 - x0))), max(1, int(round(y1 - y0))))
            if stroke_rgba:
                draw.ellipse([x0, y0, x1, y1], outline=stroke_rgba, width=stroke_w)
        else:
            draw.ellipse([x0, y0, x1, y1], fill=fill_rgba, outline=stroke_rgba, width=stroke_w)
    elif node.kind == "line":
        if stroke_rgba:
            draw.line([tx(node.x_mm), ty(node.y_mm), tx(node.to_x_mm), ty(node.to_y_mm)], fill=stroke_rgba, width=stroke_w)
    elif node.kind == "path":
        pts_mm = _parse_simple_polygon_mm(node.path_d, node.x_mm, node.y_mm)
        pts_px = [(tx(px), ty(py)) for px, py in pts_mm]
        if len(pts_px) >= 3 and fill_rgba:
            draw.polygon(pts_px, fill=fill_rgba)
        if len(pts_px) >= 2 and stroke_rgba:
            draw.line(pts_px, fill=stroke_rgba, width=stroke_w)
    elif node.kind in ("qrcode", "barcode"):
        x0, y0 = tx(node.x_mm), ty(node.y_mm)
        w_px, h_px = mm_to_px_float(node.w_mm, ppi), mm_to_px_float(node.h_mm, ppi)
        draw.rectangle([x0, y0, x0 + w_px, y0 + h_px], fill=(255, 255, 255, int(255 * eff_op)))
        fg = fill_rgba or (0, 0, 0, int(255 * eff_op))
        for x, y, w, h in symbol_rects(node.kind, node.code_value, w_px, h_px):
            left, top = round(x0 + x), round(y0 + y)
            right, bottom = round(x0 + x + w), round(y0 + y + h)
            # Pillow includes the final pixel of a rectangle.
            if right > left and bottom > top:
                draw.rectangle([left, top, right - 1, bottom - 1], fill=fg)
    elif node.kind == "image" and node.src:
        img_path = (Path(base_dir) / node.src).resolve()
        if img_path.exists():
            with Image.open(img_path) as im:
                tw = max(1, int(round(mm_to_px_float(node.w_mm, ppi))))
                th = max(1, int(round(mm_to_px_float(node.h_mm, ppi))))
                fitted = _crop_and_resize(im.convert("RGBA"), tw, th, node.fit, node.crop_anchor)
                fitted = _apply_image_adjustments(fitted, node, ppi)
                if eff_op < 1.0:
                    alpha = fitted.getchannel("A").point(lambda a: int(round(a * eff_op)))
                    fitted.putalpha(alpha)
                overlay.paste(fitted, (int(round(tx(node.x_mm))), int(round(ty(node.y_mm)))), fitted)
    elif node.kind == "text" and shaped(node):
        raster(node, overlay, tx(node.x_mm), ty(node.y_mm), ppi, fill_rgba or (0, 0, 0, int(255 * eff_op)))
    elif node.kind == "text":
        font_px = max(6, int(round(Length.from_value(node.font_size_pt, "pt").to_pixels_float(ppi))))
        pil_font = None
        if node.resolved_font_path:
            try:
                if _HAS_RAQM and hasattr(ImageFont, "Layout"):
                    pil_font = ImageFont.truetype(node.resolved_font_path, font_px, layout_engine=ImageFont.Layout.RAQM)
                else:
                    pil_font = ImageFont.truetype(node.resolved_font_path, font_px)
            except Exception:
                pil_font = ImageFont.load_default()
        else:
            pil_font = ImageFont.load_default()

        line_step_px = font_px * node.line_height
        cur_y = ty(node.y_mm)
        box_w_px = mm_to_px_float(node.w_mm, ppi)
        fg = fill_rgba or (0, 0, 0, 255)
        ls_px = Length.from_value(node.letter_spacing_pt, "pt").to_pixels_float(ppi) if abs(node.letter_spacing_pt) > 0.05 else 0.0
        for ln in (node.wrapped_lines or [node.content]):
            base_lw = float(pil_font.getlength(ln)) if hasattr(pil_font, "getlength") else len(ln) * font_px * 0.56
            lw = base_lw + max(0, len(ln) - 1) * ls_px if ls_px != 0.0 else base_lw
            lx = tx(node.x_mm)
            if node.text_align == "center" and box_w_px > 0:
                lx += (box_w_px - lw) / 2.0
            elif node.text_align == "right" and box_w_px > 0:
                lx += (box_w_px - lw)
            if ls_px != 0.0 and getattr(node, "direction", "ltr") != "rtl":
                cx = lx
                for ch in ln:
                    draw.text((cx, cur_y), ch, font=pil_font, fill=fg)
                    ch_w = float(pil_font.getlength(ch)) if hasattr(pil_font, "getlength") else font_px * 0.56
                    cx += ch_w + ls_px
            else:
                text_kwargs = {"font": pil_font, "fill": fg}
                if _HAS_RAQM and getattr(node, "direction", "ltr") in ("ltr", "rtl"):
                    text_kwargs["direction"] = getattr(node, "direction", "ltr")
                draw.text((lx, cur_y), ln, **text_kwargs)
            if node.text_decoration == "underline":
                draw.line([lx, cur_y + font_px * 1.02, lx + lw, cur_y + font_px * 1.02], fill=fg, width=max(1, font_px // 14))
            elif node.text_decoration == "line-through":
                draw.line([lx, cur_y + font_px * 0.55, lx + lw, cur_y + font_px * 0.55], fill=fg, width=max(1, font_px // 14))
            cur_y += line_step_px
    elif node.kind == "group":
        for ch in node.children:
            _draw_node(overlay, ch, base_dir, offset_x_mm - node.x_mm, offset_y_mm - node.y_mm, ppi, eff_op)

    if patterned:
        _patterned_stroke(overlay, node, patterned, ppi, offset_x_mm, offset_y_mm)

    if abs(node.rotate_deg) > 1e-4:
        if node.kind in ("circle", "path", "line", "group"):
            rcx, rcy = tx(node.x_mm), ty(node.y_mm)
        else:
            rcx = tx(node.x_mm + node.w_mm / 2.0)
            rcy = ty(node.y_mm + node.h_mm / 2.0)
        overlay = overlay.rotate(-node.rotate_deg, resample=Image.Resampling.BICUBIC, center=(rcx, rcy))

    # Render drop shadow beneath node overlay if specified
    if node.shadow is not None:
        sh = node.shadow
        alpha_mask = overlay.getchannel("A")
        blur_px = max(0.0, mm_to_px_float(sh.blur_mm, ppi) / 2.0)
        if blur_px > 0.2:
            alpha_mask = alpha_mask.filter(ImageFilter.GaussianBlur(radius=blur_px))
        sc = sh.color.to_rgba_tuple(1.0) if sh.color else (0, 0, 0, int(90 * eff_op))
        sh_alpha = alpha_mask.point(lambda a: int(round(a * (sc[3] / 255.0))))
        shadow_layer = Image.new("RGBA", canvas.size, (sc[0], sc[1], sc[2], 0))
        shadow_layer.putalpha(sh_alpha)
        dx_px = int(round(mm_to_px_float(sh.dx_mm, ppi)))
        dy_px = int(round(mm_to_px_float(sh.dy_mm, ppi)))
        shifted = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        shifted.paste(shadow_layer, (dx_px, dy_px))
        canvas.alpha_composite(shifted)

    if node.blend and node.blend != "normal":
        blended = _composite_blend(canvas, overlay, node.blend)
        canvas.paste(blended, (0, 0))
    else:
        canvas.alpha_composite(overlay)


def render_raster(
    gir: GIRDocument,
    out_path: str | Path,
    fmt: str = "png",
    ppi: float | None = None,
    page_index: int = 0,
    include_bleed: bool = False,
    *,
    strict_codes: bool = False,
    verify_codes: bool = False,
    diagnostics: Optional[List[Diagnostic]] = None,
) -> Tuple[Path, Tuple[int, int]]:
    if not 0 <= page_index < len(gir.pages):
        raise GSLError([Diagnostic("GSL-RENDER-001", "error", f"Page index {page_index} is out of range")])
    page: GIRPage = gir.pages[page_index]
    use_ppi = float(ppi) if ppi is not None else gir.preview_ppi
    validate_resolution(use_ppi)
    _, errors, notices = check_page_codes(page, use_ppi, strict=strict_codes)
    if diagnostics is not None:
        diagnostics.extend(notices)
    if errors:
        raise GSLError(errors, ExitCode.PREFLIGHT_FAILURE)
    box = page.bleed_box if include_bleed else page.trim_box

    px_w, px_h = page_pixel_dimensions(box.w_mm, box.h_mm, use_ppi)
    canvas = Image.new("RGBA", (px_w, px_h), (255, 255, 255, 255))

    for layer in page.layers:
        if not layer.visible:
            continue
        layer_img = Image.new("RGBA", (px_w, px_h), (0, 0, 0, 0))
        for node in layer.nodes:
            _draw_node(layer_img, node, gir.base_dir, box.x_mm, box.y_mm, use_ppi, layer.opacity)
        if layer.blend and layer.blend != "normal":
            canvas = _composite_blend(canvas, layer_img, layer.blend)
        else:
            canvas.alpha_composite(layer_img)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    def save(path: Path) -> None:
        fmt_low = fmt.lower()
        if fmt_low in ("jpg", "jpeg"):
            canvas.convert("RGB").save(path, format="JPEG", quality=95, dpi=(use_ppi, use_ppi))
        elif fmt_low in ("tif", "tiff"):
            canvas.convert("RGB").save(path, format="TIFF", dpi=(use_ppi, use_ppi))
        else:
            canvas.save(path, format="PNG", dpi=(use_ppi, use_ppi))

    if verify_codes:
        from ..code_verification import verify_raster_codes

        # Verify the final encoding, including JPEG loss, on the destination filesystem.
        with TemporaryDirectory(dir=out.parent) as folder:
            candidate = Path(folder) / "candidate"
            save(candidate)
            verify_raster_codes(candidate, page, box, use_ppi)
            candidate.replace(out)
    else:
        save(out)

    return out, (px_w, px_h)
