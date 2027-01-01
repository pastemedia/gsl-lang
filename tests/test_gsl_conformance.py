"""Comprehensive GSL v0.1 conformance and acceptance test suite (Gates G0-G6, Section 13)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from PIL import Image
from pypdf import PdfReader

from gsl.cli import main as cli_main
from gsl.color import GSLColor
from gsl.diagnostics import ExitCode, GSLError
from gsl.exporters.pdf_exporter import export_pdf
from gsl.exporters.raster_exporter import render_raster
from gsl.exporters.svg_exporter import export_svg
from gsl.formatter import format_source
from gsl.gir import GIRDocument
from gsl.gpack import pack_gpack, unpack_gpack
from gsl.importers.html_adapter import compile_html_with_gsl
from gsl.importers.svg_adapter import import_svg_to_gir
from gsl.parser import parse_file, parse_source
from gsl.preflight import run_preflight
from gsl.semantics import SemanticCompiler
from gsl.units import Length, page_pixel_dimensions

ROOT = Path(__file__).resolve().parent.parent


class TestGSLConformance(unittest.TestCase):
    # --- G0: Units, Colour, Grammar, Formatter ---

    def test_exact_golden_geometry_a4_300ppi(self):
        """Section 13: A4 at 300 ppi = 2480 x 3508 px; with 3mm bleed = 2551 x 3579 px."""
        self.assertEqual(page_pixel_dimensions(210, 297, 300), (2480, 3508))
        self.assertEqual(page_pixel_dimensions(216, 303, 300), (2551, 3579))
        # Exact identity: 1in = 25.4mm = 72pt = 96px
        self.assertAlmostEqual(Length.from_value(1, "in").mm, 25.4, places=9)
        self.assertAlmostEqual(Length.from_value(72, "pt").mm, 25.4, places=9)
        self.assertAlmostEqual(Length.from_value(96, "px").mm, 25.4, places=9)
        self.assertEqual(Length.from_value(0, None).mm, 0.0)
        with self.assertRaises(ValueError):
            Length.from_value(15, None)  # Unqualified non-zero length must fail

    def test_color_spaces_and_spot_identity(self):
        cmyk = GSLColor.cmyk(100, 76, 0, 18)
        self.assertEqual(cmyk.space, "cmyk")
        self.assertEqual(cmyk.total_ink_coverage, 194.0)
        s1 = GSLColor.spot("Pantone 485 C", 100, GSLColor.rgb(218, 41, 28))
        s2 = GSLColor.spot("DieCut", 100, GSLColor.rgb(218, 41, 28))
        self.assertNotEqual(s1.ink_name, s2.ink_name)
        self.assertEqual(s1.to_rgb_tuple(), s2.to_rgb_tuple())

    def test_formatter_idempotency(self):
        src = (ROOT / "examples" / "a4_poster" / "poster.gsl").read_text(encoding="utf-8")
        once = format_source(src)
        twice = format_source(once)
        self.assertEqual(once, twice)

    def test_reject_unqualified_length_and_remote_asset(self):
        bad_len = 'document d { size: 210 297mm; }'
        mod = parse_source(bad_len)
        with self.assertRaises(GSLError):
            SemanticCompiler().compile(mod)

        bad_remote = 'document d { size: 100mm 100mm; page p { image i { src: asset("https://evil.example/x.jpg"); } } }'
        mod2 = parse_source(bad_remote)
        with self.assertRaises(GSLError) as ctx:
            SemanticCompiler().compile(mod2)
        self.assertTrue(any(d.code == "GSL-SEC-001" for d in ctx.exception.diagnostics))

    # --- G1 & G2: Standalone Compilation, Render, SVG, PDF, Overflow ---

    def test_a4_poster_compile_render_export(self):
        poster_path = ROOT / "examples" / "a4_poster" / "poster.gsl"
        mod = parse_file(poster_path)
        gir = SemanticCompiler(base_dir=poster_path.parent).compile(mod, raw_source=poster_path.read_text())

        # GIR round-trip
        gir2 = GIRDocument.from_json(gir.to_json())
        self.assertEqual(gir2.id, "poster")
        self.assertEqual(gir2.size_mm, (210.0, 297.0))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            # PNG trim @ 300ppi -> 2480x3508
            png_trim, sz_trim = render_raster(gir, tmp_p / "trim.png", fmt="png", ppi=300, include_bleed=False)
            self.assertEqual(sz_trim, (2480, 3508))
            self.assertTrue(png_trim.exists())

            # PNG bleed @ 300ppi -> 2551x3579
            _, sz_bleed = render_raster(gir, tmp_p / "bleed.png", fmt="png", ppi=300, include_bleed=True)
            self.assertEqual(sz_bleed, (2551, 3579))

            # SVG export
            svg_out = export_svg(gir, tmp_p / "poster.svg", include_bleed=True)
            svg_txt = svg_out.read_text(encoding="utf-8")
            self.assertIn('width="216.0000mm"', svg_txt)
            self.assertIn('height="303.0000mm"', svg_txt)
            self.assertIn("OMEGA OFFSET PRINTERS", svg_txt)

            # PDF export with exact TrimBox and BleedBox
            pdf_out = export_pdf(gir, tmp_p / "poster.pdf", include_bleed=True, crop_marks=True)
            reader = PdfReader(str(pdf_out))
            self.assertEqual(len(reader.pages), 1)
            page0 = reader.pages[0]
            self.assertIn("/TrimBox", page0)
            self.assertIn("/BleedBox", page0)
            trim_box = [float(x) for x in page0["/TrimBox"]]
            self.assertAlmostEqual(trim_box[2] - trim_box[0], Length.from_value(210, "mm").pt, places=1)
            self.assertAlmostEqual(trim_box[3] - trim_box[1], Length.from_value(297, "mm").pt, places=1)

            # Preflight passes cleanly on fixture
            report = run_preflight(gir)
            self.assertTrue(report.passed, msg=f"Unexpected preflight errors: {report.errors}")

    def test_business_card_90x55_and_technical_plate(self):
        card_path = ROOT / "examples" / "business_card" / "card.gsl"
        mod = parse_file(card_path)
        gir = SemanticCompiler(base_dir=card_path.parent).compile(mod)
        self.assertIn("die-cut", gir.plates)
        self.assertEqual(gir.plates["die-cut"].ink_name, "DieCut")

        with tempfile.TemporaryDirectory() as tmp:
            pdf_out = export_pdf(gir, Path(tmp) / "card.pdf", include_bleed=True, crop_marks=True)
            reader = PdfReader(str(pdf_out))
            trim_box = [float(x) for x in reader.pages[0]["/TrimBox"]]
            bleed_box = [float(x) for x in reader.pages[0]["/BleedBox"]]
            self.assertAlmostEqual(trim_box[2] - trim_box[0], Length.from_value(90, "mm").pt, places=1)
            self.assertAlmostEqual(trim_box[3] - trim_box[1], Length.from_value(55, "mm").pt, places=1)
            self.assertAlmostEqual(bleed_box[2] - bleed_box[0], Length.from_value(96, "mm").pt, places=1)
            self.assertAlmostEqual(bleed_box[3] - bleed_box[1], Length.from_value(61, "mm").pt, places=1)

    def test_text_overflow_error_policy(self):
        src = """
        @version 0.1;
        document d {
          size: 100mm 100mm;
          page p {
            text t {
              content: "This is a deliberately very long line of text that will definitely overflow a tiny text frame.";
              at: 5mm 5mm;
              size: 20mm 6mm;
              font-size: 14pt;
              overflow: error;
            }
          }
        }
        """
        mod = parse_source(src)
        with self.assertRaises(GSLError) as ctx:
            SemanticCompiler().compile(mod)
        self.assertTrue(any(d.code == "GSL-LAYOUT-001" for d in ctx.exception.diagnostics))

    # --- G3: HTML & SVG Interoperability ---

    def test_html_interop_matches_standalone_geometry(self):
        html_path = ROOT / "examples" / "html_interop" / "poster.html"
        style_path = ROOT / "examples" / "html_interop" / "poster.gsl"
        gir_html, _ = compile_html_with_gsl(
            html_path.read_text(encoding="utf-8"),
            style_path.read_text(encoding="utf-8"),
            base_dir=html_path.parent,
        )
        self.assertEqual(gir_html.size_mm, (210.0, 297.0))
        self.assertEqual(gir_html.bleed_mm, 3.0)
        nodes = {n.id: n for n in gir_html.pages[0].layers[0].nodes}
        self.assertEqual((nodes["heading"].x_mm, nodes["heading"].y_mm), (15.0, 20.0))
        self.assertEqual((nodes["press"].x_mm, nodes["press"].y_mm, nodes["press"].w_mm, nodes["press"].h_mm), (15.0, 65.0, 180.0, 120.0))

    def test_html_and_svg_sanitization(self):
        html_with_script = '<article id="a"><script>alert(1)</script><h1>Safe</h1></article>'
        gir, diags = compile_html_with_gsl(html_with_script, "#a { size: 100mm 100mm; }")
        self.assertTrue(any(d.code == "GSL-HTML-001" for d in diags))

        svg_with_script = (
            '<svg width="100mm" height="100mm">'
            '<script>evil()</script>'
            '<rect id="r1" x="10mm" y="10mm" width="50mm" height="20mm" fill="#112233"/>'
            '</svg>'
        )
        gir_svg, sdiags = import_svg_to_gir(svg_with_script)
        self.assertTrue(any(d.code == "GSL-SVG-001" for d in sdiags))
        self.assertEqual(len(gir_svg.pages[0].layers[0].nodes), 1)

    # --- G5: Preflight catches low PPI & high TAC ink coverage ---

    def test_preflight_catches_low_ppi_and_high_tac(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            # Create a tiny 100x100 px image placed at 100mm x 100mm (~25.4 ppi << 250 ppi)
            img_p = tmp_p / "tiny.jpg"
            Image.new("RGB", (100, 100), (200, 100, 50)).save(img_p)
            gsl_src = """
            @version 0.1;
            document bad_press {
              size: 150mm 150mm;
              page p {
                rect heavy_ink {
                  at: 0mm 0mm;
                  size: 50mm 50mm;
                  fill: cmyk(100%, 100%, 100%, 80%);
                }
                image lowres {
                  src: asset("tiny.jpg");
                  at: 10mm 10mm;
                  size: 100mm 100mm;
                  fit: fill;
                }
              }
              output press {
                format: pdf;
                conformance: PDF/X-4;
                minimum-effective-ppi: 250ppi;
              }
            }
            """
            mod = parse_source(gsl_src)
            gir = SemanticCompiler(base_dir=tmp_p).compile(mod)
            report = run_preflight(gir)
            self.assertFalse(report.passed)
            codes = {d.code for d in report.errors}
            self.assertIn("GSL-PRE-011", codes)  # Low effective PPI
            self.assertIn("GSL-PRE-030", codes)  # Total ink coverage > 300%

    # --- G6: .gpack pack/unpack & security hardening ---

    def test_gpack_roundtrip_and_security_rejections(self):
        poster_path = ROOT / "examples" / "a4_poster" / "poster.gsl"
        mod = parse_file(poster_path)
        gir = SemanticCompiler(base_dir=poster_path.parent).compile(mod)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            gpack_file = pack_gpack(poster_path, gir, tmp_p / "poster.gpack")
            manifest = unpack_gpack(gpack_file, tmp_p / "out")
            self.assertEqual(manifest["document_id"], "poster")
            self.assertTrue((tmp_p / "out" / "poster.gsl").exists())
            self.assertTrue((tmp_p / "out" / "assets" / "press.jpg").exists())

            # Path traversal attack must be rejected
            evil_zip = tmp_p / "evil_traversal.gpack"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../escape.txt", "pwned")
            with self.assertRaises(GSLError) as ctx:
                unpack_gpack(evil_zip, tmp_p / "evil_out")
            self.assertEqual(ctx.exception.exit_code, ExitCode.IO_OR_SECURITY_ERROR)

            # ZIP bomb size cap must be rejected
            bomb_zip = tmp_p / "bomb.gpack"
            with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("big.bin", b"0" * 50_000)
            with self.assertRaises(GSLError) as ctx2:
                unpack_gpack(bomb_zip, tmp_p / "bomb_out", max_unpacked_bytes=1024)
            self.assertEqual(ctx2.exception.exit_code, ExitCode.IO_OR_SECURITY_ERROR)

    # --- CLI end-to-end exit codes ---

    def test_cli_end_to_end(self):
        poster_path = str(ROOT / "examples" / "a4_poster" / "poster.gsl")
        self.assertEqual(cli_main(["check", poster_path, "--strict"]), 0)
        self.assertEqual(cli_main(["preflight", poster_path, "--json"]), 0)


if __name__ == "__main__":
    unittest.main()
