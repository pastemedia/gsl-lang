import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from pypdf import PdfReader

from gsl.cli import main
from gsl.diagnostics import ExitCode, GSLError
from gsl.sdk import GSLProject

ROOT = Path(__file__).resolve().parents[1] / "examples" / "briefs"


class ReviewedExport(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.art = Path(folder.name) / "job.gsl"
        self.art.write_text((ROOT / "invitation.gsl").read_text())
        self.out = self.art.with_suffix(".pdf")
        self.brief = ROOT / "exhibition.gslbrief"
        self.profile = ROOT / "gallery.gslbrand"
        self.project = GSLProject.open(self.art)

    def export(self, *extra, fmt="pdf"):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            status = main(["export", str(self.art), "--format", fmt, "--out", str(self.out),
                           "--brief", str(self.brief), "--profile", str(self.profile), *extra])
        return status, stream.getvalue()

    def test_checked_pdf_and_previous_output(self):
        revision = self.project.review(brief=self.brief)["revision"]
        code, message = self.export("--expected-revision", revision)
        self.assertEqual(code, 0, message)
        self.assertEqual(len(PdfReader(self.out).pages), 1)
        previous = self.out.read_bytes()
        self.art.write_text(self.project.source.replace("12 OCTOBER", "11 OCTOBER"))
        code, message = self.export("--expected-revision", revision)
        self.assertEqual(code, ExitCode.PREFLIGHT_FAILURE)
        self.assertIn("Stale source revision", message)
        code, message = self.export()
        self.assertEqual(code, ExitCode.PREFLIGHT_FAILURE)
        self.assertIn("12 OCTOBER", message)
        self.assertEqual(self.out.read_bytes(), previous)

    def test_sdk_rechecks_source_and_brand(self):
        self.project.compile()
        self.project.source = self.project.source.replace("#fc4c23", "#123456")
        with self.assertRaises(GSLError) as failure:
            self.project.export_pdf(self.out, profile=self.profile)
        self.assertEqual(failure.exception.exit_code, ExitCode.PREFLIGHT_FAILURE)
        self.assertFalse(self.out.exists())

    def test_unsupported_format(self):
        self.assertNotEqual(self.export(fmt="svg")[0], 0)
        self.assertFalse(self.out.exists())
