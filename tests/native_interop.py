"""Run with python -m unittest discover -s tests -p native_interop.py and Cargo on PATH."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image
from pypdf import PdfReader

from gsl.exporters.pdf_exporter import export_pdf
from gsl.exporters.raster_exporter import render_raster
from gsl.gir import GIRDocument
from gsl.preflight import run_preflight
from gsl.sdk import GSLProject

ROOT = Path(__file__).resolve().parents[1]
LABEL = ROOT / "examples/multilingual/label.gsl"


def native(command, source):
    return subprocess.check_output(
        ["cargo", "run", "--quiet", "--locked", "-p", "gsl-cli", "--", command, str(source)],
        cwd=ROOT / "rust-core", encoding="utf-8",
    )


class NativeInterop(unittest.TestCase):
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
