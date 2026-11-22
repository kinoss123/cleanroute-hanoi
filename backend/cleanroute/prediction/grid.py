"""Spatial and temporal interpolation rules (must match Core A's implementation).

Spatial: bilinear interpolation between the four surrounding cell centres.
  * Points up to half a cell outside the outermost centres are clamped to the edge.
  * Points further outside the grid -> NaN (no prediction).
  * NaN neighbours are dropped and the remaining weights renormalised; if all
    four neighbours are NaN the result is NaN.
Temporal: linear interpolation between the two bracketing forecast steps.
  * Before the first step -> first step; after the last step -> last step and the
    caller is told the time is beyond the horizon.
"""
from __future__ import annotations

import bisect

import numpy as np

from .base import GridSpec


def bilinear(spec: GridSpec, values: np.ndarray, lats, lons) -> np.ndarray:
    lats = np.asarray(lats, dtype=np.float64)
    lons = np.asarray(lons, dtype=np.float64)
    fr = (lats - spec.lat0) / spec.dlat
    fc = (lons - spec.lon0) / spec.dlon
    outside = (fr < -0.5) | (fr > spec.nrows - 0.5) | (fc < -0.5) | (fc > spec.ncols - 0.5)
    fr = np.clip(fr, 0, spec.nrows - 1)
    fc = np.clip(fc, 0, spec.ncols - 1)
    r0 = np.minimum(np.floor(fr).astype(np.int64), max(spec.nrows - 2, 0))
    c0 = np.minimum(np.floor(fc).astype(np.int64), max(spec.ncols - 2, 0))
    r1 = np.minimum(r0 + 1, spec.nrows - 1)
    c1 = np.minimum(c0 + 1, spec.ncols - 1)
    wr = fr - r0
    wc = fc - c0
    v = values.astype(np.float64)
    corners = (
        (v[r0, c0], (1 - wr) * (1 - wc)),
        (v[r0, c1], (1 - wr) * wc),
        (v[r1, c0], wr * (1 - wc)),
        (v[r1, c1], wr * wc),
    )
    num = np.zeros_like(fr)
    den = np.zeros_like(fr)
    for val, w in corners:
        ok = ~np.isnan(val)
        num += np.where(ok, val * w, 0.0)
        den += np.where(ok, w, 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(den > 1e-9, num / den, np.nan)
    out[outside] = np.nan
    return out


def time_weights(step_epochs: list[float], t: float) -> tuple[int, int, float, bool]:
    """Return (k0, k1, w1, beyond_horizon) so that value = (1-w1)*v[k0] + w1*v[k1]."""
    n = len(step_epochs)
    if n == 1 or t <= step_epochs[0]:
        return 0, 0, 0.0, False
    if t >= step_epochs[-1]:
        return n - 1, n - 1, 0.0, t > step_epochs[-1] + 1
    k1 = bisect.bisect_right(step_epochs, t)
    k0 = k1 - 1
    w1 = (t - step_epochs[k0]) / (step_epochs[k1] - step_epochs[k0])
    return k0, k1, w1, False
