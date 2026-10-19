from pathlib import Path

import pytest

from modcruise import models as m
from modcruise.bathymetry import Bathymetry, fill_depths

SRTM = Path.home() / "Data/bathymetry/smith_sandwell/SRTM15_V2.6.nc"


def test_depth_nearest_node(grid_file):
    assert Bathymetry([grid_file]).depth(2.2, 1.0) == pytest.approx(1200.0)


def test_depth_outside_extent_is_none(grid_file):
    assert Bathymetry([grid_file]).depth(20.0, 1.0) is None


def test_depth_nan_falls_through_to_next_grid(grid_file, grid_file_360):
    # (0, -5) is NaN in the first grid; the second grid holds it at lon 355
    assert Bathymetry([grid_file, grid_file_360]).depth(0.0, -5.0) == pytest.approx(1000.0)


def test_depth_in_360_grid_with_negative_query_lon(grid_file_360):
    assert Bathymetry([grid_file_360]).depth(2.0, -3.0) == pytest.approx(1200.0)


def test_land_is_negative_depth(grid_file):
    assert Bathymetry([grid_file]).depth(3.0, 3.0) == pytest.approx(-50.0)


def test_positive_down_grid(grid_file, tmp_path):
    import xarray as xr

    ds = xr.open_dataset(grid_file)
    (-ds).to_netcdf(tmp_path / "pd.nc")
    assert Bathymetry([tmp_path / "pd.nc"], positive_down=True).depth(2.0, 1.0) == pytest.approx(
        1200.0
    )


def test_fill_depths_sets_grid_stations_only(grid_file):
    plan = m.Plan(
        items=[
            m.Station(id="a", name="A", position=m.Position(lat=2, lon=1), work=[]),
            m.Station(
                id="b",
                name="B",
                position=m.Position(lat=2, lon=1),
                depth=999,
                depth_source="user",
                work=[],
            ),
            m.Mooring(
                id="c", name="C", position=m.Position(lat=1, lon=1), action="deploy", mooring_id="C"
            ),
        ]
    )
    out = fill_depths(plan, Bathymetry([grid_file]))
    assert out.item("a").depth == pytest.approx(1200.0)
    assert out.item("b").depth == 999
    assert out.item("c").depth == pytest.approx(1100.0)
    assert plan.item("a").depth is None  # input untouched


@pytest.mark.skipif(not SRTM.exists(), reason="SRTM15+ grid not present")
def test_srtm15_mid_atlantic_depth():
    # SRTM15_V2.6 nearest node at 36N 28W is z = -3317 m (checked 2026-10-19)
    d = Bathymetry([SRTM]).depth(36.0, -28.0)
    assert d is not None and 2500 < d < 4000


def test_360_grid_gap_returns_none(grid_file_360):
    # nodes at 0..5 and 355..359 only; lon 100 is 95 degrees from the nearest node
    assert Bathymetry([grid_file_360]).depth(2.0, 100.0) is None


def test_360_grid_seam_nearest_node(grid_file_360):
    # lon -0.3 is 0.3 degrees from node 0, inside the half-step tolerance
    assert Bathymetry([grid_file_360]).depth(2.0, -0.3) == pytest.approx(1200.0)


def test_fill_depths_keeps_existing_when_uncovered(grid_file):
    plan = m.Plan(
        items=[
            m.Station(id="a", name="A", position=m.Position(lat=20, lon=1), depth=3000, work=[]),
        ]
    )
    out = fill_depths(plan, Bathymetry([grid_file]))
    assert out.item("a").depth == 3000


def test_depths_vectorized_with_nan_outside(grid_file):
    import numpy as np

    out = Bathymetry([grid_file]).depths([2.0, 20.0], [1.0, 1.0])
    assert out[0] == pytest.approx(1200.0)
    assert np.isnan(out[1])
