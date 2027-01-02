"""Bounded source corrections for design briefs. Never edit a shared definition."""
from copy import copy
from json import dumps
from pathlib import Path
from tempfile import NamedTemporaryFile
import os

from .ast_nodes import ColorHexValue, Declaration, Directive, IdentValue, Node, NumberValue, ReferenceValue, StringValue
from .diagnostics import Diagnostic, GSLError, ExitCode
from .display import display_list
from .lowering import nodes
from .parser import parse_file
from .subjects import detection_session
from .repair_history import RepairHistory


def _fail(message):
    raise GSLError([Diagnostic("GSL-REPAIR-001", "error", message)], ExitCode.IO_OR_SECURITY_ERROR)


def _targets(project):
    # Match the actual source span as IDs can repeat across pages. Exclude
    # generated copies, imported definitions, templates and masters.
    path = (project.source_path or project.base_dir / "<memory>").resolve()
    module = parse_file(path, source=project.source)
    colors = {}
    for block in module.items:
        if isinstance(block, Directive) and block.name in ("tokens", "palette"):
            for field in block.body or []:
                if (isinstance(field, Declaration) and len(field.values) == 1
                        and isinstance(field.values[0], ColorHexValue)):
                    colors[f"{block.args[0].name}.{field.name}"] = field.values[0].raw.lower()
    movable = {"text", "image", "rect", "circle", "ellipse", "group", "path", "star", "polygon"}
    authored = {n.span: n for n in nodes(module.items) if n.kind in movable and n.span.file == str(path)}
    # Layout-managed children must be corrected through the grid or flex
    # container. Never substitute local numbers for generated placement.
    managed = {child.span for group in authored.values() if group.kind == "group"
               and any(isinstance(d, Declaration) and d.name == "layout" for d in group.body)
               for child in group.body if isinstance(child, Node)}
    targets = {}
    for page in project.gir.pages:
        for layer in display_list(page):
            if layer.locked or layer.opacity <= 0:
                continue
            def visit(items, path=()):
                for node in items:
                    if not node.visible or node.opacity <= 0:
                        continue
                    yield node, path
                    yield from visit(node.children, path + (node.id,))

            for node, parents in visit(layer.nodes):
                source = authored.get(node.source_span)
                if source and source.name == node.id:
                    targets[page.id, node.id] = source, None if source.span in managed else parents, node
    return targets, colors


def _restore_approved(project, brief, report):
    """Restore only unambiguous authored literals bound to typed approvals."""
    from .brief import read_brief
    problems = {d["node_id"]: d["span"] for d in report["diagnostics"]
                if d["code"] == "GSL-COPY-005" and "span" in d}
    if not problems:
        return project.source, []
    targets, _ = _targets(project)
    source = project.source
    starts = [0] + [i + 1 for i, c in enumerate(source) if c == "\n"]
    edits, changes = [], []
    for name, kind, value in read_brief(Path(brief)).approved:
        matches = [(page, node, paint) for (page, key), (node, _, paint) in targets.items()
                   if key == name and node.kind == "text" and node.span.to_dict() == problems.get(name)]
        if len(matches) != 1:
            continue
        page, node, paint = matches[0]
        fields = {d.name: d.values for d in node.body if isinstance(d, Declaration)}
        content = fields.get("content", [])
        if (len(content) != 1 or not isinstance(content[0], StringValue)
                or content[0].value != paint.content or paint.link_page or paint.line_links
                or any(isinstance(child, Node) for child in node.body)
                or "next-frame" in fields or "link-description" in fields):
            continue
        replacements = []
        if paint.content != value:
            replacements.append(content[0].span)
        literal = dumps(value, ensure_ascii=False)
        added = False
        if kind == "web" and paint.href != value:
            href = fields.get("href")
            if href is None and not paint.href:
                end = starts[node.span.end_line-1]+node.span.end_col-2
                edits.append((end, end, f" href:{literal}; "))
                added = True
            elif href and len(href) == 1 and isinstance(href[0], StringValue) and href[0].value == paint.href:
                replacements.append(href[0].span)
            else:
                continue
        for span in replacements:
            edits.append((starts[span.line-1]+span.col-1, starts[span.end_line-1]+span.end_col-1, literal))
        if added or replacements:
            changes.append({"page": page, "node_id": name, "reason": "restore-approved", "kind": kind})
    for start, end, value in sorted(edits, reverse=True):
        source = source[:start]+value+source[end:]
    return source, changes


