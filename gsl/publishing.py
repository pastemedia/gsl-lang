"""Compose linked text frames and inline runs into self-contained GIR nodes."""
from bisect import bisect_left, bisect_right
from dataclasses import replace
from itertools import cycle
from typing import NamedTuple
import math
import re

from .ast_nodes import IdentValue, NumberValue, StringValue
from .diagnostics import Diagnostic, GSLError
from .layout import keyword
from .typography import layout, wrap


NAVIGATION_FIELDS = frozenset({"index-list", "heading-level", "toc", "page-number", "page-ref", "title-ref", "running-heading"})


def valid_web_link(url):
    return (isinstance(url, str) and url.isascii() and url.isprintable() and "\\" not in url
            and re.fullmatch(r"https?://[^/?#\s]+[^\s]*", url) is not None)


def reject(node, message):
    raise GSLError([Diagnostic("GSL-STORY-001", "error", message, node.source_span, node.id)])


def line_mm(node):
    return node.font_size_pt * node.line_height * 25.4 / 72


def paragraph_limits(frame, compiler):
    minima = {}
    for key in ("orphans", "widows"):
        decl = compiler.layout_fields[id(frame)].get(key)
        if decl:
            if (len(decl.values) != 1 or not isinstance(decl.values[0], NumberValue)
                    or decl.values[0].unit or not decl.values[0].raw.isdecimal()
                    or decl.values[0].value < 1):
                reject(frame, f"Expected positive integer {key}")
            minima[key] = int(decl.values[0].value)
    return minima


def page_break(data, starts, offset, capacity, orphans=1, widows=1):
    capacity += offset
    split = starts[capacity]
    if (orphans > 1 or widows > 1) and data[split-1:split] != b"\n":
        base = starts[offset]
        start = max(base, data.rfind(b"\n", base, split) + 1)
        end = data.find(b"\n", split)
        first = bisect_left(starts, start)
        after = bisect_right(starts, len(data) if end < 0 else end)
        keep = min(capacity, after - widows)
        split = start if keep - first < orphans else starts[keep]
    return split


def take_lines(frame, text, capacity, orphans=1, widows=1):
    """Split at Pango's UTF-8 line boundaries, preserving paragraph separators."""
    frame.font_features = frame.font_features or "kern=1"
    frame.content = text
    starts = []
    lines = wrap(frame, starts=starts)
    if capacity >= len(lines):
        return text, ""
    data = text.encode()
    split = page_break(data, starts, 0, capacity, orphans, widows)
    return data[:split].decode().rstrip(" \r\n"), data[split:].decode()


def repeat_numbers(page, layers, suffix, compiler):
    has_notes = compiler.footnote_anchors and any(
        id(child) in compiler.footnote_anchors
        for layer in layers for node in layer.nodes for child in node.children
    )
    for source in page.layers:
        copies = []
        for node in source.nodes:
            fields = compiler.layout_fields.get(id(node), {})
            if ("page-number" in fields or "running-heading" in fields
                    or (has_notes and "footnotes" in fields)):
                copy = replace(node, id=node.id + suffix)
                compiler.layout_fields[id(copy)] = fields
                copies.append(copy)
        if copies:
            name = source.id if source.id == "default" else source.id + suffix
            layer = next((item for item in layers if item.id == name), None)
            if layer is None:
                layers.append(replace(source, id=name, nodes=copies))
            else:
                layer.nodes.extend(copies)


def mark_span(run, compiler):
    fields = compiler.layout_fields[id(run)]
    if "footnote" not in fields:
        return
    values = fields["footnote"].values
    if (len(values) != 1 or not isinstance(values[0], StringValue) or not values[0].value.strip()
            or not run.content.strip() or {"endnote", "cite", "footnotes", "endnotes", "bibliography"} & fields.keys()):
        reject(run, "Use a single quoted footnote on a nonempty span")
    index = len(compiler.inline_notes)
    if index == len(compiler.note_numbers):
        compiler.note_numbers.append(1)
    # Keep the marker on the final word and ahead of any trailing breaks.
    body = run.content.rstrip()
    run.content = f"{body}\u00a0[{compiler.note_numbers[index]}]" + run.content[len(body):]
    compiler.inline_notes[id(run)] = (run, values[0].value, index, None)


def place_footnotes(pages, compiler):
    """Number both plain and styled anchors in final page and source order."""
    anchors = compiler.footnote_anchors
    numbers = [0] * len(compiler.inline_notes)
    collections = []
    for page in pages:
        entries = []
        collector = None
        stack = [n for layer in page.layers for n in layer.nodes][::-1]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.children))
            fields = compiler.layout_fields.get(id(node), {})
            if "footnotes" in fields:
                collector = node
            if id(node) in anchors:
                index, text = anchors[id(node)]
                numbers[index] = len(entries) + 1
            elif "footnote" in fields:
                text = fields["footnote"].values[0].value
                node.content += f" [{len(entries) + 1}]"
                compiler.remeasure(node, final=True)
            else:
                continue
            entries.append(f"[{len(entries) + 1}] {text}")
        collections.append((collector, entries, page.id))
    if not all(numbers):
        reject(next(iter(compiler.inline_notes.values()))[0], "Lost a styled footnote marker")
    if numbers != compiler.note_numbers:
        compiler.note_numbers = numbers
        return False
    for collector, entries, page_id in collections:
        if collector:
            collector.content = "\n".join(entries)
            compiler.remeasure(collector, final=True)
        elif entries:
            reject(next(iter(compiler.inline_notes.values()))[0], f"Missing footnotes frame on {page_id}")
    return True


def collect_notes(pages, compiler):
    ends, end_frame = [], None
    citations, bibliography = {}, None
    for page in pages:
        feet, foot_frame = [], None
        top = [n for layer in page.layers for n in layer.nodes]
        local = {id(n) for n in top}
        stack = top[::-1]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.children))
            fields = compiler.layout_fields.get(id(node), {})
            keys = fields.keys() & {"footnote", "endnote", "footnotes", "endnotes", "cite", "bibliography"}
            if not keys:
                continue
            key = keys.pop()
            if (keys or fields.keys() & (NAVIGATION_FIELDS | {"columns", "next-frame"}) or node.kind != "text"
                    or (key not in ("endnotes", "bibliography") and keyword(fields, "paginate", "false", ("true", "false")) == "true")):
                reject(node, "Use a plain text frame for notes")
            values = fields[key].values
            if key in ("footnote", "endnote", "cite"):
                if len(values) != 1 or not isinstance(values[0], StringValue) or not values[0].value.strip():
                    reject(node, f"Expected a quoted {key}")
                if key == "footnote" and compiler.inline_notes:
                    continue
                if key == "cite":
                    number = citations.setdefault(values[0].value.strip(), len(citations) + 1)
                else:
                    notes = feet if key == "footnote" else ends
                    number = len(notes) + 1
                    notes.append(f"[{number}] {values[0].value}")
                node.content += f" [{number}]"
                compiler.remeasure(node, final=True)
            else:
                if id(node) not in local or node.content or keyword(fields, key, "", ("true",)) != "true":
                    reject(node, "Use an empty top-level note collection frame")
                if key == "bibliography":
                    if bibliography:
                        reject(node, "Duplicate bibliography frame")
                    bibliography = node
                elif key == "footnotes":
                    if foot_frame:
                        reject(node, "Duplicate footnotes frame")
                    foot_frame = node
                else:
                    if end_frame:
                        reject(node, "Duplicate endnotes frame")
                    end_frame = node
        if feet and not foot_frame:
            reject(top[0], "Missing footnotes frame")
        if foot_frame and not compiler.inline_notes:
            foot_frame.content = "\n".join(feet)
            compiler.remeasure(foot_frame, final=True)
    if citations and not bibliography:
        reject(node, "Missing bibliography frame")
    if bibliography:
        bibliography.content = "\n".join(f"[{number}] {entry}" for entry, number in citations.items())
        compiler.remeasure(bibliography)
    if ends and not end_frame:
        reject(node, "Missing endnotes frame")
    if end_frame:
        end_frame.content = "\n".join(ends)
        compiler.remeasure(end_frame)


