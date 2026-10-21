import tomllib
from pathlib import Path

import numpy as np
import pytest
import xarray as xr

from modcruise import cli
from modcruise.basemap import (
    BOX_MARGIN_DEG,
    build,
    colormap_stops,
    decode_terrain_rgb,
    default_box,
    encode_terrain_rgb,
    pixel_centers,
    render_tile,
    tile_bounds,
    tiles_for_box,
)
from modcruise.bathymetry import Bathymetry
from modcruise.cruise import Cruise
from modcruise.models import BasemapConfig, CruiseConfig, GridSpec

MADEIRA = Path.home() / "Projects/madeira/data"
MADEIRA_GRIDS = [
    GridSpec(
        name="em710-25m",
        path=MADEIRA / "cruises/dy202/mb/proc/dy202_em710_shelf_25m.nc",
        var="depth",
        positive_down=True,
    ),
    GridSpec(
        name="em122-50m",
        path=MADEIRA / "cruises/dy202/mb/proc/dy202_em122_cable_50m.nc",
        var="depth",
        positive_down=True,
    ),
    GridSpec(
        name="emodnet",
        path=MADEIRA / "external/bathy/madeira_emodnet_bathy.nc",
        var="elevation",
    ),
    GridSpec(
        name="srtm15",
        path=Path.home() / "Data/bathymetry/smith_sandwell/SRTM15_V2.6.nc",
        global_=True,
    ),
]


def test_tile_bounds_zoom0_and_known_tile():
    assert tile_bounds(0, 0, 0) == pytest.approx((-180.0, 180.0, -85.0511, 85.0511), abs=1e-3)
    w, e, s, n = tile_bounds(7, 58, 51)  # the tile holding Madeira's west edge
    assert w == pytest.approx(-16.875) and e == pytest.approx(-14.0625)
    assert s < 32.0 < 33.4 < n


def test_tiles_for_box_madeira_zoom7():
    # x = floor((lon + 180) / 360 * 128): 57.74 and 58.31; y from Mercator: 51.39 and 51.98
    assert tiles_for_box([-17.6, -16.0, 32.0, 33.4], 7) == [(57, 51), (58, 51)]


def test_pixel_centers_shape_and_order():
    lats, lons = pixel_centers(3, 4, 3)
    assert lats.shape == (256,) and lons.shape == (256,)
    assert lats[0] > lats[-1] and lons[0] < lons[-1]
    assert lons[0] == pytest.approx(45 / 512)  # half a pixel east of lon 0


def test_terrain_rgb_round_trip():
    e = np.array([[-4484.0, 3.6], [0.0, -10000.0]])
    assert decode_terrain_rgb(encode_terrain_rgb(e)) == pytest.approx(e, abs=0.1)
    assert encode_terrain_rgb(e).dtype == np.uint8


def _px(lats, lons, lat, lon):
    return int(np.argmin(np.abs(lats - lat))), int(np.argmin(np.abs(lons - lon)))


