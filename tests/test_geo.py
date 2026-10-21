import pytest

from modcruise import geo


def test_distance_one_degree_latitude():
    assert geo.distance_nm(0, 0, 1, 0) == pytest.approx(60.04, abs=0.01)


def test_distance_one_degree_longitude_at_equator():
    assert geo.distance_nm(0, 0, 0, 1) == pytest.approx(60.04, abs=0.01)


def test_distance_same_point_is_zero():
    assert geo.distance_nm(35.2, -28.6, 35.2, -28.6) == 0.0


def test_bearing_due_north():
    assert geo.bearing_deg(0, 0, 1, 0) == pytest.approx(0.0, abs=1e-6)


def test_bearing_due_east_at_equator():
    assert geo.bearing_deg(0, 0, 0, 1) == pytest.approx(90.0, abs=1e-6)


def test_destination_east_one_degree():
    lat, lon = geo.destination(0.0, 0.0, 90.0, 60.04)
    assert lat == pytest.approx(0.0, abs=1e-6)
    assert lon == pytest.approx(1.0, abs=1e-3)


def test_intermediate_midpoint():
    lat, lon = geo.intermediate(0.0, 0.0, 2.0, 0.0, 0.5)
    assert lat == pytest.approx(1.0, abs=1e-9)
    assert lon == pytest.approx(0.0, abs=1e-9)


def test_normalize_lon_wraps_190_to_minus_170():
    assert geo.normalize_lon(190.0) == pytest.approx(-170.0)


def test_normalize_lon_keeps_minus_180():
    assert geo.normalize_lon(-180.0) == pytest.approx(-180.0)


def test_normalize_lon_maps_180_to_minus_180():
    assert geo.normalize_lon(180.0) == pytest.approx(-180.0)


def test_normalize_lon_returns_in_range_values_unchanged():
    # the modular form adds a 1e-15 tail to values that need no wrap, which
    # then lands in every plan file as -16.935000000000002
    assert geo.normalize_lon(-16.935) == -16.935
    assert geo.normalize_lon(-16.9142) == -16.9142
    assert geo.normalize_lon(0.0) == 0.0


def test_format_lat_dm():
    assert geo.format_lat(35.2067, "dm") == "35° 12.40' N"


def test_format_lon_dm_pads_degrees():
    assert geo.format_lon(-28.6683, "dm") == "028° 40.10' W"


def test_format_lat_decimal():
    assert geo.format_lat(35.2067, "decimal") == "35.2067"


def test_format_lon_decimal_negative():
    assert geo.format_lon(-28.6683, "decimal") == "-28.6683"


@pytest.mark.parametrize(
    "text, value",
    [
        ("35 12.4 N", 35.206667),
        ("35°12.4'N", 35.206667),
        ("028 40.10 W", -28.668333),
        ("-28.6683", -28.6683),
        ("28.5 S", -28.5),
        ("-0 30", -0.5),
    ],
)
def test_parse_coord(text, value):
    assert geo.parse_coord(text) == pytest.approx(value, abs=1e-5)


def test_parse_coord_rejects_garbage():
    with pytest.raises(ValueError):
        geo.parse_coord("north of here")


def test_point_segment_distance_perpendicular():
    # segment along the equator from lon 0 to lon 1, point at lat 0.5, lon 0.5
    assert geo.point_segment_distance_nm((0.5, 0.5), (0, 0), (0, 1)) == pytest.approx(30.0, abs=0.1)


def test_point_segment_distance_beyond_end():
    # point at lon 2 on the equator, nearest end is (0, 1)
    assert geo.point_segment_distance_nm((0, 2), (0, 0), (0, 1)) == pytest.approx(60.0, abs=0.1)


def test_segment_segment_crossing_is_zero():
    assert geo.segment_segment_distance_nm((0, 0), (0, 1), (-0.5, 0.5), (0.5, 0.5)) == 0.0


def test_segment_segment_parallel():
    assert geo.segment_segment_distance_nm((0, 0), (0, 1), (0.5, 0), (0.5, 1)) == pytest.approx(
        30.0, abs=0.1
    )


@pytest.mark.parametrize("text", ["35 60.0 N", "12.5 30 N", "35 -5 N"])
def test_parse_coord_rejects_bad_minutes(text):
    with pytest.raises(ValueError):
        geo.parse_coord(text)


def test_point_segment_distance_across_the_antimeridian():
    d = geo.point_segment_distance_nm((0.0, -179.9), (0.0, 179.8), (0.1, 179.8))
    assert d == pytest.approx(0.3 * 60.04, abs=0.1)


def test_segment_segment_crossing_at_the_antimeridian_is_zero():
    d = geo.segment_segment_distance_nm(
        (0.0, 179.9), (0.0, -179.9), (-0.1, -179.95), (0.1, -179.95)
    )
    assert d == 0.0


def test_segment_distance_to_a_hazard_antipodal_to_the_leg():
    # the hazard straddles the antipode of the leg midpoint: both ends must land on one side
    d = geo.segment_segment_distance_nm((0.0, -1.0), (0.0, 1.0), (0.5, 179.0), (0.5, -179.0))
    assert 10600 < d < 10800  # 178 degrees of longitude at the equator, not 30 nm
    d2 = geo.segment_segment_distance_nm((0.0, 179.0), (0.0, -179.0), (0.5, -1.0), (0.5, 1.0))
    assert 10600 < d2 < 10800


def test_normalize_lons_matches_the_scalar_rule_and_keeps_in_range_values_exact():
    import numpy as np

    lons = np.array([-180.0, -16.9142, 0.1 + 0.2, 179.999, 180.0, 360.0, -200.0, 540.5])
    out = geo.normalize_lons(lons)
    assert out.tolist() == [geo.normalize_lon(v) for v in lons.tolist()]
    assert out[1] == lons[1] and out[2] == lons[2]  # in range: the same bits
    assert out.dtype == float and out is not lons
