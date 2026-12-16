"""Operators and the 3D View sidebar panel (N-panel > LEMlab)."""

from __future__ import annotations

import json
import math
import os
import tempfile

import bpy
import numpy as np
import yaml

from . import bridge, colormaps, fields, handlers, legend, node_groups, outputs, render_layers, river_curves, runner
from . import params as P
from .ll_core import LandscapeModel
from .ll_core.models import jsonable

LABEL_SUFFIX = "_TimeLabel"


# ---------------------------------------------------------------- helpers
def landscape(context):
    """The active LEMlab terrain (also when its river curve object is active)."""
    ob = context.active_object
    if ob is not None and ob.get("ll_rivers_of"):
        ob = bpy.data.objects.get(ob["ll_rivers_of"])
    if ob is not None and ob.type == "MESH" and ob.get("ll_is_landscape"):
        return ob
    return None


def model_modifier(ob):
    mod = ob.modifiers.get(node_groups.MODEL_GROUP)
    return mod if mod is not None and mod.type == "NODES" and mod.node_group else None


def run_hash(ob, values) -> str:
    """Parameters + everything above 'LEMlab Model' that can change the spatial fields."""
    return P.values_hash(P.active_values(values)) + fields.signature(ob)


def run_is_current(ob, values) -> bool:
    """True if the cached run used these values. Runs made before v0.10 were hashed
    without the process menus; with the default processes they still count as current."""
    stored = ob.get("ll_values_hash")
    if not stored or stored == run_hash(ob, values):
        return True
    legacy = {k: v for k, v in P.active_values(values).items() if not k.endswith("_process")}
    if all(P.active_process(values, r) is not None for r in P.ROLES) and \
            all(values[f"{r}_process"] == P.BY_KEY[f"{r}_process"].default for r in P.ROLES):
        return stored == P.values_hash(legacy) + fields.signature(ob)
    return False


def default_cache_dir(ob) -> str:
    """'//ll_cache/<object>' next to the .blend, or a temp folder if unsaved."""
    safe = bpy.path.clean_name(ob.name)
    if bpy.data.filepath:
        return f"//ll_cache/{safe}"
    return os.path.join(tempfile.gettempdir(), "lemlab", safe)


def _make_time_label(context, ob):
    name = ob.name + LABEL_SUFFIX
    label = bpy.data.objects.get(name)
    if label is None:
        curve = bpy.data.curves.new(name, "FONT")
        label = bpy.data.objects.new(name, curve)
        context.collection.objects.link(label)
    label.data.body = "t = 0 yr"
    label.data.size = 0.18
    label.data.align_x = "LEFT"
    ob["ll_time_label"] = label.name
    return label


# ---------------------------------------------------------------- operators
class LEMLAB_OT_setup(bpy.types.Operator):
    """Make the active mesh (or a new one) a LEMlab landscape with parameter and display modifiers"""

    bl_idname = "lemlab.setup"
    bl_label = "Set Up LEMlab Landscape"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ob = context.active_object
        reuse = ob is not None and ob.type == "MESH" and (ob.get("ll_is_landscape") or ob.get("ll_params"))
        if not reuse:
            me = bpy.data.meshes.new("LL_Landscape")
            ob = bpy.data.objects.new("LL_Landscape", me)
            context.collection.objects.link(ob)
        for o in context.view_layer.objects:
            o.select_set(False)
        ob.select_set(True)
        context.view_layer.objects.active = ob

        # Modifier stack: parameters first (pass-through), display second.
        # Existing modifiers (and the values on them) are kept.
        model_ng = node_groups.ensure_model_group()
        terrain_ng = node_groups.ensure_terrain_group()
        mm = ob.modifiers.get(node_groups.MODEL_GROUP)
        if mm is None or mm.type != "NODES":
            terrain_old = ob.modifiers.get(node_groups.TERRAIN_GROUP)
            if terrain_old is not None:  # re-added below so it stays after the parameters
                ob.modifiers.remove(terrain_old)
            mm = ob.modifiers.new(node_groups.MODEL_GROUP, "NODES")
            mm.node_group = model_ng
        tm = ob.modifiers.get(node_groups.TERRAIN_GROUP)
        if tm is None or tm.type != "NODES":
            tm = ob.modifiers.new(node_groups.TERRAIN_GROUP, "NODES")
        tm.node_group = terrain_ng

        mat = node_groups.ensure_material()
        if ob.data.materials:
            ob.data.materials[0] = mat
        else:
            ob.data.materials.append(mat)

        ob["ll_is_landscape"] = True
        ob["ll_model"] = "LandscapeModel"
        _make_time_label(context, ob)
        if not len(ob.data.vertices):
            try:
                build_preview(ob)
            except Exception as exc:
                self.report({"WARNING"}, f"Could not build a preview grid: {exc}")
        legend.rebuild(ob)
        context.scene.view_settings.view_transform = "Standard"  # keep colormaps exact
        self.report({"INFO"}, f"{ob.name}: set parameters in Modifiers > {node_groups.MODEL_GROUP}, then Run")
        return {"FINISHED"}


