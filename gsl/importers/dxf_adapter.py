"""Pure-Python DXF-lite dieline importer for packaging & cutting plates.

Converts DXF LINE, CIRCLE, and LWPOLYLINE entities into a GSL @plate die-cut layer
so packaging CAD outlines can be placed directly onto GSL documents.
"""

from __future__ import annotations

from typing import List, Tuple


def _read_pairs(dxf_text: str) -> List[Tuple[str, str]]:
    lines = [ln.strip() for ln in dxf_text.splitlines()]
    pairs: List[Tuple[str, str]] = []
    for i in range(0, len(lines) - 1, 2):
        pairs.append((lines[i], lines[i + 1]))
    return pairs


def import_dxf_to_gsl_plate(dxf_text: str, plate_name: str = "die-cut", ink_name: str = "DieCut") -> str:
    """Parse basic DXF entities into GSL source containing a @plate and vector layer."""
    pairs = _read_pairs(dxf_text)
    entities: List[Tuple[str, List[Tuple[str, str]]]] = []
    in_entities = False
    cur_type = ""
    cur_data: List[Tuple[str, str]] = []

    for code, val in pairs:
        if code == "2" and val.upper() == "ENTITIES":
            in_entities = True
            continue
        if in_entities and code == "0" and val.upper() == "ENDSEC":
            if cur_type:
                entities.append((cur_type, cur_data))
            break
        if not in_entities:
            continue
        if code == "0":
            if cur_type:
                entities.append((cur_type, cur_data))
            cur_type = val.upper()
            cur_data = []
        else:
            cur_data.append((code, val))

    node_lines: List[str] = []
    min_x, min_y, max_x, max_y = 1e9, 1e9, -1e9, -1e9

    def track(x: float, y: float) -> None:
        nonlocal min_x, min_y, max_x, max_y
        min_x = min(min_x, x)
        min_y = min(min_y, y)
        max_x = max(max_x, x)
        max_y = max(max_y, y)

    idx = 0
    for etype, edata in entities:
        idx += 1
        d = {}
        for k, v in edata:
            d.setdefault(k, []).append(v)

        if etype == "LINE":
            try:
                x1 = float(d["10"][0])
                y1 = float(d["20"][0])
                x2 = float(d["11"][0])
                y2 = float(d["21"][0])
            except (KeyError, ValueError):
                continue
            track(x1, y1)
            track(x2, y2)
            node_lines.append(
                f'      line dxf_line_{idx} {{ at: {x1:.3f}mm {y1:.3f}mm; to: {x2:.3f}mm {y2:.3f}mm; '
                f'stroke: spot("{ink_name}", cmyk(0%, 100%, 0%, 0%)); stroke-width: 0.25mm; plate: {plate_name}; }}'
            )
        elif etype == "CIRCLE":
            try:
                cx = float(d["10"][0])
                cy = float(d["20"][0])
                r = float(d["40"][0])
            except (KeyError, ValueError):
                continue
            track(cx - r, cy - r)
            track(cx + r, cy + r)
            node_lines.append(
                f'      circle dxf_circle_{idx} {{ at: {cx:.3f}mm {cy:.3f}mm; radius: {r:.3f}mm; '
                f'fill: none; stroke: spot("{ink_name}", cmyk(0%, 100%, 0%, 0%)); stroke-width: 0.25mm; plate: {plate_name}; }}'
            )
        elif etype == "LWPOLYLINE":
            xs = d.get("10", [])
            ys = d.get("20", [])
            closed = False
            if "70" in d:
                try:
                    closed = bool(int(d["70"][0]) & 1)
                except ValueError:
                    closed = False
            pts: List[Tuple[float, float]] = []
            for sx, sy in zip(xs, ys):
                try:
                    px, py = float(sx), float(sy)
                    pts.append((px, py))
                    track(px, py)
                except ValueError:
                    continue
            if len(pts) >= 2:
                parts = [f"M {pts[0][0]:.3f} {pts[0][1]:.3f}"] + [f"L {px:.3f} {py:.3f}" for px, py in pts[1:]]
                if closed:
                    parts.append("Z")
                d_str = " ".join(parts)
                node_lines.append(
                    f'      path dxf_poly_{idx} {{ d: "{d_str}"; fill: none; '
                    f'stroke: spot("{ink_name}", cmyk(0%, 100%, 0%, 0%)); stroke-width: 0.25mm; plate: {plate_name}; }}'
                )

    w = max(10.0, (max_x - min_x) if max_x > min_x else 100.0)
    h = max(10.0, (max_y - min_y) if max_y > min_y else 100.0)

    body = "\n".join(node_lines) if node_lines else ""
    return f"""@version 0.6;

@plate {plate_name} {{
  type: cutting;
  ink-name: "{ink_name}";
  overprint: true;
}}

document dxf_dieline {{
  size: {w:.2f}mm {h:.2f}mm;
  bleed: 3mm;
  safe-inset: 3mm;

  page front {{
    layer {plate_name}_layer {{
{body}
    }}
  }}
}}
"""
