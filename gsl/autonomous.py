"""GSL 0.9 semantic design frontend. Lower to portable, editable 0.8 artwork."""
from dataclasses import dataclass
from json import dumps
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import re
import shutil

import regex

from .ast_nodes import Declaration, Directive, IdentValue, NumberValue, StringValue
from .brief import parse_brief
from .content_checks import approved_field
from .design_formats import PHYSICAL, constraints, defaults, design_policy, format_field
from .units import Length
from .art_direction import RASTER, direction, inspect_assets
from .brand import read_profile
from .image_resolution import DEFAULT_PRESS_PPI, effective_ppi
from .diagnostics import Diagnostic, GSLError
from .parser import parse_source
from . import design_style, display_type, motifs
from .design_type import locale_field, plan_type, report_type
from .photo_layout import plan_photo, valid_photo
from .sdk import GSLProject
from .gir import GIRNode
from .text_layout import layout_text
from .design_critic import proof_id, refine

# Relative type size and share of the available main axis.
TEXT = {"headline": (2.8, 2.2), "subheadline": (1.5, 1.3), "body": (1, 1.8),
        "caption": (.85, .8), "price": (2, 1.5), "offer": (2, 1.6),
        "action": (1.2, 1), "contact": (.95, .9), "legal": (.75, .7),
        "navigation": (.9, .8), "editorial": (1, 2.5)}
IMAGES = {"hero": 5, "product": 4, "logo": 1.2, "supporting": 2}
THEMES = {"paper": ("#faf7ef", "#192e3a", "#983a22"),
          "midnight": ("#112339", "#ffffff", "#ffcc77"),
          "forest": ("#eff5ea", "#123c33", "#774207")}


@dataclass(frozen=True)
class Element:
    role: str
    name: str
    value: str

    @property
    def weight(self):
        if self.role in IMAGES:
            return IMAGES[self.role]
        return TEXT[self.role][1] * min(3, max(1, math.sqrt(len(self.value)/45)))


def quote(value):
    return dumps(value, ensure_ascii=False)


def fail(message, item=None):
    raise GSLError([Diagnostic("GSL-DESIGN-001", "error", message, getattr(item, "span", None))])


