"""GSL 0.8 group layout. Resolve all positions and sizes into ordinary GIR frames."""
import math
from itertools import accumulate

from .ast_nodes import FunctionValue, IdentValue, NumberValue, StringValue
from .lowering import fail


def keyword(fields, key, default, choices):
    if key not in fields:
        return default
    d = fields[key]
    if len(d.values) != 1 or not isinstance(d.values[0], IdentValue) or d.values[0].name not in choices:
        fail(d, f"Expected {key} from {', '.join(choices)}")
    return d.values[0].name


def tracks(decl, compiler):
    values = decl.values
    if len(values) == 1 and isinstance(values[0], NumberValue) and not values[0].unit:
        values = [FunctionValue("repeat", [values[0], NumberValue(1, "1", "fr", decl.span)], decl.span)]
    result = []
    for item in values:
        count = 1
        if isinstance(item, FunctionValue) and item.name == "repeat":
            if len(item.args) != 2:
                fail(item, "Expected repeat(count, track)")
            n, item = item.args
            if not isinstance(n, NumberValue) or n.unit or not n.value.is_integer() or not 1 <= n.value <= 1024:
                fail(n, "Grid repeat count must be an integer from 1 to 1024")
            count = int(n.value)
        if len(result) + count > 1024:
            fail(decl, "Grid exceeds 1024 tracks")
        if isinstance(item, IdentValue) and item.name == "auto":
            track = ("auto", 0.)
        elif isinstance(item, NumberValue) and item.unit == "fr":
            if not math.isfinite(item.value) or item.value <= 0:
                fail(item, "Fractional tracks need a positive weight")
            track = ("fr", item.value)
        else:
            length = compiler.eval_length_mm(item)
            if length < 0:
                fail(item, "Grid track cannot be negative")
            track = ("fixed", length)
        result.extend([track] * count)
    return result


def distribute(spec, extent, gap, intrinsic, origin):
    sizes = [intrinsic[i] if kind == "auto" else value if kind == "fixed" else 0.
             for i, (kind, value) in enumerate(spec)]
    remaining = extent - gap * (len(spec) - 1) - sum(sizes)
    weight = sum(v for k, v in spec if k == "fr")
    if (remaining < -1e-8 and extent > 0) or (weight and extent <= 0):
        fail(origin, "Grid tracks require more space than the container provides")
    for i, (kind, value) in enumerate(spec):
        if kind == "fr":
            sizes[i] = max(0., remaining) * value / weight
    return sizes


def named_cells(decl, items):
    if not 1 <= len(decl.values) <= 1024 or any(not isinstance(v, StringValue) for v in decl.values):
        fail(decl, "Expected 1 to 1024 quoted area rows")
    bounds = {}
    width = None
    for y, value in enumerate(decl.values):
        row = value.value.split()
        if width is None:
            width = len(row)
        if not 1 <= width <= 1024 or len(row) != width:
            fail(value, "Area rows must have equal widths from 1 to 1024")
        for x, name in enumerate(row):
            if name == ".":
                continue
            left, top, right, _, count = bounds.get(name, (x, y, x, y, 0))
            bounds[name] = min(left, x), top, max(right, x), y, count + 1
    cells = []
    for child in items:
        if child.id not in bounds:
            fail(decl, f"Missing grid area for {child.id}")
        x, y, right, bottom, count = bounds.pop(child.id)
        if (right - x + 1) * (bottom - y + 1) != count:
            fail(decl, f"Grid area {child.id} must be rectangular")
        cells.append((x, y, right + 1, bottom + 1))
    if bounds:
        fail(decl, f"Grid area {next(iter(bounds))} has no visible child")
    return width, len(decl.values), cells


