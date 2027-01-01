"""Curated print-native named spot-color & finish swatch library for GSL."""

from __future__ import annotations

from typing import Dict, Tuple

# Maps normalized swatch name -> (C%, M%, Y%, K%)
PRINT_SWATCHES: Dict[str, Tuple[float, float, float, float]] = {
    "foil-gold": (0.0, 28.0, 88.0, 12.0),
    "foil-silver": (12.0, 8.0, 8.0, 24.0),
    "foil-rose": (0.0, 48.0, 42.0, 12.0),
    "foil-copper": (0.0, 56.0, 84.0, 18.0),
    "uv-varnish": (10.0, 0.0, 0.0, 0.0),
    "white-ink": (0.0, 0.0, 0.0, 0.0),
    "die-cut": (0.0, 100.0, 0.0, 0.0),
    "crease": (100.0, 0.0, 100.0, 0.0),
    "emboss": (0.0, 100.0, 100.0, 0.0),
    "reflex-blue": (100.0, 88.0, 0.0, 8.0),
    "warm-red": (0.0, 82.0, 86.0, 0.0),
    "safety-orange": (0.0, 72.0, 100.0, 0.0),
    "emerald": (85.0, 0.0, 78.0, 12.0),
    "royal-purple": (72.0, 96.0, 0.0, 0.0),
    "slate-ink": (35.0, 24.0, 20.0, 55.0),
    "rich-black": (40.0, 30.0, 30.0, 100.0),
    "kraft": (0.0, 22.0, 46.0, 24.0),
    "ivory": (2.0, 3.0, 9.0, 0.0),
}
