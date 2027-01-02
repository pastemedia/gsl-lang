"""Image fitting across the Python output backends."""
import base64
from io import BytesIO
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image

from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


class ImagePlacement(unittest.TestCase):
    def test_placement_and_transparency(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stripe = Image.new("RGB", (300, 100), "red")
            stripe.paste("lime", (100, 0, 200, 100))
            stripe.paste("blue", (200, 0, 300, 100))
            stripe.save(root / "stripe.png")
            Image.new("RGBA", (100, 100), (255, 0, 0, 128)).save(root / "alpha.png")
            path = root / "art.gsl"
            path.write_text('''document d { size: 60mm 20mm; page p {
                image a { at: 2mm 5mm; size: 10mm 10mm; src: asset("stripe.png"); fit: cover; crop-anchor: right; }
                image b { at: 15mm 5mm; size: 10mm 10mm; src: asset("stripe.png"); fit: contain; crop-anchor: bottom; }
                image c { at: 28mm 5mm; size: 10mm 10mm; src: asset("stripe.png"); fit: fill; }
                image d { at: 41mm 5mm; size: 10mm 10mm; src: asset("alpha.png"); }
            } }''')
            job = GSLProject.open(path)
            svg = ET.parse(job.export_svg(root / "art.svg"))
            self.assertEqual([im.get("preserveAspectRatio") for im in svg.findall(".//{*}image")],
                             ["xMaxYMid slice", "xMidYMax meet", "none", "xMidYMid meet"])
            job.render_png(root / "art.png", ppi=254)
            pdf = job.export_pdf(root / "art.pdf", crop_marks=False)
            subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "254", str(pdf),
                            str(root / "proof")], check=True)
            for name in ("art.png", "proof.png"):
                with self.subTest(name=name), Image.open(root / name) as im:
                    rgb = im.convert("RGB")
                    samples = {
                        (10, 100): (255, 255, 255),  # outside cover clip
                        (70, 100): (0, 0, 255),
                        (200, 100): (255, 255, 255),
                        (200, 135): (0, 255, 0),
                        (290, 100): (255, 0, 0),
                        (460, 100): (255, 127, 127),
                    }
                    for point, expected in samples.items():
                        for actual, channel in zip(rgb.getpixel(point), expected):
                            self.assertAlmostEqual(actual, channel, delta=1, msg=str(point))

    def test_percentage_crop_across_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stripe = Image.new("RGB", (480, 160), "white")
            stripe.paste("red", (140, 0, 180, 160))
            stripe.save(root / "stripe.png")
            source = ('document d { size: 20mm 20mm; page p { image a { at: 5mm 5mm; '
                      'size: 10mm 10mm; src: asset("stripe.png"); fit: cover; crop-anchor: 25%; } } }')
            project = GSLProject(source, root)
            element = ET.parse(project.export_svg(root/"art.svg")).find(".//{*}image")
            with Image.open(BytesIO(base64.b64decode(element.get("href").split(",")[1]))) as im:
                self.assertEqual(im.getpixel((im.width//2, im.height//2))[:3], (255, 0, 0))
            project.render_png(root/"art.png", ppi=254)
            pdf = project.export_pdf(root/"art.pdf", crop_marks=False)
            subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "254", str(pdf),
                            str(root/"proof")], check=True)
            for name in ("art.png", "proof.png"):
                with Image.open(root/name) as im:
                    self.assertEqual(im.getpixel((100, 100))[:3], (255, 0, 0))
                    self.assertEqual(im.getpixel((65, 100))[:3], (255, 255, 255))
            for bad in ("101%", "-1%", "25mm", "25% 30%", "unknown"):
                with self.subTest(anchor=bad), self.assertRaises(GSLError):
                    GSLProject(source.replace("25%", bad), root).gir

    def test_adjusted_frame_across_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = Image.new("RGBA", (300, 150), (0, 255, 0, 255))
            image.paste((255, 0, 0, 128), (150, 0, 300, 150))
            image.save(root / "art.png")
            original = (root / "art.png").read_bytes()
            path = root / "job.gsl"
            path.write_text('''document d { size: 25.4mm 25.4mm; page p {
                image logo { size: 25.4mm 25.4mm; src: asset("art.png");
                    fit: cover; crop-anchor: right; brightness: 50%; grayscale: true;
                    blur: 0.4mm; clip-radius: 6mm; }
            } }''')
            job = GSLProject.open(path)
            svg = ET.parse(job.export_svg(root / "art.svg")).find(".//{*}image")
            self.assertEqual(svg.get("preserveAspectRatio"), "none")
            prefix, data = svg.get("href").split(",")
            self.assertEqual(prefix, "data:image/png;base64")
            with Image.open(BytesIO(base64.b64decode(data))) as frame:
                self.assertEqual(frame.size, (150, 150))
                self.assertEqual(frame.getpixel((0, 0))[3], 0)
                self.assertEqual(frame.getpixel((75, 75)), (38, 38, 38, 128))
                expected = Image.new("RGBA", frame.size, "white")
                expected.alpha_composite(frame)
            job.render_png(root / "render.png", ppi=150)
            pdf = job.export_pdf(root / "art.pdf", crop_marks=False)
            subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "150", str(pdf),
                            str(root / "proof")], check=True)
            for name in ("render.png", "proof.png"):
                with self.subTest(name=name), Image.open(root / name) as im:
                    for point in ((1, 1), (75, 75)):
                        self.assertAlmostEqual(im.getpixel(point)[0], expected.getpixel(point)[0], delta=1)
            self.assertEqual((root / "art.png").read_bytes(), original)

    def test_asset_rechecked_at_export(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "job.gsl"
            asset = root / "art.png"
            Image.new("RGB", (10, 10), "red").save(asset)
            path.write_text('document d { size: 10mm 10mm; page p { image logo { '
                            'size: 10mm 10mm; src: asset("art.png"); } } }')
            job = GSLProject.open(path)
            asset.rename(root / "moved.png")
            for export in (job.export_svg, job.render_png, job.export_pdf):
                with self.subTest(export=export.__name__), self.assertRaises(GSLError):
                    export(root / "out")

    def test_camera_orientation_before_preflight_and_fitting(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = Image.new("RGB", (300, 150), "red")
            source.paste("blue", (150, 0, 300, 150))
            exif = Image.Exif()
            exif[274] = 6  # Quarter turn clockwise
            source.save(root / "photo.jpg", exif=exif, quality=98)
            path = root / "art.gsl"
            path.write_text('''document d { size: 50.8mm 50.8mm; page p {
                image portrait { size: 25.4mm 50.8mm; src: asset("photo.jpg"); fit: cover; }
                image crop { at: 25.4mm 0mm; size: 25.4mm 25.4mm; src: asset("photo.jpg");
                    fit: cover; crop-anchor: bottom; brightness: 50%; }
            } }''')
            job = GSLProject.open(path)
            portrait = job.gir.pages[0].layers[0].nodes[0]
            self.assertEqual(portrait.source_px_size, (150, 300))
            self.assertAlmostEqual(portrait.effective_ppi, 150)
            svg = ET.parse(job.export_svg(root / "art.svg"))
            for element in svg.findall(".//{*}image"):
                with Image.open(BytesIO(base64.b64decode(element.get("href").split(",")[1]))) as image:
                    self.assertEqual(image.getexif().get(274, 1), 1)
                    if element.get("id") == "portrait":
                        self.assertEqual(image.size, (150, 300))
                        self.assertGreater(image.getpixel((75, 75))[0], 250)
                    else:
                        self.assertAlmostEqual(image.getpixel((75, 75))[2], 127, delta=2)
            job.render_png(root / "render.png", ppi=150)
            pdf = job.export_pdf(root / "art.pdf", crop_marks=False)
            subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "150", str(pdf),
                            str(root / "proof")], check=True)
            for name in ("render.png", "proof.png"):
                with self.subTest(name=name), Image.open(root / name) as image:
                    self.assertGreater(image.getpixel((75, 75))[0], 250)
                    self.assertGreater(image.getpixel((75, 225))[2], 250)
                    self.assertAlmostEqual(image.getpixel((225, 75))[2], 127, delta=2)

    def test_preflight_rechecks_replaced_asset_for_each_placement(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            asset = root / "art.png"
            Image.new("RGB", (600, 600), "red").save(asset)
            path = root / "job.gsl"
            path.write_text('''document d { size: 60mm 40mm; page p {
                image a { size: 25.4mm 25.4mm; src: asset("art.png"); fit: cover; }
                image b { at: 30mm 0mm; size: 25.4mm 25.4mm; src: asset("art.png"); fit: contain; }
            } }''')
            job = GSLProject.open(path)
            self.assertTrue(job.preflight().passed)
            Image.new("RGB", (600, 100), "blue").save(asset)
            report = job.preflight()
            self.assertEqual([(d.code, d.node_id) for d in report.errors], [("GSL-PRE-011", "a")])
            self.assertIn("100.0 ppi", report.errors[0].message)
            asset.write_bytes(asset.read_bytes()[:60])
            self.assertEqual([d.code for d in job.preflight().errors], ["GSL-PRE-012"] * 2)
            asset.rename(root / "old.png")
            self.assertEqual([d.code for d in job.preflight().errors], ["GSL-PRE-010"] * 2)
            Image.new("RGB", (300, 300), "green").save(asset)
            self.assertTrue(job.preflight().passed)

    def test_pdf_adjusted_frame_meets_press_minimum(self):
        from pypdf import PdfReader

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Image.new("RGB", (600, 600), "red").save(root / "art.png")
            path = root / "job.gsl"
            body = '''document d { size: 60mm 40mm; page p {
                group g { size: 26mm 26mm;
                    image a { size: 25.41mm 25.4mm; src: asset("art.png"); grayscale: true; }
                }
                image b { at: 30mm 0mm; size: 25.4mm 25.4mm; src: asset("art.png"); }
            } '''
            for minimum, expected in [(300, 300), (None, 250), (72, 150)]:
                with self.subTest(minimum=minimum):
                    profile = ('output press { format: pdf; minimum-effective-ppi: '
                               f'{minimum}ppi; }}') if minimum else ''
                    path.write_text(body + profile + '}')
                    job = GSLProject.open(path)
                    self.assertTrue(job.preflight().passed)
                    pdf = job.export_pdf(root / "art.pdf", crop_marks=False)
                    images = PdfReader(pdf).pages[0].images
                    self.assertCountEqual([obj.image.size for obj in images],
                                          [(expected + 1, expected), (600, 600)])
