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

    def test_shared_brand_tokens_and_agent_repair(self):
        root = Path(__file__).resolve().parents[1] / "examples" / "briefs"
        profile = root / "gallery.gslbrand"
        brief = root / "exhibition.gslbrief"
        source = (root / "invitation.gsl").read_text()
        self.assertIn(profile.read_text(), source)
        source = source.replace(profile.read_text(), '@import "gallery.gslbrand";\n')
        project = GSLProject(source.replace("fill: gallery.sun;", "fill: #0000ff;")
                             .replace("font-family: gallery.typeface;", 'font-family: "Noto Sans";', 1), root)
        result = project.review(brief=brief, profile=profile)
        self.assertFalse(result["passed"])
        violations = {d["code"]: d["node_id"] for d in result["diagnostics"] if d["severity"] == "error"}
        self.assertEqual(violations, {"GSL-PRE-COLOR": "sunrise", "GSL-PRE-FONT": "event"})
        tokens = {v: k for k, v in result["profile"]["tokens"].items()}
        project.patch([
            {"op": "set-prop", "node_id": violations["GSL-PRE-COLOR"], "property": "fill",
             "value": tokens["#fc4c23"]},
            {"op": "set-prop", "node_id": violations["GSL-PRE-FONT"], "property": "font-family",
             "value": tokens["DejaVu Sans"]},
        ], expected_revision=result["revision"], strict=True)
        self.assertTrue(project.review(brief=brief, profile=profile)["passed"])
        self.assertTrue(project.preflight(profile=profile).passed)

    def test_profile_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.json"
            for raw in ['null', '[]', '{"min_effective_ppi":42}', '{"allowed_colors":null}',
                        '{"minimum_effective_ppi":NaN}', '{"max_total_ink_coverage":401}',
                        '{"require_cmyk":"false"}', '{"name":"a","name":"b"}', '{']:
                with self.subTest(raw=raw), self.assertRaises(GSLError):
                    path.write_text(raw)
                    GSLProject(SOURCE).preflight(profile=path)
            path = path.with_suffix(".gslbrand")
            for raw in ['@tokens a { x: #abcdef; x: "Sans"; }', '@import "brand.gsl";',
                        '@tokens a { minimum-effective-ppi: 10pt; }', '@tokens a { style: bold; }']:
                with self.subTest(raw=raw), self.assertRaises(GSLError):
                    path.write_text(raw)
                    GSLProject(SOURCE).preflight(profile=path)

    def test_review_combines_requirements(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, profile, brief = root / "art.gsl", root / "press.json", root / "art.gslbrief"
            src.write_text(SOURCE)
            brief.write_text('@brief "Poster" { size: 90mm 70mm; copy: "Wave"; }')
            profile.write_text('{"name":"Press","allowed_fonts":["Mono"]}')
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                code = main(["review", str(src), "--profile", str(profile), "--brief", str(brief)])
            self.assertEqual(code, 5)
            result = json.loads(stream.getvalue())
            self.assertEqual(result["profile"]["name"], "Press")
            self.assertCountEqual([d["code"] for d in result["diagnostics"] if d["severity"] == "error"],
                                  ["GSL-PRE-FONT", "GSL-BRIEF-005"])

    def test_press_limits_and_image_resolution(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "press.gslbrand"
            profile.write_text('''@tokens press {
                minimum-effective-ppi: 300ppi;
                max-total-ink-coverage: 220%;
                require-cmyk: true;
            }''')
            Image.new("RGB", (275, 275)).save(root / "photo.png")
            project = GSLProject('''@version 0.8; document d { size:90mm 70mm; page p {
                image photo {size:25.4mm 25.4mm; src:asset("photo.png");}
                rect block {size:10mm 10mm; fill:cmyk(60%,60%,60%,60%);}
                rect red {size:10mm 10mm; fill:#f00000;}
            }}''', root)
            self.assertTrue(project.review()["passed"])
            result = project.review(profile=profile)
            self.assertFalse(result["passed"])
            self.assertIn("GSL-PRE-031", [d["code"] for d in result["diagnostics"]])
            self.assertCountEqual([d["code"] for d in result["diagnostics"] if d["severity"] == "error"],
                                  ["GSL-PRE-030", "GSL-PRE-011"])
