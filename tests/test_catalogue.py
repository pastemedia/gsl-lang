import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image
from pypdf import PdfReader

from gsl.autonomous import create
from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.exporters.image_render import render_image, review_frames
from gsl.gir import GIRNode
from gsl.sdk import GSLProject


class Catalogue(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.job = self.root/"products.gsldesign"
        self.out = self.root/"result"
        self.checks = self.out/"checks.gslbrief"

    def draft(self, fields, size="100mm 150mm"):
        self.job.write_text('@version 0.9; @catalogue "Studio" {language:"en"; size:'+size+';'+fields+"}")

    def test_csv_balanced_pagination_and_tagged_output(self):
        rows = ['sku,name,price,description,image,alt']
        for i in range(5):
            rows.append(f'OP-{i},Set {i},${10+i}.00,"Print, fold",,')
        (self.root/"items.csv").write_text("\n".join(rows), encoding="utf-8-sig")
        self.draft('products:"items.csv"; columns:1;')
        result = create(self.job, self.out)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result, json.loads((self.out/"report.json").read_text()))
        self.assertEqual(result["currency"], "USD")
        self.assertEqual([p["sku"] for p in result["products"]], [f"OP-{i}" for i in range(5)])
        pdf = PdfReader(self.out/"design.pdf")
        self.assertGreater(len(pdf.pages), 1)
        self.assertEqual(len(result["pages"]), len(pdf.pages))
        self.assertIn("/StructTreeRoot", pdf.trailer["/Root"])
        counts = []
        for n, page in enumerate(result["pages"]):
            text = pdf.pages[n].extract_text()
            products = [p for p in result["products"] if p["page"] == page["id"]]
            counts.append(len(products))
            self.assertTrue((self.out/page["preview"]).is_file())
            for item in products:
                self.assertIn(item["sku"], text)
                self.assertIn(item["price"], text)
        self.assertLessEqual(max(counts)-min(counts), 1)

    def test_price_cannot_cross_rows_and_asset_cannot_be_replaced(self):
        Image.new("RGB", (400, 400), "orange").save(self.root/"a.png")
        self.draft('''columns:1;
            product:"X" "Set A" "$12" "First" "a.png" "Orange";
            product:"Y" "Set B" "$20" "Second" "a.png" "Orange";''', "100mm 210mm")
        result = create(self.job, self.out)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["grid"]["rows"], 2)
        project = GSLProject.open(self.out/"design.gsl")
        nodes = {n.id: n for layer in project.gir.pages[0].layers for n in layer.nodes}
        other = nodes["price_2"]
        moved = GSLProject(project.source, self.out).patch([dict(op="set-prop", node_id="price_1",
            property="at", value=f"{other.x_mm}mm {other.y_mm}mm")])
        issue = next(d for d in moved.review(brief=self.checks)["diagnostics"] if d["code"] == "GSL-BRIEF-012")
        self.assertIn("vertical_mm", issue["inside"])
        fixed, report = moved.repair(brief=self.checks)
        self.assertTrue(report["passed"], report)
        self.assertIsNotNone(fixed)
        changed = GSLProject(project.source.replace('"$12"', '"$20"'), self.out)
        self.assertIn("GSL-COPY-003", [d["code"] for d in changed.review(brief=self.checks)["diagnostics"]])
        Image.new("RGB", (400, 400), "blue").save(self.out/"media/a.png")
        self.assertIn("GSL-COPY-004", [d["code"] for d in project.review(brief=self.checks)["diagnostics"]])
        with self.assertRaises(GSLError):
            project.export_pdf(self.root/"wrong.pdf", brief=self.checks)
        self.assertFalse((self.root/"wrong.pdf").exists())

    def test_critic_cannot_move_price_to_another_card(self):
        self.draft('columns:2; product:"X" "A" "$1" "One"; product:"Y" "B" "$2" "Two";', "160mm 120mm")
        def critic(request):
            return dict(proof_id=request["proof_id"], score=80, issues=[],
                        edits=[dict(target="price_1", property="at", value="90mm 84mm")])
        result = create(self.job, self.out, critic=critic)
        self.assertTrue(result["passed"], result)
        self.assertIn("rejected", result["review_rounds"][0])
        self.assertEqual(result["selected_review"], 0)

    def test_bad_inputs(self):
        product = 'product:"A" "Book" "$99" "Copy";'
        for field in ("", product*2, product+'product:"B" "Book" "EUR 98" "Copy";',
                      product.replace("$99", "$99.999"), product+"columns:0;", 'products:"../unsafe.csv";',
                      product.replace('"Copy"', '"Copy" "a.png" ""'), 'products:"bad.csv";'):
            (self.root/"bad.csv").write_text("sku,price\nx,4")
            self.draft(field)
            with self.subTest(field=field), self.assertRaises(GSLError):
                create(self.job, self.out)
            self.assertFalse(self.out.exists())
        for rule in ('panel-bounds:1 p x 1mm 2mm 9mm 4mm;', 'panel-bounds:1 p x 1mm 2mm 5mm 300mm;',
                     'preserve-image:x "123";'):
            with self.assertRaises(GSLError):
                parse_brief('@brief "Test" {size:100mm 100mm;'+rule+'}')

    def test_review_cache_is_local_and_immutable(self):
        path = self.root/"a.png"
        Image.new("RGB", (300, 300), "red").save(path)
        node = GIRNode("photo", "image", w_mm=10, h_mm=10)
        with patch("gsl.exporters.image_render.Image.open", wraps=Image.open) as load:
            with review_frames():
                render_image(path, node).putalpha(0)
                self.assertEqual(render_image(path, node).getpixel((0, 0))[3], 255)
                self.assertEqual(load.call_count, 1)
            render_image(path, node)
            self.assertEqual(load.call_count, 2)