def test_render_tile_finest_wins_and_global_fills(
    grid_file_named, grid_file_360, grid_file_global, tmp_path
):
    # the [0, 360) grid is finest and covers lon -5..-1 and 0..5 at lat -5..5, the named
    # grid covers lat/lon -5..5, the global grid is -3000 everywhere with land at (30, 30);
    # the regional field is z = -1000 - 100 lat, which bilinear sampling reproduces exactly
    b = Bathymetry.from_specs(
        [
            GridSpec(name="wrapped", path=grid_file_360),
            GridSpec(name="fine", path=grid_file_named, var="elevation"),
            GridSpec(name="glob", path=grid_file_global, global_=True),
        ],
        root=tmp_path,
    )
    # zoom 3, x=3, y=3 spans lon -45..0 and lat 0..40.98
    tile = render_tile(b, 3, 3, 3, regional=True)
    lats, lons = pixel_centers(3, 3, 3)
    assert tile.shape == (256, 256) and not np.isnan(tile).any()
    i, j = _px(lats, lons, 2.0, -2.0)  # inside the wrapped grid, node 358 is lon -2
    assert tile[i, j] == pytest.approx(-1000.0 - 100.0 * lats[i], abs=0.01)
    i, j = _px(lats, lons, 0.5, -0.5)  # the wrapped grid's seam between nodes 359 and 0
    assert tile[i, j] == pytest.approx(-1000.0 - 100.0 * lats[i], abs=0.01)
    i, j = _px(lats, lons, 30.0, -30.0)
    assert tile[i, j] == pytest.approx(-3000.0)  # outside the regional grids
    # zoom 3, x=4, y=3 spans lon 0..45: land from the global grid is positive
    tile = render_tile(b, 3, 4, 3, regional=True)
    lats, lons = pixel_centers(3, 4, 3)
    i, j = _px(lats, lons, 30.0, 30.0)
    assert tile[i, j] > 0.0
    # the global-only render ignores the regional grids
    tile = render_tile(b, 3, 3, 3, regional=False)
    lats, lons = pixel_centers(3, 3, 3)
    i, j = _px(lats, lons, 2.0, -2.0)
    assert tile[i, j] == pytest.approx(-3000.0)


def test_load_window_strided_in_row_blocks(grid_file_global, monkeypatch):
    from modcruise import basemap

    monkeypatch.setattr(basemap, "BLOCK_BYTES", 36 * 4 * 4)  # four rows per block
    g = Bathymetry([grid_file_global])._grids[0]
    w = basemap.load_window(g, None, 3)
    assert w.lat.size == 7 and w.lon.size == 12  # 19 and 36 nodes, every third
    assert w.half_dlat == pytest.approx(15.0)
    assert w.lat[0] == -90 and w.lon[0] == -180
    # the land node at (30, 30) survives subsampling: indices 12 and 21 are multiples of 3
    assert w.z[np.argmin(np.abs(w.lat - 30)), np.argmin(np.abs(w.lon - 30))] == 100.0
    assert (w.z[w.z != 100.0] == -3000.0).all()


def test_sample_is_bilinear_between_nodes():
    from modcruise.basemap import Window, sample

    w = Window(
        lat=np.array([0.0, 1.0]),
        lon=np.array([0.0, 1.0]),
        z=np.array([[0.0, 100.0], [200.0, 300.0]], dtype=np.float32),
        half_dlat=0.5,
        half_dlon=0.5,
    )
    out = sample(w, np.array([0.25]), np.array([0.5]))
    assert out[0, 0] == pytest.approx(0.25 * 200 + 0.5 * 100)  # 50 + 50
    # beyond the outer nodes the nearest node still answers within half a step
    assert sample(w, np.array([1.4]), np.array([0.0]))[0, 0] == pytest.approx(200.0)
    assert np.isnan(sample(w, np.array([1.6]), np.array([0.0]))[0, 0])


def test_sample_falls_back_to_nearest_beside_nan():
    from modcruise.basemap import Window, sample

    w = Window(
        lat=np.array([0.0, 1.0]),
        lon=np.array([0.0, 1.0]),
        z=np.array([[0.0, np.nan], [200.0, 300.0]], dtype=np.float32),
        half_dlat=0.5,
        half_dlon=0.5,
    )
    # the cell has a NaN corner, so the nearest valid node answers
    assert sample(w, np.array([0.2]), np.array([0.9]))[0, 0] == pytest.approx(0.0) or sample(
        w, np.array([0.2]), np.array([0.9])
    )[0, 0] == pytest.approx(300.0)
    assert not np.isnan(sample(w, np.array([0.2]), np.array([0.9]))[0, 0])


def test_colormap_stops_span_depth_and_land():
    stops = colormap_stops("Blues_r")
    assert stops[0][0] == -6000 and stops[0][1].startswith("#") and len(stops[0][1]) == 7
    assert [s[0] for s in stops[-2:]] == [0.0, 4000.0]
    assert stops[-1][1] == "#c8c0a8"


