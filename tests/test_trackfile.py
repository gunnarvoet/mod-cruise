import numpy as np
import pytest
import xarray as xr
from conftest import _track_dataset

from modcruise.grid import GridFile, GridSidecar
from modcruise.trackfile import (
    TRACK_CMAPS,
    TrackError,
    TrackFile,
    TrackSidecar,
    is_track,
    load_track_sidecar,
)


def _write(tmp_path, ds, name="t", **kw):
    p = tmp_path / f"{name}.nc"
    ds.to_netcdf(p, **kw)
    return p


def _open(tmp_path, ds, sidecar=None, **kw):
    return TrackFile.open(_write(tmp_path, ds), "t", sidecar or TrackSidecar(), **kw)


# classification ------------------------------------------------------------


def test_track_is_classified(track_file):
    with xr.open_dataset(track_file) as ds:
        assert is_track(ds)


def test_track_with_coordinate_latlon_is_classified(tmp_path):
    p = _write(tmp_path, _track_dataset(lat_as_coord=True))
    with xr.open_dataset(p) as ds:
        assert is_track(ds)


def test_grid_fixtures_are_not_tracks(sst_file, sst_file_360):
    for p in (sst_file, sst_file_360):
        with xr.open_dataset(p) as ds:
            assert not is_track(ds)


def test_shared_non_time_dimension_is_not_a_track(tmp_path):
    obs = np.arange(5)
    ds = xr.Dataset(
        {"v": (("obs",), np.zeros(5))},
        coords={
            "lat": ("obs", 30.0 + obs * 0.1, {"units": "degrees_north"}),
            "lon": ("obs", -20.0 + obs * 0.1, {"units": "degrees_east"}),
        },
    )
    p = _write(tmp_path, ds)
    with xr.open_dataset(p) as ds2:
        assert not is_track(ds2)
    # the grid reader keeps its own error for such a file
    with pytest.raises(Exception, match="share the dimension"):
        GridFile.open(p, "t", GridSidecar())


# reading -------------------------------------------------------------------


def test_open_reads_arrays(track_file):
    tf = TrackFile.open(track_file, "cruise", TrackSidecar())
    info = tf.info
    assert info.n == 180
    assert tf.t.dtype == np.int64
    assert np.all(np.diff(tf.t) > 0)
    assert tf.lat.dtype == np.float64 and tf.lon.dtype == np.float64
    assert info.default_var == "sst"
    assert info.gap_s == 300
    assert [v.name for v in info.vars] == ["sst", "sss"]
    sst = info.vars[0]
    assert sst.title == "Sea surface temperature"
    assert sst.unit == "degC"
    assert sst.cmap == "viridis"
    assert sst.fixed is False
    assert tf.values["sst"].dtype == np.float64
    t0, t1 = info.time_range
    assert t0.tzinfo is not None
    assert (t1 - t0).total_seconds() == 179 * 60
    assert "viridis" in TRACK_CMAPS


def test_unsorted_and_duplicate_times(tmp_path):
    ds = _track_dataset()
    idx = np.random.default_rng(1).permutation(180)
    ds = ds.isel(time=idx)
    time = ds.time.values.copy()
    time[0] = time[1]  # a duplicate
    ds = ds.assign_coords(time=time)
    tf = _open(tmp_path, ds)
    assert tf.info.n == 179
    assert np.all(np.diff(tf.t) > 0)


def test_duplicate_time_keeps_the_first(tmp_path):
    ds = _track_dataset(n=5)
    time = ds.time.values.copy()
    time[3] = time[2]
    ds = ds.assign_coords(time=time)
    tf = _open(tmp_path, ds)
    assert tf.info.n == 4
    assert tf.values["sst"][2] == pytest.approx(ds.sst.values[2])


