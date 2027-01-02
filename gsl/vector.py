"""Canonical absolute cubic paths for boolean geometry, clipping and painting."""
from .diagnostics import Diagnostic, GSLError


def commands(data, x=0., y=0.):
    from svgelements import Path, Move, Line, Close, CubicBezier, QuadraticBezier

    path = Path(data)
    path.approximate_arcs_with_cubics()
    for segment in path:
        def coords(p):
            return p.x + x, p.y + y
        if isinstance(segment, Close):
            yield "Z", ()
        elif isinstance(segment, Move):
            yield "M", coords(segment.end)
        elif isinstance(segment, Line):
            yield "L", coords(segment.end)
        elif isinstance(segment, CubicBezier):
            yield "C", coords(segment.control1) + coords(segment.control2) + coords(segment.end)
        elif isinstance(segment, QuadraticBezier):
            c = segment.control
            yield "C", (coords((segment.start + c * 2) * (1/3)) +
                        coords((segment.end + c * 2) * (1/3)) + coords(segment.end))


def outline(node):
    from svgelements import Circle, Ellipse, Rect
    x, y, w, h = node.x_mm, node.y_mm, node.w_mm, node.h_mm
    if node.rotate_deg:
        raise ValueError("Rotate the resulting group instead of a vector operand")
    if node.kind == "rect":
        return commands(Rect(x=x, y=y, width=w, height=h, rx=node.radius_mm, ry=node.radius_mm))
    if node.kind == "circle":
        return commands(Circle(cx=x, cy=y, r=node.radius_mm))
    if node.kind == "ellipse":
        return commands(Ellipse(cx=x+w/2, cy=y+h/2, rx=w/2, ry=h/2))
    if node.kind == "path":
        return commands(node.path_d, x, y)
    raise ValueError(f"Unsupported outline {node.kind}")


def encode(segments):
    return " ".join(op + " " + " ".join(f"{v:.6f}" for v in values) for op, values in segments).strip()


def compose(node, operation=None):
    import pathops
    try:
        if len(node.children) < 2:
            raise ValueError("Expected at least two vector operands or a mask and artwork")
        if operation is None:
            node.kind = "group"
            node.clip_d = encode(outline(node.children.pop(0)))
            if not node.clip_d:
                raise ValueError("Empty mask")
            return
        result = None
        for child in node.children:
            path = pathops.Path()
            for op, points in outline(child):
                {"M": path.moveTo, "L": path.lineTo, "C": path.cubicTo, "Z": path.close}[op](*points)
            result = path if result is None else pathops.op(result, path, pathops.PathOp[operation.upper()])
        names = {"moveTo": "M", "lineTo": "L", "curveTo": "C", "qCurveTo": "Q", "closePath": "Z"}
        node.path_d = encode((names[op], [v for p in points for v in p]) for op, points in result.segments)
        node.kind, node.children = "path", []
    except (pathops.PathOpsError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise GSLError([Diagnostic("GSL-VECTOR-001", "error", str(exc), node.source_span, node.id)]) from exc


def path_mask(data, size, x, y, ppi, stroke=0):
    import cairocffi as cairo
    from PIL import Image
    surface = cairo.ImageSurface(cairo.FORMAT_A8, *size)
    context = cairo.Context(surface)
    context.translate(x, y)
    context.scale(ppi/25.4, ppi/25.4)
    operations = {"M": context.move_to, "L": context.line_to, "C": context.curve_to, "Z": context.close_path}
    for op, coords in commands(data):
        operations[op](*coords)
    if stroke:
        context.set_line_width(stroke)
        context.stroke()
    else:
        context.fill()
    return Image.frombytes("L", size, bytes(surface.get_data()), "raw", "L", surface.get_stride())
