"""River curves in Blender: a Bézier curve object rebuilt from the frame cache.

Object        "<terrain>_Rivers", a legacy Bézier curve parented to the terrain
              with an identity local transform, so its coordinates are the
              terrain mesh's (metres, centred) and it follows the terrain.
Modifier      "LL Rivers" (Geometry Nodes). ALL river settings are inputs on
              this modifier, with units:
                Network    -> read by Python: which channels exist
                Smoothing  -> read by Python: shape of the Bézier curves
                Display    -> used by the node group: drape, width, colour
Data          Per control point, the legacy curve carries two numbers into
              Geometry Nodes through built-in attributes:
                radius = drainage area / channel threshold (A / A_c)
                tilt   = Strahler order of the segment
              The node group copies them to "ll_area_rel" / "ll_strahler"
              and resets tilt to 0.

The curve is rebuilt when the frame changes (frame handler, after the
terrain is updated) and when any Network/Smoothing input changes
(depsgraph handler compares a hash of the settings).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time

import bpy
import numpy as np
from bpy.app.handlers import persistent
from mathutils.bvhtree import BVHTree

from . import node_groups as NG
from . import params as P
from .ll_core.rivers import RiverSettings, build_rivers

GROUP = "LL Rivers"
MATERIAL = "LL River"
GROUP_VERSION = 3
MATERIAL_VERSION = 2
RECEIVER = "flow__receiver_node"
_BUSY = False
_STATIC: dict[str, tuple[int, dict]] = {}

NET, SMOOTH, DISPLAY = "Network", "Smoothing", "Display"
R = P.Param  # same table format as the model parameters

# Python-side settings (Network + Smoothing). Keys match RiverSettings where possible.
SPEC = (
    R("threshold", "Channel Area (km²)", "FLOAT", 0.2, 0.0001, 1.0e5, NET,
      "Channel threshold: minimum drainage area for a node to count as river. "
      "Smaller = denser network", si=1.0e6),
    R("min_len", "Min Source Length (m)", "FLOAT", 0.0, 0.0, 1.0e6, NET,
      "Remove first-order source streams shorter than this (0 = keep all)"),
    R("min_order", "Min Stream Order", "INT", 1, 1, 12, NET,
      "Hide streams below this Strahler order (1 = all; 2 = hide unbranched sources...)"),
    R("iterations", "Smoothing Iterations", "INT", 3, 0, 200, SMOOTH,
      "Laplacian smoothing passes. Removes the 45°/90° stair-steps of D8 flow paths. "
      "Confluences and outlets never move"),
    R("strength", "Smoothing Strength (0-1)", "FLOAT", 0.5, 0.0, 1.0, SMOOTH,
      "How far each pass moves a point toward its neighbours' midpoint"),
    R("tolerance", "Simplify Tolerance (m)", "FLOAT", 10.0, 0.0, 1.0e5, SMOOTH,
      "Douglas-Peucker: drop control points that lie within this distance of the simplified line "
      "(0 = keep a control point at every node)"),
    R("tension", "Handle Tension (×)", "FLOAT", 1.0, 0.0, 2.0, SMOOTH,
      "Bézier handle length. 0 = straight segments with corners, 1 = Catmull-Rom (smooth through "
      "every control point), >1 = rounder, may overshoot"),
    R("resolution", "Curve Resolution", "INT", 12, 1, 64, SMOOTH,
      "Evaluated points per Bézier segment (display smoothness only)"),
    R("overlay", "Terrain Channel Overlay", "BOOL", False, 0, 1, DISPLAY,
      "Also paint channel nodes blue on the terrain, at the same threshold"),
)
# Inputs used inside the node group.
DISPLAY_SPEC = (
    R("width", "Width at Threshold (m)", "FLOAT", 4.0, 0.0, 1.0e4, DISPLAY,
      "River width where drainage area equals the channel threshold"),
    R("exponent", "Width Exponent b (-)", "FLOAT", 0.5, 0.0, 2.0, DISPLAY,
      "Width = Width at Threshold × (A / A_threshold)^b. b ≈ 0.5 is typical of natural rivers"),
    R("max_width", "Max Width (m)", "FLOAT", 60.0, 0.0, 1.0e5, DISPLAY, "Upper limit on river width"),
    R("offset", "Surface Offset (m)", "FLOAT", 0.5, -1.0e4, 1.0e4, DISPLAY,
      "Extra lift above the terrain. Tubes already rest on the surface (lifted by their radius)"),
    R("spacing", "Drape Spacing (m)", "FLOAT", 10.0, 0.1, 1.0e5, DISPLAY,
      "Resample the curve at this spacing before draping it onto the terrain"),
    R("tubes", "Draw as Tubes", "BOOL", True, 0, 1, DISPLAY, "Off = thin curve lines (schematic)"),
    R("by_order", "Color by Stream Order", "BOOL", False, 0, 1, DISPLAY,
      "Shade rivers light (low order) to dark (high order) instead of one colour"),
)
ALL_SPEC = SPEC + DISPLAY_SPEC


# ---------------------------------------------------------------- node group + material
def ensure_material() -> bpy.types.Material:
    mat = bpy.data.materials.get(MATERIAL)
    if mat is not None and mat.get("ll_version") == MATERIAL_VERSION:
        return mat
    if mat is None:
        mat = bpy.data.materials.new(MATERIAL)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    M, K = nt.nodes, nt.links
    out = M.new("ShaderNodeOutputMaterial"); out.location = (700, 0)
    em = M.new("ShaderNodeEmission"); em.location = (500, 0)
    ao = M.new("ShaderNodeAttribute"); ao.location = (-400, 100)
    ao.attribute_type, ao.attribute_name = "GEOMETRY", "ll_strahler"
    mr = M.new("ShaderNodeMapRange"); mr.location = (-200, 100); mr.name = "LL_OrderRange"
    mr.label = "Order 1 .. highest order (set by the add-on)"
    mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = 1.0, 3.0
    ramp = M.new("ShaderNodeValToRGB"); ramp.location = (0, 100)
    ramp.color_ramp.elements[0].color = (0.55, 0.82, 1.0, 1)
    ramp.color_ramp.elements[1].color = (0.0, 0.12, 0.55, 1)
    af = M.new("ShaderNodeAttribute"); af.location = (-400, -150)
    af.attribute_type, af.attribute_name = "GEOMETRY", "ll_color_by_order"
    mix = M.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.location = (300, 0)
    mix.inputs[6].default_value = (0.08, 0.42, 0.95, 1)  # single river colour
    K.new(ao.outputs["Fac"], mr.inputs["Value"]); K.new(mr.outputs["Result"], ramp.inputs["Fac"])
    K.new(af.outputs["Fac"], mix.inputs["Factor"]); K.new(ramp.outputs["Color"], mix.inputs[7])
    K.new(mix.outputs[2], em.inputs["Color"]); K.new(em.outputs[0], out.inputs[0])
    mat.diffuse_color = (0.08, 0.42, 0.95, 1)
    mat["ll_version"] = MATERIAL_VERSION
    return mat


def ensure_group() -> bpy.types.NodeTree:
    ng = bpy.data.node_groups.get(GROUP)
    if ng is not None and ng.get("ll_version") == GROUP_VERSION:
        return ng
    saved = {}
    if ng is None:
        ng = bpy.data.node_groups.new(GROUP, "GeometryNodeTree")
    else:
        for m in NG._modifiers_using(ng):
            saved[m] = {s.name: P._modifier_input(m, s.identifier) for s in P.input_sockets(ng)}
    ng.nodes.clear()
    ng.interface.clear()
    ng.description = (
        "River network as Bézier curves from the LEMlab frame cache. Network and Smoothing "
        "inputs are read by the add-on (the curve is rebuilt when they change); Display "
        "inputs drape the curves onto the terrain and set width and colour."
    )
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Terrain", in_out="INPUT", socket_type="NodeSocketObject",
                            description="LEMlab terrain to drape onto (set by the add-on)")
    panels = {name: ng.interface.new_panel(name) for name in (NET, SMOOTH, DISPLAY)}
    stypes = {"INT": "NodeSocketInt", "FLOAT": "NodeSocketFloat", "BOOL": "NodeSocketBool"}
    for p in ALL_SPEC:
        s = ng.interface.new_socket(name=p.name, description=p.description, in_out="INPUT",
                                    socket_type=stypes[p.kind], parent=panels[p.panel])
        s.default_value = P.coerce(p, p.default)
        if p.kind != "BOOL":
            s.min_value, s.max_value = p.min, p.max
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    N, L = ng.nodes, ng.links
    gi = N.new("NodeGroupInput"); gi.location = (-1600, 0)
    go = N.new("NodeGroupOutput"); go.location = (1500, 0)

    def node(idname, x, y, **props):
        n = N.new(idname); n.location = (x, y)
        for k, v in props.items():
            setattr(n, k, v)
        return n

    # 1. unpack the data channels: radius -> ll_area_rel, tilt -> ll_strahler
    st_a = node("GeometryNodeStoreNamedAttribute", -1350, 0, data_type="FLOAT", domain="POINT")
    st_a.inputs["Name"].default_value = "ll_area_rel"
    L.new(gi.outputs["Geometry"], st_a.inputs["Geometry"])
    L.new(node("GeometryNodeInputRadius", -1550, -200).outputs[0], st_a.inputs["Value"])
    st_o = node("GeometryNodeStoreNamedAttribute", -1150, 0, data_type="FLOAT", domain="POINT")
    st_o.inputs["Name"].default_value = "ll_strahler"
    L.new(st_a.outputs[0], st_o.inputs["Geometry"])
    L.new(node("GeometryNodeInputCurveTilt", -1350, -200).outputs[0], st_o.inputs["Value"])
    tilt0 = node("GeometryNodeSetCurveTilt", -950, 0)
    L.new(st_o.outputs[0], tilt0.inputs["Curve"])

    # 2. resample (evaluates the Bézier shape into evenly spaced points)
    rs = node("GeometryNodeResampleCurve", -750, 0)
    if "Mode" in rs.inputs:  # Blender 5.x: a menu input
        rs.inputs["Mode"].default_value = "Length"
    else:  # Blender 4.x: a node property
        rs.mode = "LENGTH"
    L.new(tilt0.outputs[0], rs.inputs["Curve"])
    L.new(gi.outputs["Drape Spacing (m)"], rs.inputs["Length"])

    # 3. drape: ray straight down onto the evaluated terrain (follows hidden walls)
    oi = node("GeometryNodeObjectInfo", -750, -350, transform_space="RELATIVE")
    L.new(gi.outputs["Terrain"], oi.inputs["Object"])
    pos = node("GeometryNodeInputPosition", -750, -600)
    sep = node("ShaderNodeSeparateXYZ", -550, -600)
    L.new(pos.outputs[0], sep.inputs[0])
    src = node("ShaderNodeCombineXYZ", -350, -600)
    src.inputs["Z"].default_value = 1.0e7
    L.new(sep.outputs["X"], src.inputs["X"]); L.new(sep.outputs["Y"], src.inputs["Y"])
    ray = node("GeometryNodeRaycast", -150, -400)
    ray.inputs["Ray Direction"].default_value = (0.0, 0.0, -1.0)
    ray.inputs["Ray Length"].default_value = 2.0e7
    L.new(oi.outputs["Geometry"], ray.inputs["Target Geometry"])
    L.new(src.outputs[0], ray.inputs["Source Position"])
    hsep = node("ShaderNodeSeparateXYZ", 50, -500)
    L.new(ray.outputs["Hit Position"], hsep.inputs[0])
    addz = node("ShaderNodeMath", 230, -500, operation="ADD")
    L.new(hsep.outputs["Z"], addz.inputs[0]); L.new(gi.outputs["Surface Offset (m)"], addz.inputs[1])
    lift = node("ShaderNodeMath", 300, -650, operation="MULTIPLY")  # tubes: + radius so they rest on the surface
    L.new(node("GeometryNodeInputRadius", 100, -700).outputs[0], lift.inputs[0])
    L.new(gi.outputs["Draw as Tubes"], lift.inputs[1])
    addr = node("ShaderNodeMath", 330, -500, operation="ADD")
    L.new(addz.outputs[0], addr.inputs[0]); L.new(lift.outputs[0], addr.inputs[1])
    dst = node("ShaderNodeCombineXYZ", 450, -450)
    L.new(sep.outputs["X"], dst.inputs["X"]); L.new(sep.outputs["Y"], dst.inputs["Y"])
    L.new(addr.outputs[0], dst.inputs["Z"])
    setp = node("GeometryNodeSetPosition", 600, 0)
    L.new(ray.outputs["Is Hit"], setp.inputs["Selection"])
    L.new(dst.outputs[0], setp.inputs["Position"])

    # 4. width = min(W * (A/Ac)^b, Wmax); radius = width / 2
    ar = node("GeometryNodeInputNamedAttribute", 200, 350, data_type="FLOAT")
    ar.inputs["Name"].default_value = "ll_area_rel"
    floor_ = node("ShaderNodeMath", 380, 350, operation="MAXIMUM"); floor_.inputs[1].default_value = 1.0e-6
    powr = node("ShaderNodeMath", 540, 350, operation="POWER")
    mulw = node("ShaderNodeMath", 700, 350, operation="MULTIPLY")
    minw = node("ShaderNodeMath", 860, 350, operation="MINIMUM")
    half = node("ShaderNodeMath", 1020, 350, operation="MULTIPLY"); half.inputs[1].default_value = 0.5
    L.new(ar.outputs["Attribute"], floor_.inputs[0]); L.new(floor_.outputs[0], powr.inputs[0])
    L.new(gi.outputs["Width Exponent b (-)"], powr.inputs[1])
    L.new(powr.outputs[0], mulw.inputs[0]); L.new(gi.outputs["Width at Threshold (m)"], mulw.inputs[1])
    L.new(mulw.outputs[0], minw.inputs[0]); L.new(gi.outputs["Max Width (m)"], minw.inputs[1])
    L.new(minw.outputs[0], half.inputs[0])
    srad = node("GeometryNodeSetCurveRadius", 400, 0)
    L.new(rs.outputs[0], srad.inputs["Curve"]); L.new(half.outputs[0], srad.inputs["Radius"])
    L.new(srad.outputs[0], setp.inputs["Geometry"])

    # 5. colour flag for the material
    sw = node("GeometryNodeSwitch", 600, -250, input_type="FLOAT")
    sw.inputs["False"].default_value, sw.inputs["True"].default_value = 0.0, 1.0
    L.new(gi.outputs["Color by Stream Order"], sw.inputs["Switch"])
    st_c = node("GeometryNodeStoreNamedAttribute", 800, 0, data_type="FLOAT", domain="POINT")
    st_c.inputs["Name"].default_value = "ll_color_by_order"
    L.new(setp.outputs[0], st_c.inputs["Geometry"]); L.new(sw.outputs[0], st_c.inputs["Value"])

    # 6. tubes or lines
    circ = node("GeometryNodeCurvePrimitiveCircle", 800, -300)
    circ.inputs["Resolution"].default_value = 8
    circ.inputs["Radius"].default_value = 1.0
    c2m = node("GeometryNodeCurveToMesh", 1000, -100)
    L.new(st_c.outputs[0], c2m.inputs["Curve"]); L.new(circ.outputs["Curve"], c2m.inputs["Profile Curve"])
    L.new(node("GeometryNodeInputRadius", 800, -450).outputs[0], c2m.inputs["Scale"])
    c2m.inputs["Fill Caps"].default_value = True
    gsw = node("GeometryNodeSwitch", 1150, 0, input_type="GEOMETRY")
    L.new(gi.outputs["Draw as Tubes"], gsw.inputs["Switch"])
    L.new(st_c.outputs[0], gsw.inputs["False"]); L.new(c2m.outputs[0], gsw.inputs["True"])
    # 7. Network/Smoothing inputs are read by Python, not by these nodes. Blender greys out
    #    inputs that nothing uses, so add them x 0 to the surface offset: the result is
    #    unchanged, the inputs stay active in the modifier panel, and editing one
    #    re-evaluates the modifier (which triggers the add-on's rebuild check).
    acc = None
    for i, p in enumerate(SPEC):
        z = node("ShaderNodeMath", -1350 + 160 * i, -900, operation="MULTIPLY")
        z.inputs[1].default_value = 0.0
        z.label = "used by add-on"
        L.new(gi.outputs[p.name], z.inputs[0])
        if acc is None:
            acc = z
        else:
            a = node("ShaderNodeMath", -1270 + 160 * i, -1050, operation="ADD")
            L.new(acc.outputs[0], a.inputs[0]); L.new(z.outputs[0], a.inputs[1])
            acc = a
    off = node("ShaderNodeMath", 100, -800, operation="ADD")  # offset + 0
    L.new(gi.outputs["Surface Offset (m)"], off.inputs[0]); L.new(acc.outputs[0], off.inputs[1])
    L.new(off.outputs[0], addz.inputs[1])

    smat = node("GeometryNodeSetMaterial", 1320, 0)
    smat.inputs["Material"].default_value = ensure_material()
    L.new(gsw.outputs[0], smat.inputs["Geometry"]); L.new(smat.outputs[0], go.inputs[0])

    ng["ll_version"] = GROUP_VERSION
    for m in NG._modifiers_using(ng):
        vals = saved.get(m, {})
        for s in P.input_sockets(ng):
            v = vals.get(s.name)
            if s.socket_type == "NodeSocketObject":
                if v is not None:
                    P.set_modifier_input(m, s.identifier, v)
                continue
            P.set_modifier_input(m, s.identifier, s.default_value if v is None else v)
    return ng


def _link_terrain(ob, terrain) -> None:
    """Make sure the modifier's Terrain input points at the terrain (draping needs it)."""
    mod = ob.modifiers.get(GROUP)
    if mod is None or mod.node_group is None:
        return
    for s in P.input_sockets(mod.node_group):
        if s.socket_type == "NodeSocketObject" and P._modifier_input(mod, s.identifier) != terrain:
            P.set_modifier_input(mod, s.identifier, terrain)