def parse_design(source, filename="<design>", *, multipage=False):
    items = parse_source(source, filename).items
    if items and isinstance(items[0], Directive) and items[0].name == "version":
        version = items.pop(0)
        if (len(version.args) != 1 or not isinstance(version.args[0], NumberValue)
                or version.args[0].raw != "0.9" or version.args[0].unit or version.body is not None):
            fail("Expected @version 0.9 for a semantic design", version)
    settings = None
    if items and isinstance(items[0], Directive) and items[0].name == "style":
        settings = design_style.read_style(items.pop(0))
    if len(items) != 1 or not isinstance(items[0], Directive) or items[0].name != "design":
        fail('Expected @design "intent" { ... }')
    block = items[0]
    if len(block.args) != 1 or not isinstance(block.args[0], StringValue):
        fail("Expected a quoted design intent", block)
    elements, names, rules, options = [], {"paper", "front", "art", "accent"}, [], {}
    for field in block.body or []:
        if not isinstance(field, Declaration):
            fail("Expected a semantic role or design constraint", field)
        key, values = field.name, field.values
        if format_field(field, options, fail):
            continue
        if key in ("approved-price", "approved-contact"):
            name, kind, value = approved_field(field, fail)
            if name in names:
                fail(f"Duplicate or reserved ID {name}", field)
            names.add(name)
            elements.append(Element("price" if kind == "price" else "contact", name, value))
            marker = "" if kind == "price" else kind+" "
            rules.append(f"{key}: {name} {marker}{quote(value)};")
        elif key in TEXT or key in IMAGES:
            if (len(values) != 2 or not isinstance(values[0], IdentValue)
                    or not isinstance(values[1], StringValue) or not values[1].value.strip()):
                fail('Expected role: unique-id "copy or asset path"', field)
            name = values[0].name
            if name in names:
                fail(f"Duplicate or reserved ID {name}", field)
            names.add(name)
            elements.append(Element(key, name, values[1].value))
        elif key in ("language", "direction"):
            locale_field(field, options, fail)
        elif key == "image-prompt" and not multipage:
            prompts = options.setdefault(key, {})
            if (len(values) != 2 or not isinstance(values[0], IdentValue) or values[0].name in prompts
                    or not isinstance(values[1], StringValue) or not 1 <= len(values[1].value.strip()) <= 4000):
                fail('Expected one image-prompt: image-id "description" per generated image', field)
            prompts[values[0].name] = values[1].value.strip()
        elif key == "motif":
            motifs.read_motif(field, options, fail)
        elif key == "palette-from":
            if key in options or len(values) != 1 or not isinstance(values[0], IdentValue):
                fail("Expected one image ID for palette-from", field)
            options[key] = values[0].name
        elif key in ("theme", "prefer", "density"):
            allowed = {"theme": THEMES, "density": display_type.DENSITIES,
                       "prefer": design_style.LAYOUTS}[key]
            if (key in options or len(values) != 1 or not isinstance(values[0], IdentValue)
                    or values[0].name not in allowed):
                fail(f"Expected one {key} from {', '.join(allowed)}", field)
            options[key] = values[0].name
        elif key in ("size", "bleed", "safe-inset", "min-font-size", "contrast-all", "protect-subject", "protect-region",
                      "proofread", "verify-discount"):
            if any(not isinstance(v, (StringValue, IdentValue, NumberValue)) for v in values):
                fail("Expected simple constraint values", field)
            if key == "size" and len(values) == 2 and all(isinstance(v, NumberValue) and v.unit == "px" for v in values):
                w, h = values
                if (not all(v.value.is_integer() and 1 <= v.value <= 8192 for v in values)
                        or w.value*h.value > 24_000_000):
                    fail("Use positive integer screen dimensions up to 8192px per side and 24 MP", field)
                options["pixels"] = (int(w.value), int(h.value))
                rules.append(f"size: {w.value*25.4/96:.9f}mm {h.value*25.4/96:.9f}mm;")
                continue
            if key == "size" and len(values) == 2 and all(isinstance(v, NumberValue) and v.unit in PHYSICAL
                                                         and math.isfinite(v.value) for v in values):
                lengths = [Length.from_value(v.raw, v.unit).mm for v in values]
                rules.append(f"size: {lengths[0]:.9f}mm {lengths[1]:.9f}mm;")
                continue
            tokens = [quote(v.value) if isinstance(v, StringValue) else
                      v.name if isinstance(v, IdentValue) else v.raw + (v.unit or "") for v in values]
            rules.append(f"{key}: {' '.join(tokens)};")
        else:
            fail(f"Unknown design property {key}", field)
    for key in ("language", "direction"):
        if set(options.get(key, {})) - {None} - {e.name for e in elements if e.role in TEXT}:
            fail(f"Expected a text ID for {key}", block)
    for name in options.get("image-prompt", {}):
        image = next((e for e in elements if e.name == name and e.role in ("hero", "supporting")), None)
        if (not image or Path(image.value).suffix.lower() != ".png"
                or sum(Path(e.value) == Path(image.value) for e in elements if e.role in IMAGES) != 1):
            fail("image-prompt requires a hero or supporting image with its own PNG path", block)
    if "palette-from" in options and options["palette-from"] not in {e.name for e in elements if e.role in IMAGES}:
        fail("palette-from requires an image role in the design", block)
    if not 1 <= len(elements) <= 32:
        fail("Supply between one and 32 design elements", block)
    if options.get("type") in ("invitation", "certificate") and names.intersection({"frame_0", "frame_1"}):
        fail("Formal artwork reserves frame_0 and frame_1", block)
    if options.get("prefer") == "overlay" and not overlay_eligible(elements, options):
        fail("Overlay needs one hero and text only, outside formal designs", block)
    if ("density" in options or options.get("prefer") == "display") and not display_type.eligible(elements, options):
        fail("Display type and density require one leading headline and one to nine supporting text roles without a motif", block)
    if settings and not multipage:
        # Resolve orientation after format defaults but before adding a
        # preferred illustration or falling back to the format's layout.
        sizing = list(rules)
        defaults(dict(options), sizing, fail)
        dims = parse_brief('@brief "Size" { ' + ' '.join(sizing) + ' }')
        design_style.apply_layout(settings, elements, options, dims)
    motifs.prepare(options, names, rules, any(e.role in IMAGES for e in elements), fail)
    if "illustration" in options and not any(e.role in TEXT for e in elements):
        fail("Include at least one text role with the motif", block)
    defaults(options, rules, fail)
    if not any(rule.startswith("proofread:") for rule in rules):
        rules.append("proofread: warn;")
    rules.extend(f"preserve-text: {e.name} {quote(e.value)};" for e in elements if e.role in TEXT)
    copy = [quote(e.value) for e in elements if e.role in TEXT]
    if copy:
        rules.append("copy: " + " ".join(copy) + ";")
    brief = '@brief ' + quote(block.args[0].value) + ' {\n  ' + '\n  '.join(rules) + '\n}\n'
    spec = parse_brief(brief)
    if "viewing-distance" in options or "finishing-inset" in options:
        constraints(options, spec, rules)
        brief = '@brief ' + quote(block.args[0].value) + ' {\n  ' + '\n  '.join(rules) + '\n}\n'
        spec = parse_brief(brief)
    if "pixels" in options and spec.bleed:
        fail("Screen artwork cannot specify bleed", block)
    if settings:
        options["preferences"] = settings
        if multipage:
            skipped = {key: "multi-page" for key in ("prefer", "density") if key in settings}
            options["style_choices"] = dict(orientation=design_style.shape(spec.width, spec.height),
                                            applied={}, skipped=skipped)
    return elements, options, brief, spec


