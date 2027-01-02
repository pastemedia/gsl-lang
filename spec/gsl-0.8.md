# GSL 0.8 • Layout and design expressions

Use `@version 0.8;` with the Python reference compiler. Existing 0.1–0.7 source remains supported. The new features lower to ordinary GIR 0.2 geometry and text. Rust also supports the adaptive source subset below.

```sh
gsl check examples/adaptive/poster.gsl --strict
gsl compile examples/adaptive/poster.gsl --variant square --strict --out square.gir
gsl export square.gir --format pdf --out square.pdf
cargo run --manifest-path rust-core/Cargo.toml -p gsl-cli -- svg square.gir > square.svg
```

## Native Rust source

Run these commands from the repository root to compile GSL directly.

```sh
cargo run --manifest-path rust-core/Cargo.toml -p gsl-cli -- gir examples/adaptive/poster.gsl --variant square > square.gir
cargo run --manifest-path rust-core/Cargo.toml -p gsl-cli -- svg examples/adaptive/motion.gsl --time 1 > frame.svg
cargo run --manifest-path rust-core/Cargo.toml -p gsl-cli -- svg examples/adaptive/journal.gsl --page inside > inside.svg
```

Both `gir` and `svg` accept `--variant` and `--time` for source files. Defaults are the base design and zero seconds. Rust callers can use `gsl_syntax::parse_document_with_options(source, variant, seconds)` and `gsl_gir::compile_with_options(source, base_dir, variant, seconds)`.

- Rust resolves length arithmetic, viewport units, parent and sibling constraints, flex and grid layout, named variants, direct component slots and tweens of lengths, numbers, percentages and angles.
- The [two-page journal](../examples/adaptive/journal.gsl) demonstrates styled words, measured columns and linked frames. The native compiler measures text with cosmic-text and installed fonts. GIR records the resulting lines. Python uses fractional Pango glyph advances for measurement, wrapping and outlines. Different font files, fallback choices and shaping engines can still produce different line breaks. With no installed fonts, including WebAssembly, direct source compilation estimates advances. Use precompiled GIR to preserve line breaks in the browser.
- Rust supports masks and all four boolean operations on rectangles, rounded rectangles, circles, ellipses and SVG paths. General boolean operations flatten curves with a 0.001 mm tolerance before polygon clipping. A contained circular cutout in a circle retains exact SVG arcs. Rotate the resulting group instead of individual operands.
- The native CLI exports individual frames as SVG or GIR and animations as looping GIFs. Run either the Rust or Python compiler behind Studio.

## Native print workflow

Both `gsl-cli preflight` and `gsl-cli pdf` accept GSL source or a GIR 0.2 file. Keep linked PNG and JPEG assets relative to the input file. The native reader ignores embedded GIR base directories. Use `--page` with a page ID or zero-based index to check and export a single page. The default is all pages. For source files, `--variant` and `--time` select the artboard and sample time.

```sh
gsl-cli preflight examples/adaptive/journal.gsl --json
gsl-cli pdf examples/adaptive/journal.gsl --crop-marks --out journal.pdf
gsl-cli pdf examples/adaptive/poster.gsl --variant square --no-bleed --out square.pdf
gsl-cli pdf examples/adaptive/motion.gsl --time 1 --out still.pdf
```

The Rust PDF writer places each page as a separate form XObject. It preserves vector artwork and clipped groups through the SVG renderer. Some text is outlined and some effects are rasterized. Each page has a MediaBox, TrimBox and BleedBox in PDF points. The default includes the artwork extending into bleed. Use `--no-bleed` to clip at trim. Crop marks follow the press profile unless overridden by `--crop-marks` or `--no-crop-marks`. Marks sit outside the bleed in an additional 8 mm margin.

### Diagnostics and limits

- Preflight checks page dimensions, bleed, safe inset and visible artwork. It warns when an unrotated rectangular frame lies entirely outside the bleed. It checks text frame heights, requested font availability and reported missing glyphs.
- Image checks decode project assets, apply EXIF orientation and measure effective PPI for each placement. The default minimum is 250 ppi. The default total ink limit for individual CMYK paints is 300%. An output named `press` or the first available profile supplies limits. Override them with `--min-ppi` and `--max-tac`. Use `--require-cmyk` to flag chromatic RGB paints. These checks do not measure summed ink coverage across overlapping artwork or raster pixels.
- QR and barcode checks estimate contrast on white and warn below two pixels per module. With explicit `--ppi`, less than one pixel per module is an error. These estimates cannot verify scanability.
- `preflight --json` returns counts and per-object diagnostics. Exit status 0 means no errors, 4 means preflight errors, and 2 indicates a command, compilation or export failure. PDF export runs preflight before replacing the destination and stages the complete file in the destination directory.
- Solid CMYK fills and strokes use DeviceCMYK. Each named spot ink gets a Separation color space with a CMYK alternate. A tint of 50% prints half strength. A plate on an object or group assigns its ink name to the painted shapes. Overprint uses mode 1 for fills and strokes. See [the two-ink and foil example](../examples/adaptive/inks.gsl).
- The exporter outlines text on ink pages. Color images and other RGB artwork may remain RGB. ICC conversion is opt-in. Invalid components, reserved separation names and conflicting alternates for one ink fail preflight even in proof mode.
- PDF/X variants other than PDF/X-4, plate layers, choke, plate images and effects such as gradients or translucent vector objects on ink or ICC-managed pages are unsupported. The CLI blocks those jobs unless you request an RGB proof with `--proof`. That flag only bypasses `GSL-PRE-PROOF` diagnostics.

## Expressions

```gsl
@version 0.8;
document card {
  size: 90mm 50mm;
  page front {
    text title {
      at: 5mm 5mm;
      width: calc(parent.width - 10mm);
      height: auto;
      font-size: clamp(12pt, 5vw, 20pt);
      content: "Studio North";
    }
  }
}
```

Use spaces around binary operators. Parentheses override multiplication and division precedence. Addition, subtraction, `min`, `max` and `clamp` require matching dimensions. Percentages inside arithmetic are scalar factors. Multiply a length by a scalar, divide by a nonzero scalar, or divide two lengths for a scalar. A viewport unit (`vw`, `vh`) is one percent of page width or height. Document size calculations use the default A4 viewport, page sizes use the document viewport.

Frame references use explicit local geometry before automatic layout. Forward sibling references work. Cycles, missing dimensions, negative sizes and invalid arithmetic fail compilation. Give a parent group an explicit size before referring to its width or height. A sibling named `parent` takes precedence for compatibility. Automatic text height uses wrapped lines and the line height multiplier. It is measured after constraint resolution and cannot serve as a forward constraint.

## Automatic placement

Use `layout: flex` or `layout: grid` on a sized group. Both support a uniform `padding` and `gap` and skip hidden children. Use the existing `flow` syntax separately. Layout resolves local child frames without scaling paths or redistributing absolute coordinates inside them.

- Flex supports `direction` values `row`, `column`, `row-reverse` and `column-reverse`. Set `wrap: wrap` for multiple lines. A child's main dimension supplies its basis. The unitless `grow` and `shrink` factors default to 0 and 1. Shrink is weighted by basis.
- Set `justify` to `start`, `center`, `end`, `space-between`, `space-around` or `space-evenly`. Set `align` to `start`, `center`, `end` or `stretch`.
- Grid places children in row order. Use fixed lengths, `auto`, positive fractional weights such as `2fr`, or `repeat(3, 1fr)` in `columns` and `rows`. An integer specifies equal fractional tracks. The default is two equal columns with automatic rows. A track list may expand to 1024 entries. Explicit child sizes remain fixed. Missing dimensions fill the cell. An auto track uses the largest measured child in that track. Fractions share remaining space after padding, gaps, fixed and automatic tracks.

### Named grid areas

Use `areas` on a `layout: grid` group to sketch the layout with child IDs. Each quoted string is a row. Separate cells with whitespace. Repeat a name to span cells and use a single dot to reserve empty space.

```gsl
group feature {
  size: 100mm 60mm;
  layout: grid;
  gap: 2mm;
  areas: "headline headline sidebar"
         "photo    .        sidebar";
  text headline { content: "Field notes"; font-size: 18pt; }
  rect sidebar { fill: #183447; }
  rect photo { fill: #e19b51; }
}
```

Both compilers place the sidebar at x = 68 mm with a 32 × 60 mm frame. The headline spans 66 mm including the internal gap. Placement preserves the original drawing order. Each visible direct child must occupy one filled rectangle. Hidden children have no area. Unknown names, holes within an area, ragged rows and mismatched track counts are errors.

By default each axis uses equal fractional tracks inferred from the map. Override either axis with `columns` or `rows` using exactly the mapped track count, up to 1024 per axis. Only children spanning a single track on that axis contribute to its automatic measurement. Use fixed or fractional tracks for regions occupied solely by spanning children. Explicit child sizes still take precedence over stretching.

The [programme cover](../examples/adaptive/areas.gsl) changes the map and row sizes in its portrait variant while keeping all artwork and text in one source file.

### Automatic text fitting

Use `fit-text` on a plain horizontal text frame whose final width and height are positive. The first value is the minimum size in points. An optional second value limits the number of lines to an integer from 1 to 10000. With no line limit, text may wrap within the available height.

```gsl
text headline {
  size: 85mm 16mm;
  content: "OPEN STUDIOS";
  font-family: "DejaVu Sans";
  font-size: 42pt;
  fit-text: 18pt 1;
}
```

The compiler measures the preferred `font-size` after grid or flex placement. If it fits, that size stays unchanged. Otherwise, the compiler tries the minimum and searches between the two sizes to within 0.01pt or 24 iterations. The resolved point size and lines are available in GIR. A frame that cannot fit at the minimum fails compilation even with `overflow: visible`. Enlarge the frame or relax the line limit to preserve the copy. Set a positive minimum no larger than the preferred size.

Use this for standalone titles, labels and variable-length names. Keep automatic height, linked stories, pagination, styled spans, columns, vertical text and paragraph composition features such as balancing and hyphenation on separate frames. Fitting measures advances and line heights. Inspect actual ink and overhangs in the proof. Results depend on available fonts and shaping engines. The string-only WebAssembly compiler estimates widths without a font database.

See the [programme cover](../examples/adaptive/areas.gsl) for a single title fitted to two different grid areas. For searchable reader PDFs, use tagged export with the document language, for example `gsl-cli pdf examples/adaptive/areas.gsl --tagged --language en --out reader.pdf`. Native press output can draw shaped text as outlines. The Python PDF exporter includes ActualText for outlined text in ordinary exports as well.

## Artboards and components

Define a top-level `@variant square { size: 140mm 140mm; #tiles { columns: repeat(2, 1fr); } }`. Select with `--variant square` on check, compile, render, export, impose or preflight, or use `GSLProject.open(path, variant="square")`. Omitting the variant uses the original source. Overrides replace matching document declarations or explicit properties on named source nodes before component expansion and constraint evaluation.

