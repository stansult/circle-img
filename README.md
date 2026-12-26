# circle-img

Fit artwork inside a circular crop for Google Contacts, avatars, and profile pictures.
The result is a square PNG that keeps the entire foreground inside the circle.

![Square artwork gains enough padding to fit entirely inside a circular crop.](docs/images/circle-safe.svg)

## Install and run

With Python 3.11 or later, run these commands once from the project folder.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Run the script directly, without activating the virtual environment.

```bash
./circle-img.py -i logo.png
```

This saves **`logo-circle.png`** beside the original. Upload the square PNG
and use the full, centered crop. The script preserves raster pixels at their
original size and renders SVGs directly from vectors.

## Common tasks

### Check the crop and add space

```bash
./circle-img.py -i logo.png -o avatar.png --margin 12 --preview
```

`avatar.png` has at least 12 pixels between the artwork and the circular edge.
Open `avatar-preview.png` to see the crop with transparent corners.

### Choose what fits inside the circle

By default, the script excludes one background and reuses its color.
Transparency becomes white. For a logo on a colored disk surrounded by
transparency, the default keeps the whole disk. To fit just the artwork
inside it and reuse the disk color, exclude both backgrounds.

```bash
./circle-img.py -i colored-circle.png --background-layers 2
```

### Change the output background

Use `-b` for a color name, a quoted hex value, or transparency.

```bash
./circle-img.py -i logo.png -b '#f5f5f5' -o light.png
./circle-img.py -i logo.png -b transparent -o transparent.png
```

### Resolve an ambiguous background

Detection works best with transparency or flat colors. If the original
background is white, tell the script which color to remove with
`--source-background`. Changing `-b` only affects the output.

```bash
./circle-img.py -i logo.jpg -o cleaned.png --source-background white --tolerance 10
```

For gradients, photos, or artwork that blends into the background, use a
[grayscale mask](docs/usage.md#advanced-overrides).

### Extract a symbol from an SVG logo

```bash
./circle-img.py -i brand.svg --remove-text --keep-svg
```

This saves `brand-circle.png` and an editable `brand-circle.svg`. Omit
`--keep-svg` for PNG only. The symbol and lettering must be separate.
[Check the result](docs/usage.md#removing-lettering-from-svg-logos) carefully
when lettering has been converted to paths.

### Process a folder of images

```bash
mkdir -p exports
./circle-img.py -i *.png -o exports/
```

The shell expands the unquoted wildcard. Each PNG keeps its filename in
the existing output folder. Add `-O` to replace previous results.

## Options

| Option | Purpose |
| --- | --- |
| `-i`, `--input` | One or more files. Required. |
| `-o`, `--output` | PNG filename or existing folder. Defaults to `<input-stem>-circle.png`. |
| `-b`, `--background` | Set the output color or use `transparent`. |
| `--background-layers` | Exclude one background (default) or two, working inward. |
| `--source-background` | Specify the original background color to remove. |
| `--tolerance` | Allow RGB variation per channel (0–255). Defaults to 8 for automatic detection, otherwise 0. |
| `--mask` | Select the foreground with a grayscale image. |
| `--margin` | Minimum clearance from the circle in pixels. Defaults to 0. |
| `--min-size` | Minimum side in pixels. Defaults to 256. Use 0 for the tightest fit. |
| `--remove-text` | Extract a separate SVG emblem. |
| `--keep-svg` | Save the extracted emblem alongside the PNG. Requires `--remove-text`. |
| `--preview` | Also save a circular preview. |
| `-O`, `--overwrite` | Replace existing outputs. Inputs and masks are protected. |
| `-v`, `--verbose` | Show detection, placement, and timing details. |
| `-h`, `--help` | Show command-line help. |

## More details

- [Usage guide](docs/usage.md) covers detection limits, option combinations, SVG sizing, image quality, and batch processing.
- [Contributing](CONTRIBUTING.md) explains how to run tests, regenerate fixtures, and verify changes.
