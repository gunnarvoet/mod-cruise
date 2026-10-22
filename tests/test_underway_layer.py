import logging
import shutil
import sys
import tomllib
import types
from pathlib import Path

import numpy as np
import pytest
import xarray as xr
from pydantic import ValidationError

from modcruise import models as m
from modcruise import underway_layer as ul
from modcruise.cli import main
from modcruise.cruise import Cruise

UW_SRC = Path.home() / "Projects" / "python" / "underway" / "src"
MOTIVE = Path.home() / "Projects" / "motive" / "data" / "cruises" / "cruise2"
T0 = np.datetime64("2025-10-24T00:00:00", "ns")


def _gps(n_s=600, lon0=-20.0, step=1e-5):
    """1 Hz positions for ``n_s`` seconds from ``T0``."""
    i = np.arange(n_s)
    return xr.Dataset(
        {
            "lat": ("time", 30.0 + step * i, {"long_name": "latitude", "units": "degrees_north"}),
            "lon": ("time", lon0 + step * i, {"long_name": "longitude", "units": "degrees_east"}),
        },
        coords={"time": T0 + i * np.timedelta64(1, "s")},
    )


def _tsg(n=72, every_s=10):
    """``sst`` and ``sss`` every ``every_s`` seconds; 72 samples reach 12 minutes."""
    i = np.arange(n)
    return xr.Dataset(
        {
            "sst": (
                "time",
                18.0 + 0.01 * i,
                {"long_name": "sea surface temperature", "units": "°C"},
            ),
            "sss": (
                "time",
                35.0 + 0.001 * i,
                {"long_name": "sea surface salinity", "units": "psu"},
            ),
        },
        coords={"time": T0 + i * np.timedelta64(every_s, "s")},
    )


def _sbe38(n=10):
    i = np.arange(n)
    return xr.Dataset(
        {"surfacetemp": ("time", 17.0 + 0.1 * i, {"long_name": "hull temp", "units": "C"})},
        coords={"time": T0 + i * np.timedelta64(60, "s")},
    )


def _empty():
    return xr.Dataset(coords={"time": np.array([], dtype="datetime64[ns]")})


class FakeCruise:
    """The part of ``underway.Cruise`` the producer uses."""

    def __init__(self, data, sync_error=None, read_errors=()):
        self.data = data
        self.sources = dict.fromkeys(data)
        self.sync_error = sync_error
        self.read_errors = set(read_errors)
        self.synced = []
        self.reads = []

    def sync(self, *names):
        self.synced.append(names)
        if self.sync_error is not None:
            raise self.sync_error

    def read(self, name):
        self.reads.append(name)
        if name in self.read_errors:
            raise OSError(f"{name}: unreadable")
        return self.data[name]


def _cfg(**kw):
    base = dict(
        ship="discovery",
        cruise_id="DY202",
        local_dir="/tmp/x",
        sources={"tsg": ["sst", "sss"], "sbe38": ["surfacetemp"]},
    )
    return m.UnderwayLayerConfig(**{**base, **kw})


def _data(**kw):
    return {"gps": _gps(), "tsg": _tsg(), "sbe38": _sbe38(), **kw}


# build_track


def test_build_track_bins_and_joins():
    ds = ul.build_track(_gps(), {"tsg": _tsg()}, {"tsg": ["sst", "sss"]}, bin_s=60)
    # ten minutes of positions; tsg samples after minute 10 have no position
    assert ds.sizes["time"] == 10
    assert ds.time.values[0] == T0 and ds.time.values[-1] == T0 + np.timedelta64(540, "s")
    assert float(ds.lat[0]) == pytest.approx(30.0 + 1e-5 * 29.5)
    assert float(ds.lon[3]) == pytest.approx(-20.0 + 1e-5 * (180 + 29.5))
    assert float(ds.sst[0]) == pytest.approx(18.0 + 0.01 * 2.5)  # median of six samples
    assert float(ds.sss[9]) == pytest.approx(35.0 + 0.001 * 56.5)
    assert ds.sst.attrs == {"long_name": "sea surface temperature", "units": "°C"}
    assert ds.lat.attrs["units"] == "degrees_north" and ds.lon.attrs["units"] == "degrees_east"


