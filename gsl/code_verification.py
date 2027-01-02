"""Decode saved raster pixels and match each visible symbol to a distinct result."""

from __future__ import annotations

import cmath
import math
from pathlib import Path
from typing import Iterator

from PIL import Image

from .diagnostics import Diagnostic, ExitCode, GSLError
from .gir import GIRBox, GIRNode, GIRPage


def _symbols(page: GIRPage) -> Iterator[tuple[GIRNode, complex, complex]]:
    """Return node, centre in page mm and unit vector along its local x-axis."""
    def walk(node: GIRNode, origin: complex, axis: complex):
        if not node.visible:
            return
        anchor = origin + axis * complex(node.x_mm, node.y_mm)
        rotated = axis * cmath.rect(1, math.radians(node.rotate_deg))
        if node.kind == "group":
            for child in node.children:
                yield from walk(child, anchor, rotated)
        elif node.kind in ("qrcode", "barcode"):
            yield node, anchor + axis * complex(node.w_mm, node.h_mm) / 2, rotated

    for layer in page.layers:
        if layer.visible:
            for node in layer.nodes:
                yield from walk(node, 0j, 1 + 0j)


def verify_raster_codes(path: Path, page: GIRPage, box: GIRBox, ppi: float) -> None:
    expected = list(_symbols(page))
    if not expected:
        return
    try:
        import zxingcpp as scanner
    except ImportError as exc:
        raise GSLError([Diagnostic("GSL-SCAN-001", "error",
            "Scanner unavailable. Install with pip install 'gsl-lang[scan]'.")],
            ExitCode.RESOURCE_ERROR) from exc

    formats = {"qrcode": scanner.BarcodeFormat.QRCode, "barcode": scanner.BarcodeFormat.Code128}
    try:
        with Image.open(path) as image:
            results = scanner.read_barcodes(image.convert("RGB"))
    except (OSError, RuntimeError, ValueError) as exc:
        raise GSLError([Diagnostic("GSL-SCAN-002", "error", f"Cannot scan raster output. {exc}")],
                       ExitCode.RESOURCE_ERROR) from exc

    found = []
    for result in results:
        pos = result.position
        corners = (pos.top_left, pos.top_right, pos.bottom_left, pos.bottom_right)
        pixel = sum(complex(p.x, p.y) for p in corners) / 4
        centre = complex(box.x_mm, box.y_mm) + pixel * (25.4 / ppi)
        found.append((result.format, result.bytes, centre))

    errors = []
    for node, centre, axis in expected:
        matches = []
        for index, (fmt, data, point) in enumerate(found):
            if fmt != formats[node.kind] or data != node.code_value.encode("utf-8"):
                continue
            local = (point - centre) / axis
            if abs(local.real) <= node.w_mm / 2 and abs(local.imag) <= node.h_mm / 2:
                matches.append((abs(local), index))
        if matches:
            found.pop(min(matches)[1])
        else:
            errors.append(Diagnostic("GSL-SCAN-003", "error",
                f"Could not decode the expected {formats[node.kind]} in '{node.id}'. "
                "Check resolution, contrast, clipping and overlapping artwork.", node.source_span, node.id))
    if errors:
        raise GSLError(errors, ExitCode.PREFLIGHT_FAILURE)
