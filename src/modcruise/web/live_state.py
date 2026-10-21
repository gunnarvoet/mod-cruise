"""Live state of the server: the latest fix, the position log, the cursor, the projection.

One `LiveState` per application. It consumes the feed, appends to ``track/``,
drives the detection `Cursor`, recomputes the projection, watches the plan
version on disk, and fans out events to subscribers. Everything here runs on
the event loop; the writing routes are ``async`` for the same reason. Tests
drive it with a fake feed factory and a `FakeClock`.
"""

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from modcruise.cruise import Cruise
from modcruise.feed import PositionRecord, iso_z
from modcruise.live import Cursor, project
from modcruise.models import FeedConfig, Plan, Port, ProjectionConfig
from modcruise.track import append_record, read_all
from modcruise.web.events import watch_current

log = logging.getLogger("modcruise.live")

REBUILD_FALLBACK_HOURS = 48
"""How far back the cursor rebuild reads the log when the plan gives no later anchor."""
EARLY_SAILING_HOURS = 24
"""How far before the first port's planned departure the cursor rebuild reads the log."""
QUEUE_SIZE = 256
"""Events a slow subscriber may fall behind by before its oldest position events are dropped."""


class Clock(Protocol):
    def now(self) -> datetime: ...


class WallClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class ReplayClock:
    """Runs in the replayed cruise's time: the last record's time plus the wall seconds since."""

    def __init__(self) -> None:
        self._record_time: datetime | None = None
        self._received: datetime | None = None

    def set(self, record_time: datetime, received_wall: datetime) -> None:
        self._record_time, self._received = record_time, received_wall

    def now(self) -> datetime:
        if self._record_time is None:
            return datetime.now(UTC)
        return self._record_time + (datetime.now(UTC) - self._received)


class FakeClock:
    def __init__(self, t: datetime) -> None:
        self._t = t

    def now(self) -> datetime:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += timedelta(seconds=seconds)

    def set_now(self, t: datetime) -> None:
        self._t = t


def feed_label(cfg: FeedConfig | None) -> str | None:
    if cfg is None:
        return None
    if cfg.kind == "udp":
        return f"udp {cfg.host}:{cfg.port}"
    if cfg.kind == "replay":
        return f"replay {Path(cfg.path).name} x{cfg.speed:g}"
    return f"underway {cfg.ship} {cfg.source}"


FeedFactory = Callable[[], AsyncIterator[PositionRecord]]


POSITION_SEND_INTERVAL_S = 1.0


def send_position(data: dict, last_sent: float | None, now: float) -> bool:
    """Whether the events route sends this position event to a client.

    Fixes are sent at most once per `POSITION_SEND_INTERVAL_S`; a fix within that
    interval of the last one sent is dropped, the next one shows the ship moved. The
    event that reports a feed failure is the last of its burst and would be dropped
    with it, so the page kept reading "last fix 7 min ago" with no cause. It is sent
    whatever the clock says.
    """
    if data.get("feed_error"):
        return True
    return last_sent is None or now - last_sent >= POSITION_SEND_INTERVAL_S


def _drop_oldest(q: asyncio.Queue) -> None:
    """Make room in a full queue: the oldest position event goes, else the oldest event.

    Positions supersede each other, so a slow client loses stale fixes and keeps
    every version and layers event. Reaches into the queue's deque, which asyncio
    does not expose otherwise.
    """
    items = q._queue  # type: ignore[attr-defined]
    for k, item in enumerate(items):
        if item["event"] == "position":
            del items[k]
            return
    items.popleft()


