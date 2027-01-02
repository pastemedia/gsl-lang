"""Scale a vector illustration and measured copy as a single composition."""
from functools import lru_cache
from itertools import combinations
from math import cos, sin, tau
import re

from PIL import Image, ImageChops

from .ast_nodes import IdentValue, StringValue
from .vector import encode, path_mask


def _disc(x, y, r):
    k = r*.552285
    return [("M", (x+r, y)), ("C", (x+r, y+k, x+k, y+r, x, y+r)),
            ("C", (x-k, y+r, x-r, y+k, x-r, y)), ("C", (x-r, y-k, x-k, y-r, x, y-r)),
            ("C", (x+k, y-r, x+r, y-k, x+r, y)), ("Z", ())]


def _radial(count, shape):
    result = []
    for i in range(count):
        c, s = cos(tau*i/count), sin(tau*i/count)
        for op, coords in shape:
            values = []
            for x, y in zip(coords[::2], coords[1::2]):
                values.extend((50+x*c-y*s, 50+x*s+y*c))
            result.append((op, values))
    return result


def preset(name):
    if name == "bloom":
        petals = _radial(12, [("M", (10, 0)), ("C", (25, -8, 43, -11, 50, 0)),
                              ("C", (43, 11, 25, 8, 10, 0)), ("Z", ())])
        return [("accent", petals), ("paper", _disc(50, 50, 15)), ("ink", _disc(50, 50, 12))]
    if name == "sunburst":
        rays = _radial(24, [("M", (21, -1)), ("L", (49, -3)), ("L", (49, 3)),
                            ("L", (21, 1)), ("Z", ())])
        return [("ink", rays), ("accent", _disc(50, 50, 18))]
    arches = []
    for i in range(6):
        l, r, k = i*6, 100-i*6, (50-i*6)*.552285
        arches.extend([("M", (l, 98)), ("L", (l, 50)), ("C", (l, 50-k, 50-k, l, 50, l)),
                       ("C", (50+k, l, r, 50-k, r, 50)), ("L", (r, 98)), ("L", (r-3, 98)),
                       ("L", (r-3, 50)), ("C", (r-3, 53-k, 47+k, l+3, 50, l+3)),
                       ("C", (53-k, l+3, l+3, 53-k, l+3, 50)), ("L", (l+3, 98)), ("Z", ())])
    return [("ink", arches), ("accent", _disc(50, 68, 12))]


def _path(data, field, fail):
    tokens = data.split()
    segments = []
    i, opened = 0, False
    while i < len(tokens):
        op = tokens[i]
        n = {"M": 2, "L": 2, "C": 6, "Z": 0}.get(op)
        if (n is None or i+n >= len(tokens) or (op == "M") == opened or len(segments) >= 256):
            fail("Use closed paths of up to 256 explicit M, L, C and Z commands", field)
        values = tokens[i+1:i+1+n]
        if any(not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,6})?", v) or float(v) > 100 for v in values):
            fail("Use space-separated motif coordinates from 0 to 100", field)
        segments.append((op, tuple(map(float, values))))
        opened = op != "Z"
        i += n+1
    if opened or not segments or not path_mask(encode(segments), (256, 256), 0, 0, 25.4*2.56).getbbox():
        fail("Expected closed motif paths with visible filled area", field)
    return segments


def read_motif(field, options, fail):
    v = field.values
    if len(v) == 1 and isinstance(v[0], IdentValue) and v[0].name in ("bloom", "sunburst", "arches"):
        if "motif" in options:
            fail("Choose one preset or supply custom layers", field)
        options["motif"] = v[0].name
    elif (len(v) == 2 and isinstance(v[0], IdentValue) and v[0].name in ("ink", "paper", "accent")
          and isinstance(v[1], StringValue) and options.get("motif", "custom") == "custom"):
        options["motif"] = "custom"
        layers = options.setdefault("layers", [])
        if len(layers) >= 8:
            fail("Use up to eight motif layers", field)
        layers.append((v[0].name, _path(v[1].value, field, fail)))
    else:
        fail("Expected bloom, sunburst, arches or a palette role and quoted vector path", field)


def prepare(options, names, rules, has_images, fail):
    explicit = "motif" in options
    if has_images and (explicit or options.get("prefer") == "illustrated"):
        fail("Vector compositions require text roles without image roles")
    if explicit and options.get("prefer") in ("overlay", "illustrated"):
        fail("Choose stack, split or feature to position a required motif")
    if not explicit and (has_images or (options.get("type") not in ("poster", "invitation")
                                       and options.get("prefer") != "illustrated")):
        return
    name = options.get("motif", "bloom" if options.get("type") == "invitation" else "sunburst")
    layers = options.get("layers") or preset(name)
    ids = []
    for i in range(len(layers)):
        key = f"motif_{i+1}"
        while key in names:
            key += "_"
        ids.append(key)
        if explicit:
            rules.append(f"inside: front {key} 0mm;")
    for a, b in combinations(ids, 2):
        rules.append(f"allow-overlap: front {a} {b};")
    options["illustration"] = (name, list(zip(ids, layers)))


def coverage(project, details):
    """Measure the flattened mark after palette changes and knockout layers."""
    nodes = {n.id: n for n in project.gir.pages[0].layers[0].nodes}
    paper = Image.new("RGB", (256, 256), nodes["paper"].fill.to_rgb_tuple())
    proof = paper.copy()
    x, y, size, _ = details["bounds_mm"]
    factor = 256/size
    for key in details["layers"]:
        node = nodes.get(key)
        if node is None or not node.path_d or not node.fill:
            return 0.
        mask = path_mask(node.path_d, proof.size, (node.x_mm-x)*factor, (node.y_mm-y)*factor, 25.4*factor)
        proof.paste(node.fill.to_rgb_tuple(), (0, 0, 256, 256), mask)
    delta = ImageChops.difference(proof, paper)
    visible = delta.convert("L").point(lambda p: 255 if p > 8 else 0)
    return visible.histogram()[255]/(256*256)


