"""Optional browser regression test. Build gsl-cli and install Playwright and Chromium first."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from PIL import Image
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = """@version 0.8;
.body { fill: #125c54; }
document art {
  size: 120mm 100mm;
  page sheet {
    layer shapes {
      rect a {at:10mm 10mm;size:10mm 10mm;fill:#ffff00;}
      rect b {at:35mm 18mm;size:10mm 10mm;fill:#ff0000;}
      rect c {at:90mm 15mm;size:10mm 10mm;fill:#00ff00;}
    }
    layer words {
      text faint {at:5mm 32mm;size:90mm 8mm;fill:#cccccc;content:"Pale text";}
      circle obstacle {at:65mm 47mm;radius:3mm;fill:#abcdef;}
      text story {at:5mm 44mm;size:70mm 8mm;content:"A long story that should wrap across a couple of lines and flow to the next text frame.";}
      text next {at:5mm 60mm;size:80mm 30mm;content:"";}
    }
  }
}
"""


def exercise_masters(page):
    editor = page.locator("#editor")
    mode = page.locator("#editMaster")
    dialog = page.locator("#studioOptions")
    page.select_option("#templateSelect", "Masters")
    page.locator("#canvasFrame #morning__band").wait_for()
    page.select_option("#objectList", "morning__band")
    expect(page.locator("#objectX")).to_be_disabled()
    mode.click()
    expect(mode).to_have_attribute("aria-pressed", "true")
    page.select_option("#objectList", "dawn")
    expect(page.locator("#objectX")).to_be_disabled()
    page.select_option("#objectList", "morning__band")
    page.fill("#objectX", "12")
    page.click("#moveObject")
    expect(page.locator("#canvasFrame #morning__band")).to_have_attribute("x", "12")
    expect(mode).to_have_attribute("aria-pressed", "true")
    page.click("#newRect")
    page.locator("#canvasFrame #morning__rect_1").wait_for()
    mode.click()
    expect(mode).to_have_attribute("aria-pressed", "false")
    page.select_option("#artPage", "1")
    expect(page.locator("#canvasFrame #evening__band")).to_have_attribute("x", "12")
    page.locator("#canvasFrame #evening__rect_1").wait_for()
    page.click("#masterPagesButton")
    page.select_option('[name="masterAction"]', "Remove assignment")
    dialog.locator(".primary").click()
    expect(dialog).not_to_be_visible()
    expect(page.locator("#canvasFrame #evening__band")).to_have_count(0)
    assert editor.input_value().count("master: stationery;") == 1
    page.click("#masterPagesButton")
    page.select_option('[name="masterAction"]', "Assign")
    dialog.locator(".primary").click()
    page.locator("#canvasFrame #evening__band").wait_for()
    page.select_option("#templateSelect", "Styles")
    page.locator("#canvasFrame #caption").wait_for()
    source = editor.input_value()
    page.select_option("#objectList", "caption")
    page.click("#masterPagesButton")
    page.select_option('[name="masterAction"]', "Create from selection")
    page.fill('[name="newMaster"]', "branding")
    dialog.locator(".primary").click()
    expect(dialog).not_to_be_visible()
    result = editor.input_value()
    assert result.count("text caption {") == 1
    assert result.index("@master branding") < result.index("text caption {") < result.index("document styles")
    assert "master: branding;" in result
    page.click("#btnUndo")
    expect(editor).to_have_value(source)
    page.reload()
    page.wait_for_selector("#objectPanel")


def exercise_styles(page):
    editor = page.locator("#editor")
    dialog = page.locator("#studioOptions")

    def field(name):
        return dialog.locator(f'[name="{name}"]')

    def styles(mode):
        page.click("#sharedStyles")
        field("styleMode").select_option(mode)

    def apply():
        dialog.locator(".primary").click()
        expect(dialog).not_to_be_visible(timeout=10000)

    page.select_option("#templateSelect", "Styles")
    page.locator("#canvasFrame #caption").wait_for()
    page.select_option("#objectList", "caption")
    styles("Apply class")
    field("styleClass").select_option("accent")
    expect(page.locator("#styleInfo")).to_contain_text("fill")
    dialog.locator("summary").click()
    expect(dialog.locator("dl")).to_contain_text("#095694 — Local")
    field("styleLocal").select_option("Clear matching overrides")
    apply()
    expect(page.locator("#canvasFrame #caption")).to_have_attribute("fill", "#125c54")
    assert "fill: #095694;" not in editor.input_value()
    styles("Edit rule")
    field("styleRule").select_option(index=4)
    expect(field("font-size")).to_have_value("22")
    field("font-size").fill("19")
    field("fill").fill("#6348af")
    apply()
    source = editor.input_value()
    assert ".title { font-size: 20pt; }" in source
    assert ".title { fill: #6348af; font-size: 19pt; }" in source
    expect(page.locator("#canvasFrame #book")).to_have_attribute("fill", "#6348af")
    expect(page.locator("#canvasFrame #chapter")).to_have_attribute("fill", "#6348af")
    page.select_option("#objectList", "book")
    styles("Remove class")
    field("styleClass").select_option("title")
    apply()
    assert 'class: "accent";' in editor.input_value()
    expect(page.locator("#canvasFrame #book")).to_have_attribute("fill", "#125c54")
    shared = """@version 0.8;
.body { fill: #125c54; // 海
 font-size: calc(10pt + 2pt); }
document demo {
  size: 102mm 60mm;
  page a { text first {class: body; at:10mm 10mm; size:80mm 12mm;content:"Title";} }
  page b { text second {class: body; at:10mm 10mm; size:80mm 12mm;content:"Title";} }
}
"""
    editor.fill(shared)
    page.locator("#canvasFrame #first").wait_for()
    page.select_option("#objectList", "first")
    styles("Edit rule")
    expect(field("font-size")).to_be_disabled()
    page.fill("#pick-fill", "#594387")
    apply()
    expect(editor).to_have_value(shared.replace("#125c54", "#594387"))
    page.select_option("#artPage", "1")
    expect(page.locator("#canvasFrame #second")).to_have_attribute("fill", "#594387")
    page.reload()
    page.wait_for_selector("#objectPanel")
    page.select_option("#objectList", "a")
    page.click("#selectMore")
    page.select_option("#objectList", "b")
    styles("New class")
    expect(field("fill")).to_have_value("#ffff00")
    field("styleName").fill("body")
    dialog.locator(".primary").click()
    expect(dialog.locator("output")).to_contain_text("already exists")
    field("styleName").fill("sun")
    field("fill").fill("#feaf21")
    field("styleLocal").select_option("Clear matching overrides")
    apply()
    for name in ["a", "b"]:
        expect(page.locator("#canvasFrame #" + name)).to_have_attribute("fill", "#feaf21")
    source = editor.input_value()
    assert source.count('class: "sun";') == 2
    assert '.sun { fill: #feaf21; }' in source
    page.click("#btnUndo")
    expect(editor).to_have_value(ART)
    page.reload()
    page.wait_for_selector("#objectPanel")


def exercise_pages(page):
    editor = page.locator("#editor")
    browse = page.locator("#browsePages")
    gallery = page.locator("#pageBrowser")
    cards = page.locator("#pageImages button")
    expect(browse).to_be_hidden()
    page.select_option("#templateSelect", "Spreads")
    expect(browse).to_be_visible(timeout=15000)
    source = editor.input_value()
    browse.click()
    expect(cards).to_have_count(3, timeout=15000)
    expect(cards.first).to_have_attribute("aria-current", "page")
    expect(cards.nth(1)).to_contain_text("2 · left")
    page.wait_for_function("""() => [...document.querySelectorAll('#pageImages img')]
                           .every(i => i.naturalWidth > 0 && i.naturalHeight > 0)""")
    page.click("#pagePairs")
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text("cover")
    expect(page.locator("#prevPages")).to_be_disabled()
    page.keyboard.press("PageDown")
    expect(cards).to_have_count(2)
    expect(cards.first).to_be_focused()
    expect(page.locator("#nextPages")).to_be_disabled()
    page.keyboard.press("ArrowRight")
    expect(cards.last).to_be_focused()
    page.keyboard.press("Enter")
    expect(gallery).not_to_be_visible()
    expect(page.locator("#artPage")).to_have_value("2")
    page.locator("#canvasFrame #counts").wait_for()
    expect(editor).to_have_value(source)
    browse.click()
    expect(cards.last).to_have_attribute("aria-current", "page")
    page.click("#pageGrid")
    expect(cards).to_have_count(3)
    page.keyboard.press("Escape")
    expect(page.locator("#artPage")).to_have_value("2")

    page.select_option("#templateSelect", "Fieldnotes")
    page.locator("#canvasFrame #ebb__2").wait_for()
    browse.click()
    expect(cards.last).to_contain_text("Generated")
    cards.last.click()
    page.locator("#canvasFrame #notes__p2").wait_for()
    expect(page.locator("#newText")).to_be_disabled()

    # Check both window boundaries and jumping directly to an overflow on another page.
    many = "".join(f'page p{i} {{rect mark{i} {{size:10mm 10mm;}}}}' for i in range(1, 9))
    tiny = 'page final {text tiny {size:30mm 2mm; content:"Too tall"; overflow:clip;}}'
    editor.fill('@version 0.8; document many {size:60mm 60mm;' + many + tiny + '}')
    page.locator("#canvasFrame #mark2").wait_for()
    warnings = page.locator("#overflowFrames")
    expect(warnings).to_be_visible()
    browse.click()
    expect(cards).to_have_count(8)
    page.keyboard.press("End")
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text("1 overflow")
    page.keyboard.press("Home")
    expect(cards).to_have_count(8)
    page.keyboard.press("Escape")
    warnings.select_option(label="Page 9 · tiny")
    expect(page.locator("#objectList")).to_have_value("tiny")
    expect(page.locator("#artPage")).to_have_value("8")
    editor.fill(editor.input_value().replace("30mm 2mm", "30mm 12mm"))
    expect(warnings).to_be_hidden()
    page.locator("#canvasFrame #tiny").wait_for()
    expect(page.locator("#objectPanel")).to_be_visible()
    expect(warnings).to_be_hidden()
    page.reload()
    page.wait_for_selector("#objectPanel")


def exercise_nodes(page):
    editor = page.locator("#editor")
    source = ART.replace('rect a {', 'path curve {at:12mm 10mm; d:"M0 10 c5 -8 15 -8 20 0 q10 10 20 0 Z"; fill:#218679;}\n      rect a {')
    editor.fill(source)
    curve = page.locator("#canvasFrame #curve")
    curve.wait_for()
    page.select_option("#objectList", "curve")
    page.click("#editNodes")
    overlay = page.locator("#canvasFrame .pathOverlay")
    expect(overlay.locator("rect")).to_have_count(3)
    expect(overlay.locator("circle")).to_have_count(3)
    expect(overlay.locator("line")).to_have_count(4)
    page.select_option("#zoom", "2")
    page.select_option("#snapStep", "1")
    handle = overlay.locator("circle").first

    assert handle.evaluate("""el => {
      const path = document.querySelector("#canvasFrame #curve");
      const start = path.getPointAtLength(0).matrixTransform(path.getScreenCTM());
      const anchor = el.parentNode.querySelector("rect").getScreenCTM();
      return Math.hypot(start.x - anchor.e, start.y - anchor.f) < 0.01;
    }""")

    def drag():
        handle.scroll_into_view_if_needed()
        x, y, dx, dy = handle.evaluate("""el => {
          const m = el.getScreenCTM();
          return [m.e, m.f, 3 * m.a, 4 * m.d];
        }""")
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + dx, y + dy, steps=4)
        expect(curve).to_have_attribute("d", "M 0 10 C 8 6 15 2 20 10 Q 30 20 40 10 Z")

    drag()
    page.keyboard.press("Escape")
    page.mouse.up()
    expect(editor).to_have_value(source)
    expect(curve).to_have_attribute("d", "M0 10 c5 -8 15 -8 20 0 q10 10 20 0 Z")
    drag()
    page.mouse.up()
    expect(editor).not_to_have_value(source)
    edited = editor.input_value()
    assert edited == source.replace("M0 10 c5 -8 15 -8 20 0 q10 10 20 0 Z", "M 0 10 C 8 6 15 2 20 10 Q 30 20 40 10 Z")
    expect(overlay.locator("circle").first).to_be_focused()
    overlay.locator("rect").nth(1).press("ArrowRight")
    moved = edited.replace("15 2 20 10", "16 2 21 10")
    expect(editor).to_have_value(moved)
    expect(overlay.locator("rect").nth(1)).to_be_focused()
    page.keyboard.press("Insert")
    split = moved.replace("C 8 6 16 2 21 10", "C 4 8 8 6 11.625 5.5 C 15.25 5 18.5 6 21 10")
    expect(editor).to_have_value(split)
    expect(overlay.locator("rect")).to_have_count(4)
    page.click("#btnUndo")
    expect(editor).to_have_value(moved)
    page.click("#btnUndo")
    expect(editor).to_have_value(edited)
    page.click("#btnUndo")
    expect(editor).to_have_value(source)
    page.select_option("#templateSelect", "Harbour")
    word = page.locator("#canvasFrame #english__2")
    word.wait_for()
    before = word.get_attribute("d")
    page.select_option("#objectList", "sails")
    if page.locator("#editNodes").get_attribute("aria-pressed") == "false":
        page.click("#editNodes")
    # Extend the second sail towards the first line of body text.
    overlay.locator("rect").nth(3).press("Shift+ArrowUp")
    expect(word).not_to_have_attribute("d", before)
    assert "M 18 -5 L 26 23" in editor.input_value()
    page.select_option("#editAction", "Lock / unlock")
    expect(page.locator("#editNodes")).to_be_disabled()
    expect(overlay).to_have_count(0)
    page.reload()
    page.wait_for_selector("#objectPanel")


def exercise_ranges(page):
    editor = page.locator("#editor")
    area = page.locator('[name="storyRange"]')
    sample = page.locator("#rangeSample")

    def select(start, end, text):
        area.evaluate("(el, pair) => el.setSelectionRange(...pair)", [start, end])
        expect(sample).to_have_text(text)

    def apply():
        page.click("#studioOptions .primary")
        expect(page.locator("#studioOptions")).not_to_be_visible(timeout=5000)

    original = editor.input_value()
    page.select_option("#objectList", "story")
    page.click("#editRange")
    select(2, 6, "long")
    page.select_option('[name="weight"]', "700")
    page.fill('[name="ink"]', "#126075")
    expect(sample.locator("span")).to_have_css("font-weight", "700")
    apply()
    assert 'content: "long";' in editor.input_value()
    assert 'fill: #126075;' in editor.input_value()

    styled = editor.input_value()
    page.click("#btnUndo")
    expect(editor).to_have_value(original)
    page.click("#btnRedo")
    expect(editor).to_have_value(styled)
    page.locator("#canvasFrame #run_2__1").wait_for()
    editor.fill(styled.replace('content: "long"', 'content: "lo\u0301ng"').replace("#126075", "#126076"))
    page.locator('#canvasFrame [fill="#126076"]').first.wait_for(state="attached")
    page.select_option("#objectList", "story")
    page.click("#editRange")
    select(2, 4, "lo")
    page.fill('[name="points"]', "14")
    page.click("#studioOptions .primary")
    expect(page.locator("#studioOptions output")).to_contain_text("complete characters")
    page.keyboard.press("Escape")

    page.select_option("#templateSelect", "Context")
    page.locator("#canvasFrame #middle__1").wait_for()
    page.locator("#canvasFrame #welcome").dblclick()
    expect(area).to_have_value("مرحبا")
    select(1, 4, "رحب")
    page.fill('[name="replacement"]', "test")
    page.click("#studioOptions .primary")
    expect(page.locator("#studioOptions output")).to_contain_text("one span")
    page.fill('[name="replacement"]', "")
    page.select_option('[name="weight"]', "600")
    apply()
    assert editor.input_value().count("font-weight: 600;") == 2
    assert 'content: "م"' in editor.input_value()

    page.select_option("#templateSelect", "Fieldnotes")
    page.locator("#canvasFrame #ebb__2").wait_for()
    page.select_option("#objectList", "story")
    page.click("#editRange")
    text = area.input_value()
    assert "[1]" not in text
    pos = text.index("tide")
    select(pos, pos + 4, "tide")
    page.fill('[name="replacement"]', "water")
    page.fill('[name="locale"]', "en-GB")
    apply()
    source = editor.input_value()
    assert source.count("Measured at the north pier.") == 1
    assert 'content: "water"' in source and 'language: "en-GB"' in source
    assert source.index(" at 06:14") < source.index("Measured at the north pier.")
    page.click("#editRange")
    pos = area.input_value().index("06:14")
    select(pos, pos + 5, "06:14")
    page.select_option('[name="weight"]', "700")
    apply()
    source = editor.input_value()
    assert source.count("Measured at the north pier.") == 1
    assert 'content: "06:14"; footnote: "Measured at the north pier."' in source
    page.reload()
    page.wait_for_selector("#objectPanel")


def exercise(page):
    editor = page.locator("#editor")

    def change(fn):
        old = editor.input_value()
        fn()
        expect(editor).not_to_have_value(old, timeout=20000)
        expect(page.locator("#objectPanel")).to_be_visible(timeout=20000)

    def menu(name, command):
        change(lambda: page.select_option("#" + name, command))

    def save():
        change(lambda: page.click("#studioOptions .primary"))

    page.click("#accessibility")
    page.locator("#accessReview button", has_text="faint — Contrast 1.61").click()
    expect(page.locator("#objectList")).to_have_value("faint")
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text="Fix faint contrast").click()
    save()
    assert "fill:#000000" in editor.input_value()
    page.click("#accessibility")
    expect(page.locator("#accessReview button", has_text="faint — Contrast")).to_have_count(0)
    page.keyboard.press("Escape")
    page.select_option("#objectList", "a")
    for name in ("b", "c"):
        page.click("#selectMore")
        page.select_option("#objectList", name)
    menu("arrange", "Space X")
    assert "at:50mm 18mm" in editor.input_value()
    menu("arrange", "Top")
    for action in ("Group", "Ungroup", "Duplicate", "Delete"):
        menu("editAction", action)
    page.select_option("#objectList", "a")
    for action in ("Forward", "Backward", "Lock / unlock"):
        menu("editAction", action)
    expect(page.locator("#objectX")).to_be_disabled()
    menu("editAction", "Lock / unlock")
    menu("editAction", "Hide / show")
    expect(page.locator("#canvasFrame #a")).to_have_count(0)
    menu("editAction", "Hide / show")
    page.click("#properties")
    page.select_option('[name="paint"]', "Linear")
    save()
    assert "linear-gradient" in editor.input_value()
    page.select_option("#objectList", "story")
    page.click("#properties")
    page.fill('[name="classes"]', "body")
    page.select_option('[name="mode"]', "Linked")
    page.select_option('[name="next"]', "next")
    save()
    assert "next-frame: next;" in editor.input_value()
    assert 'class: "body";' in editor.input_value()
    page.click("#properties")
    page.select_option('[name="mode"]', "Automatic")
    save()
    assert "paginate: true;" in editor.input_value()
    for kind in ("circle", "line", "ellipse"):
        menu("addShape", kind)
    page.select_option("#addShape", "path")
    save()
    menu("layerAction", "Forward")
    menu("layerAction", "Hide / show")
    menu("layerAction", "Hide / show")
    page.reload()
    page.wait_for_selector("#objectPanel")
    page.locator("#canvasFrame #story").dblclick()
    page.fill("#inlineText", "Sample text")
    change(lambda: page.press("#inlineText", "Enter"))
    assert 'content:"Sample text"' in editor.input_value()
    page.select_option("#objectList", "story")
    page.click("#properties")
    page.select_option('[name="shape"]', "obstacle")
    page.select_option('[name="direction"]', "rtl")
    page.select_option('[name="language"]', "fr")
    page.select_option('[name="hyphens"]', "auto")
    page.select_option('[name="alignment"]', "justify")
    page.fill('[name="baseline-grid"]', "6mm")
    page.fill('[name="wrap-gap"]', "2mm")
    save()
    assert "direction: rtl;" in editor.input_value()
    assert 'language: "fr";' in editor.input_value()
    assert "hyphens: auto;" in editor.input_value()
    assert "wrap-around: obstacle;" in editor.input_value()
    page.locator("#canvasFrame #story__run1").wait_for()
    page.locator("#canvasFrame #story").dblclick()
    expect(page.locator("#inlineText")).to_have_value("Sample text")
    page.press("#inlineText", "Escape")
    page.click("#readingOrder")
    page.select_option("#readingList", "next")
    page.click("#readEarlier")
    save()
    code = editor.input_value()
    assert code.index("text story") < code.index("reading-order: 3;") < code.index("text next") < code.index("reading-order: 2;")
    page.click("#readingOrder")
    assert page.locator("#readingList option").nth(1).get_attribute("value") == "next"
    page.click("#readReset")
    save()
    assert "reading-order" not in editor.input_value()
    page.select_option("#addShape", "image")
    page.fill('[name="src"]', "sample.png")
    save()
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text=" alt").click()
    page.click("#studioOptions .primary")
    expect(page.locator("#studioOptions output")).to_contain_text("Describe")
    page.fill('[name="alt"]', "Red square")
    save()
    page.click("#properties")
    page.fill('[name="alt"]', "Red square")
    page.fill('[name="brightness"]', "1.5")
    page.select_option('[name="crop-anchor"]', "left")
    save()
    assert 'alt: "Red square";' in editor.input_value()
    assert "brightness: 1.5;" in editor.input_value()
    page.select_option("#objectList", "a")
    page.select_option("#editAction", "Copy")
    menu("editAction", "Paste")
    page.check("#rulers")
    page.select_option("#zoom", "4")
    assert page.locator(".ruler").count() > 0
    page.click("#pan")
    box = page.locator("#previewWrap").bounding_box()
    page.mouse.move(box["x"] + 400, box["y"] + 200)
    page.mouse.down()
    page.mouse.move(box["x"] + 100, box["y"] + 100, steps=6)
    page.mouse.up()
    assert page.locator("#previewWrap").evaluate("el=>el.scrollLeft") > 0
    page.click("#pan")
    page.select_option("#addShape", "table")
    save()
    assert "rows-per-page: 3;" in editor.input_value()
    page.click("#properties")
    page.fill('[name="merges"]', "1 1 1 2")
    page.fill('[name="rows"]', "Site |\nCreek | 3")
    page.fill('[name="limit"]', "2")
    save()
    assert 'merge-cells: "1 1 1 2";' in editor.input_value()
    assert "rows-per-page: 2;" in editor.input_value()
    page.click("#properties")
    page.fill('[name="rows"]', " |\nCreek | 3")
    save()
    page.click("#accessibility")
    expect(page.locator("#accessReview button", has_text="table header")).to_be_visible()
    page.keyboard.press("Escape")
    page.select_option("#templateSelect", "Inline")
    page.select_option("#spanEdit", label="arabic / flight")
    expect(page.locator('[name="direction"]')).to_have_value("ltr")
    page.fill('[name="language"]', "en-GB")
    page.fill('[name="font-features"]', "kern=1")
    save()
    assert 'language: "en-GB";' in editor.input_value()
    assert 'font-features: "kern=1";' in editor.input_value()
    page.locator("#canvasFrame #flight__1").wait_for()
    editor.fill(editor.input_value().replace("#125c54", "#cccccc", 1))
    page.locator('#canvasFrame #flight__1[fill="#cccccc"]').wait_for()
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text="Fix flight contrast").click()
    save()
    assert "fill: #000000;" in editor.input_value()
    assert "fill: #125c54;" in editor.input_value()
    page.click("#readingOrder")
    expect(page.locator("#readingList option")).to_have_count(3)
    page.keyboard.press("Escape")
    page.select_option("#templateSelect", "Context")
    page.locator("#canvasFrame #middle__1").wait_for()
    editor.fill(editor.input_value().replace('content: "of"', 'content: "\u2066of"')
                .replace('content: "fice"', 'content: "\u2069fice\u2067"'))
    page.locator('#canvasFrame [aria-label*="\u2067"]').first.wait_for(state="attached")
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text="Fix office bidi").click()
    save()
    assert "\u2067" not in editor.input_value()
    assert "\u2066of" in editor.input_value() and "\u2069fice" in editor.input_value()

    page.select_option("#templateSelect", "Faces")
    page.select_option("#spanEdit", label="welcome / middle")
    expect(page.locator('[name="font-weight"]')).to_have_value("700")
    page.fill('[name="font-weight"]', "400")
    save()
    assert "font-weight: 400;" in editor.input_value()
    editor.fill(editor.input_value().replace('content: "of"', 'content: "\u200b"')
                .replace('content: "fice"', 'content: "\u200e"').replace("#163954", "#172945"))
    page.locator('#canvasFrame #first__0[fill="#172945"]').wait_for()
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text="Fix lead label").click()
    page.fill('[name="content"]', "Office")
    save()
    assert 'content: "Office";' in editor.input_value()

    editor.fill(editor.input_value().replace('content: "Office"', 'content: "Office\u2029\ufe0f\u2029End"')
                .replace("#172945", "#153256"))
    page.locator('#canvasFrame #first__0[fill="#153256"]').wait_for()
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text="Fix lead paragraph 1").click()
    page.fill('[name="content"]', "Middle")
    save()
    assert 'content: "Office\u2029Middle\u2029End";' in editor.input_value()

    page.select_option("#templateSelect", "Accents")
    page.locator("#canvasFrame #first__0").wait_for()
    editor.fill(editor.input_value().replace('span arabic { language: "ar"', 'span arabic { language: "en"')
                .replace("#163954", "#143052"))
    page.locator('#canvasFrame #first__0[fill="#143052"]').wait_for()
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text="Fix arabic language").click()
    expect(page.locator('[name="language"]')).to_have_value("en")
    page.fill('[name="language"]', "ar")
    save()
    assert 'span arabic { language: "ar"' in editor.input_value()
    page.click("#accessibility")
    expect(page.locator("#accessReview .accessFix", has_text="Fix arabic language")).to_have_count(0)
    page.keyboard.press("Escape")

    page.select_option("#templateSelect", "Fieldnotes")
    page.select_option("#spanEdit", label="story / ebb")
    expect(page.locator('[name="footnote"]')).to_have_value("Measured at the north pier.")
    page.fill('[name="footnote"]', "North pier gauge.")
    save()
    assert 'footnote: "North pier gauge.";' in editor.input_value()
    assert "Low tide at 06:14" in editor.input_value()

    page.select_option("#templateSelect", "Harbour")
    page.locator("#canvasFrame #heading__0").wait_for()
    page.select_option("#objectList", "story")
    page.click("#properties")
    expect(page.locator('[name="shape"]')).to_have_value("sails")
    page.fill('[name="wrap-gap"]', "2mm")
    save()
    assert "wrap-gap: 2mm;" in editor.input_value()
    assert "wrap-around: sails;" in editor.input_value()

    page.select_option("#templateSelect", "Dictionaries")
    page.select_option("#spanEdit", label="terms / coast")
    expect(page.locator('[name="hyphens"]')).to_have_value("manual")
    page.select_option('[name="hyphens"]', "auto")
    save()
    assert 'span coast { language: "en"; hyphens: auto;' in editor.input_value()
    page.locator("#canvasFrame #coast__8").wait_for()

    page.select_option("#templateSelect", "Thread")
    page.locator("#canvasFrame #narrow").wait_for()
    editor.fill(editor.input_value().replace('span lead { language: "en"', 'span lead { language: "und"')
                .replace("#19365a", "#183d60"))
    page.locator('#canvasFrame [id^="lead__"][fill="#183d60"]').first.wait_for()
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text="Fix lead language").click()
    page.fill('[name="language"]', "en")
    save()
    assert 'span lead { language: "en"' in editor.input_value()

    page.select_option("#templateSelect", "Columns")
    page.locator("#canvasFrame #arabic__0").wait_for()
    page.select_option("#objectList", "programme")
    page.click("#properties")
    expect(page.locator('[name="columns"]')).to_have_value("2")
    page.fill('[name="column-gap"]', "6mm")
    save()
    assert "column-gap: 6mm;" in editor.input_value()
    assert "widows: 2;" in editor.input_value()

    page.select_option("#templateSelect", "Guide")
    page.locator("#canvasFrame #loop__1").wait_for()
    page.select_option("#objectList", "hours")
    page.click("#properties")
    expect(page.locator('[name="hanging-indent"]')).to_have_value("8mm")
    page.fill('[name="hanging-indent"]', "6mm")
    save()
    assert "hanging-indent: 6mm;" in editor.input_value()
    editor.fill(editor.input_value().replace('content: "Library information"', 'content: "Read more"')
                .replace('link-description: "Library information and seasonal opening hours";', '')
                .replace("#a33c18", "#822511"))
    page.locator('#canvasFrame #loop__1[fill="#822511"]').wait_for()
    page.click("#accessibility")
    page.locator("#accessReview .accessFix", has_text="Fix details link").click()
    page.fill('[name="link-description"]', "Seasonal library hours")
    save()
    assert 'link-description: "Seasonal library hours";' in editor.input_value()
    assert 'content: "Read more"' in editor.input_value()
    assert 'href: "https://example.org/library"' in editor.input_value()
    page.click("#accessibility")
    expect(page.locator("#accessReview .accessFix", has_text="Fix details link")).to_have_count(0)
    page.keyboard.press("Escape")


def main():
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        path = Path(tmp) / "studio.gsl"
        path.write_text(ART)
        Image.new("RGB", (60, 60), "red").save(path.with_name("sample.png"))
        binary = os.environ.get("GSL_CLI", ROOT / "rust-core/target/debug/gsl-cli")
        server = subprocess.Popen([binary, "studio", path, "--port", "0"], stdout=subprocess.PIPE, text=True)
        try:
            url = server.stdout.readline().strip().split()[-1]
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
            page = browser.new_page(viewport={"width": 1600, "height": 1000})
            errors = []
            page.on("pageerror", errors.append)
            page.goto(url)
            exercise_masters(page)
            exercise_styles(page)
            exercise_pages(page)
            exercise_nodes(page)
            exercise_ranges(page)
            exercise(page)
            assert not errors, errors
            assert path.read_text() == ART
            browser.close()
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