def appearance(options, spec, brand, assets, *, reference=None, book=False):
    style = direction(THEMES[options.get("theme", "paper")], brand, spec.contrast_all, assets, reference)
    if not brand.get("allowed_fonts"):
        if options.get("type") in ("invitation", "certificate"):
            style["display"] = "DejaVu Serif"
        if book:
            style["body"] = "DejaVu Serif"
    if "preferences" in options:
        design_style.apply_appearance(options["preferences"], options, spec, style, brand)
    return style


def overlay_eligible(items, options):
    return (options.get("type") not in ("invitation", "certificate") and len(items) > 1
            and [e.role for e in items if e.role in IMAGES] == ["hero"])


def frames(items, layout, spec, photo=None):
    """Solve weighted tracks jointly, preserving role order within each track."""
    inset = spec.inset
    width, height = spec.width - 2*inset, spec.height - 2*inset
    gap = min(width, height) * .028
    feature = max(items, key=lambda e: e.weight)
    boxes = {}
    if photo:
        hero, *copy = items
        b = spec.bleed
        boxes[hero.name] = (-b, -b, spec.width+2*b, spec.height+2*b)
        if "frames_mm" in photo:
            return {**boxes, **photo["frames_mm"]}
        tracks = [(copy, *photo["region_mm"])]
    elif len(items) == 1 or layout == "stack":
        tracks = [(items, inset, inset, width, height)]
    else:
        rest = [e for e in items if e != feature]
        if layout == "split":
            w = (width-gap) * .49
            tracks = [([feature], inset, inset, w, height),
                      (rest, inset+w+gap, inset, width-w-gap, height)]
        else:
            h = (height-gap) * .42
            tracks = [([feature], inset, inset, width, h),
                      (rest, inset, inset+h+gap, width, height-h-gap)]
    for group, x, y, w, h in tracks:
        space = min(gap, h/(4*len(group)))
        unit = (h - space*(len(group)-1)) / sum(e.weight for e in group)
        for e in group:
            boxes[e.name] = (x, y, w, unit * e.weight)
            y += unit * e.weight + space
    return boxes


