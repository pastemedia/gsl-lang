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

    def test_nested_flex_inside_auto_sized_grid_cell(self):
        group = compile_nodes("""group grid {
            size: 100mm 60mm; layout: grid; columns: 1fr 1fr; rows: 1fr;
            group cell {layout: flex; justify: end; align: center; rect mark {size: 5mm 10mm;}}
        }""")[0]
        mark = group.children[0].children[0]
        self.assertEqual((mark.x_mm, mark.y_mm), (45, 25))

    def test_fit_text(self):
        title, fixed = compile_nodes("""
          group g { size:60mm 30mm; layout:grid; areas:"title" "fixed";
            text title {font-size:44pt; fit-text:10pt 1; content:"OPEN STUDIOS"; overflow:error;}
            text fixed {font-size:14pt; fit-text:10pt; content:"Hi";}
          }""")[0].children
        self.assertEqual(title.wrapped_lines, ["OPEN STUDIOS"])
        self.assertTrue(10 <= title.font_size_pt < 44)
        self.assertFalse(title.overflowed)
        self.assertEqual(fixed.font_size_pt, 14)
        multi = compile_nodes('text t {size:80mm 12mm; font-size:32pt; fit-text:8pt; content:"A\\nB";}')[0]
        self.assertEqual(multi.wrapped_lines, ["A", "B"])
        self.assertAlmostEqual(multi.font_size_pt, 12 * 72 / 25.4 / 2 / 1.25, delta=.01)

    def test_fitted_title_pdf_copy(self):
        import shutil
        import subprocess
        from gsl.exporters.pdf_exporter import export_pdf
        from pypdf import PdfReader

        gir = GSLProject(ART.with_name("areas.gsl").read_text()).compile(strict=True)
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "cover.pdf"
            export_pdf(gir, pdf)
            page = PdfReader(pdf).pages[0]
            self.assertIn("/GSLAnchor", page["/Resources"]["/Font"])
            if shutil.which("pdftotext"):
                text = subprocess.check_output(["pdftotext", str(pdf), "-"], text=True)
                self.assertEqual(text.count("OPEN STUDIOS"), 1)

    def test_fit_text_limits(self):
        for value in ["0pt", "25pt", "8mm", "9pt 0", "9pt 1.5", "9pt 2 3", "9pt; columns: 2"]:
            with self.subTest(value=value), self.assertRaises(GSLError):
                compile_nodes('text t {size:80mm 30mm; content:"Hello"; font-size:24pt; fit-text:' + value + ';}')
        with self.assertRaisesRegex(GSLError, "cannot fit at"):
            compile_nodes('text t {size:12mm 2mm; content:"Hello"; font-size:24pt; fit-text:10pt;}')

    def test_named_grid(self):
        group = compile_nodes("""group grid {size:100mm 60mm; layout:grid;
            areas:"a a b" "c . b"; gap:2mm; rect b {} rect a {} rect c {} }""")[0]
        self.assertEqual([(c.id, c.x_mm, c.y_mm, c.w_mm, c.h_mm) for c in group.children],
                         [("b", 68, 0, 32, 60), ("a", 0, 0, 66, 29), ("c", 0, 31, 32, 29)])
        for spec in ['"a a" "b a"', '"a" "b b"', '"a ."', '"a b c"', 'a b',
                     '"a b"; columns: 3', '"a b"; rows: 2']:
            with self.subTest(spec=spec), self.assertRaises(GSLError):
                compile_nodes("group g {size:100mm 60mm; layout:grid; areas:" + spec + "; rect a {} rect b {} }")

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


