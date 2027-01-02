# GSL 0.7 language and compatibility guide

The Python reference compiler 0.7.0 accepts language versions 0.1 through 0.7. Declare one numeric version with `@version 0.7;`. Unversioned files retain the legacy 0.2 default. An unknown version produces a warning and fails strict checking. Version selection controls compatibility checks. Earlier versions can still use extension syntax. GIR remains 0.2 with optional text and output fields. Compile again from source to upgrade old GIR files. The native Rust 0.7 CLI and FFI support a subset including master layers, legacy templates, horizontal, vertical and grid flow, token blocks, named component instances and explicit sibling frames in page artwork. Place definitions before the document.

## Native interchange

The native compiler uses Cosmic Text, Rustybuzz and ttf-parser to shape multilingual SVG text and emit labelled vector paths. Installed fonts and their versions affect geometry. If native outlines are unavailable, the renderer falls back to SVG text. Single-line ASCII text usually uses SVG text. Wrapped text uses outlines when available. Browser rendering, native shaping and Python Pango shaping may differ in glyph positioning.

- Rust to Python. Native GIR 0.2 includes source hashes, page boxes, geometry, basic paints, text, layer settings, linked images and press settings. The native CLI records the source directory for linked assets. String-based library calls use the current directory. Python resolves fonts, wrapping and image resolution on import.
- Python to Rust. The native SVG command accepts a GIR 0.2 file with groups, text, rectangles, circles, ellipses, lines and paths. Linear and radial gradients preserve stop offsets and alpha. Shadows and dashed strokes are supported. Native SVG renders QR and printable ASCII Code 128B symbols as vector paths with quiet zones inside the frame. Leave a light background behind each symbol. Other unsupported node types are rejected on GIR import. It uses colour previews and installed fonts.

Code nodes require nonempty string data. QR codes accept up to 2953 UTF-8 bytes (version 40, level L). Code 128B accepts up to 6500 printable ASCII characters. Invalid data fails compilation. Python reports `GSL-CODE-001`. QR symbols are square and centered within their frame with a four-module quiet zone. Code 128B reserves ten modules on each side. These limits describe encoding capacity. Choose physical dimensions and output resolution that keep individual modules distinguishable.
- The adapters cover common artwork. They do not preserve every style, effect, technical plate, or print configuration. Keep the source for editing. For production preflight, compile the original GSL with the Python reference compiler.

## Rendering and interchange

Python and Rust validate GIR against the bundled [JSON schema](../schemas/gir.schema.json). The CLI supports embedded PNG and JPEG assets in native SVG. Use relative paths within the directory containing the input GSL or GIR. When moving a GIR, copy its assets with it. String-only native APIs lack an asset root and report an error for linked images. Native SVG accepts image adjustments from GSL source and typed GIR image fields.

GSL applies JPEG and PNG EXIF orientation before fitting, cropping and image adjustments. Python uses the displayed dimensions for GIR `source_px_size` and effective PPI. For images without adjustments, both SVG exporters preserve the original bytes when orientation is normal. Rotated or mirrored assets are embedded as upright PNGs at source resolution so viewers cannot apply the transform twice. The asset on disk stays unchanged.

Image frames default to `fit: contain` and `crop-anchor: center`. Both SVG exporters, PDF and raster output use the anchor to position unused space for `contain` or select the visible area for `cover`. For example, `crop-anchor: bottom-right` aligns the lower and right edges. Use `fill` to stretch the image to both dimensions regardless of anchor. PDF keeps unfiltered images at source resolution and clips excess content to the frame.

Both SVG exporters render adjusted image frames at 150 ppi. PDF uses the output profile’s `minimum-effective-ppi` for adjusted frames, with a floor of 150 ppi and a default of 250 ppi when no profile exists. Each frame dimension rounds up to a whole pixel. This applies to standalone and imposed PDFs. Increasing the output density cannot restore detail missing from a low-resolution asset.

The renderer applies fitting first, followed by grayscale, brightness, contrast, blur and rounded clipping. SVG embeds the result as a transparent PNG. Native SVG limits adjusted source images, intermediate frames and output frames to 89,478,485 pixels each. Resampling, blur and rounded edges can differ slightly between Rust and Python. Raster exports use the requested output resolution. All three Python exporters check that the asset still exists inside the project directory at export time.

The Python display list filters invisible layers and nodes, retains ordered group coordinate systems, and resolves inherited plate and overprint settings. SVG, raster and PDF share rotation pivots. Standalone and imposed PDF pages use a common drawing routine and allocate spot inks, blend modes and soft masks per physical page. A technical plate overrides both paints on its geometry. For a process fill with a cutting outline, set a spot stroke directly or use a separate plate node with `fill: none`.

