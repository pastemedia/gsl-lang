"""Resolve semantic design colors and type from the approved palette and assets."""
from hashlib import sha256

import numpy as np
from PIL import Image, ImageOps

from .diagnostics import Diagnostic, GSLError

from .color import contrast_ratio, relative_luminance
from .fonts import resolve_font

RASTER = {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif"}


def analyse_directory(root):
    """Inventory local raster files without following links out of the asset directory."""
    root = root.resolve()
    if not root.is_dir():
        raise GSLError([Diagnostic("GSL-ASSET-004", "error", "Expected an asset directory")])
    refs = [str(p.relative_to(root)) for p in sorted(root.rglob("*"))
            if p.suffix.lower() in RASTER and not p.is_symlink() and p.is_file() and p.resolve().is_relative_to(root)]
    return inspect_assets(root, refs)


def inspect_assets(root, refs):
    try:
        return _inspect(root, refs)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise GSLError([Diagnostic("GSL-ASSET-004", "error", f"Cannot analyse raster asset: {exc}")]) from exc


def _inspect(root, refs):
    """Report intrinsic dimensions, dominant visible colors and exact duplicates."""
    seen, assets = {}, {}
    for ref in dict.fromkeys(refs):
        path = root / ref
        with path.open("rb") as stream:
            digest = sha256()
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        key = digest.hexdigest()
        if key in seen:
            assets[ref] = {**assets[seen[key]], "duplicate_of": seen[key]}
            continue
        seen[key] = ref
        with Image.open(path) as raw:
            picture = ImageOps.exif_transpose(raw)
            info = {"sha256": key, "pixels": list(picture.size), "mode": raw.mode,
                    "orientation": raw.getexif().get(274, 1)}
            info["print_mm_at_250ppi"] = [round(v*25.4/250, 2) for v in picture.size]
            picture.thumbnail((192, 192), Image.Resampling.LANCZOS)
            rgba = np.asarray(picture.convert("RGBA"))
            visible = rgba[:, :, 3] >= 128
            info["opaque_fraction"] = round(float(visible.mean()), 4)
            colors = []
            if visible.any():
                samples = Image.fromarray(rgba[visible, :3].reshape(1, -1, 3))
                palette = samples.quantize(colors=6).convert("RGB")
                for count, color in sorted(palette.getcolors(), reverse=True):
                    colors.append({"color": "#%02x%02x%02x" % color,
                                   "fraction": round(count/palette.width, 4)})
            info["colors"] = colors
            info["warnings"] = []
            if not visible.any():
                info["warnings"].append("no-opaque-samples")
            elif float(np.std(rgba[visible, :3], axis=0).max()) < 5:
                info["warnings"].append("low-color-variation")
            assets[ref] = info
    return assets


def _rgb(value):
    return tuple(bytes.fromhex(value[1:]))


def direction(theme, profile, minimum, assets, reference=None):
    """Prefer named brand tokens, then use contrast and proximity to theme colors."""
    paper, ink, accent = theme
    tokens = {name.split(".")[-1]: value for name, value in profile.get("tokens", {}).items()}
    palette = list(dict.fromkeys(profile.get("allowed_colors", [])))
    fonts = profile.get("allowed_fonts", [])
    if reference:
        colors = [c["color"] for c in assets[reference]["colors"]]
        if colors:
            accent = max(colors, key=lambda c: max(_rgb(c))-min(_rgb(c)))
            if not palette:
                # Keep the source hue while improving contrast on the chosen paper.
                end = "#000000" if relative_luminance(_rgb(paper)) > .18 else "#ffffff"
                for step in range(11):
                    blend = tuple(round(a + (b-a)*step/10) for a, b in zip(_rgb(accent), _rgb(end)))
                    if contrast_ratio(blend, _rgb(paper)) >= minimum:
                        accent = "#%02x%02x%02x" % blend
                        break
    if palette:
        def distance(a, b):
            return sum((v-w)**2 for v, w in zip(_rgb(a), _rgb(b)))

        preferred = next((tokens[k] for k in ("paper", "stock", "background") if tokens.get(k) in palette), None)
        dark = min(palette, key=lambda c: relative_luminance(_rgb(c)))
        light = max(palette, key=lambda c: relative_luminance(_rgb(c)))
        backgrounds = [c for c in palette if max(contrast_ratio(_rgb(c), _rgb(f)) for f in (dark, light)) >= minimum]
        paper = preferred or min(backgrounds or palette, key=lambda c: distance(c, paper))
        readable = [c for c in palette if contrast_ratio(_rgb(c), _rgb(paper)) >= minimum]
        ink = tokens.get("ink") if tokens.get("ink") in readable else max(
            palette, key=lambda c: contrast_ratio(_rgb(c), _rgb(paper)))
        accent = tokens.get("accent") if tokens.get("accent") in readable else min(
            readable or [ink], key=lambda c: distance(c, accent))

    def family(key, weight):
        choices = [tokens.get(key), tokens.get("typeface"), *fonts]
        available = (f for f in choices if f in fonts and not resolve_font(f, weight).is_fallback)
        return next(available, fonts[0] if fonts else "DejaVu Sans")

    return {"paper": paper, "ink": ink, "accent": accent,
            "display": family("display", 700), "body": family("body", 400)}
