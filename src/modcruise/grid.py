"""Grid layer files: a two-dimensional field on latitude and longitude from netCDF.

A grid layer is one netCDF file beside an optional sidecar ``<name>.toml``. The
reader finds the coordinates by their attributes first and by common names
second, picks the variable, turns every further dimension into a stepper, and
serves one slice at a time as a `Window` that `basemap.sample` already reads.
"""

import math
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import xarray as xr
from matplotlib import colormaps
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

from modcruise import geo

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
LAT_UNITS = frozenset({"degrees_north", "degree_north", "degrees_N", "degreeN", "degreesN"})
LON_UNITS = frozenset({"degrees_east", "degree_east", "degrees_E", "degreeE", "degreesE"})
LAT_NAMES = ("lat", "latitude", "nav_lat")
LON_NAMES = ("lon", "longitude", "nav_lon")
MAX_ZOOM = 22
DEFAULT_CMAP = "viridis"
DEFAULT_OPACITY = 0.7
PERCENTILES = (2.0, 98.0)


class GridError(ValueError):
    """A file the reader cannot show; the message is what the layer list reports."""


@dataclass
class Window:
    """Part of a grid in memory: ascending latitude and normalized ascending longitude."""

    lat: np.ndarray
    lon: np.ndarray
    z: np.ndarray
    half_dlat: float
    half_dlon: float


