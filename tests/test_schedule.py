from datetime import UTC, datetime, timedelta

import pytest

from modcruise import models as m
from modcruise.schedule import ScheduleError, compute_schedule, drop_preview

T0 = datetime(2027, 3, 1, 8, tzinfo=UTC)


def _port(id_, depart=None):
    return m.Port(id=id_, name=id_, position=m.Position(lat=0, lon=0), depart=depart)


def _station(id_, lat=1.0, depth=1010.0, **kw):
    return m.Station(
        id=id_,
        name=id_,
        position=m.Position(lat=lat, lon=0),
        depth=depth,
        work=[m.WorkBlock(kind="ctd")],
        **kw,
    )


def _plan(*items):
    return m.Plan(items=list(items))


def test_simple_out_and_back():
    s = compute_schedule(_plan(_port("p0", T0), _station("s01"), _port("p1")))
    r = s.rows[1]
    assert r.distance_nm == pytest.approx(60.04, abs=0.01)
    assert r.steam_hours == pytest.approx(6.004, abs=0.001)
    assert r.arrive == pytest.approx(T0 + timedelta(hours=r.steam_hours), abs=timedelta(seconds=1))
    assert r.work_hours == pytest.approx(1.45, abs=1e-6)
    assert s.rows[2].arrive == pytest.approx(
        r.depart + timedelta(hours=r.steam_hours), abs=timedelta(seconds=1)
    )
    assert s.end == s.rows[2].arrive


def test_margin_hours():
    allowed = T0 + timedelta(hours=20)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01"), _port("p1")), allowed_end=allowed)
    assert s.margin_hours == pytest.approx(20 - (2 * 6.004 + 1.45), abs=0.01)


def test_first_item_not_port_raises():
    with pytest.raises(ScheduleError, match="first item"):
        compute_schedule(_plan(_station("s01"), _port("p1")))


def test_first_port_without_departure_raises():
    with pytest.raises(ScheduleError, match="departure"):
        compute_schedule(_plan(_port("p0"), _station("s01")))


def test_weather_block_adds_hours_no_distance():
    wx = m.WeatherBlock(id="wx", name="WX", hours=24)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01"), wx, _port("p1")))
    assert s.rows[2].distance_nm == 0.0
    assert s.rows[2].work_hours == 24.0
    assert s.rows[3].distance_nm == pytest.approx(60.04, abs=0.01)


def test_tow_departs_from_end_point():
    tow = m.Tow(id="t1", name="T1", start=m.Position(lat=1, lon=0), end=m.Position(lat=1, lon=1))
    s = compute_schedule(_plan(_port("p0", T0), tow, _port("p1")))
    assert s.rows[1].depart_position == m.Position(lat=1, lon=1)
    assert s.rows[2].distance_nm == pytest.approx(84.9, abs=0.2)


def test_hazard_has_no_row():
    hz = m.Hazard(id="h", name="cable", points=[m.Position(lat=0.5, lon=0)])
    s = compute_schedule(_plan(_port("p0", T0), hz, _station("s01"), _port("p1")))
    assert [r.item_id for r in s.rows] == ["p0", "s01", "p1"]


def test_actual_departure_freezes_and_shifts_rest():
    late = T0 + timedelta(hours=10)
    st = _station("s01", actual=m.Actual(arrived=T0 + timedelta(hours=6), departed=late))
    s = compute_schedule(_plan(_port("p0", T0), st, _port("p1")))
    assert s.rows[1].frozen is True
    assert s.rows[1].depart == late
    assert s.rows[2].arrive == pytest.approx(
        late + timedelta(hours=6.004), abs=timedelta(seconds=5)
    )


def test_actual_arrival_only_is_current_item():
    arr = T0 + timedelta(hours=7)
    st = _station("s01", actual=m.Actual(arrived=arr))
    s = compute_schedule(_plan(_port("p0", T0), st, _port("p1")))
    assert s.rows[1].frozen is False
    assert s.rows[1].arrive == arr
    assert s.rows[1].depart == pytest.approx(arr + timedelta(hours=1.45), abs=timedelta(seconds=1))


def test_anchor_overrides_departure():
    now = T0 + timedelta(hours=12)
    plan = m.Plan(
        items=[_port("p0", T0), _station("s01"), _port("p1")],
        anchor=m.Anchor(item_id="s01", depart=now),
    )
    s = compute_schedule(plan)
    assert s.rows[1].depart == now


def test_daylight_warning():
    st = _station("s01", daylight_only=True)
    # arrival at 14:00 UTC with offset -10 h is 04:00 local, before the 06:00 window start
    s = compute_schedule(_plan(_port("p0", T0), st, _port("p1")), utc_offset_hours=-10)
    assert "outside daylight window" in s.rows[1].warnings


def test_station_on_land_warns_instead_of_raising():
    s = compute_schedule(_plan(_port("p0", T0), _station("s01", depth=-50), _port("p1")))
    assert "depth below sea level" in s.rows[1].warnings
    assert s.rows[1].work_hours == pytest.approx(0.25, abs=1e-6)


def test_drop_preview_removes_item():
    s = drop_preview(
        _plan(_port("p0", T0), _station("s01"), _station("s02", lat=2), _port("p1")), "s02"
    )
    assert [r.item_id for r in s.rows] == ["p0", "s01", "p1"]


def test_mooring_on_land_warns():
    mo = m.Mooring(
        id="m1",
        name="M1",
        position=m.Position(lat=1, lon=0),
        depth=-50,
        action="deploy",
        mooring_id="M1",
    )
    s = compute_schedule(_plan(_port("p0", T0), mo, _port("p1")))
    assert "depth below sea level" in s.rows[1].warnings


def test_micro_station_on_land_warns():
    st = m.Station(
        id="s01",
        name="S01",
        position=m.Position(lat=1, lon=0),
        depth=-50,
        work=[m.WorkBlock(kind="micro")],
    )
    s = compute_schedule(_plan(_port("p0", T0), st, _port("p1")))
    assert "depth below sea level" in s.rows[1].warnings


def test_mid_cruise_port_departure_honored():
    later = T0 + timedelta(hours=48)
    mid = m.Port(id="pm", name="Mid", position=m.Position(lat=1, lon=0), depart=later)
    s = compute_schedule(_plan(_port("p0", T0), mid, _port("p1")))
    assert s.rows[1].depart == later


def test_mid_cruise_port_departure_before_arrival_warns():
    early = T0 + timedelta(hours=1)
    mid = m.Port(id="pm", name="Mid", position=m.Position(lat=1, lon=0), depart=early)
    s = compute_schedule(_plan(_port("p0", T0), mid, _port("p1")))
    assert s.rows[1].depart == s.rows[1].arrive
    assert "departure before arrival" in s.rows[1].warnings


def test_end_is_last_port_arrival_when_hazard_listed_last():
    hz = m.Hazard(id="h", name="cable", points=[m.Position(lat=0.5, lon=0)])
    last = m.Port(id="p1", name="p1", position=m.Position(lat=0, lon=0), extra_hours=2)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01"), last, hz))
    assert s.end == s.rows[-1].arrive
