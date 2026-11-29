"""Scene construction and camera math for the solar sky master renderer.

Everything here is a pure function of the config mapping: no CLI parsing, no
file writes, no hidden global state beyond the Blender scene it is handed.
Later pipeline steps import this module to get the exact same scene definition
that produced the approved masters.

Angles cross the config boundary in degrees; radians appear only where
Blender's API demands them.
"""

from __future__ import annotations

import itertools
import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import bpy

import glare
import stars

REQUIRED_KEYS: tuple[str, ...] = (
    "run",
    "render",
    "sky",
    "camera",
    "sun_positions",
    "preview",
)

SUN_POSITION_KEYS: frozenset[str] = frozenset(
    {"elevation_deg", "azimuth_deg", "exposure_ev", "sky"}
)
# Per-frame azimuth lives at the entry level; allowing it inside the sky
# override too would create two competing sources of truth.
FORBIDDEN_SKY_OVERRIDE_KEYS: frozenset[str] = frozenset({"sun_azimuth_deg"})

# The Multiple Scattering sky texture paints a ground hemisphere below the
# horizon. Keeping the bottom edge of frame strictly above it is cheaper and
# more reliable than masking in the shader.
MIN_FRAME_BOTTOM_DEG = 0.5


@dataclass(frozen=True)
class CameraPlan:
    """Camera geometry: a fixed pitch/lens, yawed to the sun's azimuth.

    The yaw is not an independent composition control. It is locked to the sun
    so the sun stays horizontally centred at every elevation; only the pitch and
    field of view are art-directed.
    """

    heading_deg: float
    vfov_deg: float
    pitch_deg: float
    frame_bottom_deg: float
    frame_top_deg: float
    lens_mm: float
    sensor_mm: float

    @property
    def rotation_euler(self) -> tuple[float, float, float]:
        """Euler rotation that aims the camera at `heading_deg`, `pitch_deg`.

        Blender's camera looks down its local -Z axis. Rotating +90 degrees about
        X points it at +Y; the trailing Z rotation then swings it towards +X for
        positive headings, which is the same azimuth convention as the sky
        texture's `sun_rotation` (measured from +Y towards +X). Because the
        heading is the sun azimuth, the sun sits on the camera's vertical centre
        plane and therefore at the horizontal centre of the frame.
        """
        return (
            math.radians(90.0 + self.pitch_deg),
            0.0,
            math.radians(-self.heading_deg),
        )

    def as_dict(self) -> dict[str, float]:
        """Manifest-friendly view of the resolved geometry."""
        return {
            "heading_deg": self.heading_deg,
            "vfov_deg": self.vfov_deg,
            "pitch_deg": self.pitch_deg,
            "frame_bottom_elevation_deg": self.frame_bottom_deg,
            "frame_top_elevation_deg": self.frame_top_deg,
            "lens_mm": self.lens_mm,
            "sensor_mm": self.sensor_mm,
        }


@dataclass(frozen=True)
class FramePlan:
    """A resolved frame: sun position, exposure and effective sky settings."""

    elevation_deg: float
    sun_azimuth_deg: float
    exposure_ev: float
    sky_overrides: Mapping[str, Any]
    sky: Mapping[str, Any]


def load_config(path: str | Path) -> dict[str, Any]:
    """Read the JSON config and validate it before anything is rendered."""
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    validate_config(config)
    return config


