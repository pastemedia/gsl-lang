"""Exact rational physical unit conversions for GSL v0.1.

Normative identities:
  1 in = 25.4 mm = 72 pt = 96 px (CSS-compatible reference pixel)
  1 cm = 10 mm
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Tuple

LENGTH_UNITS = frozenset({"mm", "cm", "m", "in", "ft", "pt", "px"})
DENSITY_UNITS = frozenset({"ppi"})
ANGLE_UNITS = frozenset({"deg", "rad"})
PERCENT_UNIT = "%"
ALL_UNITS = LENGTH_UNITS | DENSITY_UNITS | ANGLE_UNITS | {PERCENT_UNIT, "fr", "vw", "vh"}

# Exact conversion factors to millimetres using rational Fractions
_MM_PER_UNIT = {
    "mm": Fraction(1, 1),
    "cm": Fraction(10, 1),
    "m": Fraction(1000, 1),
    "ft": Fraction(1524, 5),
    "in": Fraction(254, 10),         # 25.4 mm
    "pt": Fraction(254, 720),        # 25.4 / 72 mm
    "px": Fraction(254, 960),        # 25.4 / 96 mm
}

MM_PER_INCH = Fraction(254, 10)
PT_PER_INCH = Fraction(72, 1)
PT_PER_MM = PT_PER_INCH / MM_PER_INCH  # 72 / 25.4 = 360 / 127


@dataclass(frozen=True)
class Length:
    """Exact physical length stored as a rational number of millimetres."""

    mm_exact: Fraction

    @classmethod
    def from_value(cls, value: float | int | str, unit: str | None) -> "Length":
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            raise ValueError(f"Invalid non-finite numeric length: {value}")
        frac = Fraction(str(value))
        if unit is None or unit == "":
            if frac == 0:
                return cls(Fraction(0, 1))
            raise ValueError(
                f"Unqualified numeric length '{value}' is not allowed; specify a unit (mm, cm, m, in, ft, pt, px)."
            )
        if unit not in _MM_PER_UNIT:
            raise ValueError(f"Unsupported length unit '{unit}'. Expected one of: mm, cm, m, in, ft, pt, px.")
        return cls(frac * _MM_PER_UNIT[unit])

    @property
    def mm(self) -> float:
        return float(self.mm_exact)

    @property
    def pt(self) -> float:
        return float(self.mm_exact * PT_PER_MM)

    @property
    def inches(self) -> float:
        return float(self.mm_exact / MM_PER_INCH)

    def to_pixels(self, ppi: float | int | Fraction) -> int:
        """Convert physical length to integer pixels using nearest-pixel half-up rounding.

        Verified against GSL golden geometry:
          A4 (210mm x 297mm) at 300 ppi -> 2480 x 3508 px
          A4 + 3mm bleed (216mm x 303mm) at 300 ppi -> 2551 x 3579 px
        """
        ppi_frac = Fraction(str(ppi))
        exact_px = (self.mm_exact / MM_PER_INCH) * ppi_frac
        # Standard round-half-away-from-zero for deterministic raster geometry
        if exact_px >= 0:
            return int(exact_px + Fraction(1, 2))
        return -int((-exact_px) + Fraction(1, 2))

    def to_pixels_float(self, ppi: float | int | Fraction) -> float:
        ppi_frac = Fraction(str(ppi))
        return float((self.mm_exact / MM_PER_INCH) * ppi_frac)

    def __add__(self, other: "Length") -> "Length":
        return Length(self.mm_exact + other.mm_exact)

    def __sub__(self, other: "Length") -> "Length":
        return Length(self.mm_exact - other.mm_exact)

    def __neg__(self) -> "Length":
        return Length(-self.mm_exact)


def mm_to_pt(mm: float) -> float:
    return float(Fraction(str(mm)) * PT_PER_MM)


def mm_to_px(mm: float, ppi: float) -> int:
    return Length.from_value(mm, "mm").to_pixels(ppi)


def mm_to_px_float(mm: float, ppi: float) -> float:
    return Length.from_value(mm, "mm").to_pixels_float(ppi)


def page_pixel_dimensions(width_mm: float, height_mm: float, ppi: float) -> Tuple[int, int]:
    return (mm_to_px(width_mm, ppi), mm_to_px(height_mm, ppi))
