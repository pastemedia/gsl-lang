"""Print production preflight engine for GSL v0.7."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image

from .barcodes import module_size_mm
from .color import contrast_ratio
from .diagnostics import Diagnostic, ExitCode, GSLError
from .image_resolution import DEFAULT_PRESS_PPI, effective_ppi, source_size
from .gir import GIRDocument, GIRNode, GIRPage
from .typography import shaped
from .font_runs import inspect_fonts


@dataclass
class PreflightReport:
    passed: bool
    document_id: str
    profile_name: str
    checks_run: int
    errors: List[Diagnostic] = field(default_factory=list)
    warnings: List[Diagnostic] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "document_id": self.document_id,
            "profile_name": self.profile_name,
            "checks_run": self.checks_run,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "errors": [d.to_dict() for d in self.errors],
            "warnings": [d.to_dict() for d in self.warnings],
        }


def validate_resolution(resolution: float) -> None:
    if not math.isfinite(resolution) or resolution <= 0:
        raise GSLError([Diagnostic("GSL-PRE-050", "error", "PPI must be positive and finite")],
                       ExitCode.SYNTAX_OR_TYPE_ERROR)


def _code_contrast(node: GIRNode, opacity: float) -> float:
    """Estimate the rendered ink against the Python exporters' white backing."""
    if node.fill and not node.fill.is_none:
        r, g, b, alpha = node.fill.to_rgba_tuple(opacity)
    else:
        r, g, b, alpha = 0, 0, 0, int(255 * opacity)

    def on_white(channel: int) -> int:
        return round(255 - (255 - channel) * alpha / 255)

    return contrast_ratio((on_white(r), on_white(g), on_white(b)), (255, 255, 255))


def check_page_codes(
    page: GIRPage, resolution: float, *, strict: bool, preview: bool = False
) -> tuple[int, List[Diagnostic], List[Diagnostic]]:
    """Check visible symbols before allocating a raster or writing its destination."""
    errors: List[Diagnostic] = []
    warnings: List[Diagnostic] = []
    checks = 0

    def visit(node: GIRNode, parent_opacity: float) -> None:
        nonlocal checks
        if not node.visible:
            return
        opacity = max(0.0, min(1.0, parent_opacity * node.opacity))
        if node.kind in ("qrcode", "barcode"):
            checks += 2
            ratio = _code_contrast(node, opacity)
            if ratio < 3:
                # Low contrast is advisory. Only indistinguishable pixels fail strict sampling.
                invisible = strict and ratio == 1
                (errors if invisible else warnings).append(Diagnostic(
                    "GSL-PRE-053", "error" if invisible else "warning",
                    f"'{node.id}' has estimated contrast {ratio:.3f}:1 against white. "
                    "Use a darker fill or increase opacity.", node.source_span, node.id))
            try:
                if not all(math.isfinite(v) and v > 0 for v in (node.w_mm, node.h_mm)):
                    raise ValueError("Code frames require positive, finite width and height")
                feature = module_size_mm(node.kind, node.code_value, node.w_mm, node.h_mm)
                if feature <= 0 or not math.isfinite(50.8 / feature):
                    raise ValueError("Code frame is too small to measure")
            except ValueError as exc:
                errors.append(Diagnostic("GSL-PRE-051", "error", str(exc), node.source_span, node.id))
            else:
                pixels = feature * resolution / 25.4
                if pixels < 2 and not math.isclose(pixels, 2):
                    fail = strict and pixels < 1 and not math.isclose(pixels, 1)
                    target = math.ceil(50.8 / feature)
                    source = "preview" if preview else "output"
                    (errors if fail else warnings).append(Diagnostic(
                        "GSL-PRE-052", "error" if fail else "warning",
                        f"'{node.id}' has {pixels:.2f} pixels per smallest feature at "
                        f"{resolution:g} ppi ({source}). Enlarge the frame or use at least "
                        f"{target} ppi for two pixels per feature.", node.source_span, node.id))

        for child in node.children:
            visit(child, opacity)

    for layer in page.layers:
        if layer.visible:
            for node in layer.nodes:
                visit(node, layer.opacity)
    return checks, errors, warnings


def _brand_set(values, key):
    if values is None:
        return None
    if not isinstance(values, list) or not values or any(
        not isinstance(v, str) or not v.strip()
        or (key == "allowed_colors" and not re.fullmatch(r"#[0-9a-fA-F]{6}", v))
        for v in values
    ):
        raise GSLError([Diagnostic("GSL-PRE-BRAND", "error", f"Invalid {key} list")],
                       ExitCode.SYNTAX_OR_TYPE_ERROR)
    return {v.strip().casefold() for v in values}


