# Contributing to circle-img

Follow the [installation instructions](README.md#install-and-run) first. Run all commands from the repository root.

## Running tests

Run the complete suite before pushing unless the Markdown-only exception below applies.

```bash
.venv/bin/python -m unittest discover -s tests -v
```

The [Tests workflow](.github/workflows/tests.yml) runs on Ubuntu with Python
3.11 and 3.15 for pushes to `main` and pull requests. The Markdown-only
exception below applies to both. Starting this workflow manually always runs
the full Ubuntu suite.

[Daily macOS tests](.github/workflows/macos.yml) start at 09:17 UTC with a
short Ubuntu check. It compares the default branch commit with the last
successful scheduled run. If they match, GitHub shows a successful check
and skips the macOS job. Any new commit, including a documentation update,
triggers the full suite on `macos-latest` with Python 3.15 at the next check.

The suite also runs when there is no successful run or GitHub history is
unavailable. Failed or cancelled runs leave the commit eligible for a retry
the next day. A macOS runner delay or failure affects only this workflow.

Both workflows use the [same test steps](.github/actions/test/action.yml) to
create `.venv`, install dependencies, run the suite, and check direct CLI
execution with the sample image.

### Markdown-only exception

You may skip the full suite only when every changed path is one of
`README.md`, `CONTRIBUTING.md`, or `docs/usage.md` and all changes are ordinary
documentation. Markdown used by automation or artifact generation always
requires the full suite. Remove a file from `DOCUMENTS` in
[`scripts/check_docs.py`](scripts/check_docs.py) before using it that way.

1. Review the full diff and confirm all changed paths qualify. Include new
   files and both sides of renames. For staged changes, use
   `git diff --cached --no-renames`.
2. Run `git diff --check` and `git diff --cached --check` before committing.
3. Run `python3 scripts/check_docs.py` to verify local links, images, and
   heading anchors. Check any link formats outside the script's inline
   Markdown support manually.
4. Review the rendered wording, tables, examples, and navigation.

The **Check changes** job compares the entire push or pull request. For
qualifying changes it checks whitespace and local links, then skips the
Python matrix and CLI smoke test. Mixed changes, unknown paths, empty diffs,
and unavailable comparison history run the full suite. Rendered review
remains a contributor responsibility.

## Coverage and fixtures

Tests use generated, explicitly checked fixtures and independently check every
foreground pixel corner against the output circle. Coverage includes alpha and
pixel preservation, circle geometry, margins, flood-fill boundaries, masks,
metadata, file protection, CLI errors, and preview behavior.

`tests/test_preservation.py` adds asymmetric multicolor artwork, mixed alpha,
holes and disconnected marks, independently known tight canvas sizes, and
end-to-end checks of saved PNG pixels, radial clearance, custom backgrounds,
and ICC profiles. Reusable inputs and explicit boundary cases live in
`tests/fixture_data.py`. These checks allow artwork placement to change while
requiring its pixels to remain intact. Background-confidence cases cover below,
at, and above the documented 95% threshold.

### Circle fitting

`tests/test_optimized_geometry.py` checks a synthetic shield in four orientations,
saved output, independently known enclosing circles, and fixture reproducibility.
It also compares 500 repeatable point sets against an exhaustive test-only solver
that checks every possible one-, two-, or three-point support circle using exact
rational arithmetic. Known geometric solutions independently validate that solver.
These checks run with the complete suite, including in GitHub Actions.
The shield's broad shoulders and tapered base exercise tighter fitting without
using company artwork. Rebuild it with:

```bash
.venv/bin/python tests/fixtures/generate_shield.py
```

`tests/test_circular_foreground.py` covers circular foreground content: tight
fitting, radial margins, off-center input on a larger canvas, faint edge pixels,
and saved PNG preservation. Its multicolor disk fixture has an independently
verified 60-pixel enclosing radius. Rebuild it with:

```bash
.venv/bin/python tests/fixtures/generate_disk.py
```

### Background detection

`tests/test_edge_background.py` validates edge inference and the foreground mask
against a synthetic rounded tile, including blended corners, small color variations,
transparent corners, enclosed artwork, ambiguous inputs, margins, and batch output
colors. Rebuild the fixture with:

```bash
.venv/bin/python tests/fixtures/generate_rounded_tile.py
```

`tests/test_background_layers.py` independently validates a synthetic circle with
an alpha/compression fringe, enclosed colors, and a disconnected alpha-1 mark.
It covers outside-in layer selection, rounded corners, output color defaults and
overrides, ambiguous or missing second backgrounds, margins, saved pixels, batch
colors, minimum size, and advanced-option conflicts. Rebuild its fixture with:

```bash
.venv/bin/python tests/fixtures/generate_layered_circle.py
```

`tests/test_background_optimization.py` checks optimized background masks against
independent pixel-by-pixel references. Coverage includes four-neighbor connectivity,
enclosed islands, diagonal contact, narrow paths, image borders, exact square
erosion, color-tolerance boundaries, partial alpha, and contrasting fringe
rejection. Hundreds of repeatable generated masks exercise the same rules without
using machine-dependent speed limits in CI.

The second-layer detector computes color masks in Pillow and flood-fills whole
row segments. Square erosion uses overlapping shifted masks to reduce filter
passes. These optimizations preserve the detection thresholds and pixel values;
they do not resize the image or require additional dependencies. When changing
this path, compare both foreground masks and saved output with the previous
implementation, and measure full-command timing separately from profiler timings.

### SVGs and minimum size

`tests/test_svg.py` independently checks the synthetic `layered-vector.svg`
fixture and renderer, minimum and larger dimensions, aspect ratios, physical
units, transparency, direct vector rendering, background layers, mixed-format
batches, preview output, and invalid SVG errors. These tests run in the full
suite and GitHub Actions. No company artwork is included.

`tests/test_remove_text.py` checks the geometry and colors of the synthetic
`tests/fixtures/emblem-wordmark.svg` and exercises live and outlined lettering,
ambiguous artwork, transforms, clipping, gradients, batch errors, and file
protection. It compares the one-step PNG against a separate run using the
saved vector, including a larger render for `--min-size`. The synthetic
`tests/fixtures/connected-wordmark.svg` has a two-part emblem and touching
letters in one path. Tests verify the continuous baseline, compare extracted
artwork with the original emblem, and check that bars and repeated patterns
remain ambiguous.

`tests/test_svg_min_size.py` checks SVG enlargement after background removal,
fixed pixel margins, circle clearance, preview dimensions, no downscaling, and
unchanged raster pixels and bitmap-mask alignment.

`tests/test_min_size.py` checks the 256-pixel default, custom and disabled floors,
large padded inputs, artwork or margins exceeding the floor, exact pixel
preservation, saved output and preview dimensions, and invalid values.
Geometry tests use explicit small or zero minima where necessary to exercise
tight fitting independently of the default output floor.

### Progress reporting

Keep timestamp formatting, stream separation, and terminal behavior consistent
with the [progress reporting guide](docs/usage.md#timestamps-progress-and-verbose-output).
Preserve tests for same-day completion, midnight rollover, live updates, and
redirected output.

`tests/test_reporting.py` uses independently verified clock and terminal helpers
to check fixed start timestamps, completion timestamps, midnight rollover,
monotonic elapsed time, the 5- and 10-second thresholds, live counter updates,
thread cleanup, and redirected output. Real subprocess checks cover a
pseudo-terminal, both verbose spellings, errors, batch continuation, preview
failures, and identical saved pixels with
reporting enabled or disabled. These checks run in the normal suite and CI.

## Verifying changes

Regression checks should be shown to fail under a narrow temporary fault before
being accepted; restore the implementation and rerun the complete suite afterward.

For visual verification with the AI-generated blue ribbon fixture under
`tests/fixtures/` (also used by the CI direct-execution check):

```bash
./circle-img.py \
  -i tests/fixtures/blue-ribbons.png --margin 12 --preview -v
```

Inspect both the square output and circular preview. Generated circle images
and the local virtual environment are ignored by `.gitignore`.
