# Changelog

## v0.8.0 (unreleased)
- Added **Match case** and **Whole words** to Studio search. Matches retain original character positions across styled spans even when uppercasing expands a letter such as ß.
- Added **Find in story** to Studio. Search across styled spans, navigate by keyboard and replace or format all matches with a single undo. Search recognizes equivalent Unicode spellings and skips partial characters.
- Studio’s **Edit text** tool now replaces selections across styled spans in one undoable edit. The preview uses the first selected style and shows any formatting changes before you apply them.
- Vertical and horizontal ruby grids now keep grapheme clusters together across spans. A split cluster uses the first span’s style and occupies a single grid cell. Ruby annotations must cover whole clusters.
- Studio can expand a partial text selection to whole characters before styling or replacement.
- Python now preserves fractional glyph advances when shaping text with Pango. This fixes horizontal and vertical page breaks near frame boundaries. Existing sources with tightly fitted text may reflow when recompiled.
- Adjacent `sideways-phrase` spans now share bidirectional layout, cursive shaping and one pagination slot. Insert a hard break to start a new phrase. Try Express in Studio.
- Added `text-orientation: sideways-phrase` in Rust, Python and Studio. A vertical column can now keep a mixed-direction phrase together through pagination and tagged PDF export. Try Platform in Studio.
- Added automatic right-to-left word shaping in vertical columns, span direction overrides and matching selection and reading direction in tagged PDFs. Try Greetings in Studio.
- Added `text-orientation` for mixed and sideways words in vertical frames and spans. Both engines preserve words across column breaks and align PDF selection with rotated text. Try Transit in Studio.
- Added wrapping around sibling artwork for vertical CJK and horizontal ruby text in Rust, Python and Studio. The Waves example keeps base characters and readings clear of a curved path.
- Added widow and orphan controls to vertical CJK and horizontal ruby stories across pages and linked frames. Forced line breaks now stay inside their paragraph. See the Harvest example in Studio.
- Added linked frames and automatic pagination for vertical CJK text and horizontal ruby stories in Rust, Python and Studio. The River example carries annotated spans across pages with different frame sizes.
- Added horizontal ruby readings and start, center and end alignment for upright CJK text in Rust, Python and Studio. Fixed strict validation of annotated spans. See the Ruby example.
- Added upright vertical CJK text, Japanese punctuation breaks and ruby readings to Rust, Python and Studio. Both tagged PDF exporters group readings with their bases.
- Added OpenType pair kerning controls, measured punctuation overhang and Arabic kashida justification to Rust, Python and Studio. The Margins example preserves the original words in tagged PDF reading text.
- Added OpenType variable-font coordinates and automatic optical sizing to text and spans in Rust, Python and Studio. The Axes example compares two widths of Roboto Flex.
- Added `text-wrap: balance` in Rust, Python and Studio for multilingual paragraphs, styled spans, equal-width columns, linked frames and pagination. See the bilingual Balance example.
- Added linked-image inspection and bulk relinking to native Studio. Repair missing PNG and JPEG paths even when the preview cannot render.
- Added browser-local source snapshots, opt-in autosave and draft recovery to native Studio. Undo and redo now track the active template across switches.
- Added master page creation, assignment and canvas editing in native Studio. Rust and Python now scope repeated GSL 0.8 master artwork and its local references to each authored page.
- Added a shared styles panel to native Studio. Inspect property sources, apply or remove classes across a selection, create reusable classes and edit type, class and ID rules across pages.
- Added page thumbnails, facing-page previews and live text overflow navigation to native Studio. The page browser distinguishes authored pages from generated continuations.
- Added on-canvas path editing in native Studio. Drag anchors and Bézier controls, nudge points with the keyboard and split line or curve segments without changing their shape.
- Added Studio range editing for literal text. Select across styled spans to change typography, preview the selection or replace words within a span. Edits preserve footnotes and support undo and redo.
- Added page-local footnotes on styled spans in Rust, Python and Studio. Markers follow text through linked frames and generated pages. See the bilingual Fieldnotes example.
- Fixed a Python column lookup error when styled text wrapped around a shape continued on another page.
- Added shape-aware wrapping for styled text in Rust and Python. The first frame can combine a sibling exclusion with columns, linked frames or automatic pagination. Studio includes the Harbour example.
- Added automatic and manual hyphenation across styled spans, columns, linked frames and pages in Rust and Python. Studio can override the frame setting per span. Tagged PDFs preserve logical text without inserted line-end hyphens.
- Unified styled word wrapping across single frames, columns, automatic pagination and linked frames. Linked stories now reflow to different widths in both engines and support automatic final height.
- Added the Thread example and Studio fixes for language, contrast and font findings on spans continued into another frame on the same page.
- Added automatic pagination to styled stories with one or more columns, including direction and indent continuity across pages.
- Balanced multilingual styled spans across columns in Rust and Python. Studio now edits the count and gap while preserving widow and orphan limits.
- Matched ambiguous cursive strokes across adjacent glyphs in Rust and Python and added direction-aware `hanging-indent` for plain and styled text.
- Added `link-description` for tagged PDF annotations, Studio fixes for generic links and strict checks for invisible or unbalanced descriptions.
- Improved cursive joining around vowel marks and overlapping outlines. Styled frames now support direction-aware indents, paragraph gaps and baseline grids.
- Added Studio language review for six scripts and paragraph language tags for uniformly tagged spans in PDF exports.
- Aligned connecting strokes across typefaces using glyph outlines in Rust and Python. Styled frames now resolve automatic direction per paragraph and preserve it in tagged PDFs.
- Added Studio repairs for individual invisible paragraphs and stricter PDF/UA checks for text containing only invisible characters.
- Added Unicode joining across font and weight changes, separate ligatures for different fonts and explicit Unicode line breaks in styled frames.
- Added span weight editing, repairs for invisible paragraphs and direction controls in descriptions, plus stricter PDF/UA checks for inline paragraphs and document titles.
- Preserved contextual shaping across styled spans in Python and Rust, kept grapheme clusters intact and added multilingual line breaks to inline frames.
- Added Studio repairs for unmatched direction controls, heading gaps, invisible labels and missing glyphs. Strict PDF/UA export checks for invisible labels and mismatched inline replacement text.
- Added bidirectional styled spans, mixed-direction justification, nonbreaking spaces and language-aware PDF span tags in Rust and Python.
- Added native Studio span editing and accessibility fixes for contrast, language, descriptions, reading positions and table headers.
- Added direction-relative alignment, bidirectional paragraph justification, RTL columns and native Studio direction controls.
- Added a page accessibility review with contrast estimates, selectable findings, PDF writing modes, RTL viewer preferences and strict checks for unbalanced direction controls and undetermined language tags.
- Added offline British English, Spanish, French, Italian, Hindi and Bengali hyphenation patterns and per-text PDF language tags.
- Added page reading order controls in native Studio and strict checks for duplicate positions, heading structure, link and header labels, missing glyphs and empty documents.
- Added native Rust tagged PDF export and staged PDF/UA-1 validation with veraPDF in Rust and Python.
- Added path-aware paragraph layout and offline dictionary hyphenation for US English in both compilers and Rust Studio.
- Added fixed-frame paragraph grids, indents, paragraph gaps, discretionary hyphens, justification and shape-aware wrapping in Rust and Python.
- Added alternating binding offsets, facing PDF and EPUB layouts, paired SVG proofs and merged table cells.
- Added tagged PDF export through Python with semantic structure, alternative text and annotation references. Studio now edits paragraph settings, cell merges and image descriptions.
- Added shared artwork style rules in Rust and visual text class assignment in Studio.
- Added optional Python preflight font and palette checks and a Rust publishing benchmark with repeatability checks.
- Added paginated tables with repeating headers in Rust and Python and table editing in Rust Studio.
- Added chapter and section numbering, subject indexes, citations and bibliographies in both compilers.
- Python CLI and SDK now package fixed-layout EPUB 3 books with multiple source documents and navigable pages.
- Added native Studio multi-selection, clipboard and grouping operations, layer controls, locking, alignment, distribution, smart guides, shortcuts, zoom, rulers and panning.
- Added on-canvas text editing, automatic and linked text flow controls, shape creation, gradients and project image adjustments.
- Rust Studio can add text and rectangle frames, create and switch publishing fields, suggest reference targets and clear hyperlinks.
- Added adjustable snapping and proportional resizing. Studio follows the selected page when contents pagination changes.
- Added running headers and linked heading titles in Rust and Python, with a Chapters example.
- Rust Studio can edit heading levels, running headers, page numbering, reference targets, shape strokes and rectangle corners.
- Added numbered footnotes and endnotes, multi-page contents, nested PDF bookmarks and clickable text links to Rust and Python. Python interactive PDF export requires pypdf 4 or later.
- Added the Reader example and Rust Studio controls for text, note text, hyperlinks, fill, opacity and rotation.
- Added automatic tables of contents, final page numbering and page references in Rust and Python.
- Added visual typography editing in Rust Studio and a Contents template.
- Added parallel chunk rendering with `batch --jobs`, ordered filenames and staged output.
- Added automatic pagination for fixed story frames in Rust and Python, including widow and orphan controls.
- Rust Studio supports frame resizing, page alignment and combined size and position edits with undo.
- Added chunked Rust batch PDF export with per-part preflight and publication to a new directory after all records pass.
- Added widow and orphan controls to linked text frames in Rust and Python.
- Added a layer and position inspector in Rust Studio with numeric placement and undo support.
- The Rust CLI now streams CSV and JSON input for batch PDF export and variable-data imposition.
- Added variable-data sheet imposition to Rust Studio and the CLI. CSV and JSON records support matched duplex backs, sequential or cut-and-stack ordering, and automatic stock selection for the full run.
- Added native Rust CSV and JSON batch printing with per-record text layout, images, QR codes and barcodes. Studio previews individual records and the CLI supports record ranges.
- Added native Rust print imposition in the CLI and Studio. Step-and-repeat supports mixed orientations, automatic sheet selection, exact quantities and duplex registration offsets. Saddle-stitch supports signature padding, creep and fold marks.
- Added native Rust separation previews, overprint simulation and process ink coverage heatmaps in Studio and the `separate` CLI command.
- Added opt-in Rust ICC conversion of RGB vector paints and images for CMYK PDF output. The native CLI and Studio now generate PNG soft proofs with optional gamut warnings.
- Added native PDF/X-4 export with ICC-based RGB artwork, embedded CMYK output intents, XMP metadata and optional external validation before file replacement.
- Native Rust PDF export now preserves solid CMYK fills and strokes, tinted spot separations and overprint. Preflight checks ink names, alternate colors and tint ranges.
- Added Rust PDF 1.7 export and print preflight to the CLI and Studio. Native output supports multiple pages, bleed, crop marks and safe replacement. The CLI requires explicit proof mode for unsupported press features.
- Added local Rust Studio with live SVG and GIR previews, page and variant selection, timeline playback and revision-checked drag edits.
- Added native looping GIF export with `gsl-cli animate`, including page and variant selection, frame timing and safe output replacement.
- Rust now measures automatic text height, composes styled spans and balanced columns, and threads stories across pages. Native vector operations support union, intersection, difference and XOR on mixed outlines. Angle and percentage tweens retain their units.
- Added direct Rust compilation of adaptive GSL 0.8 source with CLI variant and time selection, flex and grid layout, expressions, slots and basic vector masks.
- Added inline spans with OpenType controls, measured columns and linked text frames.
- Added boolean paths, vector clipping, timeline sampling and GIF output. Studio supports live variants, time scrubbing and revision-checked drag edits.
- Added WebAssembly bindings to render GIR to SVG with host fonts.
- Added design expressions, viewport units, parent dimensions, flex and grid group layout, automatic text height, variants and component slots in the Python reference compiler.
- Kept GIR 0.2 compatible with native SVG. See the [0.8 guide](spec/gsl-0.8.md).

