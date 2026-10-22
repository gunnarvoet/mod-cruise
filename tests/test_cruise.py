from datetime import UTC, datetime
from pathlib import Path

import pytest

from modcruise import models as m
from modcruise.cruise import Cruise, StaleVersionError

CFG = m.CruiseConfig(
    name="Test",
    ship="RRS Discovery",
    cruise_id="DY999",
    allowed_end=datetime(2027, 3, 14, 18, tzinfo=UTC),
)


def test_layers_dir_and_cache_dir(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG)
    assert c.layers_dir == tmp_path / "c" / "layers"
    assert c.cache_dir == tmp_path / "c" / "cache"
    assert (tmp_path / "c" / "cache").is_dir()
    cfg = CFG.model_copy(update={"layers": m.LayersConfig(dir=tmp_path / "share")})
    assert Cruise(tmp_path, cfg, m.Params()).layers_dir == tmp_path / "share"


def _items():
    return [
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


def test_init_creates_layout_and_version_one(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG)
    for d in ["plan", "layers", "track", "assets", "basemap"]:
        assert (tmp_path / "c" / d).is_dir()
    assert (tmp_path / "c" / "cruise.toml").exists()
    assert (tmp_path / "c" / "params.toml").exists()
    assert [v.version for v in c.versions()] == [1]
    assert c.plan.items == []


def test_open_reads_config_and_params(tmp_path):
    Cruise.init(tmp_path / "c", CFG, m.Params(transit_speed_kn=11.0))
    c = Cruise.open(tmp_path / "c")
    assert c.config.cruise_id == "DY999"
    assert c.params.transit_speed_kn == 11.0


def test_open_missing_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        Cruise.open(tmp_path / "nope")


def test_save_increments_version(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG)
    p = c.plan.model_copy(update={"items": _items()})
    saved = c.save(p, author="gv", message="add S01")
    assert saved.meta.version == 2
    assert (tmp_path / "c" / "plan" / "v0002.json").exists()
    assert (tmp_path / "c" / "plan" / "current").read_text().strip() == "v0002"
    assert c.plan.item("s01").name == "S01"


def test_save_stale_version_raises(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG)
    v1 = c.plan
    c.save(v1.model_copy(update={"items": _items()}), author="gv", message="first")
    with pytest.raises(StaleVersionError):
        c.save(v1, author="gv", message="from stale copy")


def test_save_stale_with_force(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG)
    v1 = c.plan
    c.save(v1.model_copy(update={"items": _items()}), author="gv", message="first")
    assert c.save(v1, author="gv", message="forced", force=True).meta.version == 3


def test_params_snapshot_in_plan(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG, m.Params(transit_speed_kn=11.0))
    assert c.plan.params.transit_speed_kn == 11.0


def test_restore_carries_actual_times(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG)
    c.save(c.plan.model_copy(update={"items": _items()}), author="gv", message="v2")
    items = _items()
    items[1] = items[1].model_copy(
        update={"actual": m.Actual(arrived=datetime(2027, 3, 1, 14, tzinfo=UTC))}
    )
    c.save(c.plan.model_copy(update={"items": items}), author="gv", message="v3 with actual")
    restored = c.restore(2, author="gv", message="back to v2")
    assert restored.meta.version == 4
    assert restored.item("s01").actual.arrived == datetime(2027, 3, 1, 14, tzinfo=UTC)


def test_schedule_uses_config_end(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG)
    c.save(c.plan.model_copy(update={"items": _items()}), author="gv", message="v2")
    s = c.schedule()
    assert s.allowed_end == CFG.allowed_end
    assert s.margin_hours > 0


def test_save_rejects_duplicate_ids_from_model_copy(tmp_path):
    from pydantic import ValidationError

    c = Cruise.init(tmp_path / "c", CFG)
    items = _items()
    items[2] = items[2].model_copy(update={"id": "s01"})
    bad = c.plan.model_copy(update={"items": items})
    with pytest.raises(ValidationError, match="duplicate"):
        c.save(bad, author="gv", message="dup")
    assert not (tmp_path / "c" / "plan" / "v0002.json").exists()
    assert c.plan.meta.version == 1


def test_init_existing_cruise_raises(tmp_path):
    Cruise.init(tmp_path / "c", CFG, m.Params(transit_speed_kn=11.0))
    with pytest.raises(FileExistsError):
        Cruise.init(tmp_path / "c", CFG)
    assert Cruise.open(tmp_path / "c").params.transit_speed_kn == 11.0


def test_restore_carries_anchor(tmp_path):
    c = Cruise.init(tmp_path / "c", CFG)
    c.save(c.plan.model_copy(update={"items": _items()}), author="gv", message="v2")
    anchor = m.Anchor(item_id="s01", depart=datetime(2027, 3, 1, 15, tzinfo=UTC))
    c.save(c.plan.model_copy(update={"anchor": anchor}), author="gv", message="v3 anchored")
    assert c.restore(2, author="gv", message="back").anchor == anchor


def test_config_with_newline_in_name_round_trips(tmp_path):
    cfg = CFG.model_copy(update={"name": 'Line one\nline two\t"quoted"'})
    Cruise.init(tmp_path / "c", cfg)
    assert Cruise.open(tmp_path / "c").config.name == cfg.name


def test_config_round_trip_with_grids(tmp_path):
    cfg = m.CruiseConfig(
        name="n",
        ship="s",
        cruise_id="c",
        bathymetry=[
            m.GridSpec(name="fine", path=Path("fine.nc"), var="depth", positive_down=True),
            m.GridSpec(name="srtm", path=Path("/abs/srtm.nc"), global_=True),
        ],
        basemap=m.BasemapConfig(box=[-17.6, -16.0, 32.0, 33.4]),
    )
    Cruise.init(tmp_path / "x", cfg)
    back = Cruise.open(tmp_path / "x").config
    assert back.bathymetry == cfg.bathymetry
    assert back.basemap.box == [-17.6, -16.0, 32.0, 33.4]
    assert back.grid_paths(tmp_path / "x") == [tmp_path / "x" / "fine.nc", Path("/abs/srtm.nc")]


def test_init_config_accepts_appended_grid_tables(tmp_path):
    """A fresh cruise.toml takes [[bathymetry]] tables appended by hand."""
    import tomllib

    c = Cruise.init(tmp_path / "X", m.CruiseConfig(name="X", ship="S", cruise_id="X1"))

    cfg = c.path / "cruise.toml"
    assert "bathymetry = []" not in cfg.read_text()
    cfg.write_text(cfg.read_text() + '\n[[bathymetry]]\nname = "g"\npath = "g.nc"\n')
    data = tomllib.loads(cfg.read_text())
    assert data["bathymetry"][0]["name"] == "g"
    assert Cruise.open(c.path).config.bathymetry[0].name == "g"


def test_save_never_leaves_a_partial_version_or_pointer(tmp_path, monkeypatch):
    c = Cruise.init(tmp_path / "c", CFG)
    plan_dir = tmp_path / "c" / "plan"

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("modcruise.cruise.os.replace", boom)
    with pytest.raises(OSError):
        c.save(c.plan.model_copy(update={"items": _items()}), author="gv", message="m")
    assert not (plan_dir / "v0002.json").exists()
    assert (plan_dir / "current").read_text().strip() == "v0001"
    assert list(plan_dir.glob("*.part")) == []


def test_versions_lists_a_version_that_fails_todays_validation(tmp_path):
    import json

    c = Cruise.init(tmp_path / "c", CFG)
    data = json.loads(c.plan.to_json())
    data["params"]["transit_speed_kn"] = 0  # saved before speeds had to be positive
    data["meta"]["version"] = 2
    (tmp_path / "c" / "plan" / "v0002.json").write_text(json.dumps(data))
    assert [v.version for v in c.versions()] == [1, 2]


def test_empty_current_file_is_an_error_in_both_readers(tmp_path):
    from modcruise.web.events import _read_current

    c = Cruise.init(tmp_path / "c", CFG)
    (tmp_path / "c" / "plan" / "current").write_text("")
    with pytest.raises(ValueError, match="empty"):
        c._current_version()
    with pytest.raises(ValueError, match="empty"):
        _read_current(tmp_path / "c" / "plan")


def test_atomic_writes_from_two_threads_leave_one_valid_file(tmp_path):
    import os
    import threading

    from modcruise.cruise import _write_text_atomic

    target = tmp_path / "t.txt"
    errors = []

    def worker(tag):
        try:
            for k in range(200):
                _write_text_atomic(target, f"{tag}-{k}\n")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(tag,)) for tag in ("a", "b")]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert errors == []
    assert target.read_text().split("-")[0] in ("a", "b")
    assert list(tmp_path.glob("*.part")) == []
    umask = os.umask(0)
    os.umask(umask)
    assert target.stat().st_mode & 0o777 == 0o666 & ~umask  # not the 0600 of a temp file


def test_atomic_write_does_not_touch_the_process_umask(tmp_path, monkeypatch):
    # os.umask is process-global: reading it by setting it would race other threads' files
    import os

    from modcruise.cruise import _write_text_atomic

    mask = os.umask(0)
    os.umask(mask)

    def boom(_):
        raise AssertionError("os.umask called during a write")

    monkeypatch.setattr(os, "umask", boom)
    _write_text_atomic(tmp_path / "t.txt", "x\n")
    assert (tmp_path / "t.txt").stat().st_mode & 0o777 == 0o666 & ~mask


def test_write_toml_nests_tables_of_tables(tmp_path):
    import tomllib

    from modcruise.cruise import _write_toml

    data = {
        "title": "T",
        "vars": {"sst": {"cmap": "plasma", "vmin": 1.5}, "sss": {"unit": "psu", "cmap": None}},
        "plain": {"a": 1},
    }
    _write_toml(data, tmp_path / "x.toml")
    assert tomllib.loads((tmp_path / "x.toml").read_text()) == {
        "title": "T",
        "vars": {"sst": {"cmap": "plasma", "vmin": 1.5}, "sss": {"unit": "psu"}},
        "plain": {"a": 1},
    }
