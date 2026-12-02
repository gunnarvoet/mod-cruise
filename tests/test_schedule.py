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


def test_anchor_before_arrival_warns():
    plan = m.Plan(
        items=[_port("p0", T0), _station("s01"), _port("p1")],
        anchor=m.Anchor(item_id="s01", depart=T0 + timedelta(hours=1)),
    )
    s = compute_schedule(plan)
    assert "departure before arrival" in s.rows[1].warnings


def test_daylight_warning_at_night():
    st = _station("s01", daylight_only=True)
    # leaving at 20:00 UTC, arrival about 02:00 UTC at lon 0 near the equator
    s = compute_schedule(_plan(_port("p0", T0 + timedelta(hours=12)), st, _port("p1")))
    assert "in the dark" in s.rows[1].warnings


def test_daylight_warning_quiet_by_day():
    st = _station("s01", daylight_only=True)
    s = compute_schedule(_plan(_port("p0", T0), st, _port("p1")))
    assert "in the dark" not in s.rows[1].warnings


def test_daylight_warning_when_work_spans_the_night():
    # arrival by day, but 12 h of extra work runs into the night
    st = _station("s01", daylight_only=True, extra_hours=12.0)
    s = compute_schedule(_plan(_port("p0", T0), st, _port("p1")))
    assert "in the dark" in s.rows[1].warnings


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
    assert s.rows[1].warnings == []  # the sibling test below pins the warning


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


def _wp(id_, lat, pinned=False):
    return m.Waypoint(id=id_, name=id_, position=m.Position(lat=lat, lon=0), pinned=pinned)


def _end_port(id_, arrive):
    return m.Port(id=id_, name=id_, position=m.Position(lat=0, lon=0), arrive=arrive)


def test_fixed_port_arrival_leaves_free_time_at_previous_item():
    fixed = T0 + timedelta(hours=30)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01"), _end_port("p1", fixed)))
    stn, end = s.rows[1], s.rows[2]
    assert end.arrive == fixed and s.end == fixed
    assert stn.idle_hours == pytest.approx(30 - (2 * 6.004 + 1.45), abs=0.01)
    assert end.idle_hours == 0 and end.warnings == []
    # the station leaves after its work and the wait, then steams straight in
    assert stn.depart == stn.arrive + timedelta(hours=stn.work_hours + stn.idle_hours)
    assert stn.depart + timedelta(hours=end.steam_hours) == pytest.approx(
        fixed, abs=timedelta(seconds=1)
    )


def test_rounding_along_pinned_chain_gives_no_free_time():
    # backward and forward timing differ by microseconds; that is no wait
    fixed = T0 + timedelta(hours=40, microseconds=1)
    s = compute_schedule(
        _plan(_port("p0", T0), _wp("w1", 1.0, pinned=True), _end_port("p1", fixed))
    )
    p0, w1, end = s.rows
    assert p0.idle_hours > 0
    assert w1.idle_hours == 0 and end.idle_hours == 0 and end.warnings == []


def test_frozen_previous_item_leaves_free_time_on_the_leg():
    fixed = T0 + timedelta(hours=30)
    stn = _station("s01")
    stn.actual = m.Actual(arrived=T0 + timedelta(hours=6), departed=T0 + timedelta(hours=8))
    s = compute_schedule(_plan(_port("p0", T0), stn, _end_port("p1", fixed)))
    assert s.rows[1].depart == T0 + timedelta(hours=8) and s.rows[1].idle_hours == 0
    end = s.rows[2]
    assert end.arrive == fixed and end.idle_hours == 0
    assert end.leg_free_hours == pytest.approx(30 - 8 - end.steam_hours, abs=1e-6)
    assert end.warnings == ["early by 16.0 h for the fixed arrival, to lose under way"]


def test_wait_at_first_port_moves_its_departure_and_keeps_the_start():
    fixed = T0 + timedelta(hours=40)
    s = compute_schedule(_plan(_port("p0", T0), _end_port("p1", fixed)))
    p0, end = s.rows
    assert p0.arrive == T0 and p0.depart == fixed and p0.idle_hours == pytest.approx(40)
    assert s.start == T0 and end.arrive == fixed


def test_fixed_port_arrival_late_warns_and_keeps_computed_time():
    fixed = T0 + timedelta(hours=5)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01"), _end_port("p1", fixed)))
    end = s.rows[2]
    assert end.arrive > fixed and end.idle_hours == 0
    assert end.warnings == ["late by 8.5 h for the fixed arrival"]


def test_pinned_waypoints_follow_port_arrival_and_move_free_time_back():
    fixed = T0 + timedelta(hours=40)
    s = compute_schedule(
        _plan(
            _port("p0", T0),
            _station("s01", lat=2.0),
            _wp("w1", 1.0, pinned=True),
            _wp("w2", 0.5, pinned=True),
            _end_port("p1", fixed),
        )
    )
    _, stn, w1, w2, end = s.rows
    assert end.arrive == fixed and end.idle_hours == 0
    assert w2.arrive == pytest.approx(fixed - timedelta(hours=3.002), abs=timedelta(seconds=10))
    assert w1.arrive == pytest.approx(fixed - timedelta(hours=6.004), abs=timedelta(seconds=10))
    assert w1.idle_hours == 0 and w2.idle_hours == 0
    assert stn.idle_hours == pytest.approx(40 - 12.008 - stn.work_hours - 6.004 - 6.004, abs=0.01)
    assert all(r.warnings == [] for r in s.rows)


