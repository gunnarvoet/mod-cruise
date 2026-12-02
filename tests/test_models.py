from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from modcruise import models as m


def test_layers_config_defaults_and_bounds():
    cfg = m.CruiseConfig(name="T", ship="S", cruise_id="X")
    assert cfg.layers.dir == Path("layers") and cfg.layers.poll_s == 2.0
    assert cfg.layers.settle_s == 4.0 and cfg.layers.cache_mb == 512
    assert cfg.layers.max_steps == 200
    with pytest.raises(ValidationError):
        m.CruiseConfig(name="T", ship="S", cruise_id="X", layers={"cache_mb": 4})
    with pytest.raises(ValidationError):
        m.CruiseConfig(name="T", ship="S", cruise_id="X", layers={"poll_s": 0})


def _plan():
    return m.Plan(
        items=[
            m.Port(
                id="p0",
                name="Ponta Delgada",
                position=m.Position(lat=37.74, lon=-25.67),
                depart=datetime(2027, 3, 1, 8, tzinfo=UTC),
            ),
            m.Station(
                id="s01",
                name="S01",
                position=m.Position(lat=36.0, lon=-28.0),
                work=[m.WorkBlock(kind="ctd")],
            ),
        ]
    )


def test_json_round_trip_preserves_items():
    p = _plan()
    q = m.Plan.from_json(p.to_json())
    assert q == p


def test_position_normalizes_longitude():
    assert m.Position(lat=0, lon=190).lon == pytest.approx(-170)


def test_duplicate_ids_rejected():
    with pytest.raises(ValidationError, match="duplicate"):
        m.Plan(
            items=[
                m.Waypoint(id="a", name="A", position=m.Position(lat=0, lon=0)),
                m.Waypoint(id="a", name="B", position=m.Position(lat=1, lon=1)),
            ]
        )


def test_naive_datetime_rejected():
    with pytest.raises(ValidationError, match="timezone"):
        m.Port(id="p", name="P", position=m.Position(lat=0, lon=0), depart=datetime(2027, 3, 1, 8))


def test_naive_datetime_in_json_rejected():
    text = _plan().to_json().replace("2027-03-01T08:00:00Z", "2027-03-01T08:00:00")
    with pytest.raises(ValidationError, match="timezone"):
        m.Plan.from_json(text)


def test_item_lookup_by_id():
    assert _plan().item("s01").name == "S01"


def test_item_lookup_missing_raises():
    with pytest.raises(KeyError):
        _plan().item("nope")


def test_params_defaults():
    p = m.Params()
    assert p.ctd.slow_zone_m == 200.0
    assert p.mooring.zone_mode == "soft"
    assert p.hazard.zone_mode == "hard"


def test_load_params_partial_toml(tmp_path: Path):
    f = tmp_path / "params.toml"
    f.write_text("transit_speed_kn = 11.5\n[ctd]\nslow_m_per_min = 15\n")
    p = m.load_params(f)
    assert p.transit_speed_kn == 11.5
    assert p.ctd.slow_m_per_min == 15
    assert p.ctd.descent_m_per_min == 60.0


def test_load_config(tmp_path: Path):
    f = tmp_path / "cruise.toml"
    f.write_text(
        'name = "Test"\nship = "RRS Discovery"\ncruise_id = "DY999"\n'
        "utc_offset_hours = -1\nallowed_end = 2027-03-14T18:00:00Z\n"
    )
    c = m.load_config(f)
    assert c.allowed_end == datetime(2027, 3, 14, 18, tzinfo=UTC)
    assert c.mode == "solo"


def test_hazard_needs_at_least_one_point():
    with pytest.raises(ValidationError):
        m.Hazard(id="h", name="cable", points=[])


def test_offset_datetime_normalized_to_utc():
    from datetime import timedelta, timezone

    plus1 = timezone(timedelta(hours=1))
    p = m.Port(
        id="p",
        name="P",
        position=m.Position(lat=0, lon=0),
        depart=datetime(2027, 3, 1, 20, tzinfo=plus1),
    )
    assert p.depart.tzinfo == UTC
    assert p.depart.hour == 19
    assert '"2027-03-01T19:00:00Z"' in m.Plan(items=[p]).to_json()


def test_unknown_format_version_rejected():
    text = _plan().to_json().replace('"format_version": 1', '"format_version": 99')
    with pytest.raises(ValidationError, match="format_version"):
        m.Plan.from_json(text)


