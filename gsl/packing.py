"""Bounded best-first search for small painted collisions in two dimensions."""
from heapq import heappop, heappush
from itertools import count


def _axis(bounds, edges):
    """Fit translations with constraints delta[b] >= delta[a] + distance."""
    lo = {i: v[0] for i, v in bounds.items()}
    hi = {i: v[1] for i, v in bounds.items()}
    if any(lo[i] > hi[i] for i in lo):
        return None
    # Propagate the available space along each chain. Every cycle requires
    # positive additional width (or height), so cannot be feasible.
    for _ in lo:
        changed = False
        for a, b, distance in edges:
            if lo[a] + distance > hi[b] + 1e-8:
                return None
            if lo[a] + distance > lo[b] + 1e-8:
                lo[b] = lo[a] + distance
                changed = True
            if hi[b] - distance < hi[a] - 1e-8:
                hi[a] = hi[b] - distance
                changed = True
        if not changed:
            break
    else:
        return None

    def clamp(i, x):
        return min(hi[i], max(lo[i], x))

    # Coordinate ascent on the separation multipliers. A pair shares the
    # displacement until one member reaches its available travel limit.
    raw = dict.fromkeys(lo, 0.)
    multipliers = [0.] * len(edges)
    for _ in range(48):
        largest = 0.
        for k, (a, b, distance) in enumerate(edges):
            violation = clamp(a, raw[a]) + distance - clamp(b, raw[b])
            step = max(-multipliers[k], violation / 2)
            multipliers[k] += step
            raw[a] -= step
            raw[b] += step
            largest = max(largest, abs(step))
        if largest < 1e-7:
            break
    # Finish any small residual in a bounded number of passes. Propagated
    # upper limits ensure each successor has room for its predecessors.
    result = {i: clamp(i, raw[i]) for i in lo}
    for _ in lo:
        for a, b, distance in edges:
            result[b] = max(result[b], result[a] + distance)
    return result


def pack(component, boxes, panels, immovable, limits, gap, fits):
    """Yield up to three plans, preserving the local coordinates of anchors."""
    if not limits or not 3 <= len(component) <= 10 or len(component - immovable) < 2:
        return
    moving = sorted(component - immovable)
    starts = [(b.left, b.top) for b in boxes]
    ends = [(b.right, b.bottom) for b in boxes]
    bounds = [{}, {}]
    for i in moving:
        frames = [limits, *(boxes[j] for j in panels[i])]
        bounds[0][i] = (max(b.left for b in frames) - boxes[i].left,
                        min(b.right for b in frames) - boxes[i].right)
        bounds[1][i] = (max(b.top for b in frames) - boxes[i].top,
                        min(b.bottom for b in frames) - boxes[i].bottom)
    pairs = [(i, j) for i in moving for j in range(len(boxes))
             if j not in panels[i] and (j not in bounds[0] or j > i)]
    queue, visited, emitted = [], set(), set()
    serial = count()

    def enqueue(rules):
        if rules in visited:
            return
        visited.add(rules)
        intervals = [axis.copy() for axis in bounds]
        edges = [[], []]
        for axis, a, b in sorted(rules):
            distance = ends[a][axis] + gap - starts[b][axis]
            travel = intervals[axis]
            if a not in travel:
                low, high = travel[b]
                travel[b] = max(low, distance), high
            elif b not in travel:
                low, high = travel[a]
                travel[a] = low, min(high, -distance)
            else:
                edges[axis].append((a, b, distance))
        x, y = (_axis(*args) for args in zip(intervals, edges))
        if x is None or y is None:
            return
        cost = sum(x[i]**2 + y[i]**2 for i in moving)
        heappush(queue, (cost, next(serial), rules, x, y))

    # Try the nearest separating edge for every original intersection in
    # one projection. Regular grids can otherwise exhaust the state budget
    # exploring cheaper partial arrangements before reaching a complete one.
    nearest = set()
    for i, j in pairs:
        if boxes[i].intersects(boxes[j]):
            _, axis, a, b = min((ends[a][axis] - starts[b][axis], axis, a, b)
                                for axis in (0, 1) for a, b in ((i, j), (j, i)))
            nearest.add((axis, a, b))
    enqueue(frozenset(nearest))
    if not queue:
        enqueue(frozenset())
    for step in range(128):
        if step == 1:
            enqueue(frozenset())
        if not queue:
            break
        _, _, rules, x, y = heappop(queue)
        placed = boxes.copy()
        moves = []
        for i in moving:
            dx, dy = round(x[i], 6), round(y[i], 6)
            placed[i] = boxes[i].shift(dx, dy)
            if dx or dy:
                moves.append((i, dx, dy))
        for i, j in pairs:
            if placed[i].intersects(placed[j]):
                # Explore each possible separating edge for this pair.
                for axis in (0, 1):
                    for a, b in ((i, j), (j, i)):
                        enqueue(rules | {(axis, a, b)})
                break
        else:
            if (len(moves) >= 2 and tuple(moves) not in emitted
                    and all(fits(placed[i]) and all(boxes[j].contains(placed[i]) for j in panels[i])
                            for i in moving)):
                emitted.add(tuple(moves))
                yield moves
                if len(emitted) == 3:
                    break
