import numpy as np
import pytest
import xarray as xr
from pydantic import ValidationError

from modcruise.grid import (
    Dim,
    GridError,
    GridFile,
    GridSidecar,
    default_sel,
    load_sidecar,
    max_zoom_for,
    parse_sel,
    sel_text,
)


def _write(tmp_path, dims=None, lat=None, lon=None, units=None, name="w.nc"):
    """A file with a flat field on the given coordinates (``dims`` names them y and x)."""
    if dims is None:
        lat = np.arange(30.0, 33.0) if lat is None else lat
        lon = np.arange(-20.0, -16.0) if lon is None else lon
        dims = {"lat": lat, "lon": lon}
    names = list(dims)
    coords = {k: (k, v, {"units": units} if units else {}) for k, v in dims.items()}
    z = np.zeros((dims[names[0]].size, dims[names[1]].size))
    p = tmp_path / name
    xr.Dataset({"v": (tuple(names), z)}, coords=coords).to_netcdf(p)
    return p


def _curvilinear(tmp_path):
    y, x = np.arange(3), np.arange(4)
    lat2 = 30 + y[:, None] + 0.1 * x[None, :]
    lon2 = -20 + x[None, :] + 0.1 * y[:, None]
    ds = xr.Dataset(
        {"v": (("y", "x"), np.zeros((3, 4)))},
        coords={
            "nav_lat": (("y", "x"), lat2, {"units": "degrees_north"}),
            "nav_lon": (("y", "x"), lon2, {"units": "degrees_east"}),
        },
    )
    p = tmp_path / "curv.nc"
    ds.to_netcdf(p)
    return p


def test_reads_by_attributes_and_defaults(sst_file):
    g = GridFile.open(sst_file, "sst", GridSidecar())
    i = g.info
    assert (i.lat_name, i.lon_name, i.var) == ("lat", "lon", "sst")
    assert i.title == "Sea surface temperature" and i.unit == "degC" and i.cmap == "viridis"
    assert i.dims == [Dim("time", ["2026-11-10 06:00", "2026-11-11 06:00", "2026-11-12 06:00"], 2)]
    assert default_sel(i) == (2,) and i.opacity == 0.7 and i.footprint and i.interp == "linear"
    assert i.bounds == pytest.approx((-20.25, 29.75, -13.75, 36.25))
    w = g.slice((2,))
    assert w.z.dtype == np.float32 and w.lat[0] == 30 and w.lon[0] == -20
    assert i.vmin == pytest.approx(np.nanpercentile(w.z, 2))
    assert i.vmax == pytest.approx(np.nanpercentile(w.z, 98))


def test_reads_by_name_fill_value_and_maxzoom(mb_file):
    g = GridFile.open(mb_file, "mb", GridSidecar(cmap="Blues_r", vmin=-4500, vmax=-1500))
    assert g.info.dims == [] and default_sel(g.info) == ()
    assert np.isnan(g.slice(()).z[0, 0]) and g.info.vmin == -4500
    assert g.info.maxzoom == max_zoom_for(0.001, 32.15) == 12


def test_lon_360_descending_and_two_extra_dims(sst_file_360):
    g = GridFile.open(sst_file_360, "s", GridSidecar(var="sst"))
    assert g.info.bounds[0] == pytest.approx(-20.25)
    assert g.info.bounds[2] == pytest.approx(-13.75)
    w = g.slice((0, 2))
    assert w.lat[0] == 30 and w.lon[0] == -20 and w.z[0, 0] == pytest.approx(18.2)
    assert [d.name for d in g.info.dims] == ["depth", "time"]
    assert g.info.dims[0].labels == ["0 m", "10 m"] and default_sel(g.info) == (0, 2)
    assert parse_sel("1-0", g.info) == (1, 0) and sel_text((1, 0)) == "1-0"
    with pytest.raises(ValueError):
        parse_sel("2-0", g.info)


def test_candidate_rule_and_var(sst_file, capsys):
    assert GridFile.open(sst_file, "s", GridSidecar()).info.var == "sst"
    assert "also ssh" in capsys.readouterr().err
    assert GridFile.open(sst_file, "s", GridSidecar(var="ssh")).info.var == "ssh"
    with pytest.raises(GridError, match="no variable nope"):
        GridFile.open(sst_file, "s", GridSidecar(var="nope"))


