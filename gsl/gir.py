"""Unified Graphic Intermediate Representation (GIR v0.2) for GSL."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
import json
import math
from typing import Any, Dict, List, Optional, Tuple

from .color import GSLColor
from .barcodes import validate_payload
from .diagnostics import Diagnostic, GSLError, SourceSpan
from .units import mm_to_pt


@dataclass
class GIRBox:
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "x_mm": round(self.x_mm, 6),
            "y_mm": round(self.y_mm, 6),
            "w_mm": round(self.w_mm, 6),
            "h_mm": round(self.h_mm, 6),
            "x_pt": round(mm_to_pt(self.x_mm), 6),
            "y_pt": round(mm_to_pt(self.y_mm), 6),
            "w_pt": round(mm_to_pt(self.w_mm), 6),
            "h_pt": round(mm_to_pt(self.h_mm), 6),
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRBox":
        return cls(d["x_mm"], d["y_mm"], d["w_mm"], d["h_mm"])


@dataclass
class GIRGradient:
    kind: str  # "linear" | "radial"
    angle_deg: float = 180.0
    stops: List[Tuple[float, GSLColor]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "angle_deg": round(self.angle_deg, 4),
            "stops": [{"offset": round(off, 4), "color": col.to_dict()} for off, col in self.stops],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRGradient":
        stops = [(float(s["offset"]), GSLColor.from_dict(s["color"])) for s in d.get("stops", [])]
        return cls(kind=d["kind"], angle_deg=float(d.get("angle_deg", 180.0)), stops=stops)


@dataclass
class GIRShadow:
    dx_mm: float = 0.0
    dy_mm: float = 1.5
    blur_mm: float = 2.0
    color: Optional[GSLColor] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dx_mm": round(self.dx_mm, 4),
            "dy_mm": round(self.dy_mm, 4),
            "blur_mm": round(self.blur_mm, 4),
            "color": self.color.to_dict() if self.color else {"space": "rgb", "channels": [0, 0, 0], "alpha": 0.35},
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRShadow":
        return cls(
            dx_mm=float(d.get("dx_mm", 0.0)),
            dy_mm=float(d.get("dy_mm", 1.5)),
            blur_mm=float(d.get("blur_mm", 2.0)),
            color=GSLColor.from_dict(d["color"]) if "color" in d else None,
        )


@dataclass
class GIRNode:
    id: str
    kind: str  # rect | circle | ellipse | line | path | text | image | group | mask | qrcode | barcode
    x_mm: float = 0.0
    y_mm: float = 0.0
    w_mm: float = 0.0
    h_mm: float = 0.0
    opacity: float = 1.0
    rotate_deg: float = 0.0
    blend: str = "normal"
    visible: bool = True
    overprint: bool = False
    plate: Optional[str] = None
    fill: Optional[GSLColor] = None
    fill_gradient: Optional[GIRGradient] = None
    stroke: Optional[GSLColor] = None
    stroke_width_mm: float = 0.25
    stroke_dasharray: List[float] = field(default_factory=list)
    stroke_linecap: str = "butt"
    stroke_linejoin: str = "miter"
    shadow: Optional[GIRShadow] = None
    radius_mm: float = 0.0
    to_x_mm: float = 0.0
    to_y_mm: float = 0.0
    path_d: str = ""
    clip_d: str = ""
    # Text fields
    content: str = ""
    font_family: str = "Noto Sans"
    direction: str = "auto"
    font_features: str = ""
    font_variations: str = ""
    font_optical_sizing: str = "none"
    missing_glyphs: int = 0
    font_size_pt: float = 12.0
    font_weight: int = 400
    line_height: float = 1.25
    text_align: str = "left"
    overflow: str = "visible"
    letter_spacing_pt: float = 0.0
    text_transform: str = "none"
    text_decoration: str = "none"
    text_columns: int = 1
    column_gap_mm: float = 4.0
    wrapped_lines: List[str] = field(default_factory=list)
    overflowed: bool = False
    resolved_font_path: Optional[str] = None
    font_is_fallback: bool = False
    # Code (QR / Barcode) fields
    code_value: str = ""
    code_type: str = "qr"
    # Image & non-destructive adjustment fields
    src: Optional[str] = None
    fit: str = "contain"
    crop_anchor: str = "center"
    effective_ppi: Optional[float] = None
    source_px_size: Optional[Tuple[int, int]] = None
    brightness: float = 1.0
    contrast: float = 1.0
    grayscale: bool = False
    blur_mm: float = 0.0
    clip_radius_mm: float = 0.0
    reading_order: Optional[int] = None
    language: Optional[str] = None
    alt: Optional[str] = None
    cell: Optional[Tuple[int, int, int, int]] = None
    shape_context: Optional[Dict[str, Any]] = None
    writing_mode: Optional[str] = None
    ruby_id: Optional[str] = None
    ruby_role: Optional[str] = None
    inline_direction: Optional[str] = None
    paragraph_direction: Optional[str] = None
    discretionary_hyphen: bool = False
    reading_text: Optional[str] = None
    bookmark_level: int = 0
    href: str = ""
    link_description: str = ""
    link_page: int = 0
    line_links: List[int] = field(default_factory=list)
    # Hierarchy
    children: List["GIRNode"] = field(default_factory=list)
    source_span: Optional[SourceSpan] = None
    # Source-only layout context for review. Serialized GIR contains resolved frames.
    crop_anchor_explicit: bool = field(default=False, compare=False, repr=False)
    layout_mode: str = field(default="", compare=False, repr=False)
    layout_padding_mm: float = field(default=0., compare=False, repr=False)
    layout_gap_mm: float = field(default=0., compare=False, repr=False)

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "geometry": {
                "x_mm": round(self.x_mm, 6),
                "y_mm": round(self.y_mm, 6),
                "w_mm": round(self.w_mm, 6),
                "h_mm": round(self.h_mm, 6),
                "x_pt": round(mm_to_pt(self.x_mm), 6),
                "y_pt": round(mm_to_pt(self.y_mm), 6),
                "w_pt": round(mm_to_pt(self.w_mm), 6),
                "h_pt": round(mm_to_pt(self.h_mm), 6),
            },
            "opacity": self.opacity,
            "blend": self.blend,
            "visible": self.visible,
            "overprint": self.overprint,
        }
        for key in ("alt", "cell", "shape_context", "writing_mode", "ruby_id", "ruby_role", "inline_direction", "paragraph_direction", "reading_text", "language", "reading_order"):
            value = getattr(self, key)
            if value is not None:
                d[key] = list(value) if key == "cell" else value
        if self.discretionary_hyphen:
            d["discretionary_hyphen"] = True
        if self.plate:
            d["plate"] = self.plate
        if abs(self.rotate_deg) > 1e-6:
            d["rotate_deg"] = round(self.rotate_deg, 4)
        if self.fill is not None:
            d["fill"] = self.fill.to_dict()
        if self.fill_gradient is not None:
            d["fill_gradient"] = self.fill_gradient.to_dict()
        if self.stroke is not None and not self.stroke.is_none:
            d["stroke"] = self.stroke.to_dict()
            d["stroke_width_mm"] = round(self.stroke_width_mm, 6)
            if self.stroke_dasharray:
                d["stroke_dasharray"] = [round(v, 4) for v in self.stroke_dasharray]
            if self.stroke_linecap != "butt":
                d["stroke_linecap"] = self.stroke_linecap
            if self.stroke_linejoin != "miter":
                d["stroke_linejoin"] = self.stroke_linejoin
        if self.shadow is not None:
            d["shadow"] = self.shadow.to_dict()
        if self.kind in ("circle", "rect") and self.radius_mm > 0:
            d["radius_mm"] = round(self.radius_mm, 6)
        if self.kind == "line":
            d["to_mm"] = [round(self.to_x_mm, 6), round(self.to_y_mm, 6)]
        if self.clip_d:
            d["clip_d"] = self.clip_d
        if self.kind == "path":
            d["d"] = self.path_d
        if self.kind in ("qrcode", "barcode"):
            d["code"] = {"type": self.code_type, "value": self.code_value}
        if self.kind == "text":
            d["text"] = {
                "content": self.content,
                "direction": self.direction,
                "font_features": self.font_features,
                "missing_glyphs": self.missing_glyphs,
                "font_family": self.font_family,
                "font_size_pt": round(self.font_size_pt, 4),
                "font_weight": self.font_weight,
                "line_height": self.line_height,
                "text_align": self.text_align,
                "overflow": self.overflow,
                "letter_spacing_pt": round(self.letter_spacing_pt, 4),
                "text_transform": self.text_transform,
                "text_decoration": self.text_decoration,
                "columns": self.text_columns,
                "column_gap_mm": round(self.column_gap_mm, 4),
                "wrapped_lines": self.wrapped_lines,
                "overflowed": self.overflowed,
                "resolved_font_path": self.resolved_font_path,
                "font_is_fallback": self.font_is_fallback,
            }
            if self.font_optical_sizing != "none":
                d["text"]["font_optical_sizing"] = self.font_optical_sizing
            for key in ("font_variations", "bookmark_level", "href", "link_description", "link_page", "line_links"):
                if getattr(self, key):
                    d["text"][key] = getattr(self, key)
        if self.kind == "image":
            d["image"] = {
                "src": self.src,
                "fit": self.fit,
                "crop_anchor": self.crop_anchor,
                "effective_ppi": round(self.effective_ppi, 2) if self.effective_ppi is not None else None,
                "source_px_size": list(self.source_px_size) if self.source_px_size else None,
                "adjustments": {
                    "brightness": self.brightness,
                    "contrast": self.contrast,
                    "grayscale": self.grayscale,
                    "blur_mm": round(self.blur_mm, 4),
                    "clip_radius_mm": round(self.clip_radius_mm, 4),
                },
            }
        if self.children:
            d["children"] = [c.to_dict() for c in self.children]
        if self.source_span:
            d["source_span"] = self.source_span.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRNode":
        g = d["geometry"]
        text = d.get("text", {})
        img = d.get("image", {})
        if "shape_context" in d:
            context = d["shape_context"]
            if not isinstance(context, dict):
                raise ValueError("Invalid shape context")
            word = context.get("text")
            offset, width = context.get("offset_mm"), context.get("width_mm")
            if (not isinstance(word, str) or len(word.encode()) > 8192
                    or not text.get("content") or text["content"] not in word
                    or not all(type(v) in (int, float) and math.isfinite(v) for v in (offset, width))
                    or not 0 <= offset <= width):
                raise ValueError("Invalid shape context")
        adj = img.get("adjustments", {})
        code = d.get("code", {})
        if d["kind"] in ("barcode", "qrcode"):
            expected = "qr" if d["kind"] == "qrcode" else "code128"
            try:
                if not isinstance(code, dict) or code.get("type") != expected:
                    raise ValueError(f"Expected {expected} code data")
                validate_payload(d["kind"], code.get("value"))
            except ValueError as exc:
                raise GSLError([Diagnostic("GSL-CODE-001", "error", str(exc), node_id=d["id"])]) from exc
        to_mm = d.get("to_mm", [0.0, 0.0])
        return cls(
            id=d["id"],
            kind=d["kind"],
            reading_order=d.get("reading_order"),
            language=d.get("language"),
            alt=d.get("alt"),
            cell=tuple(d["cell"]) if "cell" in d else None,
            shape_context=d.get("shape_context"),
            writing_mode=d.get("writing_mode"),
            ruby_id=d.get("ruby_id"),
            ruby_role=d.get("ruby_role"),
            inline_direction=d.get("inline_direction"),
            paragraph_direction=d.get("paragraph_direction"),
            discretionary_hyphen=d.get("discretionary_hyphen") is True,
            reading_text=d.get("reading_text"),
            x_mm=g["x_mm"],
            y_mm=g["y_mm"],
            w_mm=g["w_mm"],
            h_mm=g["h_mm"],
            opacity=d.get("opacity", 1.0),
            rotate_deg=float(d.get("rotate_deg", 0.0)),
            blend=d.get("blend", "normal"),
            visible=d.get("visible", True),
            overprint=d.get("overprint", False),
            plate=d.get("plate"),
            fill=GSLColor.from_dict(d["fill"]) if "fill" in d else None,
            fill_gradient=GIRGradient.from_dict(d["fill_gradient"]) if "fill_gradient" in d else None,
            stroke=GSLColor.from_dict(d["stroke"]) if "stroke" in d else None,
            stroke_width_mm=d.get("stroke_width_mm", 0.25),
            stroke_dasharray=[float(v) for v in d.get("stroke_dasharray", [])],
            stroke_linecap=d.get("stroke_linecap", "butt"),
            stroke_linejoin=d.get("stroke_linejoin", "miter"),
            shadow=GIRShadow.from_dict(d["shadow"]) if "shadow" in d else None,
            radius_mm=d.get("radius_mm", 0.0),
            to_x_mm=to_mm[0],
            to_y_mm=to_mm[1],
            path_d=d.get("d", ""),
            clip_d=d.get("clip_d", ""),
            content=text.get("content", ""),
            direction=text.get("direction", "auto"),
            font_features=text.get("font_features", ""),
            font_variations=text.get("font_variations", ""),
            font_optical_sizing=text.get("font_optical_sizing", "none"),
            missing_glyphs=text.get("missing_glyphs", 0),
            font_family=text.get("font_family", "Noto Sans"),
            font_size_pt=text.get("font_size_pt", 12.0),
            font_weight=text.get("font_weight", 400),
            line_height=text.get("line_height", 1.25),
            bookmark_level=text.get("bookmark_level", 0),
            href=text.get("href", ""),
            link_description=text.get("link_description", ""),
            link_page=text.get("link_page", 0),
            line_links=text.get("line_links", []),
            text_align=text.get("text_align", "left"),
            overflow=text.get("overflow", "visible"),
            letter_spacing_pt=float(text.get("letter_spacing_pt", 0.0)),
            text_transform=text.get("text_transform", "none"),
            text_decoration=text.get("text_decoration", "none"),
            text_columns=int(text.get("columns", 1)),
            column_gap_mm=float(text.get("column_gap_mm", 4.0)),
            wrapped_lines=text.get("wrapped_lines", []),
            overflowed=text.get("overflowed", False),
            resolved_font_path=text.get("resolved_font_path"),
            font_is_fallback=text.get("font_is_fallback", False),
            code_value=code.get("value", ""),
            code_type=code.get("type", "qr"),
            src=img.get("src"),
            fit=img.get("fit", "contain"),
            crop_anchor=img.get("crop_anchor", "center"),
            effective_ppi=img.get("effective_ppi"),
            source_px_size=tuple(img["source_px_size"]) if img.get("source_px_size") else None,
            brightness=float(adj.get("brightness", 1.0)),
            contrast=float(adj.get("contrast", 1.0)),
            grayscale=bool(adj.get("grayscale", False)),
            blur_mm=float(adj.get("blur_mm", 0.0)),
            clip_radius_mm=float(adj.get("clip_radius_mm", 0.0)),
            children=[cls.from_dict(c) for c in d.get("children", [])],
            source_span=SourceSpan(**d["source_span"]) if "source_span" in d else None,
        )


@dataclass
class GIRLayer:
    id: str
    visible: bool = True
    locked: bool = False
    opacity: float = 1.0
    blend: str = "normal"
    isolation: str = "auto"
    nodes: List[GIRNode] = field(default_factory=list)
    source_span: Optional[SourceSpan] = None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "id": self.id,
            "visible": self.visible,
            "locked": self.locked,
            "opacity": self.opacity,
            "blend": self.blend,
            "isolation": self.isolation,
            "nodes": [n.to_dict() for n in self.nodes],
        }
        if self.source_span:
            d["source_span"] = self.source_span.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRLayer":
        return cls(
            id=d["id"],
            visible=d.get("visible", True),
            locked=d.get("locked", False),
            opacity=d.get("opacity", 1.0),
            blend=d.get("blend", "normal"),
            isolation=d.get("isolation", "auto"),
            nodes=[GIRNode.from_dict(n) for n in d.get("nodes", [])],
            source_span=SourceSpan(**d["source_span"]) if "source_span" in d else None,
        )


@dataclass
class GIRPage:
    id: str
    trim_box: GIRBox
    bleed_box: GIRBox
    safe_box: GIRBox
    bleed_mm: float
    safe_inset_mm: float
    master: Optional[str] = None
    layers: List[GIRLayer] = field(default_factory=list)
    source_span: Optional[SourceSpan] = None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "id": self.id,
            "bleed_mm": round(self.bleed_mm, 6),
            "safe_inset_mm": round(self.safe_inset_mm, 6),
            "trim_box": self.trim_box.to_dict(),
            "bleed_box": self.bleed_box.to_dict(),
            "safe_box": self.safe_box.to_dict(),
            "layers": [l.to_dict() for l in self.layers],
        }
        if self.master:
            d["master"] = self.master
        if self.source_span:
            d["source_span"] = self.source_span.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRPage":
        return cls(
            id=d["id"],
            trim_box=GIRBox.from_dict(d["trim_box"]),
            bleed_box=GIRBox.from_dict(d["bleed_box"]),
            safe_box=GIRBox.from_dict(d["safe_box"]),
            bleed_mm=d["bleed_mm"],
            safe_inset_mm=d["safe_inset_mm"],
            master=d.get("master"),
            layers=[GIRLayer.from_dict(l) for l in d.get("layers", [])],
            source_span=SourceSpan(**d["source_span"]) if "source_span" in d else None,
        )


@dataclass
class GIROutputProfile:
    id: str
    format: str = "pdf"
    conformance: Optional[str] = None
    output_intent: Optional[str] = None
    minimum_effective_ppi: float = 250.0
    crop_marks: bool = False
    font_policy: str = "allow-fallback"
    missing_profile: str = "error"
    unsupported_effect: str = "warn"
    max_total_ink_coverage: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIROutputProfile":
        return cls(**d)


@dataclass
class GIRPlate:
    id: str
    plate_type: str
    ink_name: str
    overprint: bool = True
    choke_mm: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRPlate":
        return cls(**d)


@dataclass
class GIRDocument:
    gir_version: str
    gsl_version: str
    source_hash: str
    base_dir: str
    id: str
    size_mm: Tuple[float, float]
    bleed_mm: float
    safe_inset_mm: float
    preview_ppi: float
    working_profile: Optional[str]
    palettes: Dict[str, Dict[str, GSLColor]] = field(default_factory=dict)
    plates: Dict[str, GIRPlate] = field(default_factory=dict)
    pages: List[GIRPage] = field(default_factory=list)
    outputs: Dict[str, GIROutputProfile] = field(default_factory=dict)

    def page_at(self, index: int) -> GIRPage:
        if not isinstance(index, int) or not 0 <= index < len(self.pages):
            raise GSLError([Diagnostic("GSL-RENDER-001", "error", f"Page index {index} is out of range")])
        return self.pages[index]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "gir_version": self.gir_version,
            "gsl_version": self.gsl_version,
            "source_hash": self.source_hash,
            "base_dir": self.base_dir,
            "palettes": {
                pname: {tok: col.to_dict() for tok, col in pmap.items()}
                for pname, pmap in self.palettes.items()
            },
            "plates": {pid: pl.to_dict() for pid, pl in self.plates.items()},
            "document": {
                "id": self.id,
                "size_mm": [round(self.size_mm[0], 6), round(self.size_mm[1], 6)],
                "bleed_mm": round(self.bleed_mm, 6),
                "safe_inset_mm": round(self.safe_inset_mm, 6),
                "preview_ppi": self.preview_ppi,
                "working_profile": self.working_profile,
                "pages": [p.to_dict() for p in self.pages],
                "outputs": {oid: op.to_dict() for oid, op in self.outputs.items()},
            },
        }

    def to_json(self, indent: int = 2) -> str:
        from .validation import validate_gir
        data = self.to_dict()
        validate_gir(data)
        return json.dumps(data, indent=indent, ensure_ascii=False, allow_nan=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRDocument":
        from .validation import validate_gir
        validate_gir(d)
        doc = d["document"]
        result = cls(
            gir_version=d["gir_version"],
            gsl_version=d["gsl_version"],
            source_hash=d["source_hash"],
            base_dir=d.get("base_dir", "."),
            id=doc["id"],
            size_mm=(float(doc["size_mm"][0]), float(doc["size_mm"][1])),
            bleed_mm=float(doc["bleed_mm"]),
            safe_inset_mm=float(doc["safe_inset_mm"]),
            preview_ppi=float(doc["preview_ppi"]),
            working_profile=doc.get("working_profile"),
            palettes={
                pname: {tok: GSLColor.from_dict(col) for tok, col in pmap.items()}
                for pname, pmap in d.get("palettes", {}).items()
            },
            plates={pid: GIRPlate.from_dict(pl) for pid, pl in d.get("plates", {}).items()},
            pages=[GIRPage.from_dict(p) for p in doc.get("pages", [])],
            outputs={oid: GIROutputProfile.from_dict(op) for oid, op in doc.get("outputs", {}).items()},
        )

        if d.get("producer") == "gsl-rust":
            # Native GIR has portable frames and text, without host-specific font paths.
            from .semantics import SemanticCompiler
            SemanticCompiler(result.base_dir).resolve_native_resources(result)
        return result

    @classmethod
    def from_json(cls, raw: str) -> "GIRDocument":
        try:
            return cls.from_dict(json.loads(raw))
        except (ValueError, KeyError, TypeError) as exc:
            raise GSLError([Diagnostic("GSL-GIR-001", "error", f"Invalid GIR. {exc}")]) from exc
