"""Compare standard cover anchors using the oriented image's visual detail."""
import numpy as np
from PIL import Image

from .diagnostics import Diagnostic, GSLError
from .exporters.image_layout import placement
from .subjects import detect
from .subject_visibility import Visibility
from .display import node_frames
from .exporters.image_render import image_path
from .image_orientation import oriented_copy


def _detail(path):
    with Image.open(path) as raw:
        image = oriented_copy(raw) or raw
        image.thumbnail((256, 256), Image.Resampling.LANCZOS)
        rgba = np.asarray(image.convert("RGBA"), dtype=np.float32) / 255.
    # Ignore hidden RGB under transparent pixels. Combine local edges with
    # deviation from the typical background, including opacity changes.
    rgba[:, :, :3] *= rgba[:, :, 3:]
    background = np.median(rgba, axis=(0, 1))
    contrast = np.abs(rgba - background).mean(axis=2)
    edges = np.zeros_like(contrast)
    for axis in (0, 1):
        edges += np.abs(np.diff(rgba, axis=axis, prepend=rgba.take([0], axis=axis))).mean(axis=2)
    return np.maximum(0., contrast - .04) + 3 * np.maximum(0., edges - .02)


def _suggest(node, detail):
    sw, sh = node.source_px_size
    ratio = node.w_mm * sh / (node.h_mm * sw)
    horizontal = ratio < 1
    retained = ratio if horizontal else 1 / ratio
    if retained > .95:
        return None
    profile = detail.sum(axis=0 if horizontal else 1)
    total = float(profile.sum())
    if total < 1:
        return None
    length = max(1, round(len(profile) * retained))
    anchors = ("left", "right") if horizontal else ("top", "bottom")
    end = len(profile) - length
    scores = {name: float(profile[start:start + length].sum()) / total
              for name, start in zip(("center", *anchors), (end // 2, 0, end))}
    best = max(scores, key=scores.get)
    # A strong gain and a unique winner avoid flipping balanced compositions.
    if scores[best] - scores["center"] < .15 or abs(scores[anchors[0]] - scores[anchors[1]]) < .05:
        return None
    return {"node_id": node.id, "anchor": best,
            "detail_fraction": {k: round(v, 4) for k, v in scores.items()}}


def _fractions(node, subjects, anchor):
    """Area retained by the same source-to-frame mapping used by exporters."""
    x, y, w, h = placement(node.source_px_size, node.w_mm, node.h_mm, node.fit, anchor)
    values = []
    for subject in subjects:
        left, top, right, bottom = subject["box"]
        dx = min(right, (node.w_mm - x) / w) - max(left, -x / w)
        dy = min(bottom, (node.h_mm - y) / h) - max(top, -y / h)
        fraction = max(0., dx) * max(0., dy) / ((right - left) * (bottom - top))
        values.append(round(min(1., fraction), 6))
    return values


# Allow a narrow antialiased edge on the raster proof.
_MIN_CLEAR = .99


def _subject_crop(node, subjects, required, visibility, coverage, clear):
    sw, sh = node.source_px_size
    horizontal = sw * node.h_mm > sh * node.w_mm
    if node.fit == "contain":
        horizontal = not horizontal
    anchors = ("left", "right") if horizontal else ("top", "bottom")
    scores = {"center": coverage}
    visible = {"center": clear}
    for anchor in anchors:
        scores[anchor] = _fractions(node, subjects, anchor)
        measured = visibility.measure(subjects, node.fit, anchor)
        visible[anchor] = [round(f * v, 6) for f, (_, v) in zip(scores[anchor], measured)]
    metrics = {"subject_fraction": scores, "visible_fraction": visible}
    eligible = [a for a in anchors if min(scores[a]) == 1 and min(visible[a]) >= _MIN_CLEAR]
    if eligible:
        return {**metrics, "anchor": max(eligible, key=lambda a: sum(visible[a]))}
    if required and node.fit == "cover":
        contained = visibility.measure(subjects, "contain", "center")
        if all(v >= _MIN_CLEAR for _, v in contained):
            return {**metrics, "fit": "contain"}
    if min(coverage) == 1:
        # Keep the frame size and crop. Try nearby offsets in parent space.
        moves = []
        for fraction in (.05, .1, .2, .3, .5, .75):
            for direction in (1, -1, 1j, -1j, 1+1j, -1+1j, 1-1j, -1-1j):
                move = complex(round(direction.real * node.w_mm * fraction, 6),
                               round(direction.imag * node.h_mm * fraction, 6))
                measured = visibility.measure(subjects, node.fit, "center", move)
                if all(v >= _MIN_CLEAR for _, v in measured):
                    moves.append([move.real, move.imag])
            if len(moves) >= 4:
                break
        if moves:
            moves.sort(key=lambda delta: abs(complex(*delta)))
            return {**metrics, "move_mm": moves[0], "alternative_moves_mm": moves[1:4]}
    if not required:
        best = max(visible, key=lambda a: (min(visible[a]), sum(visible[a])))
        if best != "center" and all(n >= o for n, o in zip(visible[best], clear)):
            return {**metrics, "anchor": best}
    return None


def inspect_crops(gir, rules, automatic, suggestions, measurements):
    pending = {}
    for rule in rules:
        pending.setdefault((rule.page, rule.target), []).append(rule)
    for page in gir.pages:
        for layer in page.layers:
            if not layer.visible or layer.opacity <= 0:
                continue
            for node, corner, axis in node_frames(layer.nodes):
                if node.kind != "image" or not node.source_px_size or min(node.w_mm, node.h_mm) <= 0:
                    continue
                required = pending.pop((page.id, node.id), [])
                editable = (not layer.locked and node.crop_anchor == "center"
                            and not node.crop_anchor_explicit)
                if not required and not automatic:
                    continue
                info = {"page": page.id, "node_id": node.id}
                try:
                    path = image_path(gir.base_dir, node)
                    subjects, failures = detect(path, gir.base_dir, required)
                    if not subjects and not required and editable and node.fit == "cover":
                        detail = _suggest(node, _detail(path))
                        if detail:
                            suggestions.append({**info, **detail})
                except (GSLError, OSError, ValueError, Image.DecompressionBombError) as exc:
                    subjects, failures = [], [str(exc)]
                for failure in failures:
                    yield Diagnostic("GSL-CROP-001", "error" if required else "warning", failure,
                                     node.source_span, node.id)
                if not subjects:
                    continue
                coverage = _fractions(node, subjects, node.crop_anchor)
                visibility = Visibility(page, node, corner, axis, gir.base_dir)
                samples = []
                measured = visibility.measure(subjects, node.fit, node.crop_anchor, samples=samples)
                clear = []
                for subject, fraction, (aperture, visible) in zip(subjects, coverage, measured):
                    clear.append(round(fraction * visible, 6))
                    measurements.append({**info, **subject, "retained": fraction, "required": bool(required),
                                         "clipped": round(fraction * (1 - aperture), 6),
                                         "obscured": round(fraction * (aperture - visible), 6),
                                         "visible": clear[-1]})
                if any(f*(a-v) > .01 for f, (a, v) in zip(coverage, measured)):
                    covers = visibility.covering_objects(samples)
                    for item in measurements[-len(subjects):]:
                        item["frame_obstructions"] = covers
                if any(f - v > 1 - _MIN_CLEAR for f, v in zip(coverage, clear)):
                    yield Diagnostic("GSL-CROP-003", "error" if required else "warning",
                                     f"Mask, trim or artwork obscures a subject on {page.id}",
                                     node.source_span, node.id, "Reposition the image or covering artwork")
                if required and min(coverage) < 1:
                    yield Diagnostic("GSL-CROP-002", "error",
                                     f"Crop on {page.id} retains only {min(coverage):.1%} of a required subject",
                                     node.source_span, node.id, "Reframe the image or use fit: contain")
                if editable and not failures and (min(coverage) < 1 or min(clear) < _MIN_CLEAR):
                    proposal = _subject_crop(node, subjects, bool(required), visibility, coverage, clear)
                    if proposal:
                        suggestions.append({**info, **proposal, "required": bool(required)})
    for page, target in pending:
        yield Diagnostic("GSL-CROP-001", "error", f"Expected a visible raster image on {page}", node_id=target)
