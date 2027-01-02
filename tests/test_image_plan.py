from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from gsl.autonomous import create
from gsl.diagnostics import GSLError
from gsl.image_plan import image_plan, command_provider


class ImagePlan(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root/"job.gsldesign"
        self.out = self.root/"proof"
        self.brief = '''@campaign "Exhibit" {
            output: square 360px 360px;
            output: wide 600px 320px;
            hero: photo "art/photo.png";
            image-prompt: photo "A lake at sunset";
            headline: title "LAKE";
        }'''
        self.path.write_text(self.brief)
        stream = BytesIO()
        Image.new("RGB", (720, 480), "navy").save(stream, "PNG")
        self.png = stream.getvalue()

    def test_campaign_reuses_one_result(self):
        plan = image_plan(self.path)
        self.assertFalse(plan["ready"])
        request, = plan["requests"]
        self.assertEqual(request["suggested_pixels"], [600, 360])
        self.assertEqual(len(request["targets"]), 8)
        calls = []
        report = create(self.path, self.out, image_provider=lambda r: calls.append(r) or self.png)
        self.assertTrue(report["passed"], report)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("path", calls[0])
        self.assertNotIn("LAKE", str(calls[0]))
        self.assertFalse((self.root/"art").exists())
        for name, result in report["outputs"].items():
            self.assertTrue(result["assets"]["art/photo.png"]["generated"])
            self.assertEqual((self.out/name/"art/photo.png").read_bytes(), self.png)

    def test_single_provider_and_existing_file(self):
        self.path.write_text('@design "Lake" {size:300px 300px; hero: pic "scene.png"; image-prompt: pic "Lake";}')
        program = self.root/"provider"
        program.write_text('''#!/usr/bin/env python3
import json, sys
from pathlib import Path
assert json.load(sys.stdin)["prompt"] == "Lake"
sys.stdout.buffer.write(Path(__file__).with_suffix(".png").read_bytes())
''')
        program.chmod(0o700)
        program.with_suffix(".png").write_bytes(self.png)
        report = create(self.path, self.out, image_provider=command_provider(program))
        self.assertTrue(report["passed"], report)
        (self.root/"scene.png").write_bytes(self.png)
        self.assertTrue(image_plan(self.path)["ready"])
        report = create(self.path, self.root/"next", image_provider=lambda _: self.fail())
        self.assertTrue(report["passed"])
        self.assertNotIn("generated", report["assets"]["scene.png"])

    def test_no_implicit_generation_or_invalid_provider_result(self):
        for provider in (None, lambda _: b"invalid", lambda _: "scene.png"):
            with self.assertRaises(GSLError):
                create(self.path, self.out, image_provider=provider)
            self.assertFalse(self.out.exists())

    def test_reject_unsafe_or_required_before_provider(self):
        for edit in (self.brief.replace("art/photo.png", "design.png"), self.brief.replace("hero:", "logo:"), self.brief.replace("hero:", "product:"),
                     self.brief.replace("art/", "../"), self.brief.replace(".png", ".jpg"),
                     self.brief.replace("}", 'logo: identity "art/photo.png";}'),
                     self.brief.replace("}", 'logo: identity "missing.png";}')):
            self.path.write_text(edit)
            with self.assertRaises(GSLError):
                create(self.path, self.out, image_provider=lambda _: self.fail())
            self.assertFalse(self.out.exists())

    def test_shared_file_has_separate_role_targets(self):
        self.path.write_text('@design "Lake" {size:300px 300px; hero: pic "scene.png"; logo: seal "scene.png";}')
        requests = image_plan(self.path)["requests"]
        self.assertEqual([(r["image_id"], r["fit"]) for r in requests], [("pic", "cover"), ("seal", "contain")])

    def test_resolution_and_crop_by_fit(self):
        Image.new("RGB", (500, 100), "navy").save(self.root/"scene.png")
        for role, resolution_ok, crop in (("logo", True, 0), ("hero", False, 80)):
            self.path.write_text('@design "Lake" {size:200px 200px; '+role+': pic "scene.png";}')
            request, = image_plan(self.path)["requests"]
            self.assertEqual(request["source_pixels"], [500, 100])
            for target in request["targets"]:
                self.assertEqual(target["resolution_ok"], resolution_ok)
                self.assertEqual(target["cropped_percent"], crop)

    def test_bleed_and_required_file(self):
        self.path.write_text('@design "Lake" {size: 100mm 200mm; bleed: 3mm; hero: pic "lake.jpg"; headline: name "Lake";}')
        request, = image_plan(self.path)["requests"]
        self.assertEqual(request["status"], "required")
        self.assertEqual(request["suggested_pixels"], [1044, 2028])