def contents_text(node, lines, compiler):
    node.content = "\n".join(lines)
    node.font_features = node.font_features or "kern=1"
    node.line_links = []
    for line in lines:
        target = int(line.rsplit("·", 1)[1])
        node.line_links.extend([target] * len(wrap(replace(node, content=line))))
    compiler.remeasure(node, final=True)


def expand_contents(pages, compiler):
    frames = []
    headings = []
    for i, page in enumerate(pages):
        for layer in page.layers:
            stack = layer.nodes[::-1]
            while stack:
                node = stack.pop()
                stack.extend(reversed(node.children))
                fields = compiler.layout_fields.get(id(node), {})
                if "toc" in fields and keyword(fields, "paginate", "false", ("true", "false")) == "true":
                    if (node.content or node.kind != "text" or node not in layer.nodes or
                            keyword(fields, "toc", "", ("true",)) != "true" or
                            fields.keys() & ((NAVIGATION_FIELDS - {"toc"}) | {"next-frame", "columns"})):
                        reject(node, "Use one empty top-level contents frame")
                    frames.append((i, page, layer, node))
                if "heading-level" in fields:
                    values = fields["heading-level"].values
                    if (len(values) != 1 or not isinstance(values[0], NumberValue)
                            or values[0].raw not in ("1", "2", "3", "4", "5", "6")):
                        reject(node, "Invalid heading level")
                    headings.append(("  " * (int(values[0].value)-1) + " ".join(node.content.split()), i))
    if not frames:
        return
    index, page, layer, frame = frames[0]
    if len(frames) != 1 or frame.w_mm <= 0 or line_mm(frame) <= 0 or frame.h_mm < line_mm(frame):
        reject(frame, "Use one fixed contents frame that fits at least one line")
    capacity = math.floor(frame.h_mm / line_mm(frame) + 1e-8)
    shift = 0
    frame.font_features = frame.font_features or "kern=1"
    for _ in range(16):
        chunks, used = [[]], 0
        for title, i in headings:
            line = f"{title}  ·  {i + 1 + (shift if i > index else 0)}"
            rows = len(wrap(replace(frame, content=line)))
            if rows > capacity:
                reject(frame, "A contents entry exceeds the frame")
            if used + rows > capacity:
                chunks.append([])
                used = 0
            chunks[-1].append(line)
            used += rows
        if len(chunks) == shift + 1:
            break
        shift = len(chunks) - 1
    else:
        reject(frame, "Contents page count did not stabilize")
    for j, entries in enumerate(chunks):
        node = frame
        if j:
            suffix = f"__p{j+1}"
            if any(p.id == page.id + suffix for p in pages):
                reject(frame, "Duplicate generated page ID")
            node = replace(frame, id=frame.id + suffix)
            layers = [replace(layer, id=layer.id if layer.id == "default" else layer.id + suffix, nodes=[node])]
            repeat_numbers(page, layers, suffix, compiler)
            pages.insert(index+j, replace(page, id=page.id + suffix, layers=layers, master=None))
        contents_text(node, entries, compiler)


def resolve_navigation(pages, compiler):
    """Collect anchors in reading order, then resolve forward references."""
    targets, headings, generated = {}, [], []
    ambiguous = set()
    links = []
    titles = {}
    terms = {}
    running = [""] * 6
    for number, page in enumerate(pages, 1):
        headers = []
        if page.id in targets:
            ambiguous.add(page.id)
        targets[page.id] = number
        stack = [node for layer in page.layers for node in layer.nodes][::-1]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.children))
            if node.id in targets:
                ambiguous.add(node.id)
            targets[node.id] = number
            fields = compiler.layout_fields.get(id(node), {})
            if "index-term" in fields:
                values = fields["index-term"].values
                if (len(values) != 1 or not isinstance(values[0], StringValue) or not values[0].value.strip()
                        or re.search(r"[\r\n]", values[0].value) or node.kind != "text" or node.children
                        or fields.keys() & {"index-list", "columns", "next-frame"}):
                    reject(node, "Expected a single quoted index term on plain text")
                terms.setdefault(values[0].value.strip(), set()).add(number)
            if "link-description" in fields:
                values = fields["link-description"].values
                if ("href" not in fields or len(values) != 1 or not isinstance(values[0], StringValue)
                        or not values[0].value.strip()):
                    reject(node, "Expected a nonempty quoted link-description with href")
                node.link_description = values[0].value.strip()
            if "href" in fields:
                values = fields["href"].values
                if (node.kind != "text" or fields.keys() & {"page-ref", "title-ref", "toc"} or len(values) != 1
                        or not isinstance(values[0], StringValue)):
                    reject(node, "Use a quoted href on text without page-ref, title-ref or toc")
                links.append((node, values[0].value))
            if "toc" in fields and keyword(fields, "paginate", "false", ("true", "false")) == "true":
                continue
            keys = fields.keys() & NAVIGATION_FIELDS
            if not keys:
                continue
            if (len(keys) != 1 or node.kind != "text" or node.children or "columns" in fields
                    or "next-frame" in fields or keyword(fields, "paginate", "false", ("true", "false")) == "true"):
                reject(node, "Use one publishing field on a plain, unlinked text frame")
            key = keys.pop()
            values = fields[key].values
            if len(values) != 1:
                reject(node, f"Expected one value for {key}")
            if key in ("heading-level", "running-heading"):
                level = values[0]
                if (not isinstance(level, NumberValue) or level.unit or level.raw not in
                        ("1", "2", "3", "4", "5", "6") or (key == "heading-level" and not node.content.strip())):
                    reject(node, "Expected level 1 through 6 and a nonempty heading title")
                if key == "running-heading":
                    headers.append((node, int(level.value) - 1))
                    continue
                node.bookmark_level = int(level.value)
                title = " ".join(node.content.split())
                titles[node.id] = title
                running[node.bookmark_level - 1] = title
                running[node.bookmark_level:] = [""] * (6 - node.bookmark_level)
                headings.append("  " * (int(level.value) - 1) + f"{title}  ·  {number}")
            else:
                if not isinstance(values[0], IdentValue):
                    reject(node, f"Expected identifier for {key}")
                generated.append((node, number, key, values[0].name))
        for node, depth in headers:
            node.content += running[depth]
            compiler.remeasure(node, final=True)
    for node, url in links:
        if url.startswith("#") and url[1:] in targets and url[1:] not in ambiguous:
            node.link_page = targets[url[1:]]
        elif valid_web_link(url):
            node.href = url
        else:
            reject(node, "Expected an HTTP or HTTPS link or a known #target")
    for node, number, key, value in generated:
        if key == "toc":
            if value != "true" or node.content:
                reject(node, "Use toc: true on an empty frame")
            contents_text(node, headings, compiler)
            continue
        elif key == "index-list":
            if value != "true" or node.content:
                reject(node, "Use index-list: true on an empty frame")
            node.content = "\n".join(f"{term}  ·  {', '.join(map(str, sorted(terms[term])))}"
                                     for term in sorted(terms, key=lambda t: (t.lower(), t)))
        elif key == "title-ref":
            if value not in titles or value in ambiguous:
                reject(node, f"Expected a unique heading ID for title-ref '{value}'")
            node.link_page = targets[value]
            node.content += titles[value]
        elif key == "page-ref":
            if value not in targets or value in ambiguous:
                reject(node, f"Unknown or ambiguous page-ref target '{value}'")
            node.link_page = targets[value]
            node.content += str(targets[value])
        else:
            formats = {"current": str(number), "total": str(len(pages)), "both": f"{number} / {len(pages)}"}
            if value not in formats:
                reject(node, "Expected page-number current, total or both")
            node.content += formats[value]
        compiler.remeasure(node, final=True)


