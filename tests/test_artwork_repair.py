from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


CARD = Path(__file__).resolve().parents[1] / "examples" / "a4_poster" / "press-card.gsl"


class ArtworkRepair(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.brief = Path(folder.name) / "job.gslbrief"

    def rules(self, rules):
        self.brief.write_text('@brief "Artwork" { size:100mm 80mm; ' + rules + '}')
        return self.brief

    def project(self, body):
        return GSLProject('@version 0.8; document d { size:100mm 80mm; page p {' + body + '}}')

    def test_image_group_circle_and_repeated_review(self):
        good = CARD.read_text()
        draft = (good.replace("9mm 15mm", "6mm 20mm").replace("9mm 70mm", "12mm 65mm")
                 .replace("126mm 83mm", "92mm 67mm"))
        project = GSLProject(draft, CARD.parent)
        brief = CARD.with_suffix(".gslbrief")
        result = project.review(brief=brief)
        self.assertFalse(result["passed"])
        self.assertTrue(any(not a["passed"] for a in result["visible_area"]))
        fixed, report = project.repair(brief=brief)
        self.assertTrue(report["passed"], report)
        self.assertEqual(fixed.source, good)
        self.assertEqual(project.source, draft)
        self.assertEqual(len(report["visible_area"]), 3)
        self.assertTrue(all(a["passed"] for a in report["visible_area"]))

    def test_shape_origins_and_local_path_bounds(self):
        for kind, fields, at in [
            ("circle", "radius:5mm;", "10mm 10mm"),
            ("ellipse", "size:20mm 10mm;", "5mm 5mm"),
            ("rect", "size:20mm 10mm; rotate:90deg;", "0mm 10mm"),
            ("path", 'd:"M -4 -3 L 6 -3 L 2 7 Z";', "9mm 8mm"),
            ("polygon", "radius:5mm; sides:4;", "10mm 10mm"),
            ("star", "outer-radius:5mm; sides:4;", "10mm 10mm"),
        ]:
            with self.subTest(kind=kind):
                project = self.project(kind + " shape {at:0mm 0mm;" + fields + " fill:red;}")
                fixed, report = project.repair(brief=self.rules("inside:p shape 5mm;"))
                self.assertTrue(report["passed"], report)
                self.assertEqual(fixed.source, project.source.replace("0mm 0mm", at))

    def test_partial_and_complete_occlusion_and_recovery(self):
        project = self.project("rect photo {at:10mm 10mm; size:40mm 20mm; fill:red;}"
                               "rect cover {at:30mm 10mm; size:40mm 20mm; fill:blue;}")
        brief = self.rules("visible-area:p photo 95%; left-of:p photo cover 2mm;")
        result = project.review(brief=brief)
        self.assertAlmostEqual(result["visible_area"][0]["visible_percent"], 50, delta=.3)
        self.assertIn("problem_box_mm", result["visible_area"][0])
        fixed, report = project.repair(brief=brief)
        self.assertEqual(report["visible_area"][0]["visible_percent"], 100)
        self.assertIn("at:52mm 10mm", fixed.source)
        hidden = GSLProject(project.source.replace("30mm 10mm", "10mm 10mm"))
        brief = self.rules("visible-area:p photo 1%;")
        copy, report = hidden.repair(brief=brief)
        self.assertIsNone(copy)
        self.assertEqual(report["visible_area"][0]["changed_pixels"], 0)
        with self.assertRaises(GSLError):
            hidden.export_pdf(self.brief.with_suffix(".pdf"), brief=brief)

    def test_group_moves_without_rewriting_local_children(self):
        body = "group badge {at:90mm 70mm; size:20mm 20mm; circle seal {at:10mm 10mm; radius:8mm; fill:red;}}"
        project = self.project(body)
        brief = self.rules("inside:p badge 5mm; visible-area:p seal 99%;")
        fixed, report = project.repair(brief=brief)
        self.assertTrue(report["passed"], report)
        self.assertEqual(fixed.source, project.source.replace("90mm 70mm", "75mm 55mm"))

    def test_locked_impossible_invisible_and_unresolved(self):
        body = "rect card {at:1mm 1mm; size:40mm 40mm; fill:red;}"
        for content, rule in [
            ("layer art {locked:true;" + body + "}", "inside:p card 5mm;"),
            (body, "inside:p card 30mm;"),
            (body, "visible-area:p missing 100%;"),
            (body.replace("red", "white"), "visible-area:p card 10%;"),
            (body.replace("1mm 1mm", "120mm 120mm"), "visible-area:p card 10%;"),
        ]:
            with self.subTest(content=content, rule=rule):
                fixed, report = self.project(content).repair(brief=self.rules(rule))
                self.assertIsNone(fixed)
                self.assertEqual(report["attempted_changes"], [])

    def test_invalid_declarations(self):
        for rule in ("inside:p a -1mm;", "inside:a 1mm;", "inside:p a 1pt;", "visible-area:p a 0%;",
                     "visible-area:p a 90;", "visible-area:p a 101%;"):
            with self.subTest(rule=rule), self.assertRaises(GSLError):
                parse_brief(self.rules(rule).read_text())
