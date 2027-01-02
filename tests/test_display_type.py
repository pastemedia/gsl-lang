from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from gsl.autonomous import create, parse_design
from gsl.diagnostics import GSLError
from gsl.exporters import raster_exporter
from gsl.sdk import GSLProject


POSTER = Path(__file__).resolve().parents[1]/"examples/briefs/print-lab.gsldesign"


class DisplayType(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.out = self.root/"proof"

    def test_poster_ink_spacing_and_editable_copy(self):
        report = create(POSTER, self.out)
        self.assertEqual(report["selected"], "display")
        candidates = {c["layout"]: c for c in report["concepts"]}
        display = candidates["display"]
        self.assertEqual(display["word_breaks"], 0)
        self.assertGreater(display["spacing"]["ink_fraction"], candidates["stack"]["spacing"]["ink_fraction"])
        self.assertLess(display["spacing"]["penalty"], candidates["stack"]["spacing"]["penalty"])
        project = GSLProject.open(self.out/"design.gsl")
        self.assertTrue(project.review(brief=self.out/"checks.gslbrief", auto_layout=True)["passed"])
        nodes = {n.id: n for n in project.gir.pages[0].layers[0].nodes}
        self.assertEqual(nodes["event"].content, "PRINT LAB")
        self.assertGreater(nodes["event"].font_size_pt, 1.24*nodes["activity"].font_size_pt)
        self.assertGreater(nodes["accent"].y_mm, nodes["event"].y_mm + nodes["event"].h_mm)
        self.assertGreater(nodes["activity"].y_mm, nodes["accent"].y_mm + nodes["accent"].h_mm)

    def test_critique_cannot_demote_headline(self):
        path = self.root/"job.gsldesign"
        path.write_text('''@design "Gallery" { size:120mm 160mm; prefer:display;
            headline: title "OPEN"; body: venue "Gallery"; }''')

        def critic(request):
            display = request["layout"] == "display"
            return dict(proof_id=request["proof_id"], score=95 if display else 60, issues=[],
                        edits=[dict(target="title", property="font-size", value="10pt")] if display else [])

        result = create(path, self.out, critic=critic)
        self.assertEqual(result["selected"], "display")
        chosen = next(c for c in result["concepts"] if c["layout"] == "display")
        self.assertIn("hierarchy", chosen["visual_reviews"][0]["rejected"][0]["message"])
        self.assertEqual(chosen["selected_review"], 0)

    def test_infeasible_concept_keeps_other_candidates(self):
        path = self.root/"job.gsldesign"
        path.write_text('''@design "Compact" { size:70mm 55mm; prefer:display;
            min-font-size:18pt; headline: title "MMMMMMMM"; body: note "Today"; }''')
        result = create(path, self.out)
        self.assertTrue(result["passed"], result)
        display = next(c for c in result["concepts"] if c["layout"] == "display")
        self.assertFalse(display["passed"])
        self.assertFalse((self.out/"display.gsl").exists())

    def test_dense_details_keep_time_and_venue_readable(self):
        path = self.root/"dense.gsldesign"
        path.write_text(POSTER.read_text().replace("prefer: display;", "prefer: display; density: dense;"))
        report = create(path, self.out)
        self.assertEqual(report["selected"], "display")
        project = GSLProject.open(self.out/"design.gsl")
        nodes = {n.id: n for n in project.gir.pages[0].layers[0].nodes}
        self.assertEqual(nodes["date"].wrapped_lines, ["12 May   /   10 am"])
        self.assertGreater(nodes["place"].font_size_pt, nodes["date"].font_size_pt)

    def test_density_proofs_and_rtl(self):
        path = self.root/"event.gsldesign"
        fractions = []
        for density in ("airy", "dense"):
            path.write_text(f'''@design "Community exhibition" {{
                size: 420px 600px; density: {density}; prefer: display;
                language: title "ar";
                headline: title "معرض الحروف";
                body: venue "City Gallery";
            }}''')
            out = self.root/density
            result = create(path, out)
            display = next(c for c in result["concepts"] if c["layout"] == "display")
            self.assertTrue(display["passed"], display)
            self.assertEqual(display["typography"]["title"]["direction"], "rtl")
            self.assertEqual(display["spacing"]["density"], density)
            self.assertEqual(display["word_breaks"], 0)
            fractions.append(display["spacing"]["ink_fraction"])
            self.assertIn('direction:rtl;', (out/"display.gsl").read_text())
        self.assertLess(*fractions)

    def test_invalid_density(self):
        for setting in ("density:tiny;", "density:dense; density:airy;", 'density:"airy";'):
            with self.subTest(setting=setting), self.assertRaises(GSLError):
                parse_design('@design "Display" {size:100mm 130mm; headline:a "A"; body:b "B";' + setting + '}')

    def test_reject_conflicting_roles(self):
        for roles in ('headline: a "A";', 'body: b "B"; headline: a "A";',
                      'headline:a "A"; headline:b "B";', 'headline:a "A"; hero:b "b.png";',
                      'headline:a "A"; body:b "B"; motif:arches;'):
            with self.subTest(roles=roles), self.assertRaises(GSLError):
                parse_design('@design "Display" { prefer:display; size:100mm 130mm;' + roles + '}')


class PaintedBounds(unittest.TestCase):
    def test_partial_and_transparent_composites_match_full_canvas(self):
        for alpha in (0, 128, 255):
            source = Image.new("RGBA", (50, 80), (120, 10, 40, 0))
            source.paste((80, 130, 65, alpha), (11, 3, 45, 22))
            target = Image.new("RGBA", source.size, (240, 10, 80, 120))
            expected = Image.alpha_composite(target, source)
            raster_exporter._composite_paint(target, source)
            self.assertEqual(expected.tobytes(), target.tobytes())

    def test_rotated_group_and_bleed_have_identical_pixels(self):
        page = GSLProject('''@version 0.8; document d {size:90mm 75mm; bleed:3mm;
          page p {rect bg {at:-3mm -3mm; size:96mm 81mm; fill:#171810;}
            group g {at:45mm 3mm; size:30mm 40mm; rotate:25deg; opacity:0.7;
              text a {size:27mm 15mm;content:"HELLO";font-size:12pt;fill:white;}
              circle b {at:6mm 12mm;radius:4mm;fill:red;}
            }
          }}''').compile(strict=True).pages[0]
        for bleed in (False, True):
            result = raster_exporter.page_image(page, ".", 96, include_bleed=bleed)
            with patch.object(raster_exporter, "_composite_paint", Image.Image.alpha_composite):
                original = raster_exporter.page_image(page, ".", 96, include_bleed=bleed)
            self.assertEqual(result.tobytes(), original.tobytes())
