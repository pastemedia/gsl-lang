"""Verify proposed source changes for layout containers, text and images."""
from collections import Counter
from math import ceil
from pathlib import Path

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
                if count <= 4:
                    # Rebalance space for a wide or tall nested container
                    # without changing the number or order of tracks.
                    for index in range(count):
                        yield prop, " ".join("2fr" if i == index else "1fr" for i in range(count))
        if "areas" not in fields:
            for count in range(max(1, nx - 1), max(0, nx - 5), -1):
                yield "columns", str(count)
    # Try smaller gutters for overflow and larger ones for collisions.
    for width in (gap * .75, gap * .5, 0., gap + 1., gap + 2., gap + 4., gap + 8.):
        if abs(width - gap) > .001:
            yield "gap", f"{width:.6f}".rstrip("0").rstrip(".") + "mm"


def _replacement(source, starts, owner, fields, prop, value):
    def offset(line, col):
        return starts[line - 1] + col - 1

    if prop not in fields:
        end = offset(owner.span.end_line, owner.span.end_col) - 1
        return end, end, f" {prop}: {value}; "
    values = fields[prop].values
    if not values or any(not isinstance(v, (NumberValue, IdentValue)) for v in values):
        return None
    first, last = values[0].span, values[-1].span
    start, end = offset(first.line, first.col), offset(last.end_line, last.end_col)
    if "/*" in source[start:end] or "//" in source[start:end]:
        return None
    return start, end, value


def _apply(source, *replacements):
    for start, end, value in sorted(replacements, reverse=True):
        source = source[:start] + value + source[end:]
    return source


def _errors(report):
    return Counter((d["code"], d.get("node_id"), d.get("overlap", {}).get("first"),
                    next((v["page"] for v in d.values() if isinstance(v, dict) and "page" in v), None))
                   for d in report["diagnostics"] if d["severity"] == "error")


def _sized_frames(gir):
    return {(page.id, n.id) for page in gir.pages for layer in page.layers
            if layer.visible for n, _, _ in node_frames(layer.nodes) if n.w_mm > 0 and n.h_mm > 0}


def _review(project, source, brief, profile, seen, *, auto_layout=True):
    from .sdk import GSLProject

    candidate = GSLProject(source, project.base_dir, project.source_path, project.variables,
                           variant=project.variant, time_seconds=project.time_seconds)
    if not seen.examine(candidate.revision):
        return None
    try:
        return candidate, candidate._review_draft(brief=brief, profile=profile, auto_layout=auto_layout)
    except GSLError:
        return None


def try_reflow(project, targets, report, brief, profile, seen):
    starts = [0] + [i + 1 for i, c in enumerate(project.source) if c == "\n"]
    original = _sized_frames(project.gir)
    errors = _errors(report)
    jobs = {}
    for issue in report["diagnostics"]:
        context = issue.get("layout")
        if context:
            for name in reversed(context["group_path"]):
                jobs.setdefault((context["page"], name), None)
        clip = issue.get("clip")
        if clip and clip["group_path"]:
            for name in reversed(clip["group_path"]):
                jobs.setdefault((clip["page"], name), None)
        spacing = issue.get("spacing")
        if spacing:
            for key, (_, _, node) in targets.items():
                if key[0] == spacing["page"] and node.layout_mode:
                    ids = {n.id for n in node.children}
                    if {spacing["first"], spacing["second"]} <= ids:
                        jobs[key] = spacing["required_mm"]
    edits = {}
    for key, requested in jobs.items():
        if key not in targets:
            continue
        owner, _, group = targets[key]
        fields = {d.name: d for d in owner.body if isinstance(d, Declaration)}
        if not group.layout_mode or "layout" not in fields or owner.kind != "group":
            continue
        for prop, value in _alternatives(group, fields, requested):
            patch = _replacement(project.source, starts, owner, fields, prop, value)
            if not patch or project.source[patch[0]:patch[1]] == patch[2]:
                continue
            change = {"page": key[0], "node_id": key[1], "reason": "reflow",
                      "layout": group.layout_mode, "property": prop, "value": value}
            edits.setdefault(key, []).append((patch, change))

    def plans():
        for alternatives in edits.values():
            for edit in alternatives:
                yield (edit,)
        # Pair an inner reflow with a track change in an ancestor. Never
        # apply an intermediate layout with new failures to the project.
        remaining = 16
        for issue in report["diagnostics"]:
            layout = issue.get("layout")
            if not layout:
                continue
            page, path = layout["page"], layout["group_path"]
            for name in reversed(path[:-1]):
                for outer in edits.get((page, name), []):
                    if outer[1]["property"] not in ("columns", "rows"):
                        continue
                    for inner in edits.get((page, path[-1]), []):
                        if inner[1]["property"] not in ("wrap", "columns", "rows"):
                            continue
                        yield outer, inner
                        remaining -= 1
                        if not remaining:
                            return

    for plan in plans():
        source = _apply(project.source, *(patch for patch, _ in plan))
        checked = _review(project, source, brief, profile, seen)
        if not checked:
            continue
        candidate, result = checked
        if not _errors(result) < errors:
            continue
        affected = {(change["page"], change["node_id"]) for _, change in plan}
        if any((d.get("layout", {}).get("page"), d.get("node_id")) in affected
               for d in result["diagnostics"]):
            continue
        if not original <= _sized_frames(candidate.gir):
            continue
        return candidate, result, [change for _, change in plan]
    return None