def table_parts(frame, limit):
    """Keep the header and column widths fixed, including on a partial last page."""
    row_height = frame.h_mm / (limit + 1)
    rows = {}
    for bg, text in zip(frame.children[::2], frame.children[1::2]):
        rows.setdefault(text.cell[0] - 1, []).append((bg, text))
    count = max(row + text.cell[2] for row, cells in rows.items() for _, text in cells)
    for start in range(1, count, limit):
        number = (start - 1) // limit + 1
        group_id = frame.id if number == 1 else f"{frame.id}__p{number}"
        children = []
        height = min(limit, count - start) + 1
        for local in range(height):
            source = start + local - 1 if local else 0
            shift = (source - local) * row_height
            for bg, text in rows.get(source, []):
                _, col, rs, cs = text.cell
                name = f"{group_id}_r{local}_c{col - 1}"
                children.extend([replace(bg, id=name + "_bg", y_mm=bg.y_mm - shift),
                                 replace(text, id=name + "_txt", y_mm=text.y_mm - shift,
                                         cell=(local + 1, col, rs, cs))])
        yield replace(frame, id=group_id, children=children, h_mm=height * row_height)


def paginate(pages, compiler):
    result = []
    used = {page.id for page in pages}

    def continuation(page, layer, node, suffix):
        if page.id + suffix in used:
            reject(node, "Duplicate generated page ID")
        used.add(page.id + suffix)
        name = layer.id if layer.id == "default" else layer.id + suffix
        layers = [replace(layer, id=name, nodes=[node])]
        repeat_numbers(page, layers, suffix, compiler)
        result.append(replace(page, id=page.id + suffix, master=None, layers=layers))

    for page in pages:
        result.append(page)
        found = False
        for layer in page.layers:
            for frame in layer.nodes:
                fields = compiler.layout_fields.get(id(frame), {})
                if "rows-per-page" in fields:
                    if found or "paginate" in fields or id(frame) not in compiler.table_breaks:
                        reject(frame, "Use one paginated table or story per page")
                    found = True
                    parts = table_parts(frame, compiler.table_breaks[id(frame)])
                    first = next(parts)
                    frame.children, frame.h_mm = first.children, first.h_mm
                    for number, node in enumerate(parts, 2):
                        suffix = f"__p{number}"
                        continuation(page, layer, node, suffix)
                    continue
                if keyword(fields, "paginate", "false", ("true", "false")) != "true":
                    continue
                if found:
                    reject(frame, "Use one paginated text frame per page")
                found = True
                if "toc" in fields:
                    continue
                if fields.keys() & NAVIGATION_FIELDS:
                    reject(frame, "Generated fields cannot paginate")
                if id(frame) in compiler.inline_breaks:
                    parts = frame.children
                    starts = compiler.inline_breaks[id(frame)]
                    for number, (start, end) in enumerate(zip(starts, starts[1:] + [len(parts)]), 1):
                        if number == 1:
                            frame.children = parts[start:end]
                            continue
                        suffix = f"__p{number}"
                        node = replace(frame, id=frame.id + suffix, children=parts[start:end])
                        if "index-term" in fields:
                            compiler.layout_fields[id(node)] = {"index-term": fields["index-term"]}
                        continuation(page, layer, node, suffix)
                    continue
                if (frame.kind != "text" or not frame.id or "next-frame" in fields
                        or "columns" in fields or frame.w_mm <= 0 or line_mm(frame) <= 0):
                    reject(frame, "Use one fixed plain paginated text frame per page")
                capacity = math.floor(frame.h_mm / line_mm(frame) + 1e-8)
                if capacity < 1:
                    reject(frame, "Paginated frame is shorter than one line")
                minima = paragraph_limits(frame, compiler)
                starts = []
                frame.font_features = frame.font_features or "kern=1"
                wrap(frame, starts=starts)
                data = frame.content.encode()
                offset, number = 0, 1
                while True:
                    start = starts[offset] if starts else 0
                    end = (len(data) if offset + capacity >= len(starts) else
                           page_break(data, starts, offset, capacity, **minima))
                    if end <= start and start < len(data):
                        reject(frame, "Paragraph minima prevent pagination")
                    part = data[start:end].decode()
                    if end < len(data):
                        part = part.rstrip(" \r\n")
                    node = frame
                    if number > 1:
                        suffix = f"__p{number}"
                        node = replace(frame, id=frame.id + suffix)
                        continuation(page, layer, node, suffix)
                    if number > 1 and "index-term" in fields:
                        compiler.layout_fields[id(node)] = {"index-term": fields["index-term"]}
                    node.content = part
                    compiler.remeasure(node, final=True)
                    if end == len(data):
                        break
                    offset = bisect_left(starts, end)
                    number += 1
    pages[:] = result


