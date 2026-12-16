"""Playback: show the cached frame that matches the scene's current frame.

Blender frame F shows cache frame  i = F - object["ll_frame_start"],
clamped to the frames written so far (so it works while a run is still going).
Model time of that frame is stored in object["ll_time_yr"] and written to
the time-label text object if there is one.
"""

from __future__ import annotations

import os

import bpy
from bpy.app.handlers import persistent

import numpy as np

from . import outputs, river_curves
from .bridge import write_attributes
from .ll_core import FrameReader

_READERS: dict[str, FrameReader] = {}


def cache_path(ob) -> str | None:
    p = ob.get("ll_cache_dir")
    return os.path.normpath(bpy.path.abspath(p)) if p else None


def get_reader(path: str) -> FrameReader:
    r = _READERS.get(path)
    if r is None:
        r = _READERS[path] = FrameReader(path)
    r.refresh()
    return r


def forget(path: str | None = None) -> None:
    if path is None:
        _READERS.clear()
        outputs.forget()
    else:
        _READERS.pop(os.path.normpath(path), None)
        outputs.forget(os.path.normpath(path))


def _core_mask(ob, n: int):
    """Core (interior) nodes from the mesh's ll_node_status attribute (None = all nodes)."""
    a = ob.data.attributes.get("ll_node_status")
    if a is None or len(a.data) != n:
        return None
    st = np.empty(n, dtype=np.int32)
    a.data.foreach_get("value", st)
    core = st == 0
    return core if core.any() else None


def format_time(t: float) -> str:
    if t >= 1.0e6:
        return f"t = {t / 1.0e6:.3g} Myr"
    if t >= 1.0e3:
        return f"t = {t / 1.0e3:,.0f} kyr"
    return f"t = {t:,.0f} yr"


def frame_index(ob, frame: int, frames_written: int) -> int:
    i = frame - int(ob.get("ll_frame_start", 1))
    return min(max(i, 0), frames_written - 1)


def apply_frame(ob, frame: int) -> bool:
    """Load the cache frame for ``frame`` into ``ob``'s attributes."""
    path = cache_path(ob)
    if not path:
        return False
    r = get_reader(path)
    if r.frames_written == 0 or len(ob.data.vertices) != r.n_nodes:
        return False
    i = frame_index(ob, frame, r.frames_written)
    core = _core_mask(ob, r.n_nodes)
    run_ranges = outputs.update(ob, r, path, core)
    write_attributes(ob.data, {**{f: r.read(f, i) for f in r.fields},
                               **outputs.frame_attributes(r, i, run_ranges)})
    ob.data.update()
    t = r.times[i]
    ob["ll_frame_index"] = i
    ob["ll_time_yr"] = t
    label = bpy.data.objects.get(ob.get("ll_time_label", ""))
    if label is not None and label.type == "FONT":
        label.data.body = format_time(t)
    river_curves.update(ob)  # no-op unless this terrain has rivers and something changed
    return True


@persistent
def _on_frame_change_pre(scene, depsgraph=None):
    for ob in scene.objects:
        if ob.type == "MESH" and "ll_cache_dir" in ob:
            try:
                apply_frame(ob, scene.frame_current)
            except Exception as exc:  # never break playback/rendering
                print(f"[LEMlab] {ob.name}: could not load frame: {exc}")


@persistent
def _on_load_post(*_args):
    forget()
    try:  # upgrade v0.6 "LL Uplift Noise" modifiers in files saved before v0.7
        if bpy.data.node_groups.get("LL Uplift Noise") is not None:
            from . import fields
            fields.ensure_noise_group()
    except Exception as exc:
        print(f"[LEMlab] noise field upgrade skipped: {exc}")
    scene = bpy.context.scene
    if scene is not None:
        _on_frame_change_pre(scene)


def register():
    bpy.app.handlers.frame_change_pre.append(_on_frame_change_pre)
    bpy.app.handlers.load_post.append(_on_load_post)


def unregister():
    for lst, fn in (
        (bpy.app.handlers.frame_change_pre, _on_frame_change_pre),
        (bpy.app.handlers.load_post, _on_load_post),
    ):
        while fn in lst:
            lst.remove(fn)
    forget()
