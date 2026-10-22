from pathlib import Path

import numpy as np
import pytest
import xarray as xr


@pytest.fixture(scope="session")
def datadir():
    return Path(__file__).parent / "data"


# grid layer files ----------------------------------------------------------


def _sst_dataset(lat, lon, extra_depth=False):
    """SST ``18 + 0.5 * (lat - 30) + 0.1 * step`` over three daily steps, plus an ``ssh``."""
    time = np.array(
        ["2026-11-10T06:00", "2026-11-11T06:00", "2026-11-12T06:00"], dtype="datetime64[ns]"
    )
    step = np.arange(3)[:, None, None]
    sst = (18 + 0.5 * (lat[None, :, None] - 30) + 0.1 * step + 0 * lon[None, None, :]).astype(
        np.float32
    )
    dims = ("time", "lat", "lon")
    coords = {
        "time": time,
        "lat": ("lat", lat, {"units": "degrees_north"}),
        "lon": ("lon", lon, {"units": "degrees_east"}),
    }
    if extra_depth:
        sst = np.stack([sst, sst - 1.0])
        dims = ("depth", *dims)
        coords["depth"] = ("depth", np.array([0.0, 10.0]), {"units": "m"})
    return xr.Dataset(
        {
            "sst": (dims, sst, {"long_name": "Sea surface temperature", "units": "degC"}),
            "ssh": (dims, sst * 0.01, {"long_name": "Sea surface height", "units": "m"}),
        },
        coords=coords,
    )


@pytest.fixture(scope="session")
def sst_file(tmp_path_factory):
    """A reanalysis-like field with a time axis, coordinates found by their units."""
    p = tmp_path_factory.mktemp("sst") / "sst.nc"
    _sst_dataset(np.arange(30, 36.01, 0.5), np.arange(-20, -13.99, 0.5)).to_netcdf(p)
    return p


@pytest.fixture(scope="session")
def sst_file_360(tmp_path_factory):
    """The SST field with 0 to 360 longitudes, descending latitude, and a depth axis first."""
    p = tmp_path_factory.mktemp("sst360") / "sst360.nc"
    _sst_dataset(
        np.arange(36, 29.99, -0.5), np.arange(340, 346.01, 0.5), extra_depth=True
    ).to_netcdf(p)
    return p


# track layer files ---------------------------------------------------------


def _track_dataset(n=180, start="2025-10-26T08:00", lat_as_coord=False):
    """A one-minute underway track of ``n`` points with ``sst`` (18 to 19) and ``sss``.

    Latitude and longitude are data variables with units attributes, or coordinates
    of the time dimension with ``lat_as_coord``.
    """
    time = np.datetime64(start, "ns") + np.arange(n) * np.timedelta64(60, "s")
    i = np.arange(n)
    lat = ("time", 30.0 + 0.001 * i, {"units": "degrees_north"})
    lon = ("time", -20.0 + 0.001 * i, {"units": "degrees_east"})
    data_vars = {
        "sst": (
            "time",
            18.0 + i / max(n - 1, 1),
            {"long_name": "Sea surface temperature", "units": "degC"},
        ),
        "sss": ("time", 36.0 + 0.1 * np.sin(i / 10.0), {"long_name": "Salinity", "units": "psu"}),
    }
    coords = {"time": time}
    if lat_as_coord:
        coords.update(lat=lat, lon=lon)
    else:
        data_vars.update(lat=lat, lon=lon)
    return xr.Dataset(data_vars, coords=coords)


@pytest.fixture(scope="session")
def track_file(tmp_path_factory):
    """A three-hour, one-minute track with ``sst`` and ``sss``; lat and lon are data variables."""
    p = tmp_path_factory.mktemp("track") / "track.nc"
    _track_dataset().to_netcdf(p)
    return p


