"""Native CPU raster renderer for GSL GIR v0.2 (PNG, JPEG, TIFF) with non-destructive image adjustments & corner masks."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, features as pil_features

_HAS_RAQM = bool(pil_features.check('raqm'))

from ..gir import GIRDocument, GIRNode, GIRPage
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
        # Combine with existing alpha
        existing_a = out.getchannel("A")
        combined = Image.composite(existing_a, Image.new("L", out.size, 0), mask)
        out.putalpha(combined)

    return out


_PATH_TOKEN_RE = re.compile(r"[MLHVZmlhvz]|-?\d+(?:\.\d+)?")


def _parse_simple_polygon_mm(d: str, ox: float, oy: float) -> List[Tuple[float, float]]:
    tokens = _PATH_TOKEN_RE.findall(d)
    pts: List[Tuple[float, float]] = []
    cmd = ""
    cx, cy = 0.0, 0.0
    i = 0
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
        else:
            i += 1
    return pts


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
    stroke_w = max(1, int(round(mm_to_px_float(node.stroke_width_mm, ppi)))) if stroke_rgba else 0

    if node.kind == "rect":
        x0, y0 = tx(node.x_mm), ty(node.y_mm)
        x1, y1 = tx(node.x_mm + node.w_mm), ty(node.y_mm + node.h_mm)
        if node.radius_mm > 0:
            r_px = mm_to_px_float(node.radius_mm, ppi)
            draw.rounded_rectangle([x0, y0, x1, y1], radius=r_px, fill=fill_rgba, outline=stroke_rgba, width=stroke_w)
        else:
            draw.rectangle([x0, y0, x1, y1], fill=fill_rgba, outline=stroke_rgba, width=stroke_w)
    elif node.kind == "circle":
        cx, cy = tx(node.x_mm), ty(node.y_mm)
        r = mm_to_px_float(node.radius_mm, ppi)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill_rgba, outline=stroke_rgba, width=stroke_w)
    elif node.kind == "ellipse":
        x0, y0 = tx(node.x_mm), ty(node.y_mm)
        x1, y1 = tx(node.x_mm + node.w_mm), ty(node.y_mm + node.h_mm)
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
        for ln in (node.wrapped_lines or [node.content]):
            lw = float(pil_font.getlength(ln)) if hasattr(pil_font, "getlength") else len(ln) * font_px * 0.56
            lx = tx(node.x_mm)
            if node.text_align == "center" and box_w_px > 0:
                lx += (box_w_px - lw) / 2.0
            elif node.text_align == "right" and box_w_px > 0:
                lx += (box_w_px - lw)
            text_kwargs = {"font": pil_font, "fill": fill_rgba or (0, 0, 0, 255)}
            if _HAS_RAQM and getattr(node, "direction", "ltr") in ("ltr", "rtl"):
                text_kwargs["direction"] = getattr(node, "direction", "ltr")
            draw.text((lx, cur_y), ln, **text_kwargs)
            cur_y += line_step_px
    elif node.kind == "group":
        for ch in node.children:
            _draw_node(overlay, ch, base_dir, offset_x_mm - node.x_mm, offset_y_mm - node.y_mm, ppi, eff_op)

    canvas.alpha_composite(overlay)


def render_raster(
    gir: GIRDocument,
    out_path: str | Path,
    fmt: str = "png",
    ppi: float | None = None,
    page_index: int = 0,
    include_bleed: bool = False,
) -> Tuple[Path, Tuple[int, int]]:
    page: GIRPage = gir.pages[page_index]
    use_ppi = float(ppi) if ppi is not None else gir.preview_ppi
    box = page.bleed_box if include_bleed else page.trim_box

    px_w, px_h = page_pixel_dimensions(box.w_mm, box.h_mm, use_ppi)
    canvas = Image.new("RGBA", (px_w, px_h), (255, 255, 255, 255))

    for layer in page.layers:
        if not layer.visible:
            continue
        layer_img = Image.new("RGBA", (px_w, px_h), (0, 0, 0, 0))
        for node in layer.nodes:
            _draw_node(layer_img, node, gir.base_dir, box.x_mm, box.y_mm, use_ppi, layer.opacity)
        canvas.alpha_composite(layer_img)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fmt_low = fmt.lower()
    if fmt_low in ("jpg", "jpeg"):
        canvas.convert("RGB").save(out, format="JPEG", quality=95, dpi=(use_ppi, use_ppi))
    elif fmt_low in ("tif", "tiff"):
        canvas.convert("RGB").save(out, format="TIFF", dpi=(use_ppi, use_ppi))
    else:
        canvas.save(out, format="PNG", dpi=(use_ppi, use_ppi))

    return out, (px_w, px_h)
