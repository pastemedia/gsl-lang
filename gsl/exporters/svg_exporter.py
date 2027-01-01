"""Vector SVG exporter for GSL GIR v0.2+ with gradients, shadows, blend modes, dashes, typography, and QR/barcodes."""

from __future__ import annotations

from ..typography import shaped, outlines

import base64
from html import escape
import math
import mimetypes
from pathlib import Path
from typing import List

from ..barcodes import encode_code128, encode_qr
from ..gir import GIRDocument, GIRNode, GIRPage
from ..units import Length


def _embed_image_data_uri(base_dir: str, rel_src: str) -> str:
    p = (Path(base_dir) / rel_src).resolve()
    if not p.exists():
        return rel_src
    mime, _ = mimetypes.guess_type(str(p))
    mime = mime or "image/jpeg"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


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

    rot_attr = ""
    if abs(node.rotate_deg) > 1e-4:
        if node.kind in ("circle", "path", "line", "group"):
            rcx, rcy = node.x_mm, node.y_mm
        else:
            rcx = node.x_mm + node.w_mm / 2.0
            rcy = node.y_mm + node.h_mm / 2.0
        rot_attr = f' transform="rotate({node.rotate_deg:.3f} {rcx:.4f} {rcy:.4f})"'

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
        tx = f' transform="translate({node.x_mm:.4f},{node.y_mm:.4f})"' if (node.x_mm or node.y_mm) else ""
        lines.append(
            f'{indent}<path id="{escape(node.id)}" d="{escape(node.path_d)}"{tx}{fill_attr}{stroke_attr}{common} />'
        )
    elif node.kind == "qrcode":
        matrix = encode_qr(node.code_value, border=2)
        n = len(matrix)
        cell_w = node.w_mm / n if n else 1.0
        cell_h = node.h_mm / n if n else 1.0
        fg = node.fill.to_svg_color() if node.fill else "#000000"
        lines.append(f'{indent}<g id="{escape(node.id)}"{common}>')
        lines.append(f'{indent}  <rect x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" width="{node.w_mm:.4f}" height="{node.h_mm:.4f}" fill="#ffffff" />')
        for r, row in enumerate(matrix):
            for c, dark in enumerate(row):
                if dark:
                    rx = node.x_mm + c * cell_w
                    ry = node.y_mm + r * cell_h
                    lines.append(f'{indent}  <rect x="{rx:.4f}" y="{ry:.4f}" width="{cell_w:.4f}" height="{cell_h:.4f}" fill="{fg}" />')
        lines.append(f"{indent}</g>")
    elif node.kind == "barcode":
        mods = encode_code128(node.code_value)
        n = len(mods)
        mw = node.w_mm / n if n else 0.3
        fg = node.fill.to_svg_color() if node.fill else "#000000"
        lines.append(f'{indent}<g id="{escape(node.id)}"{common}>')
        lines.append(f'{indent}  <rect x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" width="{node.w_mm:.4f}" height="{node.h_mm:.4f}" fill="#ffffff" />')
        i = 0
        while i < n:
            if mods[i]:
                start = i
                while i < n and mods[i]:
                    i += 1
                bx = node.x_mm + start * mw
                bw = (i - start) * mw
                lines.append(f'{indent}  <rect x="{bx:.4f}" y="{node.y_mm:.4f}" width="{bw:.4f}" height="{node.h_mm:.4f}" fill="{fg}" />')
            else:
                i += 1
        lines.append(f"{indent}</g>")
    elif node.kind == "image" and node.src:
        href = _embed_image_data_uri(base_dir, node.src)
        par = "xMidYMid slice" if node.fit == "cover" else ("xMidYMid meet" if node.fit == "contain" else "none")
        lines.append(
            f'{indent}<image id="{escape(node.id)}" x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" '
            f'width="{node.w_mm:.4f}" height="{node.h_mm:.4f}" preserveAspectRatio="{par}" '
            f'href="{href}"{common} />'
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
        if node.overflow == "clip" and node.w_mm > 0 and node.h_mm > 0:
            cid = f"clip_{node.id}"
            lines.append(
                f'{indent}<clipPath id="{escape(cid)}"><rect x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" '
                f'width="{node.w_mm:.4f}" height="{node.h_mm:.4f}" /></clipPath>'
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
        tx = f' transform="translate({node.x_mm:.4f},{node.y_mm:.4f})"' if (node.x_mm or node.y_mm) else ""
        lines.append(f'{indent}<g id="{escape(node.id)}"{tx}{common}>')
        for ch in node.children:
            lines.extend(_render_node_svg(ch, base_dir, indent + "  "))
        lines.append(f"{indent}</g>")

    return lines


def export_svg(gir: GIRDocument, out_path: str | Path, page_index: int = 0, include_bleed: bool = False) -> Path:
    page: GIRPage = gir.pages[page_index]
    box = page.bleed_box if include_bleed else page.trim_box

    defs: List[str] = []
    for layer in page.layers:
        if layer.visible:
            for node in layer.nodes:
                _collect_defs(node, defs)

    lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{box.w_mm:.4f}mm" height="{box.h_mm:.4f}mm" '
        f'viewBox="{box.x_mm:.4f} {box.y_mm:.4f} {box.w_mm:.4f} {box.h_mm:.4f}" '
        f'data-gsl-version="{escape(gir.gsl_version)}" data-gir-hash="{gir.source_hash[:16]}">',
    ]
    if defs:
        lines.append("  <defs>")
        lines.extend(defs)
        lines.append("  </defs>")

    for layer in page.layers:
        if not layer.visible:
            continue
        op = f' opacity="{layer.opacity:.4f}"' if layer.opacity < 1.0 else ""
        lines.append(f'  <g id="layer-{escape(layer.id)}"{op}>')
        for node in layer.nodes:
            lines.extend(_render_node_svg(node, gir.base_dir, "    "))
        lines.append("  </g>")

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