def test_build_track_drops_bins_without_position_keeps_bins_without_data():
    tsg = _tsg().isel(time=slice(0, 24))  # four minutes of data
    ds = ul.build_track(_gps(), {"tsg": tsg}, {"tsg": ["sst"]}, bin_s=60)
    assert ds.sizes["time"] == 10
    assert np.isfinite(ds.sst.values[:4]).all() and np.isnan(ds.sst.values[4:]).all()


def test_build_track_lon_mean_does_not_fold_across_the_antimeridian():
    gps = _gps(n_s=60, lon0=179.9997)  # crosses 180 after 30 s
    gps["lon"] = (gps.lon + 180.0) % 360.0 - 180.0  # as a GPS reports it
    ds = ul.build_track(gps, {}, {}, bin_s=60)
    # the unwrapped mean is 179.9997 + 29.5e-5; a plain mean would be near 0
    assert float(ds.lon[0]) == pytest.approx(179.999995, abs=1e-7)


def test_build_track_bin_width_follows_bin_s():
    ds = ul.build_track(_gps(), {}, {}, bin_s=120)
    assert ds.sizes["time"] == 5


def test_build_track_skips_missing_variable_with_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="modcruise.underway_layer"):
        ds = ul.build_track(_gps(), {"tsg": _tsg()}, {"tsg": ["sst", "chl"]}, bin_s=60)
    assert "sst" in ds and "chl" not in ds
    assert "chl" in caplog.text and "tsg" in caplog.text


def test_build_track_empty_source_gives_nan_variable():
    ds = ul.build_track(_gps(), {"tsg": _empty()}, {"tsg": ["sst"]}, bin_s=60)
    assert ds.sizes["time"] == 10 and np.isnan(ds.sst.values).all()


def test_build_track_without_positions_is_empty():
    gps = _gps()
    gps["lat"][:] = np.nan
    assert ul.build_track(gps, {}, {}, bin_s=60).sizes["time"] == 0
    assert ul.build_track(_empty(), {}, {}, bin_s=60).sizes["time"] == 0


# cycle


def test_cycle_writes_track_and_sidecar(tmp_path):
    cruise = FakeCruise(_data())
    info = ul.cycle(_cfg(), cruise, tmp_path)
    assert info is not None and info.name == "underway" and info.n == 10
    assert {v.name for v in info.vars} == {"sst", "sss", "surfacetemp"}
    assert cruise.synced == [("gps", "tsg", "sbe38")]
    side = tomllib.loads((tmp_path / "underway.toml").read_text())
    assert side["title"] == "Underway DY202" and side["gap_s"] == 300
    assert side["vars"]["sst"] == {"title": "sea surface temperature", "unit": "°C"}
    assert not (tmp_path / "underway.nc.part").exists()


def test_cycle_gps_listed_as_a_source_is_read_once(tmp_path):
    gps = _gps()
    gps["sog"] = ("time", np.full(600, 5.0), {"long_name": "speed over ground", "units": "m/s"})
    cruise = FakeCruise({"gps": gps})
    info = ul.cycle(_cfg(sources={"gps": ["sog"]}), cruise, tmp_path)
    assert [v.name for v in info.vars] == ["sog"]
    assert cruise.reads == ["gps"] and cruise.synced == [("gps",)]


def test_cycle_sync_failure_still_writes(tmp_path, caplog):
    cruise = FakeCruise(_data(), sync_error=RuntimeError("share not mounted"))
    with caplog.at_level(logging.WARNING, logger="modcruise.underway_layer"):
        info = ul.cycle(_cfg(), cruise, tmp_path)
    assert info is not None and (tmp_path / "underway.nc").is_file()
    assert "share not mounted" in caplog.text


