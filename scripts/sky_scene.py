"""Blender scene construction for the solar sky master renderer.

Pure config validation, frame planning and camera math live in `sky_plan.py`.
This module only pushes resolved plans onto Blender datablocks, which keeps the
planning code testable without a Blender installation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import bpy

from sky_plan import CameraPlan, FramePlan, plan_camera, wallpaper_size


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
