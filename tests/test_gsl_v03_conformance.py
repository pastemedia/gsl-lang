"""GSL v0.3 conformance test suite: Step-and-Repeat & Saddle-Stitch imposition, CMYK+Spot separations, TAC heatmap."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from pypdf import PdfReader

from gsl.cli import main as cli_main
from gsl.imposition import (
    compute_saddle_stitch_spreads,
    impose_saddle_stitch,
    impose_step_and_repeat,
)
from gsl.parser import parse_file
from gsl.semantics import SemanticCompiler
from gsl.separations import generate_separations
from gsl.units import Length

ROOT = Path(__file__).resolve().parent.parent


class TestGSLv03Conformance(unittest.TestCase):
    def test_step_and_repeat_business_cards_on_sra3(self):
        card_path = ROOT / "examples" / "business_card" / "card.gsl"
        gir = SemanticCompiler(base_dir=card_path.parent).compile(parse_file(card_path))

        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "cards_sra3.pdf"
            summary = impose_step_and_repeat(gir, out_pdf, sheet="SRA3", gutter_mm=6.0, margin_mm=12.0)
            self.assertEqual(summary.sheets_generated, 1)
            # SRA3 (320x450) fits 3 cols x 6 rows = 18-up (with colour bar & 6mm gutters)
            self.assertGreaterEqual(summary.items_per_sheet, 18)
            reader = PdfReader(str(out_pdf))
            self.assertEqual(len(reader.pages), 1)
            mb = reader.pages[0].mediabox
            self.assertAlmostEqual(float(mb.width), Length.from_value(320, "mm").pt, places=1)
            self.assertAlmostEqual(float(mb.height), Length.from_value(450, "mm").pt, places=1)

    def test_saddle_stitch_spread_math_and_pdf(self):
        # Classic 8-page saddle-stitch signature: (8,1), (2,7), (6,3), (4,5) [0-based]
        self.assertEqual(
            compute_saddle_stitch_spreads(8),
            [(7, 0), (1, 6), (5, 2), (3, 4)],
        )
        # 6-page job pads to 8 with 2 blanks (None)
        self.assertEqual(
            compute_saddle_stitch_spreads(6),
            [(None, 0), (1, None), (5, 2), (3, 4)],
        )

        booklet_path = ROOT / "examples" / "multipage_booklet" / "booklet.gsl"
        gir = SemanticCompiler(base_dir=booklet_path.parent).compile(parse_file(booklet_path))
        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "booklet_imposed.pdf"
            summary = impose_saddle_stitch(gir, out_pdf, sheet="SRA3-LANDSCAPE", creep_per_sheet_mm=0.2)
            self.assertEqual(summary.sheets_generated, 2)  # 2-page doc pads to 4 -> 2 spreads (front/back)
            reader = PdfReader(str(out_pdf))
            self.assertEqual(len(reader.pages), 2)

    def test_cmyk_and_spot_separations_and_tac(self):
        card_path = ROOT / "examples" / "business_card" / "card.gsl"
        gir = SemanticCompiler(base_dir=card_path.parent).compile(parse_file(card_path))

        with tempfile.TemporaryDirectory() as tmp:
            rep = generate_separations(gir, Path(tmp), ppi=100.0, tac_limit=300.0)
            self.assertIn("C", rep.plates)
            self.assertIn("M", rep.plates)
            self.assertIn("Y", rep.plates)
            self.assertIn("K", rep.plates)
            # Technical plate @plate die-cut with ink-name "DieCut" must appear as its own separation!
            self.assertIn("DieCut", rep.plates)
            self.assertTrue((Path(tmp) / "plate_DieCut.png").exists())
            self.assertTrue((Path(tmp) / "tac_heatmap.png").exists())
            self.assertEqual(rep.tac_exceeded_pixels, 0)

    def test_cli_impose_and_separate(self):
        card_path = str(ROOT / "examples" / "business_card" / "card.gsl")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            rc1 = cli_main(["impose", card_path, "--mode", "step-and-repeat", "--sheet", "SRA3", "--out", str(tmp_p / "imp.pdf")])
            self.assertEqual(rc1, 0)
            self.assertTrue((tmp_p / "imp.pdf").exists())

            rc2 = cli_main(["separate", card_path, "--out-dir", str(tmp_p / "seps"), "--ppi", "100"])
            self.assertEqual(rc2, 0)
            self.assertTrue((tmp_p / "seps" / "plate_C.png").exists())
            self.assertTrue((tmp_p / "seps" / "plate_DieCut.png").exists())


if __name__ == "__main__":
    unittest.main()
