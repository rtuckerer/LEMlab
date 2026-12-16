"""Legend: colour bar, scale bar and time label, built as real scene objects.

Layout (seen from the south, i.e. looking toward +Y):

        Elevation (m)
        ┃▮ 600              colour bar stands at the terrain's SE corner. Its
   ╱‾‾‾‾┃▮ 400              height spans the run's elevation range at true
  ╱ terrain▮ 200            scale, so its ticks are also a true vertical
 ╱_______┃▮ 0               axis for the terrain.
 t = 500 kyr      ▬▭▬▭  1 km   <- caption row under the front edge

* Everything stands upright in the plane of the south edge, facing -Y.
* Colour bar uses the same "LL Colormap" shader group as the terrain,
  unlit, so colours match exactly.
* Scale bar lies along the south edge, so its length is exact there.
* Rebuilt automatically after a run, when legend settings change, and
  when the Color By mode or the shown map's range changes.
* Color By = a parameter map (uplift, erodibility, diffusivity): the colour
  bar shows that map in its units and colormap; its height matches the
  elevation axis but its ticks are parameter values. Assumes the terrain object is
  not rotated.

All legend objects carry the custom property ``ll_legend_of`` = terrain
object name and live in the collection "LL Legend - <terrain>", which is
linked only to the scenes that contain that terrain.
"""

from __future__ import annotations

import math

import bpy
import numpy as np
from bpy.app.handlers import persistent

from . import node_groups as NG
from . import outputs as OUT
from . import params as P

COLLECTION = "LL Legend"
_BUSY = False


# ---------------------------------------------------------------- settings
def _update(self, context):
    rebuild(self.id_data)


class LemlabLegendSettings(bpy.types.PropertyGroup):
    show_colorbar: bpy.props.BoolProperty(name="Colour Bar", default=True, update=_update)
    colorbar_title: bpy.props.StringProperty(name="Title", default="Elevation (m)", update=_update)
    colorbar_ticks: bpy.props.IntProperty(
        name="Ticks", default=5, min=2, max=12, update=_update,
        description="Approximate number of labelled ticks (rounded to nice values)")
    show_scalebar: bpy.props.BoolProperty(name="Scale Bar", default=True, update=_update)
    scalebar_length: bpy.props.FloatProperty(
        name="Length (m)", default=0.0, min=0.0, unit="NONE", update=_update,
        description="Scale-bar length in metres. 0 = automatic (a round number about 1/3 of the grid width)")
    show_time: bpy.props.BoolProperty(name="Time Label", default=True, update=_update)
    size: bpy.props.FloatProperty(
        name="Size", default=1.0, min=0.2, max=5.0, update=_update,
        description="Scale of all legend text and bars, relative to the grid width")
    ink: bpy.props.FloatVectorProperty(
        name="Ink", subtype="COLOR", size=3, min=0.0, max=1.0, default=(0.95, 0.95, 0.95), update=_update,
        description="Colour of text, ticks and dark scale-bar segments")
    paper: bpy.props.FloatVectorProperty(
        name="Paper", subtype="COLOR", size=3, min=0.0, max=1.0, default=(0.12, 0.12, 0.12), update=_update,
        description="Colour of the alternate scale-bar segments")


# ---------------------------------------------------------------- nice numbers
def nice_step(raw: float) -> float:
    if raw <= 0:
        return 1.0
    base = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * base:
            return m * base
    return 10 * base


def nice_ticks(lo: float, hi: float, n: int) -> list[float]:
    step = nice_step((hi - lo) / max(n - 1, 1))
    start = math.ceil(lo / step - 1e-9) * step
    return [float(v) for v in np.arange(start, hi + 1e-9 * max(1.0, abs(hi)), step)]


def nice_length(target: float) -> float:
    """Largest 1/2/5 x 10^k not exceeding ``target``."""
    base = 10 ** math.floor(math.log10(target))
    return max(m * base for m in (1, 2, 5) if m * base <= target)


def fmt_len(m: float) -> str:
    return f"{m / 1000:g} km" if m >= 1000 else f"{m:g} m"


def fmt_tick(v: float, step: float) -> str:
    return f"{v:.0f}" if step >= 1 else f"{v:g}"


