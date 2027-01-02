"""Interpret camera orientation before measuring or fitting JPEG and PNG assets."""
from pathlib import Path

from PIL import Image, ImageOps


def orientation(source: Image.Image) -> int:
    if source.format in ("JPEG", "PNG"):
        return source.getexif().get(274, 1)
    return 1


def display_size(source: Image.Image) -> tuple[int, int]:
    # Rotations and reflections across a diagonal exchange the axes.
    return source.size[::-1] if orientation(source) in (5, 6, 7, 8) else source.size


def oriented_copy(source: Image.Image) -> Image.Image | None:
    if orientation(source) in range(2, 9):
        return ImageOps.exif_transpose(source)
    return None


def oriented_asset(path: Path) -> Image.Image | None:
    """Return a detached image only when the original bytes need transforming."""
    with Image.open(path) as source:
        return oriented_copy(source)
