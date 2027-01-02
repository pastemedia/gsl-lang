"""Try source-preserving edits to a layout container and verify each reflow."""
from collections import Counter

from .ast_nodes import Declaration, IdentValue, NumberValue
from .diagnostics import GSLError
from .display import node_frames


def _alternatives(group, fields, requested):
    items = [n for n in group.children if n.visible]
    gap = group.layout_gap_mm
    if requested is not None:
        yield "gap", f"{requested:g}mm"
    if group.layout_mode == "flex":
        yield "wrap", "wrap"
        yield "justify", "space-between"
        yield "justify", "center"
        yield "align", "center"
    else:
        # Keep the named area topology. Intrinsic tracks let a wide item
        # borrow room from a narrower neighbor without shrinking its copy.
        from .layout import named_cells
        if "areas" in fields:
            nx, ny, _ = named_cells(fields["areas"], items)
        else:
            nx = len({round(n.x_mm, 6) for n in items})
            ny = len({round(n.y_mm, 6) for n in items})
        for prop, count in (("columns", nx), ("rows", ny)):
            if 1 < count <= 32:
                yield prop, " ".join(["auto"] * count)
                yield prop, str(count)
        if "areas" not in fields:
            for count in range(max(1, nx - 1), max(0, nx - 5), -1):
                yield "columns", str(count)
    # Try smaller gutters for overflow and larger ones for collisions.
    for width in (gap * .75, gap * .5, 0., gap + 1., gap + 2., gap + 4., gap + 8.):
        if abs(width - gap) > .001:
            yield "gap", f"{width:.6f}".rstrip("0").rstrip(".") + "mm"


def _patch(source, starts, owner, fields, prop, value):
    def offset(line, col):
        return starts[line - 1] + col - 1

    if prop not in fields:
        end = offset(owner.span.end_line, owner.span.end_col) - 1
        return source[:end] + f" {prop}: {value}; " + source[end:]
    values = fields[prop].values
    if not values or any(not isinstance(v, (NumberValue, IdentValue)) for v in values):
        return None
    first, last = values[0].span, values[-1].span
    start, end = offset(first.line, first.col), offset(last.end_line, last.end_col)
    if "/*" in source[start:end] or "//" in source[start:end]:
        return None
    return source[:start] + value + source[end:]


def _errors(report):
    return Counter((d["code"], d.get("node_id"), d.get("overlap", {}).get("first"),
                    next((v["page"] for v in d.values() if isinstance(v, dict) and "page" in v), None))
                   for d in report["diagnostics"] if d["severity"] == "error")


def _sizes(gir):
    return {(page.id, n.id): (n.w_mm, n.h_mm) for page in gir.pages for layer in page.layers
            if layer.visible for n, _, _ in node_frames(layer.nodes) if n.w_mm > 0 and n.h_mm > 0}


def try_reflow(project, targets, report, brief, profile, seen):
    from .sdk import GSLProject

    starts = [0] + [i + 1 for i, c in enumerate(project.source) if c == "\n"]
    original = _sizes(project.gir)
    errors = _errors(report)
    jobs = {}
    for issue in report["diagnostics"]:
        context = issue.get("layout")
        if context:
            jobs.setdefault((context["page"], issue["node_id"]), None)
        clip = issue.get("clip")
        if clip and clip["group_path"]:
            jobs.setdefault((clip["page"], clip["group_path"][-1]), None)
        spacing = issue.get("spacing")
        if spacing:
            for key, (_, _, node) in targets.items():
                if key[0] == spacing["page"] and node.layout_mode:
                    ids = {n.id for n in node.children}
                    if {spacing["first"], spacing["second"]} <= ids:
                        jobs[key] = spacing["required_mm"]
    for key, requested in jobs.items():
        if key not in targets:
            continue
        owner, _, group = targets[key]
        fields = {d.name: d for d in owner.body if isinstance(d, Declaration)}
        if not group.layout_mode or "layout" not in fields or owner.kind != "group":
            continue
        for prop, value in _alternatives(group, fields, requested):
            source = _patch(project.source, starts, owner, fields, prop, value)
            if not source:
                continue
            candidate = GSLProject(source, project.base_dir, project.source_path, project.variables,
                                   variant=project.variant, time_seconds=project.time_seconds)
            if candidate.revision in seen:
                continue
            try:
                result = candidate.review(brief=brief, profile=profile, auto_layout=True)
            except GSLError:
                continue
            # Accept only a strict reduction in errors and no lost frames.
            if not _errors(result) < errors:
                continue
            if any(d.get("layout", {}).get("page") == key[0] and d.get("node_id") == key[1]
                   for d in result["diagnostics"]):
                continue
            if not original.keys() <= _sizes(candidate.gir).keys():
                continue
            change = {"page": key[0], "node_id": key[1], "reason": "reflow",
                      "layout": group.layout_mode, "property": prop, "value": value}
            return candidate, result, change
    return None
