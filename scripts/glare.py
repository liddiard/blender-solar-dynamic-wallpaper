"""Deterministic solar glare model for the graded sky masters.

Pure functions: no I/O, no Blender. The compositor wiring in `glare_scene.py`
turns the settings resolved here into node trees; `grade_sky.py` owns the loop
and the per-frame bookkeeping.

The glare is driven by a synthetic source, not by the rendered sky. The sky is
a broad atmospheric gradient that would exceed the highlight threshold almost
everywhere at and above the horizon, so the source is a small Gaussian placed
at the projected sun position instead. That keeps the effect local to the sun
and lets it reach into the frame from just outside it. The long radiating rays
are analytic and added to the sky separately, because Blender's streak filter
cannot reach across the frame.

Angles cross the config boundary in degrees; radians appear only where the
projection maths needs them.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

# `enabled` defaults to False so runs whose config predates this feature grade
# exactly as they did before. `config/sky.json` opts in explicitly.
DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "source": {
        "sigma_deg": 0.7,
        "intensity": 4.0,
        "tint": (1.0, 0.97, 0.92),
    },
    "fog": {
        "strength": 0.6,
        "size": 0.6,
        "threshold": 0.2,
        "smoothness": 0.15,
    },
    "streaks": {
        "strength": 0.2,
        "count": 4,
        "angle_deg": 0.0,
        "iterations": 5,
        "fade": 0.9,
        "color_modulation": 0.1,
    },
    "rays": {
        "strength": 0.6,
        "count": 12,
        "rotation_deg": 0.0,
        "sharpness": 25.0,
        "length": 0.5,
        "inner": 0.03,
        "variation": 0.45,
        "softness": 0.008,
    },
    "fade": {
        "start_elevation_deg": -1.0,
        "full_elevation_deg": 0.0,
        "off_frame_margin": 0.06,
    },
}


@dataclass(frozen=True)
class SunProjection:
    """Where the sun lands in the frame, in normalized device coordinates.

    `outside_px` is the Euclidean distance from the point to the nearest edge of
    the frame, in pixels; zero anywhere inside the frame.
    """

    ndc_x: float
    ndc_y: float
    outside_px: float
    in_front: bool


def resolve_settings(config: Mapping[str, Any]) -> dict[str, Any]:
    """Merge the optional `glare` config block over the defaults."""
    provided = config.get("glare", {})
    if not isinstance(provided, Mapping):
        raise TypeError(f"config.glare must be an object (got {provided!r})")

    settings: dict[str, Any] = {}
    for key, default in DEFAULT_SETTINGS.items():
        value = provided.get(key, default)
        if isinstance(default, dict):
            if not isinstance(value, Mapping):
                raise TypeError(f"glare.{key} must be an object (got {value!r})")
            block = dict(value)
            if "tint" in default:
                block["tint"] = tuple(block.get("tint", default["tint"]))
            settings[key] = {**default, **block}
        else:
            settings[key] = value
    return settings


def _require_number(value: Any, name: str) -> float:
    """Return `value` as a finite float, rejecting bools and strings."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number (got {value!r})")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} is not finite: {value!r}")
    return number


def _require_range(value: Any, name: str, low: float, high: float) -> float:
    """Return `value` as a float constrained to the closed `[low, high]` range."""
    number = _require_number(value, name)
    if not low <= number <= high:
        raise ValueError(f"{name} must fall in [{low}, {high}] (got {number})")
    return number


