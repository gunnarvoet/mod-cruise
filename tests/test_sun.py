from datetime import UTC, datetime, timedelta

from modcruise import sun
from modcruise.sun import fixed

DAY = datetime(2026, 11, 5, tzinfo=UTC)


def test_light_bands_equator_one_band():
    (band,) = sun.light_bands(fixed(0.0, 0.0), DAY, -6.0)
    # civil dawn near 05:20 UTC, dusk near 18:10 UTC at lon 0
    assert 5.0 < band[0] * 24 < 5.6
    assert 17.9 < band[1] * 24 < 18.5


def test_light_bands_wrap_past_midnight_utc():
    # San Diego: dusk after 00 UTC, dawn before 14 UTC
    bands = sun.light_bands(fixed(32.7, -117.2), DAY, -6.0)
    assert len(bands) == 2
    assert bands[0][0] == 0.0 and bands[1][1] == 1.0


def test_light_bands_polar():
    assert sun.light_bands(fixed(-80.0, 0.0), DAY, -6.0) == [[0.0, 1.0]]
    assert sun.light_bands(fixed(85.0, 0.0), DAY, -6.0) == []


def test_lower_threshold_gives_more_light():
    (civil,) = sun.light_bands(fixed(0.0, 0.0), DAY, -6.0)
    (nautical,) = sun.light_bands(fixed(0.0, 0.0), DAY, -12.0)
    assert nautical[0] < civil[0] and nautical[1] > civil[1]


def test_rise_set_equator():
    rs = sun.rise_set(fixed(0.0, 0.0), DAY)
    # sunrise near 05:43 UTC, sunset near 17:47 UTC at lon 0 in early November
    (rise,) = rs["rise"]
    (set_,) = rs["set"]
    assert 5.5 < rise * 24 < 6.0
    assert 17.5 < set_ * 24 < 18.0


def test_rise_set_polar_none():
    assert sun.rise_set(fixed(-80.0, 0.0), DAY) == {"rise": [], "set": []}


def _threshold_time(f: float) -> datetime:
    return DAY + timedelta(days=f)


def test_band_edges_sit_on_the_threshold():
    (band,) = sun.light_bands(fixed(0.0, 0.0), DAY, -6.0)
    for f in band:
        assert abs(sun.elevation(0.0, 0.0, _threshold_time(f)) + 6.0) < 0.1


def test_bands_follow_a_moving_ship():
    # steaming east across 90 degrees in the day brings dawn and dusk forward
    def where(t):
        return 0.0, -45.0 + 90.0 * (t - DAY) / timedelta(days=1)

    (still,) = sun.light_bands(fixed(0.0, 0.0), DAY, -6.0)
    (moving,) = sun.light_bands(where, DAY, -6.0)
    # at dawn the ship is near lon -22, at dusk near lon +22: about 1.5 h each way
    assert 1.2 < (moving[0] - still[0]) * 24 < 1.8
    assert 1.2 < (still[1] - moving[1]) * 24 < 1.8


def test_dark_between_crosses_the_antimeridian_the_short_way():
    # local noon near lon 180 is 00 UTC
    t0 = DAY
    t1 = DAY + timedelta(hours=1)
    assert not sun.dark_between((0.0, 179.9), (0.0, -179.9), t0, t1, -6.0)


def test_dark_between_inverted_interval_checks_between():
    # 06 UTC next morning back to 16 UTC: both ends light, the night between
    t0 = DAY + timedelta(hours=30)
    t1 = DAY + timedelta(hours=16)
    assert sun.is_light(0.0, 0.0, t0, -6.0) and sun.is_light(0.0, 0.0, t1, -6.0)
    assert sun.dark_between((0.0, 0.0), (0.0, 0.0), t0, t1, -6.0)
