from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


TITLE = '''text title {
    at: 10mm 10mm; size: 80mm 25mm; content: "MMMMMMMM";
    font-family: "DejaVu Sans"; font-size: 28pt; font-weight: 700; fill: #ffffff;
}'''


class VisualReview(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.brief = self.root / "test.gslbrief"
        self.brief.write_text('@brief "Poster" {size:100mm 50mm; contrast: p title 4.5;}')

    def project(self, body):
        return GSLProject('@version 0.8; document d { size:100mm 50mm; page p { ' + body + ' } }', self.root)

    def test_photo_and_verified_brand_repair(self):
        # White on a light photo. The approved ink should restore contrast.
        Image.new("RGB", (1200, 600), "#eeeeee").save(self.root / "photo.jpg")
        profile = self.root / "press.gslbrand"
        profile.write_text('@tokens press { white: #ffffff; ink: #123456; }')
        project = self.project('image background {size:100mm 50mm; src:asset("photo.jpg");}' + TITLE)
        result = project.review(brief=self.brief, profile=profile)
        self.assertFalse(result["passed"])
        self.assertEqual([d["code"] for d in result["diagnostics"] if d["severity"] == "error"],
                         ["GSL-VIS-003"])
        measurement, = result["contrast"]
        self.assertEqual(measurement["suggested_fill"], "#123456")
        self.assertGreater(measurement["sample_pixels"], 100)
        self.assertEqual(measurement["below_threshold_pixels"], measurement["sample_pixels"])
        project.patch([{"op": "set-prop", "node_id": "title", "property": "fill",
                        "value": measurement["suggested_fill"]}], expected_revision=result["revision"])
        self.assertTrue(project.review(brief=self.brief, profile=profile)["passed"])

    def test_gradient_and_partial_cover(self):
        gradient = 'rect paper { size:100mm 50mm; fill:linear-gradient(90deg, #000000, #ffffff); }'
        report = self.project(gradient + TITLE).review(brief=self.brief)
        measured, = report["contrast"]
        self.assertFalse(measured["passed"])
        self.assertTrue(0 < measured["below_threshold_pixels"] < measured["sample_pixels"])
        self.assertGreater(measured["problem_box_mm"][0], 30)
        self.assertNotIn("suggested_fill", measured)
        background = 'rect paper { size:100mm 50mm; fill:#000000; }'
        cover = 'rect cover { size:40mm 50mm; fill:#000000; }'
        report = self.project(background + TITLE + cover).review(brief=self.brief)
        measured, = report["contrast"]
        self.assertEqual(measured["min_ratio"], 1)
        self.assertLess(measured["problem_box_mm"][2], 41)
        self.assertNotIn("suggested_fill", measured)
        self.assertFalse(report["passed"])

    def test_nested_rotation_and_opacity(self):
        body = 'rect paper { size:100mm 50mm; fill:#000000; } group rotated { rotate:5deg; ' + TITLE + ' }'
        report = self.project(body).review(brief=self.brief)
        self.assertTrue(report["passed"], report)
        self.assertFalse(any(item["category"] == "contrast" for item in report["advisory"]))
        self.assertFalse(self.project(body.replace("rotate:", "opacity:0.1; rotate:")).review(brief=self.brief)["passed"])

    def test_invalid_and_unmeasurable(self):
        for raw in ("title 0", "title 22", "title 4.5mm", "4.5", "p q r 3"):
            with self.subTest(raw=raw), self.assertRaises(GSLError):
                parse_brief('@brief "Poster" {size:100mm 50mm; contrast:' + raw + ';}')
        for body, code in [(TITLE.replace("title", "other"), "GSL-VIS-001"),
                           (TITLE.replace("MMMMMMMM", ""), "GSL-VIS-002")]:
            result = self.project(body).review(brief=self.brief)
            self.assertIn(code, [d["code"] for d in result["diagnostics"]])
            self.assertFalse(result["passed"])