# ---------------------------------------------------------------- object
def river_object(terrain):
    ob = bpy.data.objects.get(terrain.get("ll_rivers", ""))
    return ob if ob is not None and ob.type == "CURVE" else None


def ensure_object(terrain) -> bpy.types.Object:
    ob = river_object(terrain)
    if ob is None:
        name = f"{terrain.name}_Rivers"
        cu = bpy.data.curves.new(name, "CURVE")
        cu.dimensions = "3D"
        ob = bpy.data.objects.new(name, cu)
        for c in terrain.users_collection:
            c.objects.link(ob)
        ob.parent = terrain
        ob.matrix_parent_inverse.identity()
        ob.location, ob.rotation_euler, ob.scale = (0, 0, 0), (0, 0, 0), (1, 1, 1)
        ob["ll_rivers_of"] = terrain.name
        terrain["ll_rivers"] = ob.name
    mod = ob.modifiers.get(GROUP)
    if mod is None:
        mod = ob.modifiers.new(GROUP, "NODES")
    mod.node_group = ensure_group()
    _link_terrain(ob, terrain)
    return ob


def read_settings(ob) -> dict:
    mod = ob.modifiers.get(GROUP)
    out = {}
    for p in SPEC:
        v = NG.group_input(mod, p.name)
        v = p.default if v is None else v
        out[p.key] = bool(v) if p.kind == "BOOL" else int(v) if p.kind == "INT" else float(f"{float(v):.7g}")
    return out


