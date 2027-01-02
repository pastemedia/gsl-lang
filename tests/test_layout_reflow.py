from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from gsl.sdk import GSLProject


def art(body):
    return GSLProject('@version 0.8; document d {size:100mm 80mm; page p {' + body + '}}')


def group(layout, width=25, height=40):
    return ('group deck {at:10mm 10mm; size:70mm ' + str(height) + 'mm; layout:' + layout +
            ' rect a {size:42mm 15mm; shrink:0; fill:red;}'
            ' rect b {size:' + str(width) + 'mm 15mm; shrink:0; fill:blue;}}')


class LayoutReflow(unittest.TestCase):
    def test_grid_tracks_and_named_areas(self):
        for layout in ('grid; columns:2;', 'grid; areas:"a b";'):
            with self.subTest(layout=layout):
                project = art(group(layout))
                before = project.source
                fixed, report = project.repair(auto_layout=True)
                self.assertTrue(report["passed"], report)
                self.assertEqual(project.source, before)
                self.assertEqual(report["attempted_changes"][0]["property"], "columns")
                self.assertIn("auto auto", fixed.source)
                self.assertIn(before[before.index("rect a"):before.index("fill:blue;")], fixed.source)
                if "areas" in layout:
                    self.assertIn('areas:"a b";', fixed.source)
                self.assertEqual(fixed.repair(auto_layout=True)[1]["passes"], 0)

    def test_grid_reduces_column_count(self):
        fixed, report = art(group("grid; columns:2;", 35)).repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertIn("columns:1;", fixed.source)

    def test_flex_wraps_non_shrinking_children(self):
        project = art(group("flex; wrap:nowrap; gap:2mm;", 35))
        self.assertEqual(project.review(auto_layout=True)["diagnostics"][0]["layout"]["outside"], ["b"])
        fixed, result = project.repair(auto_layout=True)
        self.assertEqual(fixed.source, project.source.replace("nowrap", "wrap"))
        self.assertEqual(result["attempted_changes"][0]["layout"], "flex")

    def test_reduce_gutter_when_wrapping_does_not_fit(self):
        fixed, report = art(group("flex; gap:6mm;", 25, 20)).repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertIn("gap:3mm", fixed.source)
        self.assertNotIn("wrap:", fixed.source)

    def test_brief_gap(self):
        with TemporaryDirectory() as folder:
            brief = Path(folder) / "job.gslbrief"
            brief.write_text('@brief "More space" {size:100mm 80mm; left-of:p a b 3mm;}')
            fixed, report = art(group("flex; gap:1mm;")).repair(brief=brief, auto_layout=True)
            self.assertTrue(report["passed"], report)
            self.assertIn("gap:3mm", fixed.source)

    def test_locked_or_impossible(self):
        for body in ["layer frozen {locked:true;" + group("grid; columns:2;") + "}",
                     group("flex;", 40, 18)]:
            fixed, report = art(body).repair(auto_layout=True)
            self.assertIsNone(fixed)
            self.assertFalse(report["passed"])
            self.assertEqual(report["attempted_changes"], [])

    def test_masked_text_and_intentional_crop(self):
        body = '''mask m {at:5mm 5mm; circle aperture {at:30mm 30mm; radius:24mm;}
                  rect stock {at:0mm 0mm; size:70mm 70mm; fill:blue;}
                  text label {at:46mm 25mm; size:20mm 10mm; font-size:15pt; content:"HELLO"; fill:white;}}'''
        project = art(body)
        report = project.review(auto_layout=True)
        self.assertGreater(report["diagnostics"][0]["clip"]["lost_pixels"], 0)
        fixed, result = project.repair(auto_layout=True)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["attempted_changes"][0]["reason"], "clipping")
        self.assertEqual(fixed.source.split("text label")[0], project.source.split("text label")[0])
        self.assertIn('content:"HELLO"', fixed.source)

    def test_mask_overlap_move(self):
        body = '''mask m {circle rim {at:35mm 35mm; radius:30mm;}
        rect a {at:20mm 25mm;size:18mm 12mm;fill:red;}
        rect b {at:35mm 25mm;size:18mm 12mm;fill:blue;}}'''
        fixed, report = art(body).repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertIn("at:39.2mm 25mm", fixed.source)

    def test_notch_and_too_small_mask(self):
        from gsl.clip_layout import contains_frame
        self.assertFalse(contains_frame("M0 0 H30 V30 H16 V10 H14 V30 H0 Z",
                                        [2+2j, 2+28j, 28+2j, 28+28j]))
        fixed, result = art('''mask m {circle rim {at:35mm 35mm; radius:4mm;}
          text t {at:20mm 30mm; size:30mm 10mm; content:"Clipped";}}''').repair(auto_layout=True)
        self.assertIsNone(fixed)
        self.assertIsNone(result["diagnostics"][0]["clip"]["move_mm"])

    def test_combined_reflow_and_ink_centering(self):
        from gsl.clip_layout import inspect_label
        path = Path(__file__).resolve().parents[1] / "examples" / "briefs" / "reflow.gsl"
        project = GSLProject.open(path)
        fixed, report = project.repair(auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertEqual([c["reason"] for c in report["attempted_changes"]], ["reflow", "reflow", "clipping"])
        self.assertEqual(project.source, path.read_text())
        page = fixed.gir.pages[0]
        stamp = next(n for layer in page.layers for n in layer.nodes if n.id == "stamp")
        label = next(n for n in stamp.children if n.id == "ticket")
        from gsl.visual import _isolated_page
        from gsl.exporters.raster_exporter import page_image
        ppi = 1200 * 25.4 / 148
        self.assertEqual(inspect_label(page, label, fixed.gir.base_dir, ppi, [stamp])[0], 0)
        proof = page_image(_isolated_page(page, label), fixed.gir.base_dir, ppi, transparent=True)
        x, y, right, bottom = proof.getchannel("A").getbbox()
        self.assertAlmostEqual((x + right) * 12.7 / ppi, 112, delta=.3)
        self.assertAlmostEqual((y + bottom) * 12.7 / ppi, 62, delta=.3)
