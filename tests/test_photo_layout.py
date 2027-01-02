import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from gsl.autonomous import create, parse_design
from gsl.diagnostics import GSLError
from gsl.photo_layout import plan_photo


class PhotoLayout(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "job.gsldesign"
        self.photo = self.root / "photo.png"
        self.out = self.root / "proof"
        self.source.write_text('''@design "Event" {
            size: 60mm 60mm; bleed: 2mm; prefer: overlay;
            headline: title "ART";
            hero: scene "photo.png";
        }''')

    def test_print_bleed_and_review_rollback(self):
        Image.new("RGB", (900, 900), "black").save(self.photo)

        def critic(request):
            edits = [] if request["layout"] != "overlay" else [
                {"target": "scene", "property": "at", "value": "0mm 0mm"}]
            return dict(proof_id=request["proof_id"], score=90, issues=[], edits=edits)

        report = create(self.source, self.out, critic=critic)
        overlay = report["concepts"][-1]
        self.assertEqual(report["selected"], "overlay", overlay)
        self.assertEqual(overlay["photo"]["ink"], "#ffffff")
        self.assertNotIn("panel_mm", overlay["photo"])
        self.assertTrue(overlay["contrast"][0]["passed"])
        self.assertIn("rejected", overlay["visual_reviews"][0])
        self.assertEqual(json.loads((self.out / "report.json").read_text()), report)
        source = (self.out / "design.gsl").read_text()
        self.assertIn("at:-2.000000mm -2.000000mm", source)
        self.assertLess(source.index("image scene"), source.index("text title"))

    def test_busy_background_uses_backing(self):
        image = Image.new("RGB", (400, 400), "black")
        draw = ImageDraw.Draw(image)
        for x in range(0, 400, 20):
            draw.rectangle((x, 0, x+9, 399), fill="white")
        image.save(self.photo)
        self.source.write_text(self.source.read_text().replace("60mm 60mm; bleed: 2mm", "320px 320px"))
        report = create(self.source, self.out)
        overlay = report["concepts"][-1]
        self.assertTrue(overlay["passed"], overlay)
        self.assertIn("panel_mm", overlay["photo"])
        self.assertIn("rect photo_panel", (self.out / "overlay.gsl").read_text())
        self.assertTrue(overlay["contrast"][0]["passed"])

    def test_subject_clearance_palette_and_no_opening(self):
        Image.new("RGB", (900, 900), "white").save(self.photo)
        items, _, _, spec = parse_design(self.source.read_text())
        brand = {"allowed_colors": ["#111122", "#fafafa"]}
        style = {"ink": "#111122", "paper": "#fafafa"}
        with patch("gsl.photo_layout.detect") as detect:
            detect.return_value = ([{"box": [.1, .1, .52, .9]}], [])
            plan = plan_photo(items[1], self.root, spec, style, brand)
            self.assertGreater(plan["region_mm"][0], 32)
            self.assertEqual(plan["ink"], "#111122")
            detect.return_value = ([{"box": [.1, .1, .9, .9]}], [])
            self.assertIsNone(plan_photo(items[1], self.root, spec, style, brand))

    def test_narrow_crop_interval_accounts_for_bleed(self):
        Image.new("RGB", (1800, 900), "black").save(self.photo)
        items, _, _, spec = parse_design(self.source.read_text())
        # Only 35–37% of horizontal travel keeps both edges inside trim.
        subject = {"box": [(2+64*.37)/128, .1, (62+64*.35)/128, .25]}
        with patch("gsl.photo_layout.detect", return_value=([subject], [])):
            style = {"paper": "#ffffff", "ink": "#000000", "accent": "#111111"}
            plan = plan_photo(items[1], self.root, spec, style, {})
        self.assertEqual(plan["anchor"], "36%")
        self.assertGreater(plan["region_mm"][1], 14)

    def test_invalid_preference(self):
        with self.assertRaises(GSLError):
            parse_design(self.source.read_text().replace("hero:", "logo:"))
