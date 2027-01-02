"""Local, optional subject detection for oriented raster artwork."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
from threading import Lock

import numpy as np
from PIL import Image

from .image_orientation import oriented_copy
from .regions import region_subject


@dataclass(frozen=True)
class Subject:
    page: str
    target: str
    kind: str
    reference: str | None = None
    label: str | None = None
    points: tuple[tuple[float, float], ...] = ()


# PASCAL VOC object labels relevant to catalog photography.
_PRODUCTS = {2: "bicycle", 4: "boat", 5: "bottle", 6: "bus", 7: "car", 9: "chair",
             11: "dining table", 14: "motorcycle", 16: "potted plant", 18: "sofa", 20: "monitor"}
_LOCK = Lock()
_SESSION = ContextVar("crop_detections", default=None)


@contextmanager
def detection_session():
    """Reuse source detections while comparing layouts within one repair."""
    token = _SESSION.set({})
    try:
        yield
    finally:
        _SESSION.reset(token)


def _pixels(path):
    with Image.open(path) as raw:
        image = oriented_copy(raw) or raw
        image.thumbnail((960, 960), Image.Resampling.LANCZOS)
        rgba = image.convert("RGBA")
        white = Image.new("RGBA", image.size, "white")
        return np.asarray(Image.alpha_composite(white, rgba).convert("RGB"))


@lru_cache(maxsize=1)
def _cascade():
    import cv2
    return cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")


@lru_cache(maxsize=1)
def _network(directory):
    import cv2
    root = Path(directory)
    return cv2.dnn.readNetFromCaffe(str(root / "deploy.prototxt"), str(root / "mobilenet_iter_73000.caffemodel"))


def _faces(rgb):
    import cv2
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    with _LOCK:
        boxes = _cascade().detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(24, 24))
    h, w = gray.shape
    return [("frontal face", (x/w, y/h, (x+width)/w, (y+height)/h))
            for x, y, width, height in sorted(boxes, key=lambda box: tuple(box))]


def _products(rgb, directory):
    import cv2
    if not directory:
        raise ValueError("Set GSL_MOBILENET_SSD or supply a product reference image")
    blob = cv2.dnn.blobFromImage(rgb, 1/127.5, (300, 300), 127.5, swapRB=True)
    with _LOCK:
        net = _network(directory)
        net.setInput(blob)
        predictions = net.forward()[0, 0].copy()
    return [(_PRODUCTS[int(row[1])], tuple(np.clip(row[3:7], 0., 1.)))
            for row in predictions if row[2] >= .7 and int(row[1]) in _PRODUCTS]


def _reference_path(base_dir, reference):
    root = Path(base_dir).resolve()
    path = (root / reference).resolve()
    if Path(reference).is_absolute() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Use a project-local reference image")
    return path


def _reference(rgb, path):
    """Locate the strongest match for a supplied, upright product or brand mark."""
    import cv2
    template = _pixels(path)
    th, tw = template.shape[:2]
    h, w = rgb.shape[:2]
    if min(th, tw) < 8 or np.std(template, axis=(0, 1)).max() < 5:
        raise ValueError("Reference needs visible detail and at least 8 pixels per side")
    best, box = .84, None
    # Include exact size and common resampling factors as well as a log scale.
    scales = set(2 ** (i / 6) for i in range(-30, 19)) | {.75, 1.5, min(w/tw, h/th)}
    for scale in sorted(scales):
        width, height = round(tw * scale), round(th * scale)
        if min(width, height) < 8 or width > w or height > h:
            continue
        sample = cv2.resize(template, (width, height), interpolation=cv2.INTER_AREA)
        if np.std(sample, axis=(0, 1)).max() < 5:
            continue
        scores = cv2.matchTemplate(rgb, sample, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score > best:
            best, box = score, (x/w, y/h, (x+width)/w, (y+height)/h)
    return [("reference", box)] if box else []


def detect(path, base_dir, rules):
    """Return normalized oriented coordinates and explicit detector failures."""
    found = [region_subject(r) for r in rules if r.kind == "region"]
    rules = [r for r in rules if r.kind != "region"]
    if found and not rules:
        return found, []
    try:
        import cv2
    except ImportError:
        return found, ["Install the GSL vision extra for subject detection"] if rules else []
    directory = os.environ.get("GSL_MOBILENET_SSD")
    requests = [(r.kind, r.reference) for r in rules] or [("face", None)]
    if not rules and directory:
        requests.append(("product", None))
    rgb = None
    cache = _SESSION.get()
    failures = []
    for kind, reference in dict.fromkeys(requests):
        try:
            ref = _reference_path(base_dir, reference) if reference else None
            key = (path, path.stat().st_mtime_ns, kind, ref, ref.stat().st_mtime_ns if ref else None)
            if cache is not None and key in cache:
                matches = cache[key]
            else:
                if rgb is None:
                    rgb = _pixels(path)
                if ref:
                    matches = _reference(rgb, ref)
                elif kind == "face":
                    matches = _faces(rgb)
                else:
                    matches = _products(rgb, directory)
                if cache is not None:
                    cache[key] = matches
        except (OSError, ValueError, cv2.error, Image.DecompressionBombError) as exc:
            failures.append(f"Cannot inspect {kind}: {exc}")
            continue
        previous = len(found)
        for label, bounds in matches:
            if 0 <= bounds[0] < bounds[2] <= 1 and 0 <= bounds[1] < bounds[3] <= 1:
                found.append({"kind": kind, "label": label, "reference": reference,
                              "box": [float(v) for v in bounds]})
        if len(found) == previous and rules:
            failures.append(f"No {kind} detected" + (f" for {reference}" if reference else ""))
    return found, failures
