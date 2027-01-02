# GSL 0.8 • Layout and design expressions

Use `@version 0.8;` with the Python reference compiler. Existing 0.1–0.7 source remains supported. The new features lower to ordinary GIR 0.2 geometry and text. Native Rust source parsing supports through 0.7. For native SVG, compile 0.8 source to GIR first.

```sh
gsl check examples/adaptive/poster.gsl --strict
gsl compile examples/adaptive/poster.gsl --variant square --strict --out square.gir
gsl export square.gir --format pdf --out square.pdf
cargo run --manifest-path rust-core/Cargo.toml -p gsl-cli -- svg square.gir > square.svg
```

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

## Artboards and components

Define a top-level `@variant square { size: 140mm 140mm; #tiles { columns: repeat(2, 1fr); } }`. Select with `--variant square` on check, compile, render, export, impose or preflight, or use `GSLProject.open(path, variant="square")`. Omitting the variant uses the original source. Overrides replace matching document declarations or explicit properties on named source nodes before component expansion and constraint evaluation.

```gsl
@component Badge(tint) {
  rect field { size: 25mm 10mm; fill: tint; }
  slot icon { circle dot { at: 5mm 5mm; radius: 2mm; } }
}
```

Use `instance label { component: Badge; tint: red; slot icon { rect bar { size: 2mm 8mm; } } }` in a page. Slot bodies replace the default content. IDs are scoped to the instance and unknown slots fail compilation.