class LEMLAB_OT_run(bpy.types.Operator):
    """Run the simulation with the values on the 'LEMlab Model' modifier and cache one frame per interval"""

    bl_idname = "lemlab.run"
    bl_label = "Run Simulation"

    @classmethod
    def poll(cls, context):
        ob = landscape(context)
        return ob is not None and model_modifier(ob) is not None and not runner.is_running(ob.name)

    def execute(self, context):
        ob = landscape(context)
        values = P.values_from_modifier(model_modifier(ob))
        cache_rel = ob.get("ll_cache_dir") or default_cache_dir(ob)
        cache_abs = os.path.normpath(bpy.path.abspath(cache_rel))
        try:
            params, warnings = P.to_model_params(values, cache_abs)
            os.makedirs(cache_abs, exist_ok=True)
            handlers.forget(cache_abs)
            model = LandscapeModel.from_params(params)  # builds the grid
        except Exception as exc:
            self.report({"ERROR"}, f"Cannot run: {exc}")
            return {"CANCELLED"}

        # The mesh must match this grid before Geometry Nodes can evaluate fields on it.
        bridge.grid_to_mesh(ob, model.grid)

        # Spatial fields: evaluate the modifier stack up to "LEMlab Model".
        inputs = {}
        fields.ensure_noise_group()  # migrates v0.6 uplift-noise modifiers
        maps = fields.evaluate_fields(ob)
        active = P.active_fields(values)
        active_labels = {f.label for f in active}
        for m in fields._field_modifiers(ob):
            if fields.is_field_modifier(m) and m.show_viewport and fields.noise_target(m) not in active_labels:
                warnings.append(f"'{m.name}' shapes {fields.noise_target(m)}, which the selected processes "
                                f"do not use (see Spatial Fields)")
        for f in P.FIELDS_SPEC:
            path = os.path.join(cache_abs, "inputs", f.file)
            if f not in active:  # its process is not selected
                if os.path.exists(path):
                    os.remove(path)
                continue
            vmap = maps.get(f.key) if values[f.use] else None
            si = P.BY_KEY[f.base].si
            if values[f.use] and vmap is None:
                warnings.append(f"Could not evaluate the {f.label.lower()} field; using a uniform value")
            elif vmap is not None and np.ptp(vmap) > 1e-9 * max(1.0, float(np.abs(vmap).max())):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                np.save(path, vmap * si)  # UI units -> SI
                P.set_param(params, f.param_path, {"_filepath": path})
                inputs[f.param_path[-1]] = f"inputs/{f.file}"
            elif vmap is not None:  # uniform: a single number is exact and simpler
                P.set_param(params, f.param_path, float(vmap[0]) * si)
            if f"inputs/{f.file}" not in inputs.values() and os.path.exists(path):
                os.remove(path)  # don't leave a previous run's field next to this cache
        changed = any(P.get_param(params, f.param_path) != P.get_param(model.params, f.param_path)
                      for f in active if not isinstance(P.get_param(params, f.param_path), dict))
        if inputs or changed:
            try:
                model = LandscapeModel.from_params(params)
            except Exception as exc:
                self.report({"ERROR"}, f"Cannot run: {exc}")
                return {"CANCELLED"}
        model.input_files = inputs

        # Reproducible config next to the cache (re-runnable outside Blender).
        rerun = jsonable(params)
        rerun["output"]["cache_dir"] = "rerun_output"
        for f in active:
            rel = inputs.get(f.param_path[-1])
            if rel:
                P.set_param(rerun, f.param_path, {"_filepath": rel})
        with open(os.path.join(cache_abs, "run.yaml"), "w") as fh:
            fh.write(
                "# LEMlab run configuration (SI units, time in years).\n"
                "# Re-run outside Blender, from this folder (input arrays are relative to it):\n"
                "#   from ll_core import LandscapeModel\n"
                "#   LandscapeModel.from_file('run.yaml').run()\n"
            )
            yaml.safe_dump(rerun, fh, sort_keys=False)

        interval = params["events"]["export"]["interval"]
        n_frames = len(model.frame_times)

        scene = context.scene
        ob["ll_cache_dir"] = cache_rel
        ob["ll_frame_start"] = scene.frame_start
        ob["ll_values"] = json.dumps(values)
        ob["ll_values_hash"] = run_hash(ob, values)
        ob["ll_fields_used"] = sorted(inputs)
        ob["ll_interval_yr"] = interval
        ob["ll_n_frames"] = n_frames
        scene.frame_end = scene.frame_start + n_frames - 1
        legend.rebuild(ob)  # place time label / scale bar for the new grid

        runner.start(ob.name, model, interval=interval, n_frames=n_frames,
                     follow=context.window_manager.lemlab_follow)
        for w in warnings:
            self.report({"WARNING"}, w)
        return {"FINISHED"}


class LEMLAB_OT_cancel(bpy.types.Operator):
    """Stop the running simulation. Frames computed so far stay in the cache"""

    bl_idname = "lemlab.cancel"
    bl_label = "Cancel"

    def execute(self, context):
        ob = landscape(context)
        if ob is not None:
            runner.cancel(ob.name)
        return {"FINISHED"}


