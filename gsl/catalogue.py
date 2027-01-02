"""Compose a price catalogue from ordered, approved product records."""
import csv
from dataclasses import dataclass, replace
from functools import lru_cache
import json
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory

from .ast_nodes import Declaration, Directive, NumberValue, StringValue
from .autonomous import appearance, fail, measure_copy, parse_design, quote, stage_assets
from .brand import read_profile
from .content_checks import parse_price
from .formatter import format_module
from .exporters.pdf_tags import validate_language
from .image_resolution import DEFAULT_PRESS_PPI
from .page_review import refine_pages
from .sdk import GSLProject


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price: str
    description: str
    image: str = ""
    alt: str = ""


def _rows(path, ref):
    file = (path.parent/ref).resolve()
    if (Path(ref).is_absolute() or ".." in Path(ref).parts or not file.is_relative_to(path.parent)
            or file.suffix.lower() != ".csv" or not file.is_file()):
        fail("Expected a project-local product CSV")
    with file.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        try:
            if next(reader, None) != ["sku", "name", "price", "description", "image", "alt"]:
                fail("Expected CSV columns sku,name,price,description,image,alt in that order")
            for values in reader:
                if len(values) != 6:
                    fail(f"Expected six fields at CSV line {reader.line_num}")
                yield Product(*values)
        except csv.Error as exc:
            fail(f"Invalid CSV at line {reader.line_num}: {exc}")


def _parse(module, path):
    block = module.items[-1]
    if not isinstance(block, Directive) or block.name != "catalogue":
        fail("Expected a final catalogue block")
    fields, items, codes = [], [], set()
    columns = currency = language = None
    for field in block.body or []:
        if not isinstance(field, Declaration):
            fail("Expected catalogue declarations", field)
        key, v = field.name, field.values
        if key in ("size", "bleed", "safe-inset", "min-font-size", "contrast-all", "theme", "proofread"):
            fields.append(field)
            continue
        if key == "language":
            if language or len(v) != 1 or not isinstance(v[0], StringValue):
                fail("Use one quoted catalogue language", field)
            language = v[0].value
            validate_language(language)
            continue
        if key == "columns":
            if (columns or len(v) != 1 or not isinstance(v[0], NumberValue) or v[0].unit
                    or v[0].value not in (1, 2, 3, 4)):
                fail("Expected one column count from 1 to 4", field)
            columns = int(v[0].value)
            continue
        if key == "product" and len(v) in (4, 6) and all(isinstance(s, StringValue) for s in v):
            records = [Product(*(s.value for s in v))]
        elif key == "products" and len(v) == 1 and isinstance(v[0], StringValue):
            records = _rows(path, v[0].value)
        else:
            fail("Expected product strings for SKU, name, price, description and optional image and alt text", field)
        for item in records:
            if (not all(s.strip() for s in (item.sku, item.name, item.price, item.description))
                    or item.sku != item.sku.strip() or item.sku.casefold() in codes
                    or bool(item.image) != bool(item.alt.strip())):
                fail("Each product needs a unique SKU, name, price, description and alt text for any image", field)
            try:
                _, unit = parse_price(item.price)
            except ValueError as exc:
                fail(f"{item.sku}: {exc}", field)
            if currency is not None and currency != unit:
                fail("Use consistent currencies throughout the catalogue", field)
            currency = unit
            codes.add(item.sku.casefold())
            items.append(item)
            if len(items) > 256:
                fail("Use up to 256 products per catalogue", field)
    if not language:
        fail('Specify the catalogue language, for example language: "en";')
    if not items:
        fail("Provide at least one catalogue product")
    design = replace(block, name="design", body=fields)
    if (len(block.args) != 1 or not isinstance(block.args[0], StringValue)
            or any(ord(c) < 32 for c in block.args[0].value)):
        fail("Use a single line for the quoted catalogue title", block)
    source = format_module(replace(module, items=[*module.items[:-1], design]))
    defaults = {"size": "210mm 297mm", "safe-inset": "12mm", "min-font-size": "10pt"}
    extra = "".join(f"{k}:{v};" for k, v in defaults.items() if not any(d.name == k for d in fields))
    _, options, _, spec = parse_design(source.rstrip()[:-1]+extra+'headline: title "Catalogue";}', module.file, multipage=True)
    if options.get("pixels") or spec.inset <= 0:
        fail("Use a physical catalogue size and positive safe inset")
    return items, spec, options, columns, currency, language