@pytest.fixture(scope="session")
def mb_file(tmp_path_factory):
    """A multibeam-like grid at 0.001 degrees, found by coordinate name, with a fill value."""
    p = tmp_path_factory.mktemp("mb") / "mb.nc"
    lat = np.round(np.arange(32.0, 32.3001, 0.001), 3)
    lon = np.round(np.arange(-17.0, -16.5999, 0.001), 3)
    depth = -1500 - 10000 * (lat[:, None] - 32) + 0 * lon[None, :]
    depth[:20, :] = -9999.0
    depth[-20:, :] = -9999.0
    ds = xr.Dataset(
        {"depth": (("latitude", "longitude"), depth)},
        coords={"latitude": lat, "longitude": lon},
    )
    ds.to_netcdf(p, encoding={"depth": {"_FillValue": -9999.0}})
    return p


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


@pytest.fixture
def cruise_dir(tmp_path, grid_file_named, grid_file):
    """An initialized cruise with two grids and a plan saved as version 2.

    Port p0 departs 2027-03-01T08:00Z from (0, 0); stations s1 at (1, 1) and
    s2 at (2, 1) each have one CTD; a point hazard sits 0.06 nm from s2 with
    the default hard 0.5 nm standoff; port p1 closes the plan at (0, 0).
    """
    from datetime import UTC, datetime

    from modcruise import models as m
    from modcruise.cruise import Cruise

    cfg = m.CruiseConfig(
        name="Test",
        ship="RRS Test",
        cruise_id="TS01",
        allowed_end=datetime(2027, 3, 5, tzinfo=UTC),
        bathymetry=[
            m.GridSpec(name="fine", path=grid_file_named, var="elevation"),
            m.GridSpec(name="glob", path=grid_file, global_=True),
        ],
    )
    c = Cruise.init(tmp_path / "cruise", cfg)
    items = [
        m.Port(
            id="p0",
            name="Port",
            position=m.Position(lat=0, lon=0),
            depart=datetime(2027, 3, 1, 8, tzinfo=UTC),
        ),
        m.Station(
            id="s1",
            name="S1",
            position=m.Position(lat=1, lon=1),
            depth=1100.0,
            work=[m.WorkBlock(kind="ctd")],
        ),
        m.Station(
            id="s2",
            name="S2",
            position=m.Position(lat=2, lon=1),
            depth=1200.0,
            work=[m.WorkBlock(kind="ctd")],
        ),
        m.Hazard(id="hz", name="cable", points=[m.Position(lat=2.001, lon=1)]),
        m.Port(id="p1", name="Port", position=m.Position(lat=0, lon=0)),
    ]
    c.save(c.plan.model_copy(update={"items": items}), author="test", message="stations")
    return tmp_path / "cruise"


@pytest.fixture
def plan_json(cruise_dir):
    from modcruise.cruise import Cruise

    return Cruise.open(cruise_dir).plan.model_dump(mode="json")


@pytest.fixture
def client(cruise_dir):
    from fastapi.testclient import TestClient

    from modcruise.web.app import create_app

    return TestClient(create_app(cruise_dir))


@pytest.fixture
def ship_cruise_dir(cruise_dir, datadir):
    """The ``cruise_dir`` cruise in ship mode with a fast replay of the DY202 fixture."""
    toml = cruise_dir / "cruise.toml"
    text = toml.read_text().replace('mode = "solo"', 'mode = "ship"')
    text += (
        "\n[feed]\n"
        'kind = "replay"\n'
        f'path = "{datadir / "dy202-day3.csv"}"\n'
        "speed = 3600\n"
        'start = "2025-10-26T09:00:00Z"\n'
    )
    toml.write_text(text)
    return cruise_dir


@pytest.fixture
def ship_client(ship_cruise_dir):
    """A client over the ship-mode cruise without the lifespan (no feed task)."""
    from fastapi.testclient import TestClient

    from modcruise.web.app import create_app

    return TestClient(create_app(ship_cruise_dir))


@pytest.fixture
def fake_live(ship_cruise_dir):
    """A ``LiveState`` over the ship cruise with a fake clock and no feed."""
    from datetime import UTC, datetime

    from modcruise.cruise import Cruise
    from modcruise.web.live_state import FakeClock, LiveState

    cruise = Cruise.open(ship_cruise_dir)
    clock = FakeClock(datetime(2027, 3, 1, 10, tzinfo=UTC))  # the fixture plan departs 2027-03-01
    return LiveState(cruise, cruise.config.projection, cruise.config.feed, clock, None)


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
