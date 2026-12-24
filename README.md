# LEMlab for Blender (v0.13.0)

**LEMlab** builds landscape evolution models (LEMs) from components of
[Landlab](https://landlab.csdms.io), runs them from Blender and plays them back as an animation:
one Blender frame per model time interval. (Landlab itself is a Python toolkit for building
Earth-surface process models; LEMlab assembles a landscape evolution model from its
components.) Designed first for scientific visualisation (lectures, talks), using exact model
values, fixed colour scales, and a reproducible configuration file saved with every run.

Requirements: Blender 5.2, Landlab 2.12 installed in
`%APPDATA%\Blender Foundation\Blender\5.2\landlab_deps` (see *Installation*).

---

## Quick start

1. **3D View > Sidebar (N) > LEMlab > Set Up LEMlab Landscape.** This turns the active
   mesh (or a new one) into a landscape with two modifiers and a legend (time label,
   colour bar, scale bar). Running Setup again on a landscape keeps your settings.
2. **Properties > Modifiers > LEMlab Model.** Set the parameters (see the table below).
3. **Sidebar > LEMlab > Run Simulation.** Frames appear as they are computed; with
   *Show Frames While Running* on, the viewport jumps to each new frame.
4. **Play or scrub the timeline.** Frame `Start` shows t = 0; each later frame is one
   *Years per Frame* later. The scene end frame is set for you.

Changing a parameter does not re-run anything. The panel shows
*"Parameters changed since last run"* until you press Run again.

**Cancel** stops after the current frame; frames already computed stay playable.

---

## Parameters ("LEMlab Model" modifier)

All values are shown in the units in their labels. Inside the model everything is SI
with time in years.

| Panel | Input | Units | Default | Meaning |
|---|---|---|---|---|
| Grid & Initial Terrain | Grid Type | Raster / Hex | Raster | Square grid (8 neighbours, D8 routing) or hexagonal grid (6 equidistant neighbours, steepest-descent routing). See *Raster vs hex* |
| | Rows / Columns | nodes | 100 / 100 | Grid size. Rows x Columns is capped at **250,000** |
| | Node Spacing | m | 30 | Distance between neighbouring nodes. Raster domain = (nodes - 1) x spacing; hex height = (rows - 1) x 0.866 x spacing |
| | Random Seed | - | 42 | Seed for the initial roughness (same seed = identical run) |
| | Initial Roughness | m | 0.5 | Amplitude of uniform random noise on the start surface |
| | Initial Slope | m/m | 0.001 | Start surface rises northward; sets the initial drainage direction |
| | Initial Soil Depth | m | 0.5 | Soil/sediment cover over bedrock at t = 0. Shown only for processes that track soil |
| Boundaries | North / East / South / West Edge Open | on/off | South only | Open = fixed-elevation outlet (base level); closed = nothing crosses. At least one must be open |
| Time | Duration | yr | 1,000,000 | Total model time |
| | Time Step | yr | 1,000 | Model time step dt |
| | Years per Frame | yr | 10,000 | Model time between animation frames. Rounded to a whole number of time steps |
| Tectonics | Uplift Rate U | mm/yr | 1.0 | Uniform rock uplift of interior nodes |
| Processes | Fluvial Process | menu | Stream Power | Stream Power, Gravel-Bedrock, or None |
| | Hillslope Process | menu | Linear Diffusion | Linear Diffusion, Soil Creep, or None |
| Fluvial: Stream Power | Erodibility K | 1e-5/yr | 2.0 | Stream-power coefficient. True units m^(1-2m)/yr (= 1/yr when m = 0.5) |
| | Area Exponent m | - | 0.5 | Exponent on drainage area A |
| | Slope Exponent n | - | 1.0 | Exponent on slope S |
| Hillslope: Linear Diffusion | Diffusivity D | m²/yr | 0.02 | Linear soil-creep diffusivity |
| Fluvial: Gravel-Bedrock | Plucking Coefficient | 1e-4/m | 1.0 | Bedrock erodibility by plucking where the bed is exposed (spatial field) |
| | Abrasion Coefficient | 1e-4/m | 0 | Gravel volume lost per metre of transport; exposed bedrock is abraded in proportion. 0 = off |
| | Transport Coefficient | - | 0.041 | Bed-load transport efficiency (Wickert & Schildgen 2019) |
| | Intermittency Factor | - | 0.01 | Fraction of time at bankfull flow |
| | Runoff Rate | m/yr | 10 | Bankfull runoff: Q = drainage area × runoff. Sets how much gravel rivers can move |
| | Sediment Porosity | - | 0.35 | Pore fraction of deposited gravel |
| | Cover Decay Depth | m | 1.0 | Exposed bedrock fraction = exp(−sediment thickness / this) |
| | Coarse Fraction from Plucking | - | 1.0 | Share of plucked rock that becomes gravel (the rest leaves as fines) |
| Hillslope: Soil Creep | Soil Diffusivity D | m²/yr | 0.01 | Creep diffusivity where soil is thick (spatial field) |
| | Transport Decay Depth H* | m | 1.0 | Soil depth over which creep reaches full speed |
| | Max Soil Production | mm/yr | 0.5 | Rate bare bedrock turns into soil |
| | Production Decay Depth | m | 0.5 | Soil production = max × exp(−soil depth / this) |
| Spatial Fields | Use … Field | on/off | on | Multiply the parameter by its factor attribute (`ll_uplift_factor`, `ll_K_factor`, `ll_D_factor`, `ll_pluck_factor`, `ll_Ds_factor`) where it exists (see *Spatial fields*) |

**Only the selected processes' inputs are shown.** Each process has its own panel; choosing
another process (or None) in *Processes* hides the inputs and field switches of the one
not in use. Their values are kept. Changing a hidden input does not mark a run out of date.

Blender hides a panel's name when a label starts with it, so *Time Step* shows as
**Step (yr)** under *Time*. Hover over any input for its full description.

### Raster vs hex

| | Raster | Hex |
|---|---|---|
| Landlab grid | `RasterModelGrid` | `HexModelGrid`, rect layout, horizontal rows |
| Neighbours / flow routing | 8 (D8) | 6, all at the same distance (steepest descent) |
| Mesh faces | quads | triangles (Landlab patches) |
| Edges | straight | north/south straight; east/west zig-zag (alternate rows shifted half a spacing east) |
| Boundaries set by | `create_grid` (`set_closed_boundaries_at_grid_edges`) | the model, from `model.boundaries.open_edges` (perimeter nodes classified by side) |
| Channel paths (unsmoothed) | 45°/90° stair-steps | 60° turns, fewer directional artefacts |

Everything else (parameters, frames, rivers, legend, walls) works the same on both.
Switching Grid Type needs a re-run (the panel shows *Parameters changed since last run*).

**Boundaries vs. walls.** *Boundaries* (here) change the physics: where water and sediment
can leave the grid. *Walls* (on the **LL Terrain** modifier, below) are display only.

**Number of frames** = floor(Duration / Years per Frame) + 1, including t = 0
(limit 5,000).

---

## Display ("LL Terrain" modifier)

| Input | Default | Meaning |
|---|---|---|
| Height Field | `topographic__elevation` | Attribute used as height (m) |
| Smooth Shading | on | |
| Color By | Elevation | Elevation, Uplift Rate, Erodibility K or Diffusivity D (the maps the model uses) |
| Walls (display only) > Show North / East / South / West Wall | on | Show the grid's outer row of nodes on that side (found from the mesh attributes `ll_edge_north/east/south/west`, so the zig-zag hex sides are handled exactly) |

**Why walls exist.** Boundary nodes are never uplifted (closed edges) or are held at base
level (open edges), so the outer row stays near 0 m while the interior rises. Drawn, that
row forms a cliff around the grid. Hiding a wall deletes that row from the *display* only.

---

## Colors (Sidebar > LEMlab > Colors)

**Color By** (dropdown at the top) lists only what this landscape can show:

* **Elevation**;
* **input maps** the selected processes use (Uplift Rate, Erodibility K, Plucking Coefficient…);
* **model outputs** in this run's cache:

| Output | Units | Scale | Produced by |
|---|---|---|---|
| Erosion Rate | mm/yr | diverging around 0: red = net erosion, blue = net deposition | every model |
| Drainage Area | km² | log | every model |
| Slope | m/m | linear | every model |
| Soil Thickness | m | linear | Gravel-Bedrock, Soil Creep (gravel in channels, soil on slopes) |
| Bedrock Exposure | 0–1 | fixed 0–1: 0 = buried in gravel, 1 = bare rock | Gravel-Bedrock |
| Bedload Flux | m³/yr | log | Gravel-Bedrock |
| Soil Production | mm/yr | linear | Soil Creep |

**An output's colour scale spans the whole run**, so a colour means the same value in every
frame. For each frame LEMlab takes the 1st–99th percentile of interior-node values (log
outputs: of positive values, after the log), and the run range is the lowest and highest of
those. Bedload Flux uses the 5th–100th percentile, Drainage Area the full range, Bedrock
Exposure a fixed 0–1. While a run is going the range grows with it, as elevation's does.
The panel shows the range and how it was set. The colour bar gets matching ticks: decades
for log outputs, and 0 always marked on diverging ones. The blue river overlay is off for
outputs, since they show channels themselves.

How it works: during playback LEMlab writes `ll_<key>_norm` (the frame's values mapped into
the run range, 0–1) for every output. *LL Terrain* packs all display values four to a colour
attribute (`ll_disp_0`, `ll_disp_1`…), because a GPU shader can read only about 15 mesh
attributes; the material unpacks the one Color By selects.

The colours panel shows the colour ramp of whatever **Color By** currently displays, editable
in place (add/remove stops, pick colours, change interpolation), plus:

* **Presets**: Viridis, Inferno, Magma, Plasma, Cividis (perceptually uniform), Terrain, Earth,
  Greens, Blues, Greys, Blue-White-Red (diverging). Preset colours are converted from sRGB to
  Blender's linear colour space, so they display as published with the Standard view transform.
* **Reverse**: flips the ramp end to end.

Each map's colours live in one shader group (*LL Colormap* for elevation, *LL <name>
Colormap* for every input map and output), shared by the terrain material and the colour
bar, so both always match. The add-on never overwrites your edits to these groups.

