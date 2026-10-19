"""Basemap terrain tiles.

One Terrain-RGB tile set in Web Mercator: the globe at low zoom from the
global grid, a regional box at high zoom from every grid with the finest
covering grid winning per pixel. Tiles are 256 by 256 PNGs under
``basemap/terrain/{z}/{x}/{y}.png`` and are decoded in the browser as
``elevation = -10000 + (R * 65536 + G * 256 + B) * 0.1``.
"""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np
from matplotlib import colormaps
from matplotlib.colors import to_hex
from PIL import Image

from modcruise import geo
from modcruise.bathymetry import Bathymetry, _Grid
from modcruise.cruise import Cruise, _write_toml

TILE = 256
MAX_LAT = 85.05112878
NODATA = -10000.0
"""Elevation written where no grid has a value; the lowest value the encoding holds."""
LAND_COLOR = "#c8c0a8"
BOX_MARGIN_DEG = 0.2

# tile arithmetic ---------------------------------------------------------


def _lat_to_y(lat: float, n: int) -> float:
    phi = math.radians(lat)
    return (1.0 - math.log(math.tan(phi) + 1.0 / math.cos(phi)) / math.pi) / 2.0 * n


def _y_to_lat(y, n: int):
    return np.degrees(np.arctan(np.sinh(np.pi * (1.0 - 2.0 * np.asarray(y, dtype=float) / n))))


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """West, east, south, north edges of a tile in degrees."""
    n = 2**z
    west = x / n * 360.0 - 180.0
    east = (x + 1) / n * 360.0 - 180.0
    return west, east, float(_y_to_lat(y + 1, n)), float(_y_to_lat(y, n))


def tiles_for_box(box: Sequence[float], z: int) -> list[tuple[int, int]]:
    """The ``(x, y)`` tiles at zoom ``z`` that intersect a west, east, south, north box."""
    west, east, south, north = box
    n = 2**z
    x0 = max(0, math.floor((west + 180.0) / 360.0 * n))
    x1 = min(n - 1, math.floor((east + 180.0) / 360.0 * n))
    y0 = max(0, math.floor(_lat_to_y(min(north, MAX_LAT), n)))
    y1 = min(n - 1, math.floor(_lat_to_y(max(south, -MAX_LAT), n)))
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def pixel_centers(z: int, x: int, y: int) -> tuple[np.ndarray, np.ndarray]:
    """Latitudes (north to south) and longitudes (west to east) of a tile's pixel centers."""
    n = 2**z
    px = (np.arange(TILE) + 0.5) / TILE
    lons = (x + px) / n * 360.0 - 180.0
    lats = _y_to_lat(y + px, n)
    return lats, lons


# encoding ----------------------------------------------------------------


def encode_terrain_rgb(elev: np.ndarray) -> np.ndarray:
    """Terrain-RGB bytes ``(rows, cols, 3)`` for an elevation array; NaN becomes ``NODATA``."""
    e = np.where(np.isnan(elev), NODATA, elev)
    v = np.clip(np.round((e + 10000.0) / 0.1), 0, 2**24 - 1).astype(np.uint32)
    return np.stack([v >> 16, (v >> 8) & 255, v & 255], axis=-1).astype(np.uint8)


def decode_terrain_rgb(rgb: np.ndarray) -> np.ndarray:
    """Elevation from Terrain-RGB bytes."""
    r, g, b = (rgb[..., k].astype(np.float64) for k in range(3))
    return -10000.0 + (r * 65536.0 + g * 256.0 + b) * 0.1


# grid windows ------------------------------------------------------------


@dataclass
class Window:
    """Part of a grid in memory: ascending latitude and normalized ascending longitude."""

    lat: np.ndarray
    lon: np.ndarray
    z: np.ndarray
    half_dlat: float
    half_dlon: float


BLOCK_BYTES = 4e8
"""Target size of one contiguous read when a grid is read in row blocks."""


