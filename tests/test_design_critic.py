from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from gsl.autonomous import create
from gsl.design_critic import file_critic, validate
from gsl.diagnostics import GSLError


def reply(key, score=80, edits=None, issues=None):
    return {"proof_id": key, "score": score, "edits": edits or [], "issues": issues or []}


class VisualCritic(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.design = self.root / "invite.gsldesign"
        self.design.write_text('''@design "Opening" {
            size: 120mm 180mm;
            headline: title "OPEN";
            action: action "Book tickets";
        }''')
        self.out = self.root / "proof"

    def test_critique_and_rollback(self):
        def critic(request):
            for key, size in (("thumbnail_png", 240), ("preview_png", 1200)):
                with Image.open(BytesIO(b64decode(request[key]))) as image:
                    self.assertEqual(max(image.size), size)
            identity = request["proof_id"]
            self.assertEqual(request["roles"]["title"], "headline")
            if request["layout"] == "feature":
                return reply(identity, 100, issues=[{"target": "front", "severity": "critical",
                                                     "problem": "Wrong emphasis"}])
            if "text-align:" in request["source"]:
                return reply(identity, 98 if request["layout"] == "split" else 5)
            return reply(identity, 55, [{"target": "title", "property": "text-align", "value": "center"}])

        report = create(self.design, self.out, critic=critic)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["selected"], "split")
        stack, split, feature = report["concepts"]
        self.assertFalse(feature["passed"])
        self.assertEqual(stack["selected_review"], 0)
        self.assertEqual(split["selected_review"], 1)
        self.assertIn("text-align: center", (self.out / "design.gsl").read_text())
        self.assertEqual(split["proof_id"], split["visual_reviews"][1]["proof_id"])
        self.assertTrue((self.out / split["preview"]).is_file())

    def test_unsafe_move_and_offline_replay(self):
        def critic(request):
            return reply(request["proof_id"], 60, [{"target": "title", "property": "at", "value": "0mm 0mm"}])

        report = create(self.design, self.out, critic=critic)
        self.assertTrue(report["passed"], report)
        feedback = {}
        for concept in report["concepts"]:
            self.assertIn("rejected", concept["visual_reviews"][0])
            key = concept["proof_id"]
            feedback[key] = reply(key, 99 if concept["layout"] == "feature" else 10)
        path = self.root / "scores.json"
        path.write_text(json.dumps(feedback))
        replayed = create(self.design, self.root / "replayed", critic=file_critic(path))
        self.assertEqual(replayed["selected"], "feature")
        self.design.write_text(self.design.read_text().replace("OPEN", "CLOSED"))
        stale = create(self.design, self.root / "stale", critic=file_critic(path))
        self.assertFalse(stale["passed"])
        self.assertFalse((self.root / "stale").exists())

    def test_rubric_selection_and_validation(self):
        ratings = dict(hierarchy=90, legibility=100, composition=90, typography=80, brand_fit=90)
        def critic(request):
            return {"proof_id": request["proof_id"], "issues": [], "edits": [],
                    "ratings": ratings if request["layout"] == "feature" else dict.fromkeys(ratings, 10)}

        report = create(self.design, self.out, critic=critic)
        self.assertEqual(report["selected"], "feature")
        winner = report["concepts"][2]
        self.assertEqual(winner["visual_score"], 90)
        self.assertEqual(winner["visual_reviews"][0]["ratings"], ratings)
        good = critic({"proof_id": "id", "layout": "feature"})
        for invalid in ({}, None, dict(ratings, other=1), dict(ratings, hierarchy=True),
                        dict(ratings, typography=float("nan")), dict(ratings, brand_fit=101)):
            with self.subTest(invalid=invalid), self.assertRaises(GSLError):
                validate(dict(good, ratings=invalid), "id", {})
        with self.assertRaises(GSLError):
            validate(dict(good, score=100), "id", {})

    def test_crop_percentage_edits(self):
        for value in ("0%", "27.125%", "100%", "100.01%", "-1%", "20% 40%", "10%; fit:fill"):
            review = reply("id", edits=[{"target": "pic", "property": "crop-anchor", "value": value}])
            with self.subTest(value=value):
                if value in ("0%", "27.125%", "100%"):
                    self.assertEqual(validate(review, "id", {"pic": "hero"})[1][0]["value"], value)
                else:
                    with self.assertRaises(GSLError):
                        validate(review, "id", {"pic": "hero"})

    def test_reject_untrusted_feedback(self):
        for data in (reply("old"), reply("id", True), reply("id", float("nan")),
                     reply("id", 101), reply("id", issues=[{}]), None,
                     *[reply("id", edits=[{"target": "title", "property": prop, "value": value}])
                       for prop, value in (("content", "change"), ("src", "evil"), ("font-size", "0pt"),
                                           ("at", "5mm 5mm; fill:white"), ("fill", "url(bad)"))]):
            with self.subTest(data=data), self.assertRaises(GSLError):
                validate(data, "id", {"title": "headline"})