```gsl
@component Badge(tint) {
  rect field { size: 25mm 10mm; fill: tint; }
  slot icon { circle dot { at: 5mm 5mm; radius: 2mm; } }
}
```

Use `instance label { component: Badge; tint: red; slot icon { rect bar { size: 2mm 8mm; } } }` in a page. Slot bodies replace the default content. IDs are scoped to the instance and unknown slots fail compilation.

## Publishing

### Vertical writing and ruby

Use a fixed frame for upright CJK text. The [Ruby example](../examples/adaptive/ruby.gsl) centers three horizontal lines of a haiku by Matsuo Bashō. The [Vertical example](../examples/adaptive/vertical.gsl) sets a story in right-to-left columns. Both use Noto Sans CJK JP. In Studio, set **Writing mode** on the frame and **Ruby reading** on each annotated span.

```gsl
text story {
  at: 16mm 12mm; size: 64mm 86mm;
  font-family: "Noto Sans CJK JP"; font-size: 22pt;
  language: "ja"; writing-mode: vertical-rl;
  span tokyo { content: "東京"; ruby: "とうきょう"; }
  span dawn { content: "の朝。"; }
}
```

- In the default `horizontal-tb` mode, a span with `ruby` selects a CJK grid for the entire frame. Other horizontal frames keep ordinary paragraph layout. In `vertical-rl` the first column is at the right and subsequent columns move left. In `vertical-lr` they move right. Both advance from top to bottom.
- By default each extended grapheme cluster occupies one upright em square. The grid segments the whole story, including adjacent spans. If a style boundary falls inside a cluster, the first character determines the style, language and orientation for that cluster. For example, `क्` and `षि` in successive spans form one `क्षि` cell. In vertical frames the compiler requests the font's `vert` and `vrt2` alternates for upright text. Use a font with Japanese vertical forms. A line separator (U+2028) starts another line or column.
- A quoted `ruby` reading sits above horizontal text or to the right of vertical text in half-size type. Keep both base and reading free of spaces and breaks. The annotated span must start and end at grapheme boundaries. The pair moves together and the shorter sequence is centered along the longer one. Line or column pitch follows `line-height` with a minimum of 1 em, or 1.6 em throughout a frame with readings.
- Automatic breaks avoid common opening brackets at line or column ends and closing punctuation, small kana and prolonged sound marks at the beginning. These are basic Japanese break rules. Full vertical font metrics remain future work.
- Use one base type size. Set `text-align` to `start`, `center` or `end` to align each line or column after wrapping. Horizontal frames also accept `left` and `right`. Notes, explicit column counts and paragraph spacing controls are unsupported in this mode. Each story can contain up to 10,000 clusters including readings.
- GIR keeps source order with `writing_mode` on the group and `ruby_id` and `ruby_role` on annotated glyphs. Tagged PDF groups each base and reading under `Ruby` as `RB` then `RT`. PDF 1.7 provides `TbRl` for vertical right-to-left columns and has no equivalent for vertical left-to-right columns. Test pronunciation and navigation with the intended reader.

### Sideways words in vertical text

The [Transit example](../examples/adaptive/transit.gsl) mixes a departure time and a Latin train name with Japanese text. In Studio, set **Vertical text orientation** in story settings or override it in the span settings.

```gsl
text departure {
  at: 12mm 12mm; size: 70mm 92mm;
  writing-mode: vertical-rl; text-orientation: mixed;
  font-family: "Noto Sans CJK JP"; font-size: 7mm; language: "ja";
  span station { content: "東京"; ruby: "とうきょう"; }
  span time { content: "駅を08:30に出発。"; }
  span train { content: "Hikari"; language: "en"; text-orientation: sideways; }
}
```

- `upright` is the default. Each character stays upright, including Latin letters and numbers.
- `mixed` groups basic Latin letters, letters in U+00C0–U+024F and digits (ASCII, Arabic-Indic and Persian) into clockwise words. Letters with Unicode bidi class R or AL, including Hebrew and Arabic letters, form separate counterclockwise words. Combining marks stay with their letters. Internal connectors such as hyphens, apostrophes, colons, Hebrew maqaf and Arabic decimal separators stay within a word. Other characters and annotated ruby groups stay upright.
- `sideways` treats each whitespace-delimited token as a single word. Put a ruby annotation in a separate upright or mixed span.
- `sideways-phrase` shapes adjacent spans with this orientation as one horizontal line up to the next hard break or change of orientation, then rotates the whole line. Use it for mixed-direction labels that include spaces, numbers or punctuation. The horizontal shaper resolves bidirectional order within the phrase. Use `sideways` if the label should break at spaces. Keep ruby in a separate upright or mixed span.

In the [Platform example](../examples/adaptive/platform.gsl), the Arabic phrase rotates counterclockwise. The embedded train identifier reads left to right when you turn the page to read the phrase.

```gsl
span arabic {
  content: "قطار GSL 42 إلى دبي";
  text-orientation: sideways-phrase;
  font-family: "DejaVu Sans";
  language: "ar";
}
```

The [Express example](../examples/adaptive/express.gsl) styles the train identifier separately. Set `text-orientation: sideways-phrase` on the frame so all three spans share a line.

```gsl
span train { content: "قطار "; language: "ar"; }
span code { content: "GSL 42"; language: "en"; fill: #a63c25; font-weight: 700; }
span destination { content: " إلى دبي"; language: "ar"; }
```

The first strong character sets the default rotation. Left-to-right phrases rotate 90 degrees clockwise and right-to-left phrases rotate 90 degrees counterclockwise. Text without a strong character defaults to clockwise. Keep the frame direction automatic.

- In a phrase spanning multiple styles, all fragments share the phrase rotation. A span’s explicit `direction` isolates its contents for bidirectional layout. The horizontal compositor preserves contextual shaping across style boundaries, including color changes inside an Arabic word. The PDF structure follows source order and retains language and direction per fragment.
- For a single phrase span or an individual word in mixed or sideways orientation, `direction: rtl` or `direction: ltr` on the span overrides automatic rotation. See [Greetings](../examples/adaptive/greetings.gsl) for Arabic and Hebrew with vowel marks.

These controls apply to `vertical-rl` and `vertical-lr`. Each word or phrase is measured and centered in a slot rounded up to the next half em. It moves as a unit across columns, frames and pages. If a word or phrase cannot fit anywhere, shorten it, enlarge the frame or use a hard line break or switch to word-level orientation. The resulting GIR uses rotated text boxes. Tagged PDF keeps text in source order with its original spelling and language.

### Wrapping CJK text around artwork

Use `wrap-around` on the first frame to keep upright text and ruby clear of a sibling rectangle, circle, ellipse, image or closed path. Use an unrotated frame and shape. The shape can appear later in the source. The [Waves example](../examples/adaptive/waves.gsl) places a curved path above the first columns.

```gsl
text story {
  at: 12mm 12mm; size: 86mm 86mm;
  font-family: "Noto Sans CJK JP"; font-size: 7mm;
  language: "ja"; writing-mode: vertical-rl;
  wrap-around: sun; wrap-gap: 3mm;
  span shore { content: "海辺"; ruby: "うみべ"; }
  span dawn { content: "の町に朝が来た。"; }
}
circle sun { at: 88mm 24mm; radius: 10mm; fill: #c14627; }
```

The composer measures the full line or column including its ruby lane, applies the nonnegative gap and chooses the longest continuous clear interval. Alignment uses that interval. A blocked column or one too short for the next group is skipped. Skipped columns do not count toward widow and orphan limits. The exclusion applies only on the first frame. Linked frames and generated continuation pages use their full dimensions.

In Studio, choose **Wrap around** in the story settings and edit **wrap-gap**. Both compilers approximate curves with short line segments, so positions near curved boundaries can differ slightly.

### Continuing CJK stories

A vertical story or horizontal ruby frame can use the same **Text flow** options as other styled stories. Set the writing mode, language, alignment and typography on the first frame.

- Choose **Linked** and set `next-frame` to an empty, fixed-size text frame. The [River example](../examples/adaptive/river.gsl) moves from one narrow column on the first page to a wider frame on the second. The composer recalculates the available line length and number of lines at each destination. An indivisible ruby group can skip a short frame. The compiler reports overflow if the final frame cannot hold the rest of the story.
- Choose **Automatic** or set `paginate: true` on a named top-level frame. Each generated page repeats the original frame dimensions and position. For example, in [Ruby](../examples/adaptive/ruby.gsl), use `size: 102mm 16mm; paginate: true;` to put each line on its own page. If one group cannot fit on an empty page, compilation stops with a diagnostic.

Choose one flow option per story. Both keep base and reading together and preserve their logical order in tagged PDF.

Set `orphans` and `widows` on a paginating frame or each outgoing link. Both accept positive integers and default to 1. In vertical writing, one line is one vertical column. In horizontal ruby, the annotation above a line does not add another line.

- `orphans` sets the minimum lines of a split paragraph to leave in the current frame. `widows` sets the minimum lines to carry forward. As in other linked stories, count both at the outgoing frame’s line length. The receiving frame can rewrap them. A ruby or punctuation group too large for the outgoing line counts as one future line.
- A forced line break (U+2028) stays in the paragraph. A newline or paragraph separator (U+2029) starts a new paragraph. Whole paragraphs can be shorter than either minimum.
- The composer moves the split earlier or moves the paragraph intact. If no text can advance on an empty automatic page, compilation reports an error.

The [Harvest example](../examples/adaptive/harvest.gsl) has room for three vertical columns on a page. With `orphans: 2; widows: 2;` it places two columns on each page. In Studio, set **widows** to 1 to see three columns on the first page and one on the second.

### Kerning, optical margins and kashida

The [Margins example](../examples/adaptive/margins.gsl) combines hanging punctuation in an English title with a justified Arabic story. In native Studio, choose **More options** on a text frame. **Edit span** also exposes pair kerning.

- `font-kerning: auto;` leaves the font and `font-features` in control. Set `normal` to enable the OpenType `kern` feature or `none` to disable it. These settings replace any explicit `kern` value and preserve other features. The resulting feature list controls measurement and drawing. A span can override its frame. The selected font determines which pairs have adjustments.
- `optical-margin: auto;` shifts punctuation at the visual edges of a line after wrapping. Selected quotation marks, brackets, dashes and punctuation can hang by half their measured advance, capped at 0.35 em and half the fragment width. A justified line distributes the extra space between words. The default is `none`. Leave clearance outside the text frame. Optical margins require a fixed width without a shape exclusion.
- `text-justify: kashida;` requires `text-align: justify;`. On wrapped lines with word spaces, the composer tries one tatweel per eligible Arabic word in logical order. It prefers a join after س, ش, ص or ض and otherwise tries the last suitable join. It measures the reshaped word and accepts the change only when the glyphs exist and the extra width fits. Remaining space goes between words. Final lines, forced breaks and single words stay unchanged. The default is `inter-word`.