def _plan(items, spec, style, columns, assets, ppi):
    measure = lru_cache(maxsize=4096)(measure_copy)
    width, height = spec.width-2*spec.inset, spec.height-2*spec.inset
    floor = spec.minimum
    heading = max(floor, min(32., width*.17))
    title_h = measure(spec.intent, style["display"], 700, heading, width)
    foot_h = measure("888 / 888", style["body"], 400, floor, width)
    if not title_h or not foot_h:
        fail("Catalogue title or folio cannot fit the page")
    gap = min(7., width*.04)
    room = height-title_h-foot_h-2*gap
    illustrated = any(p.image for p in items)
    candidates = []
    for cols in ([columns] if columns else range(1, min(4, len(items))+1)):
        w = (width-(cols-1)*gap)/cols
        if w < 28 or room < 24:
            continue
        for scale in (1., .88, .76, .64):
            sizes = [floor, max(floor, 16*scale), max(floor, 11*scale), max(floor, 15*scale)]
            heights = []
            for role, pt, font, weight in zip(("sku", "name", "description", "price"), sizes,
                                              ("body", "display", "body", "display"), (400, 700, 400, 700)):
                h = [measure(getattr(p, role), style[font], weight, pt, w) for p in items]
                if None in h or (role in ("price", "sku") and max(h) > measure("8", style[font], weight, pt, w)+.01):
                    break
                heights.append(max(h))
            if len(heights) != 4:
                continue
            used = sum(heights)+9
            for rows in range(1, min(5, ceil(len(items)/cols))+1):
                h = (room-(rows-1)*gap)/rows
                ph = h-used-3 if illustrated else 0.
                if h < used or (illustrated and ph < 20):
                    continue
                if any(min(a["pixels"])*min(w/a["pixels"][0], ph/a["pixels"][1], 25.4/(ppi+.01)) < 12
                       for a in assets.values()):
                    continue
                pages = ceil(len(items)/(cols*rows))
                # Prefer economical pagination with readable type and useful photo space.
                score = (pages + .65*(1-scale) + .3*(pages*cols*rows-len(items))/len(items)
                         + .2*abs(w-78)/78 + (.3*abs(ph-48)/48 if illustrated else .2*(h-used)/used))
                candidates.append((score, dict(columns=cols, rows=rows, count=pages, width=w, height=h,
                                  gap=gap, sizes=sizes, heights=heights, title_pt=heading,
                                  title_h=title_h, foot_h=foot_h, photo_h=ph)))
    if not candidates:
        fail("Cannot fit catalogue copy and images at the required size and resolution")
    return min(candidates, key=lambda p: p[0])[1]


