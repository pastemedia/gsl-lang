# GSL — Graphic Styling Language (v0.8.0)

**Standalone-first, HTML-compatible, print-native, AI-friendly graphic composition and styling language.**

## GSL 0.9 semantic design preview

Give an agent [semantic roles, copy and constraints](spec/gsl-0.9.md). Compose up to five candidate layouts, inspect their proofs and get editable 0.8 artwork with a checked PDF.

```bash
gsl create examples/briefs/exhibition.gsldesign --out exhibition-proof
```

[Protect prices and contact details](spec/gsl-0.9.md#approved-contacts-and-prices) with exact values supplied by the customer. The [workshop leaflet](examples/briefs/reservations.gsldesign) produces a print PDF and an interactive copy with a checked booking link.

[Plan the photography](spec/gsl-0.9.md#image-requests) for a design or campaign with `gsl plan-images examples/briefs/woodland.gsldesign`. An optional image provider can supply missing illustrations and photos during composition. [Review, reframe and restore images through MCP](spec/gsl-0.9.md#generate-and-correct-images-through-mcp) before delivering the artwork.

[Reuse an approved style](spec/gsl-0.9.md#reusable-design-styles) across designs and publications. Try the [North Gallery campaign](examples/briefs/north.gsldesign) with its [style file](examples/briefs/north.gslstyle). Save the choices you want an AI agent to use again.

```bash
gsl create examples/briefs/north.gsldesign --style examples/briefs/north.gslstyle --out north-proof
gsl save-style north-proof --out gallery.gslstyle
```

[Fit a headline and supporting copy](spec/gsl-0.9.md#display-typography) to a poster, leaflet or campaign. GSL measures the words, compares spacing in rendered proofs and keeps the headline prominent through visual corrections. Try the [Print Lab workshop](examples/briefs/print-lab.gsldesign).

[Set multilingual type](spec/gsl-0.9.md#multilingual-type) with automatic reading direction and font selection. The [community exhibition poster](examples/briefs/languages.gsldesign) combines Arabic, Hindi, Meetei Mayek and English. GSL checks the fonts used for each line against your brand profile.

[Compose editable vector illustrations](spec/gsl-0.9.md#vector-illustrations) with a built-in motif or custom paths. The [Harbour campaign](examples/briefs/harbour.gsldesign) adapts one sailboat design to portrait print and landscape screen formats.

[Combine images, type and vector art](spec/gsl-0.9.md#mixed-artwork) in one brief. The [workshop poster](examples/a4_poster/press-motif.gsldesign) uses a protected image region and an editable sunburst.

[Place copy over a photograph](spec/gsl-0.9.md#photo-overlays) with automatic crop selection, subject clearance and rendered contrast checks. An agent can [outline important details](spec/gsl-0.9.md#annotate-assets-through-mcp-or-python) using source coordinates, even without a detector. Try the [Open Press postcard](examples/a4_poster/press-overlay.gsldesign).

[Compose books and magazines](spec/gsl-0.9.md#autonomous-book-and-magazine-publishing) from chapter text or a manuscript and export proof pages, a tagged PDF and a fixed-layout EPUB. Repeat `illustration` for [automatic chapter galleries](spec/gsl-0.9.md#automatic-chapter-galleries). The [Open Press example](examples/a4_poster/press-journal.gsldesign) includes cover art, a captioned illustration and two-column text.

[Build a product catalogue](spec/gsl-0.9.md#product-catalogues) from approved CSV rows or inline records. The [Open Press price list](examples/a4_poster/press-catalogue.gsldesign) shows automatic pagination, product image checks and editable price frames.

[Compose folded brochures](spec/gsl-0.9.md#folded-brochures) from named panels. The [studio tour example](examples/a4_poster/press-brochure.gsldesign) generates two print sides, a separate fold guide and reusable panel checks.

[Set physical formats and viewing distance](spec/gsl-0.9.md#physical-design-formats-and-viewing-distance) for flex banners, posters, invitations, leaflets and more.

[Compose an entire campaign](spec/gsl-0.9.md#adaptive-print-and-screen-campaigns) from one brief with independently verified print PDFs and screen PNGs.

[Connect a visual critic](spec/gsl-0.9.md#visual-feedback-and-verified-corrections) with `--feedback`, a Python callback or a trusted local adapter to review proofs and request verified corrections. [Multi-page corrections](spec/gsl-0.9.md#multi-page-visual-correction) recheck the entire book, magazine or brochure and keep the last approved revision if any page scores lower.

[Run GSL DesignBench](benchmarks/designbench.md) to check creation, repair and rejection of invalid artwork. Compare proof sheets and source revisions across runs. The default suite uses 20 cases, with 980 additional generated variations available.

## Design with an AI assistant

Give ChatGPT, Codex, Gemini, Antigravity or another assistant the [portable GSL design guide](spec/ai-design.md) and your brief. An agent with shell and image access can write GSL, inspect every page, correct the source and export a PDF. GSL runs locally and needs no model key. The assistant supplies the design judgment and runs the correction loop.

[Find and resolve overlaps without a brief](spec/ai-design.md#resolve-overlaps-without-a-brief) in an existing design. Review [nested groups and intentional overlaps](spec/ai-design.md#preserve-deliberate-overlaps-and-inspect-nested-artwork) before adopting the corrected copy.

```bash
gsl repair draft.gsl --auto-layout --out corrected.gsl
gsl review corrected.gsl --auto-layout --previews proof
```

[Repair crowded artwork in two dimensions](spec/gsl-0.9.md#coordinated-collision-repair) when a single row or column cannot fit. Try the [workshop programme](examples/briefs/programme.gsl) to see four overlapping groups move together while retaining their internal artwork.

[Try grid, flex and mask repair](spec/ai-design.md#reflow-grids-and-flex-containers-and-repair-masked-labels) on the [Open Studio draft](examples/briefs/reflow.gsl). Auto-layout can change container tracks, wrapping and spacing, and reposition clipped text inside a vector mask.

[Repair nested layouts, overflowing copy and image crops](spec/ai-design.md#repair-nested-layouts-overflowing-copy-and-cover-crops) with the same command. Review reports include suggested cover anchors. An explicit `crop-anchor` keeps your chosen framing. With the optional vision extra, [protect faces, products and logos](spec/ai-design.md#protect-faces-products-and-logos) in the brief and verify their framing and [visibility under masks and overlapping artwork](spec/ai-design.md#inspect-subjects-under-masks-and-overlapping-artwork) before PDF export.

After installation, try the Python CLI with a [gallery invitation](examples/briefs/invitation.gsl) and its [brief](examples/briefs/exhibition.gslbrief).

```bash
gsl review examples/briefs/invitation.gsl --brief examples/briefs/exhibition.gslbrief \
  --profile examples/briefs/gallery.gslbrand --previews review-01
```

Use [rows, stacks and automatic contrast inspection](spec/ai-design.md#compose-rows-and-stacks-from-a-brief) to align existing frames and check text across every page. See the [A5 film poster](examples/briefs/stack.gsl) and its [design brief](examples/briefs/stack.gslbrief).

[Inspect and position mixed artwork](spec/ai-design.md#inspect-and-position-mixed-artwork) with `inside` and `visible-area` rules. The [press tour card](examples/a4_poster/press-card.gsl) combines an image, vector shapes and a grouped caption.

For a draft with spacing or contrast failures, [automatic repair](spec/ai-design.md#automatically-repair-a-reviewed-draft) can write a separate corrected copy after the brief and preflight checks pass.

```bash
gsl repair draft.gsl --brief job.gslbrief --out corrected.gsl
```

[Check the artwork again at PDF export](spec/ai-design.md#check-the-design-again-at-pdf-export) with `gsl export corrected.gsl --format pdf --brief job.gslbrief --out final.pdf`.

For local MCP clients, [connect the GSL server](spec/ai-design.md#connect-a-local-mcp-client) to read the source, review a brief, compare page previews and receive verified corrections.

## GSL 0.8 reference compiler

The Python compiler adds dimension-aware expressions, flex and grid placement, automatic text height, named variants and component slots. See the [0.8 guide](spec/gsl-0.8.md) and [adaptive poster](examples/adaptive/poster.gsl). The native Rust CLI compiles the adaptive examples directly to GIR or SVG, including the [two-page journal](examples/adaptive/journal.gsl) with styled spans, columns, linked frames and a vector cutout. See the [native 0.8 subset](spec/gsl-0.8.md#native-rust-source) for supported features and limits.

See the [language and compatibility guide](spec/gsl-0.7.md) and [multilingual example](examples/multilingual/label.gsl). Install Python 3.10+, Pango 1.50+, Cairo and the relevant fonts. The renderer integration test uses Poppler.

```bash
# Debian or Ubuntu
sudo apt-get install ghostscript libpangocairo-1.0-0 fonts-noto-core fonts-noto-cjk fonts-dejavu-core poppler-utils
python3 -m pip install -e .
python3 -m gsl export examples/multilingual/label.gsl --strict --format pdf --out label.pdf
```

The wheel includes Studio, the property registry, the GIR schema and ICC profiles. For `gsl separate`, install Ghostscript with the `tiffsep` device. Separation renders the selected PDF page with bleed and without crop marks. It reports an error if the device is unavailable.

PDF/X-4 metadata alone does not demonstrate standards compliance. Use an independent validator before production. Set `GSL_PDFX_VALIDATOR` to the path of an executable that checks PDF/X-4, accepts the candidate PDF as its only argument and returns zero on success. The integration suite runs the external check when configured. Use `gsl export --format pdf --pdfx-validator /path/to/checker` for individual jobs.

## Verify QR codes and barcodes

Install the optional scanner to decode the final raster and compare it with the GSL source before replacing the output file.

```bash
python3 -m pip install -e '.[scan]'
gsl render examples/packaging_label/label.gsl --ppi 300 --verify-codes --out label.png
```

## Rust Studio

Run the [local editor](spec/gsl-0.8.md#rust-studio) with stable Rust. Open the printed address to preview source, switch pages and variants, play the timeline and drag explicitly positioned artwork. Use **Layers** to select an object and edit its position and size in millimetres. Drag the blue corner handle to resize an eligible frame or use **Align to page** to place it against the trim edges or center. Open [**History**](spec/gsl-0.8.md#recover-a-studio-draft) to save snapshots or enable browser autosave. Use **Recover draft** after reloading. Download the edited source for a permanent copy.

```bash
cargo run --locked --manifest-path rust-core/Cargo.toml -p gsl-cli -- studio examples/adaptive/journal.gsl
```

If an image goes missing, open [**Linked images**](spec/gsl-0.8.md#relink-project-images) even when the preview fails. Change individual paths or set a new folder for all images, review the replacements and choose **Relink**.

## Native PDF export and print preflight

Build the Rust CLI and run these commands from the repository root.

```sh
cargo build --manifest-path rust-core/Cargo.toml --locked -p gsl-cli
rust-core/target/debug/gsl-cli preflight examples/adaptive/journal.gsl --json
rust-core/target/debug/gsl-cli pdf examples/adaptive/journal.gsl --crop-marks --out journal.pdf
rust-core/target/debug/gsl-cli pdf examples/adaptive/inks.gsl --out inks.pdf
rust-core/target/debug/gsl-cli pdf examples/business_card/card.gsl --out card.pdf
rust-core/target/debug/gsl-cli pdf examples/adaptive/inks.gsl --convert-cmyk --out process.pdf
rust-core/target/debug/gsl-cli proof examples/business_card/card.gsl --gamut-warning --out proof.png --json
rust-core/target/debug/gsl-cli separate examples/adaptive/inks.gsl --out-dir plates --json
```

The native exporter creates multipage PDFs with physical trim and bleed boxes. Solid CMYK and spot colors retain their ink channels, including independent fills, strokes and overprint. In Rust Studio, open **Soft proof** to inspect individual process and spot plates, toggle overprint, view total ink coverage or highlight large color shifts. Rust Studio offers **Preflight** and **Export PDF** for all pages at the current time and variant. PDF/X-4 jobs embed a CMYK output intent and tag RGB artwork with an ICC working profile. Use `--pdfx-validator /path/to/checker` to require independent validation before saving. See [native print checks and limitations](spec/gsl-0.8.md#native-print-workflow).

## Automatic pagination

Set `paginate: true;` on a fixed text frame to continue its story on new pages. Open **Pagination** in Rust Studio or export the [sample story](examples/adaptive/paginate.gsl).

```sh
rust-core/target/debug/gsl-cli pdf examples/adaptive/paginate.gsl --out story.pdf
```

### Contents, page numbers and cross-references

Open **Contents** in Rust Studio or export the [four-page guide](examples/adaptive/contents.gsl). Use **Layers** to choose a text frame and adjust its family, size, weight, line height, tracking and alignment.

```sh
rust-core/target/debug/gsl-cli pdf examples/adaptive/contents.gsl --out guide.pdf
```

Mark headings with `heading-level: 1;` through `6` and add an empty text frame with `toc: true;`. Use `page-number: both;` for the current page and total. Use `page-ref: dawn;` to append the final page number of the object named `dawn`. See [publishing fields](spec/gsl-0.8.md#contents-and-page-references).

### Advanced editing in Rust Studio

Shift-click objects to select siblings, then use **Edit** and **Arrange** to group, copy, reorder or distribute them. Double-click styled text on the canvas or choose **Edit text** to replace or format a selection across spans. Use **Find in story** to match whole words, ignore case and apply a replacement or formatting to all matches in one edit. Try the Arabic greeting in [Context](examples/adaptive/context.gsl). Choose **More options** for story flow, gradients, paths and image adjustments. Use **+ Artwork** for vector shapes or project images. See the [editing guide](spec/gsl-0.8.md#arrange-and-edit-artwork) for shortcuts, limits and examples.

### Create publishing fields visually

In Rust Studio, choose **+ Text** on an authored page or select an existing text frame under **Layers**. Choose **Field → Heading**, enter a title and choose **Apply**. Add another empty frame and choose **Table of contents**. Studio generates the entries and links. Switch back to **Plain text** to remove a field.

For notes, create the note list first. Use **Snap** for placement and **Lock ratio** to preserve proportions during resizing. See the [Studio controls](spec/gsl-0.8.md#rust-studio).

### Chapter headers and links

Try [Chapters](examples/adaptive/chapters.gsl) in Rust Studio. A frame with `running-heading: 1;` displays the current chapter title and repeats on continuation pages. Use `title-ref: bay;` to insert a clickable heading title that updates when the heading changes. See [running headers and title references](spec/gsl-0.8.md#running-headers-and-title-references).

Choose **panel** under **Layers** to adjust stroke color, width and corner radius. Choose **jump** to edit the title reference.

### Reader PDFs and notes

Open **Reader** in Rust Studio to try the [lake fieldbook](examples/adaptive/reader.gsl). Its two contents pages link to the final page numbers. Headings become nested PDF bookmarks. Select **reading** on page 3 to edit the text and footnote, or **project** on page 4 to change the web address. **Apply** updates the source and preview together.

```sh
rust-core/target/debug/gsl-cli pdf examples/adaptive/reader.gsl --out reader.pdf
python3 -m gsl export examples/adaptive/reader.gsl --format pdf --interactive --out reader-python.pdf
```

Use `toc: true; paginate: true;` for a contents list that can grow. Put `footnotes: true;` in a separate frame on each page with notes and `endnotes: true;` in a single frame for the document. See [notes and PDF links](spec/gsl-0.8.md#notes-and-pdf-links) for the syntax and print behavior.

### Bidirectional text and accessibility

Open [Fieldnotes](examples/adaptive/fieldnotes.gsl) in Studio and choose **story / ebb** in the span editor to edit a footnote. Rust and Python keep each note on the page containing its marker and restart numbering on the next page. Reserve space for a separate notes frame.

Open [Harbour](examples/adaptive/harbour.gsl) in Studio and select the `sails` path. Choose **Edit nodes** and drag a control point to reshape the boat. Release it to reflow the English and French text around the new outline across two columns.

Try [Dictionaries](examples/adaptive/dictionaries.gsl) for styled multilingual hyphenation and per-span dictionary controls in Studio.

Open [Thread](examples/adaptive/thread.gsl) to see styled Arabic and English text flow between linked frames of different widths across two pages.

Open [Express](examples/adaptive/express.gsl) in Studio to edit the bold train number inside Arabic and Hebrew phrases. The whole phrase rotates and moves between vertical columns together.

Try [Platform](examples/adaptive/platform.gsl) for mixed-direction train signs. Use `text-orientation: sideways-phrase` to keep a route name and number together in a vertical column.

Open [Greetings](examples/adaptive/greetings.gsl) in Studio to see Arabic and Hebrew words alongside Japanese ruby and English in vertical columns.

Try [Transit](examples/adaptive/transit.gsl) to mix [sideways words and upright Japanese](spec/gsl-0.8.md#sideways-words-in-vertical-text) with ruby readings.

Open [Waves](examples/adaptive/waves.gsl) to try [CJK text wrapping around artwork](spec/gsl-0.8.md#wrapping-cjk-text-around-artwork). Change the gap in Studio to see how both vertical text and ruby clear a curved outline.

Try [Harvest](examples/adaptive/harvest.gsl) to see how widow and orphan limits distribute vertical Japanese text across pages. Open [River](examples/adaptive/river.gsl) in Studio to follow a vertical story across two pages. Use **Text flow** to switch between [linked frames and automatic pagination](spec/gsl-0.8.md#continuing-cjk-stories).

Try [Ruby](examples/adaptive/ruby.gsl) for horizontal readings or [Vertical](examples/adaptive/vertical.gsl) for vertical columns in Studio with Noto Sans CJK JP installed. Change **Writing mode** in the story settings or select a span to edit its **Ruby reading**. See [vertical writing and ruby](spec/gsl-0.8.md#vertical-writing-and-ruby).

Open [Margins](examples/adaptive/margins.gsl) in Studio. In **More options**, change **Optical margins** on the title or switch **Justification method** on the Arabic story. See [kerning, optical margins and kashida](spec/gsl-0.8.md#kerning-optical-margins-and-kashida).

Open [Axes](examples/adaptive/axes.gsl) in Studio with the Roboto Flex variable font installed. Use **Edit span** to change width on one word, or **More options** to adjust optical sizing for a frame. See [variable fonts](spec/gsl-0.8.md#variable-fonts) for axis syntax and fallback behavior.

Open [Balance](examples/adaptive/balance.gsl) in Studio. Select **english**, choose **More options** and switch **Line wrapping** between **normal** and **balance** to see how the last few words move across the two lines. [Paragraph composition](spec/gsl-0.8.md#paragraph-composition-and-shape-wrapping) explains the available settings.

Open [Columns](examples/adaptive/columns.gsl) in Studio to edit a bilingual story with balanced columns, styled spans, a baseline grid and widow and orphan limits.

Open [Guide](examples/adaptive/guide.gsl) in Studio to inspect the loop in نهار, English and Arabic hanging indents and a tagged PDF link description.

Try [Accents](examples/adaptive/accents.gsl) for Arabic joins beside vowel marks, direction-aware first-line indents and a multilingual baseline grid. Studio’s **Accessibility** panel can flag text whose script differs from its language tag.

Open [Crossings](examples/adaptive/crossings.gsl) to see cursive stroke alignment across three typefaces and automatic direction changes between English, Arabic and French paragraphs.

Open [Faces](examples/adaptive/faces.gsl) in Studio to change fonts and weights inside Arabic and Latin words. Try [Context](examples/adaptive/context.gsl) for Arabic joining and Latin ligatures across colour changes, plus Japanese line wrapping.

Open the [Inline example](examples/adaptive/inline.gsl) in native Studio to edit styled Arabic, Hebrew and English spans. **Edit span** controls language, direction, fonts, weight and OpenType features. **Accessibility** offers fixes for contrast, language and image descriptions. Tagged PDFs keep spans in reading order and record each paragraph’s writing direction.

Open [Bidi](examples/adaptive/bidi.gsl) in native Studio to see Arabic and Hebrew with Latin flight numbers, times and an English translation. Use **More options** on text to set direction, language and alignment. Choose **Accessibility** to inspect page findings, then select an object to edit it.

```sh
gsl-cli pdf examples/adaptive/bidi.gsl --tagged --language ar --out guide.pdf
```

See [bidirectional typography](spec/gsl-0.8.md#bidirectional-typography) for logical alignment, justification and column order.

### Native tagged PDF and PDF/UA-1

Open [Languages](examples/adaptive/languages.gsl) in native Studio. Choose **Reading order** to see how the heading comes first in the tagged PDF even though it is last in the source. Reorder the paragraphs without moving the artwork. Use **More options** on text to select offline hyphenation for US or British English, French, Spanish, Italian, Hindi or Bengali.

Try [Shore](examples/adaptive/shore.gsl) in Rust Studio to see automatic US English hyphenation and text wrapping around a curved SVG path. Select a story and use **More options** to choose a wrap shape and hyphenation mode.

```sh
cargo build --manifest-path rust-core/Cargo.toml -p gsl-cli
rust-core/target/debug/gsl-cli pdf examples/adaptive/shore.gsl --tagged --language en-US --out shore.pdf
# Requires the veraPDF CLI on PATH
rust-core/target/debug/gsl-cli pdf examples/adaptive/spreads.gsl --pdf-ua --language en --title "Estuary field notes" --out accessible.pdf
```

Both the Rust CLI and Python exporter support `--pdf-ua`. They publish the staged PDF only after [veraPDF](https://verapdf.org/) reports a PDF/UA-1 pass. Use `--ua-validator /path/to/verapdf` for a local installation. Check reading order, alternative text, language and keyboard navigation manually. See the [export guide](spec/gsl-0.8.md#tagged-pdf).

### Facing pages and accessible publishing

Open [Masters](examples/adaptive/masters.gsl) in native Studio. Choose **Edit master · stationery**, drag the green rule, then choose **Finish master · stationery** and switch pages. Both pages share the rule and display their own page numbers. Use [**Masters**](spec/gsl-0.8.md#edit-master-pages) to assign shared artwork or create a master from a selection.

Open [Spreads](examples/adaptive/spreads.gsl) in native Studio. Choose **Browse pages → Facing pages** and press Page Down to see the first interior spread. Select either page to edit the field guide with justified paragraphs, a baseline grid, shape-aware wrapping and merged table cells. Use **More options** on a story, table or image. See the [composition guide](spec/gsl-0.8.md#paragraph-composition-and-shape-wrapping) for supported frames and [tagged PDF](spec/gsl-0.8.md#tagged-pdf) for reading order and alternative text.

```sh
python3 -m gsl export examples/adaptive/spreads.gsl --format pdf --tagged --language en --title "Estuary field notes" --facing --out notes.pdf
python3 -m gsl export examples/adaptive/spreads.gsl --format svg --page 1 --facing --out spread.svg
python3 -m gsl export examples/adaptive/spreads.gsl --format epub --language en --facing --out notes.epub
```

### Reference books and EPUB

Use [shared artwork styles](examples/adaptive/styles.gsl) to set type, class and ID defaults. In native Studio open the **Styles** example, select **caption** and choose **Styles** to inspect local overrides, apply classes or edit shared rules across pages. See the [shared styles guide](spec/gsl-0.8.md#shared-styles-in-native-studio).

The [Table example](examples/adaptive/table.gsl) uses `rows-per-page` to repeat column headings across three pages. Create and edit [paginated tables](spec/gsl-0.8.md#tables-with-repeated-headers) in Rust Studio.

The [Reference example](examples/adaptive/reference.gsl) generates numbered headings, a subject index and a bibliography. Export a [fixed-layout EPUB](spec/gsl-0.8.md#fixed-layout-epub) with the Python CLI. Repeat `--chapter` for additional sources.

```sh
python3 -m gsl export examples/adaptive/reference.gsl --format epub --language en --out guide.epub
```

## Native variable-data printing

Build one PDF with a personalized copy of every template page for each CSV or JSON record.

```sh
rust-core/target/debug/gsl-cli batch examples/vdp_certificates/certificate.gsl \
  --data examples/vdp_certificates/recipients.csv --out certificates.pdf --json
```

Add `--start 2 --limit 1` to print only the second certificate. The Rust CLI streams CSV rows and JSON array entries. Use ranges to bound the number of pages held in memory. In Rust Studio, open the certificate template, choose **Batch**, load the recipients file and preview any record before downloading the full PDF. See [batch fields and print options](spec/gsl-0.8.md#native-variable-data-printing).

For a large run, choose a new output directory and a maximum record count per PDF. The exporter keeps each record together and publishes the directory once the entire input passes validation.

```sh
rust-core/target/debug/gsl-cli batch examples/vdp_certificates/pass.gsl \
  --data examples/vdp_certificates/recipients.csv --chunk-size 2 --jobs 2 --out-dir passes --json
```

Each worker renders one PDF part at a time. The filename sequence follows the dataset. The default is one worker. Larger worker counts increase peak memory use.

## Native print imposition

Open **Impose** in Rust Studio to preview trim positions and front/back orientation, then download the sheet PDF. For a duplex run of 23 cards, the CLI can choose stock and rotate copies to reduce paper use.

```sh
rust-core/target/debug/gsl-cli impose examples/business_card/card_duplex.gsl \
  --duplex --sheet auto --copies 23 --out cards.pdf --json
```

Use `--sheet SRA3 --optimize` to compare layouts on fixed stock. Use `--mode saddle-stitch` for booklet spreads. See [sheet layout, crop marks and duplex settings](spec/gsl-0.8.md#native-print-imposition).

### Personalized sheets

Open **Workshop pass** in Rust Studio, choose **Impose → Records · duplex**, and load `examples/vdp_certificates/recipients.csv`. The preview labels each piece with its record number. Check the flip edge before printing at actual size.

```sh
rust-core/target/debug/gsl-cli impose examples/vdp_certificates/pass.gsl \
  --data examples/vdp_certificates/recipients.csv --duplex --flip long-edge \
  --order cut-and-stack --sheet auto --out passes.pdf --json
```

Use one template page for single-sided pieces or two for duplex. Each row produces one piece. See [record ordering and sheet optimization](spec/gsl-0.8.md#variable-data-sheet-imposition).

## Native SVG and GIR interchange

With stable Rust and a Python editable install, run the following from the repository root.

```bash
cargo build --manifest-path rust-core/Cargo.toml --locked -p gsl-cli
rust-core/target/debug/gsl-cli gir examples/multilingual/label.gsl > native.gir
python3 -m gsl export native.gir --strict --format pdf --out label.pdf
python3 -m gsl compile examples/multilingual/label.gsl --out python.gir
rust-core/target/debug/gsl-cli svg python.gir > label.svg
rust-core/target/debug/gsl-cli animate examples/adaptive/motion.gsl --duration 2 --fps 12 --out motion.gif
python3 -m unittest discover -s tests -p native_interop.py -v
```

See the [supported interchange subset](spec/gsl-0.7.md#native-interchange) before using these commands on other artwork.

## Feature Matrix (v0.1 – v0.8)

- **Publishing and motion** — Styled spans, linked stories, measured columns, vector combinations, clipping masks, timeline sampling, [GIF animation](examples/adaptive/motion.gsl) and a [WebAssembly renderer](sdk/wasm/README.md).

- **Core Compiler & Unified GIR v0.2**: Formal EBNF grammar (`grammar/gsl.ebnf`), property registry (`spec/property_registry.json`), JSON schema (`schemas/gir.schema.json`), exact rational units (`1in = 25.4mm = 72pt = 96px`), CMYK/Lab/Spot colour model, and curated print swatches (`gsl/swatches.py`).
- **Complete Graphic Design Primitives (v0.6)**: `linear-gradient(...)` & `radial-gradient(...)` fills (SVG, Raster, and clipped PDF `/Shading`), drop `shadow`, `blend` modes (`multiply`, `screen`, `overlay`, `darken`, `lighten` in SVG, Raster, and PDF `/ExtGState /BM`), `rotate` (`deg`/`rad`), `stroke-dasharray`/`linecap`/`linejoin`, Bézier `path` parity, `polygon`, `star`, `table`, `letter-spacing`/`text-transform`/`text-decoration`, multi-column `columns`, and vector `qrcode` + `barcode` (Code 128B) nodes.
- **Offline templates and design checks (`gsl design`, `gsl critique`)**: Offline prompt-to-GSL generator with 12 print/digital presets (posters, business cards, Instagram posts/stories, YouTube thumbnails, banners, packaging labels, certificates, menus & invoices with native `table` nodes) and 8 CMYK harmonies, plus WCAG 2.1 contrast, bleed, safe-margin, hierarchy, and PPI auditor outputting `gsl patch`-ready suggestions with one-click auto-fix.
- **Multi-Page, Templates & VDP**: `@master` pages with `{{page_number}}`, `@template`/`use` components, `@var` interpolation, `flow: vertical | horizontal | grid` layout, and `gsl batch` CSV/JSON Variable-Data Printing.
- **Industrial Press Imposition & CAD (`gsl impose`, `gsl import-dxf`)**: Step-and-Repeat N-Up (`--duplex` front/back mirrored sheets with shop offsets), Saddle-Stitch spreads with creep compensation, and DXF-lite dieline importer.
- **Colour Proofing & Separations (`gsl proof`, `gsl separate`)**: Little CMS ICC transforms, coated/uncoated press stock soft-proofing with out-of-gamut overlay, per-plate `C`/`M`/`Y`/`K` + named `Spot`/`@plate` separations, and TAC heatmap.
- **SDK, C ABI & Rust Core**: High-level Python SDK (`gsl.sdk.GSLProject`), C99 FFI header (`sdk/include/gsl.h` with `gsl_compile_to_gir_json` and `gsl_compile_to_svg`), and Rust Cargo workspace (`rust-core/`: `gsl-units`, `gsl-syntax`, `gsl-gir`, `gsl-ffi`, `gsl-cli` with `svg`/`gir`/`pdf`/`preflight`/`animate`/`studio`/`lex`/`geom`).
- **AI-First Tooling & Benchmarks**: Deterministic AST patch engine (`gsl patch`), empirical AI token & edit-cost benchmark (`benchmarks/bench_gsl_vs_html.py`), LSP server (`gsl lsp`), VS Code extension (`editors/vscode-gsl/`), and interactive **GSL Studio** (`gsl studio` with AI prompt bar, Critique auto-fix, click-to-drag SVG editing, Undo/Redo).

## Quick Start

```bash
# Run the Python conformance suite
python3 -m unittest discover -s tests -v

# Generate a complete graphic design from a prompt
python3 -m gsl design --prompt "Luxury gold business card" --brand "OMEGA" --out card_ai.gsl

# Audit a design for WCAG contrast, bleed, safe margins, and hierarchy
python3 -m gsl critique examples/brand_poster_v06/poster.gsl --json

# Impose double-sided (front + back) 90x55mm business cards onto SRA3 press sheets
python3 -m gsl impose examples/business_card/card_duplex.gsl \
  --mode step-and-repeat --sheet SRA3 --gutter 6 --duplex \
  --back-offset-x 0.20 --back-offset-y -0.10 --out cards_duplex_sra3.pdf

# Soft-proof on uncoated stock with out-of-gamut detection
python3 -m gsl proof examples/a4_poster/poster.gsl --stock uncoated --json --out poster_proof.png

# Run empirical AI token & local-edit benchmark
python3 benchmarks/bench_gsl_vs_html.py
```

## Checking a brand and measuring publishing performance

```bash
python3 -m gsl preflight examples/adaptive/reference.gsl --profile examples/adaptive/shorebirds.json --json
cargo build --manifest-path rust-core/Cargo.toml --release -p gsl-cli
python3 benchmarks/native_publishing.py --runs 5
```

Python `review` and `preflight` accept a [GSL brand token file](examples/briefs/gallery.gslbrand) or a JSON profile through `--profile`. See [reusing brand tokens](spec/ai-design.md#reuse-brand-tokens) for a correction workflow and SDK example.

JSON profiles accept optional nonempty lists of `allowed_colors` (six-digit RGB hex) and `allowed_fonts` (case-insensitive declared family names, including fallback names). Each violation identifies the object and fails preflight. Colors use the RGB equivalent of visible object fills, gradient stops, strokes and shadows before compositing. These checks exclude raster pixels and actual font substitution.

The benchmark reports median wall time including process startup for GIR, first-page SVG and full PDF on Reader, Reference and Table. It omits one warmup from timings and checks all runs for byte differences, exiting nonzero on a mismatch. Compare runs with the same fonts, machine and build settings.

## v0.6.0 Highlights
- Gradients (incl. PDF `/Shading`), drop shadows, blend modes (incl. PDF `/ExtGState /BM`), `rotate` (`deg`/`rad`), dashed/capped strokes, Bézier `path`, `polygon`, `star`, `table`, multi-column text, `letter-spacing` (incl. PDF `Tc`), `text-transform`/`text-decoration`, and PDF `overflow: clip`.
- Zero-dependency vector `qrcode` (ISO/IEC 18004 V1–V4) and `barcode` (Code 128B) primitives across SVG, PNG, and PDF.
- Offline AI design generator (`gsl design`), WCAG/print design critic (`gsl critique`), interactive Studio (`gsl studio` with `/api/design`, `/api/critique`, `/api/patch`, click-to-drag), DXF dieline importer (`gsl import-dxf`), and PDF/X-4 XMP `/Metadata`.
- Unified GIR v0.2 schema and native Rust SVG renderer (`gsl-cli svg`, `gsl_compile_to_svg`).