def compose(items, spec, style, layout, sizes=None, scales=None, offsets=None):
    approved = {name: kind for name, kind, _ in spec.approved}
    bg, ink, accent = style["paper"], style["ink"], style["accent"]
    photo = style.get("photo")
    art = style.get("illustration")
    boxes = art["boxes"] if art else frames(items, layout, spec, photo)
    if layout == "split" and not art and style.get("reading_direction") == "rtl":
        boxes = {key: (spec.width-x-w, y, w, h) for key, (x, y, w, h) in boxes.items()}
    bleed = spec.bleed
    size = f"{spec.width:.9f}mm {spec.height:.9f}mm"
    # Keep page and full-bleed geometry at the same precision for pixel sizes
    # whose millimetre equivalent is a recurring decimal.
    ground = f"at:{-bleed:.9f}mm {-bleed:.9f}mm; size:{spec.width+2*bleed:.9f}mm {spec.height+2*bleed:.9f}mm;"
    lines = ["@version 0.8;", f"document art {{ size:{size}; bleed:{bleed:.9f}mm;", " page front {",
             f"  rect paper {{ {ground} fill:{bg}; }}"]
    formal = style.get("type") in ("invitation", "certificate")
    if formal and spec.inset >= 4:
        for i, distance in enumerate((spec.inset*.42, spec.inset*.62)):
            lines.append(f"  rect frame_{i} {{ at:{distance:.6f}mm {distance:.6f}mm; "
                         f"size:{spec.width-2*distance:.6f}mm {spec.height-2*distance:.6f}mm; "
                         f"fill:none; stroke:{accent}; stroke-width:{.45 if i == 0 else .15}mm; }}")
    if art and not photo:
        lines.extend(art["lines"])
    for e in items:
        x, y, w, h = boxes[e.name]
        if offsets and e.name in offsets:
            y += offsets[e.name]
            h -= offsets[e.name]
        if scales and e.name in scales:
            factor = scales[e.name]
            x, y = x + w*(1-factor)/2, y + h*(1-factor)/2
            w, h = w*factor, h*factor
        box = f"at:{x:.6f}mm {y:.6f}mm; size:{w:.6f}mm {h:.6f}mm;"
        lines.append(f"  // {e.role}")
        if e.role in IMAGES:
            fit = "cover" if e.role in ("hero", "supporting") else "contain"
            if art and not photo:
                fit = "contain"
            if photo:
                box += f' crop-anchor:{photo["anchor"]};'
            lines.append(f"  image {e.name} {{ {box} src:asset({quote(e.value)}); fit:{fit}; }}")
            if photo and "panel_mm" in photo:
                x, y, w, h = photo["panel_mm"]
                panel = "photo_panel"
                while any(i.name == panel for i in items):
                    panel += "_"
                lines.append(f"  rect {panel} {{ at:{x:.6f}mm {y:.6f}mm; size:{w:.6f}mm {h:.6f}mm; "
                             f"fill:{bg}; opacity:{1 if art else 0.9}; }}")
                if art:
                    lines.extend(art["lines"])
        else:
            ratio = TEXT[e.role][0]
            pt = max(spec.minimum, min(spec.width, spec.height) * .108 * ratio)
            if e.role == "headline":
                # Use the actual track width to avoid undersized display type in tall formats.
                pt = max(pt, min(w * .55, h * .94, min(spec.width, spec.height) * .62))
            if style.get("type") in ("flex-banner", "billboard"):
                pt = max(pt, min(w * .88, h * 1.5) if e.role == "headline" else min(w * .35, h * 1.1))
            pt = (sizes or {}).get(e.name, pt)
            weight = 700 if ratio > 1 else 400
            family = style["display" if weight == 700 else "body"]
            setting = style.get("typography", {}).get(e.name)
            if setting:
                family = ", ".join(setting["families"])
                if setting["language"]:
                    box += f' language:{quote(setting["language"])};'
                if setting["direction"] != "auto":
                    box += f' direction:{setting["direction"]};'
            if art:
                box += " line-height:1.12;" if layout == "display" and e.role == "headline" else " line-height:1.25;"
            if formal or style.get("type") in ("flex-banner", "billboard") or (art and art["centered"]):
                box += " text-align:center;"
            limit = " 1" if e.name in approved else ""
            if approved.get(e.name) == "web":
                box += f" href:{quote(e.value)};"
            color = accent if e.role in ("action", "offer", "price") else ink
            lines.append(f'  text {e.name} {{ {box} content:{quote(e.value)}; font-family:{quote(family)}; '
                         f'font-size:{pt:.4f}pt; fit-text:{spec.minimum:g}pt{limit}; font-weight:{weight}; '
                         f'fill:{color}; overflow:error; }}')
    return "\n".join(lines + [" }", "}", ""])


def measure_copy(copy, family, weight, pt, width, language=None, direction="auto", *, whole_words=False):
    """Height of a 1.25-spaced publishing frame, or None when too wide."""
    node = GIRNode("probe", "text", content=copy, font_family=family, font_weight=weight,
                   font_size_pt=pt, line_height=1.25, w_mm=round(width, 6), language=language, direction=direction)
    if whole_words:
        node.font_features = "kern=1"  # Match the generated fit-text frame.
    layout_text(node, lambda code, message, span: fail(message))
    if node.overflowed or (whole_words and broken_words(node)):
        return None
    step = max(pt*25.4/72, max(6, round(pt*96/72))*25.4/96)*node.line_height
    return len(node.wrapped_lines)*step+.6