# ---------------------------------------------------------------- object helpers
def _collection(ob) -> bpy.types.Collection:
    """Per-terrain legend collection, linked only to the scenes that show the terrain.

    (v0.3-0.5 used one shared "LL Legend" collection, which made every terrain's
    legend appear in every scene; it is emptied and removed here.)
    """
    name = f"{COLLECTION} - {ob.name}"
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
    scenes = set(ob.users_scene)
    for sc in bpy.data.scenes:
        linked = coll.name in sc.collection.children
        if sc in scenes and not linked:
            sc.collection.children.link(coll)
        elif sc not in scenes and linked:
            sc.collection.children.unlink(coll)
    old = bpy.data.collections.get(COLLECTION)
    if old is not None:
        for o in list(old.objects):
            if o.get("ll_legend_of") == ob.name or o.name == ob.get("ll_time_label"):
                old.objects.unlink(o)
                if o.name not in coll.objects:
                    coll.objects.link(o)
        if not old.objects and not old.children:
            bpy.data.collections.remove(old)
    return coll


def clear(owner_name: str) -> None:
    """Remove this terrain's legend objects, plus any whose terrain no longer exists
    under its recorded name (e.g. after the terrain was renamed or deleted)."""
    stale = [o for o in bpy.data.objects
             if "ll_legend_of" in o
             and (o["ll_legend_of"] == owner_name or o["ll_legend_of"] not in bpy.data.objects)]
    for o in stale:
        data = o.data
        bpy.data.objects.remove(o)
        if data is not None and data.users == 0:
            (bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.curves).remove(data)


def _annotation_visibility(o) -> None:
    """Legend objects are annotations: they must not cast shadows onto the terrain."""
    o.visible_shadow = False


def _quad_mesh(name, coll, owner, rects, material, attr=None):
    """Mesh of upright rectangles in the XZ plane at y.

    rects: list of (x0, x1, z0, z1, y). attr: optional (name, [v_bottom, v_top]) per rect.
    """
    verts, faces, values = [], [], []
    for i, (x0, x1, z0, z1, y) in enumerate(rects):
        b = len(verts)
        verts += [(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)]  # normal -Y
        faces.append((b, b + 1, b + 2, b + 3))
        if attr:
            lo, hi = attr[1][i]
            values += [lo, lo, hi, hi]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    if attr:
        a = me.attributes.new(attr[0], "FLOAT", "POINT")
        a.data.foreach_set("value", np.asarray(values, dtype=np.float32))
    me.materials.append(material)
    o = bpy.data.objects.new(name, me)
    o["ll_legend_of"] = owner
    _annotation_visibility(o)
    coll.objects.link(o)
    return o


def _text(name, coll, owner, body, loc, size, material, align_x="LEFT", align_y="CENTER"):
    cu = bpy.data.curves.new(name, "FONT")
    cu.body, cu.size, cu.align_x, cu.align_y = body, size, align_x, align_y
    cu.materials.append(material)
    o = bpy.data.objects.new(name, cu)
    o.location = loc
    o.rotation_euler = (math.radians(90), 0.0, 0.0)  # upright, facing -Y
    o["ll_legend_of"] = owner
    _annotation_visibility(o)
    coll.objects.link(o)
    return o


def _sub_collection(parent, name) -> bpy.types.Collection:
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
    if c.name not in parent.children:
        parent.children.link(c)
    return c


def render_layer_modes(ob) -> dict:
    """{view layer name: Color By mode} when EXR render layers are set up for ``ob``."""
    out = {}
    for sc in ob.users_scene:
        if sc.get("ll_exr_terrain") == ob.name:
            for vl in sc.view_layers:
                m = vl.get("ll_exr_mode")
                if isinstance(m, str):
                    out[vl.name] = m
    return out


