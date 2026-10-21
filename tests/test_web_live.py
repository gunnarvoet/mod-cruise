import shutil
import time
from datetime import UTC, datetime, timedelta

import pytest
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
    assert set(pos) == {"record", "received_at", "age_s", "stale", "now", "feed_error"}
    proj = next(e for e in events if e["event"] == "projection")["data"]
    assert (
        set(proj) == {"now", "current_version", "summary"} and proj["summary"]["target_id"] == "s1"
    )
    fake_live.unsubscribe(q)
    fake_live.on_record(rec(t + timedelta(seconds=30), 32.5, -16.9, 9.0), t + timedelta(seconds=30))
    assert q.qsize() == 0


def test_first_record_already_stale_warns_about_the_clock(fake_live, capsys):
    t = datetime(2027, 3, 1, 10, tzinfo=UTC)
    fake_live.clock.set_now(t + timedelta(minutes=5))
    fake_live.on_record(rec(t, 0.0, 0.0, 0.0), t + timedelta(minutes=5))
    err = capsys.readouterr().err
    assert "300 s old" in err and "clock" in err
    fake_live.on_record(rec(t + timedelta(seconds=1), 0.0, 0.0, 0.0), t + timedelta(minutes=5))
    assert "old" not in capsys.readouterr().err  # once, on the first record only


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
    assert client.get("/ship").status_code == 200
    assert ship_client.get("/edit", follow_redirects=False).status_code == 303  # login required


async def test_feed_failure_is_reported_and_retried_while_the_timer_runs(ship_cruise_dir):
    import asyncio

    from modcruise.cruise import Cruise
    from modcruise.web.live_state import FakeClock, LiveState

    cruise = Cruise.open(ship_cruise_dir)
    attempts = []

    def factory():
        attempts.append(1)
        raise OSError("[Errno 98] address already in use")

    cfg = cruise.config.projection.model_copy(update={"interval_s": 0.02})
    live = LiveState(
        cruise,
        cfg,
        cruise.config.feed,
        FakeClock(datetime(2027, 3, 1, 10, tzinfo=UTC)),
        factory,
        retry_s=0.01,
    )
    q = live.subscribe()
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(live.run(), 0.15)
    assert len(attempts) >= 3
    assert "address already in use" in live.feed_error
    snap = live.snapshot()
    assert snap["feed"]["error"] == live.feed_error and snap["record"] is None
    kinds = [q.get_nowait()["event"] for _ in range(q.qsize())]
    assert "projection" in kinds  # the recompute timer survived the feed failure
    assert "position" in kinds  # the error reached the pages


async def test_feed_error_clears_on_the_first_record(ship_cruise_dir):
    import asyncio

    from modcruise.cruise import Cruise
    from modcruise.web.live_state import FakeClock, LiveState

    cruise = Cruise.open(ship_cruise_dir)
    calls = []

    async def good():
        yield rec(datetime(2027, 3, 1, 10, tzinfo=UTC), 0.1, 0.1, 9.0)
        await asyncio.sleep(10)

    def factory():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("underway not importable")
        return good()

    live = LiveState(
        cruise,
        cruise.config.projection,
        cruise.config.feed,
        FakeClock(datetime(2027, 3, 1, 10, tzinfo=UTC)),
        factory,
        retry_s=0.01,
    )
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(live.run(), 0.2)
    assert live.record is not None and live.feed_error is None


async def test_version_watcher_in_live_state_rebuilds_once(ship_cruise_dir, plan_json):
    import asyncio

    from modcruise.cruise import Cruise
    from modcruise.models import Plan
    from modcruise.web.live_state import FakeClock, LiveState

    cruise = Cruise.open(ship_cruise_dir)
    live = LiveState(
        cruise,
        cruise.config.projection,
        cruise.config.feed,
        FakeClock(datetime(2027, 3, 1, 10, tzinfo=UTC)),
        None,
    )
    q1, q2 = live.subscribe(), live.subscribe()
    task = asyncio.create_task(live.watch_versions(interval=0.01))
    await asyncio.sleep(0.03)  # let the watcher take its first reading
    cruise.save(Plan.model_validate(plan_json), author="other", message="from a notebook")
    ev = await asyncio.wait_for(q1.get(), 2)
    assert ev["event"] == "version" and ev["data"]["current_version"] == 3
    proj = await asyncio.wait_for(q1.get(), 2)
    assert proj["event"] == "projection" and proj["data"]["current_version"] == 3
    await asyncio.sleep(0.05)
    assert q2.qsize() == 2  # one version and one projection event per subscriber, no more
    task.cancel()


