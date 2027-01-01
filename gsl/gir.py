"""Unified Graphic Intermediate Representation (GIR v0.2) for GSL."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
import json
from typing import Any, Dict, List, Optional, Tuple

from .color import GSLColor
from .diagnostics import SourceSpan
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
class GIRNode:
    id: str
    kind: str  # rect | circle | ellipse | line | path | text | image | group | mask
    x_mm: float = 0.0
    y_mm: float = 0.0
    w_mm: float = 0.0
    h_mm: float = 0.0
    opacity: float = 1.0
    blend: str = "normal"
    visible: bool = True
    overprint: bool = False
    plate: Optional[str] = None
    fill: Optional[GSLColor] = None
    stroke: Optional[GSLColor] = None
    stroke_width_mm: float = 0.25
    radius_mm: float = 0.0
    to_x_mm: float = 0.0
    to_y_mm: float = 0.0
    path_d: str = ""
    # Text fields
    content: str = ""
    font_family: str = "Noto Sans"
    font_size_pt: float = 12.0
    font_weight: int = 400
    line_height: float = 1.25
    text_align: str = "left"
    overflow: str = "visible"
    wrapped_lines: List[str] = field(default_factory=list)
    overflowed: bool = False
    resolved_font_path: Optional[str] = None
    font_is_fallback: bool = False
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
    # Hierarchy
    children: List["GIRNode"] = field(default_factory=list)
    source_span: Optional[SourceSpan] = None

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
        if self.plate:
            d["plate"] = self.plate
        if self.fill is not None:
            d["fill"] = self.fill.to_dict()
        if self.stroke is not None and not self.stroke.is_none:
            d["stroke"] = self.stroke.to_dict()
            d["stroke_width_mm"] = round(self.stroke_width_mm, 6)
        if self.kind in ("circle", "rect") and self.radius_mm > 0:
            d["radius_mm"] = round(self.radius_mm, 6)
        if self.kind == "line":
            d["to_mm"] = [round(self.to_x_mm, 6), round(self.to_y_mm, 6)]
        if self.kind == "path":
            d["d"] = self.path_d
        if self.kind == "text":
            d["text"] = {
                "content": self.content,
                "font_family": self.font_family,
                "font_size_pt": round(self.font_size_pt, 4),
                "font_weight": self.font_weight,
                "line_height": self.line_height,
                "text_align": self.text_align,
                "overflow": self.overflow,
                "wrapped_lines": self.wrapped_lines,
                "overflowed": self.overflowed,
                "resolved_font_path": self.resolved_font_path,
                "font_is_fallback": self.font_is_fallback,
            }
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
        adj = img.get("adjustments", {})
        to_mm = d.get("to_mm", [0.0, 0.0])
        return cls(
            id=d["id"],
            kind=d["kind"],
            x_mm=g["x_mm"],
            y_mm=g["y_mm"],
            w_mm=g["w_mm"],
            h_mm=g["h_mm"],
            opacity=d.get("opacity", 1.0),
            blend=d.get("blend", "normal"),
            visible=d.get("visible", True),
            overprint=d.get("overprint", False),
            plate=d.get("plate"),
            fill=GSLColor.from_dict(d["fill"]) if "fill" in d else None,
            stroke=GSLColor.from_dict(d["stroke"]) if "stroke" in d else None,
            stroke_width_mm=d.get("stroke_width_mm", 0.25),
            radius_mm=d.get("radius_mm", 0.0),
            to_x_mm=to_mm[0],
            to_y_mm=to_mm[1],
            path_d=d.get("d", ""),
            content=text.get("content", ""),
            font_family=text.get("font_family", "Noto Sans"),
            font_size_pt=text.get("font_size_pt", 12.0),
            font_weight=text.get("font_weight", 400),
            line_height=text.get("line_height", 1.25),
            text_align=text.get("text_align", "left"),
            overflow=text.get("overflow", "visible"),
            wrapped_lines=text.get("wrapped_lines", []),
            overflowed=text.get("overflowed", False),
            resolved_font_path=text.get("resolved_font_path"),
            font_is_fallback=text.get("font_is_fallback", False),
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
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GIRDocument":
        doc = d["document"]
        return cls(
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

    @classmethod
    def from_json(cls, raw: str) -> "GIRDocument":
        return cls.from_dict(json.loads(raw))