def _build_output_colorbar(ob, o, coll, prefix, fr) -> None:
    """Colour bar for a model output: the run-wide range, linear / log / diverging ticks."""
    st = ob.lemlab_legend
    L, s, u, x1, y, rng, ink = (fr[k] for k in ("L", "s", "u", "x1", "y", "rng", "ink"))
    orng = OUT.ranges(ob).get(o.key)
    zb = L.z + (float(rng[0]) * s if rng else 0.0)
    zt = L.z + (float(rng[1]) * s if rng and rng[1] > rng[0] else 12.0 * u)
    bx0, bx1 = x1 + 0.8 * u, x1 + 1.4 * u
    if orng is None:  # this run has no such output
        _text(f"{prefix}_ColorBarTitle", coll, ob.name, f"{o.label}: not in this run",
              (bx0, y, zt + 0.7 * u), 0.75 * u, ink, align_y="BOTTOM")
        return
    _quad_mesh(f"{prefix}_ColorBar", coll, ob.name, [(bx0, bx1, zb, zt, y)],
               NG.ensure_field_colorbar_material(o), attr=(o.norm_attr, [(0.0, 1.0)]))
    th = 0.04 * u
    marks = [(OUT.position(o, v, orng), txt) for v, txt in OUT.ticks(o, orng, st.colorbar_ticks)]
    marks = [(p, t) for p, t in marks if -1e-6 <= p <= 1 + 1e-6]
    z_of = lambda p: zb + p * (zt - zb)  # noqa: E731
    _quad_mesh(f"{prefix}_ColorBarTicks", coll, ob.name,
               [(bx1, bx1 + 0.3 * u, z_of(p) - th, z_of(p) + th, y) for p, _ in marks], ink)
    for i, (p, txt) in enumerate(marks):
        _text(f"{prefix}_Tick{i}", coll, ob.name, txt, (bx1 + 0.45 * u, y, z_of(p)), 0.7 * u, ink)
    _text(f"{prefix}_ColorBarTitle", coll, ob.name, o.title,
          (bx0, y, zt + 0.7 * u), 0.75 * u, ink, align_y="BOTTOM")


def _build_colorbar(ob, mode, coll, prefix, fr) -> None:
    """Colour bar, ticks, labels and title for Color By ``mode`` into ``coll``."""
    st = ob.lemlab_legend
    L, s, u, x1, y, rng, ink = (fr[k] for k in ("L", "s", "u", "x1", "y", "rng", "ink"))
    field = P.DISPLAY_BY_MODE.get(mode)
    if field is not None and P.is_output(field):
        _build_output_colorbar(ob, field, coll, prefix, fr)
    elif field is not None and ob.get(f"ll_{field.key}_stats"):
        # Parameter map: bar spans the same height as the elevation axis (or a fixed height
        # before any run); ticks are parameter values, not heights.
        umin, umax = float(ob[f"ll_{field.key}_stats"][0]), float(ob[f"ll_{field.key}_stats"][1])
        zb = L.z + (float(rng[0]) * s if rng else 0.0)
        zt = L.z + (float(rng[1]) * s if rng and rng[1] > rng[0] else 12.0 * u)
        bx0, bx1 = x1 + 0.8 * u, x1 + 1.4 * u
        _quad_mesh(f"{prefix}_ColorBar", coll, ob.name, [(bx0, bx1, zb, zt, y)],
                   NG.ensure_field_colorbar_material(field), attr=(field.norm_attr, [(0.0, 1.0)]))
        th = 0.04 * u
        if umax - umin > 1e-9 * max(1.0, abs(umax)):
            ticks = nice_ticks(umin, umax, st.colorbar_ticks)
            step = ticks[1] - ticks[0] if len(ticks) > 1 else 1.0
            z_of = lambda v: zb + (v - umin) / (umax - umin) * (zt - zb)  # noqa: E731
            labels = [(t, f"{t:.{max(0, -math.floor(math.log10(step)) if step < 1 else 0)}f}") for t in ticks]
        else:
            z_of = lambda v: 0.5 * (zb + zt)  # noqa: E731
            labels = [(umin, f"{umin:g}")]
        _quad_mesh(f"{prefix}_ColorBarTicks", coll, ob.name,
                   [(bx1, bx1 + 0.3 * u, z_of(t) - th, z_of(t) + th, y) for t, _ in labels], ink)
        for i, (t, txt) in enumerate(labels):
            _text(f"{prefix}_Tick{i}", coll, ob.name, txt, (bx1 + 0.45 * u, y, z_of(t)), 0.7 * u, ink)
        _text(f"{prefix}_ColorBarTitle", coll, ob.name, field.title,
              (bx0, y, zt + 0.7 * u), 0.75 * u, ink, align_y="BOTTOM")
    elif field is None and rng:
        lo, hi = float(rng[0]), float(rng[1])
        z_of = lambda v: L.z + v * s  # noqa: E731
        bx0, bx1 = x1 + 0.8 * u, x1 + 1.4 * u
        _quad_mesh(f"{prefix}_ColorBar", coll, ob.name, [(bx0, bx1, z_of(lo), z_of(hi), y)],
                   NG.ensure_colorbar_material(), attr=("topographic__elevation", [(lo, hi)]))
        ticks = nice_ticks(lo, hi, st.colorbar_ticks)
        step = ticks[1] - ticks[0] if len(ticks) > 1 else 1.0
        th = 0.04 * u
        _quad_mesh(f"{prefix}_ColorBarTicks", coll, ob.name,
                   [(bx1, bx1 + 0.3 * u, z_of(t) - th, z_of(t) + th, y) for t in ticks], ink)
        for i, t in enumerate(ticks):
            _text(f"{prefix}_Tick{i}", coll, ob.name, fmt_tick(t, step),
                  (bx1 + 0.45 * u, y, z_of(t)), 0.7 * u, ink)
        _text(f"{prefix}_ColorBarTitle", coll, ob.name, st.colorbar_title,
              (bx0, y, z_of(hi) + 0.7 * u), 0.75 * u, ink, align_y="BOTTOM")