# Unicode word boundaries allow breaks between Han characters while keeping
# combining marks and cursive letters with the surrounding word.
_INSIDE_WORD = regex.compile(r"(?<=\w)\B(?=\w)", regex.WORD)


def broken_words(node):
    """Count breaks inside space-delimited words in alphabetic scripts."""
    original = " ".join(node.content.split())
    offset, count = 0, 0
    for line in node.wrapped_lines[:-1]:
        part = " ".join(line.split())
        pos = original.find(part, offset)
        if pos < 0:
            continue
        offset = pos + len(part)
        if 0 < offset < len(original) and _INSIDE_WORD.match(original, offset):
            count += 1
    return count


def typeset(items, spec, style, layout, root, ppi):
    if "illustration" in style:
        art = style["illustration"]
        return GSLProject(compose(items, spec, style, layout, art["sizes"]), root), []
    sizes, scales, corrections = {}, {}, []
    for iteration in range(7):
        project = GSLProject(compose(items, spec, style, layout, sizes, scales), root)
        gir = project._compile(True, review_overflow=True)
        if iteration == 6:
            break
        changes, resized = {}, {}
        for node in gir.pages[0].layers[0].nodes:
            if layout != "overlay" and node.kind == "image" and node.source_px_size and node.id not in scales:
                density = effective_ppi(node, node.source_px_size)
                if density and .75 * ppi <= density < ppi:
                    resized[node.id] = density / (ppi + .01)
            if node.kind == "text" and node.font_size_pt > spec.minimum and broken_words(node):
                changes[node.id] = max(spec.minimum, round(node.font_size_pt * .92, 4))
        if not changes and not resized:
            break
        if resized:
            corrections.append({"reason": "press-resolution", "scale": resized})
            scales.update(resized)
        if changes:
            corrections.append({"reason": "avoid-word-break", "sizes_pt": changes})
            sizes.update(changes)
    if layout == "overlay":
        # Pack the measured lines together so sparse copy stays grouped even
        # when the available quiet area spans most of the photograph.
        plan = style["photo"]
        x, y, w, h = plan["region_mm"]
        text = [n for n in gir.pages[0].layers[0].nodes if n.kind == "text"]
        heights = [len(n.wrapped_lines)*n.font_size_pt*n.line_height*25.4/72+.01 for n in text]
        gap = min(spec.width, spec.height)*.022
        slack = h - sum(heights) - gap*(len(text)-1)
        if slack > 0:
            y += slack/2
            plan["frames_mm"] = {}
            for node, height in zip(text, heights):
                plan["frames_mm"][node.id] = [x, y, w, height]
                sizes[node.id] = max(spec.minimum, math.floor(node.font_size_pt*10000)/10000)
                y += height+gap
            if "panel_mm" in plan:
                panel = plan["panel_mm"]
                panel[1] += slack/2
                panel[3] -= slack
            project = GSLProject(compose(items, spec, style, layout, sizes), root)
            corrections.append({"reason": "group-photo-copy", "gap_mm": gap})
    elif style.get("type") in ("flex-banner", "billboard", "invitation", "certificate", "business-card"):
        offsets = {}
        for node in gir.pages[0].layers[0].nodes:
            if node.kind == "text":
                height = len(node.wrapped_lines) * node.font_size_pt * node.line_height * 25.4/72
                if node.h_mm - height > .01:
                    offsets[node.id] = round((node.h_mm - height)/2, 6)
                    # Preserve the fitted size when reducing the remaining height.
                    sizes[node.id] = max(spec.minimum, math.floor(node.font_size_pt*10000)/10000)
        if offsets:
            project = GSLProject(compose(items, spec, style, layout, sizes, scales, offsets), root)
            corrections.append({"reason": "center-lines", "offsets_mm": offsets})
    return project, corrections


def design_image(path, source, image_id):
    """Resolve an image role from the configured semantic input, never a caller path."""
    module = parse_source(source, str(path))
    if any(isinstance(d, Directive) and d.name == "campaign" for d in module.items):
        from .campaign import _outputs
        _, source, _ = next(_outputs(module))
    items, _, _, _ = parse_design(source, str(path))
    for item in items:
        if item.name == image_id and item.role in IMAGES:
            return local_raster(path, item.value)
    fail("Unknown image ID")


