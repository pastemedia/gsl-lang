"""Compose duplex vertical-fold brochures from semantic panel copy."""
from base64 import b64encode
from dataclasses import replace
import json
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from .art_direction import direction
from .ast_nodes import Declaration, Directive, IdentValue, NumberValue, StringValue
from .autonomous import THEMES, fail, parse_design, quote, stage_assets
from .brand import read_profile
from .page_review import refine_pages
from .diagnostics import GSLError
from .formatter import format_module
from .gir import GIRNode
from .image_resolution import DEFAULT_PRESS_PPI
from .sdk import GSLProject
from .text_layout import layout_text


# Left to right looking at each side upright, turning about the vertical edge.
ORDERS = {
    "half-fold": (("back", "front"), ("left", "right")),
    "roll-fold": (("flap", "back", "front"), ("left", "center", "right")),
    "z-fold": (("three", "four", "front"), ("one", "two", "back")),
}


def _parse(module):
    block = module.items[-1]
    if not isinstance(block, Directive) or block.name != "brochure":
        fail('Expected a final @brochure "Title" block')
    common, panels, images = [], {}, {}
    fold = tuck = None
    for field in block.body or []:
        if not isinstance(field, Declaration):
            fail("Expected brochure declarations", field)
        key, v = field.name, field.values
        if key in ("panel", "illustration"):
            target = panels if key == "panel" else images
            if (len(v) != 3 or not isinstance(v[0], IdentValue) or v[0].name in target
                    or not all(isinstance(s, StringValue) and s.value.strip() for s in v[1:])):
                fail(f"Supply a unique panel ID and two nonempty strings for {key}", field)
            target[v[0].name] = (v[1].value, v[2].value)
        elif key == "fold":
            if fold or len(v) != 1 or not isinstance(v[0], IdentValue) or v[0].name not in ORDERS:
                fail("Specify one half-fold, roll-fold or z-fold", field)
            fold = v[0].name
        elif key == "tuck":
            if (tuck is not None or len(v) != 1 or not isinstance(v[0], NumberValue)
                    or v[0].unit != "mm" or not isfinite(v[0].value) or v[0].value <= 0):
                fail("Specify one positive tuck reduction in mm", field)
            tuck = v[0].value
        elif key in ("size", "bleed", "safe-inset", "min-font-size", "contrast-all", "theme", "proofread"):
            common.append(field)
        else:
            fail(f"Unknown brochure property {key}", field)
    if not fold:
        fail("Choose a brochure fold")
    names = sum(ORDERS[fold], ())
    if set(panels) != set(names) or not images.keys() <= panels.keys():
        fail("Supply the required panels and use their IDs for illustrations: " + ", ".join(names))
    if fold != "roll-fold" and tuck is not None:
        fail("Only roll-fold brochures use tuck reduction")
    design = replace(block, name="design", body=common)
    source = format_module(replace(module, items=[*module.items[:-1], design]))
    defaults = {"size": "297mm 210mm", "bleed": "3mm", "safe-inset": "6mm", "min-font-size": "10pt"}
    extra = "".join(f"{k}:{v};" for k, v in defaults.items() if not any(d.name == k for d in common))
    _, options, _, spec = parse_design(source.rstrip()[:-1]+extra+'headline: title "Brochure";}', module.file)
    if options.get("pixels") or spec.inset <= 0:
        fail("Brochures require physical dimensions and a positive safe inset")
    return fold, (tuck or 3.) if fold == "roll-fold" else 0., panels, images, spec, options.get("theme", "paper")


def fold_plan(fold, tuck, spec):
    orders = ORDERS[fold]
    full = (spec.width+tuck)/len(orders[0])
    widths = [full-tuck]+[full]*(len(orders[0])-1)
    if min(widths)-2*spec.inset < 20 or spec.height-2*spec.inset < 35:
        fail("Increase the sheet size or reduce the tuck or inset")
    sides = {}
    for side, order, sizes in zip(("outside", "inside"), orders, (widths, widths[::-1])):
        x, entries = 0., []
        for name, width in zip(order, sizes):
            entries.append({"panel": name, "x_mm": x, "width_mm": width})
            x += width
        sides[side] = {"panels": entries, "folds_mm": [p["x_mm"] for p in entries[1:]]}
    return sides


def _measure(copy, family, weight, pt, width):
    node = GIRNode("probe", "text", content=copy, font_family=family, font_weight=weight,
                   font_size_pt=pt, line_height=1.25, w_mm=round(width, 6))
    layout_text(node, lambda code, message, span: fail(message))
    if node.overflowed:
        return None
    step = max(pt*25.4/72, max(6, round(pt*96/72))*25.4/96)*node.line_height
    return len(node.wrapped_lines)*step+.6