def validate_config(config: Mapping[str, Any]) -> None:
    """Raise `ValueError` if required keys are missing or values are unusable."""
    missing = [key for key in REQUIRED_KEYS if key not in config]
    if missing:
        raise ValueError(f"config is missing keys: {', '.join(missing)}")

    camera = config["camera"]
    bottom = float(camera["frame_bottom_elevation_deg"])
    if bottom < MIN_FRAME_BOTTOM_DEG:
        raise ValueError(
            "camera.frame_bottom_elevation_deg must be at least "
            f"{MIN_FRAME_BOTTOM_DEG} degrees so the sky texture's ground "
            f"hemisphere stays out of frame (got {bottom})"
        )
    if not 0.0 < float(camera["vfov_deg"]) < 170.0:
        raise ValueError("camera.vfov_deg must fall between 0 and 170 degrees")
    if not 0.0 < float(camera.get("sensor_mm", 36.0)) <= 100.0:
        raise ValueError("camera.sensor_mm must fall between 0 and 100 mm")

    width, height = wallpaper_size(config)
    if width < 16 or height < 16:
        raise ValueError("wallpaper dimensions must be at least 16x16")

    plans = frame_plans(config)
    if not plans:
        raise ValueError("sun_positions must not be empty")
    elevations = [plan.elevation_deg for plan in plans]
    if elevations != sorted(elevations):
        raise ValueError("sun_positions must be sorted by ascending elevation")
    counts = Counter(elevations)
    duplicates = sorted(value for value, count in counts.items() if count > 1)
    if duplicates:
        raise ValueError(f"sun_positions has duplicate elevations: {duplicates}")

    if "stars" in config:
        stars.validate_settings(stars.resolve_settings(config))
    if "glare" in config:
        glare.validate_settings(glare.resolve_settings(config))


def plan_camera(config: Mapping[str, Any]) -> CameraPlan:
    """Turn the `camera` block into concrete lens, pitch and frame extents."""
    camera = config["camera"]
    vfov = float(camera["vfov_deg"])
    sensor = float(camera.get("sensor_mm", 36.0))
    bottom = float(camera["frame_bottom_elevation_deg"])
    return CameraPlan(
        heading_deg=float(camera["heading_deg"]),
        vfov_deg=vfov,
        pitch_deg=bottom + vfov / 2.0,
        frame_bottom_deg=bottom,
        frame_top_deg=bottom + vfov,
        lens_mm=(sensor / 2.0) / math.tan(math.radians(vfov / 2.0)),
        sensor_mm=sensor,
    )


def wallpaper_size(config: Mapping[str, Any]) -> tuple[int, int]:
    """Output resolution for both masters and wallpapers.

    Sized to a specific display so the finished wallpaper needs no scaling or
    cropping by macOS. Falls back to the older square `render.resolution` key,
    which earlier runs used before wallpaper sizing was introduced.
    """
    wallpaper = config.get("wallpaper")
    if wallpaper:
        return int(wallpaper["width"]), int(wallpaper["height"])
    resolution = int(config["render"]["resolution"])
    return resolution, resolution


def exposure_at(elevation_deg: float, plans: Sequence[FramePlan]) -> float:
    """Interpolate exposure, in stops, across resolved sun positions."""
    points = [(plan.elevation_deg, plan.exposure_ev) for plan in plans]
    if not points:
        raise ValueError("sun_positions must not be empty")
    if elevation_deg <= points[0][0]:
        return points[0][1]
    if elevation_deg >= points[-1][0]:
        return points[-1][1]
    for (x0, y0), (x1, y1) in itertools.pairwise(points):
        if x0 <= elevation_deg <= x1:
            fraction = (elevation_deg - x0) / (x1 - x0)
            return y0 + fraction * (y1 - y0)
    return points[-1][1]


def _validate_sky_overrides(
    overrides: Mapping[str, Any], base_sky: Mapping[str, Any]
) -> None:
    """Reject unknown, forbidden or unusable per-frame sky overrides."""
    forbidden = sorted(set(overrides) & FORBIDDEN_SKY_OVERRIDE_KEYS)
    if forbidden:
        raise ValueError(
            "sun_positions sky override cannot set "
            f"{', '.join(forbidden)}; use the entry-level azimuth_deg instead"
        )
    unknown = sorted(set(overrides) - set(base_sky))
    if unknown:
        raise ValueError(
            f"sun_positions sky override has unknown keys: {', '.join(unknown)}"
        )
    for key, value in overrides.items():
        if key == "sun_disc":
            if not isinstance(value, bool):
                raise TypeError(
                    f"sun_positions sky override sun_disc must be a boolean "
                    f"(got {value!r})"
                )
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(
                f"sun_positions sky override {key} must be a number (got {value!r})"
            )
        if not math.isfinite(float(value)):
            raise ValueError(
                f"sun_positions sky override {key} is not finite: {value!r}"
            )


