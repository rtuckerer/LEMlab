"""Spatial input fields authored in Geometry Nodes: uplift, erodibility, diffusivity.

Contract (see params.FIELDS_SPEC)
--------------------------------
Anything above the "LEMlab Model" modifier may write a point attribute

    ll_uplift_factor   ll_K_factor   ll_D_factor      (×, one value per node; missing = 1)

e.g. an "LL Noise Field" modifier (Target = Uplift / Erodibility / Diffusivity),
your own Geometry Nodes, or a painted vertex group with that name.
"LEMlab Model" turns each into

    <value_attr> = base parameter × factor   (UI units)  -> used by the model
    <norm_attr>  = value rescaled 0..1                    -> preview colours

At Run, the add-on evaluates the modifier stack *up to and including*
"LEMlab Model", reads each value map, saves non-uniform ones to
<cache>/inputs/<file>.npy (SI units) and passes them to the model.
"""

from __future__ import annotations

import hashlib
import json

import bpy
import numpy as np
from bpy.app.handlers import persistent

from . import node_groups as NG
from . import params as P

NOISE_GROUP = "LL Noise Field"
IMAGE_GROUP = "LL Image Field"
IMAGE_VERSION = 2
CHANNELS = (
    ("Luminance", "Brightness (0.2126 R + 0.7152 G + 0.0722 B)"),
    ("Red", "Red channel"),
    ("Green", "Green channel"),
    ("Blue", "Blue channel"),
    ("Alpha", "Alpha (transparency) channel"),
)
FITS = (
    ("Stretch", "Image corners on grid corners; stretched if aspect ratios differ"),
    ("Fit Inside", "Whole image visible, aspect kept, centred; outside the image counts as 0"),
    ("Fill", "Grid fully covered, aspect kept, centred; image edges cropped"),
)
LEGACY_NOISE_GROUP = "LL Uplift Noise"  # v0.6: uplift-only noise
NOISE_VERSION = 1
NOISE_TYPES = (
    ("fBM", "FBM", "Fractal Brownian motion: even, cloudy variation"),
    ("Multifractal", "MULTIFRACTAL", "Rougher in high areas, smoother in low areas"),
    ("Ridged", "RIDGED_MULTIFRACTAL", "Sharp ridges: narrow belts of high values"),
    ("Hybrid", "HYBRID_MULTIFRACTAL", "Smooth valleys, rough peaks"),
    ("Hetero Terrain", "HETERO_TERRAIN", "Smooth lows, increasingly rough highs"),
)
COMBINE = (
    ("Replace", "Ignore any field for this target from modifiers above this one"),
    ("Multiply", "Multiply the field for this target from modifiers above (stack several fields)"),
)
TARGETS = tuple((f.label, f"Write {f.factor_attr}: multiplies {P.BY_KEY[f.base].name}") for f in P.FIELDS_SPEC)


def is_noise_modifier(m) -> bool:
    return m.type == "NODES" and m.node_group is not None and m.node_group.name in (NOISE_GROUP, LEGACY_NOISE_GROUP)


def is_field_modifier(m) -> bool:
    """A toolkit field generator (noise or image) that has a Target."""
    return is_noise_modifier(m) or (m.type == "NODES" and m.node_group is not None and m.node_group.name == IMAGE_GROUP)


def noise_target(m) -> str:
    v = NG.group_input(m, "Target")
    return v if isinstance(v, str) else "Uplift"


# ---------------------------------------------------------------- noise node group
def _inp(ng, name, stype, default=None, lo=None, hi=None, parent=None, desc=""):
    s = ng.interface.new_socket(name=name, description=desc, in_out="INPUT", socket_type=stype, parent=parent)
    if default is not None:
        s.default_value = default
    if lo is not None:
        s.min_value, s.max_value = lo, hi
    return s


def _menu_switch(N, L, data_type, items, menu_out, loc):
    sw = N.new("GeometryNodeMenuSwitch"); sw.data_type = data_type; sw.location = loc
    ei = sw.enum_definition.enum_items
    while len(ei) < len(items):
        ei.new("_")
    for item, (name, desc) in zip(ei, items):
        item.name, item.description = name, desc
    L.new(menu_out, sw.inputs[0])
    return sw


