"""User parameters: one table that drives the modifier UI, units and conversion.

Every input on the "LEMlab Model" modifier is defined once in ``SPEC``.
The node group interface is built from it (node_groups.py), values are read
back from the modifier with it, and it converts UI units to the SI/years
units used inside the model (``si`` factor).

Parameters come from two places:
* the common table below (grid, boundaries, time, uplift, field switches), and
* every registered process (ll_core/processes.py): its PARAMS become inputs in
  a panel of their own, and a parameter declared with a FieldInfo becomes a
  spatial field (Use switch, preview map, Color By mode, colour bar, EXR layer).

To add a common parameter: add a ``Param`` here, use its key in
``to_model_params``, and bump ``SPEC_VERSION`` so the node group rebuilds.
To add physics: register a process. Node groups notice new inputs and fields
(SPEC_STAMP / FIELDS_SIG) and rebuild themselves, keeping modifier values.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .ll_core.models import LandscapeModel, hex_grid_params, raster_grid_params
from .ll_core.processes import LAYERS, NONE, PROCESSES, ROLES, check_compatible, processes_for
from .palettes import linear_stops

SPEC_VERSION = 11
MAX_NODES = 250_000  # performance cap: rows * columns
MAX_FRAMES = 5_000


@dataclass(frozen=True)
class Param:
    key: str
    name: str  # socket label shown in the modifier, includes units
    kind: str  # "FLOAT", "INT", "BOOL" or "MENU"
    default: float | str
    min: float
    max: float
    panel: str
    description: str
    si: float = 1.0  # multiply the UI value by this to get model (SI, years) units
    items: tuple = ()  # MENU only: (name, description) pairs
    process: str = ""  # Process.KEY this parameter belongs to ("" = always used)
    used_by: tuple = ()  # common parameter used only when one of these processes is selected
    model_key: str = ""  # process parameters: landlab keyword


GRID = "Grid & Initial Terrain"
BND = "Boundaries"
TIME = "Time"
TECT = "Tectonics"
PROC = "Processes"
FIELDS = "Spatial Fields"


def process_panel(cls) -> str:
    return f"{cls.ROLE.title()}: {cls.LABEL}"


PANELS = (GRID, BND, TIME, TECT, PROC) + tuple(process_panel(c) for c in PROCESSES.values()) + (FIELDS,)



_EDGE_HELP = (
    "Open: a fixed-elevation outlet (base level) where water and sediment leave the grid. "
    "Closed: nothing crosses this edge. At least one edge must be open"
)

GRID_TYPES = (
    ("Raster", "Square grid: each node has 8 neighbours (D8 flow routing)"),
    ("Hex", "Hexagonal grid: each node has 6 equidistant neighbours (steepest-descent routing). "
            "Fewer directional artefacts in channel paths"),
)

COMMON_SPEC: tuple[Param, ...] = (
    # Grid & initial terrain
    Param("grid_type", "Grid Type", "MENU", "Raster", 0, 0, GRID,
          "Raster (square) or Hex (hexagonal) grid of nodes", items=GRID_TYPES),
    Param("rows", "Rows (nodes)", "INT", 100, 3, 500, GRID,
          f"Grid nodes in the north-south direction. Rows x Columns is capped at {MAX_NODES:,}. "
          "Hex: rows are 0.866 x spacing apart"),
    Param("cols", "Columns (nodes)", "INT", 100, 3, 500, GRID,
          "Grid nodes in the east-west direction. Hex: alternate rows are shifted east by half a spacing"),
    Param("dx", "Node Spacing (m)", "FLOAT", 30.0, 1.0, 1000.0, GRID,
          "Distance between neighbouring nodes. Raster domain = (nodes - 1) x spacing; "
          "hex domain height = (rows - 1) x 0.866 x spacing"),
    Param("seed", "Random Seed", "INT", 42, 0, 2_147_483_647, GRID,
          "Seed for the initial roughness. Same seed + same parameters = identical run"),
    Param("noise", "Initial Roughness (m)", "FLOAT", 0.5, 0.0, 100.0, GRID,
          "Amplitude of uniform random noise added to the starting surface"),
    Param("ramp", "Initial Slope (m/m)", "FLOAT", 0.001, 0.0, 1.0, GRID,
          "Starting surface rises northward at this gradient; sets the initial drainage direction"),
    Param("soil_depth", "Initial Soil Depth (m)", "FLOAT", 0.5, 0.0, 100.0, GRID,
          "Starting soil / sediment cover over bedrock everywhere. Used only by processes that track "
          "bedrock and soil separately",
          used_by=tuple(c.KEY for c in PROCESSES.values() if c.GROUND == LAYERS)),
    # Boundaries (physics): which grid edges are open outlets
    Param("open_north", "North Edge Open", "BOOL", False, 0, 1, BND, _EDGE_HELP),
    Param("open_east", "East Edge Open", "BOOL", False, 0, 1, BND, _EDGE_HELP),
    Param("open_south", "South Edge Open", "BOOL", True, 0, 1, BND, _EDGE_HELP),
    Param("open_west", "West Edge Open", "BOOL", False, 0, 1, BND, _EDGE_HELP),
    # Time
    Param("duration", "Duration (yr)", "FLOAT", 1.0e6, 1.0, 1.0e9, TIME,
          "Total model time to simulate"),
    Param("dt", "Time Step (yr)", "FLOAT", 1000.0, 1.0, 1.0e6, TIME,
          "Model time step. Smaller is more accurate and slower"),
    Param("frame_interval", "Years per Frame (yr)", "FLOAT", 10000.0, 1.0, 1.0e8, TIME,
          "Model time between animation frames. Rounded to a whole number of time steps"),
    # Tectonics
    Param("uplift", "Uplift Rate U (mm/yr)", "FLOAT", 1.0, 0.0, 100.0, TECT,
          "Uniform rock uplift rate of interior nodes", si=1.0e-3),
    # Spatial fields
    Param("use_uplift_field", "Use Uplift Field", "BOOL", True, 0, 1, FIELDS,
          "Multiply Uplift Rate U by the point attribute 'll_uplift_factor' where it exists "
          "(written by an 'LL Noise Field' modifier above this one, your own Geometry Nodes, "
          "or a painted vertex group of that name). Off = uniform U"),
)


def _role_menu(role: str) -> Param:
    items = tuple((c.LABEL, c.DESCRIPTION) for c in processes_for(role))
    items += ((NONE, f"No {role} process"),)
    return Param(f"{role}_process", f"{role.title()} Process", "MENU", items[0][0], 0, 0, PROC,
                 f"Which {role} process runs each time step", items=items)


def _strip_units(label: str) -> str:
    return label.rsplit(" (", 1)[0]


def _process_params() -> tuple[Param, ...]:
    out = []
    for cls in PROCESSES.values():
        for p in cls.PARAMS:
            out.append(Param(p.ui_key, p.label, p.kind, p.default, p.min, p.max, process_panel(cls),
                             p.description, si=p.si, process=cls.KEY, model_key=p.key))
    return tuple(out)


def _field_switches() -> tuple[Param, ...]:
    out = []
    for cls in PROCESSES.values():
        for p in cls.PARAMS:
            f = p.field
            if f is None:
                continue
            out.append(Param(
                f"use_{f.key}_field", f"Use {f.label} Field", "BOOL", True, 0, 1, FIELDS,
                f"Multiply {_strip_units(p.label)} by the point attribute 'll_{f.key}_factor' where it "
                f"exists (field modifiers above this one, your own Geometry Nodes, or a painted vertex "
                f"group of that name). Off = uniform value. Only used with {cls.LABEL}. {f.use_note}".strip()))
    return tuple(out)


SPEC: tuple[Param, ...] = (
    COMMON_SPEC[:-1]  # everything before the uplift switch
    + tuple(_role_menu(r) for r in ROLES)
    + _process_params()
    + COMMON_SPEC[-1:]  # Use Uplift Field
    + _field_switches()
)
for _attr in ("key", "name"):
    _seen = [getattr(p, _attr) for p in SPEC]
    _dups = sorted({x for x in _seen if _seen.count(x) > 1})
    if _dups:
        raise ValueError(f"LEMlab: duplicate parameter {_attr}(s) {_dups}; process ui_key and label must be unique")
BY_KEY = {p.key: p for p in SPEC}
PROCESS_BY_LABEL = {c.LABEL: c for c in PROCESSES.values()}


# ---------------------------------------------------------------- spatial fields
@dataclass(frozen=True)
class Field:
    """A model parameter that may vary per node.

    value (UI units) = base parameter (UI units) × factor attribute.
    The value is multiplied by ``si`` and placed at ``param_path`` in the
    model params (a number, or {"_filepath": <npy>} for a spatial map).
    """
    key: str  # short id, also used in object properties: ll_<key>_stats
    label: str  # "Uplift"
    base: str  # SPEC key of the scalar parameter it multiplies
    use: str  # SPEC key of the on/off switch
    factor_attr: str  # written by field modifiers / painting (×, missing = 1)
    value_attr: str  # written by "LEMlab Model": base × factor, UI units
    norm_attr: str  # value rescaled to 0..1, for preview colours
    units: str
    title: str  # colour-bar title
    color_mode: str  # "Color By" item on LL Terrain
    param_path: tuple  # where the SI value goes in the model params
    file: str  # input file name in <cache>/inputs/
    colormap: str  # shader group name
    colors: tuple  # default colormap key colours (position, rgb)
    process: str = ""  # Process.KEY the field belongs to ("" = always active, e.g. uplift)
    role: str = ""


FIELDS_SPEC: tuple[Field, ...] = (
    Field("uplift", "Uplift", "uplift", "use_uplift_field", "ll_uplift_factor", "ll_uplift_rate",
          "ll_uplift_norm", "mm/yr", "Uplift rate (mm/yr)", "Uplift Rate",
          ("model", "parameters", "uplift_rate"), "uplift_rate.npy", "LL Uplift Colormap",
          ((0.0, (0.001, 0.000, 0.014)), (0.2, (0.258, 0.039, 0.406)), (0.4, (0.578, 0.148, 0.404)),
           (0.6, (0.865, 0.317, 0.226)), (0.8, (0.988, 0.645, 0.040)), (1.0, (0.988, 0.998, 0.645)))),
)


def _process_fields() -> tuple[Field, ...]:
    out = []
    for cls in PROCESSES.values():
        for p in cls.PARAMS:
            f = p.field
            if f is None:
                continue
            out.append(Field(
                f.key, f.label, p.ui_key, f"use_{f.key}_field", f"ll_{f.key}_factor",
                f.value_attr or f"ll_{f.key}_value", f"ll_{f.key}_norm", f.units, f.title, f.color_mode,
                ("model", "processes", cls.ROLE, p.key), f"{p.key}.npy",
                f.colormap or f"LL {f.label} Colormap", f.colors, process=cls.KEY, role=cls.ROLE))
    return tuple(out)


FIELDS_SPEC = FIELDS_SPEC + _process_fields()
FIELD_BY_KEY = {f.key: f for f in FIELDS_SPEC}


# ---------------------------------------------------------------- model outputs
@dataclass(frozen=True)
class Output:
    """A cached model output that can colour the terrain (Color By).

    Has the same display attributes as ``Field`` (key, label, units, title,
    color_mode, norm_attr, colormap, colors), so materials, colour bars and
    presets treat both alike. ``norm_attr`` is written per frame by
    outputs.py, scaled to the whole run's range.
    """
    key: str
    label: str
    units: str
    title: str
    color_mode: str
    norm_attr: str
    colormap: str
    colors: tuple
    field: str  # cached grid field
    scale: float
    mapping: str
    clip: tuple
    fixed: tuple | None
    description: str
    processes: tuple = ()  # Process KEYs that produce it ("" tuple = every model)


def _output(info, processes=()) -> Output:
    title = f"{info.label} ({info.units})" if info.units not in ("", "-") else info.label
    if info.mapping == "log":
        title += ", log scale"
    return Output(info.key, info.label, info.units, title, info.label, f"ll_{info.key}_norm",
                  f"LL {info.label} Colormap", linear_stops(info.palette, info.reverse), info.field,
                  info.scale, info.mapping, tuple(info.clip), info.fixed, info.description, tuple(processes))


def _outputs() -> tuple[Output, ...]:
    out = {o.key: _output(o) for o in LandscapeModel.BASE_OUTPUTS}
    makers: dict[str, list] = {}
    infos = {}
    for cls in PROCESSES.values():
        for o in cls.OUTPUTS:
            if o.key in out:
                raise ValueError(f"LEMlab: output key {o.key!r} is already a base output")
            prev = infos.setdefault(o.key, o)
            if prev != o:
                raise ValueError(f"LEMlab: output {o.key!r} is declared differently by two processes")
            makers.setdefault(o.key, []).append(cls.KEY)
    for k, o in infos.items():
        out[k] = _output(o, makers[k])
    return tuple(out.values())


OUTPUTS_SPEC: tuple[Output, ...] = _outputs()
OUTPUT_BY_KEY = {o.key: o for o in OUTPUTS_SPEC}

#: Everything Color By can show besides elevation: input maps, then outputs.
#: Index in this tuple + 1 = the colour-mode number stored by LL Terrain.
DISPLAYS = FIELDS_SPEC + OUTPUTS_SPEC
DISPLAY_BY_MODE = {d.color_mode: d for d in DISPLAYS}
MODE_INDEX = {"Elevation": 0, **{d.color_mode: k for k, d in enumerate(DISPLAYS, start=1)}}
for _attr in ("key", "color_mode", "label", "norm_attr"):
    _seen = [getattr(d, _attr) for d in DISPLAYS]
    _dups = sorted({x for x in _seen if _seen.count(x) > 1})
    if _dups:
        raise ValueError(f"LEMlab: duplicate display {_attr}(s) {_dups} between fields and outputs")


def is_output(d) -> bool:
    return isinstance(d, Output)


def output_active(o: Output, v: dict) -> bool:
    """True if the selected processes produce output ``o``."""
    if not o.processes:
        return True
    return any(active_process(v, PROCESSES[k].ROLE) is PROCESSES[k] for k in o.processes)


def _sig(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:8]


#: Changes whenever the registry adds/removes inputs or fields, so node groups
#: built from them rebuild themselves (modifier values are kept by name).
SPEC_STAMP = f"{SPEC_VERSION}:" + _sig(*((q.name, q.kind, q.items, q.panel) for q in SPEC))
FIELDS_SIG = _sig(*((f.key, f.color_mode, f.factor_attr, f.value_attr) for f in FIELDS_SPEC),
                  *((o.key, o.color_mode, o.norm_attr) for o in OUTPUTS_SPEC))

# Backwards-compatible names (v0.6)
UPLIFT_FACTOR_ATTR = FIELD_BY_KEY["uplift"].factor_attr
UPLIFT_RATE_ATTR = FIELD_BY_KEY["uplift"].value_attr


def set_param(params: dict, path: tuple, value) -> None:
    d = params
    for k in path[:-1]:
        d = d[k]
    d[path[-1]] = value


def get_param(params: dict, path: tuple):
    d = params
    for k in path:
        d = d[k]
    return d


def _modifier_input(mod, identifier):
    """Value of a Geometry Nodes modifier input, or None if not found.

    Blender 5.x: mod.properties.inputs.<identifier>.value
    Blender 4.x: mod[identifier] (ID property)
    """
    props = getattr(mod, "properties", None)
    if props is not None and hasattr(props, "inputs"):
        sock = getattr(props.inputs, identifier, None)
        if sock is not None and hasattr(sock, "value"):
            return sock.value
    try:
        v = mod[identifier]
    except (KeyError, TypeError):
        return None
    items = _menu_items(mod, identifier)
    if items and isinstance(v, int) and not isinstance(v, bool):  # 4.x menu: stored as the item's number
        return next((name for name, num in items if num == v), v)
    return v


def _menu_items(mod, identifier) -> list[tuple[str, int]]:
    """Blender 4.x: (name, number) of a menu input's items, from its ID-property UI data."""
    try:
        data = mod.id_properties_ui(identifier).as_dict()
    except (TypeError, KeyError, AttributeError):
        return []
    return [(it[0], it[-1]) for it in data.get("items") or ()]


