"""Gray, blue-white-red, and jet lookup tables for globe textures."""

from __future__ import annotations

import numpy as np

CMAP_NAMES = ("gray", "bwr", "jet")

_STOPS: dict[str, list[tuple[float, tuple[int, int, int]]]] = {
    "gray": [(0.0, (0, 0, 0)), (1.0, (255, 255, 255))],
    "bwr": [(0.0, (0, 40, 255)), (0.5, (255, 255, 255)), (1.0, (220, 20, 30))],
    "jet": [
        (0.00, (0, 0, 128)),
        (0.15, (0, 0, 255)),
        (0.35, (0, 255, 255)),
        (0.50, (0, 255, 0)),
        (0.65, (255, 255, 0)),
        (0.85, (255, 0, 0)),
        (1.00, (128, 0, 0)),
    ],
}

_LUTS: dict[str, np.ndarray] = {}


def normalize_cmap(name: str | None) -> str:
    key = (name or "jet").strip().lower()
    if key in {"grey", "grays", "greys"}:
        key = "gray"
    if key not in _STOPS:
        key = "jet"
    return key


def _lerp(a: tuple[int, int, int], b: tuple[int, int, int], u: float) -> tuple[int, int, int]:
    return (
        int(a[0] + u * (b[0] - a[0])),
        int(a[1] + u * (b[1] - a[1])),
        int(a[2] + u * (b[2] - a[2])),
    )


def lut(name: str) -> np.ndarray:
    key = normalize_cmap(name)
    cached = _LUTS.get(key)
    if cached is not None:
        return cached
    stops = _STOPS[key]
    rgb = np.zeros((256, 3), dtype=np.uint8)
    for i in range(256):
        t = i / 255.0
        lo, hi = stops[0], stops[-1]
        for left, right in zip(stops, stops[1:]):
            if left[0] <= t <= right[0]:
                lo, hi = left, right
                break
        span = hi[0] - lo[0]
        u = 0.0 if span == 0 else (t - lo[0]) / span
        rgb[i] = _lerp(lo[1], hi[1], u)
    _LUTS[key] = rgb
    return rgb


def scale(values: np.ndarray, name: str) -> tuple[float, float]:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return 0.0, 1.0
    vmin = float(np.min(finite))
    vmax = float(np.max(finite))
    if normalize_cmap(name) == "bwr" and vmin < 0.0 < vmax:
        limit = max(abs(vmin), abs(vmax))
        return -limit, limit
    if vmin == vmax:
        return vmin, vmin + 1.0
    return vmin, vmax


def colorize(values: np.ndarray, name: str) -> tuple[np.ndarray, float, float]:
    """North-up RGBA8. ``values`` is south-to-north (row 0 = 90°S)."""
    south = np.asarray(values, dtype=np.float32)
    north = np.flipud(south)
    vmin, vmax = scale(south, name)
    span_v = vmax - vmin if vmax != vmin else 1.0
    idx = np.rint((north - vmin) / span_v * 255.0)
    idx = np.clip(np.nan_to_num(idx, nan=0.0), 0, 255).astype(np.int32)
    out = np.zeros(north.shape + (4,), dtype=np.uint8)
    out[..., :3] = lut(name)[idx]
    out[..., 3] = 230
    out[~np.isfinite(north), 3] = 0
    return out, vmin, vmax


def north_up(values: np.ndarray) -> np.ndarray:
    return np.flipud(np.asarray(values, dtype=np.float32))
