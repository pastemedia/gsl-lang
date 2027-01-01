"""Vector SVG exporter for GSL GIR v0.1."""

from __future__ import annotations

import base64
from html import escape
import mimetypes
from pathlib import Path
from typing import List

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


def _render_node_svg(node: GIRNode, base_dir: str, indent: str = "    ") -> List[str]:
    if not node.visible:
        return []
    lines: List[str] = []
    op_attr = f' opacity="{node.opacity:.4f}"' if node.opacity < 1.0 else ""
    fill_attr = f' fill="{node.fill.to_svg_color()}"' if node.fill else ' fill="none"'
    stroke_attr = (
        f' stroke="{node.stroke.to_svg_color()}" stroke-width="{node.stroke_width_mm:.4f}"'
        if (node.stroke and not node.stroke.is_none)
        else ""
    )

    if node.kind == "rect":
        rx = f' rx="{node.radius_mm:.4f}" ry="{node.radius_mm:.4f}"' if node.radius_mm > 0 else ""
        lines.append(
            f'{indent}<rect id="{escape(node.id)}" x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" '
            f'width="{node.w_mm:.4f}" height="{node.h_mm:.4f}"{rx}{fill_attr}{stroke_attr}{op_attr} />'
        )
    elif node.kind == "circle":
        lines.append(
            f'{indent}<circle id="{escape(node.id)}" cx="{node.x_mm:.4f}" cy="{node.y_mm:.4f}" '
            f'r="{node.radius_mm:.4f}"{fill_attr}{stroke_attr}{op_attr} />'
        )
    elif node.kind == "ellipse":
        cx = node.x_mm + node.w_mm / 2.0
        cy = node.y_mm + node.h_mm / 2.0
        lines.append(
            f'{indent}<ellipse id="{escape(node.id)}" cx="{cx:.4f}" cy="{cy:.4f}" '
            f'rx="{node.w_mm / 2.0:.4f}" ry="{node.h_mm / 2.0:.4f}"{fill_attr}{stroke_attr}{op_attr} />'
        )
    elif node.kind == "line":
        lines.append(
            f'{indent}<line id="{escape(node.id)}" x1="{node.x_mm:.4f}" y1="{node.y_mm:.4f}" '
            f'x2="{node.to_x_mm:.4f}" y2="{node.to_y_mm:.4f}"{stroke_attr}{op_attr} />'
        )
    elif node.kind == "path":
        tx = f' transform="translate({node.x_mm:.4f},{node.y_mm:.4f})"' if (node.x_mm or node.y_mm) else ""
        lines.append(
            f'{indent}<path id="{escape(node.id)}" d="{escape(node.path_d)}"{tx}{fill_attr}{stroke_attr}{op_attr} />'
        )
    elif node.kind == "image" and node.src:
        href = _embed_image_data_uri(base_dir, node.src)
        par = "xMidYMid slice" if node.fit == "cover" else ("xMidYMid meet" if node.fit == "contain" else "none")
        lines.append(
            f'{indent}<image id="{escape(node.id)}" x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" '
            f'width="{node.w_mm:.4f}" height="{node.h_mm:.4f}" preserveAspectRatio="{par}" '
            f'href="{href}"{op_attr} />'
        )
    elif node.kind == "text":
        font_mm = Length.from_value(node.font_size_pt, "pt").mm
        line_step_mm = font_mm * node.line_height
        anchor = "middle" if node.text_align == "center" else ("end" if node.text_align == "right" else "start")
        tx = node.x_mm + (node.w_mm / 2.0 if node.text_align == "center" else (node.w_mm if node.text_align == "right" else 0.0))
        ty = node.y_mm + font_mm * 0.85
        clip_attr = ""
        if node.overflow == "clip" and node.w_mm > 0 and node.h_mm > 0:
            cid = f"clip_{node.id}"
            lines.append(
                f'{indent}<clipPath id="{escape(cid)}"><rect x="{node.x_mm:.4f}" y="{node.y_mm:.4f}" '
                f'width="{node.w_mm:.4f}" height="{node.h_mm:.4f}" /></clipPath>'
            )
            clip_attr = f' clip-path="url(#{escape(cid)})"'
        lines.append(
            f'{indent}<text id="{escape(node.id)}" x="{tx:.4f}" y="{ty:.4f}" '
            f'font-family="{escape(node.font_family)}, Noto Sans, sans-serif" '
            f'font-size="{font_mm:.4f}" font-weight="{node.font_weight}" '
            f'text-anchor="{anchor}"{fill_attr}{op_attr}{clip_attr}>'
        )
        for li, ln in enumerate(node.wrapped_lines or [node.content]):
            dy = "0" if li == 0 else f"{line_step_mm:.4f}"
            lines.append(f'{indent}  <tspan x="{tx:.4f}" dy="{dy}">{escape(ln)}</tspan>')
        lines.append(f"{indent}</text>")
    elif node.kind == "group":
        tx = f' transform="translate({node.x_mm:.4f},{node.y_mm:.4f})"' if (node.x_mm or node.y_mm) else ""
        lines.append(f'{indent}<g id="{escape(node.id)}"{tx}{op_attr}>')
        for ch in node.children:
            lines.extend(_render_node_svg(ch, base_dir, indent + "  "))
        lines.append(f"{indent}</g>")

    return lines


def export_svg(gir: GIRDocument, out_path: str | Path, page_index: int = 0, include_bleed: bool = False) -> Path:
    page: GIRPage = gir.pages[page_index]
    box = page.bleed_box if include_bleed else page.trim_box

    lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{box.w_mm:.4f}mm" height="{box.h_mm:.4f}mm" '
        f'viewBox="{box.x_mm:.4f} {box.y_mm:.4f} {box.w_mm:.4f} {box.h_mm:.4f}" '
        f'data-gsl-version="{escape(gir.gsl_version)}" data-gir-hash="{gir.source_hash[:16]}">',
    ]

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