def grid(items, fields, width, height, pad, gap, compiler):
    columns = tracks(fields["columns"], compiler) if "columns" in fields else []
    rows = tracks(fields["rows"], compiler) if "rows" in fields else []
    if "areas" in fields:
        nx, ny, cells = named_cells(fields["areas"], items)
        columns = columns or [("fr", 1.)] * nx
        rows = rows or [("fr", 1.)] * ny
        if len(columns) != nx or len(rows) != ny:
            fail(fields["areas"], "Grid tracks must match area dimensions")
    else:
        columns = columns or [("fr", 1.)] * 2
        count = len(columns)
        rows += [("auto", 0.)] * max(0, math.ceil(len(items) / count) - len(rows))
        cells = [(i % count, i // count, i % count + 1, i // count + 1) for i in range(len(items))]
    for axis, (spec, extent, pos, size) in enumerate(((columns, width, "x_mm", "w_mm"),
                                                     (rows, height, "y_mm", "h_mm"))):
        natural = [0.] * len(spec)
        for child, cell in zip(items, cells):
            start, end = cell[axis], cell[axis + 2]
            if end == start + 1:
                natural[start] = max(natural[start], getattr(child, size))
        sizes = distribute(spec, extent, gap, natural, fields["layout"])
        starts = list(accumulate((s + gap for s in sizes), initial=pad))
        for child, cell in zip(items, cells):
            start, end = cell[axis], cell[axis + 2]
            setattr(child, pos, starts[start])
            fill = not getattr(child, size)
            if fill:
                setattr(child, size, sum(sizes[start:end]) + gap * (end - start - 1))
            if axis == 0 or fill:
                compiler.remeasure(child)


def flex(items, fields, width, height, pad, gap, compiler):
    direction = keyword(fields, "direction", "row", ("row", "column", "row-reverse", "column-reverse"))
    justify = keyword(fields, "justify", "start", ("start", "center", "end", "space-between", "space-around", "space-evenly"))
    align = keyword(fields, "align", "start", ("start", "center", "end", "stretch"))
    wrap = keyword(fields, "wrap", "nowrap", ("wrap", "nowrap")) == "wrap"
    vertical = direction.startswith("column")
    main, cross = ("h_mm", "w_mm") if vertical else ("w_mm", "h_mm")
    available, breadth = (height, width) if vertical else (width, height)
    lines = [[]]
    used = 0.
    for child in items:
        if vertical and align == "stretch" and not wrap:
            child.w_mm = breadth
            compiler.remeasure(child)
        size = getattr(child, main)
        if wrap and lines[-1] and used + gap + size > available + 1e-8:
            lines.append([])
            used = 0.
        used += size + (gap if lines[-1] else 0)
        lines[-1].append(child)

    offset = pad
    for line in lines:
        n = len(line)
        sizes = [getattr(child, main) for child in line]
        free = available - sum(sizes) - gap * (n - 1)
        key = "grow" if free >= 0 else "shrink"
        weights = []
        for child, size in zip(line, sizes):
            d = compiler.layout_fields.get(id(child), {}).get(key)
            factor = compiler.eval_number(d.values[0], 0, node_id=child.id) if d else float(key == "shrink")
            weights.append(factor if key == "grow" else factor * size)
        # Freeze children at zero and redistribute any remaining deficit.
        for _ in range(n + 1):
            if not sum(weights) or abs(free) <= 1e-9:
                break
            total = sum(weights)
            for i, weight in enumerate(weights):
                sizes[i] = max(0., sizes[i] + free * weight / total)
                if not sizes[i]:
                    weights[i] = 0.
            free = available - sum(sizes) - gap * (n - 1)
        for child, size in zip(line, sizes):
            setattr(child, main, size)
            compiler.remeasure(child)
        span = max(getattr(c, cross) for c in line) if wrap else breadth
        spare = max(0., free)
        extra = {"space-between": spare / max(1, n - 1), "space-around": spare / n,
                 "space-evenly": spare / (n + 1)}.get(justify, 0.)
        cursor = {"center": spare / 2, "end": spare, "space-around": extra / 2,
                  "space-evenly": extra}.get(justify, 0.)
        for child, size in zip(line, sizes):
            if align == "stretch":
                setattr(child, cross, span)
                compiler.remeasure(child)
            delta = span - getattr(child, cross)
            y = offset + {"center": delta / 2, "end": delta}.get(align, 0.)
            x = pad + (available - cursor - size if direction.endswith("-reverse") else cursor)
            child.x_mm, child.y_mm = (y, x) if vertical else (x, y)
            cursor += size + gap + extra
        offset += span + gap


def arrange(group, fields, compiler):
    layout = keyword(fields, "layout", None, ("flex", "grid"))
    if "flow" in fields:
        fail(fields["flow"], "Choose either layout or legacy flow")
    pad, gap = (compiler.eval_length_mm(fields[k].values[0]) if k in fields else 0. for k in ("padding", "gap"))
    group.layout_mode, group.layout_padding_mm, group.layout_gap_mm = layout, pad, gap
    width, height = group.w_mm - 2 * pad, group.h_mm - 2 * pad
    if min(pad, gap, width, height) < 0:
        fail(fields["layout"], "Invalid container dimensions, padding or gap")
    items = [c for c in group.children if c.visible]
    if items or "areas" in fields:
        (grid if layout == "grid" else flex)(items, fields, width, height, pad, gap, compiler)
        # Size nested containers before laying out their children.
        for child in items:
            nested = compiler.layout_fields.get(id(child), {})
            if child.kind == "group" and "layout" in nested:
                arrange(child, nested, compiler)
