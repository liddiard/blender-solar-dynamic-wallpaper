# Sky configuration reference

`config/sky.json` is the single source of truth for the wallpaper's look. The
[top-level README](../README.md) covers the pipeline and the commands; this file
documents every key in the config and what changing it actually does.

The render stage reads `sky.json` directly. Later stages do not: `grade_sky.py`,
`add_stars.py` and `dither_pngs.py` read the config snapshot embedded in
`<run>/manifest.json`. Editing `sky.json` after a render therefore has no effect
on that run — give the new look a new `run.tag` and re-render. The one exception
is `--glare-config` on `grade_sky.py`, an explicit override for tuning the glare
against existing masters; see the `glare` section.

## Conventions

- **Angles are degrees.** Solar elevations are altitudes above the horizon:
  negative is below it, positive is above.
- **Azimuth is measured from +Y towards +X**, clockwise when viewed from above.
  A camera with `heading_deg: 0` faces +Y, and the sun and camera use the same
  convention, so only their difference matters visually. A positive
  `sun_azimuth_deg` minus `heading_deg` puts the sun to the right of frame
  centre. The azimuth can be overridden per frame with `azimuth_deg`; see
  `sun_positions`.
- **Exposure is in stops (EV).** `+1` doubles linear light; `-1` halves it.
- **Density factors are relative to Blender's reference atmosphere**, where
  `1.0` corresponds roughly to urban air/aerosols/ozone.
- **Paths are relative to the repository root** unless absolute.
- JSON has no comments, so this document is the annotation layer.

## Which stage reads which block

| Block           | Required | Read by                         | Controls                                              |
| --------------- | -------- | ------------------------------- | ----------------------------------------------------- |
| `run`           | yes      | `render_sky.py`                 | Output directory and run name (no pixels)             |
| `render`        | yes      | `render_sky.py`                 | Cycles sampling and EXR master encoding               |
| `wallpaper`     | no       | `render_sky.py`, `grade_sky.py` | Master, grade and final wallpaper resolution          |
| `sky`           | yes      | `render_sky.py`                 | The physical sky model                                |
| `camera`        | yes      | `render_sky.py`                 | Framing and lens                                      |
| `sun_positions` | yes      | `render_sky.py`                 | Frames, exposure, per-frame azimuth and sky overrides |
| `preview`       | yes      | `render_sky.py`, `grade_sky.py` | Review previews **and the delivered grade**           |
| `stars`         | no       | `add_stars.py`                  | The post-grade night star overlay                     |
| `glare`         | no       | `grade_sky.py`                  | Solar glow composited during the grade                |
| `delivery`      | no       | `dither_pngs.py`                | Final display-space dither                            |

Within a required block, every key is read explicitly except
`camera.sensor_mm`, which defaults to `36.0`. Omitting a required key raises an
error before anything is rendered. The optional `stars`, `glare`, `delivery` and
`wallpaper` blocks fall back to built-in defaults; see their sections.

## `run`