---

## Legend (Sidebar > LEMlab > Legend)

Built as ordinary scene objects in the collection **LL Legend - <terrain>** (linked only to
the scenes containing that terrain; they cast no shadows), so they render in
Eevee/Cycles and can be moved or hidden like anything else. They are rebuilt after every
run, when a legend setting changes, and when Color By or a map's range changes
(manual moves are lost on rebuild).

| Setting | Meaning |
|---|---|
| Colour Bar | Vertical bar at the south-east corner. Its height spans the run's elevation range at true scale, so its ticks are also a true vertical axis for the terrain. Same colormap and range as the terrain (shared *LL Colormap* shader group), drawn unlit so colours are exact |
| Title / Ticks | Colour-bar title, approximate tick count (rounded to round numbers) |
| Scale Bar | Alternating bar along the south edge, labelled 0 / half / full length. Exact along the south edge (perspective changes apparent length elsewhere) |
| Length (m) | Scale-bar length; 0 = automatic round number about 1/3 of the grid width |
| Time Label | Model time of the current frame, under the south-west corner |
| Size | Scale of all legend elements relative to grid width |
| Ink / Paper | Colours of text and ticks / alternate scale-bar segments (unlit) |

The legend assumes the terrain object is not rotated.

---

## Spatial fields: uplift, erodibility, diffusivity (Sidebar > LEMlab > Spatial Fields)

