"""Time sampling and animated GIF output from a single source snapshot."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from .ast_nodes import NumberValue
from .diagnostics import Diagnostic, GSLError
from .units import LENGTH_UNITS, Length, page_pixel_dimensions


def tween(expr, seconds, fail):
    if len(expr.args) != 4 or not all(isinstance(v, NumberValue) for v in expr.args):
        fail(expr, "Expected tween(from, to, start, end) with numeric arguments")
    a, b, start, end = expr.args
    if start.unit or end.unit or not 0 <= start.value < end.value or not math.isfinite(end.value):
        fail(expr, "Expected increasing nonnegative times in seconds")
    if a.unit in LENGTH_UNITS and b.unit in LENGTH_UNITS:
        x, y = (Length.from_value(v.raw, v.unit).mm for v in (a,b))
        unit = "mm"
    elif a.unit == b.unit:
        x, y, unit = a.value, b.value, a.unit
    else:
        fail(expr, "Incompatible tween units")
    progress = min(1., max(0., (seconds - start.value) / (end.value - start.value)))
    result = x + progress * (y - x)
    if not math.isfinite(result):
        fail(expr, "Invalid tween result")
    return NumberValue(result, str(result), unit, expr.span)


def animate(project, out_path, duration, fps=12, ppi=96, page_index=0):
    from .exporters.raster_exporter import render_raster
    from .preflight import validate_resolution
    validate_resolution(ppi)
    if not (math.isfinite(duration) and duration > 0 and isinstance(fps, int)
            and 1 <= fps <= 100 and duration * fps <= 1200):
        raise GSLError([Diagnostic("GSL-TIME-001", "error", "Expected positive duration, 1–100 fps and at most 1200 frames")])
    count = math.ceil(duration * fps)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames, delays = [], []
    with TemporaryDirectory(dir=out.parent) as work:
        for index in range(count):
            gir = project.at_time(index / fps).gir
            box = gir.page_at(page_index).trim_box
            size = page_pixel_dimensions(box.w_mm, box.h_mm, ppi)
            if (frames and size != frames[0].size) or size[0] * size[1] * count > 100_000_000:
                raise GSLError([Diagnostic("GSL-TIME-002", "error", "GIF requires a fixed canvas and at most 100 million total pixels")])
            path = Path(work) / "frame.png"
            render_raster(gir, path, fmt="png", ppi=ppi, page_index=page_index)
            with Image.open(path) as frame:
                frames.append(frame.convert("RGB"))
            delays.append(10 * (round((index+1)*100/fps) - round(index*100/fps)))
        candidate = Path(work) / "animation.gif"
        frames[0].save(candidate, save_all=True, append_images=frames[1:], duration=delays, loop=0)
        candidate.replace(out)
    return out