def test_nan_positions_dropped(tmp_path):
    ds = _track_dataset()
    lat = ds.lat.values.copy()
    lon = ds.lon.values.copy()
    lat[10] = np.nan
    lon[20] = np.nan
    ds["lat"] = ("time", lat, ds.lat.attrs)
    ds["lon"] = ("time", lon, ds.lon.attrs)
    tf = _open(tmp_path, ds)
    assert tf.info.n == 178
    assert np.isfinite(tf.lat).all() and np.isfinite(tf.lon).all()


def test_lon_0_360_normalized(tmp_path):
    ds = _track_dataset()
    ds["lon"] = ("time", 343.0 + 0.001 * np.arange(180), ds.lon.attrs)
    tf = _open(tmp_path, ds)
    assert tf.lon[0] == pytest.approx(-17.0)


def test_antimeridian_error(tmp_path):
    ds = _track_dataset(n=4)
    ds["lon"] = ("time", np.array([179.8, 179.9, -179.9, -179.8]), ds.lon.attrs)
    with pytest.raises(TrackError, match="antimeridian"):
        _open(tmp_path, ds)


def test_nodata(tmp_path):
    ds = _track_dataset()
    sst = ds.sst.values.copy()
    sst[5] = np.nan  # written as the fill value
    sst[7] = 99.0  # outside valid_range
    ds["sst"] = ("time", sst, {**ds.sst.attrs, "valid_range": [10.0, 30.0]})
    p = _write(tmp_path, ds, encoding={"sst": {"_FillValue": -999.0}})
    tf = TrackFile.open(p, "t", TrackSidecar())
    assert np.isnan(tf.values["sst"][5]) and np.isnan(tf.values["sst"][7])
    out = tf.data()["vars"]["sst"]
    assert out[5] is None and out[7] is None
    assert out[6] is not None


def test_percentile_range_ignores_spike(tmp_path):
    ds = _track_dataset()
    sst = ds.sst.values.copy()
    sst[90] = 99.0
    ds["sst"] = ("time", sst, ds.sst.attrs)
    tf = _open(tmp_path, ds)
    v = tf.info.vars[0]
    assert v.vmax < 19.1
    assert v.vmin >= 18.0


def test_constant_variable_range_is_widened(tmp_path):
    ds = _track_dataset()
    ds["sst"] = ("time", np.full(180, 20.0), ds.sst.attrs)
    v = _open(tmp_path, ds).info.vars[0]
    assert v.vmin < 20.0 < v.vmax


def test_data_is_json_ready(track_file):
    import json

    tf = TrackFile.open(track_file, "t", TrackSidecar())
    d = tf.data()
    assert set(d) == {"t", "lat", "lon", "vars"}
    assert set(d["vars"]) == {"sst", "sss"}
    assert all(type(x) is int for x in d["t"][:3])
    assert len(d["lat"]) == 180
    assert d["lat"][1] == round(30.001, 5)
    json.dumps(d)


# sidecar -------------------------------------------------------------------


def test_sidecar_styles(tmp_path):
    side = load_track_sidecar(
        _toml(
            tmp_path,
            'var = "sss"\ngap_s = 120\n[vars.sst]\nvmin = 18\nvmax = 24\ncmap = "RdYlBu_r"\n',
        )
    )
    tf = _open(tmp_path, _track_dataset(), side)
    assert tf.info.default_var == "sss"
    assert tf.info.gap_s == 120
    sst = tf.info.vars[0]
    assert sst.fixed is True
    assert (sst.vmin, sst.vmax, sst.cmap) == (18.0, 24.0, "RdYlBu_r")
    assert tf.info.vars[1].fixed is False


def test_sidecar_one_bound_is_not_fixed(tmp_path):
    side = TrackSidecar.model_validate({"vars": {"sst": {"vmin": 10}}})
    v = _open(tmp_path, _track_dataset(), side).info.vars[0]
    assert v.vmin == 10.0 and v.fixed is False


def test_sidecar_title_unit_override(tmp_path):
    side = TrackSidecar.model_validate(
        {"title": "Underway", "vars": {"sst": {"title": "SST", "unit": "C"}}}
    )
    tf = _open(tmp_path, _track_dataset(), side)
    assert tf.info.title == "Underway"
    assert (tf.info.vars[0].title, tf.info.vars[0].unit) == ("SST", "C")


