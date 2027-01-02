import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from gsl.brief import parse_brief
from gsl.cli import main
from gsl.diagnostics import GSLError

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BRIEFS = EXAMPLES / "briefs"


class DesignReview(unittest.TestCase):
    def review(self, artwork, brief, *options, expected=0):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["review", str(artwork), "--brief", str(brief), *map(str, options)])
        self.assertEqual(code, expected, out.getvalue())
        result = json.loads(out.getvalue())
        self.assertEqual(result["passed"], not expected)
        return result

    def test_bad_briefs(self):
        for fields in ["", "size: 10mm 10mm; pages: 1.5;", "size: 10mm 10mm; safe-inset: 5mm;",
                       "size: 4pt 4pt;", "size: 12mm 14mm; copy: yes;",
                       "size: 3mm 4mm; size: 4mm 5mm;", "size: 3mm 4mm; typo: 0;"]:
            with self.subTest(fields=fields), self.assertRaises(GSLError):
                parse_brief('@brief "Poster" {' + fields + '}')

    def test_outputs(self):
        with TemporaryDirectory() as tmp:
            for name, brief, count in [
                ("invitation", "exhibition", 1), ("flex", "flex", 1),
                ("../adaptive/journal", "journal", 2),
            ]:
                folder = Path(tmp) / brief
                art = BRIEFS / (name + ".gsl")
                spec = BRIEFS / (brief + ".gslbrief")
                result = self.review(art, spec, "--previews", folder)
                self.assertEqual(len(result["pages"]), count)
                for page in result["pages"]:
                    with Image.open(page["preview"]) as image:
                        self.assertEqual(max(image.size), 1200)
            self.review(art, spec, "--previews", folder, expected=2)

    def test_actionable_errors(self):
        with TemporaryDirectory() as tmp:
            spec = Path(tmp) / "brief.gslbrief"
            spec.write_text('@brief "Invite" { size: 148mm 105mm; bleed: 4mm; pages: 2; '
                            'min-font-size: 14pt; safe-inset: 11mm; copy: "12 OCTOBER" "12 OCTOBER"; }')
            result = self.review(BRIEFS / "invitation.gsl", spec, expected=5)
            diagnostics = {d["code"]: d for d in result["diagnostics"]}
            for i in range(2, 7):
                self.assertIn(f"GSL-BRIEF-00{i}", diagnostics)
            self.assertIn("node_id", diagnostics["GSL-BRIEF-003"])
            self.assertIn("span", diagnostics["GSL-BRIEF-004"])
            spec.write_text("invalid {")
            self.review(BRIEFS / "invitation.gsl", spec, expected=2)

    def test_spacing_feedback_and_correction(self):
        with TemporaryDirectory() as tmp:
            spec = Path(tmp) / "design.gslbrief"
            design = Path(tmp) / "design.gsl"
            spec.write_text('@brief "Cover" { size: 100mm 80mm; clearance: a b 5mm; }')

            def position(x, y):
                design.write_text('@version 0.8; document d { size:100mm 80mm; page front {'
                                  'rect a { at:10mm 10mm; size:20mm 20mm; }'
                                  f'rect b {{ at:{x}mm {y}mm; size:10mm 10mm; }} }} }}')

            position(28, 15)
            issue = self.review(design, spec, expected=5)["diagnostics"][0]
            self.assertEqual(issue["code"], "GSL-BRIEF-008")
            self.assertEqual(issue["spacing"]["signed_gap_mm"], -2)
            dx, dy = issue["spacing"]["move_second_mm"]
            self.assertEqual((dx, dy), (7, 0))
            position(28 + dx, 15 + dy)
            self.review(design, spec)
            position(33, 34)
            self.review(design, spec)
            position(33, 33)
            self.review(design, spec, expected=5)

    def test_rotated_nested_spacing_and_inset(self):
        with TemporaryDirectory() as tmp:
            spec = Path(tmp) / "design.gslbrief"
            design = Path(tmp) / "design.gsl"
            design.write_text('''@version 0.8; document d { size:100mm 80mm; page p {
                group g { at:45mm 10mm; rotate:90deg;
                  rect a {at:5mm 10mm; size:20mm 10mm;}
                  text t {at:5mm 36mm; size:20mm 8mm; content:"Hi";}
                }
                rect b {at:40mm 15mm; size:10mm 10mm;}
                rect hidden {size:10mm 10mm; visible:false;}
            }}''')
            spec.write_text('@brief "Test" { size:100mm 80mm; left-of: p a b 5mm; clearance: a b 5mm; }')
            self.review(design, spec)
            spec.write_text('@brief "Test" { size:100mm 80mm; safe-inset:3mm; above: a b 1mm; '
                            'clearance: a hidden 0mm; clearance: wrong a b 0mm; }')
            issues = self.review(design, spec, expected=5)["diagnostics"]
            self.assertCountEqual([d["code"] for d in issues],
                                  ["GSL-BRIEF-004", "GSL-BRIEF-007", "GSL-BRIEF-007", "GSL-BRIEF-008"])

    def test_spacing_validation(self):
        for rule in ("above: a a 1mm", "clearance: a b -1mm", "left-of: a b 1pt",
                     "above: a 1mm", "above: a b c d 2mm"):
            with self.subTest(rule=rule), self.assertRaises(GSLError):
                parse_brief('@brief "Test" {size:50mm 50mm; ' + rule + ';}')
