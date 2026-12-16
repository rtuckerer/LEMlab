"""Regenerate tests/data/reference.npz from the current code.

Only do this when model behaviour changes on purpose, and commit the new file
with that change, so the tests keep guarding everything else.
"""

from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cases import REFERENCE, reference_cases, run_frames  # noqa: E402

if __name__ == "__main__":
    out = {}
    for name, p in reference_cases().items():
        for field, arr in run_frames(p).items():
            out[f"{name}/{field}"] = arr
        print(f"{name}: {len(out)} arrays so far")
    os.makedirs(os.path.dirname(REFERENCE), exist_ok=True)
    np.savez_compressed(REFERENCE, **out)
    print(f"wrote {REFERENCE} ({os.path.getsize(REFERENCE) / 1e3:.0f} kB)")