Kashida is an opt-in approximation for basic Arabic letters. It skips lam-alef joins, words containing join controls or existing tatweel, and fragments that share shaping context across styles. Combining marks stay with their base letter. The visual form appears in GIR `wrapped_lines`. Authored text, SVG accessibility labels and tagged PDF reading text retain the original spelling.

### Variable fonts

Install a variable font visible to the system font manager and restart Studio. The [Axes example](../examples/adaptive/axes.gsl) uses Roboto Flex with DejaVu Sans as a static fallback. In **More options** for a text frame or **Edit span** for a styled run, enter coordinates in **Font axes** and choose **Optical sizing**. Leave a span field blank to inherit the frame setting.

```gsl
text headline {
  size: 140mm 26mm; font-family: "Roboto Flex"; font-size: 28pt;
  font-optical-sizing: auto;
  font-variations: "wdth=85,wght=620";
  content: "The tidal garden";
}
```

- Use a quoted comma-separated list of up to 32 unique, case-sensitive, four-character ASCII alphanumeric tags and finite numeric coordinates. Values use the font's design units. For example, `wdth` controls width, `wght` controls weight and `slnt` controls slant in fonts that provide these axes. The engine rejects absolute values above 65536.
- With `font-optical-sizing: auto;`, the `opsz` coordinate follows the actual type size in points. The default `none` leaves optical sizing to the font's default instance. An explicit `opsz` wins over automatic sizing. When variations are active, `wght` defaults to the current font weight.
- Spans inherit the frame settings. A local axis list replaces the full inherited list. Unsupported axes have no effect on a static face or a fallback font that lacks them. Use a font family with a variable face to see changes. GSL does not bundle Roboto Flex.
- The native and Python engines use the coordinates for line measurement and glyph outlines. GIR preserves the axis list and optical sizing. WebAssembly has no system font database and passes the coordinates to the SVG viewer, so its approximate line breaks may differ.
- To run the optional metric and outline regression with Roboto Flex installed, use `GSL_ROBOTO_FLEX=1 python -m unittest discover -s tests -p native_interop.py -k variable_font`.

### Bidirectional typography

Write text in logical Unicode order. For example, [Bidi](../examples/adaptive/bidi.gsl) mixes Arabic and Hebrew with Latin flight numbers and times.

```gsl
text gate {
  at: 12mm 20mm; size: 132mm 15mm;
  language: "he"; direction: auto; text-align: start;
  font-family: "DejaVu Sans";
  content: "טיסה GSL 204 יוצאת משער 12 בשעה 09:30.";
}
```

- Use `direction: rtl;`, `direction: ltr;` or the default `auto`. Automatic alignment uses the first strong character outside isolated runs. Ordinary frames choose a starting side for the frame. Fixed paragraph composition resolves each newline-delimited paragraph separately. Set the direction explicitly for neutral or number-only text.
- In 0.8, `text-align: start;` is the default and aligns RTL text to the right. `end` uses the opposite side. `left`, `right` and `center` keep physical positions. First-line indentation moves inward from the starting edge. Balanced RTL columns fill from the right.
- Justification positions whitespace-delimited words in visual order while preserving logical source and reading order. For complex nested embeddings or isolates spanning several words, prefer a whole shaped line with `start` alignment. Inspect wrapping with the intended fonts.
- Native Studio exposes direction, language and paragraph alignment under **More options**. The language tag controls pronunciation and dictionary selection independently of the base direction. Leave hyphenation on manual for Arabic and Hebrew.

### Inline styling

Use named spans in a left-to-right or right-to-left frame to change weight, colour, font family, size, decoration, language, direction or OpenType features. Write the content in logical reading order, including spaces. A styled frame with `direction: auto;` resolves its starting side from the first strong character of each paragraph. An explicit frame direction applies to all paragraphs. A span with an explicit direction isolates its words for visual placement. Use this for a Latin product code within an Arabic sentence.

```gsl
text flight {
  size: 125mm 24mm; language: "ar"; direction: rtl;
  font-family: "DejaVu Sans"; font-size: 15pt;
  span lead { content: "رحلة "; }
  span code { content: "GSL 204"; direction: ltr; language: "en"; font-weight: 700; }
  span destination { content: " إلى القاهرة"; }
}
```

In native Studio open [Inline](../examples/adaptive/inline.gsl) and use **Edit span** to change an individual span’s language, direction, font family, weight or OpenType features. Clear the weight to inherit it from the frame. A blank language inherits the frame language. Python also passes the effective language to Pango for language-specific shaping. Font coverage and feature support depend on the selected font.

The engines align mixed sizes on a shared baseline. They find line breaks across the full span sequence, including opportunities between Japanese characters. Nonbreaking spaces (U+00A0), narrow nonbreaking spaces (U+202F) and figure spaces (U+2007) keep a unit together. A style or direction change alone does not allow wrapping. Justification expands interword gaps on soft-wrapped lines. The final line and lines ending in an explicit break use start alignment. Styled frames recognise LF, CR, CRLF, next line (U+0085), line separator (U+2028) and paragraph separator (U+2029). A CRLF pair counts as one break. U+2028 continues the same paragraph on the next line. The other explicit breaks start a new paragraph. Soft wraps retain the paragraph direction.

Try [Accents](../examples/adaptive/accents.gsl) for a vowel mark near a cursive join and three languages on a shared baseline grid. In styled frames, `first-line-indent` reserves space on the starting side of each paragraph before wrapping. An RTL paragraph indents from the right. Set `hanging-indent` to inset soft wraps and U+2028 continuation lines from the paragraph’s starting edge. The default is zero. Each indent must be nonnegative and smaller than the available column width. The two settings apply independently. The optional `baseline-grid` must fit the largest font size in the frame, including the frame default. A `paragraph-gap` rounds up to a whole grid step when the grid is active.

Open [Context](../examples/adaptive/context.gsl) to see Arabic joining across three spans, a Latin ligature crossing a colour boundary and Japanese punctuation at a line break. A grapheme split across spans takes its first character’s style. For a word split across styles, each fragment is shaped with its neighbours in the same direction, family, weight and size and painted within its own horizontal slice. GIR stores the shared text, offset and width in `shape_context`. Each PDF span’s replacement text contains only its logical contribution, including any associated whitespace.

[Faces](../examples/adaptive/faces.gsl) changes weight and family inside the Arabic word مرحبا. Each font shapes its own letters. When the Unicode joining types on both sides permit a connection, the engines add a zero-width joiner to the shaping context on each side. Transparent marks preserve the connection and an explicit non-joiner blocks it. These added joiners stay out of the PDF reading text. Latin ligatures can form within a font run and stop at a font change. Open [Crossings](../examples/adaptive/crossings.gsl) in native Studio to inspect the joins between DejaVu Sans, Noto Naskh Arabic and DejaVu Sans Mono. The Rust and Python engines sample ink at 0.006, 0.012 and 0.024 em inside each advance edge. They use the nonzero winding rule to distinguish overlapping contours from holes. A candidate near the baseline must continue from the middle sample into a neighbouring sample. The composer compares candidate pairs across the join using their vertical separation, stroke thickness and continuity across the samples. It aligns the centres when one pair wins by more than 0.02 em or only one pair is possible. The [Guide example](../examples/adaptive/guide.gsl) uses the loop in نهار to demonstrate this across two fonts. It keeps the original advance widths and limits the shift to 0.16 em. If an outline is unavailable, two pairs score too closely or the correction exceeds this limit, the composer keeps the normal baseline. Inspect the result with the intended fonts. Stroke thickness and terminal shapes can still differ.

 WebAssembly without a font database estimates advances. Each shared context is limited to 8,192 UTF-8 bytes and the sum across fragments to 4,000,000 bytes per frame.

This heading styles two complete words.

```gsl
text heading {
  width: 85mm;
  height: auto;
  font-family: "DejaVu Sans";
  span lead { content: "New "; }
  span accent { content: "editions"; fill: #19786b; font-weight: 700; font-features: "kern=1,liga=1"; }
}
```

Use `next-frame` to pass remaining plain or styled text into another named empty text frame, even on another page. Each nonterminal frame requires a positive width and enough fixed height for at least one line. The final frame can use automatic height or its own overflow policy. Cycles, duplicate incoming links and nonempty targets are errors.

```gsl
page first {
  text intro {
    size: 40mm 12mm;
    content: "Start the story in a narrow column and continue across the page turn.";
    next-frame: continuation;
  }
}
page second {
  text continuation { width: 50mm; height: auto; }
}
```

Open [Thread](../examples/adaptive/thread.gsl) in Studio to follow an Arabic and English story from two columns into a narrow frame and then a wider frame on the second page. Put the spans and paragraph settings on the first frame. In Story settings, select Linked and choose the next empty text frame. A styled first frame can have multiple columns. Subsequent frames take a single column each and supply their own position, width, height and overflow policy. Place the frames in reading order or set explicit reading positions within each page for tagged output.

The composer measures styled words once, then wraps them to each available width. A word split across spans stays together. Each paragraph keeps its starting direction, language tags, baseline grid and indents when it crosses a frame boundary. A continuation line uses the hanging indent. The story fills columns before advancing to the next linked frame. An automatic final height follows the remaining measured lines. Use either `paginate` or `next-frame` for a story.

Set `orphans: 2;` and `widows: 2;` on a frame with `next-frame` to keep at least two lines on either side of a paragraph split. Both properties accept positive integers and default to 1. Each explicit newline starts a paragraph. The composer moves the break earlier or passes the entire paragraph to the next frame if both minima cannot fit. It counts lines at the current frame width. A continuation with different metrics can rewrap those lines. Set the properties on each outgoing link where needed.

**Automatic pagination.** Add `paginate: true;` to one named, top-level plain or styled text frame per source page. Give it a fixed width and height that fit at least one line. The compiler inserts continuation pages immediately after that page, before the next authored page. Each continuation keeps the original page geometry, the story layer and the frame's position and typography. Other artwork stays on the first page. Generated page, explicit layer and frame IDs use suffixes `__p2`, `__p3` and so on. Keep these IDs available. The original source remains unchanged.

The same widow and orphan minima apply at each automatic break. A frame that cannot advance the story under those constraints raises an error. A paginated styled story fills each column to the available height before advancing to the next column or page. This includes the last page, which can have empty columns. The first paragraph sets the column order for the entire story. A paragraph continuing on a new page retains its direction and hanging indent. Page numbers repeat on continuation pages. Use a single column for plain automatic pagination and plain linked stories. The [pagination example](../examples/adaptive/paginate.gsl) demonstrates a cover rule and a continuing story.

For balanced columns within one frame use `columns: 3; column-gap: 4mm;` and specify a width. GSL 0.8 distributes measured lines across columns. Earlier documents retain the legacy word-count split. Styled frames support one to eight columns with a default gap of 4mm. The first paragraph determines column order. An RTL story begins on the right, even when later paragraphs switch to LTR. Each paragraph keeps its own alignment. The composer uses the tallest run on each line or the specified baseline grid, then finds the smallest column height that fits the story. A paragraph at the top of a column has no leading gap. In styled multi-column frames, `orphans` and `widows` set the minimum number of lines before and after a paragraph split. A short paragraph can move intact, leaving an unused column. Set `overflow: error;` to reject a result taller than the fixed frame.

