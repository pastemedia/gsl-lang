"""Normalize SVG viewport and local transforms to millimetres before AST lowering."""
from io import StringIO
import re
import xml.etree.ElementTree as ET

from svgelements import Circle, Path, Rect, SVG, Shape, SimpleLine, Text

from ..diagnostics import Diagnostic
from ..units import Length


def normalize(root, diagnostics, span):
    def warn(code, message):
        diagnostics.append(Diagnostic(code, "warning", message, span=span))

    def clean(parent):
        for child in list(parent):
            tag = child.tag.split("}")[-1].lower()
            if tag in ("script", "foreignobject"):
                warn("GSL-SVG-001", f"Removed SVG {tag}")
            elif any(key.endswith("href") for key in child.attrib):
                warn("GSL-SVG-002", f"Skipped referenced SVG {tag}")
            elif tag in ("g", "rect", "circle", "ellipse", "line", "path", "polygon", "polyline", "text"):
                clean(child)
                continue
            else:
                warn("GSL-SVG-003", f"Unsupported SVG element {tag} skipped")
            parent.remove(child)

    clean(root)
    # Normalize physical units explicitly to avoid library rounding at page boundaries.
    for element in root.iter():
        for key, raw in list(element.attrib.items()):
            match = re.fullmatch(r"([-+.0-9]+)(mm|cm|pt|in|pc)", raw.strip())
            if match:
                value, unit = match.groups()
                pixels = float(value) * 16 if unit == "pc" else Length.from_value(value, unit).mm * 96 / 25.4
                element.set(key, str(pixels))
    svg = SVG.parse(StringIO(ET.tostring(root, encoding="unicode")), ppi=96, on_error="raise")
    factor = 25.4 / 96

    def mm(value):
        return f"{value * factor:.8f}mm"

    out = ET.Element("svg", width=mm(svg.width), height=mm(svg.height))
    for el in svg.elements():
        if not isinstance(el, (Shape, Text)):
            continue
        attrs = {}
        if el.id:
            attrs["id"] = el.id
        for key in ("fill", "stroke"):
            color = getattr(el, key)
            attrs[key] = color.hex if color is not None and color.value is not None else "none"
        if attrs["stroke"] != "none":
            attrs["stroke-width"] = mm(el.implicit_stroke_width)
        if "opacity" in el.values:
            attrs["opacity"] = str(float(el.values["opacity"]))
        if isinstance(el, Text):
            x, y = el.transform.point_in_matrix_space((el.x, el.y))
            if el.transform.b or el.transform.c:
                warn("GSL-SVG-004", "Imported transformed text at its anchor without glyph rotation")
            ET.SubElement(out, "text", x=mm(x), y=mm(y), **attrs).text = el.text
        elif isinstance(el, SimpleLine):
            line = Path(el)
            line.reify()
            start, end = line.first_point, line.current_point
            ET.SubElement(out, "line", x1=mm(start.x), y1=mm(start.y),
                          x2=mm(end.x), y2=mm(end.y), **attrs)
        elif isinstance(el, Rect) and el.transform.is_identity() and not (el.rx or el.ry):
            ET.SubElement(out, "rect", x=mm(el.x), y=mm(el.y), width=mm(el.width), height=mm(el.height), **attrs)
        elif isinstance(el, Circle) and el.transform.is_identity() and el.rx == el.ry:
            ET.SubElement(out, "circle", cx=mm(el.cx), cy=mm(el.cy), r=mm(el.rx), **attrs)
        else:
            path = Path(el)
            path.approximate_arcs_with_cubics()
            path *= f"scale({factor})"
            path.reify()
            data = path.d(relative=False, smooth=False)
            data = re.sub(r"[-+]?\d+(?:\.\d+)?[eE][-+]?\d+", lambda m: f"{float(m[0]):.9f}", data)
            ET.SubElement(out, "path", d=data, **attrs)
    return out
