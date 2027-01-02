"""Upright CJK grid. Measure atomic groups in half-em units."""
from dataclasses import replace

import regex

from .ast_nodes import StringValue
from .layout import keyword
from .publishing import reject

_OPEN = "「『（［【〈《〔"
_CLOSE = "」』）］】〉》〕。、！？：；ーぁぃぅぇぉっゃゅょァィゥェォッャュョ"
_UNSUPPORTED = {"columns", "widows", "orphans", "wrap-around", "wrap-gap", "footnote",
                "endnote", "href", "hyphens", "baseline-grid", "paragraph-gap", "first-line-indent",
                "hanging-indent", "letter-spacing", "text-justify", "text-wrap", "optical-margin"}


def compose_grid(frame, runs, compiler, mode, targets=()):
    em = frame.font_size_pt * 25.4 / 72
    horizontal = mode == "horizontal-tb"
    fields = compiler.layout_fields[id(frame)]
    paginate = keyword(fields, "paginate", "false", ("true", "false")) == "true"
    if paginate and (targets or not frame.id):
        reject(frame, "Use a named CJK story with either pagination or linked frames")
    frames = [frame, *targets]
    regions = []
    for region in frames:
        props = compiler.layout_fields[id(region)]
        if (min(region.w_mm, region.h_mm) <= 0 or _UNSUPPORTED & props.keys()
                or "auto-height" in props or region.direction == "rtl"):
            reject(region, "Use a fixed CJK frame without paragraph flow options")
        regions.append((region.w_mm, region.h_mm) if horizontal else (region.h_mm, region.w_mm))
    align = {"start": 0, "center": .5, "end": 1}
    if horizontal:
        align.update(left=0, right=1)
    if frame.content or em <= 0 or frame.text_align not in align:
        reject(frame, "Use a fixed CJK frame with start, center or end alignment and no paragraph flow options")
    units = []
    count = 0
    annotated = False
    for run in runs:
        fields = compiler.layout_fields[id(run)]
        if (abs(run.font_size_pt - frame.font_size_pt) > 1e-7 or run.direction == "rtl"
                or (_UNSUPPORTED | {"next-frame", "paginate"}) & fields.keys() or not run.content):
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
            reject(frame, "Too many CJK glyphs")

    thickness = em * (1.6 if annotated else 1)
    step = max(thickness, em * frame.line_height)
    start = line = region = 0
    breaks = [0]
    children = []
    pending = ""
    paragraph = True
    while start < len(units):
        measure, extent = regions[region]
        if line * step + thickness > extent + 1e-8:
            if paginate and line:
                breaks.append(len(children))
            elif region + 1 < len(regions):
                region += 1
                breaks.append(len(children))
            else:
                reject(frames[region], "CJK text exceeds frame bounds")
            line = 0
            paragraph = True
            continue
        origin = extent - thickness - line * step if mode == "vertical-rl" else line * step
        base_axis = origin + .6 * em if horizontal else origin
        ruby_axis = origin if horizontal else origin + 1.1 * em
        end = start
        used = 0
        while end < len(units) and units[end][1][0] not in ("\n", "\r\n", "\u2028"):
            used += units[end][3]
            if used * em / 2 > measure + 1e-8:
                while end > start and (units[end][1][0][0] in _CLOSE or units[end-1][1][-1][0] in _OPEN):
                    end -= 1
                break
            end += 1
        if end == start and units[start][1][0] not in ("\n", "\r\n", "\u2028"):
            # Repeating the same line length cannot fit an indivisible group.
            if region + 1 == len(regions):
                reject(frames[region], "CJK group or punctuation exceeds line length")
            region += 1
            breaks.append(len(children))
            line = 0
            paragraph = True
            continue
        # Recompute after backtracking over prohibited punctuation breaks.
        row = units[start:end]
        cursor = (measure - sum(u[3] for u in row) * em / 2) * align[frame.text_align]
        for run, base, reading, cells in row:
            advance = cells * em / 2
            features = (run.font_features or "kern=1") if horizontal else (run.font_features + ",vert=1,vrt2=1").strip(",")
            for role, glyphs, size, axis in (("RB", base, em, base_axis), ("RT", reading, em / 2, ruby_axis)):
                first = cursor + (advance - len(glyphs) * size) / 2
                for i, glyph in enumerate(glyphs):
                    pending += glyph
                    if glyph.isspace():
                        continue
                    position = first + i * size
                    x, y = (position, axis) if horizontal else (axis, position)
                    part = replace(run, id=f"{run.id}__{len(children)}", content=glyph,
                                   x_mm=x, y_mm=y, w_mm=size, h_mm=size,
                                   font_size_pt=size * 72 / 25.4, line_height=1, text_align="center",
                                   font_features=features,
                                   direction="ltr", paragraph_direction="ltr" if paragraph else None,
                                   reading_text=pending, children=[], ruby_id=run.id if reading else None,
                                   ruby_role=role if reading else None)
                    compiler._layout_text_node(part)
                    children.append(part)
                    pending = ""
                    paragraph = False
            cursor += advance
        start = end
        if start < len(units) and units[start][1][0] in ("\n", "\r\n", "\u2028"):
            pending += units[start][1][0]
            paragraph = True
            start += 1
        line += 1
    if not children:
        reject(frame, "CJK text needs visible content")
    children[-1].reading_text += pending
    if paginate:
        compiler.inline_breaks[id(frame)] = breaks
        breaks = [0]
    breaks.extend([len(children)] * (len(frames) + 1 - len(breaks)))
    for target, first, end in zip(frames, breaks, breaks[1:]):
        target.kind, target.children, target.fill = "group", children[first:end], None
        target.inline_direction, target.writing_mode = "ltr", mode
        target.language = frame.language or target.language