def ensure_noise_group() -> bpy.types.NodeTree:
    ng = bpy.data.node_groups.get(NOISE_GROUP)
    if ng is None or ng.get("ll_version") != f"{NOISE_VERSION}:{P.FIELDS_SIG}":
        saved = NG.snapshot_modifier_values(ng)
        ng = _build_noise_group(ng)
        NG.restore_modifier_values(ng, saved)
    _migrate_legacy(ng)
    return ng


def _build_noise_group(ng) -> bpy.types.NodeTree:
    if ng is None:
        ng = bpy.data.node_groups.new(NOISE_GROUP, "GeometryNodeTree")
    ng.nodes.clear()
    ng.interface.clear()
    ng.description = (
        "Fractal noise field for one model parameter (Target). Writes its factor attribute "
        f"({', '.join(fs.factor_attr for fs in P.FIELDS_SPEC)}; ×), which LEMlab Model multiplies "
        "with the matching parameter. Place above LEMlab Model; stack several."
    )
    _inp(ng, "Geometry", "NodeSocketGeometry")
    _inp(ng, "Target", "NodeSocketMenu", desc="Which model parameter this field multiplies")
    _inp(ng, "Noise Type", "NodeSocketMenu", desc="Fractal noise flavour")
    pat = ng.interface.new_panel("Pattern")
    _inp(ng, "Feature Size (km)", "NodeSocketFloat", 1.0, 0.01, 1000.0, pat,
         "Typical size of high and low patches")
    _inp(ng, "Detail (octaves)", "NodeSocketFloat", 4.0, 0.0, 15.0, pat,
         "Layers of finer noise added on top. 0 = single smooth layer")
    _inp(ng, "Roughness (0-1)", "NodeSocketFloat", 0.5, 0.0, 1.0, pat,
         "How strong each finer layer is relative to the previous one")
    _inp(ng, "Lacunarity (×)", "NodeSocketFloat", 2.0, 1.0, 10.0, pat, "Size ratio between successive layers")
    _inp(ng, "Distortion", "NodeSocketFloat", 0.0, 0.0, 10.0, pat, "Warps the pattern")
    _inp(ng, "Seed", "NodeSocketInt", 0, 0, 100000, pat, "Different seed = different pattern, same statistics")
    rng = ng.interface.new_panel("Range")
    _inp(ng, "Min Factor (×)", "NodeSocketFloat", 0.5, 0.0, 100.0, rng,
         "Multiplier where the noise is lowest (parameter × this)")
    _inp(ng, "Max Factor (×)", "NodeSocketFloat", 1.5, 0.0, 100.0, rng,
         "Multiplier where the noise is highest (parameter × this)")
    _inp(ng, "Contrast (γ)", "NodeSocketFloat", 1.0, 0.05, 20.0, rng,
         ">1 = mostly low values with a few high patches; <1 = the reverse")
    _inp(ng, "Combine", "NodeSocketMenu", parent=rng,
         desc="Replace any field for this target from modifiers above, or multiply with it")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    N, L = ng.nodes, ng.links
    gi = N.new("NodeGroupInput"); gi.location = (-1400, 0)
    go = N.new("NodeGroupOutput"); go.location = (1100, 0)

    # target -> attribute name
    tname = _menu_switch(N, L, "STRING", TARGETS, gi.outputs["Target"], (500, 300))
    for k, f in enumerate(P.FIELDS_SPEC):
        tname.inputs[1 + k].default_value = f.factor_attr
    ng.interface.items_tree["Target"].default_value = TARGETS[0][0]

    # coordinates: mesh positions (m) / feature size (m)
    pos = N.new("GeometryNodeInputPosition"); pos.location = (-1200, -300)
    km = N.new("ShaderNodeMath"); km.operation = "MULTIPLY"; km.inputs[1].default_value = 1000.0
    km.location = (-1200, -450)
    L.new(gi.outputs["Feature Size (km)"], km.inputs[0])
    div = N.new("ShaderNodeVectorMath"); div.operation = "DIVIDE"; div.location = (-1000, -300)
    cmb = N.new("ShaderNodeCombineXYZ"); cmb.location = (-1000, -450)
    for c in "XYZ":
        L.new(km.outputs[0], cmb.inputs[c])
    L.new(pos.outputs[0], div.inputs[0]); L.new(cmb.outputs[0], div.inputs[1])
    seedw = N.new("ShaderNodeMath"); seedw.operation = "MULTIPLY"; seedw.inputs[1].default_value = 7.31
    seedw.location = (-1000, -600)
    L.new(gi.outputs["Seed"], seedw.inputs[0])

    sw = _menu_switch(N, L, "FLOAT", [(n, d) for n, _, d in NOISE_TYPES], gi.outputs["Noise Type"], (-450, -300))
    for k, (_, ntype, _) in enumerate(NOISE_TYPES):
        nz = N.new("ShaderNodeTexNoise"); nz.noise_dimensions = "4D"; nz.noise_type = ntype
        nz.location = (-750, -100 - 220 * k); nz.label = ntype.title()
        L.new(div.outputs[0], nz.inputs["Vector"]); L.new(seedw.outputs[0], nz.inputs["W"])
        nz.inputs["Scale"].default_value = 1.0
        for src, dst in (("Detail (octaves)", "Detail"), ("Roughness (0-1)", "Roughness"),
                         ("Lacunarity (×)", "Lacunarity"), ("Distortion", "Distortion")):
            L.new(gi.outputs[src], nz.inputs[dst])
        L.new(nz.outputs[0], sw.inputs[1 + k])  # "Fac" (4.x) / "Factor" (5.x)
    ng.interface.items_tree["Noise Type"].default_value = NOISE_TYPES[0][0]

    # normalise to 0..1 over the grid, contrast, then map to [min, max]
    stat = N.new("GeometryNodeAttributeStatistic"); stat.data_type = "FLOAT"; stat.domain = "POINT"
    stat.location = (-250, -450)
    L.new(gi.outputs["Geometry"], stat.inputs["Geometry"]); L.new(sw.outputs[0], stat.inputs["Attribute"])
    norm = N.new("ShaderNodeMapRange"); norm.location = (-50, -300); norm.clamp = True
    L.new(sw.outputs[0], norm.inputs["Value"])
    L.new(stat.outputs["Min"], norm.inputs["From Min"]); L.new(stat.outputs["Max"], norm.inputs["From Max"])
    gam = N.new("ShaderNodeMath"); gam.operation = "POWER"; gam.location = (150, -300)
    L.new(norm.outputs["Result"], gam.inputs[0]); L.new(gi.outputs["Contrast (γ)"], gam.inputs[1])
    rmap = N.new("ShaderNodeMapRange"); rmap.location = (350, -300)
    L.new(gam.outputs[0], rmap.inputs["Value"])
    L.new(gi.outputs["Min Factor (×)"], rmap.inputs["To Min"]); L.new(gi.outputs["Max Factor (×)"], rmap.inputs["To Max"])

    # combine with this target's field from modifiers above
    prev = N.new("GeometryNodeInputNamedAttribute"); prev.data_type = "FLOAT"; prev.location = (350, -550)
    L.new(tname.outputs[0], prev.inputs["Name"])
    prev1 = N.new("GeometryNodeSwitch"); prev1.input_type = "FLOAT"; prev1.location = (550, -550)
    prev1.inputs["False"].default_value = 1.0
    L.new(prev.outputs["Exists"], prev1.inputs["Switch"]); L.new(prev.outputs["Attribute"], prev1.inputs["True"])
    mul = N.new("ShaderNodeMath"); mul.operation = "MULTIPLY"; mul.location = (750, -450)
    L.new(rmap.outputs["Result"], mul.inputs[0]); L.new(prev1.outputs[0], mul.inputs[1])
    csw = _menu_switch(N, L, "FLOAT", COMBINE, gi.outputs["Combine"], (900, -300))
    L.new(rmap.outputs["Result"], csw.inputs[1]); L.new(mul.outputs[0], csw.inputs[2])
    ng.interface.items_tree["Combine"].default_value = COMBINE[0][0]

    st = N.new("GeometryNodeStoreNamedAttribute"); st.data_type = "FLOAT"; st.domain = "POINT"
    st.location = (900, 0)
    L.new(tname.outputs[0], st.inputs["Name"])
    L.new(gi.outputs["Geometry"], st.inputs["Geometry"]); L.new(csw.outputs[0], st.inputs["Value"])
    L.new(st.outputs[0], go.inputs[0])
    ng["ll_version"] = f"{NOISE_VERSION}:{P.FIELDS_SIG}"
    return ng