def _frame_plan(entry: Any, base_sky: Mapping[str, Any]) -> FramePlan:
    """Parse one `sun_positions` entry and merge its sky overrides."""
    if not isinstance(entry, Mapping):
        raise TypeError(
            "sun_positions entries must be objects with 'elevation_deg' and "
            f"'exposure_ev' keys (got {entry!r})"
        )

    unknown = sorted(set(entry) - SUN_POSITION_KEYS)
    if unknown:
        raise ValueError(f"sun_positions entry has unknown keys: {', '.join(unknown)}")
    missing = sorted({"elevation_deg", "exposure_ev"} - set(entry))
    if missing:
        raise ValueError(f"sun_positions entries need {', '.join(missing)} keys")

    elevation = float(entry["elevation_deg"])
    exposure = float(entry["exposure_ev"])
    azimuth = float(entry.get("azimuth_deg", base_sky["sun_azimuth_deg"]))
    overrides = entry.get("sky", {})
    if not isinstance(overrides, Mapping):
        raise TypeError(
            f"sun_positions entry 'sky' must be an object (got {overrides!r})"
        )
    _validate_sky_overrides(overrides, base_sky)

    for name, value in (
        ("elevation_deg", elevation),
        ("azimuth_deg", azimuth),
        ("exposure_ev", exposure),
    ):
        if not math.isfinite(value):
            raise ValueError(f"sun_positions entry has a non-finite {name}: {entry!r}")

    return FramePlan(
        elevation_deg=elevation,
        sun_azimuth_deg=azimuth,
        exposure_ev=exposure,
        sky_overrides=dict(overrides),
        sky={**base_sky, **overrides, "sun_azimuth_deg": azimuth},
    )


def frame_plans(config: Mapping[str, Any]) -> list[FramePlan]:
    """Resolve `sun_positions` into per-frame render parameters.

    Each entry supplies `elevation_deg` and `exposure_ev`, may override the
    azimuth, and may shallow-merge a `sky` object over the base sky settings.
    """
    base_sky = config["sky"]
    return [_frame_plan(entry, base_sky) for entry in config["sun_positions"]]


def frame_plan_for(config: Mapping[str, Any], elevation_deg: float) -> FramePlan:
    """Resolve one elevation, interpolating exposure for ad-hoc altitudes.

    Used by `--elevations` overrides and sweeps, where the requested altitude
    may not be in the configured schedule. Ad-hoc frames use the base sky
    settings and the global sun azimuth.
    """
    elevation = float(elevation_deg)
    plans = frame_plans(config)
    for plan in plans:
        if plan.elevation_deg == elevation:
            return plan
    base_sky = config["sky"]
    return FramePlan(
        elevation_deg=elevation,
        sun_azimuth_deg=float(base_sky["sun_azimuth_deg"]),
        exposure_ev=exposure_at(elevation, plans),
        sky_overrides={},
        sky=dict(base_sky),
    )


def frame_name(elevation_deg: float) -> str:
    """Filename stem for a frame, e.g. `sky_e-018.000` (lexically sortable)."""
    return f"sky_e{elevation_deg:+07.3f}"


def direction_vector(
    azimuth_deg: float, elevation_deg: float
) -> tuple[float, float, float]:
    """Unit vector for a compass azimuth (from +Y towards +X) and elevation."""
    azimuth = math.radians(azimuth_deg)
    elevation = math.radians(elevation_deg)
    return (
        math.sin(azimuth) * math.cos(elevation),
        math.cos(azimuth) * math.cos(elevation),
        math.sin(elevation),
    )


def apply_sky(settings: Mapping[str, Any], sky: bpy.types.ShaderNodeTexSky) -> None:
    """Push a resolved `sky` settings mapping onto an existing Sky Texture node."""
    sky.sky_type = "MULTIPLE_SCATTERING"
    sky.sun_disc = bool(settings["sun_disc"])
    sky.sun_size = math.radians(float(settings["sun_size_deg"]))
    sky.altitude = float(settings["altitude_m"])
    sky.air_density = float(settings["air_density"])
    sky.aerosol_density = float(settings["aerosol_density"])
    sky.ozone_density = float(settings["ozone_density"])
    sky.ground_albedo = float(settings["ground_albedo"])
    sky.sun_rotation = math.radians(float(settings["sun_azimuth_deg"]))