Open [Columns](../examples/adaptive/columns.gsl) in Studio and select the programme frame to edit column count and spacing in Story settings. Its Arabic and English paragraphs stay in source order in GIR and tagged PDF. Change the frame size to `128mm 18mm` and choose Automatic text flow to see each language fill two columns on its own page.

Open [Dictionaries](../examples/adaptive/dictionaries.gsl) in Studio to inspect a word split across two colours, French and Spanish dictionary breaks and an English soft hyphen. Set `hyphens: auto;` on the frame or a span. A blank Hyphenation setting in the span editor inherits the frame setting. Use `hyphens: manual;` for individual spans without dictionary support.

The span containing the first character of a whitespace-delimited word selects the language and hyphenation mode for the whole word. A soft hyphen (U+00AD) anywhere in the word replaces the dictionary suggestions. The composer checks grapheme boundaries and accounts for the visible hyphen when choosing a break. It reshapes with only the selected breaks, preserving unbroken contextual forms. This works in single frames, columns, linked stories and automatic pagination. A generated line-end hyphen has `discretionary_hyphen: true` on its GIR fragment. The visual content includes the hyphen and the logical `reading_text` and tagged PDF replacement text omit it. Authored literal hyphens remain in the reading text.

For an example of styled spans following a curved outline, see [Harbour](../examples/adaptive/harbour.gsl). The compiler emits positioned text nodes for styled runs and columns, so edit the original source to change the story.

### Contents and page references

The Rust and Python compilers resolve publishing fields after automatic pagination, before final text measurement. Page numbers start at 1 and include every generated page. The [Contents example](../examples/adaptive/contents.gsl) shows the result. In a native variable-data job each record has its own page sequence.

```gsl
text chapter_title { content: "First light"; heading-level: 1; }
text entries { width: 100mm; height: auto; toc: true; }
text footer { size: 80mm 8mm; page-number: both; }
text pointer { size: 80mm 8mm; content: "See page "; page-ref: chapter_title; }
```

- `heading-level` accepts integers 1 through 6 on nonempty plain text. The contents list follows document order. Each deeper level adds two spaces of indentation.
- `toc: true` generates one line per heading with its final page number. Use an empty frame with enough room or automatic height. A long entry may wrap.
- For multi-page contents, use `toc: true; paginate: true;` in one named top-level text frame with a fixed size. The compiler keeps each entry together, repeats page numbering and recalculates destinations as pages are inserted. An entry taller than the frame causes an error. Only one contents frame per document may paginate.
- `page-number` accepts `current`, `total` or `both` (for example, `3 / 4`). A top-level numbering frame repeats on the automatic continuation pages of its source page. Add a numbering frame to each authored page that needs one, directly or through a master. The legacy `{{page_number}}` placeholder still uses the authored page index.
- `page-ref` takes a page or object identifier. Forward references work. Unknown targets fail compilation. Both numbering and references append the number to any existing text, including any space at the end of the prefix.

Except for span footnotes, use one publishing field per plain text frame. Keep these frames separate from spans, columns, linked frames and the paginating story. The compiler emits resolved text and navigation data into GIR.

### Running headers and title references

The [Chapters example](../examples/adaptive/chapters.gsl) shows a header that follows a story onto a new page and a forward link that follows a heading when it moves.

```gsl
text header { at: 10mm 7mm; size: 100mm 7mm; running-heading: 1; }
text chapter { at: 10mm 19mm; size: 100mm 12mm; heading-level: 1; content: "North shore"; }
text jump { at: 10mm 45mm; size: 100mm 10mm; content: "Read "; title-ref: chapter; }
```

- `running-heading` accepts a level from 1 to 6. The compiler processes all headings on the page in document order before filling the header. The last heading at each level remains active on later pages until a heading at that level or a higher rank replaces it. A new level 1 heading clears levels 2 through 6. If the requested level has no active title, only the authored prefix appears.
- Top-level running headers repeat automatically on continuation pages, like page numbers. Add a header to each authored page that needs one or use a master.
- `title-ref` appends the named heading’s title, with whitespace collapsed, to any supplied prefix. It creates an internal link in interactive PDFs. Forward references work. The target must be a heading. Use a separate frame for `page-ref` or `href`.

## Notes and PDF links

The [Reader example](../examples/adaptive/reader.gsl) combines both kinds of notes with a two-page contents list.

```gsl
text reading { at: 10mm 10mm; size: 90mm 12mm; content: "Water level"; footnote: "Measured at the pier."; }
text summary { at: 10mm 25mm; size: 90mm 12mm; content: "Seasonal trend"; endnote: "Based on the annual log."; }
text back { at: 10mm 40mm; size: 90mm 10mm; content: "Return to water level"; href: "#reading"; }
text web { at: 10mm 55mm; size: 90mm 10mm; content: "Project"; href: "https://github.com/pastemedia/gsl-lang"; }
text below { at: 10mm 75mm; size: 90mm 12mm; footnotes: true; }
text notes { at: 10mm 90mm; size: 90mm 12mm; endnotes: true; }
```

Each quoted note appends a marker like `[1]` to the end of the source text frame. Footnotes restart at 1 on each page. Endnotes count across the document. Place one empty top-level footnotes frame on each page that needs one and one empty top-level endnotes frame anywhere in the document if it has endnotes. These frames control placement and typography. Endnotes support `paginate: true;`. Missing or duplicate collection frames are errors.

### Footnotes in styled stories

A nonempty span can carry one quoted footnote. The composer inserts a nonbreaking space and the marker before trailing whitespace or paragraph breaks.

```gsl
text log {
  at: 10mm 10mm; size: 90mm 40mm; paginate: true;
  span tide { language: "fr"; content: "Marée basse"; footnote: "Mesure à la jetée nord."; }
}
text below { at: 10mm 55mm; size: 90mm 20mm; footnotes: true; overflow: error; }
```

The page containing the final fragment gets the note. Plain frames and spans share a numbering sequence in source order on that page. Linked stories need a collector on each authored page that receives a marker. Automatically generated pages with markers reuse the original page’s collector. Reserve space for it in the layout. The story does not shrink to make room for notes. Use `overflow: error;` to catch an undersized collector.

When a number changes, both compilers recompose the story so marker widths count toward line breaks. They report an error if numbering still changes after eight passes. Endnotes and citations remain plain text frame fields.

In Studio, open [Fieldnotes](../examples/adaptive/fieldnotes.gsl), select **story / ebb** in the span editor and change **Footnote**. Clear the field to remove the note.

Ordinary native PDF export creates nested bookmarks from heading levels and clickable destinations for contents entries and page references. Use a quoted `href` for an HTTP or HTTPS URL or a page or object ID prefixed with `#`. Internal links open the containing page. Give linked text a positive width and height. The whole frame is clickable, except that contents entries link by line. A single-page export omits destinations outside the selection. Batch links stay inside each record.

For an `href` link, use `link-description: "Library information and seasonal opening hours";` to set the tagged PDF annotation’s `/Contents`. The visible label, its reading text and the destination stay unchanged. Without this property, the annotation uses the visible label. Give the link a meaningful visible label as well, since readers differ in how they present annotations. PDF/UA export rejects descriptions made entirely of invisible characters or containing unmatched direction controls.

Python uses `gsl export --format pdf --interactive` or `GSLProject.export_pdf(path, interactive=True)` for these links. This mode omits PDF/X metadata and cannot be combined with PDF/X validation. Print PDFs retain the printed references. PDF/X and imposed sheets omit clickable annotations.

## Shared artwork styles

The [Styles example](../examples/adaptive/styles.gsl) shares typography and colors across named objects. Put rules after `@version 0.8;` before the document or directly inside its body. A type selector like `text` sets defaults. A class like `.title` takes priority over the type. An ID like `#chapter` overrides both. Later declarations win at equal specificity. Properties written directly on an object win over every rule.

Use `class: "title accent";` to apply several classes. Their order in the string has no effect on priority. Direct property edits create local overrides. You can still enter space-separated class names on a text frame under **More options → Style classes**.

#### Shared styles in native Studio

Open **Styles** in the template list, select **caption** and click **Styles** in the object toolbar. Expand **Current sources for caption** to see which declarations supply its supported properties. The caption’s local fill wins over the `.accent` rule. Choose **Apply class**, select **accent**, then choose **Clear matching overrides** to use the shared colour. Undo restores the original declaration.

- **Apply class** adds the class to each selected object. **Keep overrides** is the default. Clearing overrides removes only supported local properties declared by that class. ID rules and later class rules can still take priority.
- **Remove class** detaches the named class while preserving other class names and local properties.
- **New class** takes its starting values from the first selected object in source order. Adjust the values and enter a name without a leading dot. Studio appends the rule inside the document and assigns it to all selected objects in one undo step. With no selection, it creates the rule alone.
- **Edit rule** changes a type, class or ID rule across the document, including its effect on locked objects. The selector list identifies each rule by source line and order. Try changing the second `.title` rule. The book title uses its size, while the chapter keeps the size from `#chapter`. Clear an editable field to remove its declaration.

The panel supports RGB hex fill and stroke, stroke width in millimetres, opacity, font family, point size, weight, line height, tracking in points, alignment, language and direction. Its sample previews the selected rule in the browser. The compiled canvas shows the result of the full cascade. Expressions, duplicate declarations within one rule and unsupported values remain in source. Assigning a class requires unlocked authored artwork. Open the default variant at time zero to edit styles.

Rust applies these rules to artwork, including nested objects. Use explicit declarations for document, page and layer properties. The selectors are single names. Compound CSS selectors and rich text spans are outside this syntax.

## Paragraph composition and shape wrapping

Set `text-wrap: balance;` on a fixed text frame to distribute words more evenly across lines. In [Balance](../examples/adaptive/balance.gsl), the Arabic frame uses plain content and the English frame combines two styled spans. Select **More options → Line wrapping** in Studio. The default `normal` keeps the existing wrapping behavior.

Both engines use the styled composer for balanced text. The composer measures shaped fragments and compares legal Unicode line breaks. It minimizes the number of lines first, then the sum of squared unused widths including the final line. A discretionary hyphen adds a penalty equal to the square of one fifth of the column width. Mandatory breaks remain in place. Reading text retains logical order and omits discretionary hyphens.

Apply balancing to the source frame of a story. Equal-width columns, pagination and linked frames of the same column width are supported. Use normal wrapping for automatic height, shape exclusions, generated fields or linked frames of varying widths. Each balancing pass considers up to two million candidate lines and reports an error if that budget is exceeded.

Open [Spreads](../examples/adaptive/spreads.gsl) in native Studio. Select the story on the second page and choose **More options**. Rust and Python resolve sibling artwork before wrapping plain and styled text. In [Harbour](../examples/adaptive/harbour.gsl), select **story** and change **wrap-gap** to see the first column follow the sails.

