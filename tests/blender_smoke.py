"""Headless smoke test of the LEMlab add-on inside Blender (any version >= 4.5).

Run with Blender's Python, e.g.
    blender -b --factory-startup --python tests/blender_smoke.py
or with the bpy module:  python tests/blender_smoke.py

Exercises: register, Setup, process menus, spatial fields (noise + image),
a short Gravel-Bedrock + Soil Creep run, frame playback, every Color By mode,
the legend and EXR render layers. Prints PASS/FAIL lines; exits 1 on failure.
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback

import bpy
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS: list[tuple[str, bool, str]] = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))


def main(pkg):
    P, NG, fields, handlers, legend, outputs, render_layers, ui = (
        pkg.params, pkg.node_groups, pkg.fields, pkg.handlers, pkg.legend, pkg.outputs,
        pkg.render_layers, pkg.ui)
    from importlib import import_module
    LandscapeModel = import_module(pkg.__name__ + ".ll_core").LandscapeModel
    bridge = pkg.bridge

    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    sc = bpy.context.scene
    with bpy.context.temp_override(scene=sc):
        bpy.ops.lemlab.setup()
    ob = bpy.context.view_layer.objects.active
    check("setup creates a landscape", ob is not None and ob.get("ll_is_landscape"), ob)
    mm = ob.modifiers.get(NG.MODEL_GROUP)
    tm = ob.modifiers.get(NG.TERRAIN_GROUP)
    check("modifiers present", mm is not None and tm is not None, [m.name for m in ob.modifiers])
    ident = {i.name: i.identifier for i in P.input_sockets(mm.node_group)}

    # --- write and read back every kind of input
    for name, v in (("Grid Type", "Hex"), ("Rows (nodes)", 40), ("Columns (nodes)", 40),
                    ("Duration (yr)", 40000.0), ("Years per Frame (yr)", 10000.0),
                    ("North Edge Open", True), ("Fluvial Process", "Gravel-Bedrock"),
                    ("Hillslope Process", "Soil Creep"), ("Plucking Coefficient (1e-4/m)", 1.5)):
        P.set_modifier_input(mm, ident[name], v)
        got = P._modifier_input(mm, ident[name])
        check(f"input round-trip: {name}", got == v or (isinstance(v, float) and abs(float(got) - v) < 1e-6),
              f"set {v!r} got {got!r}")
    values = P.values_from_modifier(mm)
    check("values_from_modifier", values["fluvial_process"] == "Gravel-Bedrock" and values["rows"] == 40,
          {k: values[k] for k in ("grid_type", "fluvial_process", "hillslope_process", "rows")})
    check("default of an untouched input", abs(values["Ds"] - 0.01) < 1e-9, values["Ds"])

    # --- spatial fields: noise on plucking, image on uplift
    nm = fields.add_noise(ob, "Plucking")
    check("noise field added", nm is not None and fields.noise_target(nm) == "Plucking",
          fields.noise_target(nm) if nm else None)
    img = bpy.data.images.new("ll_test_ramp", 16, 8, alpha=True, float_buffer=True)
    px = np.zeros((8, 16, 4), np.float32); px[..., 0] = np.linspace(0, 1, 16)[None, :]; px[..., 3] = 1
    img.pixels.foreach_set(px.ravel())
    im = fields.add_image(ob, "Uplift", img)
    check("image field added", im is not None and fields.noise_target(im) == "Uplift",
          fields.noise_target(im) if im else None)
    for m in ob.modifiers:
        m.show_viewport = True
    ob.update_tag()
    bpy.context.view_layer.update()

    # --- run (synchronously, as the Run operator does in chunks)
    cache = tempfile.mkdtemp(prefix="lemlab_smoke_")
    with bpy.context.temp_override(active_object=ob, object=ob):
        r = bpy.ops.lemlab.preview_grid()  # mesh at the new grid size, as Run does first
    check("preview grid", r == {"FINISHED"} and len(ob.data.vertices) == 1600, len(ob.data.vertices))
    maps = fields.evaluate_fields(ob)
    check("field maps evaluated", "pluck" in maps and float(np.ptp(maps["pluck"])) > 0
          and float(np.ptp(maps["uplift"])) > 0,
          {k: (round(float(v.min()), 3), round(float(v.max()), 3)) for k, v in maps.items()})
    params, warnings = P.to_model_params(values, cache)
    for f in P.active_fields(values):
        if f.key in maps and float(np.ptp(maps[f.key])) > 0:
            P.set_param(params, f.param_path, maps[f.key] * P.BY_KEY[f.base].si)
    model = LandscapeModel.from_params(params)
    bridge.grid_to_mesh(ob, model.grid)
    model.run()
    model.close()
    ob["ll_cache_dir"] = cache
    ob["ll_frame_start"] = 1
    ob["ll_n_frames"] = len(model.frame_times)
    z = model.grid.at_node["topographic__elevation"]
    ob["ll_elev_range_m"] = [float(z.min()), float(z.max())]
    check("run produced frames", len(model.frame_times) == 5, model.frame_times)

    # --- playback writes fields + output colours
    handlers.forget()
    sc.frame_start, sc.frame_end = 1, len(model.frame_times)
    sc.frame_set(sc.frame_end)
    attrs = set(ob.data.attributes.keys())
    check("playback wrote fields", {"topographic__elevation", "soil__depth"} <= attrs, sorted(attrs)[:12])
    rng = outputs.ranges(ob)
    check("output ranges", {"soil", "exposure", "bedload", "erosion"} <= set(rng), rng)

    # --- every Color By mode the landscape offers
    modes = [m for m, _ in ui.available_modes(ob)]
    check("available modes", "Bedload Flux" in modes and "Plucking Coefficient" in modes, modes)
    for mode in modes:
        try:
            with bpy.context.temp_override(active_object=ob, object=ob):
                r = bpy.ops.lemlab.color_by(mode=mode)
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            ev = ob.evaluated_get(dg).data
            a = ev.attributes.get("ll_color_mode")
            val = None
            if a is not None:
                arr = np.empty(len(a.data), np.float32); a.data.foreach_get("value", arr); val = float(arr[0])
            packs = [k for k in ev.attributes.keys() if k.startswith("ll_disp_")]
            legend.rebuild(ob)
            title = bpy.data.objects.get(f"{ob.name}_ColorBarTitle")
            check(f"color by {mode}", r == {"FINISHED"} and val == P.MODE_INDEX[mode] and packs,
                  f"mode={val} packs={packs} title={title.data.body if title else None}")
        except Exception:
            check(f"color by {mode}", False, traceback.format_exc(limit=3))

    # --- material compiles (node tree valid) and EXR layers set up
    mat = bpy.data.materials.get(NG.MATERIAL)
    check("terrain material built", mat is not None and len(mat.node_tree.nodes) > 20,
          len(mat.node_tree.nodes) if mat else None)
    names = render_layers.setup(sc, ob)
    check("EXR layers", names[0] == "Elevation" and "Plucking" in names, names)
    out = render_layers.configure_output(sc, cache, "LL_")
    check("EXR output configured", sc.render.image_settings.file_format == "OPEN_EXR_MULTILAYER", out)

    # --- the real Run button: execute, then step its timer by hand (timers don't fire headless)
    runner = pkg.runner
    try:
        with bpy.context.temp_override(active_object=ob, object=ob):
            r = bpy.ops.lemlab.run()
        st = runner.RUNS.get(ob.name)
        for _ in range(200):
            if st is None or st.status != "running":
                break
            runner._tick()
        check("Run button completes", r == {"FINISHED"} and st is not None and st.status == "complete",
              (r, st.status if st else None, st.error if st else None))
        check("Run cache has outputs", "bedload_sediment__volume_outflux" in (ob.get("ll_cached_fields") or [])
              or (sc.frame_set(sc.frame_end) or "bedload_sediment__volume_outflux" in (ob.get("ll_cached_fields") or [])),
              ob.get("ll_cached_fields"))
    except Exception:
        check("Run button completes", False, traceback.format_exc(limit=4))

    # --- draw every LEMlab panel against a stand-in layout (catches API errors in draw code)
    class _L:
        def __getattr__(self, name):
            return _L() if name in ("layout",) else (lambda *a, **k: _L())
        def __setattr__(self, name, value):
            pass
    panels = [c for c in pkg.ui.CLASSES if isinstance(c, type) and issubclass(c, bpy.types.Panel)]
    for cls in panels:
        try:
            with bpy.context.temp_override(active_object=ob, object=ob):
                ctx = bpy.context
                if hasattr(cls, "poll") and not cls.poll(ctx):
                    check(f"draw {cls.__name__}", True, "poll False")
                    continue
                cls.draw(type("Fake", (), {"layout": _L(), "bl_rna": cls.bl_rna})(), ctx)
            check(f"draw {cls.__name__}", True)
        except Exception:
            check(f"draw {cls.__name__}", False, traceback.format_exc().strip().splitlines()[-3:])

    # --- rivers
    try:
        with bpy.context.temp_override(active_object=ob, object=ob):
            r = bpy.ops.lemlab.add_rivers()
        check("rivers", r == {"FINISHED"}, r)
    except Exception:
        check("rivers", False, traceback.format_exc(limit=3))


if __name__ == "__main__":
    pkg = None
    try:
        installed = os.environ.get("LEMLAB_PKG")  # e.g. bl_ext.user_default.lemlab (installed extension)
        if installed:
            import importlib
            pkg = importlib.import_module(installed)
            check("installed extension enabled", hasattr(bpy.ops.lemlab, "setup"), installed)
            import landlab
            check("landlab from bundled wheels", "extensions" in landlab.__file__.replace("\\", "/"),
                  f"{landlab.__version__} at {landlab.__file__}")
        else:
            sys.path.insert(0, ROOT)
            import lemlab as pkg  # noqa: F811
            pkg.register()
        check("register", True, bpy.app.version_string)
        main(pkg)
    except Exception:
        check("unexpected error", False, traceback.format_exc())
    finally:
        failed = [r for r in RESULTS if not r[1]]
        for name, ok, detail in RESULTS:
            print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"\n      {detail}"))
        print(f"\nBlender {bpy.app.version_string}: {len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
        sys.stdout.flush()
        os._exit(1 if failed else 0)
