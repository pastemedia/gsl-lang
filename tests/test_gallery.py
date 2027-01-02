from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from PIL import Image
from pypdf import PdfReader

from gsl.autonomous import create
from gsl.diagnostics import GSLError
from gsl.gallery import fit_opening, gallery_pages, plan_rows
from gsl.sdk import GSLProject


class GalleryTests(unittest.TestCase):
    def test_ordered_rows_and_caption_budgets(self):
        item = dict(chapter="inks", width_mm=28, height_mm=42, caption="Ink sample")
        rows = plan_rows([item]*3, 120, 40, 160, "DejaVu Sans", 10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0].cells), 3)
        self.assertLess(rows[0].image_height, 40)
        self.assertAlmostEqual(rows[0].height, 40)
        # A long caption requires a full-width slot. Its point size must survive.
        long = dict(item, caption="First proof\nSecond proof\nThird proof\nFinal proof")
        rows = plan_rows([item, long], 100, 70, 150, "DejaVu Sans", 10)
        self.assertEqual([len(r.cells) for r in rows], [1, 1])
        self.assertGreater(rows[1].cells[0].caption_height, 15)
        with self.assertRaises(GSLError):
            plan_rows([long], 100, 10, 150, "DejaVu Sans", 10)

    def test_balance_and_minimum_image_size(self):
        item = dict(chapter="a", width_mm=100, height_mm=50, caption="")
        row, = plan_rows([item], 100, 80, 150, "DejaVu Sans", 9)
        pages = list(gallery_pages([row]*6, 150))
        self.assertEqual([len(page) for page in pages], [3, 3])
        self.assertAlmostEqual(pages[0][0][1].image_height, 46)
        narrow, = plan_rows([dict(item, width_mm=8)], 100, 80, 150, "DejaVu Sans", 9)
        self.assertEqual(len(list(gallery_pages([narrow]*3, 150))), 2)

    def test_short_book_chapter_shrinks_only_the_image(self):
        item = dict(chapter="a", width_mm=60, height_mm=40, caption="A view at dawn")
        row, = plan_rows([item], 100, 80, 150, "DejaVu Serif", 9)
        copy = "\n".join(["A short line."]*6)
        fitted = fit_opening(row, copy, 100, 75, "DejaVu Serif", 12)
        self.assertLess(fitted.image_height, row.image_height)
        self.assertGreaterEqual(fitted.image_height, .55*row.image_height)
        self.assertEqual(fitted.cells, row.cells)
        self.assertLess(fitted.height+6*12*1.4*25.4/72, 75)
        for body in ("Short", copy+"\n"+copy):
            self.assertIs(fit_opening(row, body, 100, 75, "DejaVu Serif", 12), row)

    def test_illustration_sequence_and_destinations(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path, out = root/"ink.gsldesign", root/"proof"
            colors = ("navy", "teal", "gold", "tomato", "purple", "green", "brown",
                      "slategray", "cyan", "darkgreen", "ivory")
            fields = []
            for index, color in enumerate(colors):
                size = [(500, 700), (600, 700), (1400, 600), (960, 720)][index % 4]
                Image.new("RGB", size, color).save(root/(color+".png"))
                fields.append(f'illustration: ink "{color}.png" "Sample {index+1} in {color}" '
                              f'"Plate {index+1} / {color.upper()}";')
            path.write_text('''@publication "Colour studies" {
                type: magazine; language:"en"; size:148mm 210mm; safe-inset:11mm;
                chapter:ink "The palette" "Compare the swatches in daylight.";
                chapter:finish "The finish" "Let the ink dry.";
            '''+"\n".join(fields)+"}")
            result = create(path, out)
            self.assertTrue(result["passed"], result)
            figures = result["illustrations"]
            self.assertEqual(len(figures), len(colors))
            self.assertEqual({i["page"] for i in figures}, {3, 4, 5})
            self.assertEqual(result["chapter_pages"]["finish"], [6])
            pdf = PdfReader(out/"design.pdf")
            self.assertEqual([pdf.get_destination_page_number(o)+1 for o in pdf.outline], [3, 6])
            gir = GSLProject.open(out/"design.gsl").gir
            entries = next(n for layer in gir.pages[1].layers for n in layer.nodes if n.id == "entries")
            self.assertEqual(entries.line_links, [3, 6])
            sections = pdf.trailer["/Root"]["/StructTreeRoot"]["/K"][0].get_object()["/K"]
            alt = [n.get_object()["/Alt"] for section in sections for n in section.get_object()["/K"]
                   if n.get_object()["/S"] == "/Figure"]
            self.assertEqual(alt, [i["alt"] for i in figures])
            with ZipFile(out/"design.epub") as epub:
                for index, (color, item) in enumerate(zip(colors, figures), 1):
                    self.assertEqual(item["alt"], f"Sample {index} in {color}")
                    self.assertGreaterEqual(item["effective_ppi"], 250)
                    page = item["page"]
                    self.assertIn(item["caption"], " ".join(pdf.pages[page-1].extract_text().split()))
                    self.assertIn(item["alt"].encode(), epub.read(f"book/p{page}.xhtml"))
