from pathlib import Path
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from pypdf import PdfReader

from gsl.diagnostics import GSLError
from gsl.gir import GIRDocument
from gsl.sdk import GSLProject

BOOK = Path(__file__).resolve().parents[1] / "examples/adaptive/spreads.gsl"


def project(body):
    return GSLProject("@version 0.8; document d { size:120mm 100mm; page p {" + body + "} }")


class CompositionTests(unittest.TestCase):
    def test_fractional_plain_text_wrap(self):
        # A 0.01 mm width change straddles both labels' natural advances.
        for label, counts in (("قطار GU 42", [2, 2, 1]), ("דובאי BS 42", [2, 1, 1])):
            for width, count in zip((27.49, 27.5, 27.51), counts):
                with self.subTest(label=label, width=width):
                    body = f"""text t {{size:{width}mm 30mm; font-size:5mm;
                               font-family:"DejaVu Sans"; content:"{label}";}}"""
                    node = project(body).compile(True).pages[0].layers[0].nodes[0]
                    self.assertEqual(len(node.wrapped_lines), count)
                    self.assertEqual(" ".join(node.wrapped_lines), label)

    def test_horizontal_ruby_wrap_and_alignment(self):
        story = """text t {size:20mm 20mm; font-size:5mm; text-align:center;
                    span pre {content:"朝の";}
                    span word {content:"東京";ruby:"とうきょう";}
                    span stop {content:"。";}}"""
        for mode, expected in (("center", [5, 2.5, 1.25, 13.75]), ("end", [10, 3.75, 2.5, 15])):
            group = project(story.replace("center", mode)).compile(True).pages[0].layers[0].nodes[0]
            self.assertEqual(group.writing_mode, "horizontal-tb")
            self.assertEqual([group.children[i].x_mm for i in (0, 2, 4, 9)], expected)
            self.assertEqual([group.children[i].y_mm for i in (0, 2, 4, 9)], [3, 11, 8, 11])
        for bad in (story.replace("20mm 20mm", "20mm 12mm"), story.replace("center", "justify"),
                    story.replace("center", "start; paginate:true;next-frame:b")):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                project(bad).compile(True)

    def test_linked_ruby_skips_short_frames(self):
        story = """text a {size:8mm 10mm; writing-mode:vertical-lr; font-size:5mm; next-frame:b;
                    span pre {content:"朝の";} span word {content:"東京";ruby:"とうきょう";}}
                    text b {size:8mm 10mm;next-frame:c;} text c {size:8mm 14mm;}"""
        frames = project(story).compile(True).pages[0].layers[0].nodes
        self.assertEqual([len(f.children) for f in frames], [2, 0, 7])
        self.assertEqual(frames[2].children[0].id, "word__2")
        for bad in (story.replace("14mm", "10mm"), story.replace("next-frame:b", "paginate:true"),
                    story.replace("next-frame:b", "paginate:true;next-frame:b")):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                project(bad).compile(True)

    def test_vertical_limits_and_paragraph_boundaries(self):
        def compile_story(text, options):
            return project(f"""text t {{size:15mm 10mm; font-size:5mm; line-height:1;
                writing-mode:vertical-rl; {options} content:"{text}";}}""").compile(True)

        for text, expected in (("一二三四五六七八", ["一二三四", "五六七八"]),
                               ("一二\u2028三四五六七八", ["一二三四", "五六七八"]),
                               ("一二三四\u2029五六七八九十", ["一二三四", "五六七八九十"])):
            doc = compile_story(text, "paginate:true;orphans:2;widows:2;")
            groups = [page.layers[0].nodes[0] for page in doc.pages]
            self.assertEqual(["".join(g.content for g in f.children) for f in groups], expected)
            self.assertEqual("".join(g.reading_text for f in groups for g in f.children), text)
        for bad in ("widows:2;", "paginate:true;orphans:0;", "paginate:true;widows:1.5;",
                    "paginate:true;orphans:3;widows:2;"):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                compile_story("一二三四五六七八", bad)

    def test_linked_ruby_limits_use_outgoing_measure(self):
        story = """text t {size:10mm 24mm; font-size:5mm; next-frame:b; widows:2; orphans:2;
                    span first {content:"一二三四";} span place {content:"京都";ruby:"きょうと";} span last {content:"七八";}}
                    text b {size:20mm 8mm;}"""
        head, tail = project(story).compile(True).pages[0].layers[0].nodes
        self.assertEqual(len(head.children), 4)
        self.assertEqual(len(tail.children), 8)
        self.assertEqual(tail.children[0].ruby_role, "RB")

    def test_oversized_ruby_counts_as_one_widow_line(self):
        story = """text t {size:10mm 24mm; font-size:5mm; next-frame:b; widows:2; orphans:2;
                    span first {content:"一二三四五六";} span place {content:"日本橋";ruby:"にほんばし";}}
                    text b {size:25mm 8mm;}"""
        head, tail = project(story).compile(True).pages[0].layers[0].nodes
        self.assertEqual(len(head.children), 4)
        self.assertEqual(len(tail.children), 10)

    def test_vertical_plain_pagination(self):
        story = """text t {size:5mm 10mm; writing-mode:vertical-rl; font-size:5mm;
                           paginate:true; content:"がきくけこ";}"""
        pages = project(story).compile(True).pages
        self.assertEqual(["".join(g.content for g in page.layers[0].nodes[0].children)
                          for page in pages], ["がき", "くけ", "こ"])

    def test_wrap_reserves_ruby_lane_on_source_only(self):
        story = """text t {at:5mm 5mm; size:8mm 20mm; font-size:5mm; writing-mode:vertical-lr;
                    wrap-around:block; wrap-gap:1mm; paginate:true;
                    span a {content:"京都";ruby:"きょうと";} span b {content:"一二三四";}}
                    rect block {at:11mm 5mm;size:1mm 6mm;}"""
        pages = project(story).compile(True).pages
        first, second = [page.layers[0].nodes[0].children for page in pages]
        self.assertEqual(len(first), 6)
        self.assertAlmostEqual(first[0].y_mm, 7)
        self.assertEqual(second[0].y_mm, 0)
        linked = story.replace("paginate:true", "next-frame:u") + "text u {size:8mm 20mm;}"
        tail = project(linked).compile(True).pages[0].layers[0].nodes[2]
        self.assertEqual("".join(g.content for g in tail.children), "一二三四")
        for bad in (story.replace("block;", "missing;"), story.replace("wrap-around:block;", ""),
                    story.replace("1mm 6mm", "1mm 20mm").replace("paginate:true;", ""),
                    story.replace("1mm; paginate", "-1mm; paginate")):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                project(bad).compile(True)

    def test_wrap_skips_blocked_columns_and_offsets_horizontal_ruby(self):
        story = """text t {size:15mm 20mm; font-size:5mm; line-height:1; writing-mode:vertical-rl;
                    wrap-around:bar; content:"一二三四";}
                    rect bar {at:10mm 0mm;size:5mm 20mm;}
                    text h {at:5mm 30mm;size:16mm 20mm; font-size:5mm; wrap-around:block;wrap-gap:1mm;
                    span a {content:"京都";ruby:"きょうと";} span b {content:"一二三";}}
                    rect block {at:5mm 30mm;size:5mm 2mm;}"""
        vertical, _, horizontal, _ = project(story).compile(True).pages[0].layers[0].nodes
        self.assertAlmostEqual(vertical.children[0].x_mm, 5)
        self.assertAlmostEqual(horizontal.children[0].x_mm, 6)
        self.assertAlmostEqual(horizontal.children[0].y_mm, 3)

    def test_mixed_words_and_span_overrides(self):
        story = """text t {size:60mm 90mm; font-size:5mm; writing-mode:vertical-lr; text-orientation:mixed;
                   span first {content:"朝08:30。Café";}
                   span logo {text-orientation:upright;content:"AB";}
                   span name {text-orientation:sideways;content:"S+T";}
                   span note {content:"東";ruby:"ひがし";}}"""
        doc = GIRDocument.from_json(project(story).compile(True).to_json())
        parts = doc.pages[0].layers[0].nodes[0].children
        self.assertEqual([g.content for g in parts if g.rotate_deg == 90], ["08:30", "Café", "S+T"])
        self.assertEqual("".join(g.reading_text for g in parts), "朝08:30。CaféABS+T東ひがし")
        self.assertEqual(parts[4].content, "A")
        word = parts[1]
        self.assertAlmostEqual(word.x_mm + (word.w_mm - word.h_mm) / 2, 0)

    def test_sideways_tokens_move_intact_and_reject_invalid_modes(self):
        story = """text t {size:5mm 20mm; font-size:5mm; writing-mode:vertical-rl;
                   text-orientation:mixed; paginate:true; content:"あいうGSL";}"""
        pages = project(story).compile(True).pages
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[1].layers[0].nodes[0].children[0].content, "GSL")
        arabic = project(story.replace("GSL", "سلام")).compile(True).pages
        self.assertEqual(arabic[1].layers[0].nodes[0].children[0].content, "سلام")
        for bad in (story.replace("mixed", "unknown"), story.replace("vertical-rl", "horizontal-tb"),
                    story.replace("20mm", "4mm"),
                    story.replace("mixed", "sideways").replace('content:"あいうGSL";', 'span a {content:"東";ruby:"ひがし";}')):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                project(bad).compile(True)

    def test_grid_clusters_cross_span_boundaries(self):
        story = """text t {size:60mm 60mm; font-size:5mm; writing-mode:vertical-lr;
            span head {content:"か";}
            span mark {content:"゙";fill:#aa4422;}
            span flag {content:"🇮";}
            span tail {content:"🇳क्";}
            span rest {content:"षिX";}}"""
        parts = project(story).compile(True).pages[0].layers[0].nodes[0].children
        self.assertEqual([g.content for g in parts], ["が", "🇮🇳", "क्षि", "X"])
        self.assertEqual((parts[0].id, parts[2].id), ("head__0", "tail__2"))
        for boundary in ("head", "mark"):
            invalid = story.replace(f"span {boundary} {{", f'span {boundary} {{ruby:"が";')
            with self.subTest(boundary=boundary), self.assertRaisesRegex(GSLError, "grapheme"):
                project(invalid).compile(True)

    def test_styled_sideways_phrase(self):
        story = """text t {size:5mm 35mm; font-size:5mm; font-family:"DejaVu Sans";
            writing-mode:vertical-lr; text-orientation:sideways-phrase; paginate:true;
            span first {content:"سل";}
            span second {content:"ام ";fill:#234567;}
            span code {content:"GSL 42 A ";}
            span end {content:"שלום";}}"""
        pages = project(story).compile(True).pages
        first, second = [p.layers[0].nodes[0].children for p in pages]
        self.assertEqual([g.rotate_deg for g in first], [-90] * 4)
        self.assertEqual([g.rotate_deg for g in second], [90] * 2)
        self.assertEqual([g.shape_context["text"] for g in first[:2]], ["سلام"] * 2)
        self.assertEqual("".join(g.reading_text for g in first + second), "سلام GSL 42\u2028A שלום")
        self.assertEqual([first[3].id, second[0].id], ["code__3", "code__4"])
        with self.assertRaises(GSLError):
            project(story.replace("35mm", "22mm")).compile(True)

    def test_sideways_phrase_pagination(self):
        story = """text t {size:5mm 42mm; font-size:5mm; font-family:"DejaVu Sans";
            writing-mode:vertical-rl; text-orientation:sideways-phrase; paginate:true;
            content:"قطار GSL 42 Train 42 دبي";}"""
        pages = project(story).compile(True).pages
        self.assertEqual(len(pages), 2)
        phrases = [g for p in pages for g in p.layers[0].nodes[0].children]
        self.assertEqual([(g.content, g.rotate_deg) for g in phrases],
                         [("قطار GSL 42", -90), ("Train 42 دبي", 90)])
        self.assertEqual("".join(g.reading_text for g in phrases), "قطار GSL 42\u2028Train 42 دبي")
        with self.assertRaises(GSLError):
            project(story.replace("42mm", "10mm")).compile(True)

    def test_mixed_word_direction(self):
        story = """text t {size:70mm 100mm; font-family:"DejaVu Sans"; font-size:5mm;
            writing-mode:vertical-lr; text-orientation:mixed;
            span first {content:"Aمَرْحَبًا١٢:٣٠שָׁלוֹם";}
            span a {content:"سلام";direction:ltr;}
            span b {content:"42";direction:rtl;text-orientation:sideways;}}"""
        parts = project(story).compile(True).pages[0].layers[0].nodes[0].children
        self.assertEqual([g.content for g in parts], ["A", "مَرْحَبًا", "١٢:٣٠", "שָׁלוֹם", "سلام", "42"])
        self.assertEqual([(g.rotate_deg, g.direction) for g in parts], [(90, "ltr"), (-90, "rtl")] * 3)

    def test_vertical_columns_and_limits(self):
        frame = 'text t {size:40mm 15mm; font-size:5mm; writing-mode:vertical-lr; content:"がきく。";}'
        group = project(frame).compile(True).pages[0].layers[0].nodes[0]
        self.assertEqual([g.content for g in group.children], ["が", "き", "く", "。"])
        self.assertEqual([g.x_mm for g in group.children], [0, 0, 6.25, 6.25])
        self.assertEqual(group.children[2].y_mm, 0)
        annotated = frame.replace('content:"がきく。";', 'span word {content:"東京"; ruby:"とうきょう";}')
        for bad in (frame.replace("40mm", "5mm"), annotated.replace("15mm", "10mm"),
                    annotated.replace("vertical-lr", "horizontal-tb").replace("40mm", "10mm"), annotated.replace("とうきょう", ""),
                    annotated.replace("ruby:", "footnote:"), frame.replace("content:", "columns:2; content:")):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                project(bad).compile(True)

    def test_generated_footnote_frame_only_on_pages_with_notes(self):
        story = ('text t {size:90mm 8mm; baseline-grid:8mm; paginate:true; '
                 'span a {language:"en";hyphens:auto;content:"First\u2028Middle\u2028Last";footnote:"Final.";}}')
        pages = project(story + 'text notes {size:90mm 20mm;footnotes:true;}').compile(True).pages
        self.assertEqual([len(p.layers[0].nodes) for p in pages], [2, 1, 2])
        self.assertEqual(pages[-1].layers[0].nodes[-1].content, "[1] Final.")

    def test_styled_footnotes_recompose_and_validate_collectors(self):
        spans = "".join(f'span s{i} {{content:"A ";footnote:"N{i}";}}' for i in range(1, 12))
        story = 'text t {size:110mm 40mm; font-size:10pt;' + spans + '}'
        notes = 'text notes {at:0mm 42mm; size:110mm 56mm; font-size:9pt; footnotes:true;}'
        frame, collector = project(story + notes).compile(True).pages[0].layers[0].nodes
        self.assertEqual(frame.children[-1].content, "A\xa0[11]")
        self.assertEqual(collector.content.splitlines()[-1], "[11] N11")
        for bad in (story, story + notes + notes.replace("text notes", "text more"),
                    story.replace('"N1"', '""') + notes,
                    story + notes.replace("56mm", "2mm; overflow:error")):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                project(bad).compile(True)

    def test_styled_link_keeps_short_paragraph_and_rejects_invalid_targets(self):
        story = ('text a {size:60mm 18mm; baseline-grid:9mm; next-frame:b; '
                 'orphans:2; widows:2; span lead {content:"One\u2028Two\u2028Three";}}')
        target = 'text b {width:80mm; height:auto;}'
        a, b = project(story + target).compile(True).pages[0].layers[0].nodes
        self.assertFalse(a.children)
        self.assertEqual([part.content for part in b.children], ["One", "Two", "Three"])
        self.assertEqual(b.h_mm, 27)
        for invalid in (story, story + 'text b {content:"busy";}', story.replace("18mm", "1mm") + target,
                        story + 'text b {size:60mm 10mm; overflow:error;}',
                        story + 'text b {size:50mm 18mm; next-frame:a;}',
                        story.replace("next-frame:b;", "next-frame:b; paginate:true;") + target):
            with self.subTest(invalid=invalid), self.assertRaises(GSLError):
                project(invalid).compile(True)

    def test_styled_exclusions_and_mixed_line_heights(self):
        body = ('text t {size:90mm 40mm; font-size:10pt; wrap-around:s; wrap-gap:1mm; '
                'span a {content:"One ";} span b {font-size:24pt;content:"Two";}}')
        frame = project(body + 'rect s {at:0mm 7mm;size:15mm 12mm;}').compile(True).pages[0].layers[0].nodes[0]
        self.assertAlmostEqual(frame.children[0].x_mm, 16)
        for bad in ("", "circle s {radius:0mm;}", "rect s {size:90mm 40mm;}",
                    "rect s {size:20mm 20mm;rotate:45deg;}", 'text s {content:"other";}'):
            with self.subTest(bad=bad), self.assertRaises(GSLError):
                project(body + bad).compile(True)
        with self.assertRaises(GSLError):
            project(body.replace("wrap-around:s;", "")).compile(True)

    def test_styled_rtl_column_exclusion(self):
        frame = project('text t {size:90mm 14mm; columns:2; column-gap:10mm; baseline-grid:7mm; '
                        'wrap-around:box; direction:rtl; span a {content:"אב\u2028גד\u2028הו";}}'
                        'rect box {at:78mm 0mm; size:12mm 7mm;}').compile(True).pages[0].layers[0].nodes[0]
        for child, edge in zip(frame.children, [78, 90, 40], strict=True):
            self.assertAlmostEqual(child.x_mm + child.w_mm, edge, places=4)

    def test_styled_pagination_limits(self):
        story = ('text t { size:60mm 18mm; baseline-grid:9mm; paginate:true; '
                 'orphans:2; widows:2; span lead {content:"One\u2028Two\u2028Three";} }')
        with self.assertRaisesRegex(GSLError, "minima"):
            project(story).compile(True)
        pages = project(story.replace("Three", "Three\u2028Four")).compile(True).pages
        self.assertEqual(len(pages), 2)
        self.assertEqual([part.content for part in pages[1].layers[0].nodes[0].children], ["Three", "Four"])

    def test_styled_column_limits(self):
        from gsl.publishing import _column_starts
        self.assertEqual(_column_starts([1]*5, {0: False}, 0, 2, 2, 3), [0, 2])
        self.assertEqual(_column_starts([1]*5, {0: False}, 0, 2, 3, 3), [0])
        self.assertEqual(_column_starts([1]*7, {0: False}, 0, 3, 2, 2), [0, 3, 5])
        self.assertEqual(_column_starts([6, 2, 2, 2], {0: False}, 0, 2), [0, 1])
        for fields in ("columns:2;column-gap:60mm", "columns:2;widows:0", "columns:1.5",
                       "columns:2;first-line-indent:29mm", "columns:2;column-gap:-1mm"):
            with self.subTest(fields=fields), self.assertRaises(GSLError):
                project(f'text t {{ size:60mm 40mm; {fields}; span a {{content:"x";}} }}').compile(True)

    def test_joining_stroke_with_overlapping_contours(self):
        from gsl.publishing import _stroke_candidates, _join_shift
        stroke = [(-.1, 1), (.02, -1)]
        overlap = stroke + [(-.6, 1), (-.5, -1), (-.03, 1), (0, -1)]
        counter = [(-.3, 1), (-.22, -1)] + stroke
        single = list(_stroke_candidates([stroke, overlap, stroke], 1))
        double = list(_stroke_candidates([counter] * 3, 1))
        self.assertAlmostEqual(single[0][0], -.04)
        self.assertEqual(len(double), 2)
        self.assertEqual(_join_shift(double, double, 1), 0.)
        self.assertAlmostEqual(_join_shift(double, [(-.08, .12, 2)], 1), .04)
        self.assertAlmostEqual(_join_shift([(-.08, .12, 2)], double, 1), -.04)
        self.assertEqual(_join_shift([(-.11, .1, 2), (-.05, .1, 2)], [(-.08, .1, 2)], 1), 0.)

    def test_hanging_indent_and_description_constraints(self):
        for invalid in ("hanging-indent:-1mm", "hanging-indent:60mm", 'link-description:"More"'):
            with self.assertRaises(GSLError):
                project(f'text t {{ size:60mm 40mm; {invalid}; content:"test"; }}').compile(True)
        for body in ('content:"One two three four five six seven eight nine";',
                     'span a { content:"One two three four five six seven eight nine"; }'):
            doc = project('text t { size:40mm 80mm; font-size:12pt; hanging-indent:7mm; '
                          'font-family:"DejaVu Sans"; ' + body + '}').compile(True)
            lines = {}
            for node in doc.pages[0].layers[0].nodes[0].children:
                lines.setdefault(node.y_mm, node.x_mm)
            self.assertGreater(len(lines), 1)
            self.assertEqual(list(lines.values()), [0] + [7] * (len(lines) - 1))

    def test_styled_grid_and_indent_constraints(self):
        for setting in ("first-line-indent:40mm", "paragraph-gap:-1mm", "baseline-grid:5mm"):
            with self.assertRaises(GSLError):
                project(f'text t {{size:40mm 50mm; {setting}; span s {{font-size:20pt; content:"Test";}}}}').compile(True)
        doc = project('text t {size:42mm 80mm; first-line-indent:20mm; baseline-grid:10mm; '
                      'font-family:"DejaVu Sans"; font-size:12pt; '
                      'span a {content:"hello ";} span b {content:"world"; font-size:18pt;}}').compile(True)
        a, b = doc.pages[0].layers[0].nodes[0].children
        self.assertEqual((a.x_mm, b.x_mm), (20, 0))
        baseline = lambda c: c.y_mm + .85 * c.font_size_pt * 25.4 / 72
        self.assertAlmostEqual(baseline(b) - baseline(a), 10)

    def test_grid_clearance_and_paragraphs(self):
        doc = GSLProject.open(BOOK).compile(True)
        self.assertEqual([p.layers[0].nodes[0].x_mm for p in doc.pages], [13, 10, 13])
        _, pool, story = doc.pages[1].layers[0].nodes
        self.assertEqual(story.children[0].x_mm, 4)
        self.assertEqual(" ".join(n.content for n in story.children), story.reading_text.replace("\n", " "))
        for run in story.children:
            self.assertEqual(run.y_mm % 6, 0)
            x = story.x_mm + run.x_mm
            y = story.y_mm + run.y_mm
            dx = max(0, x - pool.x_mm, pool.x_mm - x - run.w_mm)
            dy = max(0, y - pool.y_mm, pool.y_mm - y - run.h_mm)
            self.assertGreaterEqual(dx*dx + dy*dy, (pool.radius_mm + 3)**2 - 1e-6)
        second = next(i for i, n in enumerate(story.children) if n.content.startswith("By"))
        self.assertEqual(story.children[second].x_mm, 4)
        self.assertEqual(story.children[second].y_mm - story.children[second - 1].y_mm, 12)

    def test_rtl_columns_and_alignment(self):
        from gsl.typography import is_rtl
        doc = project('text story {size:80mm 60mm;columns:2;column-gap:4mm;direction:rtl;content:"שלום\nעולם";}'
                      'text label {size:90mm 10mm;text-align:end;content:"123 مرحبا";}').compile(True)
        story, label = doc.pages[0].layers[0].nodes
        self.assertEqual([n.x_mm for n in story.children], [42, 0])
        self.assertEqual(story.reading_text, "שלום\nעולם")
        self.assertEqual(label.text_align, "left")
        self.assertFalse(is_rtl("auto", "\u2067שלום\u2069 EN"))

    def test_multilingual_patterns(self):
        from gsl.composition import _hyphenate
        for locale, expected in [("en_US", "hy-phen-ation"), ("en_GB", "or-gan-isa-tion"),
                                 ("fr", "bi-blio-thèque"), ("es", "con-ser-va-ción"),
                                 ("it", "pub-bli-ca-zio-ne"), ("hi", "पु-स्त-का-लय"), ("bn", "বাং-লা-দেশ")]:
            with self.subTest(locale=locale):
                self.assertEqual(_hyphenate(expected.replace("-", ""), locale), expected.replace("-", "\u00ad"))
        for invalid in ('language:"zz"; hyphens:auto;', 'language:"123";', 'reading-order:0;', 'reading-order:1.5;'):
            with self.subTest(invalid=invalid), self.assertRaises(GSLError):
                project('text a { size:30mm 20mm; content:"hello"; ' + invalid + '}').compile(True)

    def test_strict_semantics(self):
        src = BOOK.with_name("languages.gsl").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "proof.pdf"
            for fixture, old, new, error in [
                (src, "reading-order: 2", "reading-order: 1", "Duplicate reading-order"),
                (src, "heading-level: 1", "heading-level: 3", "skipped H3"),
                (BOOK.read_text(), "Learn about wetland conservation", " ", "Empty Link"),
                (BOOK.read_text(), "Site | Observations", " | Observations", "Empty TH"),
                (src, "Our multilingual", "\u2067Our multilingual", "Unbalanced bidi controls"),
                (BOOK.read_text(), "Learn about wetland conservation", "\u200b", "Empty Link"),
                (BOOK.read_text(), "A round tidal pool", "\u200b", "Empty figure description"),
                (src, "en-GB", "und", "Undetermined text language"),
            ]:
                with self.assertRaisesRegex(GSLError, error):
                    GSLProject(fixture.replace(old, new)).export_pdf(
                        out, pdf_ua=True, language="en", ua_validator="missing-checker")
                self.assertFalse(out.exists())

    def test_styled_hyphen_context_and_override(self):
        def runs(body, width=60):
            doc = project(f'text t {{size:{width}mm 80mm; font-family:"DejaVu Sans"; font-size:12pt; '
                          'hyphens:auto; ' + body + '}').compile(True)
            return doc.pages[0].layers[0].nodes[0].children
        parts = runs('span a {content:"hyph";} span b {content:"enation";}')
        self.assertEqual([p.content for p in parts], ["hyph", "enation"])
        self.assertTrue(all(p.shape_context["text"] == "hyphenation" for p in parts))
        self.assertFalse(any(p.discretionary_hyphen for p in parts))
        parts = runs('span a {content:"hyp\u00adhenation";}', 16)
        self.assertEqual([p.content for p in parts], ["hyp-", "henation"])
        parts = runs('span a {hyphens:manual; language:"ar"; content:"مرحبا";}', 16)
        self.assertEqual(parts[0].content, "مرحبا")
        for option in ['language:"zz";', 'hyphens:invalid;']:
            with self.assertRaises(GSLError):
                runs('span a {' + option + 'content:"hyphenation";}')

    def test_automatic_hyphens_and_manual_override(self):
        from gsl.composition import _hyphenate
        self.assertEqual(_hyphenate("(hyphenation!)"), "(hy\u00adphen\u00adation!)")
        self.assertEqual(_hyphenate("hy\u00adphenation"), "hy\u00adphenation")
        for setting in ("manual", "unknown"):
            with self.assertRaises(GSLError):
                project(f'text a {{ size:14mm 60mm; hyphens:{setting}; content:"hyphenation"; }}').compile(True)

    def test_disjoint_path_and_empty_path(self):
        template = ('path islands {{ d:"{}"; }} text t {{ size:100mm 50mm; wrap-around:islands; '
                    'wrap-gap:2mm; content:"Test"; }}')
        doc = project(template.format("M0 0 H20 V30 H0 Z M80 0 H100 V30 H80Z")).compile(True)
        self.assertAlmostEqual(doc.pages[0].layers[0].nodes[1].children[0].x_mm, 22, delta=.02)
        with self.assertRaises(GSLError):
            project(template.format("M0 0")).compile(True)

    def test_ua_missing_validator_preserves_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reader.pdf"
            out.write_bytes(b"original")
            with self.assertRaises(GSLError):
                GSLProject.open(BOOK).export_pdf(out, pdf_ua=True, language="en", ua_validator="missing-checker")
            self.assertEqual(out.read_bytes(), b"original")

    def test_discretionary_hyphen(self):
        for width, lines in [(14, ["sea-", "shore"]), (60, ["seashore"])]:
            doc = project(f'text t {{ size:{width}mm 35mm; baseline-grid:6mm; content:"sea\u00adshore"; }}').compile(True)
            story = doc.pages[0].layers[0].nodes[0]
            self.assertEqual(story.reading_text, "seashore")
            self.assertEqual([run.content for run in story.children], lines)

    def test_shape_on_left_and_exclusion_errors(self):
        body = 'text t { size:80mm 60mm; wrap-around:s; wrap-gap:2mm; content:"Words go here"; }'
        for shape in ("rect", "ellipse"):
            node = project(body + shape + ' s { size:20mm 20mm; }').compile(True).pages[0].layers[0].nodes[0]
            self.assertGreater(node.children[0].x_mm, 20)
        for invalid in ("wrap-around:missing", "wrap-gap:2mm", "first-line-indent:90mm",
                        "paragraph-gap:-1mm", "baseline-grid:0mm", "baseline-grid:90mm"):
            with self.subTest(invalid=invalid), self.assertRaises(GSLError):
                project('text a { size:80mm 10mm; content:"Two words"; ' + invalid + '; }').compile(True)

    def test_repeated_header_and_partial_page(self):
        table = 'table t { size:90mm 45mm; rows-per-page:2; rows:"Site|\nA|1\n|2\nB|3"; '
        doc = project(table + 'merge-cells:"1 1 1 2; 2 1 2 1"; }').compile(True)
        a, b = [p.layers[0].nodes[0] for p in doc.pages]
        self.assertEqual([a.h_mm, b.h_mm], [45, 30])
        self.assertEqual([a.children[0].w_mm, b.children[0].w_mm], [90, 90])
        self.assertEqual(a.children[2].h_mm, 30)
        self.assertEqual(b.children[-1].cell, (2, 2, 1, 1))
        for wrong in ("1 1 2 1", "2 1 1 2", "3 1 2 1", "1 1 1 3", "1 1 1 2;1 1 1 2", "0 1 2 1"):
            with self.subTest(wrong=wrong), self.assertRaises(GSLError):
                project(table + f'merge-cells:"{wrong}"; }}').compile(True)

    def test_spread_exports(self):
        book = GSLProject.open(BOOK)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "proof.svg"
            for page in (1, 2):
                book.export_svg(path, page_index=page, facing=True)
                svg = ET.parse(path).getroot()
                self.assertEqual(svg.get("width"), "260.0000mm")
                ids = [n.get("id") for n in svg.iter() if n.get("id")]
                self.assertEqual(len(ids), len(set(ids)))
                self.assertIn("right-survey", ids)
            book.export_svg(path, page_index=0, facing=True)
            self.assertEqual(ET.parse(path).getroot().get("width"), "130.0000mm")
            epub = book.export_epub(path.with_suffix(".epub"), language="en", facing=True)
            with ZipFile(epub) as archive:
                opf = archive.read("book/package.opf")
                self.assertEqual(re.findall(b"page-spread-([a-z]+)", opf), [b"right", b"left", b"right"])

    def test_tagged_structure(self):
        book = GSLProject.open(BOOK)
        with tempfile.TemporaryDirectory() as tmp:
            pdf = book.export_pdf(Path(tmp)/"proof.pdf", tagged=True, facing=True, language="en-GB", title="Survey")
            reader = PdfReader(pdf)
            root = reader.trailer["/Root"]
            self.assertEqual(reader.metadata.title, "Survey")
            self.assertEqual(reader.page_layout, "/TwoPageRight")
            self.assertEqual(root["/Lang"], "en-GB")
            self.assertTrue(root["/MarkInfo"]["/Marked"])
            tree = root["/StructTreeRoot"]
            nums = tree["/ParentTree"]["/Nums"]
            parents = dict(zip(nums[::2], nums[1::2]))
            for i, page in enumerate(reader.pages):
                self.assertEqual(page["/StructParents"], i)
                data = page.get_contents().get_data()
                self.assertEqual(data.count(b" BDC") + data.count(b" BMC"), data.count(b"EMC"))
                self.assertEqual([int(x) for x in re.findall(rb"/MCID (\d+)", data)], list(range(len(parents[i]))))
                for j, ref in enumerate(parents[i]):
                    self.assertEqual(ref.get_object()["/K"][0], j)
            self.assertEqual(parents[0][0].get_object()["/S"], "/H1")
            link = reader.pages[0]["/Annots"][0].get_object()
            self.assertEqual(parents[link["/StructParent"]].get_object()["/S"], "/Link")
            self.assertEqual(parents[1][1].get_object()["/Alt"], "A round tidal pool")
            self.assertIn("As the tide falls", parents[1][2].get_object()["/ActualText"])
            self.assertEqual(parents[2][2].get_object()["/A"]["/ColSpan"], 2)
            self.assertEqual(parents[2][3].get_object()["/A"]["/RowSpan"], 2)
            restored = GIRDocument.from_json(book.gir.to_json())
            self.assertEqual(restored.pages[1].layers[0].nodes[1].alt, "A round tidal pool")

    def test_tagged_failure_preserves_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "book.pdf"
            out.write_bytes(b"original")
            for kwargs in ({}, {"language": "en", "validator": "missing"}):
                with self.assertRaises(GSLError):
                    GSLProject.open(BOOK).export_pdf(out, tagged=True, **kwargs)
                self.assertEqual(out.read_bytes(), b"original")
            with self.assertRaises(GSLError):
                project('qrcode qr { size:30mm 30mm; data:"Hello"; }').export_pdf(out, tagged=True, language="en")
            self.assertEqual(out.read_bytes(), b"original")
