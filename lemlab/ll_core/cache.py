"""On-disk frame cache shared by the model (writer) and Blender (reader).

Layout of a cache folder
------------------------
meta.json          what is in the cache: model time of every frame, fields,
                   units, grid description, parameters, run status, and
                   ``frames_written`` (grows while a run is in progress)
<field>.npy        one per cached field; a float32 array of shape
                   (n_frames, n_nodes). Row i is the field at frame i.
static.npz         things that never change during a run: node x/y and
                   node boundary status
run.yaml           (written by the Blender add-on) the complete model
                   configuration, re-runnable with ``Model.from_file``

Design notes
------------
* Rows are written and read with plain seek + read/write. No file handle
  or memory map stays open between calls, so on Windows a cache can
  always be deleted or overwritten by the next run.
* meta.json is replaced atomically (write temp file, then rename), so a
  reader never sees a half-written file.
* Frame times are generated exactly as landlab's ModelRunner schedules an
  ``interval`` event (start + k * interval <= stop), so frame i in the
  cache is the state at exactly ``times[i]``.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable, Mapping

import numpy as np

FORMAT_VERSION = 1
META_FILE = "meta.json"
STATIC_FILE = "static.npz"
_DTYPE = np.dtype("<f4")


def frame_times(start: float, stop: float, interval: float) -> list[float]:
    """Model times at which an ``interval`` event fires: start + k*interval <= stop."""
    if not (interval > 0 and np.isfinite(interval)):
        raise ValueError("interval must be positive and finite")
    if not np.isfinite(stop):
        raise ValueError("a frame cache needs a finite clock stop time")
    times, k = [], 0
    while True:
        t = start + k * interval
        if t > stop:
            return times
        times.append(float(t))
        k += 1


def _npy_data_offset(path: str) -> int:
    """Byte offset where the array data starts in a .npy file."""
    with open(path, "rb") as fh:
        version = np.lib.format.read_magic(fh)
        if version == (1, 0):
            np.lib.format.read_array_header_1_0(fh)
        else:
            np.lib.format.read_array_header_2_0(fh)
        return fh.tell()


def _clear_cache_files(path: str) -> None:
    """Remove a previous run's cache files (only files this module creates)."""
    for name in os.listdir(path):
        if name.endswith(".npy") or name in (META_FILE, STATIC_FILE, META_FILE + ".tmp"):
            os.remove(os.path.join(path, name))


