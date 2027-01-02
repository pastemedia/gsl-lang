"""CMYK & Spot Separation Plate Renderer and Total Ink Coverage (TAC) Analyzer for GSL v0.3."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import subprocess
import tempfile
from pathlib import Path
from typing import Dict

import numpy as np
from PIL import Image

from .gir import GIRDocument
from .display import display_list
from .diagnostics import Diagnostic, GSLError, ExitCode
from .exporters.pdf_exporter import export_pdf
from .preflight import run_preflight, validate_resolution


@dataclass
class SeparationReport:
    document_id: str
    page_id: str
    ppi: float
    plates: Dict[str, Dict[str, object]] = field(default_factory=dict)
    max_tac_percent: float = 0.0
    tac_exceeded_pixels: int = 0
    tac_limit_percent: float = 300.0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "document_id": self.document_id,
            "page_id": self.page_id,
            "ppi": self.ppi,
            "max_tac_percent": round(self.max_tac_percent, 2),
            "tac_limit_percent": self.tac_limit_percent,
            "tac_exceeded_pixels": self.tac_exceeded_pixels,
            "plates": self.plates,
            "warnings": self.warnings,
        }


def _plates(gir, page, ppi):
    """Separate the same print PDF consumed by a RIP, including technical inks."""
    process = {"Cyan": "C", "Magenta": "M", "Yellow": "Y", "Black": "K"}
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        export_pdf(replace(gir, pages=[page]), root / "art.pdf", crop_marks=False)
        try:
            subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=tiffsep",
                            f"-r{ppi:g}", "-sOutputFile=plate.tif", "art.pdf"],
                           cwd=root, capture_output=True, check=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            raise GSLError([Diagnostic("GSL-SEP-001", "error",
                "Separation failed. Check Ghostscript with tiffsep support and the print PDF.")],
                ExitCode.RESOURCE_ERROR) from exc
        planes = {}
        for path in sorted(root.glob("plate(*).tif")):
            name = path.name[6:-5]
            key = process.get(name, name)
            if key in planes:
                raise GSLError([Diagnostic("GSL-SEP-002", "error", f"Ambiguous plate name {key}")])
            with Image.open(path) as image:
                planes[key] = 1 - np.asarray(image.convert("L"), dtype=np.float32) / 255
        if not set(process.values()).issubset(planes):
            raise GSLError([Diagnostic("GSL-SEP-003", "error", "Missing process plates")])
        return planes


def generate_separations(
    gir: GIRDocument,
    out_dir: str | Path,
    page_index: int = 0,
    ppi: float = 150.0,
    tac_limit: float = 300.0,
) -> SeparationReport:
    """Render per-plate C, M, Y, K and named Spot/Technical separation PNGs plus a TAC ink-limit heatmap."""
    page = gir.page_at(page_index)
    validate_resolution(ppi)
    preflight = run_preflight(replace(gir, pages=[page]))
    missing = [item for item in preflight.errors if item.code in ("GSL-PRE-010", "GSL-PRE-012")]
    if missing:
        raise GSLError(missing, ExitCode.RESOURCE_ERROR)
    pending = [node for layer in display_list(page) for node in layer.nodes]
    while pending:
        node = pending.pop()
        if node.kind not in {"rect", "line", "ellipse", "circle", "group", "path", "image",
                             "text", "barcode", "qrcode"}:
            raise GSLError([Diagnostic("GSL-SEP-004", "error", f"Unsupported separation geometry {node.kind}",
                                       node.source_span, node.id)], ExitCode.UNSUPPORTED_OUTPUT)
        pending.extend(node.children)
    planes = _plates(gir, page, ppi)
    ph, pw = planes["K"].shape
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = SeparationReport(document_id=gir.id, page_id=page.id, ppi=ppi, tac_limit_percent=tac_limit)

    report.warnings = [item.format_human() for item in preflight.warnings]
    for plate_name, arr in planes.items():
        safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in plate_name)
        plate_path = out / f"plate_{safe_name}.png"
        # Film positive style: 0% ink = white (255), 100% ink = black (0)
        img_u8 = np.rint((1.0 - arr) * 255.0).astype(np.uint8)
        Image.fromarray(img_u8, mode="L").save(plate_path)
        report.plates[plate_name] = {
            "file": str(plate_path),
            "average_coverage_percent": round(float(arr.mean() * 100.0), 2),
            "max_coverage_percent": round(float(arr.max() * 100.0), 2),
        }

    # Total Ink Coverage (TAC) across CMYK process plates
    tac = (planes["C"] + planes["M"] + planes["Y"] + planes["K"]) * 100.0
    report.max_tac_percent = float(tac.max()) if tac.size else 0.0
    exceeded = tac > tac_limit
    report.tac_exceeded_pixels = int(exceeded.sum())

    # Emit visual TAC heatmap (green <= 240%, yellow 240-300%, red > tac_limit)
    heat = np.zeros((ph, pw, 3), dtype=np.uint8)
    heat[:, :] = [245, 247, 250]
    low = (tac > 1.0) & (tac <= 240.0)
    mid = (tac > 240.0) & (tac <= tac_limit)
    heat[low] = [34, 197, 94]
    heat[mid] = [245, 158, 11]
    heat[exceeded] = [239, 68, 68]
    Image.fromarray(heat, mode="RGB").save(out / "tac_heatmap.png")

    return report
