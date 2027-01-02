import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from gsl.cli import main
from gsl.diagnostics import GSLError
from gsl.preflight import run_preflight
from gsl.sdk import GSLProject


SOURCE = """@version 0.8;
document d { size: 90mm 70mm;
  page p {
    rect banner { size: 80mm 15mm; fill: linear-gradient(90deg, #abcdef, #112233); stroke: #445566; }
    text title { at: 2mm 18mm; size: 70mm 20mm; content: "Tide"; font-family: "Noto Sans"; fill: #abcdef; }
    rect unused { visible: false; size: 5mm 5mm; fill: #ff0000; }
    group g { opacity: 0; rect transparent { size: 5mm 5mm; fill: #ff0000; } }
  }
}"""


class BrandChecks(unittest.TestCase):
    def test_palette_and_font(self):
        gir = GSLProject(SOURCE).compile(strict=True)
        report = run_preflight(gir, allowed_colors=["#ABCDEF", "#112233", "#445566"],
                               allowed_fonts=["noto sans"])
        self.assertTrue(report.passed, report.errors)
        for bad in ([], ["blue"], "#abcdef", [123]):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                run_preflight(gir, allowed_colors=bad)

    def test_profile_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, profile = Path(tmp) / "test.gsl", Path(tmp) / "brand.json"
            src.write_text(SOURCE)
            profile.write_text(json.dumps(dict(allowed_colors=["#abcdef"], allowed_fonts=["Mono"])))
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                code = main(["preflight", str(src), "--profile", str(profile), "--json"])
            self.assertEqual(code, 5)
            errors = json.loads(stream.getvalue())["errors"]
            self.assertCountEqual([(e["code"], e["node_id"]) for e in errors],
                                  [("GSL-PRE-COLOR", "banner")] * 2 + [("GSL-PRE-FONT", "title")])
