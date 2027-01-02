from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image
from pypdf import PdfReader

from gsl.autonomous import create, parse_design
from gsl.diagnostics import GSLError


class CampaignTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "campaign.gsldesign"
        self.out = self.root / "art"

    def write(self, targets):
        self.source.write_text('@version 0.9; @campaign "Opening" {' + targets +
                               ' headline: title "OPEN"; body: date "12 July"; }')

    def test_screen_and_press_packages(self):
        self.write('output: print 120mm 180mm 3mm; output: web 800px 400px;')
        summary = create(self.source, self.out)
        self.assertTrue(summary["passed"], summary)
        jobs = summary["outputs"]
        self.assertEqual(jobs["web"]["selected"], "split")
        self.assertEqual(jobs["print"]["selected"], "feature")
        with Image.open(self.out / jobs["web"]["deliverable"]) as image:
            self.assertEqual(image.size, (800, 400))
        page = PdfReader(self.out / jobs["print"]["deliverable"]).pages[0]
        self.assertAlmostEqual(float(page.mediabox.width)*25.4/72, 126, places=2)
        replay = (self.out / "web/source.gsldesign").read_text()
        self.assertEqual(parse_design(replay)[1]["pixels"], (800, 400))
        for name in jobs:
            self.assertIn('content:"12 July"', (self.out / name / "design.gsl").read_text())

    def test_atomic_rejection(self):
        self.write('output: print 120mm 180mm; output: tiny 11mm 11mm;')
        result = create(self.source, self.out)
        self.assertTrue(result["outputs"]["print"]["passed"])
        self.assertFalse(result["passed"])
        self.assertFalse(self.out.exists())

    def test_malformed_outputs(self):
        for targets in ("", "output: a 210mm 200px;", "output: a 200px 300px 3mm;",
                        "output: a 250px 600px; output: A 40mm 60mm;",
                        "output: a 5000px 5000px;", "output: a 100.5px 300px;"):
            with self.subTest(targets=targets), self.assertRaises(GSLError):
                self.write(targets)
                create(self.source, self.out)
