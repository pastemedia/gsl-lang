"""CMYK & Spot Separation Plate Renderer and Total Ink Coverage (TAC) Analyzer for GSL v0.3."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image, ImageDraw

from .gir import GIRDocument, GIRNode
from .units import mm_to_px_float, page_pixel_dimensions


@dataclass
class SeparationReport:
    document_id: str
    page_id: str
    ppi: float
    plates: Dict[str, Dict[str, object]] = field(default_factory=dict)
    max_tac_percent: float = 0.0
    tac_exceeded_pixels: int = 0
    tac_limit_percent: float = 300.0

    def to_dict(self) -> Dict[str, object]:
        return {
            "document_id": self.document_id,
            "page_id": self.page_id,
            "ppi": self.ppi,
            "max_tac_percent": round(self.max_tac_percent, 2),
            "tac_limit_percent": self.tac_limit_percent,
            "tac_exceeded_pixels": self.tac_exceeded_pixels,
            "plates": self.plates,
        }


def _color_to_cmyk_01(col) -> Tuple[float, float, float, float]:
    if col is None or col.is_none:
        return (0.0, 0.0, 0.0, 0.0)
    if col.space == "cmyk":
        return tuple(v / 100.0 for v in col.channels)  # type: ignore[return-value]
    if col.space == "spot":
        return (0.0, 0.0, 0.0, 0.0)
    r, g, b = (v / 255.0 for v in col.to_rgb_tuple())
    k = 1.0 - max(r, g, b)
    if k >= 1.0 - 1e-6:
        return (0.0, 0.0, 0.0, 1.0)
    c = (1.0 - r - k) / (1.0 - k)
    m = (1.0 - g - k) / (1.0 - k)
    y = (1.0 - b - k) / (1.0 - k)
    return (c, m, y, k)


def generate_separations(
    gir: GIRDocument,
    out_dir: str | Path,
    page_index: int = 0,
    ppi: float = 150.0,
    tac_limit: float = 300.0,
) -> SeparationReport:
    """Render per-plate C, M, Y, K and named Spot/Technical separation PNGs plus a TAC ink-limit heatmap."""
    page = gir.pages[page_index]
    box = page.bleed_box
    pw, ph = page_pixel_dimensions(box.w_mm, box.h_mm, ppi)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # Channel planes stored as float32 ink density [0.0, 1.0]
    planes: Dict[str, np.ndarray] = {
        "C": np.zeros((ph, pw), dtype=np.float32),
        "M": np.zeros((ph, pw), dtype=np.float32),
        "Y": np.zeros((ph, pw), dtype=np.float32),
        "K": np.zeros((ph, pw), dtype=np.float32),
    }

    def ensure_spot(name: str) -> None:
        if name not in planes:
            planes[name] = np.zeros((ph, pw), dtype=np.float32)

    def tx(mm_val: float) -> float:
        return mm_to_px_float(mm_val - box.x_mm, ppi)

    def ty(mm_val: float) -> float:
        return mm_to_px_float(mm_val - box.y_mm, ppi)

    def paint_mask(mask_img: Image.Image, col, overprint: bool, plate_override: str | None) -> None:
        if col is None or col.is_none:
            return
        m_arr = np.asarray(mask_img, dtype=np.float32) / 255.0
        cov = m_arr > 0.01
        if not np.any(cov):
            return

        if plate_override and plate_override in gir.plates:
            ink_name = gir.plates[plate_override].ink_name
            ensure_spot(ink_name)
            planes[ink_name] = np.maximum(planes[ink_name], m_arr)
            return

        if col.space == "spot" and col.ink_name:
            ensure_spot(col.ink_name)
            planes[col.ink_name] = np.maximum(planes[col.ink_name], m_arr * col.tint)
            return

        c, m, y, k = _color_to_cmyk_01(col)
        for ch_name, val in (("C", c), ("M", m), ("Y", y), ("K", k)):
            if overprint:
                planes[ch_name] = np.clip(planes[ch_name] + m_arr * val, 0.0, 1.0)
            else:
                planes[ch_name] = planes[ch_name] * (1.0 - m_arr) + m_arr * val

    def rasterize_node(node: GIRNode) -> None:
        if not node.visible:
            return
        if node.kind == "rect":
            if node.fill and not node.fill.is_none:
                msk = Image.new("L", (pw, ph), 0)
                ImageDraw.Draw(msk).rectangle([tx(node.x_mm), ty(node.y_mm), tx(node.x_mm + node.w_mm), ty(node.y_mm + node.h_mm)], fill=255)
                paint_mask(msk, node.fill, node.overprint, node.plate)
            if node.stroke and not node.stroke.is_none:
                msk = Image.new("L", (pw, ph), 0)
                sw = max(1, int(round(mm_to_px_float(node.stroke_width_mm, ppi))))
                ImageDraw.Draw(msk).rectangle([tx(node.x_mm), ty(node.y_mm), tx(node.x_mm + node.w_mm), ty(node.y_mm + node.h_mm)], outline=255, width=sw)
                paint_mask(msk, node.stroke, node.overprint, node.plate)
        elif node.kind == "circle":
            cx, cy = tx(node.x_mm), ty(node.y_mm)
            r = mm_to_px_float(node.radius_mm, ppi)
            if node.fill and not node.fill.is_none:
                msk = Image.new("L", (pw, ph), 0)
                ImageDraw.Draw(msk).ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
                paint_mask(msk, node.fill, node.overprint, node.plate)
        elif node.kind == "group":
            for ch in node.children:
                rasterize_node(ch)

    for layer in page.layers:
        if not layer.visible:
            continue
        for node in layer.nodes:
            rasterize_node(node)

    report = SeparationReport(document_id=gir.id, page_id=page.id, ppi=ppi, tac_limit_percent=tac_limit)

    for plate_name, arr in planes.items():
        safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in plate_name)
        plate_path = out / f"plate_{safe_name}.png"
        # Film positive style: 0% ink = white (255), 100% ink = black (0)
        img_u8 = np.clip((1.0 - arr) * 255.0, 0, 255).astype(np.uint8)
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
