"""Schedule computation.

Lays the plan's items end to end from the first port's departure. Items
with actual times are frozen; the anchor overrides one item's departure. A
port with a fixed arrival, the pinned waypoints before it, and a work item with
a ``start_time`` are reached no earlier than their time: the ship waits at the
item before, whose departure includes that free time as its ``idle_hours``. An
item before that has already left, or whose departure is pinned (the anchor, a
mid-cruise port's honored ``depart``, or an item's ``end_time``), cannot wait,
and the arriving row's ``leg_free_hours`` is lost under way. A work item with
an ``end_time`` departs then, and its ``work_hours`` are the time it gets.
The first port is never pinned: its departure is where the plan starts.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import cast

from modcruise import geo, sun
from modcruise.models import (
    Hazard,
    Item,
    Mooring,
    Plan,
    Port,
    Position,
    Station,
    Tow,
    Waypoint,
    WeatherBlock,
    _WorkItem,
)
from modcruise.timemodel import work_hours

#: Lateness against a fixed arrival below this is rounding, not a warning.
LATE_SLACK = timedelta(minutes=1)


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
    #: Free time at this item after its work, waiting for the fixed arrival after it.
    #: The last ``idle_hours`` before ``depart``.
    idle_hours: float = 0.0
    #: Free time on the leg to this item, when the item before has already left and
    #: cannot wait: the ship has to lose it under way.
    leg_free_hours: float = 0.0


@dataclass
class Schedule:
    rows: list[ScheduleRow]
    end: datetime
    allowed_end: datetime | None
    margin_hours: float | None

    @property
    def start(self) -> datetime:
        """The first port's departure before any wait there for a fixed arrival."""
        r = self.rows[0]
        return r.depart - timedelta(hours=r.idle_hours)


def item_positions(item: Item) -> tuple[Position | None, Position | None]:
    """``(arrive, depart)`` positions of an item: a tow's ends, nothing for a hazard or block."""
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
    item: Item,
    arrive_pos: Position | None,
    depart_pos: Position | None,
    arrive: datetime,
    depart: datetime,
    plan: Plan,
) -> str | None:
    if not item.daylight_only or arrive_pos is None:
        return None
    a = (arrive_pos.lat, arrive_pos.lon)
    b = a if depart_pos is None else (depart_pos.lat, depart_pos.lon)
    if sun.dark_between(a, b, arrive, depart, plan.params.daylight.min_sun_elevation_deg):
        return "in the dark"
    return None


def fixed_arrivals(plan: Plan) -> tuple[dict[str, datetime], dict[str, str]]:
    """Fixed arrival times by item id, for later ports with ``arrive`` and the
    pinned waypoints timed backward from them, and a warning by item id for each
    pinned waypoint that could not be timed."""
    first = plan.items[0] if plan.items else None
    out: dict[str, datetime] = {}
    notes: dict[str, str] = {}
    nxt: datetime | None = None
    nxt_pos: Position | None = None
    nxt_item: Item | None = None
    fixed_port: Port | None = None
    for item in reversed(plan.items):
        if isinstance(item, Hazard):
            continue
        t = None
        if isinstance(item, Port) and item is not first and item.arrive is not None:
            t = item.arrive
            fixed_port = item
        elif isinstance(item, Waypoint) and item.pinned:
            if nxt is not None:
                p = item.position
                steam = geo.distance_nm(p.lat, p.lon, nxt_pos.lat, nxt_pos.lon)
                steam /= plan.params.transit_speed_kn
                t = nxt - timedelta(hours=steam + work_hours(item, plan.params))
            elif fixed_port is not None:
                notes[item.id] = (
                    f"pinned, but {nxt_item.name} lies between it and "
                    f"the fixed arrival at {fixed_port.name}"
                )
            else:
                notes[item.id] = "pinned with no fixed port arrival after it"
        if t is not None:
            out[item.id] = t
        nxt, nxt_pos, nxt_item = t, item_positions(item)[0], item
    return out, notes


def _target_name(item: Item) -> str:
    if isinstance(item, Port):
        return "fixed arrival"
    return "pinned time" if isinstance(item, Waypoint) else "start time"


def start_target(item: Item, fixed: dict[str, datetime]) -> datetime | None:
    """The time an item may not be reached before: its fixed arrival or its start time."""
    t = fixed.get(item.id)
    if isinstance(item, _WorkItem) and item.start_time is not None:
        t = item.start_time if t is None else max(t, item.start_time)
    return t


def _end_at(item: Item, arrive: datetime, work: float, warnings: list[str]) -> datetime:
    """The departure for an item with an end time, warning when its work does not fit."""
    end = cast(_WorkItem, item).end_time
    if end < arrive:
        warnings.append("arrives after its end time")
        return arrive
    short = arrive + timedelta(hours=work) - end
    if short > LATE_SLACK:
        warnings.append(f"short by {short.total_seconds() / 3600.0:.1f} h before the end time")
    return end


