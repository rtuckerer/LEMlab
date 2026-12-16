"""Colormaps for the terrain and its parameter maps: presets, reverse, lookup.

Each map's colours live in ONE shader group (shared by the terrain material
and the colour bar), so editing it changes both: "LL Colormap" for elevation,
"LL <label> Colormap" for every input map and model output (params.DISPLAYS).

Presets are written into that group's Color Ramp. Key colours are given in
sRGB (as published) and converted to Blender's linear colour space, so with
the Standard view transform the ramp displays the published colours.
"""

from __future__ import annotations

import bpy

from . import node_groups as NG
from . import params as P

from .palettes import PRESETS, srgb_to_linear  # noqa: E402,F401

TARGETS = ("Elevation",) + tuple(d.label for d in P.DISPLAYS)
MODE_TO_TARGET = {"Elevation": "Elevation", **{d.color_mode: d.label for d in P.DISPLAYS}}


def group_for(target: str):
    """The shader group holding ``target``'s colours (created if missing)."""
    if target == "Elevation":
        return NG.ensure_colormap_group()
    field = next(d for d in P.DISPLAYS if d.label == target)
    return NG.ensure_field_colormap_group(field)


def find_group(target: str):
    """Like group_for, but never creates anything (safe inside panel draw)."""
    if target == "Elevation":
        return bpy.data.node_groups.get(NG.COLORMAP_GROUP)
    field = next((d for d in P.DISPLAYS if d.label == target), None)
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
