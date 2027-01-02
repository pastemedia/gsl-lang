"""Measure explicit layout constraints in page millimetres."""
from dataclasses import dataclass, replace

from .diagnostics import Diagnostic, SourceSpan
from .gir import GIRNode


@dataclass(frozen=True)
class Spacing:
    relation: str
    page: str | None
    first: str
    second: str
    gap: float
    span: SourceSpan


@dataclass(frozen=True)
class Frame:
    node: GIRNode
    corner: complex
    axis: complex

    @classmethod
    def measure(cls, node, corner, axis):
        # Convert center-based circles and local path extents into placement
        # boxes without changing the original GIR or the source anchor.
        if node.kind == "circle":
            r = node.radius_mm
            return cls(replace(node, w_mm=2 * r, h_mm=2 * r), corner - complex(r, r), 1 + 0j)
        if node.kind == "path" and node.path_d:
            from svgelements import Path
            try:
                bounds = Path(node.path_d).bbox()
            except (ValueError, TypeError, IndexError, ZeroDivisionError):
                bounds = None
            if bounds:
                x, y, right, bottom = bounds
                return cls(replace(node, w_mm=right - x, h_mm=bottom - y), corner + axis * complex(x, y), axis)
            return cls(replace(node, w_mm=0, h_mm=0), corner, axis)
        return cls(node, corner, axis)

    def corners(self):
        width = self.axis * self.node.w_mm
        height = self.axis * 1j * self.node.h_mm
        return (self.corner, self.corner + width, self.corner + height, self.corner + width + height)

    def supports_spacing(self):
        return (self.node.kind in {"rect", "ellipse", "circle", "path", "image", "text", "group", "qrcode", "barcode"}
                and self.node.w_mm > 0 and self.node.h_mm > 0)


def separation(first, second, relation):
    """Signed edge distance and page-space unit direction for moving the second frame."""
    a, b = first.corners(), second.corners()
    if relation == "above":
        return min(p.imag for p in b) - max(p.imag for p in a), 1j
    if relation == "left-of":
        return min(p.real for p in b) - max(p.real for p in a), 1 + 0j

    # Face normals give the minimum displacement for intersecting rectangles.
    # A closest pair of disjoint features may also be two corners.
    axes = [first.axis, first.axis * 1j, second.axis, second.axis * 1j]
    axes.extend((q - p) / abs(q - p) for p in a for q in b if abs(q - p) > 1e-10)
    best = -float("inf")
    for axis in axes:
        left = [(p * axis.conjugate()).real for p in a]
        right = [(p * axis.conjugate()).real for p in b]
        for distance, direction in ((min(right) - max(left), axis), (min(left) - max(right), -axis)):
            if distance > best:
                best, move = distance, direction
    return best, move


@dataclass(frozen=True, kw_only=True)
class SpacingDiagnostic(Diagnostic):
    page: str
    rule: Spacing
    distance: float
    delta: complex

    def to_dict(self):
        data = super().to_dict()
        data["spacing"] = {
            "page": self.page, "relation": self.rule.relation,
            "first": self.rule.first, "second": self.rule.second,
            "required_mm": self.rule.gap, "signed_gap_mm": round(self.distance, 6),
            "move_second_mm": [round(self.delta.real, 6), round(self.delta.imag, 6)],
        }
        return data


def spacing_issues(rules, pages):
    for rule in rules:
        matches = [(page, frames[rule.first], frames[rule.second]) for page, frames in pages
                   if (rule.page is None or page == rule.page) and rule.first in frames and rule.second in frames]
        label = f"{rule.relation} {rule.first} {rule.second}"
        if len(matches) != 1:
            yield Diagnostic("GSL-BRIEF-007", "error",
                             f"{label} requires both visible IDs on exactly one matching page, found {len(matches)}",
                             rule.span, hint="Check the IDs and specify the page before the pair if repeated")
            continue
        page, a, b = matches[0]
        if not a.supports_spacing() or not b.supports_spacing():
            yield Diagnostic("GSL-BRIEF-007", "error", f"{label} requires two sized rectangular frames on {page}",
                             rule.span, hint="Use a sized group around artwork without frame dimensions")
            continue
        distance, direction = separation(a, b, rule.relation)
        if distance < rule.gap - .001:
            delta = direction * (rule.gap - distance)
            yield SpacingDiagnostic(
                "GSL-BRIEF-008", "error",
                f"Page {page}, {label} needs {rule.gap:g}mm, measured signed gap {distance:.6g}mm",
                b.node.source_span, rule.second,
                f"Move {rule.second} by ({delta.real:+.6f}, {delta.imag:+.6f}) mm in page coordinates "
                "or adjust its layout, then recheck the page",
                page=page, rule=rule, distance=distance, delta=delta,
            )


@dataclass(frozen=True)
class Composition:
    mode: str
    page: str
    align: str
    gap: float
    ids: tuple[str, ...]
    span: SourceSpan


