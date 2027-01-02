"""Opt-in visual feedback protocol for GSL concept proofs."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess

from PIL import Image

from .diagnostics import Diagnostic, GSLError
from .sdk import GSLProject
from .photo_layout import valid_photo
from .display_type import check_display
from .motifs import check_composition, coverage


def reject(message):
    raise GSLError([Diagnostic("GSL-CRITIC-001", "error", message)])


def command_critic(path):
    """Only run a program explicitly selected by the operator."""
    path = Path(path).resolve()

    def call(request):
        try:
            process = subprocess.run([str(path)], input=json.dumps(request).encode(),
                                     capture_output=True, timeout=90, check=True)
            return json.loads(process.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            reject(f"Visual critic failed: {exc}")

    return call


def file_critic(path):
    try:
        responses = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        reject(f"Cannot read visual feedback: {exc}")
    if not isinstance(responses, dict):
        reject("Expected a feedback object keyed by proof ID")
    return lambda request: responses.get(request["proof_id"])


def proof_id(project, png, *, page_id=None):
    # Distinguish identical-looking pages with different edit targets.
    scope = b"" if page_id is None else page_id.encode()+b"\0"
    return sha256(project.revision.encode() + scope + png).hexdigest()


def _request(project, png, roles, layout, intent, *, page_id=None):
    with Image.open(BytesIO(png)) as image:
        image.thumbnail((240, 240), Image.Resampling.LANCZOS)
        stream = BytesIO()
        image.save(stream, format="PNG")
    return {"protocol": "gsl-critic-1", "proof_id": proof_id(project, png, page_id=page_id),
            "layout": layout, "intent": intent, "roles": dict(roles), "source": project.source,
            "preview_png": b64encode(png).decode(), "thumbnail_png": b64encode(stream.getvalue()).decode()}


DIMENSIONS = ("hierarchy", "legibility", "composition", "typography", "brand_fit")


def scored(response):
    """Convert a complete five-part assessment to the same scale as a single score."""
    if not isinstance(response, dict) or "ratings" not in response:
        return response
    ratings = response["ratings"]
    if ("score" in response or not isinstance(ratings, dict) or set(ratings) != set(DIMENSIONS)
            or any(type(v) not in (int, float) or not 0 <= v <= 100 for v in ratings.values())):
        reject("Expected either a score or five visual ratings from 0 to 100")
    return {**response, "score": round(sum(ratings[k] for k in DIMENSIONS)/len(DIMENSIONS), 3)}


def validate(response, expected_id, roles, *, image_ids=None):
    response = scored(response)
    if (not isinstance(response, dict) or set(response) - {"ratings"} != {"proof_id", "score", "issues", "edits"}
            or response["proof_id"] != expected_id):
        reject("Missing, malformed or stale visual feedback")
    score = response["score"]
    if type(score) not in (int, float) or not 0 <= score <= 100:
        reject("Expected a finite visual score from 0 to 100")
    issues, edits = response["issues"], response["edits"]
    if not isinstance(issues, list) or len(issues) > 32 or not isinstance(edits, list) or len(edits) > 12:
        reject("Expected at most 32 issues and 12 edits")
    for issue in issues:
        if (not isinstance(issue, dict) or set(issue) != {"target", "severity", "problem"}
                or not isinstance(issue["target"], str) or issue["target"] not in (*roles, "front")
                or issue["severity"] not in ("minor", "major", "critical")
                or not isinstance(issue["problem"], str) or not 1 <= len(issue["problem"].strip()) <= 500):
            reject("Invalid visual issue")
    seen = set()
    operations = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"target", "property", "value"}:
            reject("Invalid visual edit")
        target, prop, value = edit["target"], edit["property"], edit["value"]
        if (not all(isinstance(x, str) for x in (target, prop, value)) or target not in roles
                or (target, prop) in seen or len(value) > 64):
            reject("Invalid or duplicate visual edit target")
        seen.add((target, prop))
        image = (target in image_ids if image_ids is not None else
                 roles[target] in ("hero", "product", "supporting", "logo"))
        valid = False
        if roles[target] == "motif":
            valid = prop == "fill" and re.fullmatch(r"#[a-fA-F0-9]{6}", value)
        elif prop == "at":
            valid = re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,6})?mm [0-9]{1,5}(?:\.[0-9]{1,6})?mm", value)
        elif image:
            valid = prop == "crop-anchor" and (
                value in ("center", "left", "right", "top", "bottom")
                or (re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,6})?%", value) and float(value[:-1]) <= 100))
        elif prop == "fill":
            valid = re.fullmatch(r"#[a-fA-F0-9]{6}", value)
        elif prop == "font-size":
            valid = re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3})?pt", value) and 1 <= float(value[:-2]) <= 400
        elif prop == "font-weight":
            valid = value in ("400", "700")
        elif prop == "text-align":
            valid = value in ("left", "center", "right")
        if not valid:
            reject(f"Unsupported edit for {target}.{prop}")
        operations.append({"op": "set-prop", "node_id": target, "property": prop, "value": value})
    return response, operations


def refine(project, report, entry, critic, roles, rules, profile, spec):
    """Compare up to three scored proofs, preserving the best verified snapshot."""
    root = project.base_dir
    layout = entry["layout"]
    proofs = entry["visual_reviews"] = []
    best = None
    for index in range(3):
        relative = Path(report["pages"][0]["preview"]).relative_to(root)
        png = (root / relative).read_bytes()
        identity = proof_id(project, png)
        if any(p["proof_id"] == identity for p in proofs):
            break
        request = _request(project, png, roles, layout, spec.intent)
        if "motif" in entry:
            request["motif_palette"] = list(entry["motif"]["palette"])
        response = critic(request)
        if index and response is None:
            entry["pending_review"] = {"proof_id": identity, "preview": str(relative)}
            break
        response, operations = validate(response, identity, roles)
        snapshot = f"{layout}-v{index}.gsl"
        (root / snapshot).write_text(project.source, encoding="utf-8")
        record = {**response, "preview": str(relative), "source": snapshot}
        proofs.append(record)
        if not any(issue["severity"] == "critical" for issue in response["issues"]):
            if best is None or response["score"] > best[0]:
                best = response["score"], index, project, report
        if not operations or index == 2:
            break
        try:
            if "motif" in entry:
                palette = {c.lower() for c in entry["motif"]["palette"]}
                if any(roles[op["node_id"]] == "motif" and op["value"].lower() not in palette for op in operations):
                    record["rejected"] = [{"message": "Use a motif palette color"}]
                    break
            candidate = GSLProject(project.source, root).patch(operations, expected_revision=project.revision)
            checked = candidate.review(brief=rules, profile=profile, auto_layout=True,
                                       previews=root / f"{layout}-v{index+1}")
            if not checked["passed"]:
                record["rejected"] = checked["diagnostics"]
                break
            # Brief safe-inset checks cover text. Keep every image inside it too.
            if layout == "display":
                problem = check_display(candidate, roles)
                if problem:
                    record["rejected"] = [{"message": problem}]
                    break
            nodes = candidate.gir.pages[0].layers[0].nodes
            if "motif" in entry:
                problem = check_composition(candidate, entry["motif"], roles)
                if not coverage(candidate, entry["motif"]):
                    problem = "Motif disappears against the selected paper"
                if problem:
                    record["rejected"] = [{"message": problem}]
                    break
            if layout == "overlay":
                if not valid_photo(candidate, checked, spec):
                    record["rejected"] = [{"message": "Overlay must retain full bleed and visible subjects"}]
                    break
            elif any(n.kind == "image" and min(n.x_mm, n.y_mm, spec.width-n.x_mm-n.w_mm,
                                             spec.height-n.y_mm-n.h_mm) < spec.inset-.001 for n in nodes):
                record["rejected"] = [{"message": "Image outside safe inset"}]
                break
            project, report = candidate, checked
        except GSLError as exc:
            record["rejected"] = [d.to_dict() for d in exc.diagnostics]
            break
    if best is None:
        reject("No visually approved proof for this concept")
    score, index, project, report = best
    entry.update(visual_score=score, selected_review=index)
    return project, report
