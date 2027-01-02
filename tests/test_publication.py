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