| Option    | Current       | Meaning                                                                                                                                                        |
| --------- | ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tag`     | `"wallpaper"` | Run name. The run directory is `<out_dir>/<tag>`, and the tag also labels contact sheets, manifests and approvals. Overridable with `--tag` on the render CLI. |
| `out_dir` | `"out"`       | Root directory for all runs, resolved relative to the repository root. Later stages take an explicit `--run` path instead.                                     |

Run directories are deliberately immutable: `render_sky.py` refuses to write
into a directory that already has a `manifest.json` unless you pass `--force`.
Use a new tag to keep both looks.

## `render`

These settings control the scene-linear masters. The sky is an analytic world
background, so there is no stochastic sampling: `samples: 1` is exact, and
`samples` and `seed` have no effect on the image. There is likewise no noise for
`denoise` to remove. They remain exposed for provenance and in case non-sky
geometry is ever added.

| Option        | Current | Meaning                                                                                                                                                                                                                      |
| ------------- | ------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `samples`     | `1`     | Cycles samples per pixel. Higher values only cost time here.                                                                                                                                                                 |
| `seed`        | `0`     | Cycles sampling seed.                                                                                                                                                                                                        |
| `exr_codec`   | `"ZIP"` | EXR compression. Blender 5.3 accepts `NONE`, `ZIP`, `ZIPS`, `PIZ`, `RLE`, `PXR24`, `DWAA`, `DWAB`, `B44`, `B44A` and `HTJ2K`. `ZIP` is lossless and a good default; the `DWA` and `B44` families are lossy and much smaller. |
| `color_depth` | `32`    | Bits per EXR channel: `32` stores full float, `16` stores half float (smaller, less precision and a smaller exponent range). Masters are RGB, so there is no alpha channel.                                                  |
| `denoise`     | `false` | Cycles denoising. Irrelevant for an analytic background.                                                                                                                                                                     |

Masters are written in Blender's native working space (Linear Rec.709) as 32-bit
float RGB OpenEXRs. Exposure is not baked in; it is applied in the grade.

## `wallpaper`

| Option   | Current | Meaning                                                                  |
| -------- | ------- | ------------------------------------------------------------------------ |
| `width`  | `2560`  | Output width in pixels, used for masters, graded PNGs and the wallpaper. |
| `height` | `1664`  | Output height in pixels, same as above.                                  |

The size is an exact fit for the target display (2560×1664 is a 13-inch
MacBook Air) because macOS scaling would soften the single-pixel star cores.
Both dimensions must be at least 16.

This block drives more than the masters: `grade_sky.py` records it as the output
size, and the star catalog is sampled at this resolution. The preview PNGs are
the only exception — they are scaled down to fit `preview.max_size`.

The aspect ratio (`width / height`) changes only the horizontal framing. The
vertical field of view is fixed by `camera.vfov_deg`, so the vertical composition
is identical at any resolution.

> Legacy fallback: if `wallpaper` is omitted, the scripts use a square
> `render.resolution` value. That key predates the wallpaper-size block and is
> not present in the current config.

## `sky`

These map directly onto Blender's Sky Texture node with
`sky_type = "MULTIPLE_SCATTERING"`, the most accurate of Blender's sky models
because it accounts for multiple scattering bounces in the atmosphere. See the
[Blender Sky Texture documentation](https://docs.blender.org/manual/en/latest/render/shader_nodes/textures/sky.html)
for the physical descriptions.

| Option            | Current | Meaning                                                                                                                                                                                                                   |
| ----------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sun_disc`        | `false` | Enables the sun disc in the sky texture. It is off for delivery because the wallpaper contains sky only; the disc is also very bright and would clip in the display transform.                                            |
| `sun_size_deg`    | `0.545` | Angular diameter of the sun disc in degrees, if the disc is enabled. The real sun is about 0.53°.                                                                                                                         |
| `altitude_m`      | `0.0`   | Observer altitude above sea level in metres. `0` is a beach-level camera; raising it thins the atmosphere above the camera and changes sky brightness and colour.                                                         |
| `air_density`     | `2.0`   | Density of air molecules relative to Blender's reference. Drives Rayleigh scattering, hence how blue the sky is. `0` is no air.                                                                                           |
| `aerosol_density` | `0.8`   | Density of aerosol particles (water droplets). Controls haze, the warm glow around the sun, and how orange a low sun looks. `0` is no aerosols.                                                                           |
| `ozone_density`   | `0.2`   | Density of ozone molecules. Ozone absorbs some wavelengths and makes the sky appear bluer; it also shapes twilight colour. `0` is no ozone.                                                                               |
| `ground_albedo`   | `0.3`   | Fraction of light reflected from the planet surface back into the atmosphere. Even though the ground is below the frame, this still contributes light to the sky.                                                         |
| `sun_azimuth_deg` | `0.0`   | Default sun azimuth, mapped to Blender's `sun_rotation`. With `camera.heading_deg: 0`, a positive value puts the glow to the right of frame centre. A `sun_positions` entry can override it per frame with `azimuth_deg`. |

Notes:

- **The sun's elevation is not here.** It comes from each entry in
  `sun_positions`, which the renderer pushes into `sun_elevation` per frame.
- **The disc is temporarily enabled during self-check** regardless of
  `sun_disc`, so the renderer can locate it and verify the azimuth convention.
  The setting only controls whether the disc appears in the actual masters.
- **Only the azimuth difference matters.** Rotating the camera heading and the
  sun azimuth by the same amount produces the same image, because the sky model
  is rotationally symmetric about the zenith. This holds per frame.