def validate_settings(settings: Mapping[str, Any]) -> None:
    """Raise `ValueError` or `TypeError` if the glare settings are unusable."""
    if not isinstance(settings["enabled"], bool):
        raise TypeError("glare.enabled must be a boolean")

    source = settings["source"]
    if not 0.0 < _require_number(source["sigma_deg"], "glare.source.sigma_deg") <= 5.0:
        raise ValueError("glare.source.sigma_deg must fall in (0, 5] degrees")
    _require_number(source["intensity"], "glare.source.intensity")
    if float(source["intensity"]) <= 0.0:
        raise ValueError("glare.source.intensity must be positive")
    tint = source["tint"]
    if isinstance(tint, (str, bytes)) or not isinstance(tint, Sequence):
        raise TypeError("glare.source.tint must be a list of three numbers")
    if len(tint) != 3:
        raise ValueError("glare.source.tint must have three components")
    if any(_require_number(value, "glare.source.tint") < 0.0 for value in tint):
        raise ValueError("glare.source.tint components must be non-negative")

    fog = settings["fog"]
    _require_range(fog["strength"], "glare.fog.strength", 0.0, 1.0)
    _require_range(fog["size"], "glare.fog.size", 0.01, 1.0)
    _require_number(fog["threshold"], "glare.fog.threshold")
    if float(fog["threshold"]) <= 0.0:
        raise ValueError("glare.fog.threshold must be positive")
    _require_range(fog["smoothness"], "glare.fog.smoothness", 0.0, 1.0)

    streaks = settings["streaks"]
    _require_range(streaks["strength"], "glare.streaks.strength", 0.0, 1.0)
    count = _require_range(streaks["count"], "glare.streaks.count", 1, 16)
    if count != int(count):
        raise ValueError("glare.streaks.count must be a whole number")
    _require_number(streaks["angle_deg"], "glare.streaks.angle_deg")
    iterations = _require_range(streaks["iterations"], "glare.streaks.iterations", 2, 5)
    if iterations != int(iterations):
        raise ValueError("glare.streaks.iterations must be a whole number")
    _require_range(streaks["fade"], "glare.streaks.fade", 0.75, 1.0)
    _require_range(
        streaks["color_modulation"], "glare.streaks.color_modulation", 0.0, 1.0
    )

    rays = settings["rays"]
    _require_range(rays["strength"], "glare.rays.strength", 0.0, 10.0)
    ray_count = _require_range(rays["count"], "glare.rays.count", 2, 64)
    if ray_count != int(ray_count):
        raise ValueError("glare.rays.count must be a whole number")
    _require_number(rays["rotation_deg"], "glare.rays.rotation_deg")
    _require_range(rays["sharpness"], "glare.rays.sharpness", 1.0, 200.0)
    _require_range(rays["length"], "glare.rays.length", 0.01, 3.0)
    _require_range(rays["inner"], "glare.rays.inner", 0.0, 0.5)
    _require_range(rays["variation"], "glare.rays.variation", 0.0, 1.0)
    _require_range(rays["softness"], "glare.rays.softness", 0.0, 0.1)

    fade = settings["fade"]
    start = _require_number(
        fade["start_elevation_deg"], "glare.fade.start_elevation_deg"
    )
    full = _require_number(fade["full_elevation_deg"], "glare.fade.full_elevation_deg")
    if start >= full:
        raise ValueError(
            "glare.fade.start_elevation_deg must be below glare.fade.full_elevation_deg"
        )
    _require_range(fade["off_frame_margin"], "glare.fade.off_frame_margin", 0.0, 0.5)


def has_visible_layer(settings: Mapping[str, Any]) -> bool:
    """Whether the settings would add any light at full weight."""
    if not bool(settings["enabled"]):
        return False
    return (
        float(settings["fog"]["strength"]) > 0.0
        or float(settings["streaks"]["strength"]) > 0.0
        or float(settings["rays"]["strength"]) > 0.0
    )


