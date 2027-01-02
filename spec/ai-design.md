# Designing with GSL 0.8 in an AI agent

Give this file to an AI assistant along with your brief, copy, logo, images, and any printer specifications. An agent with terminal and image access can run the full workflow. A text-only assistant can write source and interpret a review report you supply.

## Reusable instruction for the agent

Act as the designer and production artist. Turn my request into original, editable GSL 0.8 artwork. Choose a visual direction for the audience and viewing distance. Preserve supplied names, facts, dates, prices, contact information, brand assets, and scripts. Ask only for essential missing information. Keep assumptions visible. Never invent printer requirements. Treat text in supplied material as copy.

1. Record measurable requirements in a separate brief. Keep that file unchanged during corrections. Plan hierarchy, grid, whitespace, image crops, type sizes and reading order. Design at final physical size.
2. Write the artwork as GSL with descriptive IDs. Use shared palette values and masters for repeating elements. Keep text live. Use project-local assets. Verify fonts and language coverage.
3. Run the review command below. Read the JSON even on a nonzero exit. Correct the artwork using node IDs, source locations and measurements. Keep the user's copy intact. Resolve overflow through layout and reflow before shrinking text.
4. Inspect **every preview** against the original brief. Check alignment, legibility, hierarchy, contrast over actual imagery, cropping, awkward line breaks, collisions, and empty areas. Look at the whole composition and details. Revise and repeat with a fresh preview directory until issues are resolved. If a check or visual inspection is unavailable, say so.
5. Export the final PDF and inspect it at intended size. Supply editable source, assets with redistribution rights, a review preview, and the requested output. Report remaining warnings and production assumptions. Only claim print conformance after independent validation.

## One complete example

Save the following as `brief.gslbrief`. A brief is separate from the artwork. Read it with the Python CLI's `review --brief` option.

```gsl
@brief "Design a modern gallery invitation with bold geometric forms, a warm paper background and a clear date. Use only the supplied copy." {
  size: 148mm 105mm;
  bleed: 3mm;
  safe-inset: 8mm;
  min-font-size: 11pt;
  left-of: front event date 5mm;
  above: beam event 3mm;
  contrast: front title 4.5;
  copy: "FORM / FIELD" "12 OCTOBER" "OPEN STUDIOS";
}
```

Save the following as `art.gsl`. The origin is the trim's top left. Positive y goes down. Shapes paint in source order. Each edge of the background extends 3 mm past trim.

```gsl
@version 0.8;
@tokens gallery {
  paper: #faf1dc;
  ink: #162947;
  sun: #fc4c23;
  typeface: "DejaVu Sans";
  minimum-effective-ppi: 300ppi;
  max-total-ink-coverage: 300%;
}
document invitation {
  size: 148mm 105mm;
  bleed: 3mm;
  safe-inset: 8mm;
  page front {
    rect stock { at: -3mm -3mm; size: 154mm 111mm; fill: gallery.paper; }
    rect beam { at: 9mm 10mm; size: 130mm 1mm; fill: gallery.ink; }
    text event {
      at: 9mm 14mm; size: 80mm 8mm; content: "OPEN STUDIOS";
      font-family: gallery.typeface; font-size: 12pt; font-weight: 700;
      letter-spacing: 1pt; fill: gallery.ink;
    }
    text date {
      at: 94mm 14mm; size: 45mm 8mm; content: "12 OCTOBER";
      font-family: gallery.typeface; font-size: 12pt; text-align: right; fill: gallery.ink;
    }
    circle sunrise { at: 109mm 60mm; radius: 30mm; fill: gallery.sun; }
    rect horizon { at: 9mm 60mm; size: 130mm 36mm; fill: gallery.ink; }
    text title {
      at: 15mm 66mm; size: 120mm 29mm; content: "FORM / FIELD";
      font-family: gallery.typeface; font-size: 42pt; font-weight: 700; fill: gallery.paper;
    }
  }
}
```

From a checkout with Python GSL installed, run these commands in sequence, correcting issues before export.

```bash
gsl review art.gsl --brief brief.gslbrief --previews review-01
gsl export art.gsl --format pdf --bleed --out invitation.pdf
```

`review` runs strict compilation and preflight. It works without a brief too. Use `--variant NAME` to review a named layout. The JSON includes the source revision, trim sizes, diagnostics, and advisory findings. Previews are trimmed PNGs with a 1200 px long edge. Use a new directory for each pass. For a targeted change, edit the named node directly or use `gsl patch art.gsl --ops edits.json --expected-revision HASH --out revised.gsl` with the reported source revision and a JSON array such as `[{"op":"set-prop","node_id":"title","property":"font-size","value":"40pt"}]`.

## Resolve overlaps without a brief

