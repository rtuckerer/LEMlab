"""EXR render layers: one view layer per variable, written as one multilayer EXR per frame.

Layers (in this order, so Elevation is the first layer / beauty):

    Elevation    terrain coloured by elevation + elevation colour bar
    Uplift       terrain coloured by the uplift map + uplift colour bar
    Erodibility  terrain coloured by the erodibility map + K colour bar
    Diffusivity  terrain coloured by the diffusivity map + D colour bar

Each layer is a full lit render (same camera, lights, rivers, scale bar and time
label); only the colour map and the colour bar differ.

How it works
* The terrain material reads the view-layer property ``ll_color_override``
  (= Color By mode index + 1; 0 = follow the Color By menu).
* Non-elevation layers carry their override permanently, so switching the
  viewport to one of them previews that layer.  The Elevation layer is the
  one you work in, so its override is set only while rendering (render_init ...
  render_complete / render_cancel) and the viewport keeps following Color By.
* The legend builds one colour bar per layer in sub-collections
  "LL Legend - <terrain> - <layer>"; each layer includes only its own.  The
  interactive (Color By) colour bar lives in "... - Live", which never renders.
"""

from __future__ import annotations

import os
import subprocess

import bpy
from bpy.app.handlers import persistent

from . import legend
from . import params as P

OVERRIDE = "ll_color_override"
MODE_KEY = "ll_exr_mode"
TERRAIN_KEY = "ll_exr_terrain"

MODE_INDEX = {"Elevation": 0, **{f.color_mode: k for k, f in enumerate(P.FIELDS_SPEC, start=1)}}


def _layer_name(label: str) -> str:
    # Field labels are "Uplift", "Erodibility", "Diffusivity"
    return label.split()[0]


def is_setup(scene) -> bool:
    return bool(scene.get(TERRAIN_KEY))


def layers_for(ob) -> tuple:
    """(label, Color By mode) for Elevation plus every field the selected processes use."""
    from . import node_groups as NG
    mod = ob.modifiers.get(NG.MODEL_GROUP)
    fields = P.active_fields(P.values_from_modifier(mod)) if mod is not None and mod.node_group else P.FIELDS_SPEC
    return (("Elevation", "Elevation"),) + tuple((f.label, f.color_mode) for f in fields)


def setup(scene, ob) -> list[str]:
    """Create/refresh the per-variable view layers for terrain ``ob``. Returns layer names.

    Layers for fields whose process is no longer selected are removed."""
    scene[TERRAIN_KEY] = ob.name
    vls = scene.view_layers
    wanted = layers_for(ob)
    keep = {_layer_name(label) for label, _ in wanted}
    for vl in list(vls):
        if vl.get(MODE_KEY) and vl.get(MODE_KEY) != "Elevation" and vl.name not in keep:
            vls.remove(vl)
    # The first existing layer (the one you work in) becomes Elevation.
    names = []
    for i, (label, mode) in enumerate(wanted):
        name = _layer_name(label)
        vl = vls.get(name)
        if vl is None:
            if i == 0:
                vl = next((v for v in vls if v.get(MODE_KEY) == "Elevation"), None) or vls[0]
                vl.name = name
            else:
                vl = vls.new(name)
        vl[MODE_KEY] = mode
        vl[OVERRIDE] = 0.0 if mode == "Elevation" else float(MODE_INDEX[mode] + 1)
        vl.use = True
        names.append(vl.name)
    legend.rebuild(ob)
    sync_collections(scene, ob)
    return names


def remove(scene) -> None:
    """Delete the extra layers (keeps Elevation as the normal layer) and the per-layer bars."""
    name = scene.get(TERRAIN_KEY)
    for vl in list(scene.view_layers):
        mode = vl.get(MODE_KEY)
        if mode is None:
            continue
        if mode == "Elevation":
            del vl[MODE_KEY]
            vl[OVERRIDE] = 0.0
        else:
            scene.view_layers.remove(vl)
    del scene[TERRAIN_KEY]
    ob = bpy.data.objects.get(name or "")
    base = f"{legend.COLLECTION} - {name}"
    if ob is not None:
        legend.rebuild(ob)
    for c in list(bpy.data.collections):
        if c.name.startswith(base + " - "):
            live = c.name.endswith(" - Live")
            if live:  # put the interactive bar back in the main legend collection
                parent = bpy.data.collections.get(base)
                for o in list(c.objects):
                    c.objects.unlink(o)
                    if parent is not None and o.name not in parent.objects:
                        parent.objects.link(o)
            for o in list(c.objects):
                bpy.data.objects.remove(o)
            bpy.data.collections.remove(c)


