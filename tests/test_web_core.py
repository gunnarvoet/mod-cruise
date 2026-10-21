import asyncio

import pytest


def test_cruise_and_plan(client):
    r = client.get("/api/cruise").json()
    assert r["current_version"] == 2 and len(r["versions"]) == 2
    assert r["config"]["cruise_id"] == "TS01"
    assert r["manifest"] is None  # no basemap built in the fixture
    assert client.get("/api/plan").json()["meta"]["version"] == 2
    assert client.get("/api/plan/1").json()["items"] == []


def test_compute_rows_and_violations(client, plan_json):
    r = client.post("/api/compute", json=plan_json).json()
    assert r["error"] is None and len(r["rows"]) == 4
    assert r["rows"][1]["name"] == "S1" and r["rows"][1]["arrive"].endswith("Z")
    assert r["margin_hours"] is not None
    hz = next(i["id"] for i in plan_json["items"] if i["kind"] == "hazard")
    s2 = plan_json["items"][2]["id"]
    assert f"{hz}:{s2}:position" in {v["key"] for v in r["violations"]}
    assert all(v["mode"] == "hard" for v in r["violations"])
    assert set(r["budget"]) >= {"steam_hours", "work_hours", "settle_hours", "total_hours"}
    assert r["moon"]["by_item"][s2]["glyph"]
    assert r["moon"]["by_day"][0]["date"] == "2027-03-01"
    dl = r["daylight"]["2027-03-01"]
    assert dl["bands"] and dl["rise"] and dl["set"]


def test_compute_drop_preview(client, plan_json):
    full = client.post("/api/compute", json=plan_json).json()
    dropped = client.post("/api/compute", params={"drop": "s2"}, json=plan_json).json()
    assert len(dropped["rows"]) == 3 and dropped["end"] < full["end"]
    assert dropped["daylight"] == {}


def test_compute_without_port_returns_error_not_500(client, plan_json):
    plan_json["items"] = plan_json["items"][1:]
    r = client.post("/api/compute", json=plan_json)
    assert r.status_code == 200 and "port" in r.json()["error"] and r.json()["rows"] == []


def test_compute_rejects_naive_datetime(client, plan_json):
    plan_json["items"][0]["depart"] = "2027-03-01T08:00:00"
    assert client.post("/api/compute", json=plan_json).status_code == 422


def test_save_stale_then_force(client, plan_json):
    plan_json["meta"]["version"] = 1
    body = {"plan": plan_json, "message": "m", "force": False}
    r = client.post("/api/plan/save", json=body)
    assert r.status_code == 409 and r.json()["current_version"] == 2
    body["force"] = True
    r = client.post("/api/plan/save", json=body)
    assert r.status_code == 200 and r.json()["meta"]["version"] == 3
    assert r.json()["meta"]["author"] == "editor" and r.json()["meta"]["message"] == "m"
    assert client.get("/api/cruise").json()["current_version"] == 3


def test_save_invalid_plan_is_422(client, plan_json):
    plan_json["items"][2]["id"] = "s1"
    r = client.post("/api/plan/save", json={"plan": plan_json, "message": "dup", "force": False})
    assert r.status_code == 422


def test_restore(client):
    r = client.post("/api/plan/restore", json={"version": 1, "message": "back"})
    assert r.status_code == 200 and r.json()["meta"]["version"] == 3
    assert r.json()["items"] == []


def test_depth_names_grid(client):
    r = client.get("/api/depth", params={"lat": 1, "lon": 1}).json()
    assert r["depth"] == pytest.approx(1100.0) and r["grid"] == "fine"
    r = client.get("/api/depth", params={"lat": 40, "lon": 1}).json()
    assert r == {"depth": None, "grid": None}
    r = client.post("/api/depths", json=[{"lat": 1, "lon": 1}, {"lat": 40, "lon": 1}]).json()
    assert r[0]["grid"] == "fine" and r[1]["depth"] is None


def test_profile_and_snap(client):
    r = client.get(
        "/api/profile", params={"lat1": 0, "lon1": 0, "lat2": 2, "lon2": 0, "n": 3}
    ).json()
    assert len(r) == 3 and r[1]["depth"] == pytest.approx(1100.0) and r[1]["grid"] == "fine"
    r = client.get("/api/snap", params={"lat": 2, "lon": 0, "depth_m": 1250, "radius_nm": 60})
    assert r.status_code == 200 and r.json()["lat"] == pytest.approx(2.5, abs=0.05)
    r = client.get("/api/snap", params={"lat": 2, "lon": 0, "depth_m": 9000, "radius_nm": 10})
    assert r.status_code == 404


def test_isobath_geojson(client):
    r = client.get(
        "/api/isobath", params={"depth_m": 1250, "west": -1, "east": 1, "south": 1, "north": 3}
    ).json()
    assert r["type"] == "Feature" and r["geometry"]["type"] == "MultiLineString"
    lats = [lat for line in r["geometry"]["coordinates"] for _, lat in line]
    assert lats and all(abs(v - 2.5) < 1e-6 for v in lats)
    r = client.get(
        "/api/isobath", params={"depth_m": 9000, "west": -1, "east": 1, "south": 1, "north": 3}
    ).json()
    assert r["geometry"]["coordinates"] == []