## v0.7.0
- Bundled the property registry, GIR schema and Studio HTML in wheels. CI checks installation outside the repository.
- Shared visible artwork and rotation pivots across Python renderers. Standalone PDF and imposition now share plate, blend and transparency resources.
- Separated process and spot paints on the same shape. Separation and TAC analysis now require Ghostscript with tiffsep.
- Resolved nested imports for project packaging and editor workflows. SDK compilation uses the source snapshot captured on open.
- Added SVG viewport and group transform handling and shared Python/Rust GIR schema validation.
- Added native PNG and JPEG embedding and legacy page masters, template expansion and flow layout.
- Added token blocks, components with named arguments and sibling frame constraints in the Python compiler.
- Added shared multilingual text outlines, font fallback chains and OpenType controls.
- Enforced version, identity, ICC and production policies with optional external PDF/X validation.
- Added patch revision checks, operation schema, atomic file replacement and Studio preflight results.
- See [compatibility and migration notes](spec/gsl-0.7.md).

## v0.6.0
- **Rich Visual Primitives**: Added `linear-gradient(...)` & `radial-gradient(...)` fills (SVG `<defs>` + NumPy raster clipping), Gaussian-blurred drop `shadow`, float-math `blend` modes (`multiply`, `screen`, `overlay`, `darken`, `lighten`), `stroke-dasharray`, `stroke-linecap`, `stroke-linejoin`, and cubic/quadratic Bézier `path` parity across SVG, Raster, and PDF.
- **QR Code & Code 128B Barcode Nodes**: Added zero-dependency pure-Python `encode_qr` (ISO/IEC 18004 Byte-mode V1–V4 with Reed-Solomon GF(256) ECC) and `encode_code128` (ISO/IEC 15417) in `gsl/barcodes.py` with native vector rendering across SVG, Raster, and PDF.
- **Editorial Typography & Print Swatches**: Added `letter-spacing`, `text-transform`, `text-decoration`, `columns`, `column-gap`, and curated print-native spot swatch library (`gsl/swatches.py`: `foil-gold`, `foil-silver`, `uv-varnish`, `emerald`, `ivory`, `slate-ink`, etc.).
- **AI Graphic Design Engine & Critique (`gsl design`, `gsl critique`)**: Added offline prompt-to-GSL generator (`gsl/ai_design.py`) covering 12 print & digital presets and 8 CMYK color harmonies, plus objective WCAG 2.1 contrast, bleed, safe-margin, overflow, hierarchy, and PPI design auditor with `gsl patch`-ready suggestions. Exposed `/api/design` and `/api/critique` on `gsl studio`.
- **DXF Dieline Importer & PDF/X-4 XMP Metadata**: Added pure-Python DXF-lite importer (`gsl import-dxf`) converting `LINE`/`CIRCLE`/`LWPOLYLINE` entities to `@plate die-cut` layers, and attached XMP `/Metadata` stream (`pdfxid:GTS_PDFXVersion=PDF/X-4`) alongside `OutputIntent`.
- **Showcase Examples & Tests**: Added `examples/brand_poster_v06/poster.gsl`, `examples/packaging_label/label.gsl`, `examples/invoice_table/invoice.gsl`, and `tests/test_gsl_v06_graphic_design.py`.
- **Vector & Editorial Parity**: Added `table`, `polygon`, and `star` primitives, balanced multi-column text (`columns` / `column-gap`), real `letter-spacing` tracking in PDF (`Tc`) and Raster, 2D `rotate` (`deg`/`rad`) transforms across SVG/Raster/PDF/Rust, clipped native PDF vector gradients (`/Shading`), ISO 32000-1 PDF blend modes (`/ExtGState` `/BM`) at both node and layer levels, and PDF `overflow: clip` text framing.
- **Interactive Studio & Rust Core SVG/FFI**: Added Studio `/api/patch`, click-to-drag SVG node movement (`0.5mm` snap), one-click AI auto-fix, bumped Rust workspace/FFI to `v0.6.0`, added native Rust SVG renderer (`gsl-cli svg [--page <id|index>]`, `gsl_compile_to_svg` C ABI) with stroke/opacity/blend/rotate/polygon/star/gradient/drop-shadow/`table` parity, and fixed UTF-8 string lexing in `gsl-syntax`.

