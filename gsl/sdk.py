"""High-level GSL Python SDK facade for embedding in Omega Graphics SDK & desktop/server apps."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from .diagnostics import Diagnostic
from .exporters.pdf_exporter import export_pdf
from .exporters.raster_exporter import render_raster
from .exporters.svg_exporter import export_svg
from .gir import GIRDocument
from .gpack import pack_gpack
from .imposition import ImpositionSummary, impose_saddle_stitch, impose_step_and_repeat
from .parser import parse_file
from .patch import apply_patches
from .preflight import PreflightReport, run_preflight
from .proofing import ProofReport, generate_soft_proof
from .semantics import SemanticCompiler
from .separations import SeparationReport, generate_separations


class GSLProject:
    """Ergonomic programmatic interface for compiling, patching, proofing, imposing, and exporting GSL."""

    def __init__(self, source: str, base_dir: str | Path = ".", source_path: Optional[Path] = None, variables: Optional[Dict[str, str]] = None, *, variant: Optional[str] = None, time_seconds: float = 0.):
        self.time_seconds = time_seconds
        self.variant = variant
        self.source = source
        self.base_dir = Path(base_dir).resolve()
        self.source_path = source_path
        self.variables = dict(variables or {})
        self._gir: Optional[GIRDocument] = None
        self._diagnostics: List[Diagnostic] = []

    @classmethod
    def open(cls, path: str | Path, variables: Optional[Dict[str, str]] = None, *, variant: Optional[str] = None) -> "GSLProject":
        p = Path(path).resolve()
        return cls(source=p.read_text(encoding="utf-8"), base_dir=p.parent, source_path=p, variables=variables, variant=variant)

    def at_time(self, seconds: float) -> "GSLProject":
        return GSLProject(self.source, self.base_dir, self.source_path, self.variables,
                          variant=self.variant, time_seconds=seconds)

    def animate(self, out_path: str | Path, duration: float, **kwargs) -> Path:
        from .timeline import animate
        return animate(self, out_path, duration, **kwargs)

    def compile(self, strict: bool = False) -> GIRDocument:
        return self._compile(strict, review_overflow=False)

    def _compile(self, strict, *, review_overflow):
        mod = parse_file(self.source_path or self.base_dir / "<memory>", source=self.source)
        comp = SemanticCompiler(base_dir=self.base_dir, strict=strict, variables=self.variables, variant=self.variant, time_seconds=self.time_seconds)
        self._gir = comp.compile(mod, raw_source=self.source, review_overflow=review_overflow)
        self._diagnostics = comp.diagnostics
        return self._gir

    @property
    def gir(self) -> GIRDocument:
        if self._gir is None:
            return self.compile()
        return self._gir

    @property
    def revision(self) -> str:
        from hashlib import sha256
        return sha256(self.source.encode()).hexdigest()

    def patch(self, ops: List[Dict[str, Any]], *, expected_revision=None, strict=False) -> "GSLProject":
        self.source = apply_patches(self.source, ops, base_dir=self.base_dir, expected_revision=expected_revision, strict=strict)
        self.source_path = None
        self._gir = None
        return self

    def review(self, *, brief=None, profile=None, previews=None, auto_layout=False) -> dict:
        """Compile strictly and check the current source, returning the CLI review report."""
        try:
            return self._review_draft(brief=brief, profile=profile, previews=previews, auto_layout=auto_layout)
        finally:
            if any(d.severity == "error" for d in self._diagnostics):
                self._gir = None

    def _review_draft(self, *, brief=None, profile=None, previews=None, auto_layout=False):
        from .brief import review_design
        gir = self._compile(True, review_overflow=auto_layout)
        return review_design(gir, self._diagnostics, Path(brief) if brief else None,
                             Path(previews) if previews else None, profile, auto_layout=auto_layout)

    def repair(self, *, brief=None, profile=None, expected_revision=None, auto_layout=False):
        """Return (verified copy or None, review report) without modifying the source."""
        from .repair import repair
        return repair(self, brief=brief, profile=profile, expected_revision=expected_revision, auto_layout=auto_layout)

    def preflight(self, *, profile=None, **kwargs) -> PreflightReport:
        from .brand import preflight_options, read_profile
        options = preflight_options(read_profile(profile)) if profile else {}
        return run_preflight(self.gir, **{**options, **kwargs})

    def export_svg(self, out_path: str | Path, include_bleed: bool = False, page_index: int = 0,
                   *, strict: bool = False, facing: bool = False) -> Path:
        gir = self.compile(strict=True) if strict else self.gir
        return export_svg(gir, out_path, page_index=page_index, include_bleed=include_bleed, strict=strict, facing=facing)

    def export_epub(self, out_path: str | Path, *, title: Optional[str] = None,
                    language: str = "und", chapters: tuple[GSLProject, ...] = (), strict: bool = False, facing: bool = False) -> Path:
        from .exporters.epub_exporter import export_epub
        gir = self.compile(strict=True) if strict else self.gir
        others = [project.compile(strict=True) if strict else project.gir for project in chapters]
        return export_epub(gir, out_path, title=title, language=language, chapters=others, strict=strict, facing=facing)

    def export_pdf(self, out_path: str | Path, include_bleed: bool = True, crop_marks: Optional[bool] = None,
                   *, validator: Optional[str] = None, strict: bool = False, interactive: bool = False,
                   tagged: bool = False, language: str = "und", title: Optional[str] = None, facing: bool = False,
                   pdf_ua: bool = False, ua_validator: Optional[str] = None,
                   brief=None, profile=None, expected_revision=None) -> Path:
        reviewed = any(x is not None for x in (brief, profile, expected_revision))
        strict = strict or reviewed
        gir = self.compile(strict=True) if strict or validator else self.gir
        if reviewed:
            from .brief import require_pdf_review
            require_pdf_review(gir, self._diagnostics, brief, profile, expected_revision)
        return export_pdf(gir, out_path, include_bleed=include_bleed, crop_marks=crop_marks,
                          validator=validator, strict=strict, interactive=interactive,
                          tagged=tagged, language=language, title=title, facing=facing,
                          pdf_ua=pdf_ua, ua_validator=ua_validator)

    def render_png(self, out_path: str | Path, ppi: float = 300.0, include_bleed: bool = False,
                   page_index: int = 0, *, strict_codes: bool = False, verify_codes: bool = False,
                   diagnostics: Optional[List[Diagnostic]] = None):
        return render_raster(self.gir, out_path, fmt="png", ppi=ppi, page_index=page_index,
                             include_bleed=include_bleed, strict_codes=strict_codes,
                             verify_codes=verify_codes, diagnostics=diagnostics)

    def proof(self, out_path: str | Path, **kwargs) -> ProofReport:
        return generate_soft_proof(self.gir, out_path, **kwargs)

    def separate(self, out_dir: str | Path, **kwargs) -> SeparationReport:
        return generate_separations(self.gir, out_dir, **kwargs)

    def impose(self, out_path: str | Path, mode: str = "step-and-repeat",
               *, strict: bool = False, **kwargs) -> ImpositionSummary:
        gir = self.compile(strict=True) if strict else self.gir
        if mode == "saddle-stitch":
            return impose_saddle_stitch(gir, out_path, strict=strict, **kwargs)
        return impose_step_and_repeat(gir, out_path, strict=strict, **kwargs)

    def pack(self, out_gpack: str | Path) -> Path:
        if self.source_path is None:
            raise ValueError("pack() requires a file-backed GSLProject created with GSLProject.open()")
        if self.source_path.read_text(encoding="utf-8") != self.source:
            raise ValueError("Source changed since opening. Reopen the project before packing.")
        return pack_gpack(self.source_path, self.gir, out_gpack)