- **The sun's azimuth can vary per frame.** `sky.sun_azimuth_deg` is the default;
  a `sun_positions` entry can override it with `azimuth_deg`. This keeps the
  warm, front-lit low sun while turning high-sun frames away from the aureole.
- **Any sky setting can be overridden per frame.** Add a `sky` object to a
  `sun_positions` entry and include only the keys that should differ from the
  base block. The override is shallow-merged over `sky`, so unspecified keys
  keep their base values. `sky.sun_azimuth_deg` is the exception: per-frame
  azimuth belongs in `azimuth_deg`, and setting it inside `sky` is rejected.
- **There is no separate aureole strength.** `aerosol_density` is the only Mie
  knob. It is global unless overridden, so a high-sun entry can lower
  `sky.aerosol_density` to clear the aureole without changing the sunsets.
- The current densities are art-directed, not meteorological measurements:
  `aerosol_density` below 1 clears the air, while `ozone_density` above 1
  deepens the blue. None of the `sky` values are range-validated, so keep
  densities non-negative, `ground_albedo` within 0–1, and `sun_size_deg`
  positive.

### How changes tend to read

Empirical mappings from the review loop; start here, then use a sweep to pick a
value:

| What you see                                       | First knob                                                                                                            |
| -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Sunset too orange or red                           | Lower `aerosol_density`; if it stays red, raise `ozone_density`.                                                      |
| Sunset too pale, grey or milky                     | Raise `aerosol_density`; check `air_density`.                                                                         |
| Daytime sky too cyan                               | Lower `ozone_density` or `air_density`.                                                                               |
| Daytime sky washed out by the sun's aureole        | Give high-elevation entries `azimuth_deg: 180` (sun behind the camera) and/or a lower `sky.aerosol_density` override. |
| One altitude needs a different sky balance         | Add a `sky` override to that `sun_positions` entry instead of changing the base block.                                |
| Warm band too high in frame                        | Lower `camera.frame_bottom_elevation_deg`.                                                                            |
| Warm band too low, or mostly empty sky             | Raise `camera.frame_bottom_elevation_deg`.                                                                            |
| Gradient feels compressed, colours change abruptly | Raise `camera.vfov_deg`.                                                                                              |
| Sun glow too centred, want it more diagonal        | Increase the difference between `azimuth_deg` and `heading_deg`.                                                      |
| Twilight muddy or crushed                          | Adjust `sun_positions[].exposure_ev`.                                                                                 |
| Banding visible                                    | Usually the 8-bit preview; check the EXR gradient before changing anything.                                           |

## `camera`

The camera is fixed at the origin for the whole sequence. Only four things are
configurable:

| Option                       | Current | Meaning                                                                                                                                                                 |
| ---------------------------- | ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `heading_deg`                | `0.0`   | Compass heading the camera faces, in the same convention as `sky.sun_azimuth_deg`. Normally left at 0; it only matters relative to the sun.                             |
| `vfov_deg`                   | `28.0`  | Vertical field of view in degrees. Must be between 0 and 170.                                                                                                           |
| `frame_bottom_elevation_deg` | `0.5`   | Elevation of the bottom edge of frame. This is the composition knob, not a raw pitch. Must be at least `0.5` so the sky texture's ground hemisphere stays out of frame. |
| `sensor_mm`                  | `36.0`  | Sensor dimension in millimetres, used to derive the focal length. Must be greater than 0 and at most 100.                                                               |

The renderer derives everything else:

- `pitch_deg = frame_bottom_elevation_deg + vfov_deg / 2`
- `frame_top_elevation_deg = frame_bottom_elevation_deg + vfov_deg`
- `lens_mm = (sensor_mm / 2) / tan(vfov_deg / 2)`, with `sensor_fit = "VERTICAL"`

For the current config that gives a pitch of 14.5°, a top edge at 28.5°, a
nominal 72.2 mm lens, and a horizontal field of view of about 42° at 2560×1664.

Because the focal length is derived from the field of view, **`sensor_mm` alone
does not change framing** — swapping it only changes the reported nominal lens.
The bottom-edge guard is structural: with `frame_bottom_elevation_deg: 0.5` or
higher, the ground cannot enter the frame.