def _find_layer_collection(lc, name):
    if lc.collection.name == name:
        return lc
    for ch in lc.children:
        r = _find_layer_collection(ch, name)
        if r is not None:
            return r
    return None


def sync_collections(scene, ob) -> None:
    """Each view layer shows only its own colour bar; the live bar only in the working layer."""
    base = f"{legend.COLLECTION} - {ob.name}"
    for vl in scene.view_layers:
        mode = vl.get(MODE_KEY)
        if mode is None:
            continue
        for c in bpy.data.collections:
            if not c.name.startswith(base + " - "):
                continue
            lc = _find_layer_collection(vl.layer_collection, c.name)
            if lc is None:
                continue
            suffix = c.name[len(base) + 3:]
            if suffix == "Live":
                lc.exclude = mode != "Elevation"
            else:
                own = suffix == vl.name
                lc.exclude = not own
                # In the working layer the render bar is hidden in the viewport (the live
                # bar shows instead); it still renders.
                if own:
                    lc.hide_viewport = mode == "Elevation"


def configure_output(scene, directory: str, prefix: str, half: bool = True, codec: str = "ZIP") -> str:
    r = scene.render
    ims = r.image_settings
    if hasattr(ims, "media_type"):
        ims.media_type = "MULTI_LAYER_IMAGE"
    ims.file_format = "OPEN_EXR_MULTILAYER"
    ims.color_depth = "16" if half else "32"
    ims.exr_codec = codec
    ims.color_mode = "RGBA"
    os.makedirs(directory, exist_ok=True)
    r.filepath = os.path.join(directory, prefix)
    r.use_file_extension = True
    r.use_single_layer = False
    return r.filepath


def _set_working_override(scene, on: bool) -> None:
    for vl in scene.view_layers:
        if vl.get(MODE_KEY) == "Elevation":
            vl[OVERRIDE] = 1.0 if on else 0.0


@persistent
def _on_render_init(scene, *_):
    if is_setup(scene):
        _set_working_override(scene, True)


@persistent
def _on_render_end(scene, *_):
    if is_setup(scene) and not bpy.app.background:
        _set_working_override(scene, False)


def render_in_background(scene, blend_copy: str, log_path: str) -> subprocess.Popen:
    """Save a copy of the file (with Elevation forced on) and render its animation in a
    separate Blender process, so this window stays usable."""
    # Cache paths are stored relative to this .blend ("//ll_cache/..."); the copy lives
    # elsewhere, so write them absolute into the copy (image paths are remapped by Blender).
    rel = {}
    for o in bpy.data.objects:
        p = o.get("ll_cache_dir")
        if isinstance(p, str) and p.startswith("//"):
            rel[o.name] = p
            o["ll_cache_dir"] = os.path.normpath(bpy.path.abspath(p))
    _set_working_override(scene, True)
    try:
        bpy.ops.wm.save_as_mainfile(filepath=blend_copy, copy=True, compress=False, relative_remap=True)
    finally:
        _set_working_override(scene, False)
        for name, p in rel.items():
            bpy.data.objects[name]["ll_cache_dir"] = p
    log = open(log_path, "w", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        [bpy.app.binary_path, "-b", blend_copy, "-S", scene.name, "-a"],
        stdout=log, stderr=subprocess.STDOUT, creationflags=flags)


def register():
    bpy.app.handlers.render_init.append(_on_render_init)
    bpy.app.handlers.render_complete.append(_on_render_end)
    bpy.app.handlers.render_cancel.append(_on_render_end)


def unregister():
    for lst, fn in ((bpy.app.handlers.render_init, _on_render_init),
                    (bpy.app.handlers.render_complete, _on_render_end),
                    (bpy.app.handlers.render_cancel, _on_render_end)):
        while fn in lst:
            lst.remove(fn)