`gsl separate` requires Ghostscript with `tiffsep`. The renderer separates the selected print PDF at the requested PPI. CMYK coverage sums four 8-bit process planes. Rounding can change the result by about 0.8 percentage points. Named inks have separate films and are excluded from that sum. Spot gradient stops use CMYK equivalents and generate a warning. Use an independent RIP and physical proof to qualify a production job.

SVG import resolves viewport scaling, physical lengths and nested transforms. Complex shapes can become paths. Transformed text retains its anchor with a diagnostic for unsupported glyph rotation. Referenced resources and unsupported elements are skipped with diagnostics.

## Source, layout and identity

File-backed SDK projects compile the entry text captured on open. Reopen before packaging if the entry file changed. Local imports resolve relative to their containing files. The SDK, Studio, patch validation and language server resolve imported dependencies from disk. GPack includes nested imports within the project directory. Patch operations modify only the entry source.


See [the complete example](../examples/multilingual/label.gsl). Declarations are resolved on a copy of the parsed source. The formatter retains tokens, instances and constraints. Like earlier versions, formatting normalizes whitespace and removes comments.

- A named `@tokens brand { gap: 3mm; ink: black; }` block binds individual values of any supported type. Use `brand.gap` or `brand.ink` in a property. References can point forward. Cyclic and missing members are errors. Property type checking follows substitution.
- Declare `@component tag(price, colour) { ... }`. Use `instance retail { component: tag; at: 5mm 6mm; price: "₹ 50"; colour: brand.ink; }`. Each parameter takes one named value, checked at its use site. The names `at` and `component` are reserved. The instance becomes a group. Child `amount` becomes `retail__amount`. Patch the source instance arguments to change a single copy. Recursive expansion is prohibited.
- In 0.7 source, use document-wide unique node IDs. Older versions allow reuse across pages. Masters and templates have local definition scopes. Repeated legacy uses receive numbered IDs in traversal order. Choose named instances for persistent identities. Ambiguous source patches fail.
- Use `left`, `top`, `width` and `height` on text, images, rectangles and groups. A value can be a length or a sibling frame field followed by an optional signed length, such as `top: heading.bottom + 4mm;`. References include right and bottom. Evaluation uses local explicit frames before transforms, flow or grid positioning. Forward references work. Cycles, missing dimensions, negative constrained sizes and conflicts with `at` or `size` fail. Omitted positions default to zero. A text frame can omit height to leave it unbounded.

## Typography

Use quoted family names in fallback order, `direction: auto;` (or `ltr`, `rtl`) and an OpenType string such as `font-features: "kern=1,liga=1";`. Complex text, explicit direction, features or a family list select Pango with HarfBuzz and Cairo. The installed fonts determine coverage. Preflight reports missing glyphs. Shaped lines are emitted as outlines in PDF and SVG and rasterized from those outlines in PNG. SVG includes an accessible label. PDF outlines lose text selection and search. Ordinary Latin text keeps the existing native text path. Keep the source and fonts for editing.

## Production checks

`gsl check --strict` checks language compatibility, types and declarations. `gsl preflight file.gsl --json` checks resources, effective PPI, overflow, colour and print policies. `gsl export --strict` requires successful strict compilation and preflight before writing. Warnings alone do not fail preflight.

Use `gsl impose job.gsl --mode step-and-repeat --duplex --strict --out sheets.pdf` to check both sides before printing. Strict compilation covers the source document. Step-and-repeat preflight checks only the selected page and its back when duplex is enabled. Saddle-stitch preflight checks every page. Both modes stage the finished PDF beside the destination and replace it only after a successful write.

Duplex pairs and saddle-stitched booklets require matching trim dimensions across the imposed pages. Each duplex side uses its own bleed, capped at half the gutter. Back offsets are signed millimetres and must keep the trim grid on the sheet. Custom sheet sizes accept positive dimensions such as `320x450` or `320mm x 450mm`. Margins and gutters must be nonnegative.

For saddle-stitch, `--creep 0.2` moves artwork toward the fold by an additional 0.2 mm per inner sheet. Negative values move artwork outward. The fold and crop marks stay fixed. Bleed stops at the fold so artwork cannot cover the facing page. Check outer bleed coverage when applying large shifts.

The Python SDK accepts `strict=True` on `project.export_pdf`, `project.export_svg` and `project.impose`. Strict SDK calls recompile the project source and run preflight. Passing a PDF validator also enables strict checks. Direct GIR export functions can run strict preflight on compiled data without recompiling source.

