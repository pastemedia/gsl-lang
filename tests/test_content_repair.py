from pathlib import Path
import shutil
import subprocess
import numpy as np
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw
from pypdf import PdfReader

from gsl.sdk import GSLProject
from gsl.diagnostics import GSLError


def art(body, folder="."):
    return GSLProject('@version 0.8; document d {size:100mm 80mm; page p {' + body + '}}', folder)


TITLE = '''text title {at:8mm 9mm; size:55mm 12mm; content:"OPEN STUDIO"; font-size:26pt;}'''
GRID = '''group outer {at:5mm 5mm; size:90mm 45mm; layout:grid; columns:2; rows:1;
 group inner {layout:flex; gap:1mm;
  rect a {size:27mm 20mm; shrink:0; fill:red;}
  rect b {size:27mm 20mm; shrink:0; fill:blue;}
  rect c {size:27mm 20mm; shrink:0; fill:green;}
 }
 rect end {fill:green;}
}'''
PHOTO = '''image photo {at:5mm 5mm; size:20mm 20mm; src:asset("sample.png"); fit:cover;}'''


class ContentRepair(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_paired_reflow_is_one_verified_revision(self):
        project = art(GRID)
        fixed, report = project.repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["passes"], 1)
        self.assertEqual([m["node_id"] for m in report["attempted_changes"]], ["outer", "inner"])
        self.assertIn("columns:2fr 1fr", fixed.source)
        self.assertIn("wrap: wrap", fixed.source)
        self.assertIn(GRID, project.source)
        self.assertTrue(fixed.review(auto_layout=True)["passed"])

    def test_paired_reflow_respects_lock(self):
        copy, report = art('layer art {locked:true;' + GRID + '}').repair(auto_layout=True)
        self.assertIsNone(copy)
        self.assertEqual(report["attempted_changes"], [])

    def test_grow_before_shrinking(self):
        fixed, report = art(TITLE).repair(auto_layout=True)
        self.assertEqual(report["attempted_changes"][0]["reason"], "grow-text")
        self.assertEqual(fixed.gir.pages[0].layers[0].nodes[0].font_size_pt, 26)
        self.assertIn('content:"OPEN STUDIO"', fixed.source)

    def test_bounded_fit_and_searchable_pdf(self):
        title = TITLE.replace("8mm 9mm", "8mm 67mm")
        fixed, report = art(title).repair(auto_layout=True)
        self.assertEqual(report["attempted_changes"][0]["reason"], "fit-text")
        self.assertIn("fit-text: 19.5pt", fixed.source)
        pdf = fixed.export_pdf(self.root / "title.pdf", strict=True)
        self.assertIn("/GSLAnchor", PdfReader(pdf).pages[0]["/Resources"]["/Font"])
        if shutil.which("pdftotext"):
            self.assertIn("OPEN STUDIO", subprocess.check_output(["pdftotext", str(pdf), "-"], text=True))
        brief = self.root / "job.gslbrief"
        brief.write_text('@brief "Title" { size:100mm 80mm; min-font-size:25pt; }')
        copy, failed = art(title).repair(auto_layout=True, brief=brief)
        self.assertIsNone(copy)
        self.assertFalse(failed["passed"])

    def test_error_policy_kept_and_bad_draft_never_cached_for_export(self):
        project = art(TITLE.replace("26pt;", "26pt; overflow:error;"))
        report = project.review(auto_layout=True)
        self.assertFalse(report["passed"])
        with self.assertRaises(GSLError):
            project.export_pdf(self.root / "bad.pdf")
        fixed, report = project.repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertIn("overflow:error", fixed.source)
        fixed.compile(strict=True)
        with self.assertRaises(GSLError):
            project.compile(strict=True)

    def test_no_room_does_not_delete_text(self):
        copy, result = art(TITLE.replace("55mm 12mm", "5mm 3mm")).repair(auto_layout=True)
        self.assertIsNone(copy)
        self.assertFalse(result["passed"])

    def image(self, size, box=None):
        image = Image.new("RGB", size, "white")
        if box:
            ImageDraw.Draw(image).rectangle(box, fill="red")
        image.save(self.root / "sample.png")

    def test_crop_orientation_and_export(self):
        for size, box, anchor in [((900,300), (710,80,790,220), "right"),
                                  ((300,900), (80,10,220,120), "top")]:
            with self.subTest(anchor=anchor):
                self.image(size, box)
                project = art(PHOTO, self.root)
                fixed, report = project.repair(auto_layout=True)
                self.assertTrue(report["passed"], report)
                self.assertEqual(report["attempted_changes"][0]["reason"], "smart-crop")
                self.assertIn(f"crop-anchor: {anchor}", fixed.source)
                self.assertNotIn("crop-anchor", project.source)
                self.assertEqual(fixed.repair(auto_layout=True)[1]["passes"], 0)
                png = self.root / "image.png"
                fixed.render_png(png, ppi=127)
                with Image.open(png) as proof:
                    rgb = np.asarray(proof.convert("RGB"))
                    self.assertGreater(int(((rgb[:, :, 1] < 30) & (rgb[:, :, 0] > 200)).sum()), 500)

    def test_vertical_detail_between_standard_anchors(self):
        self.image((300, 1500), (80, 380, 220, 500))
        fixed, report = art(PHOTO, self.root).repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        value = report["attempted_changes"][0]["value"]
        self.assertTrue(value.endswith("%"))
        self.assertAlmostEqual(float(value[:-1]), 24, delta=1)
        self.assertIn("crop-anchor: " + value, fixed.source)

    def test_manual_anchors_locks_and_flat_content(self):
        self.image((900,300), (710,80,790,220))
        for body in (PHOTO.replace("fit:cover;", "fit:cover; crop-anchor:center;"),
                     PHOTO.replace("cover", "contain"), 'layer fixed {locked:true;' + PHOTO + '}'):
            project = art(body, self.root)
            self.assertEqual(project.review(auto_layout=True)["crop_suggestions"], [])
            self.assertEqual(project.repair(auto_layout=True)[0].source, project.source)
        self.image((900,300))
        self.assertEqual(art(PHOTO, self.root).review(auto_layout=True)["crop_suggestions"], [])

    def test_crop_cannot_break_overlay_contrast(self):
        self.image((900, 300), (600, 0, 899, 299))
        project = art(PHOTO + 'text caption {at:7mm 9mm; size:16mm 10mm; content:"A"; '
                      'font-size:16pt; fill:#000000;}', self.root)
        brief = self.root / "overlay.gslbrief"
        brief.write_text('@brief "Label" {size:100mm 80mm; contrast:p caption 7;}')
        fixed, report = project.repair(auto_layout=True, brief=brief)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["crop_suggestions"][0]["anchor"], "right")
        self.assertEqual(fixed.source, project.source)
        self.assertEqual(report["attempted_changes"], [])
