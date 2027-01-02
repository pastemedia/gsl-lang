import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image
from pypdf import PdfReader

from gsl.autonomous import create, parse_design
from gsl.design_critic import validate
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


class Motifs(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root/"art.gsldesign"
        self.out = self.root/"proof"

    def test_custom_campaign_and_preservation(self):
        self.path.write_text('''@campaign "Print week" {
            output: wide 480px 260px;
            output: card 84mm 120mm 2mm;
            motif: ink "M 0 0 L 100 0 L 100 100 L 0 100 Z";
            motif: paper "M 20 20 L 80 20 L 80 80 L 20 80 Z";
            motif: accent "M 35 35 C 70 35 65 65 35 65 Z";
            headline: motif_1 "OPEN";
            body: date "17 June";
        }''')
        profile = self.root/"studio.gslbrand"
        profile.write_text('@tokens studio {paper:#ffffff; ink:#191940; accent:#982441;}')
        result = create(self.path, self.out, profile)
        self.assertTrue(result["passed"], result)
        for name in ("wide", "card"):
            target = self.out/name
            report = result["outputs"][name]
            for c in report["concepts"]:
                if c["passed"]:
                    self.assertEqual(c["motif"]["layers"], ["motif_1_", "motif_2", "motif_3"])
                    self.assertGreater(c["motif"]["visible_fraction"], .6)
                    self.assertTrue(all(m["passed"] for m in c["contrast"]))
            source = (target/"design.gsl").read_text()
            self.assertIn('fill:#982441;', source)
            self.assertEqual(source.count('path motif_'), 3)
            missing = GSLProject(source.replace("path motif_2", "path missing"), target)
            self.assertFalse(missing.review(brief=target/"checks.gslbrief")["passed"])
        with Image.open(self.out/"wide/design.png") as image:
            self.assertEqual(image.size, (480, 260))
        page = PdfReader(self.out/"card/design.pdf").pages[0]
        # Shaped lettering uses vector outlines with PDF ActualText spans.
        spans = [args[1].get("/ActualText", "") for args, op in page.get_contents().operations
                 if op == b"BDC" and isinstance(args[1], dict)]
        text = page.extract_text()+" "+" ".join(spans)
        self.assertIn("OPEN", text)
        self.assertIn("17 June", text)

    def test_critic_palette_and_invisible_rollback(self):
        self.path.write_text('''@design "Art" { size:80mm 110mm;
            motif: ink "M 0 0 L 100 50 L 0 100 Z"; headline: title "Art"; }''')
        seen = set()

        def critic(request):
            self.assertEqual(request["roles"]["motif_1"], "motif")
            ink, accent, paper = request["motif_palette"]
            layout = request["layout"]
            edits = []
            score = 70
            if layout not in seen:
                seen.add(layout)
                value = {"split": "#ff0000", "feature": accent, "stack": paper}[layout]
                edits.append(dict(target="motif_1", property="fill", value=value))
            else:
                score = 100
            return dict(proof_id=request["proof_id"], issues=[], edits=edits, score=score)

        result = create(self.path, self.out, critic=critic)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["selected"], "feature")
        stack, split, feature = result["concepts"]
        self.assertIn("disappears", stack["visual_reviews"][0]["rejected"][0]["message"])
        self.assertIn("palette", split["visual_reviews"][0]["rejected"][0]["message"])
        self.assertEqual(feature["selected_review"], 1)
        self.assertEqual(json.loads((self.out/"report.json").read_text()), result)
        with self.assertRaises(GSLError):
            validate(dict(proof_id="test", issues=[], score=90, edits=[
                dict(target="mark", property="at", value="0mm 0mm")]), "test", {"mark": "motif"})

    def test_automatic_poster_and_copy(self):
        self.path.write_text('''@design "Show" {
            type:poster; size:100mm 150mm; prefer:illustrated; min-font-size:9pt;
            headline: title "AFTER HOURS"; body: note "A late evening of printmaking";
        }''')
        result = create(self.path, self.out)
        proof = result["concepts"][-1]
        self.assertTrue(proof["passed"], proof)
        self.assertEqual(proof["layout"], "illustrated")
        self.assertEqual(proof["motif"]["name"], "sunburst")
        self.assertGreaterEqual(min(proof["fonts_pt"].values()), 9)
        self.assertIn("A late evening of printmaking", (self.out/"illustrated.gsl").read_text())

    def test_reject_lost_hierarchy_and_reversed_order(self):
        from gsl.motifs import check_composition
        roles = {"a": "headline", "b": "body"}
        art = {"bounds_mm": [5, 5, 30, 30]}
        source = """@version 0.8; document d {size:100mm 130mm; page p {
            text a {at:5mm 45mm; size:50mm 12mm; content:"A";font-size:15pt;}
            text b {at:5mm 70mm; size:50mm 12mm; content:"B";font-size:12pt;}
        }}"""
        for old, new, expected in [("15pt", "10pt", "headlines"), ("45mm", "90mm", "reading order"),
                                   ("45mm", "10mm", "outside the motif")]:
            project = GSLProject(source.replace(old, new), self.root)
            self.assertIn(expected, check_composition(project, art, roles))

    def test_empty_and_invalid_art(self):
        for fields in ('motif:bad;', 'motif:ink "M 0 0 L 1 1 Z";',
                       'motif:ink "M 0 0 L 99 99 L 11 66";',
                       'motif:ink "M 0 0 L 101 75 L 4 4 Z";',
                       'motif:ink "M 0 0 L 10 20 Z excess";',
                       'motif:bloom; motif:arches;', 'motif:sunburst; prefer:illustrated;'):
            with self.subTest(fields=fields), self.assertRaises(GSLError):
                parse_design('@design "Test" {size:100mm 150mm; headline:title "Test"; '+fields+'}')
        self.path.write_text('''@design "Test" {size:90mm 120mm; headline:title "TEST";
            motif:paper "M 0 0 L 90 30 L 20 90 Z";}''')
        result = create(self.path, self.out)
        self.assertFalse(result["passed"])
        self.assertFalse(self.out.exists())
