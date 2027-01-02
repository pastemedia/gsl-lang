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

from .image_render import image_path, render_image
from ..typography import shaped, raster

import math
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import List, Optional, Tuple

import numpy as np
from ..vector import commands, path_mask
from PIL import ImageChops, Image, ImageDraw, ImageFilter, ImageFont, features as pil_features

_HAS_RAQM = bool(pil_features.check("raqm"))

from ..display import display_list, rotation_center
from ..barcodes import symbol_rects
from ..diagnostics import Diagnostic, ExitCode, GSLError
from ..preflight import check_page_codes, validate_resolution
from ..gir import GIRDocument, GIRGradient, GIRNode, GIRPage
from ..units import Length, mm_to_px_float, page_pixel_dimensions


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
        operations = {"M": ctx.move_to, "L": ctx.line_to, "C": ctx.curve_to, "Z": ctx.close_path}
        for op, coords in commands(node.path_d, x, y):
            operations[op](*coords)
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


def _composite_paint(canvas, overlay):
    # Alpha-zero pixels leave the destination unchanged. Use actual painted
    # bounds so rotated glyphs, stroke overhangs and clipped groups survive.
    bounds = overlay.getbbox()
    if bounds:
        canvas.alpha_composite(overlay, dest=bounds[:2], source=bounds)


def _draw_node(
    canvas: Image.Image,
    node: GIRNode,
    base_dir: str,
    offset_x_mm: float,
    offset_y_mm: float,
    ppi: float,
    parent_opacity: float,
    viewport=None,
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
        for color, width in ((fill_rgba, 0), (stroke_rgba, node.stroke_width_mm)):
            if color and node.path_d:
                mask = path_mask(node.path_d, overlay.size, tx(node.x_mm), ty(node.y_mm), ppi, width)
                paint = Image.new("RGBA", overlay.size, color)
                paint.putalpha(ImageChops.multiply(mask, paint.getchannel("A")))
                overlay.alpha_composite(paint)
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
        fitted = render_image(image_path(base_dir, node), node, ppi)
        if eff_op < 1.0:
            alpha = fitted.getchannel("A").point(lambda a: int(round(a * eff_op)))
            fitted.putalpha(alpha)
        overlay.alpha_composite(fitted, (round(tx(node.x_mm)), round(ty(node.y_mm))))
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
        # Inverse-map the visible page before painting children. Clipping to
        # the unrotated page here loses artwork that rotates into view.
        transform = None
        left = top = 0
        if abs(node.rotate_deg) > 1e-4:
            if viewport is None:
                viewport = [complex(x, y) for x in (0, canvas.width) for y in (0, canvas.height)]
            angle = math.radians(node.rotate_deg)
            axis = complex(round(math.cos(angle), 15), -round(math.sin(angle), 15))
            pivot = complex(tx(node.x_mm), ty(node.y_mm))
            origin = pivot * (1 - axis)
            corners = [origin + axis * p for p in viewport]
            left = math.floor(min(p.real for p in corners)) - 2
            top = math.floor(min(p.imag for p in corners)) - 2
            width = math.ceil(max(p.real for p in corners)) - left + 2
            height = math.ceil(max(p.imag for p in corners)) - top + 2
            overlay = Image.new("RGBA", (width, height))
            viewport = [p - complex(left, top) for p in corners]
            transform = (axis.real, -axis.imag, origin.real - left,
                         axis.imag, axis.real, origin.imag - top)
        for ch in node.children:
            _draw_node(overlay, ch, base_dir, offset_x_mm - node.x_mm + left * 25.4 / ppi,
                       offset_y_mm - node.y_mm + top * 25.4 / ppi, ppi, eff_op, viewport)
        if node.clip_d:
            mask = path_mask(node.clip_d, overlay.size, tx(node.x_mm) - left, ty(node.y_mm) - top, ppi)
            overlay.putalpha(ImageChops.multiply(overlay.getchannel("A"), mask))
        if transform:
            overlay = overlay.transform(canvas.size, Image.Transform.AFFINE, transform, Image.Resampling.BICUBIC)

    if patterned:
        _patterned_stroke(overlay, node, patterned, ppi, offset_x_mm, offset_y_mm)

    if node.kind != "group" and abs(node.rotate_deg) > 1e-4:
        cx, cy = rotation_center(node)
        rcx, rcy = tx(cx), ty(cy)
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
        _composite_paint(canvas, overlay)


def page_image(page: GIRPage, base_dir: str, ppi: float, include_bleed: bool = False, *, transparent: bool = False) -> Image.Image:
    """Paint on white for export, or transparent for measuring artwork coverage."""
    box = page.bleed_box if include_bleed else page.trim_box

    px_w, px_h = page_pixel_dimensions(box.w_mm, box.h_mm, ppi)
    canvas = Image.new("RGBA", (px_w, px_h), (255, 255, 255, 0 if transparent else 255))

    for layer in display_list(page):
        layer_img = Image.new("RGBA", (px_w, px_h), (0, 0, 0, 0))
        for node in layer.nodes:
            _draw_node(layer_img, node, base_dir, box.x_mm, box.y_mm, ppi, layer.opacity)
        if layer.blend and layer.blend != "normal":
            canvas = _composite_blend(canvas, layer_img, layer.blend)
        else:
            if layer_img.getchannel("A").getextrema()[0] == 255:
                canvas = layer_img
            else:
                _composite_paint(canvas, layer_img)

    return canvas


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
    page: GIRPage = gir.page_at(page_index)
    use_ppi = float(ppi) if ppi is not None else gir.preview_ppi
    validate_resolution(use_ppi)
    _, errors, notices = check_page_codes(page, use_ppi, strict=strict_codes)
    if diagnostics is not None:
        diagnostics.extend(notices)
    if errors:
        raise GSLError(errors, ExitCode.PREFLIGHT_FAILURE)
    canvas = page_image(page, gir.base_dir, use_ppi, include_bleed)
    px_w, px_h = canvas.size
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
            box = page.bleed_box if include_bleed else page.trim_box
            verify_raster_codes(candidate, page, box, use_ppi)
            candidate.replace(out)
    else:
        save(out)

    return out, (px_w, px_h)
