"""Validation helpers used by the bundled landlab Model code.

Self-contained versions of the ``requireit`` functions that landlab 2.12's
core/model*.py and component_utils.py call (same signatures and behaviour,
raising ValueError / TypeError). Bundled because landlab 2.11 ships an older
requireit without some of them (e.g. require_sorted).
"""

from __future__ import annotations

import numpy as np


def _label(name):
    return f"{name}" if name else "value"


def require_between(value, a_min=None, a_max=None, *, inclusive_min=True, inclusive_max=True, name=None):
    arr = np.asarray(value)
    if a_min is not None:
        bad = arr < a_min if inclusive_min else arr <= a_min
        if np.any(bad):
            raise ValueError(f"{_label(name)} must be {'>=' if inclusive_min else '>'} {a_min}")
    if a_max is not None:
        bad = arr > a_max if inclusive_max else arr >= a_max
        if np.any(bad):
            raise ValueError(f"{_label(name)} must be {'<=' if inclusive_max else '<'} {a_max}")
    return value


def require_contains(collection, *, required=None, name=None):
    missing = [k for k in (required or ()) if k not in collection]
    if missing:
        raise ValueError(f"{_label(name)} is missing required entries: {', '.join(map(str, missing))}")
    return collection


def require_less_than(value, upper, *, name=None):
    if not np.all(np.asarray(value) < upper):
        raise ValueError(f"{_label(name)} must be less than {upper}")
    return value


def require_positive(value, name=None):
    if not np.all(np.asarray(value) > 0):
        raise ValueError(f"{_label(name)} must be positive")
    return value


def require_nonnegative(value, name=None):
    if not np.all(np.asarray(value) >= 0):
        raise ValueError(f"{_label(name)} must be non-negative")
    return value


def require_sorted(value, *, strict=False, name=None):
    arr = np.asarray(value)
    if arr.size > 1:
        d = np.diff(arr)
        if np.any(d <= 0) if strict else np.any(d < 0):
            raise ValueError(f"{_label(name)} must be {'strictly ' if strict else ''}increasing")
    return value


def require_one_of(value, *, allowed, name=None):
    allowed = tuple(allowed)
    if value not in allowed:
        raise ValueError(f"{_label(name)} must be one of {', '.join(map(repr, allowed))} (got {value!r})")
    return value


def require_instance(value, types, *, name=None):
    if not isinstance(value, types):
        raise TypeError(f"{_label(name)} must be of type {types} (got {type(value).__name__})")
    return value