def number_headings(pages, compiler):
    counts = [0] * 6
    for page in pages:
        stack = [n for layer in page.layers for n in layer.nodes][::-1]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.children))
            decl = compiler.layout_fields.get(id(node), {}).get("heading-level")
            if not decl:
                continue
            level = decl.values[0]
            if not isinstance(level, NumberValue) or level.raw not in ("1", "2", "3", "4", "5", "6") or not node.content.strip():
                reject(node, "Expected heading-level 1 through 6 and a title")
            depth = int(level.value) - 1
            if depth and not counts[depth - 1]:
                reject(node, "Numbered headings cannot skip levels")
            counts[depth] += 1
            counts[depth + 1:] = [0] * (5 - depth)
            node.content = ".".join(map(str, counts[:depth+1])) + " " + node.content
            compiler.remeasure(node, final=True)


def thread_frames(pages, compiler, numbered=False):
    # Wait until every sibling (including forward references) has its final geometry.
    if compiler.wrap_spans:
        from .composition import exclusion
        groups = [layer.nodes for page in pages for layer in page.layers]
        while groups:
            nodes = groups.pop()
            siblings = {n.id: n for n in nodes}
            for n in nodes:
                if id(n) in compiler.wrap_spans:
                    fields = compiler.layout_fields[id(n)]
                    compiler.exclusions[id(n)] = exclusion(n, compiler, fields, siblings)
                    if id(n) not in compiler.linked_spans:
                        if n.writing_mode:
                            from .cjk import compose_grid
                            compose_grid(n, compiler.wrap_spans[id(n)], compiler, n.writing_mode)
                        else:
                            inline(n, compiler.wrap_spans[id(n)], compiler)
                elif n.children:
                    groups.append(n.children)
    if numbered:
        number_headings(pages, compiler)
    collect_notes(pages, compiler)
    paginate(pages, compiler)
    expand_contents(pages, compiler)
    resolve_navigation(pages, compiler)
    frames = {}
    links = {}
    incoming = set()
    pending = [n for p in pages for layer in p.layers for n in layer.nodes]
    top_level = {id(frame) for frame in pending}
    while pending:
        frame = pending.pop()
        pending.extend(frame.children)
        fields = compiler.layout_fields.get(id(frame), {})
        if "rows-per-page" in fields and id(frame) not in top_level:
            reject(frame, "Table pagination requires a top-level frame")
        decl = fields.get("next-frame")
        if keyword(fields, "paginate", "false", ("true", "false")) == "true":
            if id(frame) not in top_level:
                reject(frame, "Pagination requires a top-level text frame")
            continue
        if not decl and not (frame.inline_direction and frame.text_columns > 1) and ("widows" in fields or "orphans" in fields):
            reject(frame, "Widows and orphans require next-frame")
        if frame.kind == "text":
            frames[frame.id] = frame
        if not decl:
            continue
        if (frame.kind != "text" or len(decl.values) != 1
                or not isinstance(decl.values[0], IdentValue)):
            reject(frame, "Expected next-frame on a plain text frame with one target ID")
        target = decl.values[0].name
        if target in incoming:
            reject(frame, f"Multiple stories feed {target}")
        incoming.add(target)
        links[frame.id] = target

    for source, target in links.items():
        if target not in frames or frames[target].content or id(frames[target]) in compiler.linked_spans:
            reject(frames[source], f"Expected empty text frame {target}")
    visited = set()
    for head in links.keys() - incoming:
        name = head
        if id(frames[head]) in compiler.linked_spans:
            targets = []
            while name in links:
                visited.add(name)
                name = links[name]
                targets.append(frames[name])
            source = frames[head]
            runs = compiler.linked_spans[id(source)]
            if source.writing_mode:
                from .cjk import compose_grid
                compose_grid(source, runs, compiler, source.writing_mode, targets)
            else:
                inline(source, runs, compiler, targets)
            continue
        remaining = frames[name].content
        while name in links:
            frame = frames[name]
            visited.add(name)
            if frame.w_mm <= 0 or frame.h_mm <= 0 or line_mm(frame) <= 0:
                reject(frame, "A linked frame needs a positive width, height and line spacing")
            capacity = math.floor(frame.h_mm / line_mm(frame) + 1e-8)
            if not capacity:
                reject(frame, "Linked frame is shorter than one line")
            minima = paragraph_limits(frame, compiler)
            frame.content, remaining = take_lines(frame, remaining, capacity, **minima)
            compiler.remeasure(frame, final=True)
            name = links[name]
        frames[name].content = remaining
        compiler.remeasure(frames[name], final=True)
    for name in links.keys() - visited:
        reject(frames[name], "Cycle in text frame links")


def columns(node, compiler):
    count = node.text_columns
    gap = node.column_gap_mm
    width = (node.w_mm - gap * (count - 1)) / count
    if width <= 0 or gap < 0 or line_mm(node) <= 0:
        reject(node, "Invalid column width, gap or line spacing")
    template = replace(node, kind="text", text_columns=1, w_mm=width, x_mm=0., y_mm=0.,
                       opacity=1., rotate_deg=0., shadow=None, blend="normal", children=[])
    # Balance by measured lines, preserving word and paragraph boundaries.
    template.font_features = template.font_features or "kern=1"
    lines = wrap(template)
    per_column = math.ceil(len(lines) / count)
    remaining = node.content
    node.kind, node.fill = "group", None
    node.reading_text = remaining
    for index in range(count):
        if not remaining:
            break
        position = count - index - 1 if node.direction == "rtl" else index
        column = replace(template, id=f"{node.id}_col{index+1}", x_mm=position * (width + gap),
                         reading_order=None)
        if index + 1 == count:
            column.content = remaining
        else:
            column.content, remaining = take_lines(column, remaining, per_column)
        compiler._layout_text_node(column)
        node.children.append(column)
    if not node.h_mm:
        node.h_mm = per_column * line_mm(node)


def _inline_positions(node, line, rtl):
    """Use Pango's bidi map to place both gaps and words in visual order."""
    pieces, tokens = [], []
    previous = None
    offset = 0
    close = False
    for i, (run, word, gap, width, direction, _, _) in enumerate(line):
        new = previous is not run
        if new and close:
            pieces.append("\u2069")
            offset += 3
        if gap:
            tokens.append((offset, None, gap))
            pieces.append(" ")
            offset += 1
        if new:
            close = direction != "auto"
            if close:
                pieces.append("\u2067" if direction == "rtl" else "\u2066")
                offset += 3
        tokens.append((offset, i, width))
        pieces.append(word)
        offset += len(word.encode())
        previous = run
    if close:
        pieces.append("\u2069")
    ctx, shaped, p, _ = layout(replace(node, direction="rtl" if rtl else "ltr"), "".join(pieces))
    rect = p.ffi.new("PangoRectangle *")

    def visual(token):
        p.pango.pango_layout_index_to_pos(shaped.pointer, token[0], rect)
        return rect.x + min(0, rect.width)

    positions = [0.] * len(line)
    x = 0.
    for _, index, width in sorted(tokens, key=visual):
        if index is not None:
            positions[index] = x
        x += width
    return positions