def _brand_colors(node):
    if node.fill_gradient:
        for i, (_, color) in enumerate(node.fill_gradient.stops, 1):
            yield f"gradient stop {i}", color
    else:
        yield "fill", node.fill
    if node.stroke_width_mm > 0:
        yield "stroke", node.stroke
    if node.shadow:
        yield "shadow", node.shadow.color


def run_preflight(
    gir: GIRDocument,
    min_effective_ppi: Optional[float] = None,
    max_total_ink_coverage: Optional[float] = None,
    require_cmyk: bool = False,
    profile_name: str = "default-press",
    ppi: Optional[float] = None,
    allowed_colors: Optional[List[str]] = None,
    allowed_fonts: Optional[List[str]] = None,
) -> PreflightReport:
    palette = _brand_set(allowed_colors, "allowed_colors")
    families = _brand_set(allowed_fonts, "allowed_fonts")
    errors: List[Diagnostic] = []
    warnings: List[Diagnostic] = []
    checks = 0
    resolution = gir.preview_ppi if ppi is None else ppi
    validate_resolution(resolution)

    press_prof = gir.outputs.get("press") or (next(iter(gir.outputs.values())) if gir.outputs else None)
    ppi_threshold = min_effective_ppi if min_effective_ppi is not None else (
        press_prof.minimum_effective_ppi if press_prof else DEFAULT_PRESS_PPI
    )
    font_policy = press_prof.font_policy if press_prof else "allow-fallback"
    is_pdfx = bool(press_prof and press_prof.conformance and "PDF/X" in press_prof.conformance.upper())
    check_cmyk = require_cmyk or is_pdfx

    base_dir = Path(gir.base_dir).resolve()
    # Share decoded dimensions across placements, never across preflight runs.
    image_sizes: dict[Path, tuple[int, int] | None] = {}

    from .icc import profile, project_asset, output_profile
    if max_total_ink_coverage is None:
        max_total_ink_coverage = (press_prof.max_total_ink_coverage if press_prof else None) or 300.0
    if gir.working_profile:
        checks += 1
        try:
            profile(project_asset(gir, gir.working_profile), cmyk=False)
        except GSLError as exc:
            errors.extend(exc.diagnostics)
    if press_prof and press_prof.output_intent:
        checks += 1
        try:
            selected, description = output_profile(gir)
            if selected != project_asset(gir, press_prof.output_intent):
                warnings.append(Diagnostic("GSL-PRE-002", "warning", f"Using fallback {description}"))
        except GSLError as exc:
            errors.extend(exc.diagnostics)

    def inspect_image(node: GIRNode) -> None:
        def reject(code: str, message: str) -> None:
            errors.append(Diagnostic(code, "error", message, node.source_span, node.id))

        try:
            path = (base_dir / (node.src or "")).resolve()
            if (not node.src or Path(node.src).is_absolute()
                    or not path.is_relative_to(base_dir) or not path.is_file()):
                reject("GSL-PRE-010", f"Missing or out-of-project raster asset '{node.src}'")
                return
            if path not in image_sizes:
                image_sizes[path] = None
                image_sizes[path] = source_size(path, decode=True)
            size = image_sizes[path]
        except (OSError, RuntimeError, ValueError, SyntaxError, Image.DecompressionBombError):
            size = None
        if size is None:
            reject("GSL-PRE-012", f"Unreadable image '{node.src}'")
            return
        density = effective_ppi(node, size)
        if density is not None and density < ppi_threshold:
            reject("GSL-PRE-011",
                   f"Effective image resolution {density:.1f} ppi is below required {ppi_threshold:.0f} ppi")

    def inspect_node(node: GIRNode, page_w: float, page_h: float, bleed: float, parent_opacity: float) -> None:
        nonlocal checks
        if not node.visible:
            return

        opacity = parent_opacity * node.opacity
        if opacity > 0 and families is not None and node.kind == "text":
            declared = [f.strip() for f in node.font_family.split(",")]
            resolved = []
            if shaped(node):
                try:
                    lines = node.wrapped_lines or [node.content]
                    resolved, _ = inspect_fonts(node, lines)
                except GSLError as exc:
                    errors.extend(exc.diagnostics)
            seen = set()
            for family in declared + resolved:
                if family.casefold() in seen:
                    continue
                seen.add(family.casefold())
                checks += 1
                if family.casefold() not in families:
                    errors.append(Diagnostic("GSL-PRE-FONT", "error",
                        f"Unapproved font family '{family.strip()}'", node.source_span, node.id))
        if opacity > 0 and palette is not None:
            for part, color in _brand_colors(node):
                if color is None or color.is_none or color.alpha <= 0:
                    continue
                checks += 1
                rgb = "#{:02x}{:02x}{:02x}".format(*color.to_rgb_tuple())
                if rgb not in palette:
                    errors.append(Diagnostic("GSL-PRE-COLOR", "error",
                        f"Unapproved {part} color {rgb}", node.source_span, node.id))

        if node.shadow and (node.kind not in ("rect", "ellipse", "circle") or node.shadow.blur_mm > 0):
            reject = press_prof and press_prof.unsupported_effect == "error"
            (errors if reject else warnings).append(Diagnostic(
                "GSL-PRE-EFFECT", "error" if reject else "warning",
                "PDF cannot reproduce this shadow exactly", node.source_span, node.id))
        if node.fill_gradient and any(col.space == "spot" for _, col in node.fill_gradient.stops):
            reject = press_prof and press_prof.unsupported_effect == "error"
            (errors if reject else warnings).append(Diagnostic(
                "GSL-PRE-EFFECT", "error" if reject else "warning",
                "PDF gradient spot stops use process CMYK equivalents", node.source_span, node.id))
        # 1. Image asset existence & effective PPI
        if node.kind == "image":
            checks += 1
            inspect_image(node)

        # 2. Text overflow & font policy
        if node.kind == "text":
            checks += 1
            if node.overflowed:
                errors.append(
                    Diagnostic("GSL-PRE-020", "error", f"Text frame '{node.id}' overflows its bounds", node.source_span, node.id)
                )
            checks += 1
            if node.missing_glyphs:
                errors.append(Diagnostic("GSL-PRE-023", "error", f"{node.missing_glyphs} missing glyphs", node.source_span, node.id))
            if node.font_is_fallback:
                msg = f"Requested font '{node.font_family}' not installed; fallback would occur"
                if font_policy == "embed-required":
                    errors.append(Diagnostic("GSL-PRE-021", "error", msg, node.source_span, node.id))
                else:
                    warnings.append(Diagnostic("GSL-PRE-022", "warning", msg, node.source_span, node.id))

        # 3. Colour checks: TAC ink limit & RGB in press job
        paints = [("stroke", node.stroke)]
        if node.fill_gradient and node.fill_gradient.stops:
            paints.extend((f"gradient stop {i}", col)
                          for i, (_, col) in enumerate(node.fill_gradient.stops, 1))
        else:
            paints.append(("fill", node.fill))
        if node.shadow:
            paints.append(("shadow", node.shadow.color))
        for prop_name, col in paints:
            if col is None or col.is_none:
                continue
            checks += 1
            tac = col.total_ink_coverage
            if tac is not None and tac > max_total_ink_coverage:
                errors.append(
                    Diagnostic(
                        "GSL-PRE-030",
                        "error",
                        f"CMYK total ink coverage {tac:.1f}% on {prop_name} exceeds limit {max_total_ink_coverage:.0f}%",
                        node.source_span,
                        node.id,
                    )
                )
            if check_cmyk and col.space == "rgb":
                # Pure white/black allowed as warning; chromatic RGB flagged
                rgb = col.to_rgb_tuple()
                if rgb not in ((255, 255, 255), (0, 0, 0)):
                    warnings.append(
                        Diagnostic(
                            "GSL-PRE-031",
                            "warning",
                            f"RGB colour used on {prop_name} in press/PDF-X job; convert to CMYK or Spot explicitly",
                            node.source_span,
                            node.id,
                        )
                    )

        # 4. Out-of-page bounds check (outside bleed box)
        if node.kind in ("rect", "image", "text") and node.w_mm > 0 and node.h_mm > 0:
            checks += 1
            if (
                node.x_mm + node.w_mm < -bleed
                or node.y_mm + node.h_mm < -bleed
                or node.x_mm > page_w + bleed
                or node.y_mm > page_h + bleed
            ):
                warnings.append(
                    Diagnostic("GSL-PRE-040", "warning", f"Node '{node.id}' lies completely outside page bleed box", node.source_span, node.id)
                )

        for ch in node.children:
            inspect_node(ch, page_w, page_h, bleed, opacity)

    for page in gir.pages:
        count, failures, notices = check_page_codes(page, resolution, preview=ppi is None, strict=ppi is not None)
        checks += count
        errors.extend(failures)
        warnings.extend(notices)
        for layer in page.layers:
            if not layer.visible:
                continue
            for node in layer.nodes:
                inspect_node(node, page.trim_box.w_mm, page.trim_box.h_mm, page.bleed_mm, layer.opacity)

    return PreflightReport(
        passed=(len(errors) == 0),
        document_id=gir.id,
        profile_name=profile_name,
        checks_run=checks,
        errors=errors,
        warnings=warnings,
    )


def enforce_output(gir, strict=False):
    press = gir.outputs.get("press") or next(iter(gir.outputs.values()), None)
    report = run_preflight(gir)
    errors = [d for d in report.errors if strict or d.code in ("GSL-PRE-021", "GSL-PRE-EFFECT")
              or (d.code == "GSL-PRE-030" and press and press.max_total_ink_coverage is not None)]
    if errors:
        raise GSLError(errors, ExitCode.PREFLIGHT_FAILURE)
