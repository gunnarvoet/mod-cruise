"""The compute response: schedule, zone violations, time budget, and moon phase for a plan."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from modcruise import moon
from modcruise.budget import compute_budget
from modcruise.cruise import Cruise
from modcruise.models import Plan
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


def compute_response(plan: Plan, cruise: Cruise, drop: str | None = None) -> dict:
    """Everything the editor shows after an edit, as plain JSON-ready data.

    A plan that cannot be scheduled gives an ``error`` string with empty
    rows instead of an exception, so the editor keeps working while the
    user adds the first port.
    """
    allowed_end = cruise.config.allowed_end
    offset = cruise.config.utc_offset_hours
    if drop is not None:
        plan = plan.model_copy(update={"items": [it for it in plan.items if it.id != drop]})
    try:
        schedule = compute_schedule(plan, allowed_end=allowed_end, utc_offset_hours=offset)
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
    }


__all__ = ["compute_response", "drop_preview", "iso", "row_dict"]