def _migrate_legacy(ng) -> None:
    """Switch v0.6 'LL Uplift Noise' modifiers to 'LL Noise Field' (Target = Uplift), keeping values."""
    old = bpy.data.node_groups.get(LEGACY_NOISE_GROUP)
    if old is None:
        return
    for ob in bpy.data.objects:
        for m in ob.modifiers:
            if m.type == "NODES" and m.node_group == old:
                vals = {s.name: P._modifier_input(m, s.identifier) for s in P.input_sockets(old)}
                m.node_group = ng
                ids = {s.name: s.identifier for s in P.input_sockets(ng)}
                for s in P.input_sockets(ng):
                    v = vals.get(s.name, "Uplift" if s.name == "Target" else None)
                    P.set_modifier_input(m, ids[s.name], s.default_value if v is None else v)
    if old.users == 0:
        bpy.data.node_groups.remove(old)


def add_noise(ob, target: str = "Uplift") -> bpy.types.Modifier:
    """Add an 'LL Noise Field' modifier for ``target`` directly above 'LEMlab Model'."""
    ng = ensure_noise_group()
    mod = ob.modifiers.new(f"LL {target} Noise", "NODES")
    mod.node_group = ng
    for s in P.input_sockets(ng):
        if s.name == "Target":
            P.set_modifier_input(mod, s.identifier, target)
    model_idx = list(ob.modifiers).index(ob.modifiers[NG.MODEL_GROUP])
    ob.modifiers.move(len(ob.modifiers) - 1, model_idx)
    return mod


