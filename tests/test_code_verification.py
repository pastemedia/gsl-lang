"""End-to-end checks for optional raster decoding."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from gsl.cli import main
from gsl.diagnostics import GSLError
from gsl.exporters.raster_exporter import render_raster
from gsl.sdk import GSLProject


def project(body):
    return GSLProject('@version 0.7; document demo { size: 100mm 60mm; bleed: 3mm; '
                      'page front { layer art { ' + body + ' } } }')


QR = 'qrcode first { at: 5mm 5mm; size: 25mm 25mm; data: "Café"; }'
SCANNER = find_spec("zxingcpp") is not None


class CodeVerification(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "render.png"
        self.out.write_bytes(b"original")

    def test_missing_scanner_only_blocks_requested_verification(self):
        doc = project(QR)
        with patch.dict("sys.modules", {"zxingcpp": None}):
            with self.assertRaises(GSLError) as error:
                doc.render_png(self.out, verify_codes=True)
            self.assertEqual(error.exception.diagnostics[0].code, "GSL-SCAN-001")
            self.assertEqual(self.out.read_bytes(), b"original")
            doc.render_png(self.out)
            doc.gir.pages[0].layers[0].visible = False
            doc.render_png(self.out, verify_codes=True)

    @unittest.skipUnless(SCANNER, "install the scan extra")
    def test_final_encodings_and_bleed(self):
        doc = project(QR + 'barcode stock { at: 35mm 10mm; size: 60mm 20mm; data: "SKU-001"; }')
        for fmt in ("png", "jpeg", "tiff"):
            with self.subTest(fmt=fmt):
                render_raster(doc.gir, self.out, fmt=fmt, ppi=300, include_bleed=True,
                              strict_codes=True, verify_codes=True)
                with Image.open(self.out) as image:
                    self.assertEqual(image.format, fmt.upper())

    @unittest.skipUnless(SCANNER, "install the scan extra")
    def test_duplicate_payload_cannot_hide_covered_symbol(self):
        second = QR.replace("first", "second").replace("at: 5mm", "at: 55mm")
        doc = project(QR + second + 'rect cover { at: 55mm 5mm; size: 25mm 25mm; fill: white; }')
        with self.assertRaises(GSLError) as error:
            doc.render_png(self.out, verify_codes=True)
        self.assertEqual(error.exception.exit_code, 5)
        self.assertEqual([d.node_id for d in error.exception.diagnostics], ["second"])
        self.assertEqual(self.out.read_bytes(), b"original")
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])

    @unittest.skipUnless(SCANNER, "install the scan extra")
    def test_rotated_group_cli(self):
        source = self.out.with_suffix(".gsl")
        source.write_text(project('group label { at: 60mm 10mm; rotate: 90deg; ' + QR + ' }').source)
        self.assertEqual(main(["render", str(source), "--ppi", "300", "--verify-codes",
                               "--out", str(self.out)]), 0)

    @unittest.skipUnless(SCANNER, "install the scan extra")
    def test_mismatched_bytes_and_duplicate_locations(self):
        from gsl.code_verification import verify_raster_codes

        second = QR.replace("first", "second").replace("at: 5mm", "at: 55mm")
        doc = project(QR + second)
        doc.render_png(self.out, verify_codes=True)
        page = doc.gir.pages[0]
        page.layers[0].nodes[0].code_value = "Cafe"
        with self.assertRaises(GSLError) as error:
            verify_raster_codes(self.out, page, page.trim_box, 300)
        self.assertEqual([d.node_id for d in error.exception.diagnostics], ["first"])