class LiveState:
    """Latest position, log, cursor, projection, and event fan-out for one cruise.

    Parameters
    ----------
    feed_factory : callable, optional
        Builds the feed iterator. Called again after a failure, so a wrong port or an
        unmounted share at start is retried every ``retry_s`` seconds instead of ending
        the feed for the life of the server.
    """

    def __init__(
        self,
        cruise: Cruise,
        config: ProjectionConfig,
        feed_config: FeedConfig | None,
        clock: Clock,
        feed_factory: FeedFactory | None,
        retry_s: float = 30.0,
    ) -> None:
        self.cruise = cruise
        self.config = config
        self.feed_config = feed_config
        self.clock = clock
        self.feed_factory = feed_factory
        self.retry_s = retry_s
        self.feed_error: str | None = None
        self.record: PositionRecord | None = None
        self.received_at: datetime | None = None
        self.cursor = Cursor(config)
        self.plan: Plan | None = None
        self.plan_version: int | None = None
        self.projection: dict = {}
        self._last_logged: datetime | None = None
        self._log_error: str | None = None  # the last log-write failure, logged once
        self._subscribers: list[asyncio.Queue] = []
        self.on_plan_changed()

    @property
    def track_dir(self) -> Path:
        return self.cruise.path / "track"

    # events ---------------------------------------------------------------

    def subscribe(self) -> asyncio.Queue:
        # Never join() these queues: _drop_oldest removes items without task_done, so the
        # queue's unfinished-task count drifts and a join would wait forever.
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    def _publish(self, event: str, data: dict) -> None:
        for q in self._subscribers:
            if q.full():
                _drop_oldest(q)
            q.put_nowait({"event": event, "data": data})

    def publish(self, event: str, data: dict) -> None:
        """Send an event to every subscriber. Call it on the event loop thread only."""
        self._publish(event, data)

    # state ----------------------------------------------------------------

    def age_s(self) -> float | None:
        if self.record is None:
            return None
        return (self.clock.now() - self.record.time).total_seconds()

    def stale(self) -> bool:
        age = self.age_s()
        if age is None or self.feed_config is None:
            return False
        return age > self.feed_config.stale_after_s

    def position_payload(self) -> dict:
        return {
            "record": None if self.record is None else self.record.to_dict(),
            "received_at": None if self.received_at is None else iso_z(self.received_at),
            "age_s": self.age_s(),
            "stale": self.stale(),
            "now": iso_z(self.clock.now()),
            "feed_error": self.feed_error,
        }

    def snapshot(self) -> dict:
        """The ``/api/live`` body."""
        kind = None if self.feed_config is None else self.feed_config.kind
        feed = None
        if kind is not None:
            feed = {"kind": kind, "label": feed_label(self.feed_config), "error": self.feed_error}
        return {
            **self.position_payload(),
            "feed": feed,
            "projection": self.projection,
            "current_version": self.plan_version,
        }

    def on_record(self, rec: PositionRecord, received_at: datetime) -> None:
        """Take one fix: log it, move the cursor, recompute when the cursor changed, publish."""
        if self.record is not None and rec.time <= self.record.time:
            return
        first = self.record is None  # the startup projection ran without a fix
        self.record, self.received_at = rec, received_at
        self.feed_error = None
        if isinstance(self.clock, ReplayClock):
            self.clock.set(rec.time, received_at)
        if first and self.feed_config is not None:
            age = (self.clock.now() - rec.time).total_seconds()
            if age > self.feed_config.stale_after_s:
                print(
                    f"warning: the first fix is {age:.0f} s old, past stale_after_s: check the "
                    "laptop clock against the feed, or the feed lags",
                    file=sys.stderr,
                    flush=True,
                )
        interval = 10.0 if self.feed_config is None else self.feed_config.log_interval_s
        if self._last_logged is None or (rec.time - self._last_logged).total_seconds() >= interval:
            try:
                append_record(self.track_dir, rec)
                self._last_logged = rec.time
                self._log_error = None
            except OSError as e:  # full disk, read-only mount: the fix still moves the cursor
                if str(e) != self._log_error:
                    log.exception("position log not written")
                    self._log_error = str(e)
                self.feed_error = f"position log not written: {e}"
        changed = self.plan is not None and self.cursor.update(self.plan, rec, self.clock.now())
        if changed or first:
            self.recompute()
        self._publish("position", self.position_payload())

    def recompute(self) -> None:
        """Project the remaining schedule and publish it."""
        if self.plan is None:
            self.projection = {"error": "no plan", "rows": []}
        else:
            self.projection = project(
                self.plan,
                self.cursor,
                self.record,
                self.clock.now(),
                self.cruise.config.allowed_end,
                self.config,
            )
        self._publish(
            "projection",
            {
                "now": iso_z(self.clock.now()),
                "current_version": self.plan_version,
                "summary": self.projection,
            },
        )

    def rebuild_since(self, plan: Plan) -> datetime:
        """Where the cursor rebuild starts reading the log.

        The latest editor-set actual time in the plan, else `EARLY_SAILING_HOURS` before
        the first port's departure, else `REBUILD_FALLBACK_HOURS` back. Never only the
        current UTC day: a save after midnight would otherwise infer every arrival at 00:00.
        The margin keeps a sailing before the planned time: a rebuild that started at the
        planned departure moved the inferred departure to the first fix after it and
        changed every delta.
        """
        times = [t for it in plan.items for t in (it.actual.arrived, it.actual.departed) if t]
        if times:
            return max(times)
        first = plan.items[0] if plan.items else None
        if isinstance(first, Port) and first.depart is not None:
            return first.depart - timedelta(hours=EARLY_SAILING_HOURS)
        return self.clock.now() - timedelta(hours=REBUILD_FALLBACK_HOURS)

    def on_plan_changed(self) -> None:
        """Reload the plan, rebuild the cursor from the log, recompute."""
        try:
            self.plan = self.cruise.plan
        except FileNotFoundError:
            self.plan = None
        self.plan_version = self.cruise._current_version()
        if self.plan is not None:
            try:
                records = read_all(self.track_dir, since=self.rebuild_since(self.plan))
            except Exception:
                log.exception("position log unreadable; cursor rebuilt from the plan alone")
                records = []
            self.cursor.rebuild(self.plan, records)
        self.recompute()

    # tasks ----------------------------------------------------------------

    async def _consume(self) -> None:
        """Run the feed, and after a failure report it and start it again."""
        assert self.feed_factory is not None
        while True:
            try:
                feed = self.feed_factory()
                async for rec in feed:
                    try:
                        self.on_record(rec, datetime.now(UTC))
                    except Exception:  # one bad record must not stop the feed
                        log.exception("record %s not applied", rec)
                message = "feed ended"
                if self._replay_done():
                    self.feed_error = "replay ended"
                    print("warning: position feed: replay ended", flush=True)
                    self._publish("position", self.position_payload())
                    return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                message = f"{type(e).__name__}: {e}"
                log.exception("position feed failed; retrying in %g s", self.retry_s)
            self.feed_error = message
            print(f"warning: position feed: {message}; retrying in {self.retry_s:g} s", flush=True)
            self._publish("position", self.position_payload())
            await asyncio.sleep(self.retry_s)

    def _replay_done(self) -> bool:
        """A replay that does not loop has nothing more to send once its file ends."""
        cfg = self.feed_config
        return cfg is not None and cfg.kind == "replay" and not cfg.loop

    async def _timer(self) -> None:
        while True:
            await asyncio.sleep(self.config.interval_s)
            try:
                self.recompute()
            except Exception:
                log.exception("projection failed")

    async def watch_versions(self, interval: float = 1.0) -> None:
        """Publish ``version`` to every subscriber and reload the plan when it changes on disk."""
        first = True
        async for data in watch_current(self.cruise.path / "plan", interval=interval):
            if first:
                first = False
                continue
            self._publish("version", data)
            if data.get("current_version") == self.plan_version:
                continue  # the save route on this server already reloaded the plan
            try:
                self.on_plan_changed()
            except Exception:
                log.exception("plan reload failed")

    async def run(self) -> None:
        """Consume the feed, watch the plan version, and recompute on a timer until cancelled."""
        tasks = [asyncio.create_task(self._timer()), asyncio.create_task(self.watch_versions())]
        if self.feed_factory is not None:
            tasks.append(asyncio.create_task(self._consume()))
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                t.cancel()