def _fit(panel, copy, style, spec, width, height, picture, measure):
    gap = min(6., height*.04)
    minimum = spec.minimum
    body = max(minimum, min(16., round(measure*.18)))
    title = max(body, min(56., measure*(.59 if panel == "front" else .32)))
    while True:
        body_h = _measure(copy[1], style["body"], 400, body, width)
        heading = title
        # Keep display copy at least as prominent as body copy during fitting.
        floor = min(title, body*(1.6 if panel == "front" else 1.25))
        while body_h is not None and body_h+gap < height:
            title_h = _measure(copy[0], style["display"], 700, heading, width)
            if title_h is not None:
                used = title_h+gap+body_h
                if not picture and used <= height:
                    return heading, title_h, body, body_h, gap, 0.
                if picture:
                    photo_h = min(picture[1], height-used-gap)
                    if photo_h >= max(8., picture[1]*.55, 8*picture[1]/picture[0]):
                        return heading, title_h, body, body_h, gap, photo_h
            if heading <= floor:
                break
            heading = max(floor, round(heading*.9, 4))
        if body <= minimum:
            fail(f"Panel {panel} cannot fit its copy at the minimum type size")
        body = max(minimum, body-.5)


def _compose(sides, panels, images, assets, spec, style, ppi):
    m, bleed, height = spec.inset, spec.bleed, spec.height-2*spec.inset
    source = ["@version 0.8;", f"document brochure {{ size:{spec.width}mm {spec.height}mm; bleed:{bleed}mm;"]
    rules = [f"size:{spec.width}mm {spec.height}mm; pages:2; bleed:{bleed}mm;",
             f"safe-inset:{m}mm; min-font-size:{spec.minimum}pt; contrast-all:{spec.contrast_all};",
             f"proofread:{spec.proofread};"]
    for number, (side, layout) in enumerate(sides.items(), 1):
        source.append(f"  page {side} {{")
        measure = min(p["width_mm"] for p in layout["panels"])-2*m
        fits = {}
        for entry in layout["panels"]:
            name, w = entry["panel"], entry["width_mm"]-2*m
            picture = None
            if name in images:
                ref = images[name][0]
                sw, sh = assets[ref]["pixels"]
                scale = min(w/sw, height*.42/sh, 25.4/(ppi+.01))
                if min(sw, sh)*scale < 8 or "no-opaque-samples" in assets[ref]["warnings"]:
                    fail(f"Use a larger, visible illustration for {name}")
                picture = (sw*scale, sh*scale)
            copy = panels[name]
            heading, th, body, bh, gap, ph = _fit(name, copy, style, spec, w, height-4, picture, measure)
            entry.update(title_pt=heading, body_pt=body)
            free = height-4-th-bh-gap-(ph+gap if picture else 0)
            fits[name] = (picture, heading, th, body, bh, gap, ph, free)
        aligned = min(fit[-1] for key, fit in fits.items() if key != "front")*.22
        for i, entry in enumerate(layout["panels"]):
            name, start, span = entry["panel"], entry["x_mm"], entry["width_mm"]
            x, w = start+m, span-2*m
            paper, ink, accent = style["paper"], style["ink"], style["accent"]
            if name == "front":
                paper, ink, accent = ink, paper, paper
            left = start-bleed if i == 0 else start
            right = start+span+(bleed if i+1 == len(layout["panels"]) else 0)
            source.append(f"    rect stock_{name} {{ at:{left:.6f}mm {-bleed}mm; "
                          f"size:{right-left:.6f}mm {spec.height+2*bleed:.6f}mm; fill:{paper}; }}")
            copy = panels[name]
            picture, heading, th, body, bh, gap, ph, free = fits[name]
            y = m+(free*.48 if name == "front" else aligned)
            if picture:
                ref, alt = images[name]
            source.append(f"    rect rule_{name} {{ at:{x:.6f}mm {y:.6f}mm; size:{w*.25:.6f}mm 1mm; fill:{accent}; }}")
            y += 4
            for role, content, pt, h, family, weight in (
                    ("title", copy[0], heading, th, style["display"], 700),
                    ("body", copy[1], body, bh, style["body"], 400)):
                key = f"{role}_{name}"
                if role == "body" and picture:
                    pw = picture[0]*ph/picture[1]
                    source.append(f'    image art_{name} {{ at:{x+(w-pw)/2:.6f}mm {y:.6f}mm; '
                                  f'size:{pw:.6f}mm {ph:.6f}mm; fit:contain; src:asset({quote("media/"+ref)}); '
                                  f'alt:{quote(alt)}; }}')
                    y += ph+gap
                source.append(f'    text {key} {{ at:{x:.6f}mm {y:.6f}mm; size:{w:.6f}mm {h:.6f}mm; '
                              f'content:{quote(content)}; font-family:{quote(family)}; font-size:{pt}pt; '
                              f'font-weight:{weight}; line-height:1.25; overflow:error; fill:{ink}; }}')
                rules.append(f"preserve-text: {key} {quote(content)};")
                y += h+gap
            for role in ("title", "body", "rule") + (("art",) if picture else ()):
                rules.append(f"panel-bounds: {number} {side} {role}_{name} {x:.6f}mm {x+w:.6f}mm;")
        source.append("  }")
    return "\n".join(source+["}", ""]), "@brief "+quote(spec.intent)+" {\n  "+"\n  ".join(rules)+"\n}\n"


