from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from gsl.autonomous import create, parse_design
from gsl.cli import main
from gsl.design_style import save_style, style_source
from gsl.diagnostics import GSLError


EXAMPLES = Path(__file__).resolve().parents[1]/"examples/briefs"
SOURCE = '''@version 0.9;
@design "Opening" {
    size: 120mm 180mm;
    headline: title "PRIVATE COPY";
    body: venue "North Quay";
}'''


class DesignStyle(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/"brief.gsldesign"
        self.path.write_text(SOURCE)
        self.out = self.root/"package"
        self.style = self.root/"local.gslstyle"

    def test_approved_alternate_cli_and_replay(self):
        original = create(self.path, self.out)
        self.assertTrue(original["passed"])
        stream = StringIO()
        with redirect_stdout(stream):
            status = main(["save-style", str(self.out), "--concept", "feature", "--out", str(self.style)])
        self.assertEqual(status, 0, stream.getvalue())
        self.assertEqual(json.loads(stream.getvalue())["style"]["prefer"], {"portrait": "feature"})
        self.assertNotIn("PRIVATE", self.style.read_text())
        self.assertNotIn("North Quay", self.style.read_text())
        self.path.write_text(SOURCE.replace("PRIVATE COPY", "FRESH COPY"))
        with redirect_stdout(StringIO()):
            self.assertEqual(main(["create", str(self.path), "--style", str(self.style),
                                   "--out", str(self.root/"next")]), 0)
        replay = json.loads((self.root/"next/report.json").read_text())
        self.assertEqual(replay["selected"], "feature")
        self.assertIn("FRESH COPY", (self.root/"next/design.gsl").read_text())
        before = self.style.read_bytes()
        with self.assertRaises(GSLError):
            save_style([self.out], self.style)
        self.assertEqual(self.style.read_bytes(), before)

    def test_campaign_and_orientation_votes(self):
        result = create(EXAMPLES/"north.gsldesign", self.out, style=EXAMPLES/"north.gslstyle")
        self.assertTrue(result["passed"], result)
        for key, orientation, preferred in (("poster", "portrait", "display"), ("screen", "landscape", "split")):
            job = result["outputs"][key]
            self.assertEqual(job["style_choices"]["orientation"], orientation)
            self.assertEqual(job["style_choices"]["applied"]["prefer"], preferred)
            self.assertEqual(job["style"]["display"], "DejaVu Serif")
            self.assertEqual(job["style"]["paper"], "#102735")
            replay = (self.out/key/"source.gsldesign").read_text()
            self.assertEqual(parse_design(replay)[1]["prefer"], preferred)
        saved = save_style([self.out], self.style)
        self.assertEqual(saved["prefer"], {shape: result["outputs"][key]["selected"]
                                           for shape, key in (("portrait", "poster"), ("landscape", "screen"))})
        self.assertNotIn("North Gallery", self.style.read_text())

    def test_brand_and_explicit_choices_take_priority(self):
        self.path.write_text(SOURCE.replace("headline:", "prefer:stack; density:airy; headline:"))
        profile = self.root/"brand.gslbrand"
        profile.write_text('@tokens store {paper:#ffffff;ink:#111111;accent:#883311;typeface:"DejaVu Sans";}')
        result = create(self.path, self.out, profile, style=EXAMPLES/"north.gslstyle")
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["style"]["paper"], "#ffffff")
        self.assertEqual(result["style"]["display"], "DejaVu Sans")
        self.assertEqual(result["style"]["density"], "airy")
        self.assertEqual(result["style_choices"]["skipped"],
                         {"density": "brief", "prefer": "brief", "display-font": "brand",
                          "body-font": "brand", "palette": "brand"})

    def test_inline_fallbacks_and_syntax(self):
        inline = '''@style {
            palette: #ffffff #eeeeee #aaaaaa;
            display-font: "Definitely Missing 542401";
            prefer: overlay;
        }'''
        self.path.write_text(SOURCE.replace("@design", inline+"\n@design"))
        result = create(self.path, self.out)
        self.assertTrue(result["passed"])
        self.assertEqual(result["style_choices"]["skipped"], {
            "palette": "contrast", "prefer": "incompatible", "display-font": "unavailable"})
        with self.assertRaises(GSLError):
            create(self.path, self.root/"duplicate", style=EXAMPLES/"north.gslstyle")
        for field in ('', 'density:full;', 'prefer: feature; prefer:stack;', 'prefer:wide split;',
                      'palette:#000000 #ffffff;', 'display-font:"One, Two";', 'copy:"untrusted";',
                      'body-font:asset("a");', 'prefer: portrait display; prefer: portrait stack;'):
            with self.subTest(field=field), self.assertRaises(GSLError):
                parse_design(SOURCE.replace("@design", "@style {"+field+"} @design"))

    def test_stale_and_malformed_proofs_cannot_be_saved(self):
        report = create(self.path, self.out)
        winner = next(c for c in report["concepts"] if c["layout"] == report["selected"])
        for file in ("design.gsl", report["selected"]+".gsl", winner["preview"]):
            target = self.out/file
            data = target.read_bytes()
            target.write_bytes(data+b" ")
            with self.subTest(file=file), self.assertRaises(GSLError):
                save_style([self.out], self.style)
            self.assertFalse(self.style.exists())
            target.write_bytes(data)
        with self.assertRaises(GSLError):
            style_source([self.out], concept="overlay")
        winner["preview"] = "../outside.png"
        (self.out/"report.json").write_text(json.dumps(report))
        with self.assertRaises(GSLError):
            style_source([self.out])

    def test_profile_cannot_import_or_replace_brief(self):
        for source in ('@import "other";', '@style {prefer: stack;} @design "new" {}'):
            self.style.write_text(source)
            with self.assertRaises(GSLError):
                create(self.path, self.out, style=self.style)
            self.assertFalse(self.out.exists())

    def test_book_respects_theme_and_checks_every_page(self):
        report = create(EXAMPLES/"coast.gsldesign", self.out, style=EXAMPLES/"north.gslstyle")
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["style_choices"]["skipped"], {
            "prefer": "multi-page", "density": "multi-page", "palette": "brief"})
        saved = save_style([self.out], self.style)
        self.assertEqual(saved["display-font"], "DejaVu Serif")
        self.assertEqual(saved["palette"][0], "#eff5ea")
        self.assertNotIn("prefer", saved)
        (self.out/report["pages"][-1]["preview"]).write_bytes(b"changed")
        with self.assertRaises(GSLError):
            style_source([self.out])

    def test_font_fit_retry_keeps_size_and_palette(self):
        self.path.write_text('''@design "Fit" {
            size:35mm 21mm; safe-inset:2mm; min-font-size:24pt; headline:title "iiiiiiii";
        }''')
        self.style.write_text('''@style {
            display-font:"DejaVu Sans Mono"; palette: #000000 #ffffff #ffcc77;
        }''')
        report = create(self.path, self.out, style=self.style)
        self.assertTrue(report["passed"], report)
        audit = report["style_choices"]
        self.assertEqual(audit["retry"]["fonts"]["display-font"], "DejaVu Sans Mono")
        self.assertIn("GSL-FIT-001", audit["retry"]["diagnostics"])
        self.assertEqual(audit["skipped"]["display-font"], "font-fit")
        self.assertEqual(report["style"]["paper"], "#000000")
        self.assertEqual(report["policy"]["minimum_pt"], 24)
        self.assertEqual(report, json.loads((self.out/"report.json").read_text()))
