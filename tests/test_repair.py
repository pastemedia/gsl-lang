import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from gsl.cli import main
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


ROOT = Path(__file__).resolve().parents[1] / "examples" / "briefs"


class Repair(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.src = Path(folder.name) / "input.gsl"
        self.out = self.src.with_name("result.gsl")
        self.brief = self.src.with_suffix(".gslbrief")
        self.brief.write_text('@brief "Check" {size:100mm 60mm; left-of: a b 5mm;}')
        self.body = '''rect a { size:20mm 10mm; }
            text b { at: 18mm 0mm; size:30mm 15mm; content:"Date"; }'''
        self.source = '@version 0.8; document d { size:100mm 60mm; page front { ' + self.body + ' } }'
        self.src.write_text(self.source)

    def run_cli(self, *args):
        with redirect_stdout(io.StringIO()) as stream:
            status = main(["repair", str(self.src), "--brief", str(self.brief), "--out", str(self.out), *args])
        return status, json.loads(stream.getvalue())

    def test_source_preserving_two_stage_repair(self):
        good = "// Art 🎨\n" + (ROOT / "invitation.gsl").read_text()
        bad = good.replace("94mm 14mm", "90mm 14mm").replace("700; fill: gallery.paper", "700; fill: gallery.ink")
        self.src.write_text(bad)
        self.brief = ROOT / "exhibition.gslbrief"
        revision = GSLProject.open(self.src).revision
        code, result = self.run_cli("--profile", str(ROOT / "gallery.gslbrand"), "--expected-revision", revision)
        self.assertEqual(code, 0, result)
        self.assertEqual(self.out.read_text(), good)
        self.assertEqual(self.src.read_text(), bad)
        self.assertEqual(result["input_revision"], revision)
        self.assertEqual(result["revision"], GSLProject.open(self.out).revision)
        self.assertEqual(len(result["attempted_changes"]), 2)
        self.assertTrue(result["contrast"][0]["passed"])

    def test_existing_output_and_stale_revision(self):
        self.assertEqual(self.run_cli("--expected-revision", "stale")[0], 6)
        self.assertFalse(self.out.exists())
        self.out.write_text("keep")
        self.assertEqual(self.run_cli()[0], 6)
        self.assertEqual(self.out.read_text(), "keep")
        self.out = self.src
        self.assertEqual(self.run_cli()[0], 6)
        self.assertEqual(self.src.read_text(), self.source)

    def test_failed_review_never_writes_partial_repairs(self):
        self.brief.write_text('@brief "Check" {size:100mm 60mm; left-of:a b 5mm; copy:"Missing";}')
        status, report = self.run_cli()
        self.assertEqual(status, 5)
        self.assertFalse(self.out.exists())
        self.assertEqual(report["attempted_changes"][0]["move_mm"], [7., 0.])
        self.assertEqual(report["diagnostics"][0]["code"], "GSL-BRIEF-005")

    def test_skip_locked_nested_and_calculated_positions(self):
        for body in ("layer art {locked:true;" + self.body + "}",
                     "group frame {" + self.body + "}",
                     self.body.replace("18mm", "calc(20mm - 2mm)")):
            with self.subTest(body=body):
                project = GSLProject(self.source.replace(self.body, body))
                copy, report = project.repair(brief=self.brief)
                self.assertIsNone(copy)
                self.assertEqual(report["attempted_changes"], [])

    def test_page_selection_and_inherited_color(self):
        self.brief.write_text('@brief "Check" {size:100mm 60mm; pages:2; contrast: back title 4.5;}')
        text = 'text title { at:10mm 10mm; size:70mm 20mm; content:"Art"; font-size:20pt; }'
        project = GSLProject('@version 0.8; document d {size:100mm 60mm; text {fill:white;} page front {' +
                             text.replace("title", "other") + '} page back {' + text + '}}')
        original = project.source
        copy, report = project.repair(brief=self.brief)
        self.assertTrue(report["passed"], report)
        self.assertEqual(project.source, original)
        self.assertEqual(copy.source.split("page back")[0], original.split("page back")[0])
        self.assertIn("fill: #000000;", copy.source)
        again, result = copy.repair(brief=self.brief)
        self.assertEqual(again.source, copy.source)
        self.assertEqual(result["attempted_changes"], [])

    def test_two_rules_for_one_target(self):
        self.brief.write_text('@brief "Check" {size:100mm 60mm; left-of:a b 5mm; left-of:c b 1mm;}')
        project = GSLProject(self.source.replace(self.body, self.body + 'rect c {size:35mm 10mm;}'))
        copy, report = project.repair(brief=self.brief)
        self.assertTrue(report["passed"], report)
        self.assertIn("36mm", copy.source)
        self.assertEqual(len(report["attempted_changes"]), 2)
        with self.assertRaises(GSLError):
            copy.repair(brief=self.brief, expected_revision=project.revision)

    def test_print_ink_is_preserved(self):
        self.brief.write_text('@brief "Check" {size:100mm 60mm; contrast: b 4.5;}')
        source = self.source.replace('18mm', '30mm').replace('content:"Date";', 'content:"Date"; fill:cmyk(0%,0%,0%,0%);')
        copy, result = GSLProject(source).repair(brief=self.brief)
        self.assertIsNone(copy)
        self.assertEqual(result["contrast"][0]["suggested_fill"], "#000000")
        self.assertEqual(result["attempted_changes"], [])

    def test_conflicting_spacing_rules_are_bounded(self):
        self.brief.write_text('@brief "Check" {size:100mm 60mm; left-of:a b 5mm; left-of:b a 5mm;}')
        source = self.source.replace("rect a {", 'text a {at:0mm 0mm; content:"A";')
        copy, result = GSLProject(source).repair(brief=self.brief)
        self.assertIsNone(copy)
        self.assertFalse(result["passed"])
        self.assertEqual(result["passes"], 4)
        history = result["history"]
        self.assertEqual(history["stop_reason"], "pass-limit")
        self.assertEqual(len(history["steps"]), 5)
        self.assertEqual(history["steps"][history["selected_step"]]["revision"], result["revision"])
        self.assertEqual(history["steps"][0]["revision"], GSLProject(source).revision)
        self.assertEqual(len({step["revision"] for step in history["steps"]}), 5)


class HistoryTests(unittest.TestCase):
    def test_regression_and_duplicate_candidate(self):
        from gsl.repair_history import RepairHistory
        project = GSLProject("a")
        initial = {"passed": False, "subjects": [], "crop_suggestions": [],
                   "diagnostics": [{"code": "GSL-AUTO-001", "severity": "error"}]}
        history = RepairHistory(project, initial)
        self.assertTrue(history.examine("rejected"))
        self.assertFalse(history.examine("rejected"))
        history.record(GSLProject("b"), dict(initial, diagnostics=initial["diagnostics"] * 2), [{}])
        chosen, report = history.finish("no-safe-edit")
        self.assertEqual(chosen.source, "a")
        self.assertEqual(report["history"]["selected_step"], 0)
        self.assertEqual(report["history"]["rejected_candidates"], 1)
        self.assertEqual(report["history"]["repeated_candidates"], 1)
