# GSL — Graphic Styling Language (v0.5.0)

**Standalone-first, HTML-compatible, print-native, AI-friendly graphic composition and styling language.**

## Full Feature Matrix (v0.1 – v0.5)

- **Core Compiler & GIR**: Formal EBNF grammar (`grammar/gsl.ebnf`), property registry (`spec/property_registry.json`), exact rational units (`1in = 25.4mm = 72pt = 96px`), CMYK/Lab/Spot colour model, and typed GIR JSON output.
- **Multi-Page, Templates & VDP**: `@master` pages with `{{page_number}}`, `@template`/`use` components, `@var` interpolation, `flow: vertical | horizontal | grid` layout, and `gsl batch` CSV/JSON Variable-Data Printing.
- **Industrial Press Imposition (`gsl impose`)**: Step-and-Repeat N-Up (single-sided and `--duplex` front/back mirrored sheets with `--back-offset-x`/`--back-offset-y` shop alignment tolerances) and Saddle-Stitch spreads with creep compensation, crop marks, registration targets, and CMYK colour bar.
- **Colour Proofing & Separations (`gsl proof`, `gsl separate`)**: Little CMS ICC transforms, coated/uncoated press stock soft-proofing with out-of-gamut overlay, per-plate `C`/`M`/`Y`/`K` + named `Spot`/`@plate` separations, and TAC heatmap.
- **SDK, C ABI & Rust Core**: High-level Python SDK (`gsl.sdk.GSLProject`), C99 FFI header (`sdk/include/gsl.h`), and zero-dependency Rust Cargo workspace (`rust-core/`: `gsl-units`, `gsl-syntax`, `gsl-gir`, `gsl-ffi`, `gsl-cli`).
- **AI-First Tooling & Benchmarks**: Deterministic AST patch engine (`gsl patch`), empirical AI token & edit-cost benchmark (`benchmarks/bench_gsl_vs_html.py`), VS Code extension (`editors/vscode-gsl/`), and offline **GSL Studio** IDE (`studio/index.html`).

## Quick Start

```bash
# Run all 31 conformance tests (v0.1 – v0.5)
python3 -m unittest discover -s tests -v

# Impose double-sided (front + back) 90x55mm business cards onto SRA3 press sheets
python3 -m gsl impose examples/business_card/card_duplex.gsl \
  --mode step-and-repeat --sheet SRA3 --gutter 6 --duplex \
  --back-offset-x 0.20 --back-offset-y -0.10 --out cards_duplex_sra3.pdf

# Soft-proof on uncoated stock with out-of-gamut detection
python3 -m gsl proof examples/a4_poster/poster.gsl --stock uncoated --json --out poster_proof.png

# Run empirical AI token & local-edit benchmark
python3 benchmarks/bench_gsl_vs_html.py
```

## v0.5.0 Highlights
- True ISO 15930-7 PDF/X-4 `OutputIntent` (embedded CMYK ICC) + PDF `/Separation` spot colour spaces + `/ExtGState` overprint (`/OP true /op true /OPM 1`).
- Bundled Ghostscript CMYK/sRGB ICC profiles for Little CMS 2.16 soft-proofing (`gsl proof`).
- HarfBuzz + FriBidi (`libraqm`) OpenType shaping for Indic/Meitei Mayek/RTL scripts & cross-platform font discovery.
- Zero-dependency Language Server (`gsl lsp`), live GSL Studio server (`gsl studio`), Rust `gsl-gir` AST/GIR compiler + `gsl_compile_to_gir_json` FFI, MIT `LICENSE`, and GitHub Actions CI.
