"""Fixed-frame paragraph composition and table spans in millimetres."""
from dataclasses import replace
from functools import lru_cache
import math
import re

from .ast_nodes import IdentValue, StringValue
from .publishing import line_mm, reject
from .path_wrap import PathBands
from .typography import is_rtl, layout, visual_words


def merges(node, declaration, rows, limit):
    if not declaration:
        return {}
    if (len(declaration.values) != 1 or not isinstance(declaration.values[0], StringValue)
            or limit < 1 or any(len(row) != len(rows[0]) for row in rows)
            or len(rows) * len(rows[0]) > 50000):
        reject(node, "Merged cells require a quoted span list and rectangular table with body rows")
    spans = {}
    for spec in declaration.values[0].value.split(";"):
        parts = spec.split()
        if len(parts) != 4 or not all(re.fullmatch("[1-9][0-9]{0,5}", p) for p in parts):
            reject(node, "Expected row column row-span column-span")
        row, col, rs, cs = map(int, parts)
        row -= 1
        col -= 1
        if (rs * cs == 1 or row + rs > len(rows) or col + cs > len(rows[0])
                or (row - 1) // limit != (row + rs - 2) // limit):
            reject(node, "Merge exceeds table, header or page bounds")
        for r in range(row, row + rs):
            for c in range(col, col + cs):
                anchor = (r, c) == (row, col)
                if (r, c) in spans or (not anchor and rows[r][c]):
                    reject(node, "Overlapping merge or nonempty covered cell")
                spans[r, c] = (rs, cs) if anchor else (0, 0)
    return spans


def interval(frame, shape, y, height, gap, offset=0., width=None):
    """Choose the wider continuous interval clear of the entire line band."""
    width = frame.w_mm if width is None else width
    if isinstance(shape, PathBands):
        return shape.interval(y, height, gap, offset, width)
    if shape is None:
        return 0., width
    if shape.kind == "circle":
        x, cy = shape.x_mm, shape.y_mm
        rx = ry = shape.radius_mm
    else:
        rx, ry = shape.w_mm / 2, shape.h_mm / 2
        x, cy = shape.x_mm + rx, shape.y_mm + ry
    if min(rx, ry) <= 0:
        reject(frame, "Empty wrap shape")
    cy -= frame.y_mm
    x -= frame.x_mm
    if frame.writing_mode in ("vertical-rl", "vertical-lr"):
        x, cy, rx, ry = cy, x, ry, rx
    x -= offset
    distance = max(0., y - cy - gap, cy - y - height - gap)
    if distance >= ry:
        return 0., width
    if shape.kind in ("circle", "ellipse"):
        rx *= math.sqrt(1 - (distance / ry) ** 2)
    left = min(width, x - rx - gap)
    right = max(0., x + rx + gap)
    return (0., left) if left >= width - right else (right, width - right)


def length(compiler, node, fields, name, default=0.):
    if name not in fields:
        return default
    values = fields[name].values
    if len(values) != 1:
        reject(node, f"Expected one length for {name}")
    value = compiler.eval_length_mm(values[0], node.id)
    if not math.isfinite(value) or value < 0:
        reject(node, f"Expected nonnegative {name}")
    return value


def _locale(tag, frame):
    name = (tag or "en-US").lower()
    primary = name.split("-")[0]
    if primary == "en":
        return "en_GB" if name.split("-")[1:2] == ["gb"] else "en_US"
    if primary not in {"es", "fr", "it", "hi", "bn"}:
        reject(frame, f"No automatic hyphenation dictionary for {tag}")
    return primary


@lru_cache(maxsize=7)
def _dictionary(locale):
    from pathlib import Path
    import pyphen
    path = Path(__file__).with_name("resources") / f"hyph_{locale}.dic"
    return pyphen.Pyphen(filename=path, left=2, right=3 if locale.startswith("en_") else 2)


def _hyphenate(word, locale="en_US"):
    import string
    stem = word.strip(string.punctuation + "«»“”‘’…。।")
    if (4 <= len(stem) <= 128 and len(stem.lower()) == len(stem)
            and all(c.isalpha() or "\u0900" <= c <= "\u09ff" for c in stem)):
        return word.replace(stem, _dictionary(locale).inserted(stem, hyphen="\u00ad"), 1)
    return word


def exclusion(frame, compiler, fields, siblings):
    shape = None
    if "wrap-around" in fields:
        values = fields["wrap-around"].values
        if len(values) == 1 and isinstance(values[0], IdentValue):
            shape = siblings.get(values[0].name)
        if not shape or shape.kind not in ("circle", "ellipse", "rect", "image", "path") or shape.rotate_deg:
            reject(frame, "Expected an unrotated sibling circle, ellipse, rectangle, path or image")
        if shape.kind == "path":
            try:
                shape = PathBands(shape, frame)
            except (ArithmeticError, ValueError, IndexError, TypeError) as exc:
                reject(frame, f"Invalid wrap path: {exc}")
    elif "wrap-gap" in fields:
        reject(frame, "wrap-gap needs wrap-around")
    gap = length(compiler, frame, fields, "wrap-gap")
    return shape, gap


def compose(frame, compiler, fields, siblings):
    if (frame.kind != "text" or frame.w_mm <= 0 or frame.h_mm <= 0 or frame.rotate_deg
            or frame.href or frame.link_page or frame.line_links or frame.bookmark_level
            or {"next-frame", "paginate", "auto-height", "columns", "page-number"} & fields.keys()):
        reject(frame, "Paragraph composition needs a plain, fixed, unrotated text frame")
    shape, gap = exclusion(frame, compiler, fields, siblings)
    indent = length(compiler, frame, fields, "first-line-indent")
    hanging = length(compiler, frame, fields, "hanging-indent")
    paragraph = length(compiler, frame, fields, "paragraph-gap")
    step = length(compiler, frame, fields, "baseline-grid", line_mm(frame))
    em = frame.font_size_pt * 25.4 / 72
    if step < em or step <= 0 or max(indent, hanging) >= frame.w_mm:
        reject(frame, "Baseline interval must fit one em and indent must fit the frame")
    if "baseline-grid" in fields:
        paragraph = math.ceil(paragraph / step - 1e-9) * step

    @lru_cache(maxsize=4096)
    def width(word):
        return layout(frame, word)[1].get_size()[0] * em / 131072

    from .layout import keyword
    automatic = keyword(fields, "hyphens", "manual", ("manual", "auto")) == "auto"
    locale = _locale(frame.language, frame) if automatic else None
    space = width(" ")
    children = []
    y = 0.
    for para in frame.content.split("\n"):
        rtl = is_rtl(frame.direction, para)
        words = [_hyphenate(w, locale) for w in para.split()] if automatic else para.split()
        start = 0
        if not words:
            y += step
        while start < len(words):
            if y + step > frame.h_mm + 1e-7 or y / step > 50000:
                reject(frame, "Composed text exceeds its frame or fragment limit")
            x, available = interval(frame, shape, y, step, gap)
            inset = hanging if start else indent
            if not rtl:
                x += inset
            available -= inset
            end = start
            used = 0.
            while end < len(words):
                word = words[end]
                clean = word.replace("\u00ad", "")
                before = space if end > start else 0.
                advance = width(clean) + before
                if used + advance > available + 1e-7:
                    # The last discretionary break that fits consumes this line.
                    for position in reversed([i for i, c in enumerate(word) if c == "\u00ad"]):
                        prefix = word[:position].replace("\u00ad", "") + "-"
                        suffix = word[position+1:]
                        if prefix != "-" and suffix and used + before + width(prefix) <= available:
                            words[end:end+1] = [prefix, suffix]
                            used += before + width(prefix)
                            end += 1
                            break
                    break
                words[end] = clean
                used += advance
                end += 1
            if end == start:
                if available >= frame.w_mm - inset - 1e-7:
                    reject(frame, "Word wider than the text frame")
                y += step
                continue
            justify = frame.text_align == "justify" and end < len(words) and end - start > 1
            extra = (available - used) / (end - start - 1) if justify else 0.
            shift = {"center": .5, "right": 1, "start": rtl, "justify": rtl and not justify, "end": not rtl}
            x += (available - used) * shift.get(frame.text_align, 0)
            runs = words[start:end] if justify else [" ".join(words[start:end])]
            positions = [x] * len(runs)
            if justify:
                for index in visual_words(frame, runs, rtl):
                    positions[index] = x
                    x += width(runs[index]) + extra + space
            for x, word in zip(positions, runs):
                if len(children) >= 50000:
                    reject(frame, "Too many paragraph fragments")
                w = width(word) if justify else used
                child = replace(frame, id=f"{frame.id}__run{len(children)+1}", x_mm=x, y_mm=y,
                                w_mm=w, h_mm=step, content=word, wrapped_lines=[word],
                                direction="rtl" if rtl else "ltr", text_align="left", line_height=step / em, opacity=1., blend="normal",
                                overflowed=False, overflow="visible", children=[], reading_order=None)
                children.append(child)
            start = end
            y += step
        if y > frame.h_mm + 1e-7:
            reject(frame, "Paragraph exceeds its frame")
        y += paragraph
    frame.kind = "group"
    frame.reading_text = frame.content.replace("\u00ad", "")
    frame.children = children
    frame.fill = None
    frame.overflowed = False


def compose_pages(pages, compiler, doc, document):
    offset = length(compiler, document, doc, "binding-offset")

    def visit(nodes):
        siblings = {n.id: n for n in nodes}
        for n in nodes:
            if n.inline_direction:
                continue
            fields = compiler.layout_fields.get(id(n), {})
            if n.kind == "text" and "fit-text" in fields:
                from .text_layout import fit_text
                fit_text(n, fields["fit-text"])
            elif ({"hyphens", "hanging-indent", "first-line-indent", "baseline-grid", "paragraph-gap", "wrap-around", "wrap-gap"}
                    & fields.keys() or n.text_align == "justify"):
                compose(n, compiler, fields, siblings)
            elif n.children:
                visit(n.children)

    for i, page in enumerate(pages):
        for layer in page.layers:
            visit(layer.nodes)
            if offset:
                for n in layer.nodes:
                    n.x_mm += -offset if i % 2 else offset
                    if n.kind == "line":
                        n.to_x_mm += -offset if i % 2 else offset