Three model parameters can vary from node to node. Each one's map is

    value at a node = scalar parameter (LEMlab Model)  ×  factor attribute (×, missing = 1)

| Field | Scalar parameter | Factor attribute | Map stored by LEMlab Model | Units shown | Passed to the model as |
|---|---|---|---|---|---|
| Uplift | Uplift Rate U | `ll_uplift_factor` | `ll_uplift_rate` | mm/yr | `model.parameters.uplift_rate` (m/yr) |
| Erodibility | Erodibility K | `ll_K_factor` | `ll_K_value` | 1e-5/yr | `model.processes.fluvial.K_sp` (Stream Power) |
| Diffusivity | Hillslope Diffusivity D | `ll_D_factor` | `ll_D_value` | m²/yr | `model.processes.hillslope.linear_diffusivity` (Linear Diffusion) |
| Plucking | Plucking Coefficient | `ll_pluck_factor` | `ll_pluck_value` | 1e-4/m | `model.processes.fluvial.plucking_coefficient` (Gravel-Bedrock) |
| Soil Diffusivity | Soil Diffusivity D | `ll_Ds_factor` | `ll_Ds_value` | m²/yr | `model.processes.hillslope.soil_diffusivity` (Soil Creep) |

**Fields follow the processes.** Each field belongs to one process (Erodibility K to Stream
Power, Plucking Coefficient to Gravel-Bedrock, Soil Diffusivity to Soil Creep…). When you
switch process, field modifiers aimed at the old one's parameters stop having any effect.
The Spatial Fields panel lists them under the unused field, with a button to point them at
the equivalent parameter of the selected process (Erodibility → Plucking, Diffusivity → Soil
Diffusivity), keeping their noise or image settings. Run also warns about them.

The field list comes from the processes: a process parameter declared with a `FieldInfo`
(see *Adding a process*) gets all of this automatically. A field whose process is not
selected is listed as *needs <process>* in the sidebar and is not passed to the model.

A factor attribute can be written by **anything above the LEMlab Model modifier**:

* **LL Noise Field** (*Noise* button in the field's box): fractal noise with a **Target** dropdown
  (Uplift / Erodibility / Diffusivity). See the table below.
* **LL Image Field** (*Image* button): an image mapped top-down onto the grid. See *Image fields*.
* **Your own Geometry Nodes**: any modifier that stores a FLOAT point attribute with that name
  (gradients, distance to a fault, image textures, combinations).
* **Painting**: a vertex group with that name (weights 0–1 give factors 0–1×). Painted groups
  survive re-runs as long as the grid size is unchanged.

Several noise modifiers can target the same field: each *Replaces* or *Multiplies* what is above it.
Each field has a **Use ... Field** switch on LEMlab Model (Spatial Fields panel; also in the
sidebar). Off = uniform scalar.

**Preview before running**: *Preview Grid* builds the grid mesh from the current parameters.
**Color By** (LL Terrain, the sidebar *Colors* panel, or the eye button in each field's box)
shows Elevation, Uplift Rate, Erodibility K or Diffusivity D, each with its own colormap
(see *Colors*). The colour bar follows, with the field's title, units and range. The
sidebar shows each field's live min–max–mean. The preview is exactly what the model gets.

**LL Noise Field inputs**

| Input | Default | Meaning |
|---|---|---|
| Target | Uplift | Which parameter's factor this writes |
| Noise Type | fBM | fBM, Multifractal, Ridged (narrow high belts), Hybrid, Hetero Terrain |
| Feature Size (km) | 1.0 | Typical size of high/low patches |
| Detail (octaves) | 4 | Layers of finer noise |
| Roughness (0-1) | 0.5 | Strength of each finer layer |
| Lacunarity (×) | 2 | Size ratio between layers |
| Distortion | 0 | Warps the pattern |
| Seed | 0 | Different pattern, same statistics |
| Min / Max Factor (×) | 0.5 / 1.5 | Noise is rescaled so its lowest point = Min and highest = Max |
| Contrast (γ) | 1 | >1: mostly low values with a few high patches; <1: the reverse |
| Combine | Replace | Replace or Multiply this target's factor from modifiers above |

**Image fields (LL Image Field)**

The image is laid flat over the grid, seen from above with north up: its bottom row on the
south edge, its left column on the west edge. Texture coordinates come from each node's
position on the flat grid (before displacement or hidden walls):

    u = (x - x_min - offset_x) / W        v = (y - y_min - offset_y) / H

| Input | Default | Meaning |
|---|---|---|
| Target | Uplift | Which parameter's factor this writes |
| Image | – | Any Blender image (Image Editor or Open in the modifier) |
| Channel | Luminance | Luminance, Red, Green, Blue or Alpha (0–1) becomes the field |
| Fit | Stretch | **Stretch**: image corners on grid corners (distorts if aspect ratios differ). **Fit Inside**: whole image visible, aspect kept, centred; outside the image = 0. **Fill**: grid fully covered, aspect kept, centred; image edges cropped |
| Flip East-West / North-South | off | Mirror the image |
| Min / Max Factor (×) | 0.5 / 1.5 | Factor where the channel is 0 / 1 (not rescaled to the image's own range) |
| Invert | off | Use 1 − channel |
| Contrast (γ) | 1 | channel^γ before mapping to the factor range |
| Combine | Replace | Replace or Multiply this target's factor from modifiers above |

Sampling is linear with extended edges, so edge nodes take the edge pixels' values exactly.
For colour images use the image's normal colour space; for data maps (e.g. a painted
erodibility map) set the image's colour space to *Non-Color* so values are read unchanged.
Verified exact against analytic coordinates for all three Fit modes and the flips.

**At Run**, the add-on evaluates the stack up to and including *LEMlab Model* (display
modifiers below it are switched off for that moment), reads each map per node, and for each
non-uniform map saves `<cache>/inputs/uplift_rate.npy`, `K_sp.npy` or
`linear_diffusivity.npy` (SI units) and passes it with landlab's `{"_filepath": ...}`
mechanism. `run.yaml` references them relatively (re-run from the cache folder),
`static.npz` stores all three maps used, and `meta.json` lists them under `input_files`.
Uniform maps are passed as single numbers. Changing anything above LEMlab Model shows
*Parameters changed since last run* (painted weights are not tracked: re-run after painting).

**Notes**
* FastscapeEroder and LinearDiffuser take per-node K and D natively. For D, each link uses
  the larger D of its two nodes, and the diffuser's internal stable time step is set by the
  most diffusive link, so a small patch of very high D slows the whole run.
* v0.6 "LL Uplift Noise" modifiers are converted to LL Noise Field (Target = Uplift)
  with their settings when the file is opened or a run starts.

---

## EXR render layers (Sidebar > LEMlab > EXR Render)

Renders every frame as **one multilayer EXR** holding four full, lit renders of the same shot:

| EXR layer (view layer) | Terrain coloured by | Colour bar |
|---|---|---|
| `Elevation` (first = beauty) | elevation | Elevation (m) |
| `Uplift` | uplift-rate map | Uplift rate (mm/yr) |
| `Erodibility` | erodibility map | Erodibility K |
| `Diffusivity` | diffusivity map | Diffusivity D (m²/yr) |

Channels are `<Layer>.Combined.RGBA`, 16-bit half float, ZIP (lossless). Camera, lights,
rivers, scale bar and time label are identical in every layer; only the colour map and colour
bar change. Each layer is a real render, so relief shading is included.

* **Set Up EXR Layers** renames the working view layer to *Elevation*, adds the other three,
  and sets the output to multilayer EXR in `renders/lemlab_exr/` next to the .blend.
  Untick a layer to skip it. **Remove** undoes it.
* **Render EXR Sequence (Background)** saves a copy of the scene (`<file>_render.blend`,
  unsaved changes included) and renders the frame range in a separate Blender process, so
  the window stays usable. Progress shows in the panel; the log is `render_log.txt`.
  Ordinary F12 / Ctrl+F12 renders also write all four layers.
* **Viewport**: the *Elevation* layer follows the Color By menu as before. Switch the
  viewport's view layer (top bar) to *Uplift* etc. to preview that layer exactly.

How: the terrain material reads the view-layer property `ll_color_override` (Color By index
+ 1; 0 = follow Color By). The Elevation layer gets its override only while rendering.
The legend builds one colour bar per layer in `LL Legend - <terrain> - <Layer>` collections,
each included only in its own layer; the interactive bar lives in `... - Live`, which never renders.

## Rivers (Sidebar > LEMlab > Rivers)

**Add River Curves** creates `<terrain>_Rivers`: a real Bézier curve object, parented to the
terrain, rebuilt from the frame cache whenever the frame or a river setting changes. The
network is rebuilt from cached flow routing, so changing the threshold or smoothing never
re-runs the model. Requires a cache made with v0.4+ (it stores `flow__receiver_node`);
older caches show *"Re-run the simulation"*.

All settings are on the river object's **LL Rivers** modifier
(*Edit River Settings* selects it):

| Panel | Input | Units | Default | What it does |
|---|---|---|---|---|
| Network | Channel Area | km² | 0.2 | Channel threshold: nodes draining at least this area are river. Smaller = denser network |
| | Min Source Length | m | 0 | Remove first-order source streams shorter than this (0 = keep all) |
| | Min Stream Order | - | 1 | Hide streams below this Strahler order |
| Smoothing | Iterations | passes | 3 | Laplacian smoothing passes; removes D8 stair-steps |
| | Strength | 0–1 | 0.5 | How far each pass pulls a point toward its neighbours' midpoint |
| | Simplify Tolerance | m | 10 | Douglas–Peucker: drop control points within this distance of the simplified line (0 = one point per node) |
| | Handle Tension | × | 1.0 | Bézier handle length: 0 = straight segments with corners, 1 = Catmull–Rom, >1 rounder (can overshoot) |
| | Curve Resolution | - | 12 | Evaluated points per Bézier segment (display only) |
| Display | Terrain Channel Overlay | on/off | off | Also paint channel nodes blue on the terrain, at the same threshold |
| | Width at Threshold | m | 4 | River width where drainage area = threshold |
| | Width Exponent b | - | 0.5 | Width = Width at Threshold × (A / A_threshold)^b |
| | Max Width | m | 60 | Width cap |
| | Surface Offset | m | 0.5 | Extra lift; tubes already rest on the surface |
| | Drape Spacing | m | 10 | Resampling distance before draping onto the terrain |
| | Draw as Tubes | on/off | on | Off = thin lines (schematic) |
| | Color by Stream Order | on/off | off | Light (order 1) to dark (highest order) |

**Choosing smoothing.** Start from the defaults and increase smoothing only until rivers stop
showing 45°/90° steps; going further makes rivers cut across valley walls (check from above).
Rules of thumb: Simplify Tolerance ≈ 0.3–0.5 × node spacing; Iterations 2–5 at Strength 0.5;
Tension 1. For figures that must show the model's actual flow paths, use Iterations 0,
Tolerance 0, Tension 0 (one straight segment per D8 step).

**How it works**
1. *Network* (`ll_core/rivers.py`, pure numpy): channel nodes = core nodes with drainage area ≥
   threshold. The receiver (flow-direction) tree is split at channel heads and confluences into segments
   (upstream → downstream). A segment ending at a confluence shares that node with the next
   segment, so the network stays connected. Verified identical to landlab's `ChannelProfiler`
   node set.
2. *Strahler order* per node, visiting nodes in increasing drainage area (always upstream
   before downstream). Each segment takes the order of its first node.
3. *Pruning*: short source segments removed, network re-segmented.
4. *Smoothing* per segment with **endpoints fixed** (confluences and outlets never move):
   Laplacian smoothing → Douglas–Peucker simplification → Bézier handles from Catmull–Rom
   tangents × tension.
5. *Blender*: one Bézier spline per segment. Two values ride along in built-in curve
   attributes: radius = A / A_threshold and tilt = Strahler order. The node group copies them
   to `ll_area_rel` / `ll_strahler`, resets tilt, resamples the curve, drapes it with a
   downward ray onto the *evaluated* terrain (so hidden walls are followed),
   sets width, and draws tubes or lines.

**Copy as Editable Curve** makes a standalone 3D Bézier of the current frame, draped onto
the terrain, with free handles and no link to the cache, for hand editing, bevelling or export.

Performance: extraction + smoothing ≈ 10–20 ms on 100 × 100, ≈ 80–180 ms on the 500 × 500
limit (depending on threshold).

---

## The model

`LandscapeModel` (in `ll_core/models.py`) runs, each time step dt:

1. **Uplift**: `z += U·dt` on interior (core) nodes (U uniform or per node).
2. **Flow routing**: steepest descent to one neighbour (D8 on raster, 6 directions on hex),
   giving drainage area A (`FlowAccumulator`).
3. **The fluvial process** (`processes.fluvial`), currently:
   * **Stream Power**: `dz/dt = -K·A^m·S^n`, solved implicitly (`FastscapeEroder`; K uniform or per node).
   * **Gravel-Bedrock**: rivers carry gravel over bedrock (`GravelBedrockEroder`). Transport
     `Qs = kQ·I·Q·S^(7/6)·(1 − exposed fraction)`, with deposition where capacity drops, gravel
     abrasion, and bedrock plucking `= kp·I·Q·S^(7/6)·exposed fraction`. Bedrock is protected by
     its gravel cover (exposed fraction = `exp(−H/H_c)`).
4. **The hillslope process** (`processes.hillslope`), currently:
   * **Linear Diffusion**: `dz/dt = D·∇²z` (`LinearDiffuser`; D uniform or per node).
   * **Soil Creep**: bedrock weathers into soil at `P0·exp(−H/H0)` (`ExponentialWeatherer`);
     soil creeps with flux `−D·S·(1 − exp(−H/H*))` (`DepthDependentDiffuser`), so bare slopes
     barely creep and thick soil creeps at the full rate. This soil feeds the rivers' gravel.

Either process can be *None*.

**Bedrock and soil.** Gravel-Bedrock and Soil Creep track two layers:
`topographic__elevation = bedrock__elevation + soil__depth`. Uplift raises the bedrock (the
soil rides on it). Stream Power and Linear Diffusion only move the surface, so they cannot be
paired with a layered process: the layered one rebuilds the surface from bedrock + soil each
step and would silently undo them. LEMlab refuses those pairings. The sidebar says what to pick
instead, and Run reports the same message.

| Fluvial \ Hillslope | Linear Diffusion | Soil Creep | None |
|---|---|---|---|
| Stream Power | ✓ | ✗ | ✓ |
| Gravel-Bedrock | ✗ | ✓ (rivers fed by hillslope soil) | ✓ (gravel only from plucking) |
| None | ✓ | ✓ | ✓ |

**Extra fields cached per frame** (when the process is active): `soil__depth` (m; sediment in
channels, soil on hillslopes), `bedrock__exposure_fraction` (0–1), `bedload_sediment__volume_outflux`
(m³/yr) and `soil_production__rate` (m/yr). They are mesh attributes like the others, and
Color By can show each of them (see *Colors*).

**Run time.** Gravel-Bedrock is explicit: it takes as many internal sub-steps as needed for
stability, often hundreds per model time step, and more when rivers move more gravel (higher
runoff or uplift). Expect minutes rather than seconds for a 100 × 100 grid over a few hundred kyr.
LEMlab replaces the component's per-node Python loop that sums sediment into each node with an
equivalent vectorised sum (same order, bit-identical results, about 6× faster). Soil Creep
sub-steps itself to stay stable: `dt_sub ≤ 0.2·dx²/D_max`.

**Choosing values.** Gravel-Bedrock rivers need enough discharge to carry the gravel that uplift
produces. With the transport law above, the capacity per unit area is about
`kQ·I·r·S^(7/6)`, which must exceed `U/(1 − porosity)` at steady state. At runoff 1 m/yr and
U = 1 mm/yr that needs slopes > 1, so the landscape just rises. The default runoff of 10 m/yr
matches the GravelBedrockEroder documentation examples; lower uplift (0.1–0.3 mm/yr) or some
abrasion also reach steady state sooner. The run configuration names them:

```yaml
model:
  parameters: {uplift_rate: 0.001}
  flow_routing: {flow_director: D8}
  processes:
    fluvial:   {type: StreamPower, K_sp: 2.0e-05, m_sp: 0.5, n_sp: 1.0}
    hillslope: {type: LinearDiffusion, linear_diffusivity: 0.02}
```

Runs made before v0.10 (class `FluvialHillslopeModel`, `model.components.eroder/diffuser`)
load unchanged and give bit-identical results.

**Fields stored per frame** (mesh vertex attributes with the same names):

| Attribute | Units | Notes |
|---|---|---|
| `topographic__elevation` | m | |
| `drainage_area` | m² | Routed on the frame's topography |
| `topographic__steepest_slope` | m/m | |
| `ll_erosion_rate` | m/yr | Mean erosion rate since the previous frame = U - dz/dt. 0 at t = 0 and on boundaries. At steady state it equals U |
| `flow__receiver_node` | node id | Downstream node (float32, exact below 16.7 M nodes); used for rivers |
| `ll_node_status` | - | 0 core, 1 open boundary, 4 closed boundary (static) |
| `ll_uplift_rate`, `ll_K_value`, `ll_D_value` (+ `_norm`) | mm/yr, 1e-5/yr, m²/yr (0–1) | Parameter maps (live from Geometry Nodes; the maps used by a run are in `static.npz`) |

---

## Adding a process (a new Landlab component)

Physics lives in `ll_core/processes.py`. Each process is one class: a declaration of its
parameters plus its build and step code. Everything in Blender is generated from it:
the menu item, a panel of inputs with units and limits, spatial-field switches, preview
maps, Color By modes, colour bars, EXR layers, the run configuration and the cache.

```python
from landlab.components import SomeEroder
from .processes import FieldInfo, OutputInfo, Process, ProcessParam, register

@register
class MyEroder(Process):
    KEY = "MyEroder"                 # stored in run.yaml as processes.fluvial.type
    LABEL = "My Eroder"              # menu item and panel name "Fluvial: My Eroder"
    ROLE = "fluvial"                 # or "hillslope"
    DESCRIPTION = "Menu tooltip"
    REQUIRES = ("drainage_area",)    # grid fields it needs (checked at Run)
    PROVIDES = ()                    # grid fields it creates for later processes
    CACHE_FIELDS = {"sediment__thickness": "m"}   # extra per-frame outputs
    OUTPUTS = (                                   # ...and how Color By shows them
        OutputInfo("sediment__thickness", "sed", "Sediment Thickness", "m",
                   mapping="linear", palette="Earth", reverse=True),
    )
    PARAMS = (
        #            landlab kwarg, UI key, label (UI units), default (UI units), UI -> SI
        ProcessParam("K", "my_K", "Rock Erodibility (1e-5/yr)", 2.0, si=1e-5, max=1e5,
                     description="...",
                     field=FieldInfo("myK", "Rock Erodibility", "1e-5/yr",
                                     "Rock erodibility (1e-5/yr)", "Rock Erodibility",
                                     colors=((0.0, (0, 0, 0)), (1.0, (1, 1, 1))))),
        ProcessParam("p", "my_p", "Exponent p (-)", 1.0, max=3.0),
    )

    def __init__(self, grid, params, *, node_values):
        super().__init__(grid, params, node_values=node_values)  # -> self.values (SI)
        self.eroder = SomeEroder(grid, **self.values)

    def run_one_step(self, dt):
        self.eroder.run_one_step(dt)
```

Then reload the add-on. Node groups notice the new inputs, fields and outputs and rebuild
themselves; existing modifiers keep their values, and the new process appears in the menu.

`OutputInfo(field, key, label, units, scale=1, mapping="linear"|"log"|"diverging",
palette=<preset>, reverse=False, clip=(1, 99), fixed=None)`: `scale` converts the field's
units to the displayed ones (e.g. 1e3 for m/yr to mm/yr), `clip` sets the percentiles used for
the run range, `fixed` replaces it (e.g. (0, 1) for a fraction). Two processes may declare the
same output (as Gravel-Bedrock and Soil Creep share Soil Thickness) if the declarations match.

Rules the registry enforces:

* Parameters arrive in SI units, merged with the process defaults. **Unknown keys are an
  error**, so a typo or a leftover parameter from another process type fails clearly.
* Only parameters with a `field` may be per-node arrays.
* `REQUIRES` is checked against the fields that exist after routing and earlier processes.
  Use it to block physically wrong combinations, for example a process that needs
  `soil__depth` paired with a hillslope process that does not provide it.
* `ui_key` and the label must be unique across all processes. Modifier values are matched
  by label, so renaming a label resets that input to its default.
* Up to two field parameters per process are hidden with the process; any further ones
  stay visible.

What stays custom per component is its step code and its coupling. That includes which
fields it reads and writes, whether uplift must also raise a bedrock layer, and what time
step keeps it stable.

---

## How it works

```
LEMlab Model modifier --(Run)--> params.py: UI units -> SI params dict
                                       |
                    LandscapeModel.from_params(params)   (a landlab Model)
                                       |
   runner.py timer: model.run(duration = Years per Frame)  -- once per tick
                                       |  ModelRunner fires the "export" event
                                       v
                 ll_cache/<object>/  (meta.json, <field>.npy, static.npz, run.yaml)
                                       |
   handlers.py (every frame change): Blender frame -> cache row -> mesh attributes
                                       |
            "LL Terrain" Geometry Nodes (height, walls) + "LL Elevation" material (colour)
```

* **Landlab `Model` / `ModelRunner`.** The model is a subclass of `landlab.core.model.Model`.
  `ToolkitModel` adds a built-in `export` event action, so the schedule of frames is part of
  the configuration itself (`events: export: {interval: ...}`).
* **Why the run is chunked.** Blender's interface and Python share one thread. Calling
  `run()` one frame interval at a time lets Blender redraw, show progress and accept
  Cancel between frames. Chunks are whole multiples of the time step, so results are
  identical to one `run()` call (verified bit-for-bit).
* **Cache format** (`ll_core/cache.py`): one float32 `.npy` per field, shape
  `(frames, nodes)`; `meta.json` holds frame times, units, grid, parameters, versions,
  status and `frames_written`. Files are not held open, so re-running into the same
  folder works on Windows.
* **Where the cache goes**: `//ll_cache/<object name>/` next to the .blend file. If the
  file is unsaved, it goes to a temp folder (save first to keep results with the project).
  The path is stored in the object property `ll_cache_dir`.
* **Mesh <-> grid contract** (`bridge.py`): node i = vertex i, patch j = face j (quad on raster,
  triangle on hex), field name = attribute name; perimeter sides as `ll_edge_*` bool attributes.
  The grid class is stored in the object property `ll_grid_type`. XY are centred on the origin (`ll_origin_xy_m` holds the offset). Object
  scale 0.001 means 1 Blender unit = 1 km. Data stays in metres.
* **Colour scale**: the colormap range is fixed to the elevation range of the *whole run*,
  so a colour means the same height in every frame. The range is shown in the panel.
  The channel overlay marks nodes with drainage area > 10^5.3 m² (~0.2 km²); this is a display
  threshold (node `LL_ChannelThreshold` in the material), not a model parameter.

---

## Reproducing a run outside Blender

Every run writes `run.yaml` into its cache folder: the complete configuration in SI units.

```python
import sys
sys.path.append(r"...\scripts\addons\lemlab")   # folder containing ll_core
from ll_core import LandscapeModel, FrameReader

model = LandscapeModel.from_file("run.yaml")
model.run()                                   # writes ./rerun_output (same frames)
r = FrameReader("rerun_output")
z_final = r.read("topographic__elevation", r.frames_written - 1)
```

`ll_core` never imports `bpy`, so this works in Jupyter, a terminal, or on a cluster.

---

## File layout

```
lemlab/
  __init__.py        add-on registration; adds landlab_deps to sys.path
  params.py          parameter table (names, units, limits, conversions)
  node_groups.py     node groups ("LEMlab Model", "LL Terrain", "LL Colormap") and materials
  bridge.py          grid -> mesh, arrays -> attributes
  runner.py          chunked, cancellable runs on a Blender timer
  handlers.py        frame-change playback, time label
  ui.py              operators and the sidebar panels
  legend.py          colour bar, scale bar, time label
  colormaps.py       colormap presets / reverse for elevation and the parameter maps
  migrate.py         upgrades files made with the old Landlab Toolkit add-on
  fields.py          spatial input fields: LL Noise Field group, evaluation at Run
  river_curves.py    river curve object, "LL Rivers" node group and material
  ll_core/           Blender-independent: models.py, processes.py, cache.py, grids.py, rivers.py
  README.md
```

## Installing a release (for colleagues)

Download the zip for your machine and drag it onto Blender, or use **Edit → Preferences →
Get Extensions → (▾ menu) Install from Disk**. Landlab comes inside the zip; nothing else to
install, no internet needed.

| Zip | Machine | Blender |
|---|---|---|
| `lemlab-<version>-macos-x64-blender4.5.zip` | Intel Mac, macOS 13 or later | 4.5 LTS |
| `lemlab-<version>-windows-x64-blender5.2.zip` | Windows 64-bit | 5.2 or later |

Then open the 3D View sidebar (**N**) → **LEMlab** → **Set Up**. If you also run LEMlab from a
git checkout (below), enable only one of the two in a given Blender.

**Building the zips:** `pip install uv`, then `python tools/build_extension.py` (all targets)
or name one, e.g. `python tools/build_extension.py macos-x64-blender4.5`. Output goes to
`dist/`. Each zip carries the add-on plus the wheels for Landlab and its dependencies, resolved
for that Blender's Python and NumPy (Blender 4.5: Python 3.11, NumPy 1.26, Landlab 2.11;
Blender 5.2: Python 3.13, NumPy 2.3, Landlab 2.12). Landlab 2.11 lacks the `Model` framework
LEMlab builds on, so a copy of landlab 2.12's (MIT) ships in `ll_core/_landlab_model` and is used
only when needed. `tests/blender_smoke.py` exercises the whole add-on headless in any Blender
from 4.5 (`blender -b --factory-startup --python tests/blender_smoke.py`).

## Installation (development checkout)

Source: <https://github.com/rtuckerer/LEMlab> (MIT licence).

1. **Landlab** goes into a folder outside the add-on, installed with Blender's own Python
   (not numpy, which Blender already ships):
   ```powershell
   $py  = "C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe"
   $dep = "$env:APPDATA\Blender Foundation\Blender\5.2\landlab_deps"
   & $py -m pip install --target $dep landlab==2.12.0
   Remove-Item -Recurse "$dep\numpy", "$dep\numpy-*", "$dep\numpy.libs" -ErrorAction SilentlyContinue
   ```
   Removing pip's numpy copy makes Landlab use the numpy Blender ships. The add-on puts
   `landlab_deps` on Python's path when it loads.
2. **The add-on**: clone the repository anywhere *outside* OneDrive, then link its `lemlab`
   folder into Blender's add-ons folder with a junction (no admin rights needed):
   ```powershell
   git clone https://github.com/rtuckerer/LEMlab.git C:\Users\<you>\dev\LEMlab
   cmd /c mklink /J "$env:APPDATA\Blender Foundation\Blender\5.2\scripts\addons\lemlab" "C:\Users\<you>\dev\LEMlab\lemlab"
   ```
   Enable **LEMlab** in Preferences > Add-ons. Edits in the repository are what Blender
   loads. To pick up a new version, untick and re-tick LEMlab (or restart Blender):
   LEMlab clears all its modules from Python's cache when it is switched off, so the
   files on disk are loaded fresh. (Before v0.12.1 only the top-level file reloaded,
   so a toggle could leave old code running under a new version number.)

## Development

```
LEMlab/                 repository root
  lemlab/               the Blender add-on (linked into scripts/addons)
    ll_core/            Blender-independent model code (no bpy)
  tests/                regression tests for ll_core
  README.md  LICENSE  .gitignore
```

**Tests** cover the model core, so they run in any Python that has Landlab, including
Blender's own:

```powershell
& $py tests\test_core.py          # or: python -m pytest tests
```

They check that:
* old and new run configurations give identical results;
* a run split into frame-sized chunks equals one long run;
* results match stored reference runs (`tests/data/reference.npz`): Stream Power +
  Linear Diffusion on raster and hex with per-node maps (node by node), and Gravel-Bedrock +
  Soil Creep (by each frame's mean and median; see below);
* the vectorised sediment sum matches Landlab's own GravelBedrockEroder bit for bit;
* the bedrock + soil layers stay consistent, and invalid process pairings are refused.

**Reproducibility of Gravel-Bedrock runs.** GravelBedrockEroder chooses its internal
sub-step lengths from the current state, so a last-digit difference in floating-point
maths between numpy builds (for example Blender's numpy 2.3 and a newer one) changes the
sub-step sequence. Individual nodes then drift apart over time (about 0.5 m after 30 kyr
in the test case) while the landscape's statistics stay within about 0.3%. On one machine
with one numpy, runs are exactly repeatable. Stream Power runs match across machines.

If you change model behaviour on purpose, regenerate the references with
`& $py tests\make_reference.py` and commit them along with the change.

## Upgrading from the "Landlab Toolkit" add-on (v0.1–0.7)

The add-on was renamed LEMlab in v0.8 (folder `lemlab`, sidebar tab **LEMlab**, parameter
modifier **LEMlab Model**, operators `lemlab.*`). Opening an older .blend file upgrades it
automatically: the "Landlab Model" node group and modifiers are renamed and saved legend
settings are carried over. Attributes, other node groups, materials and caches keep their
`ll_` / `LL` prefixes and are unchanged. Remove the old `landlab_toolkit` add-on so the two
are never enabled together.

---

## Known limitations / next steps

* Runs happen inside Blender, one frame per tick. Very large or long runs keep the UI
  responsive only between frames; a background-process runner is planned.
* Hex grids use the rect layout with horizontal rows only (no hexagon-shaped domains or
  vertical orientation yet).
* D8 routing (raster) leaves slight 45°/90° directional artefacts in channel paths; hex grids reduce them.
* No smooth interpolation between frames yet (each frame is one model output).
* While a run is in progress, the colormap range grows with the highest elevation so far;
  it is fixed to the whole run's range once the run completes.
* When the grid size changes, the mesh is rebuilt and painted vertex groups are lost.
* If the .blend lives in a synced folder (OneDrive, Dropbox), the cache is synced too and
  rewritten on every frame. Sync software can briefly lock files; if a run fails with a
  permission error, pause syncing or keep projects outside the synced folder.
* Geometry Nodes inputs are 32-bit floats; values are rounded to 7 significant digits
  before use, so the model receives exactly what you typed (e.g. 0.02, not 0.0199999996).