# ---------------------------------------------------------------- build
def rebuild(ob) -> None:
    """(Re)create the legend for terrain object ``ob``."""
    global _BUSY
    if _BUSY or ob is None or ob.type != "MESH" or not ob.get("ll_is_landscape"):
        return
    _BUSY = True
    try:
        _rebuild(ob)
    finally:
        _BUSY = False


def _rebuild(ob) -> None:
    st = ob.lemlab_legend
    scene = ob.users_scene[0] if ob.users_scene else bpy.context.scene
    clear(ob.name)
    if not len(ob.data.vertices):
        return
    coll = _collection(ob)
    ink = NG.ensure_flat_material(NG.INK_MATERIAL, tuple(st.ink))
    paper = NG.ensure_flat_material(NG.PAPER_MATERIAL, tuple(st.paper))

    # Terrain extent in world units (mesh is in metres, object scale converts).
    co = np.empty(len(ob.data.vertices) * 3, dtype=np.float32)
    ob.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    s = ob.scale.x
    L = ob.location
    x0, x1 = L.x + co[:, 0].min() * s, L.x + co[:, 0].max() * s
    y0 = L.y + co[:, 1].min() * s  # south edge
    width_m = float(co[:, 0].max() - co[:, 0].min())
    u = 0.03 * (x1 - x0) * st.size  # legend unit
    y = y0 - 0.02 * u  # just in front of the south edge

    # --- colour bar = vertical elevation axis at the SE corner
    rng = ob.get("ll_elev_range_m")
    if rng:  # keep the shared colormap range in step with this run (e.g. after an upgrade or reload)
        NG.set_elevation_range(float(rng[0]), float(rng[1]))
    ob["ll_legend_key"] = _legend_key(ob)
    frame = dict(L=L, s=s, u=u, x1=x1, y=y, rng=rng, ink=ink)
    layers = render_layer_modes(ob)
    if st.show_colorbar:
        live = _sub_collection(coll, f"{coll.name} - Live") if layers else coll
        _build_colorbar(ob, color_mode(ob), live, ob.name, frame)
        if layers:
            live.hide_render = True  # renders use the per-layer bars below
            for layer, mode in layers.items():
                sub = _sub_collection(coll, f"{coll.name} - {layer}")
                _build_colorbar(ob, mode, sub, f"{ob.name}_{layer}", frame)

    # --- caption row below the front edge
    row_z = L.z - 1.4 * u
    if st.show_scalebar and width_m > 0:
        length_m = st.scalebar_length if st.scalebar_length > 0 else nice_length(width_m / 3)
        length_w = length_m * s
        sx1, sx0 = x1, x1 - length_w
        n = 4
        seg = length_w / n
        h = 0.3 * u
        _quad_mesh(f"{ob.name}_ScaleInk", coll, ob.name,
                   [(sx0 + i * seg, sx0 + (i + 1) * seg, row_z, row_z + h, y) for i in range(0, n, 2)], ink)
        _quad_mesh(f"{ob.name}_ScalePaper", coll, ob.name,
                   [(sx0 + i * seg, sx0 + (i + 1) * seg, row_z, row_z + h, y) for i in range(1, n, 2)], paper)
        lab_z = row_z - 0.15 * u
        _text(f"{ob.name}_Scale0", coll, ob.name, "0", (sx0, y, lab_z), 0.6 * u, ink, "CENTER", "TOP")
        div = 1000.0 if length_m >= 1000 else 1.0  # mid label in the same unit as the end label
        _text(f"{ob.name}_ScaleMid", coll, ob.name, f"{length_m / 2 / div:g}",
              (sx0 + length_w / 2, y, lab_z), 0.6 * u, ink, "CENTER", "TOP")
        _text(f"{ob.name}_ScaleEnd", coll, ob.name, fmt_len(length_m),
              (sx1, y, lab_z), 0.6 * u, ink, "CENTER", "TOP")

    # --- time label (kept as the object the frame handler updates)
    label = bpy.data.objects.get(ob.get("ll_time_label", ""))
    if label is not None:
        label.hide_viewport = label.hide_render = not st.show_time
        _annotation_visibility(label)
        label.location = (x0, y, row_z)
        label.rotation_euler = (math.radians(90), 0.0, 0.0)
        label.data.size = 1.0 * u
        label.data.align_x, label.data.align_y = "LEFT", "BOTTOM"
        if not label.data.materials:
            label.data.materials.append(ink)
        else:
            label.data.materials[0] = ink
        if label.name not in coll.objects:
            for c in list(label.users_collection):
                c.objects.unlink(label)
            coll.objects.link(label)

    if layers:
        from . import render_layers
        render_layers.sync_collections(scene, ob)