class LEMLAB_OT_open_cache(bpy.types.Operator):
    """Open the cache folder in the file browser"""

    bl_idname = "lemlab.open_cache"
    bl_label = "Open Cache Folder"

    def execute(self, context):
        ob = landscape(context)
        path = handlers.cache_path(ob) if ob else None
        if not path or not os.path.isdir(path):
            self.report({"WARNING"}, "No cache yet")
            return {"CANCELLED"}
        bpy.ops.wm.path_open(filepath=path)
        return {"FINISHED"}


class LEMLAB_OT_rebuild_legend(bpy.types.Operator):
    """Rebuild the colour bar, scale bar and time label"""

    bl_idname = "lemlab.rebuild_legend"
    bl_label = "Rebuild Legend"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ob = landscape(context)
        if ob is None:
            return {"CANCELLED"}
        legend.rebuild(ob)
        return {"FINISHED"}


class LEMLAB_OT_add_rivers(bpy.types.Operator):
    """Add a Bézier river network that follows the simulation frame by frame"""

    bl_idname = "lemlab.add_rivers"
    bl_label = "Add River Curves"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ob = landscape(context)
        if ob is None:
            return {"CANCELLED"}
        rv = river_curves.ensure_object(ob)
        river_curves.update(ob, force=True)
        self.report({"INFO"}, f"{rv.name}: settings in Modifiers > {river_curves.GROUP}")
        return {"FINISHED"}


class LEMLAB_OT_rebuild_rivers(bpy.types.Operator):
    """Rebuild the river curves for the current frame"""

    bl_idname = "lemlab.rebuild_rivers"
    bl_label = "Rebuild Rivers"

    def execute(self, context):
        ob = landscape(context)
        if ob is not None:
            handlers.forget(handlers.cache_path(ob))
            river_curves.update(ob, force=True)
        return {"FINISHED"}


class LEMLAB_OT_select_rivers(bpy.types.Operator):
    """Select the river object so its LL Rivers modifier shows in the Properties editor"""

    bl_idname = "lemlab.select_rivers"
    bl_label = "Edit River Settings"

    def execute(self, context):
        ob = landscape(context)
        rv = river_curves.river_object(ob) if ob else None
        if rv is None:
            return {"CANCELLED"}
        for o in context.view_layer.objects:
            o.select_set(False)
        rv.select_set(True)
        context.view_layer.objects.active = rv
        for area in context.screen.areas:
            if area.type == "PROPERTIES":
                area.spaces.active.context = "MODIFIER"
        return {"FINISHED"}


class LEMLAB_OT_bake_rivers(bpy.types.Operator):
    """Copy the current frame's rivers to a plain, editable 3D Bézier curve draped on the terrain"""

    bl_idname = "lemlab.bake_rivers"
    bl_label = "Copy as Editable Curve"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ob = landscape(context)
        new = river_curves.bake_copy(ob, context) if ob else None
        if new is None:
            self.report({"WARNING"}, "No rivers to copy")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Created {new.name}")
        return {"FINISHED"}


def build_preview(ob) -> None:
    """Make the mesh match the current grid parameters and show the starting surface.

    Lets you see (and tune) spatial fields before the first run.
    """
    values = P.values_from_modifier(model_modifier(ob))
    params, _ = P.to_model_params(values, None)
    m = LandscapeModel.from_params(params)
    bridge.grid_to_mesh(ob, m.grid)
    if len(ob.data.vertices) and "topographic__elevation" not in ob.data.attributes:
        bridge.write_attributes(ob.data, {"topographic__elevation": m.grid.at_node["topographic__elevation"]})
    ob.data.update()


def draw_input(layout, mod, name, text=None):
    """Draw a Geometry Nodes modifier input in a sidebar panel."""
    if mod is None or mod.node_group is None:
        return
    for s in P.input_sockets(mod.node_group):
        if s.name == name:
            sock = getattr(getattr(mod, "properties", None) and mod.properties.inputs, s.identifier, None)
            if sock is not None and hasattr(sock, "value"):
                layout.prop(sock, "value", text=text or name)
            else:
                layout.prop(mod, f'["{s.identifier}"]', text=text or name)
            return


class LEMLAB_OT_preview_grid(bpy.types.Operator):
    """Build the grid mesh from the current parameters without running (to preview spatial fields)"""

    bl_idname = "lemlab.preview_grid"
    bl_label = "Preview Grid"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        ob = landscape(context)
        return ob is not None and not runner.is_running(ob.name)

    def execute(self, context):
        ob = landscape(context)
        try:
            build_preview(ob)
        except Exception as exc:
            self.report({"ERROR"}, f"Cannot build grid: {exc}")
            return {"CANCELLED"}
        legend.rebuild(ob)
        return {"FINISHED"}