def _compose(items, spec, style, grid, assets, ppi):
    m, b, width, height = spec.inset, spec.bleed, spec.width, spec.height
    pages, cols, gap = grid["count"], grid["columns"], grid["gap"]
    w, h = grid["width"], grid["height"]
    ink, accent, paper = style["ink"], style["accent"], style["paper"]
    source = ["@version 0.8;", f"document catalogue {{ size:{width}mm {height}mm; bleed:{b}mm;"]
    checks = [f"size:{width}mm {height}mm; bleed:{b}mm; pages:{pages}; safe-inset:{m}mm;",
              f"min-font-size:{spec.minimum}pt; contrast-all:{spec.contrast_all}; proofread:{spec.proofread};"]
    products = []

    def box(x, y, width, height):
        return f"at:{x:.6f}mm {y:.6f}mm; size:{width:.6f}mm {height:.6f}mm;"

    def text(key, copy, bounds, size, bold=False, color=ink, align="left"):
        family = style["display" if bold else "body"]
        source.append(f"  text {key} {{ {bounds} content:{quote(copy)}; font-family:{quote(family)}; "
                      f"font-size:{size}pt; font-weight:{700 if bold else 400}; text-align:{align}; "
                      f"line-height:1.25; overflow:error; fill:{color}; }}")
        checks.append(f"preserve-text: {key} {quote(copy)};")

    index = 0
    for number in range(1, pages+1):
        page = f"sheet_{number}"
        source.append(f" page {page} {{")
        source.append(f"  rect stock_{number} {{ {box(-b, -b, width+2*b, height+2*b)} fill:{paper}; }}")
        text(f"heading_{number}", spec.intent, box(m, m, width-2*m, grid["title_h"]), grid["title_pt"], True)
        count = ceil((len(items)-index)/(pages-number+1))
        for slot in range(count):
            item = items[index]
            index += 1
            row, column = divmod(slot, cols)
            x = m+column*(w+gap)
            y = m+grid["title_h"]+gap+row*(h+gap)
            source.append(f"  rect rule_{index} {{ {box(x, y, w, .5)} fill:{accent}; }}")
            ids = {}
            ph = grid["photo_h"]
            if item.image:
                sw, sh = assets[item.image]["pixels"]
                factor = min(w/sw, ph/sh, 25.4/(ppi+.01))
                pw, ih = sw*factor, sh*factor
                frame = box(x+(w-pw)/2, y+2+(ph-ih)/2, pw, ih)
                key = ids["image"] = f"image_{index}"
                source.append(f'  image {key} {{ {frame} fit:contain; src:asset({quote("media/"+item.image)}); '
                              f'alt:{quote(item.alt)}; }}')
                checks.append(f'preserve-image: {key} "{assets[item.image]["sha256"]}";')
            cursor = y+2+(ph+3 if ph else 0)
            for role, pt, th in zip(("sku", "name", "description", "price"), grid["sizes"], grid["heights"]):
                key = ids[role] = f"{role}_{index}"
                text(key, getattr(item, role), box(x, cursor, w, th), pt, role in ("name", "price"),
                     accent if role in ("price", "sku") else ink)
                cursor += th+2
            for key in ids.values():
                checks.append(f"panel-bounds: {number} {page} {key} {x:.6f}mm {x+w:.6f}mm {y:.6f}mm {y+h:.6f}mm;")
            products.append(dict(sku=item.sku, name=item.name, price=item.price, page=page,
                                 row=row+1, column=column+1, frames=ids))
        text(f"folio_{number}", f"{number} / {pages}", box(m, height-m-grid["foot_h"], width-2*m,
             grid["foot_h"]), spec.minimum, align="right")
        source.append(" }")
    brief = "@brief "+quote(spec.intent)+" {\n  "+"\n  ".join(checks)+"\n}\n"
    return "\n".join(source+["}", ""]), brief, products


def catalogue(module, path, out, profile, critic):
    items, spec, options, columns, currency, language = _parse(module, path)
    brand = read_profile(profile) if profile else {}
    ppi = brand.get("minimum_effective_ppi", DEFAULT_PRESS_PPI)
    with TemporaryDirectory(dir=out.parent) as temp:
        root = Path(temp)/"package"
        root.mkdir()
        assets = stage_assets(path, root/"media", [p.image for p in items if p.image])
        if any("no-opaque-samples" in a["warnings"] for a in assets.values()):
            fail("Use visible product photographs")
        style = appearance(options, spec, brand, assets)
        grid = _plan(items, spec, style, columns, assets, ppi)
        source, brief, products = _compose(items, spec, style, grid, assets, ppi)
        checks = root/"checks.gslbrief"
        checks.write_text(brief, encoding="utf-8")
        project = GSLProject(source, root)
        report = project.review(brief=checks, profile=profile, auto_layout=True,
                                previews=root/("proof-0" if critic is not None else "proof"))
        summary = dict(passed=False, intent=spec.intent, grid=grid, products=products, currency=currency,
                       assets=assets, style=style, diagnostics=report["diagnostics"])
        if "style_choices" in options:
            summary["style_choices"] = options["style_choices"]
        if not report["passed"]:
            return summary
        selected = refine_pages(project, report, summary, critic, spec, checks, profile)
        if selected is None:
            return summary
        project, report = selected
        project.export_pdf(root/"design.pdf", brief=checks, profile=profile, title=spec.intent, tagged=True, language=language)
        (root/"design.gsl").write_text(project.source, encoding="utf-8")
        summary.update(passed=True, contrast=report["contrast"])
        (root/"report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        root.rename(out)
        return summary
