"""GSL CLI — Graphic Styling Language v0.8 command-line compiler, proofing, duplex imposition, separations, VDP, and AI-first patcher."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Dict, List, Optional

from . import __version__
from .diagnostics import Diagnostic, ExitCode, GSLError
from .exporters.pdf_exporter import export_pdf
from .exporters.raster_exporter import render_raster
from .exporters.svg_exporter import export_svg
from .formatter import format_source
from .gir import GIRDocument
from .gpack import pack_gpack, unpack_gpack
from .importers.html_adapter import compile_html_with_gsl
from .importers.svg_adapter import import_svg_to_gir
from .imposition import impose_saddle_stitch, impose_step_and_repeat
from .parser import parse_file
from .patch import apply_patches
from .preflight import run_preflight
from .proofing import generate_soft_proof
from .semantics import SemanticCompiler
from .separations import generate_separations
from .vdp import run_vdp_batch_pdf

TEMPLATES = {
    "a4-poster": """@version 0.8;

@palette brand {
  ink: cmyk(100%, 76%, 0%, 18%);
  accent: cmyk(0%, 90%, 85%, 0%);
  paper: cmyk(0%, 0%, 0%, 0%);
}

document poster {
  size: 210mm 297mm;
  bleed: 3mm;
  safe-inset: 5mm;
  preview-ppi: 144ppi;

  page front {
    layer background {
      rect paper { at: -3mm -3mm; size: 216mm 303mm; fill: brand.paper; }
      rect header_bar { at: -3mm -3mm; size: 216mm 48mm; fill: brand.ink; }
    }
    layer typography {
      text heading {
        content: "OMEGA OFFSET PRINTERS";
        at: 15mm 16mm;
        size: 180mm 24mm;
        font-family: "Noto Sans";
        font-size: 24pt;
        font-weight: 800;
        fill: white;
        overflow: error;
      }
    }
  }
}
""",
}


def _parse_kv_vars(var_list: Optional[List[str]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in var_list or []:
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _load_gir(
    source_path: Optional[str],
    html_path: Optional[str] = None,
    style_path: Optional[str] = None,
    svg_path: Optional[str] = None,
    strict: bool = False,
    variables: Optional[Dict[str, str]] = None,
    variant: Optional[str] = None,
    time_seconds: float = 0.,
    review_overflow: bool = False,
):
    if (variant or time_seconds) and (html_path or svg_path or not source_path or Path(source_path).suffix.lower() == ".gir"):
        raise GSLError([Diagnostic("GSL-VARIANT-002", "error", "Variants and time sampling require GSL source")])
    if html_path:
        hp = Path(html_path).resolve()
        if not hp.exists():
            raise GSLError([Diagnostic("GSL-IO-001", "error", f"HTML file not found: {html_path}")], ExitCode.RESOURCE_ERROR)
        sp = Path(style_path).resolve() if style_path else None
        if sp and not sp.exists():
            raise GSLError([Diagnostic("GSL-IO-001", "error", f"Style file not found: {style_path}")], ExitCode.RESOURCE_ERROR)
        style_src = sp.read_text(encoding="utf-8") if sp else ""
        return compile_html_with_gsl(hp.read_text(encoding="utf-8"), style_src, base_dir=hp.parent, html_filename=str(hp), style_filename=str(sp) if sp else "<none>", strict=strict)

    if svg_path:
        svp = Path(svg_path).resolve()
        if not svp.exists():
            raise GSLError([Diagnostic("GSL-IO-001", "error", f"SVG file not found: {svg_path}")], ExitCode.RESOURCE_ERROR)
        return import_svg_to_gir(svp.read_text(encoding="utf-8"), base_dir=svp.parent, filename=str(svp))

    if not source_path:
        raise GSLError([Diagnostic("GSL-CLI-001", "error", "No input .gsl, --html, or --svg file provided")], ExitCode.SYNTAX_OR_TYPE_ERROR)

    p = Path(source_path).resolve()
    if p.suffix.lower() == ".gir":
        from .lowering import SUPPORTED
        gir = GIRDocument.from_json(p.read_text(encoding="utf-8"))
        if strict and (gir.gsl_version not in SUPPORTED or gir.gir_version not in ("0.1", "0.2")):
            raise GSLError([Diagnostic("GSL-VERSION-002", "error", "Unsupported GSL or GIR version")])
        return gir, []

    source = p.read_text(encoding="utf-8") if p.is_file() else None
    mod = parse_file(p, source=source)
    comp = SemanticCompiler(base_dir=p.parent, strict=strict, variables=variables, variant=variant, time_seconds=time_seconds)
    gir = comp.compile(mod, raw_source=source, review_overflow=review_overflow)
    return gir, comp.diagnostics


def _emit_diagnostics(diags: List[Diagnostic], as_json: bool) -> None:
    if as_json:
        print(json.dumps([d.to_dict() for d in diags], indent=2, ensure_ascii=False))
    else:
        for d in diags:
            print(d.format_human(), file=sys.stderr if d.severity == "error" else sys.stdout)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gsl", description="GSL — Graphic Styling Language v0.8 CLI")
    p.add_argument("--version", action="version", version=f"gsl {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Scaffold a starter GSL document")
    p_init.add_argument("--template", choices=sorted(TEMPLATES.keys()), default="a4-poster")
    p_init.add_argument("--out", default="poster.gsl")

    p_chk = sub.add_parser("check", help="Parse and type-check a GSL file")
    p_chk.add_argument("input")
    p_chk.add_argument("--strict", action="store_true")
    p_chk.add_argument("--json", action="store_true", dest="as_json")

    review = sub.add_parser("review", help="Check artwork against a design brief and render page previews for AI review")
    review.add_argument("input")
    review.add_argument("--brief", type=Path)
    review.add_argument("--auto-layout", action="store_true", help="Detect painted overlaps without pair rules")
    review.add_argument("--previews", type=Path, help="New directory for PNG previews")
    review.add_argument("--profile", type=Path, help="Reusable .gslbrand tokens or JSON preflight profile")
    review.add_argument("--variant")
    review.set_defaults(as_json=True)

    assets = sub.add_parser("analyse-assets", help="Report image colors, dimensions, print sizes and duplicates")
    assets.add_argument("directory", type=Path)

    plan = sub.add_parser("plan-images", help="Plan local and generated images for a design or campaign")
    plan.add_argument("input", type=Path)
    plan.add_argument("--profile", type=Path)
    create = sub.add_parser("create", help="Compose, repair and proof a semantic GSL design")
    create.add_argument("input", type=Path)
    create.add_argument("--out", type=Path, required=True)
    create.add_argument("--profile", type=Path)
    create.add_argument("--image-provider", type=Path, help="Trusted executable returning PNG for each missing prompted image")
    create.add_argument("--style", type=Path, help="Apply a reusable @style to a design or campaign")
    save = sub.add_parser("save-style", help="Save preferences from selected reviewed designs")
    save.add_argument("packages", type=Path, nargs="+")
    save.add_argument("--concept", help="Select a passing layout instead of the winner")
    save.add_argument("--out", type=Path, required=True)
    visual = create.add_mutually_exclusive_group()
    visual.add_argument("--critic", type=Path, help="Trusted local executable receiving proof JSON on stdin")
    visual.add_argument("--feedback", type=Path, help="Agent visual feedback JSON keyed by proof ID")

    repair = sub.add_parser("repair", help="Correct layout and contrast failures into a verified copy")
    repair.add_argument("input", type=Path)
    repair.add_argument("--brief", type=Path)
    repair.add_argument("--auto-layout", action="store_true", help="Resolve painted overlaps with or without a brief")
    repair.add_argument("--profile", type=Path)
    repair.add_argument("--expected-revision")
    repair.add_argument("--out", type=Path, required=True, help="New .gsl file beside the source")

    p_fmt = sub.add_parser("fmt", help="Format a GSL file to canonical syntax")
    p_fmt.add_argument("input")
    p_fmt.add_argument("--write", action="store_true")

    p_cmp = sub.add_parser("compile", help="Compile .gsl (or --html + --style, or --svg) to .gir")
    p_cmp.add_argument("input", nargs="?")
    p_cmp.add_argument("--html")
    p_cmp.add_argument("--style")
    p_cmp.add_argument("--svg")
    p_cmp.add_argument("--var", action="append")
    p_cmp.add_argument("--strict", action="store_true")
    p_cmp.add_argument("--out", required=True)

    p_ren = sub.add_parser("render", help="Render GSL/GIR to raster PNG, JPEG, or TIFF")
    p_ren.add_argument("input")
    p_ren.add_argument("--format", choices=["png", "jpeg", "jpg", "tiff", "tif"], default="png")
    p_ren.add_argument("--ppi", type=float, default=None)
    p_ren.add_argument("--verify-codes", action="store_true",
                       help="Decode rendered QR and Code 128B symbols before saving (requires scan extra)")
    p_ren.add_argument("--strict-codes", action="store_true",
                       help="Fail on QR or barcode features below one pixel or invisible against white")
    p_ren.add_argument("--bleed", action="store_true")
    p_ren.add_argument("--page", type=int, default=0)
    p_ren.add_argument("--var", action="append")
    p_ren.add_argument("--out", required=True)

    p_exp = sub.add_parser("export", help="Export GSL/GIR to SVG, PDF or fixed-layout EPUB")
    p_exp.add_argument("input")
    p_exp.add_argument("--brief", type=Path, help="Require PDF pages to pass a GSL design brief")
    p_exp.add_argument("--profile", type=Path, help="Apply brand checks before PDF export")
    p_exp.add_argument("--expected-revision", help="Require a reviewed source hash for PDF export")
    p_exp.add_argument("--format", choices=["svg", "pdf", "epub"], required=True)
    p_exp.add_argument("--chapter", action="append", default=[], help="Append a GSL or GIR document to EPUB, in order")
    p_exp.add_argument("--title", help="EPUB or tagged PDF title (defaults to document ID)")
    p_exp.add_argument("--language", default="und", help="EPUB or tagged PDF language tag, e.g. en or fr-CA")
    p_exp.add_argument("--bleed", action="store_true")
    p_exp.add_argument("--crop-marks", action="store_true", default=None)
    p_exp.add_argument("--page", type=int, default=0)
    p_exp.add_argument("--var", action="append")
    p_exp.add_argument("--out", required=True)

    p_exp.add_argument("--pdf-ua", action="store_true", help="Require veraPDF PDF/UA-1 validation")
    p_exp.add_argument("--ua-validator", help="Path to veraPDF CLI for --pdf-ua")
    p_exp.add_argument("--tagged", action="store_true", help="Export a structured interactive PDF with --language")
    p_exp.add_argument("--facing", action="store_true", help="Facing PDF or EPUB pages, or a paired SVG proof")
    p_exp.add_argument("--interactive", action="store_true", help="Export PDF with clickable links and no PDF/X intent")
    p_exp.add_argument("--pdfx-validator", metavar="EXECUTABLE", help="Require an independent PDF/X-4 validator to accept the staged PDF")
    p_exp.add_argument("--strict", action="store_true", help="Require strict compilation and preflight")
    p_pre = sub.add_parser("preflight", help="Run print preflight verification")
    p_pre.add_argument("input")
    p_pre.add_argument("--profile")
    p_pre.add_argument("--ppi", type=float, help="Check QR and barcode sampling at this output resolution")
    p_pre.add_argument("--json", action="store_true", dest="as_json")

    p_pk = sub.add_parser("pack", help="Package a GSL project into .gpack")
    p_pk.add_argument("input")
    p_pk.add_argument("--out", required=True)

    p_upk = sub.add_parser("unpack", help="Securely unpack a .gpack archive")
    p_upk.add_argument("input")
    p_upk.add_argument("--out", required=True)

    p_pat = sub.add_parser("patch", help="Apply deterministic AI-first JSON AST patches")
    p_pat.add_argument("--expected-revision")
    p_pat.add_argument("--strict", action="store_true")
    p_pat.add_argument("input")
    p_pat.add_argument("--ops", required=True)
    p_pat.add_argument("--out")

    p_bat = sub.add_parser("batch", help="Variable-Data Printing: template + CSV/JSON -> multi-page PDF")
    p_bat.add_argument("input")
    p_bat.add_argument("--data", required=True)
    p_bat.add_argument("--bleed", action="store_true")
    p_bat.add_argument("--crop-marks", action="store_true", default=None)
    p_bat.add_argument("--out", required=True)

    p_imp = sub.add_parser("impose", help="Impose GSL job onto press sheets (step-and-repeat, duplex, or saddle-stitch)")
    p_imp.add_argument("input")
    p_imp.add_argument("--mode", choices=["step-and-repeat", "saddle-stitch"], required=True)
    p_imp.add_argument("--sheet", default="SRA3")
    p_imp.add_argument("--gutter", type=float, default=6.0)
    p_imp.add_argument("--margin", type=float, default=12.0)
    p_imp.add_argument("--creep", type=float, default=0.0)
    p_imp.add_argument("--duplex", action="store_true")
    p_imp.add_argument("--back-offset-x", type=float, default=0.0)
    p_imp.add_argument("--back-offset-y", type=float, default=0.0)
    p_imp.add_argument("--page", type=int, default=0)
    p_imp.add_argument("--json", action="store_true", dest="as_json")
    p_imp.add_argument("--strict", action="store_true", help="Require strict compilation and preflight of imposed pages")
    p_imp.add_argument("--out", required=True)

    for command in (p_chk, p_cmp, p_exp, p_ren, p_pre, p_imp):
        command.add_argument("--time", type=float, default=0., help="Sample timeline in seconds")
        command.add_argument("--variant", help="Apply a named GSL artboard variant")

    animation = sub.add_parser("animate", help="Render a looping GIF from GSL source")
    animation.add_argument("input")
    animation.add_argument("--duration", type=float, required=True)
    animation.add_argument("--fps", type=int, default=12)
    animation.add_argument("--ppi", type=float, default=96.)
    animation.add_argument("--variant")
    animation.add_argument("--page", type=int, default=0)
    animation.add_argument("--out", required=True)

    p_sep = sub.add_parser("separate", help="Generate CMYK + Spot separation plates and TAC ink heatmap")
    p_sep.add_argument("input")
    p_sep.add_argument("--out-dir", required=True)
    p_sep.add_argument("--ppi", type=float, default=150.0)
    p_sep.add_argument("--tac-limit", type=float, default=300.0)
    p_sep.add_argument("--page", type=int, default=0)
    p_sep.add_argument("--json", action="store_true", dest="as_json")

    p_prf = sub.add_parser("proof", help="Generate ICC / press-stock soft proof with out-of-gamut overlay")
    p_prf.add_argument("input")
    p_prf.add_argument("--intent", choices=["perceptual", "relative-colorimetric", "saturation", "absolute-colorimetric"], default="relative-colorimetric")
    p_prf.add_argument("--stock", choices=["coated", "uncoated"], default="coated")
    p_prf.add_argument("--icc", default=None)
    p_prf.add_argument("--ppi", type=float, default=144.0)
    p_prf.add_argument("--page", type=int, default=0)
    p_prf.add_argument("--json", action="store_true", dest="as_json")
    p_prf.add_argument("--out", required=True)

    p_watch = sub.add_parser("watch", help="Watch a .gsl file and re-export SVG on changes")
    sub.add_parser("lsp", help="Start GSL Language Server Protocol (JSON-RPC stdio)")
    p_stu = sub.add_parser("studio", help="Start live local GSL Studio HTTP server")
    p_stu.add_argument("--host", default="127.0.0.1")
    p_stu.add_argument("--port", type=int, default=8765)
    p_watch.add_argument("input")
    p_watch.add_argument("--out", required=True)
    p_watch.add_argument("--interval", type=float, default=0.5)

    p_des = sub.add_parser("design", help="Generate complete GSL graphic design from a prompt or preset")
    p_des.add_argument("--prompt", default="", help="Natural language design description")
    p_des.add_argument("--type", dest="design_type", default=None, help="Preset type (poster, card, flyer, social, story, thumbnail, banner, packaging, certificate, menu, invoice)")
    p_des.add_argument("--palette", default=None, help="Color harmony (corporate, luxury, vibrant, minimal, nature, tech, sunset, monochrome)")
    p_des.add_argument("--brand", default="GSL STUDIO")
    p_des.add_argument("--title", default=None)
    p_des.add_argument("--subtitle", default=None)
    p_des.add_argument("--qr", default=None, help="Optional QR code URL/data")
    p_des.add_argument("--barcode", default=None, help="Optional Code 128B barcode value")
    p_des.add_argument("--out", required=True, help="Output .gsl path")
    p_des.add_argument("--json", action="store_true", dest="as_json")

    p_crit = sub.add_parser("critique", help="Audit a GSL design for WCAG contrast, bleed, safe margins, hierarchy, and PPI")
    p_crit.add_argument("input")
    p_crit.add_argument("--json", action="store_true", dest="as_json")

    p_dxf = sub.add_parser("import-dxf", help="Import DXF dieline entities into a GSL @plate cutting layer")
    p_dxf.add_argument("input")
    p_dxf.add_argument("--out", required=True)
    p_dxf.add_argument("--plate", default="die-cut")
    p_dxf.add_argument("--ink", default="DieCut")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "init":
            out = Path(args.out)
            if out.exists():
                raise GSLError([Diagnostic("GSL-IO-002", "error", f"Refusing to overwrite existing file '{out}'")], ExitCode.IO_OR_SECURITY_ERROR)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(TEMPLATES[args.template], encoding="utf-8")
            print(f"Created {out} from template '{args.template}'")
            return int(ExitCode.SUCCESS)

        if args.command == "analyse-assets":
            from .art_direction import analyse_directory
            print(json.dumps(analyse_directory(args.directory), ensure_ascii=False, indent=2))
            return int(ExitCode.SUCCESS)

        if args.command == "save-style":
            from .design_style import save_style
            settings = save_style(args.packages, args.out, concept=args.concept)
            print(json.dumps({"passed": True, "style": settings}, ensure_ascii=False, indent=2))
            return int(ExitCode.SUCCESS)

        if args.command == "plan-images":
            from .image_plan import image_plan
            print(json.dumps(image_plan(args.input, args.profile), ensure_ascii=False, indent=2))
            return int(ExitCode.SUCCESS)

        if args.command == "create":
            from .image_plan import command_provider
            from .autonomous import create
            from .design_critic import command_critic, file_critic
            critic = command_critic(args.critic) if args.critic else file_critic(args.feedback) if args.feedback else None
            result = create(args.input, args.out, args.profile, critic=critic, style=args.style,
                            image_provider=command_provider(args.image_provider) if args.image_provider else None)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(ExitCode.SUCCESS if result["passed"] else ExitCode.PREFLIGHT_FAILURE)

        if args.command == "repair":
            from .repair import repair_file
            result = repair_file(args.input, args.out, brief=args.brief, profile=args.profile,
                                 expected_revision=args.expected_revision, auto_layout=args.auto_layout)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(ExitCode.SUCCESS if result["passed"] else ExitCode.PREFLIGHT_FAILURE)

        if args.command == "review":
            from .brief import review_design
            gir, diags = _load_gir(args.input, variant=args.variant, strict=True, review_overflow=args.auto_layout)
            result = review_design(gir, diags, args.brief, args.previews, args.profile, auto_layout=args.auto_layout)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(ExitCode.SUCCESS if result["passed"] else ExitCode.PREFLIGHT_FAILURE)

        if args.command == "check":
            gir, diags = _load_gir(args.input, variant=args.variant, time_seconds=args.time, strict=args.strict)
            if args.as_json:
                print(json.dumps({"status": "ok", "document_id": gir.id, "diagnostics": [d.to_dict() for d in diags]}, indent=2, ensure_ascii=False))
            else:
                _emit_diagnostics(diags, as_json=False)
                print(f"OK: {gir.id} ({len(gir.pages)} page(s), {len(diags)} warning(s))")
            return int(ExitCode.SUCCESS)

        if args.command == "fmt":
            p = Path(args.input)
            if not p.exists():
                raise GSLError([Diagnostic("GSL-IO-001", "error", f"File not found: {p}")], ExitCode.RESOURCE_ERROR)
            formatted = format_source(p.read_text(encoding="utf-8"), filename=str(p))
            if args.write:
                p.write_text(formatted, encoding="utf-8")
            else:
                sys.stdout.write(formatted)
            return int(ExitCode.SUCCESS)

        if args.command == "compile":
            gir, diags = _load_gir(args.input, variant=args.variant, time_seconds=args.time, html_path=args.html, style_path=args.style, svg_path=args.svg, strict=args.strict, variables=_parse_kv_vars(args.var))
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(gir.to_json(indent=2), encoding="utf-8")
            _emit_diagnostics(diags, as_json=False)
            print(f"Compiled GIR v{gir.gir_version} -> {out}")
            return int(ExitCode.SUCCESS)

        if args.command == "animate":
            from .sdk import GSLProject
            job = GSLProject.open(args.input, variant=args.variant)
            job.animate(args.out, args.duration, fps=args.fps, ppi=args.ppi, page_index=args.page)
            return int(ExitCode.SUCCESS)

        if args.command == "render":
            gir, _ = _load_gir(args.input, variant=args.variant, time_seconds=args.time, variables=_parse_kv_vars(args.var))
            notices = []
            try:
                out, (pw, ph) = render_raster(
                    gir, args.out, fmt=args.format, ppi=args.ppi, page_index=args.page,
                    include_bleed=args.bleed, strict_codes=args.strict_codes,
                    verify_codes=args.verify_codes, diagnostics=notices)
            finally:
                _emit_diagnostics(notices, as_json=False)
            print(f"Rendered {args.format.upper()} ({pw}x{ph} px) -> {out}")
            return int(ExitCode.SUCCESS)

        if args.command == "export":
            reviewed = any(x is not None for x in (args.brief, args.profile, args.expected_revision))
            if reviewed and (args.format != "pdf" or Path(args.input).suffix.lower() == ".gir"):
                raise GSLError([Diagnostic("GSL-EXP-002", "error", "Reviewed export requires GSL source and PDF output")])
            args.strict = args.strict or reviewed
            gir, diagnostics = _load_gir(args.input, variant=args.variant, time_seconds=args.time, strict=args.strict or bool(args.pdfx_validator), variables=_parse_kv_vars(args.var))
            if args.chapter and args.format != "epub":
                raise GSLError([Diagnostic("GSL-EXP-002", "error", "Additional chapters require EPUB output")])
            args.tagged = args.tagged or args.pdf_ua
            if args.ua_validator and not args.pdf_ua:
                raise GSLError([Diagnostic("GSL-PDF-TAGS", "error", "Use --ua-validator with --pdf-ua")])
            args.interactive = args.interactive or args.tagged
            if (args.pdfx_validator or args.interactive) and args.format != "pdf":
                raise GSLError([Diagnostic("GSL-EXP-002", "error", "PDF options require PDF output")])
            if args.format == "svg":
                out = export_svg(gir, args.out, page_index=args.page, include_bleed=args.bleed, strict=args.strict, facing=args.facing)
            elif args.format == "epub":
                from .exporters.epub_exporter import export_epub
                if args.bleed or args.page or args.crop_marks:
                    raise GSLError([Diagnostic("GSL-EXP-002", "error", "EPUB exports all trim pages without print marks")])
                chapters = [_load_gir(path, variant=args.variant, time_seconds=args.time, strict=args.strict,
                                      variables=_parse_kv_vars(args.var))[0] for path in args.chapter]
                out = export_epub(gir, args.out, title=args.title, language=args.language,
                                  chapters=chapters, strict=args.strict, facing=args.facing)
            elif args.format == "pdf":
                if reviewed:
                    from .brief import require_pdf_review
                    warnings = require_pdf_review(gir, diagnostics, args.brief, args.profile, args.expected_revision)
                    _emit_diagnostics(warnings, False)
                from .icc import output_profile
                if not args.interactive:
                    selected, description = output_profile(gir)
                    print(f"Output intent: {description} ({selected.name})")
                out = export_pdf(gir, args.out, include_bleed=True, crop_marks=args.crop_marks,
                                 validator=args.pdfx_validator, strict=args.strict, interactive=args.interactive,
                                 tagged=args.tagged, language=args.language, title=args.title, facing=args.facing,
                                 pdf_ua=args.pdf_ua, ua_validator=args.ua_validator)
                print("PDF/UA-1 machine checks passed. Review reading order and descriptions manually." if args.pdf_ua else
                      "Tagged PDF." if args.tagged else "Interactive PDF." if args.interactive else
                      "External validator accepted PDF." if args.pdfx_validator else
                      "PDF/X-4 metadata only, conformance unverified.")
            else:
                raise GSLError([Diagnostic("GSL-EXP-001", "error", f"Unsupported format '{args.format}'")], ExitCode.UNSUPPORTED_OUTPUT)
            print(f"Exported {args.format.upper()} -> {out}")
            return int(ExitCode.SUCCESS)

        if args.command == "preflight":
            gir, _ = _load_gir(args.input, variant=args.variant, time_seconds=args.time)
            kwargs = {}
            if args.profile:
                from .brand import preflight_options, read_profile
                kwargs = preflight_options(read_profile(args.profile))
            report = run_preflight(gir, ppi=args.ppi, **kwargs)
            if args.as_json:
                print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
            else:
                status = "PASS" if report.passed else "FAIL"
                print(f"Preflight {status}: {report.document_id} ({report.checks_run} checks, {len(report.errors)} errors, {len(report.warnings)} warnings)")
                for d in report.errors + report.warnings:
                    print("  " + d.format_human())
            return int(ExitCode.SUCCESS if report.passed else ExitCode.PREFLIGHT_FAILURE)

        if args.command == "pack":
            gir, _ = _load_gir(args.input)
            out = pack_gpack(args.input, gir, args.out)
            print(f"Packed .gpack -> {out}")
            return int(ExitCode.SUCCESS)

        if args.command == "unpack":
            manifest = unpack_gpack(args.input, args.out)
            print(f"Unpacked {manifest.get('entry_point')} -> {args.out}")
            return int(ExitCode.SUCCESS)

        if args.command == "patch":
            src_p = Path(args.input)
            try:
                ops = json.loads(Path(args.ops).read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise GSLError([Diagnostic("GSL-PATCH-012", "error", str(exc))]) from exc
            patched = apply_patches(src_p.read_text(encoding="utf-8"), ops, filename=str(src_p), expected_revision=args.expected_revision, strict=args.strict)
            if args.out:
                from tempfile import NamedTemporaryFile
                destination = Path(args.out)
                with NamedTemporaryFile("w", dir=destination.parent, encoding="utf-8", delete=False) as tmp:
                    tmp.write(patched)
                Path(tmp.name).replace(destination)
                print(f"Patched -> {args.out}")
            else:
                sys.stdout.write(patched)
            return int(ExitCode.SUCCESS)

        if args.command == "batch":
            out, count = run_vdp_batch_pdf(args.input, args.data, args.out, include_bleed=args.bleed or True, crop_marks=args.crop_marks)
            print(f"Batch VDP exported {count} page(s) -> {out}")
            return int(ExitCode.SUCCESS)

        if args.command == "impose":
            gir, _ = _load_gir(args.input, variant=args.variant, time_seconds=args.time, strict=args.strict)
            if args.mode == "step-and-repeat":
                summary = impose_step_and_repeat(
                    gir,
                    args.out,
                    sheet=args.sheet,
                    gutter_mm=args.gutter,
                    margin_mm=args.margin,
                    page_index=args.page,
                    duplex=args.duplex,
                    back_offset_x_mm=args.back_offset_x,
                    back_offset_y_mm=args.back_offset_y,
                    strict=args.strict,
                )
            else:
                summary = impose_saddle_stitch(gir, args.out, sheet=args.sheet, creep_per_sheet_mm=args.creep, strict=args.strict)
            if args.as_json:
                print(json.dumps(summary.to_dict(), indent=2))
            else:
                print(f"Imposed ({summary.mode}): {summary.sheets_generated} sheet(s), {summary.items_per_sheet}-up -> {summary.output_path}")
            return int(ExitCode.SUCCESS)

        if args.command == "separate":
            gir, _ = _load_gir(args.input)
            rep = generate_separations(gir, args.out_dir, page_index=args.page, ppi=args.ppi, tac_limit=args.tac_limit)
            if args.as_json:
                print(json.dumps(rep.to_dict(), indent=2))
            else:
                for warning in rep.warnings:
                    print(warning, file=sys.stderr)
                print(f"Separations for {rep.document_id}: {len(rep.plates)} plates, max TAC {rep.max_tac_percent:.1f}% -> {args.out_dir}")
            return int(ExitCode.SUCCESS)

        if args.command == "proof":
            gir, _ = _load_gir(args.input)
            rep = generate_soft_proof(gir, args.out, intent=args.intent, stock=args.stock, icc_profile=args.icc, ppi=args.ppi, page_index=args.page)
            if args.as_json:
                print(json.dumps(rep.to_dict(), indent=2))
            else:
                print(f"Proof ({rep.stock}, {rep.intent}, LCMS {rep.lcms_version}): {rep.out_of_gamut_percent:.2f}% OOG -> {rep.output_path}")
            return int(ExitCode.SUCCESS)

        if args.command == "lsp":
            from .lsp import run_stdio_server
            return run_stdio_server()

        if args.command == "design":
            from .ai_design import generate_design_gsl
            res = generate_design_gsl(
                prompt=args.prompt,
                design_type=args.design_type,
                palette_name=args.palette,
                brand=args.brand,
                title=args.title,
                subtitle=args.subtitle,
                qr_url=args.qr,
                barcode_value=args.barcode,
            )
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(res["source"], encoding="utf-8")
            if args.as_json:
                print(json.dumps({**res, "output_path": str(out)}, indent=2, ensure_ascii=False))
            else:
                print(f"Generated {res['preset']} ({res['palette']}, {res['size_mm'][0]}x{res['size_mm'][1]}mm) -> {out}")
            return int(ExitCode.SUCCESS)

        if args.command == "critique":
            from .ai_design import critique_gir
            gir, _ = _load_gir(args.input)
            rep = critique_gir(gir)
            if args.as_json:
                print(json.dumps(rep, indent=2, ensure_ascii=False))
            else:
                print(f"Design Critique for {rep['document_id']}: {rep['score']}/100 (Grade {rep['grade']}), {rep['finding_count']} finding(s)")
                for f in rep["findings"]:
                    print(f"  [{f['severity'].upper()}] {f['category']}: {f['message']}")
            return int(ExitCode.SUCCESS)

        if args.command == "import-dxf":
            from .importers.dxf_adapter import import_dxf_to_gsl_plate
            in_p = Path(args.input).resolve()
            if not in_p.exists():
                raise GSLError([Diagnostic("GSL-IO-001", "error", f"DXF file not found: {args.input}")], ExitCode.RESOURCE_ERROR)
            gsl_src = import_dxf_to_gsl_plate(in_p.read_text(encoding="utf-8"), plate_name=args.plate, ink_name=args.ink)
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(gsl_src, encoding="utf-8")
            print(f"Imported DXF dieline -> {out}")
            return int(ExitCode.SUCCESS)

        if args.command == "studio":
            from .studio_server import run_studio_server
            run_studio_server(host=args.host, port=args.port)
            return int(ExitCode.SUCCESS)

        if args.command == "watch":
            src_p = Path(args.input).resolve()
            last_mtime = 0.0
            print(f"Watching {src_p} -> {args.out} (Ctrl+C to stop)")
            while True:
                if src_p.exists():
                    mt = src_p.stat().st_mtime
                    if mt != last_mtime:
                        last_mtime = mt
                        try:
                            gir, _ = _load_gir(str(src_p))
                            export_svg(gir, args.out)
                            print(f"[rebuilt] {args.out}")
                        except GSLError as exc:
                            _emit_diagnostics(exc.diagnostics, as_json=False)
                time.sleep(args.interval)

        return int(ExitCode.UNSUPPORTED_OUTPUT)
    except GSLError as exc:
        if args.command in ("review", "repair", "create", "save-style", "analyse-assets", "plan-images"):
            print(json.dumps({"passed": False, "pages": [], "diagnostics": [d.to_dict() for d in exc.diagnostics]}, ensure_ascii=False))
            return int(exc.exit_code)
        as_json = getattr(args, "as_json", False)
        _emit_diagnostics(exc.diagnostics, as_json=as_json)
        return int(exc.exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
