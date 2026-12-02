# 🌅🌌 Blender Solar Dynamic Wallpaper

Generate a sky gradient solar wallpaper for macOS: a desktop background that changes based on the sun position in your location. It aims to be somewhat photorealistic and more artistically pleasing than macOS's [built-in "Solar Gradients" wallpaper](https://24hourwallpaper.com/24hourios/?w=gradient) which features a starless night sky, somewhat boring sunrises/sunsets, and an overly saturated daytime blue. The wallpaper is rendered using [Blender's Multiple Scattering sky model](https://docs.blender.org/manual/en/5.0/render/shader_nodes/textures/sky.html) rather than hand-chosen gradients (as in an earlier version I made, [liddiard/solar-dynamic-wallpaper](https://github.com/liddiard/solar-dynamic-wallpaper/)).

The images are sun azimuth-agnostic and only differ by altitude, meaning morning and evening share the same sequence. They intentionally exclude ground and sun disc, and feature a warm horizon that changes color as the sun rises/sets. A star field becomes visible as the sky darkens after sunset.

Sky appearance at various sun altitudes:
![Grid of sky gradients, showing nighttime through sunset/sunrise, to midday.](images/contact-sheet-anchors.avif)

Nighttime sky detail showing stars (not visible in grid above):
![Dark night sky filled with stars](images/sky_e-24.000.avif)

## Pipeline

| stage      | tool                            | output                                     |
| ---------- | ------------------------------- | ------------------------------------------ |
| 1. render  | Blender 5.3 / Cycles            | 32-bit float OpenEXR masters, scene-linear |
| 2. grade   | Blender OCIO (AgX → Display P3) | 16-bit RGB PNGs with ICC profile           |
| 3. stars   | numpy                           | display-space star overlay                 |
| 4. dither  | numpy                           | dithered PNGs (display space)              |
| 5. package | `wallpapper`                    | `.heic` with solar metadata                |

Note that each stage is runnable on its own.

## Requirements

- macOS (tested on Golden Gate)
- [Blender](https://www.blender.org/download/) 5.3+
- [Homebrew](https://brew.sh/)
- Dependencies installed: `brew install uv wallpapper libheif imagemagick`
- Swift toolchain for the ImageIO-based HEIC verification

Python dependencies are managed with `uv`, declared in `pyproject.toml`. Blender scripts (`render_sky.py`, `grade_sky.py`) use Blender's bundled Python and numpy instead, so they are run through `blender` rather than `uv`.

## Usage

I'd recommend replacing `run-01` with a more descriptive name throughout:

```bash
# 1. Render masters + review sheets
blender -b --factory-startup --python-exit-code 1 -P scripts/render_sky.py -- --tag run-01

# 2. Grade to 16-bit Display P3 PNGs
blender -b --factory-startup --python-exit-code 1 -P scripts/grade_sky.py -- --run out/run-01

# 3. Composite the night star field
uv run python scripts/add_stars.py --run out/run-01

# 4. Dither (reads png-stars/ when present)
uv run python scripts/dither_pngs.py --run out/run-01

# 5. Package
uv run python scripts/build_wallpaper.py --run out/run-01 --output out/run-01/wallpaper.heic

# Optional: verify the finished HEIC does not band
uv run python scripts/check_banding.py --run out/run-01 --heic out/run-01/wallpaper.heic
```

In Finder, right-click the output .heic file and choose "Set Desktop Picture" to apply it.

Useful flags:

- `--elevations=+20,0,-18` on steps 1, 2, 3 and 5 to work with a subset of image frames
- `--quality=0.99` on step 5 to use HEVC 4:2:0 when the machine's encoder lacks the 4:4:4 profile (the default is 1.0)
- `--sweep sky.aerosol_density=0.4,0.7,1.0 --sweep-elevation=0` to render a parameter grid as previews
- `--approve --tag <tag>` to record sign-off in a run

## Configuration

`config/sky.json` is the single source of truth that each script reads from. To experiment with different parameters, you can create a copy config file, or just adjust them in `sky.json` with a new `--tag` value, since each run records the exact config it was rendered with in its `manifest.json`.

| key                      | meaning                                                                              |
| ------------------------ | ------------------------------------------------------------------------------------ |
| `wallpaper.width/height` | exact-fit target, e.g. 2560×1664 (13" Air), 3024×1964 (14" Pro), 3456×2234 (16" Pro) |
| `sky.*`                  | base aerosol / air / ozone density, observer altitude, default sun azimuth           |
| `camera.*`               | fixed heading, vertical FOV, and the elevation of the bottom frame edge              |
| `sun_positions`          | frames: elevation, exposure, optional azimuth, and per-frame `sky` overrides         |
| `stars.*`                | night star count/seed, fade elevations, temperature/brightness model, halo           |
| `delivery.dither`        | dither amplitude (in 8-bit code steps), grain size, seed                             |

Note: `camera.frame_bottom_elevation_deg` must stay at or above 0.5° because the sky texture paints a ground hemisphere below the horizon and there is no masking layer.

## Review loop

Script #1 under [Usage](#usage) also writes a manifest, per-frame previews, and two labeled contact sheets: one at a fixed exposure, the other with each frame's configured exposure applied. `manifest.json` records every parameter, per-frame luminance statistics, and self-check results. Sun azimuth is verified by rendering the disc and locating it, and a luminance-jump test ensures the ground doesn't enter the frame.

## Output layout

```
out/<tag>/
  exr/                     masters, 32-bit float, Blender-native Linear Rec.709
  preview/{anchors,fixed}/ 512 px review PNGs, AgX / Display P3
  png/                     graded 16-bit Display P3
  png-stars/               same, plus the night star layer
  png-dithered/            same, plus dither
  contact-sheet-*.png      labelled grids
  manifest.json            config, checks, per-frame stats
  grade.json               exposure per frame, PNG facts
  stars.json               resolved star settings, catalog hash, per-frame fade
  dither.json              amplitude, grain, seed
  *.heic                   the wallpaper
```

`out/` is git-ignored and fully regenerable from `config/` + the scripts.

## Development

Formatting and linting use [Ruff](https://docs.astral.sh/ruff/) through uv:

```bash
uv run ruff format scripts tests
uv run ruff check scripts tests
```

The regression suite uses the standard library's `unittest` and needs no
Blender installation for the unit tests:

```bash
uv run python -m unittest discover -s tests -t .
```

An opt-in end-to-end test runs the full pipeline at 128×128. It needs Blender,
ImageMagick, wallpapper, Swift and the macOS Display P3 profile:

```bash
SOLAR_INTEGRATION=1 uv run python -m unittest tests.test_integration -v
```

## File structure

```
config/            sky.json (the only config)
scripts/
  sky_plan.py        pure config validation, frame planning and camera math
  sky_scene.py       Blender scene construction and camera application
  render_sky.py      batch renderer, contact sheets, manifest, sweeps
  grade_sky.py       AgX / Display P3 grade to 16-bit PNG (Blender)
  stars.py           deterministic star field model (numpy)
  add_stars.py       post-grade star compositor
  dither_pngs.py     display-space TPDF dither
  build_wallpaper.py wallpapper packaging + HEIC verification
  check_banding.py   per-frame banding statistics from a finished HEIC
  manifests.py       typed run/grade handoffs and PNG source selection
  png_checks.py      shared PNG handoff validation
  heic_items.py      ImageIO HEIC item decoder wrapper
  png_io.py          shared 16-bit PNG read/write
  png_util.py        PNG header parsing shared by the above
  pipeline.py        shared CLI, path and JSON helpers
  color.py           shared colorimetry constants (Rec.709 luma weights)
  wallpapper.py      wallpapper CLI wrapper and HEIC metadata parser
  contact_sheet.sh   labelled contact sheets with P3 tagging
  decode_heic_items.swift  ImageIO item decoder for verification
tests/             unit tests plus the opt-in end-to-end integration test
pyproject.toml     Python dependencies (numpy) and dev tooling (ruff)
uv.lock            locked dependency versions
.python-version    interpreter for `uv run` (3.13, matching Blender 5.3)
out/               generated artefacts (gitignored)
```

## Technical notes

- **Sun and camera convention.** `sun_rotation = R` places the sun at compass azimuth `R`, measured from +Y towards +X; a camera facing heading `H` is `rotation_euler = (90°, 0, −H)`. Both are asserted at render time.
- **Sun azimuth can change per altitude.** `sky.sun_azimuth_deg` is the default; a `sun_positions` entry's `azimuth_deg` can override it. The current config keeps every frame front-lit at azimuth 0; giving high-sun frames a different `azimuth_deg` (for example 180) turns them away from the aureole. The anti-solar sky is darker, so `sun_positions[].exposure_ev` is the place to rebalance those frames.
- **Sky settings can change per altitude.** A `sun_positions` entry may carry a `sky` object whose keys are shallow-merged over the base `sky` block. This allows, for example, a lower aerosol density on high-sun frames without changing the sunset frames. `sun_azimuth_deg` is base-only; use `azimuth_deg` for per-frame azimuth.
- **Masters are Linear Rec.709.** Blender ignores per-output linear colors for EXR, so the working space is recorded in the manifest. Float preserves out-of-gamut values as negative components, so nothing is lost by grading later.
- **Exposure is not baked in.** Per-frame exposure lives in `sun_positions[].exposure_ev` and is applied at grade time. It was tuned by eye: AgX desaturates as exposure rises, so brighter sky means less saturated sky, and brightness was preferred.
- **Dither happens in display space**, after AgX, because that is where the HEIC quantizes the gradient. It is TPDF and monochrome, so it reads as grain rather than color noise; noise is expensive for the encoder, which is why the dithered wallpaper is ~40 MB versus ~5 MB without.
- **Stars are a post-grade overlay.** `add_stars.py` generates one catalog from `stars.seed` and reuses it at every altitude, so star positions never move. Each star is a single integer pixel; a small Gaussian halo (σ 1.2 px, radius 4 px, peak 25%) supplies the glow. The layer is added in display space and scaled by a smoothstep fade across the configured `stars.fade` range (currently 0° to −20°), matching the reference canvas `lighter` blend and its opacity animation. Because the overlay happens after the grade, the per-frame exposure values do not brighten the stars at −24° relative to −18°.
- **Star color is computed, not tabulated.** Temperature is sampled from a log-normal (median 6000 K, σ 0.30 in log space, clipped to 2500–20000 K), converted through the Planckian locus to linear Display P3, then encoded with the sRGB transfer function. Brightness follows a power law, so most stars are faint and a few are bright.
- **The 1 px cores survive the HEIC.** The wallpaper is 10-bit 4:4:4 HEVC; a round trip at quality 70 and 95 preserved the single-pixel cores in testing. The wallpaper still needs to be exact-fit: macOS scaling would blur them.
- **Solar nodes cover the compass, not just the altitude.** macOS shows the node nearest the real sun's `(altitude, azimuth)`, so a single node per altitude would sit ~200° from the sun for most of the day and the nearest match would collapse onto the brightest frame. Each frame is therefore published at eight compass directions (45° apart). Wallpapper deduplicates repeated file names, so the HEIC still holds one image per altitude and only the metadata grows. The nodes are a deliberate fiction: the metadata claims the sun is wherever the real one is, which is what makes macOS track altitude alone.
- **`heif-convert` cannot verify color.** libheif ignores the embedded ICC profile; verification decodes through ImageIO instead (`scripts/decode_heic_items.swift`), which is also what macOS uses.
