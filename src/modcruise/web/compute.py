"""The compute response for a plan: schedule, zones, budget, moon phase, daylight."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from modcruise import geo, moon, sun
from modcruise.budget import compute_budget
from modcruise.cruise import Cruise
from modcruise.models import Plan, Position
from modcruise.schedule import Schedule, ScheduleError, ScheduleRow, compute_schedule, drop_preview
from modcruise.zones import Violation, check_zones


def iso(t: datetime | None) -> str | None:
    """ISO 8601 in UTC with a ``Z`` suffix, as the plan files use."""
    return None if t is None else t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def row_dict(r: ScheduleRow) -> dict:
    """A plain JSON-ready dict: ISO times, positions as ``{lat, lon}`` dicts."""
    d = asdict(r)
    d["arrive"], d["depart"] = iso(r.arrive), iso(r.depart)
    for key in ("arrive_position", "depart_position"):
        pos = getattr(r, key)
        d[key] = None if pos is None else pos.model_dump()
    return d


def violation_dict(v: Violation) -> dict:
    return {
        "key": v.key,
        "zone_id": v.zone.source_id,
        "zone_name": v.zone.name,
        "item_id": v.item_id,
        "what": v.what,
        "distance_nm": v.distance_nm,
        "mode": v.mode,
    }


def _moon(schedule: Schedule) -> dict:
    by_item = {r.item_id: asdict(moon.info(r.arrive.date())) for r in schedule.rows}
    by_day = []
    if schedule.rows:
        day = schedule.rows[0].depart.astimezone(UTC).date()
        last = schedule.end.astimezone(UTC).date()
        while day <= last:
            by_day.append({"date": day.isoformat(), **asdict(moon.info(day))})
            day += timedelta(days=1)
    return {"by_item": by_item, "by_day": by_day}


def _position_at(schedule: Schedule, t: datetime) -> tuple[float, float]:
    """Where the ship is at ``t``, as ``(lat, lon)``.

    Moves along the great circle on transits and tows, holds still at
    stations, through items without a position, and through the free time
    at the end of an item. Rows whose times run
    backwards (hand-entered actual times) give empty intervals and are
    passed over. Before departure, the first port; after the end, the last
    position.
    """

    def along(a: Position, b: Position, t0: datetime, t1: datetime) -> tuple[float, float]:
        span = (t1 - t0).total_seconds()
        f = 0.0 if span <= 0 else (t - t0).total_seconds() / span
        return geo.intermediate(a.lat, a.lon, b.lat, b.lon, f)

    pos = schedule.rows[0].arrive_position  # the first port
    if t < schedule.rows[0].arrive:
        return pos.lat, pos.lon
    left = schedule.rows[0].arrive
    for r in schedule.rows:
        a = r.arrive_position or pos
        if left <= t < r.arrive:
            return along(pos, a, left, r.arrive)
        if r.arrive <= t <= r.depart:
            d = r.depart_position or a
            busy_end = r.depart - timedelta(hours=r.idle_hours)
            if t >= busy_end:
                return d.lat, d.lon
            return along(a, d, r.arrive, busy_end)
        pos = r.depart_position or a
        left = r.depart
    return pos.lat, pos.lon


def _daylight(schedule: Schedule, min_elevation: float) -> dict:
    """Light bands, sunrise and sunset per UTC day, as fractions of the day, at the
    ship position as it moves through the day."""

    def where(t: datetime) -> tuple[float, float]:
        return _position_at(schedule, t)

    out = {}
    day = datetime.combine(schedule.rows[0].depart.astimezone(UTC).date(), datetime.min.time(), UTC)
    last = schedule.end.astimezone(UTC)
    while day <= last:
        out[day.date().isoformat()] = {
            "bands": sun.light_bands(where, day, min_elevation),
            **sun.rise_set(where, day),
        }
        day += timedelta(days=1)
    return out


def compute_response(plan: Plan, cruise: Cruise, drop: str | None = None) -> dict:
    """Everything the editor shows after an edit, as plain JSON-ready data.

    A plan that cannot be scheduled gives an ``error`` string with empty
    rows instead of an exception, so the editor keeps working while the
    user adds the first port.
    """
    allowed_end = cruise.config.allowed_end
    if drop is not None:
        plan = plan.model_copy(update={"items": [it for it in plan.items if it.id != drop]})
    try:
        schedule = compute_schedule(plan, allowed_end=allowed_end)
    except ScheduleError as e:
        return {
            "error": str(e),
            "rows": [],
            "end": None,
            "allowed_end": iso(allowed_end),
            "margin_hours": None,
            "violations": [violation_dict(v) for v in check_zones(plan)],
            "budget": None,
            "moon": {"by_item": {}, "by_day": []},
            "daylight": {},
        }
    budget = compute_budget(schedule, plan)
    return {
        "error": None,
        "rows": [row_dict(r) for r in schedule.rows],
        "end": iso(schedule.end),
        "allowed_end": iso(schedule.allowed_end),
        "margin_hours": schedule.margin_hours,
        "violations": [violation_dict(v) for v in check_zones(plan)],
        "budget": asdict(budget),
        "moon": _moon(schedule),
        # the drop preview reads only the end and margin
        "daylight": {}
        if drop is not None
        else _daylight(schedule, plan.params.daylight.min_sun_elevation_deg),
    }


__all__ = ["compute_response", "drop_preview", "iso", "row_dict"]
