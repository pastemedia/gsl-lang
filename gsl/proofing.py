"""ICC Colour Proofing & Press Gamut Simulation for GSL v0.5 (`gsl proof`).

Uses Little CMS (via Pillow ImageCms) with bundled open-licensed CMYK/sRGB ICC profiles
by default, or any user-supplied ICC profile, plus coated/uncoated/newsprint press stock
simulation and out-of-gamut (OOG) warning overlay.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

import numpy as np
from PIL import Image, ImageCms

from .exporters.raster_exporter import render_raster
from .gir import GIRDocument

PROFILES_DIR = Path(__file__).resolve().parent / "profiles"
DEFAULT_CMYK_ICC = PROFILES_DIR / "default_cmyk.icc"
DEFAULT_SRGB_ICC = PROFILES_DIR / "srgb.icc"

INTENT_MAP = {
    "perceptual": ImageCms.Intent.PERCEPTUAL,
    "relative-colorimetric": ImageCms.Intent.RELATIVE_COLORIMETRIC,
    "saturation": ImageCms.Intent.SATURATION,
    "absolute-colorimetric": ImageCms.Intent.ABSOLUTE_COLORIMETRIC,
}


@dataclass(frozen=True)
class ProofReport:
    document_id: str
    intent: str
    stock: str
    icc_used: bool
    icc_profile_name: str
    lcms_version: str
    out_of_gamut_pixels: int
    out_of_gamut_percent: float
    output_path: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "document_id": self.document_id,
            "intent": self.intent,
            "stock": self.stock,
            "icc_used": self.icc_used,
            "icc_profile_name": self.icc_profile_name,
            "lcms_version": self.lcms_version,
            "out_of_gamut_pixels": self.out_of_gamut_pixels,
            "out_of_gamut_percent": round(self.out_of_gamut_percent, 3),
            "output_path": self.output_path,
        }


def generate_soft_proof(
    gir: GIRDocument,
    out_path: str | Path,
    intent: str = "relative-colorimetric",
    stock: str = "coated",
    icc_profile: Optional[str | Path] = None,
    highlight_gamut: bool = True,
    ppi: float = 144.0,
    page_index: int = 0,
) -> ProofReport:
    """Render a press soft-proof image with Little CMS ICC transform and OOG overlay."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_src = out.with_suffix(".proof_src.png")
    render_raster(gir, tmp_src, fmt="png", ppi=ppi, page_index=page_index, include_bleed=False)

    lcms_ver = getattr(ImageCms.core, "littlecms_version", "unknown")
    icc_used = False
    icc_name = "none"

    with Image.open(tmp_src) as im:
        rgb = im.convert("RGB")

    # 1. Resolve ICC profile: explicit argument -> document output-intent -> bundled default_cmyk.icc
    prof_path: Optional[Path] = None
    if icc_profile and Path(icc_profile).exists():
        prof_path = Path(icc_profile)
    else:
        press_prof = gir.outputs.get("press")
        if press_prof and press_prof.output_intent:
            cand = (Path(gir.base_dir) / press_prof.output_intent).resolve()
            if cand.exists():
                prof_path = cand
        if prof_path is None and DEFAULT_CMYK_ICC.exists():
            prof_path = DEFAULT_CMYK_ICC

    # Measure pre-transform out-of-gamut pixels before press gamut compression
    src_arr = np.asarray(rgb, dtype=np.float32) / 255.0
    max_c = src_arr.max(axis=2)
    min_c = src_arr.min(axis=2)
    sat = np.where(max_c > 1e-5, (max_c - min_c) / np.maximum(max_c, 1e-5), 0.0)
    oog_mask = (sat > 0.90) & (max_c > 0.85) & (min_c < 0.08) & (src_arr[:, :, 1] > 0.72)

    if prof_path is not None:
        srgb_prof = (
            ImageCms.getOpenProfile(str(DEFAULT_SRGB_ICC))
            if DEFAULT_SRGB_ICC.exists()
            else ImageCms.createProfile("sRGB")
        )
        target_prof = ImageCms.getOpenProfile(str(prof_path))
        rl_intent = INTENT_MAP.get(intent, ImageCms.Intent.RELATIVE_COLORIMETRIC)
        try:
            cmyk_img = ImageCms.profileToProfile(
                rgb, srgb_prof, target_prof, renderingIntent=rl_intent, outputMode="CMYK"
            )
            proof_img = ImageCms.profileToProfile(
                cmyk_img, target_prof, srgb_prof, renderingIntent=rl_intent, outputMode="RGB"
            )
            icc_used = True
            icc_name = prof_path.name
            # Also detect large round-trip delta-E shifts as out-of-gamut
            proof_arr_check = np.asarray(proof_img, dtype=np.float32) / 255.0
            delta = np.linalg.norm(src_arr - proof_arr_check, axis=2)
            oog_mask = oog_mask | ((delta > 0.22) & (sat > 0.75))
        except Exception:
            proof_img = rgb.copy()
    else:
        proof_img = rgb.copy()

    oog_count = int(oog_mask.sum())
    oog_pct = (oog_count / float(src_arr.shape[0] * src_arr.shape[1])) * 100.0 if src_arr.size else 0.0

    arr = np.asarray(proof_img, dtype=np.float32) / 255.0
    stock_key = stock.lower()
    if stock_key == "newsprint":
        arr = arr * 0.78 + np.array([0.115, 0.110, 0.095], dtype=np.float32)
    elif stock_key == "uncoated":
        arr = arr * 0.86 + np.array([0.075, 0.070, 0.055], dtype=np.float32)
    else:
        arr = arr * 0.94 + np.array([0.035, 0.034, 0.030], dtype=np.float32)

    arr = np.clip(arr, 0.0, 1.0)
    if highlight_gamut and oog_count > 0:
        arr[oog_mask] = np.array([0.0, 0.95, 0.75], dtype=np.float32)

    out_img = Image.fromarray((arr * 255.0).round().astype(np.uint8), mode="RGB")
    out_img.save(out, format="PNG", dpi=(ppi, ppi))
    tmp_src.unlink(missing_ok=True)

    return ProofReport(
        document_id=gir.id,
        intent=intent,
        stock=stock,
        icc_used=icc_used,
        icc_profile_name=icc_name,
        lcms_version=str(lcms_ver),
        out_of_gamut_pixels=oog_count,
        out_of_gamut_percent=oog_pct,
        output_path=str(out),
    )
