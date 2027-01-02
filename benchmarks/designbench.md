# GSL DesignBench

Run this benchmark from a repository checkout with GSL installed. Install DejaVu Sans, DejaVu Serif, Noto Sans Devanagari and Noto Sans Meetei Mayek for the multilingual examples. Use the same fonts and rendering libraries across runs.

```bash
python -m benchmarks.designbench --jobs 2 --out /tmp/gsl-first
python -m benchmarks.designbench --jobs 2 --out /tmp/gsl-second --compare /tmp/gsl-first/report.json
```

The default run covers 20 cases. Use a fresh output directory for each run. The command returns a nonzero exit status if any case fails. Inspect `report.json` for the failures and per-case durations, `results.jsonl` for progress in input order, and `sheet-*.png` for a visual comparison. Each sheet shows the first page per output and pairs damaged drafts with their repairs. Each case directory retains the full package or the failed input for investigation. Repository examples remain in their original location.

| Zero-based cases | What they test |
| --- | --- |
| 0–14 | Fifteen authored briefs including print and screen campaigns, outdoor flex, invitations, multilingual posters, illustration, protected photographs, books, magazines, brochures and catalogues |
| 15–16 | Coordinated two-dimensional repair, grid and flex reflow, and mask correction |
| 17–19 | A wrong weekday, an inconsistent discount and a locked overlap must fail with their expected diagnostic and leave no deliverable |
| 20–999 | 980 generated combinations of seven media, seven titles, four event descriptions and five visual treatments |

Run a slice or the full set with up to eight worker processes. The full run keeps all intermediate concepts and can take substantial time and disk space.

```bash
python -m benchmarks.designbench --start 20 --count 7 --jobs 2 --out /tmp/gsl-sample
python -m benchmarks.designbench --count 1000 --jobs 4 --out /tmp/gsl-all
```

## What counts as passing

The benchmark reopens editable sources, runs layout and brief checks again, verifies the selected proof against its source revision, and checks page counts and PDF trim or PNG dimensions. It checks for nonblank proofs, missing glyphs in selected concepts, tagged structures for publications and catalogues, EPUB archive integrity for publications, and the fold map for the brochure. Generated cases also compare the exact text IDs, copy and trim dimensions with the generator. Repairs must change the damaged source and pass another review.

The comparison requires the same case IDs. It reports changed input files, newly failing cases, recoveries and differences in source revisions or PNG hashes. Input hashes cover the brief or draft itself. Keep linked images, CSVs and manuscripts fixed when comparing runs. A changed proof calls for inspection and does not by itself indicate a regression.

These checks measure technical reliability. A pass does not certify aesthetic quality, accessibility compliance or printer acceptance. The generated set varies a small set of layouts and copy. Report its results separately from the authored examples.

## Optional visual review

The default run uses local composition and verification. With `--critic /absolute/path/to/program`, GSL calls the selected [visual feedback adapter](../spec/gsl-0.9.md#automated-model-adapter) for positive creation cases. The program receives source and proof images and may use an external service. Start with one case to check cost and behavior. The report counts reviewed outputs and how many selected a subsequent revision. Each output records the selected review index, starting at zero. The package report preserves candidate feedback and rejected edits.

```bash
python -m benchmarks.designbench --count 1 --critic /absolute/path/to/program --out /tmp/gsl-visual
```
