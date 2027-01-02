"""Industrial Press Imposition Engine for GSL v0.4 (`gsl impose`).

Supports:
  - Step-and-Repeat (N-Up) imposition onto standard press sheets (SRA3, A3, A4, or custom WxH mm)
  - Duplex front/back Step-and-Repeat with horizontal column mirroring and shop alignment tolerances
  - Saddle-Stitch booklet imposition (printer's spreads with automatic 4-page signature padding & creep compensation)
  - Press-room sheet marks: crop marks, registration targets, fold marks, and CMYK colour control bar
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from io import BytesIO
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Dict, List, Optional, Tuple

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import CMYKColor
from reportlab.pdfgen import canvas as rl_canvas

from .diagnostics import Diagnostic, ExitCode, GSLError
from .exporters.pdf_exporter import PageResources, _draw_crop_marks, draw_page
from .gir import GIRDocument, GIRPage
from .preflight import enforce_output
from .units import mm_to_pt

SHEET_PRESETS_MM: Dict[str, Tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "SRA3": (320.0, 450.0),
    "SRA3-LANDSCAPE": (450.0, 320.0),
    "A3-LANDSCAPE": (420.0, 297.0),
    "B2": (500.0, 707.0),
}


@dataclass(frozen=True)
class ImpositionSummary:
    mode: str
    sheet_mm: Tuple[float, float]
    sheets_generated: int
    items_per_sheet: int
    gutter_mm: float
    creep_mm: float
    duplex: bool
    output_path: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "mode": self.mode,
            "sheet_mm": list(self.sheet_mm),
            "sheets_generated": self.sheets_generated,
            "items_per_sheet": self.items_per_sheet,
            "gutter_mm": self.gutter_mm,
            "creep_mm": self.creep_mm,
            "duplex": self.duplex,
            "output_path": self.output_path,
        }


def resolve_sheet_size(sheet_spec: str) -> Tuple[float, float]:
    key = sheet_spec.strip().upper()
    if key in SHEET_PRESETS_MM:
        return SHEET_PRESETS_MM[key]
    match = re.fullmatch(r"(\d+(?:\.\d*)?|\.\d+)\s*(?:MM)?\s*X\s*(\d+(?:\.\d*)?|\.\d+)\s*(?:MM)?", key)
    if match:
        width, height = map(float, match.groups())
        if all(math.isfinite(v) and v > 0 for v in (width, height)):
            return width, height
    raise GSLError(
        [Diagnostic("GSL-IMP-001", "error", f"Unknown sheet size '{sheet_spec}'. Use SRA3, A3, A4, or WxH (e.g. 320x450).")],
        ExitCode.SYNTAX_OR_TYPE_ERROR,
    )


def _require_geometry(valid: bool, message: str) -> None:
    if not valid:
        raise GSLError([Diagnostic("GSL-IMP-005", "error", message)], ExitCode.SYNTAX_OR_TYPE_ERROR)


def _common_trim(pages: List[GIRPage]) -> Tuple[float, float]:
    first = pages[0].trim_box
    for page in pages:
        box = page.trim_box
        _require_geometry(all(math.isfinite(v) and v > 0 for v in (box.w_mm, box.h_mm))
                          and math.isfinite(page.bleed_mm) and page.bleed_mm >= 0,
                          f"Page '{page.id}' requires positive trim dimensions and nonnegative bleed")
        if not (math.isclose(box.w_mm, first.w_mm, abs_tol=1e-6)
                and math.isclose(box.h_mm, first.h_mm, abs_tol=1e-6)):
            raise GSLError([Diagnostic(
                "GSL-IMP-006", "error",
                f"Page '{page.id}' has trim {box.w_mm}x{box.h_mm}mm, expected "
                f"{first.w_mm}x{first.h_mm}mm to match '{pages[0].id}'",
                page.source_span, page.id)], ExitCode.SYNTAX_OR_TYPE_ERROR)
    return first.w_mm, first.h_mm


def _draw_registration_target(c: rl_canvas.Canvas, cx_pt: float, cy_pt: float) -> None:
    r = mm_to_pt(2.2)
    arm = mm_to_pt(3.6)
    c.saveState()
    c.setStrokeColor(CMYKColor(1, 1, 1, 1))
    c.setLineWidth(0.35)
    c.circle(cx_pt, cy_pt, r, stroke=1, fill=0)
    c.line(cx_pt - arm, cy_pt, cx_pt + arm, cy_pt)
    c.line(cx_pt, cy_pt - arm, cx_pt, cy_pt + arm)
    c.restoreState()


def _draw_cmyk_color_bar(c: rl_canvas.Canvas, sheet_w_mm: float, sheet_h_mm: float) -> None:
    swatches = [
        CMYKColor(1, 0, 0, 0),
        CMYKColor(0.5, 0, 0, 0),
        CMYKColor(0, 1, 0, 0),
        CMYKColor(0, 0.5, 0, 0),
        CMYKColor(0, 0, 1, 0),
        CMYKColor(0, 0, 0.5, 0),
        CMYKColor(0, 0, 0, 1),
        CMYKColor(0, 0, 0, 0.5),
        CMYKColor(1, 1, 0, 0),
        CMYKColor(1, 0, 1, 0),
        CMYKColor(0, 1, 1, 0),
        CMYKColor(0.6, 0.4, 0.4, 1.0),
    ]
    sw_mm = 6.0
    sh_mm = 4.0
    total_w = len(swatches) * sw_mm
    start_x = (sheet_w_mm - total_w) / 2.0
    y_mm = sheet_h_mm - 7.0

    c.saveState()
    for idx, col in enumerate(swatches):
        c.setFillColor(col)
        c.setStrokeColor(CMYKColor(0, 0, 0, 0.4))
        c.setLineWidth(0.2)
        c.rect(mm_to_pt(start_x + idx * sw_mm), mm_to_pt(y_mm), mm_to_pt(sw_mm), mm_to_pt(sh_mm), stroke=1, fill=1)
    c.restoreState()


def _save_sheets(c: rl_canvas.Canvas, out: Path, sides_data: List[PageResources]) -> None:
    """Bind ink, blend and transparency resources to each physical sheet side."""
    reader = PdfReader(BytesIO(c.getpdfdata()))
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    writer.pdf_header = reader.pdf_header
    for page, resources in zip(writer.pages, sides_data, strict=True):
        resources.attach(writer, page)
    # Stage beside the destination so a failed write leaves prior sheets intact.
    with TemporaryDirectory(dir=out.parent) as stage:
        candidate = Path(stage) / "sheets.pdf"
        with candidate.open("wb") as stream:
            writer.write(stream)
        candidate.replace(out)


def _draw_page_clipped(
    c: rl_canvas.Canvas,
    gir: GIRDocument,
    page: GIRPage,
    trim_x_pt: float,
    trim_y_pt: float,
    bleed_mm: float,
    font_policy: str,
    resources: PageResources,
    *,
    spine_x_pt: Optional[float] = None,
    shift_x_pt: float = 0.0,
) -> None:
    trim_w_pt = mm_to_pt(page.trim_box.w_mm)
    trim_h_pt = mm_to_pt(page.trim_box.h_mm)
    bleed_pt = mm_to_pt(bleed_mm)

    c.saveState()
    p = c.beginPath()
    left = trim_x_pt - bleed_pt
    right = trim_x_pt + trim_w_pt + bleed_pt
    if spine_x_pt is not None:
        # The fold and trim stay fixed while creep shifts the artwork.
        if trim_x_pt < spine_x_pt:
            right = spine_x_pt
        else:
            left = spine_x_pt
    p.rect(left, trim_y_pt - bleed_pt, right - left, trim_h_pt + 2 * bleed_pt)
    c.clipPath(p, stroke=0, fill=0)

    trim_top_y = trim_y_pt + trim_h_pt
    draw_page(c, gir, page, trim_x_pt + shift_x_pt, trim_top_y, font_policy, resources)
    c.restoreState()


def impose_step_and_repeat(
    gir: GIRDocument,
    out_path: str | Path,
    sheet: str = "SRA3",
    gutter_mm: float = 6.0,
    margin_mm: float = 12.0,
    page_index: int = 0,
    color_bar: bool = True,
    duplex: bool = False,
    back_offset_x_mm: float = 0.0,
    back_offset_y_mm: float = 0.0,
    *, strict: bool = False,
) -> ImpositionSummary:
    """Tile a GSL page N-up onto a press sheet; when duplex=True, emits mirrored BACK sheet using page[1]."""
    sheet_w, sheet_h = resolve_sheet_size(sheet)
    front_page = gir.page_at(page_index)
    back_page = gir.pages[page_index + 1] if (duplex and len(gir.pages) > page_index + 1) else None
    if duplex and back_page is None:
        raise GSLError(
            [Diagnostic("GSL-IMP-004", "error", "Duplex imposition requires at least 2 pages (front and back) in the GSL document")],
            ExitCode.SYNTAX_OR_TYPE_ERROR,
        )

    selected = [front_page] if back_page is None else [front_page, back_page]
    item_w, item_h = _common_trim(selected)
    _require_geometry(all(math.isfinite(v) and v >= 0 for v in (margin_mm, gutter_mm)),
                      "Margin and gutter must be finite and nonnegative")

    usable_w = sheet_w - 2 * margin_mm
    usable_h = sheet_h - 2 * margin_mm - (8.0 if color_bar else 0.0)

    cols = max(0, int(math.floor((usable_w + gutter_mm) / (item_w + gutter_mm))))
    rows = max(0, int(math.floor((usable_h + gutter_mm) / (item_h + gutter_mm))))
    if cols == 0 or rows == 0:
        raise GSLError(
            [Diagnostic("GSL-IMP-002", "error", f"Page {item_w}x{item_h}mm does not fit on {sheet_w}x{sheet_h}mm sheet")],
            ExitCode.SYNTAX_OR_TYPE_ERROR,
        )

    grid_w = cols * item_w + (cols - 1) * gutter_mm
    grid_h = rows * item_h + (rows - 1) * gutter_mm
    start_x = (sheet_w - grid_w) / 2.0
    start_y = (sheet_h - grid_h - (6.0 if color_bar else 0.0)) / 2.0

    if duplex:
        _require_geometry(0 <= start_x + back_offset_x_mm <= sheet_w - grid_w
                          and 0 <= start_y + back_offset_y_mm <= sheet_h - grid_h,
                          "Duplex offsets must keep the back trim grid on the sheet")
    enforce_output(replace(gir, pages=selected), strict=strict)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    press_prof = gir.outputs.get("press") or next(iter(gir.outputs.values()), None)
    font_policy = press_prof.font_policy if press_prof else "allow-fallback"

    sides_data: List[PageResources] = []
    c = rl_canvas.Canvas(str(out), pdfVersion=(1, 4), pagesize=(mm_to_pt(sheet_w), mm_to_pt(sheet_h)))
    c.setTitle(f"{gir.id} — {cols}x{rows} ({cols*rows}-up) on {sheet}")
    c.setAuthor("GSL Imposition Engine v0.4")

    sides = [("FRONT", front_page, 0.0, 0.0, False)]
    if duplex and back_page is not None:
        sides.append(("BACK", back_page, back_offset_x_mm, back_offset_y_mm, True))

    for side_label, pg, off_x, off_y, mirror_cols in sides:
        sides_data.append(PageResources())
        bleed = min(pg.bleed_mm, gutter_mm / 2.0)
        for r in range(rows):
            for col in range(cols):
                target_col = (cols - 1 - col) if mirror_cols else col
                tx_mm = start_x + target_col * (item_w + gutter_mm) + off_x
                ty_mm = start_y + r * (item_h + gutter_mm) + off_y
                tx_pt = mm_to_pt(tx_mm)
                ty_pt = mm_to_pt(ty_mm)
                _draw_page_clipped(c, gir, pg, tx_pt, ty_pt, bleed, font_policy, sides_data[-1])
                _draw_crop_marks(c, tx_pt, ty_pt, mm_to_pt(item_w), mm_to_pt(item_h))

        _draw_registration_target(c, mm_to_pt(6.0), mm_to_pt(sheet_h / 2.0))
        _draw_registration_target(c, mm_to_pt(sheet_w - 6.0), mm_to_pt(sheet_h / 2.0))
        _draw_registration_target(c, mm_to_pt(sheet_w / 2.0), mm_to_pt(6.0))
        if color_bar:
            _draw_cmyk_color_bar(c, sheet_w, sheet_h)

        c.saveState()
        c.setFillColor(CMYKColor(0, 0, 0, 1))
        c.setFont("Helvetica", 7)
        offset_note = f" | Duplex Shift: ({off_x:+.2f}, {off_y:+.2f})mm" if mirror_cols else ""
        c.drawString(
            mm_to_pt(10.0),
            mm_to_pt(4.5),
            f"GSL v0.4 Step-and-Repeat [{side_label}] | Job: {gir.id} | {item_w:.1f}x{item_h:.1f}mm | {cols}x{rows} = {cols*rows}-Up",
        )
        c.drawRightString(
            mm_to_pt(sheet_w - 10.0),
            mm_to_pt(4.5),
            f"Sheet: {sheet_w:.0f}x{sheet_h:.0f}mm{offset_note}",
        )
        c.restoreState()
        c.showPage()

    _save_sheets(c, out, sides_data)

    return ImpositionSummary(
        mode="step-and-repeat",
        sheet_mm=(sheet_w, sheet_h),
        sheets_generated=len(sides),
        items_per_sheet=cols * rows,
        gutter_mm=gutter_mm,
        creep_mm=0.0,
        duplex=duplex,
        output_path=str(out),
    )


def compute_saddle_stitch_spreads(num_pages: int) -> List[Tuple[Optional[int], Optional[int]]]:
    padded = ((max(1, num_pages) + 3) // 4) * 4
    spreads: List[Tuple[Optional[int], Optional[int]]] = []
    num_sheets = padded // 4
    for s in range(num_sheets):
        f_left = padded - 1 - 2 * s
        f_right = 2 * s
        b_left = 2 * s + 1
        b_right = padded - 2 - 2 * s
        spreads.append((f_left if f_left < num_pages else None, f_right if f_right < num_pages else None))
        spreads.append((b_left if b_left < num_pages else None, b_right if b_right < num_pages else None))
    return spreads


def impose_saddle_stitch(
    gir: GIRDocument,
    out_path: str | Path,
    sheet: str = "SRA3-LANDSCAPE",
    creep_per_sheet_mm: float = 0.0,
    color_bar: bool = True,
    *, strict: bool = False,
) -> ImpositionSummary:
    sheet_w, sheet_h = resolve_sheet_size(sheet)
    gir.page_at(0)
    pw, ph = _common_trim(gir.pages)
    inner_sheet = (len(gir.pages) - 1) // 4
    _require_geometry(math.isfinite(creep_per_sheet_mm) and abs(creep_per_sheet_mm) * inner_sheet < pw,
                      "Creep must be finite and the total shift smaller than the page width")
    spread_w = pw * 2.0
    if spread_w > sheet_w or ph > sheet_h:
        raise GSLError(
            [Diagnostic("GSL-IMP-003", "error", f"2-up spread ({spread_w}x{ph}mm) exceeds sheet ({sheet_w}x{sheet_h}mm)")],
            ExitCode.SYNTAX_OR_TYPE_ERROR,
        )

    enforce_output(gir, strict=strict)
    spreads = compute_saddle_stitch_spreads(len(gir.pages))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    press_prof = gir.outputs.get("press") or next(iter(gir.outputs.values()), None)
    font_policy = press_prof.font_policy if press_prof else "allow-fallback"

    sides_data: List[PageResources] = []
    c = rl_canvas.Canvas(str(out), pdfVersion=(1, 4), pagesize=(mm_to_pt(sheet_w), mm_to_pt(sheet_h)))
    c.setTitle(f"{gir.id} — Saddle-Stitch Imposition")
    c.setAuthor("GSL Imposition Engine v0.4")

    base_left_x = (sheet_w - spread_w) / 2.0
    base_y = (sheet_h - ph) / 2.0

    for sp_idx, (left_idx, right_idx) in enumerate(spreads):
        sides_data.append(PageResources())
        sheet_num = sp_idx // 2
        side = "FRONT" if sp_idx % 2 == 0 else "BACK"
        creep_shift = sheet_num * creep_per_sheet_mm

        spine_x = mm_to_pt(sheet_w / 2)
        for index, origin, shift in ((left_idx, mm_to_pt(base_left_x), creep_shift),
                                     (right_idx, spine_x, -creep_shift)):
            if index is not None:
                pg = gir.pages[index]
                _draw_page_clipped(c, gir, pg, origin, mm_to_pt(base_y), pg.bleed_mm,
                                   font_policy, sides_data[-1], spine_x_pt=spine_x,
                                   shift_x_pt=mm_to_pt(shift))

        _draw_crop_marks(c, mm_to_pt(base_left_x), mm_to_pt(base_y), mm_to_pt(spread_w), mm_to_pt(ph))
        c.saveState()
        c.setStrokeColor(CMYKColor(0, 0, 0, 1))
        c.setDash(2, 2)
        c.setLineWidth(0.35)
        c.line(spine_x, mm_to_pt(base_y - 6.0), spine_x, mm_to_pt(base_y - 1.5))
        c.line(spine_x, mm_to_pt(base_y + ph + 1.5), spine_x, mm_to_pt(base_y + ph + 6.0))
        c.restoreState()

        _draw_registration_target(c, mm_to_pt(6.0), mm_to_pt(sheet_h / 2.0))
        _draw_registration_target(c, mm_to_pt(sheet_w - 6.0), mm_to_pt(sheet_h / 2.0))
        if color_bar:
            _draw_cmyk_color_bar(c, sheet_w, sheet_h)

        c.saveState()
        c.setFillColor(CMYKColor(0, 0, 0, 1))
        c.setFont("Helvetica", 7)
        l_lbl = f"p.{left_idx + 1}" if left_idx is not None else "BLANK"
        r_lbl = f"p.{right_idx + 1}" if right_idx is not None else "BLANK"
        c.drawString(
            mm_to_pt(10.0),
            mm_to_pt(4.5),
            f"GSL v0.4 Saddle-Stitch | Sheet {sheet_num + 1} {side} ({l_lbl} | {r_lbl}) | Creep: {creep_shift:.2f}mm",
        )
        c.restoreState()
        c.showPage()

    _save_sheets(c, out, sides_data)
    return ImpositionSummary(
        mode="saddle-stitch",
        sheet_mm=(sheet_w, sheet_h),
        sheets_generated=len(spreads),
        items_per_sheet=2,
        gutter_mm=0.0,
        creep_mm=creep_per_sheet_mm,
        duplex=True,
        output_path=str(out),
    )