def _edits(project, report):
    targets, colors = _targets(project)
    source = project.source
    starts = [0] + [i + 1 for i, c in enumerate(source) if c == "\n"]
    edits, changes = [], []

    def bounds(span):
        return starts[span.line - 1] + span.col - 1, starts[span.end_line - 1] + span.end_col - 1

    def declarations(node, key):
        return [d for d in node.body if isinstance(d, Declaration) and d.name == key]

    # Geometry can change the painted background. Recheck it before choosing colors.
    moved = set()

    def relocate(key, move, group_path=()):
        if key not in targets or key in moved:
            return False
        node, parents, paint = targets[key]
        at = declarations(node, "at")
        if parents != tuple(group_path) or len(at) != 1 or len(at[0].values) != 2:
            return False
        values = at[0].values
        if any(not isinstance(v, NumberValue) or v.unit != "mm" for v in values):
            return False
        if group_path and (abs(values[0].value - paint.x_mm) > .001 or
                           abs(values[1].value - paint.y_mm) > .001):
            return False
        for value, delta in zip(values, move):
            if delta:
                start, _ = bounds(value.span)
                number = f"{value.value + delta:.6f}".rstrip("0").rstrip(".")
                edits.append((start, start + len(value.raw), number))
        moved.add(key)
        changes.append({"page": key[0], "node_id": key[1], "move_mm": move})
        if group_path:
            changes[-1]["group_path"] = list(group_path)
        return True

    for diagnostic in report["diagnostics"]:
        rule = diagnostic.get("spacing")
        layout = diagnostic.get("composition")
        inside = diagnostic.get("inside")
        if inside and inside["move_mm"] is not None:
            key = inside["page"], diagnostic["node_id"]
            move = inside["move_mm"]
        elif layout:
            key = layout["page"], diagnostic["node_id"]
            move = layout["move_mm"]
        elif rule:
            key = rule["page"], rule["second"]
            move = rule["move_second_mm"]
        else:
            continue
        relocate(key, move)

    # Choose one collision per page, then render again before planning the
    # next move. Independent suggestions may compete for the same space.
    if not moved:
        planned = set()
        for diagnostic in report["diagnostics"]:
            clip = diagnostic.get("clip")
            if clip and clip["page"] not in planned and clip["move_mm"] is not None:
                if relocate((clip["page"], diagnostic["node_id"]), clip["move_mm"], clip["group_path"]):
                    planned.add(clip["page"])
                    changes[-1]["reason"] = "clipping"
            overlap = diagnostic.get("overlap")
            if not overlap or overlap["page"] in planned:
                continue
            for option in overlap["options"]:
                key = overlap["page"], option["node_id"]
                if relocate(key, option["move_mm"], overlap["group_path"]):
                    planned.add(key[0])
                    changes[-1]["reason"] = "overlap"
                    break

    if not moved:
        for measurement in report["contrast"]:
            color = measurement.get("suggested_fill")
            key = measurement["page"], measurement["node_id"]
            if not color or key not in targets:
                continue
            node, _, paint = targets.pop(key)
            # A screen contrast suggestion cannot authorize a different ink separation.
            if (paint.kind != "text" or paint.fill_gradient or paint.plate or paint.overprint or not paint.fill
                    or paint.fill.space != "rgb" or paint.fill.alpha != 1):
                continue
            approved = (report["profile"] or {}).get("tokens", {})
            color = next((ref for ref, literal in approved.items()
                          if literal.lower() == color.lower() and colors.get(ref) == color.lower()), color)
            fills = declarations(node, "fill")
            if not fills:
                end = bounds(node.span)[1] - 1
                edits.append((end, end, f" fill: {color}; "))
            elif len(fills) == 1 and len(fills[0].values) == 1:
                value = fills[0].values[0]
                if not isinstance(value, (ColorHexValue, IdentValue, ReferenceValue)):
                    continue
                start, end = bounds(value.span)
                if "/*" in source[start:end] or "//" in source[start:end]:
                    continue
                edits.append((start, end, color))
            else:
                continue
            changes.append({"page": key[0], "node_id": key[1], "fill": color})

    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement + source[end:]
    return source, changes


