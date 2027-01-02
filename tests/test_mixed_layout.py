import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from gsl.autonomous import create, parse_design
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


class MixedLayout(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.design = self.root/"show.gsldesign"
        self.out = self.root/"proof"
        Image.new("RGB", (640, 640), "navy").save(self.root/"scene.png")

    def test_panel_and_critic_rollback(self):
        self.design.write_text('''@design "Show" {
            size:400px 400px; prefer:overlay;
            motif:sunburst;
            headline:title "OPEN";
            hero:subject "scene.png";
            protect-region:front subject emblem 70% 10% 94% 90%;
            action:date "17 June";
        }''')

        def critic(request):
            edits = []
            if request["layout"] == "overlay":
                self.assertEqual(request["roles"]["subject"], "hero")
                self.assertEqual(request["roles"]["motif_1"], "motif")
                edits.append(dict(target="title", property="at", value="45mm 40mm"))
            return dict(proof_id=request["proof_id"], score=95 if edits else 50, issues=[], edits=edits)

        report = create(self.design, self.out, critic=critic)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["selected"], "overlay")
        overlay = report["concepts"][-1]
        self.assertIn("rejected", overlay["visual_reviews"][0])
        self.assertEqual(overlay["selected_review"], 0)
        self.assertEqual(overlay["subjects"][0]["visible"], 1)
        self.assertGreater(overlay["motif"]["visible_fraction"], 0)
        x, _, w, _ = overlay["motif"]["panel_mm"]
        self.assertLess(x+w, report["policy"]["trim_mm"][0]*.7)
        source = (self.out/"design.gsl").read_text()
        self.assertLess(source.index("image subject"), source.index("rect photo_panel"))
        self.assertLess(source.index("rect photo_panel"), source.index("path motif_1"))
        self.assertEqual(report, json.loads((self.out/"report.json").read_text()))

    def test_multiple_images_and_binding(self):
        Image.new("RGB", (850, 480), "orange").save(self.root/"product.png")
        self.design.write_text('''@design "Launch" {
            size: 110mm 150mm; bleed: 2mm;
            motif:ink "M 0 0 L 100 0 L 50 100 Z";
            product:item "product.png"; logo:badge "scene.png";
            headline:title "NEW"; body:line "Fresh prints every day";
            protect-region:front item label 1% 1% 99% 99%;
        }''')
        report = create(self.design, self.out)
        self.assertTrue(report["passed"], report)
        self.assertEqual(len(report["concepts"]), 3)
        for entry in report["concepts"]:
            if not entry["passed"]:
                continue
            images = entry["motif"]["image_frames_mm"]
            self.assertEqual(set(images), {"item", "badge"})
            self.assertAlmostEqual(images["item"][2]/images["item"][3], 850/480)
            self.assertLessEqual(max(images["badge"][2:]), 110*.32+.001)
            self.assertEqual(entry["subjects"][0]["visible"], 1)
            self.assertGreater(entry["motif"]["image_prominence"], 0)
        project = GSLProject.open(self.out/"design.gsl")
        self.assertEqual(project.source.count("fit:contain;"), 2)
        Image.new("RGB", (850, 480), "green").save(self.out/"product.png")
        review = project.review(brief=self.out/"checks.gslbrief")
        self.assertIn("GSL-COPY-004", [d["code"] for d in review["diagnostics"]])

    def test_illustrated_alternative(self):
        self.design.write_text('''@design "Proof" {size:320px 400px;
            prefer:illustrated; headline:title "ART"; supporting:pic "scene.png";}''')
        report = create(self.design, self.out)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["concepts"][-1]["layout"], "illustrated")
        self.assertTrue(report["concepts"][-1]["passed"], report["concepts"][-1])
        self.assertIn("image_frames_mm", report["concepts"][-1]["motif"])

    def test_no_room_for_overlay_keeps_picture(self):
        self.design.write_text('''@design "Proof" {size:320px 400px;
            prefer:overlay; motif:bloom; headline:title "ART"; hero:pic "scene.png";
            protect-region:front pic seal 0% 0% 100% 100%;}''')
        result = create(self.design, self.out)
        self.assertTrue(result["passed"], result)
        self.assertFalse(result["concepts"][-1]["passed"])
        self.assertNotEqual(result["selected"], "overlay")
        self.assertIn("fit:contain", (self.out/"design.gsl").read_text())

    def test_reject_missing_copy_and_transparent_asset(self):
        with self.assertRaises(GSLError):
            parse_design('@design "Proof" {size:100mm 150mm; motif:bloom; hero:pic "scene.png";}')
        Image.new("RGBA", (640, 640), (0, 0, 0, 0)).save(self.root/"scene.png")
        self.design.write_text('''@design "Proof" {size:320px 400px;
            motif:bloom; headline:title "ART"; hero:pic "scene.png";}''')
        result = create(self.design, self.out)
        self.assertFalse(result["passed"])
        self.assertFalse(self.out.exists())
