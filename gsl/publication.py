"""Lower semantic book and magazine briefs to editable paginated GSL."""
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import re

from .art_direction import direction
from .ast_nodes import Declaration, Directive, IdentValue, StringValue
from .autonomous import THEMES, fail, parse_design, quote
from .brand import read_profile
from .design_critic import _request, proof_id, validate
from .color import contrast_ratio
from .diagnostics import GSLError
from .formatter import format_module
from .sdk import GSLProject
from .publishing import line_mm, take_lines
from .typography import wrap


@dataclass(frozen=True)
class Chapter:
    name: str
    title: str
    body: str


def _manuscript(base, ref):
    path = (base / ref).resolve()
    if (Path(ref).is_absolute() or not path.is_relative_to(base) or not path.is_file()
            or path.suffix.lower() not in (".txt", ".md")):
        fail("Use a project-local .txt or .md manuscript")
    text = path.read_text(encoding="utf-8-sig")
    sections = re.split(r"^# +([^\n]+)$", text, flags=re.M)
    if sections[0].strip() or len(sections) < 3:
        fail("Start the manuscript with a # heading on its own line")
    return [Chapter(f"part{i//2+1}", sections[i].strip(), sections[i+1].strip())
            for i in range(1, len(sections), 2)]


def _parse(module, base):
    block = module.items[-1]
    if (not isinstance(block, Directive) or block.name != "publication" or len(block.args) != 1
            or not isinstance(block.args[0], StringValue) or not block.args[0].value.strip()):
        fail('Expected @publication "Title" { ... }')
    settings, chapters, shared = {}, [], []
    for field in block.body or []:
        if not isinstance(field, Declaration):
            fail("Expected publication declarations", field)
        key, values = field.name, field.values
        if key == "chapter":
            if (len(values) != 3 or not isinstance(values[0], IdentValue)
                    or not all(isinstance(v, StringValue) for v in values[1:])):
                fail('Expected chapter: id "Heading" "Body"', field)
            chapters.append(Chapter(values[0].name, values[1].value, values[2].value))
        elif key in ("size", "bleed", "safe-inset", "min-font-size", "contrast-all", "theme", "proofread"):
            shared.append(field)
        elif key in ("type", "author", "language", "manuscript", "contents-title"):
            cls = IdentValue if key == "type" else StringValue
            if len(values) != 1 or not isinstance(values[0], cls) or key in settings:
                fail(f"Expected one {key}", field)
            settings[key] = values[0].name if key == "type" else values[0].value
            if not settings[key].strip():
                fail(f"Empty {key}", field)
        else:
            fail(f"Unknown publication field {key}", field)
    kind = settings.setdefault("type", "book")
    if kind not in ("book", "magazine"):
        fail("Choose book or magazine", block)
    if "manuscript" in settings:
        if chapters:
            fail("Use either a manuscript or inline chapters", block)
        chapters = _manuscript(base, settings["manuscript"])
    if not chapters or any(not c.title.strip() or not c.body.strip() or "\n" in c.title for c in chapters):
        fail("Each chapter needs a single-line heading and nonempty body", block)
    if len({c.name for c in chapters}) != len(chapters) or any("__p" in c.name for c in chapters):
        fail("Use unique chapter IDs without the generated page suffix __p", block)
    # Reuse design parsing and units for the shared physical constraints.
    design = replace(block, name="design", body=shared)
    source = format_module(replace(module, items=[*module.items[:-1], design]))
    defaults = {"size": "148mm 210mm" if kind == "book" else "210mm 297mm", "safe-inset": "14mm"}
    extra = "".join(f"{k}: {v};" for k, v in defaults.items() if not any(d.name == k for d in shared))
    _, options, _, spec = parse_design(source.rstrip()[:-1] + extra + 'headline: cover_title "Title";}', module.file)
    if options.get("pixels") or min(spec.width, spec.height) - 2*spec.inset < 45:
        fail("A publication needs physical dimensions and at least 45mm inside the margins")
    return settings, chapters, spec, options.get("theme", "paper")


