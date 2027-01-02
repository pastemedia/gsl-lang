"""Release regressions from the cross-renderer audit."""
from pathlib import Path
import tempfile
import unittest

from PIL import Image
from pypdf import PdfReader

from gsl.diagnostics import GSLError
from gsl.gir import GIRDocument
from gsl.gpack import unpack_gpack
from gsl.importers.svg_adapter import import_svg_to_gir
from gsl.lsp import GSLServer
from gsl.sdk import GSLProject
from gsl.studio_server import process_api_request

ROOT = Path(__file__).resolve().parents[1]


def source(body):
    return '@version 0.7; document demo { size: 60mm 40mm; page front { layer art { ' + body + ' } } }'


class Stabilization(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_mixed_ink_and_rotation(self):
        job = GSLProject(source('''rect card { at: 15mm 10mm; size: 30mm 20mm; rotate: 15deg;
            fill: cmyk(100%,0%,0%,0%); stroke: spot("DieCut", cmyk(0%,100%,0%,0%));
            stroke-width: 1mm; }'''))
        pdf = job.export_pdf(self.root / "art.pdf")
        stream = PdfReader(pdf).pages[0].get_contents().get_data()
        self.assertIn(b"1 0 0 0 k", stream)
        self.assertIn(b"/CS_Spot_DieCut CS", stream)
        self.assertNotIn(b"/CS_Spot_DieCut cs", stream)
        self.assertGreaterEqual(stream.count(b" cm"), 2)
        job.separate(self.root, ppi=254)
        for ink, value in [("C", 0), ("DieCut", 255)]:
            with Image.open(self.root / f"plate_{ink}.png") as film:
                self.assertEqual(film.getpixel((300, 200)), value)

    def test_imposed_plates(self):
        job = GSLProject.open(ROOT / "examples/packaging_label/label.gsl")
        job.gir.pages *= 2
        for mode, options in [("step-and-repeat", {"duplex": True}), ("saddle-stitch", {})]:
            path = self.root / f"{mode}.pdf"
            job.impose(path, mode=mode, **options)
            pages = PdfReader(path).pages
            self.assertEqual(len(pages), 2)
            for page in pages:
                self.assertEqual(page["/Resources"]["/ColorSpace"]["/CS_Spot_DieCut"][0], "/Separation")
                self.assertIn(b"/GS_OP gs", page.get_contents().get_data())

    def test_ellipse_tac_and_group_position(self):
        job = GSLProject(source('''group offset { at: 25mm 10mm;
            ellipse patch { size: 20mm 20mm; fill: cmyk(90%,90%,90%,90%); } }'''))
        report = job.separate(self.root, ppi=254)
        self.assertAlmostEqual(report.max_tac_percent, 360, delta=1)
        self.assertGreater(report.tac_exceeded_pixels, 30000)
        with Image.open(self.root / "tac_heatmap.png") as heat:
            self.assertEqual(heat.getpixel((350, 200)), (239, 68, 68))
            self.assertEqual(heat.getpixel((100, 100)), (245, 247, 250))

    def test_snapshot_and_nested_imports(self):
        path = self.root / "job.gsl"
        lib = self.root / "lib"
        lib.mkdir()
        (lib / "colors.gsl").write_text('@tokens theme { color: red; }')
        (lib / "shared.gsl").write_text('@import "colors.gsl";')
        text = '@import "lib/shared.gsl"; ' + source('rect card {size: 1cm 1cm; fill: theme.color;}')
        path.write_text(text)
        job = GSLProject.open(path)
        path.write_text(source(""))
        self.assertEqual(job.gir.source_hash, job.revision)
        self.assertEqual(job.gir.pages[0].layers[0].nodes[0].id, "card")
        path.write_text(text)
        job.pack(self.root / "test.gpack")
        dest = self.root / "restored"
        unpack_gpack(self.root / "test.gpack", dest)
        restored = GSLProject.open(dest / "job.gsl")
        self.assertEqual(
            restored.gir.pages[0].layers[0].nodes[0].fill, job.gir.pages[0].layers[0].nodes[0].fill)
        self.assertEqual(GSLServer().analyze(path.as_uri(), text), [])
        _, result = process_api_request("/api/compile", {"source": text}, base_dir=self.root)
        self.assertTrue(result["ok"], result.get("errors"))
        job.patch([dict(op="set-prop", node_id="card", property="size", value="2cm 1cm")])
        self.assertEqual(job.gir.pages[0].layers[0].nodes[0].w_mm, 20)

    def test_viewbox_and_group(self):
        doc, _ = import_svg_to_gir('''<svg width="100mm" height="100mm" viewBox="0 0 1000 1000">
          <g transform="translate(100 0)"><rect x="100" width="200" height="200"/></g></svg>''')
        rect = doc.pages[0].layers[0].nodes[0]
        self.assertEqual((rect.x_mm, rect.w_mm), (20, 20))

    def test_invalid_pages_and_schema(self):
        job = GSLProject(source('rect card { size: 2mm 3mm; }'))
        for method in [job.render_png, job.export_svg, job.separate, job.proof, job.impose]:
            for index in [-1, 1]:
                with self.assertRaises(GSLError):
                    method(self.root / "bad", page_index=index)
        data = job.gir.to_dict()
        data["document"]["pages"][0]["layers"][0]["nodes"][0]["geometry"]["x_mm"] = "wrong"
        with self.assertRaises(GSLError):
            GIRDocument.from_dict(data)

    def test_rotation_golden(self):
        import xml.etree.ElementTree as ET
        import subprocess

        job = GSLProject(source('''group g { at: 40mm 5mm; rotate: 90deg;
            rect r { at: 5mm 5mm; size: 10mm 20mm; fill: #000000; }
        }'''))
        root = ET.parse(job.export_svg(self.root / "art.svg"))
        group = root.find(".//*[@id='g']")
        self.assertEqual(group.get("transform"), "translate(40.0000,5.0000) rotate(90.000 0.0000 0.0000)")
        job.render_png(self.root / "art.png", ppi=254)
        job.export_pdf(self.root / "art.pdf", crop_marks=False)
        subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "254",
                        str(self.root / "art.pdf"), str(self.root / "pdf")], check=True)
        # Golden sample grid in 10 px/mm page coordinates, away from antialiasing.
        for name in ("art.png", "pdf.png"):
            with Image.open(self.root / name) as image:
                samples = [image.getpixel((x, y))[0] for y in (50, 150, 250)
                           for x in (100, 200, 300, 400)]
                self.assertEqual(samples, [255]*4 + [255, 0, 0, 255] + [255]*4)

    def test_gradient_spot_fallback_reported(self):
        job = GSLProject.open(ROOT / "examples/packaging_label/label.gsl")
        report = job.separate(self.root, ppi=72)
        self.assertTrue(any("gradient spot" in warning for warning in report.warnings))

    def test_external_pdfx_gate(self):
        import os
        validator = os.environ.get("GSL_PDFX_VALIDATOR")
        if not validator:
            self.skipTest("set GSL_PDFX_VALIDATOR to an independent PDF/X-4 checker")
        job = GSLProject(source('rect black { size: 10mm 10mm; fill: cmyk(0%,0%,0%,100%); }'))
        job.export_pdf(self.root / "checked.pdf", validator=validator)

    def test_all_standalone_example_roundtrips(self):
        from xml.etree import ElementTree
        from gsl.exporters.svg_exporter import export_svg_string

        for file in sorted((ROOT / "examples").glob("*/*.gsl")):
            if file.parent.name == "html_interop":
                continue
            with self.subTest(file=file):
                original = GSLProject.open(file).gir
                doc = GIRDocument.from_json(original.to_json())
                self.assertEqual(doc.source_hash, original.source_hash)
                for index in range(len(doc.pages)):
                    ElementTree.fromstring(export_svg_string(doc, page_index=index))
