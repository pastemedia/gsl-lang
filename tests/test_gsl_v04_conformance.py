"""GSL v0.4 conformance test suite: duplex imposition, ICC/press soft-proofing, Python SDK, and AI benchmark."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from pypdf import PdfReader

from benchmarks.bench_gsl_vs_html import run_benchmark
from gsl.cli import main as cli_main
from gsl.imposition import impose_step_and_repeat
from gsl.parser import parse_file, parse_source
from gsl.proofing import generate_soft_proof
from gsl.sdk import GSLProject
from gsl.semantics import SemanticCompiler

ROOT = Path(__file__).resolve().parent.parent


class TestGSLv04Conformance(unittest.TestCase):
    def test_duplex_step_and_repeat_sra3(self):
        duplex_path = ROOT / "examples" / "business_card" / "card_duplex.gsl"
        gir = SemanticCompiler(base_dir=duplex_path.parent).compile(parse_file(duplex_path))
        self.assertEqual(len(gir.pages), 2)

        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "duplex_sra3.pdf"
            summary = impose_step_and_repeat(
                gir,
                out_pdf,
                sheet="SRA3",
                gutter_mm=6.0,
                duplex=True,
                back_offset_x_mm=0.25,
                back_offset_y_mm=-0.15,
            )
            self.assertTrue(summary.duplex)
            self.assertEqual(summary.sheets_generated, 2)
            reader = PdfReader(str(out_pdf))
            self.assertEqual(len(reader.pages), 2)
            p1 = reader.pages[0].extract_text() or ""
            p2 = reader.pages[1].extract_text() or ""
            self.assertIn("[FRONT]", p1)
            self.assertIn("[BACK]", p2)
            self.assertIn("+0.25", p2)

    def test_soft_proofing_and_out_of_gamut_detection(self):
        neon_src = """
        @version 0.4;
        document neon_test {
          size: 80mm 80mm;
          page p {
            rect neon_green {
              at: 10mm 10mm;
              size: 60mm 60mm;
              fill: rgb(0, 255, 20);
            }
          }
        }
        """
        gir = SemanticCompiler().compile(parse_source(neon_src))
        with tempfile.TemporaryDirectory() as tmp:
            out_png = Path(tmp) / "proof.png"
            rep = generate_soft_proof(gir, out_png, intent="relative-colorimetric", stock="uncoated", ppi=100)
            self.assertTrue(out_png.exists())
            self.assertGreater(rep.out_of_gamut_pixels, 0)
            self.assertNotEqual(rep.lcms_version, "unknown")

    def test_python_sdk_facade_end_to_end(self):
        poster_path = ROOT / "examples" / "a4_poster" / "poster.gsl"
        proj = GSLProject.open(poster_path)
        self.assertTrue(proj.preflight().passed)
        proj.patch([{"op": "set-prop", "node_id": "heading", "property": "font-size", "value": "26pt"}])
        with tempfile.TemporaryDirectory() as tmp:
            pdf_out = proj.export_pdf(Path(tmp) / "sdk_out.pdf")
            self.assertTrue(pdf_out.exists())

    def test_cli_proof_and_ai_benchmark(self):
        poster_path = str(ROOT / "examples" / "a4_poster" / "poster.gsl")
        with tempfile.TemporaryDirectory() as tmp:
            rc = cli_main(["proof", poster_path, "--stock", "coated", "--ppi", "100", "--out", str(Path(tmp) / "p.png")])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "p.png").exists())

        bench = run_benchmark()
        self.assertGreater(bench["local_edit_patch"]["token_reduction_vs_full_gsl_percent"], 80.0)


if __name__ == "__main__":
    unittest.main()
