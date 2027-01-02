import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from gsl.cli import main
from gsl.sdk import GSLProject


CARD = Path(__file__).resolve().parents[1] / "examples" / "a4_poster" / "press-card.gsl"


def project(body):
    return GSLProject('@version 0.8; document d { size:100mm 80mm; safe-inset:4mm; page p {' + body + '}}')


def rect(name, x, y, w=20, h=12):
    return f"rect {name} {{at:{x}mm {y}mm; size:{w}mm {h}mm; fill:#142656;}}"


class AutoLayout(unittest.TestCase):
    def test_cli_no_brief_detect_and_copy(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / "draft.gsl"
            output = source.with_name("result.gsl")
            original = project(rect("a", 10, 12) + rect("b", 26, 13)).source
            source.write_text(original)
            stream = io.StringIO()
            with redirect_stdout(stream):
                status = main(["review", str(source), "--auto-layout"])
            self.assertEqual(status, 5)
            report = json.loads(stream.getvalue())
            pair = report["diagnostics"][0]["overlap"]
            self.assertEqual((pair["first"], pair["second"]), ("a", "b"))
            self.assertGreater(pair["pixels"], 0)
            stream = io.StringIO()
            with redirect_stdout(stream):
                status = main(["repair", str(source), "--auto-layout", "--out", str(output),
                               "--expected-revision", report["revision"]])
            self.assertEqual(status, 0, stream.getvalue())
            self.assertEqual(json.loads(stream.getvalue())["attempted_changes"][0]["reason"], "overlap")
            self.assertEqual(source.read_text(), original)
            self.assertTrue(GSLProject.open(output).review(auto_layout=True)["passed"])
            self.assertIn("at:31.2mm 12mm", output.read_text())

    def test_painted_pixels_and_intentional_backgrounds(self):
        art = project(rect("paper", 0, 0, 100, 80) + rect("panel", 5, 5, 85, 70) +
                      "circle a {at:30mm 30mm; radius:10mm; fill:red;}"
                      "circle b {at:47mm 47mm; radius:10mm; fill:blue;}"
                      "rect ghost {at:30mm 30mm; size:20mm 20mm; opacity:0;}")
        self.assertTrue(art.review(auto_layout=True)["passed"])
        copy, result = art.repair(auto_layout=True)
        self.assertEqual(copy.source, art.source)
        self.assertEqual(result["attempted_changes"], [])

    def test_locked_anchor_blocker_and_trim(self):
        fixed = "layer frozen {locked:true;" + rect("a", 70, 25) + rect("wall", 70, 38) + "}"
        art = project(fixed + "layer moving {" + rect("b", 75, 26) + "}")
        copy, result = art.repair(auto_layout=True)
        self.assertTrue(result["passed"], result)
        self.assertIn(fixed, copy.source)
        change, = result["attempted_changes"]
        self.assertEqual(change["node_id"], "b")
        self.assertLess(change["move_mm"][1], 0)
        self.assertGreaterEqual(26 + change["move_mm"][1], 4)

    def test_no_space_or_locked_keeps_original(self):
        pair = rect("a", 5, 5, 85, 64) + rect("b", 8, 8, 85, 64)
        for body in [pair, "layer fixed {locked:true;" + rect("a", 5, 5) + rect("b", 10, 7) + "}"]:
            art = project(body)
            self.assertTrue(art.review()["passed"])
            copy, result = art.repair(auto_layout=True)
            self.assertIsNone(copy)
            self.assertFalse(result["passed"])
            self.assertEqual(result["attempted_changes"], [])

    def test_multiple_collisions_rechecked(self):
        art = project(rect("a", 10, 10) + rect("b", 25, 10) + rect("c", 40, 10))
        copy, result = art.repair(auto_layout=True)
        self.assertTrue(result["passed"], result)
        self.assertTrue(copy.review(auto_layout=True)["passed"])
        self.assertEqual(copy.source, art.repair(auto_layout=True)[0].source)

    def test_card_preserves_group_and_snaps_mark(self):
        original = CARD.read_text()
        draft = original.replace("126mm 83mm", "80mm 82mm")
        art = GSLProject(draft, CARD.parent)
        copy, report = art.repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertEqual(copy.source, original.replace("126mm 83mm", "120.575mm 83mm"))

    def test_text_and_explicit_checks_remain_required(self):
        text = 'text title {at:10mm 10mm; size:60mm 15mm; content:"Title"; font-size:22pt;}'
        art = project(text + text.replace("title", "other"))
        copy, report = art.repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertNotEqual(copy.source, art.source)
        with TemporaryDirectory() as folder:
            brief = Path(folder) / "job.gslbrief"
            brief.write_text('@brief "Copy" {size:100mm 80mm; copy:"Missing";}')
            copy, report = art.repair(brief=brief, auto_layout=True)
            self.assertIsNone(copy)
            self.assertFalse(report["passed"])

    def test_joint_move_when_neither_side_can_escape(self):
        art = project(rect("left", 15, 5, 43, 70) + rect("right", 40, 5, 43, 70))
        pair = art.review(auto_layout=True)["diagnostics"][0]["overlap"]
        self.assertFalse(pair["options"])
        self.assertEqual(len(pair["joint_plans"][0]), 2)
        fixed, result = art.repair(auto_layout=True)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["passes"], 1)
        self.assertEqual([c["reason"] for c in result["attempted_changes"]], ["joint-overlap"]*2)
        self.assertTrue(fixed.review(auto_layout=True)["passed"])

    def test_atomic_move_rejects_locked_or_computed_participant(self):
        for first in ("layer lock {locked:true;" + rect("left", 15, 5, 43, 70) + "}",
                      rect("left", 15, 5, 43, 70).replace("15mm", "1.5cm")):
            art = project(first + rect("right", 40, 5, 43, 70))
            fixed, result = art.repair(auto_layout=True)
            self.assertIsNone(fixed)
            self.assertFalse(result["attempted_changes"])
