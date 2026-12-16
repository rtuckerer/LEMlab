"""Grid helpers shared by raster and hex grids.

Edges are found from the grid's *perimeter nodes* and their positions,
so the same code works for a raster (straight edges) and a rect-layout
hex grid, whose east/west edges zig-zag by half a spacing.
"""

from __future__ import annotations

import numpy as np
from landlab import NodeStatus

EDGES = ("north", "east", "south", "west")


def grid_spacing(grid) -> float:
    """Distance between neighbouring nodes (shortest link)."""
    return float(np.min(grid.length_of_link))


def edge_masks(grid) -> dict[str, np.ndarray]:
    """Boolean mask of the perimeter nodes on each side.

    Corner nodes belong to two sides. Tolerances: within 1/4 spacing of the
    top/bottom row, within 3/4 spacing of the left/right extreme (covers the
    half-spacing offset of alternate hex rows).
    """
    n = grid.number_of_nodes
    per = np.zeros(n, dtype=bool)
    per[grid.perimeter_nodes] = True
    x, y = np.asarray(grid.x_of_node), np.asarray(grid.y_of_node)
    d = grid_spacing(grid)
    return {
        "north": per & (y >= y.max() - 0.25 * d),
        "south": per & (y <= y.min() + 0.25 * d),
        "east": per & (x >= x.max() - 0.75 * d),
        "west": per & (x <= x.min() + 0.75 * d),
    }


def apply_open_edges(grid, open_edges) -> None:
    """Perimeter nodes on open sides -> fixed value (outlet); all others -> closed.

    A corner shared by an open and a closed side stays open.
    """
    open_edges = {e.lower() for e in open_edges}
    if not open_edges:
        raise ValueError("at least one grid edge must be open (an outlet)")
    if open_edges - set(EDGES):
        raise ValueError(f"unknown edge(s): {sorted(open_edges - set(EDGES))}; use {EDGES}")
    masks = edge_masks(grid)
    status = np.asarray(grid.status_at_node).copy()
    status[grid.perimeter_nodes] = NodeStatus.CLOSED
    for e in open_edges:
        status[masks[e]] = NodeStatus.FIXED_VALUE
    grid.status_at_node = status
