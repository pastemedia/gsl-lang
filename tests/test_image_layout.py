"""Image fitting across the Python output backends."""
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image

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