def _layout(settings, chapters, spec, style, body_pt, columns=None):
    m, w, h = spec.inset, spec.width - 2*spec.inset, spec.height - 2*spec.inset
    magazine = settings["type"] == "magazine"
    ink, accent, paper = style["ink"], style["accent"], style["paper"]
    display, body = quote(style["display"]), quote(style["body"])
    small = spec.minimum
    header = max(7., small * 1.05)
    heading = max(15., min(h*.16, 34.))
    top = m + header + 3
    bottom = m + h - header - 3
    start = top + heading + 4
    if bottom-start < body_pt * 1.6:
        fail("Increase trim height or reduce the minimum type size")
    out = ["@version 0.8;", f"document publication {{ size:{spec.width}mm {spec.height}mm; bleed:{spec.bleed}mm;"]

    def text(name, y, height, pt, props, *, family=body, fill=None, x=m, width=w):
        fill = fill or ink
        out.append(f"    text {name} {{ at:{x:.6f}mm {y:.6f}mm; size:{width:.6f}mm {height:.6f}mm; "
                   f"font-family:{family}; font-size:{max(pt,small):.4f}pt; fill:{fill}; overflow:error; {props} }}")

    def folio(name):
        text(name, bottom+3, header, small, "page-number:both; text-align:right;", fill=accent)

    bleed = spec.bleed
    out.append("  page cover {")
    out.append(f"    rect ground {{ at:{-bleed}mm {-bleed}mm; size:{spec.width+2*bleed}mm {spec.height+2*bleed}mm; fill:{paper}; }}")
    out.append(f"    rect rule {{ at:{m}mm {m+h*.13:.6f}mm; size:{w*.32:.6f}mm 1mm; fill:{accent}; }}")
    text("cover_title", m+h*.18, h*.48, min(w*.52, h*.45),
         f"font-weight:700; fit-text:{small}pt; content:{quote(spec.intent)};", family=display)
    if "author" in settings:
        text("byline", m+h*.76, h*.20, 16, f'fit-text:{small}pt; content:{quote(settings["author"])};', fill=accent)
    # Pagination creates new pages on unprinted stock. Resolve interior
    # inks separately from a dark cover against that same white ground.
    ink, accent = style["interior_ink"], style["interior_accent"]
    out.extend(["  }", "  page contents {"])
    text("contents_title", m, heading, 23, f'fit-text:{small}pt; font-weight:700; content:{quote(settings.get("contents-title", "Contents"))};',
         family=display, fill=accent)
    text("entries", m+heading+3, bottom-m-heading-3, body_pt, "toc:true; paginate:true; line-height:1.55;")
    folio("contents_number")
    out.append("  }")
    gap = min(6., w*.045)
    measure = (w-gap)/2 if magazine else w
    for c in chapters:
        chunks = columns[c.name] if columns else [c.body]
        for index in range(0, len(chunks), 2):
            suffix = f"__p{index//2+1}" if index else ""
            out.append(f"  page section_{c.name}{suffix} {{")
            text(f"running_{c.name}{suffix}", m, header, small, "running-heading:1;", fill=accent)
            if not index:
                text(f"heading_{c.name}", top, heading, 32 if magazine else 22,
                     f"content:{quote(c.title)}; font-weight:700; heading-level:1; fit-text:{small}pt;", family=display)
            for side, copy in enumerate(chunks[index:index+2]):
                if columns and index + side:
                    copy = copy.lstrip("\r\n")
                number = index + side + 1
                name = f"story_{c.name}" + (f"__p{number}" if number > 1 else "")
                flow = 'font-features:"kern=1";' if columns else "paginate:true; orphans:2; widows:2;"
                text(name, start, bottom-start, body_pt, f"{flow} line-height:1.4; content:{quote(copy)};",
                     x=m+side*(measure+gap), width=measure)
            folio(f"number_{c.name}{suffix}")
            out.append("  }")
    return "\n".join(out + ["}", ""])