def _toml(tmp_path, text, name="s"):
    p = tmp_path / f"{name}.toml"
    p.write_text(text)
    return p


def test_sidecar_errors(tmp_path):
    assert load_track_sidecar(tmp_path / "none.toml") == TrackSidecar()
    with pytest.raises(TrackError, match="s.toml: bogus"):
        load_track_sidecar(_toml(tmp_path, "bogus = 1\n"))
    with pytest.raises(TrackError, match="vars.sst.bogus"):
        load_track_sidecar(_toml(tmp_path, "[vars.sst]\nbogus = 1\n"))
    with pytest.raises(TrackError, match="vmin"):
        load_track_sidecar(_toml(tmp_path, "[vars.sst]\nvmin = 5\nvmax = 5\n"))
    with pytest.raises(TrackError, match="cmap"):
        load_track_sidecar(_toml(tmp_path, '[vars.sst]\ncmap = "nope"\n'))
    with pytest.raises(TrackError, match="gap_s"):
        load_track_sidecar(_toml(tmp_path, "gap_s = 0\n"))
    with pytest.raises(TrackError, match="s.toml"):
        load_track_sidecar(_toml(tmp_path, "this is not toml\n"))
    side = load_track_sidecar(_toml(tmp_path, "[vars.nope]\ntitle = 'x'\n"))
    with pytest.raises(TrackError, match="vars.nope"):
        _open(tmp_path, _track_dataset(), side)
    with pytest.raises(TrackError, match="var"):
        _open(tmp_path, _track_dataset(), TrackSidecar(var="nope"))


# size and errors -----------------------------------------------------------


def test_thinning(tmp_path):
    n = 600
    time = np.datetime64("2025-10-26T08:00:00", "ns") + np.arange(n) * np.timedelta64(1, "s")
    i = np.arange(n, dtype=float)
    ds = xr.Dataset(
        {
            "v": ("time", i),
            "lat": ("time", 30.0 + i * 1e-4, {"units": "degrees_north"}),
            "lon": ("time", -20.0 + i * 1e-4, {"units": "degrees_east"}),
        },
        coords={"time": time},
    )
    tf = _open(tmp_path, ds, max_points=100)
    assert tf.info.n <= 100
    assert tf.info.n == tf.t.size == tf.values["v"].size
    # one-minute bins: the first holds seconds 0 to 59
    assert tf.values["v"][0] == pytest.approx(29.5)
    assert tf.lat[0] == pytest.approx(30.0 + 29.5e-4)
    assert np.all(np.diff(tf.t) > 0)


def test_thinning_uses_whole_minute_bins(tmp_path):
    n = 3 * 3600
    time = np.datetime64("2025-10-26T08:00:00", "ns") + np.arange(n) * np.timedelta64(1, "s")
    ds = xr.Dataset(
        {
            "v": ("time", np.arange(n, dtype=float)),
            "lat": ("time", np.full(n, 30.0), {"units": "degrees_north"}),
            "lon": ("time", np.full(n, -20.0), {"units": "degrees_east"}),
        },
        coords={"time": time},
    )
    tf = _open(tmp_path, ds, max_points=50)
    assert tf.info.n <= 50
    step = np.diff(tf.t)
    assert step.min() >= 60 and (step % 60 == 0).all()


def _wide(n, nvars, seed=0):
    """A one-second track of ``n`` points, shuffled, with ``nvars`` noisy variables."""
    rng = np.random.default_rng(seed)
    time = np.datetime64("2025-10-26T08:00:00", "ns") + np.arange(n) * np.timedelta64(1, "s")
    i = np.arange(n, dtype=float)
    data = {
        "lat": ("time", 30.0 + i * 1e-5, {"units": "degrees_north"}),
        "lon": ("time", -20.0 + i * 1e-5, {"units": "degrees_east"}),
    }
    for k in range(nvars):
        z = k + rng.standard_normal(n)
        z[rng.random(n) < 0.05] = np.nan
        data[f"v{k:02d}"] = ("time", z, {"valid_max": k + 2.0})
    order = rng.permutation(n)
    return xr.Dataset(data, coords={"time": time}).isel(time=order)