```gsl
circle pool { at: 85mm 48mm; radius: 15mm; fill: #125c54; }
text story {
  at: 10mm 30mm; size: 100mm 60mm; font-size: 11pt;
  baseline-grid: 6mm; first-line-indent: 4mm; paragraph-gap: 5mm;
  text-align: justify; wrap-around: pool; wrap-gap: 3mm;
  content: "The first islands of mud appear as the tide falls.
Small birds trace the changing edge of the water.";
}
```

- The baseline grid starts in the frame. The step must fit at least one em. Paragraph gaps round up to a whole grid step. Without a grid, line spacing comes from `line-height`.
- Each newline starts a paragraph. The first-line indent applies to each paragraph. Set `hanging-indent: 6mm;` to inset later lines 6 mm from the left for LTR text or from the right for RTL text. Justification distributes spare width across word spaces except on the last line or a single-word line. Use a Unicode soft hyphen (U+00AD) inside a word to permit a break. A visible hyphen appears only at a chosen break. These controls use whitespace-delimited words.
- Set `hyphens: auto; language: "fr-CA";` on a fixed text frame to choose offline hyphenation patterns. Both compilers include US and British English (`en-US`, `en-GB`), Spanish (`es`), French (`fr`), Italian (`it`), Hindi (`hi`) and Bengali (`bn`). Regional tags use the primary language, with British patterns for `en-GB` and US patterns for other English tags. Omitting the language selects US patterns. The exporter's document language does not affect layout.
- Automatic mode considers words of up to 128 Unicode characters, keeps surrounding punctuation, and leaves at least two characters on each side of a break (three on the right for English). Author-supplied soft hyphens override dictionary suggestions within that word. GIR reading text omits discretionary marks. For other languages use the default `hyphens: manual;` and supply soft hyphens where appropriate. Automatic mode reports an error if the dictionary is unavailable. Choose a font that covers the script.
- A quoted text `language` sets the tagged PDF element’s `/Lang` even in manual mode. Without a local tag the text inherits the document language. See [Languages](../examples/adaptive/languages.gsl) for a multilingual page.
- Reference one unrotated sibling circle, ellipse, rectangle, path or image by ID. The compiler tests the full line band against the shape plus `wrap-gap`, chooses the wider side and skips obstructed lines. Images use their rectangular bounds. A blocked line advances by one line step. A fixed wrap frame with no space left for the story needs another column, a continuation or more height.
- A path uses its local SVG `d` outline translated by `at`. Curves and arcs are flattened. Open subpaths close implicitly. The outer intersections of each contour reserve a horizontal interval for the entire line band. The widest remaining interval wins, with ties going left. Text can occupy the gap between separate contours. Holes inside a contour stay empty. Allow extra clearance for a thick stroke. See [Shore](../examples/adaptive/shore.gsl).
- Use an unrotated fixed frame for wrapping. In styled stories each line uses the baseline grid or the tallest run. If a taller span enters the line, the composer checks the wider vertical band before placing the text. A blocked line keeps its paragraph direction and indent for the next available space.
- Styled columns with an exclusion fill to the frame height in reading order. Each column tests the shape in its own coordinates. The frame can use `next-frame` or `paginate: true`. The exclusion applies only to the initial frame. Text in the next frame or generated page uses the available width there. Plain shape wrapping requires a single unlinked, unpaginated column. Use separate frames for generated navigation fields. The compiler emits a group with positioned runs and preserves the reading text in GIR. Font metrics can differ slightly between platforms.

## Facing pages

Set `binding-offset: 3mm;` on the document to move artwork away from the spine. After pagination, page 1 shifts right, page 2 left and so on. Leave enough room at the outside edge. Trim and bleed boxes keep their original dimensions.

The Python CLI accepts `--facing` and the SDK accepts `facing=True` for PDF, SVG and EPUB. In PDF this requests a two-page view with a right-hand cover. Viewers can override that preference. The native Rust PDF exporter sets the same preference on a full document with `binding-offset`. In fixed-layout EPUB the spine specifies right and left pages. SVG produces a side-by-side proof of the pair containing the zero-based `--page` index. The cover and a final unpaired page remain single. Print imposition is a separate operation.

## Tagged PDF

Both CLIs accept GSL source and GIR. The Rust renderer writes each semantic object as a marked artwork form and connects it to the structure tree and parent tree. It uses embedded text for ordinary runs and preserves reading text for shaped artwork. The Python SDK provides `project.export_pdf("book.pdf", tagged=True, language="en")`.

```sh
gsl-cli pdf book.gsl --tagged --language en --title "Field notes" --out book.pdf
python3 -m gsl export book.gsl --format pdf --tagged --language en --out book.pdf
```

Tagged export requires a document language. Native tagged export handles the full reader document, omits production plates and rejects page selection, crop marks, color conversion, proofing and PDF/X validation. Use normal blending at full opacity on groups and layers. Put transparency on individual objects. For legacy tables use the original source so the Rust compiler can expand the cells.

By default the structure tree follows paint order. Set `reading-order: 1;` through `reading-order: 1000000;` to order tagged objects on a page. Explicit positions come first in ascending order, followed by unranked content in paint order. Equal positions keep paint order in draft exports. A composed paragraph or table is one item. Changing positions preserves artwork, layer stacking, and the mapping between tags and painted content.

In native Studio, choose **Reading order** to highlight an authored item on the canvas. Move it earlier or later with the buttons or Alt + Up/Down, then choose **Apply**. **Use source order** removes the explicit positions from the listed objects. Unlock affected objects before saving changes. Generated content without a corresponding source block is outside the editor.

Use `heading-level` for headings, and supply a meaningful `alt` string for each informative graphic. Images and machine-readable codes require an explicit description or `alt: "";` to mark them decorative. Shapes without descriptions and crop marks are artifacts. The document includes page sections, paragraphs, headings, linked annotations, figures, table rows and cells with header scope and span attributes. The title defaults to the document ID.

Tagged exports preserve logical Unicode in `/ActualText` and assign horizontal `/WritingMode` attributes to text elements. A composed paragraph or balanced column group shares one reading item. For outlined text, an embedded space anchors the logical replacement text for extractors such as Poppler. Selection can operate at frame granularity. Extraction depends on reader support for `/ActualText`. For an RTL document language, such as `--language ar`, viewer preferences request right-to-left page progression and facing views put the cover on the left. An explicit script subtag takes precedence, so `ar-Latn` requests left-to-right progression. These preferences do not reverse the page array.

A styled frame occupies one reading position. GIR records its `inline_direction` and retains the positioned text children in source order. The first fragment of each nonempty paragraph carries `paragraph_direction`. Tagged PDFs use a separate `/P` with its own writing mode for each of these paragraphs and a `/Span` for each rendered fragment. The paragraphs share their frame’s reading position. When the frame has no language and every span in a paragraph shares a language, the exporter also writes it on the paragraph as `/Lang`. Mixed-language paragraphs retain their individual span tags. Each fragment retains its effective language, writing mode and replacement text including authored whitespace. Text extraction software that uses painted coordinates can report different spacing or order. Inspect the structure tree in a tag-aware reader.

### Visual accessibility review

Choose **Accessibility** in native Studio to review the active page. Select a finding to inspect the object. Checks include duplicate reading positions, heading gaps, missing descriptions, missing glyphs, blank header cells, unbalanced bidi controls and local language hints. Use **Reading order** to edit logical positions.

Use **Fix** beside a finding to set a language, supply an alternative description, explicitly mark a decorative image, edit table headers or reopen reading order. Studio flags possible language mismatches for Arabic, Hebrew, Devanagari, Bengali, Cyrillic and Greek scripts. The finding is a review prompt. Confirm the actual language before editing the tag. Studio offers a description editor for bare URLs and common generic English link labels such as “Read more”. Use **More options** on linked text to change or clear the description. Studio also offers fixes for skipped heading levels, blank literal labels and missing glyphs. Studio flags paragraphs containing only invisible characters, including variation selectors. Use **Fix** to supply visible text in a matching literal span. The edit preserves neighbouring paragraphs in the same span. The alternative text dialog offers a description with unmatched direction controls removed. For literal text it can remove unmatched direction controls while preserving balanced pairs across spans. Low-contrast text and individual spans can take a suggested black or white fill, or a colour you choose. Apply recompiles the source and refreshes the findings. Locked objects must be unlocked before editing.

For simple opaque RGB text over white paper or a solid rectangular fill, Studio estimates relative luminance contrast. It flags ratios below 4.5∶1 for ordinary text or 3∶1 for text of at least 18 pt or bold text of at least 14 pt. Complex backgrounds and uncertain geometry need manual review. The estimate covers top-level text frames and does not model overprinting, colour profiles or every compositing effect. Findings guide editing and do not certify WCAG or PDF/UA compliance.

### Validated PDF/UA-1 export

Strict export checks the logical order before invoking veraPDF. It rejects duplicate positions on a page, empty headings, a first heading below H1, skipped heading levels across the document, blank link labels or table headers, reported missing glyphs and documents without readable text or described figures. Strict export also rejects undetermined language tags (`und`) and unmatched Unicode bidi embedding or isolate controls. Close each control in its own paragraph. The document title also needs balanced controls. Each tagged inline paragraph must contain readable text, even if another paragraph on the page is readable. Whitespace, format controls, Unicode default ignorable characters and blank braille cells alone do not count as a readable label or description. Inline replacement text must match its fragment apart from surrounding whitespace. These are GSL authoring checks. A human reviewer still needs to judge whether the order and descriptions convey the intended meaning.

Use `--pdf-ua` in place of `--tagged` to add the PDF/UA-1 XMP identifier and require a successful veraPDF result. The exporter runs `verapdf -f ua1 --format text` against a temporary PDF. Supply the executable with `--ua-validator` if it is outside PATH. The equivalent Python SDK arguments are `pdf_ua=True, language="en", ua_validator="/path/to/verapdf"`. A missing validator, failed report, unexpected output or modified candidate prevents replacement of the destination. Plain `--tagged` works without a validator and omits the PDF/UA claim.

To run the integration check, set `GSL_VERAPDF` to the veraPDF CLI path and run `python3 -m unittest discover -s tests -p native_interop.py -k pdf_ua`. The checked examples use veraPDF 1.30.4. Inspect the structure and verify reading order, descriptions, contrast and keyboard navigation in the target reader. Machine checks alone cannot certify full PDF/UA conformance.

## Tables with repeated headers

Open [Table](../examples/adaptive/table.gsl) in Rust Studio or choose **+ Artwork → table**. Use **More options** to edit the rows and the number of body rows per page.

A named top-level `table` with `rows-per-page: 3;` reserves four equal-height rows in its frame. The first row of `rows` is a header. Each continuation repeats it and adds up to three body rows. A partial final page retains the same row height. Alternating row colors continue across page breaks. Page numbers and running headers follow the expanded page count.

