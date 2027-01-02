"""Add document navigation after all PDF page references are available."""
from cmath import rect
from math import radians

from ..diagnostics import Diagnostic, GSLError
from ..display import display_list, rotation_center
from ..publishing import line_mm, valid_web_link


def _frames(nodes, origin=0j, axis=1):
    for node in nodes:
        if node.opacity <= 0:
            continue
        pivot = complex(*rotation_center(node))
        rotated = axis * rect(1, radians(node.rotate_deg))
        corner = origin + axis * pivot + rotated * (complex(node.x_mm, node.y_mm) - pivot)
        if node.kind == "text":
            yield node, corner, rotated
        yield from _frames(node.children, corner, rotated)


def attach_navigation(writer, pages, boxes, interactive):
    if interactive:
        from pypdf.annotations import Link
    ancestors = []
    for index, page in enumerate(pages):
        left, _, _, top = boxes[index][0]
        for layer in display_list(page):
            if layer.opacity <= 0:
                continue
            for node, corner, axis in _frames(layer.nodes):
                if node.bookmark_level:
                    while ancestors and ancestors[-1][0] >= node.bookmark_level:
                        ancestors.pop()
                    parent = ancestors[-1][1] if ancestors else None
                    item = writer.add_outline_item(title=node.content, page_number=index, parent=parent)
                    ancestors.append((node.bookmark_level, item))
                if not interactive or not (node.href or node.link_page or node.line_links):
                    continue
                if node.href and not valid_web_link(node.href):
                    raise GSLError([Diagnostic("GSL-PDF-LINK", "error", "Invalid PDF hyperlink",
                                               node.source_span, node.id)])
                height = line_mm(node) if node.line_links else node.h_mm
                if min(node.w_mm, height) <= 0:
                    raise GSLError([Diagnostic("GSL-PDF-LINK", "error", "Link needs a positive text frame",
                                               node.source_span, node.id)])
                for row, target in enumerate(node.line_links or [node.link_page]):
                    if not node.href and not 1 <= target <= len(pages):
                        raise GSLError([Diagnostic("GSL-PDF-LINK", "error", "Page destination out of range",
                                                   node.source_span, node.id)])
                    points = [corner + axis * complex(x, y * height)
                              for x in (0, node.w_mm) for y in (row, row + 1)]
                    xs = [left + p.real * 72 / 25.4 for p in points]
                    ys = [top - p.imag * 72 / 25.4 for p in points]
                    bounds = (min(xs), min(ys), max(xs), max(ys))
                    action = {"url": node.href} if node.href else {"target_page_index": target - 1}
                    writer.add_annotation(index, Link(rect=bounds, **action))
