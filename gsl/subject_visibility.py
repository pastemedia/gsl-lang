"""Inspect detected source regions against page-space masks and later paint."""
from dataclasses import replace
from math import radians
from cmath import rect

import numpy as np

from .color import GSLColor
from .exporters.image_layout import placement
from .exporters.raster_exporter import page_image
from .visual import _isolated_page
from .regions import interior


def _later(page, target):
    """Keep later siblings and layers, with their original group clips."""
    passed = False

    def visit(nodes):
        nonlocal passed
        for node in nodes:
            if passed:
                yield node
            elif node is target:
                passed = True
            elif node.children:
                children = list(visit(node.children))
                if children:
                    yield replace(node, children=children, shadow=None)

    return replace(page, layers=[replace(layer, nodes=list(visit(layer.nodes))) for layer in page.layers])


def _aperture(page, target):
    # A solid probe larger than the frame lets us test translations without
    # moving the mask. Ignore source colors, alpha and decorative shadows.
    def probe(node):
        if node is target:
            return replace(node, kind="rect", x_mm=node.x_mm-node.w_mm, y_mm=node.y_mm-node.h_mm,
                           w_mm=3*node.w_mm, h_mm=3*node.h_mm, radius_mm=0, stroke=None,
                           fill=GSLColor.rgb(0, 0, 0), fill_gradient=None, opacity=1, shadow=None)
        return replace(node, children=[probe(n) for n in node.children], opacity=1, shadow=None)

    isolated = _isolated_page(page, target)
    return replace(page, layers=[replace(layer, nodes=[probe(n) for n in layer.nodes], opacity=1)
                                 for layer in isolated.layers])


class Visibility:
    def __init__(self, page, node, corner, axis, base_dir):
        self.node = node
        self.axis = axis
        self.parent_axis = axis * rect(1, -radians(node.rotate_deg))
        trim = page.trim_box
        self.corner = corner - complex(trim.x_mm, trim.y_mm)
        self.scale = 1200 / max(trim.w_mm, trim.h_mm)

        def alpha(proof):
            image = page_image(proof, base_dir, self.scale * 25.4, transparent=True)
            return np.asarray(image.getchannel("A"))

        self.aperture = alpha(_aperture(page, node))
        self.base_dir = base_dir
        self.later = _later(page, node)
        self.overlay = alpha(self.later)

    def measure(self, subjects, fit, anchor, move=0j, samples=None):
        node = self.node
        x, y, w, h = placement(node.source_px_size, node.w_mm, node.h_mm, fit, anchor)
        start = self.corner + self.parent_axis * move
        height, width = self.aperture.shape
        radius = min(node.clip_radius_mm, node.w_mm/2, node.h_mm/2)
        result = []
        for subject in subjects:
            l, t, r, b = subject["box"]
            left, right = max(0., x+l*w), min(node.w_mm, x+r*w)
            top, bottom = max(0., y+t*h), min(node.h_mm, y+b*h)
            if right <= left or bottom <= top:
                result.append((0., 0.))
                continue
            # Stratified samples inside the retained part of each detection.
            steps = (np.arange(96) + .5) / 96
            u = left + steps * (right-left)
            v = top + steps[:, None] * (bottom-top)
            if "polygon" in subject:
                rows, cols = np.nonzero(interior(subject["polygon"], (u-x)/w, (v-y)/h))
                if not rows.size:
                    result.append((0., 0.))
                    continue
                u, v = u[cols], v[rows, 0]
            points = (start + self.axis * (u + 1j*v)) * self.scale
            i, j = np.floor(points.real).astype(int), np.floor(points.imag).astype(int)
            valid = (i >= 0) & (j >= 0) & (i < width) & (j < height)
            if radius:
                dx = np.maximum(0, radius - np.minimum(u, node.w_mm-u))
                dy = np.maximum(0, radius - np.minimum(v, node.h_mm-v))
                valid &= dx*dx + dy*dy <= radius*radius
            i, j = i[valid], j[valid]
            open_area = self.aperture[j, i] / 255.
            if samples is not None:
                inside = open_area > 0
                samples.append((i[inside], j[inside]))
            clear = open_area * (1 - self.overlay[j, i] / 255.)
            result.append((float(open_area.sum()/valid.size), float(clear.sum()/valid.size)))
        return result

    def covering_objects(self, samples):
        """Attribute covered samples to later paint, including matching colors."""
        from .display import node_frames

        result = []
        if not samples:
            return result
        xs = np.concatenate([x for x, y in samples])
        ys = np.concatenate([y for x, y in samples])
        if not xs.size:
            return result
        for layer in self.later.layers:
            if not layer.visible or layer.opacity <= 0:
                continue
            for item, _, _ in node_frames(layer.nodes):
                if item.children:
                    continue
                image = page_image(_isolated_page(self.later, item), self.base_dir,
                                   self.scale*25.4, transparent=True)
                alpha = np.asarray(image.getchannel("A"))
                covered = int(np.count_nonzero(alpha[ys, xs]))
                if not covered:
                    continue
                entry = {"node_id": item.id, "covered_samples": covered, "locked": layer.locked}
                if (not layer.locked and item.kind in {"rect", "image", "text", "ellipse"}
                        and any(item is n for n in layer.nodes)):
                    left, top, right, bottom = image.getchannel("A").getbbox()
                    pad = max(2, self.scale)
                    offsets = [(xs.min()-right-pad, 0), (xs.max()-left+pad, 0),
                               (0, ys.min()-bottom-pad), (0, ys.max()-top+pad)]
                    height, width = alpha.shape
                    entry["moves_mm"] = [[round(float(dx/self.scale), 6), round(float(dy/self.scale), 6)]
                                         for dx, dy in sorted(offsets, key=lambda pair: sum(map(abs, pair)))
                                         if left+dx >= 0 and top+dy >= 0 and right+dx <= width and bottom+dy <= height]
                result.append(entry)
        return sorted(result, key=lambda item: -item["covered_samples"])
