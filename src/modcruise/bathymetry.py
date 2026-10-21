"""Depth lookup from one or more bathymetry grids.

Grids are regular latitude-longitude netCDF files. Coordinate names are
detected from ``lat``, ``latitude``, ``y`` and ``lon``, ``longitude``, ``x``.
Longitudes may use either the ``[-180, 180)`` or the ``[0, 360)`` convention.
Grids are opened lazily and never loaded whole.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import xarray as xr
from contourpy import LineType, contour_generator

from modcruise import geo
from modcruise.models import GridSpec, Mooring, Plan, Station

ISOBATH_MAX_NODES = 1_000_000
"""Nodes a contour window may hold before it is subsampled, keeping the editor's view fast."""
# Bathymetry grids are operator-configured files, so plain "y" and "x" are accepted as
# geographic axes here. grid.LAT_NAMES (the layer reader) must not: a projected x/y
# file dropped into layers/ has to be refused, and it adds model names like nav_lat.
LAT_NAMES = ("lat", "latitude", "y")
LON_NAMES = ("lon", "longitude", "x")


@dataclass
class _Grid:
    name: str
    da: xr.DataArray
    lat_name: str
    lon_name: str
    positive_down: bool
    lat_nodes: np.ndarray
    lon_nodes: np.ndarray
    lat_min: float
    lat_max: float
    half_dlat: float
    half_dlon: float

    def covers_lat(self, lat: float) -> bool:
        tol = self.half_dlat * (1 + 1e-9)
        return self.lat_min - tol <= lat <= self.lat_max + tol

    def lon_index(self, lon: float) -> int | None:
        """Index of the nearest longitude node, wrapped, or ``None`` beyond half a step."""
        dlon = np.abs(((self.lon_nodes - lon + 180.0) % 360.0) - 180.0)
        j = int(dlon.argmin())
        return None if dlon[j] > self.half_dlon * (1 + 1e-9) else j

    def depth_at(self, lat: float, lon: float) -> float | None:
        if not self.covers_lat(lat):
            return None
        j = self.lon_index(lon)
        if j is None:
            return None
        z = float(
            self.da.isel({self.lon_name: j}).sel({self.lat_name: lat}, method="nearest").values
        )
        if np.isnan(z):
            return None
        return z if self.positive_down else -z


def _detect(da: xr.DataArray, names: Sequence[str], path: Path) -> str:
    for n in names:
        if n in da.coords:
            return n
    raise ValueError(f"{path}: no coordinate named one of {', '.join(names)}")


def _open(name: str, path: Path, var: str, positive_down: bool) -> _Grid:
    da = xr.open_dataset(path)[var]
    lat_name = _detect(da, LAT_NAMES, path)
    lon_name = _detect(da, LON_NAMES, path)
    lat = np.asarray(da[lat_name].values, dtype=float)
    lon = np.asarray(da[lon_name].values, dtype=float)
    dlat = float(np.abs(np.diff(lat)).min()) if lat.size > 1 else 0.0
    dlon = float(np.abs(np.diff(lon)).min()) if lon.size > 1 else 0.0
    return _Grid(
        name=name,
        da=da,
        lat_name=lat_name,
        lon_name=lon_name,
        positive_down=positive_down,
        lat_nodes=lat,
        lon_nodes=lon,
        lat_min=float(lat.min()),
        lat_max=float(lat.max()),
        half_dlat=dlat / 2,
        half_dlon=dlon / 2,
    )