def add_uplift_noise(ob) -> bpy.types.Modifier:  # v0.6 name
    return add_noise(ob, "Uplift")


# ---------------------------------------------------------------- image node group
def ensure_image_group() -> bpy.types.NodeTree:
    """Image mapped top-down onto the grid -> a field factor.

    Texture coordinates (computed on the flat grid, before any display modifier):
        u = (x - x_min - offset_x) / W     v = (y - y_min - offset_y) / H
    Stretch:    W, H = grid width, height (offset 0)
    Fit Inside: W, H = image pixels x min(grid_w / px_w, grid_h / px_h), centred
    Fill:       W, H = image pixels x max(...), centred
    Sampling uses linear interpolation with EXTEND edges; nodes outside the image
    (Fit Inside margins) get channel value 0.
    Image bottom row = south edge, so seen from above with north up the image
    reads the right way round.
    """
    ng = bpy.data.node_groups.get(IMAGE_GROUP)
    if ng is not None and ng.get("ll_version") == f"{IMAGE_VERSION}:{P.FIELDS_SIG}":
        return ng
    saved = NG.snapshot_modifier_values(ng)
    ng = _build_image_group(ng)
    NG.restore_modifier_values(ng, saved)
    return ng


def _build_image_group(ng):
    if ng is None:
        ng = bpy.data.node_groups.new(IMAGE_GROUP, "GeometryNodeTree")
    ng.nodes.clear()
    ng.interface.clear()
    ng.description = (
        "Image field for one model parameter (Target), mapped top-down onto the grid. Writes its "
        f"factor attribute ({', '.join(fs.factor_attr for fs in P.FIELDS_SPEC)}; ×). Place above LEMlab Model."
    )
    _inp(ng, "Geometry", "NodeSocketGeometry")
    _inp(ng, "Target", "NodeSocketMenu", desc="Which model parameter this field multiplies")
    _inp(ng, "Image", "NodeSocketImage", desc="Image to map onto the grid (seen from above, north up)")
    _inp(ng, "Channel", "NodeSocketMenu", desc="Which image value becomes the field")
    _inp(ng, "Fit", "NodeSocketMenu", desc="How the image's aspect ratio is matched to the grid's")
    pl = ng.interface.new_panel("Placement")
    _inp(ng, "Flip East-West", "NodeSocketBool", False, parent=pl, desc="Mirror the image left-right")
    _inp(ng, "Flip North-South", "NodeSocketBool", False, parent=pl, desc="Mirror the image top-bottom")
    rng = ng.interface.new_panel("Range")
    _inp(ng, "Min Factor (×)", "NodeSocketFloat", 0.5, 0.0, 100.0, rng,
         "Multiplier where the image channel is 0 (black / transparent)")
    _inp(ng, "Max Factor (×)", "NodeSocketFloat", 1.5, 0.0, 100.0, rng,
         "Multiplier where the image channel is 1 (white / opaque)")
    _inp(ng, "Invert", "NodeSocketBool", False, parent=rng, desc="Use 1 - channel (dark = high)")
    _inp(ng, "Contrast (γ)", "NodeSocketFloat", 1.0, 0.05, 20.0, rng,
         ">1 darkens mid-tones (more of the low factor); <1 brightens them")
    _inp(ng, "Combine", "NodeSocketMenu", parent=rng,
         desc="Replace any field for this target from modifiers above, or multiply with it")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    N, L = ng.nodes, ng.links
    gi = N.new("NodeGroupInput"); gi.location = (-1800, 0)
    go = N.new("NodeGroupOutput"); go.location = (1500, 0)

    def node(idname, x, y, **props):
        n = N.new(idname); n.location = (x, y)
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def math(op, x, y, a=None, b=None):
        n = node("ShaderNodeMath", x, y, operation=op)
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = float(v)
            else:
                L.new(v, n.inputs[i])
        return n.outputs[0]

    tname = _menu_switch(N, L, "STRING", TARGETS, gi.outputs["Target"], (900, 300))
    for k, fs in enumerate(P.FIELDS_SPEC):
        tname.inputs[1 + k].default_value = fs.factor_attr
    ng.interface.items_tree["Target"].default_value = TARGETS[0][0]

    # grid extent (flat grid: this modifier sits above LEMlab Model and the display modifiers)
    bb = node("GeometryNodeBoundBox", -1550, -300)
    L.new(gi.outputs["Geometry"], bb.inputs["Geometry"])
    smin = node("ShaderNodeSeparateXYZ", -1350, -250); L.new(bb.outputs["Min"], smin.inputs[0])
    smax = node("ShaderNodeSeparateXYZ", -1350, -400); L.new(bb.outputs["Max"], smax.inputs[0])
    gw = math("SUBTRACT", -1150, -300, smax.outputs["X"], smin.outputs["X"])
    gh = math("SUBTRACT", -1150, -450, smax.outputs["Y"], smin.outputs["Y"])
    info = node("GeometryNodeImageInfo", -1550, -650)
    L.new(gi.outputs["Image"], info.inputs["Image"])
    sx = math("DIVIDE", -1150, -650, gw, info.outputs["Width"])
    sy = math("DIVIDE", -1150, -800, gh, info.outputs["Height"])
    s_in = math("MINIMUM", -950, -650, sx, sy)
    s_fill = math("MAXIMUM", -950, -800, sx, sy)

    # display size (W, H) of the image on the grid, per Fit mode (one switch: a menu input
    # can only drive a single Menu Switch, or its items become ambiguous)
    def wh(w, h, x, y):
        c = node("ShaderNodeCombineXYZ", x, y)
        L.new(w, c.inputs["X"]); L.new(h, c.inputs["Y"])
        return c.outputs[0]
    fit = _menu_switch(N, L, "VECTOR", FITS, gi.outputs["Fit"], (-650, -550))
    L.new(wh(gw, gh, -850, -450), fit.inputs[1])
    L.new(wh(math("MULTIPLY", -1000, -950, s_in, info.outputs["Width"]),
             math("MULTIPLY", -1000, -1050, s_in, info.outputs["Height"]), -850, -950), fit.inputs[2])
    L.new(wh(math("MULTIPLY", -1000, -1150, s_fill, info.outputs["Width"]),
             math("MULTIPLY", -1000, -1250, s_fill, info.outputs["Height"]), -850, -1150), fit.inputs[3])
    ng.interface.items_tree["Fit"].default_value = FITS[0][0]
    fsep = node("ShaderNodeSeparateXYZ", -500, -550); L.new(fit.outputs[0], fsep.inputs[0])
    W, H = fsep.outputs["X"], fsep.outputs["Y"]

    # u, v
    pos = node("GeometryNodeInputPosition", -1550, -1300)
    sp = node("ShaderNodeSeparateXYZ", -1350, -1300); L.new(pos.outputs[0], sp.inputs[0])
    off_x = math("MULTIPLY", -500, -500, math("SUBTRACT", -650, -500, gw, W), 0.5)
    off_y = math("MULTIPLY", -500, -700, math("SUBTRACT", -650, -700, gh, H), 0.5)
    u = math("DIVIDE", -300, -1250,
             math("SUBTRACT", -450, -1250, math("SUBTRACT", -650, -1250, sp.outputs["X"], smin.outputs["X"]), off_x), W)
    v = math("DIVIDE", -300, -1450,
             math("SUBTRACT", -450, -1450, math("SUBTRACT", -650, -1450, sp.outputs["Y"], smin.outputs["Y"]), off_y), H)
    fu = node("GeometryNodeSwitch", -100, -1250, input_type="FLOAT")
    L.new(gi.outputs["Flip East-West"], fu.inputs["Switch"]); L.new(u, fu.inputs["False"])
    L.new(math("SUBTRACT", -250, -1350, 1.0, u), fu.inputs["True"])
    fv = node("GeometryNodeSwitch", -100, -1450, input_type="FLOAT")
    L.new(gi.outputs["Flip North-South"], fv.inputs["Switch"]); L.new(v, fv.inputs["False"])
    L.new(math("SUBTRACT", -250, -1550, 1.0, v), fv.inputs["True"])
    uv = node("ShaderNodeCombineXYZ", 80, -1350)
    L.new(fu.outputs[0], uv.inputs["X"]); L.new(fv.outputs[0], uv.inputs["Y"])

    # EXTEND (not CLIP): CLIP blends the outer half-pixel toward transparent black, which
    # halved the values on the grid's edge nodes. Outside-the-image is handled by a mask.
    tex = node("GeometryNodeImageTexture", 250, -1100, interpolation="Linear", extension="EXTEND")
    L.new(gi.outputs["Image"], tex.inputs["Image"]); L.new(uv.outputs[0], tex.inputs["Vector"])
    sepc = node("FunctionNodeSeparateColor", 450, -1000)
    L.new(tex.outputs["Color"], sepc.inputs["Color"])
    lum = math("ADD", 650, -900,
               math("ADD", 550, -850, math("MULTIPLY", 450, -800, sepc.outputs["Red"], 0.2126),
                    math("MULTIPLY", 450, -900, sepc.outputs["Green"], 0.7152)),
               math("MULTIPLY", 450, -1000, sepc.outputs["Blue"], 0.0722))
    ch = _menu_switch(N, L, "FLOAT", CHANNELS, gi.outputs["Channel"], (800, -900))
    L.new(lum, ch.inputs[1]); L.new(sepc.outputs["Red"], ch.inputs[2]); L.new(sepc.outputs["Green"], ch.inputs[3])
    L.new(sepc.outputs["Blue"], ch.inputs[4]); L.new(tex.outputs["Alpha"], ch.inputs[5])
    ng.interface.items_tree["Channel"].default_value = CHANNELS[0][0]

    # 0 outside the image (only happens with Fit Inside): 0 <= u <= 1 and 0 <= v <= 1
    inside = None
    for k, (val, lo_hi) in enumerate(((fu.outputs[0], 0), (fu.outputs[0], 1), (fv.outputs[0], 0), (fv.outputs[0], 1))):
        cmp = node("FunctionNodeCompare", 650, -1500 - 120 * k, data_type="FLOAT",
                   operation="GREATER_EQUAL" if lo_hi == 0 else "LESS_EQUAL")
        a_in = next(s for s in cmp.inputs if s.name == "A" and s.type == "VALUE")
        b_in = next(s for s in cmp.inputs if s.name == "B" and s.type == "VALUE")
        L.new(val, a_in); b_in.default_value = float(lo_hi) + (-1e-6 if lo_hi == 0 else 1e-6)
        if inside is None:
            inside = cmp.outputs[0]
        else:
            andn = node("FunctionNodeBooleanMath", 800, -1500 - 120 * k, operation="AND")
            L.new(inside, andn.inputs[0]); L.new(cmp.outputs[0], andn.inputs[1])
            inside = andn.outputs[0]
    masked = node("GeometryNodeSwitch", 900, -1100, input_type="FLOAT")
    masked.inputs["False"].default_value = 0.0
    L.new(inside, masked.inputs["Switch"]); L.new(ch.outputs[0], masked.inputs["True"])
    clamp = node("ShaderNodeClamp", 950, -900); L.new(masked.outputs[0], clamp.inputs["Value"])
    inv = node("GeometryNodeSwitch", 1100, -900, input_type="FLOAT")
    L.new(gi.outputs["Invert"], inv.inputs["Switch"]); L.new(clamp.outputs[0], inv.inputs["False"])
    L.new(math("SUBTRACT", 1000, -1050, 1.0, clamp.outputs[0]), inv.inputs["True"])
    gam = math("POWER", 1250, -900, inv.outputs[0], gi.outputs["Contrast (γ)"])
    rmap = node("ShaderNodeMapRange", 1250, -650)
    L.new(gam, rmap.inputs["Value"])
    L.new(gi.outputs["Min Factor (×)"], rmap.inputs["To Min"]); L.new(gi.outputs["Max Factor (×)"], rmap.inputs["To Max"])

    prev = node("GeometryNodeInputNamedAttribute", 1100, -400, data_type="FLOAT")
    L.new(tname.outputs[0], prev.inputs["Name"])
    prev1 = node("GeometryNodeSwitch", 1250, -400, input_type="FLOAT")
    prev1.inputs["False"].default_value = 1.0
    L.new(prev.outputs["Exists"], prev1.inputs["Switch"]); L.new(prev.outputs["Attribute"], prev1.inputs["True"])
    mul = math("MULTIPLY", 1400, -450, rmap.outputs["Result"], prev1.outputs[0])
    csw = _menu_switch(N, L, "FLOAT", COMBINE, gi.outputs["Combine"], (1400, -250))
    L.new(rmap.outputs["Result"], csw.inputs[1]); L.new(mul, csw.inputs[2])
    ng.interface.items_tree["Combine"].default_value = COMBINE[0][0]

    st = node("GeometryNodeStoreNamedAttribute", 1300, 0, data_type="FLOAT", domain="POINT")
    L.new(tname.outputs[0], st.inputs["Name"])
    L.new(gi.outputs["Geometry"], st.inputs["Geometry"]); L.new(csw.outputs[0], st.inputs["Value"])
    L.new(st.outputs[0], go.inputs[0])
    ng["ll_version"] = f"{IMAGE_VERSION}:{P.FIELDS_SIG}"
    return ng


