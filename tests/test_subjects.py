import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


class SubjectRules(unittest.TestCase):
    def test_reject_incomplete_or_unknown_rules(self):
        for rule in ("p photo logo", "p photo face \"ref.png\"", "p photo bird", "p logo", "p i product 32"):
            with self.subTest(rule=rule), self.assertRaises(GSLError):
                parse_brief('@brief "Test" {size:100mm 60mm;protect-subject:' + rule + ';}')


@unittest.skipUnless(importlib.util.find_spec("cv2"), "install the vision extra")
class SubjectCrops(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.brief = self.root / "card.gslbrief"
        self.rules('logo "mark.png"')
        self.source = '''@version 0.8;document d {size:100mm 60mm; page p {
          image photo {at:10mm 10mm; size:12mm 12mm; fit:cover; src:asset("photo.png");}
        }}'''
        logo = Image.new("RGB", (40, 40), "white")
        pen = ImageDraw.Draw(logo)
        pen.ellipse((2, 2, 38, 38), fill="red")
        pen.polygon([(10, 8), (34, 20), (10, 32)], fill="blue")
        logo.save(self.root / "mark.png")
        image = Image.new("RGB", (480, 160), "white")
        image.paste(logo.resize((60, 60)), (370, 50))
        image.save(self.root / "photo.png")

    def rules(self, *values):
        body = "".join("protect-subject: p photo " + value + ";" for value in values)
        self.brief.write_text('@brief "Protect" {size:100mm 60mm;' + body + '}')

    def test_scaled_reference_crop_and_pdf_gate(self):
        project = GSLProject(self.source, self.root)
        before = project.review(brief=self.brief)
        self.assertFalse(before["passed"])
        self.assertEqual(before["subjects"][0]["retained"], 0)
        out = self.root / "card.pdf"
        out.write_bytes(b"previous")
        with self.assertRaises(GSLError):
            project.export_pdf(out, brief=self.brief)
        self.assertEqual(out.read_bytes(), b"previous")
        fixed, result = project.repair(brief=self.brief)
        self.assertTrue(result["passed"], result)
        self.assertIn("crop-anchor: right", fixed.source)
        self.assertEqual(result["subjects"][0]["retained"], 1)
        self.assertEqual(project.source, self.source)
        fixed.export_pdf(out, brief=self.brief)
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))

    def test_product_reference_and_multiple_subjects(self):
        self.rules('product "mark.png"', 'face')
        with patch("gsl.subjects._faces", return_value=[("face", (.05, .2, .15, .6))]) as detector:
            fixed, report = GSLProject(self.source, self.root).repair(brief=self.brief, auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertEqual(detector.call_count, 1)
        self.assertIn("fit:contain", fixed.source)
        self.assertEqual([s["retained"] for s in report["subjects"]], [1., 1.])

    def test_automatic_face_overrides_detail_score(self):
        with patch("gsl.subjects._faces", return_value=[("face", (.03, .2, .18, .6))]):
            fixed, report = GSLProject(self.source, self.root).repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertIn("crop-anchor: left", fixed.source)

    def test_missing_reference_model_or_detection_blocks_repair(self):
        with patch.dict(os.environ, {"GSL_MOBILENET_SSD": ""}):
            for rule in ('logo "../missing.png"', 'logo "missing.png"', 'product', 'face'):
                self.rules(rule)
                with self.subTest(rule=rule), patch("gsl.subjects._faces", return_value=[]):
                    fixed, result = GSLProject(self.source, self.root).repair(brief=self.brief, auto_layout=True)
                    self.assertIsNone(fixed)
                    self.assertIn("GSL-CROP-001", [d["code"] for d in result["diagnostics"]])

    def test_empty_detection_box_cannot_satisfy_required_product(self):
        self.rules('product')
        with patch("gsl.subjects._products", return_value=[("car", (1., .1, 1., .8))]):
            report = GSLProject(self.source, self.root).review(brief=self.brief)
        self.assertFalse(report["passed"])
        self.assertEqual(report["subjects"], [])
        self.assertIn("GSL-CROP-001", [d["code"] for d in report["diagnostics"]])

    def test_locked_or_manual_anchor_reports_but_never_overwrites(self):
        for source in (self.source.replace("fit:cover;", "fit:cover;crop-anchor:center;"),
                       self.source.replace("image photo", "layer fixed {locked:true; image photo") + "}"):
            fixed, result = GSLProject(source, self.root).repair(brief=self.brief, auto_layout=True)
            self.assertIsNone(fixed)
            self.assertEqual(result["attempted_changes"], [])
            self.assertEqual(result["subjects"][0]["retained"], 0)
