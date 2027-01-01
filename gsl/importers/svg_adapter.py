"""SVG importer into GSL AST / GIR with script and remote-resource sanitization."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Tuple

from ..ast_nodes import (
    ColorHexValue,
    Declaration,
    IdentValue,
    Module,
    Node,
    NumberValue,
    StringValue,
)
from ..diagnostics import Diagnostic, SourceSpan
from ..gir import GIRDocument
from ..semantics import SemanticCompiler

_LEN_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(mm|cm|in|pt|px)?\s*$")


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _parse_svg_len(raw: str | None, default_unit: str = "mm") -> Tuple[str, str]:
    if not raw:
        return ("0", default_unit)
    m = _LEN_RE.match(raw)
    if not m:
        return ("0", default_unit)
    return (m.group(1), m.group(2) or default_unit)


def _color_expr(raw: str, span: SourceSpan):
    raw = raw.strip()
    if raw.startswith("#"):
        return ColorHexValue(raw, span)
    return IdentValue(raw, span)


def import_svg_to_gir(
    svg_source: str,
    base_dir: str | Path = ".",
    filename: str = "<svg-input>",
) -> Tuple[GIRDocument, List[Diagnostic]]:
    """Parse an SVG document into GSL GIR while sanitizing scripts and remote links."""
    diagnostics: List[Diagnostic] = []
    span = SourceSpan(filename, 1, 1, 1, 1)
    root = ET.fromstring(svg_source)

    w_val, w_unit = _parse_svg_len(root.attrib.get("width"), "px")
    h_val, h_unit = _parse_svg_len(root.attrib.get("height"), "px")
    # Default unit for SVG user units
    unit = w_unit if w_unit in ("mm", "cm", "in", "pt", "px") else "px"

    nodes: List[Node] = []
    idx = 0

    def walk(el: ET.Element) -> None:
        nonlocal idx
        for child in el:
            tag = _strip_ns(child.tag).lower()

            # Sanitize scripts and foreignObject
            if tag in ("script", "foreignobject"):
                diagnostics.append(
                    Diagnostic("GSL-SVG-001", "warning", f"Sanitized disallowed SVG element '<{tag}>'", span=span)
                )
                continue

            # Sanitize remote hrefs
            has_remote_href = False
            for attr_k, attr_v in child.attrib.items():
                if attr_k.lower().endswith("href") and attr_v.strip().startswith(("http://", "https://")):
                    diagnostics.append(
                        Diagnostic("GSL-SVG-002", "warning", f"Blocked remote SVG reference '{attr_v}'", span=span)
                    )
                    has_remote_href = True
                    break
            if has_remote_href:
                continue

            idx += 1
            nid = child.attrib.get("id") or f"svg_{tag}_{idx}"
            decls: List[Declaration] = []

            if "fill" in child.attrib:
                decls.append(Declaration("fill", [_color_expr(child.attrib["fill"], span)], span))
            if "stroke" in child.attrib:
                decls.append(Declaration("stroke", [_color_expr(child.attrib["stroke"], span)], span))
            if "stroke-width" in child.attrib:
                sw, swu = _parse_svg_len(child.attrib["stroke-width"], unit)
                decls.append(Declaration("stroke-width", [NumberValue(float(sw), sw, swu, span)], span))
            if "opacity" in child.attrib:
                op = child.attrib["opacity"]
                decls.append(Declaration("opacity", [NumberValue(float(op), op, None, span)], span))

            if tag == "rect":
                x, xu = _parse_svg_len(child.attrib.get("x"), unit)
                y, yu = _parse_svg_len(child.attrib.get("y"), unit)
                w, wu = _parse_svg_len(child.attrib.get("width"), unit)
                h, hu = _parse_svg_len(child.attrib.get("height"), unit)
                decls.append(Declaration("at", [NumberValue(float(x), x, xu, span), NumberValue(float(y), y, yu, span)], span))
                decls.append(Declaration("size", [NumberValue(float(w), w, wu, span), NumberValue(float(h), h, hu, span)], span))
                nodes.append(Node("rect", nid, decls, span))
            elif tag == "circle":
                cx, cxu = _parse_svg_len(child.attrib.get("cx"), unit)
                cy, cyu = _parse_svg_len(child.attrib.get("cy"), unit)
                r, ru = _parse_svg_len(child.attrib.get("r"), unit)
                decls.append(Declaration("at", [NumberValue(float(cx), cx, cxu, span), NumberValue(float(cy), cy, cyu, span)], span))
                decls.append(Declaration("radius", [NumberValue(float(r), r, ru, span)], span))
                nodes.append(Node("circle", nid, decls, span))
            elif tag == "line":
                x1, u1 = _parse_svg_len(child.attrib.get("x1"), unit)
                y1, u2 = _parse_svg_len(child.attrib.get("y1"), unit)
                x2, u3 = _parse_svg_len(child.attrib.get("x2"), unit)
                y2, u4 = _parse_svg_len(child.attrib.get("y2"), unit)
                decls.append(Declaration("at", [NumberValue(float(x1), x1, u1, span), NumberValue(float(y1), y1, u2, span)], span))
                decls.append(Declaration("to", [NumberValue(float(x2), x2, u3, span), NumberValue(float(y2), y2, u4, span)], span))
                nodes.append(Node("line", nid, decls, span))
            elif tag == "path":
                d_attr = child.attrib.get("d", "")
                decls.append(Declaration("d", [StringValue(d_attr, span)], span))
                nodes.append(Node("path", nid, decls, span))
            elif tag == "text":
                x, xu = _parse_svg_len(child.attrib.get("x"), unit)
                y, yu = _parse_svg_len(child.attrib.get("y"), unit)
                txt = "".join(child.itertext()).strip()
                decls.append(Declaration("at", [NumberValue(float(x), x, xu, span), NumberValue(float(y), y, yu, span)], span))
                decls.append(Declaration("content", [StringValue(txt, span)], span))
                nodes.append(Node("text", nid, decls, span))
            elif tag == "g":
                walk(child)
            else:
                diagnostics.append(
                    Diagnostic("GSL-SVG-003", "warning", f"Unsupported SVG element '<{tag}>' skipped", span=span)
                )

    walk(root)

    doc_decls = [
        Declaration("size", [NumberValue(float(w_val), w_val, w_unit, span), NumberValue(float(h_val), h_val, h_unit, span)], span)
    ]
    page_node = Node("page", "front", [Node("layer", "svg_import", nodes, span)], span)
    doc_node = Node("document", "svg_document", doc_decls + [page_node], span)
    mod = Module(file=filename, items=[doc_node])

    compiler = SemanticCompiler(base_dir=base_dir)
    gir = compiler.compile(mod, raw_source=svg_source)
    diagnostics.extend(compiler.diagnostics)
    return gir, diagnostics
