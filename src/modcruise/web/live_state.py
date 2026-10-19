"""Live state of the server: the latest fix, the position log, the cursor, the projection.

One `LiveState` per application. It consumes the feed, appends to ``track/``,
drives the detection `Cursor`, recomputes the projection, and fans out events
to subscribers. Tests drive it with a fake feed and a `FakeClock`.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from modcruise.cruise import Cruise
from modcruise.feed import PositionRecord, iso_z
from modcruise.live import Cursor, project
from modcruise.models import FeedConfig, Plan, ProjectionConfig
from modcruise.track import append_record, read_all

log = logging.getLogger("modcruise.live")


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


class LiveState:
    """Latest position, log, cursor, projection, and event fan-out for one cruise."""

    def __init__(
        self,
        cruise: Cruise,
        config: ProjectionConfig,
        feed_config: FeedConfig | None,
        clock: Clock,
        feed: AsyncIterator[PositionRecord] | None,
    ) -> None:
        self.cruise = cruise
        self.config = config
        self.feed_config = feed_config
        self.clock = clock
        self.feed = feed
        self.record: PositionRecord | None = None
        self.received_at: datetime | None = None
        self.cursor = Cursor(config)
        self.plan: Plan | None = None
        self.plan_version: int | None = None
        self.projection: dict = {}
        self._last_logged: datetime | None = None
        self._subscribers: list[asyncio.Queue] = []
        self.on_plan_changed()

    @property
    def track_dir(self) -> Path:
        return self.cruise.path / "track"

    # events ---------------------------------------------------------------

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    def _publish(self, event: str, data: dict) -> None:
        for q in self._subscribers:
            q.put_nowait({"event": event, "data": data})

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
        }

    def snapshot(self) -> dict:
        """The ``/api/live`` body."""
        kind = None if self.feed_config is None else self.feed_config.kind
        return {
            **self.position_payload(),
            "feed": None if kind is None else {"kind": kind, "label": feed_label(self.feed_config)},
            "projection": self.projection,
            "current_version": self.plan_version,
        }

    def on_record(self, rec: PositionRecord, received_at: datetime) -> None:
        """Take one fix: log it, move the cursor, recompute when the cursor changed, publish."""
        if self.record is not None and rec.time <= self.record.time:
            return
        first = self.record is None  # the startup projection ran without a fix
        self.record, self.received_at = rec, received_at
        if isinstance(self.clock, ReplayClock):
            self.clock.set(rec.time, received_at)
        interval = 10.0 if self.feed_config is None else self.feed_config.log_interval_s
        if self._last_logged is None or (rec.time - self._last_logged).total_seconds() >= interval:
            append_record(self.track_dir, rec)
            self._last_logged = rec.time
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
                self.cruise.config.utc_offset_hours,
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

    def on_plan_changed(self) -> None:
        """Reload the plan, rebuild the cursor from today's log, recompute."""
        try:
            self.plan = self.cruise.plan
        except FileNotFoundError:
            self.plan = None
        self.plan_version = self.cruise._current_version()
        if self.plan is not None:
            day_start = self.clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
            self.cursor.rebuild(self.plan, read_all(self.track_dir, since=day_start))
        self.recompute()

    # tasks ----------------------------------------------------------------

    async def _consume(self) -> None:
        assert self.feed is not None
        async for rec in self.feed:
            try:
                self.on_record(rec, datetime.now(UTC))
            except Exception:  # one bad record must not stop the feed
                log.exception("record %s not applied", rec)

    async def _timer(self) -> None:
        while True:
            await asyncio.sleep(self.config.interval_s)
            self.recompute()

    async def run(self) -> None:
        """Consume the feed and recompute on a timer until cancelled."""
        tasks = [asyncio.create_task(self._timer())]
        if self.feed is not None:
            tasks.append(asyncio.create_task(self._consume()))
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                t.cancel()
