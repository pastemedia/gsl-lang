from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from gsl.autonomous import create
from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.regions import retained
from gsl.sdk import GSLProject


class Regions(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.brief = self.root / "checks.gslbrief"
        self.source = '''@version 0.8; document d {size:60mm 60mm; page front {
            image photo {at:10mm 10mm;size:40mm 40mm; fit:cover; src:asset("scene.png");}
        }}'''
        self.outline = "5% 5% 95% 5% 95% 20% 20% 20% 20% 95% 5% 95%"
        Image.new("RGB", (600, 600), "black").save(self.root / "scene.png")

    def rules(self, coords, extra=""):
        self.brief.write_text('@brief "Protect" {size:60mm 60mm; protect-region: front photo detail '
                              + coords + ';' + extra + '}')

    def test_invalid_regions(self):
        for coords in ("10% 20%", "5 5 15 15", "0% 20% 99% 101%", "20% 10% 10% 40%",
                       "0% 10% 10% 20% 20%", "1% 1% 2% 2% 3% 3%",
                       "0% 0% 90% 80% 10% 80% 70% 0%", "1% 1% 1% 1% 3% 2% 3% 1%",
                       "0% 0% 10% 20%; protect-region: front photo detail 1% 1% 2% 2%"):
            self.rules(coords)
            with self.subTest(coords=coords), self.assertRaises(GSLError):
                parse_brief(self.brief.read_text())

    def test_mixed_rules_without_vision(self):
        self.rules("0% 0% 15% 15%", "protect-subject: front photo face;")
        with patch.dict("sys.modules", {"cv2": None}):
            report = GSLProject(self.source, self.root).review(brief=self.brief)
        self.assertFalse(report["passed"])
        self.assertIn("GSL-CROP-001", [d["code"] for d in report["diagnostics"]])
        self.assertEqual(report["subjects"][0]["label"], "detail")

    def test_rectangle_repairs_without_detector(self):
        Image.new("RGB", (1200, 600), "black").save(self.root / "scene.png")
        self.rules("80% 20% 95% 75%")
        project = GSLProject(self.source, self.root)
        with patch.dict("sys.modules", {"cv2": None}):
            self.assertEqual(project.review(brief=self.brief)["subjects"][0]["retained"], 0)
            fixed, result = project.repair(brief=self.brief)
        self.assertTrue(result["passed"], result)
        self.assertIn("crop-anchor: right", fixed.source)
        self.assertEqual(result["subjects"][0]["box"], [.8, .2, .95, .75])

    def test_polygon_crop_fraction_and_repair(self):
        Image.new("RGB", (1200, 600), "black").save(self.root / "scene.png")
        self.rules("50% 0% 100% 0% 50% 100%")
        project = GSLProject(self.source, self.root)
        self.assertAlmostEqual(project.review(brief=self.brief)["subjects"][0]["retained"], .75)
        fixed, report = project.repair(brief=self.brief)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["subjects"][0]["visible"], 1)
        self.assertIn("crop-anchor: right", fixed.source)

    def test_disconnected_intersections(self):
        points = [(0, 0), (1, 0), (1, 1), (.8, 1), (.8, .2), (.2, .2), (.2, 1), (0, 1)]
        for outline in (points, points[::-1]):
            self.assertAlmostEqual(retained(outline, 0, .5, 1, 1), .2/.52)
            self.assertEqual(retained(outline, .3, .3, .7, .7), 0)

    def test_concave_region_and_checked_export(self):
        self.rules(self.outline)
        def covered(x, y):
            bar = f"rect bar {{at:{x}mm {y}mm; size:5mm 5mm; fill:white;}}"
            return GSLProject(self.source.replace("}}", bar+"}}"), self.root)

        free = covered(25, 25).review(brief=self.brief)
        self.assertTrue(free["passed"], free)
        self.assertEqual(free["subjects"][0]["visible"], 1)
        project = covered(13, 25)
        report = project.review(brief=self.brief)
        self.assertFalse(report["passed"])
        subject = report["subjects"][0]
        self.assertGreater(subject["obscured"], .05)
        self.assertEqual(subject["frame_obstructions"][0]["node_id"], "bar")
        with self.assertRaises(GSLError):
            project.export_pdf(self.root / "blocked.pdf", brief=self.brief)
        fixed, result = project.repair(brief=self.brief, auto_layout=True)
        self.assertIsNotNone(fixed, result)
        self.assertGreaterEqual(result["subjects"][0]["visible"], .99)

    def test_nested_mask_clips_polygon(self):
        self.rules("70% 30% 90% 40% 75% 60%")
        mask = "mask window {at:0mm 0mm; rect aperture {at:0mm 0mm; size:30mm 60mm;}"
        project = GSLProject(self.source.replace("image photo", mask+"image photo")+"}", self.root)
        before = project.review(brief=self.brief)
        self.assertFalse(before["passed"])
        self.assertEqual(before["subjects"][0]["clipped"], 1)
        self.assertEqual(before["subjects"][0]["obscured"], 0)
        self.assertIn("GSL-CROP-003", [d["code"] for d in before["diagnostics"]])

    def test_reject_invalid_agent_data(self):
        job = self.root / "event.gsldesign"
        job.write_text('@design "Opening" {size:60mm 60mm; hero: photo "scene.png";}')
        digest = sha256((self.root/"scene.png").read_bytes()).hexdigest()
        base = dict(image_id="photo", sha256=digest, label="seal", points=[[0, 0], [80, 50]])
        for changes in ({"image_id": "unknown"}, {"label": "seal; size: 1mm 1mm"},
                        {"points": [[False, 0], [80, 50]]}, {"points": [[0, 0], [80, float("nan")]]},
                        {"extra": True}, {"sha256": "wrong"}):
            with self.subTest(changes=changes), self.assertRaises(GSLError):
                create(job, self.root/"out", regions=[dict(base, **changes)])
            self.assertFalse((self.root/"out").exists())

    def test_campaign_reuses_polygon_and_empty_space(self):
        job = self.root / "event.gsldesign"
        job.write_text('''@version 0.9; @campaign "Show" {
            output: square 320px 320px; output: card 50mm 50mm;
            prefer: overlay; hero: photo "scene.png"; headline: title "ART";
            protect-region: front photo emblem ''' + self.outline + '''; }''')
        out = self.root / "package"
        digest = sha256((self.root/"scene.png").read_bytes()).hexdigest()
        annotations = [dict(image_id="photo", sha256=digest, label="seal", points=[[10, 10], [15, 15]])]
        result = create(job, out, regions=annotations)
        self.assertTrue(result["passed"], result)
        for name in ("square", "card"):
            report = json.loads((out / name / "report.json").read_text())
            overlay = report["concepts"][-1]
            self.assertTrue(overlay["passed"], overlay)
            self.assertEqual(overlay["subjects"][0]["label"], "emblem")
            self.assertEqual(overlay["subjects"][0]["visible"], 1)
            self.assertEqual(overlay["subjects"][1]["label"], "seal")
            self.assertEqual(json.loads((out/name/"regions.json").read_text()), annotations)
            self.assertEqual(report["selected"], "overlay")
            self.assertIn("protect-region:", (out / name / "checks.gslbrief").read_text())
