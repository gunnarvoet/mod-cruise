from datetime import UTC, datetime, timedelta

import pytest

from modcruise import models as m
from modcruise.budget import compute_budget
from modcruise.schedule import compute_schedule

T0 = datetime(2027, 3, 1, 8, tzinfo=UTC)


def _plan():
    return m.Plan(
        items=[
            m.Port(id="p0", name="P", position=m.Position(lat=0, lon=0), depart=T0),
            m.Station(
                id="s1",
                name="S1",
                position=m.Position(lat=1, lon=0),
                depth=1000.0,
                work=[m.WorkBlock(kind="ctd")],
            ),
            m.WeatherBlock(id="wx", name="WX", hours=6.0),
            m.Port(id="p1", name="P", position=m.Position(lat=0, lon=0)),
        ]
    )


def test_budget_splits_steam_work_settle_weather():
    plan = _plan()
    s = compute_schedule(plan)
    b = compute_budget(s, plan)
    assert b.settle_hours == pytest.approx(0.25)
    assert b.weather_hours == pytest.approx(6.0)
    assert b.work_hours["station"] == pytest.approx(s.rows[1].work_hours - 0.25)
    assert b.steam_hours == pytest.approx(s.rows[1].steam_hours + s.rows[3].steam_hours)
    assert b.total_hours == pytest.approx((s.end - s.rows[0].depart).total_seconds() / 3600)


def test_budget_free_time_from_fixed_arrival():
    plan = _plan()
    plan.items[-1].arrive = T0 + timedelta(hours=48)
    s = compute_schedule(plan)
    b = compute_budget(s, plan)
    assert b.idle_hours == pytest.approx(s.rows[-2].idle_hours) and b.idle_hours > 0
    assert b.total_hours == pytest.approx(48)


def test_budget_counts_free_time_at_first_port_and_on_a_leg():
    plan = _plan()
    plan.items = [plan.items[0], plan.items[-1]]
    plan.items[-1].arrive = T0 + timedelta(hours=48)
    b = compute_budget(compute_schedule(plan), plan)
    assert b.idle_hours == pytest.approx(48) and b.total_hours == pytest.approx(48)

    plan = _plan()
    del plan.items[2]  # the weather block would wait in the station's place
    plan.items[1].actual = m.Actual(
        arrived=T0 + timedelta(hours=6), departed=T0 + timedelta(hours=8)
    )
    plan.items[-1].arrive = T0 + timedelta(hours=48)
    s = compute_schedule(plan)
    b = compute_budget(s, plan)
    assert s.rows[-1].leg_free_hours > 0
    assert b.idle_hours == pytest.approx(s.rows[-1].leg_free_hours)