def _safe_cover_move(page, paint, move, inset):
    from .auto_layout import Box, _fits
    from .display import node_frames
    from .spacing import Frame

    margin = max(page.safe_inset_mm, inset)
    safe = Box(margin, margin, page.trim_box.w_mm-margin, page.trim_box.h_mm-margin)
    points = Frame.measure(*next(node_frames([paint]))).corners()
    xs, ys = [p.real for p in points], [p.imag for p in points]
    box = Box(min(xs), min(ys), max(xs), max(ys))
    return _fits(box.shift(*move), (), safe)


def _joint_repair(project, report, brief, profile, seen):
    """Apply a coordinated plan atomically and reject regressive candidates."""
    from .reflow import _apply, _errors, _replacement, _review

    pairs = [d["overlap"] for d in report["diagnostics"] if d.get("overlap", {}).get("joint_plans")]
    covered = set()
    for subject in report["subjects"]:
        key = subject["page"], subject["node_id"]
        if not subject["required"] or subject["obscured"] <= .01 or key in covered:
            continue
        covered.add(key)
        moves = [[{"node_id": cover["node_id"], "move_mm": delta}]
                 for cover in subject.get("frame_obstructions", []) for delta in cover.get("moves_mm", [])]
        if moves:
            pairs.append({"page": key[0], "target": key[1], "group_path": [], "joint_plans": moves[:8]})
    if not pairs:
        return None
    targets, _ = _targets(project)
    starts = [0] + [i + 1 for i, ch in enumerate(project.source) if ch == "\n"]
    errors = _errors(report)
    from .brief import read_brief
    inset = read_brief(Path(brief)).inset if covered and brief else 0.
    for pair in pairs[:6]:
        for plan in pair["joint_plans"]:
            patches, changes = [], []
            for move in plan:
                key = pair["page"], move["node_id"]
                if key not in targets:
                    break
                owner, parents, paint = targets[key]
                fields = {d.name: d for d in owner.body if isinstance(d, Declaration)}
                at = fields.get("at")
                if (parents != tuple(pair["group_path"]) or not at or len(at.values) != 2
                        or any(not isinstance(v, NumberValue) or v.unit != "mm" or abs(v.value - pos) > .001
                               for v, pos in zip(at.values, (paint.x_mm, paint.y_mm)))):
                    break
                value = " ".join(f"{v.value + d:.6f}mm" for v, d in zip(at.values, move["move_mm"]))
                patch = _replacement(project.source, starts, owner, fields, "at", value)
                if not patch:
                    break
                patches.append(patch)
                if "target" in pair:
                    page = next(p for p in project.gir.pages if p.id == key[0])
                    if not _safe_cover_move(page, paint, move["move_mm"], inset):
                        break
                    changes.append({**move, "page": key[0], "reason": "uncover-subject", "target": pair["target"]})
                else:
                    changes.append({**move, "page": key[0], "group_path": list(parents), "reason": "joint-overlap"})
            else:
                checked = _review(project, _apply(project.source, *patches), brief, profile, seen)
                if checked and _errors(checked[1]) < errors:
                    return checked[0], checked[1], changes
    return None


