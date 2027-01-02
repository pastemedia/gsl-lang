"""Find painted collisions and propose local, in-trim moves for independent artwork."""
from dataclasses import dataclass
from itertools import combinations

import numpy as np

from .clip_layout import contains_frame, inspect_label, nearby_moves
from .display import node_frames
from .exporters.raster_exporter import page_image
from .packing import pack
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


def _scopes(siblings, parents=()):
    """Inspect inner siblings first, retaining their authored coordinate system."""
    objects = []
    for node, locked in siblings:
        if not node.visible or node.opacity <= 0:
            continue
        if node.kind == "group":
            yield from _scopes(((child, locked) for child in node.children), parents + (node,))
        _, corner, axis = next(node_frames([node]))
        frame = Frame.measure(node, corner, axis)
        if frame.supports_spacing():
            points = frame.corners()
            x, y = [p.real for p in points], [p.imag for p in points]
            objects.append((node, Box(min(x), min(y), max(x), max(y)), locked))
    if objects and (parents or len(objects) > 1):
        yield parents, objects


def _fits(box, parents, safe):
    """Test local corners against every enclosing frame, then the page margin."""
    points = [complex(x, y) for x in (box.left, box.right) for y in (box.top, box.bottom)]
    for group in reversed(parents):
        if group.clip_d and not contains_frame(group.clip_d, points):
            return False
        if any((group.w_mm > 0 and not -.001 <= p.real <= group.w_mm + .001) or
               (group.h_mm > 0 and not -.001 <= p.imag <= group.h_mm + .001) for p in points):
            return False
        _, origin, axis = next(node_frames([group]))
        points = [origin + axis * p for p in points]
    return all(safe.left - .001 <= p.real <= safe.right + .001 and
               safe.top - .001 <= p.imag <= safe.bottom + .001 for p in points)


def _motif(first, a, second, b):
    """Recognize centered badges, concentric artwork and half-disc motifs."""
    if first.kind not in {"circle", "ellipse"}:
        return None
    cx, cy = (a.left + a.right) / 2, (a.top + a.bottom) / 2
    if (second.kind == "rect" and not second.rotate_deg and
            b.left <= a.left and b.right >= a.right and
            ((abs(b.top - cy) <= .1 and b.bottom >= a.bottom) or
             (abs(b.bottom - cy) <= .1 and b.top <= a.top))):
        return "half-disc"
    if not a.contains(b):
        return None
    rx, ry = (a.right - a.left) / 2, (a.bottom - a.top) / 2
    if (abs((b.left + b.right) / 2 - cx) > .05 * rx or
            abs((b.top + b.bottom) / 2 - cy) > .05 * ry):
        return None
    if second.kind == "text" and ((b.right - cx) / rx)**2 + ((b.bottom - cy) / ry)**2 <= 1:
        return "centered-label"
    if second.kind in {"circle", "ellipse"} and b.right - b.left <= 1.8 * rx and b.bottom - b.top <= 1.8 * ry:
        return "concentric-shapes"
    return None


def _backdrop(node, box, other, trim):
    if node.kind not in {"rect", "image"} or node.rotate_deg:
        return False
    # A full-page ground or a larger panel behind contained content.
    return (trim is not None and box.contains(trim)) or (box.contains(other) and
        (box.right - box.left) * (box.bottom - box.top) >=
        1.25 * (other.right - other.left) * (other.bottom - other.top))


def _placements(index, boxes, panels, safe, gap):
    """Search nearby edge positions, including diagonal openings between neighbors."""
    box = boxes[index]
    limits = ([safe] if safe else []) + [boxes[i] for i in panels[index]]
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