## `sun_positions`

A non-empty list of solar positions, one per rendered frame, sorted by ascending
`elevation_deg`. Every entry is an object:

```json
[
  { "elevation_deg": -24, "exposure_ev": 5.2 },
  { "elevation_deg": 0, "exposure_ev": -3.44 },
  {
    "elevation_deg": 20,
    "azimuth_deg": 180,
    "exposure_ev": -4.92,
    "sky": { "aerosol_density": 0.35 }
  }
]
```

Required keys:

| Option          | Meaning                                                                |
| --------------- | ---------------------------------------------------------------------- |
| `elevation_deg` | Solar altitude for the frame. Must be unique across the list.          |
| `exposure_ev`   | Exposure in stops for this frame. Drives the review preview and grade. |

Optional keys:

| Option        | Meaning                                                                                                                                  |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `azimuth_deg` | Per-frame sun azimuth. Defaults to `sky.sun_azimuth_deg`.                                                                                |
| `sky`         | Object of per-frame sky overrides. Shallow-merged over the base `sky` block; omitted keys keep their base values. See the `sky` section. |

`elevation_deg` is the frame's identity in filenames, the manifest and the macOS
altitude metadata, so it must be unique. Entries must be in ascending order;
`render_sky.py` rejects an out-of-order list rather than sorting it silently.
The order here is the render and contact-sheet order; packaging later sorts
frames brightest-first.

Exposure values are linearly interpolated **in stops** between entries and
clamped outside the first and last entry. Over the current rendered range the
curve runs from `+5.2 EV` at −24° (brightening the dark twilight frame) to
`−5.07 EV` at 60° (pulling the bright daytime sky down), with the crossover
between −6° and −4°. The old `−90°` and `+90°` clamp anchors are gone; values
outside the rendered range clamp to the first or last frame's exposure.

The `sky` override is how one frame can differ from the base look without
changing every other frame. For example, a high-sun frame can use
`"sky": {"aerosol_density": 0.35}` to clear the aureole while the low sunsets
keep the base aerosol density. The override is shallow: only the keys you list
change. Unknown keys are rejected, and `sky.sun_azimuth_deg` is not allowed
inside the override — use `azimuth_deg` instead.

The per-frame exposure is stored in the manifest as `exposure_ev`, and
`grade_sky.py` applies exactly that value to the master. Changing an entry's
exposure therefore changes the delivered wallpaper, not just the review sheet;
re-render to regenerate the manifest. The manifest also reports
`suggested_ev_for_midgrey`, a diagnostic that says what exposure would place the
frame's mean luminance at 0.18. It is informational only.

Each entry produces one master, one pair of review previews (when previews are
enabled), and one entry in the run manifest. Frames are named from the elevation
with an explicit sign, e.g. `sky_e-024.000.exr` and `sky_e+020.000.exr`, so
lexical order equals numeric order.

If the jump from a front-lit frame to a back-lit one is too abrupt in the
wallpaper, add an intermediate entry such as
`{"elevation_deg": 7.5, "azimuth_deg": 90, "exposure_ev": -4.5}`. Exposure
interpolates automatically for ad-hoc elevations, but every configured entry
must carry its own `exposure_ev`.

Use `--elevations` on `render_sky.py`, `grade_sky.py`, `add_stars.py` or
`build_wallpaper.py` to work with a subset without editing the config. An ad-hoc
altitude passed to `render_sky.py` with `--elevations` that is not in this list
uses an interpolated exposure, the base `sky` settings and
`sky.sun_azimuth_deg`.

## `preview`

> **This block is not all preview-only.** `display_device`, `view_transform`,
> `look` and `gamma` define the **delivered** grade too. Only `enabled`,
> `max_size` and `fixed_ev` are review-only.

