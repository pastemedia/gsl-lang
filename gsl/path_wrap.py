"""Project flattened, closed contours onto each line band in text-frame space."""
import math

from .vector import commands

TOLERANCE = .01


def _flatten(a, b, c, d, depth=0):
    # Bound deviation from the linear cubic by its two inner control points.
    if max(abs(3*b - 2*a - d), abs(3*c - a - 2*d)) <= 3*TOLERANCE:
        yield d
        return
    if depth >= 20:
        raise ValueError("Excessive path curvature")
    ab, bc, cd = (a+b)/2, (b+c)/2, (c+d)/2
    left, right = (ab+bc)/2, (bc+cd)/2
    mid = (left+right)/2
    yield from _flatten(a, ab, left, mid, depth+1)
    yield from _flatten(mid, right, cd, d, depth+1)


class PathBands:
    def __init__(self, node, frame):
        self.contours = []
        self.width = frame.w_mm
        points = []
        count = 0
        for op, args in commands(node.path_d, node.x_mm-frame.x_mm, node.y_mm-frame.y_mm):
            if not all(math.isfinite(v) and abs(v) <= 1e6 for v in args):
                raise ValueError("Invalid path coordinate")
            if op == "M":
                points = []
                self.contours.append(points)
            if op == "Z":
                continue
            if op == "C":
                if not points:
                    raise ValueError("Expected initial move")
                batch = _flatten(points[-1], *(complex(*args[i:i+2]) for i in range(0, 6, 2)))
            else:
                batch = [complex(*args)]
            for point in batch:
                count += 1
                if count > 100000:
                    raise ValueError("Excessive wrap path")
                points.append(point)
        self.contours = [p for p in self.contours if len(p) >= 3]
        if frame.writing_mode in ("vertical-rl", "vertical-lr"):
            # Project vertical columns using the same horizontal band algorithm.
            self.width = frame.h_mm
            self.contours = [[complex(p.imag, p.real) for p in contour] for contour in self.contours]
        if not self.contours:
            raise ValueError("Wrap path needs an outline")

    def interval(self, y, height, gap, offset=0., width=None):
        width = self.width if width is None else width
        gap += TOLERANCE
        low, high = y - gap, y + height + gap
        blocked = []
        for contour in self.contours:
            left, right = math.inf, -math.inf
            prev = contour[-1]
            for point in contour:
                a, b = sorted((prev, point), key=lambda p: p.imag)
                prev = point
                if b.imag < low or a.imag > high:
                    continue
                start, end = a.real, b.real
                if a.imag != b.imag:
                    slope = (end-start)/(b.imag-a.imag)
                    start += max(0, low-a.imag)*slope
                    end -= max(0, b.imag-high)*slope
                left, right = min(left, start, end), max(right, start, end)
            if left <= right:
                blocked.append((left-gap-offset, right+gap-offset))
        x = 0.
        best = (0., 0.)
        for left, right in sorted(blocked) + [(width, width)]:
            if min(left, width)-x > best[1]:
                best = x, min(left, width)-x
            x = max(x, right)
        return best
