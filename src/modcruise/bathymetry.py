"""Depth lookup from one or more bathymetry grids.

Grids are regular latitude-longitude netCDF files with coordinates named
``lat`` and ``lon``. Longitudes may use either the ``[-180, 180)`` or the
``[0, 360)`` convention. Grids are opened lazily and never loaded whole.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import xarray as xr

from modcruise.models import Mooring, Plan, Station


@dataclass
class _Grid:
    da: xr.DataArray
    lon360: bool
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float
    half_dlat: float
    half_dlon: float


class Bathymetry:
    """Nearest-node depth lookup over an ordered list of grids.

    Parameters
    ----------
    paths : sequence of Path
        Grid files in priority order, finest first.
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
        self.positive_down = positive_down
        self._grids: list[_Grid] = []
        for p in paths:
            da = xr.open_dataset(p)[var]
            lat = da["lat"].values
            lon = da["lon"].values
            dlat = float(np.abs(np.diff(lat)).min()) if lat.size > 1 else 0.0
            dlon = float(np.abs(np.diff(lon)).min()) if lon.size > 1 else 0.0
            self._grids.append(
                _Grid(
                    da=da,
                    lon360=bool(lon.max() > 180.0),
                    lat_min=float(lat.min()),
                    lat_max=float(lat.max()),
                    lon_min=float(lon.min()),
                    lon_max=float(lon.max()),
                    half_dlat=dlat / 2,
                    half_dlon=dlon / 2,
                )
            )

    def depth(self, lat: float, lon: float) -> float | None:
        """Depth in m positive downward at the nearest node of the first covering grid.

        Returns ``None`` when no grid covers the point or every covering grid
        has a missing value there. A value above sea level comes back negative.
        """
        for g in self._grids:
            q_lon = lon % 360.0 if g.lon360 else ((lon + 180.0) % 360.0) - 180.0
            if not (g.lat_min - g.half_dlat <= lat <= g.lat_max + g.half_dlat):
                continue
            if not (g.lon_min - g.half_dlon <= q_lon <= g.lon_max + g.half_dlon):
                continue
            z = float(g.da.sel(lat=lat, lon=q_lon, method="nearest").values)
            if np.isnan(z):
                continue
            return z if self.positive_down else -z
        return None

    def depths(self, lats: Sequence[float], lons: Sequence[float]) -> np.ndarray:
        """Vectorized :meth:`depth`, with ``nan`` where no grid covers a point."""
        out = [self.depth(float(a), float(b)) for a, b in zip(lats, lons, strict=True)]
        return np.array([np.nan if d is None else d for d in out], dtype=float)


def fill_depths(plan: Plan, bathy: Bathymetry) -> Plan:
    """Return a copy of the plan with grid depths filled in.

    Stations and moorings with ``depth_source == "grid"`` or no depth get
    the grid value. Items with ``depth_source == "user"`` keep their depth.
    """
    items = []
    for it in plan.items:
        if isinstance(it, Station | Mooring) and (it.depth_source == "grid" or it.depth is None):
            d = bathy.depth(it.position.lat, it.position.lon)
            it = it.model_copy(update={"depth": d, "depth_source": "grid"})
        items.append(it)
    return plan.model_copy(update={"items": items})
