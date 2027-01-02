import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


def art(body):
    return GSLProject('@version 0.8; document d {size:100mm 80mm; page p {' + body + '}}')


PAIR = '''rect a {at:5mm 8mm; size:15mm 15mm; fill:red;}
          rect b {at:18mm 8mm; size:15mm 15mm; fill:blue;}'''


class NestedLayout(unittest.TestCase):
    def test_rotated_parent_reveals_off_canvas_child(self):
        project = art('group outer {at:80mm 10mm; size:60mm 65mm; rotate:90deg;'
                      'group inner {at:5mm 5mm; size:50mm 45mm;' + PAIR + '}}')
        report = project.review(auto_layout=True)
        pair = report["diagnostics"][0]["overlap"]
        self.assertEqual(pair["group_path"], ["outer", "inner"])
        self.assertGreater(pair["pixels"], 4000)
        fixed, result = project.repair(auto_layout=True)
        self.assertTrue(result["passed"], result)
        self.assertEqual(fixed.source, project.source.replace("18mm 8mm", "21.2mm 8mm"))
        self.assertEqual(result["attempted_changes"][0]["group_path"], ["outer", "inner"])
        self.assertTrue(fixed.review(auto_layout=True)["passed"])

    def test_parent_bounds_and_locked_layers(self):
        crowded = PAIR.replace("5mm 8mm;", "0mm 8mm;").replace("18mm 8mm;", "13mm 8mm;")
        for body in ('group small {at:10mm 10mm; size:28mm 23mm;' + crowded + '}',
                     'layer frozen {locked:true; group g {at:10mm 10mm; size:65mm 40mm;' + crowded + '}}',
                     'group parent {at:10mm 10mm; size:28mm 23mm; group g {size:65mm 40mm;' + crowded + '}}'):
            with self.subTest(body=body):
                fixed, result = art(body).repair(auto_layout=True)
                self.assertIsNone(fixed)
                self.assertEqual(result["attempted_changes"], [])
                self.assertEqual(result["diagnostics"][0]["overlap"]["options"], [])

    def test_hidden_group_and_unsized_parent(self):
        hidden = art('group g {visible:false;' + PAIR + '}')
        self.assertTrue(hidden.review(auto_layout=True)["passed"])
        project = art('group g {at:10mm 10mm;' + PAIR + '}')
        fixed, report = project.repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertIn("21.2mm", fixed.source)

    def test_badge_and_concentric_motif(self):
        project = art('''group badge {at:10mm 10mm; size:55mm 55mm;
            circle ring {at:25mm 25mm; radius:22mm; fill:blue;}
            circle center {at:25mm 25mm; radius:18mm; fill:red;}
            text label {at:15mm 20mm; size:20mm 10mm; content:"42"; font-size:14pt; fill:white;}
        }''')
        fixed, report = project.repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertEqual(fixed.source, project.source)
        reasons = {pair["reason"] for pair in report["preserved_overlaps"]}
        self.assertIn("centered-label", reasons)
        self.assertIn("concentric-shapes", reasons)

    def test_invitation_paint_order(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "briefs" / "invitation.gsl"
        project = GSLProject.open(path)
        result = project.review(auto_layout=True)
        self.assertTrue(result["passed"], result)
        self.assertTrue({"occluded", "half-disc"} <= {p["reason"] for p in result["preserved_overlaps"]})
        translucent = GSLProject(project.source.replace("rect horizon {", "rect horizon {opacity:0.6;"))
        self.assertFalse(translucent.review(auto_layout=True)["passed"])

    def test_allow_overlap_is_pair_specific(self):
        project = art("group g {size:90mm 70mm;" + PAIR +
                      'rect c {at:31mm 8mm; size:15mm 15mm; fill:green;}}')
        with TemporaryDirectory() as folder:
            brief = Path(folder) / "layout.gslbrief"
            brief.write_text('@brief "Art" {size:100mm 80mm; allow-overlap:p b a;}')
            fixed, report = project.repair(brief=brief, auto_layout=True)
            self.assertTrue(report["passed"], report)
            self.assertIn(PAIR, fixed.source)
            self.assertEqual(report["attempted_changes"][0]["node_id"], "c")
            self.assertEqual(report["preserved_overlaps"][0]["reason"], "brief")
        for rule in ("p a a", "p a", "a b 5mm"):
            with self.assertRaises(GSLError):
                parse_brief('@brief "Art" {size:100mm 80mm; allow-overlap:' + rule + ';}')
