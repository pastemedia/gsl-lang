"""Keep page-local marked content IDs in paint order and sort the logical children."""
import re
import regex
from pypdf.generic import (
    ArrayObject as Array, BooleanObject, DictionaryObject as Dict,
    NameObject as Name, NumberObject as Num, TextStringObject as Text,
)

from ..diagnostics import Diagnostic, GSLError
from ..typography import shaped


def fail(message, node=None):
    raise GSLError([Diagnostic("GSL-PDF-TAGS", "error", message, node_id=node)])


def dictionary(**kwargs):
    return Dict({Name("/" + k): v for k, v in kwargs.items()})


def _missing_glyphs(node):
    return node.missing_glyphs or any(_missing_glyphs(child) for child in node.children)


def begin(canvas, records, node, opacity, parent):
    """Return True when this node owns the marked sequence, including descendants."""
    if node.kind == "group" and node.reading_text is None:
        return False
    role = None
    if opacity > 0:
        if parent and parent.inline_direction:
            role = "Span"
        elif node.cell:
            role = "TH" if node.cell[0] == 1 else "TD"
        elif node.kind == "text" or node.reading_text is not None:
            role = f"H{node.bookmark_level}" if node.bookmark_level else "P"
            if node.href or node.link_page or node.line_links:
                role = "Link"
        elif node.alt:
            role = "Figure"
        elif node.kind in ("image", "barcode", "qrcode") and node.alt is None:
            fail('Supply alt text or alt: "" for a decorative image or code', node.id)
    if role:
        replacement = ""
        if role != "Figure":
            content = node.reading_text if node.reading_text is not None else node.content
            replacement = f" /ActualText <FEFF{content.encode('utf-16-be').hex()}>"
        # Poppler reads inline ActualText on Span. Preserve the semantic
        # role on the structure element associated with this MCID.
        tag = "Span" if replacement else role
        canvas.addLiteral(f"/{tag} <</MCID {len(records)}{replacement}>> BDC")
        records.append((role, node, parent))
    else:
        canvas.addLiteral("/Artifact BMC")
    return True