def _breaks(node, story):
    """Find word wrap opportunities before cutting the story at style edges."""
    cuts = {0, len(story)}
    for i, c in enumerate(story):
        if c.isspace() and c not in "\u00a0\u202f\u2007":
            cuts.update((i, i + 1))
    if story:
        _, line, p, _ = layout(node, story)
        line.width = 1
        line.wrap = p.WrapMode.WORD
        offsets = {}
        byte = 0
        for i, c in enumerate(story):
            offsets[byte] = i
            byte += len(c.encode())
        for i in range(1, line.get_line_count()):
            row = p.pango.pango_layout_get_line_readonly(line.pointer, i)
            cuts.add(offsets.get(p.pango.pango_layout_line_get_start_index(row), len(story)))
    return sorted(cuts)


def _font_edges(runs, story, graphemes, edges):
    """Split at font changes, retaining only the joining context across them."""
    import regex
    joins = set()
    previous = None
    logical_end = start = 0
    for run in runs:
        logical_end += len(run.content.replace("\u00ad", ""))
        end = graphemes[bisect_left(graphemes, logical_end)]
        if end == start:
            continue
        face = run.font_family, run.font_weight, run.font_size_pt, run.font_variations, run.font_optical_sizing
        if previous != face and start not in edges:
            edges.add(start)
            # Transparent marks do not interrupt cursive joining. ZWNJ does.
            if (regex.match(r"(?r)[\p{jt=D}\p{jt=L}\p{jt=C}]\p{jt=T}*", story, endpos=start)
                    and regex.match(r"\p{jt=T}*[\p{jt=D}\p{jt=R}\p{jt=C}]", story, pos=start)):
                joins.add(start)
        previous, start = face, end
    return joins


def _stroke_candidates(samples, size_mm):
    """Keep every persistent ink band until both edges are available."""
    def bands(hits):
        winding = 0
        for y, delta in sorted(hits, key=lambda hit: hit[0]):
            if not winding:
                top = y
            winding += delta
            if not winding and top >= -.35 and y <= .15 and .008 <= y - top <= .24:
                yield (top + y) / 2, y - top

    outer, middle, inner = (list(bands(hits)) for hits in samples)
    for y, thickness in middle:
        support = sum(any(abs(y - other) <= .025 for other, _ in section)
                      for section in (outer, inner))
        if support:
            yield y * size_mm, thickness * size_mm, support


def _join_shift(outgoing, incoming, size_mm):
    """Match stroke centres in mm. Near ties retain the normal baseline."""
    matches = []
    for y, width, support in outgoing:
        for other, thickness, persistence in incoming:
            shift = y - other
            if abs(shift) <= .16 * size_mm:
                score = abs(shift) + .5 * abs(width - thickness) + .02 * size_mm * (4 - support - persistence)
                matches.append((score, shift))
    matches.sort()
    if not matches or (len(matches) > 1 and matches[1][0] - matches[0][0] <= .02 * size_mm):
        return 0.
    return matches[0][1]


def _stroke_edges(ctx, line, pc, size_mm):
    """Measure possible joining strokes just inside the two advance edges."""
    pc.layout_path(ctx, line)
    width = line.get_size()[0] / 131072
    baseline = line.get_baseline() / 131072
    hits = [[[], [], []], [[], [], []]]
    first = previous = (0., 0.)
    for op, points in ctx.copy_path_flat():
        if op == 0:
            first = previous = (points[0] / 128, points[1] / 128 - baseline)
            continue
        x, y = previous
        u, v = first if op == 3 else (points[0] / 128, points[1] / 128 - baseline)
        for i, inset in enumerate((.006, .012, .024)):
            for side, at in enumerate((inset, width - inset)):
                if (x <= at) != (u <= at):
                    hits[side][i].append((y + (v - y) * (at - x) / (u - x), 1 if u > x else -1))
        previous = u, v

    return tuple(list(_stroke_candidates(side, size_mm)) for side in hits)


def _context_width(run, whole, start, end, direction):
    from .typography import is_rtl
    base = "rtl" if is_rtl(direction, whole) else "ltr"
    ctx, line, p, pc = layout(replace(run, direction=base), whole)
    scale = run.font_size_pt * 25.4 / (72 * 131072)
    total = line.get_size()[0] * scale
    rect = p.ffi.new("PangoRectangle *")

    def edge(index):
        if index == 0:
            return total if base == "rtl" else 0.
        if index == len(whole):
            return 0. if base == "rtl" else total
        p.pango.pango_layout_index_to_pos(line.pointer, len(whole[:index].encode()), rect)
        return rect.x * scale

    a, b = edge(start), edge(end)
    anchors = ([], [])
    if whole.startswith("\u200d") or whole.endswith("\u200d"):
        anchors = _stroke_edges(ctx, line, pc, run.font_size_pt * 25.4 / 72)
        if base == "rtl":
            anchors = anchors[::-1]
    return abs(a - b), dict(text=whole, offset_mm=max(0., min(a, b)), width_mm=total), anchors


def _column_starts(steps, paragraphs, gap, count, orphans=1, widows=1, page_height=None):
    """Find the smallest height that can pack legal line ranges into count columns."""
    if count == 1 and page_height is None:
        return [0]
    ends = [0.]
    legal = []
    paragraph_starts = sorted(paragraphs)
    first = 0
    for i, step in enumerate(steps):
        ends.append(ends[-1] + step + (gap if i in paragraphs else 0.))
        if i + 1 in paragraphs or i + 1 == len(steps):
            legal.extend(range(first + orphans, i + 2 - widows))
            legal.append(i + 1)
            first = i + 1

    def pack(height):
        starts = []
        start = 0
        for _ in range(count if page_height is None else len(steps)):
            starts.append(start)
            limit = ends[start] + (gap if start in paragraphs else 0.) + height
            cut = bisect_right(legal, limit + 1e-9, key=ends.__getitem__)
            if not cut or legal[cut - 1] <= start:
                return None
            end = legal[cut - 1]
            if end == len(steps):
                return starts
            # A middle column within one paragraph must satisfy both minima.
            first = paragraph_starts[bisect_right(paragraph_starts, end) - 1]
            if first < start and end - start < max(orphans, widows):
                return None
            start = end
        return None

    if page_height is not None:
        return pack(page_height)
    low, high = max(steps), ends[-1]
    for _ in range(48):
        mid = (low + high) / 2
        if pack(mid):
            high = mid
        else:
            low = mid
    return pack(high)


