"""Vector SVG exporter for GSL GIR v0.2+ with gradients, shadows, blend modes, dashes, typography, and QR/barcodes."""

from __future__ import annotations

from .image_layout import svg_aspect_ratio
from ..typography import shaped, outlines, clip_bounds

from .image_render import has_image_filters, image_path, render_image

import base64
from io import BytesIO
from html import escape
import math
import mimetypes
from pathlib import Path
from typing import List

from ..display import display_list, rotation_center
from ..barcodes import symbol_rects
from ..image_orientation import oriented_asset
from ..gir import GIRDocument, GIRNode, GIRPage
from ..units import Length


def _embedded_image(base_dir: str, node: GIRNode) -> tuple[str, str]:
    path = image_path(base_dir, node)
    if has_image_filters(node) or node.crop_anchor.endswith("%"):
        buf = BytesIO()
        render_image(path, node).save(buf, format="PNG")
        # The frame already includes cropping and transparent padding.
        data, mime, aspect = buf.getvalue(), "image/png", "none"
    else:
        display = oriented_asset(path)
        if display is None:
            data = path.read_bytes()
            mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
        else:
            buf = BytesIO()
            display.convert("RGBA").save(buf, format="PNG")
            data, mime = buf.getvalue(), "image/png"
        aspect = svg_aspect_ratio(node.fit, node.crop_anchor)
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}", aspect


def _opaque_rgb(col):
    # Stops and filters carry their own alpha in a separate attribute.
    return "#{:02x}{:02x}{:02x}".format(*col.to_rgb_tuple())


def _collect_defs(node: GIRNode, defs: List[str]) -> None:
    if node.fill_gradient is not None and node.fill_gradient.stops:
        gid = f"grad_{escape(node.id)}"
        g = node.fill_gradient
        if g.kind == "radial":
            defs.append(f'    <radialGradient id="{gid}" cx="50%" cy="50%" r="50%">')
            for off, col in g.stops:
                defs.append(f'      <stop offset="{off * 100:.1f}%" stop-color="{_opaque_rgb(col)}" stop-opacity="{col.alpha:.3f}" />')
            defs.append("    </radialGradient>")
        else:
            rad = math.radians(g.angle_deg - 90.0)
            x1 = 50.0 - math.cos(rad) * 50.0
            y1 = 50.0 - math.sin(rad) * 50.0
            x2 = 50.0 + math.cos(rad) * 50.0
            y2 = 50.0 + math.sin(rad) * 50.0
            defs.append(f'    <linearGradient id="{gid}" x1="{x1:.1f}%" y1="{y1:.1f}%" x2="{x2:.1f}%" y2="{y2:.1f}%">')
            for off, col in g.stops:
                defs.append(f'      <stop offset="{off * 100:.1f}%" stop-color="{_opaque_rgb(col)}" stop-opacity="{col.alpha:.3f}" />')
            defs.append("    </linearGradient>")

    if node.shadow is not None:
        fid = f"shd_{escape(node.id)}"
        sh = node.shadow
        sc = _opaque_rgb(sh.color) if sh.color else "#000000"
        sa = sh.color.alpha if sh.color else 0.35
        std_dev = sh.blur_mm / 2.0
        defs.append(
            f'    <filter id="{fid}" x="-30%" y="-30%" width="160%" height="160%">'
            f'<feDropShadow dx="{sh.dx_mm:.3f}" dy="{sh.dy_mm:.3f}" stdDeviation="{std_dev:.3f}" '
            f'flood-color="{sc}" flood-opacity="{sa:.3f}" /></filter>'
        )

    for ch in node.children:
        _collect_defs(ch, defs)


