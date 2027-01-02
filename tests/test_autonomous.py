import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from gsl.autonomous import create, parse_design
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


class AutonomousDesign(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "draft.gsldesign"
        self.package = self.root / "proof"

    def test_concepts_are_portable_and_replayable(self):
        self.path.write_text('''@version 0.9;
        @design "Product launch" {
          size:148mm 210mm; theme:forest; prefer:feature;
          headline: title "AFTER HOURS";
          product: shoe "catalog/photo.png";
          action: offer "SAVE 20%";
        }''')
        (self.root / "catalog").mkdir()
        Image.new("RGB", (1200, 900), "orange").save(self.root / "catalog/photo.png")
        report = create(self.path, self.package)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["roles"]["shoe"], "product")
        self.assertEqual(len(report["concepts"]), 3)
        self.assertEqual(json.loads((self.package / "report.json").read_text()), report)
        passed = [c for c in report["concepts"] if c["passed"]]
        self.assertGreaterEqual(len(passed), 2)
        self.assertTrue(any(change["reason"] == "press-resolution"
                            for c in passed for change in c["changes"]))
        self.assertEqual(max(passed, key=lambda c: c["score"])["layout"], report["selected"])
        for concept in passed:
            self.assertTrue((self.package / concept["preview"]).is_file())
        source = (self.package / "design.gsl").read_text()
        self.assertEqual(source, (self.package / (report["selected"]+".gsl")).read_text())
        self.assertTrue((self.package / "design.pdf").read_bytes().startswith(b"%PDF"))
        project = GSLProject(source, self.package)
        self.assertTrue(project.review(brief=self.package / "checks.gslbrief", auto_layout=True)["passed"])
        with self.assertRaises(GSLError):
            create(self.path, self.package)

    def test_impossible_minimum_rejects_all_candidates(self):
        self.path.write_text('@design "X" {size:30mm 20mm; min-font-size:80pt; headline: t "Cannot fit";}')
        result = create(self.path, self.package)
        self.assertFalse(result["passed"])
        self.assertTrue(all(c["diagnostics"] for c in result["concepts"]))
        self.assertFalse(self.package.exists())

    def test_reject_invalid_inputs(self):
        for prop in ('headline: x "a"; body: x "b";', 'prefer: foo;', 'headline: x "";',
                     'unknown: x "a";', 'hero: x 1;', 'theme: paper; theme: forest;'):
            with self.subTest(prop=prop), self.assertRaises(GSLError):
                parse_design('@design "X" {size:50mm 70mm;' + prop + '}')
        self.path.write_text('@design "X" {size:80mm 90mm; hero: item "../secret.png";}')
        with self.assertRaises(GSLError):
            create(self.path, self.package)
        self.assertFalse(self.package.exists())
