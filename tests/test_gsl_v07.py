"""Integration checks for GSL 0.7."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import unittest
import xml.etree.ElementTree as ET

from PIL import Image
from pypdf import PdfReader

from gsl.cli import main
from gsl.diagnostics import GSLError
from gsl.exporters.pdf_exporter import export_pdf
from gsl.exporters.raster_exporter import render_raster
from gsl.exporters.svg_exporter import export_svg_string
from gsl.formatter import format_source
from gsl.gir import GIRDocument
from gsl.parser import parse_source
from gsl.patch import apply_patches
from gsl.preflight import run_preflight
from gsl.proofing import generate_soft_proof
from gsl.semantics import SemanticCompiler
from gsl.studio_server import process_api_request

ROOT = Path(__file__).resolve().parents[1]
LABEL = ROOT / "examples/multilingual/label.gsl"
BOX = "rect box { size: 10mm 12mm; fill: red; }"


def document(body=BOX, output=""):
    return ("@version 0.7; document demo { size: 100mm 60mm; page front { layer art { "
            + body + " } } output press { format: pdf; " + output + " } }")


class Stabilization(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def compile(self, source):
        return SemanticCompiler(self.root, strict=True).compile(parse_source(source), source)

    def test_language_guards(self):
        for src in [document(BOX + BOX), document().replace("0.7", "99"),
                    document().replace("0.7", "0.7mm"), document(output="missing-font: maybe;"),
                    document(output="maximum-ink-coverage: 450%;")]:
            with self.subTest(src=src), self.assertRaises(GSLError):
                self.compile(src)

    def test_constraint_graph(self):
        src = document("rect a { left: box.right + 2mm; top: box.bottom - 1mm; width: box.width; height: 3mm; }" + BOX)
        n = self.compile(format_source(src)).pages[0].layers[0].nodes[0]
        self.assertEqual((n.x_mm, n.y_mm, n.w_mm), (12, 11, 10))
        for field in ["left: a.left;", "left: missing.right;", "left: 3mm; at: 1mm 1mm;"]:
            with self.subTest(field=field), self.assertRaises(GSLError):
                self.compile(document("rect a {" + field + "}"))

    def test_invalid_expansion(self):
        for src in ["@tokens theme { a: theme.b; b: theme.a; }" + document(),
                    LABEL.read_text().replace('price: "₹ 100";', ''),
                    "@component loop() { instance x { component: loop; } }" +
                    document("instance recurse { component: loop; }")]:
            with self.assertRaises(GSLError):
                self.compile(src)

    def test_profile_selection(self):
        src = document(output='output-intent: asset("missing.icc");')
        gir = self.compile(src)
        self.assertFalse(run_preflight(gir).passed)
        out = self.root / "label.pdf"
        out.write_bytes(b"prior")
        for operation in [export_pdf, generate_soft_proof]:
            with self.assertRaises(GSLError):
                operation(gir, out)
            self.assertEqual(out.read_bytes(), b"prior")
        fallback = self.compile(src.replace("format: pdf;", "missing-profile: allow-fallback;"))
        self.assertTrue(run_preflight(fallback).warnings)
        export_pdf(fallback, out)
        intent = PdfReader(out).root_object["/OutputIntents"][0].get_object()
        self.assertEqual(intent["/DestOutputProfile"].get_data(), (ROOT / "gsl/profiles/default_cmyk.icc").read_bytes())
        (self.root / "missing.icc").write_bytes((ROOT / "gsl/profiles/srgb.icc").read_bytes())
        with self.assertRaises(GSLError):
            export_pdf(fallback, out)

    def test_strict_export_and_validator_preserve_output(self):
        path = self.root / "art.gsl"
        target = self.root / "art.pdf"
        target.write_bytes(b"prior")
        path.write_text(document('image photo { src: asset("gone.png"); size: 20mm 20mm; }'))
        self.assertEqual(main(["export", str(path), "--format", "pdf", "--strict", "--out", str(target)]), 5)
        with self.assertRaises(GSLError):
            export_pdf(self.compile(document()), target, validator=str(self.root / "unavailable"))
        self.assertEqual(target.read_bytes(), b"prior")

    def test_ink_and_effect_policies(self):
        for body, policy in [(BOX.replace("red", "linear-gradient(90deg, white, cmyk(90%,90%,90%,90%))"),
                              "maximum-ink-coverage: 300%;"),
                             (BOX.replace("red", "cmyk(80%,80%,80%,80%)"), "maximum-ink-coverage: 300%;"),
                             (BOX.replace("fill:", "shadow: 1mm 1mm 2mm black; fill:"), "unsupported-effect: error;")]:
            gir = self.compile(document(body, policy))
            self.assertFalse(run_preflight(gir).passed)
            with self.assertRaises(GSLError):
                export_pdf(gir, self.root / "out.pdf")

    def test_patch_protocol(self):
        src = document()
        revision = sha256(src.encode()).hexdigest()
        op = dict(op="set-prop", node_id="box", property="fill", value="blue")
        code, result = process_api_request("/api/patch", dict(source=src, patches=[op], expected_revision=revision))
        self.assertEqual(code, 200)
        self.assertEqual(result["revision"], sha256(result["source"].encode()).hexdigest())
        self.assertTrue(result["preflight"]["passed"])
        with self.assertRaises(GSLError):
            apply_patches(result["source"], [op], expected_revision=revision)
        for invalid in [None, dict(op, extra=True), dict(op, value="red; size: 3mm 2mm"),
                        dict(op="add-node", parent_id="art", source=BOX)]:
            with self.assertRaises(GSLError):
                apply_patches(src, [op, invalid])
        with self.assertRaisesRegex(GSLError, "Ambiguous"):
            apply_patches(document(BOX + BOX), [op])

    def test_multilingual_parity(self):
        gir = self.compile(format_source(LABEL.read_text()))
        gir = GIRDocument.from_json(gir.to_json())
        self.assertTrue(run_preflight(gir).passed)
        heading, subtitle, small, large = gir.pages[0].layers[0].nodes
        self.assertEqual(subtitle.y_mm, 23)
        self.assertNotEqual(small.children[0].id, large.children[0].id)
        svg = ET.fromstring(export_svg_string(gir))
        path = svg.find(".//*[@id='heading']")
        self.assertEqual(path.attrib["aria-label"], heading.content)
        self.assertGreater(len(path.attrib["d"]), 1000)
        pdf = export_pdf(gir, self.root / "sample.pdf")
        render_raster(gir, self.root / "sample.png", ppi=100, include_bleed=False)
        subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "100", str(pdf), str(self.root / "proof")], check=True)
        def bounds(name, region):
            with Image.open(self.root / name) as img:
                return img.convert("L").crop(region).point(lambda x: 255 if x < 200 else 0).getbbox()
        for region in [(0, 0, 590, 80), (0, 80, 590, 150), (0, 150, 590, 330)]:
            a, b = (bounds(name, region) for name in ("sample.png", "proof.png"))
            self.assertTrue(a and b)
            self.assertLessEqual(max(abs(x-y) for x, y in zip(a, b)), 2)

    def test_generated_designs_compile_strictly(self):
        from gsl.ai_design import DESIGN_PRESETS, generate_design_gsl
        for name in DESIGN_PRESETS:
            with self.subTest(preset=name):
                source = generate_design_gsl(design_type=name)["source"]
                self.assertEqual(self.compile(source).gsl_version, "0.7")

    def test_reference_grammar_tracks_parser(self):
        import re
        from gsl.parser import NODE_KINDS
        from gsl.registry import load_property_registry
        from gsl import __spec_version__
        grammar = (ROOT / "grammar/gsl.ebnf").read_text()
        kinds = grammar.split("node_kind   =", 1)[1].split(";", 1)[0]
        self.assertEqual(set(re.findall(r'"(\w+)"', kinds)), NODE_KINDS)
        self.assertEqual(load_property_registry()["spec_version"], __spec_version__)

    def test_gradient_pdf_opacity_and_raster_dash_spacing(self):
        source = document("""rect fade { size: 25.4mm 25.4mm;
            fill: linear-gradient(90deg, rgba(255,0,0,1), rgba(255,0,0,0)); }
            line rule { at: 0mm 12.7mm; to: 25.4mm 12.7mm; stroke: black;
                stroke-width: 1mm; stroke-dasharray: 2.54mm 2.54mm; }""")
        doc = self.compile(source)
        pdf = export_pdf(doc, self.root / "fade.pdf", include_bleed=False)
        subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "100", str(pdf),
                        str(self.root / "proof")], check=True)
        with Image.open(self.root / "proof.png") as proof:
            for x in (10, 50, 90):
                red, green, blue = proof.getpixel((x, 20))
                self.assertEqual(red, 255)
                self.assertAlmostEqual(green, x * 2.55, delta=5)
                self.assertEqual(green, blue)
        render_raster(doc, self.root / "dash.png", ppi=100)
        with Image.open(self.root / "dash.png") as raster:
            self.assertEqual(raster.getpixel((5, 50))[0], 0)
            self.assertEqual(raster.getpixel((15, 50))[0], 255)

    def test_imposed_gradient_masks(self):
        from gsl.imposition import impose_saddle_stitch, impose_step_and_repeat

        source = document("""rect fade { size: 25.4mm 25.4mm;
            fill: linear-gradient(90deg, rgba(255,0,0,1), rgba(255,0,0,0)); }""")
        doc = self.compile(source.replace("100mm 60mm", "25.4mm 25.4mm"))
        doc.pages.append(doc.pages[0])
        for impose, options, origins in [
            (impose_step_and_repeat, dict(duplex=True, gutter_mm=0), [[50, 150], [50, 150]]),
            (impose_saddle_stitch, {}, [[150], [50]]),
        ]:
            with self.subTest(mode=impose.__name__):
                pdf = self.root / "sheet.pdf"
                impose(doc, pdf, sheet="76.2x50.8", color_bar=False, **options)
                self.assertTrue(pdf.read_bytes().startswith(b"%PDF-1.4"))
                pages = PdfReader(pdf).pages
                self.assertEqual(len(pages), 2)
                subprocess.run(["pdftoppm", "-png", "-r", "100", str(pdf),
                                str(self.root / "sheet")], check=True)
                for side, starts in enumerate(origins, 1):
                    states = pages[side - 1]["/Resources"]["/ExtGState"]
                    self.assertEqual(sum(k.startswith("/GSLAlpha") for k in states), len(starts))
                    with Image.open(self.root / f"sheet-{side}.png") as image:
                        for start in starts:
                            for x in (10, 50, 90):
                                green = image.getpixel((start + x, 100))[1]
                                self.assertAlmostEqual(green, x * 2.55, delta=5)

    def test_pdf_shadow_blur_and_opacity(self):
        for blur in (0, 4):
            with self.subTest(blur=blur):
                doc = self.compile(document(f"""rect card {{ at: 5mm 5mm; size: 20mm 20mm;
                    fill: white; shadow: 25mm 0mm {blur}mm rgba(0,0,0,0.5); }}"""))
                pdf = export_pdf(doc, self.root / "card.pdf", include_bleed=False)
                self.assertTrue(pdf.read_bytes().startswith(b"%PDF-1.4"))
                subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "254", str(pdf),
                                str(self.root / "card")], check=True)
                with Image.open(self.root / "card.png") as image:
                    self.assertAlmostEqual(image.getpixel((400, 150))[0], 128, delta=3)
                    outside = image.getpixel((290, 150))[0]
                    if blur:
                        self.assertTrue(190 < outside < 240, outside)
                    else:
                        self.assertEqual(outside, 255)

    def test_code_payload_integrity(self):
        from gsl.barcodes import encode_qr, symbol_rects

        for kind, text in (("barcode", "café"), ("barcode", ""), ("qrcode", ""),
                           ("qrcode", "é" * 1477), ("barcode", "A" * 6501)):
            with self.subTest(kind=kind, length=len(text)), self.assertRaises(GSLError) as err:
                self.compile(document(f'{kind} code {{ size: 30mm 30mm; data: "{text}"; }}'))
            self.assertEqual(err.exception.diagnostics[0].code, "GSL-CODE-001")
        doc = self.compile(document('barcode code { size: 30mm 10mm; data: "ABC"; }'))
        doc.pages[0].layers[0].nodes[0].code_value = "café"
        with self.assertRaises(GSLError):
            GIRDocument.from_json(doc.to_json())

        self.assertNotEqual(encode_qr("a" * 78 + "b"), encode_qr("a" * 78 + "c"))
        self.assertEqual(len(encode_qr("é" * 1476 + "a")), 177 + 8)
        self.assertEqual(next(symbol_rects("qrcode", "A", 49, 29)), (14, 4, 7, 1))
        self.assertEqual(next(symbol_rects("barcode", "A", 66, 20)), (10, 0, 2, 20))

    def test_symbol_sampling_thresholds(self):
        # Both symbols have 0.1 mm modules, including quiet zones.
        doc = self.compile(document("""
            qrcode qr { size: 20mm 2.9mm; data: "A"; }
            barcode bars { size: 6.6mm 5mm; data: "A"; }
        """))
        doc.preview_ppi = 100
        preview = run_preflight(doc)
        self.assertTrue(preview.passed)
        self.assertEqual({d.node_id for d in preview.warnings if d.code == "GSL-PRE-052"}, {"qr", "bars"})
        low = run_preflight(doc, ppi=100)
        self.assertEqual(len(low.errors), 2)
        self.assertIn("508 ppi", low.errors[0].message)
        self.assertEqual(len(run_preflight(doc, ppi=254).warnings), 2)
        self.assertFalse(run_preflight(doc, ppi=508).warnings)
        doc.pages[0].layers[0].visible = False
        self.assertTrue(run_preflight(doc, ppi=100).passed)

    def test_symbol_preflight_cli(self):
        path = self.root / "qr.gsl"
        path.write_text(document('qrcode qr { size: 5mm 5mm; data: "A"; }'))
        for resolution, status in [("72", 5), ("300", 0), ("nan", 2), ("0", 2)]:
            self.assertEqual(main(["preflight", str(path), "--ppi", resolution, "--json"]), status)

    def test_symbol_preflight_matches_encoder(self):
        from gsl.barcodes import encode_code128, encode_qr, module_size_mm
        for data in ("A", "é" * 9, "x" * 79, "x" * 2953):
            self.assertEqual(module_size_mm("qrcode", data, 1000, len(encode_qr(data))), 1)
        for data in ("A", "GSL-2027"):
            self.assertEqual(module_size_mm("barcode", data, len(encode_code128(data)) + 20, 20), 1)

    def test_render_code_guard_preserves_output(self):
        from contextlib import redirect_stdout
        from io import StringIO

        path = self.root / "symbols.gsl"
        path.write_text(document('qrcode qr { size: 5mm 5mm; data: "A"; }'))
        for fmt in ("png", "jpeg", "tiff"):
            out = self.root / f"render.{fmt}"
            out.write_bytes(b"previous")
            args = ["render", str(path), "--out", str(out), "--format", fmt, "--ppi", "72"]
            self.assertEqual(main(args + ["--strict-codes"]), 5)
            self.assertEqual(out.read_bytes(), b"previous")
            with redirect_stdout(StringIO()) as log:
                self.assertEqual(main(args), 0)
            self.assertIn("GSL-PRE-052", log.getvalue())
            with Image.open(out) as image:
                self.assertEqual(image.format, fmt.upper())

    def test_render_code_guard_page_and_resolution(self):
        from gsl.sdk import GSLProject

        project = GSLProject(document('qrcode qr { size: 5mm 5mm; data: "A"; }'))
        doc = project.gir
        doc.preview_ppi = 72
        doc.pages.append(self.compile(document()).pages[0])
        out = self.root / "proof.png"
        with self.assertRaises(GSLError) as err:
            render_raster(doc, out, strict_codes=True)
        self.assertEqual(err.exception.exit_code, 5)
        self.assertFalse(out.exists())
        project.render_png(out, ppi=72, page_index=1, strict_codes=True)
        notices = []
        project.render_png(out, ppi=200, strict_codes=True, diagnostics=notices)
        self.assertEqual([d.code for d in notices], ["GSL-PRE-052"])
        project.render_png(out, ppi=300, strict_codes=True)
        prior = out.read_bytes()
        for opts in ({"ppi": 0}, {"ppi": float("nan")}, {"page_index": 2}, {"page_index": -1}):
            with self.assertRaises(GSLError):
                project.render_png(out, **opts)
            self.assertEqual(out.read_bytes(), prior)

    def test_code_contrast_inherited_opacity(self):
        doc = self.compile(document('group g { qrcode qr { size: 30mm 30mm; data: "A"; '
                                    'fill: rgba(0,0,0,0.8); } }'))
        layer = doc.pages[0].layers[0]
        group = layer.nodes[0]
        qr = group.children[0]
        self.assertFalse(run_preflight(doc, ppi=300).warnings)
        layer.opacity = group.opacity = qr.opacity = 0.8
        report = run_preflight(doc, ppi=300)
        self.assertTrue(report.passed)
        self.assertEqual([(d.code, d.node_id) for d in report.warnings], [("GSL-PRE-053", "qr")])
        out = self.root / "faint.png"
        render_raster(doc, out, ppi=300, strict_codes=True)
        with Image.open(out) as im:
            self.assertAlmostEqual(im.getpixel((55, 55))[0], 151, delta=1)
        group.visible = False
        self.assertFalse(run_preflight(doc, ppi=300).warnings)

    def test_invisible_codes_preserve_existing_render(self):
        for kind, fill in (("qrcode", "white"), ("barcode", "rgba(0,0,0,0)")):
            with self.subTest(kind=kind):
                doc = self.compile(document(f'{kind} mark {{ size: 40mm 20mm; data: "A"; fill: {fill}; }}'))
                self.assertTrue(run_preflight(doc).passed)
                self.assertEqual(run_preflight(doc, ppi=300).errors[0].code, "GSL-PRE-053")
                out = self.root / "code.png"
                out.write_bytes(b"prior")
                with self.assertRaises(GSLError) as err:
                    render_raster(doc, out, ppi=300, strict_codes=True)
                self.assertEqual(err.exception.exit_code, 5)
                self.assertEqual(out.read_bytes(), b"prior")
                notices = []
                render_raster(doc, out, ppi=300, diagnostics=notices)
                self.assertEqual([d.code for d in notices], ["GSL-PRE-053"])