def _render_node_svg(node: GIRNode, base_dir: str, indent: str = "    ") -> List[str]:
    if not node.visible:
        return []
    lines: List[str] = []
    op_attr = f' opacity="{node.opacity:.4f}"' if node.opacity < 1.0 else ""
    blend_attr = f' style="mix-blend-mode:{escape(node.blend)}"' if node.blend and node.blend != "normal" else ""
    filter_attr = f' filter="url(#shd_{escape(node.id)})"' if node.shadow is not None else ""

    if node.fill_gradient is not None and node.fill_gradient.stops:
        fill_attr = f' fill="url(#grad_{escape(node.id)})"'
    elif node.fill:
        fill_attr = f' fill="{node.fill.to_svg_color()}"'
    else:
        fill_attr = ' fill="none"'

    stroke_attr = ""
    if node.stroke and not node.stroke.is_none:
        stroke_attr = f' stroke="{node.stroke.to_svg_color()}" stroke-width="{node.stroke_width_mm:.4f}"'
        if node.stroke_dasharray:
            dash_str = " ".join(f"{v:.3f}" for v in node.stroke_dasharray)
            stroke_attr += f' stroke-dasharray="{dash_str}"'
        if node.stroke_linecap != "butt":
            stroke_attr += f' stroke-linecap="{escape(node.stroke_linecap)}"'
        if node.stroke_linejoin != "miter":
            stroke_attr += f' stroke-linejoin="{escape(node.stroke_linejoin)}"'

    transforms = []
    local = node.kind in ("group", "path")
    if local and (node.x_mm or node.y_mm):
        transforms.append(f"translate({node.x_mm:.4f},{node.y_mm:.4f})")
    if abs(node.rotate_deg) > 1e-4:
        rcx, rcy = (0., 0.) if local else rotation_center(node)
        transforms.append(f"rotate({node.rotate_deg:.3f} {rcx:.4f} {rcy:.4f})")
    rot_attr = f' transform="{" ".join(transforms)}"' if transforms else ""
    common = f"{op_attr}{blend_attr}{filter_attr}{rot_attr}"

    if node.kind == "rect":
        rx = f' rx="{node.radius_mm:.4f}" ry="{node.radius_mm:.4f}"' if node.radius_mm > 0 else ""
        lines.append(
            f'{indent}<rect id="{escape(node.id)}" x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" '
            f'width="{node.w_mm:.4f}" height="{node.h_mm:.4f}"{rx}{fill_attr}{stroke_attr}{common} />'
        )
    elif node.kind == "circle":
        lines.append(
            f'{indent}<circle id="{escape(node.id)}" cx="{node.x_mm:.4f}" cy="{node.y_mm:.4f}" '
            f'r="{node.radius_mm:.4f}"{fill_attr}{stroke_attr}{common} />'
        )
    elif node.kind == "ellipse":
        cx = node.x_mm + node.w_mm / 2.0
        cy = node.y_mm + node.h_mm / 2.0
        lines.append(
            f'{indent}<ellipse id="{escape(node.id)}" cx="{cx:.4f}" cy="{cy:.4f}" '
            f'rx="{node.w_mm / 2.0:.4f}" ry="{node.h_mm / 2.0:.4f}"{fill_attr}{stroke_attr}{common} />'
        )
    elif node.kind == "line":
        lines.append(
            f'{indent}<line id="{escape(node.id)}" x1="{node.x_mm:.4f}" y1="{node.y_mm:.4f}" '
            f'x2="{node.to_x_mm:.4f}" y2="{node.to_y_mm:.4f}"{stroke_attr}{common} />'
        )
    elif node.kind == "path":
        lines.append(
            f'{indent}<path id="{escape(node.id)}" d="{escape(node.path_d)}"{fill_attr}{stroke_attr}{common} />'
        )
    elif node.kind in ("qrcode", "barcode"):
        fg = node.fill.to_svg_color() if node.fill else "#000000"
        lines.append(f'{indent}<g id="{escape(node.id)}"{common}>')
        lines.append(f'{indent}  <rect x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" width="{node.w_mm:.4f}" height="{node.h_mm:.4f}" fill="#ffffff" />')
        for x, y, w, h in symbol_rects(node.kind, node.code_value, node.w_mm, node.h_mm):
            lines.append(f'{indent}  <rect x="{node.x_mm+x:.6f}" y="{node.y_mm+y:.6f}" width="{w:.6f}" height="{h:.6f}" fill="{fg}" />')
        lines.append(f"{indent}</g>")
    elif node.kind == "image" and node.src:
        href, par = _embedded_image(base_dir, node)
        label = f' role="img" aria-label="{escape(node.alt)}"' if node.alt else ""
        if node.alt == "":
            label = ' aria-hidden="true"'
        lines.append(
            f'{indent}<image id="{escape(node.id)}" x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" '
            f'width="{node.w_mm:.4f}" height="{node.h_mm:.4f}" preserveAspectRatio="{par}" '
            f'href="{href}"{label}{common} />'
        )
    elif node.kind == "text":
        font_mm = Length.from_value(node.font_size_pt, "pt").mm
        line_step_mm = font_mm * node.line_height
        anchor = "middle" if node.text_align == "center" else ("end" if node.text_align == "right" else "start")
        tx = node.x_mm + (node.w_mm / 2.0 if node.text_align == "center" else (node.w_mm if node.text_align == "right" else 0.0))
        ty = node.y_mm + font_mm * 0.85
        ls_attr = f' letter-spacing="{Length.from_value(node.letter_spacing_pt, "pt").mm:.4f}"' if abs(node.letter_spacing_pt) > 1e-4 else ""
        td_attr = f' text-decoration="{escape(node.text_decoration)}"' if node.text_decoration != "none" else ""
        clip_attr = ""
        if bounds := clip_bounds(node):
            dx, dy, cw, ch = bounds
            cid = f"clip_{node.id}"
            lines.append(
                f'{indent}<clipPath id="{escape(cid)}"><rect x="{node.x_mm+dx:.4f}" y="{node.y_mm+dy:.4f}" '
                f'width="{cw:.4f}" height="{ch:.4f}" /></clipPath>'
            )
            clip_attr = f' clip-path="url(#{escape(cid)})"'
        if shaped(node):
            data = " ".join(op + " ".join(f"{v * 25.4 / 72 + (node.x_mm if j % 2 == 0 else node.y_mm):.5f}"
                                           for j, v in enumerate(points)) for op, points in outlines(node))
            lines.append(f'{indent}<path id="{escape(node.id)}" aria-label="{escape(node.content)}" d="{data}"{fill_attr}{common}{clip_attr}/>')
            return lines
        lines.append(
            f'{indent}<text id="{escape(node.id)}" x="{tx:.4f}" y="{ty:.4f}" '
            f'font-family="{escape(node.font_family)}, Noto Sans, sans-serif" '
            f'font-size="{font_mm:.4f}" font-weight="{node.font_weight}" '
            f'text-anchor="{anchor}"{ls_attr}{td_attr}{fill_attr}{common}{clip_attr}>'
        )
        for li, ln in enumerate(node.wrapped_lines or [node.content]):
            dy = "0" if li == 0 else f"{line_step_mm:.4f}"
            lines.append(f'{indent}  <tspan x="{tx:.4f}" dy="{dy}">{escape(ln)}</tspan>')
        lines.append(f"{indent}</text>")
    elif node.kind == "group":
        if node.clip_d:
            clip = "mask_" + escape(node.id)
            lines.append(f'{indent}<clipPath id="{clip}"><path d="{escape(node.clip_d)}"/></clipPath>')
            common += f' clip-path="url(#{clip})"'
        lines.append(f'{indent}<g id="{escape(node.id)}"{common}>')
        for ch in node.children:
            lines.extend(_render_node_svg(ch, base_dir, indent + "  "))
        lines.append(f"{indent}</g>")

    return lines


