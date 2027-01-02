"""Inspect artwork by comparing a rendered page with and without selected objects."""
from dataclasses import dataclass, replace

import numpy as np

from .color import GSLColor
from .diagnostics import Diagnostic, SourceSpan
from .display import text_frames
from .exporters.raster_exporter import page_image
from .exporters.image_render import review_frames


@dataclass(frozen=True)
class Contrast:
    page: str | None
    target: str
    minimum: float
    span: SourceSpan


def _mask_page(page, target):
    # Preserve ancestor transforms and clips. Remove color, opacity, shadows
    # and other objects so even completely obscured letters have a mask.
    def isolate(nodes):
        for node in nodes:
            children = list(isolate(node.children))
            if node is target or children:
                yield replace(node, children=children, fill=GSLColor.rgb(0, 0, 0),
                              fill_gradient=None, opacity=1, shadow=None, blend="normal")

    return replace(page, layers=[
        replace(layer, nodes=list(isolate(layer.nodes)), blend="normal", opacity=1)
        for layer in page.layers
    ])


def _substitute(page, target, color):
    def edit(nodes):
        for node in nodes:
            if node is target:
                if color:
                    yield replace(node, fill=GSLColor.from_hex(color))
            elif node.children:
                yield replace(node, children=list(edit(node.children)))
            else:
                yield node

    return replace(page, layers=[replace(layer, nodes=list(edit(layer.nodes))) for layer in page.layers])


def _luminance(image, pixels):
    rgb = np.asarray(image)[pixels][:, :3] / 255.
    linear = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    return linear @ np.array([.2126, .7152, .0722]) + .05


def _measure(page, base_dir, ppi, image, target, rule, palette):
    mask = page_image(_mask_page(page, target), base_dir, ppi)
    pixels = np.nonzero(np.asarray(mask.getchannel("R")) <= 5)
    count = len(pixels[0])
    result = {"page": page.id, "node_id": target.id, "required_ratio": rule.minimum,
              "sample_pixels": count, "passed": False}
    if not count:
        return result, Diagnostic("GSL-VIS-002", "error",
            f"No text interiors to sample on page {page.id}", target.source_span, target.id,
            "Check clipping, size, blank text and placement inside trim")

    background = _luminance(page_image(_substitute(page, target, None), base_dir, ppi), pixels)

    def ratios(render):
        foreground = _luminance(render, pixels)
        return np.maximum(foreground / background, background / foreground)

    actual = ratios(image)
    failed = actual < rule.minimum
    result.update(min_ratio=round(float(actual.min()), 4),
                  below_threshold_pixels=int(failed.sum()), passed=int(failed.sum()) * 20 <= count)
    if result["passed"]:
        return result, None

    y, x = (axis[failed] for axis in pixels)
    result["problem_box_mm"] = [round(float(v) * 25.4 / ppi, 3)
                                for v in (x.min(), y.min(), x.max() + 1, y.max() + 1)]
    hint = "Check for covering objects, move the text or add a contrasting background"
    # Limit extra page paints even when an approved palette has hundreds of colors.
    choices = palette or ["#000000", "#ffffff"]
    for color in choices[:4]:
        replacement = page_image(_substitute(page, target, color), base_dir, ppi)
        if int((ratios(replacement) < rule.minimum).sum()) * 20 <= count:
            result["suggested_fill"] = color
            hint = f"Try fill {color} and rerun review"
            break
    return result, Diagnostic("GSL-VIS-003", "error",
        f"Page {page.id} has {failed.mean():.1%} of sampled text below {rule.minimum:g}:1 contrast",
        target.source_span, target.id, hint)


