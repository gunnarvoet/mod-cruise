import json
from datetime import UTC, datetime

import pytest

from modcruise import models as m
from modcruise.cli import main
from modcruise.cruise import Cruise


def _seed(path):
    c = Cruise.init(
        path,
        m.CruiseConfig(
            name="T", ship="S", cruise_id="X", allowed_end=datetime(2027, 3, 14, 18, tzinfo=UTC)
        ),
    )
    c.save(
        c.plan.model_copy(
            update={
                "items": [
                    m.Port(
                        id="p0",
                        name="P",
                        position=m.Position(lat=0, lon=0),
                        depart=datetime(2027, 3, 1, 8, tzinfo=UTC),
                    ),
                    m.Station(
                        id="s01",
                        name="S01",
                        position=m.Position(lat=1, lon=0),
                        depth=1010,
                        work=[m.WorkBlock(kind="ctd")],
                    ),
                    m.Port(id="p1", name="P", position=m.Position(lat=0, lon=0)),
                ]
            }
        ),
        author="gv",
        message="seed",
    )
    return c


def test_init_creates_cruise(tmp_path):
    rc = main(["init", str(tmp_path / "c"), "--name", "T", "--ship", "S", "--cruise-id", "X"])
    assert rc == 0
    assert (tmp_path / "c" / "cruise.toml").exists()


def test_schedule_prints_rows(tmp_path, capsys):
    _seed(tmp_path / "c")
    assert main(["schedule", str(tmp_path / "c")]) == 0
    out = capsys.readouterr().out
    assert "S01" in out and "margin_hours" in out


def test_export_geojson(tmp_path):
    _seed(tmp_path / "c")
    out = tmp_path / "plan.geojson"
    assert main(["export", str(tmp_path / "c"), "--format", "geojson", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["type"] == "FeatureCollection"


def test_pod_prints_table(tmp_path, capsys):
    _seed(tmp_path / "c")
    assert main(["pod", str(tmp_path / "c"), "--day", "2027-03-01", "--coords", "dm"]) == 0
    assert "01° 00.00' N" in capsys.readouterr().out


def test_pod_notes_flag_prints_item_note(tmp_path, capsys):
    c = _seed(tmp_path / "c")
    plan = c.plan
    plan.items[1].note = "check the winch"
    c.save(plan, author="gv", message="note")
    assert main(["pod", str(tmp_path / "c"), "--day", "2027-03-01"]) == 0
    assert "check the winch" not in capsys.readouterr().out
    assert main(["pod", str(tmp_path / "c"), "--day", "2027-03-01", "--notes"]) == 0
    assert "check the winch" in capsys.readouterr().out


def test_pod_tex_writes_document(tmp_path, capsys):
    _seed(tmp_path / "c")
    out = tmp_path / "pod.tex"
    assert main(["pod", str(tmp_path / "c"), "--day", "2027-03-01", "--tex", str(out)]) == 0
    assert r"01\textdegree{} 00.00' N" in out.read_text()
    assert f"wrote {out}" in capsys.readouterr().out


def test_versions_lists_two(tmp_path, capsys):
    _seed(tmp_path / "c")
    assert main(["versions", str(tmp_path / "c")]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 2


def test_missing_dir_returns_one(tmp_path, capsys):
    assert main(["schedule", str(tmp_path / "nope")]) == 1
    assert "cruise.toml" in capsys.readouterr().err


def test_corrupt_plan_file_returns_one(tmp_path, capsys):
    c = _seed(tmp_path / "c")
    (tmp_path / "c" / "plan" / "v0002.json").write_text('{"format_version": 1, "items": 5}')
    assert main(["schedule", str(tmp_path / "c")]) == 1
    assert "error" in capsys.readouterr().err
    assert c is not None


def test_track_export_writes_netcdf(tmp_path, datadir):
    import shutil

    import xarray as xr

    _seed(tmp_path / "c")
    shutil.copy(datadir / "dy202-day3.csv", tmp_path / "c" / "track" / "2025-10-26.csv")
    out = tmp_path / "track.nc"
    assert main(["track", "export", str(tmp_path / "c"), str(out)]) == 0
    assert xr.open_dataset(out).sizes["time"] == 2880


def test_feed_test_prints_records(ship_cruise_dir, capsys):
    assert main(["feed", "test", str(ship_cruise_dir), "--seconds", "0.3"]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out and out[0].startswith("2025-10-26T09:")


def test_serve_banner_ship_mode(ship_cruise_dir):
    from modcruise.cli import _serve_banner
    from modcruise.cruise import Cruise

    cfg = Cruise.open(ship_cruise_dir).config
    lines = _serve_banner(cfg, "127.0.0.1", 8000)
    assert any(line.startswith("ship mode: replay") for line in lines)
    assert any("loopback" in line for line in lines)
    assert not any("loopback" in line for line in _serve_banner(cfg, "0.0.0.0", 8000))


def test_serve_banner_warns_about_unused_feed_keys(ship_cruise_dir):
    from modcruise.cli import _serve_banner
    from modcruise.cruise import Cruise

    toml = ship_cruise_dir / "cruise.toml"
    toml.write_text(toml.read_text() + "port = 5000\n")
    lines = _serve_banner(Cruise.open(ship_cruise_dir).config, "0.0.0.0", 8000)
    assert any("ignoring [feed] keys for another kind: port" in line for line in lines)


def test_user_add_list_remove(tmp_path, capsys, monkeypatch):
    _seed(tmp_path / "c")
    answers = iter(["pw", "pw"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    assert main(["user", "add", str(tmp_path / "c"), "gunnar"]) == 0
    assert main(["user", "list", str(tmp_path / "c")]) == 0
    assert "gunnar" in capsys.readouterr().out
    answers = iter(["a", "b"])
    assert main(["user", "add", str(tmp_path / "c"), "other"]) == 1
    assert "match" in capsys.readouterr().err
    assert main(["user", "remove", str(tmp_path / "c"), "gunnar"]) == 0
    capsys.readouterr()
    main(["user", "list", str(tmp_path / "c")])
    assert "gunnar" not in capsys.readouterr().out


def test_pod_header_prints_half_hour_offset(tmp_path, capsys):
    c = Cruise.init(
        tmp_path / "c",
        m.CruiseConfig(name="T", ship="S", cruise_id="X", utc_offset_hours=-9.5),
    )
    c.save(
        c.plan.model_copy(
            update={
                "items": [
                    m.Port(
                        id="p0",
                        name="P",
                        position=m.Position(lat=0, lon=0),
                        depart=datetime(2027, 3, 1, 8, tzinfo=UTC),
                    )
                ]
            }
        ),
        author="gv",
        message="seed",
    )
    assert main(["pod", str(tmp_path / "c"), "--day", "2027-03-01"]) == 0
    assert "UTC-9.5 h" in capsys.readouterr().out


def test_version_prints_package_version(capsys):
    from importlib.metadata import version

    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert capsys.readouterr().out.strip() == f"modcruise {version('modcruise')}"
