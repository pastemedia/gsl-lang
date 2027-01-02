"""Fixed-layout EPUB 3 with one self-contained SVG per XHTML document."""
from datetime import datetime, timezone
from html import escape
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from ..diagnostics import Diagnostic, GSLError
from ..display import display_list, text_frames
from ..publishing import line_mm, valid_web_link
from .svg_exporter import export_svg_string


CONTAINER = """<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="book/package.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def error(reason):
    raise GSLError([Diagnostic("GSL-EPUB-001", "error", reason)])


def html(title, language, body, viewport=""):
    return (f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'lang="{language}" xml:lang="{language}"><head><title>{escape(title)}</title>{viewport}'
            f'</head><body style="margin:0">{body}</body></html>')


def page_content(gir, number, headings, language, offset, nested):
    page = gir.pages[number - 1]
    box = page.trim_box
    width, height = [max(1, round(v * 96 / 25.4)) for v in (box.w_mm, box.h_mm)]
    viewport = f'<meta name="viewport" content="width={width}, height={height}"/>'
    svg = export_svg_string(gir, number - 1).split("?>", 1)[-1].strip()
    svg = re.sub(r'width="[^"]+" height="[^"]+"', f'width="{width}" height="{height}"', svg, count=1)
    links = []
    for layer in display_list(page):
        if layer.opacity <= 0:
            continue
        for node, corner, axis in text_frames(layer.nodes):
            if node.bookmark_level:
                headings.append((node.bookmark_level + int(nested), number + offset, node.content))
            if not (node.href or node.link_page or node.line_links):
                continue
            if node.href and not valid_web_link(node.href):
                error("Invalid web address")
            step = line_mm(node) if node.line_links else node.h_mm
            if min(node.w_mm, step) <= 0:
                error("Links need a positive text frame")
            for row, target in enumerate(node.line_links or [node.link_page]):
                if not node.href and not 1 <= target <= len(gir.pages):
                    error("Unknown page destination")
                url = node.href or f"p{target + offset}.xhtml"
                points = [corner + axis * complex(x * node.w_mm, (row + y) * step)
                          for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
                coords = " ".join(f"{p.real:.5f},{p.imag:.5f}" for p in points)
                label = node.content if not node.line_links else f"Page {target}"
                links.append(f'<a href="{escape(url)}"><title>{escape(label)}</title>'
                             f'<polygon fill="transparent" points="{coords}"/></a>')
    artwork = svg.removesuffix("</svg>") + "".join(links) + "</svg>"
    return html(page.id, language, artwork, viewport)


def navigation(headings, pages, language):
    nav = ET.Element("nav", {"epub:type": "toc"})
    ET.SubElement(nav, "h1").text = "Contents"
    stack = [(0, nav)]
    for level, number, title in headings or [(1, i, p.id) for i, p in enumerate(pages, 1)]:
        while len(stack) > 1 and stack[-1][0] >= level:
            stack.pop()
        parent = stack[-1][1]
        listing = parent.find("ol")
        if listing is None:
            listing = ET.SubElement(parent, "ol")
        entry = ET.SubElement(listing, "li")
        ET.SubElement(entry, "a", href=f"p{number}.xhtml").text = title
        stack.append((level, entry))
    listing = "".join(f'<li><a href="p{i}.xhtml">{i}</a></li>' for i in range(1, len(pages) + 1))
    body = ET.tostring(nav, encoding="unicode") + f'<nav epub:type="page-list"><ol>{listing}</ol></nav>'
    return html("Contents", language, body)


def export_epub(gir, out_path, *, title=None, language="und", strict=False, chapters=(), facing=False):
    """Append independently compiled chapters, retaining each document's asset root."""
    documents = (gir, *chapters)
    for document in documents:
        document.page_at(0)
        if strict:
            from ..preflight import enforce_output
            enforce_output(document, strict=True)
    title = gir.id if title is None else title.strip()
    if not title or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", language):
        error("Supply a title and a language tag such as en or fr-CA")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sources = ",".join(f"{doc.id}:{doc.source_hash}" for doc in documents)
    if facing:
        sources += ":facing"
    spread = '<meta property="rendition:spread">both</meta>' if facing else ""
    identifier = uuid5(NAMESPACE_URL, f"gsl:{sources}:{title}:{language}")
    try:
        modified = datetime.fromtimestamp(int(os.environ["SOURCE_DATE_EPOCH"]), timezone.utc) \
            if "SOURCE_DATE_EPOCH" in os.environ else datetime.now(timezone.utc)
    except (ValueError, OverflowError, OSError):
        error("Invalid SOURCE_DATE_EPOCH")
    with TemporaryDirectory(dir=out.parent) as tmp:
        staged = Path(tmp) / "book.epub"
        with ZipFile(staged, "w") as book:
            book.writestr(ZipInfo("mimetype"), "application/epub+zip", compress_type=ZIP_STORED)

            def write(name, xml):
                try:
                    ET.fromstring(xml)
                except ET.ParseError as exc:
                    error(f"Invalid XML in {name}: {exc}")
                book.writestr(ZipInfo(name), xml, compress_type=ZIP_DEFLATED)

            write("META-INF/container.xml", CONTAINER)
            manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>']
            spine, headings = [], []
            nested = len(documents) > 1
            pages = []
            for document in documents:
                offset = len(pages)
                if nested:
                    headings.append((1, offset + 1, document.id))
                for number, page in enumerate(document.pages, 1):
                    i = offset + number
                    content = page_content(document, number, headings, language, offset, nested)
                    write(f"book/p{i}.xhtml", content)
                    manifest.append(f'<item id="p{i}" href="p{i}.xhtml" '
                                    'media-type="application/xhtml+xml" properties="svg"/>')
                    side = "right" if i % 2 else "left"
                    position = f' properties="page-spread-{side}"' if facing else ""
                    spine.append(f'<itemref idref="p{i}"{position}/>')
                    pages.append(page)
            write("book/nav.xhtml", navigation(headings, pages, language))
            write("book/package.opf", f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0"
unique-identifier="uid" xml:lang="{language}">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="uid">urn:uuid:{identifier}</dc:identifier>
<dc:title>{escape(title)}</dc:title><dc:language>{language}</dc:language>
<meta property="dcterms:modified">{modified:%Y-%m-%dT%H:%M:%SZ}</meta>
<meta property="rendition:layout">pre-paginated</meta>{spread}
</metadata><manifest>{''.join(manifest)}</manifest><spine>{''.join(spine)}</spine></package>""")
        staged.replace(out)
    return out
