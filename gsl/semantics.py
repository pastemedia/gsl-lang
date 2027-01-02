"""Semantic checker, cascade, variables/VDP, master pages, templates, flow/grid layout, and AST -> GIR compiler (v0.2)."""

from __future__ import annotations

import copy
from dataclasses import replace
import hashlib
import math
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from .ast_nodes import (
    ColorHexValue,
    Declaration,
    Directive,
    FunctionValue,
    IdentValue,
    Module,
    Node,
    NumberValue,
    ReferenceValue,
    Rule,
    StringValue,
    ValueExpr,
)
from .color import GSLColor
from .barcodes import validate_payload
from .diagnostics import Diagnostic, ExitCode, GSLError, SourceSpan
from .image_resolution import effective_ppi, source_size
from .text_layout import layout_text
from .gir import (
    GIRBox,
    GIRDocument,
    GIRGradient,
    GIRLayer,
    GIRNode,
    GIROutputProfile,
    GIRPage,
    GIRPlate,
    GIRShadow,
)
from .layout import arrange, keyword
from .publishing import columns, inline, mark_span, place_footnotes, reject, thread_frames
from .registry import load_property_registry
from .swatches import PRINT_SWATCHES
from .units import Length

INHERITED_PROPS = frozenset({
    "font-family", "font-size", "font-weight", "fill", "line-height",
    "text-align", "letter-spacing", "text-transform", "text-decoration",
})
_VAR_INTERP_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_-]*)\s*\}\}")


