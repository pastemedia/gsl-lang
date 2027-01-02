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

    def test_logo_between_standard_anchors(self):
        image = Image.new("RGB", (480, 160), "white")
        with Image.open(self.root / "mark.png") as logo:
            image.paste(logo, (140, 60))
        image.save(self.root / "photo.png")
        project = GSLProject(self.source, self.root)
        fixed, report = project.repair(brief=self.brief)
        self.assertTrue(report["passed"], report)
        self.assertIn("fit:cover", fixed.source)
        value = report["attempted_changes"][0]["value"]
        self.assertTrue(value.endswith("%"))
        self.assertAlmostEqual(float(value[:-1]), 25, delta=1)
        self.assertEqual(report["subjects"][0]["visible"], 1)
        self.assertEqual(fixed.repair(brief=self.brief)[1]["passes"], 0)
        manual = GSLProject(fixed.source.replace(value, "75%"), self.root)
        self.assertIsNone(manual.repair(brief=self.brief)[0])

    def test_percent_crop_avoids_overlay_and_preserves_cover(self):
        self.rules("face")
        bar = 'rect bar {at:15mm 10mm; size:2mm 12mm; fill:white;}'
        source = self.source.replace('asset("photo.png");}', 'asset("photo.png");}' + bar)
        with patch("gsl.subjects._faces", return_value=[("face", (.47, .2, .53, .6))]):
            fixed, report = GSLProject(source, self.root).repair(brief=self.brief)
        self.assertTrue(report["passed"], report)
        self.assertIn(bar, fixed.source)
        self.assertIn("fit:cover", fixed.source)
        self.assertEqual(report["subjects"][0]["visible"], 1)
        self.assertTrue(report["attempted_changes"][0]["value"].endswith("%"))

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

    def framed(self, before="", after="", image=""):
        source = self.source.replace("12mm 12mm", "36mm 12mm").replace("fit:cover;", "fit:contain;" + image)
        return GSLProject(source.replace("image photo", before + "image photo").replace(
            'asset("photo.png");}', 'asset("photo.png");}' + after), self.root)

    def test_paint_order_opacity_and_export_gate(self):
        bar = 'rect bar {at:37mm 13mm; size:6mm 6mm; fill:white;}'
        behind = self.framed(before=bar).review(brief=self.brief)
        self.assertEqual(behind["subjects"][0]["visible"], 1)
        translucent = self.framed(after=bar.replace("fill:white;", "fill:white; opacity:0.5;"))
        self.assertAlmostEqual(translucent.review(brief=self.brief)["subjects"][0]["obscured"], .5, places=2)
        project = self.framed(after=bar)
        report = project.review(brief=self.brief)
        self.assertEqual(report["subjects"][0]["retained"], 1)
        self.assertEqual(report["subjects"][0]["obscured"], 1)
        self.assertIn("GSL-CROP-003", [d["code"] for d in report["diagnostics"]])
        out = self.root / "covered.pdf"
        with self.assertRaises(GSLError):
            project.export_pdf(out, brief=self.brief)
        self.assertFalse(out.exists())
        fixed, result = project.repair(brief=self.brief)
        self.assertTrue(result["passed"], result)
        self.assertIn(bar, fixed.source)
        self.assertEqual(result["subjects"][0]["visible"], 1)

    def test_nested_mask_and_rotated_group(self):
        mask = """group outer {at:65mm 0mm; rotate:90deg;
                  mask m {at:0mm 0mm; rect aperture {at:0mm 0mm; size:36mm 30mm;}"""
        project = self.framed(before=mask, after="}}")
        report = project.review(brief=self.brief)
        self.assertEqual(report["subjects"][0]["clipped"], 1)
        self.assertEqual(report["subjects"][0]["obscured"], 0)
        fixed, result = project.repair(brief=self.brief)
        self.assertTrue(result["passed"], result)
        self.assertIn(mask, fixed.source)
        self.assertEqual(result["subjects"][0]["visible"], 1)

    def test_no_escape_preserves_source(self):
        project = self.framed(after='rect panel {at:0mm 0mm; size:100mm 60mm; fill:black;}')
        fixed, result = project.repair(brief=self.brief)
        self.assertIsNone(fixed)
        self.assertEqual(result["attempted_changes"], [])

    def test_automatic_face_avoids_overlay_by_anchor(self):
        project = self.framed(after='rect bar {at:26mm 22mm;size:4mm 6mm;fill:blue;}')
        project = GSLProject(project.source.replace("36mm 12mm", "36mm 30mm"), self.root)
        with patch("gsl.subjects._faces", return_value=[("face", (.46, .4, .54, .6))]):
            fixed, report = project.repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertIn("crop-anchor:", fixed.source)

    def test_identify_and_move_cover_when_image_anchor_is_fixed(self):
        bar = 'rect bar {at:37mm 13mm; size:6mm 6mm; fill:white;}'
        project = self.framed(before="layer base {", after="}" + bar, image="crop-anchor:center;")
        report = project.review(brief=self.brief, auto_layout=True)
        cover, = report["subjects"][0]["frame_obstructions"]
        self.assertEqual(cover["node_id"], "bar")
        self.assertGreater(cover["covered_samples"], 0)
        fixed, result = project.repair(brief=self.brief, auto_layout=True)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["attempted_changes"][0]["reason"], "uncover-subject")
        self.assertEqual(project.source.split("rect bar")[0], fixed.source.split("rect bar")[0])
        self.assertEqual(result["subjects"][0]["visible"], 1)

    def test_locked_cover_identified_but_unchanged(self):
        bar = 'layer locked {locked:true; rect bar {at:37mm 13mm;size:6mm 6mm;fill:white;}}'
        project = self.framed(before="layer base {", after="}" + bar, image="crop-anchor:center;")
        fixed, result = project.repair(brief=self.brief, auto_layout=True)
        self.assertIsNone(fixed)
        self.assertEqual(result["attempted_changes"], [])
        cover, = result["subjects"][0]["frame_obstructions"]
        self.assertTrue(cover["locked"])
        self.assertNotIn("moves_mm", cover)