def late_warning(item: Item, arrive: datetime, target: datetime) -> str | None:
    """The warning for reaching a fixed arrival or pinned time late, if more than slack."""
    if arrive - target <= LATE_SLACK:
        return None
    late = (arrive - target).total_seconds() / 3600.0
    return f"late by {late:.1f} h for the {_target_name(item)}"


def leg_free_warning(item: Item, hours: float) -> str:
    """The warning for free time that has to be lost under way on the leg to ``item``."""
    return f"early by {hours:.1f} h for the {_target_name(item)}, to lose under way"


def _departure_pinned(plan: Plan, first: Port, prev: ScheduleRow) -> bool:
    """Whether the previous row's departure is a time the user fixed.

    An anchor (``restart from now``) or an honored mid-cruise ``Port.depart`` is a fact
    the schedule reports around; a wait for a later fixed arrival must not move it.
    The first port is excluded on purpose, anchored or not: a ship alongside has free
    time in port, and its departure moves for a wait.
    """
    if prev.item_id == first.id:
        return False
    if plan.anchor is not None and plan.anchor.item_id == prev.item_id:
        return True
    item = plan.item(prev.item_id)
    if isinstance(item, _WorkItem) and item.end_time is not None and prev.depart == item.end_time:
        return True
    return (
        isinstance(item, Port)
        and item is not first
        and item.depart is not None
        and prev.depart == item.depart
    )


def compute_schedule(plan: Plan, allowed_end: datetime | None = None) -> Schedule:
    """Compute arrival and departure times for every scheduled item.

    Parameters
    ----------
    plan : Plan
        Items in order; the first must be a port with a departure time.
    allowed_end : datetime, optional
        Latest allowed arrival at the final port, for the margin.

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

    fixed, pin_notes = fixed_arrivals(plan)
    rows: list[ScheduleRow] = []
    cursor_time = first.depart
    cursor_pos: Position | None = first.position

    for item in plan.items:
        if isinstance(item, Hazard):
            continue
        warnings: list[str] = []
        arrive_pos, depart_pos = item_positions(item)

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
        leg_free = 0.0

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
            target = start_target(item, fixed)
            if target is not None and target - arrive > LATE_SLACK:
                # wait at the item before; if it already left, the leg has the free time
                prev = rows[-1]
                wait = target - arrive
                if prev.frozen or _departure_pinned(plan, first, prev):
                    leg_free = wait.total_seconds() / 3600.0
                    warnings.append(leg_free_warning(item, leg_free))
                else:
                    prev.idle_hours = wait.total_seconds() / 3600.0
                    prev.depart += wait
                arrive = target
            elif target is not None:
                late = late_warning(item, arrive, target)
                if late is not None:
                    warnings.append(late)
            depart = arrive + timedelta(hours=work)
            frozen = False
        if item.id in pin_notes:
            warnings.append(pin_notes[item.id])
        if isinstance(item, _WorkItem) and item.end_time is not None and actual.departed is None:
            # flexible length: the item takes the time left before its end
            depart = _end_at(item, arrive, work, warnings)
            work = (depart - arrive).total_seconds() / 3600.0

        if item is first:
            if first.arrive is not None:
                warnings.append("fixed arrival ignored on the first port")
            arrive = first.depart
            depart = first.depart if actual.departed is None else actual.departed
        elif isinstance(item, Port) and item.depart is not None and actual.departed is None:
            if item.depart >= arrive:
                depart = item.depart
            else:
                warnings.append("departure before arrival")

        if plan.anchor is not None and plan.anchor.item_id == item.id and actual.departed is None:
            depart = plan.anchor.depart

        if depart < arrive and "departure before arrival" not in warnings:
            warnings.append("departure before arrival")

        if isinstance(item, Station | Mooring | Tow | WeatherBlock):
            dl = _daylight_warning(item, arrive_pos or cursor_pos, depart_pos, arrive, depart, plan)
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
                leg_free_hours=leg_free,
            )
        )
        cursor_time = depart
        if depart_pos is not None:
            cursor_pos = depart_pos

    end = rows[-1].arrive if rows[-1].kind == "port" else rows[-1].depart
    margin = None if allowed_end is None else (allowed_end - end).total_seconds() / 3600.0
    return Schedule(rows=rows, end=end, allowed_end=allowed_end, margin_hours=margin)


def drop_preview(plan: Plan, item_id: str, allowed_end: datetime | None = None) -> Schedule:
    """Schedule the plan as if ``item_id`` were removed, without changing the plan."""
    trimmed = plan.model_copy(update={"items": [it for it in plan.items if it.id != item_id]})
    return compute_schedule(trimmed, allowed_end=allowed_end)
