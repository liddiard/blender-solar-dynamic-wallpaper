# Solar Dynamic Wallpaper

Generates a macOS **solar dynamic wallpaper**, a desktop background that follows the actual sun. It aims to be fairly close to photorealistic, as opposed to macOS's [built-in "Solar Gradients" wallpaper](https://24hourwallpaper.com/24hourios/?w=gradient), which features a excessively saturated daytime sky. It's rendered using [Blender's Multiple Scattering sky model](https://docs.blender.org/manual/en/5.0/render/shader_nodes/textures/sky.html) rather than hand-painted gradients.

The result is a fixed-heading, sky-only gradient without ground or a sun disc. There's also warm horizon band that grows and shrinks as the sun moves. Composition is "art-directed" (constant sun azimuth, not a real ephemeris), so morning and evening share the same sequence.

## Pipeline

| stage      | tool                            | output                                     |
| ---------- | ------------------------------- | ------------------------------------------ |
| 1. render  | Blender 5.3 / Cycles            | 32-bit float OpenEXR masters, scene-linear |
| 2. grade   | Blender OCIO (AgX → Display P3) | 16-bit RGB PNGs with ICC profile           |
| 3. dither  | numpy                           | dithered PNGs (display space)              |
| 4. package | `wallpapper`                    | `.heic` with solar metadata                |

Note that each stage is runnable on its own.

Masters stay scene-linear so the look can be regraded without re-rendering. A single sky frame renders in well under a second on a MacBook Air M3, so the whole batch renders in a few seconds.

## Requirements

- macOS (ColorSync, ImageIO)
- [Blender](https://www.blender.org/download/) 5.3+
- [Homebrew](https://brew.sh/)
- Dependencies installed: `brew install uv wallpapper libheif imagemagick`
- Swift toolchain for the ImageIO-based HEIC verification

## Usage

I'd recommend replacing `run-01` with a more descriptive name throughout:

```bash
# 1. Render masters + review sheets
blender -b --factory-startup --python-exit-code 1 -P scripts/render_sky.py -- --tag run-01

# 2. Grade to 16-bit Display P3 PNGs
blender -b --factory-startup --python-exit-code 1 -P scripts/grade_sky.py -- --run out/run-01

# 3. Dither (settings come from config/sky.json)
uv run --with numpy python3 scripts/dither_pngs.py --run out/run-01

# 4. Package
python3 scripts/build_wallpaper.py --run out/run-01 --output out/run-01/wallpaper.heic

# Optional: verify the finished HEIC does not band
python3 scripts/check_banding.py --run out/run-01 --heic out/run-01/wallpaper.heic
```

In Finder, right-click the output .heic file and choose "Set Desktop Picture" to apply it.

Useful flags: `--elevations=+20,0,-18` on steps 1, 2 and 4 to work with a subset; `--sweep sky.aerosol_density=0.4,0.7,1.0 --sweep-elevation=0` to render a parameter grid as previews; `--approve --tag <tag>` to record sign-off in a run.

## Configuration

`config/sky.json` is the single source of truth — everything downstream sizes itself from it. To experiment with different parameters, I recommend creating a copy config file, or you can tune them in place with a new `--tag`, since each run records the exact config it was rendered with in its `manifest.json` (along with a hash of it, so a run can always be traced back to its inputs).

| key                        | meaning                                                                              |
| -------------------------- | ------------------------------------------------------------------------------------ |
| `wallpaper.width/height`   | exact-fit target, e.g. 2560×1664 (13" Air), 3024×1964 (14" Pro), 3456×2234 (16" Pro) |
| `sky.*`                    | aerosol / air / ozone density, observer altitude, sun azimuth                        |
| `camera.*`                 | fixed heading, vertical FOV, and the elevation of the bottom frame edge              |
| `elevations_deg`           | the frames to render and their solar altitudes                                       |
| `preview.exposure_anchors` | the day→night exposure curve; also what the grade uses                               |
| `delivery.dither`          | dither amplitude (in 8-bit code steps), grain size, seed                             |

Note: `camera.frame_bottom_elevation_deg` must stay at or above 0.5°: the sky texture paints a ground hemisphere below the horizon and there is no masking layer.

## Review loop

Step 1 also writes a manifest, per-frame previews, and two labelled contact sheets (one with the exposure curve applied, one at a fixed exposure to show the true day-to-night progression). `manifest.json` records every parameter, per-frame luminance statistics, and the self-check results — sun azimuth is verified by rendering the disc and locating it, and a luminance-jump test ensures the ground never enters the frame.

## Output layout

```
out/<tag>/
  exr/                     masters, 32-bit float, Blender-native Linear Rec.709
  preview/{anchors,fixed}/ 512 px review PNGs, AgX / Display P3
  png/                     graded 16-bit Display P3
  png-dithered/            same, plus dither
  contact-sheet-*.png      labelled grids
  manifest.json            config, checks, per-frame stats
  grade.json               exposure per frame, PNG facts
  dither.json              amplitude, grain, seed
  *.heic                   the wallpaper
```

`out/` is gitignored and fully regenerable from `config/` plus the scripts.

## Technical notes

- **Sun and camera convention.** `sun_rotation = R` places the sun at compass azimuth `R`, measured from +Y towards +X; a camera facing heading `H` is `rotation_euler = (90°, 0, −H)`. Both are asserted at render time.
- **Masters are Linear Rec.709.** Blender ignores per-output linear colors for EXR, so the working space is recorded in the manifest. Float preserves out-of-gamut values as negative components, so nothing is lost by grading later.
- **Exposure is not baked in.** Anchors live under `preview.` and are applied at grade time. They were tuned by eye: AgX desaturates as exposure rises, so brighter sky means less saturated sky, and brightness was preferred.
- **Dither happens in display space**, after AgX, because that is where the HEIC quantizes the gradient. It is TPDF and monochrome, so it reads as grain rather than colour noise; noise is expensive for the encoder, which is why the dithered wallpaper is ~40 MB versus ~5 MB without.
- **Solar nodes cover the compass, not just the altitude.** macOS shows the
  node nearest the real sun's `(altitude, azimuth)`, so a single node per
  altitude would sit ~200° from the sun for most of the day and the nearest
  match would collapse onto the brightest frame. Each frame is therefore
  published at eight compass directions (45° apart). Wallpapper deduplicates
  repeated file names, so the HEIC still holds one image per altitude and only
  the metadata grows. The nodes are a deliberate fiction: the render keeps the
  sun at a fixed 25° for composition, and the metadata claims it is wherever
  the real sun is, which is what makes macOS track altitude alone.
- **No appearance variants.** `wallpapper` resolves the `light`/`dark` indices
  against manifest positions rather than image indices, which only works when
  every image appears once — not the case now. They are optional, and the
  working wallpapers this format is modelled on omit them too.
- **`heif-convert` cannot verify colour.** libheif ignores the embedded ICC profile; verification decodes through ImageIO instead (`scripts/decode_heic_items.swift`), which is also what macOS uses.

## File structure

```
config/            sky.json (the only config)
docs/              design notes and the wider pipeline plan
scripts/
  sky_scene.py       scene + camera math, config validation (Blender)
  render_sky.py      batch renderer, contact sheets, manifest, sweeps
  grade_sky.py       AgX / Display P3 grade to 16-bit PNG (Blender)
  dither_pngs.py     display-space TPDF dither
  build_wallpaper.py wallpapper packaging + HEIC verification
  check_banding.py   per-frame banding statistics from a finished HEIC
  png_util.py        PNG header parsing shared by the above
  contact_sheet.sh   labelled contact sheets with P3 tagging
  decode_heic_items.swift  ImageIO item decoder for verification
out/               generated artefacts (gitignored)
```