def set_modifier_input(mod, identifier, value) -> None:
    """Set a Geometry Nodes modifier input (Blender 5.x API, 4.x fallback)."""
    props = getattr(mod, "properties", None)
    sock = getattr(props.inputs, identifier, None) if props is not None and hasattr(props, "inputs") else None
    if sock is not None and hasattr(sock, "value"):
        sock.value = value
        return
    if isinstance(value, str):
        items = _menu_items(mod, identifier)
        if items:  # 4.x menu: store the item's number
            num = next((n for name, n in items if name == value), None)
            if num is None:
                raise TypeError(f"menu item {value!r} not found in {[name for name, _ in items]}")
            value = num
    mod[identifier] = value


def input_sockets(node_group) -> list:
    """Non-geometry input sockets of a group, in interface order."""
    return [
        item
        for item in node_group.interface.items_tree
        if getattr(item, "item_type", "") == "SOCKET"
        and item.in_out == "INPUT"
        and item.socket_type != "NodeSocketGeometry"
    ]


def values_from_modifier(mod) -> dict:
    """Read UI values (UI units) from a 'LEMlab Model' modifier, keyed by Param.key."""
    sockets = {
        item.name: item
        for item in mod.node_group.interface.items_tree
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT"
    }
    values = {}
    for p in SPEC:
        item = sockets.get(p.name)
        v = _modifier_input(mod, item.identifier) if item is not None else None
        if v is None:
            v = p.default
        # Node sockets store 32-bit floats (0.02 comes back as 0.0199999996).
        # Round to float32's ~7 significant digits so configs read cleanly and
        # typed values are reproduced exactly.
        if p.kind == "MENU":
            values[p.key] = coerce(p, str(v))
        elif p.kind == "BOOL":
            values[p.key] = bool(v)
        elif p.kind == "INT":
            values[p.key] = int(v)
        else:
            values[p.key] = float(f"{float(v):.7g}")
    return values


