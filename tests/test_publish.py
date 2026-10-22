import re
import tomllib

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from modcruise import cli
from modcruise.grid import GridError
from modcruise.publish import (
    layers_dir_for,
    publish_file,
    publish_grid,
    publish_track,
    publish_track_file,
)
from modcruise.trackfile import TrackError


def test_publish_dataarray_writes_file_and_sidecar(tmp_path, sst_file):
    da = xr.open_dataset(sst_file)["sst"].isel(time=0)
    info = publish_grid(
        da, tmp_path / "share", "sst-day", title="SST", cmap="magma", vmin=15, vmax=25
    )
    assert info.title == "SST" and info.dims == []
    assert (tmp_path / "share" / "sst-day.nc").is_file()
    assert tomllib.loads((tmp_path / "share" / "sst-day.toml").read_text()) == {
        "title": "SST",
        "cmap": "magma",
        "vmin": 15,
        "vmax": 25,
    }
    assert not list((tmp_path / "share").glob("*.part"))


def test_publish_dataset_into_cruise_dir(cruise_dir, sst_file):
    info = publish_grid(xr.open_dataset(sst_file), cruise_dir, "sst", var="ssh")
    assert info.var == "ssh" and (cruise_dir / "layers" / "sst.nc").is_file()
    # var is a sidecar key the server needs to pick that variable; nothing else was given
    assert tomllib.loads((cruise_dir / "layers" / "sst.toml").read_text()) == {"var": "ssh"}
    assert layers_dir_for(cruise_dir) == cruise_dir / "layers"
    assert layers_dir_for(cruise_dir / "elsewhere") == cruise_dir / "elsewhere"


def test_publish_replaces_a_stale_sidecar(tmp_path, sst_file):
    da = xr.open_dataset(sst_file)["sst"]
    publish_grid(da, tmp_path / "s", "a", cmap="magma")
    publish_grid(da, tmp_path / "s", "a")
    assert not (tmp_path / "s" / "a.toml").exists()


def test_publish_bad_array_raises_and_leaves_nothing(tmp_path):
    da = xr.DataArray(
        np.zeros((3, 4)), dims=("y", "x"), coords={"y": np.arange(3.0), "x": np.arange(4.0)}
    )
    with pytest.raises(GridError, match="no latitude"):
        publish_grid(da, tmp_path / "share", "bad")
    assert list((tmp_path / "share").iterdir()) == []
    with pytest.raises(ValueError, match="name"):
        publish_grid(da, tmp_path / "share", "bad name")


def test_publish_file_defaults_to_the_stem(tmp_path, mb_file):
    info = publish_file(mb_file, tmp_path / "share", vmin=-4500, vmax=-1500)
    assert info.name == "mb" and (tmp_path / "share" / "mb.nc").is_file()