def add_image(ob, target: str = "Uplift", image=None) -> bpy.types.Modifier:
    """Add an 'LL Image Field' modifier for ``target`` directly above 'LEMlab Model'."""
    ng = ensure_image_group()
    mod = ob.modifiers.new(f"LL {target} Image", "NODES")
    mod.node_group = ng
    for s in P.input_sockets(ng):
        if s.name == "Target":
            P.set_modifier_input(mod, s.identifier, target)
        elif s.name == "Image" and image is not None:
            P.set_modifier_input(mod, s.identifier, image)
    model_idx = list(ob.modifiers).index(ob.modifiers[NG.MODEL_GROUP])
    ob.modifiers.move(len(ob.modifiers) - 1, model_idx)
    return mod


# ---------------------------------------------------------------- reading fields
def _field_modifiers(ob):
    """Modifiers above 'LEMlab Model' (the ones that can author fields)."""
    out = []
    for m in ob.modifiers:
        if m.name == NG.MODEL_GROUP:
            break
        out.append(m)
    return out


def signature(ob) -> str:
    """Hash of everything above 'LEMlab Model' that can change the fields.

    Covers modifier order, groups, on/off state and input values, and vertex
    group names. Painted weights are not included.
    """
    parts = []
    for m in _field_modifiers(ob):
        entry = [m.name, m.type, bool(m.show_viewport)]
        if m.type == "NODES" and m.node_group is not None:
            entry.append(m.node_group.name)
            for s in P.input_sockets(m.node_group):
                v = P._modifier_input(m, s.identifier)
                entry.append([s.name, v.name if hasattr(v, "name") else v
                              if isinstance(v, (int, float, str, bool)) else str(v)])
        parts.append(entry)
    parts.append(sorted(vg.name for vg in ob.vertex_groups))
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:12]