def _fit_width(measure, value, family, weight, size, minimum, width):
    height = measure(value, family, weight, size, width)
    if height is not None:
        return size, height
    low, high = minimum, size
    height = measure(value, family, weight, low, width)
    if height is None:
        return low, None
    for _ in range(9):
        candidate = round((low+high)/2, 4)
        if candidate <= low or candidate >= high:
            break
        result = measure(value, family, weight, candidate, width)
        if result is None:
            high = candidate
        else:
            low, height = candidate, result
    return low, height


def plan(items, spec, style, options, layout):
    from .autonomous import TEXT, fail, measure_copy
    name, layers = options["illustration"]
    measure = lru_cache(maxsize=512)(measure_copy)
    formal = style["type"] in ("invitation", "certificate")
    side = layout == "split" or (layout == "illustrated" and spec.width > spec.height)
    after = layout == "stack"
    edge = min(spec.width, spec.height)
    m = max(edge*.055, spec.inset)
    width, height = spec.width-2*m, spec.height-2*m
    pad = edge*.045
    choices = []
    for share in (.46, .38, .30, .22):
        d = min(width*share, height) if side else min(height*share, width)
        tw, th = (width-d-pad, height) if side else (width, height-d-pad)
        if min(tw, th, d) <= 0:
            continue
        for scale in (1.35, 1.18, 1., .86, .72, .58, .44, .30, 0.):
            sizes, heights = {}, {}
            for e in items:
                ratio = TEXT[e.role][0]
                base = edge*(.49 if e.role == "headline" else .108*ratio)
                pt = max(spec.minimum, round(base*scale, 4))
                bold = ratio > 1
                pt, h = _fit_width(measure, e.value, style["display" if bold else "body"],
                                   700 if bold else 400, pt, spec.minimum, tw)
                if h is None:
                    break
                heights[e.name], sizes[e.name] = h, pt
            gap = min(th/(len(items)*5), edge*.023)
            used = sum(heights.values())+gap*(len(items)-1)
            if len(heights) == len(items) and used <= th:
                titles = [sizes[e.name] for e in items if e.role == "headline"]
                other = [sizes[e.name] for e in items if e.role != "headline"]
                if titles and other and min(titles) < max(other):
                    continue
                choices.append((scale+share*1.6, d, tw, th, used, gap, heights, sizes))
                break
    if not choices:
        fail("Cannot fit the motif and complete copy above the minimum type size")
    _, d, tw, th, used, gap, heights, sizes = max(choices, key=lambda c: c[0])
    if side:
        x, y, tx, ty = m, (spec.height-d)/2, m+d+pad, m+(th-used)/2
    else:
        top = (spec.height-d-pad-used)/2
        x, y, tx, ty = (spec.width-d)/2, top+(used+pad if after else 0), m, top+(0 if after else d+pad)
    boxes = {}
    for e in items:
        boxes[e.name] = (tx, ty, tw, heights[e.name])
        ty += heights[e.name]+gap
    lines = []
    for key, (color, segments) in layers:
        data = encode((op, [v*d/100 for v in coords]) for op, coords in segments)
        lines.append(f'  path {key} {{ at:{x:.6f}mm {y:.6f}mm; d:"{data}"; fill:{style[color]}; }}')
    details = dict(name=name, placement="left" if side else "below" if after else "above",
                   layers=[key for key, _ in layers], bounds_mm=[x, y, d, d],
                   palette=[style[k] for k in ("ink", "accent", "paper")])
    return dict(boxes=boxes, sizes=sizes, lines=lines, centered=formal or not side), details


def occupancy(project, details, spec):
    """Fraction of the available axis spanned by both copy and illustration."""
    x, y, w, h = details["bounds_mm"]
    text = [n for n in project.gir.pages[0].layers[0].nodes if n.kind == "text"]
    if details["placement"] == "left":
        span = max(n.x_mm+n.w_mm for n in text)-x
        return min(1., span/(spec.width-2*spec.inset), max(h, max(n.y_mm+n.h_mm for n in text)
                   - min(n.y_mm for n in text))/(spec.height-2*spec.inset))
    top = min(y, min(n.y_mm for n in text))
    bottom = max(y+h, max(n.y_mm+n.h_mm for n in text))
    return min(1., (bottom-top)/(spec.height-2*spec.inset))


def check_composition(project, details, roles):
    x, y, w, h = details["bounds_mm"]
    text = [n for n in project.gir.pages[0].layers[0].nodes if n.kind == "text"]
    if any(n.x_mm < x+w and n.x_mm+n.w_mm > x and n.y_mm < y+h and n.y_mm+n.h_mm > y for n in text):
        return "Copy must remain outside the motif"
    if any(a.y_mm+a.h_mm > b.y_mm+.001 for a, b in zip(text, text[1:])):
        return "Keep the original reading order and separate text frames"
    titles = [n.font_size_pt for n in text if roles.get(n.id) == "headline"]
    if titles and any(n.font_size_pt > min(titles)+.001 for n in text if roles.get(n.id) != "headline"):
        return "Keep headlines at least as large as supporting copy"
    return None