def _inline_hyphens(node, runs, compiler, raw):
    """Find discretionary offsets in the clean story, independent of style boundaries."""
    from .composition import _locale, _hyphenate
    mode = keyword(compiler.layout_fields[id(node)], "hyphens", "manual", ("auto", "manual"))
    end = 0
    locales = []
    for run in runs:
        option = keyword(compiler.layout_fields[id(run)], "hyphens", mode, ("auto", "manual"))
        end += len(run.content)
        locales.append((end, _locale(run.language or node.language, run) if option == "auto" else None))
    if "\u00ad" not in raw and not any(locale for _, locale in locales):
        return set()
    points = set()
    run_index = removed = 0
    for match in re.finditer(r"\S+", raw):
        start = match.start()
        while start >= locales[run_index][0]:
            run_index += 1
        word = match.group()
        locale = locales[run_index][1]
        marked = _hyphenate(word, locale) if locale and "\u00ad" not in word else word
        pos = start - removed
        for c in marked:
            if c == "\u00ad":
                points.add(pos)
            else:
                pos += 1
        removed += word.count("\u00ad")
    return points


class _Word(NamedTuple):
    end: int
    width: float
    space: float
    step: float
    hard: bool
    base: bool | None
    dash: float | None


def _balanced_rows(node, words, width, indent, hanging, final, greedy):
    """Minimize line count, then squared slack, including the last line."""
    costs = [(0, 0.)] * (len(words) + 1)
    plan = [None] * len(words)
    budget = 2_000_000
    for start in reversed(range(len(words))):
        available = width - (indent if words[start].base is not None else hanging)
        used = step = 0.
        best = None
        for i in range(start, len(words)):
            word = words[i]
            if i > start and word.hard:
                break
            budget -= 1
            if budget < 0:
                reject(node, "Too many candidate lines for text-wrap: balance")
            used += word.width + (word.space if i > start or word.hard else 0.)
            step = max(step, word.step)
            slack = available - used - (word.dash or 0.)
            if slack >= 0 or (best is None and word.dash is None):
                count, cost = costs[i+1]
                penalty = .04 * width * width if word.dash is not None else 0.
                score = count + 1, cost + slack * slack + penalty
                if best is None or score <= best:
                    best = score
                    plan[start] = i+1, step, slack >= 0
            if (final and word.dash is not None) or (used > available and best is not None):
                break
        if best is None:
            plan[start] = greedy(start, width)
            count, cost = costs[plan[start][0]]
            best = count + 1, cost + width * width
        costs[start] = best
    return plan


def _wrap_inline(node, hard_lines, bases, breaks, regions, indent, hanging, grid, gap, dashes, final, band, paginate, balance):
    """Wrap measured, indivisible words at the width of each destination."""
    default_step = line_mm(node)
    words, pieces = [], []
    for i, line in enumerate(hard_lines):
        first = len(pieces)
        pieces.extend(line)
        cuts = [first] + [k for k in range(first + 1, len(pieces)) if k in breaks] + [len(pieces)]
        for a, b in zip(cuts, cuts[1:]):
            group = pieces[a:b]
            space = group[0][2] if group else 0.
            words.append(_Word(b, sum(r[2] + r[3] for r in group) - space, space,
                              grid or max((line_mm(r[0]) for r in group), default=default_step),
                              a == first, bases.get(i) if a == first else None, dashes.get(b)))

    def greedy(start, width):
        word = words[start]
        available = width - (indent if word.base is not None else hanging)
        used, step, end = word.width + (word.space if word.hard else 0.), word.step, start + 1
        best = None
        while True:
            dash = words[end-1].dash
            if final and dash is not None and (used <= available or not best):
                return end, step, used <= available
            if used + (dash or 0.) <= available:
                best = end, step, True
            if used > available and (best or dash is None):
                return best or (end, step, False)
            if end == len(words) or words[end].hard:
                return best or (end, step, False)
            nxt = words[end]
            used += nxt.space + nxt.width
            step = max(step, nxt.step)
            end += 1

    row = greedy
    if balance:
        width = regions[0][0]
        if band or not math.isfinite(width) or any(abs(r[0] - width) > 1e-8 for r in regions):
            reject(node, "Balanced text requires equal finite widths without wrap-around")
        plan = _balanced_rows(node, words, width, indent, hanging, final, greedy)

        def row(start, width):
            return plan[start]

    lines, paragraphs, wrapped, slots = [], {}, set(), []
    start = skipped = 0
    repeat = band is not None and paginate
    for owner, (width, height, minima) in enumerate(cycle(regions) if repeat else regions):
        pos, used, rows = start, 0., []
        while pos < len(words):
            y = used + (gap if rows and words[pos].base is not None else 0.)
            # A taller run may narrow the clear interval. Grow the sampled
            # band monotonically so a word near the edge cannot oscillate.
            sample = words[pos].step
            while True:
                x, measure = band(owner, width, y, sample) if band else (0., width)
                end, step, fits = row(pos, measure)
                if not band or step <= sample:
                    break
                sample = step
            if height is not None and y + step > height + 1e-9:
                if not rows and not band:
                    reject(node, "Linked frame is shorter than one styled line")
                break
            if band and not fits:
                if measure >= width - 1e-9:
                    reject(node, "Word wider than the styled column")
                skipped += 1
                if skipped > 50000 or words[pos].step <= 0:
                    reject(node, "Excessive blocked lines")
                used += words[pos].step
                continue
            rows.append((pos, end, x, y, measure))
            used = y + step
            pos = end
        if pos < len(words) and words[pos].base is None and rows:
            # Count widow lines at the outgoing measure, as for plain links.
            need = minima.get("widows", 1)
            while need and pos < len(words) and words[pos].base is None:
                pos, _, _ = row(pos, width)
                need -= 1
            first = len(rows) - 1
            while first and words[rows[first][0]].base is None:
                first -= 1
            keep = len(rows) - first - need
            del rows[first + (keep if keep >= minima.get("orphans", 1) else 0):]
        if repeat and owner >= node.text_columns and not rows:
            reject(node, "Line height or paragraph minima prevent pagination")
        for a, b, x, y, measure in rows:
            if words[a].base is not None:
                paragraphs[len(lines)] = words[a].base
            if b < len(words) and not words[b].hard:
                wrapped.add(len(lines))
            line = pieces[words[a-1].end if a else 0:words[b-1].end]
            if line and not words[a].hard:
                line[0] = (*line[0][:2], 0., *line[0][3:])
            lines.append(line)
            slots.append((owner, x, y, measure))
            start = b
        if start == len(words):
            break
    if start != len(words):
        reject(node, "Styled text exceeds its wrap frame")
    return lines, paragraphs, wrapped, slots


def _protrusion(piece, right):
    from .typography import is_rtl
    run, word, _, width, direction, _, context = piece
    rtl = is_rtl(direction, context["text"] if context else word)
    edge = word[0 if rtl == right else -1]
    if edge not in "“”‘’«»‹›（）()[]{}「」『』、。！，：；؟،؛.,:;!?…–—-\"'":
        return 0.
    em = run.font_size_pt * 25.4 / 72
    advance = layout(run, edge)[1].get_size()[0] / 131072 * em
    return min(advance * .5, em * .35, width * .5)


