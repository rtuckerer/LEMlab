"""Node groups and materials created by the toolkit.

"LEMlab Model"   Geometry Nodes group that passes geometry through unchanged.
                  Its inputs ARE the simulation parameters (built from
                  params.SPEC), so they appear, with units, in the modifier
                  panel. Python reads them when you press Run.
"LL Terrain"      Display: Z = height field (true scale), and per-side
                  "walls" (the boundary rows of the grid) shown or hidden.
"LL Colormap"     Shader group: value (m) -> colour. The ONE place the
                  colormap and its range live, shared by the terrain and
                  the colour bar so they can never disagree.
"LL Elevation"    Terrain material: LL Colormap + channel overlay, lit.
"LL Colorbar"     Colour-bar material: LL Colormap as emission (unlit, exact).
"LL Legend Ink" / "LL Legend Paper"   Emission materials for legend text,
                  ticks and scale-bar segments.

Each group/material is tagged with a version and only rebuilt when the
version changes. Rebuilding the parameter group keeps users' values
(matched by input name).
"""

from __future__ import annotations

import bpy

from . import params as P

MODEL_GROUP = "LEMlab Model"
TERRAIN_GROUP = "LL Terrain"
COLORMAP_GROUP = "LL Colormap"
UPLIFT_COLORMAP_GROUP = "LL Uplift Colormap"
UPLIFT_COLORBAR_MATERIAL = "LL Uplift Colorbar"
MATERIAL = "LL Elevation"
COLORBAR_MATERIAL = "LL Colorbar"
INK_MATERIAL = "LL Legend Ink"
PAPER_MATERIAL = "LL Legend Paper"
TERRAIN_VERSION = 8
COLORMAP_VERSION = 1
MATERIAL_VERSION = 8

COLOR_MODES = (("Elevation", "Colour by elevation (m)"),) + tuple(
    (f.color_mode, f"Input: the {f.label.lower()} map the model uses ({f.units})") for f in P.FIELDS_SPEC
) + tuple(
    (o.color_mode, f"Output: {o.description} ({o.units})") for o in P.OUTPUTS_SPEC
)
WALLS = ("North", "East", "South", "West")

# inferno key colours (uplift preview: dark = slow, bright = fast)
INFERNO = (
    (0.00, (0.001, 0.000, 0.014)),
    (0.20, (0.258, 0.039, 0.406)),
    (0.40, (0.578, 0.148, 0.404)),
    (0.60, (0.865, 0.317, 0.226)),
    (0.80, (0.988, 0.645, 0.040)),
    (1.00, (0.988, 0.998, 0.645)),
)

# viridis key colours
VIRIDIS = (
    (0.00, (0.267, 0.005, 0.329)),
    (0.25, (0.229, 0.322, 0.546)),
    (0.50, (0.128, 0.567, 0.551)),
    (0.75, (0.369, 0.789, 0.383)),
    (1.00, (0.993, 0.906, 0.144)),
)


# ---------------------------------------------------------------- helpers
def _new_input(ng, name, socket_type, *, parent=None, description=""):
    return ng.interface.new_socket(
        name=name, description=description, in_out="INPUT", socket_type=socket_type, parent=parent
    )


def _sock(sockets, name, stype=None):
    """First socket called ``name`` (optionally of RNA type, e.g. 'VALUE')."""
    for s in sockets:
        if s.name == name and (stype is None or s.type == stype):
            return s
    raise KeyError(name)


def _modifiers_using(ng):
    return [m for ob in bpy.data.objects for m in ob.modifiers if m.type == "NODES" and m.node_group == ng]


def group_input(mod, name):
    """Current value of the input called ``name`` on a nodes modifier (None if absent)."""
    if mod is None or mod.node_group is None:
        return None
    for item in P.input_sockets(mod.node_group):
        if item.name == name:
            return P._modifier_input(mod, item.identifier)
    return None