@detection_session()
def repair(project, *, brief=None, profile=None, expected_revision=None, auto_layout=False):
    """Return a separate verified project or None, together with a JSON-ready report."""
    from .sdk import GSLProject

    if not brief and not auto_layout:
        _fail("Repair requires a design brief or --auto-layout")
    if expected_revision is not None and expected_revision != project.revision:
        _fail("Stale source revision")
    current = copy(project)
    current.variables = dict(project.variables)
    changes = []
    report = current._review_draft(brief=brief, profile=profile, auto_layout=auto_layout)
    seen = RepairHistory(current, report)
    if brief:
        source, restored = _restore_approved(current, brief, report)
        if restored:
            from .reflow import _review
            checked = _review(current, source, brief, profile, seen, auto_layout=auto_layout)
            if checked:
                current, report = checked
                changes.extend(restored)
                seen.record(current, report, changes)
    stop = "pass-limit"
    for _ in range(12 if auto_layout else 4):
        if report["passed"] and not report["crop_suggestions"]:
            break
        if auto_layout and any(d.keys() & {"layout", "clip", "spacing"} for d in report["diagnostics"]):
            from .reflow import try_reflow
            targets, _ = _targets(current)
            reflow = try_reflow(current, targets, report, brief, profile, seen)
            if reflow:
                current, report, reflow_edits = reflow
                changes.extend(reflow_edits)
                seen.record(current, report, changes)
                continue
        if (any(c.get("required") for c in report["crop_suggestions"])
                or auto_layout and (report["passed"] or any(d["code"] in ("GSL-PRE-020", "GSL-COPY-005")
                                                          for d in report["diagnostics"]))):
            from .reflow import try_content
            targets, _ = _targets(current)
            content = try_content(current, targets, report, brief, profile, seen, auto_layout=auto_layout)
            if content:
                current, report, change = content
                changes.append(change)
                seen.record(current, report, changes)
                continue
            if report["passed"]:
                break
        if auto_layout:
            joint = _joint_repair(current, report, brief, profile, seen)
            if joint:
                current, report, edits = joint
                changes.extend(edits)
                seen.record(current, report, changes)
                continue
        source, edits = _edits(current, report)
        if not edits:
            stop = "no-safe-edit"
            break
        candidate = GSLProject(source, project.base_dir, project.source_path, project.variables,
                               variant=project.variant, time_seconds=project.time_seconds)
        if not seen.examine(candidate.revision):
            stop = "repeated-revision"
            break
        changes.extend(edits)
        current = candidate
        report = current._review_draft(brief=brief, profile=profile, auto_layout=auto_layout)

        seen.record(current, report, changes)

    current, report = seen.finish("passed" if report["passed"] else stop)
    report["passes"] = len(seen.steps) - 1
    report["input_revision"] = project.revision
    report["attempted_changes"] = changes
    if not report["passed"]:
        return None, report
    return current, report


def repair_file(path, out, **options):
    """Publish a complete new sibling file without replacing an existing destination."""
    from .sdk import GSLProject

    try:
        path, out = Path(path).resolve(), Path(out)
        if path.suffix.lower() != ".gsl" or out.suffix.lower() != ".gsl" or out.parent.resolve() != path.parent:
            _fail("Use a new .gsl file beside the input to preserve relative imports and assets")
        if out.exists() or out.is_symlink():
            _fail(f"Refusing to overwrite {out}")
        project = GSLProject.open(path)
        candidate, report = repair(project, **options)
        if candidate is not None:
            if path.read_text(encoding="utf-8") != project.source:
                _fail("Source changed during review")
            with NamedTemporaryFile("w", dir=out.parent, encoding="utf-8") as tmp:
                tmp.write(candidate.source)
                tmp.flush()
                os.link(tmp.name, out)
            report["output"] = str(out)
        return report
    except (OSError, UnicodeError) as exc:
        _fail(str(exc))