def test_rebuild_window_spans_midnight(fake_live, ship_cruise_dir):
    # on station since 22:00 the day before; a save at 00:30 must not infer an arrival at 00:00
    day1 = datetime(2027, 3, 1, tzinfo=UTC)
    fake_live.clock.set_now(day1 + timedelta(hours=9))
    fake_live.on_record(rec(day1 + timedelta(hours=9), 0.1, 0.1, 9.0), day1 + timedelta(hours=9))
    for k in range(0, 150, 10):
        t = day1 + timedelta(hours=22, minutes=k)
        fake_live.clock.set_now(t)
        fake_live.on_record(rec(t, 1.0, 1.0, 0.2), t)
    assert fake_live.cursor.inferred["s1"].arrived == day1 + timedelta(hours=22)
    fake_live.clock.set_now(day1 + timedelta(hours=24, minutes=30))
    fake_live.on_plan_changed()
    assert fake_live.cursor.inferred["s1"].arrived == day1 + timedelta(hours=22)
    assert fake_live.cursor.inferred["p0"].departed == day1 + timedelta(hours=9)


def test_corrupt_track_line_does_not_stop_startup(ship_cruise_dir):
    from fastapi.testclient import TestClient

    (ship_cruise_dir / "track" / "2025-10-26.csv").write_text(
        "time,lat,lon,sog_kn,cog,heading,depth_m,source\n2025-10-26T23:5"
    )
    assert TestClient(create_app(ship_cruise_dir)).get("/api/live").status_code == 200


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


async def test_version_watcher_survives_a_bad_current_file(ship_cruise_dir, plan_json):
    import asyncio

    from modcruise.cruise import Cruise
    from modcruise.models import Plan
    from modcruise.web.live_state import FakeClock, LiveState

    cruise = Cruise.open(ship_cruise_dir)
    live = LiveState(
        cruise,
        cruise.config.projection,
        cruise.config.feed,
        FakeClock(datetime(2027, 3, 1, 10, tzinfo=UTC)),
        None,
    )
    q = live.subscribe()
    task = asyncio.create_task(live.watch_versions(interval=0.01))
    await asyncio.sleep(0.03)
    current = ship_cruise_dir / "plan" / "current"
    current.write_text("vX\n")  # a hand edit or a partial write by another process
    await asyncio.sleep(0.05)
    assert not task.done()
    assert q.qsize() == 0  # garbage is not a version change
    current.write_text("v0002")  # no trailing newline, same version as before
    await asyncio.sleep(0.03)
    assert q.qsize() == 0
    cruise.save(Plan.model_validate(plan_json), author="other", message="after repair")
    ev = await asyncio.wait_for(q.get(), 2)
    assert ev["event"] == "version" and ev["data"]["current_version"] == 3
    task.cancel()


def test_log_write_failure_keeps_the_cursor_moving(fake_live, monkeypatch):
    def boom(track_dir, rec):
        raise OSError("[Errno 28] No space left on device")

    monkeypatch.setattr("modcruise.web.live_state.append_record", boom)
    q = fake_live.subscribe()
    t = datetime(2027, 3, 1, 10, tzinfo=UTC)
    r = rec(t, 0.1, 0.1, 9.0)
    fake_live.on_record(r, t)
    assert fake_live.record is r
    assert "No space left" in fake_live.feed_error
    kinds = [q.get_nowait()["event"] for _ in range(q.qsize())]
    assert "position" in kinds
    assert fake_live.snapshot()["feed"]["error"] == fake_live.feed_error
    assert fake_live._last_logged is None  # the write is retried on the next fix
    fake_live.on_record(rec(t + timedelta(seconds=20), 0.2, 0.2, 9.0), t)
    assert "No space left" in fake_live.feed_error
    monkeypatch.undo()
    fake_live.on_record(rec(t + timedelta(seconds=40), 0.3, 0.3, 9.0), t)
    assert fake_live.feed_error is None and fake_live._last_logged is not None


