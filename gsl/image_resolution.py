"""Source image measurements shared by compilation and print preflight."""
from pathlib import Path

from PIL import Image

from .gir import GIRNode
from .image_orientation import display_size

DEFAULT_PRESS_PPI = 250.0


def source_size(path: Path, *, decode: bool = False) -> tuple[int, int]:
    with Image.open(path) as source:
        if decode:
            # A valid header alone does not guarantee the pixels can be read.
            source.load()
        return display_size(source)


def effective_ppi(node: GIRNode, size: tuple[int, int]) -> float | None:
    if node.w_mm <= 0 or node.h_mm <= 0:
        return None
    x = size[0] / (node.w_mm / 25.4)
    y = size[1] / (node.h_mm / 25.4)
    # Contain scales to the tighter axis. Cover and fill use the lower density.
    return max(x, y) if node.fit == "contain" else min(x, y)
