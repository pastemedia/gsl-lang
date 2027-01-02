"""Scale a vector illustration and measured copy as a single composition."""
from functools import lru_cache
from itertools import combinations
from math import ceil, cos, sin, tau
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
    if explicit and options.get("prefer") == "illustrated":
        fail("Choose stack, split or feature to position a required motif")
    if not explicit and options.get("prefer") != "illustrated" and (
            has_images or options.get("type") not in ("poster", "invitation")):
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


def _fit_width(measure, value, family, weight, size, minimum, width, language, direction):
    height = measure(value, family, weight, size, width, language, direction)
    if height is not None:
        return size, height
    low, high = minimum, size
    height = measure(value, family, weight, low, width, language, direction)
    if height is None:
        return low, None
    for _ in range(9):
        candidate = round((low+high)/2, 4)
        if candidate <= low or candidate >= high:
            break
        result = measure(value, family, weight, candidate, width, language, direction)
        if result is None:
            high = candidate
        else:
            low, height = candidate, result
    return low, height


def _fit(items, spec, style, options, region, side, after, measure, *, mixed=True):
    from .autonomous import TEXT
    name, layers = options["illustration"]
    formal = style["type"] in ("invitation", "certificate")
    left, upper, width, height = region
    edge = min(width, height, spec.width, spec.height)
    if not mixed:
        edge = min(spec.width, spec.height)
    type_edge = max(edge, .85*min(spec.width, spec.height))
    if edge <= 0:
        return None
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
                base = type_edge*(.49 if e.role == "headline" else .108*ratio)
                pt = max(spec.minimum, round(base*scale, 4))
                bold = ratio > 1
                setting = style["typography"][e.name]
                pt, h = _fit_width(measure, e.value, ", ".join(setting["families"]),
                                   700 if bold else 400, pt, spec.minimum, tw,
                                   setting["language"], setting["direction"])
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
        return None
    score, d, tw, th, used, gap, heights, sizes = max(choices, key=lambda c: c[0])
    if side:
        x, y, tx, ty = left, upper+(height-d)/2, left+d+pad, upper+(th-used)/2
        if style["reading_direction"] == "rtl":
            x, tx = left+width-d, left
    else:
        top = upper+(height-d-pad-used)/2
        x, y = left+(width-d)/2, top+(used+pad if after else 0)
        tx, ty = left, top+(0 if after else d+pad)
    boxes = {}
    for e in items:
        boxes[e.name] = (tx, ty, tw, heights[e.name])
        ty += heights[e.name]+gap
    lines = []
    for key, (color, segments) in layers:
        data = encode((op, [v*d/100 for v in coords]) for op, coords in segments)
        lines.append(f'  path {key} {{ at:{x:.6f}mm {y:.6f}mm; d:"{data}"; fill:{style[color]}; }}')
    position = "right" if style["reading_direction"] == "rtl" else "left"
    details = dict(name=name, placement=position if side else "below" if after else "above",
                   layers=[key for key, _ in layers], bounds_mm=[x, y, d, d],
                   palette=[style[k] for k in ("ink", "accent", "paper")])
    return score, dict(boxes=boxes, sizes=sizes, lines=lines, centered=formal or not side), details


def _pictures(images, assets, ppi, width, height, gap, edge):
    """Compare centred grids at actual source proportions and press resolution."""
    if min(width, height) <= 0:
        return None
    best = None
    for cols in range(1, len(images)+1):
        rows = ceil(len(images)/cols)
        cw = (width-(cols-1)*gap)/cols
        ch = (height-(rows-1)*gap)/rows
        boxes, area = {}, 0.
        for index, item in enumerate(images):
            sw, sh = assets[item.value]["pixels"]
            scale = min(cw/sw, ch/sh, 25.4/(ppi+.01))
            if item.role == "logo":
                scale = min(scale, edge*.32/max(sw, sh))
            w, h = sw*scale, sh*scale
            if min(w, h) < min(8., .08*edge):
                break
            row, col = divmod(index, cols)
            count = min(cols, len(images)-row*cols)
            x = ((cols-count)/2+col)*(cw+gap)+(cw-w)/2
            y = row*(ch+gap)+(ch-h)/2
            boxes[item.name] = (x, y, w, h)
            area += w*h
        if len(boxes) == len(images) and (best is None or area > best[0]):
            best = area, boxes
    return best


def _prominence(images, boxes, area):
    # Allocate the available image budget in proportion to the declared roles.
    weights = {"hero": 1., "product": .8, "supporting": .45, "logo": .1}
    total = sum(weights[item.role] for item in images)
    budget = min(.42, .22*total)
    return sum(min(weights[item.role]/total, boxes[item.name][2]*boxes[item.name][3]/(area*budget))
               for item in images)


