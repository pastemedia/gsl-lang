"""Compare standard cover anchors using the oriented image's visual detail."""
import numpy as np
from PIL import Image

from .diagnostics import GSLError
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


def crop_suggestions(gir):
    results = []
    for page in gir.pages:
        for layer in page.layers:
            if layer.locked or not layer.visible or layer.opacity <= 0:
                continue
            for node, _, _ in node_frames(layer.nodes):
                if (node.kind != "image" or node.fit != "cover" or node.crop_anchor != "center"
                        or node.crop_anchor_explicit or not node.source_px_size or min(node.w_mm, node.h_mm) <= 0):
                    continue
                try:
                    suggestion = _suggest(node, _detail(image_path(gir.base_dir, node)))
                except (GSLError, OSError, ValueError, Image.DecompressionBombError):
                    # Preflight reports missing or undecodable assets separately.
                    continue
                if suggestion:
                    results.append({"page": page.id, **suggestion})
    return results