class LEMLAB_OT_add_noise(bpy.types.Operator):
    """Add an 'LL Noise Field' modifier above 'LEMlab Model' for this parameter"""

    bl_idname = "lemlab.add_noise"
    bl_label = "Add Noise Field"
    bl_options = {"REGISTER", "UNDO"}
    target: bpy.props.EnumProperty(items=[(f.label, f.label, "") for f in P.FIELDS_SPEC], default="Uplift")

    def execute(self, context):
        ob = landscape(context)
        if ob is None:
            return {"CANCELLED"}
        if not len(ob.data.vertices):
            build_preview(ob)
        mod = fields.add_noise(ob, self.target)
        mod.is_active = True
        for area in context.screen.areas:
            if area.type == "PROPERTIES":
                area.spaces.active.context = "MODIFIER"
        mode = next(f.color_mode for f in P.FIELDS_SPEC if f.label == self.target)
        self.report({"INFO"}, f"Shape the noise in Modifiers > {mod.name}; Color By '{mode}' to preview")
        return {"FINISHED"}


class LEMLAB_OT_add_image(bpy.types.Operator):
    """Add an 'LL Image Field' modifier above 'LEMlab Model': an image mapped top-down onto the grid drives this parameter"""

    bl_idname = "lemlab.add_image"
    bl_label = "Add Image Field"
    bl_options = {"REGISTER", "UNDO"}
    target: bpy.props.EnumProperty(items=[(f.label, f.label, "") for f in P.FIELDS_SPEC], default="Uplift")

    def execute(self, context):
        ob = landscape(context)
        if ob is None:
            return {"CANCELLED"}
        if not len(ob.data.vertices):
            build_preview(ob)
        mod = fields.add_image(ob, self.target)
        mod.is_active = True
        mod.show_expanded = True
        for area in context.screen.areas:
            if area.type == "PROPERTIES":
                area.spaces.active.context = "MODIFIER"
        self.report({"INFO"}, f"Pick an image in Modifiers > {mod.name}")
        return {"FINISHED"}


class LEMLAB_OT_edit_modifier(bpy.types.Operator):
    """Show this modifier in the Properties editor"""

    bl_idname = "lemlab.edit_modifier"
    bl_label = "Edit"
    name: bpy.props.StringProperty()

    def execute(self, context):
        ob = landscape(context)
        mod = ob.modifiers.get(self.name) if ob else None
        if mod is None:
            return {"CANCELLED"}
        for o in context.view_layer.objects:
            o.select_set(False)
        ob.select_set(True)
        context.view_layer.objects.active = ob
        mod.is_active = True
        mod.show_expanded = True
        for area in context.screen.areas:
            if area.type == "PROPERTIES":
                area.spaces.active.context = "MODIFIER"
        return {"FINISHED"}


class LEMLAB_OT_colormap_preset(bpy.types.Operator):
    """Replace this map's colours with a preset (terrain and colour bar both update)"""

    bl_idname = "lemlab.colormap_preset"
    bl_label = "Colormap Preset"
    bl_options = {"REGISTER", "UNDO"}
    target: bpy.props.EnumProperty(items=[(t, t, "") for t in colormaps.TARGETS])
    preset: bpy.props.EnumProperty(items=[(k, k, v[0]) for k, v in colormaps.PRESETS.items()])

    def execute(self, context):
        colormaps.apply_preset(self.target, self.preset)
        return {"FINISHED"}


class LEMLAB_OT_colormap_reverse(bpy.types.Operator):
    """Flip this map's colours end to end"""

    bl_idname = "lemlab.colormap_reverse"
    bl_label = "Reverse"
    bl_options = {"REGISTER", "UNDO"}
    target: bpy.props.EnumProperty(items=[(t, t, "") for t in colormaps.TARGETS])

    def execute(self, context):
        colormaps.reverse(self.target)
        return {"FINISHED"}


class LEMLAB_OT_color_by(bpy.types.Operator):
    """Colour the terrain by this map (sets Color By on the LL Terrain modifier)"""

    bl_idname = "lemlab.color_by"
    bl_label = "Show Map"
    bl_options = {"REGISTER", "UNDO"}
    mode: bpy.props.StringProperty()

    def execute(self, context):
        ob = landscape(context)
        tm = ob.modifiers.get(node_groups.TERRAIN_GROUP) if ob else None
        if tm is None:
            return {"CANCELLED"}
        for attempt in range(2):
            try:
                for s in P.input_sockets(tm.node_group):
                    if s.name == "Color By":
                        P.set_modifier_input(tm, s.identifier, self.mode)
                break
            except TypeError:  # group made by an older version: no such mode yet
                if attempt:
                    self.report({"ERROR"}, f"Color By has no mode {self.mode!r}")
                    return {"CANCELLED"}
                node_groups.ensure_terrain_group()
                node_groups.ensure_material()
        ob.update_tag()
        return {"FINISHED"}


def equivalent_field(field, values):
    """The field of the currently selected process that plays ``field``'s part
    (same role, e.g. Erodibility K -> Plucking Coefficient), or None."""
    if not field.process:
        return None
    cls = P.active_process(values, field.role)
    if cls is None:
        return None
    return next((f for f in P.FIELDS_SPEC if f.process == cls.KEY), None)