def test_errors(tmp_path, sst_file):
    (tmp_path / "bad.nc").write_bytes(b"not a netcdf")
    with pytest.raises(GridError):
        GridFile.open(tmp_path / "bad.nc", "bad", GridSidecar())
    yx = {"y": np.arange(3.0), "x": np.arange(4.0)}
    with pytest.raises(GridError, match="no latitude"):
        GridFile.open(_write(tmp_path, dims=yx), "p", GridSidecar())
    with pytest.raises(GridError, match="in meters"):
        GridFile.open(_write(tmp_path, dims=yx, units="m", name="m.nc"), "p", GridSidecar())
    with pytest.raises(GridError, match="two-dimensional"):
        GridFile.open(_curvilinear(tmp_path), "c", GridSidecar())
    with pytest.raises(GridError, match="more than 2"):
        GridFile.open(sst_file, "s", GridSidecar(), max_steps=2)
    lon = np.array([178.0, 179.0, -179.0, -178.0, 10.0])
    with pytest.raises(GridError, match="antimeridian"):
        GridFile.open(_write(tmp_path, lon=lon, name="a.nc"), "a", GridSidecar())


def test_sidecar_loading(tmp_path):
    assert load_sidecar(tmp_path / "none.toml") == GridSidecar()
    (tmp_path / "s.toml").write_text('vmax = "high"\n')
    with pytest.raises(GridError, match="vmax"):
        load_sidecar(tmp_path / "s.toml")
    (tmp_path / "k.toml").write_text("colour = 1\n")
    with pytest.raises(GridError, match="colour"):
        load_sidecar(tmp_path / "k.toml")
    (tmp_path / "c.toml").write_text('cmap = "nope"\n')
    with pytest.raises(GridError, match="cmap"):
        load_sidecar(tmp_path / "c.toml")


def test_transposed_dims_render_the_same(tmp_path, sst_file):
    ds = xr.open_dataset(sst_file).transpose("time", "lon", "lat")
    p = tmp_path / "t.nc"
    ds.to_netcdf(p)
    a = GridFile.open(sst_file, "a", GridSidecar()).slice((2,))
    b = GridFile.open(p, "b", GridSidecar()).slice((2,))
    np.testing.assert_allclose(a.z, b.z)


def test_all_nodata_default_slice_is_an_error(tmp_path, sst_file):
    ds = xr.open_dataset(sst_file)
    ds["sst"][-1] = np.nan
    p = tmp_path / "n.nc"
    ds.to_netcdf(p)
    with pytest.raises(GridError, match="no valid values in the default slice 2026-11-12 06:00"):
        GridFile.open(p, "n", GridSidecar())


def test_scalar_coordinate_is_not_a_dimension(tmp_path, sst_file):
    p = tmp_path / "s.nc"
    xr.open_dataset(sst_file).isel(time=0).to_netcdf(p)
    assert GridFile.open(p, "s", GridSidecar()).info.dims == []


def test_degenerate_grid_is_an_error(tmp_path):
    with pytest.raises(GridError, match="two rows"):
        GridFile.open(_write(tmp_path, lat=np.array([30.0])), "d", GridSidecar())


def test_string_variable_is_a_grid_error(tmp_path):
    lat, lon = np.arange(30.0, 33.0), np.arange(-20.0, -16.0)
    names = np.full((3, 4), "abc", dtype="<U3")
    ds = xr.Dataset({"label": (("lat", "lon"), names)}, coords={"lat": lat, "lon": lon})
    p = tmp_path / "s.nc"
    ds.to_netcdf(p)
    with pytest.raises(GridError, match="s: "):
        GridFile.open(p, "s", GridSidecar())


def test_scalar_valid_range_is_ignored(tmp_path):
    lat, lon = np.arange(30.0, 33.0), np.arange(-20.0, -16.0)
    ds = xr.Dataset(
        {"v": (("lat", "lon"), np.ones((3, 4)), {"valid_range": 5.0})},
        coords={"lat": lat, "lon": lon},
    )
    p = tmp_path / "r.nc"
    ds.to_netcdf(p)
    assert GridFile.open(p, "r", GridSidecar()).slice(()).z[0, 0] == 1.0