def test_cli_publish_and_layers(tmp_path, sst_file, capsys):
    share = tmp_path / "share"
    args = ["publish", "grid", str(share), str(sst_file), "--title", "SST"]
    assert cli.main([*args, "--opacity", "0.5", "--no-footprint"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("published sst: SST") and "13x13" in out and "dims time" in out
    side = tomllib.loads((share / "sst.toml").read_text())
    assert side == {"title": "SST", "opacity": 0.5, "footprint": False}
    (share / "bad.nc").write_bytes(b"junk")
    assert cli.main(["layers", str(share)]) == 0
    out = capsys.readouterr().out
    assert "sst" in out and "grid" in out and "ready" in out
    assert "bad" in out and "error" in out
    assert cli.main(["publish", "grid", str(share), str(share / "bad.nc")]) == 1
    assert "error:" in capsys.readouterr().err


def test_publish_track_dataset_round_trip(tmp_path, track_file):
    ds = xr.open_dataset(track_file)
    info = publish_track(ds, tmp_path / "share", "uw", title="Underway")
    assert info.name == "uw" and info.title == "Underway" and info.n == 180
    assert [v.name for v in info.vars] == ["sst", "sss"]
    assert (tmp_path / "share" / "uw.nc").is_file()
    assert not list((tmp_path / "share").glob("*.part"))


def test_publish_track_dataframe(tmp_path):
    t = pd.date_range("2025-10-26 08:00", periods=30, freq="min", tz="America/Los_Angeles")
    i = np.arange(30)
    df = pd.DataFrame(
        {"lat": 30.0 + 0.01 * i, "lon": -20.0 + 0.01 * i, "sst": 18.0 + i / 30}, index=t
    )
    info = publish_track(df, tmp_path / "share", "uw")
    assert info.n == 30 and [v.name for v in info.vars] == ["sst"]
    # 08:00 Pacific daylight time is 15:00 UTC
    assert info.time_range[0].hour == 15
    with pytest.raises(ValueError, match="DatetimeIndex"):
        publish_track(df.reset_index(drop=True), tmp_path / "share", "bad")
    assert not (tmp_path / "share" / "bad.nc").exists()


def test_publish_track_sidecar_only_given_keys(tmp_path, track_file):
    ds = xr.open_dataset(track_file)
    share = tmp_path / "share"
    publish_track(
        ds,
        share,
        "uw",
        var="sss",
        gap_s=120,
        vars={"sst": {"cmap": "RdYlBu_r", "unit": "°C"}},
    )
    side = tomllib.loads((share / "uw.toml").read_text())
    assert side == {"var": "sss", "gap_s": 120, "vars": {"sst": {"cmap": "RdYlBu_r", "unit": "°C"}}}
    publish_track(ds, share, "uw")
    assert not (share / "uw.toml").exists()


def test_publish_track_bad_style_raises_before_writing(tmp_path, track_file):
    ds = xr.open_dataset(track_file)
    with pytest.raises(ValueError):
        publish_track(ds, tmp_path / "share", "uw", vars={"sst": {"cmap": "nope"}})
    assert not (tmp_path / "share").exists() or list((tmp_path / "share").iterdir()) == []


def test_publish_track_bad_dataset_leaves_nothing(tmp_path, track_file):
    ds = xr.open_dataset(track_file).drop_vars("lat")
    with pytest.raises(TrackError):
        publish_track(ds, tmp_path / "share", "bad")
    assert list((tmp_path / "share").iterdir()) == []


def test_publish_track_file_defaults_to_the_stem(tmp_path, track_file):
    info = publish_track_file(track_file, tmp_path / "share", gap_s=90)
    assert info.name == "track" and info.gap_s == 90
    assert tomllib.loads((tmp_path / "share" / "track.toml").read_text()) == {"gap_s": 90}


def test_cli_publish_track(tmp_path, track_file, capsys):
    share = tmp_path / "share"
    args = ["publish", "track", str(share), str(track_file), "--name", "uw", "--title", "Underway"]
    assert cli.main([*args, "--var", "sss", "--gap-s", "120"]) == 0
    out = capsys.readouterr().out.strip()
    assert out == (
        "published uw: Underway, 180 points, 2025-10-26 08:00 to 2025-10-26 10:59, vars sst, sss"
    )
    assert tomllib.loads((share / "uw.toml").read_text()) == {
        "title": "Underway",
        "var": "sss",
        "gap_s": 120,
    }
    (share / "bad.nc").write_bytes(b"junk")
    assert cli.main(["publish", "track", str(share), str(share / "bad.nc")]) == 1
    assert "error:" in capsys.readouterr().err


def test_cli_layers_lists_track(tmp_path, track_file, sst_file, capsys):
    share = tmp_path / "share"
    assert cli.main(["publish", "track", str(share), str(track_file), "--name", "uw"]) == 0
    assert cli.main(["publish", "grid", str(share), str(sst_file)]) == 0
    capsys.readouterr()
    assert cli.main(["layers", str(share)]) == 0
    lines = capsys.readouterr().out.splitlines()
    track = next(ln for ln in lines if ln.startswith("uw"))
    assert re.sub(r"\s+", " ", track) == (
        "uw track ready 180 points 2025-10-26 08:00 to 2025-10-26 10:59 vars sst, sss"
    )
    assert any(ln.startswith("sst") and "grid" in ln for ln in lines)