Use one line per row and separate cells with `|`. Supply at least one body row and the same number of cells in every row. Columns have equal width. Allow room for padding and text. Long text clips within the cell. Rows cannot split across pages. Only one object per source page may generate continuations. The body limit is 1–10,000 per page and the expanded table may contain up to 50,000 cells including repeated headers.

Set `merge-cells: "1 2 1 2; 2 1 2 1";` to combine the second and third header cells, then combine the first column of the first two body rows. Each record gives the one-based row and column followed by the row and column spans. Count the header as row 1. Keep the text in the upper-left cell and leave covered cells empty, retaining their separators. The compiler rejects overlaps, out-of-bounds spans and merges across a header or page boundary. A merged header repeats on every continuation.

## Numbered chapters, indexes and bibliography

The [Reference example](../examples/adaptive/reference.gsl) shows a numbered field guide. Open **Reference** in Rust Studio or export it from the CLI.

- Add `number-headings: true;` to the document to number levels 1–6 in source order. Start at level 1 and avoid skipping levels. A new chapter resets its section counters. Contents, running headers, bookmarks and title references use the numbered titles.
- Add `index-term: "Curlew";` to a plain text frame. An empty text frame with `index-list: true;` lists terms in case-insensitive alphabetical order with distinct final page numbers. Spelling and case distinguish entries. The index must fit its frame or use automatic height. In Studio choose **More options** on text to set the term.
- Add an empty top-level `bibliography: true;` frame before using `cite: "Field notebook, 12 April.";` on a text frame. Enclose each source in one string. Matching trimmed strings reuse the same citation number. The bibliography lists sources in first-use order and supports automatic pagination. In Studio use **Field → Bibliography** and **Field → Citation**.

## Fixed-layout EPUB

The Python CLI and SDK can export a single document or combine multiple chapters. Each source compiles independently against its own assets. Printed page numbers, cross-references and note sequences stay local to each source. The EPUB navigation hierarchy follows the document IDs and headings. Page links point to the appropriate chapter in the combined book.

```sh
python3 -m gsl export examples/adaptive/chapters.gsl --format epub \
  --chapter examples/adaptive/reference.gsl --title "Coastal guide" --language en --out coast.epub
```

Use `project.export_epub("coast.epub", chapters=(other_project,), language="en")` in Python. Supply a language tag for readers and assistive technology. The default `und` means undetermined. A fixed `SOURCE_DATE_EPOCH` makes the package timestamp reproducible. The exporter stages the complete book before replacing the destination. It uses trim dimensions, inline SVG artwork and embedded images. The pages preserve their layout when zoomed. Text does not reflow, and shaped glyphs may be outlines. No accessibility certification is implied.

## Vector geometry and masks

Use `combine: union`, `intersection`, `difference` or `xor` on a group with two or more outlines. Operands are processed in source order. The group supplies paint and transform. Rectangles, ellipses, circles and paths are supported. Rotate the resulting group as a unit. A `mask` takes its first child as a vector clipping outline and applies it to all remaining children. Masks use hard edges. Bitmap luminance masks are outside this implementation.

```gsl
group washer {
  at: 30mm 30mm;
  combine: difference;
  fill: #19786b;
  circle outer { radius: 20mm; }
  circle hole { radius: 8mm; }
}
```

## Timeline and Studio

`tween(2mm, 40mm, 0, 2)` interpolates linearly from 2 to 40 mm over two seconds. Values hold at either end. Endpoints accept compatible lengths or matching numeric units. Use seconds without a unit for start and end. Sample a still at a specific time, or export a looping GIF.

```sh
gsl render examples/adaptive/motion.gsl --time 1 --out frame.png
gsl animate examples/adaptive/motion.gsl --duration 2 --fps 12 --out motion.gif
```

For native GIF export, run the following from the repository root.

```sh
cargo run --locked --manifest-path rust-core/Cargo.toml -p gsl-cli -- animate examples/adaptive/motion.gsl --duration 2 --fps 12 --ppi 96 --page stage --out motion.gif
```

Rust samples GSL 0.8 source starting at zero seconds, renders each frame through the native SVG renderer on white, and streams the frames to a temporary GIF. The default rate is 12 fps at 96 ppi. Use `--variant name` to select an artboard and `--page` with a page ID or zero-based index. The frame count is the duration in seconds multiplied by fps, rounded up. Frame delays use cumulative timestamps rounded to GIF centiseconds. Each pixel dimension must fit in 1–65,535. A failed render leaves any previous output in place.

In Python use `project.at_time(1).export_svg("frame.svg")` or `project.animate("motion.gif", 2, fps=12)`. The GIF writer requires a fixed canvas, 1–100 fps, at most 1200 frames and up to 100 million frame pixels in total. It stages the output before replacement.

### Rust Studio

From the repository root, start the local editor and open the loopback URL printed by the CLI.

```sh
cargo run --locked --manifest-path rust-core/Cargo.toml -p gsl-cli -- studio
# Load a project and resolve PNG/JPEG assets relative to its directory
cargo run --locked --manifest-path rust-core/Cargo.toml -p gsl-cli -- studio examples/adaptive/journal.gsl --port 8766
```

The default address is `http://127.0.0.1:8765`. Use `--port 0` for an available port. Stop the server with Ctrl+C. Rust Studio embeds the editor and sample templates in the CLI binary. With no input file, the templates and pasted source work without filesystem asset access.

- Choose **Poster** and select the `square` variant to see the grid reflow. Clear the variant to return to the base design.
- Choose **Motion** and press **Play**, pause or scrub the ten-second timeline. The gold band crosses the center at one second.
- On an authored page at time zero with no variant selected, choose **+ Text** or **+ Rectangle**. Studio inserts a centered frame in the page’s implicit layer and selects its new ID under **Layers**. Move or resize it to suit the design. Creation and subsequent edits have separate undo steps.
- Select a plain text frame, choose **Field**, enter the values and choose **Apply**. Use **Heading** with a title and a level from 1 to 6. **Running header** uses a level. **Page number** offers current, total or both. **Page reference** and **Title reference** suggest targets from the compiled document. Text in the frame becomes the prefix for generated numbers, titles and running headers.
- For **Table of contents**, **Footnote list** or **Endnote list**, use an empty frame. Create the list before attaching a **Footnote** or **Endnote** to another frame. Footnotes require a list on the same page. Endnotes use a single document list. Use source view for automatic pagination settings.
- Switch to **Plain text** to remove the field and keep the authored text. Clear **Link** to remove a hyperlink. A reference or table of contents supplies its own link, so clear any manual link when switching to those fields. Studio validates the whole document before accepting an edit. Remove dependent references before removing a heading, and remove notes before removing their list.
- Choose **Chapters** to try publishing and shape controls. Select **jump** to change its heading target. On page 2, select **header** to change its running level or **folio** to change the page-number format. Existing heading levels and page reference targets can also be edited.
- Select **panel** to set an RGB stroke, remove it with **No stroke**, or change the stroke width and corner radius in millimetres. Stroke edits apply to rectangles, circles, ellipses and paths. Corner rounding applies to rectangles.
- Choose **Reader** to edit literal text, existing footnotes or endnotes, and text links. Studio displays the authored text before generated numbers and markers. The appearance controls for text and vector shapes accept a solid RGB fill, opacity between 0 and 1, and rotation from −360° to 360°. Choose **Apply** to commit multiple changes as one undo step.
- Choose **Contents** and select a text frame under **Layers** to edit typography. Family takes one font name. Size and tracking use points, weight uses 100–900, and line height is a multiplier from 0.5 to 5. Select left, center or right alignment. **Apply** commits the changed fields together, and **Undo** restores the previous source. Missing properties are inserted into the text block. Computed expressions, generated copies, variants and timeline samples are read-only.
- Choose **Journal** to switch pages, inspect the GIR or drag the emblem. Dragging changes literal `at` coordinates on the default artboard at time zero. **Snap** defaults to 0.5 mm and also offers 1, 5 or 10 mm steps and free movement. Use **Layers** to select a named object on the current page and inspect its dimensions. Enter X and Y in millimetres and choose **Apply** to place it precisely. Both dragging and numeric edits update the source and share its undo history. For literal `size` pairs, edit W and H in millimetres. A blue corner handle on eligible top-level frames uses the selected snap interval. **Lock ratio** keeps the current width-to-height ratio when either dimension changes numerically or when dragging the handle horizontally. **Align to page** aligns the unrotated frame to the trim edges or centers it on one axis. Alignment applies pending size and position edits together. Undo restores both. Edit computed positions and managed children in the source pane.

Changes stay in the browser. Use **Undo** and **Redo** during editing, **Download .gsl** to keep the source, and **Export SVG** for the current page and time. **Preflight** and **Export PDF** use all pages at the selected variant and time. The Studio PDF button enforces all preflight errors. Reloading opens the initial source. Use **History** to recover saved edits. The server reads the initial source once and never writes back to the project. Requests are limited to 5 MiB.

### Relink project images

Launch native Studio with a project file. **Linked images** scans the current source independently of the preview, so you can repair a missing image that prevents rendering. Each row shows the authored path, number of references, first source line and either an issue or the image format and pixel dimensions. **Reset and rescan** discards pending replacements and checks the files again.

Edit a path to change all its references. If a folder moved, enter the new project-relative folder and choose **Set folder for all**. This keeps each filename and replaces its entire directory. A blank folder uses the project root. Check the proposed paths, particularly when different directories contain files with the same name. You can adjust individual paths before applying.

**Relink** checks all changed paths before updating the source in a single undo step. Use forward slashes and PNG or JPEG files inside the project directory. A failed check leaves the source unchanged. The check reads image headers, so rendering and preflight may still report decoding or print issues. Relinking never copies or moves files.

The panel groups up to 512 distinct literal `src: asset("…");` paths across authored pages, styles and masters. It counts declarations before expansion, skips variable-data placeholders such as `{{photo}}` and leaves output profiles and computed sources alone.

### Recover a Studio draft

In native Studio, open **History** and choose **Save snapshot** to keep the current source in this browser. **Autosave edits** also saves the current source when enabled, then saves after 700 ms without edits, on switching templates and when the page becomes hidden. This includes unfinished source that fails to compile. Source snapshots exclude linked files, the current selection, and the undo stack.

Reloading starts from the server's original source. When the latest saved source differs, choose **Recover draft**, select a timestamp and review the source before choosing **Restore snapshot**. **Undo** reverses the restore. **Clear history** asks for confirmation, deletes this template's snapshots for the project and switches off autosave.

History is scoped to the browser profile, server address and port, project path and template. Reopen the same project on the same port to recover a draft. Browser storage is shared with other applications served at that address and port. Enable autosave only on a trusted machine. Clearing browser data can erase drafts.

Studio keeps the latest 12 distinct snapshots within a limit of 1,500,000 UTF-16 code units of serialized history per project template. Older versions drop off first. If a single snapshot exceeds this limit or the browser refuses a write, **History unavailable** warns that the change could not be saved. Download the source to keep a permanent copy.

