import csv
from datetime import UTC, datetime

import xarray as xr

from modcruise import models as m
from modcruise.export import to_csv, to_geojson, to_kml, to_netcdf
from modcruise.schedule import compute_schedule


def _plan():
    return m.Plan(
        items=[
            m.Port(
                id="p0",
                name="P",
                position=m.Position(lat=0, lon=0),
                depart=datetime(2027, 3, 1, 8, tzinfo=UTC),
            ),
            m.Station(
                id="s01",
                name="S01",
                position=m.Position(lat=1, lon=0),
                depth=1010,
                work=[m.WorkBlock(kind="ctd")],
            ),
            m.Tow(
                id="t1", name="T1", start=m.Position(lat=1, lon=0.5), end=m.Position(lat=1, lon=1)
            ),
            m.Hazard(
                id="h",
                name="cable",
                points=[m.Position(lat=0.5, lon=-1), m.Position(lat=0.5, lon=1)],
            ),
            m.Port(id="p1", name="P", position=m.Position(lat=0, lon=0)),
        ]
    )


def test_csv_columns_and_rows(tmp_path):
    plan = _plan()
    to_csv(compute_schedule(plan), tmp_path / "s.csv")
    with open(tmp_path / "s.csv") as f:
        rows = list(csv.DictReader(f))
    assert rows[0].keys() >= {
        "item_id",
        "lat",
        "lon",
        "depth_m",
        "steam_hours",
        "arrive_utc",
        "warnings",
    }
    assert [r["item_id"] for r in rows] == ["p0", "s01", "t1", "p1"]
    assert rows[1]["lat"] == "1.0000"
    assert rows[1]["arrive_utc"].endswith("Z")


def test_csv_dm_format(tmp_path):
    to_csv(compute_schedule(_plan()), tmp_path / "s.csv", coord_format="dm")
    with open(tmp_path / "s.csv") as f:
        rows = list(csv.DictReader(f))
    assert rows[1]["lat"] == "01° 00.00' N"


def test_netcdf_variables(tmp_path):
    plan = _plan()
    to_netcdf(compute_schedule(plan), plan, tmp_path / "s.nc")
    ds = xr.open_dataset(tmp_path / "s.nc")
    assert ds.sizes["item"] == 4
    assert ds.distance_nm.attrs["units"] == "nm"
    assert float(ds.depth_m[1]) == 1010


def test_geojson_features():
    plan = _plan()
    fc = to_geojson(compute_schedule(plan), plan)
    kinds = {f["properties"]["id"]: f["geometry"]["type"] for f in fc["features"]}
    assert kinds["s01"] == "Point" and kinds["t1"] == "LineString" and kinds["h"] == "LineString"
    route = [f for f in fc["features"] if f["properties"]["name"] == "route"][0]
    assert route["geometry"]["coordinates"][0] == [0.0, 0.0]
    assert route["geometry"]["coordinates"] == [
        [0.0, 0.0],
        [0.0, 1.0],
        [0.5, 1.0],
        [1.0, 1.0],
        [0.0, 0.0],
    ]


def test_kml_has_placemarks():
    plan = _plan()
    text = to_kml(compute_schedule(plan), plan)
    assert text.count("<Placemark>") == 6  # 4 rows + hazard + route
    assert "<coordinates>0.0000,1.0000" in text  # S01 as lon,lat


def test_csv_depth_column_from_plan(tmp_path):
    plan = _plan()
    to_csv(compute_schedule(plan), tmp_path / "s.csv", plan=plan)
    with open(tmp_path / "s.csv") as f:
        rows = list(csv.DictReader(f))
    assert rows[1]["depth_m"] == "1010"
    assert rows[0]["depth_m"] == ""
