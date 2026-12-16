"""Landlab grid <-> Blender mesh. The data contract.

Landlab node i      -> vertex i     (row-major from the lower-left corner)
Landlab patch j     -> face j       (grid.nodes_at_patch, counter-clockwise, normals +Z;
                                     quads on a raster, triangles on a hex grid)
node field "name"   -> POINT attribute "name" (float32, SI units)
status_at_node      -> POINT int attribute "ll_node_status" (0 core, 1 open, 4 closed)
perimeter sides     -> POINT bool attributes "ll_edge_north/east/south/west" (walls)

Vertex XY are centred on the origin, Z = 0 (the "LL Terrain" group adds
height). The real lower-left/centre offset is stored in
object["ll_origin_xy_m"]. Object scale 0.001 means 1 Blender unit = 1 km;
attributes stay in metres.
"""

from __future__ import annotations

import bpy
import numpy as np

from .ll_core.grids import edge_masks

DISPLAY_SCALE = 0.001


def grid_to_mesh(ob: bpy.types.Object, grid) -> None:
    """Make ``ob``.s mesh match a landlab grid (rebuilt only if the grid changed)."""
    n = grid.number_of_nodes
    cx, cy = float(grid.x_of_node.mean()), float(grid.y_of_node.mean())
    co = np.zeros((n, 3), dtype=np.float32)
    co[:, 0] = grid.x_of_node - cx
    co[:, 1] = grid.y_of_node - cy
    faces = np.asarray(grid.nodes_at_patch, dtype=np.int32)
    nf, nv = faces.shape

    me = ob.data
    if _same_topology(me, co, faces):
        # Same grid as before: keep the mesh, so painted vertex groups and
        # user attributes (e.g. a painted ll_uplift_factor) survive a re-run.
        _refresh_grid_attributes(ob, grid, cx, cy)
        return
    me.clear_geometry()
    me.vertices.add(n)
    me.vertices.foreach_set("co", co.ravel())
    me.loops.add(nf * nv)
    me.loops.foreach_set("vertex_index", faces.ravel())
    me.polygons.add(nf)
    me.polygons.foreach_set("loop_start", np.arange(0, nf * nv, nv, dtype=np.int32))
    me.update()
    me.validate()

    _refresh_grid_attributes(ob, grid, cx, cy)


def _same_topology(me, co, faces) -> bool:
    """True if ``me`` already has exactly these vertices (x, y) and faces."""
    if len(me.vertices) != len(co) or len(me.polygons) != len(faces):
        return False
    cur = np.empty(len(co) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", cur)
    if not np.allclose(cur.reshape(-1, 3)[:, :2], co[:, :2], atol=1e-3):
        return False
    loops = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", loops)
    return loops.size == faces.size and np.array_equal(loops, faces.ravel())


def _refresh_grid_attributes(ob, grid, cx, cy) -> None:
    me = ob.data
    write_attributes(me, {"ll_node_status": np.asarray(grid.status_at_node, dtype=np.int32)})
    write_attributes(me, {f"ll_edge_{side}": mask for side, mask in edge_masks(grid).items()})
    me.update()
    ob["ll_grid_type"] = type(grid).__name__
    ob.scale = (DISPLAY_SCALE,) * 3
    ob["ll_origin_xy_m"] = [cx, cy]
    ob["ll_display_scale"] = DISPLAY_SCALE


def write_attributes(me: bpy.types.Mesh, values: dict) -> None:
    """Write per-vertex arrays as POINT attributes, creating them if needed."""
    for name, arr in values.items():
        a = np.asarray(arr)
        if a.dtype == bool:
            dtype = "BOOLEAN"
        elif np.issubdtype(a.dtype, np.integer):
            dtype, a = "INT", a.astype(np.int32, copy=False)
        else:
            dtype, a = "FLOAT", a.astype(np.float32, copy=False)
        attr = me.attributes.get(name)
        if attr is not None and (attr.domain != "POINT" or attr.data_type != dtype):
            me.attributes.remove(attr)
            attr = None
        if attr is None:
            attr = me.attributes.new(name, dtype, "POINT")
        attr.data.foreach_set("value", a)
