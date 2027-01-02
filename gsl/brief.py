"""GSL 0.8 design briefs and repeatable checks on compiled artwork."""
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from pathlib import Path

from .ast_nodes import Declaration, Directive, IdentValue, NumberValue, StringValue
from .diagnostics import Diagnostic, GSLError
from .display import node_frames
from .exporters.image_render import image_path
from .content_checks import approved_field, contact_issues, date_issues, verify_approved, verify_discount
from .spacing import Composition, Frame, Inside, Spacing, composition_issues, inside_issues, spacing_issues
from .visual import Contrast, VisibleArea, check_contrast, check_visible_area
from .subjects import Subject
from .regions import valid_region
from .parser import parse_source
from .preflight import run_preflight


@dataclass(frozen=True)
class Brief:
    intent: str
    width: float
    height: float
    copy: tuple[str, ...]
    inset: float
    minimum: float
    pages: int
    bleed: float
    spacing: tuple[Spacing, ...] = ()
    contrast: tuple[Contrast, ...] = ()
    compositions: tuple[Composition, ...] = ()
    contrast_all: float | None = None
    inside: tuple[Inside, ...] = ()
    visible_area: tuple[VisibleArea, ...] = ()
    allowed_overlaps: frozenset[tuple[str, frozenset[str]]] = frozenset()
    subjects: tuple[Subject, ...] = ()
    proofread: str = "off"
    discounts: tuple[tuple[str, str, str], ...] = ()
    preserved_text: tuple[tuple[str, str], ...] = ()
    preserved_images: tuple[tuple[str, str], ...] = ()
    approved: tuple[tuple[str, str, str], ...] = ()


def read_brief(path: Path) -> Brief:
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise GSLError([Diagnostic("GSL-BRIEF-001", "error", str(exc))]) from exc
    return parse_brief(source, str(path))