def coerce(p: Param, v):
    """Convert a stored value to the Python type of ``p``'s socket."""
    if p.kind == "MENU":
        names = [n for n, _ in p.items]
        return v if v in names else p.default
    if p.kind == "BOOL":
        return bool(v)
    return int(v) if p.kind == "INT" else float(v)


def active_process(v: dict, role: str):
    """Process class selected for ``role`` (None if switched off)."""
    return PROCESS_BY_LABEL.get(v.get(f"{role}_process", NONE))


def is_active(p: Param, v: dict) -> bool:
    if p.used_by:
        return any(active_process(v, PROCESSES[k].ROLE) is PROCESSES[k] for k in p.used_by)
    if not p.process:
        return True
    cls = PROCESSES[p.process]
    return active_process(v, cls.ROLE) is cls


def active_fields(v: dict) -> tuple[Field, ...]:
    """Spatial fields the selected processes use (uplift always)."""
    return tuple(f for f in FIELDS_SPEC
                 if not f.process or active_process(v, f.role) is PROCESSES[f.process])


def active_values(v: dict) -> dict:
    """Values that affect a run: parameters of unselected processes (and their
    field switches) are dropped, so changing them does not mark a run out of date."""
    inactive_switches = {f.use for f in FIELDS_SPEC if f not in active_fields(v)}
    return {k: x for k, x in v.items()
            if k in BY_KEY and is_active(BY_KEY[k], v) and k not in inactive_switches}


