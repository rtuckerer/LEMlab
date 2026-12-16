"""Model outputs as colour maps: run-wide ranges and per-frame 0..1 attributes.

For every output in ``params.OUTPUTS_SPEC`` that the frame cache holds:

* its range covers the whole run (all frames written so far), so a colour
  means the same value in every frame, as for elevation. Per frame, the
  clip percentiles of core-node values are taken (in UI units, after the log
  transform for log outputs); the run range is the lowest low and highest
  high over frames. Diverging outputs are made symmetric around 0.
* the frame on screen gets the attribute ``ll_<key>_norm`` = value mapped
  into that range (0..1, clipped), which the terrain material and the colour
  bar colour through the output's colormap group.

Ranges are stored on the object as ``ll_out_ranges`` (JSON: key -> [lo, hi]
in UI units; for log outputs the actual values, not their logs).
Per-frame statistics are kept in memory and extended as frames arrive.
"""

from __future__ import annotations

import json

import numpy as np

from . import params as P

# cache path -> {"frames": n, "stats": {key: [(lo, hi) or None per frame]}}
_STATS: dict[str, dict] = {}


def forget(path: str | None = None) -> None:
    if path is None:
        _STATS.clear()
    else:
        _STATS.pop(path, None)


def _transform(o, values: np.ndarray) -> np.ndarray:
    v = values.astype(np.float64) * o.scale
    if o.mapping == "log":
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(v > 0, np.log10(np.where(v > 0, v, 1.0)), np.nan)
    return v


def _frame_stat(o, values: np.ndarray, core: np.ndarray):
    t = _transform(o, values[core] if core is not None else values)
    t = t[np.isfinite(t)]
    if t.size == 0:
        return None
    lo, hi = np.percentile(t, o.clip)
    return float(lo), float(hi)


def present(ob) -> list:
    """Outputs whose field is in this object's frame cache."""
    cached = set(ob.get("ll_cached_fields") or ())
    return [o for o in P.OUTPUTS_SPEC if o.field in cached]


def ranges(ob) -> dict[str, list[float]]:
    raw = ob.get("ll_out_ranges")
    try:
        return json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}


def update(ob, reader, path: str, core: np.ndarray | None) -> dict[str, list[float]]:
    """Extend per-frame statistics to all frames written; store run ranges on ``ob``."""
    fields = list(reader.fields)
    if list(ob.get("ll_cached_fields") or ()) != fields:
        ob["ll_cached_fields"] = fields
    outs = [o for o in P.OUTPUTS_SPEC if o.field in fields]
    entry = _STATS.get(path)
    if entry is None or entry["frames"] > reader.frames_written:
        entry = _STATS[path] = {"frames": 0, "stats": {o.key: [] for o in outs}}
    for i in range(entry["frames"], reader.frames_written):
        for o in outs:
            entry["stats"].setdefault(o.key, []).append(_frame_stat(o, reader.read(o.field, i), core))
    entry["frames"] = reader.frames_written

    out = {}
    for o in outs:
        if o.fixed is not None:
            out[o.key] = [float(o.fixed[0]), float(o.fixed[1])]
            continue
        st = [s for s in entry["stats"].get(o.key, []) if s is not None]
        if not st:
            continue
        lo, hi = min(s[0] for s in st), max(s[1] for s in st)
        if o.mapping == "diverging":
            m = max(abs(lo), abs(hi))
            lo, hi = -m, m
        if o.mapping == "log":
            lo, hi = 10.0 ** lo, 10.0 ** hi
        out[o.key] = [lo, hi]
    text = json.dumps(out, sort_keys=True)
    if ob.get("ll_out_ranges") != text:
        ob["ll_out_ranges"] = text
    return out


def normalise(o, values: np.ndarray, rng) -> np.ndarray:
    """Map values into 0..1 over ``rng`` (UI units) as the colour scale does."""
    lo, hi = rng
    if o.mapping == "log":
        lo, hi = np.log10(lo), np.log10(hi)
    t = _transform(o, values)
    if hi <= lo:
        n = np.full(t.shape, 0.5)
    else:
        n = (t - lo) / (hi - lo)
    n = np.where(np.isfinite(n), n, 0.0)  # log of <= 0 -> lowest colour
    return np.clip(n, 0.0, 1.0).astype(np.float32)


def frame_attributes(reader, index: int, run_ranges: dict) -> dict[str, np.ndarray]:
    """{ll_<key>_norm: array} for every ranged output at cache frame ``index``."""
    out = {}
    for o in P.OUTPUTS_SPEC:
        rng = run_ranges.get(o.key)
        if rng is None or o.field not in reader.fields:
            continue
        out[o.norm_attr] = normalise(o, reader.read(o.field, index), rng)
    return out


# ---------------------------------------------------------------- legend ticks
def ticks(o, rng, n: int) -> list[tuple[float, str]]:
    """(value, label) pairs for the colour bar, in UI units."""
    from .legend import fmt_tick, nice_ticks
    lo, hi = rng
    if hi <= lo:
        return [(lo, f"{lo:g}")]
    if o.mapping == "log":
        k0, k1 = int(np.ceil(np.log10(lo) - 1e-9)), int(np.floor(np.log10(hi) + 1e-9))
        ks = list(range(k0, k1 + 1))
        if len(ks) > n + 1:  # thin out decades
            step = int(np.ceil(len(ks) / n))
            ks = ks[::step]
        if not ks:
            return [(lo, f"{lo:.2g}"), (hi, f"{hi:.2g}")]
        return [(10.0 ** k, _decade(k)) for k in ks]
    vals = nice_ticks(lo, hi, n)
    step = vals[1] - vals[0] if len(vals) > 1 else 1.0
    if o.mapping == "diverging" and 0.0 not in vals and lo < 0 < hi:
        vals = sorted(set(vals) | {0.0})
    return [(v, fmt_tick(v, step)) for v in vals]


def _decade(k: int) -> str:
    if -3 <= k <= 4:
        return f"{10.0 ** k:g}"
    return f"1e{k}"


def position(o, value: float, rng) -> float:
    """0..1 position of ``value`` along the colour bar."""
    lo, hi = rng
    if o.mapping == "log":
        lo, hi, value = np.log10(lo), np.log10(hi), np.log10(max(value, 1e-300))
    return 0.5 if hi <= lo else float((value - lo) / (hi - lo))
