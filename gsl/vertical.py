"""Upright CJK grid. Measure atomic groups in half-em units."""
from dataclasses import replace

import regex

from .ast_nodes import StringValue
from .publishing import reject

_OPEN = "「『（［【〈《〔"
_CLOSE = "」』）］】〉》〕。、！？：；ーぁぃぅぇぉっゃゅょァィゥェォッャュョ"
_UNSUPPORTED = {"columns", "paginate", "next-frame", "wrap-around", "wrap-gap", "footnote",
                "endnote", "href", "hyphens", "baseline-grid", "paragraph-gap", "first-line-indent",
                "hanging-indent", "letter-spacing", "text-justify", "text-wrap", "optical-margin"}


def compose_vertical(frame, runs, compiler, mode):
    em = frame.font_size_pt * 25.4 / 72
    if (frame.content or min(em, frame.w_mm, frame.h_mm) <= 0 or frame.text_align != "start"
            or _UNSUPPORTED & compiler.layout_fields[id(frame)].keys() or frame.direction == "rtl"):
        reject(frame, "Use a fixed, start-aligned vertical frame without horizontal flow options")
    units = []
    count = 0
    annotated = False
    for run in runs:
        fields = compiler.layout_fields[id(run)]
        if (abs(run.font_size_pt - frame.font_size_pt) > 1e-7 or run.direction == "rtl"
                or _UNSUPPORTED & fields.keys() or not run.content):
            reject(run, "Use nonempty upright spans at the frame font size")
        base = regex.findall(r"\X", run.content)
        count += len(base)
        if "ruby" in fields:
            values = fields["ruby"].values
            if (len(values) != 1 or not isinstance(values[0], StringValue)
                    or not values[0].value.strip() or any(c.isspace() for c in run.content + values[0].value)):
                reject(run, "Use one quoted ruby reading and base without whitespace")
            reading = regex.findall(r"\X", values[0].value)
            count += len(reading)
            units.append((run, base, reading, max(2 * len(base), len(reading))))
            annotated = True
        else:
            units.extend((run, [g], [], 2) for g in base)
        if count > 10000:
            reject(frame, "Too many vertical glyphs")

    width = em * (1.6 if annotated else 1)
    step = max(width, em * frame.line_height)
    start = column = 0
    children = []
    pending = ""
    paragraph = True
    while start < len(units):
        if column * step + width > frame.w_mm + 1e-8:
            reject(frame, "Vertical text exceeds frame width")
        x = frame.w_mm - width - column * step if mode == "vertical-rl" else column * step
        end = start
        used = 0
        while end < len(units) and units[end][1][0] not in ("\n", "\r\n", "\u2028"):
            used += units[end][3]
            if used * em / 2 > frame.h_mm + 1e-8:
                while end > start and (units[end][1][0][0] in _CLOSE or units[end-1][1][-1][0] in _OPEN):
                    end -= 1
                if end == start:
                    reject(frame, "Vertical group or punctuation exceeds frame height")
                break
            end += 1
        y = 0
        for run, base, reading, cells in units[start:end]:
            height = cells * em / 2
            for role, glyphs, size, left in (("RB", base, em, x), ("RT", reading, em / 2, x + 1.1 * em)):
                top = y + (height - len(glyphs) * size) / 2
                for i, glyph in enumerate(glyphs):
                    pending += glyph
                    if glyph.isspace():
                        continue
                    part = replace(run, id=f"{run.id}__{len(children)}", content=glyph,
                                   x_mm=left, y_mm=top + i * size, w_mm=size, h_mm=size,
                                   font_size_pt=size * 72 / 25.4, line_height=1, text_align="center",
                                   font_features=(run.font_features + ",vert=1,vrt2=1").strip(","),
                                   direction="ltr", paragraph_direction="ltr" if paragraph else None,
                                   reading_text=pending, children=[], ruby_id=run.id if reading else None,
                                   ruby_role=role if reading else None)
                    compiler._layout_text_node(part)
                    children.append(part)
                    pending = ""
                    paragraph = False
            y += height
        start = end
        if start < len(units) and units[start][1][0] in ("\n", "\r\n", "\u2028"):
            pending += units[start][1][0]
            paragraph = True
            start += 1
        column += 1
    if not children:
        reject(frame, "Vertical text needs visible content")
    children[-1].reading_text += pending
    frame.kind, frame.children, frame.fill = "group", children, None
    frame.inline_direction, frame.writing_mode = "ltr", mode
