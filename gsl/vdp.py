"""Variable-Data Printing (VDP) batch engine for GSL v0.2 (`gsl batch`).

Compiles a parameterized .gsl template against a CSV or JSON dataset into a
multi-page print-ready PDF (or merged GIR), preserving exact trim/bleed boxes and CMYK.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, List, Tuple

from .diagnostics import Diagnostic, ExitCode, GSLError
from .exporters.pdf_exporter import export_pdf
from .gir import GIRDocument, GIRPage
from .parser import parse_file
from .semantics import SemanticCompiler


def load_vdp_records(data_path: str | Path) -> List[Dict[str, str]]:
    p = Path(data_path).resolve()
    if not p.exists():
        raise GSLError([Diagnostic("GSL-VDP-001", "error", f"VDP data file not found: {data_path}")], ExitCode.RESOURCE_ERROR)
    if p.suffix.lower() == ".json":
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise GSLError([Diagnostic("GSL-VDP-002", "error", "VDP JSON must be a list of objects")], ExitCode.SYNTAX_OR_TYPE_ERROR)
        return [{str(k): str(v) for k, v in row.items()} for row in raw]
    with p.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        return [{str(k): str(v or "") for k, v in row.items()} for row in reader]


def compile_vdp_batch(
    template_gsl_path: str | Path,
    records: List[Dict[str, str]],
) -> GIRDocument:
    """Compile N records against a single GSL template into one multi-page GIRDocument."""
    if not records:
        raise GSLError([Diagnostic("GSL-VDP-003", "error", "VDP dataset contains zero records")], ExitCode.RESOURCE_ERROR)

    tpl_path = Path(template_gsl_path).resolve()
    raw_src = tpl_path.read_text(encoding="utf-8")
    mod = parse_file(tpl_path)

    merged_pages: List[GIRPage] = []
    base_gir: GIRDocument | None = None

    for idx, rec in enumerate(records, start=1):
        comp = SemanticCompiler(base_dir=tpl_path.parent, variables=rec)
        gir = comp.compile(mod, raw_source=raw_src)
        if base_gir is None:
            base_gir = gir
        for p in gir.pages:
            p.id = f"{p.id}_rec{idx}"
            merged_pages.append(p)

    assert base_gir is not None
    base_gir.pages = merged_pages
    return base_gir


def run_vdp_batch_pdf(
    template_gsl_path: str | Path,
    data_path: str | Path,
    out_pdf_path: str | Path,
    include_bleed: bool = True,
    crop_marks: bool | None = None,
) -> Tuple[Path, int]:
    records = load_vdp_records(data_path)
    gir = compile_vdp_batch(template_gsl_path, records)
    out = export_pdf(gir, out_pdf_path, include_bleed=include_bleed, crop_marks=crop_marks)
    return out, len(gir.pages)