def apply_frame(sky: bpy.types.ShaderNodeTexSky, plan: FramePlan) -> None:
    """Apply one frame's sky settings and aim the sun at its elevation."""
    apply_sky(plan.sky, sky)
    sky.sun_elevation = math.radians(plan.elevation_deg)
    sky.sun_rotation = math.radians(plan.sun_azimuth_deg)


def apply_camera(plan: CameraPlan, camera_object: bpy.types.Object) -> None:
    """Push a resolved camera plan onto a camera object and its data."""
    data = camera_object.data
    data.type = "PERSP"
    data.sensor_fit = "VERTICAL"
    data.sensor_width = plan.sensor_mm
    data.sensor_height = plan.sensor_mm
    data.lens = plan.lens_mm
    data.clip_start = 0.1
    data.clip_end = 10000.0
    camera_object.location = (0.0, 0.0, 0.0)
    camera_object.rotation_euler = plan.rotation_euler
    # Push the new transform through the depsgraph, otherwise tooling that reads
    # the camera's world matrix (world_to_camera_view, for one) sees the old one.
    bpy.context.view_layer.update()


def apply_view(config: Mapping[str, Any], exposure: float) -> None:
    """Set the display transform used for previews; masters are unaffected."""
    preview = config["preview"]
    scene = bpy.context.scene
    scene.display_settings.display_device = preview["display_device"]
    scene.view_settings.view_transform = preview["view_transform"]
    scene.view_settings.look = preview["look"]
    scene.view_settings.gamma = float(preview["gamma"])
    scene.view_settings.exposure = float(exposure)


def build_scene(
    config: Mapping[str, Any],
) -> tuple[bpy.types.Scene, bpy.types.Object, bpy.types.ShaderNodeTexSky]:
    """Reset to an empty world-only sky scene.

    Returns the scene, the camera object and the Sky Texture node so callers can
    vary `sun_elevation` per frame without rebuilding anything.
    """
    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)

    world = bpy.data.worlds.new("SkyWorld")
    scene.world = world
    # Node trees are the only way to wire a Sky Texture into the world.
    world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()

    sky = tree.nodes.new("ShaderNodeTexSky")
    sky.location = (-300.0, 0.0)
    apply_sky(config["sky"], sky)

    background = tree.nodes.new("ShaderNodeBackground")
    background.location = (0.0, 0.0)
    # Unity strength: masters stay physically scaled, exposure decisions happen
    # later against the EXRs rather than being baked in at render time.
    background.inputs["Strength"].default_value = 1.0

    output = tree.nodes.new("ShaderNodeOutputWorld")
    output.location = (250.0, 0.0)
    tree.links.new(sky.outputs["Color"], background.inputs["Color"])
    tree.links.new(background.outputs["Background"], output.inputs["Surface"])

    plan = plan_camera(config)
    camera_data = bpy.data.cameras.new("SkyCam")
    camera = bpy.data.objects.new("SkyCam", camera_data)
    scene.collection.objects.link(camera)
    apply_camera(plan, camera)
    scene.camera = camera

    render = scene.render
    render.engine = "CYCLES"
    render.film_transparent = False
    render.use_file_extension = True
    render.resolution_percentage = 100
    width, height = wallpaper_size(config)
    render.resolution_x = width
    render.resolution_y = height

    cycles = scene.cycles
    # The background shader is analytic, so a single sample is exact. CPU keeps
    # the output bit-identical across machines; there is nothing to integrate.
    cycles.device = "CPU"
    cycles.samples = int(config["render"]["samples"])
    cycles.use_adaptive_sampling = False
    cycles.use_denoising = bool(config["render"]["denoise"])
    cycles.seed = int(config["render"]["seed"])

    apply_view(config, 0.0)
    return scene, camera, sky