| Option           | Current        | Meaning                                                                                                                                                                               |
| ---------------- | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `enabled`        | `true`         | Render review previews and contact sheets. Masters and the manifest are still produced when false; only the previews and sheets are skipped.                                          |
| `max_size`       | `512`          | Longest edge of a preview PNG in pixels. The master is scaled down to fit; previews are never upscaled. Also used for sweep renders.                                                  |
| `display_device` | `"Display P3"` | Display colour space used for previews and for the graded PNGs. Must be a device exposed by Blender's OCIO config. `build_wallpaper.py` expects the final HEIC to be Display P3.      |
| `view_transform` | `"AgX"`        | Display transform (tone mapping) used for previews and the grade. AgX is Blender's modern filmic-style transform with a long highlight roll-off that desaturates very bright colours. |
| `look`           | `"None"`       | OCIO look applied on top of the view transform, such as an AgX contrast look. `"None"` means no additional look.                                                                      |
| `gamma`          | `1.0`          | Extra gamma correction applied after the display transform. `1.0` is neutral.                                                                                                         |
| `fixed_ev`       | `-5.4`         | Exposure in stops for the "fixed" contact sheet only. It shows the honest day-to-night luminance progression and is not used for grading.                                             |

Per-frame exposure is not configured here. It lives with the sun position in
`sun_positions[].exposure_ev`, so the altitude and its associated exposure are
edited together.

## `stars`

An optional block. When omitted, `stars.py` supplies defaults; when
`enabled: false`, `add_stars.py` does nothing. Stars are composited after the
grade, at the wallpaper resolution, in display space. They use one catalog
generated from `stars.seed` and reused at every altitude, so positions never
move between frames. They do **not** appear in `render_sky.py`'s previews or
contact sheets.

| Option    | Current | Meaning                                                          |
| --------- | ------- | ---------------------------------------------------------------- |
| `enabled` | `true`  | Whether the star layer is composited.                            |
| `count`   | `3000`  | Number of stars. Must be at least 1.                             |
| `seed`    | `1`     | Seed for positions, temperatures and brightnesses. Non-negative. |

### `stars.fade`

| Option                | Current | Meaning                                                                                                                                       |
| --------------------- | ------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `start_elevation_deg` | `-4.0`  | At or above this solar elevation, stars are invisible (fade factor 0).                                                                        |
| `full_elevation_deg`  | `-24.0` | At or below this elevation, stars are fully visible (fade factor 1). Must be lower than `start_elevation_deg`; between the two, a smoothstep. |

The same stars dim together; the fade does not reveal a subset. With the current
values, stars begin to appear just after sunset and reach full strength several
degrees below the end of astronomical twilight (−18°).

### `stars.temperature`

| Option      | Current   | Meaning                                                                                                                                                              |
| ----------- | --------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `median_k`  | `6000.0`  | Median colour temperature in kelvin of a log-normal distribution.                                                                                                    |
| `log_sigma` | `0.3`     | Standard deviation of the natural log of temperature. `0.3` is roughly a 35% multiplicative spread, giving a realistic mix of warm and blue stars. Must be positive. |
| `min_k`     | `2500.0`  | Lower clip in kelvin.                                                                                                                                                |
| `max_k`     | `20000.0` | Upper clip in kelvin.                                                                                                                                                |

Temperatures must satisfy `min_k < median_k < max_k`, and both clips must lie
within 1667–25000 K, the valid range of the Planckian-locus approximation used to
turn a temperature into a Display P3 colour. Star colour is computed from the
blackbody locus rather than read from a lookup table.

### `stars.brightness`

| Option  | Current | Meaning                                                                                                                                                               |
| ------- | ------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `min`   | `0.01`  | Linear brightness of the faintest star, in the range 0–1 (exclusive of 1).                                                                                            |
| `power` | `3.0`   | Skew of the brightness distribution. Brightness is sampled as `min + (1 - min) * U^power`, so larger values make most stars faint and a few bright. Must be positive. |

### `stars.halo`

| Option      | Current | Meaning                                                                                                                                                                                                  |
| ----------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `peak`      | `0.25`  | Peak brightness of the Gaussian halo as a fraction of the star's colour, in the range 0–1. The single-pixel core is always at full brightness; the halo is added on top. Set to `0` to disable the halo. |
| `sigma_px`  | `1.2`   | Standard deviation of the halo in pixels. Must be positive.                                                                                                                                              |
| `radius_px` | `4`     | Halo kernel half-width in pixels; `4` produces a 9×9 kernel. `0` limits the halo to the star's own pixel. Must be non-negative.                                                                          |

Each star occupies one integer pixel, with the halo spread around it. That is
deliberate: the 10-bit HEVC round trip preserves the cores when the wallpaper is
displayed at its exact size.