def parse_brief(source: str, filename: str = "<brief>") -> Brief:
    items = parse_source(source, filename).items

    def reject(message, item=None):
        raise GSLError([Diagnostic("GSL-BRIEF-001", "error", message, getattr(item, "span", None))])

    if len(items) != 1 or not isinstance(items[0], Directive) or items[0].name != "brief":
        reject('Expected a single @brief "design intent" { ... }')
    block = items[0]
    if len(block.args) != 1 or not isinstance(block.args[0], StringValue) or not block.args[0].value.strip():
        reject("Give @brief a nonempty quoted design intent", block)
    props = {}
    rules = []
    contrasts = []
    compositions = []
    inside, visibility = [], []
    allowed = set()
    subjects = []
    contrast_all = None
    proofread, discounts, preserved_text = None, [], {}
    preserved_images = {}
    approved = {}
    for decl in block.body or []:
        if isinstance(decl, Declaration) and decl.name == "panel-bounds":
            v = decl.values
            if (len(v) not in (5, 7) or not isinstance(v[0], NumberValue) or v[0].unit
                    or not v[0].value.is_integer() or v[0].value < 1
                    or not all(isinstance(x, IdentValue) for x in v[1:3])
                    or not all(isinstance(x, NumberValue) and x.unit == "mm" and isfinite(x.value) for x in v[3:])
                    or not 0 <= v[3].value < v[4].value
                    or (len(v) == 7 and not 0 <= v[5].value < v[6].value)):
                reject("Expected page number, page ID, frame ID and increasing panel limits in mm", decl)
            inside.append(Inside(v[1].name, v[2].name, 0., decl.span,
                                 (int(v[0].value), v[3].value, v[4].value),
                                 (v[5].value, v[6].value) if len(v) == 7 else None))
            continue
        if isinstance(decl, Declaration) and decl.name == "proofread":
            values = decl.values
            if (proofread is not None or len(values) != 1 or not isinstance(values[0], IdentValue)
                    or values[0].name not in ("off", "warn", "strict")):
                reject("Expected one proofread mode of off, warn or strict", decl)
            proofread = values[0].name
            continue
        if isinstance(decl, Declaration) and decl.name in ("approved-contact", "approved-price"):
            rule = approved_field(decl, reject)
            if rule[0] in approved:
                reject("Duplicate approved frame ID", decl)
            approved[rule[0]] = rule
            continue
        if isinstance(decl, Declaration) and decl.name == "verify-discount":
            values = decl.values
            if (len(values) != 3 or not all(isinstance(v, IdentValue) for v in values)
                    or len({v.name for v in values}) != 3):
                reject("Expected distinct original price, sale price and offer IDs", decl)
            discounts.append(tuple(v.name for v in values))
            continue
        if isinstance(decl, Declaration) and decl.name == "preserve-image":
            v = decl.values
            if (len(v) != 2 or not isinstance(v[0], IdentValue) or not isinstance(v[1], StringValue)
                    or v[0].name in preserved_images or len(v[1].value) != 64
                    or any(c not in "0123456789abcdef" for c in v[1].value)):
                reject("Expected a unique image ID and quoted lowercase SHA-256", decl)
            preserved_images[v[0].name] = v[1].value
            continue
        if isinstance(decl, Declaration) and decl.name == "preserve-text":
            values = decl.values
            if (len(values) != 2 or not isinstance(values[0], IdentValue) or not isinstance(values[1], StringValue)
                    or values[0].name in preserved_text or not values[1].value.strip()):
                reject("Expected a unique text ID and quoted approved copy", decl)
            preserved_text[values[0].name] = values[1].value
            continue
        if isinstance(decl, Declaration) and decl.name == "protect-region":
            v = decl.values
            coords = v[3:]
            if (not 4 <= len(coords) <= 64 or len(coords) % 2
                    or not all(isinstance(a, IdentValue) for a in v[:3])
                    or not all(isinstance(a, NumberValue) and a.unit == "%" and 0 <= a.value <= 100
                               for a in coords)):
                reject("Expected page ID, image ID, region ID and 2 to 32 percentage pairs", decl)
            page, target, label = (a.name for a in v[:3])
            points = tuple((a.value/100, b.value/100) for a, b in zip(coords[::2], coords[1::2]))
            if not valid_region(points):
                reject("Expected increasing rectangle corners or a simple nonempty polygon", decl)
            if any((s.page, s.target, s.label) == (page, target, label) for s in subjects):
                reject("Duplicate region ID for this image", decl)
            subjects.append(Subject(page, target, "region", label=label, points=points))
            continue
        if isinstance(decl, Declaration) and decl.name == "protect-subject":
            values = decl.values
            if (len(values) not in (3, 4) or not all(isinstance(v, IdentValue) for v in values[:3])
                    or values[2].name not in {"face", "product", "logo"}
                    or (len(values) == 4 and (not isinstance(values[3], StringValue)
                        or not values[3].value.strip() or values[2].name == "face"))
                    or (len(values) == 3 and values[2].name == "logo")):
                reject("Expected page ID, image ID and face, product or logo. Supply a quoted reference for logos", decl)
            subjects.append(Subject(values[0].name, values[1].name, values[2].name,
                                    values[3].value if len(values) == 4 else None))
            continue
        if isinstance(decl, Declaration) and decl.name == "allow-overlap":
            values = decl.values
            if (len(values) != 3 or not all(isinstance(v, IdentValue) for v in values)
                    or values[1].name == values[2].name):
                reject("Expected allow-overlap with page ID and two distinct sibling IDs", decl)
            allowed.add((values[0].name, frozenset(v.name for v in values[1:])))
            continue
        if isinstance(decl, Declaration) and decl.name in {"inside", "visible-area"}:
            values = decl.values
            if (len(values) != 3 or not all(isinstance(v, IdentValue) for v in values[:2])
                    or not isinstance(values[2], NumberValue) or not isfinite(values[2].value)):
                reject(f"Expected {decl.name} with page ID, object ID and measurement", decl)
            page, target, amount = values
            if decl.name == "inside":
                if amount.unit != "mm" or amount.value < 0:
                    reject("Expected a nonnegative inset in mm", decl)
                inside.append(Inside(page.name, target.name, amount.value, decl.span))
            else:
                if amount.unit != "%" or not 0 < amount.value <= 100:
                    reject("Expected a positive visible percentage up to 100%", decl)
                visibility.append(VisibleArea(page.name, target.name, amount.value, decl.span))
            continue
        if isinstance(decl, Declaration) and decl.name in {"row", "stack"}:
            values = decl.values
            alignments = {"left", "center", "right"} if decl.name == "stack" else {"top", "center", "bottom"}
            if (len(values) < 5 or not all(isinstance(v, IdentValue) for v in values[:2] + values[3:])
                    or values[1].name not in alignments or not isinstance(values[2], NumberValue)
                    or values[2].unit != "mm" or not isfinite(values[2].value) or values[2].value < 0):
                reject(f"Expected {decl.name} with page ID, alignment ({', '.join(sorted(alignments))}), "
                       "nonnegative mm gap and at least two frame IDs", decl)
            ids = tuple(v.name for v in values[3:])
            if len(set(ids)) != len(ids):
                reject("Each frame may appear only once in a sequence", decl)
            compositions.append(Composition(decl.name, values[0].name, values[1].name, values[2].value, ids, decl.span))
            continue
        if isinstance(decl, Declaration) and decl.name == "contrast-all":
            values = decl.values
            if (contrast_all is not None or len(values) != 1 or not isinstance(values[0], NumberValue)
                    or values[0].unit or not 1 <= values[0].value <= 21):
                reject("Expected a single contrast-all ratio from 1 to 21", decl)
            contrast_all = values[0].value
            continue
        if isinstance(decl, Declaration) and decl.name == "contrast":
            values = decl.values
            if (len(values) not in (2, 3) or not all(isinstance(v, IdentValue) for v in values[:-1])
                    or not isinstance(values[-1], NumberValue) or values[-1].unit
                    or not 1 <= values[-1].value <= 21):
                reject("Expected contrast with an optional page ID, text ID and ratio from 1 to 21", decl)
            contrasts.append(Contrast(values[0].name if len(values) == 3 else None,
                                      values[-2].name, values[-1].value, decl.span))
            continue
        if isinstance(decl, Declaration) and decl.name in {"clearance", "above", "left-of"}:
            values = decl.values
            if (len(values) not in (3, 4) or not all(isinstance(v, IdentValue) for v in values[:-1])
                    or not isinstance(values[-1], NumberValue) or values[-1].unit != "mm"
                    or not isfinite(values[-1].value) or values[-1].value < 0):
                reject(f"Expected {decl.name} with an optional page ID, two node IDs and a nonnegative mm gap", decl)
            first, second, gap = values[-3:]
            if first.name == second.name:
                reject("Use different IDs for spacing", decl)
            rules.append(Spacing(decl.name, values[0].name if len(values) == 4 else None,
                                 first.name, second.name, gap.value, decl.span))
            continue
        if not isinstance(decl, Declaration) or decl.name not in {"size", "copy", "safe-inset", "min-font-size", "pages", "bleed"}:
            reject("Expected size, copy, safe-inset, min-font-size, pages, bleed, panel-bounds, row, stack, inside, visible-area, protect-subject, protect-region, allow-overlap, contrast, contrast-all, clearance, above or left-of", decl)
        if decl.name in props:
            reject(f"Duplicate {decl.name}", decl)
        props[decl.name] = decl.values

    def numbers(name, unit, defaults):
        if name not in props and defaults:
            return defaults
        values = props.get(name, [])
        if len(values) != (2 if name == "size" else 1) or any(
            not isinstance(v, NumberValue) or v.unit != unit or not isfinite(v.value)
            or v.value < 0 or (v.value == 0 and name not in ("safe-inset", "bleed")) for v in values
        ):
            reject(f"Invalid or missing {name}, expected " + (f"lengths in {unit}" if unit else "a positive integer"), block)
        return [v.value for v in values]

    w, h = numbers("size", "mm", None)
    inset, = numbers("safe-inset", "mm", [0])
    minimum, = numbers("min-font-size", "pt", [1])
    bleed, = numbers("bleed", "mm", [0])
    pages, = numbers("pages", None, [1.0])
    if not pages.is_integer():
        reject("Expected a positive integer page count", block)
    if 2 * inset >= min(w, h):
        reject("Safe inset leaves no space for copy", block)
    for i, rule in enumerate(inside):
        if rule.panel:
            side, left, right = rule.panel
            if side > pages or left < inset-.001 or right > w-inset+.001:
                reject("Panel bounds exceed the safe area or page count", block)
            if rule.vertical and (rule.vertical[0] < inset-.001 or rule.vertical[1] > h-inset+.001):
                reject("Vertical bounds exceed the safe area", block)
            inside[i] = Inside(rule.page, rule.target, inset, rule.span, rule.panel, rule.vertical)
    copy = props.get("copy", [])
    if "copy" in props and (not copy or any(not isinstance(v, StringValue) or not v.value.strip() for v in copy)):
        reject("Expected quoted nonempty copy strings", block)
    if any(name in preserved_text and preserved_text[name] != value for name, _, value in approved.values()):
        reject("Approved and preserved copy must agree", block)
    return Brief(block.args[0].value, w, h, tuple(v.value for v in copy), inset, minimum, int(pages), bleed,
                 tuple(rules), tuple(contrasts), tuple(compositions), contrast_all, tuple(inside), tuple(visibility), frozenset(allowed), tuple(subjects),
                 proofread or "off", tuple(discounts), tuple(preserved_text.items()), tuple(preserved_images.items()),
                 tuple(approved.values()))