def test_pinned_waypoint_late_warns_on_its_own_row():
    fixed = T0 + timedelta(hours=10)
    s = compute_schedule(
        _plan(
            _port("p0", T0),
            _station("s01", lat=2.0),
            _wp("w1", 1.0, pinned=True),
            _end_port("p1", fixed),
        )
    )
    w1, end = s.rows[2], s.rows[3]
    assert len(w1.warnings) == 1 and w1.warnings[0].endswith("h for the pinned time")
    assert end.warnings[0].endswith("h for the fixed arrival")


def test_pinned_waypoint_without_fixed_port_warns():
    s = compute_schedule(_plan(_port("p0", T0), _wp("w1", 1.0, pinned=True), _port("p1")))
    assert s.rows[1].warnings == ["pinned with no fixed port arrival after it"]
    assert s.rows[1].idle_hours == 0


def test_pinned_chain_broken_by_station():
    fixed = T0 + timedelta(hours=40)
    s = compute_schedule(
        _plan(_port("p0", T0), _wp("w1", 1.0, pinned=True), _station("s01"), _end_port("p1", fixed))
    )
    assert s.rows[1].warnings == ["pinned, but s01 lies between it and the fixed arrival at p1"]
    assert s.rows[3].arrive == fixed


def test_pinned_chain_broken_by_unpinned_waypoint():
    fixed = T0 + timedelta(hours=40)
    s = compute_schedule(
        _plan(
            _port("p0", T0),
            _wp("w1", 1.0, pinned=True),
            _wp("w2", 0.5),
            _end_port("p1", fixed),
        )
    )
    assert s.rows[1].warnings == ["pinned, but w2 lies between it and the fixed arrival at p1"]


def test_actual_arrival_overrides_fixed_arrival():
    fixed = T0 + timedelta(hours=30)
    arrived = T0 + timedelta(hours=20)
    end = _end_port("p1", fixed)
    end.actual = m.Actual(arrived=arrived)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01"), end))
    assert s.rows[2].arrive == arrived and s.rows[2].idle_hours == 0


def test_fixed_arrival_on_first_port_ignored():
    first = _port("p0", T0)
    first.arrive = T0 + timedelta(hours=5)
    s = compute_schedule(_plan(first, _station("s01"), _port("p1")))
    assert s.rows[0].arrive == T0 and s.rows[0].idle_hours == 0
    assert s.rows[0].warnings == ["fixed arrival ignored on the first port"]


def test_anchor_departure_wins_over_a_later_fixed_arrival():
    fixed = T0 + timedelta(hours=40)
    now = T0 + timedelta(hours=12)
    plan = m.Plan(
        items=[_port("p0", T0), _station("s01"), _end_port("p1", fixed)],
        anchor=m.Anchor(item_id="s01", depart=now),
    )
    s = compute_schedule(plan)
    stn, end = s.rows[1], s.rows[2]
    assert stn.depart == now and stn.idle_hours == 0
    assert end.arrive == fixed
    assert end.leg_free_hours == pytest.approx(40 - 12 - end.steam_hours, abs=1e-6)
    assert end.warnings == [
        f"early by {end.leg_free_hours:.1f} h for the fixed arrival, to lose under way"
    ]


def test_mid_cruise_port_departure_wins_over_a_later_fixed_arrival():
    fixed = T0 + timedelta(hours=40)
    later = T0 + timedelta(hours=10)
    mid = m.Port(id="pm", name="Mid", position=m.Position(lat=1, lon=0), depart=later)
    s = compute_schedule(_plan(_port("p0", T0), mid, _end_port("p1", fixed)))
    assert s.rows[1].depart == later and s.rows[1].idle_hours == 0
    assert s.rows[2].arrive == fixed
    assert s.rows[2].leg_free_hours == pytest.approx(40 - 10 - s.rows[2].steam_hours, abs=1e-6)


def test_anchored_first_port_still_waits_in_port_for_a_later_fixed_arrival():
    fixed = T0 + timedelta(hours=40)
    plan = m.Plan(
        items=[_port("p0", T0), _end_port("p1", fixed)],
        anchor=m.Anchor(item_id="p0", depart=T0 + timedelta(hours=2)),
    )
    s = compute_schedule(plan)
    assert s.rows[0].idle_hours == pytest.approx(38.0)
    assert s.rows[0].depart == fixed  # both ports at (0, 0): no steam
    assert s.rows[1].leg_free_hours == 0 and s.rows[1].warnings == []


