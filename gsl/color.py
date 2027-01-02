"""Colour model for GSL v0.1 supporting RGB, CMYK, CIE Lab, Spot, Hex, and named colours.

Preserves native print colour spaces (CMYK, Spot, Lab) in GIR and PDF export,
while providing deterministic sRGB preview approximations for SVG and raster output.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Dict, Optional, Tuple


def relative_luminance(rgb: Tuple[int, int, int]) -> float:
    def lin(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> float:
    l1 = relative_luminance(c1)
    l2 = relative_luminance(c2)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


NAMED_COLORS: Dict[str, Tuple[int, int, int, float]] = {
    "black": (0, 0, 0, 1.0),
    "white": (255, 255, 255, 1.0),
    "red": (220, 38, 38, 1.0),
    "green": (22, 163, 74, 1.0),
    "blue": (37, 99, 235, 1.0),
    "yellow": (234, 179, 8, 1.0),
    "cyan": (6, 182, 212, 1.0),
    "magenta": (219, 39, 119, 1.0),
    "gray": (107, 114, 128, 1.0),
    "grey": (107, 114, 128, 1.0),
    "lightgray": (229, 231, 235, 1.0),
    "darkgray": (55, 65, 81, 1.0),
    "navy": (30, 58, 138, 1.0),
    "gold": (217, 119, 6, 1.0),
    "cream": (250, 248, 243, 1.0),
    "transparent": (0, 0, 0, 0.0),
    "none": (0, 0, 0, 0.0),
}


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def lab_to_srgb(L: float, a: float, b: float) -> Tuple[int, int, int]:
    """Approximate CIE Lab (D65) -> sRGB 0..255 for screen preview."""
    fy = (L + 16.0) / 116.0
    fx = a / 500.0 + fy
    fz = fy - b / 200.0

    def f_inv(t: float) -> float:
        delta = 6.0 / 29.0
        if t > delta:
            return t ** 3
        return 3 * (delta ** 2) * (t - 4.0 / 29.0)

    X = 0.95047 * f_inv(fx)
    Y = 1.00000 * f_inv(fy)
    Z = 1.08883 * f_inv(fz)

    r_lin = 3.2406 * X - 1.5372 * Y - 0.4986 * Z
    g_lin = -0.9689 * X + 1.8758 * Y + 0.0415 * Z
    b_lin = 0.0557 * X - 0.2040 * Y + 1.0570 * Z

    def gamma(c: float) -> int:
        c = _clamp(c, 0.0, 1.0)
        s = 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055
        return int(round(_clamp(s, 0.0, 1.0) * 255))

    return (gamma(r_lin), gamma(g_lin), gamma(b_lin))


@dataclass(frozen=True)
class GSLColor:
    space: str  # "rgb" | "cmyk" | "lab" | "spot" | "none"
    channels: Tuple[float, ...]
    alpha: float = 1.0
    ink_name: Optional[str] = None
    tint: float = 1.0
    fallback_rgb: Optional[Tuple[int, int, int]] = None

    @classmethod
    def none(cls) -> "GSLColor":
        return cls(space="none", channels=(), alpha=0.0)

    @classmethod
    def from_hex(cls, hex_str: str) -> "GSLColor":
        h = hex_str.lstrip("#")
        if len(h) == 3:
            r, g, b = (int(c * 2, 16) for c in h)
            a = 1.0
        elif len(h) == 4:
            r, g, b, a_byte = (int(c * 2, 16) for c in h)
            a = a_byte / 255.0
        elif len(h) == 6:
            r = int(h[0:2], 16)
            g = int(h[2:4], 16)
            b = int(h[4:6], 16)
            a = 1.0
        elif len(h) == 8:
            r = int(h[0:2], 16)
            g = int(h[2:4], 16)
            b = int(h[4:6], 16)
            a = int(h[6:8], 16) / 255.0
        else:
            raise ValueError(f"Invalid hex colour literal: '{hex_str}'")
        return cls(space="rgb", channels=(float(r), float(g), float(b)), alpha=a)

    @classmethod
    def from_named(cls, name: str) -> "GSLColor":
        key = name.lower()
        if key == "none":
            return cls.none()
        if key not in NAMED_COLORS:
            raise ValueError(f"Unknown colour name: '{name}'")
        r, g, b, a = NAMED_COLORS[key]
        return cls(space="rgb", channels=(float(r), float(g), float(b)), alpha=a)

    @classmethod
    def rgb(cls, r: float, g: float, b: float, alpha: float = 1.0) -> "GSLColor":
        for ch, nm in ((r, "r"), (g, "g"), (b, "b")):
            if math.isnan(ch) or math.isinf(ch) or not (0.0 <= ch <= 255.0):
                raise ValueError(f"RGB channel {nm}={ch} out of range [0, 255]")
        if not (0.0 <= alpha <= 1.0):
            raise ValueError(f"Alpha {alpha} out of range [0, 1]")
        return cls(space="rgb", channels=(float(r), float(g), float(b)), alpha=float(alpha))

    @classmethod
    def cmyk(cls, c: float, m: float, y: float, k: float, alpha: float = 1.0) -> "GSLColor":
        """c, m, y, k in percentage [0.0, 100.0]."""
        for ch, nm in ((c, "C"), (m, "M"), (y, "Y"), (k, "K")):
            if math.isnan(ch) or math.isinf(ch) or not (0.0 <= ch <= 100.0):
                raise ValueError(f"CMYK channel {nm}={ch}% out of range [0, 100]")
        return cls(space="cmyk", channels=(float(c), float(m), float(y), float(k)), alpha=float(alpha))

    @classmethod
    def lab(cls, L: float, a: float, b: float, alpha: float = 1.0) -> "GSLColor":
        if not (0.0 <= L <= 100.0):
            raise ValueError(f"Lab L={L} out of range [0, 100]")
        return cls(space="lab", channels=(float(L), float(a), float(b)), alpha=float(alpha))

    @classmethod
    def spot(
        cls,
        ink_name: str,
        tint: float = 100.0,
        fallback: Optional["GSLColor"] = None,
    ) -> "GSLColor":
        if not ink_name.strip():
            raise ValueError("Spot colour requires a non-empty ink name")
        if not (0.0 <= tint <= 100.0):
            raise ValueError(f"Spot tint {tint}% out of range [0, 100]")
        fb_rgb = fallback.to_rgb_tuple() if fallback else (128, 128, 128)
        return cls(
            space="spot",
            channels=(float(tint),),
            alpha=1.0,
            ink_name=ink_name,
            tint=float(tint) / 100.0,
            fallback_rgb=fb_rgb,
        )

    @property
    def is_none(self) -> bool:
        return self.space == "none"

    @property
    def total_ink_coverage(self) -> Optional[float]:
        """Returns Total Ink Coverage (TAC %) for CMYK colours, else None."""
        if self.space == "cmyk":
            return sum(self.channels)
        return None

    def to_rgb_tuple(self) -> Tuple[int, int, int]:
        if self.space == "none":
            return (0, 0, 0)
        if self.space == "rgb":
            return (int(round(self.channels[0])), int(round(self.channels[1])), int(round(self.channels[2])))
        if self.space == "cmyk":
            c, m, y, k = (v / 100.0 for v in self.channels)
            r = int(round(255.0 * (1.0 - c) * (1.0 - k)))
            g = int(round(255.0 * (1.0 - m) * (1.0 - k)))
            b = int(round(255.0 * (1.0 - y) * (1.0 - k)))
            return (r, g, b)
        if self.space == "lab":
            return lab_to_srgb(*self.channels)
        if self.space == "spot":
            r, g, b = self.fallback_rgb or (128, 128, 128)
            # Blend tint toward white for screen preview
            t = self.tint
            return (
                int(round(255 * (1 - t) + r * t)),
                int(round(255 * (1 - t) + g * t)),
                int(round(255 * (1 - t) + b * t)),
            )
        return (0, 0, 0)

    def to_rgba_tuple(self, opacity_mul: float = 1.0) -> Tuple[int, int, int, int]:
        r, g, b = self.to_rgb_tuple()
        a = int(round(_clamp(self.alpha * opacity_mul, 0.0, 1.0) * 255))
        return (r, g, b, a)

    def to_svg_color(self) -> str:
        if self.space == "none":
            return "none"
        r, g, b = self.to_rgb_tuple()
        if self.alpha < 1.0:
            return f"rgba({r},{g},{b},{self.alpha:.4f})"
        return f"#{r:02x}{g:02x}{b:02x}"

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "space": self.space,
            "channels": list(self.channels),
            "alpha": self.alpha,
            "preview_rgb": list(self.to_rgb_tuple()),
        }
        if self.ink_name is not None:
            d["ink_name"] = self.ink_name
            d["tint"] = self.tint
            if self.fallback_rgb is not None:
                d["fallback_rgb"] = list(self.fallback_rgb)
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GSLColor":
        space = d["space"]
        if space == "none":
            return cls.none()
        return cls(
            space=space,
            channels=tuple(float(x) for x in d.get("channels", [])),
            alpha=float(d.get("alpha", 1.0)),
            ink_name=d.get("ink_name"),
            tint=float(d.get("tint", 1.0)),
            fallback_rgb=tuple(d.get("fallback_rgb") or d.get("preview_rgb") or ()) or None,
        )