def check_brief(brief, gir, *, report=None, measurements=None, visibility=None, palette=None):
    if report is None:
        report = run_preflight(gir)
    issues = [*report.errors, *report.warnings]
    copy = []
    by_id = {}
    targets = {name for rule in brief.spacing for name in (rule.first, rule.second)}
    targets.update(rule.target for rule in brief.inside)
    approved_ids = {name for name, _, _ in brief.approved}
    images = {key: [] for key, _ in brief.preserved_images}
    targets.update(name for rule in brief.compositions for name in rule.ids)
    pages = []

    def error(code, message, node=None):
        issues.append(Diagnostic("GSL-BRIEF-" + code, "error", message,
                                 getattr(node, "source_span", None), getattr(node, "id", None)))

    if len(gir.pages) != brief.pages:
        error("002", f"Expected {brief.pages} pages, found {len(gir.pages)}")
    for page in gir.pages:
        box = page.trim_box
        if page.bleed_mm < brief.bleed - .001:
            error("006", f"Page {page.id} needs at least {brief.bleed:g}mm bleed", page)
        if abs(box.w_mm - brief.width) > .001 or abs(box.h_mm - brief.height) > .001:
            error("002", f"Page {page.id} expected trim {brief.width} × {brief.height} mm", page)
        frames = {}
        pages.append((page.id, frames))
        visible = [n for layer in page.layers if layer.visible and layer.opacity > 0 for n in layer.nodes]
        for node, corner, axis in node_frames(visible):
            if node.kind == "image" and node.id in images:
                images[node.id].append(node)
            if node.id not in targets and node.kind != "text":
                continue
            frame = Frame.measure(node, corner, axis)
            if node.id in targets:
                frames[node.id] = frame
            if node.kind != "text":
                continue
            if node.fill_gradient or (node.fill and node.fill.alpha > 0 and not node.fill.is_none):
                copy.append(node.content)
                by_id.setdefault(node.id, []).append(node)
                issues.extend(date_issues(node, brief.proofread))
                if node.id not in approved_ids:
                    issues.extend(contact_issues(node, brief.proofread))
            if node.font_size_pt < brief.minimum:
                error("003", f"Increase font size from {node.font_size_pt:g} to at least {brief.minimum:g}pt", node)
            margin = min(min(p.real, p.imag, box.w_mm - p.real, box.h_mm - p.imag)
                         for p in frame.corners())
            if margin < brief.inset - .001:
                error("004", f"Keep text frame at least {brief.inset:g}mm inside trim (now {margin:g}mm)", node)
    issues.extend(spacing_issues(brief.spacing, pages))
    issues.extend(composition_issues(brief.compositions, pages))
    issues.extend(inside_issues(brief.inside, pages, gir))
    if brief.visible_area:
        try:
            issues.extend(check_visible_area(gir, brief.visible_area, visibility))
        except GSLError as exc:
            issues.extend(exc.diagnostics)
        except OSError as exc:
            issues.append(Diagnostic("GSL-REVIEW-001", "error", str(exc)))
    if brief.contrast or brief.contrast_all is not None:
        try:
            results, errors = check_contrast(gir, brief.contrast, palette, brief.contrast_all)
            issues.extend(errors)
            if measurements is not None:
                measurements.extend(results)
        except GSLError as exc:
            issues.extend(exc.diagnostics)
        except OSError as exc:
            issues.append(Diagnostic("GSL-REVIEW-001", "error", str(exc)))
    hashes = {}
    for target, approved in brief.preserved_images:
        matches = images[target]
        if len(matches) == 1 and matches[0].src:
            try:
                path = image_path(gir.base_dir, matches[0])
                if path not in hashes:
                    digest = sha256()
                    with path.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(65536), b""):
                            digest.update(chunk)
                    hashes[path] = digest.hexdigest()
                if hashes[path] == approved:
                    continue
            except (GSLError, OSError):
                pass
        issues.append(Diagnostic("GSL-COPY-004", "error", f"Restore the approved image in {target}",
                                 matches[0].source_span if matches else None, target))
    for target, approved in brief.preserved_text:
        frames = by_id.get(target, [])
        if len(frames) != 1 or frames[0].content != approved:
            issues.append(Diagnostic("GSL-COPY-003", "error", f"Restore approved text in {target}",
                                     frames[0].source_span if frames else None, target))
    for rule in brief.approved:
        issues.extend(verify_approved(rule, by_id))
    for discount in brief.discounts:
        issues.extend(verify_discount(discount, by_id))
    for required in brief.copy:
        if required not in copy:
            error("005", f"Missing exact text frame {required!r}")
        else:
            copy.remove(required)
    return issues


