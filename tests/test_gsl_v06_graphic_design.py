"""Comprehensive conformance tests for GSL v0.6 graphic design & AI capabilities."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from pypdf import PdfReader

from gsl.ai_design import DESIGN_PRESETS, contrast_ratio, critique_gir, generate_design_gsl
from gsl.barcodes import encode_code128, encode_qr
from gsl.cli import main as cli_main
from gsl.exporters.pdf_exporter import export_pdf
from gsl.exporters.raster_exporter import render_raster
from gsl.exporters.svg_exporter import export_svg_string
from gsl.gir import GIRDocument
from gsl.importers.dxf_adapter import import_dxf_to_gsl_plate
from gsl.parser import parse_file, parse_source
from gsl.semantics import SemanticCompiler
from gsl.studio_server import process_api_request

REPO = Path(__file__).resolve().parent.parent


class TestGSLv06GraphicDesign(unittest.TestCase):
    def test_brand_poster_v06_exports_all_backends(self) -> None:
        poster = REPO / "examples" / "brand_poster_v06" / "poster.gsl"
        raw = poster.read_text(encoding="utf-8")
        gir = SemanticCompiler(base_dir=poster.parent).compile(parse_file(poster), raw_source=raw)

        # Verify GIR round-trip preserves v0.6 fields
        gir_rt = GIRDocument.from_json(gir.to_json())
        self.assertEqual(gir_rt.id, "brand_poster_v06")

        svg = export_svg_string(gir)
        self.assertIn("<linearGradient", svg)
        self.assertIn("<radialGradient", svg)
        self.assertIn("<feDropShadow", svg)
        self.assertIn("mix-blend-mode:screen", svg)
        self.assertIn("stroke-dasharray", svg)
        self.assertIn("letter-spacing", svg)
        self.assertIn('text-decoration="underline"', svg)
        self.assertIn('id="repo_qr"', svg)
        self.assertIn('id="asset_id"', svg)

        with tempfile.TemporaryDirectory() as td:
            png_path, (pw, ph) = render_raster(gir, Path(td) / "poster.png", fmt="png", ppi=72.0)
            self.assertTrue(png_path.exists())
            self.assertGreater(pw, 500)
            self.assertGreater(ph, 700)

            pdf_path = export_pdf(gir, Path(td) / "poster.pdf")
            self.assertTrue(pdf_path.exists())
            reader = PdfReader(str(pdf_path))
            root = reader.trailer["/Root"].get_object()
            self.assertIn("/Metadata", root)
            xmp = root["/Metadata"].get_object().get_data().decode("utf-8")
            self.assertIn("pdfxid:GTS_PDFXVersion", xmp)
            self.assertIn("PDF/X-4", xmp)
            res = reader.pages[0]["/Resources"].get_object()
            self.assertIn("/Shading", res)
            extg = res["/ExtGState"].get_object()
            self.assertIn("/GS_BM_Screen", extg)
            self.assertEqual(str(extg["/GS_BM_Screen"].get_object()["/BM"]), "/Screen")

    def test_packaging_label_swatches_and_spot_plate(self) -> None:
        label = REPO / "examples" / "packaging_label" / "label.gsl"
        raw = label.read_text(encoding="utf-8")
        gir = SemanticCompiler(base_dir=label.parent).compile(parse_file(label), raw_source=raw)
        self.assertEqual(gir.id, "packaging_label")

        with tempfile.TemporaryDirectory() as td:
            pdf_path = export_pdf(gir, Path(td) / "label.pdf")
            reader = PdfReader(str(pdf_path))
            res = reader.pages[0]["/Resources"].get_object()
            self.assertIn("/CS_Spot_DieCut", res["/ColorSpace"].get_object())
            svg = export_svg_string(gir)
            self.assertIn('id="ean_code"', svg)
            self.assertIn('id="trace_qr"', svg)

    def test_barcodes_and_qr_encoders(self) -> None:
        mods = encode_code128("GSL-2027")
        self.assertGreater(len(mods), 80)
        self.assertTrue(mods[0])   # Start bar is dark
        self.assertTrue(mods[-1])  # Stop bar is dark

        qr = encode_qr("https://gsl-lang.org", border=2)
        self.assertEqual(len(qr), len(qr[0]))
        self.assertIn(len(qr), (25, 29, 33, 37))  # Versions 1..4 + 2*2 border
        # Top-left finder corner (with 2-module quiet border) is dark
        self.assertTrue(qr[2][2])
        self.assertFalse(qr[0][0])

    def test_dxf_dieline_importer_compiles(self) -> None:
        dxf = "\n".join([
            "0", "SECTION", "2", "ENTITIES",
            "0", "LINE", "10", "0", "20", "0", "11", "90", "21", "0",
            "0", "CIRCLE", "10", "45", "20", "25", "40", "10",
            "0", "LWPOLYLINE", "70", "1", "10", "5", "20", "5", "10", "85", "20", "5", "10", "85", "20", "50",
            "0", "ENDSEC",
        ])
        gsl_src = import_dxf_to_gsl_plate(dxf)
        gir = SemanticCompiler(base_dir=".").compile(parse_source(gsl_src, filename="dieline.gsl"), raw_source=gsl_src)
        self.assertEqual(gir.id, "dxf_dieline")
        self.assertEqual(len(gir.pages[0].layers[0].nodes), 3)

    def test_ai_design_generator_all_presets(self) -> None:
        for preset in DESIGN_PRESETS:
            res = generate_design_gsl(prompt=f"Create a modern {preset}", design_type=preset, palette_name="luxury")
            gir = SemanticCompiler(base_dir=".").compile(parse_source(res["source"], filename=f"{preset}.gsl"), raw_source=res["source"])
            svg = export_svg_string(gir)
            self.assertIn("<svg", svg)
            if preset == "invoice":
                self.assertIn("invoice_items_r0_c0_bg", svg)
                self.assertIn("Print Production", svg)
            elif preset == "menu":
                self.assertIn("menu_items_r0_c0_bg", svg)
                self.assertIn("Matcha Latte", svg)

    def test_ai_critique_contrast_and_patches(self) -> None:
        # Bad contrast: white text on white background + missing bleed
        bad_gsl = """
        document bad_design {
          size: 100mm 100mm;
          bleed: 3mm;
          safe-inset: 8mm;
          page front {
            layer l1 {
              rect bg { at: 0mm 0mm; size: 100mm 100mm; fill: white; }
              text t1 { content: "Invisible"; at: 1mm 1mm; size: 80mm 10mm; font-size: 12pt; fill: white; }
              text t2 { content: "Same size"; at: 12mm 30mm; size: 60mm 10mm; font-size: 12pt; fill: black; }
            }
          }
        }
        """
        gir = SemanticCompiler(base_dir=".").compile(parse_source(bad_gsl, filename="bad.gsl"), raw_source=bad_gsl)
        rep = critique_gir(gir)
        self.assertLess(rep["score"], 80)
        cats = {f["category"] for f in rep["findings"]}
        self.assertIn("contrast", cats)
        self.assertIn("print-bleed", cats)
        self.assertIn("safe-margin", cats)
        self.assertIn("typography-hierarchy", cats)
        self.assertTrue(rep["suggested_patches"])
        self.assertEqual(rep["suggested_patches"][0]["op"], "set-prop")
        self.assertEqual(rep["suggested_patches"][0]["node_id"], "t1")
        self.assertEqual(rep["suggested_patches"][0]["property"], "fill")
        self.assertEqual(rep["suggested_patches"][0]["value"], "black")
        self.assertGreater(contrast_ratio((0, 0, 0), (255, 255, 255)), 20.0)

        # Verify one-click /api/patch auto-fix improves score
        p_code, p_resp = process_api_request("/api/patch", {"source": bad_gsl, "patches": rep["suggested_patches"]})
        self.assertEqual(p_code, 200)
        self.assertTrue(p_resp["ok"])
        c_code, c_resp = process_api_request("/api/critique", {"source": p_resp["source"]})
        self.assertEqual(c_code, 200)
        self.assertGreater(c_resp["critique"]["score"], rep["score"])

    def test_studio_api_design_and_critique(self) -> None:
        code, resp = process_api_request("/api/design", {"prompt": "Luxury gold business card", "brand": "OMEGA"})
        self.assertEqual(code, 200)
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["preset"], "card")
        self.assertEqual(resp["palette"], "luxury")
        self.assertIn("<svg", resp["svg"])

        code2, resp2 = process_api_request("/api/critique", {"source": resp["source"]})
        self.assertEqual(code2, 200)
        self.assertTrue(resp2["ok"])
        self.assertIn("score", resp2["critique"])

        # Verify interactive drag-style set-prop patch via /api/patch
        code3, resp3 = process_api_request(
            "/api/patch",
            {"source": resp["source"], "patches": [{"op": "set-prop", "node_id": "main_title", "property": "at", "value": "10mm 14mm"}]},
        )
        self.assertEqual(code3, 200)
        self.assertTrue(resp3["ok"])
        self.assertIn("10mm 14mm", resp3["source"])

    def test_cli_design_and_critique(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_gsl = Path(td) / "gen.gsl"
            rc = cli_main(["design", "--prompt", "Vibrant AI event poster", "--out", str(out_gsl)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_gsl.exists())

            rc2 = cli_main(["critique", str(out_gsl), "--json"])
            self.assertEqual(rc2, 0)

    def test_table_primitive_exports_all_backends(self) -> None:
        inv = REPO / "examples" / "invoice_table" / "invoice.gsl"
        raw = inv.read_text(encoding="utf-8")
        gir = SemanticCompiler(base_dir=inv.parent).compile(parse_file(inv), raw_source=raw)
        svg = export_svg_string(gir)
        self.assertIn("INVOICE #2027-042", svg)
        self.assertIn("line_items_r0_c0_bg", svg)
        self.assertIn("A4 Poster Print", svg)
        self.assertIn("300.00", svg)
        with tempfile.TemporaryDirectory() as td:
            png_p, _ = render_raster(gir, Path(td) / "inv.png", ppi=72.0)
            pdf_p = export_pdf(gir, Path(td) / "inv.pdf")
            self.assertTrue(png_p.exists())
            self.assertTrue(pdf_p.exists())

    def test_multicolumn_text_and_letter_spacing_parity(self) -> None:
        gsl_src = """
        document editorial {
          size: 210mm 297mm;
          page front {
            layer body {
              text article {
                content: "Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu";
                at: 15mm 20mm;
                size: 180mm 60mm;
                font-family: "Noto Sans";
                font-size: 11pt;
                letter-spacing: 2pt;
                columns: 2;
                column-gap: 8mm;
                fill: black;
              }
            }
          }
        }
        """
        gir = SemanticCompiler(base_dir=".").compile(parse_source(gsl_src, filename="ed.gsl"), raw_source=gsl_src)
        svg = export_svg_string(gir)
        self.assertIn("article_col1", svg)
        self.assertIn("article_col2", svg)
        self.assertIn("letter-spacing", svg)
        with tempfile.TemporaryDirectory() as td:
            png_p, _ = render_raster(gir, Path(td) / "ed.png", ppi=72.0)
            pdf_p = export_pdf(gir, Path(td) / "ed.pdf")
            self.assertTrue(png_p.exists())
            self.assertTrue(pdf_p.exists())
            stream = PdfReader(str(pdf_p)).pages[0].get_contents().get_data().decode("latin1")
            self.assertIn("Tc", stream)

    def test_rotate_property_all_backends(self) -> None:
        gsl_src = """
        document badge_doc {
          size: 100mm 100mm;
          page front {
            layer l1 {
              rect ribbon {
                at: 20mm 35mm;
                size: 60mm 16mm;
                fill: #dc2626;
                rotate: -15deg;
              }
              text stamp {
                content: "SALE";
                at: 20mm 38mm;
                size: 60mm 12mm;
                font-family: "Noto Sans";
                font-size: 14pt;
                font-weight: 800;
                text-align: center;
                fill: white;
                rotate: -15deg;
              }
            }
          }
        }
        """
        gir = SemanticCompiler(base_dir=".").compile(parse_source(gsl_src, filename="rot.gsl"), raw_source=gsl_src)
        gir_rt = GIRDocument.from_json(gir.to_json())
        self.assertAlmostEqual(gir_rt.pages[0].layers[0].nodes[0].rotate_deg, -15.0)
        svg = export_svg_string(gir)
        self.assertIn('transform="rotate(-15.000', svg)
        with tempfile.TemporaryDirectory() as td:
            png_p, _ = render_raster(gir, Path(td) / "rot.png", ppi=72.0)
            pdf_p = export_pdf(gir, Path(td) / "rot.pdf")
            self.assertTrue(png_p.exists())
            self.assertTrue(pdf_p.exists())

    def test_polygon_and_star_primitives_all_backends(self) -> None:
        gsl_src = """
        document shapes_doc {
          size: 120mm 80mm;
          page front {
            layer art {
              polygon hex {
                at: 35mm 40mm;
                sides: 6;
                radius: 18mm;
                fill: #2563eb;
                stroke: #1e3a8a;
                stroke-width: 0.6mm;
              }
              star badge {
                at: 85mm 40mm;
                sides: 5;
                inner-radius: 9mm;
                outer-radius: 20mm;
                fill: #f59e0b;
                rotate: 12deg;
              }
            }
          }
        }
        """
        comp = SemanticCompiler(base_dir=".")
        gir = comp.compile(parse_source(gsl_src, filename="shapes.gsl"), raw_source=gsl_src)
        self.assertEqual(len([d for d in comp.diagnostics if d.severity == "warning"]), 0)
        svg = export_svg_string(gir)
        self.assertIn('id="hex"', svg)
        self.assertIn('id="badge"', svg)
        self.assertIn("<path ", svg)
        with tempfile.TemporaryDirectory() as td:
            png_p, _ = render_raster(gir, Path(td) / "shapes.png", ppi=72.0)
            pdf_p = export_pdf(gir, Path(td) / "shapes.pdf")
            self.assertTrue(png_p.exists())
            self.assertTrue(pdf_p.exists())

    def test_pdf_layer_blend_mode(self) -> None:
        gsl_src = """
        document lbm {
          size: 100mm 100mm;
          page front {
            layer base {
              rect r0 { at: 0mm 0mm; size: 100mm 100mm; fill: #fef3c7; }
            }
            layer overlay_layer {
              blend: multiply;
              rect r1 { at: 20mm 20mm; size: 60mm 60mm; fill: #2563eb; }
            }
          }
        }
        """
        gir = SemanticCompiler(base_dir=".").compile(parse_source(gsl_src, filename="lbm.gsl"), raw_source=gsl_src)
        with tempfile.TemporaryDirectory() as td:
            pdf_p = export_pdf(gir, Path(td) / "lbm.pdf")
            extg = PdfReader(str(pdf_p)).pages[0]["/Resources"].get_object()["/ExtGState"].get_object()
            self.assertIn("/GS_BM_Multiply", extg)
            self.assertEqual(str(extg["/GS_BM_Multiply"].get_object()["/BM"]), "/Multiply")
