"""Apply visual reviews to complete multi-page proofs with verified rollback."""
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from .design_critic import _request, proof_id, reject, validate
from .diagnostics import GSLError
from .sdk import GSLProject


def _structure(gir):
    """Bind each text slice, navigation destination and figure to its original page."""
    return [(page.id, [(n.id, n.kind, n.content, n.src, n.alt, n.bookmark_level,
                       n.href, n.link_page, tuple(n.line_links))
                      for layer in page.layers for n in layer.nodes]) for page in gir.pages]


def _relations(a, b):
    """Independent separation axes of generated, unrotated frames."""
    return (a.x_mm+a.w_mm <= b.x_mm+.001, b.x_mm+b.w_mm <= a.x_mm+.001,
            a.y_mm+a.h_mm <= b.y_mm+.001, b.y_mm+b.h_mm <= a.y_mm+.001)


def _verify(original, candidate, spec):
    if _structure(original) != _structure(candidate):
        reject("Edit changed pagination, content or navigation")
    for before, page in zip(original.pages, candidate.pages):
        nodes = {n.id: n for layer in page.layers for n in layer.nodes}
        original_frames = [n for layer in before.layers for n in layer.nodes if n.kind in ("text", "image")]
        for a, b in combinations(original_frames, 2):
            if (a.x_mm, a.y_mm, b.x_mm, b.y_mm) == (nodes[a.id].x_mm, nodes[a.id].y_mm,
                                                      nodes[b.id].x_mm, nodes[b.id].y_mm):
                continue
            old = _relations(a, b)
            new = _relations(nodes[a.id], nodes[b.id])
            if any(old) and not any(x and y for x, y in zip(old, new)):
                reject(f"Edit crossed or overlapped {a.id} and {b.id}")
        for node in nodes.values():
            if node.kind == "image" and min(node.x_mm, node.y_mm, spec.width-node.x_mm-node.w_mm,
                                             spec.height-node.y_mm-node.h_mm) < spec.inset-.001:
                reject("Image outside safe inset")
            if node.id.startswith("title_"):
                body = nodes.get("body_"+node.id[6:])
                if body and body.font_size_pt > node.font_size_pt:
                    reject("Panel title smaller than body copy")


def _assess(project, report, critic, intent, index):
    operations, scores, missing = [], [], []
    critical = False
    for page, sheet in zip(report["pages"], project.gir.pages):
        file = Path(page["preview"])
        png = file.read_bytes()
        page["preview"] = str(file.relative_to(project.base_dir))
        identity = proof_id(project, png, page_id=sheet.id)
        page["proof_id"] = identity
        if critic is None:
            continue
        nodes = [n for layer in sheet.layers for n in layer.nodes if n.kind in ("text", "image")]
        roles = {n.id: n.id.split("_")[0] for n in nodes}
        request = _request(project, png, roles, sheet.id, intent, page_id=sheet.id)
        response = critic(request)
        if index and response is None:
            missing.append(identity)
            continue
        review, edits = validate(response, identity, roles, image_ids={n.id for n in nodes if n.kind == "image"})
        page["review"] = review
        scores.append(review["score"])
        operations.extend(edits)
        critical |= any(issue["severity"] == "critical" for issue in review["issues"])
    return operations, scores, critical, missing


def refine_pages(project, report, summary, critic, spec, checks, profile):
    """Compare up to three whole documents. Never assemble pages from different revisions."""
    root = project.base_dir
    original = project.gir
    seen = set()
    best = None
    rounds = []
    for index in range(3):
        seen.add(project.revision)
        operations, scores, veto, missing = _assess(project, report, critic, spec.intent, index)
        if critic is None:
            summary.update(pages=report["pages"], revision=project.revision)
            return project, report
        snapshot = f"review-{index}.gsl"
        (root/snapshot).write_text(project.source, encoding="utf-8")
        record = {"source": snapshot, "revision": project.revision, "pages": report["pages"],
                  "critical": veto}
        rounds.append(record)
        if missing:
            record["pending"] = missing
            break
        record["mean_score"] = round(sum(scores)/len(scores), 3)
        if best is not None:
            record["compared_with"] = best[1]
            record["lower_scoring_pages"] = [p["id"] for p, score, previous in
                                             zip(report["pages"], scores, best[0]) if score < previous]
        if not veto and not record.get("lower_scoring_pages") and (best is None or sum(scores) > sum(best[0])):
            best = scores, index, project, report
        if not operations or index == 2:
            break
        try:
            candidate = GSLProject(project.source, root).patch(operations, expected_revision=project.revision)
            if candidate.revision in seen:
                record["repeated"] = True
                break
            # Unverified artwork stays outside the deliverable, even on rollback.
            with TemporaryDirectory(dir=root.parent) as temp:
                checked = candidate.review(brief=checks, profile=profile, auto_layout=True,
                                           previews=Path(temp)/"draft")
                if not checked["passed"]:
                    record["rejected"] = checked["diagnostics"]
                    break
                _verify(original, candidate.gir, spec)
                folder = root/f"proof-{index+1}"
                (Path(temp)/"draft").rename(folder)
                for page in checked["pages"]:
                    page["preview"] = str(folder/Path(page["preview"]).name)
        except GSLError as exc:
            record["rejected"] = [d.to_dict() for d in exc.diagnostics]
            break
        project, report = candidate, checked

    summary["review_rounds"] = rounds
    if best is None:
        summary["pages"] = report["pages"]
        return None
    _, index, project, report = best
    (root/f"proof-{index}").rename(root/"proof")
    for page in report["pages"]:
        page["preview"] = str(Path("proof")/Path(page["preview"]).name)
    summary.update(selected_review=index, pages=report["pages"], revision=project.revision,
                   diagnostics=report["diagnostics"])
    return project, report
