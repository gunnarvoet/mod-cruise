"""Track layer files: underway variables along a ship track from netCDF.

A track layer is one netCDF file beside an optional sidecar ``<name>.toml``. Its
time dimension carries latitude, longitude and one or more numeric variables. The
reader sorts and cleans the points, thins a long record by bin-averaging in time,
chooses a color range per variable, and serves the whole track as one columnar
dict that the browser colors and filters.
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import xarray as xr
from matplotlib import colormaps
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from modcruise import geo
from modcruise.grid import (
    LAT_NAMES,
    LAT_UNITS,
    LON_NAMES,
    LON_UNITS,
    PERCENTILES,
    GridError,
    _find_coord,
    _is_time,
    load_sidecar,
)

DEFAULT_CMAP = "viridis"
DEFAULT_GAP_S = 300.0
TRACK_CMAPS = ("viridis", "plasma", "cividis", "RdYlBu_r", "coolwarm")


class TrackError(GridError):
    """A track file the reader cannot show; the message is what the layer list reports."""


class TrackVarStyle(BaseModel):
    """One ``[vars.<name>]`` table of the sidecar. Every key is optional."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    unit: str | None = None
    cmap: str | None = None
    vmin: float | None = None
    vmax: float | None = None

    @field_validator("cmap")
    @classmethod
    def _known_cmap(cls, v: str | None) -> str | None:
        if v is not None and v not in colormaps:
            raise ValueError(f"unknown matplotlib colormap {v!r}")
        return v

    @model_validator(mode="after")
    def _range_order(self) -> "TrackVarStyle":
        if self.vmin is not None and self.vmax is not None and self.vmin >= self.vmax:
            raise ValueError("vmin must be below vmax")
        return self