def _joint_plans(collisions, objects, boxes, panels, fixed, limits, parents, safe, gap):
    """Compare two-dimensional placements and ordered rows or columns."""
    adjacency = {}
    for i, j, _ in collisions:
        adjacency.setdefault(i, set()).add(j)
        adjacency.setdefault(j, set()).add(i)
    visited = set()
    for seed in adjacency:
        if seed in visited:
            continue
        component, stack = set(), [seed]
        while stack:
            current = stack.pop()
            if current not in component:
                component.add(current)
                stack.extend(adjacency[current])
        visited.update(component)
        anchors = {i for i in component if i in fixed or objects[i][2]
                   or objects[i][0].kind in {"barcode", "qrcode"}}
        for plan in pack(component, boxes, panels, anchors, limits, gap, lambda box: _fits(box, parents, safe)):
            yield seed, [{"node_id": objects[i][0].id, "move_mm": [dx, dy]} for i, dx, dy in plan]
        if anchors:
            continue
        for axis in (0, 1):
            def edges(b):
                return (b.top, b.bottom) if axis else (b.left, b.right)

            order = sorted(component, key=lambda i: (sum(edges(boxes[i])), i))
            # Subtract cumulative lengths and gap, then solve isotonic least
            # squares by pooling adjacent violators. This preserves order and
            # minimises total squared displacement on the chosen axis.
            desired, blocks = [], []
            offset = 0.
            for index in order:
                start, end = edges(boxes[index])
                desired.append(start - offset)
                offset += end - start + gap
                blocks.append((desired[-1], 1))
                while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
                    b, m = blocks.pop()
                    a, n = blocks.pop()
                    blocks.append(((a*n + b*m)/(n+m), n+m))
            low, high = edges(limits) if limits else (-float("inf"), float("inf"))
            high -= offset - gap
            if low > high + .000001:
                continue
            solved = [min(high, max(low, value)) for value, count in blocks for _ in range(count)]
            moves = []
            for i, delta in zip(order, (round(a-b, 6) for a, b in zip(solved, desired))):
                shift = [0., delta] if axis else [delta, 0.]
                box = boxes[i].shift(*shift)
                if (not _fits(box, parents, safe) or any(not boxes[j].contains(box) for j in panels[i])
                        or any(box.intersects(other) for j, other in enumerate(boxes)
                               if j not in component and j not in panels[i])):
                    break
                if delta:
                    moves.append({"node_id": objects[i][0].id, "move_mm": shift})
            else:
                if len(moves) >= 2:
                    yield seed, moves