class Publishing(unittest.TestCase):
    def test_running_headings_reset_and_use_final_heading_on_page(self):
        source = """@version 0.8; document d {size:100mm 100mm;
          page a {
            text h {size:80mm 10mm; running-heading:2;}
            text first {size:80mm 10mm; heading-level:2; content:"First";}
            text last {size:80mm 10mm; heading-level:2; content:"Last";}
          }
          page b {
            text prefix {size:80mm 10mm; running-heading:2; content:"Section ";}
            text chapter {size:80mm 10mm; heading-level:1; content:"Reset";}
          }
        }"""
        pages = GSLProject(source).compile(True).pages
        self.assertEqual([p.layers[0].nodes[0].content for p in pages], ["Last", "Section "])
        for setting in ("running-heading:0;", "running-heading:2.5;", "title-ref:t;",
                        "running-heading:1; page-number:both;", 'title-ref:t; href:"#p";'):
            with self.subTest(setting=setting), self.assertRaises(GSLError):
                compile_nodes(f"text t {{ size:80mm 10mm; {setting} }}")

    def test_reader_notes_and_links(self):
        source = """@version 0.8; document d {size:100mm 100mm;
        page p {text a {size:60mm 10mm;content:"A";footnote:"First";}
                text b {size:60mm 10mm;content:"B";footnote:"Second";}
                text c {size:60mm 10mm;content:"C";endnote:"One";}
                text x {size:60mm 20mm;footnotes:true;}}
        page q {text e {size:60mm 10mm;content:"E";footnote:"Third";href:"#a";}
                text f {size:60mm 10mm;content:"F";endnote:"Two";}
                text y {size:60mm 10mm;footnotes:true;}
                text z {size:60mm 6mm;endnotes:true;paginate:true;}}
        }"""
        doc = GIRDocument.from_json(GSLProject(source).compile(True).to_json())
        self.assertEqual(len(doc.pages), 3)
        self.assertEqual(doc.pages[0].layers[0].nodes[-1].content, "[1] First\n[2] Second")
        nodes = doc.pages[1].layers[0].nodes
        self.assertEqual(nodes[0].link_page, 1)
        self.assertEqual([n.content for n in nodes], ["E [1]", "F [2]", "[1] Third", "[1] One"])
        self.assertEqual(doc.pages[2].layers[0].nodes[0].content, "[2] Two")

    def test_invalid_paginated_table(self):
        for count, rows in [(0, "A|B\n1|2"), (2, "A|B\n1"), (1, "A"), (500, "A|B\n1|2")]:
            with self.subTest(count=count, rows=rows), self.assertRaises(GSLError):
                compile_nodes(f'table t {{size:80mm 40mm;rows-per-page:{count};rows:"{rows}";}}')

    def test_references_invalid_fields(self):
        for setting in ('cite: "missing";', 'index-term: "";', 'index-list: true; content: "manual";',
                        'bibliography: false;', 'cite: "entry"; endnote: "note";'):
            with self.subTest(setting=setting), self.assertRaises(GSLError):
                compile_nodes(f"text t {{size:80mm 10mm; {setting}}}")
        with self.assertRaises(GSLError):
            GSLProject(ART.with_name("reference.gsl").read_text().replace(
                "heading-level: 1;", "heading-level: 2;", 1)).compile(True)

    def test_reader_invalid_fields(self):
        for setting in ('footnote: "missing";', 'endnote: "missing";', 'href: "#missing";',
                        'href: "javascript:alert(1)";', 'href: "https://";', 'footnotes: false;',
                        'toc: true; href: "#p";', 'footnotes: true; endnotes: true;'):
            with self.subTest(setting=setting), self.assertRaises(GSLError):
                compile_nodes(f"text t {{ size: 45mm 20mm; {setting} }}")

    def test_navigation_validation(self):
        for setting in ("page-ref: missing;", "heading-level: 0;", "page-number: odd;",
                        "page-number: both; paginate: true;", 'toc: true; content: "manual";'):
            with self.subTest(setting=setting), self.assertRaises(GSLError):
                compile_nodes(f"text t {{ size: 45mm 20mm; {setting} }}")

    def test_paginate(self):
        source = ART.with_name("paginate.gsl").read_text()
        pages = GSLProject(source).compile(True).pages
        self.assertEqual([p.id for p in pages], ["chapter", "chapter__p2"])
        self.assertEqual(len(pages[1].layers[0].nodes), 1)
        story = " ".join(p.layers[0].nodes[-1].content for p in pages)
        self.assertEqual(story.split(), source.split('content: "')[1].split('"')[0].split())
        for invalid in ("paginate: true; next-frame: b;", "paginate: true; columns: 2;"):
            with self.assertRaises(GSLError):
                compile_nodes(f"text a {{size: 40mm 10mm; {invalid}}} text b {{}}")

    def test_linked_story(self):
        story = "One two three four five six seven eight nine ten eleven twelve."
        source = '''@version 0.8; document d {size: 100mm 60mm;
            page p {text a {size: 32mm 5mm; font-size: 10pt; overflow: error;
                content: "STORY"; next-frame: b;}}
            page q {text b {width: 70mm; height: auto;}}
        }'''.replace("STORY", story)
        a, b = [p.layers[0].nodes[0] for p in GSLProject(source).compile(True).pages]
        self.assertEqual(len(a.wrapped_lines), 1)
        self.assertTrue(b.content)
        self.assertEqual(a.content + " " + b.content, story)
        self.assertGreater(b.h_mm, 0)

    def test_linked_paragraph_minima(self):
        story = "One two three four five six seven eight nine ten."
        for setting in ("orphans: 2;", "widows: 50;"):
            a, b = compile_nodes(f'text a {{size: 32mm 5mm; font-size: 10pt; {setting} '
                                 f'content: "{story}"; next-frame: b;}} text b {{width: 70mm; height: auto;}}')
            self.assertEqual((a.content, b.content), ("", story))
        for bad in ("widows: 0;", "orphans: 1.5;"):
            with self.assertRaises(GSLError):
                compile_nodes(f"text a {{size: 20mm 10mm; {bad} next-frame: b;}} text b {{}}")

    def test_invalid_threads(self):
        for other in ("", "text b {content: \"busy\";}", "text b {next-frame: a;}"):
            with self.subTest(other=other), self.assertRaises(GSLError):
                compile_nodes("text a {size: 20mm 10mm; next-frame: b;} " + other)

    def test_columns_preserve_text(self):
        story = "A short line and then several longer words to flow across both columns."
        group = compile_nodes('text story {width: 65mm; height: auto; columns: 2; column-gap: 5mm; '
                              'content: "' + story + '";}')[0]
        a, b = group.children
        self.assertEqual((a.w_mm, b.x_mm), (30, 35))
        self.assertEqual(a.content + " " + b.content, story)
        self.assertLessEqual(abs(len(a.wrapped_lines) - len(b.wrapped_lines)), 1)

    def test_justified_rtl_spans(self):
        frame = compile_nodes('''text label { size:62mm 60mm; text-align:justify; direction:rtl;
            language:"ar"; font-family:"DejaVu Sans";
            span s {content:"مرحبا بكم في رحلة ";}
            span t {content:"Flight 203";language:"en";direction:ltr;}
            span u {content:" إلى القاهرة اليوم عند الساعة العاشرة صباحا.";}
        }''')[0]
        first = [c for c in frame.children if c.y_mm == 0]
        self.assertAlmostEqual(min(c.x_mm for c in first), 0)
        self.assertAlmostEqual(max(c.x_mm + c.w_mm for c in first), 62)
        self.assertGreater(frame.children[-1].y_mm, 0)
        self.assertEqual("".join(c.reading_text for c in frame.children),
                         "مرحبا بكم في رحلة Flight 203 إلى القاهرة اليوم عند الساعة العاشرة صباحا.")
        for prop in ('language:"123";', 'direction:column;'):
            with self.assertRaises(GSLError):
                compile_nodes('text t { span name {content:"ok";' + prop + '}}')

    def test_rich_spans(self):
        group = compile_nodes('''text title {width: 80mm; height: auto; font-size: 14pt;
            span intro {content: "Hello ";}
            span brand {content: "Studio"; font-weight: 700; fill: #ff0000; font-features: "liga=1";}
        }''')[0]
        intro, brand = group.children
        self.assertEqual(brand.font_weight, 700)
        self.assertEqual(brand.font_features, "liga=1")
        self.assertGreater(brand.x_mm, intro.w_mm)
        self.assertEqual(brand.fill.to_rgb_tuple(), (255, 0, 0))


