import tomllib

import numpy as np
import pytest
import xarray as xr

from modcruise import cli
from modcruise.grid import GridError
from modcruise.publish import layers_dir_for, publish_file, publish_grid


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