def _text_options(project, key, parents, node, fields, minimum, single=False):
    """Prefer growing a plain, independently placed frame to reducing type."""
    if ("content" not in fields or "fit-text" in fields or node.reading_text is not None
            or node.children or node.kind != "text" or not (node.overflowed or single)):
        return
    size = fields.get("size")
    if (not single and parents == () and size and len(size.values) == 2 and not node.rotate_deg
            and all(isinstance(v, NumberValue) and v.unit == "mm" for v in size.values)):
        page = next(p for p in project.gir.pages if p.id == key[0])
        height = ceil(len(node.wrapped_lines) * node.line_height * node.font_size_pt * 25.4 / 72 * 10) / 10
        if node.h_mm < height <= page.trim_box.h_mm - page.safe_inset_mm - node.y_mm:
            yield "size", f"{size.values[0].raw}mm {height:g}mm", "grow-text"
    if project.gir.gsl_version == "0.8":
        floor = max(9., minimum, ceil(node.font_size_pt * .75 * 10) / 10)
        if floor < node.font_size_pt:
            yield "fit-text", f"{floor:g}pt" + (" 1" if single else ""), "fit-text"


def try_content(project, targets, report, brief, profile, seen, *, auto_layout=True):
    """Try one text or image correction. Advisory crops must keep the design passing."""
    from .brief import read_brief

    starts = [0] + [i + 1 for i, c in enumerate(project.source) if c == "\n"]
    errors = _errors(report)
    spec = read_brief(Path(brief)) if brief else None
    minimum = spec.minimum if spec else 0.
    approved = {name for name, _, _ in spec.approved} if spec else set()
    crops = {(s["page"], s["node_id"]): s for s in report["crop_suggestions"]}
    for key, (owner, parents, node) in targets.items():
        fields = {d.name: d for d in owner.body if isinstance(d, Declaration)}
        crop = crops.get(key)
        if crop and (report["passed"] or crop.get("required")) and "crop-anchor" not in fields:
            if "move_mm" in crop:
                at = fields.get("at")
                if (parents is None or not at or len(at.values) != 2 or
                        any(not isinstance(v, NumberValue) or v.unit != "mm" or abs(v.value - pos) > .001
                            for v, pos in zip(at.values, (node.x_mm, node.y_mm)))):
                    continue
                moves = [crop["move_mm"], *crop["alternative_moves_mm"]]
                options = [("at", " ".join(f"{v.value + delta:.6f}mm" for v, delta in zip(at.values, move)),
                            "smart-crop") for move in moves]
            elif "fit" in crop:
                options = [("fit", crop["fit"], "smart-crop")]
            else:
                options = [("crop-anchor", crop["anchor"], "smart-crop")]
        elif auto_layout and (node.overflowed or (key[1] in approved and len(node.wrapped_lines) > 1)):
            options = _text_options(project, key, parents, node, fields, minimum, key[1] in approved)
        else:
            continue
        for index, (prop, value, reason) in enumerate(options):
            patch = _replacement(project.source, starts, owner, fields, prop, value)
            if not patch:
                continue
            checked = _review(project, _apply(project.source, patch), brief, profile, seen, auto_layout=auto_layout)
            if not checked:
                continue
            candidate, result = checked
            if reason == "smart-crop" and not crop.get("required"):
                if not result["passed"]:
                    continue
            elif not _errors(result) < errors:
                continue
            updated = next((n for p in candidate.gir.pages if p.id == key[0] for layer in p.layers
                            for n, _, _ in node_frames(layer.nodes) if n.id == key[1]), None)
            if updated is None or updated.overflowed or updated.content != node.content:
                continue
            change = {"page": key[0], "node_id": key[1], "reason": reason, "property": prop, "value": value}
            if reason == "smart-crop":
                if prop == "at":
                    change["move_mm"] = moves[index]
                    if any(abs(actual - old - delta) > .001 for actual, old, delta in zip(
                            (updated.x_mm, updated.y_mm), (node.x_mm, node.y_mm), moves[index])):
                        continue
                elif (updated.fit if prop == "fit" else updated.crop_anchor) != value:
                    continue
                if "visible_fraction" in crop:
                    change["visible_fraction"] = crop["visible_fraction"]
                    # A translated image can cover another detected subject.
                    previous = {(s["page"], s["node_id"], s["kind"], tuple(s["box"])): s["visible"]
                                for s in report["subjects"]}
                    if any(s["visible"] < previous.get((s["page"], s["node_id"], s["kind"], tuple(s["box"])), 0)
                           for s in result["subjects"]):
                        continue
                metric = "subject_fraction" if "subject_fraction" in crop else "detail_fraction"
                change[metric] = crop[metric]
            else:
                change["font_size_pt"] = round(updated.font_size_pt, 3)
            return candidate, result, change
    return None