def test_repeated_wrap_column_is_dropped(tmp_path):
    # global downloads often carry both 0 and 360; the duplicate column is dropped
    lon = np.arange(0.0, 360.01, 10.0)  # 37 values, 360 repeats 0
    lat = np.arange(-80.0, 81.0, 10.0)
    z = np.tile(lon[None, :], (lat.size, 1))
    p = tmp_path / "g.nc"
    xr.Dataset({"v": (("lat", "lon"), z)}, coords={"lat": lat, "lon": lon}).to_netcdf(p)
    g = GridFile.open(p, "g", GridSidecar())
    assert g.info.nlon == 36 and g.info.bounds[0] == pytest.approx(-185.0)
    w = g.slice(())
    assert w.z.shape == (lat.size, 36) and w.lon[0] == -180 and w.z[0, 0] == 180.0


def test_sidecar_range_order_is_an_error():
    with pytest.raises(ValidationError, match="vmin must be below vmax"):
        GridSidecar(vmin=5, vmax=5)


def test_cf_projected_axes_in_meters_are_rejected(tmp_path):
    x = np.arange(300000.0, 301001.0, 500.0)
    y = np.arange(4000000.0, 4001001.0, 500.0)
    ax = {"X": "projection_x_coordinate", "Y": "projection_y_coordinate"}
    attrs = {k: {"axis": k, "standard_name": v, "units": "metre"} for k, v in ax.items()}
    ds = xr.Dataset(
        {"v": (("y", "x"), np.zeros((y.size, x.size)))},
        coords={"x": ("x", x, attrs["X"]), "y": ("y", y, attrs["Y"])},
    )
    p = tmp_path / "utm.nc"
    ds.to_netcdf(p)
    with pytest.raises(GridError, match="in meters"):
        GridFile.open(p, "utm", GridSidecar())


@pytest.mark.parametrize("sidecar", [GridSidecar(), GridSidecar(vmin=0.0, vmax=1.0)])
def test_lat_and_lon_on_one_dimension_are_rejected(tmp_path, sidecar):
    obs = np.arange(5)
    ds = xr.Dataset(
        {"v": (("obs",), np.zeros(5))},
        coords={
            "lat": ("obs", 30.0 + obs * 0.1, {"units": "degrees_north"}),
            "lon": ("obs", -20.0 + obs * 0.1, {"units": "degrees_east"}),
        },
    )
    p = tmp_path / "track.nc"
    ds.to_netcdf(p)
    with pytest.raises(GridError, match="share the dimension"):
        GridFile.open(p, "track", sidecar)


def test_projected_axes_without_units_are_rejected_by_the_latitude_range(tmp_path):
    x = np.arange(300000.0, 301001.0, 500.0)
    y = np.arange(4000000.0, 4001001.0, 500.0)
    ds = xr.Dataset(
        {"v": (("y", "x"), np.zeros((y.size, x.size)))},
        coords={"x": ("x", x, {"axis": "X"}), "y": ("y", y, {"axis": "Y"})},
    )
    p = tmp_path / "utm_nounits.nc"
    ds.to_netcdf(p)
    with pytest.raises(GridError, match="latitude .* outside -90 to 90"):
        GridFile.open(p, "utm", GridSidecar())


def test_cf_projected_axes_in_kilometers_are_rejected(tmp_path):
    x = np.arange(300.0, 301.001, 0.5)
    y = np.arange(4000.0, 4001.001, 0.5)
    ax = {"X": "projection_x_coordinate", "Y": "projection_y_coordinate"}
    attrs = {k: {"axis": k, "standard_name": v, "units": "km"} for k, v in ax.items()}
    ds = xr.Dataset(
        {"v": (("y", "x"), np.zeros((y.size, x.size)))},
        coords={"x": ("x", x, attrs["X"]), "y": ("y", y, attrs["Y"])},
    )
    p = tmp_path / "utm_km.nc"
    ds.to_netcdf(p)
    with pytest.raises(GridError, match="in meters or kilometers"):
        GridFile.open(p, "utm_km", GridSidecar())


def test_interior_longitude_gap_is_named(tmp_path):
    lon = np.array([-20.0, -19.0, -18.0, 10.0, 11.0, 12.0])
    with pytest.raises(GridError, match="jump 28 degrees between -18 and 10; not a regular grid"):
        GridFile.open(_write(tmp_path, lon=lon, name="gap.nc"), "gap", GridSidecar())