def _tiny_cruise(tmp_path, grid_file_named, grid_file_global):
    cfg = CruiseConfig(
        name="n",
        ship="s",
        cruise_id="c",
        bathymetry=[
            GridSpec(name="fine", path=grid_file_named, var="elevation"),
            GridSpec(name="glob", path=grid_file_global, global_=True),
        ],
        basemap=BasemapConfig(box=[-2, 2, -2, 2], max_zoom=3, global_max_zoom=1),
    )
    return Cruise.init(tmp_path / "x", cfg)


def test_build_writes_tiles_and_manifest(tmp_path, grid_file_named, grid_file_global):
    c = _tiny_cruise(tmp_path, grid_file_named, grid_file_global)
    counts = build(c, log=lambda *a: None)
    assert counts == {0: 1, 1: 4, 2: 4, 3: 4}
    assert (tmp_path / "x/basemap/terrain/3/4/3.png").exists()
    manifest = tomllib.loads((tmp_path / "x/basemap/manifest.toml").read_text())
    assert manifest["grids"] == ["fine", "glob"] and manifest["colormap"] == "Blues_r"
    assert manifest["box"] == [-2, 2, -2, 2] and manifest["max_zoom"] == 3
    assert manifest["thick_contours_m"] == [1000, 2000, 3000, 4000]
    # box tiles reach beyond the box; the global grid fills them, never the nodata value
    from PIL import Image

    e = decode_terrain_rgb(np.asarray(Image.open(tmp_path / "x/basemap/terrain/3/4/3.png")))
    assert int((e < -9000).sum()) == 0
    assert e.min() == pytest.approx(-3000.0, abs=1)
    # a second build without force rewrites nothing
    before = (tmp_path / "x/basemap/terrain/3/4/3.png").stat().st_mtime_ns
    build(c, log=lambda *a: None)
    assert (tmp_path / "x/basemap/terrain/3/4/3.png").stat().st_mtime_ns == before


def test_build_box_defaults_to_regional_extent(tmp_path, grid_file_named, grid_file_global):
    cfg = CruiseConfig(
        name="n",
        ship="s",
        cruise_id="c",
        bathymetry=[
            GridSpec(name="fine", path=grid_file_named, var="elevation"),
            GridSpec(name="glob", path=grid_file_global, global_=True),
        ],
        basemap=BasemapConfig(max_zoom=2, global_max_zoom=1),
    )
    c = Cruise.init(tmp_path / "y", cfg)
    build(c, log=lambda *a: None)
    manifest = tomllib.loads((tmp_path / "y/basemap/manifest.toml").read_text())
    assert manifest["box"] == pytest.approx([-5.2, 5.2, -5.2, 5.2])


def test_cli_basemap(tmp_path, grid_file_named, grid_file_global, capsys):
    _tiny_cruise(tmp_path, grid_file_named, grid_file_global)
    assert cli.main(["basemap", str(tmp_path / "x")]) == 0
    assert (tmp_path / "x/basemap/manifest.toml").exists()
    assert "zoom 3" in capsys.readouterr().out


@pytest.mark.slow
@pytest.mark.skipif(
    not all(g.path.exists() for g in MADEIRA_GRIDS), reason="Madeira grids or SRTM15+ missing"
)
def test_build_madeira_box_zoom7(tmp_path):
    cfg = CruiseConfig(
        name="Madeira",
        ship="RRS James Cook",
        cruise_id="JC",
        bathymetry=MADEIRA_GRIDS,
        # south edge at 31 so the zoom 7 row below Madeira (y = 52, all sea) is in the box
        basemap=BasemapConfig(box=[-17.6, -16.0, 31.0, 33.4], max_zoom=7, global_max_zoom=6),
    )
    c = Cruise.init(tmp_path / "m", cfg)
    build(c, zooms=[7], log=lambda *a: None)
    from PIL import Image

    land = decode_terrain_rgb(np.asarray(Image.open(tmp_path / "m/basemap/terrain/7/57/51.png")))
    sea = decode_terrain_rgb(np.asarray(Image.open(tmp_path / "m/basemap/terrain/7/57/52.png")))
    assert land.max() > 0 and sea.max() < 0
    assert land.min() < -3000  # deep water in the same tile, so the grids were sampled


