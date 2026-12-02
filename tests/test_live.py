from datetime import UTC, datetime, timedelta

import pytest

from modcruise import models as m
from modcruise.feed import PositionRecord
from modcruise.live import Cursor, Inferred, project
from modcruise.schedule import compute_schedule

cfg = m.ProjectionConfig()
T0 = datetime(2027, 3, 1, 8, tzinfo=UTC)


def items(extra_mid=None):
    out = [
        m.Port(id="p0", name="Port", position=m.Position(lat=0, lon=0), depart=T0),
        m.Station(
            id="s1",
            name="S1",
            position=m.Position(lat=1, lon=1),
            depth=1100.0,
            work=[m.WorkBlock(kind="ctd")],
        ),
        m.Station(
            id="s2",
            name="S2",
            position=m.Position(lat=2, lon=1),
            depth=1200.0,
            work=[m.WorkBlock(kind="ctd")],
        ),
        m.Port(id="p1", name="Port", position=m.Position(lat=0, lon=0)),
    ]
    if extra_mid is not None:
        out.insert(1, extra_mid)
    return out


def plan_with_default(**overrides):
    its = items(overrides.pop("extra_mid", None))
    for item_id, actual in overrides.items():
        for k, it in enumerate(its):
            if it.id == item_id:
                its[k] = it.model_copy(update={"actual": actual})
    return m.Plan(items=its)


def rec(t, lat, lon, sog):
    return PositionRecord(t, lat, lon, sog, None, None, None, "test")


def departed_cursor():
    """A cursor past the first port, targeting S1."""
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.target_id = "s1"
    return c


def row(result, item_id):
    return next(r for r in result["rows"] if r["item_id"] == item_id)


def test_first_port_departs_when_time_passed_and_ship_clear():
    c = Cursor(cfg)
    p = plan_with_default()
    t0 = datetime(2027, 3, 1, 8, 30, tzinfo=UTC)
    assert c.update(p, rec(t0, 0.0, 0.0, 0.0), t0) is True  # target set
    assert c.target_id == "p0" and c.state(p) == "transit"
    assert c.update(p, rec(t0, 0.0, 0.0, 0.0), t0) is False
    assert c.update(p, rec(t0, 0.02, 0.0, 9.0), t0) is True and c.target_id == "s1"
    assert c.inferred["p0"].departed == t0


def test_first_port_waits_for_its_departure_time():
    c = Cursor(cfg)
    p = plan_with_default()
    early = datetime(2027, 3, 1, 7, tzinfo=UTC)
    c.update(p, rec(early, 0.02, 0.0, 9.0), early)  # 1.2 nm out, inside five radii
    assert c.target_id == "p0" and "p0" not in c.inferred


def test_first_port_departs_early_when_far_and_under_way():
    # an early sailing: more than five radii (2.5 nm) from the port and faster than the
    # on-station speed counts as departed before the planned time
    c = Cursor(cfg)
    p = plan_with_default()
    early = datetime(2027, 3, 1, 7, tzinfo=UTC)
    c.update(p, rec(early, 0.05, 0.0, 0.5), early)  # 3 nm out but drifting: not departed
    assert c.target_id == "p0" and "p0" not in c.inferred
    assert c.update(p, rec(early, 0.05, 0.0, 9.0), early) is True
    assert c.target_id == "s1" and c.inferred["p0"].departed == early


def test_transit_eta_uses_sog_above_floor_else_planned():
    c = departed_cursor()
    p = plan_with_default()
    now = datetime(2027, 3, 1, 9, tzinfo=UTC)
    fast = project(p, c, rec(now, 0.5, 1.0, 10.0), now, None, cfg)  # 30 nm at 10 kn
    slow = project(p, c, rec(now, 0.5, 1.0, 1.0), now, None, cfg)  # below floor: planned 10 kn
    assert (
        row(fast, "s1")["arrive"].startswith("2027-03-01T12:00")
        and row(fast, "s1")["projected"] is True
    )
    assert row(slow, "s1")["arrive"].startswith("2027-03-01T12:00")
    quick = project(p, c, rec(now, 0.5, 1.0, 15.0), now, None, cfg)  # 2 h
    assert row(quick, "s1")["arrive"].startswith("2027-03-01T11:00")
    assert fast["state"] == "transit" and abs(fast["distance_nm"] - 30.0) < 0.1
    assert fast["eta"].startswith("2027-03-01T12:00") and fast["target_id"] == "s1"
    assert row(fast, "p0")["projected"] is False