def _scope_check(page, base_dir, inset, parents, objects, allowed, preserved):
    width, height = page.trim_box.w_mm, page.trim_box.h_mm
    trim = Box(0, 0, width, height)
    margin = max(page.safe_inset_mm, inset)
    safe = Box(margin, margin, width - margin, height - margin)
    gap = min(3., max(.5, min(width, height) * .015))
    ppi = 1200 * 25.4 / max(width, height)
    path = [group.id for group in parents]
    if parents:
        parent = parents[-1]
        trim = Box(0, 0, parent.w_mm, parent.h_mm) if parent.w_mm > 0 and parent.h_mm > 0 else None
    limits = trim if parents else safe
    boxes = [b for _, b, _ in objects]
    masks = {}
    panels = [set() for _ in objects]
    fixed = set()

    def mask(index, *, opaque=False):
        if index not in masks:
            node = objects[index][0]
            proof = page_image(_isolated_page(page, node), base_dir, ppi, transparent=True)
            alpha = np.asarray(proof.getchannel("A"))
            masks[index] = np.packbits(alpha >= 16), np.packbits(alpha == 255)
        return masks[index][1 if opaque else 0]

    collisions = []
    for i, j in combinations(range(len(objects)), 2):
        if not boxes[i].intersects(boxes[j]):
            continue
        first, second = objects[i][0], objects[j][0]
        pair = {"page": page.id, "group_path": path, "first": first.id, "second": second.id}
        if (page.id, frozenset((first.id, second.id))) in allowed:
            fixed.update((i, j))
            preserved.append(dict(pair, reason="brief"))
            continue
        if _backdrop(first, boxes[i], boxes[j], trim):
            preserved.append(dict(pair, reason="backdrop"))
            panels[j].add(i)
            fixed.add(i)
            continue
        shared = mask(i) & mask(j)
        if not shared.any():
            continue
        # Intervening opaque paint can hide the lower object where these
        # silhouettes intersect. Translucent paint still lets it show through.
        for k in range(i + 1, j):
            if (objects[k][0].blend == "normal" and boxes[k].intersects(boxes[i])
                    and boxes[k].intersects(boxes[j])):
                shared &= ~mask(k, opaque=True)
        pixels = int(np.unpackbits(shared).sum())
        if not pixels:
            preserved.append(dict(pair, reason="occluded"))
            continue
        reason = _motif(first, boxes[i], second, boxes[j])
        if reason:
            preserved.append(dict(pair, reason=reason))
            fixed.update((i, j))
        else:
            collisions.append((i, j, pixels))

    managed = parents[-1] if parents and parents[-1].layout_mode else None
    if managed:
        pad = managed.layout_padding_mm
        bounds = Box(pad - .001, pad - .001, managed.w_mm - pad + .001, managed.h_mm - pad + .001)
        outside = [n.id for n, box, _ in objects if not bounds.contains(box)]
        overflow = [n.id for n, _, _ in objects if n.kind == "text" and n.overflowed]
        if outside or overflow or collisions:
            yield {"code": "GSL-AUTO-002", "severity": "error", "node_id": managed.id,
                   "message": f"Reflow {managed.layout_mode} container {managed.id} on {page.id}",
                   "layout": {"page": page.id, "group_path": path, "mode": managed.layout_mode,
                              "outside": outside, "overflow": overflow, "collisions": len(collisions)}}
    clipped = any(group.clip_d for group in parents)

    def mask_move(index, center=None):
        for move in nearby_moves(boxes[index], parents, center):
            candidate = boxes[index].shift(*move)
            if (all(boxes[k].contains(candidate) for k in panels[index])
                    and not any(candidate.intersects(b) for k, b in enumerate(boxes)
                                if k != index and k not in panels[index])
                    and _fits(candidate, parents, safe)):
                return [round(v, 6) for v in move]
        return None

    if clipped:
        for index, (node, box, locked) in enumerate(objects):
            if node.kind != "text" or not node.content.strip():
                continue
            lost, center = inspect_label(page, node, base_dir, ppi, parents)
            if not lost:
                continue
            move = None
            if not managed and not locked and index not in fixed:
                alone = len(objects) == 1 + len(panels[index])
                move = mask_move(index, center if alone else None)
            yield {"code": "GSL-AUTO-003", "severity": "error", "node_id": node.id,
                   "message": f"Mask clips text {node.id} on {page.id}",
                   "clip": {"page": page.id, "group_path": path, "lost_pixels": lost, "move_mm": move}}

    joint = {}
    if not managed:
        for seed, moves in _joint_plans(collisions, objects, boxes, panels, fixed, limits, parents, safe, gap):
            plans = joint.setdefault(seed, [])
            if moves not in plans:
                plans.append(moves)
    proposals = {}
    for i, j, pixels in collisions:
        first, second = objects[i][0], objects[j][0]
        options = []
        for k in (j, i):
            node, _, locked = objects[k]
            if managed or locked or k in fixed or node.kind in {"barcode", "qrcode"}:
                continue
            if k not in proposals:
                moves = _placements(k, boxes, panels, limits, gap)
                proposals[k] = next((move for move in moves if _fits(boxes[k].shift(*move), parents, safe)), None)
                if clipped and proposals[k] is None:
                    proposals[k] = mask_move(k)
            if proposals[k] is not None:
                dx, dy = proposals[k]
                options.append({"node_id": node.id, "move_mm": [round(dx, 6), round(dy, 6)]})
        options.sort(key=lambda o: sum(map(abs, o["move_mm"])))
        plans = joint.pop(i, [])
        plans.sort(key=lambda plan: sum(d*d for move in plan for d in move["move_mm"]))
        yield {"code": "GSL-AUTO-001", "severity": "error", "node_id": second.id,
               "message": f"Painted overlap between {first.id} and {second.id} on {page.id}",
               "overlap": {"page": page.id, "first": first.id, "second": second.id,
                           "group_path": path, "pixels": pixels, "options": options,
                           "joint_plans": plans if not options or len(collisions) > 1 else []}}


def inspect_overlaps(gir, inset=0., *, allowed=(), preserved=None):
    if preserved is None:
        preserved = []
    issues = []
    for page in gir.pages:
        siblings = ((node, layer.locked) for layer in page.layers if layer.visible and layer.opacity > 0
                    for node in layer.nodes)
        for parents, objects in _scopes(siblings):
            issues.extend(_scope_check(page, gir.base_dir, inset, parents, objects, allowed, preserved))
    return issues