def test_log_write_failure_is_logged_once_per_message(fake_live, monkeypatch, caplog):
    def boom(track_dir, rec):
        raise OSError("[Errno 28] No space left on device")

    monkeypatch.setattr("modcruise.web.live_state.append_record", boom)
    t = datetime(2027, 3, 1, 10, tzinfo=UTC)
    with caplog.at_level("ERROR", logger="modcruise.live"):
        for k in range(5):
            fake_live.on_record(rec(t + timedelta(seconds=20 * k), 0.1 * k, 0.1, 9.0), t)
    assert sum("position log not written" in r.message for r in caplog.records) == 1


def test_subscriber_queue_is_bounded_and_keeps_non_position_events(fake_live):
    q = fake_live.subscribe()
    fake_live._publish("version", {"current_version": 1})
    for k in range(400):
        fake_live._publish("position", {"k": k})
    assert q.qsize() == 256
    kinds = [q.get_nowait()["event"] for _ in range(q.qsize())]
    assert kinds[0] == "version" and kinds.count("position") == 255


async def test_non_loop_replay_ends_the_consumer(ship_cruise_dir, capsys):
    import asyncio

    from modcruise.cruise import Cruise
    from modcruise.web.live_state import FakeClock, LiveState

    cruise = Cruise.open(ship_cruise_dir)

    async def empty():
        if False:
            yield None

    live = LiveState(
        cruise,
        cruise.config.projection,
        cruise.config.feed,
        FakeClock(datetime(2027, 3, 1, 10, tzinfo=UTC)),
        empty,
        retry_s=0.01,
    )
    assert cruise.config.feed.kind == "replay" and not cruise.config.feed.loop
    await asyncio.wait_for(live._consume(), 1)  # returns instead of retrying forever
    assert live.feed_error == "replay ended"
    assert "warning: position feed: replay ended" in capsys.readouterr().out


async def test_version_watcher_skips_the_rebuild_the_save_route_already_did(
    ship_cruise_dir, plan_json
):
    import asyncio

    from modcruise.cruise import Cruise
    from modcruise.models import Plan
    from modcruise.web.live_state import FakeClock, LiveState

    cruise = Cruise.open(ship_cruise_dir)
    live = LiveState(
        cruise,
        cruise.config.projection,
        cruise.config.feed,
        FakeClock(datetime(2027, 3, 1, 10, tzinfo=UTC)),
        None,
    )
    q = live.subscribe()
    task = asyncio.create_task(live.watch_versions(interval=0.01))
    await asyncio.sleep(0.03)
    cruise.save(Plan.model_validate(plan_json), author="route", message="m")
    live.on_plan_changed()  # what /api/plan/save does before the watcher ticks
    await asyncio.sleep(0.05)
    kinds = [q.get_nowait()["event"] for _ in range(q.qsize())]
    assert kinds == ["projection", "version"]  # one rebuild, not two
    task.cancel()


def test_rebuild_keeps_an_early_sailing(fake_live, ship_cruise_dir):
    # the plan departs p0 at 08:00; the ship is at the dock at 06:00 and sails at 07:00
    day = datetime(2027, 3, 1, tzinfo=UTC)
    for k in range(0, 60, 10):
        t = day + timedelta(hours=6, minutes=k)
        fake_live.clock.set_now(t)
        fake_live.on_record(rec(t, 0.001, 0.001, 0.0), t)  # at the dock, slow: no departure
    assert "p0" not in fake_live.cursor.inferred
    sailed = day + timedelta(hours=7)
    for k in range(0, 60, 10):
        t = sailed + timedelta(minutes=k)
        fake_live.clock.set_now(t)
        fake_live.on_record(rec(t, 0.2 + k / 600, 0.2, 9.0), t)  # clear of the port, under way
    assert fake_live.cursor.inferred["p0"].departed == sailed
    fake_live.clock.set_now(day + timedelta(hours=8, minutes=30))
    fake_live.on_plan_changed()  # a save after the planned departure
    assert fake_live.cursor.inferred["p0"].departed == sailed
    assert fake_live.rebuild_since(fake_live.plan) == day + timedelta(hours=8) - timedelta(hours=24)


