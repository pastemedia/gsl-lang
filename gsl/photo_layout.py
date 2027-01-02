"""Find quiet, high-contrast text regions on a full-bleed photograph."""
import numpy as np
from PIL import Image, ImageColor, ImageOps

from .color import relative_luminance
from .exporters.image_layout import anchor_interval, placement
from .subjects import detect
from .regions import retained


def _regions(spec):
    inset = max(spec.inset, .05 * min(spec.width, spec.height))
    w, h = spec.width - 2*inset, spec.height - 2*inset
    if min(w, h) <= 0:
        return
    for width, height in ((.5, .8), (1, .4), (.65, .55), (.42, .45), (.7, .28)):
        for x in (0, 1) if width < 1 else (0,):
            for y in (0, 1, .5):
                yield (inset + w*(1-width)*x, inset + h*(1-height)*y, w*width, h*height)


def _sample(path, paper):
    with Image.open(path) as raw:
        photo = ImageOps.exif_transpose(raw)
        size = photo.size
        photo.thumbnail((256, 256), Image.Resampling.LANCZOS)
        image = Image.new("RGB", photo.size, paper)
        rgba = photo.convert("RGBA")
        image.paste(rgba, mask=rgba.getchannel("A"))
        rgb = np.asarray(image) / 255.
        linear = np.where(rgb <= .04045, rgb/12.92, ((rgb+.055)/1.055)**2.4)
        return size, linear @ np.array([.2126, .7152, .0722]) + .05


def _trim_boxes(subjects, spec, dx, dy, w, h):
    boxes = [(dx+x*w, dy+y*h, dx+r*w, dy+t*h) for x, y, r, t in (s["box"] for s in subjects)]
    if any(x < -.001 or y < -.001 or r > spec.width+.001 or t > spec.height+.001
           for x, y, r, t in boxes):
        return None
    return boxes


def _blocked(subjects, boxes, region, placement_mm, margin):
    x, y, rw, rh = region
    dx, dy, w, h = placement_mm
    left, top, right, bottom = x-margin, y-margin, x+rw+margin, y+rh+margin
    for subject, (l, t, r, b) in zip(subjects, boxes):
        if left >= r or right <= l or top >= b or bottom <= t:
            continue
        if "polygon" not in subject or retained(subject["polygon"], (left-dx)/w, (top-dy)/h,
                                                (right-dx)/w, (bottom-dy)/h) > 1e-10:
            return True
    return False


def plan_photo(hero, root, spec, style, brand, *, require_panel=False):
    path = root / hero.value
    rules = [r for r in spec.subjects if r.page == "front" and r.target == hero.name]
    subjects, failures = detect(path, root, rules)
    if failures and rules:
        return None
    size, light = _sample(path, style["paper"])
    colors = brand.get("allowed_colors") or [style["ink"], style["accent"], "#ffffff", "#000000"]
    inks = {c: relative_luminance(ImageColor.getrgb(c)) + .05 for c in colors}
    b = spec.bleed
    margin = min(spec.width, spec.height)*.025
    best, result = -np.inf, None
    backing, fallback = -np.inf, None
    paper = relative_luminance(ImageColor.getrgb(style["paper"])) + .05
    fw, fh = spec.width+2*b, spec.height+2*b
    _, _, w, h = placement(size, fw, fh, "cover", "center")
    axis = 0 if w-fw > h-fh else 1
    low, high = anchor_interval((w, h)[axis], (fw, fh)[axis], subjects, axis, b)
    if low > high:
        return None
    for fraction in dict.fromkeys(((low+high)/2, (3*low+high)/4, (low+3*high)/4, low, high)):
        anchor = f"{fraction*100:.6f}".rstrip("0").rstrip(".") + "%"
        dx, dy, w, h = placement(size, fw, fh, "cover", anchor)
        dx, dy = dx-b, dy-b
        boxes = _trim_boxes(subjects, spec, dx, dy, w, h)
        if boxes is None:
            continue
        for x, y, rw, rh in _regions(spec):
            if _blocked(subjects, boxes, (x, y, rw, rh), (dx, dy, w, h), margin):
                continue
            sx, sy = light.shape[1]/w, light.shape[0]/h
            patch = light[int((y-dy)*sy):int((y+rh-dy)*sy)+1,
                          int((x-dx)*sx):int((x+rw-dx)*sx)+1]
            if not patch.size:
                continue
            dark, bright = np.percentile(patch, (2, 98))
            texture = float(patch.std())
            # Keep a padded panel in reserve for busy photos. The rendered
            # text check decides whether the translucent backing is sufficient.
            area = rw*rh/(spec.width*spec.height)
            quality = 12*area - 8*texture - abs(float(patch.mean())-paper)
            if quality > backing and min(rw, rh) > 4*margin:
                backing = quality
                fallback = dict(anchor=anchor, ink=style["ink"], panel_mm=[x, y, rw, rh],
                                region_mm=[x+margin, y+margin, rw-2*margin, rh-2*margin],
                                luminance_std=round(texture, 4))
            # Only consider inks lighter or darker than the entire central range.
            for color, lum in inks.items():
                ratio = float(max(dark/lum, lum/bright))
                if ratio < spec.contrast_all:
                    continue
                score = min(10, ratio) + 12*area - 8*texture
                if score > best:
                    best = score
                    result = dict(anchor=anchor, ink=color, region_mm=[x, y, rw, rh],
                                  estimated_ratio=round(ratio, 3), luminance_std=round(texture, 4))
        if abs(w-spec.width-2*b) < .001 and abs(h-spec.height-2*b) < .001:
            break
    return fallback if require_panel else result or fallback


def valid_photo(project, report, spec):
    hero = next((n for n in project.gir.pages[0].layers[0].nodes if n.kind == "image"), None)
    b = spec.bleed
    if not hero or not hero.source_px_size or hero.fit != "cover" or hero.rotate_deg:
        return False
    if max(abs(hero.x_mm+b), abs(hero.y_mm+b), abs(hero.w_mm-spec.width-2*b),
           abs(hero.h_mm-spec.height-2*b)) >= .001:
        return False
    dx, dy, w, h = placement(hero.source_px_size, hero.w_mm, hero.h_mm, hero.fit, hero.crop_anchor)
    return (_trim_boxes(report["subjects"], spec, dx+hero.x_mm, dy+hero.y_mm, w, h) is not None
            and all(s["visible"] >= .99 for s in report["subjects"]))