## `glare`

An optional block read by `grade_sky.py`. It composites a solar glow, a tight
starburst and long sun rays into the graded frame, in scene-linear space, before
the AgX / Display P3 transform. Because the glare is added before the tone curve,
its highlights roll off like the rest of the scene instead of clipping in
display space.

The block is **off unless it is present and `enabled`**: runs whose manifest
predates this feature keep grading exactly as they did. When enabled, the grade
adds light to the sky; it never adds the sun disc, and no hard-edged disc is
drawn. The visible core is just the brightest part of the glow.

| Option    | Current | Meaning                                                       |
| --------- | ------- | ------------------------------------------------------------- |
| `enabled` | `true`  | Whether `grade_sky.py` composites the glare.                  |

### `glare.source`

The glare reads a synthetic light source rather than the rendered sky. At and
above the horizon the sky itself exceeds Blender's default highlight threshold
almost everywhere, so feeding it to the Glare node would lift the whole frame.
Instead a small Gaussian is placed at the sun's projected position.

| Option      | Current             | Meaning                                                                                                                                     |
| ----------- | ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| `sigma_deg` | `0.7`               | Standard deviation of the source in degrees. It sets the size of the soft core; roughly 0.5-1.0° reads as a hazy sun, well under 5°.       |
| `intensity` | `4.0`               | Peak scene-linear radiance of the source. Raise it to make every glare layer brighter; the per-frame exposure still applies on top.        |
| `tint`      | `[1.0, 0.97, 0.92]` | Linear RGB tint of the source, which also tints the glow. Near-neutral values keep the sun white-warm.                                      |

The source is a smooth Gaussian with no edge, so it cannot produce a hard disc.
`intensity` and the two strengths below are multiplicative: with the glare node's
`Strength` capped at 1.0, use `intensity` when you need more light than the
strength alone can give.

### `glare.fog`

The broad soft glow, from Blender's Fog Glow model.

| Option       | Current | Meaning                                                                                                                       |
| ------------ | ------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `strength`   | `0.6`   | How much of the glow is added, in `0..1`. `0` disables this layer.                                                             |
| `size`       | `0.6`   | Relative spread, in `0.01..1`. Larger values spread the halo further across the frame; `1` covers the whole image.             |
| `threshold`  | `0.2`   | Scene-linear brightness below which the source contributes nothing. Must be under `source.intensity` to be visible.            |
| `smoothness` | `0.15`  | Width of the transition at the threshold, in `0..1`. Higher values soften the extraction edge.                                |

### `glare.streaks`

The tight starburst. Blender's Streaks glare is directional but short by
construction — its reach is capped at about a fifth of the frame — so it reads as
spikes around the core rather than rays across the sky. Use `glare.rays` for the
long beams.

| Option             | Current | Meaning                                                                                                                        |
| ------------------ | ------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `strength`         | `0.2`   | How much of the streak layer is added, in `0..1`. `0` disables this layer.                                                     |
| `count`            | `4`     | Number of evenly spaced rays, in `1..16`.                                                                                      |
| `angle_deg`        | `0.0`   | Direction of the first ray, in degrees from horizontal.                                                                        |
| `iterations`       | `5`     | Ray length and quality, in `2..5`. Each step roughly quadruples the reach, so `5` is much longer than `4`.                    |
| `fade`             | `0.9`   | Falloff along each ray, in `0.75..1`. Higher values keep the ends of the rays brighter.                                        |
| `color_modulation` | `0.1`   | Per-channel dispersion along the rays, in `0..1`. `0` is neutral white; higher values warm or cool the ray ends.               |

### `glare.rays`

The long beams. These are computed analytically and added to the sky in
scene-linear space, so they are not limited by the glare node's filter reach and
can cross most of the frame. The pattern is `count` beams around the sun, each
fading exponentially with distance and modulated in brightness so the result is
not a perfect pinwheel. The finished profile is blurred by `softness` so the beam
edges and their convergence at the sun stay gradual.

