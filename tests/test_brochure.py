from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

from pypdf import PdfReader

from gsl.autonomous import create
from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


EXAMPLE = Path(__file__).resolve().parents[1]/"examples/a4_poster/press-brochure.gsldesign"


class Brochures(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/"draft.gsldesign"
        self.out = self.root/"result"

    def brief(self, fold="half-fold", fields="", body="Open studio"):
        ids = ("front", "back", "left", "right") if fold == "half-fold" else (
            "front", "back", "one", "two", "three", "four")
        rows = [f'panel:{name} "Visit" "{body if name == "front" else name}";' for name in ids]
        self.path.write_text('@version 0.9; @brochure "Gallery" { fold:'+fold+';'+fields+"".join(rows)+"}")

    def test_roll_fold_bleed_and_panel_repair(self):
        report = create(EXAMPLE, self.out)
        self.assertTrue(report["passed"], report)
        sides = report["sides"]
        self.assertEqual(sides["outside"]["folds_mm"], [97, 197])
        self.assertEqual(sides["inside"]["folds_mm"], [100, 200])
        self.assertEqual([p["panel"] for p in sides["outside"]["panels"]], ["flap", "back", "front"])
        self.assertEqual([p["width_mm"] for p in sides["outside"]["panels"]],
                         [p["width_mm"] for p in reversed(sides["inside"]["panels"])])
        guide = ElementTree.parse(self.out/report["fold_guide"])
        self.assertEqual(len(guide.findall(".//{*}image")), 2)
        self.assertIn("197.00", [n.text for n in guide.findall(".//{*}text")])
        pdf = PdfReader(self.out/"design.pdf")
        self.assertEqual(len(pdf.pages), 2)
        self.assertNotIn("FOLD GUIDE", pdf.pages[0].extract_text())
        for page in pdf.pages:
            self.assertAlmostEqual(float(page.trimbox.width)*25.4/72, 297, places=3)
            self.assertAlmostEqual(float(page.bleedbox.height)*25.4/72, 216, places=3)
        self.assertIn("Open Press", " ".join(pdf.pages[0].extract_text().split()))
        self.assertTrue((self.out/"media/assets/press.jpg").is_file())
        project = GSLProject.open(self.out/"design.gsl")
        checks = self.out/"checks.gslbrief"
        inside = [n for l in project.gir.pages[1].layers for n in l.nodes if n.id.startswith("title_")]
        self.assertEqual(len({n.y_mm for n in inside}), 1)
        self.assertEqual(len({n.font_size_pt for n in inside}), 1)
        project.source = project.source.replace("title_front { at:205.000000mm", "title_front { at:195mm")
        result = project.review(brief=checks)
        issue = next(d for d in result["diagnostics"] if d["code"] == "GSL-BRIEF-012")
        self.assertEqual(issue["inside"]["move_mm"], [10, 0])
        with self.assertRaises(GSLError):
            project.export_pdf(self.root/"wrong.pdf", brief=checks)
        fixed, result = project.repair(brief=checks)
        self.assertTrue(result["passed"], result)
        self.assertIn("title_front { at:205mm", fixed.source)
        self.assertFalse((self.root/"wrong.pdf").exists())

    def test_z_fold_and_visual_veto(self):
        self.brief("z-fold")
        seen = []
        def critic(request):
            seen.append(request["layout"])
            issues = []
            if request["layout"] == "inside":
                self.assertIn("title_back", request["roles"])
                issues.append({"target": "title_back", "severity": "critical", "problem": "Wrong emphasis"})
            return {"proof_id": request["proof_id"], "score": 85, "issues": issues, "edits": []}

        report = create(self.path, self.out, critic=critic)
        self.assertFalse(report["passed"])
        self.assertEqual(seen, ["outside", "inside"])
        self.assertEqual(report["sides"]["inside"]["folds_mm"], [99, 198])
        self.assertFalse(self.out.exists())

    def test_half_fold_dense_copy_and_no_partial_output(self):
        self.brief(fields="size:240mm 140mm;", body="Walk to the next room. "*30)
        result = create(self.path, self.out)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["sides"]["inside"]["folds_mm"], [120])
        front = result["sides"]["outside"]["panels"][1]
        self.assertGreaterEqual(front["body_pt"], 10)
        self.assertLess(front["body_pt"], 16)
        self.assertGreaterEqual(front["title_pt"], 1.6*front["body_pt"])
        self.brief(body="Too much text. "*500)
        self.assertFalse(create(self.path, self.root/"failed")["passed"])
        self.assertFalse((self.root/"failed").exists())

    def test_wrong_side_and_oversize(self):
        checks = self.root/"test.gslbrief"
        checks.write_text('@brief "Fold" {pages:2; size:200mm 120mm; panel-bounds:1 outside a 5mm 95mm;}')
        draft = ('document d {size:200mm 120mm; page outside {rect a {at:2mm 5mm; '
                 'size:96mm 20mm; fill:red;}} page inside {}}')
        report = GSLProject(draft).review(brief=checks)
        issue = next(d for d in report["diagnostics"] if d["code"] == "GSL-BRIEF-012")
        self.assertIsNone(issue["inside"]["move_mm"])
        checks.write_text(checks.read_text().replace("1 outside", "2 outside"))
        report = GSLProject(draft).review(brief=checks)
        self.assertTrue(any("outside on side 2" in d["message"] for d in report["diagnostics"]))

    def test_invalid_geometry_and_missing_panels(self):
        for fields in ("tuck:2mm;", "size:200px 150px;", "safe-inset:0mm;", "size:30mm 100mm;",
                       'panel:front "Duplicate" "Copy";', 'illustration:x "bad.png" "Alt";'):
            self.brief(fields=fields)
            with self.subTest(fields=fields), self.assertRaises(GSLError):
                create(self.path, self.out)
        self.brief()
        self.path.write_text(self.path.read_text().replace("half-fold", "roll-fold"))
        with self.assertRaises(GSLError):
            create(self.path, self.out)
        for bounds in ("2 outside a 0mm 20mm", "1 outside a 80mm 20mm", "1 outside a 0mm 101mm"):
            with self.subTest(bounds=bounds), self.assertRaises(GSLError):
                parse_brief('@brief "Fold" {size:100mm 60mm;panel-bounds:'+bounds+';}')