def plan(items, spec, style, options, layout, assets, ppi, photo=None):
    from .autonomous import TEXT, fail, measure_copy
    images = [e for e in items if e.role not in TEXT]
    copy = [e for e in items if e.role in TEXT]
    @lru_cache(maxsize=1024)
    def measure(*args):
        return measure_copy(*args, whole_words=True)
    edge = min(spec.width, spec.height)
    m, gap = max(edge*.055, spec.inset), edge*.035
    w, h = spec.width-2*m, spec.height-2*m
    side = layout == "split" or (layout == "illustrated" and w > h)
    after = layout == "stack"
    if any("no-opaque-samples" in assets[e.value]["warnings"] for e in images):
        fail("Use visible images for an illustrated layout")
    if not images or photo:
        region = photo["region_mm"] if photo else (m, m, w, h)
        if photo:
            side = region[2] > 1.4*region[3]
        choice = _fit(copy, spec, style, options, region, side, after, measure, mixed=bool(images))
        if photo and not choice:
            choice = _fit(copy, spec, style, options, region, not side, after, measure)
        if not choice:
            fail("Cannot fit the motif and complete copy above the minimum type size")
        _, art, details = choice
        if photo:
            b = spec.bleed
            art["boxes"][images[0].name] = (-b, -b, spec.width+2*b, spec.height+2*b)
            details["panel_mm"] = photo["panel_mm"]
        return art, details

    best = None
    for share in (.55, .45, .35, .25):
        iw, ih = (w*share, h) if side else (w, h*share)
        grid = _pictures(images, assets, ppi, iw, ih, gap*.6, edge)
        if not grid:
            continue
        area, boxes = grid
        # Recover unused letterbox space for the adjacent illustration and type.
        top = min(b[1] for b in boxes.values())
        left = min(b[0] for b in boxes.values())
        if side:
            iw = max(b[0]+b[2] for b in boxes.values())-left
            ix, iy = m-left, m
            region = (m+iw+gap, m, w-iw-gap, h)
            if style["reading_direction"] == "rtl":
                ix += w-iw
                region = (m, m, w-iw-gap, h)
        else:
            ih = max(b[1]+b[3] for b in boxes.values())-top
            ix, iy = m, m-top+(0 if after else h-ih)
            region = (m, m+(ih+gap if after else 0), w, h-ih-gap)
        choice = _fit(copy, spec, style, options, region, region[2] > 1.55*region[3], after, measure)
        if not choice:
            continue
        _, art, details = choice
        frames = {key: [ix+x, iy+y, pw, ph] for key, (x, y, pw, ph) in boxes.items()}
        art["boxes"].update(frames)
        prominence = _prominence(images, frames, w*h)
        details.update(image_frames_mm=frames, image_area_fraction=round(area/(w*h), 5),
                       image_prominence=round(prominence, 5))
        type_scale = sum(min(1., art["sizes"][e.name]/max(spec.minimum, edge*.108*TEXT[e.role][0]))
                         for e in copy)/len(copy)
        score = 2*type_scale + prominence + area/(w*h) + details["bounds_mm"][2]/edge
        if best is None or score > best[0]:
            best = score, art, details
    if not best:
        fail("Cannot fit images, motif and copy at the requested resolution and type size")
    return best[1:]


def occupancy(project, details, spec):
    """Fraction of the available axis spanned by both copy and illustration."""
    x, y, w, h = details["bounds_mm"]
    text = [n for n in project.gir.pages[0].layers[0].nodes if n.kind == "text"]
    if "image_frames_mm" in details:
        frames = text+[n for n in project.gir.pages[0].layers[0].nodes if n.kind == "image"]
        used = max(y+h, max(n.y_mm+n.h_mm for n in frames))-min(y, min(n.y_mm for n in frames))
        return min(1., used/(spec.height-2*spec.inset))
    if details["placement"] in ("left", "right"):
        span = max(x+w, max(n.x_mm+n.w_mm for n in text))-min(x, min(n.x_mm for n in text))
        return min(1., span/(spec.width-2*spec.inset), max(h, max(n.y_mm+n.h_mm for n in text)
                   - min(n.y_mm for n in text))/(spec.height-2*spec.inset))
    top = min(y, min(n.y_mm for n in text))
    bottom = max(y+h, max(n.y_mm+n.h_mm for n in text))
    return min(1., (bottom-top)/(spec.height-2*spec.inset))


def check_composition(project, details, roles):
    x, y, w, h = details["bounds_mm"]
    text = [n for n in project.gir.pages[0].layers[0].nodes if n.kind == "text"]
    if "panel_mm" in details:
        px, py, pw, ph = details["panel_mm"]
        if any(min(n.x_mm-px, n.y_mm-py, px+pw-n.x_mm-n.w_mm, py+ph-n.y_mm-n.h_mm) < -.001
               for n in text):
            return "Keep the copy on its photo panel"
    if "image_frames_mm" in details:
        pictures = [n for n in project.gir.pages[0].layers[0].nodes if n.kind == "image"]
        if {n.id for n in pictures} != set(details["image_frames_mm"]):
            return "Keep every illustration image"
        bounds = [(x, y, w, h)]+[(n.x_mm, n.y_mm, n.w_mm, n.h_mm) for n in text]
        for n in pictures:
            if any(n.x_mm < a+c-.001 and n.x_mm+n.w_mm > a+.001 and
                   n.y_mm < b+d-.001 and n.y_mm+n.h_mm > b+.001 for a, b, c, d in bounds):
                return "Keep image frames separate from artwork and copy"
            bounds.append((n.x_mm, n.y_mm, n.w_mm, n.h_mm))
    if any(n.x_mm < x+w and n.x_mm+n.w_mm > x and n.y_mm < y+h and n.y_mm+n.h_mm > y for n in text):
        return "Copy must remain outside the motif"
    if any(a.y_mm+a.h_mm > b.y_mm+.001 for a, b in zip(text, text[1:])):
        return "Keep the original reading order and separate text frames"
    titles = [n.font_size_pt for n in text if roles.get(n.id) == "headline"]
    if titles and any(n.font_size_pt > min(titles)+.001 for n in text if roles.get(n.id) != "headline"):
        return "Keep headlines at least as large as supporting copy"
    return None
