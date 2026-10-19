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


def test_lookup_names_the_grid(grid_file, grid_file_named, tmp_path):
    b = Bathymetry.from_specs(
        [
            m.GridSpec(name="named", path=grid_file_named, var="elevation"),
            m.GridSpec(name="plain", path=grid_file, global_=True),
        ],
        root=tmp_path,
    )
    assert b.lookup(1.0, 1.0) == (pytest.approx(1100.0), "named")
    assert b.names == ["named", "plain"]


def test_from_specs_resolves_relative_path_and_detects_names(grid_file_named):
    b = Bathymetry.from_specs(
        [m.GridSpec(name="n", path=Path(grid_file_named.name), var="elevation")],
        root=grid_file_named.parent,
    )
    assert b.depth(1.0, 1.0) == pytest.approx(1100.0)


def test_fill_depths_records_grid(grid_file):
    b = Bathymetry([grid_file])
    plan = m.Plan(items=[m.Station(id="s", name="S", position=m.Position(lat=1, lon=1))])
    assert fill_depths(plan, b).items[0].depth_grid == "grid"


def test_profile_samples_along_great_circle(grid_file):
    b = Bathymetry([grid_file])
    rows = b.profile(0.0, 0.0, 2.0, 0.0, 3)
    assert [r[0] for r in rows] == pytest.approx([0.0, 1.0, 2.0], abs=1e-6)
    assert rows[1][2] == pytest.approx(1100.0)
    assert rows[1][3] == "grid"


def test_isobath_lines_at_expected_latitude(grid_file):
    lines = Bathymetry([grid_file]).isobath(1250.0, -1.0, 1.0, 1.0, 3.0)
    assert lines
    assert lines[0][:, 1] == pytest.approx(2.5, abs=1e-6)


def test_isobath_subsamples_a_huge_window(grid_file, monkeypatch):
    from modcruise import bathymetry

    monkeypatch.setattr(bathymetry, "ISOBATH_MAX_NODES", 16)
    # 11 by 11 nodes in the window: with a 16-node cap the stride is 3, so 4 by 4 nodes
    lines = Bathymetry([grid_file]).isobath(1250.0, -5.0, 5.0, -5.0, 5.0)
    assert lines
    assert lines[0][:, 1] == pytest.approx(2.5, abs=1e-6)


def test_snap_finds_isobath(grid_file):
    b = Bathymetry([grid_file])
    lat, lon = b.snap(2.0, 0.0, 1250.0, 60.0)
    assert lat == pytest.approx(2.5, abs=0.05)
    assert lon == pytest.approx(0.0, abs=0.05)
    assert b.snap(2.0, 0.0, 9000.0, 60.0) is None
