"""Scenario models for the toolkit, built on landlab's ``Model`` class.

How a model is structured
-------------------------
landlab.core.model.Model provides:
  * ``from_params(dict)`` / ``from_file(yaml|toml)``: merge with
    DEFAULT_PARAMS, build the grid (``create_grid``) and the ``Clock``.
  * a ModelRunner that steps ``update(dt)`` and fires named *events*
    (``events: {name: {interval: X} | {times: [...]}}``) at exact model times.

ToolkitModel adds one built-in event action, ``export``, which writes the
cached fields to a frame cache (see cache.py) at every scheduled time. So a
config file alone fully describes a run, *including* what Blender will play:

    events:
      export: {interval: 10000.0}     # one frame every 10 kyr
    output:
      cache_dir: some/folder

Units: everything inside ``params`` is SI with time in years
(m, m/yr, m^2/yr, 1/yr...). Unit conversions for the UI (mm/yr, x1e-5)
happen only in the Blender layer.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, ClassVar

import numpy as np
import landlab
from landlab.components import FlowAccumulator
try:  # landlab >= 2.12
    from landlab.core.model import Model
except ImportError:  # landlab 2.11 (Blender 4.5 / Python 3.11): bundled copy of the same code
    from ._landlab_model.model import Model

from .cache import FrameWriter, frame_times
from .grids import EDGES, apply_open_edges, grid_spacing
from .processes import LAYERS, NONE, ROLES, OutputInfo, Process, check_compatible, process_class

TOOLKIT_VERSION = "0.13.0"


def raster_grid_params(rows: int, cols: int, dx: float, open_edges=("south",)) -> dict:
    """``grid`` section for a RasterModelGrid with the given open edges.

    Open edge   = fixed-elevation boundary (base level): water and sediment
                  leave the grid there.
    Closed edge = no flow crosses it.
    At least one edge must be open, or water has nowhere to go.
    """
    open_edges = {e.lower() for e in open_edges}
    unknown = open_edges - set(EDGES)
    if unknown:
        raise ValueError(f"unknown edge(s): {sorted(unknown)}; use {EDGES}")
    if not open_edges:
        raise ValueError("at least one grid edge must be open (an outlet)")
    side = {"north": "top", "east": "right", "south": "bottom", "west": "left"}
    closed = {side[e]: e not in open_edges for e in EDGES}
    return {
        "source": "create",
        "create_grid": {
            "RasterModelGrid": [
                [int(rows), int(cols)],
                {"xy_spacing": float(dx)},
                {
                    "boundary_conditions": [
                        {
                            "set_closed_boundaries_at_grid_edges": [
                                closed["right"],
                                closed["top"],
                                closed["left"],
                                closed["bottom"],
                            ]
                        }
                    ]
                },
            ]
        },
    }


def hex_grid_params(rows: int, cols: int, spacing: float) -> dict:
    """``grid`` section for a rect-layout HexModelGrid (rows x cols nodes).

    Rows are horizontal; alternate rows are shifted east by half a spacing,
    so every node has six equidistant neighbours. Boundary conditions for a
    hex grid are set by the model from ``model.boundaries.open_edges``
    (see ll_core.grids.apply_open_edges), because landlab's
    ``set_closed_boundaries_at_grid_edges`` is raster-only.
    """
    return {
        "source": "create",
        "create_grid": {
            "HexModelGrid": [
                [int(rows), int(cols)],
                {"spacing": float(spacing), "node_layout": "rect", "orientation": "horizontal"},
            ]
        },
    }


def jsonable(obj: Any) -> Any:
    """Copy of ``obj`` that json/yaml can write (tuples -> lists, numpy -> python)."""
    if isinstance(obj, Mapping):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return f"<array shape={list(obj.shape)} dtype={obj.dtype}>"
    if isinstance(obj, np.generic):
        return obj.item()
    return obj


class ToolkitModel(Model):
    """A landlab ``Model`` that can write a frame cache for Blender.

    Subclasses implement ``__init__`` (build components) and ``update(dt)``
    as for any landlab Model, and list what to cache in ``CACHE_FIELDS``
    (or set ``self.cache_fields`` = {name: units} in ``__init__``).
    Override :meth:`export_fields` to add derived fields.

    The ``export`` event is always available. It is only *scheduled* if
    ``events.export`` is present in the params, and it only writes files if
    ``output.cache_dir`` is set; otherwise the latest exported fields are
    kept in memory as ``self.last_export``.
    """

    CACHE_FIELDS: ClassVar[tuple[str, ...]] = ("topographic__elevation",)
    FIELD_UNITS: ClassVar[dict[str, str]] = {"topographic__elevation": "m"}

    def __init__(
        self,
        grid,
        *,
        clock,
        params: Mapping[str, Any],
        actions: Mapping[str, Callable[[float], None]] | None = None,
    ) -> None:
        all_actions = {"export": self.export}
        all_actions.update(actions or {})
        super().__init__(grid, clock=clock, params=params, actions=all_actions)

        #: fields written each frame -> units. Subclasses may replace it in __init__.
        self.cache_fields: dict[str, str] = {f: self.FIELD_UNITS.get(f, "") for f in self.CACHE_FIELDS}
        self._cache_dir = params.get("output", {}).get("cache_dir")
        self._writer: FrameWriter | None = None
        self.last_export: tuple[float, dict[str, np.ndarray]] | None = None

        event = params.get("events", {}).get("export")
        if event is None:
            self.frame_times: list[float] = []
        elif "interval" in event:
            self.frame_times = frame_times(clock.start, clock.stop, event["interval"])
        else:
            self.frame_times = [float(t) for t in event["times"] if clock.start <= t <= clock.stop]

    # ------------------------------------------------------------ export
    def export_fields(self, current_time: float) -> dict[str, np.ndarray]:
        """Values to cache at ``current_time``. Override to add derived fields."""
        return {name: self.grid.at_node[name] for name in self.cache_fields}

    def export(self, current_time: float) -> None:
        """Event action: store one frame (called by the ModelRunner)."""
        fields = self.export_fields(current_time)
        self.last_export = (current_time, fields)
        if not self._cache_dir or not self.frame_times:
            return
        if self._writer is None:
            self._writer = self._open_writer()
        index = int(np.argmin(np.abs(np.asarray(self.frame_times) - current_time)))
        self._writer.write(index, fields)
        if index == len(self.frame_times) - 1:
            self._writer.finish("complete")

    def static_fields(self) -> dict[str, np.ndarray]:
        """Arrays that never change during a run, saved once in static.npz. Override to add."""
        return {}

    def close(self, status: str = "complete") -> None:
        """Mark the cache finished (use 'cancelled' or 'error' if stopped early)."""
        if self._writer is not None and self._writer.meta["status"] == "running":
            self._writer.finish(status)

    def _open_writer(self) -> FrameWriter:
        g = self.grid
        static = {
            "x_of_node": np.asarray(g.x_of_node, dtype=np.float64),
            "y_of_node": np.asarray(g.y_of_node, dtype=np.float64),
            "status_at_node": np.asarray(g.status_at_node, dtype=np.int8),
            **self.static_fields(),
        }
        meta = {
            "model": type(self).__name__,
            "toolkit_version": TOOLKIT_VERSION,
            "landlab_version": landlab.__version__,
            "grid": {
                "type": type(g).__name__,
                "shape": [int(s) for s in getattr(g, "shape", ())],
                "spacing_m": grid_spacing(g),
            },
            "params": jsonable(self.params),
            "input_files": dict(getattr(self, "input_files", {}) or {}),
        }
        return FrameWriter(
            self._cache_dir,
            n_nodes=g.number_of_nodes,
            fields=tuple(self.cache_fields),
            times=self.frame_times,
            units=dict(self.cache_fields),
            meta=meta,
            static=static,
        )


class LandscapeModel(ToolkitModel):
    """Uplift + flow routing + one process per role (see processes.py).

    Each time step dt (years), in this order:

    1. Uplift:   z += U * dt on core nodes                       (U m/yr)
    2. Routing:  steepest descent -> drainage_area, receivers   (FlowAccumulator;
                 D8 on a raster, Steepest on a hex grid)
    3. processes.fluvial    e.g. StreamPower     (or "None")
    4. processes.hillslope  e.g. LinearDiffusion (or "None")

    Parameters (``model`` section)::

        initial:      {seed, noise_amplitude, ramp_gradient}  or  {elevation: array}
                      + soil_depth (m): starting soil/sediment cover, used only
                      when a process tracks bedrock and soil (GROUND = layers)
        boundaries:   {open_edges: [...]}            # hex grids only
        parameters:   {uplift_rate: U}               # number or per-node array
        flow_routing: {flow_director: D8}            # FlowAccumulator keywords
        processes:
          fluvial:   {type: StreamPower, K_sp: 2.0e-5, m_sp: 0.5, n_sp: 1.0}
          hillslope: {type: LinearDiffusion, linear_diffusivity: 0.02}

    Spatial parameters (uplift_rate and any process parameter declared with a
    field) take a number or one value per node, e.g. {"_filepath": "inputs/K_sp.npy"}.
    Missing process parameters take the process's defaults.

    Cached fields: topographic__elevation (m), drainage_area (m^2),
    topographic__steepest_slope (m/m), ll_erosion_rate (m/yr, U - dz/dt since the
    previous frame), flow__receiver_node (node id, float32), plus each active
    process's CACHE_FIELDS.

    Run configs written before v0.10 (``model.components.eroder/diffuser``,
    class name FluvialHillslopeModel) are upgraded automatically.
    """

    DEFAULT_PARAMS: ClassVar[dict] = {
        "grid": raster_grid_params(100, 100, 30.0, open_edges=("south",)),
        "clock": {"start": 0.0, "stop": 1.0e6, "step": 1000.0},
        "model": {
            "initial": {"seed": 42, "noise_amplitude": 0.5, "ramp_gradient": 0.001},
            "parameters": {"uplift_rate": 1.0e-3},
            "flow_routing": {"flow_director": "D8"},
            "processes": {"fluvial": {"type": "StreamPower"}, "hillslope": {"type": "LinearDiffusion"}},
        },
        "output": {"cache_dir": None},
        "events": {"export": {"interval": 1.0e4}},
    }

    BASE_CACHE_FIELDS: ClassVar[dict[str, str]] = {
        "topographic__elevation": "m",
        "drainage_area": "m^2",
        "topographic__steepest_slope": "m/m",
        "ll_erosion_rate": "m/yr",
        "flow__receiver_node": "node id",
    }

    #: Display info for the outputs every LandscapeModel caches (processes add their own).
    BASE_OUTPUTS: ClassVar[tuple[OutputInfo, ...]] = (
        OutputInfo("ll_erosion_rate", "erosion", "Erosion Rate", "mm/yr", scale=1.0e3, mapping="diverging",
                   palette="Blue-White-Red",
                   description="Uplift minus rise of the surface since the previous frame. "
                               "Red = net erosion, blue = net deposition"),
        OutputInfo("drainage_area", "area", "Drainage Area", "km²", scale=1.0e-6, mapping="log",
                   palette="Blues", reverse=True, clip=(0.0, 100.0),
                   description="Area draining through each node (log scale): the river network"),
        OutputInfo("topographic__steepest_slope", "slope", "Slope", "m/m", palette="Inferno",
                   description="Steepest downhill gradient"),
    )

    @classmethod
    def from_params(cls, params=None):
        return super().from_params(upgrade_params(params or {}))

    def __init__(self, grid, *, clock, params, actions=None) -> None:
        params = upgrade_params(params)
        super().__init__(grid, clock=clock, params=params, actions=actions)
        model = params["model"]
        initial = model["initial"]
        boundaries = model.get("boundaries") or {}
        if boundaries.get("open_edges") is not None:
            apply_open_edges(grid, boundaries["open_edges"])

        z = grid.add_zeros("topographic__elevation", at="node")
        if isinstance(initial.get("elevation"), np.ndarray):
            start = np.asarray(initial["elevation"], dtype=float).ravel()
            if start.size != grid.number_of_nodes:
                raise ValueError(
                    f"initial elevation has {start.size} values, grid has {grid.number_of_nodes} nodes"
                )
            z[:] = start
        else:
            rng = np.random.default_rng(initial["seed"])
            z += rng.random(grid.number_of_nodes) * initial["noise_amplitude"]
            z += grid.y_of_node * initial["ramp_gradient"]

        self._uplift_rate = self._node_values(model["parameters"]["uplift_rate"], "uplift_rate")

        chosen = model.get("processes") or {}
        unknown_roles = sorted(set(chosen) - set(ROLES))
        if unknown_roles:
            raise ValueError(f"unknown process role(s) {unknown_roles}; roles are {list(ROLES)}")
        classes = {}
        for role in ROLES:
            cls = process_class((chosen.get(role) or {}).get("type", NONE))
            if cls is not None and cls.ROLE != role:
                raise ValueError(f"{cls.KEY} is a {cls.ROLE} process, not {role}")
            classes[role] = cls
        check_compatible(classes.values())

        # Bedrock + soil layers, only for processes that track them.
        self.layered = any(c is not None and c.GROUND == LAYERS for c in classes.values())
        if self.layered:
            h0 = self._node_values(initial.get("soil_depth", 0.5), "soil_depth")
            if np.any(np.asarray(h0) < 0):
                raise ValueError("initial soil_depth must be >= 0")
            soil = grid.add_zeros("soil__depth", at="node")
            soil[:] = h0
            grid.add_field("bedrock__elevation", z - soil, at="node")

        self._flow = FlowAccumulator(grid, **(model.get("flow_routing") or {}))
        self._flow.run_one_step()

        self.processes: dict[str, Process] = {}
        provided = set(grid.at_node)
        for role in ROLES:
            spec = chosen.get(role) or {"type": NONE}
            cls = classes[role]
            if cls is None:
                continue
            missing = [f for f in cls.REQUIRES if f not in provided]
            if missing:
                raise ValueError(f"{cls.KEY} needs field(s) {missing}, which no earlier process provides")
            self.processes[role] = cls(grid, spec, node_values=self._node_values)
            provided |= set(cls.PROVIDES) | set(grid.at_node)

        self.cache_fields = dict(self.BASE_CACHE_FIELDS)
        for proc in self.processes.values():
            self.cache_fields.update(proc.CACHE_FIELDS)

        self._z_prev = z.copy()
        self._t_prev = clock.start

    def _node_values(self, value, name: str):
        """A float, or a float array with one value per node (validated)."""
        if isinstance(value, np.ndarray) or isinstance(value, (list, tuple)):
            arr = np.asarray(value, dtype=float).ravel()
            if arr.size != self.grid.number_of_nodes:
                raise ValueError(f"{name} has {arr.size} values, grid has {self.grid.number_of_nodes} nodes")
            if not np.all(np.isfinite(arr)):
                raise ValueError(f"{name} contains NaN or infinite values")
            return arr
        return float(value)

    @staticmethod
    def _at(value, nodes):
        return value[nodes] if isinstance(value, np.ndarray) else value

    def static_fields(self) -> dict[str, np.ndarray]:
        n = self.grid.number_of_nodes
        out = {"uplift_rate": np.broadcast_to(np.asarray(self._uplift_rate, dtype=np.float64), (n,)).copy()}
        for proc in self.processes.values():
            out.update(proc.static_fields())
        return out

    def update(self, dt: float) -> None:
        z = self.grid.at_node["topographic__elevation"]
        core = self.grid.core_nodes
        u = self._at(self._uplift_rate, core) * dt
        z[core] += u
        if self.layered:  # rock is uplifted; the soil rides on it
            self.grid.at_node["bedrock__elevation"][core] += u
        self._flow.run_one_step()
        for proc in self.processes.values():
            proc.run_one_step(dt)

    def export_fields(self, current_time: float) -> dict[str, np.ndarray]:
        # Re-route on the current topography so drainage area/slope match the
        # exported elevation. Routing depends only on z, so this does not
        # change the simulation.
        self._flow.run_one_step()
        z = self.grid.at_node["topographic__elevation"]
        rate = np.zeros(self.grid.number_of_nodes)
        elapsed = current_time - self._t_prev
        if elapsed > 0:
            core = self.grid.core_nodes
            rate[core] = self._at(self._uplift_rate, core) - (z[core] - self._z_prev[core]) / elapsed
        self._z_prev = z.copy()
        self._t_prev = current_time
        out = {
            "topographic__elevation": z,
            "drainage_area": self.grid.at_node["drainage_area"],
            "topographic__steepest_slope": self.grid.at_node["topographic__steepest_slope"],
            "ll_erosion_rate": rate,
            "flow__receiver_node": self.grid.at_node["flow__receiver_node"],
        }
        for proc in self.processes.values():
            out.update(proc.export_fields())
        return out


def upgrade_params(params: Mapping[str, Any]) -> dict:
    """Convert a pre-v0.10 config (model.components.{flow_accumulator, eroder, diffuser})
    to the process layout. Other configs are returned unchanged."""
    params = dict(params)
    model = params.get("model")
    if not isinstance(model, Mapping) or "components" not in model:
        return params
    model = dict(model)
    comps = model.pop("components") or {}
    procs = dict(model.get("processes") or {})
    if "flow_accumulator" in comps:
        model["flow_routing"] = {**(model.get("flow_routing") or {}), **comps["flow_accumulator"]}
    if "eroder" in comps:
        procs["fluvial"] = {"type": "StreamPower", **comps["eroder"]}
    if "diffuser" in comps:
        procs["hillslope"] = {"type": "LinearDiffusion", **comps["diffuser"]}
    model["processes"] = procs
    params["model"] = model
    return params


class FluvialHillslopeModel(LandscapeModel):
    """Name used by v0.1-0.9 run configs: stream power + linear diffusion.

    Identical to LandscapeModel (whose defaults are those two processes);
    kept so ``FluvialHillslopeModel.from_file("run.yaml")`` keeps working.
    """


#: Models the Blender add-on can run, by name.
MODELS: dict[str, type[ToolkitModel]] = {
    "LandscapeModel": LandscapeModel,
    "FluvialHillslopeModel": FluvialHillslopeModel,
}