def _page_artwork(page, base_dir):
    layers = display_list(page)
    defs: List[str] = []
    for layer in layers:
        for node in layer.nodes:
            _collect_defs(node, defs)

    lines = []
    if defs:
        lines.append("  <defs>")
        lines.extend(defs)
        lines.append("  </defs>")

    for layer in layers:
        op = f' opacity="{layer.opacity:.4f}"' if layer.opacity < 1.0 else ""
        lines.append(f'  <g id="layer-{escape(layer.id)}"{op}>')
        for node in layer.nodes:
            lines.extend(_render_node_svg(node, base_dir, "    "))
        lines.append("  </g>")

    return lines


def export_svg(gir: GIRDocument, out_path: str | Path, page_index: int = 0, include_bleed: bool = False,
               *, strict: bool = False, facing: bool = False) -> Path:
    page: GIRPage = gir.page_at(page_index)
    if strict:
        from ..preflight import enforce_output
        enforce_output(gir, strict=True)
    if facing and page_index:
        left = page_index if page_index % 2 else page_index - 1
        pair = gir.pages[left:left + 2]
        if len(pair) == 2:
            return _spread(gir, out_path, pair, include_bleed)
    box = page.bleed_box if include_bleed else page.trim_box

    lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{box.w_mm:.4f}mm" height="{box.h_mm:.4f}mm" '
        f'viewBox="{box.x_mm:.4f} {box.y_mm:.4f} {box.w_mm:.4f} {box.h_mm:.4f}" '
        f'data-gsl-version="{escape(gir.gsl_version)}" data-gir-hash="{gir.source_hash[:16]}">',
    ]
    lines.extend(_page_artwork(page, gir.base_dir))
    lines.append("</svg>\n")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def export_svg_string(gir: GIRDocument, page_index: int = 0, include_bleed: bool = False) -> str:
    """Render a GIR page to a standalone SVG XML string in memory."""
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tf:
        tmp = Path(tf.name)
    try:
        export_svg(gir, tmp, page_index=page_index, include_bleed=include_bleed)
        return tmp.read_text(encoding="utf-8")
    finally:
        tmp.unlink(missing_ok=True)


def _spread(gir, out_path, pages, bleed):
    """Isolate each page's definitions and clip artwork at the page boundary."""
    from dataclasses import replace

    def prefixed(node, prefix):
        return replace(node, id=prefix + node.id,
                       children=[prefixed(child, prefix) for child in node.children])

    boxes = [page.bleed_box if bleed else page.trim_box for page in pages]
    width = sum(b.w_mm for b in boxes)
    height = max(b.h_mm for b in boxes)
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.4f}mm" height="{height:.4f}mm" '
             f'viewBox="0 0 {width:.4f} {height:.4f}">']
    x = 0.
    for page, box, prefix in zip(pages, boxes, ("left-", "right-")):
        layers = [replace(layer, id=prefix + layer.id, nodes=[prefixed(n, prefix) for n in layer.nodes])
                  for layer in page.layers]
        inner = "\n".join(_page_artwork(replace(page, layers=layers), gir.base_dir))
        lines.append(f'<svg x="{x:.4f}" width="{box.w_mm:.4f}" height="{box.h_mm:.4f}" overflow="hidden" '
                     f'viewBox="{box.x_mm:.4f} {box.y_mm:.4f} {box.w_mm:.4f} {box.h_mm:.4f}">{inner}</svg>')
        x += box.w_mm
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines + ["</svg>"]), encoding="utf-8")
    return out