def compat_problem(v: dict) -> str | None:
    """Short description of an impossible process pairing (None if fine)."""
    classes = [active_process(v, r) for r in ROLES]
    try:
        check_compatible(classes)
        return None
    except ValueError:
        layered = next(c for c in classes if c is not None and c.GROUND == LAYERS)
        other = next(c for c in classes if c is not None and c.GROUND != LAYERS)
        alts = [c.LABEL for c in processes_for(other.ROLE) if c.GROUND == LAYERS] + [NONE]
        return f"{layered.LABEL} needs {other.ROLE} process {' or '.join(alts)}"


def open_edges(v: dict) -> list[str]:
    return [e for e in ("north", "east", "south", "west") if v.get(f"open_{e}")]


def values_hash(values: dict) -> str:
    return hashlib.sha1(json.dumps(values, sort_keys=True).encode()).hexdigest()[:12]


def to_model_params(v: dict, cache_dir: str | None) -> tuple[dict, list[str]]:
    """Convert UI values to LandscapeModel params. Returns (params, warnings).

    Raises ValueError for values that cannot run.
    """
    warnings: list[str] = []
    si = {k: v[k] * BY_KEY[k].si for k in v if BY_KEY[k].kind in ("FLOAT", "INT")}

    edges = open_edges(v)
    if not edges:
        raise ValueError("At least one edge must be open (Boundaries panel): water needs an outlet")

    nodes = v["rows"] * v["cols"]
    if nodes > MAX_NODES:
        raise ValueError(f"Grid has {nodes:,} nodes; the limit is {MAX_NODES:,}")

    dt = si["dt"]
    steps = max(1, round(si["frame_interval"] / dt))
    interval = steps * dt
    if abs(interval - si["frame_interval"]) > 1e-9 * interval:
        warnings.append(f"Years per Frame rounded to {interval:g} yr ({steps} time steps)")
    if si["duration"] < interval:
        raise ValueError("Duration is shorter than one frame interval")
    n_frames = int(si["duration"] // interval) + 1
    if n_frames > MAX_FRAMES:
        raise ValueError(f"{n_frames:,} frames requested; the limit is {MAX_FRAMES:,}")
    last = (n_frames - 1) * interval
    if last < si["duration"]:
        warnings.append(f"Duration is not a multiple of the frame interval; last frame at {last:g} yr")

    hexagonal = v.get("grid_type", "Raster") == "Hex"
    model = {
        "initial": {"seed": v["seed"], "noise_amplitude": si["noise"], "ramp_gradient": si["ramp"]},
        "parameters": {"uplift_rate": si["uplift"]},
        "flow_routing": {"flow_director": "Steepest" if hexagonal else "D8"},
        "processes": {},
    }
    for role in ROLES:
        cls = active_process(v, role)
        if cls is None:
            model["processes"][role] = {"type": NONE}
            continue
        proc = {"type": cls.KEY}
        for p in SPEC:
            if p.process == cls.KEY:
                proc[p.model_key] = si[p.key] if p.kind in ("FLOAT", "INT") else v[p.key]
        model["processes"][role] = proc
    check_compatible([active_process(v, r) for r in ROLES])  # clear message before building anything
    if any(c is not None and c.GROUND == LAYERS for c in (active_process(v, r) for r in ROLES)):
        model["initial"]["soil_depth"] = si["soil_depth"]
    if all(active_process(v, r) is None for r in ROLES):
        warnings.append("No fluvial or hillslope process selected: only uplift will run")
    if hexagonal:
        grid = hex_grid_params(v["rows"], v["cols"], si["dx"])
        model["boundaries"] = {"open_edges": edges}  # applied by the model (raster: by create_grid)
    else:
        grid = raster_grid_params(v["rows"], v["cols"], si["dx"], open_edges=edges)

    params = {
        "grid": grid,
        "clock": {"start": 0.0, "stop": float(si["duration"]), "step": float(dt)},
        "model": model,
        "output": {"cache_dir": cache_dir},
        "events": {"export": {"interval": float(interval)}},
    }
    return params, warnings
