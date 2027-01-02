"""Image placement in top-left frame coordinates, independent of output units."""


def alignment(anchor: str) -> tuple[float, float]:
    if anchor.endswith("%"):
        fraction = float(anchor[:-1]) / 100
        if not 0 <= fraction <= 1:
            raise ValueError("Invalid crop percentage")
        return fraction, fraction
    parts = anchor.split("-")
    x = 0 if "left" in parts else 1 if "right" in parts else 0.5
    y = 0 if "top" in parts else 1 if "bottom" in parts else 0.5
    return x, y


def placement(source: tuple[int, int], width: float, height: float, fit: str, anchor: str):
    if fit == "fill":
        return 0, 0, width, height
    sw, sh = source
    scale = (max if fit == "cover" else min)(width / sw, height / sh)
    w, h = sw * scale, sh * scale
    ax, ay = alignment(anchor)
    return (width - w) * ax, (height - h) * ay, w, h


def anchor_interval(size, frame, subjects, axis, inset=0.):
    """Cover alignment range that keeps every subject inside the inset frame."""
    if size <= frame or not subjects:
        return 0., 1.
    start = min(s["box"][axis] for s in subjects)
    end = max(s["box"][axis+2] for s in subjects)
    travel = size-frame
    return max(0., (end*size-frame+inset)/travel), min(1., (start*size-inset)/travel)


def svg_aspect_ratio(fit: str, anchor: str) -> str:
    if fit == "fill":
        return "none"
    ax, ay = alignment(anchor)
    names = {0: "Min", 0.5: "Mid", 1: "Max"}
    mode = "slice" if fit == "cover" else "meet"
    return f"x{names[ax]}Y{names[ay]} {mode}"