class GridSidecar(BaseModel):
    """``<name>.toml`` beside a grid file. Every key is optional."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    var: str | None = None
    cmap: str | None = None
    vmin: float | None = None
    vmax: float | None = None
    unit: str | None = None
    opacity: float | None = None
    footprint: bool | None = None
    interp: Literal["nearest", "linear"] | None = None

    @field_validator("cmap")
    @classmethod
    def _known_cmap(cls, v: str | None) -> str | None:
        if v is not None and v not in colormaps:
            raise ValueError(f"unknown matplotlib colormap {v!r}")
        return v

    @field_validator("opacity")
    @classmethod
    def _opacity_range(cls, v: float | None) -> float | None:
        if v is not None and not 0.0 <= v <= 1.0:
            raise ValueError("opacity must be between 0 and 1")
        return v

    @model_validator(mode="after")
    def _range_order(self) -> "GridSidecar":
        if self.vmin is not None and self.vmax is not None and self.vmin >= self.vmax:
            raise ValueError("vmin must be below vmax")
        return self


def load_sidecar[SidecarT: BaseModel](
    path: Path,
    model: type[SidecarT] = GridSidecar,  # type: ignore[assignment]
    error: type[Exception] = GridError,
) -> SidecarT:
    """The sidecar at ``path`` as ``model``, or the empty model when there is none.

    Parameters
    ----------
    path : Path
        The ``<name>.toml`` file.
    model : type[BaseModel]
        The sidecar model to validate against; grids by default.
    error : type[Exception]
        What to raise for a bad file; `GridError` by default.

    Raises
    ------
    GridError
        Or ``error``, naming the file and the full dotted key for a bad key or value.
    """
    path = Path(path)
    if not path.is_file():
        return model()
    try:
        data = tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, OSError) as e:
        raise error(f"{path.name}: {e}") from e
    try:
        return model.model_validate(data)
    except ValidationError as e:
        errs = e.errors()
        keys = ", ".join(
            ".".join(str(k) for k in x["loc"]) if x["loc"] else "sidecar" for x in errs
        )
        raise error(f"{path.name}: {keys}: {errs[0]['msg']}") from e


@dataclass(frozen=True)
class Dim:
    """An extra dimension of the variable: its labels and the default index."""

    name: str
    labels: list[str]
    default: int


@dataclass(frozen=True)
class GridInfo:
    """What the pages need to list and draw a grid layer."""

    name: str
    title: str
    unit: str
    var: str
    cmap: str
    vmin: float
    vmax: float
    opacity: float
    footprint: bool
    interp: str
    lat_name: str
    lon_name: str
    dims: list[Dim]
    bounds: tuple[float, float, float, float]
    """West, south, east, north of the node extent plus half a step."""
    nlat: int
    nlon: int
    dlat: float
    dlon: float
    maxzoom: int


def default_sel(info: GridInfo) -> tuple[int, ...]:
    """The default index of every extra dimension."""
    return tuple(d.default for d in info.dims)


def sel_text(sel: tuple[int, ...]) -> str:
    """Indices joined by ``-``, ``"0"`` for a layer without extra dimensions."""
    return "-".join(str(i) for i in sel) if sel else "0"


def parse_sel(text: str, info: GridInfo) -> tuple[int, ...]:
    """The indices in ``text`` checked against the dimensions of ``info``.

    Raises
    ------
    ValueError
        For bad text, the wrong number of indices, or an index out of range.
    """
    if not info.dims:
        if text != "0":
            raise ValueError(f"selection {text!r} for a layer without extra dimensions")
        return ()
    parts = text.split("-")
    if len(parts) != len(info.dims):
        raise ValueError(f"selection {text!r} needs {len(info.dims)} indices")
    sel = []
    for part, dim in zip(parts, info.dims, strict=True):
        if not part.isdigit() or int(part) >= len(dim.labels):
            raise ValueError(f"selection {text!r}: {dim.name} index out of range")
        sel.append(int(part))
    return tuple(sel)


def max_zoom_for(dlat: float, lat_mid: float) -> int:
    """The zoom where a tile pixel at ``lat_mid`` is finer than ``dlat`` degrees, plus one."""
    if dlat <= 0:
        return MAX_ZOOM
    for z in range(MAX_ZOOM + 1):
        if 360.0 * math.cos(math.radians(lat_mid)) / (256 * 2**z) < dlat:
            return min(z + 1, MAX_ZOOM)
    return MAX_ZOOM


# reading -------------------------------------------------------------------


def _is_meter_unit(units) -> bool:
    """A length unit (m, metre, meters, km, kilometers): a projected axis, not degrees."""
    u = str(units).lower()
    return u.startswith(("m", "km")) and "degree" not in u


def _find_coord(
    ds: xr.Dataset,
    standard: str,
    axis: str,
    units: frozenset,
    names,
    search_vars: bool = False,
) -> str | None:
    """The name of the variable that is the ``standard`` coordinate, or None.

    Coordinates are searched first by attributes, then by ``names``. With
    ``search_vars`` the data variables are searched too, after the coordinates:
    a track's latitude and longitude are written either way.
    """
    pools = [ds.coords, ds.data_vars] if search_vars else [ds.coords]
    for pool in pools:
        found = _find_by_attrs(ds, pool, standard, axis, units)
        if found is not None:
            return found
    for pool in pools:
        for n in names:
            if n in pool:
                return n
    return None


def _find_by_attrs(ds: xr.Dataset, pool, standard: str, axis: str, units: frozenset) -> str | None:
    for c in pool:
        a = ds[c].attrs
        if a.get("standard_name") == standard or a.get("units") in units:
            return str(c)
        # a CF axis attribute alone is not enough: projected grids carry axis X/Y in meters
        if a.get("axis") == axis and not _is_meter_unit(a.get("units", "")):
            return str(c)
    return None


def _meter_coords(ds: xr.Dataset) -> list[str]:
    return [str(c) for c in ds.coords if _is_meter_unit(ds[c].attrs.get("units", ""))]


def _pick_var(ds: xr.Dataset, name: str, lat: str, lon: str, wanted: str | None) -> str:
    lat_dim, lon_dim = ds[lat].dims[0], ds[lon].dims[0]
    if wanted is not None:
        if wanted not in ds.data_vars:
            raise GridError(f"{name}: no variable {wanted} in the file")
        return wanted
    cands = [v for v in ds.data_vars if lat_dim in ds[v].dims and lon_dim in ds[v].dims]
    if not cands:
        raise GridError(f"{name}: no two-dimensional variable on {lat}, {lon}")
    if len(cands) > 1:
        print(f"warning: {name}: using {cands[0]}, also {', '.join(cands[1:])}", file=sys.stderr)
    return cands[0]


def _is_time(coord: xr.DataArray | None, dim: str) -> bool:
    if coord is not None:
        if coord.attrs.get("axis") == "T" or np.issubdtype(coord.dtype, np.datetime64):
            return True
    return dim == "time"


def _labels(coord: xr.DataArray | None, n: int) -> list[str]:
    if coord is None:
        return [str(i) for i in range(n)]
    if np.issubdtype(coord.dtype, np.datetime64):
        return [np.datetime_as_string(v, unit="m").replace("T", " ") for v in coord.values]
    units = str(coord.attrs.get("units", ""))
    out = []
    for v in coord.values:
        try:
            text = f"{float(v):g}"
        except (TypeError, ValueError):
            text = str(v)
        out.append(f"{text} {units}".strip())
    return out


def _step(nodes: np.ndarray, name: str, what: str) -> float:
    d = np.abs(np.diff(nodes))
    if d.size == 0 or d.min() <= 0:
        raise GridError(f"{name}: {what} nodes are not distinct")
    return float(d.min())


class GridFile:
    """One open grid file with its `GridInfo`, serving slices as `Window`."""

    def __init__(
        self,
        ds: xr.Dataset,
        info: GridInfo,
        lat_nodes: np.ndarray,
        lon_nodes: np.ndarray,
        lon_order: np.ndarray,
        lat_desc: bool,
        valid: tuple[float | None, float | None],
    ) -> None:
        self._ds = ds
        self.info = info
        self._lat = lat_nodes
        self._lon = lon_nodes
        self._lon_order = lon_order
        self._lat_desc = lat_desc
        self._valid = valid

    @classmethod
    def open(cls, path: Path, name: str, sidecar: GridSidecar, max_steps: int = 200) -> "GridFile":
        """Open ``path`` and run every check; the default slice sets the range.

        Raises
        ------
        GridError
            With the message the layer list shows.
        """
        path = Path(path)
        try:
            ds = xr.open_dataset(path)
        except Exception as e:
            first = str(e).splitlines()[0] if str(e) else type(e).__name__
            raise GridError(f"{name}: {first[:200]}") from e
        # Any failure past this point is the file's problem and becomes an error row;
        # a colleague's odd file must never take the scan or the server down.
        try:
            return cls._build(ds, path, name, sidecar, max_steps)
        except GridError:
            ds.close()
            raise
        except Exception as e:
            ds.close()
            first = str(e).splitlines()[0] if str(e) else ""
            raise GridError(f"{name}: {type(e).__name__}: {first[:200]}") from e

    @classmethod
    def _build(
        cls, ds: xr.Dataset, path: Path, name: str, sidecar: GridSidecar, max_steps: int
    ) -> "GridFile":
        lat = _find_coord(ds, "latitude", "Y", LAT_UNITS, LAT_NAMES)
        lon = _find_coord(ds, "longitude", "X", LON_UNITS, LON_NAMES)
        if lat is None or lon is None:
            meters = _meter_coords(ds)
            if len(meters) >= 2:
                raise GridError(
                    f"{name}: coordinates {meters[0]} and {meters[1]} are in meters or "
                    "kilometers, not degrees; regrid to latitude and longitude"
                )
            missing = "latitude" if lat is None else "longitude"
            raise GridError(f"{name}: no {missing} coordinate found")
        for c in (lat, lon):
            if ds[c].ndim != 1:
                raise GridError(
                    f"{name}: coordinate {c} is two-dimensional; regrid to latitude and longitude"
                )
        lat_dim, lon_dim = ds[lat].dims[0], ds[lon].dims[0]
        if lat_dim == lon_dim:
            raise GridError(
                f"{name}: latitude and longitude share the dimension {lat_dim}; regrid to a "
                "latitude by longitude raster"
            )
        var = _pick_var(ds, name, lat, lon, sidecar.var)
        da = ds[var]
        if lat_dim not in da.dims or lon_dim not in da.dims:
            raise GridError(f"{name}: variable {var} is not on {lat}, {lon}")

        lat_nodes = np.asarray(ds[lat].values, dtype=float)
        lon_raw = np.asarray(ds[lon].values, dtype=float)
        if lat_nodes.size < 2 or lon_raw.size < 2:
            raise GridError(f"{name}: grid needs at least two rows and two columns")
        # a projected grid with axis attributes and no units gets this far: catch it by range
        if lat_nodes.min() < -90.0 or lat_nodes.max() > 90.0:
            raise GridError(
                f"{name}: latitude {lat} runs {lat_nodes.min():g} to {lat_nodes.max():g}, "
                "outside -90 to 90; not a geographic grid"
            )
        dlat = _step(lat_nodes, name, "latitude")
        lon_norm = geo.normalize_lons(lon_raw)
        # sorted unique nodes with the index of each one's first occurrence, so a global
        # file carrying both 0 and 360 keeps one column for that longitude
        lon_sorted, lon_order = np.unique(lon_norm, return_index=True)
        if lon_sorted.size < 2:
            raise GridError(f"{name}: grid needs at least two rows and two columns")
        dlon = _step(lon_sorted, name, "longitude")
        lon_gaps = np.diff(lon_sorted)
        k = int(lon_gaps.argmax())
        if float(lon_gaps[k]) > 3.0 * dlon:
            if lon_sorted[0] > -180.0 + dlon or lon_sorted[-1] < 180.0 - 2.0 * dlon:
                # the gap is inside the grid's own range, not at the dateline
                raise GridError(
                    f"{name}: longitude nodes jump {lon_gaps[k]:g} degrees between "
                    f"{lon_sorted[k]:g} and {lon_sorted[k + 1]:g}; not a regular grid"
                )
            raise GridError(f"{name}: grid crosses the antimeridian")
        lat_desc = bool(lat_nodes[0] > lat_nodes[-1])
        lat_asc = lat_nodes[::-1] if lat_desc else lat_nodes

        dims: list[Dim] = []
        for d in da.dims:
            if d in (lat_dim, lon_dim):
                continue
            n = int(da.sizes[d])
            if n > max_steps:
                raise GridError(
                    f"{name}: dimension {d} has {n} steps, more than {max_steps}; subset the file"
                )
            coord = ds[d] if d in ds.coords else None
            default = n - 1 if _is_time(coord, str(d)) else 0
            dims.append(Dim(str(d), _labels(coord, n), default))

        a = da.attrs
        valid_min, valid_max = None, None
        vr = a.get("valid_range")
        if vr is not None and np.ndim(vr) == 1 and len(vr) == 2:
            valid_min, valid_max = float(vr[0]), float(vr[1])
        if "valid_min" in a:
            valid_min = float(a["valid_min"])
        if "valid_max" in a:
            valid_max = float(a["valid_max"])

        title = sidecar.title or str(a.get("long_name") or name)
        unit = sidecar.unit if sidecar.unit is not None else str(a.get("units", ""))
        lat_mid = float((lat_asc[0] + lat_asc[-1]) / 2)
        bounds = (
            float(lon_sorted[0] - dlon / 2),
            float(lat_asc[0] - dlat / 2),
            float(lon_sorted[-1] + dlon / 2),
            float(lat_asc[-1] + dlat / 2),
        )
        info = GridInfo(
            name=name,
            title=title,
            unit=unit,
            var=var,
            cmap=sidecar.cmap or DEFAULT_CMAP,
            vmin=0.0,
            vmax=1.0,
            opacity=DEFAULT_OPACITY if sidecar.opacity is None else sidecar.opacity,
            footprint=True if sidecar.footprint is None else sidecar.footprint,
            interp=sidecar.interp or "linear",
            lat_name=lat,
            lon_name=lon,
            dims=dims,
            bounds=bounds,
            nlat=int(lat_nodes.size),
            nlon=int(lon_sorted.size),
            dlat=dlat,
            dlon=dlon,
            maxzoom=max_zoom_for(dlat, lat_mid),
        )
        g = cls(ds, info, lat_asc, lon_sorted, lon_order, lat_desc, (valid_min, valid_max))
        if sidecar.vmin is None or sidecar.vmax is None:
            sel = default_sel(info)
            z = g.slice(sel).z
            if not np.isfinite(z).any():
                labels = ", ".join(d.labels[i] for d, i in zip(dims, sel, strict=True))
                raise GridError(f"{name}: no valid values in the default slice {labels}")
            lo, hi = (float(v) for v in np.nanpercentile(z, PERCENTILES))
            vmin = lo if sidecar.vmin is None else sidecar.vmin
            vmax = hi if sidecar.vmax is None else sidecar.vmax
            if vmax <= vmin:
                vmax = vmin + 1.0
        else:
            vmin, vmax = sidecar.vmin, sidecar.vmax
        g.info = GridInfo(**{**info.__dict__, "vmin": vmin, "vmax": vmax})
        return g

    def slice(self, sel: tuple[int, ...]) -> Window:
        """One slice as float32, NaN for nodata, latitude ascending, longitude ascending.

        Raises
        ------
        GridError
            For a selection that does not match the extra dimensions.
        """
        info = self.info
        if len(sel) != len(info.dims):
            raise GridError(f"{info.name}: selection {sel} needs {len(info.dims)} indices")
        idx = {}
        for d, i in zip(info.dims, sel, strict=True):
            if not 0 <= i < len(d.labels):
                raise GridError(f"{info.name}: {d.name} index {i} out of range")
            idx[d.name] = i
        da = self._ds[info.var]
        lat_dim, lon_dim = self._ds[info.lat_name].dims[0], self._ds[info.lon_name].dims[0]
        piece = da.isel(idx).transpose(lat_dim, lon_dim)
        z = np.array(piece.values, dtype=np.float32)
        vmin, vmax = self._valid
        if vmin is not None:
            z[z < vmin] = np.nan
        if vmax is not None:
            z[z > vmax] = np.nan
        if self._lat_desc:
            z = z[::-1, :]
        z = z[:, self._lon_order]
        return Window(
            lat=self._lat,
            lon=self._lon,
            z=np.ascontiguousarray(z),
            half_dlat=info.dlat / 2,
            half_dlon=info.dlon / 2,
        )

    def close(self) -> None:
        self._ds.close()