def test_render_tile_regional_grid_stays_in_its_longitude_span(
    grid_file_360, grid_file_global, tmp_path
):
    """A regional grid must not wrap around the globe: pixels in its latitude band but


    outside its longitude span come from the global grid. The wrapped grid alone answers


    inside its span, so the test fails if the [0, 360) grid is skipped."""

    b = Bathymetry.from_specs(
        [
            GridSpec(name="wrapped", path=grid_file_360),
            GridSpec(name="glob", path=grid_file_global, global_=True),
        ],
        root=tmp_path,
    )

    tile = render_tile(b, 3, 3, 3, regional=True)

    lats, lons = pixel_centers(3, 3, 3)

    i, j = _px(lats, lons, 2.0, -2.0)  # inside the wrapped grid

    assert tile[i, j] == pytest.approx(-1000.0 - 100.0 * lats[i], abs=0.01)

    i, j = _px(lats, lons, 2.0, -30.0)  # same latitude band, west of the grid

    assert tile[i, j] == pytest.approx(-3000.0)

    i, j = _px(lats, lons, 2.0, -6.5)  # just beyond the first node, past the half cell

    assert tile[i, j] == pytest.approx(-3000.0)


def test_cli_basemap_without_grids_prints_an_error(tmp_path, capsys):
    cfg = CruiseConfig(name="Empty", ship="RRS Test", cruise_id="EM01")
    Cruise.init(tmp_path / "e", cfg)
    assert cli.main(["basemap", str(tmp_path / "e")]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error:") and "no bathymetry grids" in err


def test_default_box_without_a_regional_grid_is_a_grid_error(tmp_path, grid_file_global):
    from modcruise.grid import GridError

    cfg = CruiseConfig(
        name="G",
        ship="RRS Test",
        cruise_id="G01",
        bathymetry=[GridSpec(name="glob", path=grid_file_global, global_=True)],
    )
    c = Cruise.init(tmp_path / "g", cfg)
    with pytest.raises(GridError):
        default_box(c.bathymetry)


def _grid_file(tmp_path, name, lon, value):
    lat = np.arange(-20.0, -18.99, 0.5)
    z = np.full((lat.size, lon.size), value)
    p = tmp_path / f"{name}.nc"
    xr.Dataset({"z": (("lat", "lon"), z)}, coords={"lat": lat, "lon": lon}).to_netcdf(p)
    return p


def _bathy_with(tmp_path, grid_file_global, lon, value=-500.0):
    reg = _grid_file(tmp_path, "reg", lon, value)
    specs = [
        GridSpec(name="reg", path=reg),
        GridSpec(name="glob", path=grid_file_global, global_=True),
    ]
    return Bathymetry.from_specs(specs, root=tmp_path)


def test_default_box_for_a_grid_ending_at_180(tmp_path, grid_file_global):
    b = _bathy_with(tmp_path, grid_file_global, np.arange(170.0, 180.01, 1.0))
    west, east, south, north = default_box(b)
    assert west == pytest.approx(170 - BOX_MARGIN_DEG)
    assert east == pytest.approx(180 + BOX_MARGIN_DEG)
    assert len(tiles_for_box([west, east, south, north], 7)) < 100


def test_grid_ending_at_180_renders_inside_its_span_only(tmp_path, grid_file_global):
    from modcruise.basemap import TileCache, load_window

    b = _bathy_with(tmp_path, grid_file_global, np.arange(170.0, 180.01, 1.0))
    reg, glob = b._grids
    w = load_window(reg, None)
    assert w.lon[0] == 170.0 and w.lon[-1] == 180.0 and np.all(np.diff(w.lon) == 1.0)
    # whole-grid windows, as build() loads them: render_tile's own per-tile windows would
    # mask the smear, since a tile box far from 180 selects no regional node at all
    cache = TileCache([w], load_window(glob, None), None)
    for lon, expected in [(177.0, -500.0), (20.0, -3000.0)]:
        (x, y) = tiles_for_box([lon, lon, -19.5, -19.5], 3)[0]
        tile = render_tile(b, 3, x, y, regional=True, cache=cache)
        lats, lons = pixel_centers(3, x, y)
        i, j = _px(lats, lons, -19.5, lon)
        assert tile[i, j] == pytest.approx(expected)


def test_grid_at_the_western_edge_is_unchanged(tmp_path, grid_file_global):
    from modcruise.basemap import _unwrapped_lons

    b = _bathy_with(tmp_path, grid_file_global, np.arange(-180.0, -169.99, 1.0))
    assert np.array_equal(_unwrapped_lons(b._grids[0]), np.arange(-180.0, -169.99, 1.0))


def test_grid_crossing_180_is_refused(tmp_path, grid_file_global):
    from modcruise.grid import GridError

    b = _bathy_with(tmp_path, grid_file_global, np.arange(175.0, 185.01, 1.0))
    with pytest.raises(GridError, match="crosses the antimeridian"):
        default_box(b)


def test_box_window_from_a_global_grid_has_no_seam_at_180(grid_file_global, tmp_path):
    from modcruise.basemap import load_window, sample

    b = Bathymetry.from_specs(
        [GridSpec(name="glob", path=grid_file_global, global_=True)], root=tmp_path
    )
    w = load_window(b._grids[0], [160.0, 180.0, -10.0, 10.0])
    assert w.lon[-1] == pytest.approx(180.0)  # the -180 node, wrapped to the east
    assert not np.isnan(sample(w, np.array([0.0]), np.array([179.9]))[0, 0])
    assert sample(w, np.array([0.0]), np.array([179.9]))[0, 0] == pytest.approx(-3000.0)


def test_all_nodata_tile_renders_as_nodata(tmp_path):
    lat = np.arange(-90.0, 91.0, 10.0)
    lon = np.arange(-180.0, 180.0, 10.0)
    z = np.full((lat.size, lon.size), -3000.0)
    z[lat > 60, :] = np.nan  # an ocean-only product: no values over the Arctic land
    p = tmp_path / "g.nc"
    xr.Dataset({"z": (("lat", "lon"), z)}, coords={"lat": lat, "lon": lon}).to_netcdf(p)
    b = Bathymetry.from_specs([GridSpec(name="g", path=p, global_=True)], root=tmp_path)
    (x, y) = tiles_for_box([10.0, 10.0, 80.0, 80.0], 3)[0]
    tile = render_tile(b, 3, x, y, regional=False)
    assert np.isnan(tile).all()
    assert (encode_terrain_rgb(tile) == encode_terrain_rgb(np.array([[np.nan]]))[0, 0]).all()


def test_full_globe_window_with_a_stride_not_dividing_the_columns(grid_file_global, tmp_path):
    from modcruise.basemap import load_window

    specs = [GridSpec(name="g", path=grid_file_global, global_=True)]
    b = Bathymetry.from_specs(specs, root=tmp_path)
    w = load_window(b._grids[0], [-180.0, 180.0, -90.0, 90.0], stride=5)  # 36 columns, 36 % 5 != 0
    assert w.lon.max() - w.lon.min() <= 360.0  # no pads beyond a window that already closes
    assert np.all(np.diff(w.lon) > 0)


def test_interior_longitude_gap_is_named(tmp_path, grid_file_global):
    from modcruise.grid import GridError

    lon = np.concatenate([np.arange(-20.0, -14.99, 1.0), np.arange(10.0, 15.01, 1.0)])
    b = _bathy_with(tmp_path, grid_file_global, lon)
    with pytest.raises(GridError, match="jump 25 degrees between -15 and 10; not a regular grid"):
        default_box(b)
