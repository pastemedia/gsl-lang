"""CJK grid. Measure atomic groups in half-em units."""
import math
import unicodedata
from dataclasses import replace

import regex

from .ast_nodes import StringValue
from .layout import keyword
from .publishing import paragraph_limits, reject
from .typography import is_rtl, layout

_OPEN = "「『（［【〈《〔"
_CLOSE = "」』）］】〉》〕。、！？：；ーぁぃぅぇぉっゃゅょァィゥェォッャュョ"
_UNSUPPORTED = {"columns", "footnote",
                "endnote", "href", "hyphens", "baseline-grid", "paragraph-gap", "first-line-indent",
                "hanging-indent", "letter-spacing", "text-justify", "text-wrap", "optical-margin"}


_PARAGRAPH = {"\n", "\r", "\r\n", "\x85", "\u2029"}
_BREAK = _PARAGRAPH | {"\u2028"}


_ORIENTATIONS = ("upright", "mixed", "sideways", "sideways-phrase")


def _word_direction(g):
    c = g[0]
    if c.isalpha() and unicodedata.bidirectional(c) in ("R", "AL"):
        return "rtl"
    if ((c.isascii() and c.isalnum()) or ("\u00c0" <= c <= "\u024f" and c.isalpha())
            or "٠" <= c <= "٩" or "۰" <= c <= "۹"):
        return "ltr"
    return None


def _groups(base, orientation):
    """Keep words shaped as a unit. A connector belongs only between letters or digits."""
    i = 0
    while i < len(base):
        start = i
        i += 1
        if orientation == "sideways-phrase" and base[start] not in _BREAK:
            while i < len(base) and base[i] not in _BREAK:
                i += 1
        elif orientation == "sideways" and not base[start].isspace():
            while i < len(base) and not base[i].isspace():
                i += 1
        elif orientation == "mixed" and (kind := _word_direction(base[start])):
            while i < len(base):
                if _word_direction(base[i]) == kind:
                    i += 1
                elif base[i] in "-./:'’_־׳״٫٬" and i + 1 < len(base) and _word_direction(base[i+1]) == kind:
                    i += 2
                else:
                    break
        else:
            yield base[start], False
            continue
        yield "".join(base[start:i]), True


def _can_break(units, pos):
    return units[pos][1][0][0] not in _CLOSE and units[pos-1][1][-1][-1] not in _OPEN


def _line(units, start, measure, em, *, lookahead=False):
    """Return the exclusive text end and the position after any hard break."""
    used = 0
    end = start
    while end < len(units) and units[end][1][0] not in _BREAK:
        used += units[end][3]
        if used * em / 2 > measure + 1e-8:
            while end > start and not _can_break(units, end):
                end -= 1
            if end > start or not lookahead:
                return end, end
            # Count a group too large for this frame as one future line.
            end += 1
            while end < len(units) and units[end][1][0] not in _BREAK:
                if _can_break(units, end):
                    return end, end
                end += 1
            break
        end += 1
    return end, end + (end < len(units))


def _rows(units, start, measure, extent, em, thickness, step, limits, frame, exclusion):
    """Choose the break before placing glyphs, using the outgoing measure."""
    rows = []
    pos = start
    first = 0
    slot = 0
    while pos < len(units) and slot * step + thickness <= extent + 1e-8:
        origin = slot * step
        if frame.writing_mode == "vertical-rl":
            origin = extent - thickness - origin
        slot += 1
        inset, available = 0., measure
        if exclusion:
            from .composition import interval
            if slot > 50000:
                reject(frame, "Excessive blocked CJK lines")
            shape, gap = exclusion
            inset, available = interval(frame, shape, origin, thickness, gap, width=measure)
            if available <= 0:
                continue
        end, after = _line(units, pos, available, em)
        if after == pos:
            if available < measure - 1e-8:
                continue
            break
        rows.append((end, after, origin, inset, available))
        pos = after
        if after > end and units[end][1][0] in _PARAGRAPH:
            first = len(rows)
    if pos < len(units) and first < len(rows):
        need = limits.get("widows", 1)
        while need and pos < len(units):
            end, after = _line(units, pos, measure, em, lookahead=True)
            need -= 1
            pos = after
            if after > end and units[end][1][0] in _PARAGRAPH:
                break
        keep = len(rows) - first - need
        del rows[first + (keep if keep >= limits.get("orphans", 1) else 0):]
    return rows


