import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject

ROOT = Path(__file__).resolve().parents[1] / "examples" / "briefs"


class CompositionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.brief = Path(folder.name) / "job.gslbrief"

    def rules(self, rules):
        self.brief.write_text('@brief "Arrange" {size: 100mm 100mm; ' + rules + '}')
        return self.brief

    def test_poster_composes_before_color_and_preserves_anchor(self):
        original = (ROOT / "stack.gsl").read_text()
        draft = (original.replace("12mm 134mm", "15mm 131mm").replace("12mm 163mm", "20mm 161mm")
                 .replace("12mm 177mm", "21mm 182mm").replace("54pt; font-weight: 700; fill: #152a42",
                                                            "54pt; font-weight: 700; fill: #ffffff"))
        project = GSLProject(draft)
        copy, result = project.repair(brief=ROOT / "stack.gslbrief")
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["passes"], 2)
        self.assertEqual([c["node_id"] for c in result["attempted_changes"]], ["title", "venue", "date", "title"])
        self.assertEqual(len(result["contrast"]), 4)
        self.assertEqual(copy.source, original.replace("54pt; font-weight: 700; fill: #152a42",
                                                       "54pt; font-weight: 700; fill: #000000"))
        self.assertEqual(project.source, draft)

    def test_alignments_and_exact_gaps(self):
        source = '''@version 0.8; document d { size:100mm 100mm; page p {
            rect anchor { at:10mm 10mm; size:40mm 30mm; }
            text b { at:60mm 70mm; size:20mm 10mm; content:"B"; }
        } }'''
        for mode, align, position in [
            ("row", "top", "53mm 10mm"), ("row", "center", "53mm 20mm"), ("row", "bottom", "53mm 30mm"),
            ("stack", "left", "10mm 43mm"), ("stack", "center", "20mm 43mm"), ("stack", "right", "30mm 43mm")
        ]:
            with self.subTest(mode=mode, align=align):
                copy, result = GSLProject(source).repair(brief=self.rules(f"{mode}: p {align} 3mm anchor b;"))
                self.assertTrue(result["passed"], result)
                self.assertEqual(copy.source, source.replace("60mm 70mm", position))

    def test_invalid_rules(self):
        for rule in ["row: p bottom 1mm a a", "stack: p top 1mm a b", "row: p center -1mm a b",
                     "stack: p left 3pt a b", "row: p top 0mm a", "contrast-all: 22", "contrast-all: 4pt",
                     "contrast-all: 4; contrast-all: 5"]:
            with self.subTest(rule=rule), self.assertRaises(GSLError):
                parse_brief(self.rules(rule + ";").read_text())

    def test_unresolved_frame_and_unsafe_layout(self):
        source = '''@version 0.8; document d { size:100mm 100mm; page p {
            rect anchor { at:10mm 10mm; size:70mm 30mm; }
            text b { at:20mm 70mm; size:20mm 10mm; content:"B"; }
        } }'''
        for rule in ["row: p center 3mm anchor b", "stack: other left 3mm anchor b", "row: p top 1mm anchor missing"]:
            with self.subTest(rule=rule):
                copy, result = GSLProject(source).repair(brief=self.rules(rule + ";"))
                self.assertIsNone(copy)
                self.assertFalse(result["passed"])

    def test_contrast_all_and_explicit_exception(self):
        text = 'text msg {at:10mm 10mm; size:70mm 20mm; content:"Hello"; font-size:20pt; fill:#888888;}'
        project = GSLProject('@version 0.8; document d {size:100mm 100mm; page a {' + text +
                             '} page b {' + text.replace("msg", "other") + '}}')
        report = project.review(brief=self.rules("pages:2; contrast-all:4.5; contrast:a msg 3;"))
        self.assertEqual({m["node_id"]: m["passed"] for m in report["contrast"]}, {"msg": True, "other": False})
        self.assertFalse(report["passed"])

    def test_invitation_row(self):
        result = GSLProject.open(ROOT / "invitation.gsl").review(brief=ROOT / "composition.gslbrief")
        self.assertTrue(result["passed"], result)
        self.assertEqual(len(result["contrast"]), 3)