def _settings_hash(s: dict) -> str:
    return hashlib.sha1(json.dumps(s, sort_keys=True).encode()).hexdigest()[:12]


def _static(reader):
    key = reader.path
    stamp = reader.meta.get("created", "")
    hit = _STATIC.get(key)
    if hit is None or hit[0] != stamp:
        hit = _STATIC[key] = (stamp, reader.read_static())
    return hit[1]


def _set_overlay(threshold_m2: float, on: bool) -> None:
    mat = bpy.data.materials.get(NG.MATERIAL)
    node = mat.node_tree.nodes.get("LL_ChannelThreshold") if mat and mat.node_tree else None
    if node is not None:
        node.inputs[1].default_value = math.log10(max(threshold_m2, 1e-9)) if on else 99.0


# ---------------------------------------------------------------- build
def update(terrain, force: bool = False) -> None:
    """Rebuild the river curve for the terrain's current frame if anything changed."""
    global _BUSY
    ob = river_object(terrain)
    if ob is None or _BUSY:
        return
    _BUSY = True
    try:
        _update(terrain, ob, force)
    finally:
        _BUSY = False


def _update(terrain, ob, force):
    from . import handlers  # avoid an import cycle at module load

    cu = ob.data
    _link_terrain(ob, terrain)
    path = handlers.cache_path(terrain)
    reader = handlers.get_reader(path) if path else None
    s = read_settings(ob)
    if reader is None or reader.frames_written == 0:
        ob["ll_status"] = "No simulation cache yet: run the simulation"
        return
    if RECEIVER not in reader.fields:
        if ob.get("ll_status", "").startswith("Re-run") and not force:
            return
        cu.splines.clear()
        ob["ll_status"] = "Re-run the simulation: this cache has no flow routing (needed for rivers)"
        return

    i = int(terrain.get("ll_frame_index", reader.frames_written - 1))
    i = min(max(i, 0), reader.frames_written - 1)
    key = f"{reader.path}|{reader.meta.get('created')}|{i}|{_settings_hash(s)}"
    if key == ob.get("ll_key") and not force:
        return

    t0 = time.perf_counter()
    st = _static(reader)
    rec = reader.read(RECEIVER, i).astype(np.int64)
    area = reader.read("drainage_area", i).astype(np.float64)
    cx, cy = terrain.get("ll_origin_xy_m", (0.0, 0.0))
    x, y = st["x_of_node"] - cx, st["y_of_node"] - cy
    settings = RiverSettings(
        threshold_area=s["threshold"] * 1.0e6, min_source_length=s["min_len"], min_order=s["min_order"],
        smooth_iterations=s["iterations"], smooth_strength=s["strength"],
        simplify_tolerance=s["tolerance"], tension=s["tension"],
    )
    net, splines = build_rivers(rec, area, st["status_at_node"], x, y, settings)

    cu.splines.clear()
    cu.dimensions = "3D"
    cu.resolution_u = s["resolution"]
    a_c = settings.threshold_area
    n_pts = 0
    for b in splines:
        k = len(b.points)
        sp = cu.splines.new("BEZIER")
        sp.bezier_points.add(k - 1)
        z = np.zeros((k, 1))
        sp.bezier_points.foreach_set("co", np.hstack([b.points, z]).ravel())
        sp.bezier_points.foreach_set("handle_left", np.hstack([b.left, z]).ravel())
        sp.bezier_points.foreach_set("handle_right", np.hstack([b.right, z]).ravel())
        sp.bezier_points.foreach_set("radius", (b.area / a_c).astype(np.float32))
        sp.bezier_points.foreach_set("tilt", np.full(k, float(b.order), dtype=np.float32))
        n_pts += k
    _set_overlay(a_c, s["overlay"])
    max_order = max((b.order for b in splines), default=1)
    mat = ensure_material()
    mat.node_tree.nodes["LL_OrderRange"].inputs["From Max"].default_value = float(max(2, max_order))

    ob["ll_key"] = key
    ob["ll_settings_hash"] = _settings_hash(s)
    ob["ll_status"] = "ok"
    ob["ll_n_splines"] = len(splines)
    ob["ll_n_points"] = n_pts
    ob["ll_max_order"] = max((b.order for b in splines), default=0)
    ob["ll_build_ms"] = (time.perf_counter() - t0) * 1000.0
    ob["ll_frame_index"] = i