def test_cycle_read_failure_of_one_source_still_writes(tmp_path, caplog):
    cruise = FakeCruise(_data(), read_errors={"sbe38"})
    with caplog.at_level(logging.WARNING, logger="modcruise.underway_layer"):
        info = ul.cycle(_cfg(), cruise, tmp_path)
    assert {v.name for v in info.vars} == {"sst", "sss"}
    assert "sbe38" in caplog.text


@pytest.mark.parametrize("kind", ["empty", "all_nan"])
def test_cycle_source_without_data_still_writes_positions(tmp_path, kind):
    tsg = _empty() if kind == "empty" else _tsg().map(lambda v: v * np.nan, keep_attrs=True)
    info = ul.cycle(_cfg(), FakeCruise(_data(tsg=tsg)), tmp_path)
    assert info is not None and info.n == 10
    with xr.open_dataset(tmp_path / "underway.nc") as ds:
        assert np.isnan(ds.sst.values).all() and np.isfinite(ds.surfacetemp.values).all()
        assert np.isfinite(ds.lat.values).all()


@pytest.mark.parametrize("how", ["empty", "unreadable"])
def test_cycle_without_gps_writes_nothing(tmp_path, how):
    data = _data(gps=_empty())
    cruise = FakeCruise(data, read_errors={"gps"} if how == "unreadable" else ())
    assert ul.cycle(_cfg(), cruise, tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_cycle_write_failure_returns_none(tmp_path, monkeypatch, caplog):
    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(ul, "publish_track", broken)
    with caplog.at_level(logging.WARNING, logger="modcruise.underway_layer"):
        assert ul.cycle(_cfg(), FakeCruise(_data()), tmp_path) is None
    assert "disk full" in caplog.text


def test_cycle_without_layers_folder_writes_nothing(tmp_path):
    # the share is not mounted: nothing may land on local disk under the mountpoint
    folder = tmp_path / "mnt" / "layers"
    cruise = FakeCruise(_data())
    info, msg = ul._cycle(_cfg(), cruise, folder)
    assert info is None and msg == f"nothing written: layers folder {folder} missing"
    assert not (tmp_path / "mnt").exists()
    assert cruise.synced == [("gps", "tsg", "sbe38")] and cruise.reads == []


def test_cycle_message_names_the_reason(tmp_path):
    info, msg = ul._cycle(_cfg(), FakeCruise(_data(gps=_empty())), tmp_path)
    assert info is None and "no GPS" in msg


# run


async def test_run_once_returns_without_sleeping(tmp_path):
    slept, lines = [], []

    async def sleep(s):
        slept.append(s)

    info = await ul.run(
        _cfg(),
        tmp_path,
        once=True,
        sleep=sleep,
        make_cruise=lambda cfg: FakeCruise(_data()),
        report=lines.append,
    )
    assert info.n == 10 and slept == []
    assert len(lines) == 1 and lines[0].startswith("wrote underway: 10 points to 2025-10-24 00:09")


async def test_run_loops_with_interval(tmp_path):
    slept, cruise = [], FakeCruise(_data())

    class Stop(Exception):
        pass

    async def sleep(s):
        slept.append(s)
        if len(slept) == 2:
            raise Stop

    with pytest.raises(Stop):
        await ul.run(
            _cfg(interval_s=120),
            tmp_path,
            sleep=sleep,
            make_cruise=lambda cfg: cruise,
            report=lambda s: None,
        )
    assert slept == [120, 120] and len(cruise.synced) == 2


async def test_run_waits_for_a_missing_layers_folder(tmp_path):
    folder, lines, slept = tmp_path / "layers", [], []

    class Stop(Exception):
        pass

    async def sleep(s):
        slept.append(s)
        if len(slept) == 1:
            folder.mkdir()  # the share comes back
        else:
            raise Stop

    with pytest.raises(Stop):
        await ul.run(
            _cfg(),
            folder,
            sleep=sleep,
            make_cruise=lambda cfg: FakeCruise(_data()),
            report=lines.append,
        )
    assert lines[0].startswith(f"nothing written: layers folder {folder} missing (")
    assert lines[1].startswith("wrote underway: 10 points")
    assert (folder / "underway.nc").is_file()


async def test_run_rejects_unknown_source(tmp_path):
    with pytest.raises(ValueError, match="ctd"):
        await ul.run(
            _cfg(sources={"ctd": ["t"]}),
            tmp_path,
            once=True,
            make_cruise=lambda cfg: FakeCruise(_data()),
        )


async def test_run_survives_an_unexpected_cycle_error(tmp_path, monkeypatch, caplog):
    real, calls, lines, slept = ul.build_track, [], [], []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise KeyError("odd dataset")
        return real(*a, **k)

    class Stop(Exception):
        pass

    async def sleep(s):
        slept.append(s)
        if len(slept) == 2:
            raise Stop

    monkeypatch.setattr(ul, "build_track", flaky)
    with caplog.at_level(logging.ERROR, logger="modcruise.underway_layer"), pytest.raises(Stop):
        await ul.run(
            _cfg(),
            tmp_path,
            sleep=sleep,
            make_cruise=lambda cfg: FakeCruise(_data()),
            report=lines.append,
        )
    assert lines[0].startswith("nothing written: 'odd dataset'")
    assert lines[1].startswith("wrote underway: 10 points")
    assert "odd dataset" in caplog.text and (tmp_path / "underway.nc").is_file()


async def test_run_once_reraises_an_unexpected_cycle_error(tmp_path, monkeypatch):
    def broken(*a, **k):
        raise KeyError("odd dataset")

    monkeypatch.setattr(ul, "build_track", broken)
    with pytest.raises(KeyError):
        await ul.run(
            _cfg(),
            tmp_path,
            once=True,
            make_cruise=lambda cfg: FakeCruise(_data()),
            report=lambda s: None,
        )


async def test_run_warns_about_a_missing_variable_once(tmp_path, caplog):
    slept = []

    class Stop(Exception):
        pass

    async def sleep(s):
        slept.append(s)
        if len(slept) == 3:
            raise Stop

    cfg = _cfg(sources={"tsg": ["sst", "chl"]})
    with caplog.at_level(logging.WARNING, logger="modcruise.underway_layer"), pytest.raises(Stop):
        await ul.run(
            cfg,
            tmp_path,
            sleep=sleep,
            make_cruise=lambda c: FakeCruise(_data()),
            report=lambda s: None,
        )
    assert caplog.text.count("no variable chl") == 1


def test_cycle_config_vars_override_attrs_in_sidecar(tmp_path):
    cfg = _cfg(
        vars={
            "surfacetemp": {"title": "Hull temperature", "unit": "°C", "cmap": "RdYlBu_r"},
            "sst": {"vmin": 17.0, "vmax": 19.0},
        }
    )
    info = ul.cycle(cfg, FakeCruise(_data()), tmp_path)
    side = tomllib.loads((tmp_path / "underway.toml").read_text())
    assert side["vars"]["surfacetemp"] == {
        "title": "Hull temperature",
        "unit": "°C",
        "cmap": "RdYlBu_r",
    }
    assert side["vars"]["sst"] == {
        "title": "sea surface temperature",
        "unit": "°C",
        "vmin": 17.0,
        "vmax": 19.0,
    }
    sst = next(v for v in info.vars if v.name == "sst")
    assert (sst.vmin, sst.vmax, sst.fixed) == (17.0, 19.0, True)


def test_cycle_config_vars_for_a_skipped_variable_are_not_written(tmp_path):
    cfg = _cfg(vars={"surfacetemp": {"unit": "°C"}})
    info = ul.cycle(cfg, FakeCruise(_data(), read_errors={"sbe38"}), tmp_path)
    assert info is not None
    assert "surfacetemp" not in tomllib.loads((tmp_path / "underway.toml").read_text())["vars"]


# config


def test_config_defaults_and_home_expansion(monkeypatch):
    monkeypatch.setenv("HOME", "/home/someone")
    c = m.UnderwayLayerConfig(
        ship="discovery",
        cruise_id="DY202",
        local_dir="$HOME/cruise/underway",
        underway_src="~/underway/src",
        sources={"tsg": ["sst"]},
    )
    assert c.local_dir == Path("/home/someone/cruise/underway")
    assert c.underway_src == Path("/home/someone/underway/src")
    assert (c.name, c.mount_root, c.gps, c.interval_s, c.bin_s, c.gap_s) == (
        "underway",
        Path("/Volumes"),
        "gps",
        300,
        60,
        300,
    )


@pytest.mark.parametrize(
    "sources, match",
    [
        ({}, "sources"),
        ({"tsg": ["sst"], "sbe38": ["sst"]}, "sst"),
        ({"tsg": []}, "tsg"),
        ({"tsg": ["lat"]}, "lat"),
    ],
)
def test_config_rejects_bad_sources(sources, match):
    with pytest.raises(ValidationError, match=match):
        _cfg(sources=sources)


@pytest.mark.parametrize(
    "vars, match",
    [
        ({"chl": {"unit": "mg/m3"}}, "chl"),
        ({"sst": {"cmap": "nope"}}, "colormap"),
        ({"sst": {"vmin": 2, "vmax": 1}}, "vmin"),
        ({"sst": {"color": "red"}}, "color"),
    ],
)
def test_config_rejects_bad_vars(vars, match):
    with pytest.raises(ValidationError, match=match):
        _cfg(vars=vars)


def test_config_vars_from_toml(tmp_path):
    Cruise.init(tmp_path, m.CruiseConfig(name="T", ship="S", cruise_id="X"))
    with open(tmp_path / "cruise.toml", "a") as f:
        f.write(
            '\n[underway_layer]\nship = "discovery"\ncruise_id = "DY202"\nlocal_dir = "uw"\n\n'
            '[underway_layer.sources]\nsbe38 = ["surfacetemp"]\n\n'
            '[underway_layer.vars.surfacetemp]\ntitle = "Hull temperature"\nunit = "°C"\n'
        )
    c = Cruise.open(tmp_path).config.underway_layer
    assert c.vars["surfacetemp"].title == "Hull temperature" and c.vars["surfacetemp"].unit == "°C"


def test_config_rejects_bad_name():
    with pytest.raises(ValidationError, match="name"):
        _cfg(name="a b")


def test_cruise_config_reads_underway_layer_section(tmp_path):
    Cruise.init(tmp_path, m.CruiseConfig(name="T", ship="S", cruise_id="X"))
    with open(tmp_path / "cruise.toml", "a") as f:
        f.write(
            '\n[underway_layer]\nship = "discovery"\ncruise_id = "DY202"\nlocal_dir = "uw"\n'
            'bin_s = 30\n\n[underway_layer.sources]\nsbe38 = ["surfacetemp"]\n'
        )
    c = Cruise.open(tmp_path).config.underway_layer
    assert c.bin_s == 30 and c.sources == {"sbe38": ["surfacetemp"]}
    assert Cruise.open(tmp_path).config.model_copy().underway_layer == c


# command line


def _fake_underway(data):
    mod = types.ModuleType("underway")

    class Cruise(FakeCruise):
        def __init__(self, ship, cruise_id, local_dir, mount_root="/Volumes"):
            super().__init__(data)
            mod.made = (ship, cruise_id, Path(local_dir), Path(mount_root))

    mod.Cruise = Cruise
    return mod


def _cli_cruise(path, extra=""):
    Cruise.init(path, m.CruiseConfig(name="T", ship="S", cruise_id="X"))
    with open(path / "cruise.toml", "a") as f:
        f.write(
            '\n[underway_layer]\nship = "discovery"\ncruise_id = "DY202"\nlocal_dir = "uw"\n'
            f'mount_root = "/nonexistent"\n{extra}\n[underway_layer.sources]\n'
            'tsg = ["sst"]\n'
        )


def test_cli_underway_layer_once(tmp_path, monkeypatch, capsys):
    fake = _fake_underway(_data())
    monkeypatch.setitem(sys.modules, "underway", fake)
    _cli_cruise(tmp_path)
    assert main(["underway-layer", str(tmp_path), "--once"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("wrote underway: 10 points to 2025-10-24 00:09")
    assert (tmp_path / "layers" / "underway.nc").is_file()
    # a relative local_dir resolves against the cruise directory
    assert fake.made == ("discovery", "DY202", tmp_path / "uw", Path("/nonexistent"))


def test_cli_underway_layer_once_nothing_written(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "underway", _fake_underway(_data(gps=_empty())))
    _cli_cruise(tmp_path)
    assert main(["underway-layer", str(tmp_path), "--once"]) == 1
    assert "no GPS" in capsys.readouterr().out


def test_cli_underway_layer_once_without_layers_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "underway", _fake_underway(_data()))
    _cli_cruise(tmp_path)
    (tmp_path / "layers").rmdir()
    assert main(["underway-layer", str(tmp_path), "--once"]) == 1
    out = capsys.readouterr().out
    assert out.startswith(f"nothing written: layers folder {tmp_path / 'layers'} missing")
    assert not (tmp_path / "layers").exists()


def test_cli_underway_layer_needs_section(tmp_path, capsys):
    Cruise.init(tmp_path, m.CruiseConfig(name="T", ship="S", cruise_id="X"))
    assert main(["underway-layer", str(tmp_path), "--once"]) == 1
    assert "[underway_layer]" in capsys.readouterr().err


def test_cli_underway_layer_ctrl_c_exits_zero(tmp_path, monkeypatch):
    async def interrupted(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(ul, "run", interrupted)
    _cli_cruise(tmp_path)
    assert main(["underway-layer", str(tmp_path)]) == 0


# the real underway package on a day of motive cruise2


@pytest.mark.skipif(
    not (UW_SRC / "underway").is_dir() or not (MOTIVE / "tsg" / "raw").is_dir(),
    reason="underway checkout or motive cruise2 data not present",
)
async def test_real_underway_on_a_day_of_sikuliaq(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))  # import_underway inserts underway_src
    local = tmp_path / "underway"
    for name, stem in [("gps", "ins_seapath_position"), ("tsg", "tsg_sbe45_fwd")]:
        raw = local / name / "raw"
        raw.mkdir(parents=True)
        shutil.copy(MOTIVE / name / "raw" / f"{stem}.20251127T0000Z", raw)
    cfg = m.UnderwayLayerConfig(
        ship="sikuliaq",
        cruise_id="SKQ202521S",
        local_dir=local,
        mount_root=tmp_path / "no-share",
        underway_src=UW_SRC,
        sources={"tsg": ["sst", "sss"]},
    )
    layers = tmp_path / "layers"
    layers.mkdir()
    info = await ul.run(cfg, layers, once=True, report=lambda s: None)
    assert info is not None and 1300 <= info.n <= 1440
    assert {v.name for v in info.vars} == {"sst", "sss"}
    assert info.time_range[0].date().isoformat() == "2025-11-27"
    # the cached daily product that makes the next cycle cheap
    proc = [p.name for p in (local / "tsg" / "proc").iterdir()]
    assert len(proc) == 1 and proc[0].startswith("skq202521s_tsg_")
    with xr.open_dataset(layers / "underway.nc") as ds:
        assert ds.sst.attrs["units"] == "°C"
        assert 0 < float(ds.sst.median()) < 30
