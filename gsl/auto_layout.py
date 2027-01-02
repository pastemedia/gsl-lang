"""Find painted collisions and propose local, in-trim moves for independent artwork."""
from dataclasses import dataclass
from itertools import combinations

import numpy as np

from .display import node_frames
from .exporters.raster_exporter import page_image
from .spacing import Frame
from .visual import _isolated_page


@dataclass(frozen=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float

    def contains(self, other):
        return (self.left <= other.left and self.top <= other.top
                and self.right >= other.right and self.bottom >= other.bottom)

    def intersects(self, other):
        return (min(self.right, other.right) - max(self.left, other.left) > .001
                and min(self.bottom, other.bottom) - max(self.top, other.top) > .001)

    def shift(self, dx, dy):
        return Box(self.left + dx, self.top + dy, self.right + dx, self.bottom + dy)


def _frames(page):
    # Only top-level objects participate. Children travel with their group.
    for layer in page.layers:
        if not layer.visible or layer.opacity <= 0:
            continue
        direct = {id(n) for n in layer.nodes}
        for node, corner, axis in node_frames(layer.nodes):
            if id(node) not in direct:
                continue
            frame = Frame.measure(node, corner, axis)
            if not frame.supports_spacing():
                continue
            points = frame.corners()
            x, y = [p.real for p in points], [p.imag for p in points]
            yield node, Box(min(x), min(y), max(x), max(y)), layer.locked


def _backdrop(node, box, other, trim):
    if node.kind not in {"rect", "image"} or node.rotate_deg:
        return False
    # A full-page ground or a larger panel behind contained content.
    return box.contains(trim) or (box.contains(other) and
        (box.right - box.left) * (box.bottom - box.top) >=
        1.25 * (other.right - other.left) * (other.bottom - other.top))


def _placements(index, boxes, panels, safe, gap):
    """Search nearby edge positions, including diagonal openings between neighbors."""
    box = boxes[index]
    limits = [safe] + [boxes[i] for i in panels[index]]
    obstacles = [b for i, b in enumerate(boxes) if i != index and i not in panels[index]]
    xs, ys = {0.}, {0.}
    aligned_x, aligned_y = set(), set()
    for other in obstacles:
        xs.update((other.left - box.right - gap, other.right - box.left + gap))
        ys.update((other.top - box.bottom - gap, other.bottom - box.top + gap))
        if box.intersects(other):
            aligned_x.update((other.left - box.left, other.right - box.right,
                              (other.left + other.right - box.left - box.right) / 2))
            aligned_y.update((other.top - box.top, other.bottom - box.bottom,
                              (other.top + other.bottom - box.top - box.bottom) / 2))
    xs.update(aligned_x)
    ys.update(aligned_y)
    for limit in limits:
        xs.update((limit.left - box.left, limit.right - box.right))
        ys.update((limit.top - box.top, limit.bottom - box.bottom))
    # Bound the search on dense pages. Favor short single-axis moves that
    # preserve an existing row or column.
    def nearby(values):
        return sorted(values, key=lambda v: (abs(v), -v))[:24]

    def score(move):
        dx, dy = move
        aligned = dx in aligned_x or dy in aligned_y
        cost = abs(dx) + abs(dy) - (gap if aligned else 0.)
        return cost, abs(dx), -dy, -dx

    candidates = sorted(((dx, dy) for dx in nearby(xs) for dy in nearby(ys)), key=score)
    for dx, dy in candidates:
        moved = box.shift(dx, dy)
        if not all(limit.contains(moved) for limit in limits):
            continue
        if any(moved.intersects(other) for other in obstacles):
            continue
        yield dx, dy


def _page_check(page, base_dir, inset):
    width, height = page.trim_box.w_mm, page.trim_box.h_mm
    trim = Box(0, 0, width, height)
    margin = max(page.safe_inset_mm, inset)
    safe = Box(margin, margin, width - margin, height - margin)
    gap = min(3., max(.5, min(width, height) * .015))
    ppi = 1200 * 25.4 / max(width, height)
    objects = list(_frames(page))
    boxes = [b for _, b, _ in objects]
    masks = {}
    panels = [set() for _ in objects]
    fixed = set()

    def mask(index):
        if index not in masks:
            node = objects[index][0]
            proof = page_image(_isolated_page(page, node), base_dir, ppi, transparent=True)
            masks[index] = np.packbits(np.asarray(proof.getchannel("A")) >= 16)
        return masks[index]

    collisions = []
    for i, j in combinations(range(len(objects)), 2):
        if not boxes[i].intersects(boxes[j]):
            continue
        if _backdrop(objects[i][0], boxes[i], boxes[j], trim):
            panels[j].add(i)
            fixed.add(i)
            continue
        pixels = int(np.unpackbits(mask(i) & mask(j)).sum())
        if pixels:
            collisions.append((i, j, pixels))

    proposals = {}
    for i, j, pixels in collisions:
        first, second = objects[i][0], objects[j][0]
        options = []
        for k in (j, i):
            node, _, locked = objects[k]
            if locked or k in fixed or node.kind in {"barcode", "qrcode"}:
                continue
            if k not in proposals:
                proposals[k] = next(_placements(k, boxes, panels, safe, gap), None)
            if proposals[k] is not None:
                dx, dy = proposals[k]
                options.append({"node_id": node.id, "move_mm": [round(dx, 6), round(dy, 6)]})
        options.sort(key=lambda o: sum(map(abs, o["move_mm"])))
        yield {"code": "GSL-AUTO-001", "severity": "error", "node_id": second.id,
               "message": f"Painted overlap between {first.id} and {second.id} on {page.id}",
               "overlap": {"page": page.id, "first": first.id, "second": second.id,
                           "pixels": pixels, "options": options}}


def inspect_overlaps(gir, inset=0.):
    return [issue for page in gir.pages for issue in _page_check(page, gir.base_dir, inset)]