def test_watch_current_yields_on_change(cruise_dir):
    from modcruise.web.events import watch_current

    async def run():
        gen = watch_current(cruise_dir / "plan", interval=0.01)
        first = await anext(gen)
        (cruise_dir / "plan" / "current").write_text("v0009\n")
        second = await anext(gen)
        return first, second

    first, second = asyncio.run(run())
    assert first["current_version"] == 2 and second["current_version"] == 9


def test_index_page_and_static(client):
    assert client.get("/").status_code == 200
    assert "modcruise" in client.get("/").text
    assert client.get("/static/map.js").status_code == 200


def test_cli_serve_runs_uvicorn_with_host_and_port(cruise_dir, monkeypatch):
    import uvicorn

    from modcruise import cli

    calls = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.update(kw, app=app))
    assert cli.main(["serve", str(cruise_dir), "--port", "8123"]) == 0
    assert calls["host"] == "127.0.0.1" and calls["port"] == 8123
    assert calls["app"].state.cruise.config.cruise_id == "TS01"


def test_ship_mode_without_feed_runs_with_no_feed(tmp_path):
    from fastapi.testclient import TestClient

    from modcruise import models as m
    from modcruise.cruise import Cruise
    from modcruise.web.app import create_app

    Cruise.init(tmp_path / "s", m.CruiseConfig(name="n", ship="s", cruise_id="c", mode="ship"))
    r = TestClient(create_app(tmp_path / "s")).get("/api/live").json()
    assert r["feed"] is None and r["record"] is None


def _row(kind, lat0, lon0, lat1, lon1, arrive, depart):
    from modcruise.models import Position
    from modcruise.schedule import ScheduleRow

    return ScheduleRow(
        item_id=kind,
        name=kind,
        kind=kind,
        arrive_position=Position(lat=lat0, lon=lon0),
        depart_position=Position(lat=lat1, lon=lon1),
        distance_nm=0.0,
        steam_hours=0.0,
        arrive=arrive,
        work_hours=0.0,
        depart=depart,
        frozen=False,
    )


def test_position_moves_along_transit_and_tow():
    from datetime import UTC, datetime, timedelta

    from modcruise.schedule import Schedule
    from modcruise.web.compute import _position_at

    t0 = datetime(2027, 3, 1, tzinfo=UTC)
    h = timedelta(hours=1)
    rows = [
        _row("port", 0, 0, 0, 0, t0, t0),
        _row("tow", 0, 10, 0, 20, t0 + 10 * h, t0 + 20 * h),
        _row("port", 0, 30, 0, 30, t0 + 30 * h, t0 + 30 * h),
    ]
    s = Schedule(rows=rows, end=t0 + 30 * h, allowed_end=None, margin_hours=None)
    assert _position_at(s, t0 - h) == (0.0, 0.0)
    assert _position_at(s, t0 + 5 * h)[1] == pytest.approx(5.0)
    assert _position_at(s, t0 + 15 * h)[1] == pytest.approx(15.0)
    assert _position_at(s, t0 + 25 * h)[1] == pytest.approx(25.0)
    assert _position_at(s, t0 + 40 * h)[1] == pytest.approx(30.0)


def test_position_holds_still_through_free_time():
    from datetime import UTC, datetime, timedelta

    from modcruise.schedule import Schedule
    from modcruise.web.compute import _position_at

    t0 = datetime(2027, 3, 1, tzinfo=UTC)
    h = timedelta(hours=1)
    # a tow from lon 0 to 10 over 10 h, then 10 h free at its end before a 10 h leg
    tow = _row("tow", 0, 0, 0, 10, t0, t0 + 20 * h)
    tow.idle_hours = 10.0
    end = _row("port", 0, 20, 0, 20, t0 + 30 * h, t0 + 30 * h)
    rows = [_row("port", 0, 0, 0, 0, t0, t0), tow, end]
    s = Schedule(rows=rows, end=t0 + 30 * h, allowed_end=None, margin_hours=None)
    assert _position_at(s, t0 + 5 * h)[1] == pytest.approx(5.0)
    assert _position_at(s, t0 + 15 * h)[1] == pytest.approx(10.0)
    assert _position_at(s, t0 + 25 * h)[1] == pytest.approx(15.0)


def test_position_skips_rows_with_times_out_of_order():
    from datetime import UTC, datetime, timedelta

    from modcruise.schedule import Schedule
    from modcruise.web.compute import _position_at

    t0 = datetime(2027, 3, 1, tzinfo=UTC)
    h = timedelta(hours=1)
    rows = [
        _row("port", 0, 0, 0, 0, t0, t0),
        # an actual arrival typed a day early
        _row("station", 0, 10, 0, 10, t0 - 24 * h, t0 + 12 * h),
        _row("port", 0, 20, 0, 20, t0 + 22 * h, t0 + 22 * h),
    ]
    s = Schedule(rows=rows, end=t0 + 22 * h, allowed_end=None, margin_hours=None)
    assert _position_at(s, t0 + 6 * h)[1] == pytest.approx(10.0)
    assert _position_at(s, t0 + 17 * h)[1] == pytest.approx(15.0)