def validate(path, checker):
    import subprocess
    try:
        result = subprocess.run([checker, "-f", "ua1", "--format", "text", str(path.resolve())],
                                capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        fail(f"Cannot run veraPDF: {exc}")
    if result.returncode or not re.fullmatch(r"PASS [^\r\n]+ ua1", result.stdout.strip()):
        fail(f"PDF/UA-1 validation failed: {result.stdout} {result.stderr}")


def _rtl_language(language):
    parts = language.lower().split("-")
    script = next((part for part in parts[1:] if len(part) == 4 and part.isalpha()), None)
    if script:
        return script in {"arab", "hebr", "thaa", "syrc", "nkoo", "adlm", "rohg"}
    return parts[0] in {"ar", "he", "fa", "ur", "ps", "yi", "dv", "sd", "ug", "ckb"}


def _readable(text):
    return bool(regex.search(r"[^\s\p{Cc}\p{Cf}\p{Default_Ignorable_Code_Point}\u2800]", text))


def _check_language(node):
    if node.language is None:
        return
    if node.language.lower().split("-")[0] == "und":
        fail("Undetermined text language", node.id)
    if not re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*", node.language):
        fail("Invalid text language", node.id)


def _check_controls(text, node):
    stack = []
    for c in text:
        if c in "\u202a\u202b\u202d\u202e":
            stack.append("\u202c")
        elif c in "\u2066\u2067\u2068":
            stack.append("\u2069")
        elif c in "\u202c\u2069":
            if not stack or stack.pop() != c:
                fail("Unbalanced bidi controls", node)
        elif c in "\r\n\x85\u2029" and stack:
            fail("Unbalanced bidi controls", node)
    if stack:
        fail("Unbalanced bidi controls", node)


def _check_paragraph(parts, node):
    reading = "".join(parts)
    _check_controls(reading, node)
    if not _readable(reading):
        fail("Empty inline paragraph", node)


def needs_anchor(node):
    return bool(node.reading_text or (node.kind == "text" and node.content and shaped(node)))


def _anchor_font(writer):
    """A space gives path-only ActualText a text position for PDF extractors."""
    from pypdf.generic import DecodedStreamObject, FloatObject
    glyph = DecodedStreamObject()
    glyph.set_data(b"1000 0 d0")
    matrix = Array([FloatObject(v) for v in (.001, 0, 0, .001, 0, 0)])
    return writer._add_object(dictionary(
        Type=Name("/Font"), Subtype=Name("/Type3"), FontMatrix=matrix,
        FontBBox=Array(map(Num, [0, 0, 1000, 1000])), Encoding=Name("/WinAnsiEncoding"),
        FirstChar=Num(32), LastChar=Num(32), Widths=Array([Num(1000)]),
        CharProcs=dictionary(space=writer._add_object(glyph)), Resources=Dict()))


def validate_language(language):
    if not re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*", language) or language.lower().split("-")[0] == "und":
        fail("Tagged PDF needs an explicit language such as en or fr-CA")


def attach(writer, records, language, title, pdf_ua=False):
    validate_language(language)
    from xml.sax.saxutils import escape
    from pypdf.generic import DecodedStreamObject
    if not _readable(title) or any(ord(ch) < 32 for ch in title):
        fail("Expected a nonempty document title without control characters")
    if pdf_ua:
        _check_controls(title, "document title")
    writer.add_metadata({"/Title": title})
    declaration = "<pdfuaid:part>1</pdfuaid:part>" if pdf_ua else ""
    metadata = DecodedStreamObject()
    metadata.update(dictionary(Type=Name("/Metadata"), Subtype=Name("/XML")))
    metadata.set_data(f"""<x:xmpmeta xmlns:x="adobe:ns:meta/">
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:pdfuaid="http://www.aiim.org/pdfua/ns/id/">
<dc:title><rdf:Alt><rdf:li xml:lang="x-default">{escape(title)}</rdf:li></rdf:Alt></dc:title>
<dc:language><rdf:Bag><rdf:li>{language}</rdf:li></rdf:Bag></dc:language>{declaration}
</rdf:Description></rdf:RDF></x:xmpmeta>""".encode())
    writer.root_object[Name("/Metadata")] = writer._add_object(metadata)
    root = dictionary(Type=Name("/StructTreeRoot"), K=Array())
    tree = writer._add_object(root)
    catalog = writer.root_object
    if _rtl_language(language) and catalog.get("/PageLayout") == "/TwoPageRight":
        catalog[Name("/PageLayout")] = Name("/TwoPageLeft")
    catalog.update(dictionary(StructTreeRoot=tree, Lang=Text(language),
                              MarkInfo=dictionary(Marked=BooleanObject(True)),
                              ViewerPreferences=dictionary(DisplayDocTitle=BooleanObject(True),
                                  Direction=Name("/R2L" if _rtl_language(language) else "/L2R"))))

    def child(parent, role, **fields):
        elem = dictionary(Type=Name("/StructElem"), S=Name("/" + role), P=parent, K=Array(), **fields)
        ref = writer._add_object(elem)
        parent.get_object()["/K"].append(ref)
        return ref

    doc = child(tree, "Document")
    numbers = Array()
    objects = []
    previous_heading = 0
    meaningful = False
    anchor_font = None
    for index, entries in enumerate(records):
        page = writer.pages[index]
        pg = page.indirect_reference
        if any(needs_anchor(n) for _, n, _ in entries):
            if anchor_font is None:
                anchor_font = _anchor_font(writer)
            resources = page["/Resources"]
            if "/Font" not in resources:
                resources[Name("/Font")] = Dict()
            resources["/Font"][Name("/GSLAnchor")] = anchor_font
        page.update(dictionary(StructParents=Num(index), Tabs=Name("/S")))
        section = child(doc, "Sect", Pg=pg)
        parents = Array()
        numbers.extend([Num(index), parents])
        annotations = iter(page.get("/Annots", []))
        table_id = row_id = inline_parent = ruby_id = None
        ordered = []
        for mcid, (role, node, parent) in enumerate(entries):
            container = section
            attrs = {"Pg": pg}
            if node.language:
                attrs["Lang"] = Text(node.language)
            if pdf_ua:
                _check_language(node)
                if role == "Figure" and not _readable(node.alt):
                    fail("Empty figure description", node.id)
                if role == "Span":
                    logical = (node.reading_text or "").strip()
                    display = logical + "-" if node.discretionary_hyphen else logical
                    if not logical or display != node.content.strip():
                        fail("Inline replacement text differs from content", node.id)
                if role != "Span":
                    _check_controls(node.alt if role == "Figure" else node.reading_text or node.content, node.id)
            if role != "Figure" and not node.cell:
                from ..typography import is_rtl
                direction = node.children[0].direction if node.reading_text and node.children else node.direction
                rtl = is_rtl(direction, node.reading_text or node.content)
                attrs["A"] = dictionary(O=Name("/Layout"), WritingMode=Name("/RlTb" if rtl else "/LrTb"))
            if pdf_ua and _missing_glyphs(node):
                fail("Tagged text contains missing glyphs", node.id)
            if role == "Span":
                if inline_parent is not parent:
                    if pdf_ua:
                        _check_language(parent)
                        parts = []
                        for c in parent.children:
                            if c.paragraph_direction and parts:
                                _check_paragraph(parts, parent.id)
                                parts = []
                            parts.append(c.reading_text or c.content)
                        _check_paragraph(parts, parent.id)
                if inline_parent is not parent or node.paragraph_direction:
                    inline_parent = parent
                    base = node.paragraph_direction or parent.inline_direction
                    mode = "/RlTb" if base == "rtl" else "/LrTb"
                    if parent.writing_mode == "vertical-rl":
                        mode = "/TbRl"
                    ruby_id = None
                    paragraph = child(section, "P", Pg=pg, A=dictionary(O=Name("/Layout"), WritingMode=Name(mode)))
                    if parent.language:
                        paragraph.get_object()[Name("/Lang")] = Text(parent.language)
                    ordered.append((parent.reading_order, paragraph, parent))
                # Promote a common span language only when the author left
                # the frame language open. Mixed paragraphs keep local tags.
                if not parent.language:
                    elem = paragraph.get_object()
                    if not elem["/K"] and node.language:
                        elem[Name("/Lang")] = Text(node.language)
                    elif elem.get("/Lang", "").lower() != (node.language or "").lower():
                        elem.pop("/Lang", None)
                container = paragraph
                if parent.writing_mode == "vertical-rl" and abs(node.rotate_deg) != 90:
                    attrs["A"][Name("/WritingMode")] = Name("/TbRl")
                if node.ruby_id:
                    if node.ruby_role not in ("RB", "RT"):
                        fail("Invalid ruby role", node.id)
                    if node.ruby_id != ruby_id:
                        ruby = child(paragraph, "Ruby", Pg=pg)
                        ruby_role = None
                    if ruby_role != node.ruby_role:
                        ruby_role = node.ruby_role
                        ruby_part = child(ruby, ruby_role, Pg=pg)
                    container = ruby_part
                ruby_id = node.ruby_id
            if node.cell:
                r, _, rs, cs = node.cell
                if table_id is not parent or table_id is None:
                    table = child(section, "Table", Pg=pg)
                    table_id, row_id = parent, None
                    ordered.append((parent.reading_order if parent else None, table, parent or node))
                if row_id != r:
                    row = child(table, "TR", Pg=pg)
                    row_id = r
                container = row
                attrs["A"] = dictionary(O=Name("/Table"), RowSpan=Num(rs), ColSpan=Num(cs))
                if role == "TH":
                    attrs["A"][Name("/Scope")] = Name("/Column")
            if role == "Figure":
                attrs["Alt"] = Text(node.alt)
            else:
                attrs["ActualText"] = Text(node.reading_text if node.reading_text is not None else node.content)
            ref = child(container, role, **attrs)
            if not node.cell and role != "Span":
                ordered.append((node.reading_order, ref, node))
            if pdf_ua and role in ("Link", "TH") and not _readable(node.content):
                fail(f"Empty {role} label on page {index + 1}", node.id)
            meaningful |= _readable(node.alt or node.reading_text or node.content or "")
            parents.append(ref)
            kids = ref.get_object()["/K"]
            kids.append(Num(mcid))
            if role == "Link":
                description = node.link_description or node.content
                if pdf_ua and node.link_description:
                    if not _readable(description):
                        fail("Empty link description", node.id)
                    _check_controls(description, node.id)
                for _ in range(len(node.line_links) or 1):
                    annotation = next(annotations, None)
                    if annotation is None:
                        fail("Missing link annotation", node.id)
                    key = Num(len(records) + len(objects))
                    annotation.get_object().update(dictionary(StructParent=key, Contents=Text(description)))
                    kids.append(dictionary(Type=Name("/OBJR"), Obj=annotation, Pg=pg))
                    objects.append((key, ref))
        ordered.sort(key=lambda item: item[0] or 1000001)
        section.get_object()[Name("/K")] = Array([ref for _, ref, _ in ordered])
        if pdf_ua:
            last = previous_node = None
            for rank, ref, node in ordered:
                if rank is not None and rank == last and previous_node is not node:
                    fail(f"Duplicate reading-order {rank} on page {index + 1}", node.id)
                last, previous_node = rank, node
                role = ref.get_object()["/S"]
                if role.startswith("/H") and role[2:].isdigit():
                    level = int(role[2:])
                    if level > previous_heading + 1 or not _readable(node.content):
                        fail(f"Empty or skipped H{level} in reading order on page {index + 1}", node.id)
                    previous_heading = level
        if next(annotations, None) is not None:
            fail("Unmatched link annotation")
    if pdf_ua and not meaningful:
        fail("Document has no readable text or described figures")
    for key, ref in objects:
        numbers.extend([key, ref])
    root.update(dictionary(ParentTree=writer._add_object(dictionary(Nums=numbers)),
                           ParentTreeNextKey=Num(len(records) + len(objects))))
