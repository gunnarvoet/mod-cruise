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
from modcruise.grid import GridError, Window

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


def tiles_cover(box: Sequence[float], z: int) -> list[float]:
    """The west, east, south, north extent of every tile at zoom ``z`` that intersects a box."""
    bounds = [tile_bounds(z, x, y) for x, y in tiles_for_box(box, z)]
    return [
        min(b[0] for b in bounds),
        max(b[1] for b in bounds),
        min(b[2] for b in bounds),
        max(b[3] for b in bounds),
    ]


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


def _unwrapped_lons(grid: _Grid) -> np.ndarray:
    """The grid's longitude nodes in one contiguous frame, in the grid's node order.

    Nodes are normalized to [-180, 180). A regional grid whose nodes reach 180 then has
    its 180 node at -180, far from the rest: those nodes (at or below the big gap) get 360
    added back, so a grid stored 170 to 180 stays 170 to 180. A grid that crosses 180 is
    refused: every tile, cover, and window would need the frame beyond 180.
    """
    norm = geo.normalize_lons(grid.lon_nodes)
    step = grid.half_dlon * 2.0
    if norm.size < 2 or step <= 0:
        return norm
    s = np.sort(norm)
    gaps = np.diff(s)
    k = int(gaps.argmax())
    if gaps[k] <= 3.0 * step:
        return norm
    out = norm.copy()
    out[out <= s[k]] += 360.0
    if out.max() > 180.0 + grid.half_dlon * (1 + 1e-9):
        if s[0] > -180.0 + step or s[-1] < 180.0 - 2.0 * step:
            # the gap is inside the grid's own range, not at the dateline
            raise GridError(
                f"{grid.name}: longitude nodes jump {gaps[k]:g} degrees between {s[k]:g} "
                f"and {s[k + 1]:g}; not a regular grid"
            )
        raise GridError(
            f"{grid.name}: regional grid crosses the antimeridian; the basemap builder "
            "supports grids ending at 180 but not crossing it"
        )
    return out


def load_window(grid: _Grid, box: Sequence[float] | None = None, stride: int = 1) -> Window | None:
    """Read the nodes of a grid inside a box, every ``stride``-th one, as elevation."""
    lat_nodes = grid.lat_nodes
    lon_norm = _unwrapped_lons(grid)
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
    lon = lon_norm[j]
    # a strided selection may already close the globe (stride not dividing the columns)
    closed = lon.max() - lon.min() + 2.0 * grid.half_dlon * stride >= 360.0 - 1e-6
    if box is not None and _is_global(lon_norm, grid) and not closed:
        # one wrapped node beyond each edge, so a box reaching 180 has no nodata strip there
        for idx, pad_lon in _wrap_pads(lon_norm, j, stride):
            z = np.hstack([z, _read_nodes(grid, i, np.array([idx]))])
            lon = np.append(lon, pad_lon)
    if grid.positive_down:
        z = -z
    lat = lat_nodes[i]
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


def _is_global(lon_norm: np.ndarray, grid: _Grid) -> bool:
    return bool(lon_norm.max() - lon_norm.min() + 2.0 * grid.half_dlon >= 360.0 - 1e-6)


def _wrap_pads(lon_norm: np.ndarray, j: np.ndarray, stride: int) -> list[tuple[int, float]]:
    """``(node index, longitude)`` of the node ``stride`` steps beyond each end of ``j``.

    Longitudes are in sorted order around the globe: a pad that wraps past -180 comes back
    with 360 subtracted, one past 180 with 360 added. A node already in ``j`` is no pad.
    """
    n = lon_norm.size
    order = np.argsort(lon_norm)
    rank = np.empty(n, dtype=int)
    rank[order] = np.arange(n)
    chosen = set(int(x) for x in j)
    ranks = np.sort(rank[j])
    pads = []
    lo = int((ranks[0] - stride) % n)
    if int(order[lo]) not in chosen:
        shift = 360.0 if lo > ranks[0] else 0.0  # wrapped past -180
        pads.append((int(order[lo]), float(lon_norm[order[lo]]) - shift))
    hi = int((ranks[-1] + stride) % n)
    if int(order[hi]) not in chosen:
        shift = 360.0 if hi < ranks[-1] else 0.0  # wrapped past 180
        pads.append((int(order[hi]), float(lon_norm[order[hi]]) + shift))
    return pads


