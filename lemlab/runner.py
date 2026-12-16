"""Run a model inside Blender without freezing the interface.

A timer calls ``model.run(duration=frame_interval)`` once per tick: each
call advances exactly one frame interval (the ModelRunner fires the
``export`` event at its end), then returns control to Blender so the UI
can redraw, update the progress bar, and respond to Cancel.

Chunks are whole frame intervals, which are whole multiples of the time
step, so the result is identical to a single ``model.run()`` call.
"""

from __future__ import annotations

import time
import traceback

import bpy

from . import handlers
from . import legend
from .node_groups import set_elevation_range


class RunState:
    def __init__(self, ob_name, model, *, interval, n_frames, follow=True):
        self.ob_name = ob_name
        self.model = model
        self.stop = float(model.params["clock"]["stop"])
        self.interval = interval
        self.n_frames = n_frames
        self.follow = follow
        self.status = "running"  # running | complete | cancelled | error
        self.error = ""
        self.cancel_requested = False
        self.wall_start = time.perf_counter()
        self.wall_elapsed = 0.0
        self.z_min = float("inf")
        self.z_max = float("-inf")

    @property
    def progress(self) -> float:
        return min(1.0, self.model.current_time / self.stop) if self.stop else 1.0

    @property
    def frames_done(self) -> int:
        return int(self.model.current_time // self.interval) + 1


RUNS: dict[str, RunState] = {}


def is_running(ob_name: str) -> bool:
    s = RUNS.get(ob_name)
    return s is not None and s.status == "running"


def start(ob_name: str, model, *, interval: float, n_frames: int, follow: bool = True) -> RunState:
    state = RunState(ob_name, model, interval=interval, n_frames=n_frames, follow=follow)
    RUNS[ob_name] = state
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=0.05)
    return state


def cancel(ob_name: str) -> None:
    s = RUNS.get(ob_name)
    if s is not None and s.status == "running":
        s.cancel_requested = True


def stop_all() -> None:
    for s in RUNS.values():
        if s.status == "running":
            s.model.close("cancelled")
            s.status = "cancelled"
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)


def _redraw():
    wm = bpy.context.window_manager
    for win in wm.windows if wm else ():
        for area in win.screen.areas:
            if area.type in {"VIEW_3D", "PROPERTIES"}:
                area.tag_redraw()


def _after_chunk(s: RunState) -> None:
    ob = bpy.data.objects.get(s.ob_name)
    if ob is None:
        return
    z = s.model.grid.at_node["topographic__elevation"]
    s.z_min, s.z_max = min(s.z_min, float(z.min())), max(s.z_max, float(z.max()))
    set_elevation_range(min(0.0, s.z_min), s.z_max)
    ob["ll_elev_range_m"] = [min(0.0, s.z_min), s.z_max]
    if s.follow:
        scene = ob.users_scene[0] if ob.users_scene else bpy.context.scene
        latest = int(ob.get("ll_frame_start", 1)) + s.frames_done - 1
        scene.frame_set(latest)


def _tick():
    active = [s for s in RUNS.values() if s.status == "running"]
    for s in active:
        m = s.model
        try:
            if s.cancel_requested:
                m.close("cancelled")
                s.status = "cancelled"
            else:
                remaining = s.stop - m.current_time
                if remaining > 1e-9 * s.stop:
                    m.run(duration=min(s.interval, remaining))
                    _after_chunk(s)
                if s.stop - m.current_time <= 1e-9 * s.stop:
                    m.close("complete")
                    s.status = "complete"
        except Exception:
            s.status = "error"
            s.error = traceback.format_exc(limit=4)
            print(f"[LEMlab] run failed for {s.ob_name}:\n{s.error}")
            try:
                m.close("error")
            except Exception:
                pass
        s.wall_elapsed = time.perf_counter() - s.wall_start
        if s.status != "running":
            ob = bpy.data.objects.get(s.ob_name)
            if ob is not None:
                handlers.forget(handlers.cache_path(ob))  # reader re-reads final meta
                legend.rebuild(ob)  # colour bar now spans the whole run
    _redraw()
    return 0.0 if any(s.status == "running" for s in RUNS.values()) else None
