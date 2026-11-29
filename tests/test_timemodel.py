import pytest

from modcruise import models as m
from modcruise import timemodel as tm


def test_ctd_cast_1000m_defaults():
    assert tm.ctd_cast_hours(1000, m.CTDParams()) == pytest.approx(1.2, abs=1e-6)


def test_ctd_cast_slow_on_ascent():
    p = m.CTDParams(slow_on_ascent=True)
    assert tm.ctd_cast_hours(1000, p) == pytest.approx(78.667 / 60, abs=1e-4)


def test_ctd_cast_inside_slow_zone():
    assert tm.ctd_cast_hours(100, m.CTDParams()) == pytest.approx(38.667 / 60, abs=1e-4)


def test_ctd_cast_bottle_override():
    assert tm.ctd_cast_hours(1000, m.CTDParams(), bottles=0) == pytest.approx(1.0, abs=1e-6)


def test_cast_depth_from_station_depth():
    assert tm.cast_depth(m.WorkBlock(kind="ctd"), 1010, m.CTDParams()) == 1000


def test_cast_depth_block_override_wins():
    assert tm.cast_depth(m.WorkBlock(kind="ctd", cast_depth=500), 1010, m.CTDParams()) == 500


def test_station_work_hours_includes_settle():
    s = m.Station(
        id="s",
        name="S",
        position=m.Position(lat=36, lon=-28),
        depth=1010,
        work=[m.WorkBlock(kind="ctd")],
    )
    assert tm.work_hours(s, m.Params()) == pytest.approx(1.45, abs=1e-6)


def test_station_without_depth_raises():
    s = m.Station(
        id="s", name="S", position=m.Position(lat=36, lon=-28), work=[m.WorkBlock(kind="ctd")]
    )
    with pytest.raises(ValueError, match="depth"):
        tm.work_hours(s, m.Params())


def test_station_on_land_raises():
    s = m.Station(
        id="s",
        name="S",
        position=m.Position(lat=36, lon=-28),
        depth=-50,
        work=[m.WorkBlock(kind="ctd")],
    )
    with pytest.raises(ValueError, match="depth"):
        tm.work_hours(s, m.Params())


def test_tow_work_hours():
    t = m.Tow(id="t", name="T1", start=m.Position(lat=1, lon=0), end=m.Position(lat=1, lon=1))
    assert tm.work_hours(t, m.Params()) == pytest.approx(17.008, abs=0.01)


def test_line_work_hours_have_no_deploy_or_recover():
    t = m.Tow(
        id="t",
        name="T1",
        start=m.Position(lat=1, lon=0),
        end=m.Position(lat=1, lon=1),
        towed=False,
    )
    params = m.Params()
    line_h = tm.work_hours(t, params)
    tow_h = tm.work_hours(t.model_copy(update={"towed": True}), params)
    assert tow_h - line_h == pytest.approx(params.tow.deploy_hours + params.tow.recover_hours)
    assert params.tow.deploy_hours + params.tow.recover_hours > 0


def test_micro_work_hours():
    s = m.Station(
        id="s",
        name="S",
        position=m.Position(lat=36, lon=-28),
        depth=1010,
        work=[m.WorkBlock(kind="micro")],
    )
    assert tm.work_hours(s, m.Params()) == pytest.approx(4.75, abs=1e-6)


def test_mooring_deploy_hours():
    mo = m.Mooring(
        id="m", name="M1", position=m.Position(lat=36, lon=-28), action="deploy", mooring_id="M1"
    )
    assert tm.work_hours(mo, m.Params()) == pytest.approx(6.25, abs=1e-6)


def test_extra_hours_added():
    w = m.WeatherBlock(id="w", name="WX", hours=24, extra_hours=1)
    assert tm.work_hours(w, m.Params()) == 25.0


def test_port_has_no_work():
    p = m.Port(id="p", name="P", position=m.Position(lat=0, lon=0))
    assert tm.work_hours(p, m.Params()) == 0.0
