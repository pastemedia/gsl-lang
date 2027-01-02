"""GSL 0.8 geometry and publishing regressions."""
from pathlib import Path
import tempfile
import unittest

from gsl.cli import main
from gsl.diagnostics import GSLError
from gsl.formatter import format_source
from gsl.gir import GIRDocument
from gsl.sdk import GSLProject

ART = Path(__file__).resolve().parents[1] / "examples/adaptive/poster.gsl"


def compile_nodes(body, prefix=""):
    source = "@version 0.8; " + prefix + " document d { size: 100mm 60mm; page p { " + body + " } }"
    return GSLProject(source).compile(strict=True).pages[0].layers[0].nodes


class Layout(unittest.TestCase):
    def test_math_and_forward_edges(self):
        a, b = compile_nodes("""
            rect a { width: calc((parent.width - b.width) / 2); height: min(50vh, 1in); }
            rect b { size: calc(2cm + 5mm * 2) max(1mm, 10vw); }
        """)
        self.assertEqual((a.w_mm, a.h_mm, b.w_mm, b.h_mm), (35, 25.4, 30, 10))

    def test_invalid_dimensions_and_cycles(self):
        for expr in ("calc(10mm + 2)", "calc(1mm * 2px)", "calc(10mm / 0)",
                     "calc(a.width + 2mm)", "clamp(2mm, 3mm)", "calc(1mm - 2mm)"):
            with self.subTest(expr=expr), self.assertRaises(GSLError):
                compile_nodes("rect a { width: " + expr + "; height: 2mm; }")

    def test_flex_grow_shrink_reverse_and_wrap(self):
        def row(options):
            return compile_nodes("group line { size: 100mm 40mm; layout: flex; gap: 4mm; " +
                                 options + " }")[0].children
        a, b = row("align: center; rect a {size: 8mm 10mm; grow: 1;} rect b {size: 8mm 20mm; grow: 3;}")
        self.assertEqual((a.w_mm, b.w_mm, b.x_mm, b.y_mm), (28, 68, 32, 10))
        a, b = row("direction: row-reverse; rect a {size: 80mm 10mm;} rect b {size: 40mm 10mm;}")
        self.assertEqual((a.w_mm, a.x_mm, b.w_mm, b.x_mm), (64, 36, 32, 0))
        a, b = row("wrap: wrap; rect a {size: 80mm 10mm;} rect b {size: 40mm 10mm;}")
        self.assertEqual((b.x_mm, b.y_mm), (0, 14))

    def test_grid_tracks(self):
        group = compile_nodes("""group grid {
            size: 100mm 60mm; layout: grid; columns: 12mm 1fr 2fr; gap: 2mm;
            rows: auto 1fr; rect a {size: 12mm 10mm;} rect b {} rect c {} rect e {}
        }""")[0]
        self.assertEqual([(n.x_mm,n.y_mm,n.w_mm,n.h_mm) for n in group.children],
                         [(0,0,12,10), (14,0,28,10), (44,0,56,10), (0,12,12,48)])
        for spec in ("0fr", "repeat(0, 2fr)", "repeat(50000, 1fr)", "120mm 1fr"):
            with self.subTest(spec=spec), self.assertRaises(GSLError):
                compile_nodes("group g {size: 100mm 50mm; layout: grid; columns: " + spec + "; rect r {} }")

    def test_component_slot_and_expression(self):
        nodes = compile_nodes("""instance card {component: Card; w: 20mm;
            slot icon {rect shape {size: 2mm 2mm;}} }""",
            """@component Card(w) {rect bg {size: calc(w * 2) 10mm;} slot icon {} }""")
        bg, slot = nodes[0].children
        self.assertEqual(bg.w_mm, 40)
        self.assertEqual(slot.children[0].id, "card__shape")

    def test_variant_and_format(self):
        formatted = format_source(ART.read_text())
        self.assertEqual(format_source(formatted), formatted)
        default = GSLProject(formatted).compile(strict=True)
        self.assertEqual(default.size_mm, (200, 120))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "out.gir"
            self.assertEqual(main(["compile", str(ART), "--variant", "square", "--strict", "--out", str(path)]), 0)
            square = GIRDocument.from_json(path.read_text())
        self.assertEqual(square.size_mm, (140, 140))
        _, header, grid = square.pages[0].layers[0].nodes
        self.assertGreater(header.children[0].h_mm, 0)
        self.assertEqual(grid.children[2].y_mm, 53.5)
        with self.assertRaises(GSLError):
            GSLProject.open(ART, variant="missing").compile()
