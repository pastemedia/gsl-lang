"""Sheet geometry and fixed-spine clipping regressions."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from PIL import Image

from gsl.diagnostics import GSLError
from gsl.imposition import resolve_sheet_size
from gsl.sdk import GSLProject


class SheetGeometry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "sheet.pdf"
        self.out.write_bytes(b"prior")

    def test_custom_sheet(self):
        self.assertEqual(resolve_sheet_size(" 320 mm x 450.5mm "), (320, 450.5))
        for value in ("0x90", "90x-1", "nanx20", "20xinf", "badx30", "1mm2x3"):
            with self.subTest(value=value), self.assertRaises(GSLError) as error:
                resolve_sheet_size(value)
            self.assertEqual(error.exception.diagnostics[0].code, "GSL-IMP-001")

    def test_geometry_errors_preserve_output(self):
        job = GSLProject("document d { size: 30mm 30mm; page a {} page b {} }")
        for options in ({"margin_mm": -1}, {"gutter_mm": float("nan")},
                        {"duplex": True, "back_offset_x_mm": 100},
                        {"duplex": True, "back_offset_y_mm": -100},
                        {"mode": "saddle-stitch", "creep_per_sheet_mm": float("inf")}):
            with self.subTest(options=options), self.assertRaises(GSLError) as error:
                job.impose(self.out, **options)
            self.assertEqual(error.exception.diagnostics[0].code, "GSL-IMP-005")
            self.assertEqual(self.out.read_bytes(), b"prior")

    def test_matching_trim_only_for_selected_pages(self):
        job = GSLProject("document d { size: 30mm 30mm; page a {} page b { size: 32mm 30mm; } }")
        for options in ({"duplex": True}, {"mode": "saddle-stitch"}):
            with self.subTest(options=options), self.assertRaises(GSLError) as error:
                job.impose(self.out, **options)
            self.assertEqual(error.exception.diagnostics[0].code, "GSL-IMP-006")
            self.assertEqual(self.out.read_bytes(), b"prior")
        job.impose(self.out, page_index=1)
        self.assertTrue(self.out.read_bytes().startswith(b"%PDF"))

    def test_booklet_bleed_stops_at_fold_as_creep_moves_artwork(self):
        pages = []
        for i in range(8):
            # Even zero-based indices land on the right on both sides of each sheet.
            art = (f"rect bar{i} {{ at: -3mm 0mm; size: 8mm 30mm; fill: black; }}"
                   if i % 2 == 0 else "")
            pages.append(f"page p{i} {{ {art} }}")
        job = GSLProject("document d { size: 30mm 30mm; bleed: 3mm; " + "".join(pages) + "}")
        job.impose(self.out, mode="saddle-stitch", sheet="100x60", color_bar=False,
                   creep_per_sheet_mm=2)
        subprocess.run(["pdftoppm", "-png", "-r", "254", str(self.out), str(self.root / "side")],
                       check=True)
        # At 10 px/mm the spine remains at 500. The bar ends at 550 then 530.
        for side in range(1, 5):
            with self.subTest(side=side), Image.open(self.root / f"side-{side}.png") as image:
                self.assertGreater(image.getpixel((490, 300))[0], 240)
                self.assertLess(image.getpixel((510, 300))[0], 60)
                self.assertEqual(image.getpixel((540, 300))[0] < 60, side <= 2)

    def test_duplex_uses_bleed_of_each_side(self):
        job = GSLProject('''document d { size: 30mm 30mm;
            page front { bleed: 0mm; rect a { at: -3mm 0mm; size: 33mm 30mm; fill: black; } }
            page back { bleed: 3mm; rect b { at: -3mm 0mm; size: 33mm 30mm; fill: black; } }
        }''')
        job.impose(self.out, duplex=True, sheet="70x70", color_bar=False)
        subprocess.run(["pdftoppm", "-png", "-r", "254", str(self.out), str(self.root / "side")],
                       check=True)
        for side in (1, 2):
            with Image.open(self.root / f"side-{side}.png") as image:
                # Sample 1 mm outside the 20 mm trim origin.
                self.assertEqual(image.getpixel((190, 350))[0] < 60, side == 2)
