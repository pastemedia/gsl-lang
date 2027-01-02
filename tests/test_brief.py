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
