"""Run with python -m unittest discover -s tests -p native_interop.py and Cargo on PATH."""
import base64
import hashlib
import json
import os
import shutil
from io import BytesIO
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image, ImageChops
from pypdf import PdfReader

from gsl.diagnostics import GSLError
from gsl.exporters.pdf_exporter import export_pdf
from gsl.exporters.raster_exporter import render_raster
from gsl.gir import GIRDocument
from gsl.preflight import run_preflight
from gsl.sdk import GSLProject

ROOT = Path(__file__).resolve().parents[1]
LABEL = ROOT / "examples/multilingual/label.gsl"


def native(command, source, *options):
    return subprocess.check_output(
        ["cargo", "run", "--quiet", "--locked", "-p", "gsl-cli", "--", command, str(source), *options],
        cwd=ROOT / "rust-core", encoding="utf-8",
    )


class NativeInterop(unittest.TestCase):
    def test_styled_footnotes_follow_paginated_and_linked_text(self):
        src = ROOT / "examples/adaptive/fieldnotes.gsl"
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "fieldnotes.pdf"
            linked = Path(tmp) / "linked.gsl"
            linked.write_text('@version 0.8; document d { size:120mm 80mm; page opening {'
                              'text a {size:90mm 8mm; baseline-grid:8mm; next-frame:b; '
                              'span long {content:"Beginning\u2028End ";footnote:"Last word.";}}}'
                              'page closing {text first {content:"Caption";footnote:"First.";}'
                              'text b {at:0mm 15mm; width:80mm; height:auto;}'
                              'text notes {at:0mm 45mm;size:104mm 24mm;footnotes:true;overflow:error;}}}')
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    split = GIRDocument.from_json(native("gir", linked))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "en", "--out", str(pdf))
                else:
                    doc = GSLProject.open(src).compile(True)
                    split = GSLProject.open(linked).compile(True)
                    export_pdf(doc, pdf, tagged=True, language="en", pdf_ua=bool(validator), ua_validator=validator)
                self.assertEqual(len(doc.pages), 2)
                first, second = [p.layers[0].nodes for p in doc.pages]
                self.assertEqual(first[1].content, "[1] Measured at the north pier.\n[2] Wind from the west.")
                self.assertEqual(second[1].content, "[1] Mesure à la jetée nord.")
                self.assertEqual(second[2].content, "2 / 2")
                self.assertEqual(first[0].children[-1].content, "12:26\xa0[2]")
                self.assertEqual(second[0].children[-1].content, "38\xa0[1]")
                reader = PdfReader(pdf)
                self.assertEqual(len(reader.pages), 2)
                self.assertIn("/StructTreeRoot", reader.root_object)
                self.assertEqual(split.pages[0].layers[0].nodes[0].children[-1].content, "Beginning")
                plain, frame, notes = split.pages[1].layers[0].nodes
                self.assertEqual(plain.content, "Caption [1]")
                self.assertEqual(frame.children[-1].content, "End\xa0[2]")
                self.assertEqual(notes.content, "[1] First.\n[2] Last word.")

    def test_styled_path_columns_and_tagged_reading(self):
        import re
        src = ROOT / "examples/adaptive/harbour.gsl"
        story = "".join(re.findall(r'content: "([^"]*)"', src.read_text()))
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "harbour.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "en", "--out", str(pdf))
                else:
                    doc = GSLProject.open(src).gir
                    export_pdf(doc, pdf, tagged=True, language="en", pdf_ua=bool(validator), ua_validator=validator)
                frame, art = doc.pages[0].layers[0].nodes
                self.assertEqual(art.id, "sails")
                self.assertEqual("".join(c.reading_text for c in frame.children), story)
                self.assertTrue(any(c.discretionary_hyphen for c in frame.children))
                left = {}
                for c in frame.children:
                    if c.x_mm < 68:
                        self.assertLessEqual(c.x_mm + c.w_mm, 60.001)
                        left.setdefault(round(c.y_mm / 7), c.x_mm)
                    else:
                        self.assertLessEqual(c.x_mm + c.w_mm, 128.001)
                self.assertEqual(left[0], 0)
                self.assertGreater(left[1], 18)
                self.assertGreater(left[4], left[1])
                self.assertAlmostEqual(left[5], 31.01, delta=.02)
                self.assertEqual(left[7], 0)
                self.assertIn("/StructTreeRoot", PdfReader(pdf).trailer["/Root"])

    def test_styled_exclusion_in_linked_and_paginated_flow(self):
        template = ('@version 0.8; document d { size:120mm 90mm; page p {'
                    'text a {at:5mm 5mm; size:80mm 18mm; baseline-grid:6mm; wrap-around:box; FLOW '
                    'span s {content:"One\u2028Two\u2028Three\u2028Four";}}'
                    'rect box {at:5mm 5mm; size:80mm 6mm;} TARGET }}')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "flow.gsl"
            for flow, target in [("paginate:true;", ""), ("next-frame:b;", "text b {width:90mm;height:auto;}")]:
                src.write_text(template.replace("FLOW", flow).replace("TARGET", target))
                for doc in (GSLProject.open(src).gir, GIRDocument.from_json(native("gir", src))):
                    first, second = [n for p in doc.pages for n in p.layers[0].nodes if n.inline_direction]
                    self.assertEqual([(c.content, c.y_mm) for c in first.children], [("One", 6), ("Two", 12)])
                    self.assertEqual([(c.content, c.y_mm) for c in second.children], [("Three", 0), ("Four", 6)])
                    self.assertEqual(second.children[0].paragraph_direction, "ltr")

    def test_styled_dictionaries_and_tagged_replacement(self):
        src = ROOT / "examples/adaptive/dictionaries.gsl"
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            gir, pdf = Path(tmp) / "words.gir", Path(tmp) / "words.pdf"
            for engine, data in [("rust", native("gir", src)), ("python", GSLProject.open(src).gir.to_json())]:
                doc = GIRDocument.from_json(data)
                runs = doc.pages[0].layers[0].nodes[1].children
                self.assertEqual("".join(c.reading_text for c in runs),
                                 "hyphenation\u2029bibliothèque\u2029conservación\u2029seashore")
                self.assertEqual([c.content for c in runs if c.discretionary_hyphen],
                                 ["hy-", "en-", "biblio-", "conser-", "sea-"])
                self.assertTrue(all(c.x_mm % 24 + c.w_mm <= 16.001 for c in runs))
                if engine == "python":
                    gir.write_text(data)
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", gir, *flags, "--language", "en", "--out", str(pdf))
                else:
                    export_pdf(doc, pdf, tagged=True, language="en", pdf_ua=bool(validator), ua_validator=validator)
                root = PdfReader(pdf).trailer["/Root"]["/StructTreeRoot"]
                def spans(item):
                    if isinstance(item, list):
                        for child in item:
                            yield from spans(child)
                    elif hasattr(item, "get_object"):
                        obj = item.get_object()
                        if isinstance(obj, dict):
                            if obj.get("/S") == "/Span":
                                yield str(obj["/ActualText"])
                            else:
                                yield from spans(obj.get("/K"))
                self.assertEqual(list(spans(root)), [c.reading_text for c in runs])
                runs[0].reading_text = "other"
                with self.assertRaisesRegex(GSLError, "Inline replacement text differs"):
                    export_pdf(doc, pdf, tagged=True, language="en", pdf_ua=True, ua_validator="missing")

    def test_styled_hyphens_across_flow_boundaries(self):
        story = ('@version 0.8; document d {page p {text a {size:16mm 7mm; font-size:12pt; '
                 'font-family:"DejaVu Sans"; baseline-grid:7mm; hyphens:auto; FLOW '
                 'span x {content:"hyphenation ";} span y {language:"fr";content:"bibliothèque";}} TARGET}}')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "flow.gsl"
            for flow, target in [("paginate:true;", ""), ("next-frame:b;", "text b {width:16mm;height:auto;}")]:
                src.write_text(story.replace("FLOW", flow).replace("TARGET", target))
                for doc in (GSLProject.open(src).gir, GIRDocument.from_json(native("gir", src))):
                    frames = [n for p in doc.pages for n in p.layers[0].nodes]
                    self.assertGreater(len(frames), 1)
                    self.assertEqual(frames[0].children[0].content, "hy-")
                    parts = [c for f in frames for c in f.children]
                    self.assertTrue(all(c.x_mm + c.w_mm <= 16.001 for c in parts))
                    self.assertEqual("".join(c.reading_text for c in parts), "hyphenation bibliothèque")

    def test_styled_thread_reflows_with_reading_order(self):
        import re
        src = ROOT / "examples/adaptive/thread.gsl"
        story = "".join(re.findall(r'content: "([^"]*)"', src.read_text()))
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "thread.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "en", "--out", str(out))
                else:
                    doc = GSLProject.open(src).gir
                    export_pdf(doc, out, language="en", tagged=True, pdf_ua=bool(validator), ua_validator=validator)
                frames = [n for p in doc.pages for layer in p.layers for n in layer.nodes]
                self.assertEqual([n.id for n in frames], ["story", "narrow", "wide"])
                parts = [c for n in frames for c in n.children]
                self.assertEqual(len(parts), len({c.id for c in parts}))
                self.assertEqual("".join(c.reading_text for c in parts), story)
                self.assertEqual([n.children[0].paragraph_direction for n in frames], ["rtl", "ltr", "ltr"])
                self.assertEqual([n.children[0].language for n in frames], ["ar", "en", "en"])
                self.assertEqual(frames[-1].children[0].x_mm, 4)
                self.assertGreater(max(c.x_mm for c in frames[-1].children), frames[1].w_mm)
                self.assertAlmostEqual(frames[-1].h_mm, max(c.y_mm for c in frames[-1].children) + 9)
                self.assertEqual(len(PdfReader(out).pages), 2)

    def test_styled_pagination(self):
        base = (ROOT / "examples/adaptive/columns.gsl").read_text()
        story = base.replace("128mm 48mm;", "128mm 18mm; paginate:true;").replace(
            "page schedule {", "page schedule { text folio {at:10mm 50mm; size:100mm 10mm; page-number:both;}")
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "story.gsl", Path(tmp) / "story.pdf"
            expected = "".join(c.reading_text for c in GSLProject(base).gir.pages[0].layers[0].nodes[0].children)
            for columns in (1, 2):
                src.write_text(story.replace("columns: 2", f"columns: {columns}"))
                for engine in ("rust", "python"):
                    if engine == "rust":
                        doc = GIRDocument.from_json(native("gir", src))
                        flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                        native("pdf", src, *flags, "--language", "ar", "--out", str(out))
                    else:
                        doc = GSLProject.open(src).gir
                        export_pdf(doc, out, language="ar", tagged=True, pdf_ua=bool(validator), ua_validator=validator)
                    self.assertEqual(len(doc.pages), 4 // columns)
                    self.assertEqual(len(PdfReader(out).pages), len(doc.pages))
                    fragments = []
                    for i, page in enumerate(doc.pages, 1):
                        nodes = [node for layer in page.layers for node in layer.nodes]
                        frame = next(n for n in nodes if n.id.startswith("programme"))
                        folio = next(n for n in nodes if n.id.startswith("folio"))
                        self.assertIn(str(i), folio.content)
                        self.assertEqual(frame.children[0].paragraph_direction, "rtl" if i <= 2 // columns else "ltr")
                        self.assertEqual({c.y_mm for c in frame.children}, {0, 9})
                        fragments.extend(frame.children)
                    self.assertEqual(len({c.id for c in fragments}), len(fragments))
                    self.assertEqual("".join(c.reading_text for c in fragments), expected)

    def test_vertical_conjuncts_across_span_boundaries(self):
        source = """@version 0.8;
        document signs {size:60mm 60mm; page p {
          text story {at:10mm 10mm; size:10mm 10mm; font-size:10mm; writing-mode:vertical-rl;
            paginate:true; font-family:"Noto Sans Devanagari"; language:"hi";
            span head {content:"क";}
            span linker {content:"्"; fill:#992244;}
            span next {content:"षिক্"; language:"bn"; font-family:"Noto Sans Bengali";}
            span last {content:"ষি"; fill:#992244;}
          }
        }}"""
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "signs.gsl"
            src.write_text(source)
            pdf = Path(tmp) / "signs.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "hi", "--out", str(pdf))
                else:
                    doc = GSLProject.open(src).compile(True)
                    export_pdf(doc, pdf, tagged=True, language="hi", pdf_ua=bool(validator), ua_validator=validator)
                self.assertEqual(len(doc.pages), 2)
                for page, text, lang in zip(doc.pages, ["क्षि", "ক্ষি"], ["hi", "bn"]):
                    frame = page.layers[0].nodes[0]
                    self.assertEqual(len(frame.children), 1)
                    glyph = frame.children[0]
                    self.assertEqual((glyph.content, glyph.reading_text, glyph.language or frame.language),
                                     (text, text, lang))
                if shutil.which("pdftotext"):
                    text = subprocess.check_output(["pdftotext", "-raw", str(pdf), "-"], encoding="utf-8")
                    self.assertEqual(text.split(), ["क्षि", "ক্ষি"])

    def test_indic_conjunct_advances_and_reading(self):
        source = """@version 0.8;
        document d {size:110mm 80mm; page p {
          text story {at:8mm 10mm; size:80mm 60mm; font-size:7mm; line-height:1.5;
            font-family:"Noto Sans Devanagari"; language:"hi";
            span a {content:"शिक्षा और ";}
            span b {content:"विज्ञान\u2028"; fill:#a24132;}
            span c {content:"শিক্ষা ও "; language:"bn"; font-family:"Noto Sans Bengali";}
            span science {content:"বিজ্ঞান"; language:"bn"; font-family:"Noto Sans Bengali"; fill:#a24132;}
          }
        }}"""
        expected = "शिक्षा और विज्ञान\u2028শিক্ষা ও বিজ্ঞান"
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "conjuncts.gsl"
            src.write_text(source)
            pdf = Path(tmp) / "conjuncts.pdf"
            layouts = []
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    native("pdf", src, "--tagged", "--language", "hi", "--out", str(pdf))
                else:
                    doc = GSLProject.open(src).compile(True)
                    export_pdf(doc, pdf, tagged=True, language="hi")
                frame = doc.pages[0].layers[0].nodes[0]
                self.assertEqual([g.content for g in frame.children], expected.split())
                self.assertEqual("".join(g.reading_text for g in frame.children), expected)
                self.assertEqual([g.language or frame.language for g in frame.children], ["hi"] * 3 + ["bn"] * 3)
                layouts.append([(g.x_mm, g.y_mm, g.w_mm) for g in frame.children])
                if shutil.which("pdftotext"):
                    text = subprocess.check_output(["pdftotext", "-raw", str(pdf), "-"], encoding="utf-8")
                    self.assertEqual(text.split(), expected.split())
            for rust, python in zip(*layouts):
                for a, b in zip(rust, python):
                    self.assertAlmostEqual(a, b, delta=.001)

    def test_fractional_advances_at_page_boundaries(self):
        # With DejaVu Sans these phrases measure 5.5009765625 em and exactly
        # 5.5 em. Rounding each glyph at 128 px/em reverses which one fits.
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "boundary.gsl"
            for label, pages in (("قطار GU 42", 2), ("דובאי BS 42", 1)):
                for vertical in (False, True):
                    with self.subTest(label=label, vertical=vertical):
                        frame = "size:27.5mm 5mm;"
                        if vertical:
                            frame = ('size:5mm 32.5mm; writing-mode:vertical-rl; text-orientation:sideways-phrase; '
                                     'span head {content:"A"; text-orientation:upright;}')
                        src.write_text('@version 0.8; document d {size:90mm 90mm; page p { text story {'
                                       'font-size:5mm; font-family:"DejaVu Sans"; line-height:1; paginate:true; '
                                       + frame + 'span label {content:"' + label + '";} } } }')
                        layouts = []
                        for doc in (GSLProject.open(src).compile(True), GIRDocument.from_json(native("gir", src))):
                            self.assertEqual(len(doc.pages), pages)
                            rows = [page.layers[0].nodes[0].children for page in doc.pages]
                            self.assertEqual("".join(g.reading_text for row in rows for g in row),
                                             ("A" if vertical else "") + label)
                            layouts.append([[(g.content, round(g.x_mm, 4), round(g.y_mm, 4), round(g.w_mm, 4))
                                             for g in row] for row in rows])
                        self.assertEqual(*layouts)

    def test_ruby_continuations(self):
        validator = os.environ.get("GSL_VERAPDF")
        examples = ROOT / "examples/adaptive"
        with tempfile.TemporaryDirectory() as tmp:
            paged = Path(tmp) / "paged.gsl"
            paged.write_text((examples / "ruby.gsl").read_text().replace("102mm 56mm;", "102mm 16mm; paginate:true;"))
            pdf = Path(tmp) / "reader.pdf"
            for src, expected in (
                (examples / "express.gsl", ["出発案内\u2028قطار GSL 42 إلى دبي\u2028רכבת GSL 42 לדובאי"]),
                (examples / "platform.gsl", ["出発案内 قطار GSL 42 إلى دبي Train GSL 42 to دبي רכבת GSL 42 לדובאי"]),
                (examples / "greetings.gsl", ["世界せかいの言葉で挨拶する。 アラビア語ではمَرْحَبًا、 ヘブライ語ではשָׁלוֹם、 英語ではHello。"]),
                (examples / "transit.gsl", ["東京とうきょう駅を08:30に出発。Hikariの窓から見える富士山は、まだ雪をかぶっている。次は京都きょうと。"]),
                (examples / "waves.gsl", ["海辺うみべの町に朝が来た。遠くから聞こえる波の音に耳を澄ます。白波しらなみが砂浜に小さな貝殻を残して、ゆっくりと引いていく。"]),
                (examples / "harvest.gsl", ["秋の夕暮れ、田園でんえんの向こうの空を、群れ", "をなした渡り鳥わたりどりが南へ飛んでいく。"]),
                (examples / "river.gsl", ["川に朝が来る。", "日本橋にほんばしをくぐり、小さな舟が東京湾とうきょうわんへ向かう。"]),
                (paged, ["古池ふるいけや", "蛙かわず飛びこむ", "水みずの音"]),
            ):
                layouts = []
                for engine in ("rust", "python"):
                    if engine == "rust":
                        doc = GIRDocument.from_json(native("gir", src))
                        flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                        native("pdf", src, *flags, "--language", "ja", "--out", str(pdf))
                    else:
                        doc = GIRDocument.from_json(GSLProject.open(src).compile(True).to_json())
                        export_pdf(doc, pdf, tagged=True, language="ja", pdf_ua=bool(validator), ua_validator=validator)
                    frames = [n for page in doc.pages for layer in page.layers for n in layer.nodes if n.writing_mode]
                    self.assertEqual(["".join(g.reading_text for g in f.children).strip() for f in frames], expected)
                    self.assertEqual(len(doc.pages), len(expected))
                    layouts.append([(g.id, round(g.x_mm, 4), round(g.y_mm, 4))
                                    for f in frames for g in f.children])
                    rotated = {
                        "transit.gsl": [("08:30", "ja"), ("Hikari", "en")],
                        "greetings.gsl": [("مَرْحَبًا", "ar"), ("שָׁלוֹם", "he"), ("Hello", "en")],
                        "express.gsl": [("قطار", "ar"), ("GSL", "en"), ("42", "en"), ("إلى", "ar"),
                                        ("دبي", "ar"), ("רכבת", "he"), ("GSL", "en"), ("42", "en"),
                                        ("לדובאי", "he")],
                        "platform.gsl": [("قطار GSL 42 إلى دبي", "ar"), ("Train GSL 42 to دبي", "en"),
                                         ("רכבת GSL 42 לדובאי", "he")],
                    }.get(src.name, [])
                    modes = {label: "/RlTb" if lang in ("ar", "he") else "/LrTb" for label, lang in rotated}
                    if rotated:
                        sideways = [g for g in frames[0].children if abs(g.rotate_deg) == 90]
                        self.assertEqual([(g.content, g.language or frames[0].language) for g in sideways], rotated)
                        for g in sideways:
                            rtl = modes[g.content] == "/RlTb"
                            self.assertEqual(g.direction, "rtl" if rtl else "ltr")
                            self.assertEqual(g.rotate_deg, -90 if rtl or src.name == "express.gsl" else 90)
                        if src.name == "express.gsl":
                            # Looking along the counterclockwise phrase, GSL precedes 42.
                            for i in (1, 6):
                                self.assertGreater(sideways[i].y_mm, sideways[i+1].y_mm)
                        if shutil.which("pdftotext"):
                            result = ET.fromstring(subprocess.check_output(["pdftotext", "-bbox", str(pdf), "-"]))
                            words = {w.text.strip(): w.attrib for w in result.iter() if w.tag.endswith("}word")}
                            for label in modes:
                                box = words[label]
                                width = float(box["xMax"]) - float(box["xMin"])
                                height = float(box["yMax"]) - float(box["yMin"])
                                self.assertGreater(height, width)
                        for g in sideways:
                            self.assertNotIn("vert=", g.font_features)
                            self.assertGreaterEqual(g.y_mm + (g.h_mm - g.w_mm) / 2, -1e-6)
                            self.assertLessEqual(g.y_mm + (g.h_mm + g.w_mm) / 2, frames[0].h_mm + 1e-6)
                    reader = PdfReader(pdf)
                    self.assertEqual(len(reader.pages), len(expected))
                    readings = {page.indirect_reference.idnum: "" for page in reader.pages}

                    def collect(obj):
                        if hasattr(obj, "get_object"):
                            obj = obj.get_object()
                        if isinstance(obj, list):
                            for item in obj:
                                collect(item)
                        elif isinstance(obj, dict):
                            if obj.get("/S") == "/Span":
                                readings[obj.raw_get("/Pg").idnum] += obj["/ActualText"]
                                label = obj["/ActualText"].strip()
                                if label in modes:
                                    self.assertEqual(obj["/A"]["/WritingMode"], modes[label])
                            collect(obj.get("/K"))

                    collect(reader.trailer["/Root"]["/StructTreeRoot"])
                    self.assertEqual([v.strip() for v in readings.values()], expected)
                if src.name == "waves.gsl":
                    # Kurbo and Python flatten cubics independently. Compare
                    # the projected boundary within the 0.01 mm path tolerance.
                    self.assertEqual(len(layouts[0]), len(layouts[1]))
                    self.assertAlmostEqual(layouts[0][0][2], 33.395, delta=.01)
                    for (a, x, y), (b, u, v) in zip(*layouts):
                        self.assertEqual((a, x), (b, u))
                        self.assertAlmostEqual(y, v, delta=.01)
                else:
                    self.assertEqual(*layouts)

    def test_vertical_ruby(self):
        self.check_ruby("vertical", "vertical-rl", "/TbRl", 2, "東京とうきょう")

    def test_horizontal_ruby(self):
        self.check_ruby("ruby", "horizontal-tb", "/LrTb", 3, "古池ふるいけ")

    def check_ruby(self, example, writing_mode, pdf_mode, count, first):
        src = ROOT / f"examples/adaptive/{example}.gsl"
        positions = []
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / f"{example}.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "ja", "--out", str(pdf))
                else:
                    doc = GIRDocument.from_json(GSLProject.open(src).gir.to_json())
                    export_pdf(doc, pdf, tagged=True, language="ja", pdf_ua=bool(validator), ua_validator=validator)
                frame = doc.pages[0].layers[0].nodes[1]
                self.assertEqual(frame.writing_mode, writing_mode)
                positions.append([(g.content, round(g.x_mm, 4), round(g.y_mm, 4)) for g in frame.children])
                self.assertEqual([g.ruby_role for g in frame.children[:len(first)]],
                                 ["RB"] * 2 + ["RT"] * (len(first) - 2))
                if writing_mode == "horizontal-tb":
                    base, _, reading = frame.children[:3]
                    self.assertAlmostEqual(base.x_mm, reading.x_mm)
                    self.assertLess(reading.y_mm + reading.h_mm, base.y_mm)
                    self.assertTrue(all("vert=" not in g.font_features for g in frame.children))
                    self.assertEqual(sum(bool(g.paragraph_direction) for g in frame.children), 1)
                tree = PdfReader(pdf).trailer["/Root"]["/StructTreeRoot"]

                def elements(obj):
                    if hasattr(obj, "get_object"):
                        obj = obj.get_object()
                    if isinstance(obj, list):
                        for item in obj:
                            yield from elements(item)
                    elif isinstance(obj, dict):
                        yield obj
                        yield from elements(obj.get("/K"))

                nodes = list(elements(tree))
                rubies = [n for n in nodes if n.get("/S") == "/Ruby"]
                self.assertEqual(len(rubies), count)
                self.assertEqual([r.get_object()["/S"] for r in rubies[0]["/K"]], ["/RB", "/RT"])
                self.assertEqual("".join(n.get("/ActualText", "") for n in elements(rubies[0])), first)
                paragraph = next(n for n in nodes if n.get("/S") == "/P")
                self.assertEqual(paragraph["/A"]["/WritingMode"], pdf_mode)
            self.assertEqual(*positions)

    def test_optical_margins_and_arabic_justification(self):
        src = ROOT / "examples/adaptive/margins.gsl"
        expected = "الشمس تشرق على المدينة والناس في الشوارع يمشون في ضوء الصباح"
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "margins.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "en", "--out", str(pdf))
                else:
                    doc = GIRDocument.from_json(GSLProject.open(src).gir.to_json())
                    export_pdf(doc, pdf, tagged=True, language="en", pdf_ua=bool(validator), ua_validator=validator)
                title, _, story = doc.pages[0].layers[0].nodes[1:4]
                self.assertLess(title.children[0].x_mm, -1.)
                self.assertEqual("".join(c.reading_text for c in story.children), expected)
                self.assertTrue(any("ـ" in c.wrapped_lines[0] for c in story.children))
                last = story.children[-1].y_mm
                for c in story.children:
                    self.assertNotIn("ـ", c.content)
                    self.assertGreaterEqual(c.x_mm, -.001)
                    self.assertLessEqual(c.x_mm + c.w_mm, story.w_mm + .001)
                    if c.y_mm == last:
                        self.assertEqual(c.wrapped_lines, [c.content])
                tree = PdfReader(pdf).trailer["/Root"]["/StructTreeRoot"]

                def actual(obj):
                    obj = obj.get_object() if hasattr(obj, "get_object") else obj
                    if isinstance(obj, list):
                        return "".join(map(actual, obj))
                    if isinstance(obj, dict):
                        return obj.get("/ActualText", "") + actual(obj.get("/K"))
                    return ""

                reading = actual(tree)
                self.assertIn(expected, reading)
                self.assertNotIn("ـ", reading)

    def test_pair_kerning_and_rtl_margins(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "type.gsl"
            source = """@version 0.8;
document t {size:120mm 100mm; page p {
  text kerning {size:110mm 20mm; font-family:"DejaVu Sans"; font-size:22pt;
    font-features:"liga=0,kern=0"; font-kerning:normal;
    span yes {content:"AVAV ";}
    span no {content:"AVAV"; font-kerning:none;}
  }
  text rtl {at:0mm 25mm; size:80mm 15mm; font-family:"DejaVu Sans"; font-size:18pt;
    optical-margin:auto; content:"«مرحبا بالعالم»";}
}}"""
            src.write_text(source)
            for doc in (GSLProject.open(src).gir, GIRDocument.from_json(native("gir", src))):
                pairs, rtl = doc.pages[0].layers[0].nodes
                yes, no = pairs.children
                self.assertEqual(yes.font_features, "liga=0,kern=1")
                self.assertEqual(no.font_features, "liga=0,kern=0")
                self.assertLess(yes.w_mm, no.w_mm)
                first = rtl.children[0]
                self.assertGreater(first.x_mm + first.w_mm, rtl.w_mm)
            for bad in ("text-justify:kashida", "font-kerning:invalid", "optical-margin:bad"):
                src.write_text(source.replace("optical-margin:auto", bad))
                with self.assertRaises(GSLError):
                    GSLProject.open(src).gir
                with self.assertRaises(subprocess.CalledProcessError):
                    native("gir", src)

    def test_axis_properties_round_trip(self):
        src = ROOT / "examples/adaptive/axes.gsl"
        for doc in (GSLProject.open(src).gir, GIRDocument.from_json(native("gir", src))):
            pair, _, display = GIRDocument.from_json(doc.to_json()).pages[0].layers[0].nodes[-3:]
            self.assertEqual([n.font_variations for n in pair.children], ["wdth=35", "wdth=150"])
            self.assertTrue(all(n.font_optical_sizing == "auto" for n in pair.children))
            self.assertEqual(display.font_variations, "wght=720,wdth=88")
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "invalid.gsl"
            for value in ['font-variations:"wdth=22,wdth=30"', 'font-variations:"wght=NaN"',
                          'font-optical-sizing: invalid']:
                bad.write_text('@version 0.8; document d { page p { text t {size:80mm 20mm;'
                               'content:"Hello";' + value + ';}}}')
                with self.assertRaises(GSLError):
                    GSLProject.open(bad).gir
                with self.assertRaises(subprocess.CalledProcessError):
                    native("gir", bad)

    @unittest.skipUnless(os.environ.get("GSL_ROBOTO_FLEX"), "Requires Roboto Flex on the font path")
    def test_variable_font_measures_and_outlines(self):
        from gsl.typography import outlines
        src = ROOT / "examples/adaptive/axes.gsl"
        for doc in (GSLProject.open(src).gir, GIRDocument.from_json(native("gir", src))):
            narrow, wide = doc.pages[0].layers[0].nodes[2].children
            # Independent HarfBuzz measurements at 24 pt, including opsz mapping.
            self.assertAlmostEqual(narrow.w_mm, 34.0444, delta=.15)
            self.assertAlmostEqual(wide.w_mm, 50.4569, delta=.15)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "axes.gsl"
            shapes = []
            for setting in ["wdth=35", "wdth=150", "opsz=24,wdth=35", "wdth=35,opsz=8"]:
                path.write_text('@version 0.8; document d { page p { text t {size:80mm 40mm;'
                                'font-family:"Roboto Flex";font-size:24pt;font-optical-sizing:auto;'
                                'font-variations:"' + setting + '";content:"Typography Typography";}}}')
                node = GSLProject.open(path).gir.pages[0].layers[0].nodes[0]
                other = GIRDocument.from_json(native("gir", path)).pages[0].layers[0].nodes[0]
                if setting in ("wdth=35", "wdth=150"):
                    for frame in (node, other):
                        self.assertEqual(len(frame.wrapped_lines), 1 if setting == "wdth=35" else 2)
                svg = ET.fromstring(native("svg", path))
                path_data = svg.find(".//*[@id='t']").attrib["d"]
                if setting == "wdth=35":
                    gir = path.with_suffix(".gir")
                    gir.write_text(native("gir", path))
                    restored = ET.fromstring(native("svg", gir))
                    self.assertEqual(restored.find(".//*[@id='t']").attrib["d"], path_data)
                shapes.append((list(outlines(node)), path_data))
            for narrow, wide, explicit, small in zip(*shapes):
                self.assertEqual(narrow, explicit)
                self.assertNotEqual(narrow, wide)
                self.assertNotEqual(narrow, small)

    def test_balanced_paragraphs(self):
        def engines(src):
            yield GSLProject.open(src).gir
            yield GIRDocument.from_json(native("gir", src))

        for doc in engines(ROOT / "examples/adaptive/balance.gsl"):
            arabic, english = doc.pages[0].layers[0].nodes[-2:]
            for frame, direction, text in [
                (arabic, "rtl", "أمسية من الشعر والموسيقى على شاطئ البحر"),
                (english, "ltr", "An evening of poetry and music by the sea"),
            ]:
                self.assertEqual(frame.children[0].paragraph_direction, direction)
                self.assertEqual("".join(c.reading_text for c in frame.children), text)
                self.assertEqual(len({round(c.y_mm, 2) for c in frame.children}), 2)
            self.assertGreater(arabic.children[0].x_mm, arabic.children[1].x_mm)

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "wrap.gsl"
            story = ('@version 0.8; document d { size:100mm 100mm; page p {'
                     'text story {size:35mm 7mm; font-family:"DejaVu Sans"; font-size:12pt;'
                     'baseline-grid:7mm; paginate:true; text-wrap:balance; '
                     'span a {content:"blue blue ";} span b {content:"blue blue";}}}}')
            for mode, expected in [("normal", [3, 1]), ("balance", [2, 2])]:
                src.write_text(story.replace("balance", mode))
                for doc in engines(src):
                    self.assertEqual([len(p.layers[0].nodes[0].children) for p in doc.pages], expected)
            linked = story.replace("paginate:true", "next-frame:tail")[:-2] + "text tail {size:35mm 8mm;} }}"
            src.write_text(linked)
            for doc in engines(src):
                self.assertEqual([len(n.children) for n in doc.pages[0].layers[0].nodes], [2, 2])
            src.write_text(story.split("span a")[0].replace("35mm", "17mm") +
                           'language:"en"; hyphens:auto; content:"hyphenation";}}}')
            for doc in engines(src):
                parts = [r for p in doc.pages for r in p.layers[0].nodes[0].children]
                self.assertEqual("".join(r.reading_text for r in parts), "hyphenation")
                self.assertTrue(any(r.discretionary_hyphen for r in parts))
            for bad in ["invalid", "balance; wrap-around:missing"]:
                src.write_text(story.replace("balance", bad))
                with self.assertRaises(GSLError):
                    GSLProject.open(src).gir
                with self.assertRaises(subprocess.CalledProcessError):
                    native("gir", src)

    def test_styled_columns_reading_order(self):
        src = ROOT / "examples/adaptive/columns.gsl"
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "columns.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "ar", "--out", str(out))
                else:
                    doc = GIRDocument.from_json(GSLProject.open(src).gir.to_json())
                    export_pdf(doc, out, language="ar", tagged=True, pdf_ua=bool(validator), ua_validator=validator)
                frame = doc.pages[0].layers[0].nodes[0]
                self.assertEqual(frame.w_mm, 128)
                self.assertEqual([c.paragraph_direction for c in frame.children if c.paragraph_direction], ["rtl", "ltr"])
                self.assertEqual("".join(c.reading_text for c in frame.children),
                                 "في المكتبة\u2028قراءة القصص\u2028ورشة الكتابة\u2028لقاء مع الكاتب"
                                 "\u2029At the library\u2028Story time\u2028Writing workshop\u2028Meet the author")
                for lang, left, right in [("ar", 68, 128), ("en", 0, 60)]:
                    parts = [c for c in frame.children if c.language == lang]
                    self.assertEqual({c.y_mm for c in parts}, {0, 9, 18, 27})
                    self.assertTrue(all(left <= c.x_mm and c.x_mm + c.w_mm <= right + .001 for c in parts))
                self.assertIn("/StructTreeRoot", PdfReader(out).trailer["/Root"])

    def test_ambiguous_join_hanging_indent_and_link_description(self):
        src = ROOT / "examples/adaptive/guide.gsl"
        project = GSLProject.open(src)
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "guide.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "en", "--out", str(out))
                else:
                    doc = GIRDocument.from_json(project.gir.to_json())
                    export_pdf(doc, out, language="en", tagged=True, pdf_ua=bool(validator), ua_validator=validator)
                title, hours, link = doc.pages[0].layers[0].nodes
                self.assertEqual("".join(c.reading_text for c in title.children), "نهار")
                first, loop, last = title.children
                self.assertEqual(loop.shape_context["text"], "\u200dه\u200d")
                if shutil.which("fc-match") and all(subprocess.check_output(
                        ["fc-match", "-f", "%{family}", name], text=True) == name
                        for name in ("DejaVu Sans", "Noto Naskh Arabic")):
                    self.assertAlmostEqual(loop.y_mm - first.y_mm, -.10, delta=.06)
                    self.assertLess(abs(last.y_mm - first.y_mm), .06)
                    if shutil.which("pdftoppm"):
                        # At 40 pixels/mm sample the ink 0.012 em to either side.
                        # The loop produces two bands. One must match the other glyph.
                        raw = subprocess.check_output(["pdftoppm", "-r", "1016", "-H", "1400",
                                                       "-singlefile", "-gray", str(out)])
                        image = Image.open(BytesIO(raw))
                        seam = round((title.x_mm + first.x_mm) * 40)

                        def centres(x):
                            ink = [y for y in range(image.height) if image.getpixel((x, y)) < 160]
                            starts = [y for y in ink if y - 1 not in ink]
                            ends = [y for y in ink if y + 1 not in ink]
                            return [(a + b) / 2 for a, b in zip(starts, ends)]

                        left, right = centres(seam - 6), centres(seam + 6)
                        self.assertGreaterEqual(len(left), 2)
                        self.assertLessEqual(min(abs(a - b) for a in left for b in right), 3)
                by_word = {c.content: c for c in hours.children}
                self.assertEqual(by_word["Library"].x_mm, 0)
                self.assertEqual(by_word["Monday"].x_mm, 8)
                for word, edge in [("ساعات", 120), ("من", 112)]:
                    self.assertAlmostEqual(by_word[word].x_mm + by_word[word].w_mm, edge, places=4)
                annotation = PdfReader(out).pages[0].annotations[0].get_object()
                self.assertEqual(annotation["/Contents"], "Library information and seasonal opening hours")
                self.assertEqual(annotation["/Contents"], link.link_description)
                self.assertEqual(annotation["/A"]["/URI"], "https://example.org/library")
                self.assertEqual(link.content, "Library information")

    def test_pdf_ua_rejects_invalid_link_descriptions(self):
        src = ROOT / "examples/adaptive/guide.gsl"
        with tempfile.TemporaryDirectory() as tmp:
            bad, out = Path(tmp) / "bad.gsl", Path(tmp) / "bad.pdf"
            for description, error in [("\u200b", "Empty link description"), ("Open\u2067", "Unbalanced bidi controls")]:
                bad.write_text(src.read_text().replace("Library information and seasonal opening hours", description))
                with self.assertRaisesRegex(GSLError, error):
                    GSLProject.open(bad).export_pdf(out, language="en", pdf_ua=True, ua_validator="missing-checker")
                result = subprocess.run(["cargo", "run", "--quiet", "--locked", "-p", "gsl-cli", "--",
                    "pdf", str(bad), "--pdf-ua", "--language", "en", "--ua-validator", "missing-checker",
                    "--out", str(out)], cwd=ROOT / "rust-core", capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertFalse(out.exists())

    def test_multilingual_mixed_paragraph_retains_span_languages(self):
        source = '''@version 0.8; document d {size:100mm 80mm; page p {
          text flow {size:42mm 70mm; at:10mm 10mm; baseline-grid:10mm; first-line-indent:20mm;
            font-family:"DejaVu Sans"; font-size:12pt;
            span a {language:"en"; content:"hello ";}
            span b {language:"fr"; content:"monde"; font-size:18pt;}
          }
        }}'''
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "mixed.gsl"
            src.write_text(source)
            out = src.with_suffix(".pdf")
            project = GSLProject.open(src)
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    native("pdf", src, "--tagged", "--language", "en", "--out", str(out))
                else:
                    doc = project.compile(True)
                    project.export_pdf(out, tagged=True, language="en")
                a, b = doc.pages[0].layers[0].nodes[0].children
                self.assertEqual((a.x_mm, b.x_mm), (20, 0))
                self.assertAlmostEqual(b.y_mm - a.y_mm + (b.font_size_pt - a.font_size_pt) * .85 * 25.4 / 72, 10)
                root = PdfReader(out).trailer["/Root"]["/StructTreeRoot"]["/K"]
                if isinstance(root, list):
                    root = root[0].get_object()
                para = root["/K"][0].get_object()["/K"][0].get_object()
                self.assertNotIn("/Lang", para)
                self.assertEqual([s.get_object()["/Lang"] for s in para["/K"]], ["en", "fr"])

    def test_complex_join_and_multilingual_grid(self):
        src = ROOT / "examples/adaptive/accents.gsl"
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "accents.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "en", "--out", str(out))
                else:
                    doc = GSLProject.open(src).compile(True)
                    export_pdf(doc, out, language="en", tagged=True, pdf_ua=bool(validator), ua_validator=validator)
                word, board = doc.pages[0].layers[0].nodes
                first, rest = word.children
                self.assertEqual(first.content, "بِ")
                self.assertAlmostEqual(rest.x_mm + rest.w_mm, first.x_mm, places=4)
                if shutil.which("fc-match") and all(subprocess.check_output(
                        ["fc-match", "-f", "%{family}", name], text=True) == name
                        for name in ("DejaVu Sans", "Noto Naskh Arabic")):
                    # The kasra cuts through the same scan line as the joining stroke.
                    self.assertAlmostEqual(rest.y_mm - first.y_mm, .27, delta=.08)
                english, arabic, french = [c for c in board.children if c.paragraph_direction]
                self.assertEqual([english.x_mm, french.x_mm], [8, 8])
                self.assertAlmostEqual(arabic.x_mm + arabic.w_mm, 112, places=4)
                continuation = next(c for c in board.children if c.content == "بكم")
                self.assertAlmostEqual(continuation.x_mm + continuation.w_mm, 120, places=4)
                self.assertEqual([english.y_mm, arabic.y_mm, continuation.y_mm, french.y_mm], [0, 18, 27, 45])
                root = PdfReader(out).trailer["/Root"]["/StructTreeRoot"]["/K"]
                if isinstance(root, list):
                    root = root[0].get_object()
                paragraphs = [ref.get_object() for ref in root["/K"][0].get_object()["/K"]]
                self.assertEqual([p["/Lang"] for p in paragraphs], ["ar", "en", "ar", "fr"])
                self.assertEqual("".join(s.get_object()["/ActualText"] for s in paragraphs[0]["/K"]), "بِداية")

    def test_multilingual_paragraphs_and_cursive_strokes(self):
        src = ROOT / "examples/adaptive/crossings.gsl"
        project = GSLProject.open(src)
        validator = os.environ.get("GSL_VERAPDF")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "crossings.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    doc = GIRDocument.from_json(native("gir", src))
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "ar", "--out", str(out))
                else:
                    doc = GIRDocument.from_json(project.gir.to_json())
                    export_pdf(doc, out, language="ar", tagged=True, pdf_ua=bool(validator), ua_validator=validator)
                word, board = doc.pages[0].layers[0].nodes
                starts = [c for c in board.children if c.paragraph_direction]
                self.assertEqual([c.paragraph_direction for c in starts], ["ltr", "rtl", "ltr"])
                self.assertEqual([c.x_mm for c in starts[::2]], [0., 0.])
                self.assertAlmostEqual(starts[1].x_mm + starts[1].w_mm, board.w_mm, places=4)
                self.assertAlmostEqual(board.children[-2].x_mm + board.children[-2].w_mm, board.w_mm, places=4)
                root = PdfReader(out).trailer["/Root"]["/StructTreeRoot"]["/K"]
                if isinstance(root, list):
                    root = root[0].get_object()
                paragraphs = [ref.get_object() for ref in root["/K"][0].get_object()["/K"]]
                self.assertEqual([p["/A"]["/WritingMode"] for p in paragraphs],
                                 ["/RlTb", "/LrTb", "/RlTb", "/LrTb"])
                texts = ["".join(s.get_object()["/ActualText"] for s in p["/K"]) for p in paragraphs]
                self.assertEqual(texts, ["مرحبا", "Welcome", "\u2029أهلا وسهلا\u2028بكم", "\u2029Bienvenue"])
                if shutil.which("pdftoppm") and shutil.which("fc-match") and subprocess.check_output(
                        ["fc-match", "-f", "%{family}", "Noto Naskh Arabic"], text=True) == "Noto Naskh Arabic":
                    # At 40 pixels/mm the unmatched baselines differ by about ten pixels.
                    raw = subprocess.check_output(["pdftoppm", "-r", "1016", "-H", "1400",
                                                   "-singlefile", "-gray", str(out)])
                    image = Image.open(BytesIO(raw))
                    for c in word.children[:2]:
                        seam = round((word.x_mm + c.x_mm) * 40)
                        centres = []
                        for x in (seam - 5, seam + 5):
                            hits = [y for y in range(image.height) if image.getpixel((x, y)) < 160]
                            self.assertTrue(hits)
                            centres.append((min(hits) + max(hits)) / 2)
                        self.assertLessEqual(abs(centres[0] - centres[1]), 3, engine)

    def test_contextual_font_changes(self):
        src = ROOT / "examples/adaptive/faces.gsl"
        project = GSLProject.open(src)
        for doc in (project.compile(True), GIRDocument.from_json(native("gir", src))):
            arabic, latin = doc.pages[0].layers[0].nodes
            self.assertEqual([c.font_weight for c in arabic.children], [400, 700, 400])
            self.assertEqual([c.shape_context["text"] for c in arabic.children],
                             ["م\u200d", "\u200dرحب\u200d", "\u200dا"])
            for c in arabic.children:
                self.assertAlmostEqual(c.w_mm, c.shape_context["width_mm"], places=4)
                self.assertAlmostEqual(c.shape_context["offset_mm"], 0, places=4)
            for frame, word in [(arabic, "مرحبا"), (latin, "office")]:
                self.assertEqual("".join(c.reading_text for c in frame.children), word)
                visual = sorted(frame.children, key=lambda c: c.x_mm)
                for a, b in zip(visual, visual[1:]):
                    self.assertAlmostEqual(a.x_mm + a.w_mm, b.x_mm, places=4)
            # The two halves of an ffi ligature must never come from different faces.
            self.assertTrue(all(c.shape_context is None for c in latin.children))
            self.assertNotEqual(latin.children[0].font_family, latin.children[1].font_family)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "faces.pdf"
            validator = os.environ.get("GSL_VERAPDF")
            for engine in ("rust", "python"):
                if engine == "rust":
                    flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
                    native("pdf", src, *flags, "--language", "ar", "--out", str(out))
                else:
                    project.export_pdf(out, language="ar", tagged=True, pdf_ua=bool(validator),
                                       ua_validator=validator)
                doc = PdfReader(out).trailer["/Root"]["/StructTreeRoot"]["/K"]
                if isinstance(doc, list):
                    doc = doc[0].get_object()
                paragraphs = doc["/K"][0].get_object()["/K"]
                texts = ["".join(s.get_object()["/ActualText"] for s in para.get_object()["/K"])
                         for para in paragraphs]
                self.assertEqual(texts, ["مرحبا", "office"])

    def test_contextual_unicode_breaks_and_nonjoining_letters(self):
        source = '''@version 0.8; document d { size:100mm 100mm; page p {
            text label {size:80mm 90mm; font-family:"DejaVu Sans";
                span a {content:"مَ";} span b {content:"را"; font-weight:700;}
                span c {content:"ب\u2028First\u2029Second\u0085Third";}
            }
        }}'''
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "flow.gsl"
            src.write_text(source)
            for doc in (GSLProject.open(src).compile(True), GIRDocument.from_json(native("gir", src))):
                a, b, c, first, second, third = doc.pages[0].layers[0].nodes[0].children
                self.assertEqual(a.shape_context["text"], "مَ\u200d")
                self.assertEqual(b.shape_context["text"], "\u200dرا")
                self.assertIsNone(c.shape_context)
                self.assertLess(abs(a.y_mm - b.y_mm), .7)
                self.assertTrue(a.y_mm == c.y_mm < first.y_mm < second.y_mm < third.y_mm)
                self.assertEqual(first.reading_text + second.reading_text + third.reading_text,
                                 "\u2028First\u2029Second\u0085Third")

    def test_pdf_ua_inline_checks(self):
        src = ROOT / "examples/adaptive/faces.gsl"
        with tempfile.TemporaryDirectory() as tmp:
            gir, out = Path(tmp) / "invalid.gir", Path(tmp) / "invalid.pdf"
            for title, error in [("Broken\u2067", "Unbalanced bidi controls"),
                                 ("Office", "Empty inline paragraph"), ("Variation", "Empty inline paragraph"), ("Test", "Undetermined text language")]:
                doc = GSLProject.open(src).compile(True)
                office = doc.pages[0].layers[0].nodes[1]
                if title in ("Office", "Variation"):
                    for part in office.children:
                        part.content = part.reading_text = "\u200b" if title == "Office" else "\ufe0f"
                        part.wrapped_lines = [part.content]
                if title == "Test":
                    office.children[0].language = "und"
                gir.write_text(doc.to_json())
                with self.assertRaisesRegex(GSLError, error):
                    export_pdf(doc, out, language="ar", title=title, pdf_ua=True, ua_validator="missing-checker")
                result = subprocess.run(["cargo", "run", "--quiet", "--locked", "-p", "gsl-cli", "--",
                    "pdf", str(gir), "--pdf-ua", "--title", title, "--language", "ar",
                    "--ua-validator", "missing-checker", "--out", str(out)],
                    cwd=ROOT / "rust-core", capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertFalse(out.exists())

    def test_contextual_spans(self):
        src = ROOT / "examples/adaptive/context.gsl"
        project = GSLProject.open(src)
        for doc in [project.compile(True), GIRDocument.from_json(native("gir", src))]:
            welcome, office, train = doc.pages[0].layers[0].nodes
            for frame, word in [(welcome, "مرحبا"), (office, "office")]:
                parts = frame.children
                self.assertEqual("".join(c.content for c in parts), word)
                self.assertTrue(all(c.shape_context["text"] == word for c in parts))
                self.assertAlmostEqual(sum(c.w_mm for c in parts), parts[0].shape_context["width_mm"], places=4)
                origins = [c.x_mm - c.shape_context["offset_mm"] for c in parts]
                self.assertLess(max(origins) - min(origins), .001)
            self.assertGreater(train.children[-1].y_mm, 0)
            for prev, curr in zip(train.children, train.children[1:]):
                if curr.y_mm > prev.y_mm:
                    self.assertNotIn(curr.content[0], "、。")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "context.pdf"
            validator = os.environ.get("GSL_VERAPDF")
            flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
            for engine in ("rust", "python"):
                if engine == "rust":
                    native("pdf", src, *flags, "--language", "ar", "--out", str(out))
                else:
                    project.export_pdf(out, language="ar", tagged=True, pdf_ua=bool(validator),
                                       ua_validator=validator)
                doc = PdfReader(out).trailer["/Root"]["/StructTreeRoot"]["/K"]
                if isinstance(doc, list):
                    doc = doc[0].get_object()
                paragraphs = doc["/K"][0].get_object()["/K"]
                texts = ["".join(s.get_object()["/ActualText"] for s in para.get_object()["/K"])
                         for para in paragraphs]
                self.assertEqual(texts, ["مرحبا", "office", "東京駅から京都駅まで、新幹線で行きます。"])

    @unittest.skipUnless(shutil.which("pdftoppm"), "Poppler required for PDF rendering")
    def test_contextual_gir_rendering(self):
        # Changing only a style boundary must leave the silhouette intact,
        # including when the other engine imports the composed fragments.
        def ink(image):
            return sum(i * count for i, count in enumerate(image.histogram()))

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "proof.gsl"
            gir = src.with_suffix(".gir")
            pdf = src.with_suffix(".pdf")
            controls = {}
            for split in (False, True):
                frames = []
                for name, word, cuts, y in [("ar", "مرحبا", (2, 4), 5), ("en", "office", (2,), 25)]:
                    ends = (*cuts, len(word)) if split else (len(word),)
                    spans = "".join(f'span {name}{i} {{content:"{word[i:j]}";}}'
                                    for i, j in zip((0, *ends), ends))
                    frames.append(f'text {name} {{at:5mm {y}mm; size:80mm 20mm; '
                                  f'font-family:"DejaVu Sans"; font-size:28pt; {spans} }}')
                src.write_text('@version 0.8; document proof { size:90mm 50mm; page p {'
                               + "".join(frames) + '}}')
                for producer, data in [("rust", native("gir", src)), ("python", GSLProject.open(src).gir.to_json())]:
                    gir.write_text(data)
                    for renderer in ("rust", "python"):
                        if renderer == "rust":
                            native("pdf", gir, "--tagged", "--language", "ar", "--out", str(pdf))
                        else:
                            export_pdf(GIRDocument.from_json(data), pdf, tagged=True, language="ar")
                        raw = subprocess.check_output(["pdftoppm", "-r", "144", "-singlefile", "-gray", str(pdf)])
                        image = ImageChops.invert(Image.open(BytesIO(raw)))
                        key = producer, renderer
                        if not split:
                            controls[key] = image
                        else:
                            for top, bottom in [(0, image.height // 2), (image.height // 2, image.height)]:
                                box = (0, top, image.width, bottom)
                                control = controls[key].crop(box)
                                delta = ImageChops.difference(control, image.crop(box))
                                self.assertLess(ink(delta), ink(control) * .05, key)

    def test_contextual_direction_change_is_not_a_wrap_point(self):
        source = '''@version 0.8; document d { size:100mm 60mm; page p {
            text label {size:27mm 45mm; font-family:"DejaVu Sans"; font-size:14pt;
                span a {content:"Start GSLمر";} span b {content:"حبا";} }
        }}'''
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "mixed.gsl"
            src.write_text(source)
            for doc in [GSLProject.open(src).compile(True), GIRDocument.from_json(native("gir", src))]:
                start, latin, first, last = doc.pages[0].layers[0].nodes[0].children
                self.assertGreater(latin.y_mm, start.y_mm)
                self.assertEqual(latin.y_mm, first.y_mm)
                self.assertEqual(first.y_mm, last.y_mm)
                self.assertLess(latin.x_mm, last.x_mm)
                self.assertLess(last.x_mm, first.x_mm)
                self.assertEqual(first.shape_context["text"], "مرحبا")
                self.assertIsNone(latin.shape_context)

    def test_contextual_import_and_replacement_checks(self):
        doc = GSLProject.open(ROOT / "examples/adaptive/context.gsl").compile(True)
        part = doc.pages[0].layers[0].nodes[0].children[0]
        part.reading_text = "Other text"
        with tempfile.TemporaryDirectory() as tmp:
            gir, out = Path(tmp) / "proof.gir", Path(tmp) / "proof.pdf"
            for error in ("Inline replacement text differs", "Invalid shape context"):
                if error == "Invalid shape context":
                    part.reading_text = part.content
                    part.shape_context["text"] = "unrelated"
                gir.write_text(doc.to_json())
                with self.assertRaisesRegex(GSLError, error):
                    export_pdf(GIRDocument.from_json(gir.read_text()), out, tagged=True,
                               language="ar", pdf_ua=True, ua_validator="missing-checker")
                result = subprocess.run(["cargo", "run", "--quiet", "--locked", "-p", "gsl-cli", "--",
                    "pdf", str(gir), "--pdf-ua", "--language", "ar", "--ua-validator", "missing-checker",
                    "--out", str(out)], cwd=ROOT / "rust-core", capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertFalse(out.exists())

    def test_combining_mark_belongs_to_base_span(self):
        source = '''@version 0.8; document d { size:100mm 60mm; page p {
            text label {size:80mm 30mm; span a {content:"Cafe";}
                span b {content:"\u0301 noir"; fill:#884422;} }
        }}'''
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "accent.gsl"
            src.write_text(source)
            for doc in [GSLProject.open(src).compile(True), GIRDocument.from_json(native("gir", src))]:
                first, second = doc.pages[0].layers[0].nodes[0].children
                self.assertEqual((first.content, second.content), ("Cafe\u0301", "noir"))

    def test_style_boundary_is_not_a_word_break(self):
        source = '''@version 0.8; document d { size:100mm 60mm; page p {
          text label {size:25mm 40mm; font-size:12pt; font-family:"DejaVu Sans";
            span start {content:"First GSL";} span end {content:"2026"; font-weight:700;}
          }
        }}'''
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "wrap.gsl"
            src.write_text(source)
            for doc in (GSLProject.open(src).compile(True), GIRDocument.from_json(native("gir", src))):
                a, b, c = doc.pages[0].layers[0].nodes[0].children
                self.assertGreater(b.y_mm, a.y_mm)
                self.assertEqual(b.y_mm, c.y_mm)
                self.assertAlmostEqual(b.x_mm + b.w_mm, c.x_mm, places=4)

    def test_inline_languages_and_structure(self):
        src = ROOT / "examples/adaptive/inline.gsl"
        project = GSLProject.open(src)
        expected = "رحلة GSL 204 إلى القاهرة"
        for doc in (project.compile(True), GIRDocument.from_json(native("gir", src))):
            arabic, hebrew, english = doc.pages[0].layers[0].nodes
            self.assertEqual([n.inline_direction for n in (arabic, hebrew, english)], ["rtl", "rtl", "ltr"])
            first, code, number, prep, city = arabic.children
            self.assertGreater(first.x_mm, number.x_mm)
            self.assertLess(code.x_mm, number.x_mm)
            self.assertLess(city.x_mm, prep.x_mm)
            self.assertEqual(code.font_weight, 700)
            self.assertEqual(hebrew.children[1].content, "A\u202f12")
            self.assertEqual("".join(c.reading_text for c in arabic.children), expected)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "inline.pdf"
            validator = os.environ.get("GSL_VERAPDF")
            flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
            for engine in ("rust", "python"):
                if engine == "rust":
                    native("pdf", src, *flags, "--language", "ar", "--out", str(out))
                else:
                    project.export_pdf(out, tagged=True, language="ar", pdf_ua=bool(validator),
                                       ua_validator=validator)
                tree = PdfReader(out).trailer["/Root"]["/StructTreeRoot"]
                doc = tree["/K"]
                if isinstance(doc, list):
                    doc = doc[0].get_object()
                paragraphs = doc["/K"][0].get_object()["/K"]
                self.assertEqual(len(paragraphs), 3)
                paragraph = paragraphs[0].get_object()
                self.assertEqual(paragraph["/S"], "/P")
                self.assertEqual(paragraph["/A"]["/WritingMode"], "/RlTb")
                spans = [r.get_object() for r in paragraph["/K"]]
                self.assertEqual([s["/S"] for s in spans], ["/Span"] * 5)
                self.assertEqual([s["/Lang"] for s in spans], ["ar", "en", "en", "ar", "ar"])
                self.assertEqual("".join(s["/ActualText"] for s in spans), expected)
                for span in spans:
                    self.assertEqual(tree["/ParentTree"]["/Nums"][1][span["/K"][0]], span.indirect_reference)

    def test_bidi_reading_and_layout(self):
        src = ROOT / "examples/adaptive/bidi.gsl"
        project = GSLProject.open(src)
        for doc in (project.compile(True), GIRDocument.from_json(native("gir", src))):
            title, story, gate, english = doc.pages[0].layers[0].nodes
            self.assertEqual([n.text_align for n in (title, gate, english)], ["right", "right", "left"])
            first, second, latin, number = story.children[:4]
            self.assertGreater(first.x_mm, second.x_mm)
            self.assertLess(latin.x_mm, number.x_mm)
            self.assertAlmostEqual(first.x_mm + first.w_mm, story.w_mm - 5, delta=.05)
            self.assertIn("GSL 204", story.reading_text)
            for run in story.children:
                self.assertGreaterEqual(run.x_mm, -.01)
                self.assertLessEqual(run.x_mm + run.w_mm, story.w_mm + .01)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "bidi.pdf"
            validator = os.environ.get("GSL_VERAPDF")
            flags = ["--pdf-ua", "--ua-validator", validator] if validator else ["--tagged"]
            for engine in ("rust", "python"):
                if engine == "rust":
                    native("pdf", src, *flags, "--language", "ar", "--out", str(out))
                else:
                    project.export_pdf(out, tagged=True, language="ar", pdf_ua=bool(validator),
                                       ua_validator=validator)
                catalog = PdfReader(out).trailer["/Root"]
                self.assertEqual(catalog["/ViewerPreferences"]["/Direction"], "/R2L")
                doc = catalog["/StructTreeRoot"]["/K"]
                if isinstance(doc, list):
                    doc = doc[0].get_object()
                tags = [r.get_object() for r in doc["/K"][0].get_object()["/K"]]
                self.assertEqual([e["/A"]["/WritingMode"] for e in tags], ["/RlTb"] * 3 + ["/LrTb"])
                self.assertEqual(tags[1]["/ActualText"], story.reading_text)
                self.assertEqual(tags[2]["/Lang"], "he")
                if shutil.which("pdftotext"):
                    extracted = subprocess.check_output(["pdftotext", str(out), "-"], text=True)
                    self.assertIn("Flight GSL 204", extracted)
                    self.assertEqual(extracted.count("GSL 204"), 3)
                    self.assertRegex(extracted, "[א-ת]")
                    self.assertRegex(extracted, "[ء-ي]")

    def test_multilingual_reading_order(self):
        src = ROOT / "examples/adaptive/languages.gsl"
        GIRDocument.from_json(native("gir", src))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reader.pdf"
            for engine in ("rust", "python"):
                if engine == "rust":
                    native("pdf", src, "--tagged", "--language", "en", "--out", str(out))
                else:
                    GSLProject.open(src).export_pdf(out, tagged=True, language="en")
                tree = PdfReader(out).trailer["/Root"]["/StructTreeRoot"]
                doc = tree["/K"]
                if isinstance(doc, list):
                    doc = doc[0].get_object()
                elements = [r.get_object() for r in doc["/K"][0].get_object()["/K"]]
                self.assertEqual([e["/Lang"] for e in elements], ["en-GB", "fr-FR", "es"])
                self.assertEqual([e["/K"][0] for e in elements], [2, 0, 1])
                parents = tree["/ParentTree"]["/Nums"][1]
                for e in elements:
                    self.assertEqual(parents[e["/K"][0]], e.indirect_reference)
            bad = Path(tmp) / "bad.gsl"
            book = src.with_name("spreads.gsl")
            for fixture, old, new, error in [
                (src, "reading-order: 2", "reading-order: 1", "Duplicate reading-order"),
                (src, "heading-level: 1", "heading-level: 3", "skipped H3"),
                (book, "Learn about wetland conservation", " ", "Empty Link"),
                (book, "Site | Observations", " | Observations", "Empty TH"),
                (src, "Our multilingual", "\u2067Our multilingual", "Unbalanced bidi controls"),
                (book, "Learn about wetland conservation", "\u200b", "Empty Link"),
                (book, "A round tidal pool", "\u200b", "Empty figure description"),
                (src, "en-GB", "und", "Undetermined text language"),
            ]:
                bad.write_text(fixture.read_text().replace(old, new))
                result = subprocess.run(["cargo", "run", "--quiet", "--locked", "-p", "gsl-cli", "--",
                    "pdf", str(bad), "--pdf-ua", "--language", "en", "--ua-validator", "missing-checker",
                    "--out", str(out)], cwd=ROOT / "rust-core", capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)

    def test_native_reader_structure(self):
        source = ROOT / "examples/adaptive/spreads.gsl"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reader.pdf"
            native("pdf", source, "--tagged", "--language", "en-GB", "--title", "Birds & tides", "--out", str(out))
            reader = PdfReader(out)
            catalog = reader.trailer["/Root"]
            self.assertEqual(catalog["/Lang"], "en-GB")
            self.assertEqual(reader.metadata.title, "Birds & tides")
            self.assertTrue(catalog["/MarkInfo"]["/Marked"])
            self.assertNotIn(b"<pdfuaid:part>", catalog["/Metadata"].get_data())
            nums = catalog["/StructTreeRoot"]["/ParentTree"]["/Nums"]
            parents = dict(zip(nums[::2], nums[1::2]))
            for i, page in enumerate(reader.pages):
                self.assertEqual(page["/Tabs"], "/S")
                self.assertEqual(page["/StructParents"], i)
                self.assertEqual(len(parents[i]), page.get_contents().get_data().count(b"/MCID"))
                for j, ref in enumerate(parents[i]):
                    self.assertEqual(ref.get_object()["/K"][0], j)
            self.assertEqual(parents[0][0].get_object()["/S"], "/H1")
            link = reader.pages[0]["/Annots"][0].get_object()
            self.assertEqual(parents[link["/StructParent"]].get_object()["/S"], "/Link")
            self.assertEqual(parents[1][1].get_object()["/Alt"], "A round tidal pool")
            self.assertEqual(parents[2][2].get_object()["/A"]["/ColSpan"], 2)
            self.assertEqual(parents[2][3].get_object()["/A"]["/RowSpan"], 2)

    def test_path_dictionary_interop(self):
        src = ROOT / "examples/adaptive/shore.gsl"
        for doc in (GIRDocument.from_json(native("gir", src)), GSLProject.open(src).compile(True)):
            story = doc.pages[0].layers[0].nodes[-1]
            self.assertTrue(any(run.content.endswith("-") for run in story.children))
            self.assertIn("Sedimentation", story.reading_text)
            starts = {}
            for node in story.children:
                starts.setdefault(node.y_mm, node.x_mm)
            self.assertGreater(starts[22], starts[0] + 15)
            self.assertLess(starts[44], starts[22])

    @unittest.skipUnless(os.name == "posix", "POSIX validator fixture")
    def test_ua_rejection_is_atomic(self):
        src = ROOT / "examples/adaptive/shore.gsl"
        with tempfile.TemporaryDirectory() as tmp:
            pdf, validator = Path(tmp) / "test.pdf", Path(tmp) / "check"
            pdf.write_bytes(b"original")
            validator.write_text('#!/bin/sh\necho "FAIL $5 ua1"\n')
            validator.chmod(0o700)
            with self.assertRaises(subprocess.CalledProcessError):
                native("pdf", src, "--pdf-ua", "--language", "en", "--ua-validator", str(validator), "--out", str(pdf))
            self.assertEqual(pdf.read_bytes(), b"original")

    @unittest.skipUnless(os.environ.get("GSL_VERAPDF"), "Set GSL_VERAPDF to the veraPDF CLI")
    def test_pdf_ua_machine_checks(self):
        src = ROOT / "examples/adaptive/spreads.gsl"
        checker = os.environ["GSL_VERAPDF"]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "native.pdf"
            native("pdf", src, "--pdf-ua", "--language", "en", "--ua-validator", checker, "--out", str(out))
            other = GSLProject.open(src).export_pdf(Path(tmp) / "python.pdf", pdf_ua=True, language="en", ua_validator=checker)
            for path in (out, other):
                self.assertIn(b"<pdfuaid:part>1", PdfReader(path).trailer["/Root"]["/Metadata"].get_data())

    def test_facing_composition_and_tagged_interchange(self):
        src = ROOT / "examples/adaptive/spreads.gsl"
        native_doc = GIRDocument.from_json(native("gir", src))
        py = GSLProject.open(src).compile(True)
        for a, b in zip(native_doc.pages, py.pages, strict=True):
            self.assertEqual([n.x_mm for n in a.layers[0].nodes], [n.x_mm for n in b.layers[0].nodes])
        def story(doc):
            return doc.pages[1].layers[0].nodes[-1]
        def cells(doc):
            return [n.cell for n in doc.pages[2].layers[0].nodes[-1].children if n.cell]
        self.assertEqual(cells(native_doc), cells(py))
        self.assertEqual(story(native_doc).reading_text, story(py).reading_text)
        for doc in (native_doc, py):
            self.assertEqual(" ".join(n.content for n in story(doc).children),
                             story(py).reading_text.replace("\n", " "))
            for run in story(doc).children:
                self.assertAlmostEqual(run.y_mm % 6, 0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "book.pdf"
            native("pdf", src, "--out", str(path))
            self.assertEqual(PdfReader(path).page_layout, "/TwoPageRight")
            export_pdf(native_doc, path, tagged=True, language="en")
            self.assertIn("/StructTreeRoot", PdfReader(path).trailer["/Root"])

    def test_repeated_master_references_and_pagination(self):
        sample = ROOT / "examples/adaptive/masters.gsl"
        for doc in (GSLProject.open(sample).compile(True), GIRDocument.from_json(native("gir", sample))):
            for i, page in enumerate(doc.pages, 1):
                layer = page.layers[0]
                self.assertEqual(layer.id, page.id + "__master_stationery")
                self.assertEqual(layer.nodes[0].fill.to_rgb_tuple(), (18, 92, 84))
                self.assertEqual(layer.nodes[-1].content, f"{i} / 2")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "master.gsl"
            src.write_text('''@version 0.8;
@master running {
  layer banner {
    text brand {size:70mm 10mm;content:"Field notes";}
    text here {at:0mm 12mm;size:50mm 10mm;href:"#brand";content:"Top";}
    text number {at:0mm 70mm;size:50mm 8mm;page-number:both;}
  }
}
document notebook {
  size:100mm 90mm;
  page intro {master:running;
    text story {at:0mm 24mm;size:80mm 8mm;baseline-grid:8mm;paginate:true;
      span lines {content:"One\u2028Two";}}
  }
  page closing {master:running;
    text reference {at:0mm 36mm;size:90mm 10mm;page-ref:brand;}
  }
}''')
            for doc in (GSLProject.open(src).compile(True), GIRDocument.from_json(native("gir", src))):
                self.assertEqual(len(doc.pages), 3)
                for i, page in enumerate(doc.pages, 1):
                    nodes = [n for layer in page.layers for n in layer.nodes]
                    self.assertIn(f"{i} / 3", [n.content for n in nodes])
                    if i != 2:
                        self.assertEqual(next(n.link_page for n in nodes if n.content == "Top"), i)
                self.assertEqual(doc.pages[-1].layers[-1].nodes[0].link_page, 3)

    def test_shared_artwork_styles(self):
        src = ROOT / "examples/adaptive/styles.gsl"
        nodes = json.loads(native("gir", src))["document"]["pages"][0]["layers"][0]["nodes"]
        py = GSLProject.open(src).compile(True).pages[0].layers[0].nodes
        self.assertEqual([n["text"]["font_size_pt"] for n in nodes], [22, 18, 10])
        for node, expected in zip(nodes, py, strict=True):
            self.assertEqual(node["text"]["font_size_pt"], expected.font_size_pt)
            self.assertEqual(node["fill"]["channels"], list(expected.fill.to_rgb_tuple()))

    def test_paginated_table(self):
        src = ROOT / "examples/adaptive/table.gsl"
        pages = json.loads(native("gir", src))["document"]["pages"]
        py = GSLProject.open(src).compile(True).pages
        self.assertEqual(len(pages), 3)
        for i, (page, other) in enumerate(zip(pages, py, strict=True)):
            table, number = page["layers"][0]["nodes"]
            self.assertEqual(number["text"]["content"], f"{i + 1} / 3")
            self.assertEqual(table["geometry"]["h_mm"], [60, 60, 30][i])
            cells = [n["text"]["content"] for n in table["children"] if n["kind"] == "text"]
            self.assertEqual(cells[:3], ["Location", "Species", "Count"])
            self.assertEqual(cells, [n.content for n in other.layers[0].nodes[0].children if n.kind == "text"])
        self.assertEqual(cells[3:], ["Estuary", "Egret", "2"])

    def test_numbered_headings_bibliography_and_index(self):
        src = ROOT / "examples/adaptive/reference.gsl"
        pages = json.loads(native("gir", src))["document"]["pages"]
        py = GSLProject.open(src).compile(True).pages
        text = [[n["text"]["content"] for n in p["layers"][0]["nodes"]] for p in pages]
        self.assertEqual(text, [[n.content for n in p.layers[0].nodes] for p in py])
        self.assertIn("1.1 The rock pool  ·  2", text[0][1])
        self.assertEqual(text[2][-1], "See also  /  1.1 The rock pool")
        self.assertEqual(text[-1][1], "[1] Field notebook, 12 April.\n[2] Field notebook, 14 April.")
        self.assertEqual(text[-1][-1], "Curlew  ·  2, 3\nRedshank  ·  2")

    def test_chapters_after_pagination(self):
        src = ROOT / "examples/adaptive/chapters.gsl"
        pages = json.loads(native("gir", src))["document"]["pages"]
        py = GSLProject(src.read_text()).compile(True).pages
        self.assertEqual(len(pages), 4)
        for page, other in zip(pages, py, strict=True):
            self.assertEqual([(n["text"]["content"], n["text"].get("link_page", 0))
                              for n in page["layers"][0]["nodes"] if n["kind"] == "text"],
                             [(n.content, n.link_page) for n in other.layers[0].nodes if n.kind == "text"])
        self.assertEqual(py[0].layers[0].nodes[-1].content, "Explore  /  Shelter Bay")
        self.assertEqual(py[2].layers[0].nodes[-2].content, "North shore")
        self.assertEqual(py[3].layers[0].nodes[-1].link_page, 2)
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "chapters.pdf"
            native("pdf", src, "--out", pdf)
            reader = PdfReader(pdf, strict=True)
            action = reader.pages[0].annotations[0].get_object()["/A"]
            self.assertEqual(action["/D"][0].idnum, reader.pages[3].indirect_reference.idnum)

    def test_reader_navigation(self):
        src = ROOT / "examples/adaptive/reader.gsl"
        pages = json.loads(native("gir", src))["document"]["pages"]
        gir = GSLProject(src.read_text()).compile(True)
        self.assertEqual([p["id"] for p in pages], ["contents", "contents__p2", "survey", "sources"])
        for page, py in zip(pages, gir.pages, strict=True):
            self.assertEqual([n["text"]["content"] for n in page["layers"][0]["nodes"]],
                             [n.content for n in py.layers[0].nodes])
        self.assertEqual(gir.pages[0].layers[0].nodes[1].line_links, [3, 3])
        self.assertEqual(gir.pages[1].layers[0].nodes[-1].content, "2 / 4")
        self.assertEqual(gir.pages[2].layers[0].nodes[-1].content, "[1] Measurements are taken at the pier.")
        self.assertEqual(gir.pages[3].layers[0].nodes[1].content, "[1] See the seasonal observation log.")

        def destination(page):
            link = page.annotations[0].get_object()
            return (link["/Dest"] if "/Dest" in link else link["/A"]["/D"])[0].idnum

        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "reader.pdf"
            for engine in ("native", "python"):
                with self.subTest(engine=engine):
                    if engine == "native":
                        native("pdf", src, "--out", pdf)
                    else:
                        export_pdf(gir, pdf, interactive=True)
                    reader = PdfReader(BytesIO(pdf.read_bytes()), strict=True)
                    self.assertEqual(reader.outline[1][0].title, "Midday")
                    self.assertEqual(reader.get_destination_page_number(reader.outline[-1]), 3)
                    self.assertEqual([len(p.annotations or []) for p in reader.pages], [2, 1, 0, 2])
                    self.assertEqual(destination(reader.pages[0]), reader.pages[2].indirect_reference.idnum)
                    self.assertEqual(destination(reader.pages[1]), reader.pages[3].indirect_reference.idnum)
                    self.assertEqual(reader.pages[3].annotations[0].get_object()["/A"]["/URI"],
                                     "https://github.com/pastemedia/gsl-lang")
            export_pdf(gir, pdf)
            self.assertFalse(any(p.annotations for p in PdfReader(pdf).pages))
            native("pdf", src, "--out", pdf, "--page", "sources")
            self.assertEqual(len(PdfReader(pdf).pages[0].annotations), 1)
            data = Path(tmp) / "data.csv"
            data.write_text("name\nAlpha\nBeta\n")
            native("batch", src, "--data", data, "--out", pdf)
            reader = PdfReader(pdf, strict=True)
            self.assertEqual(destination(reader.pages[4]), reader.pages[6].indirect_reference.idnum)

    def test_final_navigation_after_pagination(self):
        src = ROOT / "examples/adaptive/contents.gsl"
        doc = json.loads(native("gir", src))["document"]
        native_text = [[n["text"]["content"] for n in p["layers"][0]["nodes"]] for p in doc["pages"]]
        python_pages = GSLProject(src.read_text()).compile(True).pages
        self.assertEqual(native_text, [[n.content for n in p.layers[0].nodes] for p in python_pages])
        self.assertEqual(native_text[0][1], "The first boats  ·  2\n  Turning tide  ·  4")
        self.assertEqual(native_text[2][-1], "3 / 4")
        self.assertEqual(native_text[-1], ["Turning tide", "See the morning auction on page 2", "4"])
        with tempfile.TemporaryDirectory() as folder:
            short = Path(folder) / "short.gsl"
            short.write_text(src.read_text().replace("100mm 18mm", "100mm 36mm")
                             .replace("page-number: total", "page-ref: afternoon"))
            pages = json.loads(native("gir", short))["document"]["pages"]
            self.assertEqual(len(pages), 3)
            self.assertTrue(pages[0]["layers"][0]["nodes"][1]["text"]["content"].endswith("·  3"))
            self.assertTrue(pages[0]["layers"][0]["nodes"][2]["text"]["content"].endswith("3"))

    def test_parallel_pdf_parts_match_serial_order_and_rollback(self):
        src = ROOT / "examples/vdp_certificates/certificate.gsl"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = ("batch", src, "--data", src.with_name("recipients.csv"), "--chunk-size", "1", "--json")
            def render(jobs):
                dest = root / str(jobs)
                summary = json.loads(native(*args, "--jobs", str(jobs), "--out-dir", dest))
                self.assertEqual((summary["jobs"], summary["files"]), (jobs, 3))
                return [PdfReader(p, strict=True).pages[0]["/Resources"]["/XObject"]["/Artwork"].get_data()
                        for p in sorted(dest.glob("*.pdf"))]
            serial = render(1)
            self.assertEqual(len(set(serial)), 3)
            self.assertEqual(serial, render(2))
            for flags in (("--jobs", "0"), ("--jobs", "2", "--pdfx-validator", "/bin/false")):
                with self.assertRaises(subprocess.CalledProcessError):
                    native(*args, *flags, "--out-dir", root / "failed")
                self.assertEqual(sorted(p.name for p in root.iterdir()), ["1", "2"])

    def test_native_pagination_and_chunked_export(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src = ROOT / "examples/adaptive/paginate.gsl"
            pages = json.loads(native("gir", src))["document"]["pages"]
            self.assertEqual([p["id"] for p in pages], ["chapter", "chapter__p2"])
            self.assertEqual(len(pages[1]["layers"][0]["nodes"]), 1)
            story = " ".join(p["layers"][0]["nodes"][-1]["text"]["content"] for p in pages)
            self.assertEqual(story.split(), src.read_text().split('content: "')[1].split('"')[0].split())
            data = root / "records.csv"
            data.write_text("id\n1\n2\n3\n4\n")
            out = root / "run"
            args = ("batch", src, "--data", data, "--start", "2", "--chunk-size", "2",
                    "--out-dir", out, "--json")
            result = json.loads(native(*args))
            self.assertEqual((result["files"], result["records"], result["pages"]), (2, 3, 6))
            self.assertEqual([len(PdfReader(p).pages) for p in sorted(out.glob("*.pdf"))], [4, 2])
            with self.assertRaises(subprocess.CalledProcessError):
                native(*args)
            data.write_text('id\n1\n2\n3\n"bad')
            failed = root / "failed"
            with self.assertRaises(subprocess.CalledProcessError):
                native("batch", src, "--data", data, "--chunk-size", "1", "--out-dir", failed)
            self.assertFalse(failed.exists())

    def test_native_linked_paragraph_minima(self):
        story = "One two three four five six seven eight nine ten."
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "story.gsl"
            for setting in ("orphans: 2;", "widows: 50;"):
                src.write_text(f"""@version 0.8; document d {{size: 100mm 60mm;
                    page p {{text a {{size: 32mm 5mm; font-size: 10pt; {setting}
                        content: "{story}"; next-frame: b;}}}}
                    page q {{text b {{width: 70mm; height: auto;}}}}
                }}""")
                pages = json.loads(native("gir", src))["document"]["pages"]
                self.assertEqual([p["layers"][0]["nodes"][0]["text"]["content"] for p in pages],
                                 ["", story])

    def test_native_record_sheets(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "cards.gsl"
            src.write_text("""@version 0.8; document cards {size:30mm 30mm;
                page front {image face {size:10mm 10mm;src:asset("{{file}}");}}
                page back {image rear {at:20mm 0mm;size:10mm 10mm;src:asset("{{file}}");}}
            }""")
            data = src.with_suffix(".json")
            colors = [(255,0,0), (0,255,0), (0,0,255), (255,0,255), (0,255,255)]
            rows = [{"file":"unused.png"}]
            for i, color in enumerate(colors):
                name = f"art{i}.png"
                Image.new("RGB", (120, 120), color).save(src.with_name(name))
                rows.append({"file": name})
            data.write_text(json.dumps(rows))
            pdf = src.with_suffix(".pdf")
            args = ("impose", src, "--data", data, "--start", "2", "--sheet", "90x60",
                    "--margin", "10", "--out", pdf, "--json")
            result = json.loads(native(*args, "--duplex", "--order", "cut-and-stack"))
            self.assertEqual(result["physical_sheets"], 3)
            self.assertEqual([[s["record"] for s in side] for side in result["sides"]],
                             [[2, 5], [2, 5], [3, 6], [3, 6], [4], [4]])
            self.assertEqual(len(PdfReader(pdf).pages), 6)
            subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m",
                            "-r254", "-sOutputFile=side-%d.png", pdf], cwd=folder, check=True)
            for side in range(6):
                with Image.open(Path(folder) / f"side-{side+1}.png") as image:
                    for slot, x in enumerate((170, 530)):
                        index = slot * 3 + side // 2
                        expected = colors[index] if index < 5 else (255, 255, 255)
                        self.assertEqual(image.getpixel((899-x if side % 2 else x, 200)), expected)
            seq = json.loads(native(*args, "--duplex", "--limit", "3"))
            self.assertEqual([[s["record"] for s in side] for side in seq["sides"]],
                             [[2, 3], [2, 3], [4], [4]])
            previous = pdf.read_bytes()
            for bad in ([], ["--duplex", "--copies", "2"], ["--duplex", "--page", "0"],
                        ["--duplex", "--mode", "saddle-stitch"]):
                with self.assertRaises(subprocess.CalledProcessError):
                    native(*args, *bad)
            Image.new("RGB", (10, 10), "red").save(src.with_name("art4.png"))
            with self.assertRaises(subprocess.CalledProcessError):
                native(*args, "--duplex")
            self.assertEqual(pdf.read_bytes(), previous)

    def test_native_batch_certificate_and_range(self):
        src = ROOT / "examples/vdp_certificates/certificate.gsl"
        data = src.with_name("recipients.csv")
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "nested" / "batch.pdf"
            args = ("batch", src, "--data", data, "--out", pdf, "--json")
            report = json.loads(native(*args))
            self.assertEqual(report["page_ids"], ["front_rec1", "front_rec2", "front_rec3"])
            reader = PdfReader(pdf, strict=True)
            self.assertEqual(reader.metadata["/GTS_PDFXVersion"], "PDF/X-4")
            self.assertIn("/OutputIntents", reader.trailer["/Root"])
            art = [p["/Resources"]["/XObject"]["/Artwork"].get_data() for p in reader.pages]
            self.assertEqual(len(set(art)), 3)
            for p in reader.pages:
                self.assertAlmostEqual(float(p.trimbox.width) * 25.4 / 72, 297, places=3)
                self.assertAlmostEqual(float(p.bleedbox.width) * 25.4 / 72, 303, places=3)
                self.assertGreater(float(p.mediabox.width), float(p.bleedbox.width))
            selection = json.loads(native(*args, "--start", "2", "--limit", "1"))
            self.assertEqual(selection["page_ids"], ["front_rec2"])
            self.assertEqual(PdfReader(pdf).pages[0]["/Resources"]["/XObject"]["/Artwork"].get_data(), art[1])

    def test_native_batch_multipage_images_codes_and_atomicity(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "tag.gsl"
            src.write_text("""@version 0.8; document tag {size:60mm 30mm;
                page front {image photo {size:10mm 10mm;src:asset("{{file}}");}}
                page back {qrcode code {size:20mm 20mm;data:"{{serial}}";fill:cmyk(0%,0%,0%,100%);}}
            }""")
            for color in ("red", "blue"):
                Image.new("RGB", (120, 120), color).save(src.with_name(color + ".png"))
            data = src.with_suffix(".json")
            rows = [{"file": "red.png", "serial": 100}, {"file": "blue.png", "serial": 101}]
            data.write_text(json.dumps(rows))
            pdf = src.with_suffix(".pdf")
            args = ("batch", src, "--data", data, "--out", pdf, "--json", "--convert-cmyk")
            report = json.loads(native(*args))
            self.assertEqual(report["page_ids"], ["front_rec1", "back_rec1", "front_rec2", "back_rec2"])
            art = [p["/Resources"]["/XObject"]["/Artwork"] for p in PdfReader(pdf).pages]
            self.assertNotEqual(art[1].get_data(), art[3].get_data())
            images = [next(iter(art[i]["/Resources"]["/XObject"].values())).get_object() for i in (0, 2)]
            self.assertNotEqual(images[0].get_data(), images[1].get_data())
            old = pdf.read_bytes()
            for bad in ([], [rows[0], {"file": "red.png"}], [rows[0], {"file": "absent.png", "serial": 99}]):
                data.write_text(json.dumps(bad))
                with self.assertRaises(subprocess.CalledProcessError):
                    native(*args)
                self.assertEqual(pdf.read_bytes(), old)
            data.write_text(json.dumps(rows))
            with self.assertRaises(subprocess.CalledProcessError):
                native("batch", src, "--data", data, "--out", data)
            self.assertEqual(json.loads(data.read_text()), rows)

    def test_native_duplex_sheet_optimization(self):
        src = ROOT / "examples/business_card/card_duplex.gsl"
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "press.pdf"
            args = ("--out", pdf, "--duplex", "--sheet", "auto", "--copies", "23",
                    "--back-offset-x", "0.25", "--back-offset-y", "-0.15", "--json")
            result = json.loads(native("impose", src, *args))
            self.assertEqual(result["sheet_mm"], [210, 297])
            self.assertEqual(result["items_per_sheet"], 9)
            self.assertEqual(result["physical_sheets"], 3)
            self.assertEqual(list(map(len, result["sides"])), [9, 9, 9, 9, 5, 5])
            for front, back in zip(result["sides"][::2], result["sides"][1::2]):
                for a, b in zip(front, back):
                    x, y, w, h = a["trim_mm"]
                    self.assertEqual(b["trim_mm"], [210 - x - w + 0.25, y - 0.15, w, h])
                    self.assertEqual(a["rotation_deg"], -b["rotation_deg"])
            reader = PdfReader(pdf, strict=True)
            self.assertEqual(len(reader.pages), 6)
            self.assertEqual(reader.metadata["/GTS_PDFXVersion"], "PDF/X-4")
            self.assertIn("/OutputIntents", reader.trailer["/Root"])
            self.assertIn(b"/Separation", pdf.read_bytes())
            for page, placements in zip(reader.pages, result["sides"]):
                self.assertAlmostEqual(float(page.mediabox.width) * 25.4 / 72, 210, places=3)
                self.assertEqual(len(page["/Resources"]["/XObject"]), 1)
                self.assertEqual(page.get_contents().get_data().count(b" Do"), len(placements))
            self.assertEqual(reader.pages[0]["/Resources"]["/XObject"].raw_get("/Page0"),
                             reader.pages[4]["/Resources"]["/XObject"].raw_get("/Page0"))

    @unittest.skipUnless(shutil.which("gs"), "Ghostscript required for sheet rendering")
    def test_native_imposed_pixels_and_crop_marks(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "job.gsl"
            src.write_text("""@version 0.8; document job {size:45mm 30mm;
                page front {rect face {size:45mm 30mm;fill:#ff0000;}
                  rect left {size:10mm 30mm;fill:#0000ff;}}
                page back {rect rear {size:45mm 30mm;fill:#00ff00;}
                  rect right {at:35mm 0mm;size:10mm 30mm;fill:#0000ff;}}
            }""")
            pdf = src.with_suffix(".pdf")
            args = ("--sheet", "120mmx130mm", "--margin", "10", "--gutter", "0",
                    "--out", pdf, "--json", "--duplex")
            fixed = json.loads(native("impose", src, *args))
            self.assertEqual(fixed["items_per_sheet"], 6)
            gir = src.with_suffix(".gir")
            gir.write_text(native("gir", src))
            optimized = json.loads(native("impose", gir, *args, "--optimize", "--copies", "5"))
            self.assertEqual(optimized["items_per_sheet"], 7)
            self.assertEqual(optimized["sides"][0][-1]["rotation_deg"], 90)
            self.assertEqual(PdfReader(pdf).trailer["/Root"]["/ViewerPreferences"]["/Duplex"],
                             "/DuplexFlipLongEdge")
            subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m",
                            "-r254", "-sOutputFile=side-%d.png", pdf], cwd=folder, check=True)
            with Image.open(Path(folder) / "side-1.png") as front, Image.open(Path(folder) / "side-2.png") as back:
                self.assertEqual(front.size, (1200, 1300))
                # The blue bar lies on the left of the front and the right of the back.
                for x, y in [(200, 1050), (200, 540)]:
                    self.assertEqual(front.getpixel((x, y)), (0, 0, 255))
                    self.assertEqual(back.getpixel((1199-x, y)), (0, 0, 255))
                self.assertEqual(front.getpixel((200, 250)), (255, 0, 0))
                self.assertEqual(back.getpixel((999, 250)), (0, 255, 0))
                self.assertEqual(front.getpixel((999, 250)), (255, 255, 255))
                # Left edge of the bottom row projects into bottom waste only.
                self.assertLess(max(front.getpixel((150, 1205))), 100)
                self.assertEqual(front.getpixel((150, 1180)), (255, 255, 255))
            short = json.loads(native("impose", gir, *args, "--flip", "short-edge",
                                      "--copies", "1", "--no-crop-marks"))
            self.assertEqual(short["sides"][1][0]["trim_mm"], [15, 80, 45, 30])
            self.assertNotIn(b"0.35 w", PdfReader(pdf).pages[0].get_contents().get_data())

    def test_native_saddle_stitch_order_and_creep(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "book.gsl"
            pages = "".join(f"page p{i} {{rect box{i} {{size:40mm 50mm;fill:#332211;}}}}" for i in range(5))
            src.write_text("@version 0.8; document book {size:40mm 50mm;bleed:2mm;" + pages + "}")
            pdf = src.with_suffix(".pdf")
            result = json.loads(native("impose", src, "--mode", "saddle-stitch", "--creep", "0.4",
                                       "--out", pdf, "--json"))
            self.assertEqual([[slot["page"] for slot in side] for side in result["sides"]],
                             [[None, 0], [1, None], [None, 2], [3, 4]])
            self.assertEqual([s["shift_x_mm"] for s in result["sides"][3]], [0.4, -0.4])
            self.assertEqual(result["physical_sheets"], 2)
            reader = PdfReader(pdf)
            self.assertEqual(len(reader.pages), 4)
            data = reader.pages[3].get_contents().get_data()
            self.assertIn(b"[2 2] 0 d", data)
            self.assertEqual(data.count(b"re\nW"), 2)
            self.assertIn(b"/Page3 Do", data)
            self.assertIn(b"/Page4 Do", data)

    def test_native_imposition_preflight_and_atomicity(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "job.gsl"
            pdf = src.with_suffix(".pdf")
            source = """@version 0.8; document job {size:40mm 20mm;
                page front {rect f {size:20mm 20mm;}}
                page back {image missing {size:20mm 20mm;src:asset("missing.png");}}
            }"""
            src.write_text(source)
            native("impose", src, "--out", pdf, "--page", "front")
            previous = pdf.read_bytes()
            for flags in (("--duplex",), ("--page", "back", "--duplex"), ("--sheet", "5x5"),
                          ("--margin", "NaN"), ("--copies", "0"), ("--duplex", "--back-offset-x", "500")):
                with self.assertRaises(subprocess.CalledProcessError):
                    native("impose", src, "--out", pdf, *flags)
                self.assertEqual(pdf.read_bytes(), previous)
            src.write_text(source.replace("page back {", "page back {size:30mm 20mm;"))
            with self.assertRaises(subprocess.CalledProcessError):
                native("impose", src, "--duplex", "--out", pdf)
            self.assertEqual(pdf.read_bytes(), previous)

    def test_native_overprint_tac_and_knockout(self):
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder) / "stack.gsl"
            job.write_text("""@version 0.8;
                document stack {size:25.4mm 12.7mm; page front {
                  rect base {size:25.4mm 12.7mm;fill:cmyk(100%,0%,0%,0%);}
                  rect top {size:12.7mm 12.7mm;fill:cmyk(0%,100%,0%,0%);overprint:true;}
                } output press {maximum-ink-coverage:150%;}}""")
            out = Path(folder) / "plates"
            args = ("--out-dir", out, "--ppi", "100", "--page", "front", "--json")
            report = json.loads(native("separate", job, *args))
            self.assertEqual(report, json.loads((out / "separations.json").read_text()))
            self.assertEqual(report["max_tac_percent"], 200)
            self.assertEqual(report["tac_exceeded_pixels"], 2500)
            self.assertEqual(report["plates"]["Cyan"]["coverage_percent"], 100)
            with Image.open(out / "tac_heatmap.png") as heat:
                self.assertEqual(heat.getpixel((10, 10)), (230, 35, 40))
                self.assertNotEqual(heat.getpixel((90, 10)), (230, 35, 40))
            with Image.open(out / "composite.png") as composite:
                overlap = composite.getpixel((10, 10))
            gir = job.with_suffix(".gir")
            gir.write_text(native("gir", job))
            ko = json.loads(native("separate", gir, *args, "--no-overprint"))
            self.assertEqual(ko["max_tac_percent"], 100)
            self.assertEqual(ko["tac_exceeded_pixels"], 0)
            self.assertEqual(ko["plates"]["Cyan"]["coverage_percent"], 50)
            with Image.open(out / "composite.png") as composite:
                self.assertNotEqual(overlap, composite.getpixel((10, 10)))
            with self.assertRaises(subprocess.CalledProcessError):
                native("separate", job, *args, "--tac-limit", "401")
            self.assertEqual(ko, json.loads((out / "separations.json").read_text()))

    def test_native_plate_images_and_spot_names(self):
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder) / "patch.gsl"
            Image.new("RGBA", (30, 30), (255, 0, 0, 128)).save(job.with_suffix(".png"))
            job.write_text("""@version 0.8; document d {size:25.4mm 12.7mm;page p {
                rect a {size:12.7mm 12.7mm;fill:spot("A/B",100%,#aaaaaa);}
                rect b {at:12.7mm 0mm;size:12.7mm 12.7mm;fill:spot("A B",100%,#aaaaaa);}
                image patch {at:12.7mm 0mm;size:12.7mm 12.7mm;src:asset("patch.png");}
            }}""")
            report = json.loads(native("separate", job, "--out-dir", folder, "--ppi", "100", "--json"))
            files = [p["file"] for p in report["plates"].values()]
            self.assertEqual(len(set(files)), 6)
            for name, expected in {"A/B": (0, 255), "A B": (255, 128), "Magenta": (255, 127)}.items():
                with Image.open(Path(folder) / report["plates"][name]["file"]) as plate:
                    for x, value in zip((25, 75), expected):
                        self.assertAlmostEqual(plate.getpixel((x, 25)), value, delta=1)

    def test_native_soft_proof_and_gamut_overlay(self):
        from PIL import ImageCms
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "swatches.gsl"
            src.write_text("""@version 0.8; document swatches {size:25.4mm 12.7mm;
              page first {rect paper {size:25.4mm 12.7mm;fill:white;}}
              page second {
                rect redbox {size:12.7mm 12.7mm;fill:#ff0000;}
                rect graybox {at:12.7mm 0mm;size:12.7mm 12.7mm;fill:#808080;}
              }}""")
            png = src.with_suffix(".png")
            args = ("--out", png, "--ppi", "100", "--json", "--page", "second")
            report = json.loads(native("proof", src, *args))
            self.assertEqual(report["out_of_gamut_pixels"], 2500)
            self.assertEqual(report["out_of_gamut_percent"], 50)
            self.assertEqual(report["intent"], "relative-colorimetric")
            rgb, press = [ImageCms.getOpenProfile(str(ROOT / "gsl/profiles" / name))
                          for name in ("srgb.icc", "default_cmyk.icc")]
            with Image.open(png) as proof:
                self.assertEqual(proof.size, (100, 50))
                for x, swatch in ((20, (255, 0, 0)), (70, (128, 128, 128))):
                    image = Image.new("RGB", (1, 1), swatch)
                    ink = ImageCms.profileToProfile(image, rgb, press, renderingIntent=1, outputMode="CMYK")
                    ref = ImageCms.profileToProfile(ink, press, rgb, renderingIntent=1, outputMode="RGB")
                    for actual, expected in zip(proof.getpixel((x, 20)), ref.getpixel((0, 0))):
                        self.assertAlmostEqual(actual, expected, delta=3)
                gray = proof.getpixel((70, 20))
            gir = src.with_suffix(".gir")
            gir.write_text(native("gir", src))
            native("proof", gir, *args, "--gamut-warning")
            with Image.open(png) as overlay:
                self.assertEqual(overlay.getpixel((20, 20))[:3], (255, 0, 255))
                self.assertEqual(overlay.getpixel((70, 20)), gray)
            old = png.read_bytes()
            with self.assertRaises(subprocess.CalledProcessError):
                native("proof", src, "--out", png, "--ppi", "0")
            self.assertEqual(png.read_bytes(), old)

    def test_native_convert_cmyk(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "art.gsl"
            pdf = src.with_suffix(".pdf")
            Image.new("RGBA", (128, 128), (255, 0, 0, 128)).save(src.with_suffix(".png"))
            src.write_text("""@version 0.8; document art {size:60mm 40mm; page p {
                rect color {size:10mm 10mm;fill:#ff0000;stroke:spot("Gold",50%,#ffaa00);}
                rect native {at:10mm 0mm;size:10mm 10mm;fill:cmyk(20%,10%,40%,5%);}
                image logo {at:20mm 0mm;size:10mm 10mm;src:asset("art.png");}
            } output press {conformance:PDF/X-4;}}""")
            args = ("pdf", src, "--out", pdf, "--convert-cmyk")
            native(*args)
            reader = PdfReader(pdf)
            art = reader.pages[0]["/Resources"]["/XObject"]["/Artwork"]
            self.assertIn(b"0 1 1 0 k", art.get_data())
            self.assertIn(b"0.2 0.1 0.4 0.05 k", art.get_data())
            self.assertIn(b"0.5 SCN", art.get_data())
            self.assertNotIn("/WorkingRGB", art["/Resources"]["/ColorSpace"])
            image, = art["/Resources"]["/XObject"].values()
            self.assertEqual(image.get_object()["/ColorSpace"], "/DeviceCMYK")
            self.assertEqual(image.get_object().get_data()[:4], bytes([0, 255, 255, 0]))
            self.assertEqual(image.get_object()["/SMask"].get_data()[0], 128)
            old = pdf.read_bytes()
            for flags in (("--proof",), ("--max-tac", "150")):
                with self.assertRaises(subprocess.CalledProcessError):
                    native(*args, *flags)
                self.assertEqual(pdf.read_bytes(), old)

    def test_native_pdf_inks_from_source_and_gir(self):
        source = ROOT / "examples/adaptive/inks.gsl"
        with tempfile.TemporaryDirectory() as folder:
            gir = Path(folder) / "inks.gir"
            gir.write_text(GSLProject.open(source).compile(strict=True).to_json())
            pdf = gir.with_suffix(".pdf")
            for job in (source, gir):
                self.assertTrue(json.loads(native("preflight", job, "--json"))["passed"])
                native("pdf", job, "--out", pdf)
                art = PdfReader(pdf).pages[0]["/Resources"]["/XObject"]["/Artwork"]
                resources = art["/Resources"]
                space, = resources["/ColorSpace"].values()
                self.assertEqual(space.get_object()[:3], ["/Separation", "/Foil Gold", "/DeviceCMYK"])
                op = resources["/ExtGState"]["/Overprint"]
                self.assertTrue(op["/OP"] and op["/op"])
                self.assertEqual(op["/OPM"], 1)
                for operator in (b"1 0 0 0 k", b"0 1 0 0 k", b"0.5 scn", b"1 SCN"):
                    self.assertIn(operator, art.get_data())
            native("pdf", source, "--proof", "--out", pdf)
            self.assertNotIn(b"/Separation", pdf.read_bytes())

    @unittest.skipUnless(shutil.which("gs"), "Ghostscript required for plate rendering")
    def test_native_pdf_rendered_separations(self):
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "inks.pdf"
            native("pdf", ROOT / "examples/adaptive/inks.gsl", "--out", pdf)
            subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=tiffsep",
                            "-r254", "-sOutputFile=ink-%d.tif", pdf], cwd=folder, check=True)
            report = json.loads(native("separate", ROOT / "examples/adaptive/inks.gsl",
                                       "--out-dir", folder, "--ppi", "254", "--json"))
            self.assertEqual(report["max_tac_percent"], 100)
            # At 10 px/mm sample background, overprinted tint, stroke and knockout fill.
            for name, expected in {"Cyan": [0, 0, 255, 255], "Magenta": [255, 255, 255, 0],
                                   "Foil Gold": [255, 128, 0, 255], "Black": [255] * 4,
                                   "Yellow": [255] * 4}.items():
                with Image.open(Path(folder) / f"ink-1({name}).tif") as plate:
                    with Image.open(Path(folder) / report["plates"][name]["file"]) as preview:
                        self.assertLessEqual(ImageChops.difference(plate, preview).getextrema()[1], 1)
                    for x, value in zip([50, 150, 400, 475], expected):
                        self.assertAlmostEqual(plate.getpixel((x, 150)), value, delta=1, msg=name)

    def test_native_pdf_ink_preflight(self):
        source = (ROOT / "examples/adaptive/inks.gsl").read_text()
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder) / "test.gsl"
            pdf = job.with_suffix(".pdf")
            job.write_text(source.replace("50%", "120%"))
            with self.assertRaises(subprocess.CalledProcessError) as error:
                native("pdf", job, "--proof", "--out", pdf)
            self.assertEqual(error.exception.returncode, 2)  # GIR schema rejects invalid tint
            self.assertFalse(pdf.exists())
            for invalid in (source.replace("Foil Gold", "All"), source.replace("50%", "oops"),
                            source.replace("#ffaa00", "#112233", 1)):
                job.write_text(invalid)
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    native("preflight", job, "--json")
                self.assertIn("GSL-PRE-INK", [e["code"] for e in json.loads(error.exception.output)["errors"]])
                with self.assertRaises(subprocess.CalledProcessError):
                    native("pdf", job, "--out", pdf, "--proof")
                self.assertFalse(pdf.exists())
            job.write_text(source.replace("#ffaa00", "cmyk(10%, 20%, 30%, 40%)"))
            native("pdf", job, "--out", pdf)
            art = PdfReader(pdf).pages[0]["/Resources"]["/XObject"]["/Artwork"]
            space, = art["/Resources"]["/ColorSpace"].values()
            self.assertEqual(space.get_object()[3]["/C1"], [0.1, 0.2, 0.3, 0.4])
            job.write_text(source.replace("rect cyan {", "rect cyan {opacity: 50%;"))
            with self.assertRaises(subprocess.CalledProcessError):
                native("pdf", job, "--out", pdf)
            native("pdf", job, "--proof", "--out", pdf)
            self.assertNotIn(b"/Separation", pdf.read_bytes())

    def test_native_pdf_page_boxes_bleed_and_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source = folder / "job.gsl"
            source.write_text("""@version 0.8;
                document d {size:40mm 20mm; bleed:3mm;
                  page front {rect bg {at:-3mm -3mm; size:46mm 26mm; fill:#19786b;}}
                  page back {size:30mm 30mm; bleed:1mm;
                    rect square {size:30mm 30mm; fill:#eb5835;}}
                  output press {format:pdf; crop-marks:true;}
                }""")
            gir = source.with_suffix(".gir")
            gir.write_text(GSLProject.open(source).compile(strict=True).to_json())
            pdf = folder / "job.pdf"
            for path in (source, gir):
                with self.subTest(path=path):
                    native("pdf", path, "--out", pdf)
                    pages = PdfReader(pdf).pages
                    self.assertEqual(len(pages), 2)
                    for page, w, h, b in zip(pages, (40, 30), (20, 30), (3, 1)):
                        for box, margin, extra in [(page.mediabox, 0, b + 8),
                                                   (page.bleedbox, 8, b),
                                                   (page.trimbox, 8 + b, 0)]:
                            actual = (box.left, box.bottom, box.width, box.height)
                            for v, mm in zip(actual, (margin, margin, w + extra * 2, h + extra * 2)):
                                self.assertAlmostEqual(float(v) * 25.4 / 72, mm, places=4)
                        form = page["/Resources"]["/XObject"]["/Artwork"]
                        self.assertEqual(form["/Subtype"], "/Form")
                    subprocess.run(["pdftoppm", "-singlefile", "-r", "254", "-png",
                                    str(pdf), str(folder / "proof")], check=True)
                    with Image.open(folder / "proof.png") as image:
                        self.assertEqual(image.getpixel((5, 5)), (255, 255, 255))
                        self.assertEqual(image.getpixel((90, 90)), (25, 120, 107))
                        self.assertLess(image.getpixel((110, 40))[0], 100)
                    native("pdf", path, "--out", pdf, "--page", "back", "--no-crop-marks", "--no-bleed")
                    pages = PdfReader(pdf).pages
                    self.assertEqual(len(pages), 1)
                    self.assertAlmostEqual(float(pages[0].mediabox.width) * 25.4 / 72, 30, places=4)

    def test_native_pdf_preflight_atomic_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "test.gsl"
            out = src.with_suffix(".pdf")
            out.write_bytes(b"previous PDF")
            Image.new("RGB", (100, 200), "orange").save(src.with_name("image.png"))
            src.write_text("""@version 0.8; document d {size:60mm 40mm; page p {
                image photo {size:25.4mm 25.4mm; fit:cover; src:asset("image.png");}
                rect ink {size:2mm 2mm;fill:cmyk(90%,80%,70%,40%);}
            } output press {minimum-effective-ppi:150ppi; maximum-ink-coverage:260%;}}""")
            with self.assertRaises(subprocess.CalledProcessError) as error:
                native("preflight", src, "--json")
            self.assertEqual(error.exception.returncode, 4)
            report = json.loads(error.exception.output)
            self.assertFalse(report["passed"])
            self.assertEqual({d["code"] for d in report["errors"]}, {"GSL-PRE-011", "GSL-PRE-030"})
            with self.assertRaises(subprocess.CalledProcessError):
                native("pdf", src, "--proof", "--out", out)
            self.assertEqual(out.read_bytes(), b"previous PDF")
            options = ("--min-ppi", "95", "--max-tac", "290")
            self.assertTrue(json.loads(native("preflight", src, "--json", *options))["passed"])
            native("pdf", src, "--out", out, *options)
            self.assertEqual(len(PdfReader(out).pages), 1)

    def test_native_pdfx_output_intent_and_proof(self):
        src = ROOT / "examples/business_card/card.gsl"
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "card.pdf"
            native("pdf", src, "--out", pdf)
            reader = PdfReader(pdf, strict=True)
            self.assertEqual(reader.pdf_header, "%PDF-1.6")
            self.assertEqual(len(reader.trailer["/ID"]), 2)
            self.assertEqual(reader.metadata["/GTS_PDFXVersion"], "PDF/X-4")
            self.assertEqual(reader.metadata["/Trapped"], "/False")
            catalog = reader.trailer["/Root"]
            xml = ET.fromstring(catalog["/Metadata"].get_data())
            self.assertEqual(xml.findtext(".//{http://www.npes.org/pdfx/ns/id/}GTS_PDFXVersion"), "PDF/X-4")
            intent, = catalog["/OutputIntents"]
            self.assertEqual(intent["/S"], "/GTS_PDFX")
            profile = intent["/DestOutputProfile"]
            self.assertEqual(profile["/N"], 4)
            self.assertEqual(profile.get_data(), (ROOT / "gsl/profiles/default_cmyk.icc").read_bytes())
            art = reader.pages[0]["/Resources"]["/XObject"]["/Artwork"]
            self.assertIn(b"1 0.76 0 0.28 k", art.get_data())
            self.assertIn(b"/Separation", pdf.read_bytes())
            native("pdf", src, "--proof", "--out", pdf)
            self.assertNotIn("/OutputIntents", PdfReader(pdf).trailer["/Root"])
            self.assertNotIn(b"GTS_PDFXVersion", pdf.read_bytes())

    @unittest.skipUnless(os.name == "posix", "POSIX validator fixture")
    def test_native_pdfx_validator_before_replacement(self):
        src = ROOT / "examples/business_card/card.gsl"
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "output.pdf"
            pdf.write_bytes(b"previous")
            validator = Path(folder) / "validator"
            validator.write_text("#!/bin/sh\nexit 1\n")
            validator.chmod(0o700)
            args = ("pdf", src, "--out", pdf, "--pdfx-validator", validator)
            with self.assertRaises(subprocess.CalledProcessError):
                native(*args)
            self.assertEqual(pdf.read_bytes(), b"previous")
            validator.write_text('#!/bin/sh\ntest "$#" = 1 && grep -aq GTS_PDFXVersion "$1"\n')
            native(*args)
            self.assertEqual(PdfReader(pdf).metadata["/GTS_PDFXVersion"], "PDF/X-4")
            if os.environ.get("GSL_PDFX_VALIDATOR"):
                native(*args[:-1], os.environ["GSL_PDFX_VALIDATOR"])

    def test_native_icc_assets_and_managed_rgb(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            src = folder / "job.gsl"
            pdf = folder / "job.pdf"
            for name in ("srgb.icc", "default_cmyk.icc"):
                shutil.copyfile(ROOT / "gsl/profiles" / name, folder / name)
            Image.new("RGB", (150, 150), "orange").save(folder / "photo.png")
            source = """@version 0.8; document d {size:60mm 40mm; working-profile:asset("srgb.icc");
              page p {rect ink {size:20mm 20mm;fill:#123456;}
                image photo {size:10mm 10mm;src:asset("photo.png");}}
              output press {format:pdf; output-intent:asset("default_cmyk.icc");}}"""
            src.write_text(source)
            gir = src.with_suffix(".gir")
            gir.write_text(native("gir", src))
            for job in (src, gir):
                native("pdf", job, "--out", pdf)
                reader = PdfReader(pdf)
                self.assertIn("/OutputIntents", reader.trailer["/Root"])
                self.assertNotIn(b"GTS_PDFXVersion", pdf.read_bytes())
                art = reader.pages[0]["/Resources"]["/XObject"]["/Artwork"]
                self.assertIn(b"/WorkingRGB cs", art.get_data())
                resources = art["/Resources"]
                space = resources["/ColorSpace"]["/WorkingRGB"]
                self.assertEqual(space[0], "/ICCBased")
                self.assertEqual(space[1].get_object().get_data(), (folder / "srgb.icc").read_bytes())
                image, = resources["/XObject"].values()
                self.assertEqual(image.get_object()["/ColorSpace"], space)
            previous = pdf.read_bytes()
            (folder / "bad.icc").write_bytes(b"truncated")
            (folder / "outside.icc").symlink_to(ROOT / "gsl/profiles/default_cmyk.icc")
            for bad in ("bad.icc", "missing.icc", "outside.icc", "srgb.icc"):
                src.write_text(source.replace("default_cmyk.icc", bad))
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    native("preflight", src, "--json")
                self.assertEqual(json.loads(error.exception.output)["errors"][0]["code"], "GSL-PRE-ICC")
                with self.assertRaises(subprocess.CalledProcessError):
                    native("pdf", src, "--out", pdf)
                self.assertEqual(pdf.read_bytes(), previous)

    def test_native_studio_http(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder) / "project.gsl"
            source = """@version 0.8; document art { size: 60mm 40mm; page front {
                image photo {at: 2mm 4mm; size: 10mm 10mm; src:asset("photo.png");}
            }}"""
            project.write_text(source)
            Image.new("RGB", (10, 10), "orange").save(project.with_name("photo.png"))
            server = subprocess.Popen(
                ["cargo", "run", "--quiet", "--locked", "-p", "gsl-cli", "--",
                 "studio", str(project), "--port", "0"],
                cwd=ROOT / "rust-core", stdout=subprocess.PIPE, text=True,
            )
            try:
                base = server.stdout.readline().strip().split()[-1]
                self.assertTrue(base.startswith("http://127.0.0.1:"))

                def request(path, payload=None, **headers):
                    data = None if payload is None else json.dumps(payload).encode()
                    headers.setdefault("Content-Type", "application/json")
                    with urlopen(Request(base + path, data, headers), timeout=10) as response:
                        if response.headers.get_content_type() == "application/pdf":
                            return PdfReader(BytesIO(response.read()))
                        return response.read().decode()

                self.assertIn('data-engine="rust"', request("/"))
                self.assertIn("startStudio", request("/studio.js"))
                config = json.loads(request("/api/studio"))
                self.assertEqual(config["examples"][config["initial"]], source)
                self.assertRegex(config["project"], r"^[a-f0-9]{64}$")
                self.assertEqual(config["project"], json.loads(request("/api/studio"))["project"])
                payload = {"source": source}
                links = json.loads(request("/api/assets", payload))["links"]
                self.assertEqual(links[0]["detail"], "PNG · 10 × 10 px")
                broken = {"source": source.replace("photo.png", "missing.png")}
                self.assertFalse(json.loads(request("/api/assets", broken))["links"][0]["available"])
                fixed = json.loads(request("/api/assets", dict(broken, changes={"missing.png": "photo.png"})))
                self.assertEqual(fixed["source"], source)
                self.assertEqual(project.read_text(), source)
                thumbnails = json.loads(request("/api/pages", dict(payload, page=0, facing=False)))
                preview = thumbnails["pages"][0]
                self.assertEqual(preview["id"], "front")
                self.assertTrue(preview["authored"])
                with Image.open(BytesIO(base64.b64decode(preview["image"].split(",", 1)[1]))) as image:
                    self.assertEqual(image.size, (320, 213))
                    self.assertEqual(image.convert("RGB").getpixel((36, 48)), (255, 165, 0))
                with self.assertRaises(HTTPError) as invalid:
                    request("/api/pages", dict(payload, page=1, facing=True))
                self.assertEqual(invalid.exception.code, 400)
                proof = json.loads(request("/api/proof", dict(payload, highlight=True)))
                self.assertTrue(proof["highlighted"])
                with Image.open(BytesIO(base64.b64decode(proof["png"]))) as image:
                    self.assertEqual(image.size, (340, 227))
                inks = {"source": (ROOT / "examples/adaptive/inks.gsl").read_text()}
                self.assertIn("Foil Gold", json.loads(request("/api/proof", inks))["plate_names"])
                for view in ("plate:Foil Gold", "composite", "tac"):
                    result = json.loads(request("/api/proof", dict(inks, view=view)))
                    self.assertEqual(result["max_tac_percent"], 100)
                    self.assertTrue(base64.b64decode(result["png"]).startswith(b"\x89PNG"))
                sheet = {"source": (ROOT / "examples/business_card/card_duplex.gsl").read_text(),
                         "impose": {"sheet": "auto", "duplex": True, "copies": 23}}
                layout = json.loads(request("/api/layout", sheet))
                self.assertEqual(layout["physical_sheets"], 3)
                self.assertEqual(len(request("/api/pdf", sheet).pages), 6)
                batch = {"source": config["examples"]["Certificate"], "batch": {
                    "format": "csv", "data": 'recipient,serial\nFirst,001\n"Second, <A> & B",002\n',
                    "start": 2}}
                record = json.loads(request("/api/batch", batch))
                self.assertEqual(record["available_records"], 2)
                self.assertIn("Second, &lt;A&gt; &amp; B", record["svg"])
                self.assertIn("Offset &amp; Digital Print Engineering", record["svg"])
                self.assertNotIn("Recipient Name", record["svg"])
                ET.fromstring(record["svg"])
                batch["batch"]["start"] = 1
                self.assertEqual(len(request("/api/pdf", batch).pages), 2)
                batch.update(source=config["examples"]["Workshop pass"],
                             impose={"order": "cut-and-stack", "duplex": True})
                plan = json.loads(request("/api/layout", batch))
                self.assertEqual(plan["sheet_mm"], [210, 297])
                self.assertEqual([item["record"] for item in plan["sides"][1]], [1, 2])
                self.assertEqual(len(request("/api/pdf", batch).pages), 2)
                low_res = json.loads(request("/api/preflight", payload))
                self.assertEqual(low_res["errors"][0]["code"], "GSL-PRE-011")
                with self.assertRaises(HTTPError):
                    request("/api/pdf", payload)
                journal = {"source": config["examples"]["Journal"]}
                self.assertTrue(json.loads(request("/api/preflight", journal))["passed"])
                self.assertEqual(len(request("/api/pdf", journal).pages), 2)
                card = {"source": (ROOT / "examples/business_card/card.gsl").read_text()}
                self.assertEqual(request("/api/pdf", card).metadata["/GTS_PDFXVersion"], "PDF/X-4")
                preview = json.loads(request("/api/compile", payload))
                self.assertIn("data:image/png;base64,", preview["svg"])
                payload.update(expected_revision=preview["revision"], patches=[
                    {"op": "set-prop", "node_id": "photo", "property": "at", "value": "7mm 8mm"}
                ])
                result = json.loads(request("/api/patch", payload))
                self.assertIn("at: 7mm 8mm", result["source"])
                book = {"source": config["examples"]["Chapters"]}
                result = json.loads(request("/api/compile", book))
                self.assertTrue(result["canInsert"])
                self.assertIn("title", result["fieldFrames"])
                book.update(expected_revision=result["revision"], patches=[
                    {"op": "insert-frame", "kind": "text", "page_id": "opening", "width": 120, "height": 95}
                ])
                result = json.loads(request("/api/patch", book))
                frame = result["inserted"]
                self.assertIn(f"text {frame} ", result["source"])
                book.update(source=result["source"], expected_revision=result["revision"], patches=[
                    {"op": "set-prop", "node_id": frame, "property": "publishing",
                     "value": {"kind": "title-ref", "value": "bay"}},
                    {"op": "set-prop", "node_id": frame, "property": "content", "value": "Visit "}
                ])
                linked = json.loads(request("/api/patch", book))
                text = linked["gir"]["document"]["pages"][0]["layers"][0]["nodes"][-1]["text"]
                self.assertEqual((text["content"], text["link_page"]), ("Visit Shelter Bay", 4))
                self.assertFalse(json.loads(request("/api/compile", dict(book, page=2)))["canInsert"])
                book["patches"][0]["value"]["value"] = "missing"
                with self.assertRaises(HTTPError):
                    request("/api/patch", book)
                self.assertEqual(project.read_text(), source)
                for code, headers in [(403, {"Origin": "https://example.org"}),
                                      (415, {"Content-Type": "text/plain"})]:
                    with self.assertRaises(HTTPError) as caught:
                        request("/api/compile", payload, **headers)
                    self.assertEqual(caught.exception.code, code)
            finally:
                server.terminate()
                server.wait(timeout=10)
                server.stdout.close()

    def test_native_gif_timing_and_mask(self):
        src = ROOT / "examples/adaptive/motion.gsl"
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "nested" / "motion.gif"
            native("animate", src, "--duration", "2", "--fps", "6", "--ppi", "127", "--out", out)
            with Image.open(out) as gif:
                self.assertEqual(gif.size, (400, 200))
                self.assertEqual(gif.n_frames, 12)
                self.assertEqual(gif.info["loop"], 0)
                delays = []
                for i in range(gif.n_frames):
                    gif.seek(i)
                    delays.append(gif.info["duration"])
                    frame = gif.convert("RGB")
                    self.assertEqual(frame.getpixel((200, 5)), (22, 52, 53))
                    if i in (0, 6, 11):
                        expected = (237, 184, 67) if i == 6 else (22, 52, 53)
                        self.assertEqual(frame.getpixel((200, 100)), expected)
                self.assertEqual(sum(delays), 2000)
                self.assertEqual(delays[:3], [170, 160, 170])

    def test_native_gif_selection_and_atomic_output(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "art.gsl"
            out = src.with_suffix(".gif")
            src.write_text("""@version 0.8;
                @variant square {size: 20mm 20mm;}
                document d {size: 30mm 20mm;
                    page front {rect paper {size:30mm 20mm; fill:#ff0000;}}
                    page back {rect block {size:10mm 10mm; fill:#008080;}}
                }""")
            args = ("--duration", "0.1", "--fps", "10", "--ppi", "25.4", "--out", out)
            native("animate", src, *args, "--page", "back", "--variant", "square")
            with Image.open(out) as gif:
                self.assertEqual(gif.size, (20, 20))
                self.assertEqual(gif.convert("RGB").getpixel((3, 3)), (0, 128, 128))
            prior = out.read_bytes()
            src.write_text("""@version 0.8; document d {
                size:tween(10mm, 30mm, 0, 1) 20mm; page p {rect a {size:1mm 1mm;}}
            }""")
            with self.assertRaises(subprocess.CalledProcessError):
                native("animate", src, "--duration", "1", "--fps", "2", "--out", out)
            self.assertEqual(out.read_bytes(), prior)
            self.assertEqual(set(src.parent.iterdir()), {src, out})

    def test_direct_v08_journal(self):
        src = ROOT / "examples/adaptive/journal.gsl"
        reference = GSLProject.open(src).compile(strict=True)
        compiled = native("gir", src)
        actual = GIRDocument.from_json(compiled)

        def stories(doc):
            _, _, intro, story = doc.pages[0].layers[0].nodes
            continuation = doc.pages[1].layers[0].nodes[0]
            return (" ".join(c.content for c in intro.children),
                    story.content + " " + continuation.content)

        self.assertEqual(stories(reference), stories(actual))
        emblem, title, intro, story = actual.pages[0].layers[0].nodes
        self.assertEqual(emblem.kind, "path")
        self.assertEqual(emblem.path_d.count("M"), 2)
        lead, accent = title.children
        self.assertEqual(accent.font_weight, 700)
        self.assertEqual(accent.font_features, "kern=1,liga=1")
        self.assertGreater(accent.x_mm, lead.w_mm)
        left, right = intro.children
        self.assertEqual((left.w_mm, right.x_mm), (49, 55))
        self.assertLessEqual(abs(len(left.wrapped_lines) - len(right.wrapped_lines)), 1)
        self.assertEqual(len(story.wrapped_lines), 1)
        self.assertTrue(actual.pages[1].layers[0].nodes[0].content)
        with tempfile.TemporaryDirectory() as folder:
            gir = Path(folder) / "journal.gir"
            gir.write_text(compiled)
            for path in (src, gir):
                root = ET.fromstring(native("svg", path))
                self.assertEqual(root.find(".//*[@id='emblem']").get("d"), emblem.path_d)
                self.assertEqual(root.find(f".//*[@id='{accent.id}']").get("fill"), "#19786b")

    def test_direct_v08_poster(self):
        src = ROOT / "examples/adaptive/poster.gsl"

        def frames(nodes):
            for node in nodes:
                yield node.id, (node.x_mm, node.y_mm, node.w_mm, node.h_mm)
                yield from frames(node.children)

        for variant in (None, "square"):
            options = ["--variant", variant] if variant else []
            expected = GSLProject.open(src, variant=variant).compile(strict=True)
            actual = GIRDocument.from_json(native("gir", src, *options))
            self.assertEqual(actual.size_mm, expected.size_mm)
            reference = dict(frames(expected.pages[0].layers[0].nodes))
            result = dict(frames(actual.pages[0].layers[0].nodes))
            self.assertEqual(result.keys(), reference.keys())
            for key, values in reference.items():
                for left, right in zip(values, result[key]):
                    self.assertAlmostEqual(left, right, msg=key)
            root = ET.fromstring(native("svg", src, *options, "--page", "poster"))
            tile = root.find(".//*[@id='ochre']")
            self.assertAlmostEqual(float(tile.get("width")), reference["ochre"][2])

    def test_direct_v08_motion(self):
        src = ROOT / "examples/adaptive/motion.gsl"
        for time, x in [("0", 8), ("1", 34), ("3", 60)]:
            root = ET.fromstring(native("svg", src, "--time", time))
            self.assertEqual(float(root.find(".//*[@id='band']").get("x")), x)
            self.assertEqual(root.find(".//*[@id='window']").get("clip-path"), "url(#mask_window)")
            self.assertEqual(root.find(".//*[@id='ring']").get("transform"), "translate(40,20)")
        gir = GIRDocument.from_json(native("gir", src, "--time", "1"))
        _, window, ring = gir.pages[0].layers[0].nodes
        self.assertTrue(window.clip_d)
        self.assertEqual(window.children[0].x_mm, 34)
        self.assertEqual(ring.kind, "path")
        self.assertEqual(ring.path_d.count("M"), 2)

    def test_v08_vector_mask_and_translated_path(self):
        with tempfile.TemporaryDirectory() as folder:
            gir = Path(folder) / "motion.gir"
            job = GSLProject.open(ROOT / "examples/adaptive/motion.gsl").at_time(1)
            gir.write_text(job.gir.to_json())
            root = ET.fromstring(native("svg", gir))
            self.assertEqual(root.find(".//*[@id='ring']").get("transform"), "translate(40,20)")
            self.assertEqual(root.find(".//*[@id='window']").get("clip-path"), "url(#mask_window)")
            self.assertIsNotNone(root.find(".//*[@id='mask_window']/{*}path"))

    def test_v08_resolved_grid_to_native_svg(self):
        with tempfile.TemporaryDirectory() as folder:
            gir = Path(folder) / "layout.gir"
            project = GSLProject.open(ROOT / "examples/adaptive/poster.gsl", variant="square")
            gir.write_text(project.compile(strict=True).to_json())
            root = ET.fromstring(native("svg", gir))
            tile = root.find(".//*[@id='ochre']")
            self.assertAlmostEqual(float(tile.get("y")), 53.5)
            self.assertAlmostEqual(float(tile.get("width")), 60.5)

    def test_native_percentage_crop(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "art.gsl"
            image = Image.new("RGB", (480, 160), "white")
            image.paste("red", (140, 0, 180, 160))
            image.save(path.with_name("photo.png"))
            path.write_text('document d { size: 50mm 40mm; page p { image photo { '
                            'src: asset("photo.png"); size: 25.4mm 25.4mm; fit: cover; '
                            'crop-anchor: 25%; } } }')
            gir = path.with_suffix(".gir")
            gir.write_text(GSLProject.open(path).gir.to_json())
            for input_path in (path, gir):
                svg = ET.fromstring(native("svg", input_path))
                element = svg.find(".//{*}image")
                self.assertEqual(element.get("preserveAspectRatio"), "none")
                with Image.open(BytesIO(base64.b64decode(element.get("href").split(",")[1]))) as im:
                    self.assertEqual(im.getpixel((75, 75))[:3], (255, 0, 0))
                    self.assertEqual(im.getpixel((10, 75))[:3], (255, 255, 255))

    def test_native_camera_orientation(self):
        def decode(element):
            return Image.open(BytesIO(base64.b64decode(element.get("href").split(",")[1])))

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "art.gsl"
            source = Image.new("RGB", (60, 30), "red")
            source.paste("blue", (30, 0, 60, 30))
            source.paste("lime", (0, 0, 30, 15))
            for tag in range(1, 9):
                with self.subTest(orientation=tag):
                    exif = Image.Exif()
                    exif[274] = tag
                    asset = path.with_name("photo.jpg" if tag == 6 else "photo.png")
                    source.save(asset, exif=exif)
                    path.write_text('document d { size: 50mm 40mm; page p { image photo { '
                                    f'src: asset("{asset.name}"); size: 25.4mm 25.4mm; fit: cover; '
                                    'crop-anchor: bottom; } } }')
                    job = GSLProject.open(path)
                    svg = ET.parse(job.export_svg(path.with_suffix(".svg")))
                    expected = svg.find(".//{*}image")
                    actual = ET.fromstring(native("svg", path)).find(".//{*}image")
                    self.assertEqual(actual.get("preserveAspectRatio"), "xMidYMax slice")
                    with decode(expected) as reference, decode(actual) as result:
                        self.assertEqual(result.size, reference.size)
                        self.assertEqual(result.getexif().get(274, 1), 1)
                        for point in ((6, 6), (6, result.height - 6), (result.width - 6, 6)):
                            for a, b in zip(reference.getpixel(point), result.getpixel(point)):
                                self.assertAlmostEqual(a, b, delta=2)
                    if tag == 6:
                        path.write_text(path.read_text().replace("fit: cover;", "fit: cover; brightness: 50%;"))
                        gir = path.with_suffix(".gir")
                        gir.write_text(GSLProject.open(path).gir.to_json())
                        with decode(ET.fromstring(native("svg", gir)).find(".//{*}image")) as result:
                            self.assertEqual(result.size, (150, 150))
                            self.assertAlmostEqual(result.getpixel((75, 75))[2], 127, delta=2)

    def test_native_adjusted_svg_pixels(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "art.gsl"
            asset = path.with_name("logo.png")
            image = Image.new("RGBA", (300, 150), "green")
            image.paste((255, 0, 0, 128), (150, 0, 225, 150))
            image.paste((0, 0, 255, 128), (225, 0, 300, 150))
            image.save(asset)
            path.write_text('''document d { size: 30mm 30mm; page p {
                image logo { size: 25.4mm 25.4mm; src: asset("logo.png");
                    fit: cover; crop-anchor: right; grayscale: true;
                    brightness: 75%; contrast: 1.4; blur: 1mm; clip-radius: 5mm; }
            } }''')
            project = GSLProject.open(path)
            gir = path.with_suffix(".gir")
            gir.write_text(project.gir.to_json())
            native_gir = path.with_suffix(".native.gir")
            native_gir.write_text(native("gir", path))

            def embedded(svg):
                element = ET.fromstring(svg).find(".//{*}image")
                self.assertEqual(element.get("preserveAspectRatio"), "none")
                prefix, data = element.get("href").split(",")
                self.assertEqual(prefix, "data:image/png;base64")
                with Image.open(BytesIO(base64.b64decode(data))) as im:
                    return im.convert("RGBA")

            expected = embedded(project.export_svg(path.with_suffix(".svg")).read_text())
            for source in (path, gir, native_gir):
                with self.subTest(source=source.name):
                    actual = embedded(native("svg", source))
                    self.assertEqual(actual.size, (150, 150))
                    self.assertEqual(actual.getpixel((0, 0))[3], 0)
                    for x in (30, 72, 75, 78, 120):
                        r, g, b, alpha = actual.getpixel((x, 75))
                        self.assertEqual((g, b, alpha), (r, r, 128))
                        self.assertAlmostEqual(r, expected.getpixel((x, 75))[0], delta=2)

    def test_native_adjusted_jpeg_and_frame_limits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "art.gsl"
            Image.new("RGB", (100, 50), "white").save(path.with_name("logo.jpg"))
            source = '''document d { size: 30mm 30mm; page p {
                image logo { size: 25.4mm 25.4mm; src: asset("logo.jpg");
                    fit: contain; crop-anchor: bottom; brightness: 0.5; }
            } }'''
            path.write_text(source)
            element = ET.fromstring(native("svg", path)).find(".//{*}image")
            with Image.open(BytesIO(base64.b64decode(element.get("href").split(",")[1]))) as im:
                self.assertEqual(im.getpixel((75, 25))[3], 0)
                self.assertEqual(im.getpixel((75, 125)), (127, 127, 127, 255))
            path.write_text(source.replace("25.4mm", "100000mm"))
            with self.assertRaises(subprocess.CalledProcessError):
                native("svg", path)

    def test_image_adjustments_to_python(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "art.gsl"
            Image.new("RGB", (100, 100), "red").save(path.with_name("logo.png"))
            path.write_text('document d { size: 50mm 40mm; page p { image logo { '
                            'src: asset("logo.png"); size: 20mm 20mm; brightness: 75%; '
                            'contrast: 1.2; grayscale: true; blur: 0.5mm; clip-radius: 2mm; } } }')
            reference = GSLProject.open(path).gir
            imported = GIRDocument.from_json(native("gir", path))
            def effects(doc):
                return doc.pages[0].layers[0].nodes[0].to_dict()["image"]["adjustments"]
            self.assertEqual(effects(imported), effects(reference))

    def test_native_gir_to_python(self):
        native_doc = GIRDocument.from_json(native("gir", LABEL))
        reference = GSLProject.open(LABEL).gir
        self.assertEqual(native_doc.source_hash, hashlib.sha256(LABEL.read_bytes()).hexdigest())
        self.assertEqual(native_doc.outputs, reference.outputs)
        self.assertTrue(run_preflight(native_doc).passed)
        self.assertTrue(native_doc.pages[0].layers[0].nodes[0].wrapped_lines)
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            render_raster(reference, folder / "ref.png", ppi=100)
            render_raster(native_doc, folder / "native.png", ppi=100)
            with Image.open(folder / "ref.png") as a, Image.open(folder / "native.png") as b:
                self.assertEqual(a.size, b.size)
                self.assertEqual(a.tobytes(), b.tobytes())
            pdf = export_pdf(native_doc, folder / "native.pdf")
            self.assertEqual(len(PdfReader(pdf).pages), 1)

    def test_python_gir_to_native(self):
        reference = ET.fromstring(native("svg", LABEL))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "label.gir"
            path.write_text(GSLProject.open(LABEL).gir.to_json(), encoding="utf-8")
            imported = ET.fromstring(native("svg", path))
        self.assertEqual(reference.attrib["viewBox"], imported.attrib["viewBox"])
        for name in ["heading", "subtitle", "small__amount", "large__amount"]:
            query = f".//*[@id='{name}']"
            a, b = reference.find(query), imported.find(query)
            self.assertTrue(a.tag.endswith("}path"))
            self.assertTrue(b.tag.endswith("}path"))
            self.assertEqual(a.attrib["aria-label"], b.attrib["aria-label"])
            self.assertEqual(a.attrib["d"], b.attrib["d"])
            self.assertIn("Q", a.attrib["d"])

    def test_native_asset_origin_and_page_boxes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "job.gsl"
            Image.new("RGB", (300, 300)).save(path.with_suffix(".png"))
            path.write_text('''document d { size: 50mm 40mm; bleed: 3mm; safe-inset: 2mm;
                page cover { image logo { src: asset("job.png"); size: 1in 1in; } }
                page back { size: 60mm 40mm; }
                output press { output-intent: asset("missing.icc"); }
            }''', encoding="utf-8")
            doc = GIRDocument.from_json(native("gir", path))
            self.assertEqual(doc.pages[0].bleed_box.w_mm, 56)
            self.assertEqual(doc.pages[1].safe_box.w_mm, 56)
            self.assertAlmostEqual(doc.pages[0].layers[0].nodes[0].effective_ppi, 300)
            self.assertEqual(doc.outputs["press"].output_intent, "missing.icc")
            self.assertFalse(run_preflight(doc).passed)

    def test_legacy_poster_palette_and_linked_image(self):
        source = ROOT / "examples/a4_poster/poster.gsl"
        doc = GIRDocument.from_json(native("gir", source))
        self.assertTrue(run_preflight(doc).passed)
        self.assertEqual(doc.outputs["press"].conformance, "PDF/X-4")
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder) / "a.png", Path(folder) / "b.png"
            render_raster(GSLProject.open(source).gir, a, ppi=72)
            render_raster(doc, b, ppi=72)
            with Image.open(a) as first, Image.open(b) as second:
                self.assertEqual(first.tobytes(), second.tobytes())

    def test_print_examples(self):
        for example in ("brand_poster_v06/poster.gsl", "packaging_label/label.gsl"):
            with self.subTest(example=example), tempfile.TemporaryDirectory() as folder:
                source = ROOT / "examples" / example
                doc = GIRDocument.from_json(native("gir", source))
                reference = GSLProject.open(source).gir
                self.assertEqual(doc.plates, reference.plates)
                a, b = Path(folder) / "ref.png", Path(folder) / "native.png"
                render_raster(reference, a, ppi=72)
                render_raster(doc, b, ppi=72)
                with Image.open(a) as first, Image.open(b) as second:
                    self.assertEqual(first.size, second.size)
                    self.assertTrue(first.tobytes() == second.tobytes())
                page = PdfReader(export_pdf(doc, Path(folder) / "out.pdf")).pages[0]
                resources = page["/Resources"]
                if example.startswith("brand"):
                    state = resources["/ExtGState"]["/GSLAlpha1"]
                    self.assertEqual(state["/SMask"]["/S"], "/Luminosity")
                else:
                    space = resources["/ColorSpace"]["/CS_Spot_DieCut"]
                    self.assertEqual(space[0], "/Separation")
                    stream = page.get_contents().get_data()
                    self.assertIn(b"/GS_OP gs", stream)
                    plate = stream.split(b"/CS_Spot_DieCut CS")[-1]
                    self.assertIn(b"] 0 d", plate)
                    self.assertIn(b" c", plate)

    def test_nested_colour_functions_and_alpha(self):
        from gsl.exporters.svg_exporter import export_svg_string
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "art.gsl"
            source.write_text("""@version 0.7; document demo { size: 30mm 30mm;
                page front { layer art { rect box { size: 20mm 20mm;
                fill: linear-gradient(90deg, cmyk(0%,50%,0%,0%), rgba(255,0,0,0.5), #fff);
                shadow: 1mm 2mm 4mm rgba(13,40,255,0.25);
                } } } }""")
            doc = GSLProject.open(source).gir
            gir = source.with_suffix(".gir")
            gir.write_text(doc.to_json())
            compiled = GIRDocument.from_json(native("gir", source))
            for svg in (native("svg", source), native("svg", gir), export_svg_string(compiled)):
                root = ET.fromstring(svg)
                stops = root.findall(".//{*}stop")
                self.assertEqual(len(stops), 3)
                self.assertEqual(float(stops[1].get("stop-opacity")), 0.5)
                self.assertNotIn("rgba", stops[1].get("stop-color"))
                shadow = root.find(".//{*}feDropShadow")
                self.assertEqual(float(shadow.get("flood-opacity")), 0.25)
                self.assertNotIn("rgba", shadow.get("flood-color"))

    def test_vector_codes_survive_gir(self):
        source = ROOT / "examples/brand_poster_v06/poster.gsl"
        with tempfile.TemporaryDirectory() as folder:
            gir = Path(folder) / "poster.gir"
            gir.write_text(GSLProject.open(source).gir.to_json())
            paths = []
            for file in (source, gir):
                root = ET.fromstring(native("svg", file))
                symbols = []
                for name in ("repo_qr", "asset_id"):
                    path = root.find(f".//{{*}}g[@id='{name}']/{{*}}path")
                    self.assertIsNotNone(path)
                    symbols.append(path.get("d"))
                self.assertTrue(symbols[0].startswith("M4 4h7"))
                self.assertTrue(symbols[1].startswith("M10 0h2"))
                paths.append(symbols)
                # The adjacent paragraph must wrap before reaching the QR code.
                self.assertTrue(any(p.get("aria-label", "").startswith("Linear and radial")
                                    for p in root.findall(".//{*}path")))
            self.assertEqual(paths[0], paths[1])

    def test_native_image_embedding_and_schema(self):
        import json
        from gsl.diagnostics import GSLError

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "art.gsl"
            path.write_text('document d { size: 50mm 40mm; page p { image logo { '
                            'src: asset("logo.png"); size: 20mm 20mm; fit: cover; } } }')
            image = path.with_name("logo.png")
            Image.new("RGB", (16, 20), "red").save(image)
            gir = path.with_suffix(".gir")
            gir.write_text(GSLProject.open(path).gir.to_json())
            for file in (path, gir):
                element = ET.fromstring(native("svg", file)).find(".//{*}image")
                self.assertEqual(element.get("preserveAspectRatio"), "xMidYMid slice")
                self.assertEqual(base64.b64decode(element.get("href").split(",")[1]), image.read_bytes())
            path.write_text(path.read_text().replace("fit: cover;", "fit: cover; crop-anchor: bottom-right;"))
            gir.write_text(GSLProject.open(path).gir.to_json())
            for file in (path, gir):
                element = ET.fromstring(native("svg", file)).find(".//{*}image")
                self.assertEqual(element.get("preserveAspectRatio"), "xMaxYMax slice")
            data = json.loads(gir.read_text())
            data["document"]["pages"][0]["layers"][0]["nodes"][0]["opacity"] = 2
            gir.write_text(json.dumps(data))
            with self.assertRaises(GSLError):
                GIRDocument.from_dict(data)
            with self.assertRaises(subprocess.CalledProcessError):
                native("svg", gir)
            image.rename(path.with_name("missing.png"))
            with self.assertRaises(subprocess.CalledProcessError):
                native("svg", path)

    def test_booklet_master_templates_and_flow(self):
        source = ROOT / "examples/multipage_booklet/booklet.gsl"
        reference = GSLProject.open(source).gir
        compiled = GIRDocument.from_json(native("gir", source))
        self.assertEqual(len(compiled.pages), 2)
        with tempfile.TemporaryDirectory() as folder:
            for index in range(2):
                a, b = Path(folder) / "ref.png", Path(folder) / "native.png"
                render_raster(reference, a, ppi=72, page_index=index)
                render_raster(compiled, b, ppi=72, page_index=index)
                with Image.open(a) as first, Image.open(b) as second:
                    self.assertEqual(first.size, second.size)
                    self.assertTrue(first.tobytes() == second.tobytes())
