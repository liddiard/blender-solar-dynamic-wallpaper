"""Blender compositor wiring for the solar glare pass.

Imported only by the Blender stages. `glare.py` owns the maths and the config;
this module turns those resolved settings into a compositor node group and
renders one master at a time through it.

The pass runs at a padded canvas size. A source just outside the frame has to
exist somewhere for the glare to extract it, and the resulting glow has to be
able to cross the frame edge, so the canvas is enlarged symmetrically and the
render border crops the result back to the exact master size. The padding is a
fixed property of the settings and camera, so every frame sees the same canvas
and the same glare scale.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import bpy
import numpy as np

import glare

NODE_GROUP_NAME = "SolarGlare"
# Masters and the generated canvas images share Blender's scene-linear working
# space; the grade is what converts to Display P3.
WORKING_SPACE = "Linear Rec.709"
GLARE_QUALITY = "High"
# Blender converts the float render result to bytes by truncating the border
# fractions, so a half-pixel bias makes the integer bounds land on the intended
# pixel even when the fraction is a hair under it.
_BORDER_BIAS_PX = 0.5


def _input(node: bpy.types.Node, identifier: str) -> bpy.types.NodeSocket:
    """Find a node input by its stable identifier rather than its label."""
    return next(socket for socket in node.inputs if socket.identifier == identifier)


def _mix(
    tree: bpy.types.NodeTree,
    blend: str,
    left: bpy.types.NodeSocket,
    right: bpy.types.NodeSocket,
) -> bpy.types.NodeSocket:
    """Combine two colour sockets with an unclamped mix node."""
    node = tree.nodes.new("ShaderNodeMix")
    node.data_type = "RGBA"
    node.blend_type = blend
    node.clamp_factor = False
    node.clamp_result = False
    _input(node, "Factor_Float").default_value = 1.0
    tree.links.new(left, _input(node, "A_Color"))
    tree.links.new(right, _input(node, "B_Color"))
    return next(
        output for output in node.outputs if output.identifier == "Result_Color"
    )


def _glare_node(
    tree: bpy.types.NodeTree,
    kind: str,
    source: bpy.types.NodeSocket,
    threshold: float,
    smoothness: float,
) -> bpy.types.Node:
    """Create one glare node reading the shared source layer."""
    node = tree.nodes.new("CompositorNodeGlare")
    node.inputs["Type"].default_value = kind
    node.inputs["Quality"].default_value = GLARE_QUALITY
    node.inputs["Threshold"].default_value = threshold
    node.inputs["Smoothness"].default_value = smoothness
    tree.links.new(source, node.inputs["Image"])
    return node


class SolarGlareCompositor:
    """Reusable glare node group and image buffers for one run.

    Built once per grade and reused for every frame that has a non-zero weight,
    so the node tree and the two padded float images are allocated once.
    """

    def __init__(
        self,
        scene: bpy.types.Scene,
        settings: Mapping[str, Any],
        camera: Mapping[str, Any],
        width: int,
        height: int,
    ) -> None:
        self.scene = scene
        self.settings = settings
        self.width = int(width)
        self.height = int(height)
        self.padding = glare.padding_px(settings, camera, height)
        self.canvas_width = self.width + 2 * self.padding
        self.canvas_height = self.height + 2 * self.padding
        self.radius_px = glare.source_radius_px(settings, camera, height)

        scene.render.compositor_precision = "FULL"
        scene.render.compositor_device = "CPU"
        scene.render.resolution_percentage = 100
        scene.render.use_compositing = True

        for effect in list(scene.compositor_effects):
            scene.compositor_effects.remove(effect)
        tree = bpy.data.node_groups.new(NODE_GROUP_NAME, "CompositorNodeTree")
        effect = scene.compositor_effects.new(NODE_GROUP_NAME)
        effect.node_group = tree
        effect.enable_for_render = True
        tree.interface.new_socket(
            name="Image", in_out="OUTPUT", socket_type="NodeSocketColor"
        )
        self.tree = tree

        self.sky_image = self._make_image("SolarGlareSky", alpha=False)
        self.source_image = self._make_image("SolarGlareSource", alpha=True)
        self.sky_pixels = np.zeros(
            (self.canvas_height, self.canvas_width, 4), dtype=np.float32
        )
        self.source_pixels = np.zeros_like(self.sky_pixels)
        self.source_pixels[..., 3] = 1.0

        sky_node = tree.nodes.new("CompositorNodeImage")
        sky_node.image = self.sky_image
        source_node = tree.nodes.new("CompositorNodeImage")
        source_node.image = self.source_image

        fog = settings["fog"]
        streaks = settings["streaks"]
        layers: list[bpy.types.NodeSocket] = []
        if float(fog["strength"]) > 0.0:
            node = _glare_node(
                tree,
                "Fog Glow",
                source_node.outputs["Image"],
                float(fog["threshold"]),
                float(fog["smoothness"]),
            )
            node.inputs["Size"].default_value = float(fog["size"])
            node.inputs["Strength"].default_value = float(fog["strength"])
            layers.append(node.outputs["Glare"])
        if float(streaks["strength"]) > 0.0:
            node = _glare_node(
                tree,
                "Streaks",
                source_node.outputs["Image"],
                float(fog["threshold"]),
                float(fog["smoothness"]),
            )
            node.inputs["Strength"].default_value = float(streaks["strength"])
            node.inputs["Streaks"].default_value = int(streaks["count"])
            node.inputs["Streaks Angle"].default_value = math.radians(
                float(streaks["angle_deg"])
            )
            node.inputs["Iterations"].default_value = int(streaks["iterations"])
            node.inputs["Fade"].default_value = float(streaks["fade"])
            node.inputs["Color Modulation"].default_value = float(
                streaks["color_modulation"]
            )
            layers.append(node.outputs["Glare"])

        sky_output = sky_node.outputs["Image"]
        self.weight_node: bpy.types.Node | None = None
        if layers:
            combined = layers[0]
            for layer in layers[1:]:
                combined = _mix(tree, "ADD", combined, layer)

            weight_node = tree.nodes.new("ShaderNodeValue")
            weight_node.outputs[0].default_value = 0.0
            self.weight_node = weight_node
            weighted = tree.nodes.new("ShaderNodeMix")
            weighted.data_type = "RGBA"
            weighted.blend_type = "MULTIPLY"
            weighted.clamp_factor = False
            weighted.clamp_result = False
            _input(weighted, "Factor_Float").default_value = 1.0
            tree.links.new(combined, _input(weighted, "A_Color"))
            tree.links.new(weight_node.outputs[0], _input(weighted, "B_Color"))
            glare_layer = next(
                output
                for output in weighted.outputs
                if output.identifier == "Result_Color"
            )
            result = _mix(tree, "ADD", sky_output, glare_layer)
        else:
            result = sky_output

        output = tree.nodes.new("NodeGroupOutput")
        output.is_active_output = True
        tree.links.new(result, output.inputs["Image"])

    def _configure_canvas(self) -> None:
        """Point the render at the padded canvas and crop it back to the frame."""
        render = self.scene.render
        render.resolution_x = self.canvas_width
        render.resolution_y = self.canvas_height
        render.resolution_percentage = 100
        render.use_border = True
        render.use_crop_to_border = True
        render.border_min_x = (self.padding + _BORDER_BIAS_PX) / self.canvas_width
        render.border_max_x = (
            self.padding + self.width + _BORDER_BIAS_PX
        ) / self.canvas_width
        render.border_min_y = (self.padding + _BORDER_BIAS_PX) / self.canvas_height
        render.border_max_y = (
            self.padding + self.height + _BORDER_BIAS_PX
        ) / self.canvas_height

    def _make_image(self, name: str, *, alpha: bool) -> bpy.types.Image:
        """Create (or reset) a generated float image at the canvas size."""
        existing = bpy.data.images.get(name)
        if existing is not None:
            bpy.data.images.remove(existing)
        image = bpy.data.images.new(
            name,
            self.canvas_width,
            self.canvas_height,
            alpha=alpha,
            float_buffer=True,
        )
        image.colorspace_settings.name = WORKING_SPACE
        return image

    def _fill_sky(self, master: np.ndarray) -> None:
        """Pad one master out to the canvas with edge-clamped rows and columns.

        Only the interior changes between frames; the padding is outside the
        crop and never contributes to the result, but replicating the edge keeps
        the canvas free of a hard step for the glare maths.
        """
        pad = self.padding
        interior = self.sky_pixels[pad : pad + self.height, pad : pad + self.width]
        interior[:, :, :3] = master[:, :, :3]
        interior[:, :, 3] = 1.0
        self.sky_pixels[:pad, :, :] = self.sky_pixels[pad : pad + 1, :, :]
        self.sky_pixels[pad + self.height :, :, :] = self.sky_pixels[
            pad + self.height - 1 : pad + self.height, :, :
        ]
        self.sky_pixels[:, :pad, :] = self.sky_pixels[:, pad : pad + 1, :]
        self.sky_pixels[:, pad + self.width :, :] = self.sky_pixels[
            :, pad + self.width - 1 : pad + self.width, :
        ]

    def _load_master(self, path: Path) -> np.ndarray:
        """Read a master EXR into a float array without caching a datablock."""
        image = bpy.data.images.load(str(path), check_existing=False)
        try:
            width, height = image.size
            if (width, height) != (self.width, self.height):
                raise RuntimeError(
                    f"{path.name} is {width}x{height}, expected "
                    f"{self.width}x{self.height}"
                )
            channels = image.channels
            buffer = np.empty(width * height * channels, dtype=np.float32)
            image.pixels.foreach_get(buffer)
            return buffer.reshape(height, width, channels)
        finally:
            bpy.data.images.remove(image)

    def render(
        self,
        master_path: Path,
        destination: Path,
        projection: glare.SunProjection,
        weight: float,
    ) -> None:
        """Composite one master and write it through the scene's display transform."""
        master = self._load_master(master_path)
        self._fill_sky(master)

        centre_x, centre_y = glare.spot_position_px(
            projection, self.padding, self.width, self.height
        )
        glare.fill_rays(
            self.sky_pixels[
                self.padding : self.padding + self.height,
                self.padding : self.padding + self.width,
            ],
            centre_x - self.padding,
            centre_y - self.padding,
            self.settings,
            weight,
        )

        source = self.settings["source"]
        glare.fill_spot(
            self.source_pixels,
            centre_x,
            centre_y,
            self.radius_px,
            float(source["intensity"]),
            source["tint"],
        )

        self.sky_image.pixels.foreach_set(self.sky_pixels.ravel())
        self.sky_image.update()
        self.source_image.pixels.foreach_set(self.source_pixels.ravel())
        self.source_image.update()
        if self.weight_node is not None:
            self.weight_node.outputs[0].default_value = float(weight)

        self._configure_canvas()
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.scene.render.filepath = str(destination)
        bpy.ops.render.render(write_still=True)
