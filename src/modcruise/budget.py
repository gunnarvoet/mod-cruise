"""Time budget of a schedule: hours steaming, working, settling, waiting on weather, and free."""

from dataclasses import dataclass, field

from modcruise.models import Plan
from modcruise.schedule import Schedule

SETTLED_KINDS = ("station", "mooring")


@dataclass
class Budget:
    steam_hours: float
    work_hours: dict[str, float] = field(default_factory=dict)
    """Hours by item kind for stations, moorings, and tows, settle time removed."""
    settle_hours: float = 0.0
    weather_hours: float = 0.0
    idle_hours: float = 0.0
    """Free time before fixed arrivals, waited at an item or lost under way."""
    total_hours: float = 0.0
    """From the first port's departure to the schedule end."""


def compute_budget(schedule: Schedule, plan: Plan) -> Budget:
    """Sum the schedule's hours by category.

    Settle time is ``settle_min / 60`` per station and mooring row and is
    taken out of those rows' work hours. Extra hours stay in work hours.
    """
    settle = plan.params.settle_min / 60.0
    b = Budget(steam_hours=0.0)
    for r in schedule.rows:
        b.steam_hours += r.steam_hours
        b.idle_hours += r.idle_hours + r.leg_free_hours
        if r.kind == "weather":
            b.weather_hours += r.work_hours
        elif r.kind in SETTLED_KINDS:
            b.settle_hours += settle
            b.work_hours[r.kind] = b.work_hours.get(r.kind, 0.0) + r.work_hours - settle
        elif r.kind == "tow":
            b.work_hours["tow"] = b.work_hours.get("tow", 0.0) + r.work_hours
    if schedule.rows:
        b.total_hours = (schedule.end - schedule.start).total_seconds() / 3600.0
    return b