| Option         | Current | Meaning                                                                                                                                          |
| -------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `strength`     | `0.6`   | Peak scene-linear addition at the base of the beams, in `0..10`. This is the main visibility knob; `0` disables the layer.                       |
| `count`        | `12`    | Number of beams around the full circle, in `2..64`.                                                                                              |
| `rotation_deg` | `0.0`   | Rotation of the whole pattern, in degrees.                                                                                                       |
| `sharpness`    | `25.0`  | Angular tightness of each beam, in `1..200`. Higher values make narrower beams and more empty sky between them.                                  |
| `length`       | `0.5`   | Distance over which a beam decays to 37% of its peak, as a fraction of the frame height. Raise it for rays that reach the frame edges.           |
| `inner`        | `0.03`  | Radius around the sun where the beams fade in, as a fraction of the frame height. Keeps the pattern from spiking at the core.                    |
| `variation`    | `0.45`  | Per-beam brightness variation, in `0..1`. `0` is an even starburst; higher values make some beams much fainter than others.                       |
| `softness`     | `0.008` | Blur radius as a fraction of the frame height, in `0..0.1`. Softens the beam edges and their convergence at the sun; brightness is renormalised, so raising it blurs the rays without fading them. |

The beams are added before the AgX transform, so they roll off with the rest of
the sky instead of clipping. They are also multiplied by the same elevation and
off-frame fade as the rest of the glare.

If the rays are too faint raise `strength`; if they stop short raise `length`;
if the pattern looks too geometric raise `variation` and lower `sharpness` for
softer, wider beams. `sharpness` alone still leaves hard edges where the beams
converge at the sun, because they are only a few pixels apart there; raise
`softness` when they read as sharp spikes.

### `glare.fade`

Two independent fades control when the glare is allowed to appear.

| Option                      | Current | Meaning                                                                                                                                      |
| --------------------------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `start_elevation_deg`       | `-1.0`  | At or below this solar elevation the glare is off; the sun has set.                                                                          |
| `full_elevation_deg`        | `0.0`   | At or above this elevation the glare is at full strength. Must be above `start_elevation_deg`; a smoothstep joins the two.                   |
| `off_frame_margin`          | `0.06`  | Distance beyond the frame edge, as a fraction of the frame height, at which the glare has faded to nothing. Set to `0` to stop it at the edge. |

The frame fade starts at the edge, so a sun a little outside the frame keeps
most of its glow: at `0°` the sun sits about 2% of a frame height below the
bottom edge and keeps roughly three quarters of the effect, which is what makes
the sunset frames glow from just under the horizon.

### Tuning the glare

The glare is composited during the grade, so it can be tuned without rendering
new masters. Grading is about two seconds per frame, so a full sequence takes
well under a minute. `--run` is resolved from the repository root: it is
`out/run-01`, not `run-01`.

```bash
# Re-grade with the glare block from the live config, plus a review sheet
blender -b --factory-startup --python-exit-code 1 -P scripts/grade_sky.py -- \
  --run out/run-01 --glare-config config/sky.json --force \
  --sheet out/run-01/contact-sheet-glare.png
```

`--glare-config` accepts either a full config or a JSON file holding just a
`glare` block, and enables the effect unless the block says `"enabled": false`.
`--sheet` writes the same labelled grid used elsewhere in the review loop, from
the graded frames, with each frame's glare weight in the label.

The delivered wallpaper is built from the later stages, so a re-grade only
reaches the `.heic` after they are refreshed:

```bash
uv run python scripts/add_stars.py --run out/run-01 --force
uv run python scripts/dither_pngs.py --run out/run-01
uv run python scripts/build_wallpaper.py --run out/run-01 --output out/run-01/wallpaper.heic
```

Keep each look in its own run directory (copy `manifest.json` and point an `exr/`
symlink at the masters) so reviews are not overwritten. The render stage's own
previews and contact sheets show the base sky, not the glare, because the glare
is a grade-time effect; use `--sheet` instead.

The glare runs before `add_stars.py` and `dither_pngs.py`, so the star field and
the display-space dither land on top of it. The dither is monochrome and much
finer than the glow, so it does not blur or recolor the effect; the faintest ray
ends sit close to the dither and HEIC noise floor, which is why very low streak
strengths may read as texture rather than distinct rays.

## `delivery`

An optional block read by `dither_pngs.py`. The dither settings live under
`delivery.dither`, and the dither itself is applied in display space after the
grade and stars, because that is where the HEIC and the desktop compositor
quantise the smooth gradient. If `delivery` or `delivery.dither` is omitted, the
built-in defaults are `0.8` for `amplitude_lsb8`, `1` for `grain` and `0` for
`seed`.

