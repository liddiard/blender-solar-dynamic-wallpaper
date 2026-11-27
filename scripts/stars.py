"""Deterministic night-sky star field for the graded frames.

Pure numpy functions: no I/O, no Blender. The star catalog is generated once
per run and reused for every solar elevation, so star positions never move
between frames. The layer is built at full fade and scaled per frame by
`fade_factor`.

Star colors come from the Planckian locus rather than a lookup table. The
temperature distribution is a log-normal, which gives a realistic mix of warm
and blue stars without the reference implementation's 742-entry RGB array.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

# Display P3 uses the sRGB transfer function.
# XYZ (D65) to linear Display P3, from the Display P3 specification.
XYZ_TO_LINEAR_P3 = np.array(
    [
        [2.493496911941425, -0.9313836179191239, -0.40271078445071684],
        [-0.8294889695615747, 1.7626640603183463, 0.023624685841943577],
        [0.03584583024378447, -0.07617238926804182, 0.9568845240076872],
    ],
    dtype=np.float64,
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "count": 4000,
    "seed": 0,
    "fade": {
        "start_elevation_deg": -4.0,
        "full_elevation_deg": -18.0,
    },
    "temperature": {
        "median_k": 6000.0,
        "log_sigma": 0.30,
        "min_k": 2500.0,
        "max_k": 20000.0,
    },
    "brightness": {
        "min": 0.01,
        "power": 3.0,
    },
    "halo": {
        "peak": 0.25,
        "sigma_px": 1.2,
        "radius_px": 4,
    },
}


@dataclass(frozen=True)
class StarCatalog:
    """One star per entry, in display P3 at its intrinsic brightness."""

    x: np.ndarray
    y: np.ndarray
    temperature_k: np.ndarray
    brightness: np.ndarray
    display_color: np.ndarray


def resolve_settings(config: Mapping[str, Any]) -> dict[str, Any]:
    """Merge the optional `stars` config block over the defaults."""
    provided = config.get("stars", {})
    settings: dict[str, Any] = {}
    for key, default in DEFAULT_SETTINGS.items():
        if isinstance(default, dict):
            settings[key] = {**default, **provided.get(key, {})}
        else:
            settings[key] = provided.get(key, default)
    return settings


def validate_settings(settings: Mapping[str, Any]) -> None:
    """Raise `ValueError` if the star settings are unusable."""
    count = int(settings["count"])
    if count < 1:
        raise ValueError("stars.count must be at least 1")
    if int(settings["seed"]) < 0:
        raise ValueError("stars.seed must be non-negative")

    fade = settings["fade"]
    start = float(fade["start_elevation_deg"])
    full = float(fade["full_elevation_deg"])
    if start <= full:
        raise ValueError(
            "stars.fade.start_elevation_deg must be warmer than "
            "stars.fade.full_elevation_deg"
        )

    temperature = settings["temperature"]
    median_k = float(temperature["median_k"])
    min_k = float(temperature["min_k"])
    max_k = float(temperature["max_k"])
    if not min_k < median_k < max_k:
        raise ValueError("stars.temperature must satisfy min_k < median_k < max_k")
    # The Planckian-locus approximation is valid over 1667-25000 K.
    if min_k < 1667.0 or max_k > 25000.0:
        raise ValueError("stars.temperature must stay within 1667-25000 K")
    if float(temperature["log_sigma"]) <= 0.0:
        raise ValueError("stars.temperature.log_sigma must be positive")

    brightness = settings["brightness"]
    minimum = float(brightness["min"])
    if not 0.0 <= minimum < 1.0:
        raise ValueError("stars.brightness.min must fall in [0, 1)")
    if float(brightness["power"]) <= 0.0:
        raise ValueError("stars.brightness.power must be positive")

    halo = settings["halo"]
    peak = float(halo["peak"])
    if not 0.0 <= peak <= 1.0:
        raise ValueError("stars.halo.peak must fall in [0, 1]")
    if float(halo["sigma_px"]) <= 0.0:
        raise ValueError("stars.halo.sigma_px must be positive")
    if int(halo["radius_px"]) < 0:
        raise ValueError("stars.halo.radius_px must be non-negative")


def planckian_xy(temperature_k: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """CIE 1931 xy chromaticity of a blackbody using the Kim et al. fit.

    The cubic approximation is valid over 1667-25000 K; callers clip their
    temperatures to that range.
    """
    t = np.asarray(temperature_k, dtype=np.float64)
    x = np.where(
        t <= 4000.0,
        -0.2661239e9 / t**3 - 0.2343589e6 / t**2 + 0.8776956e3 / t + 0.179910,
        -3.0258469e9 / t**3 + 2.1070379e6 / t**2 + 0.2226347e3 / t + 0.240390,
    )
    y = np.where(
        t <= 2222.0,
        -1.1063814 * x**3 - 1.34811020 * x**2 + 2.18555832 * x - 0.20219683,
        np.where(
            t <= 4000.0,
            -0.9549476 * x**3 - 1.37418593 * x**2 + 2.09137015 * x - 0.16748867,
            3.0817580 * x**3 - 5.87338670 * x**2 + 3.75112997 * x - 0.37001483,
        ),
    )
    return x, y


def blackbody_linear_p3(temperature_k: np.ndarray) -> np.ndarray:
    """Linear Display P3 color of a blackbody, normalized to a max channel of 1."""
    x, y = planckian_xy(temperature_k)
    xyz = np.stack([x / y, np.ones_like(x), (1.0 - x - y) / y], axis=-1)
    rgb = np.clip(xyz @ XYZ_TO_LINEAR_P3.T, 0.0, None)
    peak = np.maximum(rgb.max(axis=-1, keepdims=True), 1e-12)
    return rgb / peak


def encode_srgb(linear: np.ndarray) -> np.ndarray:
    """Apply the sRGB transfer function, which Display P3 also uses."""
    clipped = np.clip(linear, 0.0, 1.0)
    return np.where(
        clipped <= 0.0031308,
        12.92 * clipped,
        1.055 * np.power(clipped, 1.0 / 2.4) - 0.055,
    )


def sample_catalog(width: int, height: int, settings: Mapping[str, Any]) -> StarCatalog:
    """Generate the star catalog for a wallpaper of `width` x `height` pixels."""
    count = int(settings["count"])
    seed_sequence = np.random.SeedSequence(int(settings["seed"]))
    position_sequence, temperature_sequence, brightness_sequence = seed_sequence.spawn(
        3
    )
    position_rng = np.random.default_rng(position_sequence)
    temperature_rng = np.random.default_rng(temperature_sequence)
    brightness_rng = np.random.default_rng(brightness_sequence)

    # Normalized positions keep the relative pattern stable if the wallpaper
    # size changes; integer truncation is what makes every core one pixel.
    x = np.minimum((position_rng.random(count) * width).astype(np.int64), width - 1)
    y = np.minimum((position_rng.random(count) * height).astype(np.int64), height - 1)

    temperature = settings["temperature"]
    temperature_k = np.clip(
        np.exp(
            temperature_rng.normal(
                math.log(float(temperature["median_k"])),
                float(temperature["log_sigma"]),
                count,
            )
        ),
        float(temperature["min_k"]),
        float(temperature["max_k"]),
    )

    brightness = settings["brightness"]
    minimum = float(brightness["min"])
    brightness_values = minimum + (1.0 - minimum) * (
        brightness_rng.random(count) ** float(brightness["power"])
    )

    display_color = encode_srgb(
        blackbody_linear_p3(temperature_k) * brightness_values[:, None]
    ).astype(np.float32)

    return StarCatalog(
        x=x,
        y=y,
        temperature_k=temperature_k,
        brightness=brightness_values,
        display_color=display_color,
    )


def fade_factor(elevation_deg: float, settings: Mapping[str, Any]) -> float:
    """Smoothstep star visibility from 0 at fade-start to 1 at fade-full."""
    fade = settings["fade"]
    start = float(fade["start_elevation_deg"])
    full = float(fade["full_elevation_deg"])
    if elevation_deg >= start:
        return 0.0
    if elevation_deg <= full:
        return 1.0
    fraction = (start - elevation_deg) / (start - full)
    return fraction * fraction * (3.0 - 2.0 * fraction)


def build_star_layer(
    catalog: StarCatalog,
    width: int,
    height: int,
    settings: Mapping[str, Any],
) -> np.ndarray:
    """Build the full-fade display-space star layer as float32 RGB."""
    layer = np.zeros((height, width, 3), dtype=np.float32)
    display = catalog.display_color
    np.add.at(layer, (catalog.y, catalog.x), display)

    halo = settings["halo"]
    radius = int(halo["radius_px"])
    sigma = float(halo["sigma_px"])
    peak = float(halo["peak"])
    offsets = np.arange(-radius, radius + 1)
    dx, dy = np.meshgrid(offsets, offsets, indexing="xy")
    kernel = np.exp(-(dx * dx + dy * dy) / (2.0 * sigma * sigma)) * peak

    for offset_y in offsets:
        for offset_x in offsets:
            x = catalog.x + int(offset_x)
            y = catalog.y + int(offset_y)
            valid = (x >= 0) & (x < width) & (y >= 0) & (y < height)
            if not valid.any():
                continue
            weight = np.float32(kernel[offset_y + radius, offset_x + radius])
            np.add.at(layer, (y[valid], x[valid]), display[valid] * weight)

    return layer


def catalog_digest(catalog: StarCatalog) -> str:
    """Short stable hash of the catalog, so a star field can be traced."""
    digest = hashlib.sha256()
    for array in (catalog.x, catalog.y, catalog.temperature_k, catalog.brightness):
        digest.update(np.ascontiguousarray(array, dtype=np.float64).tobytes())
    return digest.hexdigest()[:16]


def _percentiles(values: np.ndarray) -> dict[str, float]:
    """Report the percentiles used by the run manifest."""
    p1, p10, p50, p90, p99 = (
        float(value) for value in np.percentile(values, [1.0, 10.0, 50.0, 90.0, 99.0])
    )
    return {"p1": p1, "p10": p10, "p50": p50, "p90": p90, "p99": p99}


def catalog_summary(catalog: StarCatalog, brightest: int = 16) -> dict[str, Any]:
    """Summarise the catalog and list the brightest stars for verification."""
    order = np.argsort(catalog.brightness)[-brightest:][::-1]
    return {
        "temperature_k": _percentiles(catalog.temperature_k),
        "brightness": _percentiles(catalog.brightness),
        "brightest": [
            {
                "x": int(catalog.x[index]),
                "y": int(catalog.y[index]),
                "temperature_k": float(catalog.temperature_k[index]),
                "brightness": float(catalog.brightness[index]),
            }
            for index in order
        ],
    }