class LEMLAB_OT_retarget_field(bpy.types.Operator):
    """Make this field modifier shape another parameter (its noise / image settings are kept)"""

    bl_idname = "lemlab.retarget_field"
    bl_label = "Retarget Field"
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty()
    target: bpy.props.StringProperty()

    def execute(self, context):
        ob = landscape(context)
        m = ob.modifiers.get(self.name) if ob else None
        if m is None or not fields.is_field_modifier(m):
            return {"CANCELLED"}
        for s in P.input_sockets(m.node_group):
            if s.name == "Target":
                P.set_modifier_input(m, s.identifier, self.target)
        old = next((f for f in P.FIELDS_SPEC if f.label in m.name), None)
        if old is not None:
            m.name = m.name.replace(old.label, self.target)
        ob.update_tag()
        self.report({"INFO"}, f"{m.name} now shapes {self.target}")
        return {"FINISHED"}


_MODE_ITEMS: list = []  # kept alive: Blender needs dynamic enum items to persist


def available_modes(ob) -> list:
    """(mode, kind) pairs this landscape can show: elevation, used input maps, cached outputs."""
    mm = model_modifier(ob)
    values = P.values_from_modifier(mm) if mm is not None else {}
    out = [("Elevation", "elevation")]
    out += [(f.color_mode, "input") for f in (P.active_fields(values) if values else P.FIELDS_SPEC)]
    out += [(o.color_mode, "output") for o in outputs.present(ob)]
    return out


def _mode_items(self, context):
    ob = landscape(context)
    global _MODE_ITEMS
    items, n = [], 0
    for mode, kind in (available_modes(ob) if ob else [("Elevation", "elevation")]):
        d = P.DISPLAY_BY_MODE.get(mode)
        desc = "Elevation (m)" if d is None else (f"Model output: {d.description}" if kind == "output"
                                                  else f"Input map ({d.units})")
        icon = {"elevation": "RNDCURVE", "input": "MODIFIER", "output": "GRAPH"}[kind]
        items.append((mode, mode, desc, icon, n))
        n += 1
    _MODE_ITEMS = items
    return items


class LEMLAB_OT_color_by_menu(bpy.types.Operator):
    """Colour the terrain by elevation, an input map, or a model output of this run"""

    bl_idname = "lemlab.color_by_menu"
    bl_label = "Color By"
    bl_options = {"REGISTER", "UNDO"}
    mode: bpy.props.EnumProperty(name="Color By", items=_mode_items)

    def execute(self, context):
        return bpy.ops.lemlab.color_by(mode=self.mode)