def _annotate(brief, regions, items, assets):
    if not isinstance(regions, list) or len(regions) > 32:
        fail("Supply a list of up to 32 image regions")
    images = {item.name: assets[item.value]["sha256"] for item in items if item.role in IMAGES}
    lines = []
    for region in regions:
        if not isinstance(region, dict) or set(region) != {"image_id", "sha256", "label", "points"}:
            fail("Expected image_id, sha256, label and points for each region")
        target, label, points = region["image_id"], region["label"], region["points"]
        if not isinstance(target, str) or target not in images or images[target] != region["sha256"]:
            fail("Unknown or stale region image. Inspect the source asset again")
        if not isinstance(label, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", label):
            fail("Expected a simple region ID starting with a letter")
        if (not isinstance(points, list) or not 2 <= len(points) <= 32
                or not all(isinstance(p, list) and len(p) == 2 and
                           all(type(n) in (int, float) and 0 <= n <= 100 for n in p) for p in points)):
            fail("Expected 2 to 32 [x, y] pairs in percent")
        coords = " ".join(f"{n:.6f}".rstrip("0").rstrip(".")+"%" for p in points for n in p)
        lines.append(f"  protect-region: front {target} {label} {coords};")
    return brief.rstrip()[:-1] + "\n".join(lines) + "\n}\n"


def create(path, out, profile=None, *, critic=None, regions=None, style=None, image_provider=None):
    """Stage candidates privately and publish only a verified package."""
    path, out = Path(path).resolve(), Path(out).absolute()
    try:
        if out.exists() or out.is_symlink():
            fail("Choose a new output directory")
        source = path.read_text(encoding="utf-8")
        module = parse_source(source, str(path))
        if style is not None:
            from .formatter import format_module
            module = design_style.attach(module, style)
            source = format_module(module)
        generated = None
        if image_provider is not None:
            from .image_plan import generate
            generated = generate(path, profile, source, image_provider)
        if regions and any(isinstance(d, Directive) and d.name in ("brochure", "publication", "catalogue")
                           for d in module.items):
            fail("Asset regions require a design or campaign")
        if any(isinstance(d, Directive) and d.name == "catalogue" for d in module.items):
            from .catalogue import catalogue
            return catalogue(module, path, out, profile, critic)
        if any(isinstance(d, Directive) and d.name == "brochure" for d in module.items):
            from .brochure import brochure
            return brochure(module, path, out, profile, critic)
        if any(isinstance(d, Directive) and d.name == "publication" for d in module.items):
            from .publication import publish
            return publish(module, path, out, profile, critic)
        if any(isinstance(d, Directive) and d.name == "campaign" for d in module.items):
            from .campaign import campaign
            return campaign(module, path, out, profile, critic, regions, generated)
        return _create(source, path, out, profile, critic, regions, generated)
    except (OSError, UnicodeError) as exc:
        fail(str(exc))


def local_raster(path, ref):
    asset = (path.parent / ref).resolve()
    if (Path(ref).is_absolute() or ".." in Path(ref).parts or not asset.is_relative_to(path.parent)
            or not asset.is_file() or asset.suffix.lower() not in RASTER):
        fail(f"Expected project-local raster asset {ref}")
    return asset


def stage_assets(path, root, refs, pixels=None, generated=None):
    for ref in refs:
        if pixels and Path(ref).as_posix().casefold() == "design.png":
            fail("Move design.png into an asset subdirectory to avoid replacing it")
        if generated and ref in generated:
            (root / ref).parent.mkdir(parents=True, exist_ok=True)
            (root / ref).write_bytes(generated[ref])
            continue
        asset = local_raster(path, ref)
        (root / ref).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(asset, root / ref)
    return inspect_assets(root, refs)


def _create(source, path, out, profile, critic, regions=None, generated=None):
    report = _compose_design(source, path, out, profile, critic, regions, generated)
    if report["passed"] or "style_choices" not in report:
        return report
    # Retry only technical failures. Never bypass or repeat a visual review.
    concepts = report["concepts"]
    if any("visual_reviews" in c for c in concepts):
        return report
    applied = report["style_choices"]["applied"]
    fonts = {k: applied[k] for k in ("display-font", "body-font") if k in applied}
    errors = {d["code"] for c in concepts for d in c.get("diagnostics", [])}
    if not fonts or not errors.intersection({"GSL-FIT-001", "GSL-PRE-020", "GSL-PRE-023"}):
        return report
    return _compose_design(source, path, out, profile, critic, regions, generated,
                           retry={"fonts": fonts, "diagnostics": sorted(errors)})


def _compose_design(source, path, out, profile, critic, regions, generated, retry=None):
    items, options, brief, spec = parse_design(source, str(path))
    if retry:
        options["style_choices"]["retry"] = retry
        for key in retry["fonts"]:
            del options["preferences"][key]
            options["style_choices"]["skipped"][key] = "font-fit"
    pixels = options.get("pixels")
    profile = Path(profile) if profile else None
    brand = read_profile(profile) if profile else {}
    ppi = brand.get("minimum_effective_ppi", DEFAULT_PRESS_PPI)
    with TemporaryDirectory(dir=out.parent) as temp:
        root = Path(temp) / "package"
        root.mkdir()
        if pixels and not profile:
            profile = root / "screen.json"
            profile.write_text(dumps({"name": "screen", "minimum_effective_ppi": 96}), encoding="utf-8")
            ppi = 96
        rules = root / "checks.gslbrief"
        refs = [e.value for e in items if e.role in IMAGES] + [s.reference for s in spec.subjects if s.reference]
        assets = stage_assets(path, root, refs, pixels, generated)
        for ref in generated or {}:
            assets[ref]["generated"] = True
        if regions is not None:
            brief = _annotate(brief, regions, items, assets)
            spec = parse_brief(brief)
            (root / "regions.json").write_text(dumps(regions, indent=2), encoding="utf-8")
        if "illustration" in options:
            bindings = [f'  preserve-image: {e.name} "{assets[e.value]["sha256"]}";'
                        for e in items if e.role in IMAGES]
            if bindings:
                brief = brief.rstrip()[:-1]+"\n".join(bindings)+"\n}\n"
                spec = parse_brief(brief)
        rules.write_text(brief, encoding="utf-8")
        reference = next((e.value for e in items if e.name == options.get("palette-from")), None)
        style = appearance(options, spec, brand, assets, reference=reference)
        style["type"] = options.get("type", "custom")
        style["typography"] = plan_type(items, options, style, brand, TEXT)
        lead = next((e.name for e in items if e.role == "headline"), next(iter(style["typography"]), None))
        style["reading_direction"] = ("rtl" if lead and style["typography"][lead]["direction"] == "rtl"
                                      else "ltr")
        roles = {e.name: e.role for e in items}
        reports, best = [], None
        layouts = ["stack", "split", "feature"]
        display = display_type.eligible(items, options) and (
            "density" in options or options.get("prefer") == "display" or style["type"] in ("poster", "leaflet")
            or (style["type"] == "custom" and len(items) >= 3))
        if display:
            style["density"] = options.get("density", "balanced")
            layouts.append("display")
        if overlay_eligible(items, options):
            layouts.append("overlay")
        if "illustration" in options and "motif" not in options:
            layouts.append("illustrated")
        for layout in layouts:
            entry = {"layout": layout, "passed": False}
            reports.append(entry)
            try:
                ordered, palette = items, style
                illustrated = "motif" in options or layout == "illustrated"
                if layout == "display":
                    palette = dict(style, illustration=display_type.plan(items, style, spec))
                if layout == "overlay":
                    ordered = sorted(items, key=lambda e: e.role != "hero")
                    photo = plan_photo(ordered[0], root, spec, style, brand, require_panel=illustrated)
                    if not photo:
                        fail("No clear photo region meets subject and contrast requirements")
                    entry["photo"] = photo
                    palette = dict(style, photo=photo)
                    if not illustrated:
                        palette.update(ink=photo["ink"], accent=photo["ink"])
                if illustrated:
                    plan, entry["motif"] = motifs.plan(ordered, spec, style, options, layout, assets, ppi,
                                                      entry.get("photo"))
                    palette = dict(palette, illustration=plan)
                project, changes = typeset(ordered, spec, palette, layout, root, ppi)
                fixed, result = project.repair(brief=rules, profile=profile, auto_layout=True)
                entry.update(diagnostics=result["diagnostics"], history=result["history"],
                             changes=changes + result["attempted_changes"])
                if not fixed:
                    continue
                report = fixed.review(brief=rules, profile=profile, auto_layout=True, previews=root / layout)
                if not report["passed"]:
                    entry.update(diagnostics=report["diagnostics"])
                    continue
                if layout == "overlay" and not valid_photo(fixed, report, spec):
                    fail("Overlay must retain full bleed and visible subjects")
                review_roles = dict(roles)
                if layout == "display":
                    problem = display_type.check_display(fixed, roles)
                    if problem:
                        fail(problem)
                if "motif" in entry:
                    problem = motifs.check_composition(fixed, entry["motif"], roles)
                    if problem:
                        fail(problem)
                    if not motifs.coverage(fixed, entry["motif"]):
                        fail("Motif disappears against the selected paper")
                    review_roles.update(dict.fromkeys(entry["motif"]["layers"], "motif"))
                if critic is not None:
                    fixed, report = refine(fixed, report, entry, critic, review_roles, rules, profile, spec)
                nodes = {n.id: n for n in fixed.gir.pages[0].layers[0].nodes}
                fonts = {e.name: nodes[e.name].font_size_pt for e in items if e.role in TEXT}
                ratios = [min(1., fonts[e.name]/max(spec.minimum, min(spec.width, spec.height)*.108*TEXT[e.role][0]))
                          for e in items if e.role in TEXT]
                fidelity = sum(ratios)/len(ratios) if ratios else 1.
                visibility = min((s["visible"] for s in report["subjects"]), default=1.)
                breaks = sum(broken_words(nodes[name]) for name in fonts)
                proof = Path(report["pages"][0]["preview"])
                sparse = 0.
                if display and "motif" not in entry:
                    entry["spacing"] = display_type.proof_spacing(proof, spec, [nodes[k] for k in fonts],
                                                                  style["density"])
                    sparse = entry["spacing"]["penalty"]
                if "motif" in entry:
                    if "image_frames_mm" in entry["motif"]:
                        entry["motif"]["image_frames_mm"] = {
                            n.id: [n.x_mm, n.y_mm, n.w_mm, n.h_mm] for n in nodes.values() if n.kind == "image"}
                    entry["motif"]["visible_fraction"] = round(motifs.coverage(fixed, entry["motif"]), 6)
                    span = motifs.occupancy(fixed, entry["motif"], spec)
                    entry["motif"]["occupied_fraction"] = round(span, 4)
                    sparse = 20*max(0., .62-span) + 20*(1-entry["motif"].get("image_prominence", 1.))
                score = round(max(0, 70*fidelity + 25*visibility + 5*(layout == options.get("prefer"))
                                  - 10*breaks - sparse), 3)
                entry["typography"] = report_type(nodes, style["typography"])
                entry.update(contrast=report["contrast"], word_breaks=breaks, type_fidelity=round(fidelity, 4),
                             minimum_subject_visibility=visibility)
                entry["technical_score"] = score
                if critic is not None:
                    score = round((score + entry["visual_score"])/2, 3)
                entry.update(passed=True, score=score, fonts_pt=fonts, subjects=report["subjects"],
                             revision=report["revision"], preview=str(proof.relative_to(root)),
                             proof_id=proof_id(fixed, proof.read_bytes()))
                (root / f"{layout}.gsl").write_text(fixed.source, encoding="utf-8")
                if best is None or score > best[0]:
                    best = (score, layout, fixed)
            except GSLError as exc:
                entry.update(diagnostics=[d.to_dict() for d in exc.diagnostics])
        summary = {"passed": bool(best), "intent": spec.intent, "concepts": reports,
                   "roles": roles, "style": style, "assets": assets, "policy": design_policy(options, spec)}
        if "style_choices" in options:
            summary["style_choices"] = options["style_choices"]
        if best:
            _, layout, winner = best
            summary["selected"] = layout
            if pixels:
                from .exporters.raster_exporter import render_raster
                _, actual = render_raster(winner.gir, root / "design.png", ppi=96)
                if tuple(actual) != pixels:
                    fail("Rendered dimensions do not match requested pixel output")
                summary["pixels"] = list(pixels)
            else:
                winner.export_pdf(root / "design.pdf", brief=rules, profile=profile)
                if any(kind == "web" for _, kind, _ in spec.approved):
                    winner.export_pdf(root / "interactive.pdf", brief=rules, profile=profile,
                                      include_bleed=False, crop_marks=False, interactive=True)
                    summary["interactive"] = "interactive.pdf"
            (root / "design.gsl").write_text(winner.source, encoding="utf-8")
            (root / "report.json").write_text(dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            root.rename(out)
        return summary
