"""Exercise GSL design, correction and refusal to publish invalid artwork."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from itertools import product, repeat
import json
import os
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

from PIL import Image, ImageDraw
from pypdf import PdfReader

from gsl.autonomous import create
from gsl.design_critic import command_critic, proof_id
from gsl.sdk import GSLProject

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@dataclass(frozen=True)
class Case:
    name: str
    kind: str
    path: str = ""
    source: str = ""
    error: str = ""
    copy: tuple = ()
    size: tuple = ()


def cases():
    for name in ("exhibition", "flex", "invitation", "sale", "atrium", "languages",
                 "campaign", "harbour", "coast", "magazine"):
        yield Case(name, "create", f"briefs/{name}.gsldesign")
    for name in ("overlay", "motif", "brochure", "catalogue", "journal"):
        yield Case(name, "create", f"a4_poster/press-{name}.gsldesign")
    for name in ("programme", "reflow"):
        yield Case(name, "repair", f"briefs/{name}.gsl")
    sale = (EXAMPLES/"briefs/sale.gsldesign").read_text(encoding="utf-8")
    yield Case("wrong-day", "reject", source=sale.replace("Saturday", "Friday"), error="GSL-COPY-001")
    yield Case("wrong-price", "reject", source=sale.replace("20% OFF", "35% OFF"), error="GSL-COPY-002")
    yield Case("locked", "reject", error="GSL-AUTO-001", source="""@version 0.8;
        document d {size:100mm 80mm; page p {layer frozen {locked:true;
        rect a {at:5mm 5mm;size:40mm 30mm;fill:red;}
        rect b {at:25mm 10mm;size:40mm 30mm;fill:blue;} }}}""")

    # Cycle formats fastest so that short shards exercise several media.
    formats = (("poster", 210, 297), ("invitation", 127, 178), ("leaflet", 148, 210),
               ("flex-banner", 3658, 1829), ("billboard", 6000, 3000),
               ("business-card", 90, 55), ("certificate", 297, 210))
    themes = ("theme:paper;", "theme:midnight;", "theme:forest;",
              "theme:paper; motif:arches;", "theme:midnight; motif:sunburst;")
    titles = ("Open Press", "Café Lumière", "North Quay", "معرض", "अक्षर", "Studio 27", "After Hours")
    events = (("Print workshop", "12 May"), ("Gallery opening", "18 June"),
              ("Summer sessions", "4 July"), ("Book fair", "9 August"))
    for i, (title, (event, date), theme, (kind, w, h)) in enumerate(product(titles, events, themes, formats)):
        name = f"{kind}-{i // len(formats):03d}"
        source = f'''@version 0.9;
@design "{name}" {{
    type: {kind}; size: {w}mm {h}mm; {theme}
    headline: title "{title}";
    subheadline: event "{event}";
    body: date "{date}";
}}
'''
        yield Case(name, "generated", source=source, copy=(title, event, date), size=(w, h))


def require(condition, problem):
    if not condition:
        raise ValueError(problem)


def check_package(case, root, result):
    """Reopen the actual files after delivery, including all campaign outputs."""
    arms = result.get("outputs", {"": result})
    expected = {"campaign": {"poster", "story", "banner"}, "harbour": {"print", "screen"}}
    require(set(arms) == expected.get(case.name, {""}), "Incorrect campaign outputs")
    outputs = []
    for key, job in arms.items():
        folder = root/key
        project = GSLProject.open(folder/"design.gsl")
        expected_px = {"story": (1080, 1920), "banner": (1200, 628), "screen": (960, 540)}
        require(("pixels" in job) == (key in expected_px), "Incorrect print or screen target")
        profile = folder/"screen.json" if key in expected_px else None
        review = project.review(auto_layout=True, brief=folder/"checks.gslbrief", profile=profile)
        require(review["passed"], f"Reopened source failed review for {key or case.name}")
        pages = project.gir.pages
        if case.copy:
            nodes = {n.id: n.content for n in pages[0].layers[0].nodes if n.kind == "text"}
            require(nodes == dict(zip(("title", "event", "date"), case.copy)), "Changed approved copy")
        if "pixels" in job:
            with Image.open(folder/"design.png") as image:
                require(image.size == expected_px[key] and image.format == "PNG", "Wrong screen dimensions")
                image.load()
        else:
            pdf = PdfReader(folder/"design.pdf")
            require(len(pdf.pages) == len(pages) > 0, "PDF page count mismatch")
            for sheet, page in zip(pdf.pages, pages):
                size = case.size or (page.trim_box.w_mm, page.trim_box.h_mm)
                actual = sheet.trimbox.width, sheet.trimbox.height
                require(all(abs(float(v)*25.4/72 - mm) < .01 for v, mm in zip(actual, size)), "Incorrect PDF trim")
            if case.name in ("coast", "magazine", "journal", "catalogue"):
                require("/StructTreeRoot" in pdf.trailer["/Root"], "Missing PDF structure tree")
            if case.name in ("coast", "magazine", "journal"):
                with ZipFile(folder/"design.epub") as book:
                    require(book.testzip() is None and book.read("mimetype") == b"application/epub+zip",
                            "Invalid EPUB archive")
            if case.name == "brochure":
                require(len(pages) == 2 and (folder/"fold-map.svg").is_file(), "Missing brochure side or guide")
        layout = job.get("selected", "proof")
        proofs = sorted((folder/"proof").glob("page-*.png"))
        if "selected" in job:
            selected = next(c for c in job["concepts"] if c["layout"] == layout)
            require(selected["passed"] and selected["revision"] == project.revision, "Stale concept")
            require(not any(t["missing_glyphs"] for t in selected["typography"].values()), "Missing glyphs")
            proofs = [folder/selected["preview"]]
            expected_ids = [selected["proof_id"]]
            review_index = selected.get("selected_review")
        else:
            expected_ids = [p["proof_id"] for p in job["pages"]]
            review_index = job.get("selected_review")
        require(len(proofs) == len(pages), "Incomplete proof set")
        actual_ids = []
        for page, path in zip(pages, proofs):
            with Image.open(path) as image:
                low, high = image.convert("L").getextrema()
                require(low < high, "Blank proof")
            actual_ids.append(proof_id(project, path.read_bytes(), page_id=None if "selected" in job else page.id))
        require(actual_ids == expected_ids, "Proof does not match reviewed source")
        outputs.append(dict(name=key, layout=layout, pages=len(pages), revision=project.revision,
                            selected_review=review_index,
                            proof=str(proofs[0].relative_to(root.parent)),
                            proof_hashes=[sha256(p.read_bytes()).hexdigest() for p in proofs]))
    return outputs


def run_case(case, out, critic=None):
    start = perf_counter()
    row = dict(name=case.name, kind=case.kind, passed=False, input_sha256=None)
    try:
        work = out/case.name
        work.mkdir()
        package = work/"package"
        if case.path:
            path = EXAMPLES/case.path
        else:
            path = work/("draft.gsl" if case.name == "locked" else "input.gsldesign")
            path.write_text(case.source, encoding="utf-8")
        row["input_sha256"] = sha256(path.read_bytes()).hexdigest()
        if path.suffix == ".gsl":
            draft = GSLProject.open(path)
            before = draft.review(auto_layout=True, previews=work/"before")
            require(not before["passed"], "Expected a damaged draft")
            fixed, result = draft.repair(auto_layout=True)
            if case.error:
                require(fixed is None and not result["attempted_changes"], "Edited locked artwork")
            else:
                require(fixed and result["passed"] and result["attempted_changes"], "Unrepaired draft")
                package.mkdir()
                target = package/"design.gsl"
                target.write_text(fixed.source, encoding="utf-8")
                check = GSLProject.open(target).review(auto_layout=True, previews=package/"proof")
                require(check["passed"], "Reopened repair failed")
                proof = Path(check["pages"][0]["preview"])
                row.update(passes=result["passes"], edits=len(result["attempted_changes"]),
                           outputs=[dict(name="", layout="repair", pages=len(check["pages"]),
                                         proof=str(proof.relative_to(work)), revision=fixed.revision,
                                         proof_hashes=[sha256(proof.read_bytes()).hexdigest()])])
        else:
            if critic and not case.error:
                result = create(path, package, critic=command_critic(critic))
            else:
                result = create(path, package)
            if not case.error:
                require(result["passed"], "No passing design")
                row["outputs"] = check_package(case, package, result)
        if case.error:
            codes = {d["code"] for concept in result.get("concepts", [result])
                     for d in concept["diagnostics"] if d["severity"] == "error"}
            require(not result["passed"] and case.error in codes and not package.exists(),
                    f"Expected rejection {case.error}, found {sorted(codes)}")
            row["rejected"] = case.error
        require(sha256(path.read_bytes()).hexdigest() == row["input_sha256"], "Input was modified")
        row["passed"] = True
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"
    row["seconds"] = round(perf_counter()-start, 3)
    return row


def contact_sheets(rows, out):
    """Show the first page of every output, pairing original and repaired artwork."""
    images = []
    for row in rows:
        if not row["passed"]:
            continue
        name = row["name"]
        if row["kind"] == "repair":
            images.append((name + " / before", out/name/"before/page-0001.png"))
        for arm in row.get("outputs", []):
            label = arm["name"] or arm["layout"]
            images.append((f"{name} / {label}", out/name/arm["proof"]))
    for i in range(0, len(images), 20):
        group = images[i:i+20]
        sheet = Image.new("RGB", (4*260, ((len(group)+3)//4)*255), "#e9edf2")
        draw = ImageDraw.Draw(sheet)
        for j, (label, path) in enumerate(group):
            x, y = j % 4 * 260, j // 4 * 255
            with Image.open(path) as image:
                image.thumbnail((236, 210), getattr(Image, "Resampling", Image).LANCZOS)
                sheet.paste(image, (x+(260-image.width)//2, y+10+(210-image.height)//2))
            draw.text((x+12, y+226), label, fill="#182636")
        sheet.save(out/f"sheet-{i//20+1:03d}.png")


def fingerprints(row):
    return {arm["name"]: (arm["revision"], arm["proof_hashes"]) for arm in row.get("outputs", [])}


def summary(rows, baseline=None):
    groups = {}
    for kind in sorted({row["kind"] for row in rows}):
        group = [row for row in rows if row["kind"] == kind]
        groups[kind] = dict(total=len(group), passed=sum(r["passed"] for r in group))
    arms = [arm for r in rows for arm in r.get("outputs", [])]
    report = dict(version=1, groups=groups, cases=rows, pages=sum(a["pages"] for a in arms),
                  layouts=dict(Counter(a["layout"] for a in arms)),
                  failures=[r["name"] for r in rows if not r["passed"]])
    reviewed = [arm["selected_review"] for arm in arms if arm.get("selected_review") is not None]
    report["reviewed_outputs"] = len(reviewed)
    report["selected_revisions"] = sum(i > 0 for i in reviewed)
    if baseline is not None:
        old = {r["name"]: r for r in baseline["cases"]}
        require(baseline["version"] == 1 and set(old) == {r["name"] for r in rows}, "Different benchmark cases")
        changes = dict(changed_input=[], regressed=[], recovered=[], changed_proofs=[])
        for row in rows:
            name = row["name"]
            previous = old[name]
            if row["input_sha256"] and row["input_sha256"] != previous["input_sha256"]:
                changes["changed_input"].append(name)
            elif row["passed"] != previous["passed"]:
                changes["recovered" if row["passed"] else "regressed"].append(name)
            elif row["passed"] and fingerprints(row) != fingerprints(previous):
                changes["changed_proofs"].append(name)
        report["comparison"] = changes
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New directory for packages, sheets and results")
    parser.add_argument("--start", type=int, default=0, help="Zero-based first case")
    parser.add_argument("--count", type=int, default=20, help="Use 1000 for the full suite")
    parser.add_argument("--jobs", type=int, default=1, help="Concurrent worker processes (1-8)")
    parser.add_argument("--compare", type=Path, help="Prior report.json for the same cases")
    parser.add_argument("--critic", type=Path, help="Explicit executable for visual feedback on creation cases")
    args = parser.parse_args(argv)
    if args.critic and (not args.critic.is_file() or not os.access(args.critic, os.X_OK)):
        parser.error("Select an executable visual critic")
    suite = list(cases())
    if args.start < 0 or args.count < 1 or args.start + args.count > len(suite) or not 1 <= args.jobs <= 8:
        parser.error(f"Choose a non-empty range within {len(suite)} cases and 1-8 jobs")
    batch = suite[args.start:args.start+args.count]
    out = args.out.resolve()
    if out.exists():
        parser.error("Use a fresh output directory")
    baseline = None
    if args.compare:
        baseline = json.loads(args.compare.read_text(encoding="utf-8"))
        if baseline.get("version") != 1 or {r["name"] for r in baseline["cases"]} != {c.name for c in batch}:
            parser.error("Baseline must use the same version and case IDs")
    out.mkdir(parents=True)
    rows = []
    with ProcessPoolExecutor(args.jobs) as pool, (out/"results.jsonl").open("w", encoding="utf-8") as log:
        for row in pool.map(run_case, batch, repeat(out), repeat(args.critic)):
            print(json.dumps(row), file=log, flush=True)
            rows.append(row)
    report = summary(rows, baseline)
    (out/"report.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    contact_sheets(rows, out)
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    return int(bool(report["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