# ---------------------------------------------------------------- panel
class LEMLAB_PT_main(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "LEMlab"
    bl_label = "LEMlab Simulation"

    def draw(self, context):
        layout = self.layout
        ob = landscape(context)
        if ob is None or model_modifier(ob) is None:
            layout.label(text="Select a LEMlab landscape, or:")
            layout.operator(LEMLAB_OT_setup.bl_idname, icon="MESH_GRID")
            return

        state = runner.RUNS.get(ob.name)
        col = layout.column(align=True)
        if state is not None and state.status == "running":
            t = state.model.current_time
            col.progress(factor=state.progress, type="BAR",
                         text=f"{handlers.format_time(t)} / {state.stop:,.0f} yr")
            col.operator(LEMLAB_OT_cancel.bl_idname, icon="CANCEL")
        else:
            row = col.row()
            row.scale_y = 1.5
            row.operator(LEMLAB_OT_run.bl_idname, icon="PLAY")
        col.prop(context.window_manager, "lemlab_follow")

        values = P.values_from_modifier(model_modifier(ob))
        problem = P.compat_problem(values)
        if problem:
            box = layout.box()
            box.alert = True
            box.label(text="Process pairing cannot run:", icon="ERROR")
            box.label(text=problem)
        if not run_is_current(ob, values):
            box = layout.box()
            box.alert = True
            box.label(text="Parameters changed since last run", icon="ERROR")
        nodes = values["rows"] * values["cols"]
        if nodes > P.MAX_NODES:
            box = layout.box()
            box.alert = True
            box.label(text=f"Grid {nodes:,} nodes > limit {P.MAX_NODES:,}", icon="ERROR")

        if state is not None and state.status in {"complete", "cancelled", "error"}:
            icon = {"complete": "CHECKMARK", "cancelled": "CANCEL", "error": "ERROR"}[state.status]
            b = layout.box()
            b.label(text=f"Last run {state.status}: {state.wall_elapsed:.1f} s", icon=icon)
            if state.error:
                b.label(text=state.error.strip().splitlines()[-1][:80])

        if ob.get("ll_cache_dir"):
            b = layout.box()
            b.label(text="Playback", icon="TIME")
            n, step = ob.get("ll_n_frames", 0), ob.get("ll_interval_yr", 0.0)
            b.label(text=f"{n} frames, one every {step:,.0f} yr")
            gt = {"HexModelGrid": "Hex", "RasterModelGrid": "Raster"}.get(ob.get("ll_grid_type", ""), "")
            if gt:
                b.label(text=f"{gt} grid, {len(ob.data.vertices):,} nodes")
            if "ll_time_yr" in ob:
                b.label(text=f"Frame {ob.get('ll_frame_index', 0)}: {handlers.format_time(ob['ll_time_yr'])}")
            rng = ob.get("ll_elev_range_m")
            if rng:
                b.label(text=f"Colormap: {rng[0]:.0f} – {rng[1]:.0f} m")
            b.operator(LEMLAB_OT_open_cache.bl_idname, icon="FILE_FOLDER")
            if not bpy.data.filepath:
                b.label(text="Unsaved file: cache is in a temp folder", icon="INFO")

        layout.label(text=f"Parameters: Modifiers > {node_groups.MODEL_GROUP}", icon="MODIFIER")
        layout.label(text=f"Walls: Modifiers > {node_groups.TERRAIN_GROUP}", icon="MOD_DISPLACE")


class LEMLAB_PT_fields(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "LEMlab"
    bl_label = "Spatial Fields"
    bl_parent_id = "LEMLAB_PT_main"

    @classmethod
    def poll(cls, context):
        return landscape(context) is not None

    def draw(self, context):
        layout = self.layout
        ob = landscape(context)
        mm = model_modifier(ob)
        tm = ob.modifiers.get(node_groups.TERRAIN_GROUP)

        values = P.values_from_modifier(mm)
        noise = [m for m in fields._field_modifiers(ob) if fields.is_field_modifier(m)]
        icons = {"uplift": "SORT_DESC", "K": "MOD_DECIM", "D": "MOD_SMOOTH"}
        active = P.active_fields(values)
        unused = [f for f in P.FIELDS_SPEC if f not in active]
        for f in active:
            box = layout.box()
            head = box.row()
            head.label(text=f.label, icon=icons.get(f.key, "DOT"))
            draw_input(head, mm, P.BY_KEY[f.use].name, text="Use Field")
            shown = legend.color_mode(ob) == f.color_mode
            op = head.operator(LEMLAB_OT_color_by.bl_idname, text="",
                               icon="HIDE_OFF" if shown else "HIDE_ON", depress=shown)
            op.mode = "Elevation" if shown else f.color_mode
            stats = ob.get(f"ll_{f.key}_stats")
            base = values[f.base]
            if not len(ob.data.vertices):
                box.label(text="No grid yet: press Preview Grid", icon="INFO")
            elif values[f.use] and fields.field_is_spatial(ob, f):
                box.label(text=f"{stats[0]:.3g} – {stats[1]:.3g} {f.units} (mean {stats[2]:.3g})")
            else:
                box.label(text=f"Uniform: {base:g} {f.units}")
            row = box.row(align=True)
            for m in noise:
                if fields.noise_target(m) == f.label:
                    op = row.operator(LEMLAB_OT_edit_modifier.bl_idname, text=m.name, icon="MODIFIER")
                    op.name = m.name
            op = row.operator(LEMLAB_OT_add_noise.bl_idname, text="Noise", icon="ADD")
            op.target = f.label
            op = row.operator(LEMLAB_OT_add_image.bl_idname, text="Image", icon="IMAGE_DATA")
            op.target = f.label

        if unused:
            col = layout.column()
            for f in unused:
                proc = P.PROCESSES[f.process]
                orphans = [m for m in noise if fields.noise_target(m) == f.label]
                row = col.row()
                row.active = bool(orphans)
                row.label(text=f"{f.label}: needs {proc.LABEL}", icon="ERROR" if orphans else "DOT")
                alt = equivalent_field(f, values)
                for m in orphans:
                    box = col.box()
                    box.label(text=m.name, icon="MODIFIER")
                    box.label(text="has no effect with these processes")
                    if alt is not None:
                        op = box.operator(LEMLAB_OT_retarget_field.bl_idname,
                                          text=f"Use it for {alt.label} instead", icon="FORWARD")
                        op.name, op.target = m.name, alt.label
        layout.operator(LEMLAB_OT_preview_grid.bl_idname, icon="MESH_GRID")
        layout.label(text="Noise / Image add field modifiers. Any modifier")
        layout.label(text="above LEMlab Model that writes")
        layout.label(text=" / ".join(f.factor_attr for f in active) + " (×)")
        layout.label(text="shapes the matching parameter.")


class LEMLAB_PT_colors(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "LEMlab"
    bl_label = "Colors"
    bl_parent_id = "LEMLAB_PT_main"

    @classmethod
    def poll(cls, context):
        return landscape(context) is not None

    def draw(self, context):
        layout = self.layout
        ob = landscape(context)
        tm = ob.modifiers.get(node_groups.TERRAIN_GROUP)
        mode = legend.color_mode(ob)
        row = layout.row(align=True)
        row.label(text="Color By")
        row.operator_menu_enum(LEMLAB_OT_color_by_menu.bl_idname, "mode", text=mode)
        d = P.DISPLAY_BY_MODE.get(mode)
        if d is not None and P.is_output(d):
            info = layout.column(align=True)
            rng = outputs.ranges(ob).get(d.key)
            if rng is None:
                info.label(text="Not in this run's cache", icon="ERROR")
            else:
                scale = {"log": "log scale", "diverging": "centred on 0"}.get(d.mapping, "linear")
                how = "fixed" if d.fixed else (f"{d.clip[0]:g}–{d.clip[1]:g}th percentile, whole run"
                                               if tuple(d.clip) != (0.0, 100.0) else "full range, whole run")
                info.label(text=f"{rng[0]:.3g} – {rng[1]:.3g} {d.units}  ({scale})", icon="GRAPH")
                info.label(text=f"Range: {how}")
        elif mode not in [m for m, _ in available_modes(ob)]:
            layout.label(text=f"{mode} is not available for this run", icon="ERROR")
        target = colormaps.MODE_TO_TARGET.get(mode, "Elevation")
        group = colormaps.find_group(target)
        node = colormaps.ramp_node(group)
        box = layout.box()
        box.label(text=f"{target} colours", icon="COLOR")
        if node is None:
            box.label(text="Colormap not created yet (run Setup)", icon="INFO")
            return
        box.template_color_ramp(node, "color_ramp", expand=True)
        row = box.row(align=True)
        props = row.operator_menu_enum(LEMLAB_OT_colormap_preset.bl_idname, "preset", text="Presets", icon="PRESET")
        props.target = target
        op = row.operator(LEMLAB_OT_colormap_reverse.bl_idname, icon="ARROW_LEFTRIGHT")
        op.target = target
        if group.get("ll_preset"):
            box.label(text=f"Last preset: {group['ll_preset']}")
        box.label(text="Shared by the terrain and the colour bar.")


class LEMLAB_PT_rivers(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "LEMlab"
    bl_label = "Rivers"
    bl_parent_id = "LEMLAB_PT_main"

    @classmethod
    def poll(cls, context):
        return landscape(context) is not None

    def draw(self, context):
        layout = self.layout
        ob = landscape(context)
        rv = river_curves.river_object(ob)
        if rv is None:
            layout.operator(LEMLAB_OT_add_rivers.bl_idname, icon="CURVE_BEZCURVE")
            return
        status = rv.get("ll_status", "")
        if status and status != "ok":
            box = layout.box()
            box.alert = True
            for line in status.split(": ", 1):
                box.label(text=line, icon="ERROR" if line == status.split(": ", 1)[0] else "BLANK1")
        else:
            col = layout.column(align=True)
            col.label(text=f"{rv.get('ll_n_splines', 0)} segments, {rv.get('ll_n_points', 0)} control points")
            col.label(text=f"Strahler order up to {rv.get('ll_max_order', 0)}, built in {rv.get('ll_build_ms', 0):.0f} ms")
        layout.operator(LEMLAB_OT_select_rivers.bl_idname, icon="MODIFIER")
        row = layout.row(align=True)
        row.operator(LEMLAB_OT_rebuild_rivers.bl_idname, icon="FILE_REFRESH")
        row.operator(LEMLAB_OT_bake_rivers.bl_idname, icon="DUPLICATE")


class LEMLAB_PT_legend(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "LEMlab"
    bl_label = "Legend"
    bl_parent_id = "LEMLAB_PT_main"

    @classmethod
    def poll(cls, context):
        return landscape(context) is not None

    def draw(self, context):
        st = landscape(context).lemlab_legend
        layout = self.layout
        layout.use_property_split = True
        col = layout.column(heading="Show")
        col.prop(st, "show_colorbar")
        col.prop(st, "show_scalebar")
        col.prop(st, "show_time")
        sub = layout.column()
        sub.active = st.show_colorbar
        sub.prop(st, "colorbar_title")
        sub.prop(st, "colorbar_ticks")
        sub = layout.column()
        sub.active = st.show_scalebar
        sub.prop(st, "scalebar_length")
        layout.prop(st, "size")
        layout.prop(st, "ink")
        layout.prop(st, "paper")
        layout.operator(LEMLAB_OT_rebuild_legend.bl_idname, icon="FILE_REFRESH")


# ---------------------------------------------------------------- EXR render layers
_BG = {}  # scene name -> (Popen, output dir, frame count)


def _exr_dir(scene) -> str:
    d = scene.get("ll_exr_dir")
    if not d:
        base = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else os.path.expanduser("~")
        d = os.path.join(base, "renders", "lemlab_exr")
    return d


class LEMLAB_OT_exr_setup(bpy.types.Operator):
    """Add one view layer per variable (Elevation first = beauty, then Uplift, Erodibility,
    Diffusivity), each with its own colour bar, and set the output to multilayer EXR"""

    bl_idname = "lemlab.exr_setup"
    bl_label = "Set Up EXR Layers"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ob = landscape(context)
        if ob is None:
            self.report({"ERROR"}, "Select a LEMlab landscape")
            return {"CANCELLED"}
        sc = context.scene
        names = render_layers.setup(sc, ob)
        d = _exr_dir(sc)
        sc["ll_exr_dir"] = d
        render_layers.configure_output(sc, d, f"{ob.name}_")
        self.report({"INFO"}, f"EXR layers: {', '.join(names)} -> {d}")
        return {"FINISHED"}


class LEMLAB_OT_exr_remove(bpy.types.Operator):
    """Remove the per-variable view layers and their colour bars (Elevation stays as the normal layer)"""

    bl_idname = "lemlab.exr_remove"
    bl_label = "Remove EXR Layers"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if render_layers.is_setup(context.scene):
            render_layers.remove(context.scene)
        return {"FINISHED"}


class LEMLAB_OT_exr_render(bpy.types.Operator):
    """Render the frame range to the EXR folder in a separate Blender process (this window stays usable).
    Uses a saved copy of the current scene, so unsaved changes are included"""

    bl_idname = "lemlab.exr_render"
    bl_label = "Render EXR Sequence (Background)"

    def execute(self, context):
        sc = context.scene
        ob = landscape(context)
        if not render_layers.is_setup(sc) and ob is not None:
            bpy.ops.lemlab.exr_setup()
        p = _BG.get(sc.name)
        if p and p[0].poll() is None:
            self.report({"WARNING"}, "A background render is already running")
            return {"CANCELLED"}
        d = _exr_dir(sc)
        render_layers.configure_output(sc, d, os.path.basename(sc.render.filepath) or "frame_")
        stem = os.path.splitext(os.path.basename(bpy.data.filepath) or "untitled.blend")[0]
        copy = os.path.join(d, f"{stem}_render.blend")
        proc = render_layers.render_in_background(sc, copy, os.path.join(d, "render_log.txt"))
        _BG[sc.name] = (proc, d, sc.frame_end - sc.frame_start + 1)
        self.report({"INFO"}, f"Rendering {sc.frame_start}-{sc.frame_end} to {d}")
        return {"FINISHED"}


class LEMLAB_OT_exr_stop(bpy.types.Operator):
    """Stop the background EXR render"""

    bl_idname = "lemlab.exr_stop"
    bl_label = "Stop"

    def execute(self, context):
        p = _BG.get(context.scene.name)
        if p and p[0].poll() is None:
            p[0].terminate()
        return {"FINISHED"}


class LEMLAB_PT_render(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "LEMlab"
    bl_label = "EXR Render"
    bl_parent_id = "LEMLAB_PT_main"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return landscape(context) is not None

    def draw(self, context):
        sc = context.scene
        layout = self.layout
        if not render_layers.is_setup(sc):
            layout.operator(LEMLAB_OT_exr_setup.bl_idname, icon="RENDERLAYERS")
        else:
            col = layout.column(align=True)
            for vl in sc.view_layers:
                if vl.get(render_layers.MODE_KEY):
                    row = col.row()
                    row.prop(vl, "use", text=vl.name)
                    if vl == context.view_layer:
                        row.label(text="(viewport)", icon="HIDE_OFF")
            row = layout.row(align=True)
            row.operator(LEMLAB_OT_exr_setup.bl_idname, text="Refresh", icon="FILE_REFRESH")
            row.operator(LEMLAB_OT_exr_remove.bl_idname, text="Remove", icon="X")
        layout.prop(sc.render, "filepath", text="")
        layout.label(text=f"Frames {sc.frame_start}-{sc.frame_end}, multilayer EXR")
        p = _BG.get(sc.name)
        if p and p[0].poll() is None:
            n = len([f for f in os.listdir(p[1]) if f.endswith(".exr")]) if os.path.isdir(p[1]) else 0
            row = layout.row()
            row.label(text=f"Rendering… {n} files in folder", icon="RENDER_ANIMATION")
            row.operator(LEMLAB_OT_exr_stop.bl_idname, icon="CANCEL")
        else:
            layout.operator(LEMLAB_OT_exr_render.bl_idname, icon="RENDER_ANIMATION")
            if p:
                layout.label(text="Last background render finished (see render_log.txt)", icon="CHECKMARK")


CLASSES = (
    LEMLAB_OT_setup,
    LEMLAB_OT_run,
    LEMLAB_OT_cancel,
    LEMLAB_OT_open_cache,
    LEMLAB_OT_rebuild_legend,
    LEMLAB_OT_add_rivers,
    LEMLAB_OT_rebuild_rivers,
    LEMLAB_OT_select_rivers,
    LEMLAB_OT_bake_rivers,
    LEMLAB_OT_preview_grid,
    LEMLAB_OT_add_noise,
    LEMLAB_OT_add_image,
    LEMLAB_OT_edit_modifier,
    LEMLAB_OT_colormap_preset,
    LEMLAB_OT_colormap_reverse,
    LEMLAB_OT_color_by,
    LEMLAB_OT_color_by_menu,
    LEMLAB_OT_retarget_field,
    LEMLAB_OT_exr_setup,
    LEMLAB_OT_exr_remove,
    LEMLAB_OT_exr_render,
    LEMLAB_OT_exr_stop,
    LEMLAB_PT_main,
    LEMLAB_PT_fields,
    LEMLAB_PT_colors,
    LEMLAB_PT_rivers,
    LEMLAB_PT_legend,
    LEMLAB_PT_render,
)


def register():
    bpy.types.WindowManager.lemlab_follow = bpy.props.BoolProperty(
        name="Show Frames While Running",
        description="Jump to each new frame as it is computed, so you watch the landscape evolve",
        default=True,
    )
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
    del bpy.types.WindowManager.lemlab_follow