def test_position_throttle_never_drops_a_feed_error():
    from modcruise.web.live_state import send_position

    # a burst of fixes: the first goes, the next within a second is held back
    assert send_position({"record": {}, "feed_error": None}, last_sent=None, now=10.0) is True
    assert send_position({"record": {}, "feed_error": None}, last_sent=10.0, now=10.3) is False
    assert send_position({"record": {}, "feed_error": None}, last_sent=10.0, now=11.0) is True
    # the event that reports the feed failure is the last of the burst: it always goes
    ended = {"record": {}, "feed_error": "replay ended"}
    assert send_position(ended, last_sent=10.0, now=10.3) is True


def test_arrival_into_the_first_port_is_not_a_departure(fake_live, ship_cruise_dir):
    # the plan departs p0 at 08:00 on Mar 1; the ship steams into port the day before,
    # lies alongside overnight, and a save at 02:00 must not read the arrival as a sailing
    day = datetime(2027, 3, 1, tzinfo=UTC)
    arrive = day - timedelta(hours=14)  # Feb 28 10:00
    for k in range(0, 60, 10):
        t = arrive + timedelta(minutes=k)
        fake_live.clock.set_now(t)
        fake_live.on_record(rec(t, 0.3 - k / 200, 0.0, 10.0), t)  # coming in from 18 nm
    assert fake_live.cursor.inferred["p0"].departed == arrive  # the live path reads a sailing
    for k in range(0, 600, 30):
        t = arrive + timedelta(hours=1, minutes=k)
        fake_live.clock.set_now(t)
        fake_live.on_record(rec(t, 0.001, 0.001, 0.0), t)  # alongside, slow
    assert "p0" not in fake_live.cursor.inferred  # alongside again: not departed
    assert fake_live.cursor.target_id == "p0"
    fake_live.clock.set_now(day + timedelta(hours=2))
    fake_live.on_plan_changed()  # a save overnight
    assert "p0" not in fake_live.cursor.inferred
    assert fake_live.cursor.target_id == "p0"
    sailed = day + timedelta(hours=7)
    for k in range(0, 30, 10):
        t = sailed + timedelta(minutes=k)
        fake_live.clock.set_now(t)
        fake_live.on_record(rec(t, 0.2 + k / 600, 0.2, 9.0), t)
    assert fake_live.cursor.inferred["p0"].departed == sailed


async def test_loop_replay_retries_after_an_exception_and_after_the_end(ship_cruise_dir):
    import asyncio

    from modcruise.cruise import Cruise
    from modcruise.web.live_state import FakeClock, LiveState

    cruise = Cruise.open(ship_cruise_dir)
    feed_cfg = cruise.config.feed.model_copy(update={"loop": True})
    attempts = []
    third = asyncio.Event()

    async def one_then_done():
        yield rec(datetime(2027, 3, 1, 10, tzinfo=UTC), 32.5, -16.9, 9.0)

    def factory():
        attempts.append(1)
        if len(attempts) >= 3:
            third.set()
        if len(attempts) == 1:
            raise OSError("file vanished")
        return one_then_done()

    live = LiveState(
        cruise,
        cruise.config.projection,
        feed_cfg,
        FakeClock(datetime(2027, 3, 1, 10, tzinfo=UTC)),
        factory,
        retry_s=0.01,
    )
    task = asyncio.ensure_future(live._consume())  # never returns: a loop replay restarts
    await asyncio.wait_for(third.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(attempts) >= 3
    assert live.feed_error == "feed ended"
    assert live.record is not None and live.record.lat == 32.5