def _read_nodes(grid: _Grid, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    """Values at node rows ``i`` and columns ``j``, read in contiguous row blocks.

    Strided or index-array reads of a chunked netCDF variable are very slow and,
    through xarray, can materialize the whole variable. Contiguous hyperslabs
    of a few hundred megabytes followed by numpy indexing read the 6.5 GB
    SRTM15+ grid in well under a minute.
    """
    j0, j1 = int(j.min()), int(j.max()) + 1
    ncols = j1 - j0
    block = max(1, int(BLOCK_BYTES // (ncols * 4)))
    out = np.empty((i.size, j.size), dtype=np.float32)
    lat_dim_first = grid.da.dims.index(grid.lat_name) < grid.da.dims.index(grid.lon_name)
    i0, i1 = int(i.min()), int(i.max()) + 1
    for k0 in range(i0, i1, block):
        k1 = min(k0 + block, i1)
        rows_here = (i >= k0) & (i < k1)
        if not rows_here.any():
            continue
        sel = grid.da.isel({grid.lat_name: slice(k0, k1), grid.lon_name: slice(j0, j1)})
        full = np.asarray(sel.values, dtype=np.float32)
        if not lat_dim_first:
            full = full.T
        out[rows_here, :] = full[np.ix_(i[rows_here] - k0, j - j0)]
    return out


def load_window(grid: _Grid, box: Sequence[float] | None = None, stride: int = 1) -> Window | None:
    """Read the nodes of a grid inside a box, every ``stride``-th one, as elevation."""
    lat_nodes = grid.lat_nodes
    lon_norm = np.array([geo.normalize_lon(v) for v in grid.lon_nodes])
    if box is None:
        i = np.arange(0, lat_nodes.size, stride)
        j = np.arange(0, lon_norm.size, stride)
    else:
        west, east, south, north = box
        tol_lat, tol_lon = grid.half_dlat * 2.0, grid.half_dlon * 2.0
        i = np.flatnonzero((lat_nodes >= south - tol_lat) & (lat_nodes <= north + tol_lat))
        j = np.flatnonzero((lon_norm >= west - tol_lon) & (lon_norm <= east + tol_lon))
        i, j = i[::stride], j[::stride]
    if i.size == 0 or j.size == 0:
        return None
    z = _read_nodes(grid, i, j)
    if grid.positive_down:
        z = -z
    lat, lon = lat_nodes[i], lon_norm[j]
    if lat.size > 1 and lat[0] > lat[-1]:
        lat, z = lat[::-1], z[::-1, :]
    order = np.argsort(lon)
    return Window(
        lat=lat,
        lon=lon[order],
        z=z[:, order],
        half_dlat=grid.half_dlat * stride,
        half_dlon=grid.half_dlon * stride,
    )


def _nearest(nodes: np.ndarray, q: np.ndarray, tol: float, wrap: bool) -> np.ndarray:
    """Index of the nearest node per query within ``tol``, else -1."""
    if nodes.size == 0:
        return np.full(q.shape, -1)
    k = np.searchsorted(nodes, q)
    cand = [np.clip(k - 1, 0, nodes.size - 1), np.clip(k, 0, nodes.size - 1)]
    dists = [np.abs(nodes[c] - q) for c in cand]
    if wrap:
        dists = [np.abs(((nodes[c] - q + 180.0) % 360.0) - 180.0) for c in cand]
        cand += [np.zeros_like(k), np.full_like(k, nodes.size - 1)]
        dists += [
            np.abs(((nodes[0] - q + 180.0) % 360.0) - 180.0) * np.ones_like(q),
            np.abs(((nodes[-1] - q + 180.0) % 360.0) - 180.0) * np.ones_like(q),
        ]
    cand_a, dist_a = np.stack(cand), np.stack(dists)
    best = dist_a.argmin(axis=0)
    idx = cand_a[best, np.arange(q.size)]
    ok = dist_a[best, np.arange(q.size)] <= tol * (1 + 1e-9)
    return np.where(ok, idx, -1)


def sample(window: Window, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """Nearest-node elevation on a lat by lon raster, NaN beyond the window."""
    i = _nearest(window.lat, np.asarray(lats, dtype=float), window.half_dlat, wrap=False)
    j = _nearest(window.lon, np.asarray(lons, dtype=float), window.half_dlon, wrap=True)
    out = np.full((lats.size, lons.size), np.nan, dtype=np.float32)
    ok = (i >= 0)[:, None] & (j >= 0)[None, :]
    vals = window.z[np.ix_(np.clip(i, 0, None), np.clip(j, 0, None))]
    out[ok] = vals[ok]
    return out


# rendering ---------------------------------------------------------------


@dataclass
class TileCache:
    """Windows reused across tiles: regional grids finest first, then the global grid."""

    regional: list[Window]
    global_fine: Window | None
    global_coarse: Window | None


def _grids(bathy: Bathymetry) -> tuple[list[_Grid], _Grid]:
    grids = bathy._grids
    name = getattr(bathy, "global_name", None)
    g = next((x for x in grids if x.name == name), grids[-1])
    return [x for x in grids if x is not g], g


def _coarse_stride(grid: _Grid, zoom: int) -> int:
    dlon = grid.half_dlon * 2.0
    per_pixel = 360.0 / (TILE * 2**zoom)
    return max(1, math.floor(per_pixel / dlon)) if dlon > 0 else 1


def _cache_for_tile(bathy: Bathymetry, z: int, x: int, y: int, regional: bool) -> TileCache:
    regs, glob = _grids(bathy)
    bounds = tile_bounds(z, x, y)
    stride = _coarse_stride(glob, z)
    if regional:
        windows = [w for w in (load_window(g, bounds) for g in regs) if w is not None]
        return TileCache(windows, load_window(glob, bounds, stride), None)
    return TileCache([], None, load_window(glob, bounds, stride))


def render_tile(
    bathy: Bathymetry, z: int, x: int, y: int, regional: bool, cache: TileCache | None = None
) -> np.ndarray:
    """Elevation ``(256, 256)`` of one tile, north row first.

    With ``regional`` the finest grid with a value wins per pixel and the
    global grid fills the rest; without it only the global grid is sampled.

    Raises
    ------
    ValueError
        When no grid has a value anywhere in the tile.
    """
    if cache is None:
        cache = _cache_for_tile(bathy, z, x, y, regional)
    lats, lons = pixel_centers(z, x, y)
    out = np.full((TILE, TILE), np.nan, dtype=np.float32)
    layers = (cache.regional + [cache.global_fine]) if regional else [cache.global_coarse]
    for w in layers:
        if w is None:
            continue
        hole = np.isnan(out)
        if not hole.any():
            break
        out[hole] = sample(w, lats, lons)[hole]
    if np.isnan(out).all():
        raise ValueError(f"tile {z}/{x}/{y}: no grid covers it")
    return out


def colormap_stops(name: str, n: int = 16) -> list[list]:
    """``[[elevation, "#rrggbb"], ...]`` from -6000 to -1 m by a matplotlib colormap, then land."""
    cmap = colormaps[name]
    stops: list[list] = [
        [-6000.0 + 5999.0 * k / (n - 1), to_hex(cmap(k / (n - 1)))] for k in range(n)
    ]
    return stops + [[0.0, LAND_COLOR], [4000.0, LAND_COLOR]]


# build -------------------------------------------------------------------


def default_box(bathy: Bathymetry) -> list[float]:
    """The union of the regional grids' extents plus a margin, west, east, south, north."""
    regs, _ = _grids(bathy)
    if not regs:
        raise ValueError("no regional grid to take the basemap box from; set basemap.box")
    lons = np.concatenate([[geo.normalize_lon(v) for v in g.lon_nodes] for g in regs])
    lats = np.concatenate([g.lat_nodes for g in regs])
    m = BOX_MARGIN_DEG
    west, east = float(lons.min()) - m, float(lons.max()) + m
    return [west, east, float(lats.min()) - m, float(lats.max()) + m]


def build(
    cruise: Cruise,
    force: bool = False,
    log=print,
    zooms: Iterable[int] | None = None,
) -> dict[int, int]:
    """Write the tile set and manifest into the cruise's ``basemap/`` directory.

    Existing tiles are kept unless ``force``. Returns the tile count per zoom.
    """
    cfg = cruise.config.basemap
    bathy = cruise.bathymetry
    regs, glob = _grids(bathy)
    box = list(cfg.box) if cfg.box is not None else default_box(bathy)
    zoom_list = list(zooms) if zooms is not None else list(range(cfg.max_zoom + 1))
    terrain = cruise.path / "basemap" / "terrain"
    counts: dict[int, int] = {}
    coarse = fine = None
    regional_windows: list[Window] = []
    if any(z <= cfg.global_max_zoom for z in zoom_list):
        coarse = load_window(glob, None, _coarse_stride(glob, cfg.global_max_zoom))
    if any(z > cfg.global_max_zoom for z in zoom_list):
        regional_windows = [w for w in (load_window(g, box) for g in regs) if w is not None]
        fine = load_window(glob, box)
    cache = TileCache(regional_windows, fine, coarse)
    for z in zoom_list:
        regional = z > cfg.global_max_zoom
        tiles = tiles_for_box(box, z) if regional else tiles_for_box([-180, 180, -90, 90], z)
        written = 0
        for x, y in tiles:
            path = terrain / str(z) / str(x) / f"{y}.png"
            if path.exists() and not force:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            rgb = encode_terrain_rgb(render_tile(bathy, z, x, y, regional, cache))
            Image.fromarray(rgb, "RGB").save(path)
            written += 1
        counts[z] = len(tiles)
        log(f"zoom {z}: {len(tiles)} tiles, {written} written")
    _write_toml(
        {
            "box": box,
            "max_zoom": cfg.max_zoom,
            "global_max_zoom": cfg.global_max_zoom,
            "grids": bathy.names,
            "contour_interval_m": cfg.contour_interval_m,
            "thick_contours_m": list(cfg.thick_contours_m),
            "shore_contour_m": cfg.shore_contour_m,
            "colormap": cfg.colormap,
            "built_at": datetime.now(UTC),
        },
        cruise.path / "basemap" / "manifest.toml",
    )
    return counts
