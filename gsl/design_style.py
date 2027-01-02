"""Explicit, portable preferences for semantic designs and campaigns."""
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import re

from .ast_nodes import ColorHexValue, Declaration, Directive, IdentValue, Node, StringValue
from .color import contrast_ratio
from .design_critic import proof_id
from .diagnostics import Diagnostic, GSLError
from .display_type import DENSITIES, eligible
from .fonts import resolve_font
from .parser import parse_source
from .sdk import GSLProject

LAYOUTS = ("stack", "split", "feature", "overlay", "illustrated", "display")
SHAPES = ("portrait", "square", "landscape")


def reject(message, field=None):
    raise GSLError([Diagnostic("GSL-STYLE-001", "error", message, getattr(field, "span", None))])


def shape(width, height):
    return "landscape" if width > height*1.2 else "portrait" if height > width*1.2 else "square"


def read_style(block):
    if not isinstance(block, Directive) or block.name != "style" or block.args or not block.body:
        reject("Expected one nonempty @style block", block)
    settings = {}
    for field in block.body:
        if not isinstance(field, Declaration):
            reject("Expected a style declaration", field)
        key, values = field.name, field.values
        if key == "prefer":
            if (len(values) not in (1, 2) or not all(isinstance(v, IdentValue) for v in values)
                    or values[-1].name not in LAYOUTS or (len(values) == 2 and values[0].name not in SHAPES)):
                reject("Expected an optional orientation and a layout", field)
            orientation = values[0].name if len(values) == 2 else "default"
            table = settings.setdefault(key, {})
            if orientation in table:
                reject(f"Duplicate {orientation} layout preference", field)
            table[orientation] = values[-1].name
            continue
        if key in settings:
            reject(f"Duplicate {key}", field)
        if key == "palette":
            if len(values) != 3 or not all(isinstance(v, ColorHexValue) and len(v.raw) == 7 for v in values):
                reject("Expected three #RRGGBB colors for paper, ink and accent", field)
            settings[key] = [v.raw.lower() for v in values]
        elif key in ("display-font", "body-font"):
            if (len(values) != 1 or not isinstance(values[0], StringValue)
                    or not values[0].value.strip() or not values[0].value.isprintable()
                    or "," in values[0].value or len(values[0].value) > 128):
                reject("Expected a single quoted font family", field)
            settings[key] = values[0].value.strip()
        elif key == "density" and len(values) == 1 and isinstance(values[0], IdentValue) and values[0].name in DENSITIES:
            settings[key] = values[0].name
        else:
            reject(f"Unsupported style setting {key}", field)
    return settings


def attach(module, path):
    """Insert only a validated style. No imports, content or file references."""
    if not module.items or not isinstance(module.items[-1], Directive) or module.items[-1].name not in (
            "design", "campaign", "publication", "brochure", "catalogue"):
        reject("Expected a semantic design or publication")
    if any(isinstance(d, Directive) and d.name == "style" for d in module.items):
        reject("Choose either an inline @style or an external style file")
    blocks = parse_source(Path(path).read_text(encoding="utf-8"), str(path)).items
    if len(blocks) != 1:
        reject("Expected a single @style block")
    read_style(blocks[0])
    return replace(module, items=[*module.items[:-1], blocks[0], module.items[-1]])


def apply_layout(settings, items, options, spec):
    from .autonomous import IMAGES, overlay_eligible
    orientation = shape(spec.width, spec.height)
    audit = options["style_choices"] = dict(orientation=orientation, applied={}, skipped={})
    applied, skipped = audit["applied"], audit["skipped"]
    if "density" in settings:
        if "density" in options:
            skipped["density"] = "brief"
        elif not eligible(items, options):
            skipped["density"] = "incompatible"
        else:
            applied["density"] = options["density"] = settings["density"]
    layouts = settings.get("prefer", {})
    layout = layouts.get(orientation, layouts.get("default"))
    if layout:
        if "prefer" in options:
            skipped["prefer"] = "brief"
        elif ((layout == "overlay" and not overlay_eligible(items, options))
              or (layout == "display" and not eligible(items, options))
              or (layout == "illustrated" and ("motif" in options or all(
                  e.role in IMAGES for e in items)))):
            skipped["prefer"] = "incompatible"
        else:
            applied["prefer"] = options["prefer"] = layout


def apply_appearance(settings, options, spec, style, brand):
    audit = options["style_choices"]
    applied, skipped = audit["applied"], audit["skipped"]
    if "palette" in settings:
        palette = settings["palette"]
        paper, ink, accent = [tuple(bytes.fromhex(c[1:])) for c in palette]
        if "theme" in options or "palette-from" in options:
            skipped["palette"] = "brief"
        elif brand.get("allowed_colors"):
            skipped["palette"] = "brand"
        elif min(contrast_ratio(paper, ink), contrast_ratio(paper, accent)) < spec.contrast_all:
            skipped["palette"] = "contrast"
        else:
            style.update(zip(("paper", "ink", "accent"), palette))
            applied["palette"] = palette
    for key, weight in (("display", 700), ("body", 400)):
        field = key+"-font"
        if field in settings:
            if brand.get("allowed_fonts"):
                skipped[field] = "brand"
            elif resolve_font(settings[field], weight).is_fallback:
                skipped[field] = "unavailable"
            else:
                applied[field] = style[key] = settings[field]


