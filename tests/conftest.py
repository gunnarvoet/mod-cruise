from pathlib import Path

import numpy as np
import pytest
import xarray as xr


@pytest.fixture(scope="session")
def datadir():
    return Path(__file__).parent / "data"


def _field(lon, nan_lon):
    lat = np.arange(-5, 6, 1.0)
    z = -1000 - 100 * lat[:, None] + 0 * lon[None, :]
    ds = xr.Dataset({"z": (("lat", "lon"), z)}, coords={"lat": lat, "lon": lon})
    ds["z"].loc[dict(lat=0, lon=nan_lon)] = np.nan
    ds["z"].loc[dict(lat=3, lon=3.0)] = 50.0
    return ds


@pytest.fixture(scope="session")
def grid_file(tmp_path_factory):
    p = tmp_path_factory.mktemp("bathy") / "grid.nc"
    _field(np.arange(-5, 6, 1.0), nan_lon=-5.0).to_netcdf(p)
    return p


@pytest.fixture(scope="session")
def grid_file_named(tmp_path_factory):
    """The same field with coordinates ``latitude``/``longitude`` and variable ``elevation``."""
    p = tmp_path_factory.mktemp("bathynamed") / "named.nc"
    ds = _field(np.arange(-5, 6, 1.0), nan_lon=-5.0)
    ds.rename({"lat": "latitude", "lon": "longitude", "z": "elevation"}).to_netcdf(p)
    return p


@pytest.fixture(scope="session")
def grid_file_global(tmp_path_factory):
    """A 10 degree global grid: elevation -3000 everywhere, land at +100 near (30, 30)."""
    p = tmp_path_factory.mktemp("bathyglobal") / "global.nc"
    lat = np.arange(-90, 91, 10.0)
    lon = np.arange(-180, 180, 10.0)
    z = np.full((lat.size, lon.size), -3000.0)
    z[np.argmin(np.abs(lat - 30)), np.argmin(np.abs(lon - 30))] = 100.0
    xr.Dataset({"z": (("lat", "lon"), z)}, coords={"lat": lat, "lon": lon}).to_netcdf(p)
    return p


@pytest.fixture(scope="session")
def grid_file_360(tmp_path_factory):
    p = tmp_path_factory.mktemp("bathy360") / "grid360.nc"
    lon = np.concatenate([np.arange(0, 6, 1.0), np.arange(355, 360, 1.0)])
    _field(lon, nan_lon=4.0).to_netcdf(p)
    return p
