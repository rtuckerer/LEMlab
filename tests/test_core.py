"""Regression tests for ll_core (the Blender-independent model code).

Run with any Python that has Landlab 2.12:
    python tests/test_core.py          (plain runner, no extra packages)
    python -m pytest tests             (if pytest is installed)
"""

from __future__ import annotations

import copy
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cases import REFERENCE, STATISTICAL, params, reference_cases, run_frames  # noqa: E402

from ll_core import LandscapeModel  # noqa: E402
from ll_core.models import hex_grid_params, raster_grid_params  # noqa: E402

# Reference files are written on one machine and checked on another; compiled
# Landlab code and numpy builds may differ in the last bits, so allow a hair.
RTOL, ATOL = 1e-9, 1e-9
# Statistical cases (see cases.STATISTICAL): per-frame mean and median.
STAT_RTOL = {"topographic__elevation": 1e-3}
STAT_RTOL_DEFAULT = 0.02


def _stats(a):
    return np.array([a.mean(), np.median(a)])


def test_reference_runs():
    """Every frame of every field matches the stored reference runs
    (node by node, or by mean and median for the statistical cases)."""
    ref = np.load(REFERENCE)
    for name, p in reference_cases().items():
        got = run_frames(p)
        stored = {k.split("/", 1)[1]: ref[k] for k in ref.files if k.startswith(name + "/")}
        assert sorted(got) == sorted(stored), (name, sorted(got), sorted(stored))
        for field, arr in stored.items():
            assert got[field].shape == arr.shape, (name, field)
            if name in STATISTICAL:
                rtol = STAT_RTOL.get(field, STAT_RTOL_DEFAULT)
                for i in range(arr.shape[0]):
                    s_got, s_ref = _stats(got[field][i]), _stats(arr[i])
                    scale = max(float(np.abs(arr[i]).max()), 1e-30)
                    assert np.allclose(s_got, s_ref, rtol=rtol, atol=1e-6 * scale), \
                        (name, field, i, s_got.tolist(), s_ref.tolist())
            else:
                assert np.allclose(got[field], arr, rtol=RTOL, atol=ATOL), \
                    (name, field, float(np.abs(got[field] - arr).max()))


def test_legacy_config_matches_process_config():
    """Configs written before v0.10 (model.components) give identical runs."""
    new = reference_cases()["streampower_raster"]
    old = copy.deepcopy(new)
    m = old["model"]
    procs = m.pop("processes")
    m["components"] = {
        "flow_accumulator": m.pop("flow_routing"),
        "eroder": {k: v for k, v in procs["fluvial"].items() if k != "type"},
        "diffuser": {k: v for k, v in procs["hillslope"].items() if k != "type"},
    }
    a, b = run_frames(new), run_frames(old)
    for k in a:
        assert np.array_equal(a[k], b[k]), k


def test_chunked_equals_single_run():
    """Running one frame interval at a time (as Blender does) equals one run() call."""
    for name in ("streampower_hex", "gravel_soil_hex"):
        p = reference_cases()[name]
        whole = LandscapeModel.from_params(copy.deepcopy(p))
        whole.run()
        chunked = LandscapeModel.from_params(copy.deepcopy(p))
        interval = p["events"]["export"]["interval"]
        while chunked.current_time < p["clock"]["stop"]:
            chunked.run(duration=interval)
        za = whole.grid.at_node["topographic__elevation"]
        zb = chunked.grid.at_node["topographic__elevation"]
        assert np.array_equal(za, zb), name


def test_vectorised_sediment_sum_matches_landlab():
    """LEMlab's faster GravelBedrockEroder gives bit-identical results to Landlab's."""
    import ll_core.processes as PR
    from landlab.components import GravelBedrockEroder

    p = reference_cases()["gravel_soil_hex"]
    fast = run_frames(p)
    saved = PR._GravelBedrockEroder
    PR._GravelBedrockEroder = GravelBedrockEroder
    try:
        slow = run_frames(p)
    finally:
        PR._GravelBedrockEroder = saved
    for k in fast:
        assert np.array_equal(fast[k], slow[k]), k


def test_layers_stay_consistent():
    """With bedrock + soil processes: surface = bedrock + soil, soil >= 0, uplift raises rock."""
    for fl, hl in (("GravelBedrock", "SoilCreep"), ("GravelBedrock", "None"), ("None", "SoilCreep")):
        p = params({"type": fl}, {"type": hl}, raster_grid_params(16, 18, 30.0), stop=20000.0,
                   initial={"soil_depth": 0.5})
        m = LandscapeModel.from_params(p)
        m.run()
        g = m.grid
        z, br, h = (g.at_node[k] for k in ("topographic__elevation", "bedrock__elevation", "soil__depth"))
        assert np.array_equal(z[g.core_nodes], (br + h)[g.core_nodes]), (fl, hl)
        assert h.min() >= 0.0, (fl, hl)
        assert np.isfinite(z).all(), (fl, hl)
        assert z[g.core_nodes].mean() > 1.0, (fl, hl)  # uplift reached the rock


def test_invalid_configs_are_refused():
    base = reference_cases()["streampower_raster"]
    bad = {
        "unknown parameter": lambda q: q["model"]["processes"]["fluvial"].update(K=1.0),
        "unknown type": lambda q: q["model"]["processes"]["fluvial"].update(type="Nope"),
        "wrong role": lambda q: q["model"]["processes"].update(fluvial={"type": "LinearDiffusion"}),
        "array for a scalar": lambda q: q["model"]["processes"]["fluvial"].update(m_sp=[0.5] * 720),
        "surface + layers": lambda q: q["model"]["processes"].update(hillslope={"type": "SoilCreep"}),
        "layers + surface": lambda q: q["model"]["processes"].update(fluvial={"type": "GravelBedrock"}),
        "negative soil": lambda q: (q["model"]["processes"].update(fluvial={"type": "GravelBedrock"},
                                                                   hillslope={"type": "None"}),
                                    q["model"]["initial"].update(soil_depth=-1.0)),
    }
    for label, change in bad.items():
        q = copy.deepcopy(base)
        change(q)
        try:
            LandscapeModel.from_params(q)
        except ValueError:
            continue
        raise AssertionError(f"not refused: {label}")


def test_processes_can_be_switched_off():
    p = reference_cases()["streampower_raster"]
    p["model"]["processes"]["hillslope"] = {"type": "None"}
    m = LandscapeModel.from_params(p)
    assert list(m.processes) == ["fluvial"]
    p["model"]["processes"]["fluvial"] = {"type": "None"}
    m = LandscapeModel.from_params(p)
    m.run()
    z = m.grid.at_node["topographic__elevation"]
    assert np.allclose(z[m.grid.core_nodes] - m.grid.y_of_node[m.grid.core_nodes] * 0.002,
                       40.0, atol=0.6)  # uplift only: 40 kyr x 1 mm/yr (+ start roughness)


def test_output_declarations():
    """Every output a model or process declares for display is one it actually caches."""
    from ll_core import PROCESSES
    for o in LandscapeModel.BASE_OUTPUTS:
        assert o.field in LandscapeModel.BASE_CACHE_FIELDS, o.field
        assert o.mapping in ("linear", "log", "diverging"), o.key
    for cls in PROCESSES.values():
        for o in cls.OUTPUTS:
            assert o.field in cls.CACHE_FIELDS, (cls.KEY, o.field)
            assert o.mapping in ("linear", "log", "diverging"), (cls.KEY, o.key)


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}: {exc!r}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