def _wraps(window: Window) -> bool:
    """Whether a window closes the globe, so sampling wraps between its last and first node."""
    span = window.lon[-1] - window.lon[0] + 2.0 * window.half_dlon
    return bool(span >= 360.0 - 1e-6)


def _bracket(
    nodes: np.ndarray, q: np.ndarray, tol: float, wrap: bool
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Bracketing node indices and the fraction between them for each query.

    Returns ``(i0, i1, f, ok)``. Inside the node range ``f`` is in ``[0, 1]``.
    Beyond the outer nodes the query snaps to the end node when it lies
    within ``tol`` of it, else ``ok`` is false. With ``wrap`` the longitude
    cycle closes between the last and the first node.
    """
    n = nodes.size
    q = np.asarray(q, dtype=float)
    if n == 1:
        ok = np.abs(nodes[0] - q) <= tol * (1 + 1e-9)
        if wrap:
            ok = np.abs(((nodes[0] - q + 180.0) % 360.0) - 180.0) <= tol * (1 + 1e-9)
        zeros = np.zeros(q.shape, dtype=int)
        return zeros, zeros, np.zeros(q.shape), ok
    ext = nodes
    if wrap:
        ext = np.append(nodes, nodes[0] + 360.0)
        q = np.where(q < nodes[0], q + 360.0, q)
    k = np.clip(np.searchsorted(ext, q, side="right") - 1, 0, ext.size - 2)
    lo, hi = ext[k], ext[k + 1]
    f = (q - lo) / (hi - lo)
    ok = (f >= 0.0) & (f <= 1.0)
    below = q < ext[0]
    above = q > ext[-1]
    ok |= below & (ext[0] - q <= tol * (1 + 1e-9))
    ok |= above & (q - ext[-1] <= tol * (1 + 1e-9))
    f = np.clip(f, 0.0, 1.0)
    i0, i1 = k, k + 1
    if wrap:
        i1 = np.where(i1 == n, 0, i1)
    return i0, i1, f, ok


def sample(window: Window, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """Bilinear elevation on a lat by lon raster, NaN beyond the window.

    A cell with a missing corner falls back to the valid corner with the
    largest weight, so coverage edges stay sharp instead of bleeding NaN.
    """
    # only a window that closes the globe wraps; a regional window ends at its edges
    wrap = _wraps(window)
    i0, i1, fi, oki = _bracket(window.lat, lats, window.half_dlat, wrap=False)
    j0, j1, fj, okj = _bracket(window.lon, lons, window.half_dlon, wrap=wrap)
    z = window.z
    corners = np.stack(
        [z[np.ix_(i0, j0)], z[np.ix_(i1, j0)], z[np.ix_(i0, j1)], z[np.ix_(i1, j1)]]
    ).astype(np.float64)
    wi, wj = fi[:, None], fj[None, :]
    weights = np.stack([(1 - wi) * (1 - wj), wi * (1 - wj), (1 - wi) * wj, wi * wj])
    valid = ~np.isnan(corners)
    all_valid = valid.all(axis=0)
    bilinear = np.nansum(corners * weights, axis=0)
    best = (weights * valid).argmax(axis=0)
    fallback = np.take_along_axis(corners, best[None], axis=0)[0]
    out = np.where(all_valid, bilinear, fallback).astype(np.float32)
    out[~(valid.any(axis=0))] = np.nan
    out[~(oki[:, None] & okj[None, :])] = np.nan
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
    if not grids:
        raise GridError("no bathymetry grids in cruise.toml")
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
    global grid fills the rest; without it only the global grid is sampled. A
    tile no grid has values in comes back all NaN, which encodes as nodata.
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
        raise GridError("no regional grid to take the basemap box from; set basemap.box")
    lons = np.concatenate([_unwrapped_lons(g) for g in regs])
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
        # box tiles extend past the box, so the windows cover the whole tiles of the
        # coarsest box zoom; every finer box tile nests inside those
        cover = tiles_cover(box, cfg.global_max_zoom + 1)
        regional_windows = [w for w in (load_window(g, cover) for g in regs) if w is not None]
        fine = load_window(glob, cover)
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