def _evaluate(gir, diagnostics, brief_path, profile_path, *, automatic=False, crops=None, subjects=None):
    from .brand import preflight_options, read_profile

    brief = read_brief(brief_path) if brief_path else None
    profile = read_profile(profile_path) if profile_path is not None else None
    report = run_preflight(gir, **(preflight_options(profile) if profile else {}))
    measurements, visibility = [], []
    issues = check_brief(brief, gir, report=report, measurements=measurements, visibility=visibility,
                         palette=(profile or {}).get("allowed_colors")) if brief else report.errors + report.warnings
    issues = [*diagnostics, *issues]
    if automatic or (brief and brief.subjects):
        from .smart_crop import inspect_crops
        issues.extend(inspect_crops(gir, brief.subjects if brief else (), automatic,
                                    crops if crops is not None else [], subjects if subjects is not None else []))
    return brief, profile, measurements, visibility, issues


def require_pdf_review(gir, diagnostics, brief, profile=None, expected_revision=None):
    """Run the review on the exact compiled pages being sent to the PDF exporter."""
    from .diagnostics import ExitCode

    if expected_revision is not None and expected_revision != gir.source_hash:
        raise GSLError([Diagnostic("GSL-REVIEW-002", "error", "Stale source revision")],
                       ExitCode.PREFLIGHT_FAILURE)
    _, _, _, _, issues = _evaluate(gir, diagnostics, Path(brief) if brief is not None else None, profile)
    if any(d.severity == "error" for d in issues):
        raise GSLError(issues, ExitCode.PREFLIGHT_FAILURE)
    return issues


