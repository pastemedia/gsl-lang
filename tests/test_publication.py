from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from pypdf import PdfReader

from gsl.autonomous import create
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


EXAMPLES = Path(__file__).resolve().parents[1] / "examples/briefs"


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "package"

    def test_book_repagination_and_navigation(self):
        report = create(EXAMPLES/"coast.gsldesign", self.out)
        self.assertTrue(report["passed"], report)
        chapters = report["chapter_pages"]
        self.assertGreater(len(chapters["part1"]), 1)
        self.assertEqual(chapters["part2"][0], chapters["part1"][-1]+1)
        pdf = PdfReader(self.out/"design.pdf")
        self.assertEqual(len(report["pages"]), len(pdf.pages))
        self.assertIn("/StructTreeRoot", pdf.trailer["/Root"])
        self.assertEqual([pdf.get_destination_page_number(o)+1 for o in pdf.outline],
                         [chapters[key][0] for key in ("part1", "part2")])
        self.assertEqual(len(pdf.pages[1]["/Annots"]), 2)
        for page in report["pages"]:
            self.assertTrue((self.out/page["preview"]).is_file())
        with ZipFile(self.out/"design.epub") as epub:
            self.assertIn(b"Above the harbour", epub.read("book/nav.xhtml"))
        project = GSLProject.open(self.out/"design.gsl")
        body = "".join(n.content for p in project.gir.pages for layer in p.layers
                       for n in layer.nodes if n.id.startswith("story_"))
        original = "".join(line for line in (EXAMPLES/"coast.md").read_text().splitlines() if not line.startswith("#"))
        self.assertEqual("".join(body.split()), "".join(original.split()))
        project.source = project.source.replace("A gull lands", "A bird lands")
        report = project.review(brief=self.out/"checks.gslbrief")
        self.assertIn("GSL-COPY-003", {d["code"] for d in report["diagnostics"]})

    def test_magazine_columns_and_full_page_review(self):
        seen = []
        def review(request):
            seen.append(request["layout"])
            return {"proof_id": request["proof_id"], "issues": [], "edits": [],
                    "ratings": dict(hierarchy=90, typography=80, composition=90, legibility=100, brand_fit=90)}

        report = create(EXAMPLES/"magazine.gsldesign", self.out, critic=review)
        self.assertTrue(report["passed"], report)
        self.assertTrue(all(p["review"]["score"] == 90 for p in report["pages"]))
        self.assertEqual(seen, [p["id"] for p in report["pages"]])
        project = GSLProject.open(self.out/"design.gsl")
        for page in project.gir.pages[2:]:
            columns = [n for layer in page.layers for n in layer.nodes if n.id.startswith("story_")]
            self.assertEqual(len(columns), 2)
            self.assertLess(columns[0].x_mm+columns[0].w_mm, columns[1].x_mm)
            self.assertLessEqual(abs(len(columns[0].wrapped_lines)-len(columns[1].wrapped_lines)), 4)

    def test_invalid_manuscript_or_duplicate_ids(self):
        source = self.root/"draft.gsldesign"
        for fields in ('manuscript:"../story.md";', 'chapter: one "A" "";',
                       'chapter: a "A" "First";chapter: a "B" "Second";', 'chapter: one "No text";',
                       'type: poster;', 'manuscript:"story.md";chapter: two "B" "Text";'):
            with self.subTest(fields=fields), self.assertRaises(GSLError):
                source.write_text('@publication "Book" {'+fields+'}')
                create(source, self.out)
        self.assertFalse(self.out.exists())

    def test_strict_copy_vetoes_publication(self):
        source = self.root/"draft.gsldesign"
        source.write_text('@publication "Launch" {proofread:strict;chapter: intro "First" "31 April 2030";}')
        report = create(source, self.out)
        self.assertFalse(report["passed"])
        self.assertIn("GSL-COPY-001", [d["code"] for d in report["attempts"][0]["diagnostics"]])
        self.assertFalse(self.out.exists())

    def test_illustrated_magazine_exports_and_review(self):
        seen = {}
        def review(request):
            seen.update(request["roles"])
            return {"proof_id": request["proof_id"], "score": 93, "issues": [], "edits": []}

        path = EXAMPLES.parent/"a4_poster"/"press-journal.gsldesign"
        report = create(path, self.out, critic=review)
        self.assertTrue(report["passed"], report)
        self.assertEqual(seen["figure_ink"], "figure")
        self.assertEqual(seen["cover_art"], "cover")
        self.assertEqual(len(report["assets"]), 1)
        for item in report["illustrations"]:
            self.assertGreaterEqual(item["effective_ppi"], 250)
            self.assertTrue((self.out/item["src"]).is_file())
        pdf = PdfReader(self.out/"design.pdf")
        sections = pdf.trailer["/Root"]["/StructTreeRoot"]["/K"][0].get_object()["/K"]
        figures = [n.get_object()["/Alt"] for section in sections for n in section.get_object()["/K"]
                   if n.get_object()["/S"] == "/Figure"]
        self.assertEqual(figures, [i["alt"] for i in report["illustrations"]])
        self.assertIn("Cyan, magenta", pdf.pages[2].extract_text())
        with ZipFile(self.out/"design.epub") as epub:
            for page, alt in zip((1, 3), figures):
                content = epub.read(f"book/p{page}.xhtml").decode()
                self.assertIn(f'aria-label="{alt}"', content)
                self.assertIn("data:image/jpeg;base64,", content)
        project = GSLProject.open(self.out/"design.gsl")
        project.source = project.source.replace("Cyan, magenta", "Red, green")
        self.assertFalse(project.review(brief=self.out/"checks.gslbrief")["passed"])

    def test_illustration_only_on_chapter_opener(self):
        from PIL import Image
        Image.new("RGB", (600, 400), "teal").save(self.root/"figure.png")
        source = self.root/"book.gsldesign"
        manuscript = (EXAMPLES/"coast.md").read_text()
        (self.root/"coast.md").write_text(manuscript)
        source.write_text('@publication "Book" { size:148mm 210mm; language:"en"; manuscript:"coast.md";'
                          ' illustration:part1 "figure.png" "Sea & sky" "Off the coast"; }')
        report = create(source, self.out)
        self.assertTrue(report["passed"], report)
        self.assertGreater(len(report["chapter_pages"]["part1"]), 1)
        project = GSLProject.open(self.out/"design.gsl")
        nodes = [n for p in project.gir.pages for layer in p.layers for n in layer.nodes]
        self.assertEqual([n.id for n in nodes if n.kind == "image"], ["figure_part1"])
        frames = [n for n in nodes if n.id.startswith("story_")]
        self.assertGreater(frames[1].h_mm, frames[0].h_mm)
        self.assertLess(frames[1].y_mm, frames[0].y_mm)
        body = "".join(n.content for n in frames)
        original = "".join(line for line in manuscript.splitlines() if not line.startswith("#"))
        self.assertEqual("".join(body.split()), "".join(original.split()))
        with ZipFile(self.out/"design.epub") as epub:
            self.assertIn(b'Sea &amp; sky', epub.read("book/p3.xhtml"))

    def test_reject_unusable_illustrations(self):
        from PIL import Image
        source = self.root/"draft.gsldesign"
        Image.new("RGB", (20, 60)).save(self.root/"small.png")
        Image.new("RGBA", (600, 400)).save(self.root/"blank.png")
        for field in ('illustration:absent "a.jpg" "Alt";', 'cover-image:"x.jpg" "";',
                      'illustration:a "x.jpg" "Alt"; illustration:a "y.jpg" "Alt";',
                      'illustration:a "../x.png" "Outside";', 'cover-image:"small.png" "Tiny";',
                      'illustration:a "blank.png" "Blank";'):
            with self.subTest(field=field), self.assertRaises(GSLError):
                source.write_text('@publication "Book" {chapter:a "Title" "Body";'+field+'}')
                create(source, self.out)
        self.assertFalse(self.out.exists())

    def test_translucent_art_respects_profile_resolution(self):
        from PIL import Image
        Image.new("RGBA", (400, 600), (0, 80, 120, 90)).save(self.root/"tint.png")
        path = self.root/"field.gsldesign"
        path.write_text('@publication "Water" { language:"en"; cover-image:"tint.png" "A pale blue wash";'
                        ' chapter:field "Plate one" "The first layer is translucent."; }')
        profile = self.root/"press.json"
        profile.write_text('{"minimum_effective_ppi":400}')
        report = create(path, self.out, profile)
        self.assertTrue(report["passed"], report)
        figure = report["illustrations"][0]
        self.assertAlmostEqual(figure["width_mm"], 25.4, places=2)
        self.assertAlmostEqual(figure["height_mm"], 38.1, places=2)
        self.assertGreaterEqual(figure["effective_ppi"], 400)
        self.assertIn("no-opaque-samples", report["assets"][figure["src"]]["warnings"])
