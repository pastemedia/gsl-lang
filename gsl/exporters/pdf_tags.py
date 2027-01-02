"""Build PDF logical structure in paint order, with page-local marked content IDs."""
import re
from pypdf.generic import (
    ArrayObject as Array, BooleanObject, DictionaryObject as Dict,
    NameObject as Name, NumberObject as Num, TextStringObject as Text,
)

from ..diagnostics import Diagnostic, GSLError


def fail(message, node=None):
    raise GSLError([Diagnostic("GSL-PDF-TAGS", "error", message, node_id=node)])


def dictionary(**kwargs):
    return Dict({Name("/" + k): v for k, v in kwargs.items()})


def begin(canvas, records, node, opacity, parent):
    """Return True when this node owns the marked sequence, including descendants."""
    if node.kind == "group" and node.reading_text is None:
        return False
    role = None
    if opacity > 0:
        if node.cell:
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
        canvas.addLiteral(f"/{role} <</MCID {len(records)}{replacement}>> BDC")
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


def attach(writer, records, language, title, pdf_ua=False):
    if not re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*", language) or language.lower() == "und":
        fail("Tagged PDF needs an explicit language such as en or fr-CA")
    from xml.sax.saxutils import escape
    from pypdf.generic import DecodedStreamObject
    if not title.strip() or any(ord(ch) < 32 for ch in title):
        fail("Expected a nonempty document title without control characters")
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
    catalog.update(dictionary(StructTreeRoot=tree, Lang=Text(language),
                              MarkInfo=dictionary(Marked=BooleanObject(True)),
                              ViewerPreferences=dictionary(DisplayDocTitle=BooleanObject(True))))

    def child(parent, role, **fields):
        elem = dictionary(Type=Name("/StructElem"), S=Name("/" + role), P=parent, K=Array(), **fields)
        ref = writer._add_object(elem)
        parent.get_object()["/K"].append(ref)
        return ref

    doc = child(tree, "Document")
    numbers = Array()
    objects = []
    for index, entries in enumerate(records):
        page = writer.pages[index]
        pg = page.indirect_reference
        page.update(dictionary(StructParents=Num(index), Tabs=Name("/S")))
        section = child(doc, "Sect", Pg=pg)
        parents = Array()
        numbers.extend([Num(index), parents])
        annotations = iter(page.get("/Annots", []))
        table_id = row_id = None
        for mcid, (role, node, parent) in enumerate(entries):
            container = section
            attrs = {"Pg": pg}
            if node.cell:
                r, _, rs, cs = node.cell
                if table_id != parent or table_id is None:
                    table = child(section, "Table", Pg=pg)
                    table_id, row_id = parent, None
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
            parents.append(ref)
            kids = ref.get_object()["/K"]
            kids.append(Num(mcid))
            if role == "Link":
                for _ in range(len(node.line_links) or 1):
                    annotation = next(annotations, None)
                    if annotation is None:
                        fail("Missing link annotation", node.id)
                    key = Num(len(records) + len(objects))
                    annotation.get_object().update(dictionary(StructParent=key, Contents=Text(node.content)))
                    kids.append(dictionary(Type=Name("/OBJR"), Obj=annotation, Pg=pg))
                    objects.append((key, ref))
        if next(annotations, None) is not None:
            fail("Unmatched link annotation")
    for key, ref in objects:
        numbers.extend([key, ref])
    root.update(dictionary(ParentTree=writer._add_object(dictionary(Nums=numbers)),
                           ParentTreeNextKey=Num(len(records) + len(objects))))