def smoothstep(edge0: float, edge1: float, value: float) -> float:
    """Hermite smoothstep; flat at both ends and monotonic between them."""
    if edge1 == edge0:
        return 0.0 if value < edge0 else 1.0
    t = min(1.0, max(0.0, (value - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def project_sun(
    camera: Mapping[str, Any],
    azimuth_deg: float,
    elevation_deg: float,
    width: int,
    height: int,
) -> SunProjection:
    """Project a sky direction through the run's camera into device coordinates.

    Mirrors `sky_scene.CameraPlan.rotation_euler`: Blender cameras look down
    local -Z after a +90 degree X rotation, with the heading applied about Z.
    Doing the rotation by hand keeps this module free of `bpy`.
    """
    azimuth = math.radians(float(azimuth_deg))
    elevation = math.radians(float(elevation_deg))
    direction = (
        math.sin(azimuth) * math.cos(elevation),
        math.cos(azimuth) * math.cos(elevation),
        math.sin(elevation),
    )

    heading = math.radians(float(camera["heading_deg"]))
    pitch = math.radians(90.0 + float(camera["pitch_deg"]))
    # R = Rz(-heading) * Rx(90 + pitch); camera space is R^T * direction.
    x = math.cos(heading) * direction[0] - math.sin(heading) * direction[1]
    y = math.sin(heading) * direction[0] + math.cos(heading) * direction[1]
    z = direction[2]
    y_camera = math.cos(pitch) * y + math.sin(pitch) * z
    z_camera = -math.sin(pitch) * y + math.cos(pitch) * z
    if z_camera >= 0.0:
        return SunProjection(ndc_x=0.5, ndc_y=0.5, outside_px=0.0, in_front=False)

    half_height = math.tan(math.radians(float(camera["vfov_deg"])) / 2.0)
    half_width = half_height * (width / float(height))
    u = x / -z_camera
    v = y_camera / -z_camera
    ndc_x = 0.5 + 0.5 * u / half_width
    ndc_y = 0.5 + 0.5 * v / half_height

    pixel_x = ndc_x * width
    pixel_y = ndc_y * height
    outside_x = max(0.0, -pixel_x, pixel_x - width)
    outside_y = max(0.0, -pixel_y, pixel_y - height)
    return SunProjection(
        ndc_x=ndc_x,
        ndc_y=ndc_y,
        outside_px=math.hypot(outside_x, outside_y),
        in_front=True,
    )


def source_radius_px(
    settings: Mapping[str, Any], camera: Mapping[str, Any], height: int
) -> float:
    """Gaussian sigma of the source in pixels at the master resolution."""
    sigma = math.radians(float(settings["source"]["sigma_deg"]))
    return (
        sigma * (height / 2.0) / math.tan(math.radians(float(camera["vfov_deg"])) / 2.0)
    )


def padding_px(
    settings: Mapping[str, Any], camera: Mapping[str, Any], height: int
) -> int:
    """Symmetric canvas padding that can hold the source just off-frame.

    The source may sit `off_frame_margin` of a frame height outside the edge, so
    the padding has to cover that plus the source's own footprint. It is rounded
    up to a multiple of eight to keep the canvas arithmetic tidy.
    """
    margin = float(settings["fade"]["off_frame_margin"]) * height
    footprint = 4.0 * source_radius_px(settings, camera, height)
    needed = math.ceil(margin + footprint + 8.0)
    return 8 * ((needed + 7) // 8)


def frame_weight(
    projection: SunProjection,
    elevation_deg: float,
    settings: Mapping[str, Any],
    height: int,
) -> float:
    """Fraction of the glare to apply, from 0 to 1, for one frame.

    Two independent fades multiply: one following the sun below the horizon, so
    a set sun adds no lens glare, and one following the sun beyond the frame
    edge, so the glow does not appear from arbitrarily far outside the picture.
    """
    if not projection.in_front:
        return 0.0
    fade = settings["fade"]
    horizon = smoothstep(
        float(fade["start_elevation_deg"]),
        float(fade["full_elevation_deg"]),
        elevation_deg,
    )
    margin = float(fade["off_frame_margin"]) * height
    if margin <= 0.0:
        visibility = 1.0 if projection.outside_px <= 0.0 else 0.0
    else:
        visibility = 1.0 - smoothstep(0.0, margin, projection.outside_px)
    return horizon * visibility


def spot_position_px(
    projection: SunProjection, padding: int, width: int, height: int
) -> tuple[float, float]:
    """Source centre in the padded canvas, with the origin at the bottom left.

    Normalized coordinates run over the frame, not over the padded canvas, so
    the padding is added on the outside.
    """
    return (
        padding + projection.ndc_x * width,
        padding + projection.ndc_y * height,
    )


def _take_axis(values: np.ndarray, start: int, stop: int, axis: int) -> np.ndarray:
    """Slice `values` along one axis without rebuilding index tuples at call sites."""
    index = [slice(None)] * values.ndim
    index[axis] = slice(start, stop)
    return values[tuple(index)]


def _box_blur_axis(values: np.ndarray, radius: int, axis: int) -> np.ndarray:
    """Mean over a `2 * radius + 1` window along one axis, edge-clamped."""
    width = 2 * radius + 1
    padding = [(0, 0)] * values.ndim
    padding[axis] = (radius, radius)
    padded = np.pad(values, padding, mode="edge")

    leading_shape = list(values.shape)
    leading_shape[axis] = 1
    leading = np.zeros(leading_shape, dtype=np.float32)
    cumulative = np.cumsum(
        np.concatenate((leading, padded), axis=axis), axis=axis, dtype=np.float32
    )

    size = values.shape[axis]
    upper = _take_axis(cumulative, width, width + size, axis)
    lower = _take_axis(cumulative, 0, size, axis)
    return (upper - lower) / width


def _blur_profile(profile: np.ndarray, sigma_px: float) -> np.ndarray:
    """Approximate a Gaussian blur with three box passes on each axis."""
    radius = max(1, round(sigma_px))
    result = profile
    for _ in range(3):
        result = _box_blur_axis(_box_blur_axis(result, radius, 0), radius, 1)
    return result


def fill_rays(
    layer: np.ndarray,
    centre_x: float,
    centre_y: float,
    settings: Mapping[str, Any],
    weight: float,
) -> None:
    """Add long radial sun rays to a scene-linear RGB layer, in place.

    The rays are analytic rather than convolved: an n-fold angular pattern with
    a soft inner ramp and an exponential radial decay. `length` is the decay
    distance as a fraction of the frame height, so rays can reach most of the
    frame regardless of resolution. `variation` breaks the perfect pinwheel by
    modulating each beam with low-frequency harmonics. `softness` blurs the
    finished profile, which is what stops the beams reading as hard spikes where
    they converge at the sun.

    The layer is the frame itself (no padding), with the origin at the bottom
    left and the centre in the same pixel coordinates.
    """
    rays = settings["rays"]
    strength = float(rays["strength"]) * float(weight)
    if strength <= 0.0:
        return

    frame_height, frame_width = layer.shape[:2]
    offsets_x = (
        np.arange(frame_width, dtype=np.float32) + 0.5 - centre_x
    ) / frame_height
    offsets_y = (
        np.arange(frame_height, dtype=np.float32) + 0.5 - centre_y
    ) / frame_height
    delta_x = offsets_x[None, :]
    delta_y = offsets_y[:, None]

    radius = np.hypot(delta_y, delta_x)
    angle = np.arctan2(delta_y, delta_x) - math.radians(float(rays["rotation_deg"]))
    lobes = np.abs(np.cos(0.5 * int(rays["count"]) * angle)) ** float(rays["sharpness"])
    variation = 1.0 + float(rays["variation"]) * (
        0.5 * np.sin(3.0 * angle + 0.7)
        + 0.3 * np.sin(5.0 * angle + 2.1)
        + 0.2 * np.sin(7.0 * angle + 4.3)
    )
    inner = np.clip(radius / max(float(rays["inner"]), 1e-4), 0.0, 1.0) ** 2
    decay = np.exp(-radius / float(rays["length"]))

    profile = strength * lobes * variation * inner * decay
    softness = float(rays["softness"]) * frame_height
    if softness > 0.0:
        # Blurring spreads each beam, which lowers its peak. Rescale so
        # `softness` only changes the edge falloff, not how visible the rays are.
        peak = float(profile.max())
        profile = _blur_profile(profile, softness)
        blurred_peak = float(profile.max())
        if peak > 0.0 and blurred_peak > 0.0:
            profile *= peak / blurred_peak
    tint = np.asarray(settings["source"]["tint"], dtype=np.float32)
    layer[..., :3] += profile[..., None] * tint


def fill_spot(
    layer: np.ndarray,
    centre_x: float,
    centre_y: float,
    sigma_px: float,
    intensity: float,
    tint: Sequence[float],
) -> None:
    """Write a Gaussian spot into an RGBA float layer, in place.

    The layer is the padded canvas with the origin at the bottom left, matching
    Blender's pixel order. Only a four-sigma box is evaluated; the rest of the
    layer is cleared. Alpha is left at one so the compositor treats the source
    as opaque.
    """
    height, width = layer.shape[:2]
    layer[:, :, :3] = 0.0
    layer[:, :, 3] = 1.0

    reach = 4.0 * sigma_px
    x0 = max(0, math.floor(centre_x - reach))
    x1 = min(width, math.ceil(centre_x + reach) + 1)
    y0 = max(0, math.floor(centre_y - reach))
    y1 = min(height, math.ceil(centre_y + reach) + 1)
    if x0 >= x1 or y0 >= y1:
        return

    offsets_x = (np.arange(x0, x1, dtype=np.float32) + 0.5 - centre_x) / sigma_px
    offsets_y = (np.arange(y0, y1, dtype=np.float32) + 0.5 - centre_y) / sigma_px
    profile = np.exp(-0.5 * (offsets_y[:, None] ** 2 + offsets_x[None, :] ** 2))
    layer[y0:y1, x0:x1, :3] = (profile * intensity)[:, :, None] * np.asarray(
        tint, dtype=np.float32
    )