class FrameWriter:
    """Create a frame cache and fill it one frame at a time.

    Parameters
    ----------
    path : str
        Cache folder. Created if needed; previous cache files in it are removed.
    n_nodes : int
        Values per frame (number of grid nodes).
    fields : iterable of str
        Names of the node fields to cache.
    times : sequence of float
        Model time of every frame, in years.
    units : mapping, optional
        Units of each field, recorded in meta.json.
    meta : mapping, optional
        Extra JSON-serialisable metadata (model name, params, versions...).
    static : mapping of str to array, optional
        Arrays saved once in static.npz.
    """

    def __init__(
        self,
        path: str,
        *,
        n_nodes: int,
        fields: Iterable[str],
        times: Iterable[float],
        units: Mapping[str, str] | None = None,
        meta: Mapping | None = None,
        static: Mapping[str, np.ndarray] | None = None,
    ) -> None:
        self.path = os.path.abspath(path)
        os.makedirs(self.path, exist_ok=True)
        _clear_cache_files(self.path)

        self.fields = list(fields)
        self.times = [float(t) for t in times]
        self.n_nodes = int(n_nodes)
        self._offsets: dict[str, int] = {}

        for name in self.fields:
            fp = self._file(name)
            mm = np.lib.format.open_memmap(
                fp, mode="w+", dtype=_DTYPE, shape=(len(self.times), self.n_nodes)
            )
            mm.flush()
            del mm  # release the handle immediately
            self._offsets[name] = _npy_data_offset(fp)

        if static:
            np.savez(os.path.join(self.path, STATIC_FILE), **static)

        self.meta = {
            "format_version": FORMAT_VERSION,
            "status": "running",
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "n_nodes": self.n_nodes,
            "fields": self.fields,
            "units": dict(units or {}),
            "times": self.times,
            "time_units": "yr",
            "frames_written": 0,
            **dict(meta or {}),
        }
        self._write_meta()

    def _file(self, name: str) -> str:
        return os.path.join(self.path, f"{name}.npy")

    def write(self, index: int, values: Mapping[str, np.ndarray]) -> None:
        """Write every cached field for frame ``index``."""
        if not 0 <= index < len(self.times):
            raise IndexError(f"frame {index} outside 0..{len(self.times) - 1}")
        row_bytes = self.n_nodes * _DTYPE.itemsize
        for name in self.fields:
            row = np.ascontiguousarray(values[name], dtype=_DTYPE)
            if row.shape != (self.n_nodes,):
                raise ValueError(f"{name}: expected shape ({self.n_nodes},), got {row.shape}")
            with open(self._file(name), "r+b") as fh:
                fh.seek(self._offsets[name] + index * row_bytes)
                fh.write(row.tobytes())
        self.meta["frames_written"] = max(self.meta["frames_written"], index + 1)
        self._write_meta()

    def finish(self, status: str = "complete", **extra) -> None:
        """Mark the cache complete / cancelled / error."""
        self.meta["status"] = status
        self.meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.meta.update(extra)
        self._write_meta()

    def _write_meta(self) -> None:
        tmp = os.path.join(self.path, META_FILE + ".tmp")
        with open(tmp, "w") as fh:
            json.dump(self.meta, fh, indent=1)
        os.replace(tmp, os.path.join(self.path, META_FILE))


class FrameReader:
    """Read frames from a cache folder, including one still being written.

    Call :meth:`refresh` before reading to pick up newly written frames;
    it only re-reads meta.json when the file has changed.
    """

    def __init__(self, path: str) -> None:
        self.path = os.path.abspath(path)
        self.meta: dict | None = None
        self._meta_mtime: int | None = None
        self._offsets: dict[str, int] = {}
        self.refresh()

    def refresh(self) -> bool:
        """Reload meta.json if it changed. Returns False if there is no cache."""
        mp = os.path.join(self.path, META_FILE)
        try:
            mtime = os.stat(mp).st_mtime_ns
        except FileNotFoundError:
            self.meta, self._meta_mtime = None, None
            return False
        if mtime != self._meta_mtime:
            with open(mp) as fh:
                self.meta = json.load(fh)
            self._meta_mtime = mtime
            self._offsets = {
                f: _npy_data_offset(os.path.join(self.path, f"{f}.npy"))
                for f in self.meta["fields"]
            }
        return True

    @property
    def fields(self) -> list[str]:
        return list(self.meta["fields"]) if self.meta else []

    @property
    def times(self) -> list[float]:
        return list(self.meta["times"]) if self.meta else []

    @property
    def n_nodes(self) -> int:
        return int(self.meta["n_nodes"]) if self.meta else 0

    @property
    def frames_written(self) -> int:
        return int(self.meta["frames_written"]) if self.meta else 0

    @property
    def status(self) -> str:
        return self.meta.get("status", "unknown") if self.meta else "missing"

    def read(self, field: str, index: int) -> np.ndarray:
        """Field values at frame ``index`` (float32, one per node)."""
        if not 0 <= index < self.frames_written:
            raise IndexError(f"frame {index} not written (have {self.frames_written})")
        n = self.n_nodes
        with open(os.path.join(self.path, f"{field}.npy"), "rb") as fh:
            fh.seek(self._offsets[field] + index * n * _DTYPE.itemsize)
            return np.fromfile(fh, dtype=_DTYPE, count=n)

    def read_static(self) -> dict[str, np.ndarray]:
        with np.load(os.path.join(self.path, STATIC_FILE)) as z:
            return {k: z[k] for k in z.files}
