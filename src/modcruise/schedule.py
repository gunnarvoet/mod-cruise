"""Schedule computation.

Lays the plan's items end to end from the first port's departure. Items
with actual times are frozen; the anchor overrides one item's departure.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from modcruise import geo
from modcruise.models import (
    Hazard,
    Item,
    Mooring,
    Plan,
    Port,
    Position,
    Station,
    Tow,
    WeatherBlock,
)
from modcruise.timemodel import work_hours


class ScheduleError(ValueError):
    """The plan cannot be scheduled as given."""


@dataclass
class ScheduleRow:
    item_id: str
    name: str
    kind: str
    arrive_position: Position | None
    depart_position: Position | None
    distance_nm: float
    steam_hours: float
    arrive: datetime
    work_hours: float
    depart: datetime
    frozen: bool
    warnings: list[str] = field(default_factory=list)
    #: Set by the live projection when the time came from the position log, never by the
    #: schedule itself.
    inferred_arrived: bool = False
    inferred_departed: bool = False


@dataclass
class Schedule:
    rows: list[ScheduleRow]
    end: datetime
    allowed_end: datetime | None
    margin_hours: float | None


def _positions(item: Item) -> tuple[Position | None, Position | None]:
    if isinstance(item, Tow):
        return item.start, item.end
    if isinstance(item, WeatherBlock | Hazard):
        return None, None
    return item.position, item.position


def _item_work(item: Item, plan: Plan, warnings: list[str]) -> float:
    try:
        return work_hours(item, plan.params)
    except ValueError as e:
        text = str(e)
        if "negative" in text or "above sea level" in text:
            warnings.append("depth below sea level")
        elif "no depth" in text or "no cast depth" in text:
            warnings.append("no depth")
        else:
            warnings.append(text)
        return plan.params.settle_min / 60.0 + item.extra_hours


def _daylight_warning(
    item: Item, arrive: datetime, depart: datetime, plan: Plan, utc_offset_hours: float
) -> str | None:
    if not item.daylight_only:
        return None
    w = plan.params.daylight
    for t in (arrive, depart):
        local = t + timedelta(hours=utc_offset_hours)
        hour = local.hour + local.minute / 60.0
        if not (w.start_hour <= hour <= w.end_hour):
            return "outside daylight window"
    return None


def compute_schedule(
    plan: Plan, allowed_end: datetime | None = None, utc_offset_hours: float = 0.0
) -> Schedule:
    """Compute arrival and departure times for every scheduled item.

    Parameters
    ----------
    plan : Plan
        Items in order; the first must be a port with a departure time.
    allowed_end : datetime, optional
        Latest allowed arrival at the final port, for the margin.
    utc_offset_hours : float
        Local clock offset from UTC, for the daylight warning only.

    Returns
    -------
    Schedule
        One row per item except hazards.

    Raises
    ------
    ScheduleError
        If the first item is not a port, or that port has no departure time.
    """
    if not plan.items or not isinstance(plan.items[0], Port):
        raise ScheduleError("first item must be a port with a departure time")
    first = plan.items[0]
    if first.depart is None:
        raise ScheduleError("first port has no departure time")

    rows: list[ScheduleRow] = []
    cursor_time = first.depart
    cursor_pos: Position | None = first.position

    for item in plan.items:
        if isinstance(item, Hazard):
            continue
        warnings: list[str] = []
        arrive_pos, depart_pos = _positions(item)

        if arrive_pos is not None and cursor_pos is not None:
            distance = geo.distance_nm(
                cursor_pos.lat, cursor_pos.lon, arrive_pos.lat, arrive_pos.lon
            )
        else:
            distance = 0.0
        steam = distance / plan.params.transit_speed_kn

        work = _item_work(item, plan, warnings)
        if (
            isinstance(item, Station | Mooring)
            and item.depth is not None
            and item.depth < 0
            and "depth below sea level" not in warnings
        ):
            warnings.append("depth below sea level")
        planned_arrive = cursor_time + timedelta(hours=steam)
        actual = item.actual

        if actual.departed is not None:
            arrive = actual.arrived if actual.arrived is not None else planned_arrive
            depart = actual.departed
            frozen = True
        elif actual.arrived is not None:
            arrive = actual.arrived
            depart = arrive + timedelta(hours=work)
            frozen = False
        else:
            arrive = planned_arrive
            depart = arrive + timedelta(hours=work)
            frozen = False

        if item is first:
            arrive = first.depart
            depart = first.depart if actual.departed is None else actual.departed
        elif isinstance(item, Port) and item.depart is not None and actual.departed is None:
            if item.depart >= arrive:
                depart = item.depart
            else:
                warnings.append("departure before arrival")

        if plan.anchor is not None and plan.anchor.item_id == item.id and actual.departed is None:
            depart = plan.anchor.depart

        if isinstance(item, Station | Mooring | Tow | WeatherBlock):
            dl = _daylight_warning(item, arrive, depart, plan, utc_offset_hours)
            if dl is not None:
                warnings.append(dl)

        rows.append(
            ScheduleRow(
                item_id=item.id,
                name=item.name,
                kind=item.kind,
                arrive_position=arrive_pos,
                depart_position=depart_pos,
                distance_nm=distance,
                steam_hours=steam,
                arrive=arrive,
                work_hours=work,
                depart=depart,
                frozen=frozen,
                warnings=warnings,
            )
        )
        cursor_time = depart
        if depart_pos is not None:
            cursor_pos = depart_pos

    end = rows[-1].arrive if rows[-1].kind == "port" else rows[-1].depart
    margin = None if allowed_end is None else (allowed_end - end).total_seconds() / 3600.0
    return Schedule(rows=rows, end=end, allowed_end=allowed_end, margin_hours=margin)


def drop_preview(
    plan: Plan, item_id: str, allowed_end: datetime | None = None, utc_offset_hours: float = 0.0
) -> Schedule:
    """Schedule the plan as if ``item_id`` were removed, without changing the plan."""
    trimmed = plan.model_copy(update={"items": [it for it in plan.items if it.id != item_id]})
    return compute_schedule(trimmed, allowed_end=allowed_end, utc_offset_hours=utc_offset_hours)
