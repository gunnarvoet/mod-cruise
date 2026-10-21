import json
import re

import pytest

from modcruise.bathymetry import Bathymetry
from modcruise.importer import apply_depths, parse_csv, parse_geojson, parse_kml, parse_text
from modcruise.models import new_id

# the real header of the Madeira clearance list, with a BOM and CRLF line endings
MADEIRA_CSV = (
    "﻿station,declon,declat,lon,lat,depth_m\r\n"
    "OBS 4,-16.96010,32.55000, 16° 57.606' W, 32° 33.000' N,2131\r\n"
    "Mooring A,-16.96302,32.57909, 16° 57.781' W, 32° 34.745' N,1700\r\n"
)


def test_new_id_shape():
    assert re.fullmatch(r"obs-4-[0-9a-f]{4}", new_id("OBS 4"))
    assert new_id("OBS 4") != new_id("OBS 4")


def test_text_both_formats():
    text = "S01 35 12.4 N 28 40.1 W\nS02 -28.6683 35.2067\nS03\t35 12.4 N\t28 40.1 W\nbad line\n\n"
    r = parse_text(text)
    assert [i.name for i in r.items] == ["S01", "S02", "S03"]
    assert r.items[2].position.lat == pytest.approx(35.2067, abs=1e-4)  # tab separated
    assert r.items[0].position.lat == pytest.approx(35.2067, abs=1e-4)
    assert r.items[0].position.lon == pytest.approx(-28.6683, abs=1e-4)
    assert r.items[1].position.lat == pytest.approx(-28.6683)
    assert r.skipped == 1
    assert "bad line" in r.messages[0]


def test_csv_prefers_decimal_columns_and_notes_depth():
    r = parse_csv(MADEIRA_CSV)
    assert r.items[0].name == "OBS 4"
    assert r.items[0].position.lon == pytest.approx(-16.9601)
    assert r.items[0].position.lat == pytest.approx(32.55)
    assert r.items[0].note == "imported depth 2131 m"
    assert r.items[1].kind == "station"  # no type column: everything is a station
    assert r.skipped == 0


def test_csv_type_mooring_and_dm_columns():
    text = "name,type,lat,lon\nM1,mooring,32 34.745 N,16 57.781 W\nS1,obs,32.5,-16.9\n"
    r = parse_csv(text)
    assert r.items[0].kind == "mooring" and r.items[0].mooring_id == "M1"
    assert r.items[0].position.lat == pytest.approx(32.57908, abs=1e-4)
    assert r.items[1].kind == "station"


def test_kml_as_hazard_takes_lines_only(datadir):
    r = parse_kml((datadir / "cable_min.kml").read_text(), "hazard")
    assert len(r.items) == 1 and r.items[0].kind == "hazard" and r.skipped == 2
    assert len(r.items[0].points) == 3
    assert r.items[0].name == "Route"


def test_kml_as_station_takes_points_only(datadir):
    r = parse_kml((datadir / "cable_min.kml").read_text(), "station")
    assert [i.name for i in r.items] == ["BMH", "AC 1"] and r.skipped == 1
    assert r.items[0].position.lon == pytest.approx(-20.15258, abs=1e-4)


def test_geojson_both_ways(datadir):
    text = (datadir / "points.geojson").read_text()
    assert [i.kind for i in parse_geojson(text, "station").items] == ["station"]
    assert [i.kind for i in parse_geojson(text, "hazard").items] == ["hazard"]


def test_apply_depths_appends_difference(grid_file):
    r = parse_text("S 1 1")
    r.items[0].note = "imported depth 1000 m"
    out = apply_depths(r, Bathymetry([grid_file]))
    assert out.items[0].depth == pytest.approx(1100.0)
    assert out.items[0].depth_grid == "grid"
    assert out.items[0].depth_source == "grid"
    assert out.items[0].note == "imported depth 1000 m, grid 1100 m (+100)"


def test_geojson_coordinates_with_altitude():
    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "S1"},
                "geometry": {"type": "Point", "coordinates": [-16.9, 32.5, 0]},
            },
            {
                "type": "Feature",
                "properties": {"name": "cable"},
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[-16.9, 32.5, 0], [-16.8, 32.6, 5]],
                },
            },
        ],
    }
    text = json.dumps(fc)
    st = parse_geojson(text, "station")
    assert [(i.position.lat, i.position.lon) for i in st.items] == [(32.5, -16.9)]
    hz = parse_geojson(text, "hazard")
    assert [(p.lat, p.lon) for p in hz.items[0].points] == [(32.5, -16.9), (32.6, -16.8)]


def test_csv_short_or_empty_rows_are_skipped_with_messages():
    r = parse_csv("name,lat,lon\nS1,1.0,2.0\nS2,1.0\nS3,,2.0\n")
    assert [i.name for i in r.items] == ["S1"]
    assert r.skipped == 2
    assert r.messages[0] == "line 3: missing latitude or longitude"
    assert r.messages[1].startswith("line 4: not a coordinate")
