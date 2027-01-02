from base64 import b64decode
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from pypdf import PdfReader

from gsl.autonomous import create
from gsl.creation_server import _proofs
from gsl.design_critic import proof_id
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


BOOK = '''@publication "City lights" {
    type:book; language:"en"; author:"River Press";
    chapter: night "At dusk" "The river runs slowly past the lights of the station.";
}'''
BROCHURE = '''@brochure "Tour" {
    fold:half-fold; size:200mm 120mm;
    panel: front "Studio" "Visit the studio";
    panel: back "Where" "On the quay";
    panel: left "First" "The print room";
    panel: right "Second" "The gallery";
}'''


def review(request, score, *edits, veto=False):
    issues = [{"severity": "critical", "target": "front", "problem": "Recheck this proof"}] if veto else []
    return dict(proof_id=request["proof_id"], score=score, issues=issues,
                edits=[dict(target=t, property=p, value=v) for t, p, v in edits])


class PageReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/"issue.gsldesign"
        self.out = self.root/"result"
        self.path.write_text(BOOK)

    def test_book_recovery_and_consistent_exports(self):
        seen = []
        def critic(request):
            seen.append(request["layout"])
            if request["layout"] == "cover" and "text-align: center" not in request["source"]:
                return review(request, 99, ("cover_title", "text-align", "center"), veto=True)
            return review(request, 85)

        report = create(self.path, self.out, critic=critic)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["selected_review"], 1)
        self.assertEqual(seen, ["cover", "contents", "section_night"]*2)
        self.assertTrue(report["review_rounds"][0]["critical"])
        self.assertEqual(report["pages"], report["review_rounds"][1]["pages"])
        selected = GSLProject.open(self.out/"design.gsl")
        self.assertEqual(selected.revision, report["revision"])
        self.assertIn("text-align: center", selected.source)
        for page in report["pages"]:
            self.assertEqual(Path(page["preview"]).parent, Path("proof"))
            self.assertEqual(page["proof_id"], proof_id(selected, (self.out/page["preview"]).read_bytes(),
                                                      page_id=page["id"]))
        pdf = PdfReader(self.out/"design.pdf")
        self.assertEqual(pdf.get_destination_page_number(pdf.outline[0]), 2)
        # Fitted cover titles are exported as glyph outlines, including their alignment.
        def title_path(tree):
            return tree.find(".//*[@id='cover_title']").attrib["d"]
        with ZipFile(self.out/"design.epub") as epub:
            actual = title_path(ElementTree.fromstring(epub.read("book/p1.xhtml")))
        original = GSLProject.open(self.out/"review-0.gsl")
        self.assertEqual(actual, title_path(ElementTree.parse(selected.export_svg(self.root/"winner.svg"))))
        self.assertNotEqual(actual, title_path(ElementTree.parse(original.export_svg(self.root/"initial.svg"))))

    def test_brochure_regression_and_best_snapshot(self):
        self.path.write_text(BROCHURE)
        def critic(request):
            source = request["source"]
            if "text-align: right" in source:
                return review(request, 100 if request["layout"] == "outside" else 79)
            if "text-align: center" in source:
                return review(request, 80, ("title_front", "text-align", "right")) if (
                    request["layout"] == "outside") else review(request, 80)
            if request["layout"] == "outside":
                return review(request, 60, ("title_front", "text-align", "center"))
            return review(request, 75, ("body_left", "font-size", "12pt"))

        result = create(self.path, self.out, critic=critic)
        self.assertTrue(result["passed"], result)
        self.assertEqual(len(result["review_rounds"]), 3)
        self.assertEqual(result["review_rounds"][2]["lower_scoring_pages"], ["inside"])
        self.assertEqual(result["selected_review"], 1)
        self.assertEqual(result["sides"]["inside"]["panels"][0]["body_pt"], 12)
        self.assertEqual((self.out/"design.gsl").read_bytes(), (self.out/"review-1.gsl").read_bytes())
        guide = ElementTree.parse(self.out/"fold-map.svg")
        for image, page in zip(guide.findall(".//{*}image"), result["pages"]):
            self.assertEqual(b64decode(image.get("href").split(",")[1]), (self.out/page["preview"]).read_bytes())

    def test_failed_fold_edit_rolls_back(self):
        self.path.write_text(BROCHURE)
        def critic(request):
            if request["layout"] == "outside":
                return review(request, 70, ("title_front", "at", "95mm 10mm"))
            return review(request, 80)
        report = create(self.path, self.out, critic=critic)
        self.assertEqual(report["selected_review"], 0)
        self.assertIn("GSL-BRIEF-012", [d["code"] for d in report["review_rounds"][0]["rejected"]])
        self.assertFalse((self.out/"proof-1").exists())
        self.assertNotIn("95mm 10mm", (self.out/"design.gsl").read_text())

    def test_offline_pending_pages_and_replay(self):
        answers = {}
        def offline(request):
            if "text-align: center" in request["source"]:
                return None
            edits = [("byline", "text-align", "center")] if request["layout"] == "cover" else []
            answers[request["proof_id"]] = review(request, 70, *edits)
            return answers[request["proof_id"]]
        result = create(self.path, self.out, critic=offline)
        self.assertEqual(result["selected_review"], 0)
        pending = result["review_rounds"][1]["pending"]
        self.assertEqual(len(pending), 3)
        for _, name, identity, path, source in _proofs(result):
            project = GSLProject.open(self.out/source)
            self.assertEqual(proof_id(project, (self.out/path).read_bytes(), page_id=name), identity)
            if identity in pending:
                answers[identity] = review({"proof_id": identity}, 90)
        replay = create(self.path, self.root/"replay", critic=lambda r: answers.get(r["proof_id"]))
        self.assertEqual(replay["selected_review"], 1)

    def test_reject_cross_page_edits(self):
        with self.assertRaises(GSLError):
            create(self.path, self.out, critic=lambda r: review(r, 100, ("heading_night", "fill", "#123456")))
        self.assertFalse(self.out.exists())
