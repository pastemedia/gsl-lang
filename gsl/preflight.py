"""Print production preflight engine for GSL v0.1."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .diagnostics import Diagnostic
from .gir import GIRDocument, GIRNode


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


def run_preflight(
    gir: GIRDocument,
    min_effective_ppi: Optional[float] = None,
    max_total_ink_coverage: float = 300.0,
    require_cmyk: bool = False,
    profile_name: str = "default-press",
) -> PreflightReport:
    errors: List[Diagnostic] = []
    warnings: List[Diagnostic] = []
    checks = 0

    press_prof = gir.outputs.get("press") or (next(iter(gir.outputs.values())) if gir.outputs else None)
    ppi_threshold = min_effective_ppi if min_effective_ppi is not None else (
        press_prof.minimum_effective_ppi if press_prof else 250.0
    )
    font_policy = press_prof.font_policy if press_prof else "allow-fallback"
    is_pdfx = bool(press_prof and press_prof.conformance and "PDF/X" in press_prof.conformance.upper())
    check_cmyk = require_cmyk or is_pdfx

    base_dir = Path(gir.base_dir)

    # Check working / output ICC profiles if declared
    if gir.working_profile:
        checks += 1
        if not (base_dir / gir.working_profile).exists():
            warnings.append(
                Diagnostic("GSL-PRE-001", "warning", f"Working ICC profile not found on disk: '{gir.working_profile}'")
            )
    if press_prof and press_prof.output_intent:
        checks += 1
        if not (base_dir / press_prof.output_intent).exists():
            warnings.append(
                Diagnostic("GSL-PRE-002", "warning", f"Output-intent ICC profile not found on disk: '{press_prof.output_intent}'")
            )

    def inspect_node(node: GIRNode, page_w: float, page_h: float, bleed: float) -> None:
        nonlocal checks
        if not node.visible:
            return

        # 1. Image asset existence & effective PPI
        if node.kind == "image":
            checks += 1
            if not node.src or not (base_dir / node.src).exists():
                errors.append(
                    Diagnostic("GSL-PRE-010", "error", f"Missing raster asset '{node.src}'", node.source_span, node.id)
                )
            elif node.effective_ppi is not None and node.effective_ppi < ppi_threshold:
                errors.append(
                    Diagnostic(
                        "GSL-PRE-011",
                        "error",
                        f"Effective image resolution {node.effective_ppi:.1f} ppi is below required {ppi_threshold:.0f} ppi",
                        node.source_span,
                        node.id,
                    )
                )

        # 2. Text overflow & font policy
        if node.kind == "text":
            checks += 1
            if node.overflowed:
                errors.append(
                    Diagnostic("GSL-PRE-020", "error", f"Text frame '{node.id}' overflows its bounds", node.source_span, node.id)
                )
            checks += 1
            if node.font_is_fallback:
                msg = f"Requested font '{node.font_family}' not installed; fallback would occur"
                if font_policy == "embed-required":
                    warnings.append(Diagnostic("GSL-PRE-021", "warning", msg, node.source_span, node.id))
                else:
                    warnings.append(Diagnostic("GSL-PRE-022", "warning", msg, node.source_span, node.id))

        # 3. Colour checks: TAC ink limit & RGB in press job
        for prop_name, col in (("fill", node.fill), ("stroke", node.stroke)):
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
            inspect_node(ch, page_w, page_h, bleed)

    for page in gir.pages:
        for layer in page.layers:
            if not layer.visible:
                continue
            for node in layer.nodes:
                inspect_node(node, page.trim_box.w_mm, page.trim_box.h_mm, page.bleed_mm)

    return PreflightReport(
        passed=(len(errors) == 0),
        document_id=gir.id,
        profile_name=profile_name,
        checks_run=checks,
        errors=errors,
        warnings=warnings,
    )
