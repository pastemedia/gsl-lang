"""Plan ordered image rows and page breaks for illustrated chapters."""
from dataclasses import dataclass

from .autonomous import fail
from .gir import GIRNode
from .publishing import line_mm
from .text_layout import layout_text
from .typography import wrap


@dataclass(frozen=True)
class Cell:
    item: dict
    x: float
    width: float
    caption_height: float


@dataclass(frozen=True)
class Row:
    cells: list[Cell]
    image_height: float
    height: float

    def resized(self, scale):
        h = self.image_height*scale
        return Row(self.cells, h, self.height-self.image_height+h)

    def minimum_scale(self):
        return max(8/min(self.image_height, self.image_height*c.item["width_mm"]/c.item["height_mm"])
                   for c in self.cells)


def _row(items, width, font, pt):
    gap = min(5., width*.04)
    available = width-gap*(len(items)-1)
    aspects = [i["width_mm"]/i["height_mm"] for i in items]
    height = min(available/sum(aspects), *(i["height_mm"] for i in items))
    extra = max(0., available-height*sum(aspects))/len(items)
    cells, x, cost = [], 0., 1.
    for item, aspect in zip(items, aspects):
        if min(height, height*aspect) < 8:
            return None
        slot = height*aspect+extra
        caption_height = 0.
        if item["caption"]:
            caption = GIRNode("caption", "text", w_mm=round(slot, 6),
                              font_family=font, font_size_pt=pt,
                              content=item["caption"])
            layout_text(caption, lambda code, message, span: fail(message))
            if caption.overflowed:
                return None
            count = len(caption.wrapped_lines)
            if len(items) > 1 and count > 3:
                return None
            # Reserve both the physical line height and the preview's rounded pixel height.
            preview = max(6, round(pt*96/72))*caption.line_height*25.4/96
            caption_height = count*max(line_mm(caption), preview)+.5
            cost += .12*(count-1)
        cells.append(Cell(item, x, slot, caption_height))
        x += slot+gap
        # Penalize sacrificing an image's available size to squeeze in neighbours.
        cost += 2*(1-height/item["height_mm"])**2
    captions = max(c.caption_height for c in cells)
    return Row(cells, height, height+(captions+2 if captions else 0)), cost


def plan_rows(items, width, opening, continuation, font, pt):
    """Minimize row count, scale loss and caption wrapping without reordering."""
    n = len(items)
    scores, choices = [float("inf")]*n+[0.], [None]*n
    for start in reversed(range(n)):
        limit = continuation if start else opening
        for end in range(start+1, min(start+3, n)+1):
            option = _row(items[start:end], width, font, pt)
            if option is None:
                continue
            row, cost = option
            if row.height > limit:
                # Shrink the images together to preserve type size and the story budget.
                height = row.image_height-(row.height-limit)
                if height/row.image_height < row.minimum_scale():
                    continue
                cost += 2*len(row.cells)*(1-height/row.image_height)**2
                row = row.resized(height/row.image_height)
            if cost+scores[end] < scores[start]:
                scores[start], choices[start] = cost+scores[end], row
    if not choices[0]:
        fail("No room for the illustrations and captions in " + items[0]["chapter"])
    rows, index = [], 0
    while index < n:
        row = choices[index]
        rows.append(row)
        index += len(row.cells)
    return rows


def fit_opening(row, body, width, available, font, pt):
    """Keep a short book chapter on one page without reducing its type size."""
    frame = GIRNode("story", "text", content=body, font_family=font, font_features="kern=1",
                    font_size_pt=pt, line_height=1.4, w_mm=round(width, 6))
    preview = max(6, round(pt*96/72))*frame.line_height*25.4/96
    lines = len(wrap(frame))
    needed = lines*max(line_mm(frame), preview)+.01
    scale = 1+(available-row.height-needed)/row.image_height
    if max(.55, row.minimum_scale()) <= scale < 1:
        return row.resized(scale)
    return row


def gallery_pages(rows, height, gap=6.):
    """Minimize page count, then balance unused space across gallery pages."""
    n = len(rows)
    scores, breaks = [(float("inf"), 0.)]*n+[(0, 0.)], [None]*n
    for start in reversed(range(n)):
        used, pictures, minimum = -gap, 0., .82
        for end in range(start+1, n+1):
            row = rows[end-1]
            used += row.height+gap
            pictures += row.image_height
            minimum = max(minimum, row.minimum_scale())
            scale = min(1., 1+(height-used)/pictures)
            if scale < minimum-1e-9:
                break
            pages, waste = scores[end]
            score = pages+1, waste+(height-used)**2
            if score < scores[start]:
                scores[start], breaks[start] = score, (end, scale)
    index = 0
    while index < n:
        if breaks[index] is None:
            fail("A gallery row exceeds the available page height")
        end, scale = breaks[index]
        group = [r.resized(scale) for r in rows[index:end]]
        padding = (height-sum(r.height for r in group)-gap*(len(group)-1))/(len(group)+1)
        y, page = padding, []
        for row in group:
            page.append((y, row))
            y += row.height+gap+padding
        yield page
        index = end
