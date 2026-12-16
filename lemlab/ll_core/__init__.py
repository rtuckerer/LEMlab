"""ll_core: the Blender-independent half of LEMlab.

Nothing in this package imports ``bpy``. It runs the same in Blender,
a Jupyter notebook, a terminal, or on a cluster:

    from ll_core import LandscapeModel
    model = LandscapeModel.from_file("run.yaml")
    model.run()          # writes the frame cache named in output.cache_dir

Contents
--------
models.py     ToolkitModel (a landlab Model with a built-in "export" event)
              and LandscapeModel: uplift + routing + one process per role.
processes.py  The process registry (StreamPower, LinearDiffusion, ...): how to
              add a landlab component to LEMlab.
cache.py   FrameWriter / FrameReader: the on-disk frame cache that Blender plays.
grids.py   Raster/hex helpers: edge masks, open/closed edges.
rivers.py  River networks (Strahler-ordered segments) and smoothed Bézier
           curves, rebuilt from any cached frame.
"""

from .cache import FrameReader, FrameWriter, frame_times
from .models import MODELS, TOOLKIT_VERSION, FluvialHillslopeModel, LandscapeModel, ToolkitModel
from .processes import PROCESSES, ROLES, FieldInfo, OutputInfo, Process, ProcessParam, register
from .rivers import RiverSettings, build_rivers

__all__ = [
    "MODELS",
    "RiverSettings",
    "build_rivers",
    "TOOLKIT_VERSION",
    "FluvialHillslopeModel",
    "LandscapeModel",
    "PROCESSES",
    "ROLES",
    "FieldInfo",
    "OutputInfo",
    "Process",
    "ProcessParam",
    "register",
    "FrameReader",
    "FrameWriter",
    "ToolkitModel",
    "frame_times",
]