@dataclass(frozen=True, kw_only=True)
class CompositionDiagnostic(Diagnostic):
    rule: Composition
    delta: complex

    def to_dict(self):
        data = super().to_dict()
        data["composition"] = {
            "page": self.rule.page, "mode": self.rule.mode, "anchor": self.rule.ids[0],
            "align": self.rule.align, "gap_mm": self.rule.gap,
            "move_mm": [round(self.delta.real, 6), round(self.delta.imag, 6)],
        }
        return data


def composition_issues(rules, pages):
    """Lay out page-space bounding boxes from the fixed first frame in each sequence."""
    for rule in rules:
        matches = [frames for page, frames in pages if page == rule.page]
        if len(matches) != 1:
            yield Diagnostic("GSL-BRIEF-009", "error", f"Expected one page named {rule.page}", rule.span)
            continue
        frames = matches[0]
        invalid = [name for name in rule.ids if name not in frames or not frames[name].supports_spacing()]
        if invalid:
            yield Diagnostic("GSL-BRIEF-009", "error",
                             f"Expected visible sized frames on {rule.page}: {', '.join(invalid)}", rule.span)
            continue
        vertical = rule.mode == "stack"
        fraction = {"left": 0, "top": 0, "center": .5, "right": 1, "bottom": 1}[rule.align]
        for index, name in enumerate(rule.ids):
            frame = frames[name]
            corners = frame.corners()
            main = [p.imag if vertical else p.real for p in corners]
            cross = [p.real if vertical else p.imag for p in corners]
            edge = min(cross) + fraction * (max(cross) - min(cross))
            if index == 0:
                guide = edge
                cursor = max(main) + rule.gap
                continue
            advance, shift = cursor - min(main), guide - edge
            cursor += max(main) - min(main) + rule.gap
            if max(abs(advance), abs(shift)) <= .001:
                continue
            delta = complex(shift, advance) if vertical else complex(advance, shift)
            yield CompositionDiagnostic(
                "GSL-BRIEF-010", "error",
                f"Page {rule.page}, {name} is out of position in the {rule.align}-aligned {rule.mode}",
                frame.node.source_span, name,
                f"Move {name} by ({delta.real:+.6f}, {delta.imag:+.6f}) mm in page coordinates",
                rule=rule, delta=delta,
            )


@dataclass(frozen=True)
class Inside:
    page: str
    target: str
    inset: float
    span: SourceSpan
    panel: tuple[int, float, float] | None = None
    vertical: tuple[float, float] | None = None


@dataclass(frozen=True, kw_only=True)
class InsideDiagnostic(Diagnostic):
    rule: Inside
    delta: complex | None

    def to_dict(self):
        data = super().to_dict()
        data["inside"] = {
            "page": self.rule.page, "inset_mm": self.rule.inset,
            "move_mm": None if self.delta is None else [round(self.delta.real, 6), round(self.delta.imag, 6)],
        }
        if self.rule.panel:
            side, left, right = self.rule.panel
            data["inside"].update(side=side, panel_mm=[left, right])
            if self.rule.vertical:
                data["inside"]["vertical_mm"] = list(self.rule.vertical)
        return data


def inside_issues(rules, pages, gir):
    for rule in rules:
        if rule.panel:
            side, low, high = rule.panel
            if side > len(pages) or pages[side-1][0] != rule.page:
                yield Diagnostic("GSL-BRIEF-012", "error", f"Expected {rule.page} on side {side}",
                                 rule.span, rule.target)
                continue
        matches = [(frames[rule.target], page.trim_box) for (name, frames), page in zip(pages, gir.pages)
                   if name == rule.page and rule.target in frames]
        if len(matches) != 1 or not matches[0][0].supports_spacing():
            yield Diagnostic("GSL-BRIEF-009", "error", f"Expected one visible sized frame on {rule.page}",
                             rule.span, rule.target)
            continue
        frame, box = matches[0]
        points = frame.corners()
        x, y = [p.real for p in points], [p.imag for p in points]
        if not rule.panel:
            low, high = rule.inset, box.w_mm - rule.inset
        upper, lower = rule.vertical or (rule.inset, box.h_mm - rule.inset)
        left, top = low - min(x), upper - min(y)
        right, bottom = high - max(x), lower - max(y)
        if max(left, top, -right, -bottom) <= .001:
            continue
        delta = None
        hint = "Resize the frame or revise the inset"
        if left <= right + .001 and top <= bottom + .001:
            delta = complex(max(left, min(0., right)), max(top, min(0., bottom)))
            hint = f"Move {rule.target} by ({delta.real:+.6f}, {delta.imag:+.6f}) mm"
        message = (f"Keep {rule.target} within panel {low:g} to {high:g}mm and the trim inset on {rule.page}"
                   if rule.panel else f"Keep {rule.target} at least {rule.inset:g}mm inside trim on {rule.page}")
        if rule.vertical:
            message = f"Keep {rule.target} inside its assigned cell on {rule.page}"
        yield InsideDiagnostic("GSL-BRIEF-012" if rule.panel else "GSL-BRIEF-011", "error", message,
                               frame.node.source_span, rule.target, hint, rule=rule, delta=delta)
