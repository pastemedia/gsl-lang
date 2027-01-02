from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pypdf import PdfReader

from gsl.autonomous import create, parse_design
from gsl.brief import read_brief
from gsl.diagnostics import GSLError
from gsl.units import Length


class PhysicalDesign(unittest.TestCase):
    def test_large_format_length_and_finish(self):
        self.assertEqual(Length.from_value("1", "ft"), Length.from_value("12", "in"))
        self.assertEqual(Length.from_value("2", "m"), Length.from_value("200", "cm"))
        with TemporaryDirectory() as folder:
            out = Path(folder)/"launch"
            report = create(Path(__file__).resolve().parents[1]/"examples/briefs/flex.gsldesign", out)
            self.assertTrue(report["passed"], report)
            page = PdfReader(out/"design.pdf").pages[0]
            self.assertAlmostEqual(float(page.mediabox.width), 12*12*72)
            self.assertAlmostEqual(float(page.mediabox.height), 6*12*72)
            spec = read_brief(out/"checks.gslbrief")
            self.assertEqual(spec.minimum, 377)
            self.assertEqual(spec.inset, 50)
            for concept in report["concepts"]:
                if concept["passed"]:
                    self.assertGreaterEqual(min(concept["fonts_pt"].values()), spec.minimum)

    def test_physical_defaults_and_overrides(self):
        def parse(fields):
            return parse_design('@design "Test" {' + fields + ' headline: example "Test";}')[3]
        self.assertEqual(parse("type:poster;").width, 297)
        self.assertEqual(parse("type:leaflet;").height, 210)
        self.assertEqual(parse("type:invitation;").width, 127)
        self.assertEqual(parse("type:business-card;").inset, 4)
        self.assertEqual(parse("type:certificate;").minimum, 12)
        spec = parse("type:billboard; size:3m 5ft; safe-inset:90mm; finishing:eyelets; viewing-distance:2m; min-font-size:80pt;")
        self.assertEqual((spec.width, spec.height, spec.inset, spec.minimum), (3000, 1524, 90, 80))
        self.assertEqual(parse("type:poster;finishing:hem;safe-inset:2mm;").inset, 25)
        for field in ("type:unknown;", "type:billboard;", "type:poster; viewing-distance:0m;",
                      "type:invitation;finishing-inset:120mm;", "size:640px 480px; finishing:hem;",
                      "type:poster;finishing:eyelets;finishing:hem;", "size:1m 1m;viewing-distance:12;"):
            with self.subTest(field=field), self.assertRaises(GSLError):
                parse(field)

    def test_invitation_optical_spacing(self):
        with TemporaryDirectory() as folder:
            out = Path(folder)/"card"
            report = create(Path(__file__).resolve().parents[1]/"examples/briefs/invitation.gsldesign", out)
            self.assertTrue(report["passed"], report)
            source = (out/"design.gsl").read_text()
            self.assertIn("text-align:center", source)
            self.assertIn("rect frame_1", source)
            self.assertIn('font-family:"DejaVu Serif"', source)
            chosen = next(c for c in report["concepts"] if c["layout"] == report["selected"])
            self.assertIn("center-lines", [c["reason"] for c in chosen["changes"]])
