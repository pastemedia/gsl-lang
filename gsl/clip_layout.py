"""Verify proposed frame moves against the actual vector aperture of a mask."""
from functools import lru_cache

import numpy as np
import pathops

from .display import node_frames
from .exporters.raster_exporter import page_image
from .vector import commands
from .visual import _isolated_page


@lru_cache(maxsize=32)
def _aperture(data):
    path = pathops.Path()
    operations = {"M": path.moveTo, "L": path.lineTo, "C": path.cubicTo, "Z": path.close}
    for op, values in commands(data):
        operations[op](*values)
    return path


def contains_frame(data, points):
    # A corner-only test misses notches and holes. Check the difference
    # between the transformed quadrilateral and the complete clip outline.
    shape = pathops.Path()
    shape.moveTo(points[0].real, points[0].imag)
    for index in (1, 3, 2):
        shape.lineTo(points[index].real, points[index].imag)
    shape.close()
    try:
        return not len(pathops.op(shape, _aperture(data), pathops.PathOp.DIFFERENCE))
    except pathops.PathOpsError:
        return False


def inspect_label(page, target, base_dir, ppi, parents):
    def ink(omit):
        isolated = _isolated_page(page, target, omit_clips=omit)
        proof = page_image(isolated, base_dir, ppi, transparent=True)
        return np.asarray(proof.getchannel("A"))

    full = ink(True)
    actual = ink(False)
    lost = int(((full >= 32) & (actual < 16)).sum())
    if not lost:
        return 0, None
    # Use the painted glyph bounds, since a left-aligned line may occupy
    # only part of its frame. Map page pixels into the parent's local axes.
    y, x = np.nonzero(full >= 32)
    center = complex(x.min() + x.max() + 1, y.min() + y.max() + 1) * (12.7 / ppi)
    for group in parents:
        _, origin, axis = next(node_frames([group]))
        center = (center - origin) / axis
    return lost, center


def nearby_moves(box, parents, ink_center=None):
    """Try short translations and centered positions in each ancestor aperture."""
    origin, axis = 0j, 1 + 0j
    center = complex(box.left + box.right, box.top + box.bottom) / 2
    moves = set()
    for group in reversed(parents):
        if group.clip_d:
            left, top, right, bottom = _aperture(group.clip_d).bounds
            if ink_center is not None:
                middle = complex(left + right, top + bottom) / 2
                move = (middle - origin) / axis - ink_center
                yield move.real, move.imag
                ink_center = None
            # Express aperture samples back in the immediate parent's axes.
            for ix in range(1, 10):
                for iy in range(1, 10):
                    sample = complex(left + ix * (right - left) / 10, top + iy * (bottom - top) / 10)
                    move = (sample - origin) / axis - center
                    moves.update(((move.real, move.imag), (move.real, 0.), (0., move.imag)))
        _, offset, rotation = next(node_frames([group]))
        origin, axis = offset + rotation * origin, rotation * axis
    yield from sorted(moves, key=lambda d: (abs(d[0]) + abs(d[1]), abs(d[0]), d))