def _fold_guide(root, report, sides, spec):
    """Overlay finishing information on trim proofs, never on the press file."""
    width = 1000
    height = width*spec.height/spec.width
    scale = width/spec.width
    pitch = height+116
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="{2*pitch+60:.2f}" '
             f'viewBox="0 0 1080 {2*pitch+60:.2f}" font-family="sans-serif" fill="#172737">',
             '<title>Fold guide for review only</title>',
             '<rect width="100%" height="100%" fill="#edf1f3"/>',
             '<text x="40" y="35" font-size="17" font-weight="bold">FOLD GUIDE  /  REVIEW ONLY</text>',
             '<text x="1040" y="35" text-anchor="end" font-size="16">Distances from left trim in mm</text>']
    for index, page in enumerate(report["pages"]):
        side = page["id"]
        png = b64encode((root/page["preview"]).read_bytes()).decode("ascii")
        lines.append(f'<g transform="translate(40 {140+index*pitch:.2f})">')
        lines.append(f'<text x="0" y="-46" font-size="20" font-weight="bold">{index+1}   {side.upper()}</text>')
        lines.append(f'<image width="{width}" height="{height:.3f}" preserveAspectRatio="none" '
                     f'href="data:image/png;base64,{png}"/>')
        for panel in sides[side]["panels"]:
            x = (panel["x_mm"]+panel["width_mm"]/2)*scale
            label = f'{panel["panel"].upper()}  /  {panel["width_mm"]:.2f} mm'
            lines.append(f'<text x="{x:.3f}" y="-16" text-anchor="middle" font-size="16">{label}</text>')
        for position in sides[side]["folds_mm"]:
            x = position*scale
            for color, stroke in (("white", 4), ("#b01458", 2)):
                lines.append(f'<path d="M{x:.3f} -7 V{height+8:.3f}" stroke="{color}" '
                             f'stroke-width="{stroke}" stroke-dasharray="7 5"/>')
            lines.append(f'<text x="{x:.3f}" y="{height+26:.3f}" text-anchor="middle" '
                         f'font-size="16" fill="#991549">{position:.2f}</text>')
        lines.append('</g>')
    (root/"fold-map.svg").write_text("\n".join(lines+["</svg>"]), encoding="utf-8")


def brochure(module, path, out, profile, critic):
    fold, tuck, panels, images, spec, theme = _parse(module)
    sides = fold_plan(fold, tuck, spec)
    brand = read_profile(profile) if profile else {}
    summary = {"passed": False, "intent": spec.intent, "fold": fold, "tuck_mm": tuck,
               "trim_mm": [spec.width, spec.height], "safe_inset_mm": spec.inset, "sides": sides}
    with TemporaryDirectory(dir=out.parent) as temp:
        root = Path(temp)/"package"
        root.mkdir()
        assets = stage_assets(path, root/"media", [ref for ref, _ in images.values()])
        style = direction(THEMES[theme], brand, spec.contrast_all, assets)
        checks = root/"checks.gslbrief"
        try:
            source, rules = _compose(sides, panels, images, assets, spec, style,
                                     brand.get("minimum_effective_ppi", DEFAULT_PRESS_PPI))
            checks.write_text(rules, encoding="utf-8")
            project = GSLProject(source, root)
            report = project.review(brief=checks, profile=profile, auto_layout=True, previews=root/("proof-0" if critic is not None else "proof"))
        except GSLError as exc:
            summary["diagnostics"] = [d.to_dict() for d in exc.diagnostics]
            return summary
        summary["diagnostics"] = report["diagnostics"]
        if not report["passed"]:
            return summary
        selected = refine_pages(project, report, summary, critic, spec, checks, profile)
        if selected is None:
            return summary
        project, report = selected
        for page in project.gir.pages:
            sizes = {n.id: n.font_size_pt for layer in page.layers for n in layer.nodes if n.kind == "text"}
            for panel in sides[page.id]["panels"]:
                for role in ("title", "body"):
                    panel[role+"_pt"] = sizes[role+"_"+panel["panel"]]
        _fold_guide(root, report, sides, spec)
        summary["fold_guide"] = "fold-map.svg"
        project.export_pdf(root/"design.pdf", brief=checks, profile=profile, title=spec.intent, crop_marks=False)
        (root/"design.gsl").write_text(project.source, encoding="utf-8")
        summary["passed"] = True
        (root/"report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        root.rename(out)
        return summary
