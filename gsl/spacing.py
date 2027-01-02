"""Measure explicit layout constraints in page millimetres."""
from dataclasses import dataclass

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

    def corners(self):
        width = self.axis * self.node.w_mm
        height = self.axis * 1j * self.node.h_mm
        return (self.corner, self.corner + width, self.corner + height, self.corner + width + height)

    def supports_spacing(self):
        return (self.node.kind in {"rect", "ellipse", "image", "text", "group", "qrcode", "barcode"}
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
