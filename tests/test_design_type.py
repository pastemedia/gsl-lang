from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from gsl.autonomous import broken_words, create, parse_design
from gsl.diagnostics import GSLError
from gsl.font_runs import inspect_fonts
from gsl.fonts import resolve_font
from gsl.gir import GIRNode
from gsl.sdk import GSLProject


class DesignType(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "brief.gsldesign"
        self.out = self.root / "proof"

    def test_campaign_direction_and_neutral_price(self):
        self.source.write_text("""@version 0.9;
            @campaign "Opening" {
                output: web 840px 420px;
                language: "ar";
                language: venue "en";
                direction: venue ltr;
                headline: title "معرض";
                price: cost "125";
                body: venue "North";
            }""")
        job = create(self.source, self.out)["outputs"]["web"]
        self.assertTrue(job["passed"], job)
        self.assertEqual(job["style"]["reading_direction"], "rtl")
        settings = job["concepts"][0]["typography"]
        self.assertEqual(settings["cost"]["direction"], "rtl")
        self.assertEqual(settings["venue"]["direction"], "ltr")
        self.assertEqual(settings["venue"]["language"], "en")
        source = (self.out / "web/split.gsl").read_text()
        gir = GSLProject(source).compile(strict=True)
        nodes = {n.id: n for n in gir.pages[0].layers[0].nodes}
        self.assertGreater(nodes["title"].x_mm, nodes["cost"].x_mm)
        self.assertEqual(nodes["title"].content, "معرض")
        self.assertEqual(nodes["title"].direction, "rtl")

    def test_bad_settings(self):
        for field in ('language: "123";', 'language: image "de";', 'direction: missing rtl;',
                      'direction: title down;', 'language: "ar"; language: "fr";',
                      'direction: title rtl; direction: title auto;'):
            with self.subTest(field=field), self.assertRaises(GSLError):
                parse_design('@version 0.9; @design "d" { size: 120mm 120mm; headline: title "A";'
                             ' hero: image "photo.png";' + field + '}')

    def test_word_breaks_and_repeated_missing_glyphs(self):
        for word, expected in (("معرض", 1), ("हिन्दी", 1), ("漢字", 0), ("Hello", 1)):
            node = GIRNode("title", "text", content=word, wrapped_lines=[word[:1], word[1:]])
            self.assertEqual(broken_words(node), expected, word)
        _, missing = inspect_fonts(node, ["\U0010ffff"] * 2)
        self.assertEqual(missing, 2)

    @unittest.skipIf(resolve_font("Noto Sans Devanagari").is_fallback, "needs a Devanagari font")
    def test_fallback_brand_and_delivery(self):
        self.source.write_text("""@version 0.9;
            @design "Poster" { size: 120mm 150mm; language: "hi"; headline: title "प्रदर्शनी"; }""")
        profile = self.root / "fonts.json"
        profile.write_text('{"allowed_fonts":["DejaVu Sans"]}')
        failed = create(self.source, self.out, profile)
        self.assertFalse(failed["passed"])
        self.assertIn("GSL-PRE-FONT", str(failed["concepts"]))
        self.assertFalse(self.out.exists())
        profile.write_text('{"allowed_fonts":["DejaVu Sans","Noto Sans Devanagari"]}')
        report = create(self.source, self.out, profile)
        self.assertTrue(report["passed"], report)
        settings = report["concepts"][0]["typography"]["title"]
        self.assertIn("Noto Sans Devanagari", settings["resolved_families"])
        self.assertEqual(settings["missing_glyphs"], 0)
        self.assertIn("DejaVu Sans, Noto Sans Devanagari", (self.out / "design.gsl").read_text())

    def test_illustrated_split_keeps_cursive_words_whole(self):
        self.source.write_text("""@design "Gallery" {
            size: 148mm 210mm; motif: arches;
            headline: title "معرض الحروف";
            body: date "12 May";
        }""")
        result = create(self.source, self.out)
        split = next(c for c in result["concepts"] if c["layout"] == "split")
        self.assertTrue(split["passed"], split)
        self.assertEqual(split["motif"]["placement"], "right")
        self.assertEqual(split["word_breaks"], 0)
        gir = GSLProject((self.out / "split.gsl").read_text()).compile(strict=True)
        title = next(n for n in gir.pages[0].layers[0].nodes if n.id == "title")
        self.assertEqual(title.text_align, "right")
        self.assertEqual(" ".join(title.wrapped_lines), title.content)