def evaluate_fields(ob) -> dict[str, np.ndarray | None]:
    """Each field's value map (UI units) per node, evaluated up to and including 'LEMlab Model'.

    Modifiers after it (display: walls may delete nodes) are switched off for
    the evaluation and restored afterwards. A field is None if it could not be read.
    """
    out = {f.key: None for f in P.FIELDS_SPEC}
    names = [m.name for m in ob.modifiers]
    if NG.MODEL_GROUP not in names:
        return out
    after = ob.modifiers[names.index(NG.MODEL_GROUP) + 1:]
    saved = [(m, m.show_viewport) for m in after]
    try:
        for m, _ in saved:
            m.show_viewport = False
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            if len(me.vertices) == len(ob.data.vertices):
                for f in P.FIELDS_SPEC:
                    attr = me.attributes.get(f.value_attr)
                    if attr is not None:
                        a = np.empty(len(me.vertices), dtype=np.float32)
                        attr.data.foreach_get("value", a)
                        out[f.key] = a.astype(np.float64)
        finally:
            ev.to_mesh_clear()
    finally:
        for m, vis in saved:
            m.show_viewport = vis
        bpy.context.evaluated_depsgraph_get().update()
    return out


def evaluate_uplift(ob, depsgraph=None):  # v0.6 name
    return evaluate_fields(ob)["uplift"]