def test_wide_thinned_file_equals_each_variable_alone(tmp_path):
    ds = _wide(20_000, 6)
    lat = ds.lat.values.copy()
    lat[5] = np.nan  # a point without a position is dropped for every variable
    ds["lat"] = ("time", lat, ds.lat.attrs)
    tf = _open(tmp_path, ds, max_points=500)
    assert tf.info.n <= 500
    for k in range(6):
        v = f"v{k:02d}"
        alone = TrackFile.open(
            _write(tmp_path, ds[["lat", "lon", v]], name=v), v, TrackSidecar(), 500
        )
        np.testing.assert_array_equal(tf.t, alone.t)
        np.testing.assert_array_equal(tf.lat, alone.lat)
        np.testing.assert_array_equal(tf.values[v], alone.values[v])
        assert tf.info.vars[k] == alone.info.vars[0]


def test_wide_file_is_reduced_one_variable_at_a_time(tmp_path):
    import tracemalloc

    n, nvars = 50_000, 40
    p = _write(tmp_path, _wide(n, nvars))
    tracemalloc.start()
    try:
        tf = TrackFile.open(p, "t", TrackSidecar(), max_points=1000)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(tf.values) == nvars and tf.info.n <= 1000
    # all variables at full length would be nvars * n * 8 bytes (16 MB) at least;
    # one at a time the peak is a few full-length columns (t, lat, lon, indices), and a
    # cached dataset would keep every variable read (20 MB)
    assert peak < 20 * n * 8, f"peak {peak / 1e6:.1f} MB"


def test_errors(tmp_path):
    only_pos = _track_dataset().drop_vars(["sst", "sss"])
    with pytest.raises(TrackError, match="t: .*numeric"):
        _open(tmp_path, only_pos)
    with pytest.raises(TrackError, match="t: .*two points"):
        _open(tmp_path, _track_dataset(n=1))
    bad = tmp_path / "bad.nc"
    bad.write_bytes(b"not a netcdf file")
    with pytest.raises(TrackError, match="bad: "):
        TrackFile.open(bad, "bad", TrackSidecar())
    with pytest.raises(TrackError, match="gone: "):
        TrackFile.open(tmp_path / "gone.nc", "gone", TrackSidecar())


def test_not_a_track_is_an_error(sst_file):
    with pytest.raises(TrackError, match="grid: "):
        TrackFile.open(sst_file, "grid", TrackSidecar())


def test_variables_on_other_dimensions_are_ignored(tmp_path):
    ds = _track_dataset()
    ds["profile"] = (("z",), np.arange(4.0))
    ds["label"] = ("time", np.array(["a"] * 180))
    tf = _open(tmp_path, ds)
    assert [v.name for v in tf.info.vars] == ["sst", "sss"]


def test_thinning_picks_the_smallest_whole_minute_bin(tmp_path):
    # 1000 minutes at 1 s: 91-minute bins give 11 bins, 100-minute bins would give 11 too
    # but are not the smallest that fit
    n = 1000 * 60 + 1
    time = np.datetime64("2025-10-26T08:00:00", "ns") + np.arange(n) * np.timedelta64(1, "s")
    ds = xr.Dataset(
        {
            "v": ("time", np.arange(n, dtype=float)),
            "lat": ("time", np.full(n, 30.0), {"units": "degrees_north"}),
            "lon": ("time", np.full(n, -20.0), {"units": "degrees_east"}),
        },
        coords={"time": time},
    )
    tf = _open(tmp_path, ds, max_points=11)
    assert tf.info.n == 11
    # the last bin is partial, so its mean time is off the 91-minute grid
    assert set(np.diff(tf.t)[:-1]) == {91 * 60}
