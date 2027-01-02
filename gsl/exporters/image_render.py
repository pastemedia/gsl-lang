"""Shared image sampling and effects for Python exporters."""
from contextlib import contextmanager
from contextvars import ContextVar
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from ..diagnostics import Diagnostic, ExitCode, GSLError
from ..image_orientation import oriented_copy
from ..gir import GIRNode
from ..units import mm_to_px_float
from .image_layout import alignment, placement

# SVG sampling density and the minimum for adjusted PDF frames.
EFFECT_PPI = 150.0


def image_path(base_dir: str, node: GIRNode) -> Path:
    root = Path(base_dir).resolve()
    path = (root / node.src).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise GSLError(
            [Diagnostic("GSL-ASSET-003", "error", f"Image missing or outside project directory: '{node.src}'",
                        node.source_span, node.id)],
            ExitCode.IO_OR_SECURITY_ERROR,
        )
    return path


def has_image_filters(node: GIRNode) -> bool:
    return (
        abs(node.brightness - 1.0) > 1e-4
        or abs(node.contrast - 1.0) > 1e-4
        or node.grayscale
        or node.blur_mm > 0.0
        or node.clip_radius_mm > 0.0
    )


def _crop_and_resize(im: Image.Image, target_w: int, target_h: int, fit: str, anchor: str) -> Image.Image:
    if target_w <= 0 or target_h <= 0:
        return im
    left, top, w, h = placement(im.size, target_w, target_h, fit, anchor)
    size = (target_w, target_h)
    if fit == "cover":
        # Sample only the visible source area, even for extreme aspect ratios.
        sx, sy = im.width / w, im.height / h
        box = (max(0, -left * sx), max(0, -top * sy),
               min(im.width, (target_w - left) * sx), min(im.height, (target_h - top) * sy))
        return im.resize(size, Image.Resampling.LANCZOS, box=box)
    resized = im.resize((max(1, round(w)), max(1, round(h))), Image.Resampling.LANCZOS)
    if resized.size == size:
        return resized
    canvas = Image.new("RGBA", size)
    ax, ay = alignment(anchor)
    canvas.paste(resized, (round((target_w - resized.width) * ax), round((target_h - resized.height) * ay)))
    return canvas


def _apply_image_adjustments(im: Image.Image, node: GIRNode, ppi: float) -> Image.Image:
    """Non-destructive raster effect pipeline (grayscale, brightness, contrast, blur, rounded mask)."""
    out = im.convert("RGBA")
    alpha = out.getchannel("A")
    rgb = out.convert("RGB")

    if node.grayscale:
        rgb = ImageOps.grayscale(rgb).convert("RGB")
    if abs(node.brightness - 1.0) > 1e-4:
        rgb = ImageEnhance.Brightness(rgb).enhance(node.brightness)
    if abs(node.contrast - 1.0) > 1e-4:
        rgb = ImageEnhance.Contrast(rgb).enhance(node.contrast)
    if node.blur_mm > 0:
        rad_px = max(0.5, mm_to_px_float(node.blur_mm, ppi))
        rgb = rgb.filter(ImageFilter.GaussianBlur(radius=rad_px))

    out = rgb.convert("RGBA")
    out.putalpha(alpha)

    if node.clip_radius_mm > 0:
        r_px = mm_to_px_float(node.clip_radius_mm, ppi)
        mask = Image.new("L", out.size, 0)
        md = ImageDraw.Draw(mask)
        md.rounded_rectangle([0, 0, out.size[0] - 1, out.size[1] - 1], radius=r_px, fill=255)
        existing_a = out.getchannel("A")
        combined = Image.composite(existing_a, Image.new("L", out.size, 0), mask)
        out.putalpha(combined)

    return out


_FRAMES = ContextVar("review_frames", default=None)


@contextmanager
def review_frames():
    """Reuse up to 8 MP of fitted source pixels within one proof page."""
    token = _FRAMES.set({})
    try:
        yield
    finally:
        _FRAMES.reset(token)


def render_image(path: Path, node: GIRNode, ppi: float = EFFECT_PPI, *, press: bool = False) -> Image.Image:
    # A fractional pixel rounded down would undershoot the press minimum.
    pixels = math.ceil if press else round
    width = max(1, pixels(mm_to_px_float(node.w_mm, ppi)))
    height = max(1, pixels(mm_to_px_float(node.h_mm, ppi)))
    if Image.MAX_IMAGE_PIXELS and width * height > Image.MAX_IMAGE_PIXELS:
        raise GSLError(
            [Diagnostic("GSL-ASSET-004", "error", f"Image frame too large to rasterize ({width} x {height})",
                        node.source_span, node.id)],
            ExitCode.RESOURCE_ERROR,
        )
    cache = _FRAMES.get()
    key = (path, width, height, node.fit, node.crop_anchor)
    if cache is not None and key in cache:
        frame = cache[key].copy()
    else:
        with Image.open(path) as source:
            display = oriented_copy(source) or source
            frame = _crop_and_resize(display.convert("RGBA"), width, height, node.fit, node.crop_anchor)
        if cache is not None and width*height + sum(im.width*im.height for im in cache.values()) <= 8_000_000:
            # Opacity and filters can mutate the returned image.
            cache[key] = frame.copy()
    return _apply_image_adjustments(frame, node, ppi) if has_image_filters(node) else frame
