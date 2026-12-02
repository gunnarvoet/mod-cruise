"""Live projection of the remaining schedule from the ship position.

`Cursor` watches the position records and infers, in memory only, when the
ship left the first port, arrived at and left a station, passed a waypoint, or
completed a tow. `project` recomputes the saved plan from where the ship is and
what time it is, with the cursor's inferences applied to a copy of the plan.
Nothing here writes to the plan file. An editor's actual times always win over
inferred ones.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from modcruise import geo
from modcruise.feed import PositionRecord, iso_z
from modcruise.models import (
    Actual,
    Anchor,
    Hazard,
    Item,
    Mooring,
    Plan,
    Port,
    Position,
    ProjectionConfig,
    Station,
    Tow,
    Waypoint,
    WeatherBlock,
)
from modcruise.schedule import (
    LATE_SLACK,
    ScheduleError,
    compute_schedule,
    fixed_arrivals,
    late_warning,
    leg_free_warning,
    start_target,
)
from modcruise.web.compute import row_dict


@dataclass
class Inferred:
    """Times inferred from the position log for one item."""

    arrived: datetime | None = None
    departed: datetime | None = None
    detected_at: datetime | None = None


def _arrive_pos(item: Item) -> Position | None:
    if isinstance(item, Tow):
        return item.start
    if isinstance(item, WeatherBlock | Hazard):
        return None
    return item.position


def _dist(rec: PositionRecord, pos: Position) -> float:
    return geo.distance_nm(rec.lat, rec.lon, pos.lat, pos.lon)


class Cursor:
    """Where the ship is in the plan, inferred from positions.

    Parameters
    ----------
    config : ProjectionConfig
        Radius, speed, and dwell thresholds.
    """

    def __init__(self, config: ProjectionConfig) -> None:
        self.config = config
        self.inferred: dict[str, Inferred] = {}
        self.target_id: str | None = None
        self.dwell_start: datetime | None = None
        self.tow_started = False

    def _done(self, item: Item) -> bool:
        if item.actual.departed is not None:
            return True
        inf = self.inferred.get(item.id)
        return inf is not None and inf.departed is not None

    def target(self, plan: Plan) -> Item | None:
        """The first item that is neither done nor a hazard or weather block."""
        for item in plan.items:
            if isinstance(item, Hazard):
                continue
            if isinstance(item, WeatherBlock):
                if not self._done(item):
                    return item
                continue
            if not self._done(item):
                return item
        return None

    def state(self, plan: Plan) -> str:
        tgt = self.target(plan)
        if tgt is None:
            return "done"
        if tgt.actual.arrived is not None:
            return "arrived"
        inf = self.inferred.get(tgt.id)
        if inf is not None and inf.arrived is not None:
            return "on_station"
        return "transit"

    def update(self, plan: Plan, rec: PositionRecord, now: datetime) -> bool:
        """Apply one record. Returns whether the target or an inference changed."""
        changed = self._back_alongside(plan, rec)
        while True:
            tgt = self.target(plan)
            if tgt is None:
                if self.target_id is not None:
                    self.target_id = None
                    changed = True
                return changed
            if tgt.id != self.target_id:
                self.target_id = tgt.id
                self.dwell_start = None
                self.tow_started = False
                changed = True
            advanced = self._step(plan, tgt, rec, now)
            changed = changed or advanced
            if not advanced or not self._done(tgt):
                return changed

    def _back_alongside(self, plan: Plan, rec: PositionRecord) -> bool:
        """Drop a first-port departure read from motion when the ship is alongside again.

        The early-sailing rule reads a fix well clear of the port and under way as a
        departure. The ship steaming into port the day before a planned departure
        looks the same, so the port was marked departed before the cruise began, and
        a rebuild from the log brought that back after every save. A fix within the
        on-station radius and slow means the ship is in port, whatever an earlier run
        looked like. An editor-set departure is never touched.
        """
        first = plan.items[0] if plan.items else None
        if not isinstance(first, Port) or first.actual.departed is not None:
            return False
        inf = self.inferred.get(first.id)
        if inf is None or inf.departed is None:
            return False
        pos = _arrive_pos(first)
        slow = rec.sog_kn is None or rec.sog_kn < self.config.on_station_max_sog_kn
        if pos is None or not slow or _dist(rec, pos) > self.config.on_station_radius_nm:
            return False
        del self.inferred[first.id]
        return True

    def _step(self, plan: Plan, tgt: Item, rec: PositionRecord, now: datetime) -> bool:
        """Evaluate the rules for the current target. Returns whether something changed."""
        cfg = self.config
        radius = cfg.on_station_radius_nm
        slow = rec.sog_kn is None or rec.sog_kn < cfg.on_station_max_sog_kn
        pos = _arrive_pos(tgt)
        near = pos is not None and _dist(rec, pos) <= radius

        if tgt is plan.items[0] and isinstance(tgt, Port):
            if pos is None:
                return False
            past_time = tgt.depart is not None and now > tgt.depart and not near
            # an early sailing: well clear of the port and under way counts as departed
            # before the planned time, so the page never counts down to a port astern
            under_way = _dist(rec, pos) > 5.0 * radius and not slow
            if past_time or under_way:
                self.inferred[tgt.id] = Inferred(None, rec.time, rec.time)
                return True
            return False

        if isinstance(tgt, Station | Mooring):
            inf = self.inferred.get(tgt.id)
            arrived = tgt.actual.arrived is not None or (
                inf is not None and inf.arrived is not None
            )
            if arrived:
                if not near and not slow:
                    base = inf or Inferred(None, None, rec.time)
                    self.inferred[tgt.id] = Inferred(base.arrived, rec.time, base.detected_at)
                    return True
                return False
            if near and slow:
                if self.dwell_start is None:
                    self.dwell_start = rec.time
                    return False
                dwell = (rec.time - self.dwell_start).total_seconds() / 60.0
                if dwell >= cfg.on_station_dwell_min:
                    self.inferred[tgt.id] = Inferred(self.dwell_start, None, rec.time)
                    return True
                return False
            self.dwell_start = None
            return False

        if isinstance(tgt, Waypoint):
            if near:
                self.inferred[tgt.id] = Inferred(rec.time, rec.time, rec.time)
                return True
            return False

        if isinstance(tgt, Tow):
            if not self.tow_started:
                if near:
                    self.tow_started = True
                    self.dwell_start = rec.time
                return False
            if _dist(rec, tgt.end) <= radius:
                self.inferred[tgt.id] = Inferred(self.dwell_start, rec.time, rec.time)
                return True
            return False

        return False  # final port, weather block: the editor's call

    def rebuild(self, plan: Plan, records: Iterable[PositionRecord]) -> None:
        """Clear the state and replay the records with ``now`` equal to each record time."""
        self.inferred = {}
        self.target_id = None
        self.dwell_start = None
        self.tow_started = False
        for rec in records:
            self.update(plan, rec, rec.time)
        ids = {it.id for it in plan.items}
        self.inferred = {k: v for k, v in self.inferred.items() if k in ids}
        tgt = self.target(plan)
        self.target_id = None if tgt is None else tgt.id


def _error(message: str, allowed_end: datetime | None) -> dict:
    return {
        "error": message,
        "state": None,
        "target_id": None,
        "inferred_arrived": None,
        "detected_at": None,
        "distance_nm": None,
        "eta": None,
        "inferred": {},
        "rows": [],
        "end": None,
        "allowed_end": None if allowed_end is None else iso_z(allowed_end),
        "margin_hours": None,
    }


def project(
    plan: Plan,
    cursor: Cursor,
    rec: PositionRecord | None,
    now: datetime,
    allowed_end: datetime | None,
    config: ProjectionConfig,
) -> dict:
    """The remaining schedule from the ship position and the clock, as JSON-ready data."""
    try:
        planned = compute_schedule(plan, allowed_end=allowed_end)
    except ScheduleError as e:
        return _error(str(e), allowed_end)

    tgt = cursor.target(plan)
    state = cursor.state(plan)
    items: list[Item] = []
    for it in plan.items:
        inf = cursor.inferred.get(it.id)
        if inf is None or it.actual.departed is not None:
            items.append(it)
            continue
        actual = Actual(arrived=it.actual.arrived or inf.arrived, departed=inf.departed)
        items.append(it.model_copy(update={"actual": actual}))

    distance = eta = note = None
    leg_free = 0.0
    anchor = plan.anchor
    if tgt is not None:
        k = next(i for i, it in enumerate(items) if it.id == tgt.id)
        pos = _arrive_pos(tgt)
        if tgt is plan.items[0] and isinstance(tgt, Port):
            if tgt.depart is not None and now > tgt.depart:
                anchor = Anchor(item_id=tgt.id, depart=now)
        elif state == "transit":
            if pos is None:
                eta = now
            elif rec is not None:
                distance = _dist(rec, pos)
                speed = plan.params.transit_speed_kn
                if rec.sog_kn is not None and rec.sog_kn >= config.sog_floor_kn:
                    speed = rec.sog_kn
                eta = now + timedelta(hours=distance / speed)
            target = start_target(tgt, fixed_arrivals(plan)[0])
            if eta is not None and target is not None:
                # under way already, so time early is lost on the leg
                note = late_warning(tgt, eta, target)
                if target - eta > LATE_SLACK:
                    leg_free = (target - eta).total_seconds() / 3600.0
                    note = leg_free_warning(tgt, leg_free)
                eta = max(eta, target)
            if eta is not None:
                items[k] = items[k].model_copy(
                    update={"actual": Actual(arrived=eta, departed=None)}
                )
        else:  # on_station or arrived: never a departure in the past
            # The draft's departure includes any wait for a fixed arrival after this item.
            # While the clock is before it, the wait is time on station (idle_hours); once
            # the clock is past it the ship is late, and an anchor at now pins the departure
            # so the fixed-arrival row reports the loss under way.
            draft = plan.model_copy(update={"items": items, "anchor": None})
            draft_row = next(r for r in compute_schedule(draft).rows if r.item_id == tgt.id)
            anchor = Anchor(item_id=tgt.id, depart=now) if draft_row.depart < now else None

    copy = plan.model_copy(update={"items": items, "anchor": anchor})
    try:
        proj = compute_schedule(copy, allowed_end=allowed_end)
    except ScheduleError as e:
        return _error(str(e), allowed_end)

    planned_by_id = {r.item_id: r for r in planned.rows}
    target_index = (
        None if tgt is None else next(i for i, r in enumerate(proj.rows) if r.item_id == tgt.id)
    )
    by_id = {it.id: it for it in plan.items}
    rows = []
    for i, r in enumerate(proj.rows):
        pr = planned_by_id[r.item_id]
        inf = cursor.inferred.get(r.item_id)
        actual = by_id[r.item_id].actual
        d = row_dict(r)
        d["planned_arrive"] = iso_z(pr.arrive)
        d["planned_depart"] = iso_z(pr.depart)
        d["delta_hours"] = (r.arrive - pr.arrive).total_seconds() / 3600.0
        d["projected"] = target_index is not None and i >= target_index
        d["inferred_arrived"] = bool(inf and inf.arrived and actual.arrived is None)
        d["inferred_departed"] = bool(inf and inf.departed and actual.departed is None)
        if i == target_index:
            d["leg_free_hours"] = leg_free
            if note is not None:
                d["warnings"].append(note)
        rows.append(d)

    tgt_inf = None if tgt is None else cursor.inferred.get(tgt.id)
    return {
        "error": None,
        "state": state,
        "target_id": None if tgt is None else tgt.id,
        "inferred_arrived": None if not (tgt_inf and tgt_inf.arrived) else iso_z(tgt_inf.arrived),
        "detected_at": None
        if not (tgt_inf and tgt_inf.detected_at)
        else iso_z(tgt_inf.detected_at),
        "distance_nm": distance,
        "eta": None if eta is None else iso_z(eta),
        "inferred": {
            k: {
                "arrived": None if v.arrived is None else iso_z(v.arrived),
                "departed": None if v.departed is None else iso_z(v.departed),
            }
            for k, v in cursor.inferred.items()
        },
        "rows": rows,
        "end": iso_z(proj.end),
        "allowed_end": None if proj.allowed_end is None else iso_z(proj.allowed_end),
        "margin_hours": proj.margin_hours,
    }


__all__ = ["Cursor", "Inferred", "project"]