Use `gsl preflight file.gsl --ppi 300 --json` or `project.preflight(ppi=300)` to check QR and Code 128B sampling at the intended raster resolution. The check includes quiet zones, uses the shorter QR frame dimension and accounts for barcode height. Below one pixel per smallest feature, an explicit resolution fails preflight. From one to under two pixels, GSL warns. Without an explicit resolution, GSL uses the document preview PPI and issues only warnings for undersampling. Diagnostic `GSL-PRE-052` suggests a resolution for two pixels per feature. This estimate does not predict print quality or scanner performance. Image effective PPI remains a separate check.

Each preflight run decodes the current linked assets and measures each placement using its final frame, fit and displayed pixel dimensions. Changing a linked file after compilation can change the preflight result without modifying the GIR snapshot. Missing or out-of-project assets produce `GSL-PRE-010`, low resolution produces `GSL-PRE-011`, and unreadable image data produces `GSL-PRE-012`.

Python preflight and raster rendering also estimate contrast against the white code background using sRGB previews and the combined opacity of the layer, groups, node and fill. `GSL-PRE-053` warns below 3:1. At 1:1, explicit-PPI preflight and `render --strict-codes` fail because the marks would disappear against white. The 3:1 threshold is an advisory heuristic. It does not account for blend modes, underlying artwork, overprinting or substrate colour. Verify critical codes with a scanner.

`gsl render file.gsl --ppi 300 --strict-codes --out proof.png` checks visible symbols on the selected page before writing PNG, JPEG or TIFF. Below one pixel per feature the command exits with code 5 and leaves existing output untouched. Without `--strict-codes`, undersampling produces a warning and rendering continues. The CLI uses the preview PPI when `--ppi` is omitted. In Python, `project.render_png("proof.png", strict_codes=True, diagnostics=notices)` appends warnings to a caller-provided list and raises `GSLError` on failure. The SDK defaults to 300 ppi.

Install the optional scanner with `python -m pip install -e '.[scan]'` from the repository root. Use `gsl render file.gsl --verify-codes --out proof.png` or `project.render_png("proof.png", verify_codes=True)` to scan the encoded PNG, JPEG or TIFF locally with ZXing. Each visible QR or Code 128B node on the selected page requires a distinct detection of the same format and exact payload bytes, centered inside its frame. Unrelated detections are ignored. Rotation, group translation and bleed offsets are included. A page without visible code nodes needs no scanner.

Verification works independently of `--strict-codes`. A scan mismatch returns exit code 5 (`GSL-SCAN-003`). Missing scanner support or a decoder error returns exit code 3. The renderer replaces the destination only after successful verification. This tests one software decoder on the digital file. Check printed samples on the target equipment as well.

The press output takes precedence, followed by the first declared output. An omitted output intent selects the bundled CMYK profile. Missing explicit profiles fail PDF export and proofing unless the output sets `missing-profile: allow-fallback;`. Invalid, non-CMYK or out-of-project output profiles fail even with fallback enabled. An explicit proof override must exist. The PDF output intent identifies the profile actually embedded. Selecting an output intent does not convert every author colour to that profile.

Use `missing-font: error;` to reject unresolved families, `maximum-ink-coverage: 280%;` for the CMYK channel sum on solid fills, gradient stops, strokes and shadows, and `unsupported-effect: error;` to reject PDF shadow approximations. This effect check covers blurred shadows and unsupported shadow shapes. PDF export rasterizes blurred rectangle, circle and ellipse shadows in RGB at up to 300 ppi, capped at 4096 pixels per side. Zero-blur shadows on these shapes remain vector. The ink check does not simulate overlapping ink, transparency or press conditions.

For independent PDF/X-4 validation, supply a trusted executable or wrapper that accepts a single absolute PDF path and exits zero only on compliance.

```sh
gsl export examples/multilingual/label.gsl --format pdf --out label.pdf --pdfx-validator /path/to/validator
```

The validator runs without a shell on a staged PDF, with a 120 second timeout. Failure preserves previous artwork. The validator is external and must be installed separately. Metadata by itself is insufficient to establish PDF/X-4 compliance.

## Editing protocol

The [patch schema](../schemas/patch.schema.json) defines an array of operations. Values are GSL source strings. For example, change one instance with the following operation.

```json
[{"op":"set-prop","node_id":"small","property":"price","value":"\"₹ 125\""}]
```

Use the source SHA-256 revision from Studio compile or critique, or `GSLProject.revision`, with `expected_revision` in Studio or the SDK. The CLI accepts `--expected-revision`. The revision covers the supplied UTF-8 source, excluding external assets. All operations must succeed and the formatted result must compile before replacement. CLI and SDK strict mode also require preflight. Studio returns the updated source, revision and preflight report. The server is stateless. Clients must discard stale responses if the editor has changed.
