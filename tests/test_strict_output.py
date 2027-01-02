"""Strict output checks and safe replacement of imposed sheet PDFs."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from pypdf import PdfReader

from gsl.cli import main
from gsl.diagnostics import ExitCode, GSLError
from gsl.preflight import run_preflight
from gsl.sdk import GSLProject


class StrictOutput(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "job.gsl"
        self.out = self.root / "sheets.pdf"
        self.out.write_bytes(b"prior")
        self.asset = self.root / "photo.png"
        Image.new("RGB", (50, 50), "red").save(self.asset)
        self.path.write_text('''@version 0.7;
            document d { size: 30mm 30mm;
              page front { rect box { size: 10mm 10mm; fill: black; } }
              page back { image photo { size: 25.4mm 25.4mm; src: asset("photo.png"); } }
              output press { format: pdf; minimum-effective-ppi: 300ppi; }
            }''')
        self.job = GSLProject.open(self.path)

    def test_sdk_preflight_and_validator_gate(self):
        for method, options in [
            (self.job.export_pdf, {"strict": True}),
            (self.job.export_pdf, {"validator": "unused"}),
            (self.job.export_svg, {"strict": True}),
            (self.job.impose, {"strict": True, "duplex": True}),
            (self.job.impose, {"strict": True, "mode": "saddle-stitch"}),
        ]:
            with self.subTest(method=method.__name__, options=options):
                with self.assertRaises(GSLError) as failure:
                    method(self.out, **options)
                self.assertIn("GSL-PRE-011", [d.code for d in failure.exception.diagnostics])
                self.assertEqual(self.out.read_bytes(), b"prior")

    def test_cli_imposition_checks_selected_pages(self):
        args = ["impose", str(self.path), "--strict", "--out", str(self.out), "--mode"]
        for options in (["step-and-repeat", "--duplex"], ["step-and-repeat", "--page", "1"],
                        ["saddle-stitch"]):
            self.assertEqual(main(args + options), ExitCode.PREFLIGHT_FAILURE)
            self.assertEqual(self.out.read_bytes(), b"prior")
        self.assertEqual(main(args + ["step-and-repeat"]), 0)
        self.assertEqual(len(PdfReader(self.out).pages), 1)
        Image.new("RGB", (300, 300), "red").save(self.asset)
        self.assertEqual(main(args + ["step-and-repeat", "--duplex"]), 0)
        self.assertEqual(len(PdfReader(self.out).pages), 2)

    def test_strict_pdf_runs_one_preflight(self):
        Image.new("RGB", (300, 300), "red").save(self.asset)
        with patch("gsl.preflight.run_preflight", wraps=run_preflight) as check:
            self.assertEqual(main(["export", str(self.path), "--strict", "--format", "pdf",
                                   "--out", str(self.out)]), 0)
            check.assert_called_once()

    def test_sheet_write_failure_preserves_previous_output(self):
        def interrupted(stream):
            stream.write(b"partial")
            raise OSError("interrupted write")

        before = set(self.root.iterdir())
        with patch("gsl.imposition.PdfWriter.write", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "interrupted write"):
                self.job.impose(self.out)
        self.assertEqual(self.out.read_bytes(), b"prior")
        self.assertEqual(set(self.root.iterdir()), before)