def check_contrast(gir, rules, palette=None, default_ratio=None):
    """Resolve unambiguous text selectors and reuse the final render within a page."""
    measurements, issues = [], []
    targets = {rule.target for rule in rules}
    matches = {}
    for index, page in enumerate(gir.pages):
        for layer in page.layers:
            if layer.visible and layer.opacity > 0:
                for node, _, _ in text_frames(layer.nodes):
                    if default_ratio is not None or node.id in targets:
                        matches.setdefault(node.id, []).append((index, node))
    by_page = {}
    for rule in rules:
        found = [(i, n) for i, n in matches.get(rule.target, ())
                 if rule.page is None or gir.pages[i].id == rule.page]
        if len(found) != 1:
            issues.append(Diagnostic("GSL-VIS-001", "error",
                f"Expected exactly one visible text node for contrast, found {len(found)}",
                rule.span, rule.target, "Check the rendered ID or specify a page before the text ID"))
        else:
            index, node = found[0]
            by_page.setdefault(index, []).append((node, rule))
    if default_ratio is not None:
        explicit = {(index, id(node)) for index, checks in by_page.items() for node, _ in checks}
        for occurrences in matches.values():
            for index, node in occurrences:
                if (index, id(node)) not in explicit and node.content.strip():
                    rule = Contrast(gir.pages[index].id, node.id, default_ratio, node.source_span)
                    by_page.setdefault(index, []).append((node, rule))
    for index, checks in by_page.items():
        page = gir.pages[index]
        ppi = 1200 * 25.4 / max(page.trim_box.w_mm, page.trim_box.h_mm)
        with review_frames():
            image = page_image(page, gir.base_dir, ppi)
            for target, rule in checks:
                result, issue = _measure(page, gir.base_dir, ppi, image, target, rule, palette)
                measurements.append(result)
                if issue:
                    issues.append(issue)
    return measurements, issues


@dataclass(frozen=True)
class VisibleArea:
    page: str
    target: str
    minimum: float
    span: SourceSpan


def _isolated_page(page, target, *, omit_clips=False):
    """Keep the complete target subtree and all ancestor transforms and clips."""
    def isolate(nodes):
        for node in nodes:
            if node is target:
                yield node
            elif node.children:
                children = list(isolate(node.children))
                if children:
                    yield replace(node, children=children, clip_d="" if omit_clips else node.clip_d)

    return replace(page, layers=[replace(layer, nodes=list(isolate(layer.nodes))) for layer in page.layers])


def check_visible_area(gir, rules, measurements):
    """Measure how much painted artwork contributes to the final trimmed proof."""
    from .display import node_frames

    # Reuse one proof at a time, even on long documents.
    current_page = None
    for rule in rules:
        matches = [(page, node) for page in gir.pages if page.id == rule.page
                   for layer in page.layers if layer.visible and layer.opacity > 0
                   for node, _, _ in node_frames(layer.nodes) if node.id == rule.target]
        if len(matches) != 1:
            yield Diagnostic("GSL-VIS-004", "error", f"Expected one visible object on {rule.page}",
                             rule.span, rule.target)
            continue
        page, target = matches[0]
        ppi = 1200 * 25.4 / max(page.trim_box.w_mm, page.trim_box.h_mm)
        mask = page_image(_isolated_page(page, target), gir.base_dir, ppi, transparent=True)
        painted = np.asarray(mask.getchannel("A")) > 0
        count = int(painted.sum())
        changed = 0
        if count:
            if current_page is not page:
                image = page_image(page, gir.base_dir, ppi)
                current_page = page
            without = page_image(_substitute(page, target, None), gir.base_dir, ppi)
            differs = np.any(np.asarray(image)[:, :, :3] != np.asarray(without)[:, :, :3], axis=2)
            changed = int((painted & differs).sum())
        percent = 100 * changed / count if count else 0.
        result = {"page": page.id, "node_id": target.id, "required_percent": rule.minimum,
                  "sample_pixels": count, "changed_pixels": changed,
                  "visible_percent": round(percent, 4), "passed": percent >= rule.minimum}
        if measurements is not None:
            measurements.append(result)
        if not result["passed"]:
            if count:
                y, x = np.nonzero(painted & ~differs)
                result["problem_box_mm"] = [round(float(v) * 25.4 / ppi, 3)
                                            for v in (x.min(), y.min(), x.max() + 1, y.max() + 1)]
            yield Diagnostic("GSL-VIS-005", "error",
                             f"On {page.id}, {percent:.2f}% of {target.id} changes the proof, need {rule.minimum:g}%",
                             target.source_span, target.id,
                             "Check coverage, clipping and matching colors. Use spacing or inside rules to reposition artwork.")