### Edit master pages

Open [Masters](../examples/adaptive/masters.gsl) in native Studio. On an authored page in the default variant at time zero, choose **Masters** and check the pages to change. **Assign** replaces their existing assignments. **Remove assignment** keeps the master definition available for reuse. **Create blank** starts an empty master.

For **Create from selection**, select unlocked objects directly on the page, outside groups and explicit layers. Keep the current page checked. Studio moves the selected source into one new `@master` and assigns it to the checked pages in one undo step. Master artwork paints behind page content.

Page editing leaves inherited artwork read-only. Choose **Edit master** to move, modify or insert shared artwork while viewing it on the current page. These changes affect every page using that master. Choose **Finish master** to resume local edits. Generated continuations have no assignment controls. Pagination repeats its supported fields such as folios and running headings, but does not copy arbitrary artwork onto continuations.

When multiple authored pages use one GSL 0.8 master, each inherited layer and object ID gains the page ID and two underscores in the compiled output. For example, the `#band` selector still styles the original `band`, which becomes `morning__band` and `evening__band`. Use the original name for local references on each page. Avoid reusing that name for page artwork. Single-use masters keep their original IDs.

### Browse pages and find overflowing text

In native Studio, open [Spreads](../examples/adaptive/spreads.gsl) and choose **Browse pages**. The thumbnail grid shows up to eight pages at a time in reading order. Each card identifies an authored page or a generated page, including continuations created by pagination. **Facing pages** shows the cover alone, then pairs pages 2 and 3, 4 and 5, and so on. A final unpaired page appears alone. These previews use the active variant and animation time. They leave print imposition and export settings unchanged.

Use Left and Right to focus a page, Page Up and Page Down to browse groups, or Home and End to jump to the first or last page. Click a card or press Enter to open it on the canvas. Escape returns to the previous view. Edit the original story to change text on a generated page.

After each successful compile, **Text overflow** lists visible text frames that exceed their height anywhere in the document. Select an entry to open its page and inspect the named frame. The list and page badges use the same height check as print preflight (`GSL-PRE-020`). They clear when the text fits. A frame with `overflow: error;` can stop compilation before Studio generates the preview.

### Arrange and edit artwork

In the native Studio preview, select an object and Shift-click its siblings, or use **Add to selection** before choosing another entry in **Layers**. The blue outlines show the selection.

- **Edit** offers duplicate, copy, paste, delete, group, ungroup, forward, backward, visibility and locking. Copy uses a Studio-local clipboard. Copies keep the original coordinates and get fresh IDs. Paste into the selected object's parent or deselect and paste onto an authored page. The editor updates copied internal page, title, story and hyperlink targets. Review expressions that explicitly refer to the original objects.
- Group consecutive siblings to preserve stacking order. Ungroup plain groups without styling or layout. A moved group needs movable children to preserve their positions. Use the separate layer menu to order, lock and show or hide explicit layers. A lock protects visual edits, and can be removed through the same menu.
- **Arrange** aligns two or more rectangular frames to their combined bounds. Space X and Space Y equalize gaps across at least three frames. These operations use unrotated frames with literal positions in the same parent. Drag a selection together or nudge it with arrows (1 mm) or Shift and arrows (10 mm).
- **Smart guides** snap a drag to the page or another top-level object's edges and centers within 1.5 mm. **Rulers** overlays millimetre ticks. Both are preview-only. Zoom relative to 96 CSS pixels per inch and use **Pan** or the middle mouse button to scroll.
- Select a text frame and choose **Edit text**, or double-click a styled frame to open the range editor. Select text with the mouse or Shift and the arrow keys. The selection uses the authored text in reading order and leaves out generated footnote numbers and discretionary hyphens.
- Apply weight, hex colour, point size or language across multiple spans. In **Context**, select part of the Arabic greeting, choose a weight and press **Apply**. The sample approximates browser typography. The compiled canvas shows the final shaping and line breaks. **Undo** reverses the entire edit.
- Use **Find in story** in the range editor to locate literal text across style boundaries. Press Ctrl+F or Command+F in a field to focus search. Enter moves to the next match and Shift+Enter moves to the previous one. Navigation wraps in both directions. The highlighted excerpt shows the current occurrence in context while you type.
- **Match case** is on by default. Clear it to find case variants, including `Straße` when you search for `STRASSE`. Turkish and Azerbaijani frames use distinct dotted and dotless I pairs. Search always matches whole grapheme clusters. For example, searching for `Café` also finds `Cafe` followed by a combining acute accent. Searching for a bare `e` skips the accented character. Studio keeps the original spelling until you replace it.
- Turn on **Whole words** to require the first and last characters of a match to fall at the start and end of words. Searching for `Straße` then skips `Hauptstraße`. A phrase can span multiple words and styles. Punctuation alone does not count as a word. Studio uses the browser’s word segmentation for the frame’s language, falling back to the browser default. Individual span languages do not change these search rules.
- Choose **Apply to all matches** to replace or format every non-overlapping match in the current story. The preview shows the current match. Each replacement inherits its own first span’s style. Changing the query or either search filter clears the checkbox. If a match is protected or the result fails compilation, the source stays unchanged. **Undo** reverses all changes together.
- To replace text, select a range across one or more spans and enter the replacement once. It inherits the first selected span’s style and language unless you override them. The unselected prefix and suffix keep their formatting. Studio removes later spans fully covered by the replacement. In **Context**, select `ffic` in `office`, enter `liv` and choose weight 700. The result is o**liv**e with the original colours on the first and last letters. Leave the replacement blank to format the original text.
- Edit links and ruby bases separately. When replacing text across spans, a footnote on the first span stays with that span. In any later span with a footnote, leave some visible text after the selection so the note keeps its anchor.
- The range editor accepts literal content with LF line endings. It rejects locked selections, substitutions and boundaries inside grapheme clusters. If the selection cuts through a character, choose **Expand to whole characters** to include its combining marks or conjunct. Review the expanded selection before applying the edit. Partial formatting creates named spans, keeps existing styles outside the selection and attaches each footnote to the last nonblank piece. Use the source frame for linked or paginated stories.
- Double-click plain text to edit it on the canvas. Enter or leaving the editor commits the change. Shift+Enter inserts a line break and Escape cancels. Select **More options** for automatic pagination or a link to another named text frame, including widow and orphan limits. Use an empty destination. The compiler checks the story before committing.
- Try **Edit nodes** on the `sails` path in [Harbour](../examples/adaptive/harbour.gsl). Drag a square anchor or a round Bézier control to preview the curve. Release to recompile the page, including text wrapped around the artwork. Press Escape while dragging to cancel. Each accepted change is one undo step.
- Moving a cubic anchor carries its adjacent cubic controls with it. Hold Alt to leave them fixed. Dragging uses the **Snap** interval in local path coordinates. Tab focuses the next point. Arrow keys move by one snap interval (0.1 mm with snapping off), and Shift multiplies the step by ten.
- Press Insert on the endpoint or control of a line, quadratic or cubic segment to split it at the halfway parameter while preserving its shape. Press Escape with a point focused to leave node editing.
- The first change rewrites the path’s quoted `d` value using absolute M, L, Q, C and Z commands. Studio expands relative commands, implicit repetitions, horizontal and vertical lines and smooth curves. Node editing supports up to 512 expanded segments per path. For arcs or longer paths, edit the path data in **More options**.
- **+ Artwork** adds a circle, ellipse, line, SVG path or image. Place images with paths relative to the opened project. **More options** on an image controls fit, crop anchor, brightness, contrast, grayscale, blur and corner radius. For a shape, choose solid paint or a two-color RGB linear or radial gradient. Paths use SVG path data, lines use endpoint coordinates and circles use a radius.
- With focus outside a text field or selector, use Ctrl or Command with C, V, D, G and Z for copy, paste, duplicate, group and undo. Add Shift to G or Z for ungroup or redo. Delete removes the selection. Escape deselects.

Edits are checked against the current source and compiled before they enter undo history. Generated pages, variants and animation samples remain read-only. Changes stay in the browser until you download the document. To exercise the workflows after building the CLI, run `python tests/studio_browser.py` with Playwright and Chromium installed.


### Python Studio

Run `gsl studio` for the reference compiler, formatting, design generation and critique. Type a variant name and press Enter or leave the field, or scrub the preview time. Drag editable, explicitly positioned objects on the default artboard at time zero. Dragging submits a revision-checked patch and recompiles the updated source. Managed positions, generated fragments and generated instance IDs should be edited through their source declarations. The standalone offline preview retains the legacy parser.

See [WebAssembly SDK](../sdk/wasm/README.md) for deployment in browsers and Node.

### ICC profiles and PDF/X-4

The Rust CLI and Studio use PDF 1.7 by default. A press output with `conformance: PDF/X-4` selects PDF 1.6, adds XMP and document information, and embeds a CMYK output intent. The default profiles are Artifex sRGB and CMYK SWOP. Confirm the printing condition with the printer. To supply project profiles, put the following declarations inside the document alongside its pages.

```gsl
working-profile: asset("profiles/working.icc");
output press {
  format: pdf;
  conformance: PDF/X-4;
  output-intent: asset("profiles/press.icc");
}
```

Profiles must be project-local ICC v2 or v4 files up to 16 MiB. The working profile must be RGB and the printer profile must be CMYK with bidirectional tables. Invalid profiles fail preflight. An explicit output intent without a conformance declaration embeds the printer profile without claiming PDF/X-4.

The writer assigns the working profile to RGB vector colors and decoded RGB image samples. Prepare images in that working space before export. By default the printer or RIP performs the conversion to the output condition. Explicit CMYK values and named separations remain intact. `--proof` omits profiles, separations and PDF/X identification.

Preflight checks inputs. It cannot certify ISO conformance. Use `gsl-cli pdf examples/business_card/card.gsl --out card.pdf --pdfx-validator /path/to/checker` to pass the staged PDF as the only argument to an independent validator. The checker must leave the file unchanged and exit with status zero. Failure preserves any previous destination.

### CMYK conversion and soft proofing

Use `gsl-cli pdf artwork.gsl --convert-cmyk --out press.pdf` to convert solid RGB fills, strokes and decoded RGB image samples to 8-bit process CMYK using the native moxcms engine. The PDF embeds the selected output intent. Explicit process values, separations, overprint and image alpha masks are preserved. The ICC-managed page restrictions above apply. Conversion checks each converted sample against the total ink limit, including hidden pixels in transparent images. A violation stops export before replacement. `--convert-cmyk` and `--proof` are mutually exclusive.

Use `gsl-cli proof artwork.gsl --page 0 --ppi 144 --out proof.png --json` to simulate the trimmed page on white. The default is the first page at 144 ppi, with a 25-megapixel limit. Source and GIR inputs are supported. Source accepts `--variant` and `--time`. Both conversion and proofing accept `--intent` with `relative-colorimetric` (default), `perceptual`, `absolute-colorimetric` or `saturation`. Both use the project's working and output profiles with the bundled defaults described above.

