"""River networks from cached flow routing, as smooth Bézier curves.

Everything here is plain numpy (no bpy, no live landlab grid), so a network
can be rebuilt instantly from any cached frame when the user changes the
threshold or the smoothing, without re-running the model.

Pipeline
--------
1. Channel mask      drainage_area >= threshold on core nodes, plus the
                     boundary/outlet node each channel drains into.
2. Segments          split the D8 receiver tree at channel heads and
                     confluences: one polyline per link, upstream -> downstream.
                     A segment ending at a confluence shares that node with
                     the segment that starts there, so the network is connected.
3. Strahler order    per node, then per segment (order of its first node).
4. Pruning           drop source segments shorter than ``min_source_length``,
                     then re-segment (pruned confluences merge their links).
5. Smoothing         per segment, endpoints fixed (keeps the network joined):
                       a. Laplacian smoothing  -- removes D8 stair-steps
                       b. Douglas-Peucker      -- removes points within a tolerance
                       c. Bézier handles       -- Catmull-Rom tangents x tension

Units: metres for positions/lengths, m^2 for areas.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

CORE = 0


@dataclass
class RiverSettings:
    threshold_area: float = 2.0e5  # m^2: minimum drainage area of a channel
    min_source_length: float = 0.0  # m: prune shorter first-order source segments
    min_order: int = 1  # hide segments below this Strahler order
    smooth_iterations: int = 3  # Laplacian passes
    smooth_strength: float = 0.5  # 0..1 per pass
    simplify_tolerance: float = 0.0  # m: Douglas-Peucker tolerance (0 = keep all points)
    tension: float = 1.0  # 0 = straight segments, 1 = Catmull-Rom, >1 = rounder


@dataclass
class Segment:
    nodes: np.ndarray  # node ids, upstream -> downstream
    order: int  # Strahler order


@dataclass
class BezierSpline:
    points: np.ndarray  # (k, 2) control points, metres
    left: np.ndarray  # (k, 2) left handles
    right: np.ndarray  # (k, 2) right handles
    area: np.ndarray  # (k,) drainage area at each control point, m^2
    order: int


@dataclass
class Network:
    segments: list[Segment] = field(default_factory=list)
    order_at_node: np.ndarray | None = None

    @property
    def n_channel_nodes(self) -> int:
        return len({int(n) for s in self.segments for n in s.nodes})


# ---------------------------------------------------------------- extraction
def channel_mask(area: np.ndarray, status: np.ndarray, threshold_area: float) -> np.ndarray:
    return (np.asarray(status) == CORE) & (np.asarray(area) >= threshold_area)


def _segments(receiver: np.ndarray, mask: np.ndarray) -> list[np.ndarray]:
    """Split the channel tree into links (heads/confluences -> next confluence/outlet)."""
    n = receiver.size
    idx = np.arange(n)
    flows = mask & (receiver != idx)
    donors = np.bincount(receiver[flows], minlength=n)  # channel donors per node
    heads = np.flatnonzero(mask & (donors == 0))
    junctions = mask & (donors >= 2)

    segs = []
    for start in np.concatenate([heads, np.flatnonzero(junctions)]):
        path = [int(start)]
        cur = int(start)
        while True:
            nxt = int(receiver[cur])
            if nxt == cur:  # outlet or pit
                break
            path.append(nxt)
            if not mask[nxt] or junctions[nxt]:  # left the channel (outlet) or reached a confluence
                break
            cur = nxt
        if len(path) >= 2:
            segs.append(np.asarray(path, dtype=np.int64))
    return segs


def strahler_order(receiver: np.ndarray, area: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Strahler order of every channel node (0 elsewhere).

    Nodes are visited in increasing drainage area, which is a valid
    upstream-to-downstream order because area strictly grows downstream.
    """
    order = np.zeros(receiver.size, dtype=np.int32)
    best = np.zeros(receiver.size, dtype=np.int32)  # highest donor order
    nbest = np.zeros(receiver.size, dtype=np.int32)  # donors with that order
    nodes = np.flatnonzero(mask)
    for u in nodes[np.argsort(area[nodes], kind="stable")]:
        o = 1 if best[u] == 0 else best[u] + (1 if nbest[u] >= 2 else 0)
        order[u] = o
        d = receiver[u]
        if d != u and mask[d]:
            if o > best[d]:
                best[d], nbest[d] = o, 1
            elif o == best[d]:
                nbest[d] += 1
    return order