def _stats_from_evaluated(ob, depsgraph) -> dict[str, list[float]]:
    ev = ob.evaluated_get(depsgraph)
    data = getattr(ev, "data", None)
    out = {}
    for f in P.FIELDS_SPEC:
        attr = data.attributes.get(f.value_attr) if data is not None else None
        if attr is None or not len(attr.data):
            continue
        a = np.empty(len(attr.data), dtype=np.float32)
        attr.data.foreach_get("value", a)
        out[f.key] = [float(a.min()), float(a.max()), float(a.mean())]
    return out


def _stats_key(ob) -> str:
    mod = ob.modifiers.get(NG.MODEL_GROUP)
    vals = [NG.group_input(mod, P.BY_KEY[k].name) for f in P.FIELDS_SPEC for k in (f.base, f.use)]
    return f"{signature(ob)}|{vals}|{len(ob.data.vertices)}"


def field_is_spatial(ob, field) -> bool:
    s = ob.get(f"ll_{field.key}_stats")
    return bool(s) and (s[1] - s[0]) > 1e-9 * max(1.0, abs(s[1]))


@persistent
def _on_depsgraph(scene, depsgraph=None):
    """Keep ob['ll_<key>_stats'] = [min, max, mean] current for the panel and legend."""
    if depsgraph is None:
        return
    for ob in scene.objects:
        if ob.type != "MESH" or not ob.get("ll_is_landscape") or NG.MODEL_GROUP not in ob.modifiers:
            continue
        key = _stats_key(ob)
        if key == ob.get("ll_fields_key"):
            continue
        stats = _stats_from_evaluated(ob, depsgraph)
        if stats:
            for k, v in stats.items():
                ob[f"ll_{k}_stats"] = v
            ob["ll_fields_key"] = key


def register():
    bpy.app.handlers.depsgraph_update_post.insert(0, _on_depsgraph)  # before the legend's handler


def unregister():
    while _on_depsgraph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph)