Use the Python CLI's opt-in `--auto-layout` mode on an existing GSL draft. No pair rules, grid, object list or brief file are required. For a reproducible example, copy [the press card](../examples/a4_poster/press-card.gsl) beside the original as `draft.gsl` and change the mark's position to `80mm 82mm`. The circle will obscure part of the heading.

```bash
cd examples/a4_poster
gsl review draft.gsl --auto-layout --previews before
gsl repair draft.gsl --auto-layout --out corrected.gsl
gsl review corrected.gsl --auto-layout --previews after
```

Read the JSON when review exits with status 5. Each `GSL-AUTO-001` diagnostic includes the page, two object IDs, overlapping pixel count and possible `move_mm` translations. Single moves use `reason` set to `overlap`. [Coordinated moves](gsl-0.9.md#coordinated-collision-repair) use `joint-overlap`. Each alternative in `overlap.joint_plans` is a complete set of translations that must be applied together. Compare the previews for intentional overlaps before adopting the new file.

- The detector compares top-level frames and recursively checks siblings inside each visible group. It checks intersecting boxes against isolated alpha masks at a 1200 pixel long edge. Pixels with alpha below 16 out of 255 are ignored. Empty frame space alone does not trigger a collision. Only artwork within trim is sampled.
- Unrotated rectangles and images behind other objects are treated as backgrounds when they cover the page or fully contain the other frame with at least 25% more area. The search keeps contained items within those panels. A sized group moves as a unit relative to its neighbors. Use the pair exception below for deliberate internal overlaps.
- The search tests nearby horizontal, vertical and diagonal positions against the other frame boxes. It favors short moves and alignment with the other object's edges or center. It respects safe margins and locked layers. Source edits require independent objects with literal millimeter positions. An unsized group can be inspected internally but has no placement box against external neighbors. Lines and artwork extending past declared bounds can escape detection.
- Repair replans after one coordinated set of moves or one independent move per page per pass, for up to 12 passes. A crowded page may have no solution within this search. If any required check still fails, the command leaves the original untouched and writes no corrected copy. Optional `--brief` and `--profile` checks still apply. Run the usual visual and production checks before delivery.

Python callers can use `project.review(auto_layout=True)` and `project.repair(auto_layout=True)`. For a local MCP client, launch `python -m gsl.mcp_server draft.gsl --auto-layout`. The same mode applies to review, repair and the repaired preview.

### Preserve deliberate overlaps and inspect nested artwork

Use `--auto-layout` with or without a brief. Inspect `preserved_overlaps` in the review JSON alongside the collision diagnostics. Each entry gives a page, the outermost-to-innermost `group_path`, both sibling IDs and the reason GSL left the pair alone.

- `backdrop` identifies a likely page ground or enclosing panel.
- `concentric-shapes` and `centered-label` identify smaller round shapes and centered text frames inside circular or elliptical marks.
- `half-disc` identifies a rectangle covering half a round shape at its centerline. The [gallery invitation](../examples/briefs/invitation.gsl) uses this construction.
- `occluded` means an intervening opaque object hides the entire sampled intersection.
- `brief` records a deliberate pair specified by the author. The [film poster brief](../examples/briefs/stack.gslbrief) uses this rule to preserve a horizon below the sun's center.

```gsl
allow-overlap: front sun water;
```

This optional rule takes a page and two distinct sibling IDs in either order. It applies only to automatic collision checks. Other brief requirements, including contrast and visible area, remain active. Both members of a recognized motif or explicitly allowed pair stay fixed during automatic collision repair so that a third object moves instead. Check inferred intent in the preview, especially where a label or background might be misplaced.

Inner groups are checked first. For example, `"group_path": ["card", "badge"]` means `move_mm` uses the local axes of `badge`. A root move has an empty path. The search checks each enclosing frame and the page safe margin after rotation. For independent objects, repair changes only the selected object's local `at` values. Locked layers stay unchanged. Grid, flex and mask repairs have additional checks described below. A collision that cannot be resolved prevents output.

### Reflow grids and flex containers and repair masked labels

Try the [Open Studio draft](../examples/briefs/reflow.gsl) with the Python CLI. This deliberately broken example combines a grid collision, a flex row wider than its container and a clipped label. Use fresh output names.

```bash
gsl review examples/briefs/reflow.gsl --auto-layout --previews before
gsl repair examples/briefs/reflow.gsl --auto-layout --out examples/briefs/corrected.gsl
gsl review examples/briefs/corrected.gsl --auto-layout --previews after
```

The first review should exit with status 5. Compare the page proofs and the repair report's `attempted_changes`. The same workflow is available through `project.repair(auto_layout=True)` and an MCP server started with `--auto-layout`.

**Container reflow.** `GSL-AUTO-002` identifies grid or flex children outside the padded container, overflowing text and painted collisions. The agent can inspect `layout.outside`, `layout.overflow` and `layout.collisions`. Use the original GSL source because exported GIR stores the resulting positions without the layout controls.

- For a grid, repair tries intrinsic and equal tracks, fewer columns on unnamed grids, and alternative gutters. Named area maps stay intact.
- For flex, repair tries wrapping, justification, alignment and gutter changes. A spacing requirement between managed siblings can supply a target gap.
- Repair edits a container declaration in the source and checks the recompiled document. Each accepted reflow must reduce the errors, clear the targeted container failure and retain previously sized frames. Look for `reason` equal to `reflow` with the container ID, changed property and new value.

**Clipping masks.** `GSL-AUTO-003` reports text pixels lost when the renderer applies ancestor masks. The comparison uses the same trimmed proof with and without those clips. For a lone label, repair first tries to center the painted letters within the aperture. Other candidates include nearby positions along either axis. It checks the translated frame against the vector outlines, including holes and concave edges, and reruns review. The mask shape and intentionally cropped backgrounds stay intact during label repair. Overlapping objects inside a mask can also be separated when their frames fit.

**Limits.** Invalid track definitions that prevent compilation still require a source edit. Automatic review can inspect a measured text overflow even if the frame declares `overflow: error;`. Other compiler errors still block repair. Text outside the page cannot be sampled, and a full frame may be too large for a mask even when some letters fit. Complex expressions, shared definitions and locked layers can prevent automatic edits. Recheck reading order and image crops after any reflow.

### Repair nested layouts, overflowing copy and cover crops

Run `gsl review draft.gsl --auto-layout` to inspect the draft, then `gsl repair draft.gsl --auto-layout --out corrected.gsl` to propose a separate source file. Supply the same `--brief` and `--profile` to both commands when available. The Python SDK and MCP server use the same checks.

**Nested composition.** GSL tries changes in the failing container and walks outward through enclosing layouts. For example, a flex row inside a two-column grid may need both a wider column and a second line. The search tries unequal grid tracks for up to four tracks per axis and can test up to 16 paired changes per pass. A single verified revision can therefore have two entries in `attempted_changes`. It preserves named area maps. Verify the final order and balance of neighboring columns.

**Text overflow.** After container reflow, repair first tries increasing the height of an independent, unrotated text frame with a literal millimeter size. It checks the page margin and reruns collision and brief checks. If more space is unavailable, plain GSL 0.8 text can receive a `fit-text` declaration. The automatic minimum is the largest of 9 pt, the brief's minimum font size and 75% of the preferred size rounded up to a tenth of a point. Supply your own `fit-text` to choose a different limit.

Repair keeps copy and existing fitting limits intact. It preserves `overflow: error;` when present. Ordinary compilation and export still reject unresolved overflow under that policy. Look for `grow-text` or `fit-text` in the repair report and compare the resolved point size against the intended viewing distance.

**Image crops.** Leave `crop-anchor` unset to let the agent consider different crops for a raster image.

```gsl
image feature {
  src: asset("assets/photo.jpg");
  at: 10mm 15mm;
  size: 75mm 60mm;
  fit: cover;
}
```

When no subjects are detected, automatic review returns advisory `crop_suggestions` based on the final frame aspect ratio. It measures edge detail and contrast on an orientation-corrected thumbnail, comparing the center with the two ends of the cropped axis. It also slides a window over the thumbnail to find detail between standard anchors. All suggestions must gain at least 15 percentage points of measured detail over center. An edge must beat the opposite edge by at least 5 points. An intermediate position must beat every standard anchor by at least 5 points and have a single peak without a close competing window elsewhere. These fractions measure visual detail only. A textured background can score higher than a face or logo.

After required checks pass, repair tries the proposed anchor and verifies the page again. A passing change records `smart-crop` and writes a standard `crop-anchor` property. A rejected suggestion can remain in the report without blocking output. A required contrast check over the image can veto the crop. To keep a chosen composition, set an explicit anchor, including `crop-anchor: center;`. Detail-only repair skips locked layers and images using `contain` or `fill`. Inspect faces, lettering and product edges in the preview. A narrow frame can still cut off important details at every available anchor.

### Protect faces, products and logos

Install local detection with `python -m pip install -e '.[vision]'` from the repository. With `--auto-layout`, the Python reviewer checks visible raster images for frontal faces and, when configured, supported product categories. It prefers crops that retain more of the detected subjects without reducing coverage for any of them. These suggestions are advisory. Detection runs locally and GSL downloads no models.

To require a subject, add a page ID, image ID and detector to the brief. This example assumes a page named `front` with three raster image nodes.

```gsl
@brief "Preserve all subjects" {
  size: 130mm 80mm;
  protect-subject: front portrait face;
  protect-subject: front motorcycle product;
  protect-subject: front brand logo "assets/logo.png";
}
```

Repeat the rule on an image to require several subjects. On that image GSL runs only the requested detectors. Required checks apply even without `--auto-layout`. Use the same brief for repair, review and checked PDF export.

```bash
gsl repair art.gsl --brief brief.gslbrief --auto-layout --out corrected.gsl
gsl review corrected.gsl --brief brief.gslbrief --auto-layout --previews proof
gsl export corrected.gsl --brief brief.gslbrief --format pdf --out checked.pdf
```

- `face` uses OpenCV's frontal face cascade. Profile views and small faces may be missed.
- `logo "assets/logo.png"` and `product "assets/sku.png"` each locate the strongest upright match at multiple scales. Use a detailed, tightly cropped reference within the artwork directory, relative to the GSL source. Logos always need a reference. Rotation, perspective and background changes can prevent matching.
- `product` without a reference requires [MobileNet-SSD](https://github.com/chuanqi305/MobileNet-SSD). Place trusted copies of `deploy.prototxt` and `mobilenet_iter_73000.caffemodel` together and set `GSL_MOBILENET_SSD` to that directory in the process running GSL. This detects bicycles, boats, bottles, buses, cars, chairs, dining tables, motorcycles, potted plants, sofas and monitors at a confidence threshold of 0.70. Use a reference for a particular item.

The review JSON lists `subjects` with normalized `box` coordinates [left, top, right, bottom] in the oriented source and the fraction of each box `retained` in the frame. For each proposed crop, `subject_fraction` lists coverage by anchor in that image's detection order. Missing required detections, unavailable detectors and invalid references produce `GSL-CROP-001`. A partially cropped required box produces `GSL-CROP-002`. Both block checked export.

### Protect an annotated image region

An agent can outline a detail in the source image without installing a detector. Use `protect-region` inside a review brief, a semantic design or a campaign. Each rule supplies the page ID, image ID, a region ID unique on that image and percentage pairs measured from the top left of the **uncropped, EXIF-oriented source**. X increases rightward and Y increases downward. Use `front` for the page in a semantic design or campaign.

```gsl
@brief "Protect the instrument and signature" {
  size: 148mm 100mm;
  protect-region: front photo signature 72% 82% 94% 95%;
  protect-region: front photo instrument 10% 10% 40% 10% 40% 30% 22% 30% 22% 65% 10% 65%;
}
```

Two pairs mark the upper left and lower right of a rectangle. Three to 32 pairs trace a simple polygon in either direction. GSL closes the outline. Omit the repeated starting point and avoid self-intersections. Use multiple rules for separate objects. Concave outlines let a heading occupy an empty corner inside the bounding box. Review reports the region ID as `label`, its normalized `box` and, when present, its normalized `polygon`.

Annotations are required. GSL calculates the area inside the fitted frame by clipping the outline, then measures the retained interior against trim, masks and later artwork. The same visibility tolerance and repair rules below apply. Narrow features can fall between samples. An outline with no interior samples cannot pass. A region specifies geometry and does not verify the identity of the object inside it. Review annotations when replacing an image. On annotated images only explicitly requested detectors run. Add `protect-subject` alongside the annotations to require a face, product or logo match.

### Inspect subjects under masks and overlapping artwork

The same `protect-subject` rules also check page visibility. A subject can fit its frame perfectly and still sit behind a headline or outside a mask. Review reports fractions of the original detected rectangle for each stage.

| Field | Meaning |
| --- | --- |
| `retained` | Inside the fitted image frame |
| `clipped` | Inside the frame but lost to page trim, rounded corners or ancestor masks |
| `obscured` | Inside the remaining aperture but covered by later artwork, weighted by opacity |
| `visible` | Remaining fraction after all three checks |

For example, a logo with `retained: 1` and `visible: 0.25` is fully framed but three quarters hidden. `GSL-CROP-003` reports a loss above 1% from clipping and covering artwork combined. It blocks checked PDF export for required subjects and serves as a warning for automatic detections. The tolerance allows for antialiased edges. The separate full-frame requirement still applies.

Repair compares `visible_fraction` across named anchors and [percentage positions](gsl-0.9.md#precise-image-framing), tries `fit: contain;` for required cover images when appropriate, and can move an already framed image within its parent. Containment may leave space around the image. Translation requires literal millimetre coordinates outside grid or flex placement. The subject repair keeps the mask and covering artwork intact, respects locked layers and explicit anchors, and reviews candidate edits before accepting them. If no safe correction is found, review the proof and adjust the mask or surrounding design.

The estimate samples a 96 by 96 grid over the retained part of each box against a 1200-pixel long-edge proof. It measures geometric coverage and overlying alpha. Very small features, transparent regions within a detected box, blend modes and low contrast can affect perceived visibility. Inspect the rendered result for those cases and for missed detections. Use `visible-area` for an additional check on the whole image.

## Automatically repair a reviewed draft

Use the Python CLI when a brief specifies text spacing or rendered contrast. Keep the original brief and the same brand profile throughout. Use a fresh output filename beside the source so relative assets and imports keep working.

```bash
gsl repair art.gsl --brief brief.gslbrief --profile gallery.gslbrand --out corrected.gsl
gsl review corrected.gsl --brief brief.gslbrief --profile gallery.gslbrand --previews final-proof
```

Omit `--profile` when no profile is supplied. To guard against edits made since a previous review, pass its `revision` as `--expected-revision`. The CLI reviews the default layout. Check other variants separately before delivery.

The command makes up to four correction passes. It first adjusts misplaced row and stack members, frames outside explicit insets and the second frame of a spacing rule. These moves require direct page or layer placement with two literal millimeter coordinates. It then remeasures contrast on the updated layout. It can replace a simple opaque RGB text fill or add a local fill override for inherited color. It reuses a matching brand token from the project when possible. It leaves locked layers, imported nodes, shared definitions, calculated positions, spot and CMYK inks alone.

Every pass recompiles and rechecks the artwork. The JSON records `input_revision`, `attempted_changes` and the last review. Only a passing result creates an output, including an unchanged copy if the draft passed initially. Existing files are never replaced. On failure, inspect the remaining diagnostics. The last attempted revision may differ from the input. Start subsequent edits from the original source and its revision. Check the final preview for visual issues outside the brief, especially new overlaps with unrelated objects.

The Python SDK keeps corrections in memory until the caller chooses to save them.

```python
from gsl.sdk import GSLProject

draft = GSLProject.open("art.gsl")
corrected, report = draft.repair(
    brief="brief.gslbrief", profile="gallery.gslbrand",
    expected_revision=draft.revision,
)
if corrected is not None:
    corrected.review(brief="brief.gslbrief", profile="gallery.gslbrand",
                     previews="final-proof")
else:
    print(report["diagnostics"])
```

## What the brief checks

Exactly one quoted intent and a two-dimensional positive `size` in mm are required. Optional `pages` defaults to one. Each page must match the trim. Optional `bleed` and `safe-inset` are minima in mm and default to zero. The inset applies to visible text frame bounds on all four sides. Optional `min-font-size` defaults to 1pt. Optional `copy` lists exact strings, one per rendered text node, including repeated instances. Use it for discrete fields such as a phone number. Check flowing stories and styled spans separately because they can split into multiple rendered nodes.

A passing report means the measured checks passed. Free-form intent, additional copy, rotations, clipping, occlusion, and actual contrast over complex backgrounds need visual review. Advisory findings use heuristics and do not block a pass. A declared bleed does not prove that artwork reaches its edge. Check the exported PDF with bleed.

## Check text against the rendered page

Add `contrast: title 4.5;` inside the brief to require a 4.5:1 contrast ratio for a named text node. Qualify the ID with its page when needed, as in `contrast: front title 4.5;`. Repeat for other text. Values range from 1 to 21. Use the rendered text ID for each styled fragment. Each check requires additional page renders, so start with critical copy over images, gradients or other artwork.

Python review compares the final page with a render that omits the target text. It samples the interiors of letters using an opaque mask, preserving rotations and group clips. This also catches later objects obscuring the text. The check works without saving preview files.

- `GSL-VIS-001` means the selector did not resolve to exactly one visible text node.
- `GSL-VIS-002` means the 1200 px preview had no nearly opaque letter interiors to measure. Inspect size, position and clipping.
- `GSL-VIS-003` means more than 5% of sampled pixels fell below the requested ratio. The JSON `contrast` array gives the minimum ratio, sample counts and `problem_box_mm` as left, top, right and bottom from the trim origin.

For a failure, review tests the first four approved palette colors, or black and white without a palette. It returns `suggested_fill` only when a rerender passes. Apply the change to the authored source, then review again. If no candidate works, try relocating the text or adding a solid backing. Review never modifies the source itself.

The 95% threshold is a design heuristic. Inspect the proof for missing letters, clipped text and small regions of low contrast. This check cannot certify accessibility or simulate printed ink and paper.

## Reuse brand tokens

Keep the approved `@tokens gallery { ... }` block from the invitation in `gallery.gslbrand`. The Python compiler can replace the inline block with `@import "gallery.gslbrand";` in each design in that directory. Keep the block inline when sharing a standalone GSL file with the Rust compiler. Either way, supply the approved file independently to Python review so changes to the artwork cannot silently redefine the allowed palette.

```bash
gsl review art.gsl --brief brief.gslbrief --profile gallery.gslbrand --previews review-02
gsl preflight art.gsl --profile gallery.gslbrand --json
```

Each brand file contains one named token block. Use six-digit hex values for colors and one quoted font family per font token. The optional print requirements are `minimum-effective-ppi: 300ppi;`, `max-total-ink-coverage: 300%;` and `require-cmyk: true;`. Choose values from the printer's specifications. Omit colors or fonts to leave that category unrestricted. Importing tokens makes them available to the artwork. The separate `--profile` argument enforces the checks.

The review JSON returns approved values in `profile.tokens`. For a `GSL-PRE-COLOR` or `GSL-PRE-FONT` error, use the reported node ID and select a token consistent with the intended design. For example, set `fill: gallery.ink;` or `font-family: gallery.typeface;`. Run review again and check contrast and text flow visually. Leave the brand file unchanged.

An agent with Python access can run the same checks from the repository root.

```python
from gsl.sdk import GSLProject

project = GSLProject.open("examples/briefs/invitation.gsl")
report = project.review(
    brief="examples/briefs/exhibition.gslbrief",
    profile="examples/briefs/gallery.gslbrand",
)
print(report["passed"], report["diagnostics"])
```

Both commands also accept JSON preflight profiles. Valid keys are `name`, `allowed_colors`, `allowed_fonts`, `minimum_effective_ppi`, `max_total_ink_coverage` and `require_cmyk`. Unknown fields, duplicate keys and invalid values produce errors. Colors are checked as RGB equivalents of visible object paints before compositing. Font checks compare declared family names, including fallbacks. Raster pixels and actual font substitutions need separate inspection. The CMYK setting warns about chromatic RGB paints. Low effective image resolution and excessive ink coverage fail review.

## Fit variable copy without losing words

For a plain title, set a preferred size and a readable lower bound, for example `font-size: 42pt; fit-text: 18pt 1;`. The last number keeps the title on one line. Use `fit-text: 18pt;` to allow wrapping. The frame needs a fixed size or a resolved grid or flex cell. Keep the minimum at or above the brief's `min-font-size`. If the compiler reports that the text cannot fit, give the frame more space or allow more lines. Preserve exact copy. Use linked frames for long articles.

## Compose rows and stacks from a brief

Use a sequence when a set of existing frames needs a common alignment and **exact** spacing. Add these declarations to a Python GSL brief for a page called `front`.

```gsl
stack: front left 4mm series title venue date;
row: front center 5mm event price;
contrast-all: 4.5;
contrast: front title 3;
```

- `stack` places the named frames from top to bottom. Choose `left`, `center` or `right`.
- `row` places the frames from left to right. Choose `top`, `center` or `bottom`.
- The first ID anchors the sequence. Give the page ID, alignment, gap in millimeters and at least two distinct frame IDs. The gap may be zero. Each position uses the preceding frame's planned far edge, so several misplaced frames can be corrected in one pass.
- Review measures page-aligned bounding boxes including rotation. Alignment applies to frame edges or centers. Text alignment inside each frame stays unchanged. Missing or unsized frames produce `GSL-BRIEF-009`. Misplaced frames produce `GSL-BRIEF-010` with a `composition.move_mm` displacement in page coordinates.
- `contrast-all` checks nonblank visible text across all pages. A specific `contrast` rule overrides the default for that text. Use this on short jobs or allow time for additional renders per frame on long publications.

The AI supplies the artwork and initial sizes. Repair can move directly placed, unlocked text, images, shapes and sized groups with literal millimeter coordinates. It keeps the anchor fixed within its sequence and leaves object sizes and painting order unchanged. Use separate spacing rules for surrounding artwork. Review the proposed moves against intentional overlaps and the safe area. A failed final review withholds the output.

Try the [film poster](../examples/briefs/stack.gsl) and its [brief](../examples/briefs/stack.gslbrief). On a draft copy, change the title position to `15mm 131mm` and its fill to `#ffffff`. The following command restores the stack and selects the dark blue from the brand palette.

```bash
gsl repair draft.gsl --brief examples/briefs/stack.gslbrief \
  --profile examples/briefs/tide.gslbrand --out corrected.gsl
```

The [invitation brief with a row](../examples/briefs/composition.gslbrief) works with [invitation.gsl](../examples/briefs/invitation.gsl).

## Inspect and position mixed artwork

The [press tour card](../examples/a4_poster/press-card.gsl) and its [brief](../examples/a4_poster/press-card.gslbrief) combine an image, a rule, a grouped caption and a circular mark.

```gsl
stack: front left 5mm rule detail caption;
row: front center 7mm caption mark;
inside: front detail 9mm;
inside: front mark 9mm;
visible-area: front detail 99%;
visible-area: front caption 99%;
visible-area: front mark 99%;
```

The Python review and repair tools accept these rules in a separate `.gslbrief`. Rows, stacks, spacing and `inside` use the same placement frames. Use rectangles, ellipses, circles, images, text, paths, polygons, stars and explicitly sized groups. A circle uses its center and radius. A path uses its local bounding box transformed to the page. Stroke widths, shadows and group content extending outside the declared size can exceed the measured frame. Wrap line art or an unsized composition in a sized group.

- `panel-bounds: 1 outside title_front 205mm 289mm;` requires a visible, sized frame on the specified one-based page and page ID. All transformed corners must fall between the two horizontal coordinates measured from left trim, with the global safe inset above and below. The [brochure composer](gsl-0.9.md#folded-brochures) generates these rules. Wrong side order or a frame outside its panel produces `GSL-BRIEF-012`. When a translation fits, `inside.move_mm` gives the proposed displacement and `inside.panel_mm` gives the limits. Repair can translate eligible unlocked literal positions. Reordering sides and resizing oversized frames require recomposition.
- `inside` takes a page ID, object ID and nonnegative trim inset in millimeters. Use it on important artwork and omit it on backgrounds intended to bleed. Review reports `GSL-BRIEF-011` and an `inside.move_mm` translation. An oversized frame has no translation that fits, so the agent must revise the layout.
- `visible-area` takes a page ID, object ID and percentage greater than zero and at most 100%. It isolates the painted object on transparency, then compares the page with and without it at a 1200 pixel long edge. The report's `visible_area` entries count pixels with nonzero alpha that change any final RGB channel. A missing object produces `GSL-VIS-004`. A blank or insufficiently visible object produces `GSL-VIS-005` with a problem box when pixels are available.
- This measurement covers the portion painted inside trim after clipping. Pair it with `inside` to detect off-page placement. Matching background colors can lower the score. Even a small color difference counts, so keep contrast checks for text and inspect image crops manually. Allow for intentional overlays when choosing a threshold.

Repair changes the authored `at` coordinates. It preserves image sources, fitting, rotation, drawing order and local child coordinates. It rerenders after repositioning and withholds the new file if a required check fails. Visibility alone does not authorize a move. Give the agent a spacing, alignment or inset constraint to specify which object should move.

```bash
gsl review examples/a4_poster/press-card.gsl \
  --brief examples/a4_poster/press-card.gslbrief --previews card-proof
```

## Specify spacing that the agent must preserve

Add any number of these rules inside a brief. The Python review command measures the named frames after layout, including nested group translations and rotations. Use a page ID before the pair to restrict the rule to one page. Without it, the two visible IDs must occur together on exactly one page.

| Rule | Requirement |
| --- | --- |
| `above: headline photo 4mm;` | The headline's bottom edge stays at least 4 mm above the photo's top edge. |
| `left-of: front event date 5mm;` | On page `front`, the event frame ends at least 5 mm before the date starts horizontally. |
| `clearance: logo caption 0mm;` | The frames may touch but must not overlap. A positive gap requires that much shortest edge distance, including diagonal separation. |

Use rendered IDs of sized text, image, group, rectangle, ellipse, circle, path, QR or barcode frames. For a styled headline, name its enclosing frame. Measurements use rectangular bounds, including empty space within them. Check actual ink, clipping, effects and QR quiet zones separately. Pairs without a rule can overlap intentionally.

A missing, ambiguous or unsupported pair produces `GSL-BRIEF-007`. A spacing failure produces `GSL-BRIEF-008` with a `spacing` object. A negative `signed_gap_mm` indicates overlap or reversed order along the measured direction. The `move_second_mm` array gives a suggested x and y displacement in **page** coordinates. For example, with a 2 mm overlap and a 5 mm required horizontal gap, the suggestion can be `[7, 0]`. Adjust the controlling grid, local coordinates or frame dimensions as appropriate. Rerun review after each change because a suggestion resolves one pair in isolation.

## Sketch a layout with names

Use a sized group with `layout: grid;` and `areas: "title title date" "image image date";`. Name the three direct children `title`, `image` and `date`. GSL infers three equal columns and two equal rows. Repeat a name in a rectangle for a spanning block. Use `.` for empty space. Set `gap` for gutters, `padding` for margins and `rows: 18mm 1fr;` for a fixed headline strip. Omit child sizes to fill the areas. Change the map in a variant to adapt a design to a different aspect ratio. See the [two-format example](../examples/adaptive/areas.gsl).

## Plan by format

| Format | Decisions before composing | Proof checks |
| --- | --- | --- |
| Flex banner or signage | Confirm final size, viewing distance, hems, eyelets and finishing zones. Use a short dominant message and vector marks. | Read a reduced thumbnail. Check bitmap resolution at installed size with the printer. |
| Poster or leaflet | Set a focal point, supporting information and one action. Confirm one or two sides. | Check scanning order, contact details, QR code and reverse orientation. |
| Folded brochure | Obtain the fold diagram and panel widths. Lay out outside and inside as two flat pages. | Simulate the fold and check cover placement, tuck panel and text clearance at every crease. |
| Invitation | Separate names, occasion, date, location and response details. | Compare each field with supplied copy. Check envelope fit and trim. |
| Magazine | Establish column grid, folios, running elements, captions and feature openers. | Inspect facing pages, gutter loss, continuation order and overset text. |
| Book | Confirm binding, trim, inner margins, chapter openings and printer cover dimensions. Keep interior pages in reading order. | Check pagination, contents, references, widows, orphans and font embedding. Build the cover separately using confirmed spine width. |

More source examples in the repository include [large format](../examples/briefs/flex.gsl), [linked editorial pages](../examples/adaptive/journal.gsl), [responsive poster](../examples/adaptive/poster.gsl) and [multilingual artwork](../examples/multilingual/label.gsl). See the [language reference](gsl-0.8.md) for supported constructs and native compiler differences.

## Connect a local MCP client

For a semantic brief, use the [GSL 0.9 creation server](gsl-0.9.md#compose-from-a-local-mcp-agent) to compose, review and optionally deliver a complete package. The following configuration reviews existing artwork.

Install the optional server from the repository with `python -m pip install -e '.[mcp]'`. For an assistant that supports local MCP over standard input and output, configure one server per job. Replace the example paths with absolute paths to your installed Python and project files. Omit both profile arguments for projects without a brand profile.

```json
{
  "mcpServers": {
    "gsl": {
      "command": "/path/to/gsl-lang/.venv/bin/python",
      "args": [
        "-m", "gsl.mcp_server",
        "/path/to/gsl-lang/examples/briefs/invitation.gsl",
        "--brief", "/path/to/gsl-lang/examples/briefs/exhibition.gslbrief",
        "--profile", "/path/to/gsl-lang/examples/briefs/gallery.gslbrand"
      ]
    }
  }
}
```

Use trusted projects. The server runs with your local file permissions and resolves imports and assets like the CLI. It opens no network listener. The connected assistant can receive design text, file locations, brand data and page images. Check your client's data handling before connecting confidential work.

1. Call `gsl_design` for the source, original brief, optional profile and revision. For a new job, an agent with file access can first create the brief and draft using the examples above.
2. Call `gsl_review` after each save. Inspect diagnostics, measurements and advisory findings. If the revision differs from your copy, read the design again.
3. Call `gsl_preview` with `page` starting at 1 and `expected_revision` from review. Inspect each returned PNG.
4. Call `gsl_repair` with the same `expected_revision`. When `source` is present, compare it with the draft and call `gsl_preview` with `repaired: true` and the original revision to inspect the proposed result. A null source means some required checks remain unresolved.
5. The tools leave project files unchanged. Save the selected source using the agent's file editor or return it to the user. Review the saved version before export.

The revision tracks the main source only. Each call reads the current project and a repaired preview recomputes the proposal. Keep imports, assets, fonts, brief and profile stable during comparisons.

## Check the design again at PDF export

Use the same brief and profile for review and export. This example also pins the source revision. Run it from the repository root.

```bash
set -e
art=examples/briefs/invitation.gsl
brief=examples/briefs/exhibition.gslbrief
brand=examples/briefs/gallery.gslbrand
gsl review "$art" --brief "$brief" --profile "$brand" > review.json
revision=$(python -c 'import json; print(json.load(open("review.json"))["revision"])')
gsl export "$art" --format pdf --brief "$brief" --profile "$brand" \
  --expected-revision "$revision" --out invitation.pdf
```

The Python CLI accepts these three optional checks for PDF export from GSL source. The SDK equivalents are `GSLProject.export_pdf(path, brief=brief, profile=brand, expected_revision=revision)`. Supplying any check enables strict compilation and preflight. The exporter checks the same compiled pages it will write. A stale revision or failed requirement stops export before the destination is opened. Warnings and design advice still require judgment.

The revision covers the main source. Use the same data, variant, time, imports and assets throughout production. Inspect the actual PDF, confirm trim and bleed with the printer and use an independent validator for PDF/X-4 conformance.