# ---------------------------------------------------------------- editable copy
def bake_copy(terrain, context) -> bpy.types.Object | None:
    """Plain 3D Bézier copy of the current rivers, draped onto the terrain surface.

    The copy has no link to the cache: edit its handles, bevel it, export it.
    """
    src = river_object(terrain)
    if src is None or not src.data.splines:
        return None
    dg = context.evaluated_depsgraph_get()
    tev = terrain.evaluated_get(dg)
    bvh = BVHTree.FromObject(tev, dg)  # terrain local space = river local space (metres)
    offset = NG.group_input(src.modifiers.get(GROUP), "Surface Offset (m)") or 0.0

    def drape(v):
        hit = bvh.ray_cast((v[0], v[1], 1.0e7), (0.0, 0.0, -1.0), 2.0e7)
        return hit[0].z + offset if hit[0] is not None else 0.0

    t = terrain.get("ll_time_yr", 0.0)
    cu = src.data.copy()
    cu.name = f"{terrain.name}_Rivers_{t / 1e3:g}kyr"
    for sp in cu.splines:
        for bp in sp.bezier_points:
            for attr in ("co", "handle_left", "handle_right"):
                v = getattr(bp, attr)
                setattr(bp, attr, (v.x, v.y, drape(v)))
            bp.radius, bp.tilt = 1.0, 0.0  # data channels are not meaningful on a copy
    ob = bpy.data.objects.new(cu.name, cu)
    for c in terrain.users_collection:
        c.objects.link(ob)
    ob.matrix_world = src.matrix_world.copy()
    cu.materials.clear()
    cu.materials.append(ensure_material())
    return ob


# ---------------------------------------------------------------- handlers
@persistent
def _on_depsgraph(scene, depsgraph=None):
    if _BUSY:
        return
    for ob in scene.objects:
        if ob.type == "CURVE" and "ll_rivers_of" in ob and GROUP in ob.modifiers:
            if _settings_hash(read_settings(ob)) != ob.get("ll_settings_hash"):
                terrain = bpy.data.objects.get(ob["ll_rivers_of"])
                if terrain is not None:
                    update(terrain)


def register():
    bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph)


def unregister():
    while _on_depsgraph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph)
    _STATIC.clear()