## v0.5.0
- **PDF/X-4 & True Spot Plates**: Added PDF/X-4 `OutputIntent` with embedded CMYK ICC profile (`GTS_PDFX`, `GTS_PDFXVersion: PDF/X-4`), true PDF `/Separation` colour spaces for `@plate` and `spot(...)` inks, and `/ExtGState` overprint (`/OP true /op true /OPM 1`).
- **Bundled ICC Profiles**: Bundled open-licensed Ghostscript `default_cmyk.icc` and `srgb.icc` profiles under `gsl/profiles/` so `gsl proof` runs Little CMS 2.16 ICC transforms by default.
- **HarfBuzz / FriBidi Complex-Script Shaping**: Enabled `PIL.ImageFont.Layout.RAQM` (HarfBuzz + FriBidi) in raster rendering for Indic (Bengali, Devanagari, Meitei Mayek) and RTL text.
- **Cross-Platform Fonts & Filter Parity**: Added Windows/macOS/Linux system font directory discovery in `gsl/fonts.py` and mirrored non-destructive raster adjustments (`brightness`, `contrast`, `grayscale`, `blur`, `clip-radius`) into PDF and SVG exports.
- **Language Server & Live Studio**: Added zero-dependency JSON-RPC 2.0 `gsl lsp` server (`gsl/lsp.py`), wired VS Code extension (`editors/vscode-gsl/extension.js`), and added `gsl studio` live HTTP compiler server (`gsl/studio_server.py`).
- **Rust Core Expansion**: Added recursive-descent AST parser to `gsl-syntax`, new `gsl-gir` JSON compiler crate, and `gsl_compile_to_gir_json` in `gsl-ffi` & `sdk/include/gsl.h`.
- **Repo Scaffolding**: Added MIT `LICENSE`, `.gitignore`, `CHANGELOG.md`, and `.github/workflows/ci.yml`.

## v0.4.0
- Duplex Step-and-Repeat imposition with column mirroring and back-side registration shift compensation (`--duplex`, `--back-offset-x`, `--back-offset-y`).
- Little CMS 2.16 ICC soft-proofing (`gsl proof`), Python `GSLProject` SDK, C99 FFI header, Rust `gsl-ffi` crate, and empirical AI token benchmark.

## v0.3.0
- Industrial press imposition (`gsl impose`: Step-and-Repeat & Saddle-Stitch with creep), CMYK + Spot separation plates & TAC heatmap (`gsl separate`), and Rust workspace foundation.

## v0.2.0
- `@var` interpolation, `@master` pages, `@template`/`use`, `flow` layout, non-destructive raster filters, AI-first AST patch engine (`gsl patch`), Variable-Data Printing (`gsl batch`), `gsl watch`, VS Code grammar, and GSL Studio IDE.

## v0.1.0
- EBNF grammar, property registry, GIR schema, exact rational units, CMYK/Lab/Spot/RGB colours, parser, canonical formatter, HTML+GSL & SVG adapters, SVG/raster/PDF exporters, preflight engine, and `.gpack` packager.
