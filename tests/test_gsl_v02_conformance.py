"""GSL v0.2 conformance test suite: master pages, templates, grid/flow layout, image adjustments, AI patch engine, and VDP batching."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image
from pypdf import PdfReader

from gsl.cli import main as cli_main
from gsl.exporters.pdf_exporter import export_pdf
from gsl.exporters.raster_exporter import render_raster
from gsl.parser import parse_file, parse_source
from gsl.patch import apply_patches
from gsl.semantics import SemanticCompiler
from gsl.vdp import run_vdp_batch_pdf

ROOT = Path(__file__).resolve().parent.parent


class TestGSLv02Conformance(unittest.TestCase):
    def test_multipage_master_template_and_flow_layout(self):
        booklet_path = ROOT / "examples" / "multipage_booklet" / "booklet.gsl"
        mod = parse_file(booklet_path)
        gir = SemanticCompiler(base_dir=booklet_path.parent).compile(mod)

        self.assertEqual(len(gir.pages), 2)
        self.assertEqual(gir.pages[0].master, "running_chrome")
        self.assertEqual(gir.pages[1].master, "running_chrome")

        # Master folio interpolation should produce Page 1 and Page 2
        p1_folio = [n for n in gir.pages[0].layers[0].nodes if n.id == "folio"][0]
        p2_folio = [n for n in gir.pages[1].layers[0].nodes if n.id == "folio"][0]
        self.assertIn("Page 1", p1_folio.content)
        self.assertIn("Page 2", p2_folio.content)

        # Grid flow on page 1 should place 2 template instances horizontally separated by gap
        grid = [n for n in gir.pages[0].layers[1].nodes if n.id == "feature_grid"][0]
        self.assertEqual(len(grid.children), 2)
        self.assertAlmostEqual(grid.children[0].x_mm, 0.0, places=3)
        self.assertGreater(grid.children[1].x_mm, 50.0)

        # Vertical flow on page 2 should stack row1 (y=0, h=18) and row2 (y=24) with 6mm gap
        stack = [n for n in gir.pages[1].layers[1].nodes if n.id == "stack"][0]
        self.assertAlmostEqual(stack.children[0].y_mm, 0.0, places=3)
        self.assertAlmostEqual(stack.children[1].y_mm, 24.0, places=3)

        # Multi-page PDF export must produce 2 pages
        with tempfile.TemporaryDirectory() as tmp:
            pdf_out = export_pdf(gir, Path(tmp) / "booklet.pdf", include_bleed=True, crop_marks=True)
            reader = PdfReader(str(pdf_out))
            self.assertEqual(len(reader.pages), 2)

    def test_vdp_batch_certificates_from_csv(self):
        tpl = ROOT / "examples" / "vdp_certificates" / "certificate.gsl"
        csv_path = ROOT / "examples" / "vdp_certificates" / "recipients.csv"
        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "certs_batch.pdf"
            _, page_count = run_vdp_batch_pdf(tpl, csv_path, out_pdf, include_bleed=True, crop_marks=True)
            self.assertEqual(page_count, 3)
            reader = PdfReader(str(out_pdf))
            self.assertEqual(len(reader.pages), 3)
            p1_txt = reader.pages[0].extract_text() or ""
            p3_txt = reader.pages[2].extract_text() or ""
            self.assertIn("Th. Tomba Singh", p1_txt)
            self.assertIn("OOP-2027-001", p1_txt)
            self.assertIn("K. Biren Meitei", p3_txt)
            self.assertIn("OOP-2027-003", p3_txt)

    def test_ai_first_ast_patch_engine(self):
        src = (ROOT / "examples" / "a4_poster" / "poster.gsl").read_text(encoding="utf-8")
        ops = [
            {"op": "set-prop", "node_id": "heading", "property": "font-size", "value": "28pt"},
            {"op": "set-token", "palette": "brand", "token": "accent", "value": "cmyk(0%, 100%, 100%, 0%)"},
            {"op": "add-node", "parent_id": "typography", "source": 'text badge { content: "NEW"; at: 15mm 42mm; font-size: 10pt; }'},
            {"op": "remove-node", "node_id": "footer_note"},
        ]
        patched = apply_patches(src, ops)
        self.assertIn("font-size: 28pt;", patched)
        self.assertIn("accent: cmyk(0%, 100%, 100%, 0%);", patched)
        self.assertIn("text badge", patched)
        self.assertNotIn("footer_note", patched)
        # Patched output must compile cleanly
        mod = parse_source(patched)
        gir = SemanticCompiler(base_dir=ROOT / "examples" / "a4_poster").compile(mod)
        self.assertEqual(gir.id, "poster")

    def test_nondestructive_image_adjustments_and_rounded_mask(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            # Vivid red square source image
            img_p = tmp_p / "red.png"
            Image.new("RGB", (300, 300), (240, 20, 20)).save(img_p)
            src = """
            @version 0.2;
            document fx {
              size: 100mm 100mm;
              page p {
                image hero {
                  src: asset("red.png");
                  at: 10mm 10mm;
                  size: 80mm 80mm;
                  fit: fill;
                  grayscale: true;
                  brightness: 1.1;
                  contrast: 1.2;
                  clip-radius: 10mm;
                }
              }
            }
            """
            mod = parse_source(src)
            gir = SemanticCompiler(base_dir=tmp_p).compile(mod)
            out_png, _ = render_raster(gir, tmp_p / "fx.png", ppi=100)
            with Image.open(out_png) as rendered:
                # Center pixel should be grayscale (R == G == B)
                cx, cy = rendered.size[0] // 2, rendered.size[1] // 2
                r, g, b = rendered.convert("RGB").getpixel((cx, cy))
                self.assertAlmostEqual(r, g, delta=2)
                self.assertAlmostEqual(g, b, delta=2)

    def test_cli_batch_and_patch(self):
        tpl = str(ROOT / "examples" / "vdp_certificates" / "certificate.gsl")
        csv_p = str(ROOT / "examples" / "vdp_certificates" / "recipients.csv")
        poster = str(ROOT / "examples" / "a4_poster" / "poster.gsl")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            rc = cli_main(["batch", tpl, "--data", csv_p, "--crop-marks", "--out", str(tmp_p / "out.pdf")])
            self.assertEqual(rc, 0)
            self.assertTrue((tmp_p / "out.pdf").exists())

            ops_p = tmp_p / "ops.json"
            ops_p.write_text(json.dumps([{"op": "set-prop", "node_id": "heading", "property": "font-size", "value": "26pt"}]))
            rc2 = cli_main(["patch", poster, "--ops", str(ops_p), "--out", str(tmp_p / "patched.gsl")])
            self.assertEqual(rc2, 0)
            self.assertIn("26pt", (tmp_p / "patched.gsl").read_text())


if __name__ == "__main__":
    unittest.main()