### `delivery.dither`

| Option           | Current | Meaning                                                                                                                                                                                                                                                                    |
| ---------------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `amplitude_lsb8` | `0.8`   | Peak amplitude of the triangular noise in units of one 8-bit code step. `0.5` means ±half a step; `1.0` is textbook TPDF dither for 8-bit output. Converted to 16-bit code values for the PNG (`0.8` becomes about ±206 of 65535). Must be greater than 0 and at most 3.0. |
| `grain`          | `2`     | Noise cell size in pixels. The noise is generated on a coarser grid and repeated, which costs the HEVC encoder far fewer bits for the same amplitude. `1` is per-pixel grain.                                                                                              |
| `seed`           | `0`     | RNG seed. The generator is shared across the frame loop, so each frame receives a different noise realisation.                                                                                                                                                             |

The noise is monochrome (identical across R, G and B), so it reads as fine grain
rather than colour speckle. Values come from the run's manifest, not the live
config; use `--amplitude-lsb8`, `--grain` and `--seed` on `dither_pngs.py` to
override them for an existing run.

## Trying values without a full render

`render_sky.py` can sweep one or two parameters at a single elevation and write a
preview grid, which is much faster than changing the config and rendering the
whole sequence:

```bash
blender -b --factory-startup --python-exit-code 1 -P scripts/render_sky.py -- \
  --sweep sky.aerosol_density=0.3,0.5,0.8 --sweep-elevation=-2 --tag sweep-aerosol
```

Only these paths can be swept, because everything else would need scene surgery:

- `sky.aerosol_density`, `sky.air_density`, `sky.ozone_density`
- `sky.altitude_m`, `sky.ground_albedo`, `sky.sun_azimuth_deg`
- `camera.heading_deg`, `camera.vfov_deg`,
  `camera.frame_bottom_elevation_deg`

Every other change needs a config edit and a new run tag. Sweeps render previews
only; they never write masters. The one exception is the `glare` block, which is
grade-time: edit it and re-grade with `--glare-config` instead (see
[Tuning the glare](#tuning-the-glare)).

Sweeps use the azimuth scheduled for `--sweep-elevation`, so a sweep at 20° sees
the same anti-solar light as the delivered frame. If the sweep axis is
`sky.sun_azimuth_deg`, the swept value overrides the schedule so azimuth can
still be explored directly. Swept `sky.*` values also take precedence over that
frame's per-frame overrides for the swept key, so a sweep remains useful on a
frame whose `sky` object overrides the same setting.

## Coupled settings worth remembering

- **Sun position is a relationship**: `azimuth_deg - heading_deg`. Changing both
  by the same amount changes nothing.
- **Sun azimuth is per frame**: `sky.sun_azimuth_deg` is the default; a
  `sun_positions` entry's `azimuth_deg` overrides it. The low-altitude and
  high-altitude frames can therefore use different light directions.
- **Sky settings can be per frame**: a `sun_positions` entry's `sky` object is
  shallow-merged over the base block. Use it when one altitude needs a different
  aerosol/ozone balance than the rest; use the base block when all frames should
  move together.
- **Anti-solar frames are darker**: turning the sun behind the camera removes
  the aureole but also lowers the frame's luminance. Re-check
  `sun_positions[].exposure_ev` above 10° if the high-sun frames feel
  underexposed.
- **Framing is two numbers**: `frame_bottom_elevation_deg` and `vfov_deg`. The
  top edge is their sum, and the pitch is the bottom plus half the field of view
  (equivalently, halfway between the bottom and top edges).
- **Exposure is per frame**: `sun_positions[].exposure_ev` drives both the review
  sheet and the grade, interpolated in stops for ad-hoc elevations.
  `preview.fixed_ev` drives only the second sheet.
- **Resolution is shared**: `wallpaper.width/height` sizes the masters, the
  graded PNGs, the star field and therefore the HEIC. Changing it changes the
  star pattern's pixel layout too.
- **Colour settings are delivery settings**: `display_device`,
  `view_transform`, `look` and `gamma` must be what you want in the wallpaper,
  not just what looks good in the preview.
