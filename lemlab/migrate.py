"""Upgrade files made with the Landlab Toolkit add-on (v0.1-0.7) to LEMlab names.

What changes in a .blend file:
  * node group  "Landlab Model"  -> "LEMlab Model"   (same group, renamed: values kept)
  * modifiers   "Landlab Model"  -> "LEMlab Model"   (the add-on finds parameters by this name)
  * legend settings stored under the old property "landlab_legend" are copied to "lemlab_legend"

Everything with the "ll_" / "LL " prefix (attributes, other node groups,
materials, caches) is unchanged. Runs when a file is opened and when the
add-on is enabled; it is a no-op on files that are already up to date.
"""

from __future__ import annotations

import bpy
from bpy.app.handlers import persistent

from . import node_groups as NG

OLD_MODEL_GROUP = "Landlab Model"
OLD_LEGEND_PROP = "landlab_legend"


def migrate() -> list[str]:
    """Rename old data in the current file. Returns a list of what was changed."""
    done: list[str] = []
    old = bpy.data.node_groups.get(OLD_MODEL_GROUP)
    if old is not None:
        new = bpy.data.node_groups.get(NG.MODEL_GROUP)
        if new is None:
            old.name = NG.MODEL_GROUP
            done.append(f"node group '{OLD_MODEL_GROUP}' renamed")
        else:  # both exist (unusual): point modifiers at the new group
            for ob in bpy.data.objects:
                for m in ob.modifiers:
                    if m.type == "NODES" and m.node_group == old:
                        m.node_group = new
            if old.users == 0:
                bpy.data.node_groups.remove(old)
            done.append(f"node group '{OLD_MODEL_GROUP}' merged")

    for ob in bpy.data.objects:
        m = ob.modifiers.get(OLD_MODEL_GROUP)
        if m is not None and NG.MODEL_GROUP not in ob.modifiers:
            m.name = NG.MODEL_GROUP
            done.append(f"{ob.name}: modifier renamed")
        get_sys = getattr(ob, "bl_system_properties_get", None)
        sysprops = get_sys() if get_sys else None
        if sysprops is not None and OLD_LEGEND_PROP in sysprops and hasattr(ob, "lemlab_legend"):
            for key, value in sysprops[OLD_LEGEND_PROP].items():
                try:
                    setattr(ob.lemlab_legend, key, value)
                except Exception as exc:  # setting removed/renamed since: skip it
                    print(f"[LEMlab] {ob.name}: legend setting '{key}' not migrated: {exc}")
            del sysprops[OLD_LEGEND_PROP]
            done.append(f"{ob.name}: legend settings moved")
    if done:
        print("[LEMlab] upgraded file from Landlab Toolkit: " + "; ".join(done))
    return done


@persistent
def _on_load_post(*_args):
    migrate()


def _deferred():
    try:
        migrate()
    except Exception as exc:
        print(f"[LEMlab] migration skipped: {exc}")
    return None  # run once


def register():
    bpy.app.handlers.load_post.insert(0, _on_load_post)  # before the playback handler
    bpy.app.timers.register(_deferred, first_interval=0.1)  # data is not accessible during register()


def unregister():
    while _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
