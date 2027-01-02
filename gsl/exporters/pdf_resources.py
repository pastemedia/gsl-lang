"""PDF ink, blending, soft-mask and output-intent resources."""
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

from pypdf import PdfWriter
from ..icc import DEFAULT_CMYK_ICC
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NumberObject,
    NameObject,
    TextStringObject,
)


def _sanitize_pdf_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name.strip())
    return cleaned or "SpotInk"


_PDF_BLEND_MODES = {
    "multiply": "Multiply",
    "screen": "Screen",
    "overlay": "Overlay",
    "darken": "Darken",
    "lighten": "Lighten",
}


def _attach_pdfx4_output_intent(writer: PdfWriter, icc_path: Optional[Path] = None) -> None:
    """Stamp ISO 15930-7 PDF/X-4 OutputIntent with embedded CMYK ICC profile & metadata."""
    from ..icc import profile
    profile_file = icc_path or DEFAULT_CMYK_ICC
    description = profile(profile_file)
    icc_bytes = profile_file.read_bytes()
    icc_stream = DecodedStreamObject()
    icc_stream.set_data(icc_bytes)
    icc_stream[NameObject("/N")] = NumberObject(4)
    icc_stream[NameObject("/Alternate")] = NameObject("/DeviceCMYK")
    icc_ref = writer._add_object(icc_stream)

    intent = DictionaryObject({
        NameObject("/Type"): NameObject("/OutputIntent"),
        NameObject("/S"): NameObject("/GTS_PDFX"),
        NameObject("/OutputConditionIdentifier"): TextStringObject(description),
        NameObject("/OutputCondition"): TextStringObject(description),
        NameObject("/RegistryName"): TextStringObject("http://www.color.org"),
        NameObject("/Info"): TextStringObject("GSL Print-Native PDF/X-4 OutputIntent"),
        NameObject("/DestOutputProfile"): icc_ref,
    })
    intent_ref = writer._add_object(intent)
    writer._root_object[NameObject("/OutputIntents")] = ArrayObject([intent_ref])
    writer.add_metadata({
        "/GTS_PDFXVersion": "PDF/X-4",
        "/Trapped": "False",
    })
    xmp_xml = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" '
        'xmlns:pdfxid="http://www.npes.org/pdfx/ns/id/" '
        'xmlns:pdf="http://ns.adobe.com/pdf/1.3/">'
        '<pdfxid:GTS_PDFXVersion>PDF/X-4</pdfxid:GTS_PDFXVersion>'
        '<pdf:Trapped>False</pdf:Trapped>'
        '</rdf:Description>'
        '</rdf:RDF>'
        '</x:xmpmeta>'
        '<?xpacket end="w"?>'
    ).encode("utf-8")
    xmp_stream = DecodedStreamObject()
    xmp_stream.set_data(xmp_xml)
    xmp_stream[NameObject("/Type")] = NameObject("/Metadata")
    xmp_stream[NameObject("/Subtype")] = NameObject("/XML")
    writer._root_object[NameObject("/Metadata")] = writer._add_object(xmp_stream)


def _attach_gradient_masks(writer: PdfWriter, page, names: List[str]) -> None:
    """Use the matching grey shading as a vector luminosity mask in unit coordinates."""
    if not names:
        return
    resources = page["/Resources"]
    if "/ExtGState" not in resources:
        resources[NameObject("/ExtGState")] = DictionaryObject()
    for index, name in enumerate(names, 1):
        form = DecodedStreamObject()
        form.set_data(b"/Alpha sh")
        form.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject([NumberObject(i) for i in (0, 0, 1, 1)]),
            NameObject("/Group"): DictionaryObject({
                NameObject("/S"): NameObject("/Transparency"),
                NameObject("/CS"): NameObject("/DeviceGray"),
                NameObject("/I"): BooleanObject(True),
            }),
            NameObject("/Resources"): DictionaryObject({
                NameObject("/Shading"): DictionaryObject({
                    NameObject("/Alpha"): resources["/Shading"].raw_get("/" + name)
                })
            }),
        })
        resources["/ExtGState"][NameObject(f"/GSLAlpha{index}")] = DictionaryObject({
            NameObject("/SMask"): DictionaryObject({
                NameObject("/S"): NameObject("/Luminosity"),
                NameObject("/G"): writer._add_object(form),
            })
        })


