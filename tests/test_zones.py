from datetime import UTC, datetime

import pytest

from modcruise import models as m
from modcruise.zones import active_zones, check_zones, new_hard_violations

T0 = datetime(2027, 3, 1, 8, tzinfo=UTC)
P = m.Position


def _port(id_):
    return m.Port(id=id_, name=id_, position=P(lat=0, lon=0), depart=T0)


def _station(id_, lat, lon):
    return m.Station(id=id_, name=id_, position=P(lat=lat, lon=lon), depth=1000, work=[])


def _deploy(id_="md", lat=1.0, lon=0.0, **kw):
    return m.Mooring(
        id=id_, name=id_, position=P(lat=lat, lon=lon), action="deploy", mooring_id="M1", **kw
    )


def _recover(id_="mr", lat=1.0, lon=0.0):
    return m.Mooring(
        id=id_, name=id_, position=P(lat=lat, lon=lon), action="recover", mooring_id="M1"
    )


def test_deploy_opens_zone_until_recover():
    plan = m.Plan(
        items=[_port("p0"), _deploy(), _station("s1", 2, 0), _recover(), _station("s2", 2, 0)]
    )
    z = active_zones(plan)
    assert len(z) == 1 and (z[0].active_from, z[0].active_to) == (2, 3)


def test_recover_without_deploy_active_from_start():
    plan = m.Plan(items=[_port("p0"), _station("s1", 2, 0), _recover()])
    z = active_zones(plan)
    assert (z[0].active_from, z[0].active_to) == (0, 2)


def test_hazard_active_whole_cruise():
    hz = m.Hazard(id="h", name="cable", points=[P(lat=0.5, lon=-1), P(lat=0.5, lon=1)])
    plan = m.Plan(items=[_port("p0"), hz, _station("s1", 2, 0)])
    z = active_zones(plan)
    assert (z[0].active_from, z[0].active_to) == (0, 3)
    assert z[0].radius_nm == 0.5 and z[0].mode == "hard"


def test_station_inside_watch_circle_is_violation():
    plan = m.Plan(items=[_port("p0"), _deploy(), _station("s1", 1.01, 0)])
    v = check_zones(plan)
    assert [(x.item_id, x.what, x.mode) for x in v] == [("s1", "position", "soft")]
    assert v[0].distance_nm == pytest.approx(0.6, abs=0.01)


def test_station_before_deploy_not_checked():
    plan = m.Plan(items=[_port("p0"), _station("s1", 1.01, 0), _deploy()])
    assert check_zones(plan) == []


def test_item_mode_overrides_default():
    plan = m.Plan(items=[_port("p0"), _deploy(zone_mode="hard"), _station("s1", 1.01, 0)])
    assert check_zones(plan)[0].mode == "hard"


def test_violation_key_names_zone_item_and_what():
    plan = m.Plan(items=[_port("p0"), _deploy(zone_mode="hard"), _station("s1", 1.01, 0)])
    assert check_zones(plan)[0].key == "md:s1:position"


def test_new_hard_violations_ignores_preexisting():
    # a point hazard with the default hard 0.5 nm standoff; s1 sits inside it from the
    # start, and the hazard also flags the legs into and out of s1
    hz = m.Hazard(id="h", name="cable", points=[P(lat=2.001, lon=0)])
    far = _station("s2", 5, 0)
    plan = m.Plan(items=[_port("p0"), hz, _station("s1", 2, 0), far])
    before = check_zones(plan)
    assert before
    moved = plan.model_copy(
        update={"items": [_port("p0"), hz, _station("s1", 2, 0), _station("s2", 2.002, 0)]}
    )
    after = check_zones(moved)
    new = new_hard_violations(before, after)
    assert "s2" in {v.item_id for v in new}
    assert not {v.key for v in new} & {v.key for v in before}
    assert new_hard_violations(after, after) == []


def test_new_hard_violations_skips_soft():
    plan = m.Plan(items=[_port("p0"), _deploy(), _station("s1", 1.01, 0)])
    assert new_hard_violations([], check_zones(plan)) == []


def test_route_leg_through_hazard_line():
    hz = m.Hazard(id="h", name="cable", points=[P(lat=0.5, lon=-1), P(lat=0.5, lon=1)])
    plan = m.Plan(items=[_port("p0"), hz, _station("s1", 1, 0)])
    v = check_zones(plan)
    assert [(x.item_id, x.what) for x in v] == [("s1", "leg")]
    assert v[0].distance_nm == 0.0


def test_tow_line_through_watch_circle():
    tow = m.Tow(id="t", name="T", start=P(lat=1, lon=-1), end=P(lat=1, lon=1))
    plan = m.Plan(items=[_port("p0"), _deploy(), tow])
    assert ("t", "tow") in [(x.item_id, x.what) for x in check_zones(plan)]


def test_far_station_no_violation():
    plan = m.Plan(items=[_port("p0"), _deploy(), _station("s1", 3, 3)])
    assert check_zones(plan) == []


def test_route_leg_through_a_hazard_line_across_the_antimeridian():
    # the leg stays just west of 180; only the hazard line crosses it. A leg that itself
    # crossed 180 would pass today by accident (both ends land at x = 0 in the wrong frame).
    p0 = _port("p0").model_copy(update={"position": P(lat=0, lon=179.95)})
    hz = m.Hazard(id="h", name="cable", points=[P(lat=0.5, lon=179.9), P(lat=0.5, lon=-179.9)])
    plan = m.Plan(items=[p0, hz, _station("s1", 1, 179.97)])
    v = check_zones(plan)
    assert [(x.item_id, x.what) for x in v] == [("s1", "leg")]
    assert v[0].distance_nm == 0.0


def test_zones_share_the_schedule_position_helper():
    from modcruise import schedule, zones

    assert not hasattr(zones, "_arrive_depart")
    assert zones.item_positions is schedule.item_positions