def test_on_station_needs_radius_speed_and_dwell():
    c = departed_cursor()
    p = plan_with_default()
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    mins = lambda k: t + timedelta(minutes=k)  # noqa: E731
    assert c.update(p, rec(t, 1.0, 1.0, 0.5), t) is False  # dwell started
    assert c.update(p, rec(mins(3), 1.0, 1.0, 3.0), mins(3)) is False  # too fast: reset
    assert c.update(p, rec(mins(4), 1.0, 1.0, 0.5), mins(4)) is False
    assert c.update(p, rec(mins(9), 1.0, 1.0, 0.5), mins(9)) is True
    assert c.inferred["s1"].arrived == mins(4) and c.state(p) == "on_station"
    assert c.inferred["s1"].detected_at == mins(9)
    far = rec(mins(10), 1.02, 1.0, 0.5)  # 1.2 nm away but slow: not departed
    assert c.update(p, far, far.time) is False
    gone = rec(mins(11), 1.02, 1.0, 5.0)
    assert c.update(p, gone, gone.time) is True
    assert c.inferred["s1"].departed == gone.time and c.target_id == "s2"


def test_on_station_counts_missing_sog_as_slow():
    c = departed_cursor()
    p = plan_with_default()
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    c.update(p, rec(t, 1.0, 1.0, None), t)
    c.update(p, rec(t + timedelta(minutes=5), 1.0, 1.0, None), t + timedelta(minutes=5))
    assert c.state(p) == "on_station"


def test_projected_departure_never_in_the_past():
    c = departed_cursor()
    p = plan_with_default()
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    c.inferred["s1"] = Inferred(t, None, t + timedelta(minutes=5))
    now = datetime(2027, 3, 1, 14, tzinfo=UTC)  # 1.5 h of work long done
    r = project(p, c, rec(now, 1.0, 1.0, 0.2), now, None, cfg)
    assert r["state"] == "on_station" and r["inferred_arrived"] == "2027-03-01T12:00:00Z"
    assert row(r, "s1")["arrive"] == "2027-03-01T12:00:00Z"
    assert row(r, "s1")["depart"] == "2027-03-01T14:00:00Z"
    assert row(r, "s1")["inferred_arrived"] is True and row(r, "s1")["inferred_departed"] is False
    assert row(r, "s2")["arrive"].startswith("2027-03-01T20:00")  # 60 nm at 10 kn
    assert r["eta"] is None and r["distance_nm"] is None


def test_projected_departure_is_arrival_plus_work_before_that():
    c = departed_cursor()
    p = plan_with_default()
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    c.inferred["s1"] = Inferred(t, None, t)
    now = t + timedelta(minutes=20)
    r = project(p, c, rec(now, 1.0, 1.0, 0.2), now, None, cfg)
    assert row(r, "s1")["depart"] == "2027-03-01T13:30:00Z"


def test_editor_arrival_wins_over_inference():
    c = departed_cursor()
    c.inferred["s1"] = Inferred(datetime(2027, 3, 1, 12, tzinfo=UTC), None, None)
    p = plan_with_default(s1=m.Actual(arrived=datetime(2027, 3, 1, 11, tzinfo=UTC)))
    now = datetime(2027, 3, 1, 12, 10, tzinfo=UTC)
    r = project(p, c, rec(now, 1.0, 1.0, 0.1), now, None, cfg)
    assert r["state"] == "arrived" and row(r, "s1")["arrive"] == "2027-03-01T11:00:00Z"
    assert row(r, "s1")["inferred_arrived"] is False
    assert row(r, "s1")["depart"] == "2027-03-01T12:30:00Z"