# ---------------------------------------------------------------- follow Color By / map ranges
def color_mode(ob) -> str:
    v = NG.group_input(ob.modifiers.get(NG.TERRAIN_GROUP), "Color By")
    return v if isinstance(v, str) else "Elevation"


def _legend_key(ob) -> str:
    """What the legend depends on besides its own settings: colour mode and map ranges."""
    mode = color_mode(ob)
    field = P.DISPLAY_BY_MODE.get(mode)
    if field is not None and P.is_output(field):
        r = OUT.ranges(ob).get(field.key)
        srange = [float(f"{x:.4g}") for x in r] if r else None
    else:
        stats = ob.get(f"ll_{field.key}_stats") if field else None
        srange = [round(float(stats[0]), 6), round(float(stats[1]), 6)] if stats else None
    layers = render_layer_modes(ob)
    extra = ""
    if layers:
        extra = "|" + ",".join(f"{k}={v}" for k, v in sorted(layers.items()))
        for f in P.FIELDS_SPEC:
            st = ob.get(f"ll_{f.key}_stats")
            extra += f"|{[round(float(st[0]), 6), round(float(st[1]), 6)] if st else None}"
    return f"{mode}|{srange}{extra}"


@persistent
def _on_depsgraph(scene, depsgraph=None):
    if _BUSY:
        return
    # Collect first: rebuilding deletes and creates legend objects, which would
    # invalidate an iteration over scene.objects.
    names = [o.name for o in scene.objects
             if o is not None and o.type == "MESH" and o.get("ll_is_landscape") and "ll_legend_key" in o]
    for name in names:
        ob = bpy.data.objects.get(name)
        if ob is not None and _legend_key(ob) != ob.get("ll_legend_key"):
            rebuild(ob)


def register():
    bpy.utils.register_class(LemlabLegendSettings)
    bpy.types.Object.lemlab_legend = bpy.props.PointerProperty(type=LemlabLegendSettings)
    bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph)


def unregister():
    while _on_depsgraph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph)
    del bpy.types.Object.lemlab_legend
    bpy.utils.unregister_class(LemlabLegendSettings)