def _attach_spot_separations(
    writer: PdfWriter,
    page_obj,
    spot_registry: Dict[str, Tuple[float, float, float, float]],
    blend_registry: Optional[set] = None,
) -> None:
    """Inject true PDF /Separation colour spaces, /GS_OP overprint state, /GS_BM_* blend modes, and vector spot ops."""

    resources = page_obj.get("/Resources")
    if resources is None:
        resources = DictionaryObject()
        page_obj[NameObject("/Resources")] = resources
    else:
        resources = resources.get_object()

    cs_dict = resources.get("/ColorSpace")
    if cs_dict is None:
        cs_dict = DictionaryObject()
        resources[NameObject("/ColorSpace")] = cs_dict
    else:
        cs_dict = cs_dict.get_object()

    for ink_name, (cv, mv, yv, kv) in spot_registry.items():
        safe_key = f"/CS_Spot_{_sanitize_pdf_name(ink_name)}"
        tint_fn = DictionaryObject({
            NameObject("/FunctionType"): NumberObject(2),
            NameObject("/Domain"): ArrayObject([FloatObject(0.0), FloatObject(1.0)]),
            NameObject("/C0"): ArrayObject([FloatObject(0.0), FloatObject(0.0), FloatObject(0.0), FloatObject(0.0)]),
            NameObject("/C1"): ArrayObject([FloatObject(cv), FloatObject(mv), FloatObject(yv), FloatObject(kv)]),
            NameObject("/N"): FloatObject(1.0),
        })
        sep_cs = ArrayObject([
            NameObject("/Separation"),
            NameObject(f"/{_sanitize_pdf_name(ink_name)}"),
            NameObject("/DeviceCMYK"),
            tint_fn,
        ])
        cs_dict[NameObject(safe_key)] = writer._add_object(sep_cs)

    extg = resources.get("/ExtGState")
    if extg is None:
        extg = DictionaryObject()
        resources[NameObject("/ExtGState")] = extg
    else:
        extg = extg.get_object()

    gs_op = DictionaryObject({
        NameObject("/Type"): NameObject("/ExtGState"),
        NameObject("/OP"): BooleanObject(True),
        NameObject("/op"): BooleanObject(True),
        NameObject("/OPM"): NumberObject(1),
    })
    extg[NameObject("/GS_OP")] = writer._add_object(gs_op)

    for mode in sorted(blend_registry or ()):
        if mode in _PDF_BLEND_MODES:
            bm_name = _PDF_BLEND_MODES[mode]
            gs_bm = DictionaryObject({
                NameObject("/Type"): NameObject("/ExtGState"),
                NameObject("/BM"): NameObject(f"/{bm_name}"),
            })
            extg[NameObject(f"/GS_BM_{bm_name}")] = writer._add_object(gs_bm)


@dataclass
class PageResources:
    inks: dict = field(default_factory=dict)
    blends: set = field(default_factory=set)
    masks: list = field(default_factory=list)
    anchor: bool = False

    def attach(self, writer, page):
        _attach_spot_separations(writer, page, self.inks, self.blends)
        _attach_gradient_masks(writer, page, self.masks)
        if self.anchor:
            from .pdf_tags import _anchor_font
            resources = page["/Resources"]
            if "/Font" not in resources:
                resources[NameObject("/Font")] = DictionaryObject()
            resources["/Font"][NameObject("/GSLAnchor")] = _anchor_font(writer)
