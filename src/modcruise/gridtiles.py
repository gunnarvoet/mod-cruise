"""Grid layer tiles: a slice rendered through a colormap, and the value under a point.

Tiles are 256 by 256 RGBA PNGs in Web Mercator, nodata and out-of-bounds pixels
transparent. Opacity is applied in the browser. Slices are held in one bounded
cache across layers so viewers stepping through time do not re-read the file.
"""

import io
import threading
from collections import OrderedDict
from collections.abc import Callable

import numpy as np
from matplotlib import colormaps
from matplotlib.colors import to_hex
from PIL import Image

from modcruise.basemap import TILE, _bracket, _wraps, pixel_centers, sample, tile_bounds
from modcruise.grid import GridInfo, Window


def grid_stops(cmap: str, n: int = 32) -> list[list]:
    """``[[fraction, "#rrggbb"], ...]`` sampling a matplotlib colormap at ``n`` points."""
    cm = colormaps[cmap]
    return [[k / (n - 1), to_hex(cm(k / (n - 1)))] for k in range(n)]


def _png(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG", compress_level=1)
    return buf.getvalue()


TRANSPARENT_TILE: bytes = _png(np.zeros((TILE, TILE, 4), dtype=np.uint8))
"""One fully transparent tile, served for every tile outside a layer's bounds."""


def tile_intersects(z: int, x: int, y: int, bounds: tuple[float, float, float, float]) -> bool:
    """Whether a tile overlaps ``bounds`` given as west, south, east, north."""
    west, east, south, north = tile_bounds(z, x, y)
    bw, bs, be, bn = bounds
    return west < be and east > bw and south < bn and north > bs


def sample_nearest(window: Window, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """The nearest node's value on a lat by lon raster, NaN beyond half a step past the edge."""
    i0, i1, fi, oki = _bracket(window.lat, np.asarray(lats, dtype=float), window.half_dlat, False)
    j0, j1, fj, okj = _bracket(
        window.lon, np.asarray(lons, dtype=float), window.half_dlon, _wraps(window)
    )
    i = np.where(fi < 0.5, i0, i1)
    j = np.where(fj < 0.5, j0, j1)
    out = window.z[np.ix_(i, j)].astype(np.float32)
    out[~(oki[:, None] & okj[None, :])] = np.nan
    return out


def _sample(window: Window, lats: np.ndarray, lons: np.ndarray, interp: str) -> np.ndarray:
    if interp == "nearest":
        return sample_nearest(window, lats, lons)
    return sample(window, lats, lons)


def render_tile(window: Window, z: int, x: int, y: int, info: GridInfo) -> bytes:
    """One tile of ``window`` colored by ``info``'s colormap and range, as PNG bytes."""
    if not tile_intersects(z, x, y, info.bounds):
        return TRANSPARENT_TILE
    lats, lons = pixel_centers(z, x, y)
    values = _sample(window, lats, lons, info.interp)
    valid = np.isfinite(values)
    span = info.vmax - info.vmin
    frac = np.clip((np.nan_to_num(values) - info.vmin) / (span if span else 1.0), 0.0, 1.0)
    rgba = (colormaps[info.cmap](frac) * 255).round().astype(np.uint8)
    rgba[..., 3] = np.where(valid, 255, 0)
    return _png(rgba)


def value_at(window: Window, lat: float, lon: float, interp: str) -> float | None:
    """The value under a point, ``None`` outside the grid or on nodata."""
    v = _sample(window, np.array([lat], dtype=float), np.array([lon], dtype=float), interp)[0, 0]
    return None if not np.isfinite(v) else float(v)


class SliceCache:
    """Slices held in memory across layers, least recently used out, bounded in bytes."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = int(max_bytes)
        self.bytes_used = 0
        self._items: OrderedDict[tuple, Window] = OrderedDict()
        self._lock = threading.Lock()
        self._loading: dict[tuple, threading.Lock] = {}

    def get(self, key: tuple, load: Callable[[], Window]) -> Window:
        """The window for ``key``, loading and keeping it when absent.

        Concurrent misses on one key (a burst of tile requests for a layer that just
        appeared) wait for the first load instead of each loading the slice.
        """
        with self._lock:
            w = self._items.get(key)
            if w is not None:
                self._items.move_to_end(key)
                return w
            gate = self._loading.setdefault(key, threading.Lock())
        with gate:
            with self._lock:
                w = self._items.get(key)
                if w is not None:
                    self._items.move_to_end(key)
                    return w
            w = load()
            size = int(w.z.nbytes)
            with self._lock:
                self._loading.pop(key, None)
                if size > self.max_bytes:
                    return w
                while self._items and self.bytes_used + size > self.max_bytes:
                    _, old = self._items.popitem(last=False)
                    self.bytes_used -= int(old.z.nbytes)
                self._items[key] = w
                self.bytes_used += size
        return w

    def drop(self, prefix: tuple) -> None:
        """Forget every key that starts with ``prefix``."""
        with self._lock:
            for key in [k for k in self._items if k[: len(prefix)] == prefix]:
                self.bytes_used -= int(self._items.pop(key).z.nbytes)
