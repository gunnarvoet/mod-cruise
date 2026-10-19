import shutil
import time
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from modcruise.feed import PositionRecord
from modcruise.track import read_all
from modcruise.web.app import create_app


def rec(t, lat, lon, sog):
    return PositionRecord(t, lat, lon, sog, None, None, None, "test")


def test_on_record_logs_at_interval_and_ignores_stale_duplicates(fake_live, ship_cruise_dir):
    t = datetime(2027, 3, 1, 10, tzinfo=UTC)
    s = timedelta(seconds=1)
    fake_live.on_record(rec(t, 32.5, -16.9, 9.0), t)
    fake_live.on_record(rec(t + 5 * s, 32.51, -16.9, 9.0), t + 5 * s)  # within log interval
    fake_live.on_record(rec(t, 32.5, -16.9, 9.0), t + 6 * s)  # duplicate time: ignored
    fake_live.on_record(rec(t + 12 * s, 32.52, -16.9, 9.0), t + 12 * s)
    rows = read_all(ship_cruise_dir / "track")
    assert [r.time for r in rows] == [t, t + 12 * s]
    assert fake_live.record.time == t + 12 * s and fake_live.received_at == t + 12 * s


def test_age_and_stale_follow_record_time_not_arrival(fake_live):
    t = datetime(2027, 3, 1, 10, tzinfo=UTC)
    assert fake_live.age_s() is None and fake_live.stale() is False
    fake_live.clock.set_now(t + timedelta(seconds=90))
    fake_live.on_record(
        rec(t, 32.5, -16.9, 9.0), t + timedelta(seconds=90)
    )  # arrived now, 90 s old
    assert fake_live.age_s() == 90 and fake_live.stale() is True
    fake_live.on_record(rec(t + timedelta(seconds=85), 32.5, -16.9, 9.0), t + timedelta(seconds=90))
    assert fake_live.stale() is False
    snap = fake_live.snapshot()
    assert snap["record"]["lat"] == 32.5 and snap["age_s"] == 5 and snap["stale"] is False
    assert snap["now"] == "2027-03-01T10:01:30Z" and snap["feed"]["kind"] == "replay"
    assert snap["feed"]["label"].startswith("replay dy202-day3.csv x3600")
    assert snap["current_version"] == 2 and snap["projection"]["error"] is None


def _login(ship_client, ship_cruise_dir):
    from modcruise.auth import Users

    Users(ship_cruise_dir / "users.toml").add("t", "pw")
    ship_client.post("/login", data={"name": "t", "password": "pw"}, follow_redirects=False)


def test_snapshot_without_port_has_error_not_500(ship_client, ship_cruise_dir, plan_json):
    _login(ship_client, ship_cruise_dir)
    plan_json["items"] = plan_json["items"][1:]
    assert (
        ship_client.post("/api/plan/save", json={"plan": plan_json, "message": "m"}).status_code
        == 200
    )
    r = ship_client.get("/api/live")
    assert r.status_code == 200 and "port" in r.json()["projection"]["error"]
    assert r.json()["current_version"] == 3


def test_solo_live_snapshot(client):
    r = client.get("/api/live").json()
    assert r["record"] is None and r["feed"] is None and r["stale"] is False
    assert r["projection"]["error"] is None and len(r["projection"]["rows"]) == 4
    assert r["now"].endswith("Z") and r["age_s"] is None


def test_track_route(ship_client, ship_cruise_dir, datadir):
    shutil.copy(datadir / "dy202-day3.csv", ship_cruise_dir / "track" / "2025-10-26.csv")
    fc = ship_client.get("/api/track").json()
    assert fc["properties"]["count"] == 2880
    tail = ship_client.get("/api/track", params={"since": "2025-10-26T23:00:00Z"}).json()
    assert tail["properties"]["count"] < 130
    assert ship_client.get("/api/track", params={"since": "garbage"}).status_code == 422


def test_events_carry_position_and_projection(fake_live):
    q = fake_live.subscribe()
    t = datetime(2027, 3, 1, 10, tzinfo=UTC)
    fake_live.on_record(rec(t, 32.5, -16.9, 9.0), t)
    events = [q.get_nowait() for _ in range(q.qsize())]
    kinds = [e["event"] for e in events]
    assert "position" in kinds and "projection" in kinds
    pos = next(e for e in events if e["event"] == "position")["data"]
    assert set(pos) == {"record", "received_at", "age_s", "stale", "now"}
    proj = next(e for e in events if e["event"] == "projection")["data"]
    assert (
        set(proj) == {"now", "current_version", "summary"} and proj["summary"]["target_id"] == "s1"
    )
    fake_live.unsubscribe(q)
    fake_live.on_record(rec(t + timedelta(seconds=30), 32.5, -16.9, 9.0), t + timedelta(seconds=30))
    assert q.qsize() == 0


def test_first_record_recomputes_even_without_cursor_change(fake_live):
    # the startup projection ran before any fix; the first fix must refresh it
    q = fake_live.subscribe()
    t = datetime(2027, 3, 1, 7, tzinfo=UTC)  # before the port departure: no cursor change
    fake_live.clock.set_now(t)
    fake_live.on_record(rec(t, 0.0, 0.0, 0.0), t)
    kinds = [q.get_nowait()["event"] for _ in range(q.qsize())]
    assert kinds.count("projection") == 1
    fake_live.on_record(rec(t + timedelta(seconds=15), 0.0, 0.0, 0.0), t + timedelta(seconds=15))
    kinds = [q.get_nowait()["event"] for _ in range(q.qsize())]
    assert kinds == ["position"]


def test_plan_change_rebuilds_cursor_from_log(fake_live, ship_client, ship_cruise_dir, plan_json):
    _login(ship_client, ship_cruise_dir)
    t = datetime(2027, 3, 1, 10, tzinfo=UTC)
    for k in range(0, 7):
        tk = t + timedelta(minutes=k)
        fake_live.on_record(rec(tk, 1.0, 1.0, 0.2), tk)
    assert fake_live.cursor.state(fake_live.plan) == "on_station"
    plan_json["items"][1]["actual"] = {"arrived": "2027-03-01T09:50:00Z", "departed": None}
    ship_client.post("/api/plan/save", json={"plan": plan_json, "message": "arrived"})
    fake_live.on_plan_changed()
    assert fake_live.plan_version == 3
    assert fake_live.projection["state"] == "arrived"
    assert fake_live.projection["rows"][1]["arrive"] == "2027-03-01T09:50:00Z"


def test_root_by_mode(client, ship_client):
    assert b"modcruise editor" in client.get("/").content
    assert client.get("/edit").status_code == 200
    assert client.get("/ship").status_code in (200, 404)  # ship.html arrives in Task 9
    assert ship_client.get("/edit").status_code == 200  # no accounts until Task 7


def test_replay_lifespan_starts_feed(ship_cruise_dir):
    with TestClient(create_app(ship_cruise_dir)) as c:
        r = None
        for _ in range(40):
            r = c.get("/api/live").json()
            if r["record"] is not None:
                break
            time.sleep(0.05)
        assert r["record"] is not None and r["feed"]["kind"] == "replay"
        assert r["now"].startswith("2025-10-26")  # replay clock
        assert r["record"]["time"] >= "2025-10-26T09:00:00Z"
    assert read_all(ship_cruise_dir / "track")  # the replay was logged
