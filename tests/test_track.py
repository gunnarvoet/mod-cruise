from datetime import UTC, datetime

import numpy as np
import xarray as xr

from modcruise.feed import PositionRecord
from modcruise.track import append_record, read_all, read_track, to_geojson, to_netcdf


def rec(t, lat=32.5, lon=-16.9):
    return PositionRecord(t, lat, lon, 9.0, 280.0, 281.0, None, "test")


def test_append_splits_by_utc_day_and_appends_on_reopen(tmp_path):
    a = rec(datetime(2025, 10, 26, 23, 59, 55, tzinfo=UTC))
    b = rec(datetime(2025, 10, 27, 0, 0, 5, tzinfo=UTC))
    assert append_record(tmp_path, a).name == "2025-10-26.csv"
    assert append_record(tmp_path, b).name == "2025-10-27.csv"
    append_record(tmp_path, rec(datetime(2025, 10, 27, 0, 0, 15, tzinfo=UTC)))
    lines = (tmp_path / "2025-10-27.csv").read_text().splitlines()
    assert lines[0] == "time,lat,lon,sog_kn,cog,heading,depth_m,source" and len(lines) == 3
    times = [r.time for r in read_all(tmp_path)]
    assert times == sorted(times) and len(times) == 3
    assert len(read_all(tmp_path, since=b.time)) == 2
    assert read_all(tmp_path)[0].depth_m is None


def test_read_track_skips_a_truncated_line(tmp_path, caplog):
    a = rec(datetime(2025, 10, 26, 23, 59, 45, tzinfo=UTC))
    b = rec(datetime(2025, 10, 26, 23, 59, 55, tzinfo=UTC))
    path = append_record(tmp_path, a)
    append_record(tmp_path, b)
    with open(path, "a") as f:
        f.write("2025-10-26T23:5")  # power loss mid-append
    rows = read_track(path)
    assert [r.time for r in rows] == [a.time, b.time]
    assert "2025-10-26.csv" in caplog.text and "1 unreadable" in caplog.text
    assert len(read_all(tmp_path)) == 2


def test_read_all_reparses_only_changed_files(tmp_path, monkeypatch):
    import modcruise.track as track

    a = rec(datetime(2025, 10, 26, 10, tzinfo=UTC))
    append_record(tmp_path, a)
    append_record(tmp_path, rec(datetime(2025, 10, 27, 10, tzinfo=UTC)))
    calls = []
    real = track.read_track
    monkeypatch.setattr(track, "read_track", lambda p: calls.append(p.name) or real(p))
    assert len(read_all(tmp_path)) == 2 and len(calls) == 2
    assert len(read_all(tmp_path)) == 2 and len(calls) == 2  # unchanged files: cached
    append_record(tmp_path, rec(datetime(2025, 10, 27, 10, 0, 10, tzinfo=UTC)))
    assert len(read_all(tmp_path)) == 3 and calls[2:] == ["2025-10-27.csv"]


def test_geojson_decimates(datadir):
    recs = read_track(datadir / "dy202-day3.csv")
    fc = to_geojson(recs, max_points=500)
    assert fc["geometry"]["type"] == "LineString"
    assert 450 <= len(fc["geometry"]["coordinates"]) <= 500
    assert fc["properties"]["count"] == 2880
    assert fc["properties"]["start"].startswith("2025-10-26T00:00")
    assert to_geojson(recs[:1])["geometry"]["type"] == "MultiLineString"


def test_netcdf_export(tmp_path, datadir):
    recs = read_track(datadir / "dy202-day3.csv")
    to_netcdf(recs, tmp_path / "t.nc")
    ds = xr.open_dataset(tmp_path / "t.nc")
    assert ds.sizes["time"] == 2880 and float(ds.lat.max()) < 32.7
    assert np.isnan(ds.depth_m).all()
    assert str(ds.source.values[0]).startswith("techsas:")