def compose_grid(frame, runs, compiler, mode, targets=()):
    em = frame.font_size_pt * 25.4 / 72
    horizontal = mode == "horizontal-tb"
    fields = compiler.layout_fields[id(frame)]
    default = keyword(fields, "text-orientation", "upright", _ORIENTATIONS)
    paginate = keyword(fields, "paginate", "false", ("true", "false")) == "true"
    if paginate and (targets or not frame.id):
        reject(frame, "Use a named CJK story with either pagination or linked frames")
    frame.writing_mode = mode
    frames = [frame, *targets]
    regions = []
    for region in frames:
        props = compiler.layout_fields[id(region)]
        if region is not frame and {"wrap-around", "wrap-gap"} & props.keys():
            reject(region, "Set wrap-around on the first CJK frame")
        if (min(region.w_mm, region.h_mm) <= 0 or _UNSUPPORTED & props.keys()
                or "auto-height" in props or region.direction == "rtl"):
            reject(region, "Use a fixed CJK frame without paragraph flow options")
        limits = paragraph_limits(region, compiler)
        if limits and not paginate and "next-frame" not in props:
            reject(region, "Widows and orphans require next-frame or paginate")
        measure, extent = (region.w_mm, region.h_mm) if horizontal else (region.h_mm, region.w_mm)
        regions.append((measure, extent, limits))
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
        if (abs(run.font_size_pt - frame.font_size_pt) > 1e-7
                or (_UNSUPPORTED | {"next-frame", "paginate", "widows", "orphans", "wrap-around", "wrap-gap"}) & fields.keys() or not run.content):
            reject(run, "Use nonempty upright spans at the frame font size")
        orientation = keyword(fields, "text-orientation", default, _ORIENTATIONS)
        direction = keyword(fields, "direction", "auto", ("auto", "ltr", "rtl"))
        if direction == "rtl" and (horizontal or orientation == "upright" or "ruby" in fields):
            reject(run, "Use RTL direction on a mixed or sideways vertical span without ruby")
        base = regex.findall(r"\X", run.content)
        count += len(base)
        if count > 10000:
            reject(frame, "Too many CJK glyphs")
        if "ruby" in fields:
            if orientation in ("sideways", "sideways-phrase"):
                reject(run, "Use upright or mixed orientation for ruby")
            values = fields["ruby"].values
            if (len(values) != 1 or not isinstance(values[0], StringValue)
                    or not values[0].value.strip() or any(c.isspace() for c in run.content + values[0].value)):
                reject(run, "Use one quoted ruby reading and base without whitespace")
            reading = regex.findall(r"\X", values[0].value)
            count += len(reading)
            units.append((run, base, reading, max(2 * len(base), len(reading)), 0))
            annotated = True
        else:
            for word, sideways in _groups(base, orientation):
                cells = 2
                rotation = 0
                if sideways:
                    rtl = is_rtl(direction, word)
                    rotation = -90 if rtl else 90
                    shaped = replace(run, direction="rtl" if rtl else "ltr", font_features=run.font_features or "kern=1")
                    width = layout(shaped, word)[1].get_size()[0] / 131072
                    cells = max(1, math.ceil(width * 2 - 1e-8))
                units.append((run, [word], [], cells, rotation))
        if count > 10000:
            reject(frame, "Too many CJK glyphs")

    thickness = em * (1.6 if annotated else 1)
    step = max(thickness, em * frame.line_height)
    start = region = 0
    breaks = [0]
    children = []
    pending = ""
    while start < len(units):
        measure, extent, limits = regions[region]
        # The sibling artwork belongs only to the authored source frame.
        exclusion = compiler.exclusions.get(id(frame)) if len(breaks) == 1 else None
        rows = _rows(units, start, measure, extent, em, thickness, step, limits, frame, exclusion)
        paragraph = True
        for end, after, origin, inset, available in rows:
            base_axis = origin + .6 * em if horizontal else origin
            ruby_axis = origin if horizontal else origin + 1.1 * em
            # Recompute after backtracking over prohibited punctuation breaks.
            row = units[start:end]
            cursor = inset + (available - sum(u[3] for u in row) * em / 2) * align[frame.text_align]
            for run, base, reading, cells, rotation in row:
                advance = cells * em / 2
                features = (run.font_features or "kern=1") if horizontal or rotation else (run.font_features + ",vert=1,vrt2=1").strip(",")
                for role, glyphs, size, axis in (("RB", base, em, base_axis), ("RT", reading, em / 2, ruby_axis)):
                    first = cursor + (advance - len(glyphs) * size) / 2
                    for i, glyph in enumerate(glyphs):
                        pending += glyph
                        if glyph.isspace():
                            continue
                        position = first + i * size
                        x, y = (position, axis) if horizontal else (axis, position)
                        # Text rotates about its center. Keep that center at the
                        # middle of the reserved vertical slot.
                        width = advance if rotation else size
                        x -= (width - size) / 2
                        part = replace(run, id=f"{run.id}__{len(children)}", content=glyph,
                                       x_mm=x, y_mm=y, w_mm=width, h_mm=size, rotate_deg=rotation,
                                       font_size_pt=size * 72 / 25.4, line_height=1, text_align="center",
                                       font_features=features,
                                       direction="rtl" if rotation < 0 else "ltr", paragraph_direction="ltr" if paragraph else None,
                                       reading_text=pending, children=[], ruby_id=run.id if reading else None,
                                       ruby_role=role if reading else None)
                        compiler._layout_text_node(part)
                        children.append(part)
                        pending = ""
                        paragraph = False
                cursor += advance
            if after > end:
                pending += units[end][1][0]
                paragraph = paragraph or units[end][1][0] in _PARAGRAPH
            start = after
        if start < len(units):
            if region + 1 < len(regions):
                region += 1
            elif not paginate or (not rows and not exclusion):
                reject(frames[region], "CJK text cannot fit the frame and paragraph limits")
            breaks.append(len(children))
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