def review_design(gir, diagnostics, brief_path=None, previews=None, profile_path=None, *, auto_layout=False):
    from .ai_design import critique_gir
    from .exporters.raster_exporter import render_raster

    crops, subjects = [], []
    brief, profile, measurements, visibility, issues = _evaluate(
        gir, diagnostics, brief_path, profile_path, automatic=auto_layout, crops=crops, subjects=subjects)
    pages = []
    try:
        if previews:
            previews.mkdir(parents=True, exist_ok=False)
        for index, page in enumerate(gir.pages):
            box = page.trim_box
            entry = {"id": page.id, "trim_mm": [box.w_mm, box.h_mm], "bleed_mm": page.bleed_mm}
            if previews:
                path = previews / f"page-{index + 1:04d}.png"
                render_raster(gir, path, page_index=index, ppi=1200 * 25.4 / max(box.w_mm, box.h_mm))
                entry["preview"] = str(path)
            pages.append(entry)
    except OSError as exc:
        raise GSLError([Diagnostic("GSL-REVIEW-001", "error", str(exc))]) from exc
    overlaps, preserved = [], []
    if auto_layout:
        from .auto_layout import inspect_overlaps
        overlaps = inspect_overlaps(gir, brief.inset if brief else 0.,
                                    allowed=brief.allowed_overlaps if brief else (), preserved=preserved)
    return {
        "passed": not overlaps and not any(d.severity == "error" for d in issues),
        "revision": gir.source_hash,
        "intent": brief.intent if brief else None,
        "profile": profile,
        "pages": pages,
        "contrast": measurements,
        "visible_area": visibility,
        "preserved_overlaps": preserved,
        "crop_suggestions": crops,
        "subjects": subjects,
        "diagnostics": [d.to_dict() for d in issues] + overlaps,
        "advisory": critique_gir(gir, measured={(m["page"], m["node_id"]) for m in measurements})["findings"],
    }
