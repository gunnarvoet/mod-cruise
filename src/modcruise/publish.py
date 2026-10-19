"""Publishing a grid layer: write the file and its sidecar into the layers folder.

The file is written to ``<name>.nc.part``, checked with the reader, and renamed
into place, so the server never sees a half-written file and a notebook learns
about a missing latitude coordinate before anything lands in the folder.
"""

import os
import shutil
from pathlib import Path

import xarray as xr

from modcruise.cruise import Cruise, _write_toml
from modcruise.grid import NAME_RE, GridFile, GridInfo, GridSidecar

STYLE_KEYS = ("title", "var", "cmap", "vmin", "vmax", "unit", "opacity", "footprint", "interp")


def layers_dir_for(dest: Path | str) -> Path:
    """The layers folder: a cruise directory's ``[layers] dir``, else ``dest`` itself."""
    dest = Path(dest)
    d = Cruise.open(dest).layers_dir if (dest / "cruise.toml").is_file() else dest
    d.mkdir(parents=True, exist_ok=True)
    return d


def _check_name(name: str) -> None:
    if not NAME_RE.match(name):
        raise ValueError(f"layer name {name!r}: use letters, digits, '_', '.', '-'")


def _place(part: Path, final: Path, name: str, sidecar: GridSidecar, **style) -> GridInfo:
    """Check the ``.part`` file, rename it into place, and write or remove the sidecar."""
    try:
        g = GridFile.open(part, name, sidecar)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    g.close()
    os.replace(part, final)
    toml = final.with_suffix(".toml")
    given = {k: v for k, v in style.items() if v is not None}
    if given:
        _write_toml(given, toml)
    else:
        toml.unlink(missing_ok=True)
    return g.info


def publish_grid(
    data: xr.DataArray | xr.Dataset,
    dest: Path | str,
    name: str,
    *,
    title: str | None = None,
    var: str | None = None,
    cmap: str | None = None,
    vmin: float | None = None,
    vmax: float | None = None,
    unit: str | None = None,
    opacity: float | None = None,
    footprint: bool | None = None,
    interp: str | None = None,
) -> GridInfo:
    """Write ``data`` as the grid layer ``name`` in the layers folder of ``dest``.

    Parameters
    ----------
    data : DataArray or Dataset
        A field on latitude and longitude, with any extra dimensions. A
        `DataArray` is stored under ``var``, its own name, or ``"value"``.
    dest : path
        A cruise directory (its ``[layers] dir`` is used) or the layers folder.
    name : str
        The layer name, which is the file stem.

    The keyword arguments are the sidecar keys; only the ones given are written,
    and an older sidecar is removed when none is.

    Raises
    ------
    GridError
        When the reader cannot show the file. Nothing is left in the folder.
    ValueError
        For a bad name, or a bad style value.
    """
    _check_name(name)
    style = dict(
        title=title,
        var=var,
        cmap=cmap,
        vmin=vmin,
        vmax=vmax,
        unit=unit,
        opacity=opacity,
        footprint=footprint,
        interp=interp,
    )
    sidecar = GridSidecar(**style)
    if isinstance(data, xr.DataArray):
        data = data.to_dataset(name=var or data.name or "value")
    folder = layers_dir_for(dest)
    final = folder / f"{name}.nc"
    part = folder / f"{name}.nc.part"
    data.to_netcdf(part)
    return _place(part, final, name, sidecar, **style)


def publish_file(src: Path | str, dest: Path | str, name: str | None = None, **style) -> GridInfo:
    """Copy a netCDF file on disk into the layers folder, with the same checks as `publish_grid`."""
    src = Path(src)
    name = name or src.stem
    _check_name(name)
    sidecar = GridSidecar(**{k: v for k, v in style.items() if k in STYLE_KEYS})
    folder = layers_dir_for(dest)
    final = folder / f"{name}.nc"
    part = folder / f"{name}.nc.part"
    shutil.copyfile(src, part)
    return _place(part, final, name, sidecar, **style)