def inline(node, runs, compiler, targets=(), selected=None):
    """Lay out styled fragments on common baselines, preserving logical order."""
    from .typography import is_rtl
    if node.content:
        reject(node, "Use spans without frame content")
    import regex
    from .composition import length
    fields = compiler.layout_fields[id(node)]
    count = node.text_columns
    if "columns" in fields:
        values = fields["columns"].values
        if (len(values) != 1 or not isinstance(values[0], NumberValue) or values[0].unit
                or not values[0].raw.isdecimal() or not 1 <= values[0].value <= 8):
            reject(node, "Expected 1 to 8 columns")
    gutter = node.column_gap_mm
    measure = (node.w_mm - gutter * (count - 1)) / count
    if gutter < 0 or (count > 1 and measure <= 0):
        reject(node, "Invalid column width or gap")
    indent = length(compiler, node, fields, "first-line-indent")
    hanging = length(compiler, node, fields, "hanging-indent")
    paragraph_gap = length(compiler, node, fields, "paragraph-gap")
    grid = length(compiler, node, fields, "baseline-grid")
    largest = max([node.font_size_pt] + [run.font_size_pt for run in runs])
    if max(indent, hanging) and max(indent, hanging) >= measure:
        reject(node, "Paragraph indents must fit the frame")
    if "baseline-grid" in fields:
        if grid <= 0 or grid + 1e-9 < largest * 25.4 / 72:
            reject(node, "Baseline interval must fit the largest span")
        paragraph_gap = math.ceil(paragraph_gap / grid - 1e-9) * grid
    raw = "".join(r.content for r in runs)
    story = raw.replace("\u00ad", "")
    points = _inline_hyphens(node, runs, compiler, raw) if selected is None else selected
    paragraphs = re.split(r"\r\n|[\r\n\x85\u2029]", story)
    rtl = is_rtl(node.direction, paragraphs[0])
    paragraph_lines = {0: rtl}
    shifts = []
    outgoing = []
    dy = 0.
    # A style break must never detach a mark from the base grapheme.
    graphemes = [0] + [m.end() for m in regex.finditer(r"\X", story)]
    # A direction change ends a shaping run without allowing a line break.
    import unicodedata
    breaks = set(_breaks(node, story)).intersection(graphemes)
    points.intersection_update(graphemes)
    points.difference_update(breaks)
    breaks.update(points)
    dashes, offsets = {}, {}
    edges = breaks.copy()
    previous = None
    for i in graphemes[:-1]:
        if i in breaks:
            previous = None
        kind = unicodedata.bidirectional(story[i])
        if kind in ("R", "AL", "L", "EN", "AN"):
            rightward = kind in ("L", "EN", "AN")
            if previous is not None and previous != rightward:
                edges.add(i)
            previous = rightward
    joins = _font_edges(runs, story, graphemes, edges)
    cuts = sorted(edges)
    offset = context_bytes = logical_end = 0
    node.inline_direction = "rtl" if rtl else "ltr"
    lines = [[]]
    space = 0.
    pending = ""
    word_breaks = set()
    for run in runs:
        if run.font_size_pt <= 0:
            reject(run, "Span font size must be positive")
        run.font_features = run.font_features or node.font_features or "kern=1"
        run.language = run.language or node.language
        direction = keyword(compiler.layout_fields[id(run)], "direction", "auto", ("ltr", "rtl", "auto"))
        logical_end += len(run.content.replace("\u00ad", ""))
        limit = graphemes[bisect_left(graphemes, logical_end)]
        while offset < limit:
            pos = bisect_right(cuts, offset)
            left, right = cuts[pos-1:pos+1]
            start, offset = offset, min(limit, right)
            word = story[start:offset]
            if word in ("\n", "\r", "\r\n", "\x85", "\u2028", "\u2029"):
                if word != "\u2028":
                    paragraph_lines[len(lines)] = is_rtl(node.direction, paragraphs[len(paragraph_lines)])
                lines.append([])
                space = 0.
                pending += word
                continue
            if start == left:
                dy = 0.
            show_dash = selected is not None and offset in points
            display = word + "-" if show_dash else word
            context = None
            if left < start or right > offset or left in joins or right in joins:
                prefix = "\u200d" if left in joins else ""
                whole = prefix + story[left:right] + ("\u200d" if right in joins else "")
                if selected is not None and right in points:
                    whole += "-"
                length = len(whole.encode())
                context_bytes += length
                if length > 8192 or context_bytes > 4_000_000:
                    reject(node, "Inline shaping context exceeds limit")
                origin = left - len(prefix)
                # Include synthetic joiners at the outside edges. Shapers
                # can assign them to the same cluster as a visible letter.
                first = 0 if start == left else start - origin
                last = len(whole) if offset == right else offset - origin
                width, context, (entry, exit_y) = _context_width(run, whole, first, last, direction)
                if start == left and left in joins:
                    dy = _join_shift(outgoing, entry, run.font_size_pt * 25.4 / 72)
                if offset == right and right in joins:
                    outgoing = [(y + dy, thickness, support) for y, thickness, support in exit_y]
            else:
                width = layout(run, display)[1].get_size()[0] / 131072 * run.font_size_pt * 25.4 / 72
            if word.isspace() and word[0] not in "\u00a0\u202f\u2007":
                space += width
                pending += word
                continue
            if space or start in breaks:
                word_breaks.add(len(shifts))
            if len(shifts) >= 50000:
                reject(node, "Too many inline fragments")
            shifts.append(dy)
            if offset in points:
                offsets[len(shifts)] = offset
                dashes[len(shifts)] = 0. if show_dash else layout(run, "-")[1].get_size()[0] / 131072 * run.font_size_pt * 25.4 / 72
            lines[-1].append((run, display, space, width, direction, pending + word, context))
            space = 0.
            pending = ""
    frames = [node, *targets]
    paginated = keyword(fields, "paginate", "false", ("true", "false")) == "true"
    band = None
    if id(node) in compiler.exclusions:
        from .composition import interval
        if measure <= 0 or node.h_mm <= 0:
            reject(node, "Styled wrapping requires a fixed frame")
        shape, clearance = compiler.exclusions[id(node)]

        def band(owner, width, y, step):
            if owner >= count:
                return 0., width
            physical = count - 1 - owner if paragraph_lines[0] else owner
            return interval(node, shape, y, step, clearance, physical * (width + gutter), width)

    if targets or band:
        regions = []
        for index, frame in enumerate(frames):
            width = measure if not index else frame.w_mm
            last = bool(targets) and index == len(targets)
            if width <= max(indent, hanging) or (not last and frame.h_mm <= 0):
                reject(frame, "Linked frame must fit the story indents and have positive dimensions")
            limits = paragraph_limits(frame, compiler)
            regions.extend([(width, None if last else frame.h_mm, limits)] * (count if not index else 1))
    else:
        regions = [(measure or math.inf, None, {})]
    lines, paragraph_lines, wrapped, slots = _wrap_inline(
        node, lines, paragraph_lines, word_breaks, regions, indent, hanging, grid, paragraph_gap,
        dashes, selected is not None, band, paginated,
        keyword(fields, "text-wrap", "normal", ("normal", "balance")) == "balance")
    if points and selected is None:
        # Shape the final lines with only the chosen cuts. Unused suggestions
        # must not split ligatures, contextual forms or styled fragments.
        chosen = set()
        index = 0
        for i, line in enumerate(lines):
            index += len(line)
            if i in wrapped and index in offsets:
                chosen.add(offsets[index])
        return inline(node, runs, compiler, targets, chosen)
    for frame in frames:
        frame.inline_direction = node.inline_direction
        frame.kind, frame.fill = "group", None
    steps = [grid or max((line_mm(r) for r, *_ in line), default=line_mm(node)) for line in lines]
    if paginated and (not node.id or measure <= 0 or node.h_mm <= 0 or "auto-height" in fields):
        reject(node, "Pagination requires a named fixed text frame")
    if targets or band:
        starts = [i for i, slot in enumerate(slots) if not i or slot[0] != slots[i-1][0]]
    else:
        starts = _column_starts(steps, paragraph_lines, paragraph_gap, count,
                                page_height=node.h_mm if paginated else None, **paragraph_limits(node, compiler))
    if not starts:
        reject(node, "Line height or paragraph minima prevent pagination")
    starts = set(starts)
    if paginated:
        compiler.inline_breaks[id(node)] = [0]
    column = -1
    y = 0.
    heights = [0.] * len(frames)
    destination = fragment_index = 0
    last_fragment = None
    paragraph_start = None
    optical = keyword(fields, "optical-margin", "none", ("auto", "none")) == "auto"
    kashida = keyword(fields, "text-justify", "inter-word", ("inter-word", "kashida")) == "kashida"
    if (optical or kashida) and measure <= 0:
        reject(node, "Specify a width for optical margins and kashida")
    for i, line in enumerate(lines):
        if i in starts:
            y = 0.
            if targets or band:
                owner = slots[i][0]
                destination = max(0, owner - count + 1) if targets else 0
                # Paginated exclusions cycle through the original column widths.
                measure = regions[owner % len(regions)][0]
                column = owner % count if not destination else 0
                if destination:
                    paragraph_start = "rtl" if rtl else "ltr"
            else:
                column = (column + 1) % count
            page_break = i and column == 0
            if paginated and band:
                page_break = slots[i][0] // count >= len(compiler.inline_breaks[id(node)])
            if paginated and page_break:
                compiler.inline_breaks[id(node)].append(len(node.children))
                paragraph_start = "rtl" if rtl else "ltr"
            offset_x = 0. if destination else (count - 1 - column if paragraph_lines[0] else column) * (measure + gutter)
        if i in paragraph_lines:
            if i not in starts:
                y += paragraph_gap
            rtl = paragraph_lines[i]
            paragraph_start = "rtl" if rtl else "ltr"
        line_x = 0.
        if band:
            _, line_x, y, measure = slots[i]
        inset = indent if i in paragraph_lines else hanging
        size = largest if grid else max((r.font_size_pt for r, *_ in line), default=node.font_size_pt)
        extent = sum(gap + width for _, _, gap, width, *_ in line)
        left = right = 0.
        if optical and line:
            for piece, x in zip(line, _inline_positions(node, line, rtl)):
                if x < 1e-8:
                    left = _protrusion(piece, False)
                if abs(x + piece[3] - extent) < 1e-8:
                    right = _protrusion(piece, True)
        spare = max(0., measure + left + right - inset - extent)
        elongated = {}
        shift = spare * {"center": .5, "right": 1, "start": rtl, "justify": rtl, "end": not rtl}.get(node.text_align, 0)
        gaps = sum(part[2] > 0 for part in line[1:])
        if i in wrapped and node.text_align == "justify" and gaps:
            if kashida:
                from .typography import elongate
                for j, (r, word, gap, width, direction, reading, context) in enumerate(line):
                    if context or fragment_index + j + 1 in dashes:
                        continue
                    display = elongate(word)
                    if display:
                        _, shaped, p, _ = layout(r, display)
                        advance = shaped.get_size()[0] / 131072 * r.font_size_pt * 25.4 / 72
                        if 0 < advance - width <= spare and not p.pango.pango_layout_get_unknown_glyphs_count(shaped.pointer):
                            spare -= advance - width
                            line[j] = (r, word, gap, advance, direction, reading, context)
                            elongated[fragment_index + j] = display
            line = [line[0]] + [(r, word, gap + spare / gaps if gap else 0., width, direction, reading, context)
                                for r, word, gap, width, direction, reading, context in line[1:]]
            shift = 0.
        if not rtl:
            shift += inset
        shift -= left
        positions = _inline_positions(node, line, rtl)
        for (run, word, _, width, direction, reading, context), x in zip(line, positions):
            fragment = replace(run, id=f"{run.id}__{fragment_index}", content=word,
                               x_mm=offset_x + line_x + x + shift, y_mm=y + (size-run.font_size_pt)*.85*25.4/72 + shifts[fragment_index],
                               w_mm=0., h_mm=0., text_align="left", reading_text=reading,
                               shape_context=context, paragraph_direction=paragraph_start,
                               discretionary_hyphen=fragment_index + 1 in dashes,
                               direction="rtl" if is_rtl(direction, context["text"] if context else word) else "ltr")
            paragraph_start = None
            compiler._layout_text_node(fragment)
            if fragment_index in elongated:
                fragment.wrapped_lines = [elongated[fragment_index]]
            fragment.w_mm = width
            frames[destination].children.append(fragment)
            if id(run) in compiler.inline_notes:
                _, text, index, previous = compiler.inline_notes[id(run)]
                compiler.footnote_anchors.pop(id(previous), None)
                compiler.footnote_anchors[id(fragment)] = (index, text)
                compiler.inline_notes[id(run)] = (run, text, index, fragment)
            fragment_index += 1
            last_fragment = fragment
        y += steps[i]
        heights[destination] = max(heights[destination], y)
    if last_fragment:
        last_fragment.reading_text += pending
    for frame, used_height in zip(frames, heights):
        auto = keyword(compiler.layout_fields[id(frame)], "auto-height", "false", ("true", "false")) == "true"
        if not auto and frame.h_mm and used_height > frame.h_mm + 1e-9 and frame.overflow == "error":
            reject(frame, "Styled text exceeds its frame")
        if auto or not frame.h_mm:
            frame.h_mm = used_height