# ---------------------------------------------------------------- LEMlab Model
def ensure_model_group() -> bpy.types.NodeTree:
    """Create or upgrade the parameter group, keeping users' values.

    Rebuilding an interface resets modifier inputs, so values are captured by
    input name first and written back; new inputs get their defaults.
    """
    ng = bpy.data.node_groups.get(MODEL_GROUP)
    if ng is not None and ng.get("ll_spec_version") == P.SPEC_STAMP:
        return ng
    saved: dict = {}
    if ng is None:
        ng = bpy.data.node_groups.new(MODEL_GROUP, "GeometryNodeTree")
    else:
        for m in _modifiers_using(ng):
            vals = {s.name: P._modifier_input(m, s.identifier) for s in P.input_sockets(ng)}
            if any(v not in (None, 0, 0.0, False) for v in vals.values()):  # skip wiped (all-zero) modifiers
                saved[m] = vals
    ng.nodes.clear()
    ng.interface.clear()
    ng.description = (
        "Simulation parameters (Landlab model). Geometry passes through unchanged; "
        "press Run in the 3D View sidebar (LEMlab tab) to simulate with these values."
    )
    _new_input(ng, "Geometry", "NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    panels = {name: ng.interface.new_panel(name) for name in P.PANELS}
    stypes = {"INT": "NodeSocketInt", "FLOAT": "NodeSocketFloat", "BOOL": "NodeSocketBool",
              "MENU": "NodeSocketMenu"}
    for p in P.SPEC:
        s = _new_input(ng, p.name, stypes[p.kind], parent=panels[p.panel], description=p.description)
        if p.kind == "MENU":
            continue  # default set after the Menu Switch defines its items
        s.default_value = P.coerce(p, p.default)
        if p.kind != "BOOL":
            s.min_value, s.max_value = p.min, p.max
    gi = ng.nodes.new("NodeGroupInput")
    go = ng.nodes.new("NodeGroupOutput")
    gi.location, go.location = (-400, 0), (400, 0)
    # Geometry passes through unchanged. A MENU input needs a Menu Switch to
    # define its items (it also keeps the dropdown "used" in the modifier).
    geo = gi.outputs[0]
    role_menus = {f"{r}_process" for r in P.ROLES}
    for k, p in enumerate(q for q in P.SPEC if q.kind == "MENU" and q.key not in role_menus):
        sw = ng.nodes.new("GeometryNodeMenuSwitch")
        sw.data_type = "GEOMETRY"
        sw.location = (-150 + 180 * k, 0)
        sw.label = p.name
        _set_menu_items(sw, p.items)
        ng.links.new(gi.outputs[p.name], sw.inputs[0])
        for j in range(len(p.items)):
            ng.links.new(geo, sw.inputs[1 + j])
        geo = sw.outputs[0]
        ng.interface.items_tree[p.name].default_value = p.default
    # Process menus: one Vector Menu Switch each. Item for process P =
    #   X: P's 1st spatial parameter (+ its other parameters x 0)
    #   Y: P's 2nd spatial parameter
    #   Z: 4 x P's index (1, 2, ...) + Use switch of field 1 + 2 x Use switch of field 2
    #   The "None" item is (0, 0, 0).
    # Only the selected item's inputs are needed, so Blender hides the inputs of
    # processes that are not selected. Field previews read their base value
    # from here (masked by Z == index), so they hide with their process too.
    process_terms, field_bases, field_uses = [], {}, {}
    for k, role in enumerate(P.ROLES):
        p = P.BY_KEY[f"{role}_process"]
        sw = ng.nodes.new("GeometryNodeMenuSwitch")
        sw.data_type = "VECTOR"
        sw.location = (-150 + 400 * k, -3200)
        sw.label = p.name
        _set_menu_items(sw, p.items)
        ng.links.new(gi.outputs[p.name], sw.inputs[0])
        sep = ng.nodes.new("ShaderNodeSeparateXYZ"); sep.location = (100 + 400 * k, -3200)
        ng.links.new(sw.outputs[0], sep.inputs[0])
        for j, (label, _desc) in enumerate(p.items):
            cls = P.PROCESS_BY_LABEL.get(label)
            if cls is None:
                continue
            y = -3300 - 300 * j
            params = [q for q in P.SPEC if q.process == cls.KEY or cls.KEY in q.used_by]
            spatial = [f for f in P.FIELDS_SPEC if f.process == cls.KEY][:2]
            packed = {P.BY_KEY[f.base].name for f in spatial}
            vec = ng.nodes.new("ShaderNodeCombineXYZ"); vec.location = (-350 + 400 * k, y)
            z = None
            for bit, f in zip((1.0, 2.0), spatial):
                t = ng.nodes.new("ShaderNodeMath"); t.operation = "MULTIPLY"; t.inputs[1].default_value = bit
                t.location = (-650 + 400 * k, y - 150 - 100 * bit)
                ng.links.new(gi.outputs[P.BY_KEY[f.use].name], t.inputs[0])
                if z is None:
                    z = t.outputs[0]
                else:
                    a = ng.nodes.new("ShaderNodeMath"); a.operation = "ADD"; a.location = (-500 + 400 * k, y - 250)
                    ng.links.new(z, a.inputs[0]); ng.links.new(t.outputs[0], a.inputs[1]); z = a.outputs[0]
            if z is None:
                vec.inputs["Z"].default_value = 4.0 * (j + 1)
            else:
                a = ng.nodes.new("ShaderNodeMath"); a.operation = "ADD"; a.inputs[1].default_value = 4.0 * (j + 1)
                a.location = (-450 + 400 * k, y - 300)
                ng.links.new(z, a.inputs[0]); ng.links.new(a.outputs[0], vec.inputs["Z"])
            zeros = _zero_sum(ng, gi, [q.name for q in params if q.name not in packed], (-900 + 400 * k, y))
            x = gi.outputs[P.BY_KEY[spatial[0].base].name] if spatial else None
            if x is not None and zeros is not None:
                add = ng.nodes.new("ShaderNodeMath"); add.operation = "ADD"; add.location = (-500 + 400 * k, y)
                ng.links.new(x, add.inputs[0]); ng.links.new(zeros, add.inputs[1])
                x = add.outputs[0]
            x = x if x is not None else zeros
            if x is not None:
                ng.links.new(x, vec.inputs["X"])
            if len(spatial) > 1:
                ng.links.new(gi.outputs[P.BY_KEY[spatial[1].base].name], vec.inputs["Y"])
            ng.links.new(vec.outputs[0], sw.inputs[1 + j])
            idx = ng.nodes.new("ShaderNodeMath"); idx.operation = "DIVIDE"; idx.inputs[1].default_value = 4.0
            idx.location = (150 + 400 * k, y)
            ng.links.new(sep.outputs["Z"], idx.inputs[0])
            fl = ng.nodes.new("ShaderNodeMath"); fl.operation = "FLOOR"; fl.location = (230 + 400 * k, y)
            ng.links.new(idx.outputs[0], fl.inputs[0])
            is_sel = ng.nodes.new("ShaderNodeMath"); is_sel.operation = "COMPARE"
            is_sel.inputs[1].default_value = float(j + 1); is_sel.inputs[2].default_value = 0.5
            is_sel.location = (300 + 400 * k, y)
            ng.links.new(fl.outputs[0], is_sel.inputs[0])
            # use bits: use1 = Z mod 2, use2 = floor((Z mod 4) / 2)
            m2 = ng.nodes.new("ShaderNodeMath"); m2.operation = "FLOORED_MODULO"; m2.inputs[1].default_value = 2.0
            m4 = ng.nodes.new("ShaderNodeMath"); m4.operation = "FLOORED_MODULO"; m4.inputs[1].default_value = 4.0
            h = ng.nodes.new("ShaderNodeMath"); h.operation = "DIVIDE"; h.inputs[1].default_value = 2.0
            u2 = ng.nodes.new("ShaderNodeMath"); u2.operation = "FLOOR"
            for n_, dx in ((m2, 0), (m4, 80), (h, 160), (u2, 240)):
                n_.location = (150 + 400 * k + dx, y - 250)
            ng.links.new(sep.outputs["Z"], m2.inputs[0]); ng.links.new(sep.outputs["Z"], m4.inputs[0])
            ng.links.new(m4.outputs[0], h.inputs[0]); ng.links.new(h.outputs[0], u2.inputs[0])
            for f, bit in zip(spatial, (m2.outputs[0], u2.outputs[0])):
                field_uses[f.key] = bit
            for f, comp in zip(spatial, "XY"):
                masked = ng.nodes.new("ShaderNodeMath"); masked.operation = "MULTIPLY"
                masked.location = (450 + 400 * k, y - (0 if comp == "X" else 120))
                masked.label = f"{f.label} base (0 if {cls.LABEL} is not selected)"
                ng.links.new(sep.outputs[comp], masked.inputs[0]); ng.links.new(is_sel.outputs[0], masked.inputs[1])
                field_bases[f.key] = masked.outputs[0]
        ng.interface.items_tree[p.name].default_value = p.default
        process_terms.append(sep.outputs["Z"])  # x 0 below: keeps the switch connected
    for k, field in enumerate(P.FIELDS_SPEC):
        geo = _build_field(ng, gi, geo, field, -500 - 700 * k,
                           base=field_bases.get(field.key), use=field_uses.get(field.key))
    _keep_inputs_active(ng, gi, process_terms)
    ng.links.new(geo, go.inputs[0])
    ng["ll_spec_version"] = P.SPEC_STAMP
    reset_modifier_values(ng, saved)
    return ng


def _set_menu_items(sw, items) -> None:
    enum = sw.enum_definition.enum_items
    while len(enum) > len(items):
        enum.remove(enum[-1])
    while len(enum) < len(items):
        enum.new("_")
    for item, (name, desc) in zip(enum, items):
        item.name, item.description = name, desc


def _zero_sum(ng, gi, names, loc):
    """Sum of (input x 0) over the named group inputs (None if no names)."""
    N, L = ng.nodes, ng.links
    acc = None
    for i, name in enumerate(names):
        z = N.new("ShaderNodeMath"); z.operation = "MULTIPLY"; z.inputs[1].default_value = 0.0
        z.label = "read by the add-on"; z.location = (loc[0] - 150 * i, loc[1])
        L.new(gi.outputs[name], z.inputs[0])
        if acc is None:
            acc = z.outputs[0]
        else:
            a = N.new("ShaderNodeMath"); a.operation = "ADD"; a.location = (loc[0] - 150 * i, loc[1] - 120)
            L.new(acc, a.inputs[0]); L.new(z.outputs[0], a.inputs[1])
            acc = a.outputs[0]
    return acc


def _build_field(ng, gi, geo, field, y0, base=None, use=None):
    """Store one spatial field so it can be previewed live and read at Run.

    factor = <factor_attr> if (Use ... Field and the attribute exists) else 1
    <value_attr> = base parameter (UI units) x factor      (read by the add-on at Run)
    <norm_attr>  = value rescaled to 0..1                   (preview colours)
    """
    N, L = ng.nodes, ng.links
    x0 = 200
    use_name = P.BY_KEY[field.use].name
    base_name = P.BY_KEY[field.base].name
    fa = N.new("GeometryNodeInputNamedAttribute"); fa.data_type = "FLOAT"; fa.location = (x0, y0)
    fa.inputs["Name"].default_value = field.factor_attr
    use_src = use
    use = N.new("FunctionNodeBooleanMath"); use.operation = "AND"; use.location = (x0 + 200, y0 - 150)
    L.new(use_src if use_src is not None else gi.outputs[use_name], use.inputs[0])
    L.new(fa.outputs["Exists"], use.inputs[1])
    sw = N.new("GeometryNodeSwitch"); sw.input_type = "FLOAT"; sw.location = (x0 + 380, y0)
    sw.inputs["False"].default_value = 1.0
    L.new(use.outputs[0], sw.inputs["Switch"]); L.new(fa.outputs["Attribute"], sw.inputs["True"])
    mul = N.new("ShaderNodeMath"); mul.operation = "MULTIPLY"; mul.location = (x0 + 560, y0)
    L.new(sw.outputs[0], mul.inputs[0])
    L.new(base if base is not None else gi.outputs[base_name], mul.inputs[1])
    st = N.new("GeometryNodeStoreNamedAttribute"); st.data_type = "FLOAT"; st.domain = "POINT"
    st.name = f"LL_Store_{field.key}"
    st.location = (x0 + 760, y0 + 250); st.inputs["Name"].default_value = field.value_attr
    st.label = f"{field.label} map used by the model ({field.units})"
    L.new(geo, st.inputs["Geometry"]); L.new(mul.outputs[0], st.inputs["Value"])

    rd = N.new("GeometryNodeInputNamedAttribute"); rd.data_type = "FLOAT"; rd.location = (x0 + 760, y0 - 250)
    rd.inputs["Name"].default_value = field.value_attr
    stat = N.new("GeometryNodeAttributeStatistic"); stat.data_type = "FLOAT"; stat.domain = "POINT"
    stat.location = (x0 + 960, y0 - 150)
    L.new(st.outputs[0], stat.inputs["Geometry"]); L.new(rd.outputs["Attribute"], stat.inputs["Attribute"])
    mr = N.new("ShaderNodeMapRange"); mr.location = (x0 + 1160, y0 - 150)
    L.new(rd.outputs["Attribute"], mr.inputs["Value"])
    L.new(stat.outputs["Min"], mr.inputs["From Min"]); L.new(stat.outputs["Max"], mr.inputs["From Max"])
    sn = N.new("GeometryNodeStoreNamedAttribute"); sn.data_type = "FLOAT"; sn.domain = "POINT"
    sn.location = (x0 + 1360, y0 + 250); sn.inputs["Name"].default_value = field.norm_attr
    L.new(st.outputs[0], sn.inputs["Geometry"]); L.new(mr.outputs["Result"], sn.inputs["Value"])
    return sn.outputs[0]


def _keep_inputs_active(ng, gi, extra=()) -> None:
    """Make Blender show every parameter as active in the modifier panel.

    Most parameters are read by Python at Run, not by these nodes, and Blender
    greys out inputs that nothing uses. Each unused input is multiplied by 0 and
    added to the stored uplift map: the result is unchanged, the inputs stay active.
    ``extra``: further zero-valued sockets to add (the process menu switches).
    """
    N, L = ng.nodes, ng.links
    st = N.get(f"LL_Store_{P.FIELDS_SPEC[0].key}")
    used = {lk.from_socket.name for lk in ng.links if lk.from_node == gi}
    names = [q.name for q in P.SPEC
             if q.kind != "MENU" and q.name not in used and not q.process and not q.used_by]
    acc = _zero_sum(ng, gi, names, (-200, -2800))
    for i, sock in enumerate(extra):
        z = N.new("ShaderNodeMath"); z.operation = "MULTIPLY"; z.inputs[1].default_value = 0.0
        z.location = (500 + 150 * i, -2900)
        L.new(sock, z.inputs[0])
        if acc is None:
            acc = z.outputs[0]
            continue
        a = N.new("ShaderNodeMath"); a.operation = "ADD"; a.location = (500 + 150 * i, -3000)
        L.new(acc, a.inputs[0]); L.new(z.outputs[0], a.inputs[1])
        acc = a.outputs[0]
    if acc is None or st is None:
        return
    value_link = next(lk for lk in st.inputs["Value"].links)
    add = N.new("ShaderNodeMath"); add.operation = "ADD"; add.location = (st.location.x - 150, st.location.y - 200)
    L.new(value_link.from_socket, add.inputs[0]); L.new(acc, add.inputs[1])
    L.new(add.outputs[0], st.inputs["Value"])


def snapshot_modifier_values(ng) -> dict:
    """{modifier: {input name: value}} for every modifier using ``ng`` (before a rebuild)."""
    if ng is None:
        return {}
    return {m: {s.name: P._modifier_input(m, s.identifier) for s in P.input_sockets(ng)}
            for m in _modifiers_using(ng)}


def restore_modifier_values(ng, saved: dict) -> None:
    """After a rebuild: put saved values back by input name; new inputs get their defaults."""
    for m in _modifiers_using(ng):
        vals = saved.get(m, {})
        for sock in P.input_sockets(ng):
            v = vals.get(sock.name)
            if v is None:
                v = getattr(sock, "default_value", None)
            if v is None:
                continue
            try:
                P.set_modifier_input(m, sock.identifier, v)
            except (TypeError, ValueError):  # e.g. a menu item that no longer exists
                pass


def reset_modifier_values(ng, saved=None) -> None:
    """Write saved values (by input name) or SPEC defaults into every modifier using ``ng``."""
    saved = saved or {}
    sockets = {s.name: s for s in P.input_sockets(ng)}
    for m in _modifiers_using(ng):
        old = saved.get(m, {})
        for p in P.SPEC:
            sock = sockets.get(p.name)
            if sock is None:
                continue
            v = old.get(p.name)
            P.set_modifier_input(m, sock.identifier, P.coerce(p, p.default if v is None else v))


# ---------------------------------------------------------------- LL Terrain
def ensure_terrain_group() -> bpy.types.NodeTree:
    ng = bpy.data.node_groups.get(TERRAIN_GROUP)
    if ng is not None and ng.get("ll_version") == f"{TERRAIN_VERSION}:{P.FIELDS_SIG}":
        return ng
    saved = {}
    if ng is None:
        ng = bpy.data.node_groups.new(TERRAIN_GROUP, "GeometryNodeTree")
    else:
        for m in _modifiers_using(ng):
            saved[m] = {s.name: P._modifier_input(m, s.identifier) for s in P.input_sockets(ng)}
    ng.nodes.clear()
    ng.interface.clear()
    ng.description = (
        "Display a Landlab grid mesh at true scale: Z = height field. "
        "Walls = the grid's outer row of nodes on each side; hide them to remove the edge cliffs "
        "(display only, the simulation is unchanged)."
    )
    _new_input(ng, "Geometry", "NodeSocketGeometry")
    s = _new_input(ng, "Height Field", "NodeSocketString",
                   description="Name of the node attribute used as height (m)")
    s.default_value = "topographic__elevation"
    s = _new_input(ng, "Smooth Shading", "NodeSocketBool")
    s.default_value = True
    _new_input(ng, "Color By", "NodeSocketMenu",
               description="Terrain colours: elevation, or one of the spatial parameter maps "
                           "the model uses (uplift, erodibility, diffusivity)")
    walls = ng.interface.new_panel("Walls (display only)")
    for side in WALLS:
        s = _new_input(ng, f"Show {side} Wall", "NodeSocketBool", parent=walls,
                       description=f"Show the outer row of nodes on the {side.lower()} side. "
                                   "These boundary nodes are not uplifted, so they form a cliff "
                                   "down to ~0 m. Hiding them does not change the simulation")
        s.default_value = True
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    N, L = ng.nodes, ng.links
    gi = N.new("NodeGroupInput"); gi.location = (-1400, 0)
    go = N.new("NodeGroupOutput"); go.location = (700, 0)

    # --- which points lie on each edge:
    #     ll_edge_<side> attributes written by the add-on from the grid's perimeter nodes
    #     (exact for raster and for the zig-zag sides of a hex grid), OR'd with a
    #     bounding-box test so meshes made before v0.5 still work.
    bb = N.new("GeometryNodeBoundBox"); bb.location = (-1150, -250)
    smin = N.new("ShaderNodeSeparateXYZ"); smin.location = (-950, -200); smin.label = "Min"
    smax = N.new("ShaderNodeSeparateXYZ"); smax.location = (-950, -350); smax.label = "Max"
    pos = N.new("GeometryNodeInputPosition"); pos.location = (-1150, -500)
    sp_ = N.new("ShaderNodeSeparateXYZ"); sp_.location = (-950, -500); sp_.label = "Position"
    L.new(gi.outputs["Geometry"], bb.inputs["Geometry"])
    L.new(bb.outputs["Min"], smin.inputs[0]); L.new(bb.outputs["Max"], smax.inputs[0])
    L.new(pos.outputs[0], sp_.inputs[0])
    # side -> (position component, bbox output)
    tests = {"North": ("Y", smax), "South": ("Y", smin), "East": ("X", smax), "West": ("X", smin)}
    hidden = []
    for i, side in enumerate(WALLS):
        comp, sep = tests[side]
        cmp = N.new("FunctionNodeCompare"); cmp.location = (-700, -150 - 160 * i); cmp.label = f"On {side} edge"
        cmp.data_type, cmp.operation = "FLOAT", "EQUAL"
        _sock(cmp.inputs, "Epsilon", "VALUE").default_value = 0.01  # metres
        L.new(sp_.outputs[comp], _sock(cmp.inputs, "A", "VALUE"))
        L.new(sep.outputs[comp], _sock(cmp.inputs, "B", "VALUE"))
        edge = N.new("GeometryNodeInputNamedAttribute"); edge.data_type = "BOOLEAN"
        edge.location = (-900, -800 - 120 * i)
        edge.inputs["Name"].default_value = f"ll_edge_{side.lower()}"
        on = N.new("FunctionNodeBooleanMath"); on.operation = "OR"
        on.location = (-600, -150 - 160 * i); on.label = f"On {side} edge"
        L.new(cmp.outputs[0], on.inputs[0]); L.new(edge.outputs["Attribute"], on.inputs[1])
        hide = N.new("FunctionNodeBooleanMath"); hide.operation = "NIMPLY"  # on edge AND NOT shown
        hide.location = (-480, -150 - 160 * i); hide.label = f"Hide {side}"
        L.new(on.outputs[0], hide.inputs[0])
        L.new(gi.outputs[f"Show {side} Wall"], hide.inputs[1])
        hidden.append(hide)
    or1 = N.new("FunctionNodeBooleanMath"); or1.operation = "OR"; or1.location = (-280, -200)
    or2 = N.new("FunctionNodeBooleanMath"); or2.operation = "OR"; or2.location = (-280, -450)
    or3 = N.new("FunctionNodeBooleanMath"); or3.operation = "OR"; or3.location = (-100, -300)
    L.new(hidden[0].outputs[0], or1.inputs[0]); L.new(hidden[1].outputs[0], or1.inputs[1])
    L.new(hidden[2].outputs[0], or2.inputs[0]); L.new(hidden[3].outputs[0], or2.inputs[1])
    L.new(or1.outputs[0], or3.inputs[0]); L.new(or2.outputs[0], or3.inputs[1])
    dele = N.new("GeometryNodeDeleteGeometry"); dele.domain = "POINT"; dele.location = (-100, 0)
    L.new(gi.outputs["Geometry"], dele.inputs["Geometry"])
    L.new(or3.outputs[0], dele.inputs["Selection"])

    # --- height
    na = N.new("GeometryNodeInputNamedAttribute"); na.data_type = "FLOAT"; na.location = (-100, 250)
    xyz = N.new("ShaderNodeCombineXYZ"); xyz.location = (280, 250)
    sp = N.new("GeometryNodeSetPosition"); sp.location = (300, 0)
    ss = N.new("GeometryNodeSetShadeSmooth"); ss.location = (500, 0)
    L.new(gi.outputs["Height Field"], na.inputs["Name"])
    L.new(na.outputs["Attribute"], xyz.inputs["Z"])
    L.new(dele.outputs[0], sp.inputs["Geometry"])
    L.new(xyz.outputs[0], sp.inputs["Offset"])
    L.new(sp.outputs[0], ss.inputs["Geometry"])
    L.new(gi.outputs["Smooth Shading"], ss.inputs["Shade Smooth"])

    # --- colour mode for the material: 0 = elevation, 1 = uplift rate
    ms = N.new("GeometryNodeMenuSwitch"); ms.data_type = "FLOAT"; ms.location = (500, 300)
    items = ms.enum_definition.enum_items
    while len(items) < len(COLOR_MODES):
        items.new("_")
    for item, (name, desc) in zip(items, COLOR_MODES):
        item.name, item.description = name, desc
    for j in range(len(COLOR_MODES)):
        ms.inputs[1 + j].default_value = float(j)
    L.new(gi.outputs["Color By"], ms.inputs[0])
    cm = N.new("GeometryNodeStoreNamedAttribute"); cm.data_type = "FLOAT"; cm.domain = "POINT"
    cm.location = (650, 0); cm.inputs["Name"].default_value = "ll_color_mode"
    L.new(ss.outputs[0], cm.inputs["Geometry"]); L.new(ms.outputs[0], cm.inputs["Value"])
    geo = cm.outputs[0]
    # --- pack every display's 0..1 value four to a colour attribute (ll_disp_<n>), so the
    #     material reads a few attributes instead of one per display (GPU shaders can read
    #     only ~15 mesh attributes). Missing attributes read as 0.
    for pk in range(n_packs()):
        cc = N.new("FunctionNodeCombineColor"); cc.location = (700, -300 - 250 * pk)
        for ch, d in enumerate(P.DISPLAYS[4 * pk:4 * pk + 4]):
            na_ = N.new("GeometryNodeInputNamedAttribute"); na_.data_type = "FLOAT"
            na_.location = (500, -250 - 250 * pk - 60 * ch)
            na_.inputs["Name"].default_value = d.norm_attr
            L.new(na_.outputs["Attribute"], cc.inputs[ch])
        sp_ = N.new("GeometryNodeStoreNamedAttribute"); sp_.data_type = "FLOAT_COLOR"; sp_.domain = "POINT"
        sp_.location = (900 + 150 * pk, 0); sp_.inputs["Name"].default_value = f"ll_disp_{pk}"
        sp_.label = "Packed display values for the material"
        L.new(geo, sp_.inputs["Geometry"]); L.new(cc.outputs[0], sp_.inputs["Value"])
        geo = sp_.outputs[0]
    L.new(geo, go.inputs[0])
    go.location = (1100 + 150 * n_packs(), 0)
    ng.interface.items_tree["Color By"].default_value = COLOR_MODES[0][0]
    ng["ll_version"] = f"{TERRAIN_VERSION}:{P.FIELDS_SIG}"

    # Restore users' display settings; inputs that are new get their defaults
    # (a rebuilt interface otherwise leaves them at 0 / off).
    for m in _modifiers_using(ng):
        vals = saved.get(m, {})
        for sock in P.input_sockets(ng):
            v = vals.get(sock.name)
            P.set_modifier_input(m, sock.identifier, sock.default_value if v is None else v)
    return ng


# ---------------------------------------------------------------- colormap + materials
def ensure_colormap_group() -> bpy.types.ShaderNodeTree:
    ng = bpy.data.node_groups.get(COLORMAP_GROUP)
    if ng is not None and ng.get("ll_version") == COLORMAP_VERSION:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(COLORMAP_GROUP, "ShaderNodeTree")
    ng.nodes.clear()
    ng.interface.clear()
    ng.description = "Elevation (m) -> viridis colour. Range is set by the LEMlab add-on after each run."
    ng.interface.new_socket(name="Value", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    N, L = ng.nodes, ng.links
    gi = N.new("NodeGroupInput"); gi.location = (-500, 0)
    go = N.new("NodeGroupOutput"); go.location = (300, 0)
    mr = N.new("ShaderNodeMapRange"); mr.location = (-300, 0); mr.name = "LL_ElevRange"
    mr.label = "Range (m), set by the add-on"
    ramp = N.new("ShaderNodeValToRGB"); ramp.location = (-80, 0); ramp.name = "LL_Ramp"
    el = ramp.color_ramp.elements
    el[0].position, el[0].color = VIRIDIS[0][0], (*VIRIDIS[0][1], 1)
    el[1].position, el[1].color = VIRIDIS[-1][0], (*VIRIDIS[-1][1], 1)
    for pos, col in VIRIDIS[1:-1]:
        el.new(pos).color = (*col, 1)
    L.new(gi.outputs[0], mr.inputs["Value"]); L.new(mr.outputs["Result"], ramp.inputs["Fac"])
    L.new(ramp.outputs["Color"], go.inputs[0])
    ng["ll_version"] = COLORMAP_VERSION
    return ng


def _fresh_material(name, version):
    mat = bpy.data.materials.get(name)
    if mat is not None and mat.get("ll_version") == version:
        return mat, False
    if mat is None:
        mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    mat["ll_version"] = version
    return mat, True


def n_packs() -> int:
    """Number of ll_disp_<n> colour attributes holding the display values (4 per attribute)."""
    return (len(P.DISPLAYS) + 3) // 4


def ensure_material() -> bpy.types.Material:
    """Terrain material: shared colormap + channel overlay, lit (shows relief)."""
    cmap = ensure_colormap_group()
    old = bpy.data.materials.get(MATERIAL)
    old_gt = old.node_tree.nodes.get("LL_ChannelThreshold") if old and old.node_tree else None
    threshold = old_gt.inputs[1].default_value if old_gt else 5.3
    mat, rebuilt = _fresh_material(MATERIAL, f"{MATERIAL_VERSION}:{P.FIELDS_SIG}")
    if not rebuilt:
        return mat
    M, K = mat.node_tree.nodes, mat.node_tree.links
    out = M.new("ShaderNodeOutputMaterial"); out.location = (900, 0)
    bsdf = M.new("ShaderNodeBsdfPrincipled"); bsdf.location = (650, 0)
    bsdf.inputs["Roughness"].default_value = 1.0
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.0
    az = M.new("ShaderNodeAttribute"); az.location = (-500, 150)
    az.attribute_type, az.attribute_name = "GEOMETRY", "topographic__elevation"
    grp = M.new("ShaderNodeGroup"); grp.node_tree = cmap; grp.location = (-250, 150)
    aa = M.new("ShaderNodeAttribute"); aa.location = (-500, -200)
    aa.attribute_type, aa.attribute_name = "GEOMETRY", "drainage_area"
    lg = M.new("ShaderNodeMath"); lg.operation = "LOGARITHM"; lg.inputs[1].default_value = 10.0
    lg.location = (-250, -200)
    gt = M.new("ShaderNodeMath"); gt.operation = "GREATER_THAN"; gt.name = "LL_ChannelThreshold"
    gt.label = "log10 drainage area threshold (m²)"; gt.inputs[1].default_value = threshold
    gt.location = (-50, -200)
    mix = M.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.location = (300, 50)
    mix.inputs[7].default_value = (0.05, 0.25, 0.85, 1.0)
    K.new(az.outputs["Fac"], grp.inputs[0])
    # Color By (set on LL Terrain): ll_color_mode 0 = elevation, k = P.DISPLAYS[k-1]
    amode = M.new("ShaderNodeAttribute"); amode.location = (-500, 700)
    amode.attribute_type, amode.attribute_name = "GEOMETRY", "ll_color_mode"
    # Per-view-layer override (EXR render layers): view layer property ll_color_override
    # = mode + 1; 0 or missing = follow Color By.  mode = geo + (ovr > 0.5) * (ovr - 1 - geo)
    ovr = M.new("ShaderNodeAttribute"); ovr.location = (-500, 950)
    ovr.attribute_type, ovr.attribute_name = "VIEW_LAYER", "ll_color_override"
    ovr.label = "View layer override (mode + 1)"
    on = M.new("ShaderNodeMath"); on.operation = "GREATER_THAN"; on.inputs[1].default_value = 0.5
    on.location = (-300, 1000)
    m1 = M.new("ShaderNodeMath"); m1.operation = "SUBTRACT"; m1.inputs[1].default_value = 1.0
    m1.location = (-300, 900)
    d = M.new("ShaderNodeMath"); d.operation = "SUBTRACT"; d.location = (-150, 900)
    md = M.new("ShaderNodeMath"); md.operation = "MULTIPLY"; md.location = (0, 950)
    mode = M.new("ShaderNodeMath"); mode.operation = "ADD"; mode.location = (150, 850); mode.label = "Colour mode"
    K.new(ovr.outputs["Fac"], on.inputs[0]); K.new(ovr.outputs["Fac"], m1.inputs[0])
    K.new(m1.outputs[0], d.inputs[0]); K.new(amode.outputs["Fac"], d.inputs[1])
    K.new(on.outputs[0], md.inputs[0]); K.new(d.outputs[0], md.inputs[1])
    K.new(amode.outputs["Fac"], mode.inputs[0]); K.new(md.outputs[0], mode.inputs[1])
    color_out = grp.outputs[0]
    packs, seps = {}, {}
    for k, f in enumerate(P.DISPLAYS, start=1):
        pk, ch = divmod(k - 1, 4)  # value packed by LL Terrain into ll_disp_<pk>, channel ch
        if pk not in packs:
            a = M.new("ShaderNodeAttribute"); a.location = (-900, 450 + 1000 * pk)
            a.attribute_type, a.attribute_name = "GEOMETRY", f"ll_disp_{pk}"
            sep = M.new("ShaderNodeSeparateColor"); sep.location = (-700, 450 + 1000 * pk)
            K.new(a.outputs["Color"], sep.inputs[0])
            packs[pk], seps[pk] = a, sep
        src = packs[pk].outputs["Alpha"] if ch == 3 else seps[pk].outputs[ch]
        fg = M.new("ShaderNodeGroup"); fg.node_tree = ensure_field_colormap_group(f); fg.location = (-250, 450 + 250 * k)
        fg.label = f.label
        K.new(src, fg.inputs[0])
        eq = M.new("ShaderNodeMath"); eq.operation = "COMPARE"; eq.location = (-250, 700 + 250 * k)
        eq.inputs[1].default_value = float(k); eq.inputs[2].default_value = 0.5
        K.new(mode.outputs[0], eq.inputs[0])
        cm = M.new("ShaderNodeMix"); cm.data_type = "RGBA"; cm.location = (50 + 150 * k, 300); cm.label = f"Color By {f.color_mode}"
        K.new(eq.outputs[0], cm.inputs["Factor"]); K.new(color_out, cm.inputs[6]); K.new(fg.outputs[0], cm.inputs[7])
        color_out = cm.outputs[2]
    K.new(aa.outputs["Fac"], lg.inputs[0]); K.new(lg.outputs[0], gt.inputs[0])
    # The blue channel overlay is for elevation and input maps; model outputs show
    # channels themselves (and the overlay would hide them).
    first_out = len(P.FIELDS_SPEC) + 1
    not_out = M.new("ShaderNodeMath"); not_out.operation = "LESS_THAN"; not_out.location = (100, -350)
    not_out.inputs[1].default_value = first_out - 0.5
    K.new(mode.outputs[0], not_out.inputs[0])
    ov = M.new("ShaderNodeMath"); ov.operation = "MULTIPLY"; ov.location = (200, -250)
    K.new(gt.outputs[0], ov.inputs[0]); K.new(not_out.outputs[0], ov.inputs[1])
    K.new(ov.outputs[0], mix.inputs["Factor"]); K.new(color_out, mix.inputs[6])
    K.new(mix.outputs[2], bsdf.inputs["Base Color"]); K.new(bsdf.outputs[0], out.inputs[0])
    return mat


def ensure_field_colormap_group(field) -> bpy.types.ShaderNodeTree:
    """Normalised field (0..1) -> colour. Edit freely; the add-on won't overwrite it."""
    ng = bpy.data.node_groups.get(field.colormap)
    if ng is not None and ng.get("ll_version") == 1:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(field.colormap, "ShaderNodeTree")
    ng.nodes.clear()
    ng.interface.clear()
    ng.description = f"{field.label} colours. Input is {field.norm_attr} (0 = lowest, 1 = highest)."
    ng.interface.new_socket(name="Value", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    gi = ng.nodes.new("NodeGroupInput"); gi.location = (-400, 0)
    go = ng.nodes.new("NodeGroupOutput"); go.location = (200, 0)
    ramp = ng.nodes.new("ShaderNodeValToRGB"); ramp.location = (-150, 0)
    el = ramp.color_ramp.elements
    el[0].position, el[0].color = field.colors[0][0], (*field.colors[0][1], 1)
    el[1].position, el[1].color = field.colors[-1][0], (*field.colors[-1][1], 1)
    for pos, col in field.colors[1:-1]:
        el.new(pos).color = (*col, 1)
    ng.links.new(gi.outputs[0], ramp.inputs["Fac"]); ng.links.new(ramp.outputs["Color"], go.inputs[0])
    ng["ll_version"] = 1
    return ng


def ensure_uplift_colormap_group() -> bpy.types.ShaderNodeTree:
    return ensure_field_colormap_group(P.FIELD_BY_KEY["uplift"])


def ensure_field_colorbar_material(field) -> bpy.types.Material:
    """Colour bar for a field: same colours as the terrain, unlit."""
    cmap = ensure_field_colormap_group(field)
    name = UPLIFT_COLORBAR_MATERIAL if field.key == "uplift" else f"LL {field.label} Colorbar"
    mat, rebuilt = _fresh_material(name, 1)
    if rebuilt:
        M, K = mat.node_tree.nodes, mat.node_tree.links
        out = M.new("ShaderNodeOutputMaterial"); out.location = (400, 0)
        em = M.new("ShaderNodeEmission"); em.location = (200, 0)
        a = M.new("ShaderNodeAttribute"); a.location = (-300, 0)
        a.attribute_type, a.attribute_name = "GEOMETRY", field.norm_attr
        grp = M.new("ShaderNodeGroup"); grp.node_tree = cmap
        K.new(a.outputs["Fac"], grp.inputs[0]); K.new(grp.outputs[0], em.inputs["Color"])
        K.new(em.outputs[0], out.inputs[0])
    return mat


def ensure_uplift_colorbar_material() -> bpy.types.Material:
    return ensure_field_colorbar_material(P.FIELD_BY_KEY["uplift"])


def ensure_colorbar_material() -> bpy.types.Material:
    """Colour bar: same colormap as the terrain, unlit so colours are exact."""
    cmap = ensure_colormap_group()
    mat, rebuilt = _fresh_material(COLORBAR_MATERIAL, 1)
    if rebuilt:
        M, K = mat.node_tree.nodes, mat.node_tree.links
        out = M.new("ShaderNodeOutputMaterial"); out.location = (400, 0)
        em = M.new("ShaderNodeEmission"); em.location = (200, 0)
        az = M.new("ShaderNodeAttribute"); az.location = (-300, 0)
        az.attribute_type, az.attribute_name = "GEOMETRY", "topographic__elevation"
        grp = M.new("ShaderNodeGroup"); grp.node_tree = cmap
        K.new(az.outputs["Fac"], grp.inputs[0]); K.new(grp.outputs[0], em.inputs["Color"])
        K.new(em.outputs[0], out.inputs[0])
    return mat


def ensure_flat_material(name: str, color) -> bpy.types.Material:
    """Unlit single-colour material (legend ink / paper)."""
    mat, rebuilt = _fresh_material(name, 1)
    if rebuilt:
        M, K = mat.node_tree.nodes, mat.node_tree.links
        out = M.new("ShaderNodeOutputMaterial"); out.location = (300, 0)
        em = M.new("ShaderNodeEmission"); em.location = (100, 0); em.name = "LL_Emission"
        K.new(em.outputs[0], out.inputs[0])
    mat.node_tree.nodes["LL_Emission"].inputs["Color"].default_value = (*color, 1.0)
    mat.diffuse_color = (*color, 1.0)  # solid-mode viewport colour
    return mat


def set_elevation_range(lo: float, hi: float) -> None:
    """Fix the colormap range (shared by terrain and colour bar)."""
    node = ensure_colormap_group().nodes.get("LL_ElevRange")
    node.inputs["From Min"].default_value = float(lo)
    node.inputs["From Max"].default_value = float(max(hi, lo + 1e-6))