class Bathymetry:
    """Nearest-node depth lookup over an ordered list of grids.

    Parameters
    ----------
    paths : sequence of Path
        Grid files in priority order, finest first. Each grid is named by
        its file stem; use :meth:`from_specs` for explicit names and
        per-grid variables.
    var : str
        Name of the elevation variable.
    positive_down : bool
        ``True`` when the variable is depth positive downward; the default
        is elevation negative below sea level, as in SRTM15+.

    Examples
    --------
    >>> b = Bathymetry([Path("SRTM15_V2.6.nc")])  # doctest: +SKIP
    >>> b.depth(36.0, -28.0)  # doctest: +SKIP
    3317.27
    """

    def __init__(self, paths: Sequence[Path], var: str = "z", positive_down: bool = False) -> None:
        self._grids: list[_Grid] = [_open(Path(p).stem, Path(p), var, positive_down) for p in paths]
        #: Name of the global grid; the last grid when none is marked global.
        self.global_name: str | None = self._grids[-1].name if self._grids else None

    @classmethod
    def from_specs(cls, specs: Sequence[GridSpec], root: Path) -> "Bathymetry":
        """Open the grids of a cruise configuration, relative paths against ``root``."""
        b = cls.__new__(cls)
        b._grids = []
        b.global_name = None
        for g in specs:
            path = g.path if g.path.is_absolute() else Path(root) / g.path
            b._grids.append(_open(g.name, path, g.var, g.positive_down))
            if g.global_:
                b.global_name = g.name
        if b.global_name is None and b._grids:
            b.global_name = b._grids[-1].name
        return b

    @property
    def names(self) -> list[str]:
        """Grid names in priority order."""
        return [g.name for g in self._grids]

    def lookup(self, lat: float, lon: float) -> tuple[float, str] | None:
        """Depth in m positive downward and the name of the first grid that answers.

        Returns ``None`` when no grid covers the point or every covering grid
        has a missing value there. A value above sea level comes back negative.
        """
        for g in self._grids:
            d = g.depth_at(lat, lon)
            if d is not None:
                return d, g.name
        return None

    def depth(self, lat: float, lon: float) -> float | None:
        """Depth of :meth:`lookup` without the grid name."""
        hit = self.lookup(lat, lon)
        return None if hit is None else hit[0]

    def depths(self, lats: Sequence[float], lons: Sequence[float]) -> np.ndarray:
        """Vectorized :meth:`depth`, with ``nan`` where no grid covers a point."""
        out = [self.depth(float(a), float(b)) for a, b in zip(lats, lons, strict=True)]
        return np.array([np.nan if d is None else d for d in out], dtype=float)

    def profile(
        self, lat1: float, lon1: float, lat2: float, lon2: float, n: int
    ) -> list[tuple[float, float, float | None, str | None]]:
        """Depth at ``n`` points along the great circle between two points.

        Returns
        -------
        list of tuple
            ``(lat, lon, depth, grid)`` per point; ``depth`` and ``grid`` are
            ``None`` where no grid answers.
        """
        out = []
        for k in range(n):
            f = 0.0 if n == 1 else k / (n - 1)
            lat, lon = geo.intermediate(lat1, lon1, lat2, lon2, f)
            hit = self.lookup(lat, lon)
            out.append((lat, lon) + ((None, None) if hit is None else hit))
        return out

    def _window(self, g: _Grid, west: float, east: float, south: float, north: float):
        """Node indices of a grid inside a box, with longitudes wrapped to the box."""
        lat_ok = (g.lat_nodes >= south) & (g.lat_nodes <= north)
        lon_wrapped = ((g.lon_nodes - west) % 360.0) + west
        lon_ok = (lon_wrapped >= west) & (lon_wrapped <= east)
        i = np.flatnonzero(lat_ok)
        j = np.flatnonzero(lon_ok)
        return i, j, lon_wrapped

    def isobath(
        self, depth_m: float, west: float, east: float, south: float, north: float
    ) -> list[np.ndarray]:
        """Contour lines of one depth inside a box, from the finest grid that has any.

        Returns
        -------
        list of ndarray
            Each ``(n, 2)`` array holds ``(lon, lat)`` vertices of one line.
        """
        for g in self._grids:
            i, j, lon_wrapped = self._window(g, west, east, south, north)
            if i.size * j.size > ISOBATH_MAX_NODES:
                stride = int(np.ceil(np.sqrt(i.size * j.size / ISOBATH_MAX_NODES)))
                i, j = i[::stride], j[::stride]
            if i.size < 2 or j.size < 2:
                continue
            z = g.da.isel({g.lat_name: i, g.lon_name: j}).values.astype(float)
            z = z if g.positive_down else -z
            order = np.argsort(lon_wrapped[j])
            lon = lon_wrapped[j][order]
            lat = g.lat_nodes[i]
            z = z[:, order] if g.da.dims.index(g.lat_name) == 0 else z[order, :].T
            if np.all(np.isnan(z)):
                continue
            gen = contour_generator(lon, lat, z, line_type=LineType.Separate)
            lines = [np.asarray(ln) for ln in gen.lines(depth_m) if len(ln) > 1]
            if lines:
                return lines
        return []

    def snap(
        self, lat: float, lon: float, depth_m: float, radius_nm: float
    ) -> tuple[float, float] | None:
        """Nearest vertex of the ``depth_m`` isobath within ``radius_nm``, or ``None``."""
        dlat = radius_nm / geo.NM_PER_DEG
        dlon = dlat / max(np.cos(np.radians(lat)), 1e-6)
        best = None
        best_d = radius_nm
        for line in self.isobath(depth_m, lon - dlon, lon + dlon, lat - dlat, lat + dlat):
            for vlon, vlat in line:
                d = geo.distance_nm(lat, lon, float(vlat), float(vlon))
                if d <= best_d:
                    best, best_d = (float(vlat), float(vlon)), d
        return best


def fill_depths(plan: Plan, bathy: Bathymetry) -> Plan:
    """Return a copy of the plan with grid depths and their grid names filled in.

    Stations and moorings with ``depth_source == "grid"`` or no depth get
    the grid value. Items with ``depth_source == "user"`` keep their depth,
    and so does any item at a position no grid covers.
    """
    items = []
    for it in plan.items:
        if isinstance(it, Station | Mooring) and (it.depth_source == "grid" or it.depth is None):
            hit = bathy.lookup(it.position.lat, it.position.lon)
            if hit is not None:
                it = it.model_copy(
                    update={"depth": hit[0], "depth_source": "grid", "depth_grid": hit[1]}
                )
        items.append(it)
    return plan.model_copy(update={"items": items})
