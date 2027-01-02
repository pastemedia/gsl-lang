"""Fit a large lead and supporting text as a single measured composition."""
from functools import lru_cache

import numpy as np
from PIL import Image

from .gir import GIRNode
from .text_layout import layout_text


# Minimum/maximum painted fraction, tolerated gap, outer margin, type scale.
DENSITIES = {
    "airy": (.05, .10, .26, .12, .72),
    "balanced": (.12, .23, .20, .06, 1.),
    "dense": (.17, .32, .14, .04, 1.18),
}


def eligible(items, options):
    from .autonomous import TEXT
    return ("motif" not in options and 2 <= len(items) <= 10 and items[0].role == "headline"
            and all(e.role in TEXT and e.role != "headline" for e in items[1:]))


def _short_tail(node):
    # Avoid stranding a short unit or time suffix on its own line. Respect
    # deliberate line breaks and leave scripts without spaces to the shaper.
    return (len(node.wrapped_lines) > 1 and "\n" not in node.content and " " in node.content
            and len(node.wrapped_lines[-1].strip()) <= 3)


def plan(items, style, spec):
    from .autonomous import TEXT, broken_words, fail
    lead, *details = items
    edge = min(spec.width, spec.height)
    _, _, _, inset, scale = DENSITIES[style["density"]]
    margin = max(spec.inset, edge * inset)
    width, height = spec.width - 2*margin, spec.height - 2*margin
    gap = edge * .024 / scale
    thickness = edge * .009
    space = height - gap * (len(details)+1) - thickness
    if min(width, space) <= 0:
        fail("Insufficient space for display type")

    single = {name for name, _, _ in spec.approved}

    @lru_cache(maxsize=256)
    def measure(item, pt):
        settings = style["typography"][item.name]
        node = GIRNode(item.name, "text", content=item.value, font_size_pt=pt,
                       font_family=", ".join(settings["families"]), font_features="kern=1",
                       font_weight=700 if TEXT[item.role][0] > 1 else 400,
                       language=settings["language"], direction=settings["direction"],
                       w_mm=round(width, 6), line_height=1.12 if item == lead else 1.25)
        layout_text(node, lambda code, message, span: fail(message), precise=True)
        if node.overflowed or broken_words(node) or (item.name in single and len(node.wrapped_lines) != 1):
            return None
        if item != lead and _short_tail(node):
            return None
        return len(node.wrapped_lines)*pt*node.line_height*25.4/72 + .01

    def fit(item, limit, target):
        low, high = spec.minimum, max(spec.minimum, round(target, 4))
        h = measure(item, high)
        if h and h <= limit:
            return high, h
        best = measure(item, low)
        if not best or best > limit:
            return None
        for _ in range(10):
            mid = round((low+high)/2, 4)
            h = measure(item, mid)
            if h and h <= limit:
                low, best = mid, h
            else:
                high = mid
        return low, best

    choices = []
    for share in (.64, .52, .40, .28):
        title = fit(lead, space*share*scale, width*2)
        if not title:
            continue
        size, head = title
        for factor in (.26, .24, .22, .20, .18, .16, .14, .12, .10, 0.):
            sizes, heights = {lead.name: size}, {lead.name: head}
            remaining = space-head
            for item in details:
                target = min(size/1.25, edge*factor*scale*TEXT[item.role][0])
                # Use the same budget for every supporting frame. If their
                # combined height is too large, reduce the whole scale rather
                # than forcing the last item into whatever remains.
                line = fit(item, space-head, target)
                if not line or line[0]*1.25 > size or line[1] > remaining:
                    break
                sizes[item.name], heights[item.name] = line
                remaining -= line[1]
            else:
                # Reward both a strong lead and readable supporting copy.
                score = size/edge + 2*factor + .3*(1-remaining/space)
                choices.append((score, sizes, heights, remaining))
                break
    if not choices:
        fail("Cannot preserve whole words and a clear display hierarchy at the minimum size")
    _, sizes, heights, slack = max(choices, key=lambda c: c[0])
    # Allocate a small amount of white space around the divider. Keep the
    # remaining outer space balanced even on very tall pages.
    divider_pad = min(edge*.06, slack/2)
    y = margin + (slack-2*divider_pad)*.46
    boxes = {lead.name: (margin, y, width, heights[lead.name])}
    y += heights[lead.name] + gap + divider_pad
    line = (f'  rect accent {{ at:{margin:.6f}mm {y:.6f}mm; size:{width:.6f}mm {thickness:.6f}mm; '
            f'fill:{style["accent"]}; }}')
    y += thickness+gap+divider_pad
    for item in details:
        boxes[item.name] = (margin, y, width, heights[item.name])
        y += heights[item.name]+gap
    return dict(boxes=boxes, sizes=sizes, lines=[line], centered=False)


def check_display(project, roles):
    from .autonomous import broken_words
    nodes = {n.id: n for n in project.gir.pages[0].layers[0].nodes}
    lead = next(nodes[k] for k, role in roles.items() if role == "headline")
    divider = nodes["accent"]
    bottom = divider.y_mm + divider.h_mm
    if lead.y_mm + lead.h_mm > divider.y_mm + .001:
        return "Headline crossed the display divider"
    for key in roles:
        node = nodes[key]
        if broken_words(node):
            return "Display type splits a word"
        if node is lead:
            continue
        if _short_tail(node):
            return "Display details end in an isolated short line"
        if node.font_size_pt * 1.25 > lead.font_size_pt + .001:
            return "Display headline lost its hierarchy"
        if node.y_mm < bottom - .001:
            return "Display details changed order"
        bottom = node.y_mm + node.h_mm


def proof_spacing(path, spec, nodes, density):
    """Measure painted text only, excluding the divider and any framing."""
    with Image.open(path) as proof:
        image = np.asarray(proof.convert("RGB"))
    h, w = image.shape[:2]
    scale = min(w/spec.width, h/spec.height)
    paper = image[0, 0].astype(np.int16)
    painted = np.zeros((h, w), dtype=bool)
    for n in nodes:
        x, y = round(n.x_mm*scale), round(n.y_mm*scale)
        region = np.s_[max(0, y):round((n.y_mm+n.h_mm)*scale),
                       max(0, x):round((n.x_mm+n.w_mm)*scale)]
        painted[region] = (np.abs(image[region].astype(np.int16)-paper) > 16).any(axis=2)
    rows = np.flatnonzero(painted.any(axis=1))
    area = (spec.width-2*spec.inset)*(spec.height-2*spec.inset)*scale**2
    fraction = float(painted.sum())/area if area > 0 else 0.
    largest_gap = float(np.diff(rows).max()-1)/h if len(rows) > 1 else 1.
    # Short promotional copy needs enough ink to carry at thumbnail size.
    # Leave room for deliberate negative space and keep the penalty bounded.
    lower, upper, gap, _, _ = DENSITIES[density]
    penalty = min(18., 100*max(0., lower-fraction, fraction-upper) + 30*max(0., largest_gap-gap))
    return dict(density=density, ink_fraction=round(fraction, 5), largest_gap_fraction=round(largest_gap, 5),
                penalty=round(penalty, 3))
