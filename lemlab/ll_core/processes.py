"""Process registry: the pluggable physics of a LEMlab model.

A *process* wraps one or more landlab components that do one job in the
landscape (river erosion, hillslope transport, ...). ``LandscapeModel``
(models.py) composes one process per *role*, in this order each time step:

    1. uplift            (built in)
    2. flow routing      (built in: FlowAccumulator)
    3. role "fluvial"    e.g. StreamPower
    4. role "hillslope"  e.g. LinearDiffusion

To add a process
----------------
Subclass :class:`Process`, fill in the class attributes, implement
``__init__`` (build components) and ``run_one_step(dt)``, and decorate it
with ``@register``. That is all the Blender add-on needs: the modifier
inputs, menus, units, spatial-field switches, preview maps and run config
are generated from the declaration.

    @register
    class MyEroder(Process):
        KEY = "MyEroder"            # stored in run configs: processes.fluvial.type
        LABEL = "My Eroder"         # menu item in Blender
        ROLE = "fluvial"
        DESCRIPTION = "One line for the menu tooltip"
        PARAMS = (
            ProcessParam("K", "my_K", "My K (1e-5/yr)", default=2.0, si=1e-5,
                         min=0, max=1e5, description="...", field=FieldInfo(...)),
        )
        def __init__(self, grid, params, *, node_values):
            super().__init__(grid, params, node_values=node_values)
            self.eroder = SomeComponent(grid, K=self.values["K"])
        def run_one_step(self, dt):
            self.eroder.run_one_step(dt)

Conventions
-----------
* ``params`` handed to a process are SI with time in years, already merged
  with the process's own defaults. Unknown keys are an error (catches typos
  and leftovers from a different process type).
* A parameter with a ``field`` may be one value per node; ``self.values``
  then holds a validated array. Other parameters must be plain numbers.
* ``PROVIDES`` / ``REQUIRES`` name grid fields, so incompatible
  combinations fail with a clear message instead of running wrong physics.
* ``CACHE_FIELDS`` adds per-frame outputs (name -> units) to the frame
  cache; they appear in Blender as mesh attributes of the same name.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import numpy as np
from landlab.components import (
    DepthDependentDiffuser,
    ExponentialWeatherer,
    FastscapeEroder,
    GravelBedrockEroder,
    LinearDiffuser,
)

ROLES: tuple[str, ...] = ("fluvial", "hillslope")
NONE = "None"  # process type that switches a role off

# How a process represents the ground:
#   "surface": it changes topographic__elevation only.
#   "layers":  it tracks bedrock__elevation and soil__depth, with
#              topographic__elevation = bedrock + soil.
# The two cannot be mixed in one model: a layered process rebuilds the surface
# from bedrock + soil and would silently undo a surface-only process.
SURFACE, LAYERS = "surface", "layers"


# ---------------------------------------------------------------- declarations
@dataclass(frozen=True)
class FieldInfo:
    """Makes a parameter spatially variable in Blender (noise, image, painting).

    value (UI units) = parameter value (UI units) x factor attribute.
    Attribute names follow the v0.7+ convention: ll_<key>_factor / _value / _norm.
    """
    key: str  # short id, e.g. "K"; object property ll_<key>_stats
    label: str  # "Erodibility"
    units: str  # UI units shown in the legend, e.g. "1e-5/yr"
    title: str  # colour-bar title
    color_mode: str  # "Color By" item
    colors: tuple  # default colormap: ((position, (r, g, b)), ...)
    use_note: str = ""  # extra sentence for the "Use ... Field" tooltip
    value_attr: str = ""  # default ll_<key>_value
    colormap: str = ""  # default "LL <label> Colormap"


@dataclass(frozen=True)
class OutputInfo:
    """How a cached output field is shown in Blender (Color By, colour bar, presets).

    The colour scale spans the whole run, so a colour means the same value in
    every frame. ``mapping``:
      linear     value range = [clip_lo, clip_hi] percentiles over all frames
      log        log10 of positive values; zero/negative values get the lowest colour
      diverging  symmetric around 0: [-m, +m] with m = largest |clipped value|
    ``fixed`` overrides the range, e.g. (0, 1) for a fraction.
    """
    field: str  # cached grid field
    key: str  # short id: attribute ll_<key>_norm, object property ranges
    label: str  # "Soil Thickness"
    units: str  # UI units shown in the legend
    scale: float = 1.0  # field value x scale = UI units
    mapping: str = "linear"  # linear | log | diverging
    palette: str = "Viridis"  # palettes.PRESETS name
    reverse: bool = False  # flip the palette
    clip: tuple = (1.0, 99.0)  # percentiles of core-node values
    fixed: tuple | None = None  # (lo, hi) in UI units, overrides clip
    description: str = ""


@dataclass(frozen=True)
class ProcessParam:
    key: str  # landlab keyword (SI units inside the model)
    ui_key: str  # unique key in the Blender parameter table
    label: str  # modifier input label, including UI units
    default: float  # UI units
    si: float = 1.0  # UI value x si = model value
    min: float = 0.0
    max: float = 1.0e9
    description: str = ""
    kind: str = "FLOAT"  # FLOAT or INT
    field: FieldInfo | None = None

    @property
    def default_si(self) -> float:
        return self.default * self.si


class Process:
    KEY: ClassVar[str] = ""
    LABEL: ClassVar[str] = ""
    ROLE: ClassVar[str] = ""
    DESCRIPTION: ClassVar[str] = ""
    PARAMS: ClassVar[tuple[ProcessParam, ...]] = ()
    PROVIDES: ClassVar[tuple[str, ...]] = ()
    REQUIRES: ClassVar[tuple[str, ...]] = ()
    CACHE_FIELDS: ClassVar[dict[str, str]] = {}
    OUTPUTS: ClassVar[tuple[OutputInfo, ...]] = ()  # display info for (some of) CACHE_FIELDS
    GROUND: ClassVar[str] = SURFACE  # SURFACE or LAYERS (see above)

    def __init__(self, grid, params: Mapping[str, Any], *,
                 node_values: Callable[[Any, str], Any]) -> None:
        self.grid = grid
        self.values = self.resolve(params, node_values)

    # ------------------------------------------------------------ params
    @classmethod
    def defaults(cls) -> dict[str, float]:
        return {p.key: p.default_si for p in cls.PARAMS}

    @classmethod
    def resolve(cls, params: Mapping[str, Any], node_values) -> dict[str, Any]:
        """Merge with defaults, reject unknown keys, validate per-node arrays."""
        user = {k: v for k, v in params.items() if k != "type"}
        known = {p.key for p in cls.PARAMS}
        unknown = sorted(set(user) - known)
        if unknown:
            raise ValueError(f"{cls.KEY}: unknown parameter(s) {unknown}; expected {sorted(known)}")
        out = {}
        for p in cls.PARAMS:
            v = user.get(p.key, p.default_si)
            if p.field is not None:
                out[p.key] = node_values(v, p.key)
            elif isinstance(v, (np.ndarray, list, tuple)):
                raise ValueError(f"{cls.KEY}: {p.key} must be a single number")
            else:
                out[p.key] = int(v) if p.kind == "INT" else float(v)
        return out

    # ------------------------------------------------------------ hooks
    def run_one_step(self, dt: float) -> None:
        raise NotImplementedError

    def export_fields(self) -> dict[str, np.ndarray]:
        """Values of CACHE_FIELDS for the current state (default: grid fields of those names)."""
        return {name: self.grid.at_node[name] for name in self.CACHE_FIELDS}

    def static_fields(self) -> dict[str, np.ndarray]:
        """Spatial parameters as full per-node arrays (saved once with the cache)."""
        n = self.grid.number_of_nodes
        return {p.key: np.broadcast_to(np.asarray(self.values[p.key], dtype=np.float64), (n,)).copy()
                for p in self.PARAMS if p.field is not None}


PROCESSES: dict[str, type[Process]] = {}


def register(cls: type[Process]) -> type[Process]:
    if cls.ROLE not in ROLES:
        raise ValueError(f"{cls.__name__}: ROLE must be one of {ROLES}")
    if not cls.KEY or cls.KEY in PROCESSES or cls.KEY == NONE:
        raise ValueError(f"{cls.__name__}: KEY missing or already registered")
    PROCESSES[cls.KEY] = cls
    return cls


def check_compatible(classes) -> None:
    """Raise ValueError if the chosen processes represent the ground differently."""
    classes = [c for c in classes if c is not None]
    kinds = {c.GROUND for c in classes}
    if len(kinds) > 1:
        layered = [c.LABEL for c in classes if c.GROUND == LAYERS]
        surface = [c.LABEL for c in classes if c.GROUND == SURFACE]
        alternatives = {c.ROLE: [p.LABEL for p in processes_for(c.ROLE) if p.GROUND == LAYERS]
                        for c in classes if c.GROUND == SURFACE}
        hint = "; ".join(f"for {role} use {' or '.join(names + [NONE])}"
                         for role, names in alternatives.items())
        verb = lambda names, one, many: one if len(names) == 1 else many  # noqa: E731
        raise ValueError(
            f"{' and '.join(layered)} {verb(layered, 'tracks', 'track')} bedrock and soil separately, but "
            f"{' and '.join(surface)} {verb(surface, 'only changes', 'only change')} the surface, so "
            f"{verb(surface, 'its', 'their')} effect would be lost. Choose processes that track soil ({hint})")


def processes_for(role: str) -> list[type[Process]]:
    return [c for c in PROCESSES.values() if c.ROLE == role]


def process_class(type_name: str) -> type[Process] | None:
    if type_name in (None, NONE):
        return None
    try:
        return PROCESSES[type_name]
    except KeyError:
        raise ValueError(f"unknown process type {type_name!r}; registered: {sorted(PROCESSES)}") from None


# ---------------------------------------------------------------- processes
@register
class StreamPower(Process):
    """Detachment-limited river incision, E = K A^m S^n (FastscapeEroder, implicit)."""

    KEY = "StreamPower"
    LABEL = "Stream Power"
    ROLE = "fluvial"
    DESCRIPTION = ("Detachment-limited incision E = K A^m S^n (FastscapeEroder). "
                   "Eroded rock leaves the grid; no sediment is tracked")
    REQUIRES = ("drainage_area", "flow__receiver_node", "flow__upstream_node_order")
    PARAMS = (
        ProcessParam("K_sp", "K", "Erodibility K (1e-5/yr)", 2.0, si=1.0e-5, max=1.0e5,
                     description="Stream-power coefficient in units of 1e-5. True units are m^(1-2m)/yr, "
                                 "which is 1/yr when m = 0.5",
                     field=FieldInfo(
                         "K", "Erodibility", "1e-5/yr", "Erodibility K (1e-5/yr)", "Erodibility K",
                         ((0.0, (0.10, 0.07, 0.03)), (0.35, (0.45, 0.30, 0.12)), (0.7, (0.80, 0.62, 0.32)),
                          (1.0, (0.98, 0.93, 0.75))))),
        ProcessParam("m_sp", "m", "Area Exponent m (-)", 0.5, max=2.0,
                     description="Drainage-area exponent in E = K A^m S^n (dimensionless)"),
        ProcessParam("n_sp", "n", "Slope Exponent n (-)", 1.0, min=0.5, max=3.0,
                     description="Slope exponent in E = K A^m S^n (dimensionless)"),
    )

    def __init__(self, grid, params, *, node_values):
        super().__init__(grid, params, node_values=node_values)
        self.eroder = FastscapeEroder(grid, **self.values)

    def run_one_step(self, dt):
        self.eroder.run_one_step(dt)


@register
class LinearDiffusion(Process):
    """Linear soil creep, dz/dt = D laplacian(z) (LinearDiffuser)."""

    KEY = "LinearDiffusion"
    LABEL = "Linear Diffusion"
    ROLE = "hillslope"
    DESCRIPTION = "Linear soil creep dz/dt = D * laplacian(z) (LinearDiffuser). Moves the land surface"
    PARAMS = (
        ProcessParam("linear_diffusivity", "D", "Hillslope Diffusivity D (m²/yr)", 0.02, max=10.0,
                     description="Linear soil-creep diffusivity: dz/dt = D * laplacian(z)",
                     field=FieldInfo(
                         "D", "Diffusivity", "m²/yr", "Diffusivity D (m²/yr)", "Diffusivity D",
                         ((0.0, (0.02, 0.10, 0.08)), (0.35, (0.05, 0.36, 0.33)), (0.7, (0.30, 0.70, 0.55)),
                          (1.0, (0.85, 0.98, 0.80))),
                         use_note="Note: the fastest-diffusing area sets the diffuser's internal "
                                  "time step for the whole grid")),
    )

    def __init__(self, grid, params, *, node_values):
        super().__init__(grid, params, node_values=node_values)
        self.diffuser = LinearDiffuser(grid, **self.values)

    def run_one_step(self, dt):
        self.diffuser.run_one_step(dt)


SOIL_THICKNESS = OutputInfo(
    "soil__depth", "soil", "Soil Thickness", "m", palette="Earth", reverse=True,
    description="Loose material over bedrock: soil on hillslopes, gravel in channels")


def _stable_substeps(grid, diffusivity, dt: float, factor: float = 0.2) -> tuple[int, float]:
    """Number and length of explicit diffusion sub-steps: dt_sub <= factor * dx^2 / D_max."""
    from .grids import grid_spacing
    d_max = float(np.max(diffusivity))
    if d_max <= 0.0:
        return 1, dt
    limit = factor * float(grid_spacing(grid)) ** 2 / d_max
    n = max(1, int(np.ceil(dt / limit)))
    return n, dt / n


class _GravelBedrockEroder(GravelBedrockEroder):
    """GravelBedrockEroder with a vectorised sediment-influx sum.

    landlab 2.12 sums each node's upstream bed-load in a Python loop over all core
    nodes, once per internal sub-step (often hundreds per model time step), which
    dominates run time. np.bincount adds the same values in the same order (core
    nodes ascending, starting from 0.0), so results are bit-identical.
    """

    def calc_sediment_influx(self):
        core = self.grid.core_nodes
        self._sediment_influx[:] = np.bincount(
            self._receiver_node[core], weights=self._sediment_outflux[core],
            minlength=self.grid.number_of_nodes)


@register
class GravelBedrock(Process):
    """Gravel transport, abrasion and bedrock plucking in a river network (GravelBedrockEroder)."""

    KEY = "GravelBedrock"
    LABEL = "Gravel-Bedrock"
    ROLE = "fluvial"
    GROUND = LAYERS
    DESCRIPTION = ("Rivers carry gravel over bedrock (GravelBedrockEroder): transport, deposition, "
                   "abrasion and bedrock plucking. Tracks sediment cover; pair with Soil Creep or None")
    REQUIRES = ("surface_water__discharge", "topographic__steepest_slope", "flow__receiver_node",
                "flow__link_to_receiver_node", "soil__depth", "bedrock__elevation")
    CACHE_FIELDS = {
        "soil__depth": "m",
        "bedrock__exposure_fraction": "-",
        "bedload_sediment__volume_outflux": "m^3/yr",
    }
    OUTPUTS = (
        SOIL_THICKNESS,
        OutputInfo("bedrock__exposure_fraction", "exposure", "Bedrock Exposure", "-", palette="Magma",
                   fixed=(0.0, 1.0),
                   description="Fraction of the bed that is bare rock: 0 = buried in gravel, 1 = bare"),
        OutputInfo("bedload_sediment__volume_outflux", "bedload", "Bedload Flux", "m³/yr", mapping="log",
                   palette="Viridis", clip=(5.0, 100.0),
                   description="Gravel volume leaving each node per year (log scale)"),
    )
    PARAMS = (
        ProcessParam("plucking_coefficient", "pluck", "Plucking Coefficient (1e-4/m)", 1.0, si=1.0e-4,
                     max=1.0e4,
                     description="Bedrock erodibility by plucking where the bed is exposed, in units of "
                                 "1e-4 per metre. Plucking rate = coefficient x intermittency x Q x S^(7/6) "
                                 "x exposed fraction x (flow length / cell area)",
                     field=FieldInfo(
                         "pluck", "Plucking", "1e-4/m", "Plucking coefficient (1e-4/m)", "Plucking Coefficient",
                         ((0.0, (0.05, 0.05, 0.12)), (0.35, (0.25, 0.22, 0.45)), (0.7, (0.62, 0.45, 0.62)),
                          (1.0, (0.98, 0.86, 0.80))))),
        ProcessParam("abrasion_coefficient", "abrasion", "Abrasion Coefficient (1e-4/m)", 0.0, si=1.0e-4,
                     max=1.0e3,
                     description="Fraction of gravel volume lost to abrasion per metre of transport, in "
                                 "units of 1e-4/m. Exposed bedrock is abraded in proportion. 0 = no abrasion"),
        ProcessParam("transport_coefficient", "gravel_kt", "Transport Coefficient (-)", 0.041, max=1.0,
                     description="Dimensionless bed-load transport coefficient: Qs = coefficient x "
                                 "intermittency x Q x S^(7/6) x (1 - exposed fraction)"),
        ProcessParam("intermittency_factor", "intermittency", "Intermittency Factor (-)", 0.01, max=1.0,
                     description="Fraction of time with bankfull (geomorphically active) flow"),
        ProcessParam("runoff_rate", "runoff", "Runoff Rate (m/yr)", 10.0, max=1000.0,
                     description="Bankfull discharge Q = drainage area x runoff rate"),
        ProcessParam("sediment_porosity", "porosity", "Sediment Porosity (-)", 0.35, max=0.9,
                     description="Pore fraction of deposited gravel"),
        ProcessParam("depth_decay_scale", "cover_depth", "Cover Decay Depth (m)", 1.0, min=0.001, max=100.0,
                     description="Exposed bedrock fraction = exp(-sediment thickness / this depth)"),
        ProcessParam("coarse_fraction_from_plucking", "coarse_frac", "Coarse Fraction from Plucking (-)", 1.0,
                     max=1.0,
                     description="Fraction of plucked rock that becomes gravel (the rest leaves as fine sediment)"),
    )

    def __init__(self, grid, params, *, node_values):
        super().__init__(grid, params, node_values=node_values)
        kw = {k: v for k, v in self.values.items() if k != "runoff_rate"}
        self.eroder = _GravelBedrockEroder(grid, **kw)
        self._runoff = self.values["runoff_rate"]

    def run_one_step(self, dt):
        # FlowAccumulator (run by the model each step) sets Q = drainage area x 1 m/yr.
        # Scale in place: the eroder holds a reference to this array.
        if self._runoff != 1.0:
            self.grid.at_node["surface_water__discharge"] *= self._runoff
        self.eroder.run_one_step(dt)


@register
class SoilCreep(Process):
    """Soil production from bedrock + depth-dependent creep (ExponentialWeatherer + DepthDependentDiffuser)."""

    KEY = "SoilCreep"
    LABEL = "Soil Creep"
    ROLE = "hillslope"
    GROUND = LAYERS
    DESCRIPTION = ("Bedrock weathers into soil; soil creeps downslope, faster where it is thick "
                   "(ExponentialWeatherer + DepthDependentDiffuser). Supplies sediment to rivers")
    REQUIRES = ("soil__depth", "bedrock__elevation")
    CACHE_FIELDS = {"soil__depth": "m", "soil_production__rate": "m/yr"}
    OUTPUTS = (
        SOIL_THICKNESS,
        OutputInfo("soil_production__rate", "soilprod", "Soil Production", "mm/yr", scale=1.0e3,
                   palette="Greens", reverse=True,
                   description="Rate bedrock turns into soil (fastest where soil is thin)"),
    )
    PARAMS = (
        ProcessParam("soil_diffusivity", "Ds", "Soil Diffusivity D (m²/yr)", 0.01, max=10.0,
                     description="Creep diffusivity where soil is thick: flux = -D S (1 - exp(-H / H*)). "
                                 "Sub-steps are added automatically to keep the explicit solver stable",
                     field=FieldInfo(
                         "Ds", "Soil Diffusivity", "m²/yr", "Soil diffusivity D (m²/yr)", "Soil Diffusivity D",
                         ((0.0, (0.10, 0.06, 0.02)), (0.35, (0.40, 0.25, 0.10)), (0.7, (0.70, 0.55, 0.30)),
                          (1.0, (0.95, 0.90, 0.70))))),
        ProcessParam("soil_transport_decay_depth", "H_star", "Transport Decay Depth H* (m)", 1.0,
                     min=0.001, max=100.0,
                     description="Soil depth over which creep approaches its full rate"),
        ProcessParam("soil_production_maximum_rate", "P0", "Max Soil Production (mm/yr)", 0.5, si=1.0e-3,
                     min=1.0e-6, max=100.0,
                     description="Rate bedrock turns into soil where the soil is thin (bare bedrock)"),
        ProcessParam("soil_production_decay_depth", "H0", "Production Decay Depth (m)", 0.5,
                     min=0.001, max=100.0,
                     description="Soil production = max rate x exp(-soil depth / this depth)"),
    )

    def __init__(self, grid, params, *, node_values):
        super().__init__(grid, params, node_values=node_values)
        v = self.values
        self.weatherer = ExponentialWeatherer(
            grid, soil_production_maximum_rate=v["soil_production_maximum_rate"],
            soil_production_decay_depth=v["soil_production_decay_depth"])
        self.weatherer.run_one_step()
        d = v["soil_diffusivity"]
        if isinstance(d, np.ndarray):  # per node -> per link: the larger value of the link's two nodes
            d_link = np.maximum(d[grid.node_at_link_head], d[grid.node_at_link_tail])
        else:
            d_link = d
        hstar = v["soil_transport_decay_depth"]
        self.diffuser = DepthDependentDiffuser(
            grid, soil_transport_velocity=d_link / hstar, soil_transport_decay_depth=hstar)
        self._d = d

    def run_one_step(self, dt):
        n, sub = _stable_substeps(self.grid, self._d, dt)
        for _ in range(n):
            self.weatherer.run_one_step()
            self.diffuser.run_one_step(sub)
