from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from gsl.art_direction import analyse_directory, direction
from gsl.autonomous import create, parse_design, THEMES
from gsl.color import contrast_ratio
from gsl.diagnostics import GSLError


class ArtDirection(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_asset_report(self):
        image = Image.new("RGBA", (100, 200), (0, 0, 255, 0))
        image.paste("red", (0, 0, 50, 200))
        exif = Image.Exif()
        exif[274] = 6
        for name in ("a.png", "b.png"):
            image.save(self.root / name, exif=exif)
        (self.root / "link.png").symlink_to(self.root / "a.png")
        data = analyse_directory(self.root)
        self.assertEqual(set(data), {"a.png", "b.png"})
        self.assertEqual(data["b.png"]["duplicate_of"], "a.png")
        self.assertEqual(data["a.png"]["pixels"], [200, 100])
        self.assertAlmostEqual(data["a.png"]["opaque_fraction"], .5, places=2)
        self.assertEqual(data["a.png"]["colors"][0]["color"], "#ff0000")
        style = direction(THEMES["paper"], {}, 4.5, data, "a.png")
        ratio = contrast_ratio(*(tuple(bytes.fromhex(style[k][1:])) for k in ("paper", "accent")))
        self.assertGreaterEqual(ratio, 4.5)
        self.assertNotEqual(style["accent"], THEMES["paper"][2])

    def test_brand_drives_creation(self):
        source = self.root / "event.gsldesign"
        source.write_text('''@design "Event" {size:100mm 120mm; theme:midnight;
            headline: title "OPEN"; action: cta "Join us";}''')
        brand = self.root / "local.gslbrand"
        brand.write_text('''@tokens studio {paper:#ffffff; ink:#001122; accent:#992233;
                            display:"DejaVu Serif"; body:"DejaVu Sans";}''')
        result = create(source, self.root / "out", brand)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["style"]["accent"], "#992233")
        art = (self.root / "out/design.gsl").read_text()
        self.assertIn('font-family:"DejaVu Serif"', art)
        self.assertIn("fill:#992233", art)

    def test_invalid_asset_and_reference(self):
        (self.root / "bad.png").write_bytes(b"broken")
        with self.assertRaises(GSLError):
            analyse_directory(self.root)
        with self.assertRaises(GSLError):
            parse_design('@design "Test" {size:60mm 60mm; palette-from:t; headline:t "Text";}')