class Vector(unittest.TestCase):
    def test_compound_fill_and_clip(self):
        import subprocess
        from PIL import Image
        import xml.etree.ElementTree as ET

        job = GSLProject("""@version 0.8; document d {size:60mm 40mm;page p {
            group g { combine:difference; fill:#000000; rect outer {size:20mm 20mm;}
                circle hole {at:10mm 10mm;radius:5mm;} }
            mask m {at:30mm 0mm; circle boundary {at:10mm 10mm;radius:8mm;}
                rect art {size:20mm 20mm;fill:#000000;} }
        }}""")
        doc = GIRDocument.from_json(job.compile(True).to_json())
        self.assertTrue(doc.pages[0].layers[0].nodes[1].clip_d)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            job.render_png(root / "art.png", ppi=254)
            pdf = job.export_pdf(root / "art.pdf", crop_marks=False)
            svg = ET.parse(job.export_svg(root / "art.svg"))
            self.assertIsNotNone(svg.find(".//{*}clipPath"))
            subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "254", str(pdf),
                            str(root / "proof")], check=True)
            for name in ("art.png", "proof.png"):
                with self.subTest(name=name), Image.open(root / name) as image:
                    self.assertEqual([image.getpixel((x, 100))[0] < 60 for x in (20, 100, 310, 400)],
                                     [True, False, False, True])


class Timeline(unittest.TestCase):
    def test_sampling_and_animation(self):
        from PIL import Image
        from gsl.studio_server import process_api_request

        path = ART.with_name("motion.gsl")
        job = GSLProject.open(path)
        frame = job.at_time(1).gir
        band = frame.pages[0].layers[0].nodes[1].children[0]
        self.assertEqual(band.x_mm, 34)
        status, response = process_api_request("/api/compile", {"source": job.source, "time": 1})
        self.assertEqual(status, 200)
        self.assertIn('x="34.0000"', response["svg"])
        self.assertEqual(process_api_request("/api/compile", {"source": job.source, "time": -1})[0], 400)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "motion.gif"
            self.assertEqual(main(["animate", str(path), "--fps", "4", "--duration", "2", "--out", str(out)]), 0)
            with Image.open(out) as image:
                self.assertGreater(image.n_frames, 2)
                self.assertEqual(image.info["loop"], 0)
            prior = out.read_bytes()
            with self.assertRaises(GSLError):
                job.animate(out, 10, fps=200)
            self.assertEqual(out.read_bytes(), prior)

    def test_mixed_units(self):
        rect = compile_nodes('rect box {size: tween(1in, 40mm, 1, 3) 2mm;}')[0]
        self.assertEqual(rect.w_mm, 25.4)
        with self.assertRaises(GSLError):
            compile_nodes('rect box {size: tween(2mm, 4deg, 0, 1) 5mm;}')