def _length(nodes: np.ndarray, x: np.ndarray, y: np.ndarray) -> float:
    return float(np.hypot(np.diff(x[nodes]), np.diff(y[nodes])).sum())


def extract_network(receiver, area, status, x, y, settings: RiverSettings) -> Network:
    """Channel network as Strahler-ordered segments of node ids."""
    receiver = np.asarray(receiver).astype(np.int64)
    area = np.asarray(area, dtype=np.float64)
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    mask = channel_mask(area, status, settings.threshold_area)
    segs = _segments(receiver, mask)

    if settings.min_source_length > 0 and segs:
        n = receiver.size
        flows = mask & (receiver != np.arange(n))
        donors = np.bincount(receiver[flows], minlength=n)
        drop = np.zeros(n, dtype=bool)
        for s in segs:
            if donors[s[0]] == 0 and _length(s, x, y) < settings.min_source_length:
                drop[s[:-1]] = True  # keep the confluence/outlet node
        if drop.any():
            mask &= ~drop
            segs = _segments(receiver, mask)

    order = strahler_order(receiver, area, mask)
    out = []
    for s in segs:
        o = int(order[s[0]]) if mask[s[0]] else 1
        if o >= settings.min_order:
            out.append(Segment(nodes=s, order=o))
    return Network(segments=out, order_at_node=order)


# ---------------------------------------------------------------- smoothing
def laplacian_smooth(p: np.ndarray, iterations: int, strength: float) -> np.ndarray:
    """Move interior points toward their neighbours' midpoint; endpoints fixed."""
    p = np.array(p, dtype=np.float64)
    if len(p) < 3:
        return p
    for _ in range(max(0, int(iterations))):
        p[1:-1] += strength * (0.5 * (p[:-2] + p[2:]) - p[1:-1])
    return p


def douglas_peucker(p: np.ndarray, tolerance: float) -> np.ndarray:
    """Indices of points kept by Douglas-Peucker simplification (endpoints always kept)."""
    n = len(p)
    if tolerance <= 0 or n < 3:
        return np.arange(n)
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = p[i], p[j]
        ab = b - a
        L = np.hypot(*ab)
        seg = p[i + 1 : j] - a
        if L == 0:
            d = np.hypot(seg[:, 0], seg[:, 1])
        else:
            d = np.abs(ab[0] * seg[:, 1] - ab[1] * seg[:, 0]) / L
        k = int(np.argmax(d))
        if d[k] > tolerance:
            m = i + 1 + k
            keep[m] = True
            stack += [(i, m), (m, j)]
    return np.flatnonzero(keep)


def bezier_handles(p: np.ndarray, tension: float) -> tuple[np.ndarray, np.ndarray]:
    """Left/right handles for a smooth cubic Bézier through ``p``.

    Interior tangents are Catmull-Rom: (P[i+1] - P[i-1]) / 6 * tension.
    End tangents point along the first/last chord. tension 0 gives a
    polyline with sharp corners; 1 is the standard Catmull-Rom curve.
    """
    p = np.asarray(p, dtype=np.float64)
    t = np.zeros_like(p)
    if len(p) >= 2:
        t[0] = (p[1] - p[0]) / 3.0
        t[-1] = (p[-1] - p[-2]) / 3.0
    if len(p) >= 3:
        t[1:-1] = (p[2:] - p[:-2]) / 6.0
    t *= tension
    return p - t, p + t


def network_to_beziers(net: Network, x, y, area, settings: RiverSettings) -> list[BezierSpline]:
    x, y, area = np.asarray(x), np.asarray(y), np.asarray(area)
    out = []
    for s in net.segments:
        pts = np.column_stack([x[s.nodes], y[s.nodes]]).astype(np.float64)
        pts = laplacian_smooth(pts, settings.smooth_iterations, settings.smooth_strength)
        keep = douglas_peucker(pts, settings.simplify_tolerance)
        pts = pts[keep]
        left, right = bezier_handles(pts, settings.tension)
        out.append(BezierSpline(points=pts, left=left, right=right,
                                area=area[s.nodes][keep].astype(np.float64), order=s.order))
    return out


def build_rivers(receiver, area, status, x, y, settings: RiverSettings) -> tuple[Network, list[BezierSpline]]:
    """Convenience: extract + smooth in one call."""
    net = extract_network(receiver, area, status, x, y, settings)
    return net, network_to_beziers(net, x, y, area, settings)