def test_frozen_prefix_kept_and_not_projected():
    c = Cursor(cfg)
    p = plan_with_default(
        p0=m.Actual(departed=T0 + timedelta(minutes=10)),
        s1=m.Actual(arrived=T0 + timedelta(hours=9), departed=T0 + timedelta(hours=11)),
    )
    now = T0 + timedelta(hours=12)
    r = project(p, c, rec(now, 1.5, 1.0, 10.0), now, None, cfg)
    assert r["target_id"] == "s2" and c.target(p).id == "s2"
    assert row(r, "p0")["projected"] is False and row(r, "s1")["projected"] is False
    assert row(r, "s1")["frozen"] is True and row(r, "s1")["delta_hours"] == 0
    assert row(r, "s2")["projected"] is True and row(r, "s2")["arrive"].startswith(
        "2027-03-01T23:00"
    )


def test_delta_hours_against_planned():
    c = departed_cursor()
    p = plan_with_default()
    now = datetime(2027, 3, 1, 17, tzinfo=UTC)  # planned arrival at S1 was 16:29
    r = project(p, c, rec(now, 0.5, 1.0, 10.0), now, None, cfg)
    planned = compute_schedule(p)
    expect = (now + timedelta(hours=3) - planned.rows[1].arrive).total_seconds() / 3600
    assert row(r, "s1")["delta_hours"] == pytest.approx(expect, abs=0.01)
    assert row(r, "s2")["delta_hours"] == pytest.approx(expect, abs=0.01)
    assert row(r, "s1")["planned_arrive"] == planned.rows[1].arrive.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert r["margin_hours"] is None and r["end"].startswith("2027-03-02")


def test_waypoint_passes_by_proximity():
    wp = m.Waypoint(id="w1", name="W1", position=m.Position(lat=0.5, lon=0.5))
    p = plan_with_default(extra_mid=wp)
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.target_id = "w1"
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    assert c.update(p, rec(t, 0.3, 0.3, 10.0), t) is False
    assert c.update(p, rec(t, 0.502, 0.5, 10.0), t) is True
    assert c.inferred["w1"].departed == t and c.target_id == "s1"


def test_tow_completes_by_start_then_end():
    tow = m.Tow(
        id="t1", name="T1", start=m.Position(lat=0.5, lon=0.5), end=m.Position(lat=0.5, lon=0.8)
    )
    p = plan_with_default(extra_mid=tow)
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.target_id = "t1"
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    assert c.update(p, rec(t, 0.5, 0.8, 4.0), t) is False  # at the end first: not started
    assert c.update(p, rec(t, 0.5, 0.5, 4.0), t) is False  # started
    end = t + timedelta(hours=4)
    assert c.update(p, rec(end, 0.5, 0.8, 4.0), end) is True
    assert (
        c.inferred["t1"].arrived == t and c.inferred["t1"].departed == end and c.target_id == "s1"
    )


def test_tow_never_on_station():
    tow = m.Tow(
        id="t1", name="T1", start=m.Position(lat=0.5, lon=0.5), end=m.Position(lat=0.5, lon=0.8)
    )
    p = plan_with_default(extra_mid=tow)
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.target_id = "t1"
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    for k in range(0, 61, 5):
        c.update(p, rec(t + timedelta(minutes=k), 0.5, 0.5, 0.0), t + timedelta(minutes=k))
    assert c.state(p) == "transit" and "t1" not in c.inferred


def test_skipped_station_stays_target():
    c = departed_cursor()
    p = plan_with_default()
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    for k, lat in enumerate([0.5, 0.9, 1.1, 1.5]):
        c.update(p, rec(t + timedelta(hours=k), lat, 1.05, 10.0), t + timedelta(hours=k))
    assert c.target_id == "s1" and "s1" not in c.inferred
    now = t + timedelta(hours=3)
    r = project(p, c, rec(now, 1.5, 1.05, 10.0), now, None, cfg)
    assert r["distance_nm"] > 29


