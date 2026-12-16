"""Shared test setup: import path and the reference run configurations."""

from __future__ import annotations

import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "lemlab"))  # for `import ll_core`

# Blender keeps Landlab in a folder of its own; use it if this Python has no Landlab.
_DEPS = os.path.join(os.environ.get("APPDATA", ""), "Blender Foundation", "Blender", "5.2", "landlab_deps")
try:
    import landlab  # noqa: F401
except ImportError:
    if os.path.isdir(_DEPS):
        sys.path.append(_DEPS)

from ll_core.models import hex_grid_params, raster_grid_params  # noqa: E402

REFERENCE = os.path.join(HERE, "data", "reference.npz")

# GravelBedrockEroder picks its internal sub-step lengths from the current state, so
# last-bit differences between numpy builds (e.g. in x**(7/6)) change the sub-step
# sequence and individual nodes drift apart over time (up to ~0.5 m after 30 kyr),
# while the landscape's statistics agree closely. These cases are compared on
# per-frame statistics instead of node by node.
STATISTICAL = {"gravel_soil_hex"}


def params(fluvial: dict, hillslope: dict, grid: dict, *, hex_edges=None, stop=40000.0,
           step=1000.0, interval=10000.0, uplift=1.0e-3, initial=None) -> dict:
    model = {
        "initial": {"seed": 7, "noise_amplitude": 0.5, "ramp_gradient": 0.002, **(initial or {})},
        "parameters": {"uplift_rate": uplift},
        "flow_routing": {"flow_director": "Steepest" if hex_edges else "D8"},
        "processes": {"fluvial": fluvial, "hillslope": hillslope},
    }
    if hex_edges:
        model["boundaries"] = {"open_edges": list(hex_edges)}
    return {"grid": grid, "clock": {"start": 0.0, "stop": stop, "step": step}, "model": model,
            "output": {"cache_dir": None}, "events": {"export": {"interval": interval}}}


def reference_cases() -> dict[str, dict]:
    """Small runs whose every frame is stored in tests/data/reference.npz."""
    rng = np.random.default_rng(3)
    n = 24 * 30
    nh = 20 * 24
    return {
        "streampower_raster": params(
            {"type": "StreamPower", "K_sp": 2e-5, "m_sp": 0.5, "n_sp": 1.0},
            {"type": "LinearDiffusion", "linear_diffusivity": 0.02},
            raster_grid_params(24, 30, 30.0, open_edges=("south", "east"))),
        "streampower_raster_maps": params(
            {"type": "StreamPower", "K_sp": 2e-5 * (0.5 + rng.random(n)), "m_sp": 0.4, "n_sp": 1.3},
            {"type": "LinearDiffusion", "linear_diffusivity": 0.02 * (0.5 + rng.random(n))},
            raster_grid_params(24, 30, 30.0, open_edges=("south",)),
            uplift=1e-3 * (0.5 + rng.random(n))),
        "streampower_hex": params(
            {"type": "StreamPower", "K_sp": 3e-5, "m_sp": 0.5, "n_sp": 1.0},
            {"type": "LinearDiffusion", "linear_diffusivity": 0.01},
            hex_grid_params(20, 24, 30.0), hex_edges=("south", "west")),
        "gravel_soil_hex": params(
            {"type": "GravelBedrock", "plucking_coefficient": 1e-4 * (0.5 + rng.random(nh)),
             "abrasion_coefficient": 3e-4, "runoff_rate": 10.0},
            {"type": "SoilCreep", "soil_diffusivity": 0.01 * (0.5 + rng.random(nh))},
            hex_grid_params(20, 24, 30.0), hex_edges=("south",), stop=30000.0,
            initial={"soil_depth": 0.5}),
    }


def run_frames(p: dict) -> dict[str, np.ndarray]:
    """Run a configuration; return every exported field as (frames, nodes) float64."""
    import copy

    from ll_core import LandscapeModel

    frames: dict[str, list] = {}

    class Collect(LandscapeModel):
        def export(self, t):
            super().export(t)
            for k, v in self.last_export[1].items():
                frames.setdefault(k, []).append(np.array(v, dtype=np.float64))

    m = Collect.from_params(copy.deepcopy(p))
    m.run()
    return {k: np.stack(v) for k, v in frames.items()}