class SemanticCompiler:
    def __init__(
        self,
        base_dir: str | Path = ".",
        strict: bool = False,
        variables: Optional[Dict[str, str]] = None,
        variant: Optional[str] = None,
        time_seconds: float = 0.,
    ):
        if not math.isfinite(time_seconds) or time_seconds < 0:
            raise GSLError([Diagnostic("GSL-TIME-003", "error", "Expected nonnegative finite time")])
        self.time_seconds = time_seconds
        self.variant = variant
        self.base_dir = Path(base_dir).resolve()
        self.strict = strict
        self.registry = load_property_registry()["properties"]
        self.diagnostics: List[Diagnostic] = []
        self.palettes: Dict[str, Dict[str, GSLColor]] = {}
        self.plates: Dict[str, GIRPlate] = {}
        self.masters: Dict[str, Directive] = {}
        self.template_stack = []
        self.template_counts = {}
        self.templates: Dict[str, Directive] = {}
        self.variables: Dict[str, str] = dict(variables or {})
        self.rules: List[Rule] = []
        self.note_numbers = []
        self._start_layout()
        self.gsl_version: str = "0.2"

    def _start_layout(self):
        self.master_sizes = {}
        self.inline_notes = {}
        self.footnote_anchors = {}
        self.layout_fields = {}
        self.table_breaks = {}
        self.inline_breaks = {}
        self.linked_spans = {}
        self.wrap_spans = {}
        self.exclusions = {}

    def _error(self, code: str, message: str, span: Optional[SourceSpan] = None, node_id: Optional[str] = None) -> None:
        self.diagnostics.append(Diagnostic(code, "error", message, span=span, node_id=node_id))

    def _warn(self, code: str, message: str, span: Optional[SourceSpan] = None, node_id: Optional[str] = None) -> None:
        sev = "error" if self.strict else "warning"
        self.diagnostics.append(Diagnostic(code, sev, message, span=span, node_id=node_id))

    def _interpolate(self, text: str, local_vars: Optional[Dict[str, str]] = None) -> str:
        env = dict(self.variables)
        if local_vars:
            env.update(local_vars)

        def repl(m: re.Match) -> str:
            key = m.group(1)
            return env.get(key, m.group(0))

        return _VAR_INTERP_RE.sub(repl, text)

    # --- Value evaluators ---

    def eval_length_mm(self, expr: ValueExpr, node_id: Optional[str] = None) -> float:
        if not isinstance(expr, NumberValue):
            self._error("GSL-TYPE-001", f"Expected length value, got {type(expr).__name__}", expr.span, node_id)
            return 0.0
        try:
            return Length.from_value(expr.raw, expr.unit).mm
        except ValueError as exc:
            self._error("GSL-TYPE-002", str(exc), expr.span, node_id)
            return 0.0

    def eval_length_pt(self, expr: ValueExpr, node_id: Optional[str] = None) -> float:
        if not isinstance(expr, NumberValue):
            self._error("GSL-TYPE-001", f"Expected length value, got {type(expr).__name__}", expr.span, node_id)
            return 12.0
        try:
            return Length.from_value(expr.raw, expr.unit).pt
        except ValueError as exc:
            self._error("GSL-TYPE-002", str(exc), expr.span, node_id)
            return 12.0

    def eval_length_pair_mm(self, values: List[ValueExpr], span: SourceSpan, node_id: Optional[str] = None) -> Tuple[float, float]:
        if len(values) != 2:
            self._error("GSL-TYPE-003", f"Expected 2 length values, got {len(values)}", span, node_id)
            return (0.0, 0.0)
        return (self.eval_length_mm(values[0], node_id), self.eval_length_mm(values[1], node_id))

    def eval_density_ppi(self, expr: ValueExpr, node_id: Optional[str] = None) -> float:
        if not isinstance(expr, NumberValue) or expr.unit != "ppi":
            self._error("GSL-TYPE-004", "Expected raster density with 'ppi' unit (e.g. 300ppi)", expr.span, node_id)
            return 144.0
        if expr.value <= 0 or math.isnan(expr.value) or math.isinf(expr.value):
            self._error("GSL-TYPE-005", f"Invalid ppi density: {expr.raw}", expr.span, node_id)
            return 144.0
        return float(expr.value)

    def eval_number(self, expr: ValueExpr, min_val: Optional[float] = None, max_val: Optional[float] = None, node_id: Optional[str] = None) -> float:
        if not isinstance(expr, NumberValue) or expr.unit not in (None, "%"):
            self._error("GSL-TYPE-006", f"Expected numeric value, got {type(expr).__name__}", expr.span, node_id)
            return 0.0
        val = float(expr.value) / 100.0 if expr.unit == "%" else float(expr.value)
        if math.isnan(val) or math.isinf(val):
            self._error("GSL-TYPE-007", f"Non-finite number: {expr.raw}", expr.span, node_id)
            return 0.0
        if min_val is not None and val < min_val:
            self._error("GSL-TYPE-008", f"Value {val} below minimum {min_val}", expr.span, node_id)
        if max_val is not None and val > max_val:
            self._error("GSL-TYPE-008", f"Value {val} above maximum {max_val}", expr.span, node_id)
        return val

    def eval_bool(self, expr: ValueExpr, node_id: Optional[str] = None) -> bool:
        if isinstance(expr, IdentValue) and expr.name in ("true", "false"):
            return expr.name == "true"
        self._error("GSL-TYPE-009", "Expected boolean 'true' or 'false'", expr.span, node_id)
        return False

    def eval_asset(self, expr: ValueExpr, node_id: Optional[str] = None, local_vars: Optional[Dict[str, str]] = None) -> Optional[str]:
        if isinstance(expr, FunctionValue) and expr.name == "asset":
            if len(expr.args) != 1 or not isinstance(expr.args[0], StringValue):
                self._error("GSL-TYPE-010", "asset() requires a single relative string path", expr.span, node_id)
                return None
            rel = self._interpolate(expr.args[0].value, local_vars)
            if rel.startswith(("http://", "https://", "file://")):
                self._error("GSL-SEC-001", f"Remote asset fetch forbidden by default: '{rel}'", expr.span, node_id)
                return None
            if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
                self._error("GSL-SEC-002", f"Asset path must stay within project directory: '{rel}'", expr.span, node_id)
                return None
            return rel
        self._error("GSL-TYPE-011", 'Expected asset("relative/path") reference', expr.span, node_id)
        return None

    def eval_color(self, expr: ValueExpr, node_id: Optional[str] = None) -> GSLColor:
        try:
            if isinstance(expr, ColorHexValue):
                return GSLColor.from_hex(expr.raw)
            if isinstance(expr, IdentValue):
                sw = PRINT_SWATCHES.get(expr.name.lower())
                if sw is not None:
                    c, m, y, k = (v / 100.0 for v in sw)
                    fb = (
                        int(round(255 * (1.0 - c) * (1.0 - k))),
                        int(round(255 * (1.0 - m) * (1.0 - k))),
                        int(round(255 * (1.0 - y) * (1.0 - k))),
                    )
                    return GSLColor(space="spot", channels=tuple(sw), ink_name=expr.name.lower(), fallback_rgb=fb)
                return GSLColor.from_named(expr.name)
            if isinstance(expr, ReferenceValue):
                pal = self.palettes.get(expr.namespace)
                if pal is None:
                    self._error("GSL-REF-001", f"Undefined palette '{expr.namespace}'", expr.span, node_id)
                    return GSLColor.from_named("black")
                if expr.member not in pal:
                    self._error("GSL-REF-002", f"Undefined token '{expr.namespace}.{expr.member}'", expr.span, node_id)
                    return GSLColor.from_named("black")
                return pal[expr.member]
            if isinstance(expr, FunctionValue):
                fn = expr.name.lower()
                if fn == "cmyk":
                    if len(expr.args) != 4:
                        raise ValueError("cmyk() requires 4 percentage channels")
                    ch = [float(a.value) for a in expr.args if isinstance(a, NumberValue)]
                    if len(ch) != 4:
                        raise ValueError("cmyk() arguments must be numbers/percentages")
                    return GSLColor.cmyk(*ch)
                if fn in ("rgb", "rgba"):
                    expected = 3 if fn == "rgb" else 4
                    if len(expr.args) != expected:
                        raise ValueError(f"{fn}() requires {expected} channels")
                    nums = [float(a.value) for a in expr.args if isinstance(a, NumberValue)]
                    if len(nums) != expected:
                        raise ValueError(f"{fn}() arguments must be numeric")
                    return GSLColor.rgb(nums[0], nums[1], nums[2], nums[3] if fn == "rgba" else 1.0)
                if fn == "lab":
                    if len(expr.args) != 3:
                        raise ValueError("lab() requires 3 channels (L, a, b)")
                    nums = [float(a.value) for a in expr.args if isinstance(a, NumberValue)]
                    if len(nums) != 3:
                        raise ValueError("lab() arguments must be numeric")
                    return GSLColor.lab(*nums)
                if fn == "spot":
                    if not (1 <= len(expr.args) <= 3) or not isinstance(expr.args[0], StringValue):
                        raise ValueError('spot() requires ("InkName", [tint%], [fallbackColor])')
                    ink = expr.args[0].value
                    tint = 100.0
                    fb = None
                    if len(expr.args) >= 2:
                        if isinstance(expr.args[1], NumberValue):
                            tint = float(expr.args[1].value)
                        else:
                            fb = self.eval_color(expr.args[1], node_id)
                    if len(expr.args) == 3:
                        fb = self.eval_color(expr.args[2], node_id)
                    return GSLColor.spot(ink, tint, fb)
                raise ValueError(f"Unsupported colour function '{expr.name}()'")
        except ValueError as exc:
            self._error("GSL-COLOR-001", str(exc), expr.span, node_id)
            return GSLColor.from_named("black")

        self._error("GSL-COLOR-002", f"Invalid colour expression: {type(expr).__name__}", expr.span, node_id)
        return GSLColor.from_named("black")

    # --- Cascade resolution ---

    def _collect_declarations(
        self,
        node: Node,
        inherited: Dict[str, Declaration],
        skip_unknown_check: bool = False,
        inline_run: bool = False,
    ) -> Dict[str, Declaration]:
        resolved: Dict[str, Declaration] = dict(inherited)
        explicit_decls: Dict[str, Declaration] = {}
        for item in node.body:
            if isinstance(item, Declaration):
                explicit_decls[item.name] = item

        classes: List[str] = []
        if "class" in explicit_decls:
            for v in explicit_decls["class"].values:
                if isinstance(v, StringValue):
                    classes.extend(v.value.split())
                elif isinstance(v, IdentValue):
                    classes.append(v.name)

        matched: List[Tuple[int, int, Rule]] = []
        for idx, r in enumerate(self.rules):
            if r.selector_kind == "type" and r.selector == node.kind:
                matched.append((1, idx, r))
            elif r.selector_kind == "class" and r.selector[1:] in classes:
                matched.append((10, idx, r))
            elif r.selector_kind == "id" and r.selector[1:] == node.name:
                matched.append((100, idx, r))

        matched.sort(key=lambda t: (t[0], t[1]))
        for _, _, r in matched:
            for decl in r.body:
                resolved[decl.name] = decl

        for name, decl in explicit_decls.items():
            resolved[name] = decl

        if not skip_unknown_check:
            for name, decl in explicit_decls.items():
                if name not in self.registry:
                    self._warn("GSL-PROP-001", f"Unknown property '{name}'", decl.span, node.name)
                else:
                    applies = self.registry[name].get("applies_to", [])
                    # Inline spans lower to text but retain span-only declarations.
                    if applies and node.kind not in applies and not (inline_run and "span" in applies):
                        self._warn("GSL-PROP-002", f"Property '{name}' does not apply to '{node.kind}'", decl.span, node.name)

        return resolved

    def _extract_inherited(self, decls: Dict[str, Declaration]) -> Dict[str, Declaration]:
        return {k: v for k, v in decls.items() if k in INHERITED_PROPS}

    # --- Layout helpers ---

    def _layout_text_node(self, node: GIRNode) -> None:
        layout_text(node, self._error)

    def remeasure(self, node: GIRNode, *, final=False) -> None:
        fields = self.layout_fields.get(id(node), {})
        if node.kind == "text":
            # Fit once after grid/flex placement and content resolution.
            if "fit-text" in fields:
                return
            auto = keyword(fields, "auto-height", "false", ("true", "false")) == "true"
            if auto:
                node.h_mm = 0.
            if not final and ("next-frame" in fields or
                              keyword(fields, "paginate", "false", ("true", "false")) == "true"):
                if auto:
                    reject(node, "Use a fixed height for linked or paginated frames")
                return
            self._layout_text_node(node)
            if auto:
                node.h_mm = len(node.wrapped_lines) * node.line_height * node.font_size_pt * 25.4 / 72
        elif node.kind == "image" and node.source_px_size:
            node.effective_ppi = effective_ppi(node, node.source_px_size)

    def resolve_native_resources(self, gir: GIRDocument) -> None:
        """Measure imported text and images using the local rendering environment."""
        pending = [n for page in gir.pages for layer in page.layers for n in layer.nodes]
        while pending:
            node = pending.pop()
            pending.extend(node.children)
            if node.kind == "text":
                self._layout_text_node(node)
            elif node.kind == "image" and node.src:
                path = Path(node.src)
                if path.is_absolute() or not (self.base_dir / path).resolve().is_relative_to(self.base_dir):
                    self._error("GSL-SEC-002", "Image must stay within project directory", node.source_span)
                else:
                    self._inspect_image_node(node)
        if any(d.severity == "error" for d in self.diagnostics):
            raise GSLError(self.diagnostics)

    def _inspect_image_node(self, node: GIRNode) -> None:
        if not node.src:
            return
        img_path = (self.base_dir / node.src).resolve()
        if not img_path.exists():
            return
        try:
            node.source_px_size = source_size(img_path)
            node.effective_ppi = effective_ppi(node, node.source_px_size)
        except Exception as exc:
            self._error("GSL-ASSET-002", f"Failed to decode raster asset '{node.src}': {exc}", node.source_span, node.id)

    def _apply_group_flow(self, gn: GIRNode, decls: Dict[str, Declaration]) -> None:
        """Compute deterministic child coordinates for flow: vertical | horizontal | grid."""
        flow = "none"
        if "flow" in decls and isinstance(decls["flow"].values[0], IdentValue):
            flow = decls["flow"].values[0].name
        if flow == "none" or not gn.children:
            return

        gap = self.eval_length_mm(decls["gap"].values[0], gn.id) if "gap" in decls else 0.0
        pad = self.eval_length_mm(decls["padding"].values[0], gn.id) if "padding" in decls else 0.0

        if flow == "vertical":
            cur_y = pad
            for ch in gn.children:
                ch.x_mm = pad
                ch.y_mm = cur_y
                cur_y += ch.h_mm + gap
        elif flow == "horizontal":
            cur_x = pad
            for ch in gn.children:
                ch.x_mm = cur_x
                ch.y_mm = pad
                cur_x += ch.w_mm + gap
        elif flow == "grid":
            cols = max(1, int(self.eval_number(decls["columns"].values[0], 1, 24, gn.id))) if "columns" in decls else 2
            cell_w = (gn.w_mm - 2 * pad - gap * (cols - 1)) / cols if gn.w_mm > 0 else None
            row_y = pad
            row_max_h = 0.0
            for idx, ch in enumerate(gn.children):
                col_idx = idx % cols
                if col_idx == 0 and idx > 0:
                    row_y += row_max_h + gap
                    row_max_h = 0.0
                if cell_w is not None and ch.w_mm == 0:
                    ch.w_mm = cell_w
                stride_w = cell_w if cell_w is not None else ch.w_mm
                ch.x_mm = pad + col_idx * (stride_w + gap)
                ch.y_mm = row_y
                row_max_h = max(row_max_h, ch.h_mm)

    # --- Node builders ---

    def _compile_graphic_node(
        self,
        ast_node: Node,
        inherited: Dict[str, Declaration],
        local_vars: Optional[Dict[str, str]] = None,
        *, managed=False, inline_run=False,
    ) -> GIRNode:
        if ast_node.kind == "span":
            self._error("GSL-STORY-002", "Span requires a text parent", ast_node.span)
        # Handle `use <template_name> { at: ...; param: "val"; }`
        if ast_node.kind == "use":
            tpl = self.templates.get(ast_node.name)
            if tpl is None or tpl.body is None:
                self._error("GSL-TPL-001", f"Undefined @template '{ast_node.name}'", ast_node.span, ast_node.name)
                return GIRNode(id=ast_node.name, kind="group", source_span=ast_node.span)
            decls = self._collect_declarations(ast_node, inherited, skip_unknown_check=True)
            child_vars = dict(local_vars or {})
            for item in ast_node.body:
                if isinstance(item, Declaration) and item.name not in ("at", "size", "opacity", "visible"):
                    v0 = item.values[0]
                    if isinstance(v0, StringValue):
                        child_vars[item.name] = self._interpolate(v0.value, local_vars)
                    elif isinstance(v0, NumberValue):
                        child_vars[item.name] = f"{v0.raw}{v0.unit or ''}"
                    elif isinstance(v0, IdentValue):
                        child_vars[item.name] = v0.name
            if ast_node.name in self.template_stack:
                raise GSLError([Diagnostic("GSL-TPL-002", "error", "Recursive template", ast_node.span)])
            count = self.template_counts.get(ast_node.name, 0) + 1
            self.template_counts[ast_node.name] = count
            gn = GIRNode(id=f"use_{ast_node.name}_{count}", kind="group", source_span=ast_node.span)
            if "at" in decls:
                gn.x_mm, gn.y_mm = self.eval_length_pair_mm(decls["at"].values, decls["at"].span, ast_node.name)
            if "opacity" in decls:
                gn.opacity = self.eval_number(decls["opacity"].values[0], 0.0, 1.0, ast_node.name)
            if "visible" in decls:
                gn.visible = self.eval_bool(decls["visible"].values[0], ast_node.name)
            self.template_stack.append(ast_node.name)
            for sub in tpl.body:
                if isinstance(sub, Node):
                    gn.children.append(self._compile_graphic_node(sub, inherited, child_vars))
            self.template_stack.pop()
            pending = list(gn.children)
            while pending:
                child = pending.pop()
                child.id = f"{gn.id}__{child.id}"
                pending.extend(child.children)
            return gn

        decls = self._collect_declarations(ast_node, inherited, inline_run=inline_run)
        if "areas" in decls and (ast_node.kind != "group" or
                                  keyword(decls, "layout", None, ("grid",)) != "grid" or "combine" in decls):
            self._error("GSL-GRID-001", "Areas require a grid group", decls["areas"].span)
        child_inherited = self._extract_inherited(decls)

        gn = GIRNode(id=ast_node.name, kind=ast_node.kind, source_span=ast_node.span)
        self.layout_fields[id(gn)] = decls
        if "reading-order" in decls:
            values = decls["reading-order"].values
            if (len(values) != 1 or not isinstance(values[0], NumberValue) or values[0].unit
                    or not values[0].raw.isdecimal() or not 1 <= values[0].value <= 1000000):
                reject(gn, "Expected an integer reading-order from 1 to 1000000")
            gn.reading_order = int(values[0].value)
        if "language" in decls:
            values = decls["language"].values
            if (len(values) != 1 or not isinstance(values[0], StringValue)
                    or not re.fullmatch(r"[A-Za-z]{2,8}(-[a-zA-Z0-9]{1,8})*", values[0].value)):
                reject(gn, "Expected a quoted language tag such as fr-CA")
            gn.language = values[0].value
        if "alt" in decls:
            values = decls["alt"].values
            if len(values) != 1 or not isinstance(values[0], StringValue):
                reject(gn, "Expected quoted alternative text")
            gn.alt = values[0].value.strip()

        if "at" in decls:
            gn.x_mm, gn.y_mm = self.eval_length_pair_mm(decls["at"].values, decls["at"].span, ast_node.name)
        if "size" in decls:
            gn.w_mm, gn.h_mm = self.eval_length_pair_mm(decls["size"].values, decls["size"].span, ast_node.name)
        if "to" in decls:
            gn.to_x_mm, gn.to_y_mm = self.eval_length_pair_mm(decls["to"].values, decls["to"].span, ast_node.name)
        if "radius" in decls:
            gn.radius_mm = self.eval_length_mm(decls["radius"].values[0], ast_node.name)
        if "opacity" in decls:
            gn.opacity = self.eval_number(decls["opacity"].values[0], 0.0, 1.0, ast_node.name)
        if "rotate" in decls:
            rv = decls["rotate"].values[0]
            if isinstance(rv, NumberValue):
                if rv.unit == "rad":
                    gn.rotate_deg = math.degrees(float(rv.value))
                elif rv.unit in ("deg", None):
                    gn.rotate_deg = float(rv.value)
                else:
                    self._error("GSL-TYPE-013", f"Expected angle unit (deg/rad) for 'rotate', got '{rv.unit}'", rv.span, ast_node.name)
            else:
                self._error("GSL-TYPE-013", "Expected numeric angle value for 'rotate'", rv.span, ast_node.name)
        if "blend" in decls and isinstance(decls["blend"].values[0], IdentValue):
            gn.blend = decls["blend"].values[0].name
        if "visible" in decls:
            gn.visible = self.eval_bool(decls["visible"].values[0], ast_node.name)
        if "overprint" in decls:
            gn.overprint = self.eval_bool(decls["overprint"].values[0], ast_node.name)
        if "plate" in decls and isinstance(decls["plate"].values[0], IdentValue):
            plate_id = decls["plate"].values[0].name
            if plate_id not in self.plates:
                self._error("GSL-PLATE-001", f"Undefined technical plate '{plate_id}'", decls["plate"].span, ast_node.name)
            else:
                gn.plate = plate_id
                gn.overprint = gn.overprint or self.plates[plate_id].overprint

        if "fill" in decls:
            fv = decls["fill"].values[0]
            if isinstance(fv, FunctionValue) and fv.name.lower() in ("linear-gradient", "radial-gradient"):
                g_kind = "linear" if fv.name.lower() == "linear-gradient" else "radial"
                angle = 180.0
                stop_args = list(fv.args)
                if g_kind == "linear" and stop_args and isinstance(stop_args[0], NumberValue):
                    angle = float(stop_args[0].value)
                    if stop_args[0].unit == "rad":
                        angle = math.degrees(angle)
                    elif stop_args[0].unit not in ("deg", None):
                        self._error("GSL-TYPE-013", "Expected gradient angle in deg or rad", fv.span)
                    stop_args = stop_args[1:]
                cols = [self.eval_color(a, ast_node.name) for a in stop_args]
                if len(cols) >= 2:
                    stops = [(i / (len(cols) - 1), c) for i, c in enumerate(cols)]
                    gn.fill_gradient = GIRGradient(kind=g_kind, angle_deg=angle, stops=stops)
                    gn.fill = cols[0]
                elif cols:
                    gn.fill = cols[0]
                else:
                    gn.fill = GSLColor.from_named("black")
            else:
                gn.fill = self.eval_color(fv, ast_node.name)
        elif ast_node.kind in ("rect", "circle", "ellipse", "path", "text", "qrcode", "barcode"):
            gn.fill = GSLColor.from_named("black")

        if "stroke" in decls:
            gn.stroke = self.eval_color(decls["stroke"].values[0], ast_node.name)
        if "stroke-width" in decls:
            gn.stroke_width_mm = self.eval_length_mm(decls["stroke-width"].values[0], ast_node.name)
        if "stroke-dasharray" in decls:
            gn.stroke_dasharray = [self.eval_length_mm(v, ast_node.name) for v in decls["stroke-dasharray"].values]
        if "stroke-linecap" in decls and isinstance(decls["stroke-linecap"].values[0], IdentValue):
            gn.stroke_linecap = decls["stroke-linecap"].values[0].name
        if "stroke-linejoin" in decls and isinstance(decls["stroke-linejoin"].values[0], IdentValue):
            gn.stroke_linejoin = decls["stroke-linejoin"].values[0].name
        if "shadow" in decls:
            sv = decls["shadow"].values
            if len(sv) >= 3:
                dx = self.eval_length_mm(sv[0], ast_node.name)
                dy = self.eval_length_mm(sv[1], ast_node.name)
                blur = max(0.0, self.eval_length_mm(sv[2], ast_node.name))
                scol = self.eval_color(sv[3], ast_node.name) if len(sv) >= 4 else GSLColor.rgb(0, 0, 0, 0.35)
                gn.shadow = GIRShadow(dx_mm=dx, dy_mm=dy, blur_mm=blur, color=scol)

        if ast_node.kind == "path" and "d" in decls:
            v = decls["d"].values[0]
            if isinstance(v, StringValue):
                gn.path_d = v.value
            else:
                self._error("GSL-TYPE-012", "path 'd' property must be a string", v.span, ast_node.name)

        if ast_node.kind == "polygon":
            sides = max(3, int(self.eval_number(decls["sides"].values[0], 3, 64, ast_node.name))) if "sides" in decls else 6
            r = gn.radius_mm if gn.radius_mm > 0 else 15.0
            pts = []
            for k in range(sides):
                ang = math.radians(-90.0 + k * (360.0 / sides))
                pts.append((math.cos(ang) * r, math.sin(ang) * r))
            gn.kind = "path"
            gn.path_d = f"M {pts[0][0]:.4f} {pts[0][1]:.4f} " + " ".join(f"L {px:.4f} {py:.4f}" for px, py in pts[1:]) + " Z"

        if ast_node.kind == "star":
            sides = max(3, int(self.eval_number(decls["sides"].values[0], 3, 64, ast_node.name))) if "sides" in decls else 5
            outer_r = self.eval_length_mm(decls["outer-radius"].values[0], ast_node.name) if "outer-radius" in decls else (gn.radius_mm if gn.radius_mm > 0 else 20.0)
            inner_r = self.eval_length_mm(decls["inner-radius"].values[0], ast_node.name) if "inner-radius" in decls else outer_r * 0.45
            pts = []
            for k in range(sides * 2):
                ang = math.radians(-90.0 + k * (180.0 / sides))
                rr = outer_r if k % 2 == 0 else inner_r
                pts.append((math.cos(ang) * rr, math.sin(ang) * rr))
            gn.kind = "path"
            gn.path_d = f"M {pts[0][0]:.4f} {pts[0][1]:.4f} " + " ".join(f"L {px:.4f} {py:.4f}" for px, py in pts[1:]) + " Z"

        if ast_node.kind in ("qrcode", "barcode"):
            gn.code_type = "qr" if ast_node.kind == "qrcode" else "code128"
            if "data" in decls and isinstance(decls["data"].values[0], StringValue):
                gn.code_value = self._interpolate(decls["data"].values[0].value, local_vars)
            elif "content" in decls and isinstance(decls["content"].values[0], StringValue):
                gn.code_value = self._interpolate(decls["content"].values[0].value, local_vars)

            try:
                validate_payload(gn.kind, gn.code_value)
            except ValueError as exc:
                self._error("GSL-CODE-001", str(exc), ast_node.span, gn.id)

        if ast_node.kind == "table":
            rows_raw = ""
            if "rows" in decls and isinstance(decls["rows"].values[0], StringValue):
                rows_raw = self._interpolate(decls["rows"].values[0].value, local_vars)
            parsed_rows = [
                [cell.strip() for cell in line.split("|")]
                for line in rows_raw.replace("\\n", "\n").splitlines()
                if line.strip()
            ]
            if ("rows-per-page" in decls or "merge-cells" in decls) and not parsed_rows:
                reject(gn, "Empty table")
            if parsed_rows:
                n_rows = len(parsed_rows)
                n_cols = max(len(r) for r in parsed_rows)
                col_w = gn.w_mm / max(1, n_cols)
                capacity = n_rows
                if "rows-per-page" in decls:
                    values = decls["rows-per-page"].values
                    if (len(values) != 1 or not isinstance(values[0], NumberValue)
                            or not re.fullmatch(r"[0-9]+", values[0].raw) or not 1 <= values[0].value <= 10000):
                        reject(gn, "Expected rows-per-page from 1 to 10000")
                    limit = int(values[0].value)
                    if (n_rows < 2 or any(len(row) != n_cols for row in parsed_rows)
                            or (n_rows - 1 + math.ceil((n_rows-1)/limit))*n_cols > 50000):
                        reject(gn, "Use a header and rectangular data rows within the table cell limit")
                    capacity = 1 + limit
                    self.table_breaks[id(gn)] = limit
                from .composition import merges
                spans = merges(gn, decls.get("merge-cells"), parsed_rows, capacity - 1)
                row_h = gn.h_mm / capacity
                hdr_fill = self.eval_color(decls["header-fill"].values[0], ast_node.name) if "header-fill" in decls else GSLColor.from_hex("#1e3a8a")
                hdr_color = self.eval_color(decls["header-color"].values[0], ast_node.name) if "header-color" in decls else GSLColor.from_named("white")
                stripe_fill = self.eval_color(decls["stripe-fill"].values[0], ast_node.name) if "stripe-fill" in decls else GSLColor.from_hex("#f1f5f9")
                body_color = gn.fill if (gn.fill and not gn.fill.is_none) else GSLColor.from_named("black")
                border_col = gn.stroke if (gn.stroke and not gn.stroke.is_none) else GSLColor.from_hex("#cbd5e1")
                border_w = gn.stroke_width_mm if "stroke-width" in decls else 0.25
                pad_mm = self.eval_length_mm(decls["padding"].values[0], ast_node.name) if "padding" in decls else 1.8
                ff = decls["font-family"].values[0].value if ("font-family" in decls and isinstance(decls["font-family"].values[0], StringValue)) else "Noto Sans"
                fs_pt = self.eval_length_pt(decls["font-size"].values[0], ast_node.name) if "font-size" in decls else 9.0

                if (id(gn) in self.table_breaks or spans) and (pad_mm < 0 or col_w <= 2 * pad_mm or row_h < fs_pt * 25.4 / 72 * 1.15 + pad_mm):
                    reject(gn, "Table cells are too small")
                gn.kind = "group"
                gn.fill = None
                gn.stroke = None
                for ri, row in enumerate(parsed_rows):
                    for ci in range(n_cols):
                        rs, cs = spans.get((ri, ci), (1, 1))
                        if not rs:
                            continue
                        cell_txt = row[ci] if ci < len(row) else ""
                        cx = ci * col_w
                        cy = ri * row_h
                        bg = hdr_fill if ri == 0 else (stripe_fill if ri % 2 == 0 else GSLColor.from_named("white"))
                        fg = hdr_color if ri == 0 else body_color
                        fw = 700 if ri == 0 else 400
                        gn.children.append(
                            GIRNode(
                                id=f"{ast_node.name}_r{ri}_c{ci}_bg",
                                kind="rect",
                                x_mm=cx, y_mm=cy, w_mm=col_w * cs, h_mm=row_h * rs,
                                fill=bg, stroke=border_col, stroke_width_mm=border_w,
                                opacity=1.0 if id(gn) in self.table_breaks or spans else gn.opacity, source_span=ast_node.span,
                            )
                        )
                        tn = GIRNode(
                            id=f"{ast_node.name}_r{ri}_c{ci}_txt",
                            kind="text",
                            x_mm=cx + pad_mm,
                            cell=(ri + 1, ci + 1, rs, cs),
                            y_mm=cy + max(0.5, (row_h * rs - fs_pt * 25.4 / 72.0) * 0.45),
                            w_mm=max(1.0, col_w * cs - 2 * pad_mm),
                            h_mm=max(2.0, row_h * rs - pad_mm),
                            fill=fg, content=cell_txt,
                            font_family=ff, font_size_pt=fs_pt, font_weight=fw,
                            line_height=1.15, overflow="clip",
                            opacity=1.0 if id(gn) in self.table_breaks or spans else gn.opacity, source_span=ast_node.span,
                        )
                        self._layout_text_node(tn)
                        gn.children.append(tn)

        if ast_node.kind == "text":
            if "content" in decls and isinstance(decls["content"].values[0], StringValue):
                gn.content = self._interpolate(decls["content"].values[0].value, local_vars)
            elif "content" in decls:
                self._error("GSL-TEXT-005", "Expected string content", decls["content"].span)
            if "font-family" in decls:
                families = decls["font-family"].values
                if not all(isinstance(v, StringValue) and v.value.strip() for v in families):
                    self._error("GSL-TEXT-006", "Expected quoted font family names", decls["font-family"].span)
                else:
                    gn.font_family = ", ".join(v.value for v in families)
            if "direction" in decls:
                gn.direction = getattr(decls["direction"].values[0], "name", "")
                if gn.direction not in ("ltr", "rtl", "auto"):
                    self._error("GSL-TEXT-003", "Invalid text direction", ast_node.span)
            gn.font_optical_sizing = keyword(decls, "font-optical-sizing", "none", ("none", "auto"))
            if "font-variations" in decls:
                from .typography import parse_axes
                values = decls["font-variations"].values
                if len(values) != 1 or not isinstance(values[0], StringValue):
                    reject(gn, "Expected quoted font-variations")
                gn.font_variations = values[0].value
                try:
                    parse_axes(gn.font_variations)
                except ValueError as error:
                    reject(gn, str(error))
            if "font-features" in decls:
                features = decls["font-features"].values[0]
                if isinstance(features, StringValue):
                    gn.font_features = features.value
                else:
                    self._error("GSL-TEXT-004", "Expected OpenType feature string", ast_node.span)
            kerning = keyword(decls, "font-kerning", "auto", ("auto", "normal", "none"))
            if kerning != "auto":
                features = [item.strip() for item in gn.font_features.split(",")
                            if item.strip() and item.strip().split("=")[0] != "kern"]
                features.append("kern=0" if kerning == "none" else "kern=1")
                gn.font_features = ",".join(features)
            elif inline_run and "font-kerning" in decls and not gn.font_features:
                gn.font_features = "kern=1"
            if "font-size" in decls:
                gn.font_size_pt = self.eval_length_pt(decls["font-size"].values[0], ast_node.name)
            if "font-weight" in decls:
                fw = decls["font-weight"].values[0]
                if isinstance(fw, NumberValue):
                    gn.font_weight = int(fw.value)
                elif isinstance(fw, IdentValue):
                    gn.font_weight = 700 if fw.name == "bold" else 400
            if "line-height" in decls:
                gn.line_height = self.eval_number(decls["line-height"].values[0], 0.5, 5.0, ast_node.name)
            if "text-align" in decls and isinstance(decls["text-align"].values[0], IdentValue):
                gn.text_align = decls["text-align"].values[0].name
            from .typography import is_rtl
            if "text-align" not in decls and self.gsl_version == "0.8":
                gn.text_align = "start"
            balanced = keyword(decls, "text-wrap", "normal", ("normal", "balance")) == "balance"
            if inline_run and {"optical-margin", "text-justify"} & decls.keys():
                reject(gn, "Set optical-margin and text-justify on the frame")
            optical = keyword(decls, "optical-margin", "none", ("auto", "none")) == "auto"
            kashida = keyword(decls, "text-justify", "inter-word", ("inter-word", "kashida")) == "kashida"
            if kashida and gn.text_align != "justify":
                reject(gn, "Kashida requires text-align: justify")
            mode = keyword(decls, "writing-mode", "horizontal-tb",
                           ("horizontal-tb", "vertical-rl", "vertical-lr"))
            vertical = mode != "horizontal-tb"
            if not inline_run and not vertical and "text-orientation" in decls:
                reject(gn, "Text orientation requires vertical writing")
            if inline_run and "writing-mode" in decls:
                reject(gn, "Set writing-mode on the frame")
            if "ruby" in decls and not inline_run:
                reject(gn, "Set ruby on a span")
            use_inline = balanced or optical or kashida or vertical
            if use_inline and (inline_run or self.gsl_version != "0.8" or "auto-height" in decls):
                reject(gn, "Use a fixed GSL 0.8 text frame")
            if (balanced or optical) and "wrap-around" in decls:
                reject(gn, "Use a frame without shape exclusions for balancing or optical margins")
            composed = use_inline or gn.text_align == "justify" or bool({"hyphens", "baseline-grid", "wrap-around",
                       "wrap-gap", "hanging-indent", "first-line-indent", "paragraph-gap"} & decls.keys())
            if "fit-text" in decls:
                if (self.gsl_version != "0.8" or inline_run or composed or "content" not in decls
                        or any(isinstance(s, Node) for s in ast_node.body)
                        or {"auto-height", "columns", "paginate", "next-frame", "footnote", "footnotes",
                            "endnote", "endnotes", "toc", "bibliography", "index-list"} & decls.keys()):
                    reject(gn, "fit-text requires a plain GSL 0.8 content frame with fixed dimensions")
            if not composed and not any(isinstance(s, Node) and s.kind == "span" for s in ast_node.body):
                rtl = is_rtl(gn.direction, gn.content)
                if rtl and self.gsl_version == "0.8":
                    gn.direction = "rtl"
                if gn.text_align in ("start", "end"):
                    gn.text_align = "right" if (gn.text_align == "start") == rtl else "left"
            if "overflow" in decls and isinstance(decls["overflow"].values[0], IdentValue):
                gn.overflow = decls["overflow"].values[0].name
            if "letter-spacing" in decls:
                gn.letter_spacing_pt = self.eval_length_pt(decls["letter-spacing"].values[0], ast_node.name)
            if "text-transform" in decls and isinstance(decls["text-transform"].values[0], IdentValue):
                gn.text_transform = decls["text-transform"].values[0].name
                if gn.text_transform == "uppercase":
                    gn.content = gn.content.upper()
                elif gn.text_transform == "lowercase":
                    gn.content = gn.content.lower()
                elif gn.text_transform == "capitalize":
                    gn.content = gn.content.title()
            if "text-decoration" in decls and isinstance(decls["text-decoration"].values[0], IdentValue):
                gn.text_decoration = decls["text-decoration"].values[0].name
            if "columns" in decls:
                gn.text_columns = max(1, int(self.eval_number(decls["columns"].values[0], 1, 8, ast_node.name)))
            if "column-gap" in decls:
                gn.column_gap_mm = self.eval_length_mm(decls["column-gap"].values[0], ast_node.name)
            spans = [s for s in ast_node.body if isinstance(s, Node) and s.kind == "span"]
            incompatible = {"auto-height", "heading-level", "footnote",
                            "endnote", "cite", "toc", "index-list", "bibliography"}
            if not spans and not use_inline:
                incompatible.update(("columns", "paginate", "next-frame"))
            if inline_run:
                incompatible.discard("footnote")
            if composed and incompatible & decls.keys():
                reject(gn, "Paragraph composition needs a plain fixed text frame")
            if spans or use_inline:
                runs = []
                if not spans:
                    if "content" not in decls:
                        reject(gn, "Composed text needs content or spans")
                    run = GIRNode(id=gn.id + "__body", kind="text", content=gn.content, fill=gn.fill,
                                  font_features=gn.font_features,
                                  font_family=gn.font_family, font_size_pt=gn.font_size_pt,
                                  font_variations=gn.font_variations, font_optical_sizing=gn.font_optical_sizing,
                                  font_weight=gn.font_weight, line_height=gn.line_height,
                                  text_decoration=gn.text_decoration, letter_spacing_pt=gn.letter_spacing_pt,
                                  language=gn.language, source_span=gn.source_span)
                    self.layout_fields[id(run)] = {k:v for k,v in decls.items() if k in ("language", "hyphens")}
                    gn.content = ""
                    runs.append(run)
                span_style = dict(child_inherited)
                for key in ("font-variations", "font-optical-sizing", "font-kerning", "font-features"):
                    if key in decls:
                        span_style[key] = decls[key]
                for span in spans:
                    run = self._compile_graphic_node(replace(span, kind="text"), span_style, local_vars,
                                                     inline_run=True)
                    if not vertical and "text-orientation" in self.layout_fields[id(run)]:
                        reject(run, "Text orientation requires vertical writing")
                    runs.append(run)
                grid = vertical or any("ruby" in self.layout_fields[id(run)] for run in runs)
                if grid:
                    from .cjk import compose_grid
                    if self.gsl_version != "0.8" or incompatible & decls.keys():
                        reject(gn, "Use a fixed GSL 0.8 text frame for CJK composition")
                    if {"next-frame", "wrap-around", "wrap-gap"} & decls.keys():
                        gn.writing_mode = mode
                    else:
                        compose_grid(gn, runs, self, mode)
                else:
                    for run in runs:
                        mark_span(run, self)
                if {"wrap-around", "wrap-gap"} & decls.keys():
                    if gn.rotate_deg or gn.content:
                        reject(gn, "Use an unrotated styled frame without content")
                    self.wrap_spans[id(gn)] = runs
                if "next-frame" in decls:
                    if not gn.id or gn.content or "auto-height" in decls or keyword(decls, "paginate", "false", ("true", "false")) == "true":
                        reject(gn, "Use a named fixed linked frame without content or pagination")
                    self.linked_spans[id(gn)] = runs
                elif not grid and id(gn) not in self.wrap_spans:
                    inline(gn, runs, self)
            elif gn.text_columns > 1 and self.gsl_version == "0.8":
                columns(gn, self)
            elif gn.text_columns > 1 and gn.w_mm > 0 and gn.content.strip():
                words = gn.content.split()
                n_cols = gn.text_columns
                gap = gn.column_gap_mm
                col_w = max(4.0, (gn.w_mm - (n_cols - 1) * gap) / n_cols)
                per_col = max(1, math.ceil(len(words) / n_cols))
                orig_fill = gn.fill
                gn.kind = "group"
                gn.fill = None
                for ci in range(n_cols):
                    chunk = words[ci * per_col : (ci + 1) * per_col]
                    if not chunk:
                        continue
                    col_node = GIRNode(
                        id=f"{ast_node.name}_col{ci + 1}",
                        kind="text",
                        x_mm=ci * (col_w + gap),
                        y_mm=0.0,
                        w_mm=col_w,
                        h_mm=gn.h_mm,
                        fill=orig_fill,
                        content=" ".join(chunk),
                        font_family=gn.font_family,
                        direction=gn.direction,
                        font_features=gn.font_features,
                        font_variations=gn.font_variations, font_optical_sizing=gn.font_optical_sizing,
                        font_size_pt=gn.font_size_pt,
                        font_weight=gn.font_weight,
                        line_height=gn.line_height,
                        text_align=gn.text_align,
                        overflow=gn.overflow,
                        letter_spacing_pt=gn.letter_spacing_pt,
                        text_transform=gn.text_transform,
                        text_decoration=gn.text_decoration,
                        opacity=gn.opacity,
                        source_span=ast_node.span,
                    )
                    self._layout_text_node(col_node)
                    gn.children.append(col_node)
            else:
                self.remeasure(gn)

        if ast_node.kind == "image":
            if "src" in decls:
                gn.src = self.eval_asset(decls["src"].values[0], ast_node.name, local_vars)
            if "fit" in decls and isinstance(decls["fit"].values[0], IdentValue):
                gn.fit = decls["fit"].values[0].name
            if "crop-anchor" in decls:
                gn.crop_anchor_explicit = True
                decl = decls["crop-anchor"]
                anchor = decl.values[0] if len(decl.values) == 1 else None
                if isinstance(anchor, IdentValue) and anchor.name in self.registry["crop-anchor"]["values"]:
                    gn.crop_anchor = anchor.name
                elif isinstance(anchor, NumberValue) and anchor.unit == "%":
                    self.eval_number(anchor, 0., 1., gn.id)
                    gn.crop_anchor = anchor.raw + "%"
                else:
                    self._error("GSL-TYPE-006", "Expected a crop anchor or percentage from 0% to 100%",
                                decl.span, gn.id)
            if "brightness" in decls:
                gn.brightness = self.eval_number(decls["brightness"].values[0], 0.0, 3.0, ast_node.name)
            if "contrast" in decls:
                gn.contrast = self.eval_number(decls["contrast"].values[0], 0.0, 3.0, ast_node.name)
            if "grayscale" in decls:
                gn.grayscale = self.eval_bool(decls["grayscale"].values[0], ast_node.name)
            if "blur" in decls:
                gn.blur_mm = self.eval_length_mm(decls["blur"].values[0], ast_node.name)
            if "clip-radius" in decls:
                gn.clip_radius_mm = self.eval_length_mm(decls["clip-radius"].values[0], ast_node.name)
            self._inspect_image_node(gn)

        for item in ast_node.body:
            if isinstance(item, Node) and not (ast_node.kind == "text" and item.kind == "span"):
                gn.children.append(self._compile_graphic_node(
                    item, child_inherited, local_vars, managed="layout" in decls))

        if ast_node.kind == "mask" or (ast_node.kind == "group" and "combine" in decls):
            from .vector import compose
            compose(gn, keyword(decls, "combine", None, ("union", "intersection", "difference", "xor")))
        elif ast_node.kind == "group":
            if "layout" in decls:
                if not managed:
                    arrange(gn, decls, self)
            else:
                self._apply_group_flow(gn, decls)

        return gn

    def _compile_layer(self, ast_layer: Node, inherited: Dict[str, Declaration], local_vars: Optional[Dict[str, str]] = None) -> GIRLayer:
        decls = self._collect_declarations(ast_layer, inherited)
        child_inherited = self._extract_inherited(decls)
        layer = GIRLayer(id=ast_layer.name, source_span=ast_layer.span)
        if "visible" in decls:
            layer.visible = self.eval_bool(decls["visible"].values[0], ast_layer.name)
        if "locked" in decls:
            layer.locked = self.eval_bool(decls["locked"].values[0], ast_layer.name)
        if "opacity" in decls:
            layer.opacity = self.eval_number(decls["opacity"].values[0], 0.0, 1.0, ast_layer.name)
        if "blend" in decls and isinstance(decls["blend"].values[0], IdentValue):
            layer.blend = decls["blend"].values[0].name
        if "isolation" in decls and isinstance(decls["isolation"].values[0], IdentValue):
            layer.isolation = decls["isolation"].values[0].name

        for item in ast_layer.body:
            if isinstance(item, Node):
                layer.nodes.append(self._compile_graphic_node(item, child_inherited, local_vars))
        return layer

    def _compile_page(
        self,
        ast_page: Node,
        doc_size_mm: Tuple[float, float],
        doc_bleed_mm: float,
        doc_safe_mm: float,
        inherited: Dict[str, Declaration],
        page_number: int,
    ) -> GIRPage:
        decls = self._collect_declarations(ast_page, inherited)
        child_inherited = self._extract_inherited(decls)
        page_vars = {"page_number": str(page_number), "page_id": ast_page.name}

        w_mm, h_mm = doc_size_mm
        if "size" in decls:
            w_mm, h_mm = self.eval_length_pair_mm(decls["size"].values, decls["size"].span, ast_page.name)
        bleed_mm = self.eval_length_mm(decls["bleed"].values[0], ast_page.name) if "bleed" in decls else doc_bleed_mm
        safe_mm = self.eval_length_mm(decls["safe-inset"].values[0], ast_page.name) if "safe-inset" in decls else doc_safe_mm

        trim_box = GIRBox(0.0, 0.0, w_mm, h_mm)
        bleed_box = GIRBox(-bleed_mm, -bleed_mm, w_mm + 2 * bleed_mm, h_mm + 2 * bleed_mm)
        safe_box = GIRBox(safe_mm, safe_mm, max(0.0, w_mm - 2 * safe_mm), max(0.0, h_mm - 2 * safe_mm))

        layers: List[GIRLayer] = []
        master_name: Optional[str] = None

        # Prepend @master layers if declared
        if "master" in decls and isinstance(decls["master"].values[0], IdentValue):
            master_name = decls["master"].values[0].name
            m_dir = self.masters.get(master_name)
            if m_dir is None or m_dir.body is None:
                self._error("GSL-MASTER-001", f"Undefined @master '{master_name}'", decls["master"].span, ast_page.name)
            else:
                m_implicit: List[GIRNode] = []
                for m_item in m_dir.body:
                    if isinstance(m_item, Node):
                        if m_item.kind == "layer":
                            layers.append(self._compile_layer(m_item, child_inherited, page_vars))
                        else:
                            m_implicit.append(self._compile_graphic_node(m_item, child_inherited, page_vars))
                if m_implicit:
                    layers.append(GIRLayer(id=f"master_{master_name}", nodes=m_implicit))

        master_size = len(layers)
        implicit_nodes: List[GIRNode] = []
        for item in ast_page.body:
            if isinstance(item, Node):
                if item.kind == "layer":
                    layers.append(self._compile_layer(item, child_inherited, page_vars))
                else:
                    implicit_nodes.append(self._compile_graphic_node(item, child_inherited, page_vars))

        if implicit_nodes:
            layers.append(GIRLayer(id="default", nodes=implicit_nodes))

        page = GIRPage(
            id=ast_page.name,
            trim_box=trim_box,
            bleed_box=bleed_box,
            safe_box=safe_box,
            bleed_mm=bleed_mm,
            safe_inset_mm=safe_mm,
            master=master_name,
            layers=layers,
            source_span=ast_page.span,
        )

        if master_name:
            self.master_sizes[id(page)] = master_size
        return page

    def _scope_masters(self, pages):
        """Keep master instances distinct after matching styles on their original IDs."""
        from collections import Counter
        uses = Counter(p.master for p in pages if p.master)

        def walk(layers):
            pending = [n for layer in layers for n in layer.nodes]
            while pending:
                node = pending.pop()
                yield node
                pending.extend(node.children)

        for page in pages:
            if not page.master or uses[page.master] < 2:
                continue
            count = self.master_sizes[id(page)]
            inherited = page.layers[:count]
            prefix = page.id + "__"
            names = {n.id for n in walk(inherited) if n.id}
            for node in walk(page.layers[count:]):
                if node.id in names:
                    reject(node, f"Duplicate master and page object '{node.id}'")
            for node in walk(page.layers):
                fields = self.layout_fields.get(id(node), {})
                for key in ("next-frame", "page-ref", "title-ref", "wrap-around", "href"):
                    decl = fields.get(key)
                    if not decl or len(decl.values) != 1:
                        continue
                    value = decl.values[0]
                    if key == "href" and isinstance(value, StringValue):
                        if value.value.startswith("#") and value.value[1:] in names:
                            fields[key] = replace(decl, values=[replace(value, value="#" + prefix + value.value[1:])])
                    elif isinstance(value, IdentValue) and value.name in names:
                        fields[key] = replace(decl, values=[replace(value, name=prefix + value.name)])
            for layer in inherited:
                layer.id = prefix + layer.id
            for node in walk(inherited):
                if node.id:
                    node.id = prefix + node.id
                for run in self.linked_spans.get(id(node), self.wrap_spans.get(id(node), [])):
                    run.id = prefix + run.id

    def _compile_output(self, ast_out: Node) -> GIROutputProfile:
        decls = self._collect_declarations(ast_out, {})
        prof = GIROutputProfile(id=ast_out.name)
        if "format" in decls and isinstance(decls["format"].values[0], IdentValue):
            prof.format = decls["format"].values[0].name
        if "conformance" in decls:
            v = decls["conformance"].values[0]
            prof.conformance = v.value if isinstance(v, StringValue) else (v.name if isinstance(v, IdentValue) else None)
            if prof.conformance != "PDF/X-4":
                self._warn("GSL-OUTPUT-003", "Only PDF/X-4 metadata is supported", v.span)
        if "output-intent" in decls:
            prof.output_intent = self.eval_asset(decls["output-intent"].values[0], ast_out.name)
        if "minimum-effective-ppi" in decls:
            prof.minimum_effective_ppi = self.eval_density_ppi(decls["minimum-effective-ppi"].values[0], ast_out.name)
        if "crop-marks" in decls:
            prof.crop_marks = self.eval_bool(decls["crop-marks"].values[0], ast_out.name)
        if "font-policy" in decls and isinstance(decls["font-policy"].values[0], IdentValue):
            prof.font_policy = decls["font-policy"].values[0].name
        for key in ("missing-profile", "missing-font", "unsupported-effect"):
            if key not in decls:
                continue
            values = decls[key].values
            allowed = ("error", "warn") if key == "unsupported-effect" else ("error", "allow-fallback")
            if len(values) != 1 or not isinstance(values[0], IdentValue) or values[0].name not in allowed:
                self._error("GSL-OUTPUT-001", f"Expected {allowed} for {key}", decls[key].span)
            elif key == "missing-font":
                prof.font_policy = "embed-required" if values[0].name == "error" else "allow-fallback"
            else:
                setattr(prof, key.replace("-", "_"), values[0].name)
        if "maximum-ink-coverage" in decls:
            d = decls["maximum-ink-coverage"]
            v = d.values[0]
            if len(d.values) != 1 or not isinstance(v, NumberValue) or v.unit != "%" or not 0 < v.value <= 400:
                self._error("GSL-OUTPUT-002", "Expected ink coverage in (0%, 400%]", d.span)
            else:
                prof.max_total_ink_coverage = v.value
        return prof

    def _layout_pages(self, doc_node, doc_decls, doc_inherited, size_mm, bleed_mm, safe_mm):
        pages: List[GIRPage] = []
        outputs: Dict[str, GIROutputProfile] = {}

        page_counter = 0
        for item in doc_node.body:
            if isinstance(item, Node):
                if item.kind == "page":
                    page_counter += 1
                    pages.append(self._compile_page(item, size_mm, bleed_mm, safe_mm, doc_inherited, page_counter))
                elif item.kind == "output":
                    op = self._compile_output(item)
                    outputs[op.id] = op

        if not pages:
            direct_nodes = [
                self._compile_graphic_node(item, doc_inherited)
                for item in doc_node.body
                if isinstance(item, Node) and item.kind not in ("page", "output")
            ]
            trim_box = GIRBox(0.0, 0.0, size_mm[0], size_mm[1])
            bleed_box = GIRBox(-bleed_mm, -bleed_mm, size_mm[0] + 2 * bleed_mm, size_mm[1] + 2 * bleed_mm)
            safe_box = GIRBox(safe_mm, safe_mm, max(0.0, size_mm[0] - 2 * safe_mm), max(0.0, size_mm[1] - 2 * safe_mm))
            pages.append(
                GIRPage(
                    id="page-1",
                    trim_box=trim_box,
                    bleed_box=bleed_box,
                    safe_box=safe_box,
                    bleed_mm=bleed_mm,
                    safe_inset_mm=safe_mm,
                    layers=[GIRLayer(id="default", nodes=direct_nodes)],
                )
            )

        if self.gsl_version == "0.8":
            self._scope_masters(pages)
        thread_frames(pages, self, keyword(doc_decls, "number-headings", "false", ("true", "false")) == "true")
        return pages, outputs

    # --- Top-level compile ---

    def compile(self, module: Module, raw_source: Optional[str] = None, *, review_overflow=False) -> GIRDocument:
        doc_node: Optional[Node] = None

        from .lowering import lower
        for item in lower(module, self):
            if isinstance(item, Directive):
                if item.name == "version" and item.args:
                    v = item.args[0]
                    self.gsl_version = v.raw if isinstance(v, NumberValue) else str(v)
                elif item.name == "var":
                    # @var name "value"; or @vars { name: "value"; }
                    if len(item.args) >= 2 and isinstance(item.args[0], IdentValue):
                        k = item.args[0].name
                        if k not in self.variables:
                            v0 = item.args[1]
                            self.variables[k] = v0.value if isinstance(v0, StringValue) else (v0.raw if isinstance(v0, NumberValue) else str(v0))
                    elif item.body is not None:
                        for sub in item.body:
                            if isinstance(sub, Declaration) and sub.name not in self.variables:
                                v0 = sub.values[0]
                                self.variables[sub.name] = v0.value if isinstance(v0, StringValue) else (v0.raw if isinstance(v0, NumberValue) else str(v0))
                elif item.name == "palette":
                    if not item.args or not isinstance(item.args[0], IdentValue) or item.body is None:
                        self._error("GSL-DIR-001", "@palette requires a name and block", item.span)
                        continue
                    pname = item.args[0].name
                    pmap: Dict[str, GSLColor] = {}
                    for sub in item.body:
                        if isinstance(sub, Declaration):
                            pmap[sub.name] = self.eval_color(sub.values[0], pname)
                    self.palettes[pname] = pmap
                elif item.name == "plate":
                    if not item.args or not isinstance(item.args[0], IdentValue) or item.body is None:
                        self._error("GSL-DIR-002", "@plate requires a name and block", item.span)
                        continue
                    pid = item.args[0].name
                    p_type = "spot"
                    ink_name = pid
                    overprint = True
                    choke_mm = 0.0
                    for sub in item.body:
                        if isinstance(sub, Declaration):
                            if sub.name == "type" and isinstance(sub.values[0], IdentValue):
                                p_type = sub.values[0].name
                            elif sub.name == "ink-name" and isinstance(sub.values[0], StringValue):
                                ink_name = sub.values[0].value
                            elif sub.name == "overprint":
                                overprint = self.eval_bool(sub.values[0], pid)
                            elif sub.name == "choke":
                                choke_mm = self.eval_length_mm(sub.values[0], pid)
                    self.plates[pid] = GIRPlate(id=pid, plate_type=p_type, ink_name=ink_name, overprint=overprint, choke_mm=choke_mm)
                elif item.name == "master":
                    if not item.args or not isinstance(item.args[0], IdentValue) or item.body is None:
                        self._error("GSL-DIR-003", "@master requires a name and block", item.span)
                        continue
                    self.masters[item.args[0].name] = item
                elif item.name == "template":
                    if not item.args or not isinstance(item.args[0], IdentValue) or item.body is None:
                        self._error("GSL-DIR-004", "@template requires a name and block", item.span)
                        continue
                    self.templates[item.args[0].name] = item
            elif isinstance(item, Rule):
                self.rules.append(item)
            elif isinstance(item, Node) and item.kind == "document":
                if doc_node is not None:
                    self._error("GSL-DOC-001", "Multiple document nodes in one module are not supported", item.span)
                doc_node = item

        if doc_node is None:
            self._error("GSL-DOC-002", "No 'document <id> { ... }' node found in module")
            raise GSLError(self.diagnostics, ExitCode.SYNTAX_OR_TYPE_ERROR)

        for item in doc_node.body:
            if isinstance(item, Rule):
                self.rules.append(item)

        doc_decls = self._collect_declarations(doc_node, {})
        doc_inherited = self._extract_inherited(doc_decls)

        size_mm = (210.0, 297.0)
        if "size" in doc_decls:
            size_mm = self.eval_length_pair_mm(doc_decls["size"].values, doc_decls["size"].span, doc_node.name)
        else:
            self._warn("GSL-DOC-003", "Document omits 'size'; defaulting to A4 (210mm 297mm)", doc_node.span, doc_node.name)

        bleed_mm = self.eval_length_mm(doc_decls["bleed"].values[0], doc_node.name) if "bleed" in doc_decls else 0.0
        safe_mm = self.eval_length_mm(doc_decls["safe-inset"].values[0], doc_node.name) if "safe-inset" in doc_decls else 0.0
        preview_ppi = self.eval_density_ppi(doc_decls["preview-ppi"].values[0], doc_node.name) if "preview-ppi" in doc_decls else 144.0
        working_profile = self.eval_asset(doc_decls["working-profile"].values[0], doc_node.name) if "working-profile" in doc_decls else None

        # Marker widths depend on the final page-local numbers. Rebuild from
        # the authored nodes so generated pages and labels never accumulate.
        before = len(self.diagnostics)
        for attempt in range(8):
            if attempt:
                del self.diagnostics[before:]
                self.template_counts.clear()
                self._start_layout()
            pages, outputs = self._layout_pages(doc_node, doc_decls, doc_inherited, size_mm, bleed_mm, safe_mm)
            if not self.inline_notes or place_footnotes(pages, self):
                break
        else:
            reject(next(iter(self.inline_notes.values()))[0], "Footnote numbering did not stabilize")
        from .composition import compose_pages
        compose_pages(pages, self, doc_decls, GIRNode(id=doc_node.name, kind="document", source_span=doc_node.span))
        for page in pages:
            seen = set()
            for layer in page.layers:
                pending = [layer, *layer.nodes]
                while pending:
                    graphic = pending.pop()
                    if graphic.id in seen:
                        self._error("GSL-ID-001", f"Duplicate rendered ID '{graphic.id}' on {page.id}")
                    seen.add(graphic.id)
                    if isinstance(graphic, GIRNode):
                        pending.extend(graphic.children)
        errors = [d for d in self.diagnostics if d.severity == "error"]
        # Keep overflow diagnostics blocking review, but make the measured
        # frames available for automatic repair. Normal compilation still fails.
        if any(not review_overflow or d.code != "GSL-LAYOUT-001" for d in errors):
            raise GSLError(self.diagnostics, ExitCode.SYNTAX_OR_TYPE_ERROR)

        src_bytes = (raw_source or module.file).encode("utf-8")
        source_hash = hashlib.sha256(src_bytes).hexdigest()

        return GIRDocument(
            gir_version="0.2",
            gsl_version=self.gsl_version,
            source_hash=source_hash,
            base_dir=str(self.base_dir),
            id=doc_node.name,
            size_mm=size_mm,
            bleed_mm=bleed_mm,
            safe_inset_mm=safe_mm,
            preview_ppi=preview_ppi,
            working_profile=working_profile,
            palettes=self.palettes,
            plates=self.plates,
            pages=pages,
            outputs=outputs,
        )
