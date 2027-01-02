"""Geometry for agent-supplied regions in normalized, oriented source space."""
import numpy as np


def _edges(points):
    return zip(points, points[1:] + points[:1])


def _area(points):
    return abs(sum(a*d-b*c for (a, b), (c, d) in _edges(points))) / 2


def _cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def _intersect(a, b, c, d):
    for i in (0, 1):
        if max(min(a[i], b[i]), min(c[i], d[i])) > min(max(a[i], b[i]), max(c[i], d[i])):
            return False
    return _cross(a, b, c)*_cross(a, b, d) <= 0 and _cross(c, d, a)*_cross(c, d, b) <= 0


def valid_region(points):
    if len(points) == 2:
        (l, t), (r, b) = points
        return l < r and t < b
    if len(set(points)) != len(points) or _area(points) < 1e-10:
        return False
    for i, (a, b) in enumerate(_edges(points)):
        prev = points[i-1]
        if _cross(prev, a, b) == 0 and sum((prev[k]-a[k])*(b[k]-a[k]) for k in (0, 1)) > 0:
            return False
        for j, (c, d) in enumerate(_edges(points)):
            if 1 < j-i < len(points)-1 and _intersect(a, b, c, d):
                return False
    return True


def region_subject(rule):
    xs, ys = zip(*rule.points)
    data = {"kind": "region", "label": rule.label, "reference": None,
            "box": [min(xs), min(ys), max(xs), max(ys)]}
    if len(rule.points) > 2:
        data["polygon"] = [list(point) for point in rule.points]
    return data


def retained(points, left, top, right, bottom):
    """Clip the polygon against four half planes, preserving winding."""
    clipped = points
    for axis, side, limit in ((0, 1, left), (1, 1, top), (0, -1, right), (1, -1, bottom)):
        output = []
        for a, b in _edges(clipped):
            start = side*(a[axis]-limit)
            end = side*(b[axis]-limit)
            if (start >= 0) != (end >= 0):
                t = start/(start-end)
                output.append([x+t*(y-x) for x, y in zip(a, b)])
            if end >= 0:
                output.append(b)
        clipped = output
    return min(1., _area(clipped)/_area(points))


def interior(points, u, v):
    """Even-odd membership of the visibility grid, including concave outlines."""
    inside = np.zeros((v.size, u.size), dtype=bool)
    for (x, y), (r, b) in _edges(points):
        if b != y:
            inside ^= ((y > v) != (b > v)) & (u < x+(v-y)*(r-x)/(b-y))
    return inside
