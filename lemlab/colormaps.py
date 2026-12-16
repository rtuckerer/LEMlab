"""Colormaps for the terrain and its parameter maps: presets, reverse, lookup.

Each map's colours live in ONE shader group (shared by the terrain material
and the colour bar), so editing it changes both:

    Elevation     "LL Colormap"
    Uplift        "LL Uplift Colormap"
    Erodibility   "LL Erodibility Colormap"
    Diffusivity   "LL Diffusivity Colormap"

Presets are written into that group's Color Ramp. Key colours are given in
sRGB (as published) and converted to Blender's linear colour space, so with
the Standard view transform the ramp displays the published colours.
"""

from __future__ import annotations

import bpy

from . import node_groups as NG
from . import params as P

# name: (description, ((position, (r, g, b) sRGB 0..1), ...))
PRESETS: dict[str, tuple[str, tuple]] = {
    "Viridis": ("Perceptually uniform, colour-blind safe (blue - green - yellow)", (
        (0.00, (0.267, 0.005, 0.329)), (0.25, (0.229, 0.322, 0.546)), (0.50, (0.128, 0.567, 0.551)),
        (0.75, (0.369, 0.789, 0.383)), (1.00, (0.993, 0.906, 0.144)))),
    "Inferno": ("Perceptually uniform (black - purple - orange - yellow)", (
        (0.00, (0.001, 0.000, 0.014)), (0.20, (0.258, 0.039, 0.406)), (0.40, (0.578, 0.148, 0.404)),
        (0.60, (0.865, 0.317, 0.226)), (0.80, (0.988, 0.645, 0.040)), (1.00, (0.988, 0.998, 0.645)))),
    "Magma": ("Perceptually uniform (black - purple - pink - cream)", (
        (0.00, (0.001, 0.000, 0.014)), (0.25, (0.317, 0.071, 0.485)), (0.50, (0.716, 0.215, 0.475)),
        (0.75, (0.987, 0.535, 0.382)), (1.00, (0.987, 0.991, 0.750)))),
    "Plasma": ("Perceptually uniform (blue - purple - orange - yellow)", (
        (0.00, (0.050, 0.030, 0.528)), (0.25, (0.494, 0.012, 0.658)), (0.50, (0.798, 0.280, 0.470)),
        (0.75, (0.973, 0.585, 0.254)), (1.00, (0.940, 0.975, 0.131)))),
    "Cividis": ("Perceptually uniform, optimised for colour-vision deficiency (blue - yellow)", (
        (0.00, (0.000, 0.135, 0.304)), (0.25, (0.262, 0.305, 0.423)), (0.50, (0.488, 0.484, 0.471)),
        (0.75, (0.736, 0.680, 0.426)), (1.00, (0.995, 0.906, 0.144)))),
    "Terrain": ("Classic hypsometric tints (green - tan - brown - white)", (
        (0.00, (0.200, 0.400, 0.200)), (0.25, (0.550, 0.700, 0.400)), (0.50, (0.850, 0.780, 0.550)),
        (0.75, (0.600, 0.450, 0.300)), (1.00, (0.980, 0.980, 0.980)))),
    "Earth": ("Browns (dark - light)", (
        (0.00, (0.100, 0.070, 0.030)), (0.35, (0.450, 0.300, 0.120)), (0.70, (0.800, 0.620, 0.320)),
        (1.00, (0.980, 0.930, 0.750)))),
    "Greens": ("Single hue (dark - light)", (
        (0.00, (0.000, 0.266, 0.106)), (0.50, (0.255, 0.671, 0.365)), (1.00, (0.969, 0.988, 0.961)))),
    "Blues": ("Single hue (dark - light)", (
        (0.00, (0.031, 0.188, 0.420)), (0.50, (0.259, 0.573, 0.776)), (1.00, (0.969, 0.984, 1.000)))),
    "Greys": ("Black to white", ((0.00, (0.0, 0.0, 0.0)), (1.00, (1.0, 1.0, 1.0)))),
    "Blue-White-Red": ("Diverging: highlights values above and below the middle", (
        (0.00, (0.230, 0.299, 0.754)), (0.50, (0.865, 0.865, 0.865)), (1.00, (0.706, 0.016, 0.150)))),
}

TARGETS = ("Elevation",) + tuple(f.label for f in P.FIELDS_SPEC)
MODE_TO_TARGET = {"Elevation": "Elevation", **{f.color_mode: f.label for f in P.FIELDS_SPEC}}


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def group_for(target: str):
    """The shader group holding ``target``'s colours (created if missing)."""
    if target == "Elevation":
        return NG.ensure_colormap_group()
    field = next(f for f in P.FIELDS_SPEC if f.label == target)
    return NG.ensure_field_colormap_group(field)


def find_group(target: str):
    """Like group_for, but never creates anything (safe inside panel draw)."""
    if target == "Elevation":
        return bpy.data.node_groups.get(NG.COLORMAP_GROUP)
    field = next((f for f in P.FIELDS_SPEC if f.label == target), None)
    return bpy.data.node_groups.get(field.colormap) if field else None


def ramp_node(group):
    if group is None:
        return None
    return next((n for n in group.nodes if n.bl_idname == "ShaderNodeValToRGB"), None)


def _set_stops(ramp, stops) -> None:
    """Replace a Color Ramp's stops with (position, rgba-linear) pairs."""
    el = ramp.elements
    while len(el) > 1:
        el.remove(el[-1])
    el[0].position, el[0].color = stops[0]
    for pos, col in stops[1:]:
        el.new(pos).color = col


def apply_preset(target: str, name: str) -> None:
    group = group_for(target)
    ramp = ramp_node(group).color_ramp
    _set_stops(ramp, [(pos, (*(srgb_to_linear(c) for c in rgb), 1.0)) for pos, rgb in PRESETS[name][1]])
    ramp.interpolation = "LINEAR"
    ramp.color_mode = "RGB"
    group["ll_preset"] = name


def reverse(target: str) -> None:
    ramp = ramp_node(group_for(target)).color_ramp
    stops = sorted(((1.0 - e.position, tuple(e.color)) for e in ramp.elements), key=lambda s: s[0])
    _set_stops(ramp, stops)
