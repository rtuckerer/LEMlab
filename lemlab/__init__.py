"""LEMlab for Blender: animated landscape-evolution simulations.

See README.md in this folder for usage and design.
"""

bl_info = {
    "name": "LEMlab",
    "version": (0, 12, 0),
    "blender": (5, 2, 0),
    "location": "3D View > Sidebar > LEMlab; Modifiers > LEMlab Model",
    "description": "Landscape evolution models in Blender, built on Landlab: run, animate and present them as attribute-driven terrain",
    "category": "Object",
}

import os
import sys

import bpy

# Landlab and its dependencies are installed outside Blender's own Python.
_DEPS = os.path.join(bpy.utils.resource_path("USER"), "landlab_deps")
if os.path.isdir(_DEPS) and _DEPS not in sys.path:
    sys.path.append(_DEPS)

from . import fields, handlers, legend, migrate, render_layers, river_curves, runner, ui  # noqa: E402


def register():
    legend.register()
    fields.register()
    river_curves.register()
    ui.register()
    handlers.register()
    migrate.register()
    render_layers.register()


def unregister():
    render_layers.unregister()
    migrate.unregister()
    runner.stop_all()
    handlers.unregister()
    ui.unregister()
    river_curves.unregister()
    fields.unregister()
    legend.unregister()