def test_weather_block_target_projects_from_now():
    wx = m.WeatherBlock(id="wx", name="WX", hours=6.0)
    p = plan_with_default(extra_mid=wx)
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.target_id = "wx"
    now = datetime(2027, 3, 1, 10, tzinfo=UTC)
    r = project(p, c, rec(now, 0.1, 0.1, 8.0), now, None, cfg)
    assert row(r, "wx")["arrive"] == "2027-03-01T10:00:00Z" and r["distance_nm"] is None
    assert row(r, "wx")["depart"] == "2027-03-01T16:00:00Z"


def test_rebuild_from_log_and_editor_times_win():
    p = plan_with_default()
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    log = [rec(datetime(2027, 3, 1, 8, 30, tzinfo=UTC), 0.1, 0.1, 9.0)]
    log += [rec(t + timedelta(minutes=k), 1.0, 1.0, 0.3) for k in range(0, 11)]
    log += [rec(t + timedelta(minutes=15), 1.03, 1.0, 8.0)]
    c = Cursor(cfg)
    c.rebuild(p, log)
    assert c.inferred["s1"].arrived == t and c.inferred["s1"].departed == t + timedelta(minutes=15)
    assert c.target_id == "s2"
    edited = plan_with_default(s1=m.Actual(departed=t + timedelta(minutes=30)))
    now = t + timedelta(hours=1)
    r = project(edited, c, rec(now, 1.1, 1.0, 10.0), now, None, cfg)
    assert (
        row(r, "s1")["depart"] == "2027-03-01T12:30:00Z"
        and row(r, "s1")["inferred_departed"] is False
    )
    assert row(r, "s1")["inferred_arrived"] is True


def test_rebuild_forgets_old_ids_and_rederives_for_the_new_plan():
    # the ship sat at S1; a new version renames S1's id. The old id must not linger.
    t = datetime(2027, 3, 1, 12, tzinfo=UTC)
    log = [rec(datetime(2027, 3, 1, 8, 30, tzinfo=UTC), 0.1, 0.1, 9.0)]
    log += [rec(t + timedelta(minutes=k), 1.0, 1.0, 0.3) for k in range(0, 7)]
    c = Cursor(cfg)
    c.rebuild(plan_with_default(), log)
    assert c.inferred["s1"].arrived == t
    renamed = plan_with_default()
    renamed.items[1] = renamed.items[1].model_copy(update={"id": "s1-renamed"})
    c.rebuild(renamed, log)
    assert "s1" not in c.inferred and c.inferred["s1-renamed"].arrived == t
    assert c.inferred["p0"].departed is not None


def test_rebuild_skips_editor_departed_items_as_targets():
    p = plan_with_default(
        p0=m.Actual(departed=T0), s1=m.Actual(arrived=T0, departed=T0 + timedelta(hours=1))
    )
    c = Cursor(cfg)
    c.rebuild(p, [])
    assert c.target_id == "s2"


def test_project_without_record_equals_saved_schedule():
    p = plan_with_default()
    c = Cursor(cfg)
    now = datetime(2027, 3, 1, 7, tzinfo=UTC)
    r = project(p, c, None, now, None, cfg)
    planned = compute_schedule(p)
    assert [x["arrive"] for x in r["rows"]] == [
        pr.arrive.strftime("%Y-%m-%dT%H:%M:%SZ") for pr in planned.rows
    ]
    assert all(x["delta_hours"] == 0 for x in r["rows"]) and r["error"] is None
    assert r["inferred"] == {}


def test_project_is_json_serializable():
    import json

    c = departed_cursor()
    p = plan_with_default()
    now = datetime(2027, 3, 1, 9, tzinfo=UTC)
    r = project(p, c, rec(now, 0.5, 1.0, 10.0), now, None, cfg)
    text = json.dumps(r)  # the event stream dumps it without FastAPI's encoder
    assert '"arrive_position": {"lat": 1.0, "lon": 1.0}' in text


def test_project_error_without_port():
    p = m.Plan(items=items()[1:])
    c = Cursor(cfg)
    now = datetime(2027, 3, 1, 7, tzinfo=UTC)
    r = project(p, c, None, now, None, cfg)
    assert "port" in r["error"] and r["rows"] == []


