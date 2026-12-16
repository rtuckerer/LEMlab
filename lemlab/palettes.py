"""Colormap presets as plain data (no bpy), shared by the add-on and its declarations.

Key colours are sRGB 0..1 as published; ``linear_stops`` converts them to
Blender's linear colour space for a Color Ramp.
"""

from __future__ import annotations

# name: (description, ((position, (r, g, b) sRGB 0..1), ...))
PRESETS: dict[str, tuple[str, tuple]] = {
    "Viridis": ("Perceptually uniform, colour-blind safe (blue - green - yellow)", (
        (0.00, (0.267, 0.005, 0.329)), (0.25, (0.229, 0.322, 0.546)), (0.50, (0.128, 0.567, 0.551)),
        (0.75, (0.369, 0.789, 0.383)), (1.00, (0.993, 0.906, 0.144)))),
    "Inferno": ("Perceptually uniform (black - purple - orange - yellow)", (
        (0.00, (0.001, 0.000, 0.014)), (0.20, (0.258, 0.039, 0.406)), (0.40, (0.578, 0.148, 0.404)),
        (0.60, (0.865, 0.317, 0.226)), (0.80, (0.988, 0.645, 0.040)), (1.00, (0.988, 0.998, 0.645)))),
    "Magma": ("Perceptually uniform (black - purple - pink - cream)", (
        (0.00, (0.001, 0.000, 0.014)), (0.25, (0.317, 0.071, 0.485)), (0.50, (0.716, 0.215, 0.475)),
        (0.75, (0.987, 0.535, 0.382)), (1.00, (0.987, 0.991, 0.750)))),
    "Plasma": ("Perceptually uniform (blue - purple - orange - yellow)", (
        (0.00, (0.050, 0.030, 0.528)), (0.25, (0.494, 0.012, 0.658)), (0.50, (0.798, 0.280, 0.470)),
        (0.75, (0.973, 0.585, 0.254)), (1.00, (0.940, 0.975, 0.131)))),
    "Cividis": ("Perceptually uniform, optimised for colour-vision deficiency (blue - yellow)", (
        (0.00, (0.000, 0.135, 0.304)), (0.25, (0.262, 0.305, 0.423)), (0.50, (0.488, 0.484, 0.471)),
        (0.75, (0.736, 0.680, 0.426)), (1.00, (0.995, 0.906, 0.144)))),
    "Terrain": ("Classic hypsometric tints (green - tan - brown - white)", (
        (0.00, (0.200, 0.400, 0.200)), (0.25, (0.550, 0.700, 0.400)), (0.50, (0.850, 0.780, 0.550)),
        (0.75, (0.600, 0.450, 0.300)), (1.00, (0.980, 0.980, 0.980)))),
    "Earth": ("Browns (dark - light)", (
        (0.00, (0.100, 0.070, 0.030)), (0.35, (0.450, 0.300, 0.120)), (0.70, (0.800, 0.620, 0.320)),
        (1.00, (0.980, 0.930, 0.750)))),
    "Greens": ("Single hue (dark - light)", (
        (0.00, (0.000, 0.266, 0.106)), (0.50, (0.255, 0.671, 0.365)), (1.00, (0.969, 0.988, 0.961)))),
    "Blues": ("Single hue (dark - light)", (
        (0.00, (0.031, 0.188, 0.420)), (0.50, (0.259, 0.573, 0.776)), (1.00, (0.969, 0.984, 1.000)))),
    "Greys": ("Black to white", ((0.00, (0.0, 0.0, 0.0)), (1.00, (1.0, 1.0, 1.0)))),
    "Blue-White-Red": ("Diverging: highlights values above and below the middle", (
        (0.00, (0.230, 0.299, 0.754)), (0.50, (0.865, 0.865, 0.865)), (1.00, (0.706, 0.016, 0.150)))),
}


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def linear_stops(name: str, reverse: bool = False) -> tuple:
    """((position, (r, g, b) linear), ...) for preset ``name``."""
    stops = [(pos, tuple(srgb_to_linear(c) for c in rgb)) for pos, rgb in PRESETS[name][1]]
    if reverse:
        stops = sorted(((1.0 - p, c) for p, c in stops), key=lambda s: s[0])
    return tuple(stops)