def _columns(gir, chapters):
    """Pair paginated slices, balancing the last pair at shaped line boundaries."""
    frames = {c.name: [] for c in chapters}
    for page in gir.pages:
        for layer in page.layers:
            for node in layer.nodes:
                if node.id.startswith("story_"):
                    frames[node.id[6:].split("__p")[0]].append(node)
    columns = {}
    for chapter in chapters:
        parts = frames[chapter.name]
        chunks = [n.content for n in parts]
        columns[chapter.name] = chunks
        if not parts:
            fail(f"No columns generated for {chapter.name}")
        count = 1 if len(parts) % 2 else 2
        # Take the original suffix, including whitespace at column breaks.
        end = len(chapter.body)
        for part in reversed(chunks[-count:]):
            end = chapter.body.rfind(part, 0, end)
            if end < 0:
                fail(f"Cannot reconcile column text in {chapter.name}")
        frame = replace(parts[-1], content=chapter.body[end:])
        rows = len(wrap(frame))
        capacity = int(frame.h_mm / line_mm(frame))
        if rows < 6:
            continue
        for limit in range((rows+1)//2, min(capacity, rows-1)+1):
            left, right = take_lines(frame, chapter.body[end:], limit, orphans=2, widows=2)
            right = right.lstrip("\r\n")
            if left and right and len(wrap(replace(frame, content=right))) <= capacity:
                chunks[-count:] = [left, right]
                break
    return columns


def _checks(gir, spec, chapters):
    rules = [f"size:{spec.width}mm {spec.height}mm;", f"pages:{len(gir.pages)};",
             f"bleed:{spec.bleed}mm;", f"safe-inset:{spec.inset}mm;", f"min-font-size:{spec.minimum}pt;",
             f"contrast-all:{spec.contrast_all};", f"proofread:{spec.proofread};"]
    text = [(index, node) for index, page in enumerate(gir.pages, 1) for layer in page.layers
            for node in layer.nodes if node.kind == "text"]
    chapter_pages, short = {}, []
    for c in chapters:
        key = f"story_{c.name}"
        parts = [(i, n.content) for i, n in text if n.id == key or n.id.startswith(key+"__p")]
        cursor = 0
        for index, (page, part) in enumerate(parts):
            if index:
                while cursor < len(c.body) and c.body[cursor].isspace() and not c.body.startswith(part, cursor):
                    cursor += 1
            if not part or not c.body.startswith(part, cursor):
                fail(f"Pagination changed the copy in {c.name} on page {page}")
            cursor += len(part)
        if not parts or cursor != len(c.body):
            fail(f"Incomplete chapter {c.name}")
        chapter_pages[c.name] = list(dict.fromkeys(p for p, _ in parts))
        if len(chapter_pages[c.name]) > 1:
            last = [n for page, n in text if page == parts[-1][0] and n.id.startswith(key+"__p")]
            used = sum(len(n.wrapped_lines)*line_mm(n) for n in last)
            if used < .25 * sum(n.h_mm for n in last):
                short.append(parts[-1][0])
    for _, n in text:
        if n.content.strip():
            rules.append(f"preserve-text: {n.id} {quote(n.content)};")
    return "@brief " + quote(spec.intent) + " {\n  " + "\n  ".join(rules) + "\n}\n", chapter_pages, short


def publish(module, path, out, profile, critic):
    settings, chapters, spec, theme = _parse(module, path.parent)
    brand = read_profile(profile) if profile else {}
    style = direction(THEMES[theme], brand, spec.contrast_all, {})
    if settings["type"] == "book" and not brand.get("allowed_fonts"):
        style["body"] = "DejaVu Serif"
    def on_white(color):
        return contrast_ratio(tuple(bytes.fromhex(color[1:])), (255, 255, 255))

    darkest = max(brand.get("allowed_colors", ["#161a1e"]), key=on_white)
    for role in ("ink", "accent"):
        style["interior_"+role] = style[role] if on_white(style[role]) >= spec.contrast_all else darkest
    language = settings.get("language", "und")
    summary = {"passed": False, "title": spec.intent, "type": settings["type"], "attempts": []}
    with TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp)/"package"
        root.mkdir()
        checks = root/"checks.gslbrief"
        candidates = []
        for pt in dict.fromkeys(max(spec.minimum, size) for size in (12, 11.5, 11, 10.5, 10, spec.minimum)):
            attempt = {"body_pt": pt}
            summary["attempts"].append(attempt)
            try:
                source = _layout(settings, chapters, spec, style, pt)
                project = GSLProject(source, root)
                gir = project.compile(strict=True)
                if settings["type"] == "magazine":
                    # Use native story pagination at column width. Pair the
                    # resulting slices and resolve navigation on final pages.
                    columns = _columns(gir, chapters)
                    source = _layout(settings, chapters, spec, style, pt, columns)
                    project = GSLProject(source, root)
                    gir = project.compile(strict=True)
                brief, pages, short = _checks(gir, spec, chapters)
                attempt.update(page_count=len(gir.pages), short_continuations=short)
                candidates.append((len(short), -pt, attempt, source, brief, pages))
                if not short:
                    break
            except GSLError as exc:
                attempt["diagnostics"] = [d.to_dict() for d in exc.diagnostics]
        for _, _, attempt, source, brief, pages in sorted(candidates, key=lambda c: c[:2]):
            checks.write_text(brief, encoding="utf-8")
            project = GSLProject(source, root)
            report = project.review(brief=checks, profile=profile, auto_layout=True)
            attempt["diagnostics"] = report["diagnostics"]
            if report["passed"]:
                summary["body_pt"] = attempt["body_pt"]
                break
        else:
            return summary
        report = project.review(brief=checks, profile=profile, previews=root/"proof", auto_layout=True)
        if not report["passed"]:
            summary["diagnostics"] = report["diagnostics"]
            return summary
        for page in report["pages"]:
            file = Path(page["preview"])
            page["preview"] = str(file.relative_to(root))
            page["proof_id"] = proof_id(project, file.read_bytes())
            if critic is not None:
                roles = {n.id: n.id.split("_")[0] for p in project.gir.pages if p.id == page["id"]
                         for layer in p.layers for n in layer.nodes if n.kind == "text"}
                request = _request(project, file.read_bytes(), roles, page["id"], spec.intent)
                response = critic(request)
                response, edits = validate(response, request["proof_id"], roles)
                if edits:
                    fail("Publication review accepts scores and findings only")
                page["review"] = response
        summary.update(pages=report["pages"], chapter_pages=pages, revision=report["revision"])
        if any(issue["severity"] == "critical" for p in report["pages"] for issue in p.get("review", {}).get("issues", [])):
            return summary
        project.export_pdf(root/"design.pdf", brief=checks, profile=profile, title=spec.intent,
                           interactive=True, language=language, tagged=True)
        project.export_epub(root/"design.epub", title=spec.intent, language=language, strict=True)
        (root/"design.gsl").write_text(source, encoding="utf-8")
        summary["passed"] = True
        (root/"report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        root.rename(out)
        return summary