class TrackSidecar(BaseModel):
    """``<name>.toml`` beside a track file. Every key is optional."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    var: str | None = None
    gap_s: float | None = Field(default=None, gt=0)
    vars: dict[str, TrackVarStyle] = {}


def load_track_sidecar(path: Path) -> TrackSidecar:
    """The track sidecar at ``path``, or the empty model when there is none.

    Raises
    ------
    TrackError
        Naming the file and the dotted key for a bad key or value.
    """
    return load_sidecar(path, TrackSidecar, TrackError)


@dataclass(frozen=True)
class TrackVar:
    """One choosable variable: its labels, colormap and default color range."""

    name: str
    title: str
    unit: str
    cmap: str
    vmin: float
    vmax: float
    fixed: bool
    """True when the sidecar gave both ends; the page then starts in fixed mode."""


@dataclass(frozen=True)
class TrackInfo:
    """What the pages need to list and draw a track layer."""

    name: str
    title: str
    default_var: str
    gap_s: float
    vars: list[TrackVar]
    time_range: tuple[datetime, datetime]
    """First and last time as timezone-aware UTC datetimes."""
    n: int


# classification ------------------------------------------------------------


def _latlon(ds: xr.Dataset) -> tuple[str | None, str | None]:
    lat = _find_coord(ds, "latitude", "Y", LAT_UNITS, LAT_NAMES, search_vars=True)
    lon = _find_coord(ds, "longitude", "X", LON_UNITS, LON_NAMES, search_vars=True)
    return lat, lon


def _time_dim(ds: xr.Dataset, lat: str | None, lon: str | None) -> str | None:
    """The shared time dimension of latitude and longitude, or None."""
    if lat is None or lon is None or ds[lat].ndim != 1 or ds[lon].ndim != 1:
        return None
    dim = ds[lat].dims[0]
    if ds[lon].dims[0] != dim:
        return None
    return str(dim) if _is_time(ds[dim] if dim in ds.coords else None, str(dim)) else None


def is_track(ds: xr.Dataset) -> bool:
    """True when latitude and longitude are one-dimensional on one time dimension."""
    return _time_dim(ds, *_latlon(ds)) is not None


# reading -------------------------------------------------------------------


@dataclass(frozen=True)
class _Bins:
    """Whole-minute time bins of a sorted record: the bin of each point, the kept bins."""

    bins: np.ndarray
    n_bins: int
    keep: np.ndarray


def _bins(t: np.ndarray, max_points: int) -> tuple[np.ndarray, _Bins | None]:
    """The thinned times and the bins, or ``t`` and None when it needs no thinning.

    The bins are whole minutes, the fewest that give at most ``max_points``. Empty
    bins are dropped, so a gap in the record stays a gap.
    """
    if t.size <= max_points:
        return t, None
    span = float(t[-1] - t[0])
    # the smallest m with span // (60 m) + 1 <= max_points is floor(span / (60 max_points)) + 1;
    # the loop only guards against floating point
    minutes = max(1, math.floor(span / (60 * max_points)) + 1)
    while int(span // (60 * minutes)) + 1 > max_points:
        minutes += 1
    bins = ((t - t[0]) // (60 * minutes)).astype(np.int64)
    n_bins = int(bins[-1]) + 1
    count = np.bincount(bins, minlength=n_bins)
    keep = count > 0
    t_out = np.rint(
        np.bincount(bins, weights=t.astype(float), minlength=n_bins)[keep] / count[keep]
    )
    return t_out.astype(np.int64), _Bins(bins, n_bins, keep)


def _bin_mean(col: np.ndarray, b: _Bins | None) -> np.ndarray:
    """``col`` averaged over the bins ``b``: the mean of the finite values, NaN for none."""
    if b is None:
        return col
    ok = np.isfinite(col)
    num = np.bincount(b.bins[ok], weights=col[ok], minlength=b.n_bins)
    den = np.bincount(b.bins[ok], minlength=b.n_bins)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(den > 0, num / np.maximum(den, 1), np.nan)
    return mean[b.keep]


def _valid_limits(attrs: dict) -> tuple[float | None, float | None]:
    vmin, vmax = None, None
    vr = attrs.get("valid_range")
    if vr is not None and np.ndim(vr) == 1 and len(vr) == 2:
        vmin, vmax = float(vr[0]), float(vr[1])
    if "valid_min" in attrs:
        vmin = float(attrs["valid_min"])
    if "valid_max" in attrs:
        vmax = float(attrs["valid_max"])
    return vmin, vmax


def _color_range(z: np.ndarray, style: TrackVarStyle) -> tuple[float, float]:
    """The sidecar's ends, else the 2nd and 98th percentile of the whole record.

    ``z`` is the record as served: for a thinned file the percentiles are taken
    over the bin means, which smooth out short spikes the raw record holds.
    """
    if style.vmin is not None and style.vmax is not None:
        return style.vmin, style.vmax
    if np.isfinite(z).any():
        lo, hi = (float(v) for v in np.nanpercentile(z, PERCENTILES))
    else:
        lo, hi = 0.0, 1.0
    vmin = lo if style.vmin is None else style.vmin
    vmax = hi if style.vmax is None else style.vmax
    if vmax <= vmin:
        # a constant record, or one sidecar end past the percentile: widen so the
        # color scale has a width
        pad = max(abs(vmin) * 1e-3, 1e-6)
        if style.vmin is None and style.vmax is None:
            vmin, vmax = vmin - pad, vmax + pad
        elif style.vmin is None:
            vmin = vmax - 2 * pad
        else:
            vmax = vmin + 2 * pad
    return vmin, vmax


class TrackFile:
    """One track read into memory with its `TrackInfo`, serving the columnar dict."""

    def __init__(
        self,
        info: TrackInfo,
        t: np.ndarray,
        lat: np.ndarray,
        lon: np.ndarray,
        values: dict[str, np.ndarray],
    ) -> None:
        self.info = info
        self.t = t
        """Epoch seconds, int64, strictly increasing."""
        self.lat = lat
        self.lon = lon
        self.values = values
        """Per variable float64 on the time axis, NaN for nodata."""

    @classmethod
    def open(
        cls, path: Path, name: str, sidecar: TrackSidecar, max_points: int = 200_000
    ) -> "TrackFile":
        """Read ``path`` and run every check.

        Raises
        ------
        TrackError
            With the message the layer list shows, for any failure.
        """
        path = Path(path)
        try:
            # uncached: a variable read for thinning is not kept on the dataset
            ds = xr.open_dataset(path, cache=False)
        except Exception as e:
            first = str(e).splitlines()[0] if str(e) else type(e).__name__
            raise TrackError(f"{name}: {first[:200]}") from e
        # Any failure past this point is the file's problem and becomes an error row;
        # a colleague's odd file must never take the scan or the server down.
        try:
            return cls._build(ds, name, sidecar, max_points)
        except TrackError:
            raise
        except Exception as e:
            first = str(e).splitlines()[0] if str(e) else ""
            raise TrackError(f"{name}: {type(e).__name__}: {first[:200]}") from e
        finally:
            ds.close()

    @classmethod
    def _build(
        cls, ds: xr.Dataset, name: str, sidecar: TrackSidecar, max_points: int
    ) -> "TrackFile":
        lat, lon = _latlon(ds)
        if lat is None or lon is None:
            missing = "latitude" if lat is None else "longitude"
            raise TrackError(f"{name}: no {missing} found")
        dim = _time_dim(ds, lat, lon)
        if dim is None:
            raise TrackError(
                f"{name}: latitude and longitude are not one-dimensional on a time dimension"
            )
        if dim not in ds.coords or not np.issubdtype(ds[dim].dtype, np.datetime64):
            raise TrackError(f"{name}: time dimension {dim} has no datetime coordinate")

        names = [
            str(v)
            for v in ds.data_vars
            if str(v) not in (lat, lon) and ds[v].dims == (dim,) and ds[v].dtype.kind in "iuf"
        ]
        if not names:
            raise TrackError(f"{name}: no numeric variable on {dim}")
        for k in sidecar.vars:
            if k not in names:
                raise TrackError(f"{name}: vars.{k}: no such numeric variable on {dim} in the file")
        if sidecar.var is not None and sidecar.var not in names:
            raise TrackError(f"{name}: var: no numeric variable {sidecar.var} in the file")

        time = ds[dim].values.astype("datetime64[s]")
        t = time.astype(np.int64)
        la = np.asarray(ds[lat].values, dtype=float)
        lo = np.asarray(ds[lon].values, dtype=float)

        # the order, the kept points, and the bins come from time and position alone;
        # the variables are then read and reduced one at a time, so a wide 1 Hz file
        # never holds more than one variable at full length
        good = ~np.isnat(time) & np.isfinite(la) & np.isfinite(lo)
        # np.unique sorts and returns the first occurrence of each time in file order
        _, first = np.unique(t[good], return_index=True)
        idx = np.flatnonzero(good)[first]
        t, la, lo = t[idx], la[idx], lo[idx]
        del time, good, first
        if t.size < 2:
            raise TrackError(f"{name}: fewer than two points with a time and a position")
        if la.min() < -90.0 or la.max() > 90.0:
            raise TrackError(f"{name}: latitude {lat} outside -90 to 90")
        lo = geo.normalize_lons(lo)
        if np.abs(np.diff(lo)).max() > 180.0:
            raise TrackError(f"{name}: track crosses the antimeridian")

        t, bins = _bins(t, max_points)
        la, lo = _bin_mean(la, bins), _bin_mean(lo, bins)
        cols = {}
        for v in names:
            z = np.asarray(ds[v].values)[idx].astype(float)
            vlo, vhi = _valid_limits(ds[v].attrs)
            if vlo is not None:
                z[z < vlo] = np.nan
            if vhi is not None:
                z[z > vhi] = np.nan
            cols[v] = _bin_mean(z, bins)
            del z
        del idx, bins

        tvars = []
        for v in names:
            style = sidecar.vars.get(v, TrackVarStyle())
            a = ds[v].attrs
            vmin, vmax = _color_range(cols[v], style)
            tvars.append(
                TrackVar(
                    name=v,
                    title=style.title or str(a.get("long_name") or v),
                    unit=style.unit if style.unit is not None else str(a.get("units", "")),
                    cmap=style.cmap or DEFAULT_CMAP,
                    vmin=vmin,
                    vmax=vmax,
                    fixed=style.vmin is not None and style.vmax is not None,
                )
            )
        info = TrackInfo(
            name=name,
            title=sidecar.title or str(ds.attrs.get("title") or name),
            default_var=sidecar.var or names[0],
            gap_s=DEFAULT_GAP_S if sidecar.gap_s is None else sidecar.gap_s,
            vars=tvars,
            time_range=(
                datetime.fromtimestamp(int(t[0]), UTC),
                datetime.fromtimestamp(int(t[-1]), UTC),
            ),
            n=int(t.size),
        )
        return cls(info, t, la, lo, cols)

    def data(self) -> dict:
        """The columnar dict for the route: ``t``, ``lat``, ``lon`` and ``vars``.

        Positions are rounded to 5 decimals (about a meter), a variable to four
        digits beyond its color span. NaN becomes None, which JSON writes as null.
        """
        out = {}
        for v in self.info.vars:
            span = v.vmax - v.vmin
            decimals = max(0, math.ceil(-math.log10(span)) + 4) if span > 0 else 2
            out[v.name] = _json_column(self.values[v.name], decimals)
        return {
            "t": [int(x) for x in self.t],
            "lat": _json_column(self.lat, 5),
            "lon": _json_column(self.lon, 5),
            "vars": out,
        }


def _json_column(z: np.ndarray, decimals: int) -> list:
    """``z`` rounded, as a list with None where it is NaN."""
    rounded = np.round(z, decimals)
    return [None if np.isnan(x) else float(x) for x in rounded]
