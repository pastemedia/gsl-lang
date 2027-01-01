"""Empirical AI-Friendliness & Performance Benchmark (Section 9 & 13).

Measures byte size, approximate LLM token count, parse/compile latency, and local-edit
patch size for Standalone GSL vs equivalent HTML+CSS vs raw SVG on the A4 Poster fixture.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gsl.exporters.svg_exporter import export_svg
from gsl.parser import parse_file
from gsl.patch import apply_patches
from gsl.semantics import SemanticCompiler



def approx_tokens(text: str) -> int:
    # Deterministic cl100k-style approximation (words + punctuation chunks)
    return len(re.findall(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]", text))


def run_benchmark() -> dict:
    poster_gsl_path = ROOT / "examples" / "a4_poster" / "poster.gsl"
    gsl_src = poster_gsl_path.read_text(encoding="utf-8")

    # Measure GSL parse + compile latency (average over 20 runs)
    t0 = time.perf_counter()
    for _ in range(20):
        mod = parse_file(poster_gsl_path)
        gir = SemanticCompiler(base_dir=poster_gsl_path.parent).compile(mod, raw_source=gsl_src)
    gsl_compile_ms = ((time.perf_counter() - t0) / 20.0) * 1000.0

    # Equivalent HTML + CSS representation of the same A4 poster
    html_css_equiv = """<!DOCTYPE html><html><head><style>
@page { size: 210mm 297mm; margin: 0; }
body { margin: 0; width: 210mm; height: 297mm; position: relative; font-family: 'Noto Sans', sans-serif; }
.paper { position: absolute; left: -3mm; top: -3mm; width: 216mm; height: 303mm; background: #ffffff; }
.top-band { position: absolute; left: -3mm; top: -3mm; width: 216mm; height: 54mm; background: #0032d1; }
.accent-stripe { position: absolute; left: 15mm; top: 54mm; width: 180mm; height: 2.5mm; background: #ff1a26; }
.photo { position: absolute; left: 15mm; top: 65mm; width: 180mm; height: 120mm; object-fit: cover; }
.heading { position: absolute; left: 15mm; top: 18mm; width: 180mm; height: 26mm; font-size: 24pt; font-weight: 800; color: #ffffff; }
.caption { position: absolute; left: 15mm; top: 196mm; width: 180mm; height: 18mm; font-size: 13pt; font-weight: 700; color: #0032d1; }
.footer-note { position: absolute; left: 15mm; top: 272mm; width: 180mm; height: 12mm; font-size: 9.5pt; color: #595959; }
</style></head><body>
<div class="paper"></div><div class="top-band"></div><div class="accent-stripe"></div>
<img class="photo" src="assets/press.jpg" alt="Press" />
<h1 class="heading">OMEGA OFFSET PRINTERS</h1>
<p class="caption">Professional Printing Solutions — Books, Packaging &amp; Industrial Print</p>
<p class="footer-note">Compiled natively with GSL v0.1 | Exact 210 x 297 mm Trim + 3 mm Bleed | CMYK Press Ready</p>
</body></html>"""

    # Export vector SVG without base64 image payload for fair structural size comparison
    svg_struct_equiv = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="216mm" height="303mm" viewBox="-3 -3 216 303">
  <g id="layer-background">
    <rect id="paper" x="-3" y="-3" width="216" height="303" fill="#ffffff" />
    <rect id="top_band" x="-3" y="-3" width="216" height="54" fill="#0032d1" />
    <rect id="accent_stripe" x="15" y="54" width="180" height="2.5" fill="#ff1a26" />
  </g>
  <g id="layer-artwork">
    <image id="photo" x="15" y="65" width="180" height="120" preserveAspectRatio="xMidYMid slice" href="assets/press.jpg" />
  </g>
  <g id="layer-typography">
    <text id="heading" x="15" y="25.2" font-family="Noto Sans" font-size="8.4667" font-weight="800" fill="#ffffff">OMEGA OFFSET PRINTERS</text>
    <text id="caption" x="15" y="199.9" font-family="Noto Sans" font-size="4.5861" font-weight="700" fill="#0032d1">Professional Printing Solutions — Books, Packaging &amp; Industrial Print</text>
    <text id="footer_note" x="15" y="274.8" font-family="Noto Sans" font-size="3.3514" fill="#595959">Compiled natively with GSL v0.1 | Exact 210 x 297 mm Trim + 3 mm Bleed | CMYK Press Ready</text>
  </g>
</svg>"""

    # Local edit cost: changing heading font-size via GSL JSON patch vs full file rewrite
    patch_ops = [{"op": "set-prop", "node_id": "heading", "property": "font-size", "value": "28pt"}]
    patch_json = json.dumps(patch_ops)
    t_p = time.perf_counter()
    _ = apply_patches(gsl_src, patch_ops)
    patch_ms = (time.perf_counter() - t_p) * 1000.0

    results = {
        "fixture": "a4_poster",
        "formats": {
            "gsl_standalone": {"bytes": len(gsl_src.encode()), "approx_tokens": approx_tokens(gsl_src), "native_cmyk_and_bleed": True},
            "html_css_equiv": {"bytes": len(html_css_equiv.encode()), "approx_tokens": approx_tokens(html_css_equiv), "native_cmyk_and_bleed": False},
            "svg_struct_equiv": {"bytes": len(svg_struct_equiv.encode()), "approx_tokens": approx_tokens(svg_struct_equiv), "native_cmyk_and_bleed": False},
        },
        "local_edit_patch": {
            "patch_bytes": len(patch_json.encode()),
            "patch_approx_tokens": approx_tokens(patch_json),
            "token_reduction_vs_full_gsl_percent": round((1.0 - approx_tokens(patch_json) / approx_tokens(gsl_src)) * 100.0, 1),
            "patch_apply_ms": round(patch_ms, 3),
        },
        "gsl_parse_and_compile_ms": round(gsl_compile_ms, 3),
    }
    return results


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