# time windows on work items: start_time holds the work, end_time fixes the departure


def _hours(td):
    return td.total_seconds() / 3600.0


def test_end_time_stretches_the_item_to_its_end():
    end = T0 + timedelta(hours=20)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01", end_time=end), _port("p1")))
    stn, port = s.rows[1], s.rows[2]
    assert stn.depart == end and stn.warnings == []
    assert stn.work_hours == pytest.approx(_hours(end - stn.arrive))
    assert port.arrive == pytest.approx(
        end + timedelta(hours=port.steam_hours), abs=timedelta(seconds=1)
    )


def test_end_time_squeezing_the_work_warns_and_keeps_the_end():
    end = T0 + timedelta(hours=7)  # arrival 6.0 h, 1.45 h of work
    s = compute_schedule(_plan(_port("p0", T0), _station("s01", end_time=end), _port("p1")))
    assert s.rows[1].depart == end
    assert s.rows[1].warnings == ["short by 0.5 h before the end time"]


def test_end_time_before_arrival_warns_and_leaves_on_arrival():
    end = T0 + timedelta(hours=5)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01", end_time=end), _port("p1")))
    assert s.rows[1].depart == s.rows[1].arrive and s.rows[1].work_hours == 0
    assert s.rows[1].warnings == ["arrives after its end time"]


def test_start_time_waits_at_the_item_before():
    start = T0 + timedelta(hours=20)
    s = compute_schedule(
        _plan(_port("p0", T0), _station("s01"), _station("s02", lat=2.0, start_time=start))
    )
    s01, s02 = s.rows[1], s.rows[2]
    assert s02.arrive == start and s02.warnings == []
    assert s02.depart == pytest.approx(start + timedelta(hours=1.45), abs=timedelta(seconds=1))
    assert s01.idle_hours == pytest.approx(20 - (2 * 6.004 + 1.45), abs=0.01)


def test_start_time_reached_late_warns():
    start = T0 + timedelta(hours=1)
    s = compute_schedule(_plan(_port("p0", T0), _station("s01", start_time=start), _port("p1")))
    assert s.rows[1].arrive > start
    assert s.rows[1].warnings == ["late by 5.0 h for the start time"]


def test_start_and_end_time_give_a_fixed_window():
    start, end = T0 + timedelta(hours=20), T0 + timedelta(hours=32)
    s = compute_schedule(
        _plan(
            _port("p0", T0),
            _station("s01"),
            _station("s02", lat=2.0, start_time=start, end_time=end),
            _port("p1"),
        )
    )
    assert (s.rows[2].arrive, s.rows[2].depart) == (start, end)
    assert s.rows[2].work_hours == pytest.approx(12.0)


def test_end_time_departure_cannot_wait_for_a_later_start():
    # s01 ends at a fixed time, so the wait for s02's start is lost under way
    end, start = T0 + timedelta(hours=10), T0 + timedelta(hours=20)
    s = compute_schedule(
        _plan(
            _port("p0", T0),
            _station("s01", end_time=end),
            _station("s02", lat=2.0, start_time=start),
        )
    )
    s01, s02 = s.rows[1], s.rows[2]
    assert s01.depart == end and s01.idle_hours == 0
    assert s02.arrive == start
    assert s02.leg_free_hours == pytest.approx(10 - 6.0, abs=0.01)
    assert s02.warnings == ["early by 4.0 h for the start time, to lose under way"]


def test_end_time_applies_while_under_way_at_the_item():
    end = T0 + timedelta(hours=30)
    arr = T0 + timedelta(hours=7)
    st = _station("s01", end_time=end, actual=m.Actual(arrived=arr))
    s = compute_schedule(_plan(_port("p0", T0), st, _port("p1")))
    assert (s.rows[1].arrive, s.rows[1].depart) == (arr, end)


def test_recorded_departure_beats_end_time():
    left = T0 + timedelta(hours=9)
    st = _station(
        "s01",
        end_time=T0 + timedelta(hours=30),
        actual=m.Actual(arrived=T0 + timedelta(hours=7), departed=left),
    )
    s = compute_schedule(_plan(_port("p0", T0), st, _port("p1")))
    assert s.rows[1].depart == left and s.rows[1].frozen


def test_anchor_beats_end_time():
    now = T0 + timedelta(hours=12)
    plan = m.Plan(
        items=[_port("p0", T0), _station("s01", end_time=T0 + timedelta(hours=30)), _port("p1")],
        anchor=m.Anchor(item_id="s01", depart=now),
    )
    assert compute_schedule(plan).rows[1].depart == now


def test_no_window_leaves_the_schedule_unchanged():
    plain = compute_schedule(_plan(_port("p0", T0), _station("s01"), _port("p1")))
    unset = compute_schedule(
        _plan(_port("p0", T0), _station("s01", start_time=None, end_time=None), _port("p1"))
    )
    assert [(r.arrive, r.depart, r.work_hours) for r in plain.rows] == [
        (r.arrive, r.depart, r.work_hours) for r in unset.rows
    ]
