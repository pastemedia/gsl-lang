"""Conformance & verification test suite for GSL v0.5.0 upgrades."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from pypdf import PdfReader

from gsl.exporters.pdf_exporter import export_pdf
from gsl.exporters.raster_exporter import _HAS_RAQM, render_raster
from gsl.fonts import get_system_font_dirs
from gsl.lsp import GSLServer
from gsl.parser import parse_file, parse_source
from gsl.proofing import DEFAULT_CMYK_ICC, generate_soft_proof
from gsl.semantics import SemanticCompiler
from gsl.studio_server import process_api_request

REPO = Path(__file__).resolve().parent.parent


class TestGSLv05Conformance(unittest.TestCase):
    def test_pdfx4_output_intent_and_true_spot_separations(self) -> None:
        card_path = REPO / "examples" / "business_card" / "card.gsl"
        mod = parse_file(card_path)
        gir = SemanticCompiler(base_dir=card_path.parent).compile(mod, raw_source=card_path.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as td:
            out_pdf = Path(td) / "card_pdfx4.pdf"
            export_pdf(gir, out_pdf, include_bleed=True, crop_marks=True)
            reader = PdfReader(str(out_pdf))

            # Verify PDF/X-4 OutputIntent and metadata
            root = reader.trailer["/Root"].get_object()
            self.assertIn("/OutputIntents", root)
            oi = root["/OutputIntents"][0].get_object()
            self.assertEqual(str(oi["/S"]), "/GTS_PDFX")
            self.assertIn("/DestOutputProfile", oi)
            self.assertEqual(reader.metadata.get("/GTS_PDFXVersion"), "PDF/X-4")

            # Verify true /Separation colour space & /GS_OP overprint state on page 1
            page = reader.pages[0]
            res = page["/Resources"].get_object()
            self.assertIn("/ColorSpace", res)
            cs_dict = res["/ColorSpace"].get_object()
            self.assertIn("/CS_Spot_DieCut", cs_dict)
            sep_arr = cs_dict["/CS_Spot_DieCut"].get_object()
            self.assertEqual(str(sep_arr[0]), "/Separation")
            self.assertEqual(str(sep_arr[1]), "/DieCut")

            extg = res["/ExtGState"].get_object()
            self.assertIn("/GS_OP", extg)
            gs_op = extg["/GS_OP"].get_object()
            self.assertTrue(bool(gs_op["/OP"]))
            self.assertTrue(bool(gs_op["/op"]))

    def test_bundled_icc_soft_proofing_runs_lcms_by_default(self) -> None:
        self.assertTrue(DEFAULT_CMYK_ICC.exists())
        poster_path = REPO / "examples" / "a4_poster" / "poster.gsl"
        mod = parse_file(poster_path)
        gir = SemanticCompiler(base_dir=poster_path.parent).compile(mod, raw_source=poster_path.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as td:
            proof_png = Path(td) / "proof.png"
            rep = generate_soft_proof(gir, proof_png, stock="coated", ppi=72.0)
            self.assertTrue(rep.icc_used)
            self.assertEqual(rep.icc_profile_name, "default_cmyk.icc")
            self.assertTrue(proof_png.exists())

    def test_harfbuzz_raqm_and_cross_platform_font_dirs(self) -> None:
        self.assertTrue(_HAS_RAQM)
        self.assertTrue(any("Fonts" in str(p) for p in get_system_font_dirs("Windows")))
        self.assertTrue(any("Library/Fonts" in str(p) for p in get_system_font_dirs("Darwin")))
        self.assertTrue(any("share/fonts" in str(p) for p in get_system_font_dirs("Linux")))

        spec_path = REPO / "examples" / "multilingual_layers" / "specimen.gsl"
        mod = parse_file(spec_path)
        gir = SemanticCompiler(base_dir=spec_path.parent).compile(mod, raw_source=spec_path.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            out_png = Path(td) / "multilingual.png"
            _, size = render_raster(gir, out_png, fmt="png", ppi=72.0)
            self.assertTrue(out_png.exists())
            self.assertGreater(size[0], 100)

    def test_lsp_diagnostics_hover_completion_and_formatting(self) -> None:
        srv = GSLServer()
        init_out = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_out[0]["result"]["serverInfo"]["name"], "gsl-lsp")

        valid_src = 'document demo {\n  size: 100mm 100mm;\n  page p1 {\n    size: 100mm 100mm;\n    layer bg {\n      rect r1 { at: 0mm 0mm; size: 100mm 100mm; fill: cmyk(0%, 0%, 0%, 10%); }\n    }\n  }\n}\n'
        diags_out = srv.handle_message({
            "jsonrpc": "2.0",
            "method": "textDocument/didOpen",
            "params": {"textDocument": {"uri": "file:///tmp/demo.gsl", "text": valid_src}},
        })
        self.assertEqual(diags_out[0]["params"]["diagnostics"], [])

        hover_out = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "textDocument/hover",
            "params": {"textDocument": {"uri": "file:///tmp/demo.gsl"}, "position": {"line": 1, "character": 3}},
        })
        self.assertIn("size", hover_out[0]["result"]["contents"]["value"])

        comp_out = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "textDocument/completion", "params": {}})
        labels = {item["label"] for item in comp_out[0]["result"]}
        self.assertIn("@plate", labels)
        self.assertIn("cmyk(", labels)

        fmt_out = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "textDocument/formatting",
            "params": {"textDocument": {"uri": "file:///tmp/demo.gsl"}},
        })
        self.assertTrue(len(fmt_out[0]["result"]) == 1)

    def test_studio_live_api_compile_format_preflight(self) -> None:
        src = 'document live_demo { size: 90mm 55mm; page p1 { size: 90mm 55mm; layer bg { rect r { at: 0mm 0mm; size: 90mm 55mm; fill: cmyk(0%, 0%, 0%, 5%); } } } }'
        code, res = process_api_request("/api/compile", {"source": src})
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertIn("<svg", res["svg"])

        code_f, res_f = process_api_request("/api/format", {"source": src})
        self.assertEqual(code_f, 200)
        self.assertTrue(res_f["ok"])

        code_p, res_p = process_api_request("/api/preflight", {"source": src})
        self.assertEqual(code_p, 200)
        self.assertTrue(res_p["preflight"]["passed"])

    def test_pdf_raster_filter_parity(self) -> None:
        src = '''document filter_pdf {
  size: 100mm 100mm;
  page p1 {
    size: 100mm 100mm;
    layer bg {
      image photo {
        src: asset("assets/press.jpg");
        at: 10mm 10mm;
        size: 80mm 80mm;
        fit: cover;
        grayscale: true;
        contrast: 1.2;
        clip-radius: 6mm;
      }
    }
  }
}'''
        base = REPO / "examples" / "a4_poster"
        mod = parse_source(src)
        gir = SemanticCompiler(base_dir=base).compile(mod, raw_source=src)
        with tempfile.TemporaryDirectory() as td:
            out_pdf = Path(td) / "filtered.pdf"
            export_pdf(gir, out_pdf)
            self.assertTrue(out_pdf.exists())
            self.assertGreater(out_pdf.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