@pytest.mark.parametrize(
    ("fixed_hour", "arrive", "warn"),
    [
        (14, "2027-03-01T14:00", "early by 2.0 h for the fixed arrival, to lose under way"),
        (10, "2027-03-01T12:00", "late by 2.0 h for the fixed arrival"),
    ],
)
def test_transit_to_fixed_port_keeps_its_time(fixed_hour, arrive, warn):
    fixed = datetime(2027, 3, 1, fixed_hour, tzinfo=UTC)
    its = items()
    p = m.Plan(items=[its[0], its[-1].model_copy(update={"arrive": fixed})])
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.target_id = "p1"
    now = datetime(2027, 3, 1, 9, tzinfo=UTC)
    r = project(p, c, rec(now, 0.5, 0.0, 10.0), now, None, cfg)  # 30 nm at 10 kn: 12:00
    assert r["eta"].startswith(arrive) and row(r, "p1")["arrive"].startswith(arrive)
    assert row(r, "p1")["warnings"] == [warn]
    assert row(r, "p1")["leg_free_hours"] == pytest.approx(
        2.0 if fixed_hour == 14 else 0.0, abs=0.01
    )


def _on_station_before_fixed_port():
    fixed = T0 + timedelta(hours=40)  # 2027-03-03 00:00
    its = items()
    p = m.Plan(items=[its[0], its[1], its[-1].model_copy(update={"arrive": fixed})])
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.inferred["s1"] = Inferred(arrived=datetime(2027, 3, 1, 14, tzinfo=UTC))
    c.target_id = "s1"
    return p, c


def test_on_station_before_a_fixed_arrival_waits_on_station():
    p, c = _on_station_before_fixed_port()
    now = datetime(2027, 3, 1, 15, tzinfo=UTC)
    r = project(p, c, rec(now, 1.0, 1.0, 0.3), now, None, cfg)
    s1, p1 = row(r, "s1"), row(r, "p1")
    assert s1["idle_hours"] > 20  # the wait is spent on station, not under way
    assert p1["leg_free_hours"] == 0 and p1["warnings"] == []
    assert p1["arrive"].startswith("2027-03-03T00:00")


def test_on_station_past_the_waited_departure_is_late():
    p, c = _on_station_before_fixed_port()
    now = datetime(2027, 3, 2, 18, tzinfo=UTC)  # past the departure the wait allowed
    r = project(p, c, rec(now, 1.0, 1.0, 0.3), now, None, cfg)
    s1, p1 = row(r, "s1"), row(r, "p1")
    assert s1["depart"].startswith("2027-03-02T18:00")
    assert p1["warnings"] and p1["warnings"][0].startswith("late by")
    assert p1["leg_free_hours"] == 0


def test_on_station_with_an_end_time_projects_that_end():
    end = datetime(2027, 3, 2, 20, tzinfo=UTC)
    its = items()
    its[1] = its[1].model_copy(update={"end_time": end})
    p = m.Plan(items=its)
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.inferred["s1"] = Inferred(arrived=datetime(2027, 3, 1, 14, tzinfo=UTC))
    c.target_id = "s1"
    now = datetime(2027, 3, 1, 15, tzinfo=UTC)
    r = project(p, c, rec(now, 1.0, 1.0, 0.3), now, None, cfg)
    assert row(r, "s1")["depart"].startswith("2027-03-02T20:00")


def test_transit_to_a_start_time_keeps_it():
    start = datetime(2027, 3, 1, 14, tzinfo=UTC)
    its = items()
    its[1] = its[1].model_copy(update={"start_time": start})
    p = m.Plan(items=its)
    c = Cursor(cfg)
    c.inferred["p0"] = Inferred(None, T0, T0)
    c.target_id = "s1"
    now = datetime(2027, 3, 1, 9, tzinfo=UTC)
    r = project(p, c, rec(now, 0.5, 1.0, 10.0), now, None, cfg)  # 30 nm at 10 kn: 12:00
    assert row(r, "s1")["arrive"].startswith("2027-03-01T14:00")
    assert row(r, "s1")["warnings"] == ["early by 2.0 h for the start time, to lose under way"]