def test_anchor_must_name_an_item():
    with pytest.raises(ValidationError, match="anchor"):
        m.Plan(
            items=_plan().items,
            anchor=m.Anchor(item_id="nope", depart=datetime(2027, 3, 1, 8, tzinfo=UTC)),
        )


def test_grid_spec_global_alias():
    g = m.GridSpec.model_validate({"name": "srtm", "path": "a.nc", "global": True})
    assert g.global_ is True
    assert g.model_dump(by_alias=True)["global"] is True


def test_config_rejects_two_global_grids():
    with pytest.raises(ValidationError):
        m.CruiseConfig(
            name="n",
            ship="s",
            cruise_id="c",
            bathymetry=[
                {"name": "a", "path": "a.nc", "global": True},
                {"name": "b", "path": "b.nc", "global": True},
            ],
        )


def test_basemap_box_validation():
    with pytest.raises(ValidationError):
        m.BasemapConfig(box=[-16.0, -17.6, 32.0, 33.4])
    assert m.BasemapConfig().thick_contours_m == [1000, 2000, 3000, 4000]


def test_feed_config_replay_needs_path():
    with pytest.raises(ValidationError):
        m.FeedConfig(kind="replay")
    f = m.FeedConfig(kind="replay", path="track/x.csv", speed=60)
    assert f.stale_after_s == 60 and f.log_interval_s == 10 and f.loop is False


def test_feed_config_unused_keys():
    f = m.FeedConfig(kind="udp", port=5000, speed=2.0)
    assert f.unused_keys({"port", "speed", "sentences"}) == ["speed"]


def test_cruise_config_feed_and_projection_from_toml(tmp_path):
    (tmp_path / "cruise.toml").write_text(
        'name = "n"\nship = "s"\ncruise_id = "c"\nmode = "ship"\n'
        '[feed]\nkind = "udp"\nport = 10110\n[projection]\non_station_radius_nm = 0.3\n'
    )
    cfg = m.load_config(tmp_path / "cruise.toml")
    assert cfg.feed.kind == "udp" and cfg.projection.on_station_radius_nm == 0.3
    assert cfg.projection.sog_floor_kn == 2.0 and cfg.feed.sentences[0] == "GGA"
    assert cfg.feed_keys == {"kind", "port"}


def test_cruise_config_without_feed():
    assert m.CruiseConfig(name="n", ship="s", cruise_id="c").feed is None


def test_old_default_daylight_window_dropped_quietly(recwarn):
    d = m.DaylightParams.model_validate({"start_hour": 6.0, "end_hour": 20.0})
    assert d.min_sun_elevation_deg == -6.0
    assert not recwarn.list


def test_custom_daylight_window_warns():
    with pytest.warns(UserWarning, match="7 to 18 h local is no longer used"):
        d = m.DaylightParams.model_validate({"start_hour": 7, "end_hour": 18})
    assert d.min_sun_elevation_deg == -6.0


@pytest.mark.parametrize("value", [0, -1])
def test_speeds_and_rates_must_be_positive(value):
    with pytest.raises(ValidationError):
        m.Params(transit_speed_kn=value)
    with pytest.raises(ValidationError):
        m.TowParams(speed_kn=value)
    for field in ("descent_m_per_min", "ascent_m_per_min", "slow_m_per_min"):
        with pytest.raises(ValidationError):
            m.CTDParams(**{field: value})
    tow = dict(id="t1", name="T1", start=m.Position(lat=0, lon=0), end=m.Position(lat=0, lon=1))
    with pytest.raises(ValidationError):
        m.Tow(**tow, tow_speed_kn=value)
    assert m.Tow(**tow).tow_speed_kn is None


def test_time_window_end_must_follow_start():
    t = datetime(2027, 3, 1, 8, tzinfo=UTC)
    with pytest.raises(ValueError, match="end_time must be after start_time"):
        m.WeatherBlock(id="w", name="W", hours=1, start_time=t, end_time=t)


def test_time_window_round_trips_in_utc():
    w = m.WeatherBlock(id="w", name="W", hours=1, end_time="2027-03-01T10:00:00+02:00")
    again = m.WeatherBlock.model_validate_json(w.model_dump_json())
    assert again.end_time == datetime(2027, 3, 1, 8, tzinfo=UTC)
    assert again.start_time is None