def _local(root, relative):
    path = (root/relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        reject("Missing or external proof package file")
    return path


def _palette(colors):
    values = [colors[k] for k in ("paper", "ink", "accent")]
    if not all(re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in values):
        reject("Invalid palette in saved artwork")
    return " ".join(values).lower()


def _publication(root, report):
    project = GSLProject.open(_local(root, "design.gsl"))
    pages = report["pages"]
    if (not report["passed"] or not pages or report["revision"] != project.revision
            or len(pages) != len(list((root/"proof").glob("page-*.png")))):
        reject("Missing pages or changed publication source")
    for index, page in enumerate(pages, 1):
        preview = f"proof/page-{index:04d}.png"
        png = _local(root, preview).read_bytes()
        if page["preview"] != preview or page["proof_id"] != proof_id(project, png, page_id=page["id"]):
            reject("Publication proof changed after review")
    style = report["style"]
    return {"palette": _palette(style), "display-font": style["display"], "body-font": style["body"]}


def _sample(root, concept):
    report = json.loads(_local(root, "report.json").read_text(encoding="utf-8"))
    if "pages" in report:
        if concept:
            reject("A publication has no alternate single-page concepts")
        return _publication(root, report)
    layout = concept or report["selected"]
    if not report["passed"] or layout not in LAYOUTS:
        reject("Select a passing graphic design concept")
    choice = next((c for c in report["concepts"] if c["layout"] == layout and c["passed"]), None)
    if not choice or not re.fullmatch(layout+r"(?:-v[12])?/page-0001\.png", choice["preview"]):
        reject("Missing or failed concept")
    project = GSLProject.open(_local(root, layout+".gsl"))
    if not concept and _local(root, "design.gsl").read_bytes() != project.source.encode():
        reject("Selected artwork changed after review")
    png = _local(root, choice["preview"]).read_bytes()
    if choice["revision"] != project.revision or choice["proof_id"] != proof_id(project, png):
        reject("Artwork or proof changed after review")
    # Read literal style values only. Never execute imports from a saved package.
    doc = parse_source(project.source).items[-1]
    size = next(d.values for d in doc.body if isinstance(d, Declaration) and d.name == "size")
    page = next(n for n in doc.body if isinstance(n, Node) and n.kind == "page")
    sample = {shape(*[v.value for v in size]): layout}
    colors = dict(report["style"])
    seen = set()
    for node in page.body:
        if not isinstance(node, Node):
            continue
        fields = {d.name: d.values[0] for d in node.body if isinstance(d, Declaration)}
        if node.kind == "text":
            family = fields["font-family"].value.split(",")[0].strip()
            sample.setdefault("display-font" if fields["font-weight"].value >= 600 else "body-font", family)
            role = report["roles"][node.name]
            key = "accent" if role in ("price", "action", "offer") else "ink"
        elif node.name in ("paper", "accent"):
            key = node.name
        else:
            continue
        if key not in seen and isinstance(fields.get("fill"), ColorHexValue):
            colors[key] = fields["fill"].raw
            seen.add(key)
    sample["palette"] = _palette(colors)
    if choice.get("spacing"):
        density = choice["spacing"]["density"]
        if density not in DENSITIES:
            reject("Invalid density in saved artwork")
        sample["density"] = density
    return sample


def _packages(root):
    if not (root/"campaign.json").exists():
        yield root
        return
    campaign = json.loads(_local(root, "campaign.json").read_text(encoding="utf-8"))
    if not campaign["passed"] or not isinstance(campaign["outputs"], dict) or not 1 <= len(campaign["outputs"]) <= 16:
        reject("Expected a successful campaign package")
    for name in campaign["outputs"]:
        if not name or name in (".", "..") or Path(name).name != name:
            reject("Invalid campaign output directory")
        folder = root/name
        if folder.is_symlink() or not folder.is_dir():
            reject("Expected a local campaign output directory")
        yield folder


def style_source(packages, *, concept=None):
    """Count one vote per explicitly selected proof, breaking ties in input order."""
    votes = {}
    try:
        for path in packages:
            for folder in _packages(Path(path).resolve()):
                for key, value in _sample(folder, concept).items():
                    votes.setdefault(key, Counter())[value] += 1
        if not votes:
            reject("Provide a reviewed design directory")
        lines = ["@style {"]
        for key in ("palette", "display-font", "body-font", "density", *SHAPES):
            if key not in votes:
                continue
            value = votes[key].most_common(1)[0][0]
            if key in SHAPES:
                key, value = "prefer", f"{key} {value}"
            elif key.endswith("-font"):
                value = json.dumps(value, ensure_ascii=False)
            lines.append(f"  {key}: {value};")
        source = "\n".join([*lines, "}", ""])
        read_style(parse_source(source).items[0])
        return source
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, StopIteration, RecursionError) as exc:
        reject(f"Cannot extract style from reviewed artwork: {exc}")


def save_style(packages, out, *, concept=None):
    source = style_source(packages, concept=concept)
    try:
        with Path(out).open("x", encoding="utf-8") as dest:
            dest.write(source)
    except OSError as exc:
        reject(f"Cannot write style: {exc}")
    return read_style(parse_source(source).items[0])