The proof compares the composite RGB preview sent directly to sRGB with the same preview transformed through the CMYK printer profile to sRGB. The JSON report counts pixels whose CIELAB D65 distance (ΔE76) exceeds 5. Add `--gamut-warning` to highlight those pixels in magenta. Studio's **Soft proof** shows the current page, variant and time at 144 ppi and offers the same overlay and a PNG download.

This is an estimate of visible shifts. Colors inside the gamut can also shift. The RGB soft proof uses preview colors for existing CMYK and spot inks and cannot simulate overprinting, physical plates or paper texture. Check separations on the exported PDF before production.

### Ink separations and overprint

Run these commands from the repository root to compare the same page with and without overprint.

```sh
rust-core/target/debug/gsl-cli separate examples/adaptive/inks.gsl --out-dir plates --json
rust-core/target/debug/gsl-cli separate examples/adaptive/inks.gsl --out-dir knockout --no-overprint
```

The command accepts GSL or GIR, selects the first page at 150 ppi by default and renders the trim area. Use `--page` with a name or zero-based index, `--ppi` for resolution and `--intent` for ICC conversion. GSL source also accepts `--variant` and `--time`. The combined limit is 50 million pixels across all plates. Lower the resolution for larger jobs.

- Each `plate_*.png` is grayscale. White represents paper and black represents 100% of that ink. The exporter preserves solid CMYK values and named tints, converts RGB paints and images as in `pdf --convert-cmyk`, and applies image alpha. The managed PDF restrictions on effects apply.
- `composite.png` combines process plates with the CMYK alternates of spot inks and uses the printer profile to simulate display color. Overprint mode 1 preserves untouched plates and zero process channels. With `--no-overprint`, each paint knocks out underlying inks. These previews cannot predict metallic reflection, opaque white or physical finishing.
- `tac_heatmap.png` sums the four process channels after compositing. Spot plates are excluded. White means no process ink, teal means below 80% of the limit, amber means 80% through 100% of the limit, and red means above the limit. Set `--tac-limit` in percent (above zero through 400) to override the press profile or the 300% default. Exceeding the threshold is reported and still produces the heatmap.
- `separations.json` maps ink names to filenames and reports average ink strength across the page, peak total area coverage (TAC) and the count of pixels above the limit. `--json` also prints this report. Use the manifest when reusing an output folder, since unrelated files remain in place.

In Rust Studio, open **Soft proof** and choose **Ink composite**, **Total ink coverage** or an individual separation. Toggle **Simulate overprint** to compare with knockout. **Save PNG** downloads the current view. Measurements are estimates at the selected resolution with 8-bit channels. Check the final PDF on the intended RIP before production.

### Native print imposition

`gsl-cli impose` accepts GSL and GIR. It runs print preflight on the selected artwork and reuses each source page as a PDF form at its original physical size. The exporter preserves spot plates, overprint and the job's ICC and PDF/X settings. PDF export options such as `--convert-cmyk`, `--intent`, `--proof` and `--pdfx-validator` apply. Source input accepts `--variant` and `--time`.

```sh
gsl-cli impose examples/business_card/card_duplex.gsl --sheet SRA3 --optimize \
  --duplex --flip long-edge --copies 42 --back-offset-x 0.25 --back-offset-y -0.15 \
  --out cards.pdf --json
gsl-cli impose booklet.gsl --mode saddle-stitch --sheet SRA3-LANDSCAPE \
  --creep 0.1 --out spreads.pdf
```

**Step-and-repeat** is the default mode. Use `--page` with a name or zero-based index to select the front. It defaults to the first page. `--duplex` uses the immediately following page as the back. Trim sizes must match. The default fills one physical sheet. `--copies` produces the specified number of finished pieces (1 to 100,000), leaving unused positions empty on both sides of the last sheet.

**Sheet selection.** The default stock is SRA3. Use `--sheet` with A4, A3, SRA3, A2, B2, any of those names followed by `-LANDSCAPE`, or a custom size such as `320x450` in millimetres. The maximum dimension is 5080 mm. The default fixed-stock layout keeps artwork upright. `--optimize` compares horizontal and vertical bands of upright and quarter-turned copies, preferring fewer rotations when counts tie. This search does not cover arbitrary nesting.

`--sheet auto` searches the presets with rotation enabled. With a copy count it minimizes total sheet area for the run. Without a count it minimizes area per piece on a full sheet. For the 90 × 55 mm duplex example, 23 copies fit on three A4 sheets with 9, 9 and 5 pieces. Studio defaults to automatic stock and shows page numbers and orientation arrows in the trim diagram.

**Margins and marks.** `--margin` defaults to 12 mm and `--gutter` to 6 mm. The layout reserves at least twice the largest selected bleed between trims. It also leaves space for the bleed, back offsets and 6 mm for crop marks at the sheet edges. Marks are black, 4 mm long, and begin 1 mm beyond the outer bleed. They indicate every distinct trim position in the outer waste. Mixed layouts can require separate cuts by band. The PDF page boxes describe the sheet. Use `--no-crop-marks` or `--no-bleed` to omit those features.

**Duplex registration.** The CLI defaults to reflecting positions left to right. Choose `--flip long-edge` or `--flip short-edge` to match the press. Back artwork remains readable. Rotated pieces turn the opposite way on the reverse. Back offsets are millimetres in the back sheet's coordinates, positive right and up. Print at actual size and select the indicated flip in the driver. PDF 1.7 includes a duplex preference. PDF/X-4 uses PDF 1.6 and omits that preference.

**Saddle-stitch** uses every page in one signature. The default sheet is SRA3 landscape. The writer pads the end with blank pages to a multiple of four, orders printer spreads from outside to inside, and clips at the vertical spine. Dashed fold marks appear with the crop marks. Positive `--creep` moves artwork toward the fold by the specified millimetres per nested sheet while trim and fold stay fixed. Keep total creep within the available bleed to avoid exposed paper. Page selection, copy count, gutter and flip overrides do not apply to this mode.

**Layout report.** `--json` prints the physical sheet count, PDF side count (`sheets_generated`), full-sheet capacity, trim utilization, effective gutter, flip and placements. Each placement gives the zero-based source page or null for padding, trim rectangle in millimetres from the lower left, rotation in degrees and horizontal creep shift.

## Native variable-data printing

`gsl-cli batch template.gsl --data recipients.csv --out run.pdf --json` produces one PDF in input order. A two-page template prints both pages for record 1, then both pages for record 2, and so on. This command keeps template page sizes. Sheet imposition is a separate operation.

Use UTF-8 CSV with unique, nonempty headers after trimming whitespace and the same field count in every row. Quote fields containing commas or newlines and double embedded quotes. A UTF-8 BOM is accepted. A `.json` dataset must be an array of objects containing strings, numbers, booleans or null. Null becomes an empty string. Use strings for serial numbers with leading zeros. Empty datasets are rejected.

Write `content: "Awarded to {{recipient}}";` in a text node. An optional top-level `@var recipient "Guest";` supplies a fallback when the field is absent. An explicitly empty value overrides that fallback. A missing field without a default fails the job. The reserved `{{record_number}}` counts from one in the original dataset, including when printing a subset.

Bindings apply to text and span `content`, QR code and barcode `data` or `content`, and image `src`. CLI image paths resolve relative to the template. Values are inserted once as literals before adaptive layout. Each expanded property is limited to 1 MiB.

Use one-based `--start` and a positive `--limit` to select records. The Rust CLI reads CSV rows or JSON array entries incrementally and checks dataset structure across all rows, including rows after the selected range. Studio sends the entire file in its request. The exporter holds the selected pages in memory, so use smaller ranges for large jobs. The JSON report includes `first_record`, `records`, `available_records`, `pages` and ordered `page_ids`. Page IDs end in `_recN` for record N.

The batch uses the native PDF preflight and export settings, including `--crop-marks`, `--no-bleed`, `--convert-cmyk` and `--proof`. A failed record or blocking preflight error leaves the previous output intact.

### Chunked batch PDF output

For CLI batch jobs, replace `--out file.pdf` with `--chunk-size 100 --out-dir new-folder`. A positive chunk size sets the maximum records per PDF. File names start at `part-00000001.pdf`. Each file contains consecutive complete records in input order. Record numbering respects `--start` and `--limit`. Automatically generated pages stay with their record. The JSON summary gives `files`, `records`, `available_records`, `first_record`, `pages`, `chunk_size` and `jobs`.

Use `--jobs N` with chunked CLI output to render several parts in parallel. The default is 1 and the allowed range is 1–64. Dataset reading, template expansion and assignment of part numbers stay in input order. The worker pool runs GIR validation, preflight, rendering and any configured PDF/X validator per part. Choose a validator that supports concurrent runs. Memory can include one chunk per worker and one more chunk being assembled. Reduce the worker count or chunk size for large images.

The exporter stages the PDFs beside the requested new directory. Each part uses the same preflight, color settings and optional PDF/X validator as a single PDF. If a record or validator fails, the staging directory is discarded. Existing destinations are refused. Reserve disk space for the complete job. Memory use depends on the pages and assets of the current chunk. Single-file output, Studio downloads and sheet imposition still retain the selected job in memory.

### Variable-data sheet imposition

Use `gsl-cli impose template.gsl --data rows.csv --out sheets.pdf` to place one piece per selected record. The batch field rules, JSON input, `--start` and `--limit` apply. Use a single page for simplex. With `--duplex`, each record requires a front and a back in that order. All trims must match. Records with different page counts after pagination cannot be imposed together. The planner mirrors the back position for the selected flip edge, reverses quarter-turn rotations and applies the back offsets. All selected pages undergo preflight. The run can contain up to 100,000 pieces and must fit in memory. Omit `--copies`, `--page` and saddle-stitch settings.

- `--order sequential` fills each sheet before moving to the next. This is the default.
- `--order cut-and-stack` fills each slot down the stack before moving to the next slot. For five records printed two-up, the fronts contain (1, 4), (2, 5) and (3, empty). Keep the first sheet on top, cut the stack, then collect piles in the front-side placement order shown in the JSON report. Discard empty positions. The result reads 1 through 5. Rotate any turned piles upright.

With a dataset, `--sheet auto` is the default. The planner searches both orientations of A4, A3, SRA3, A2 and B2 with mixed upright and rotated bands. It minimizes sheet area multiplied by the number of physical sheets needed, including partially filled sheets. Ties favor fewer sheets. Use an explicit sheet size to restrict stock and `--optimize` to allow rotation on that stock.

The `--json` layout includes `order`, `first_record`, `records` and `job_utilization_percent` (finished trim area divided by total stock area). Each occupied placement has a one-based `record` from the original dataset and a zero-based `page` in the expanded selection. Studio's **Impose** dialog displays record numbers on both sides. The layout and PDF endpoints accept the same `batch` and `impose` objects together.
