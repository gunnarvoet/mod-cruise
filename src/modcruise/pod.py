"""Plan-of-the-day rows for a printable table.

The day runs from local midnight to local midnight plus a lookahead. Each
scheduled item gives one row, preceded by a transit row when the ship
steams to it, and by a free-time row when it waits for a fixed arrival.
Tows give a start and an end row. Item rows carry the item's note; a tow
carries it on its start row only.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from modcruise import geo
from modcruise.models import Mooring, Plan, Position, Station, Tow, WeatherBlock
from modcruise.schedule import Schedule
from modcruise.timemodel import cast_depth


@dataclass
class PodRow:
    time: datetime
    item_id: str | None
    label: str
    work: str
    lat: str
    lon: str
    depth: str
    duration_hours: float | None
    transit: bool
    note: str = ""


def _work_text(plan: Plan, item_id: str) -> str:
    it = plan.item(item_id)
    if isinstance(it, Station):
        parts = []
        for b in it.work:
            if b.kind == "ctd":
                d = cast_depth(b, it.depth, plan.params.ctd)
                parts.append("CTD" if d is None else f"CTD to {d:.0f} m")
            elif b.kind == "micro":
                n = plan.params.micro.profiles if b.profiles is None else b.profiles
                parts.append(f"micro {n} profiles")
            else:
                parts.append(f"custom: {b.label}" if b.label else "custom")
        return ", ".join(parts) if parts else "station"
    if isinstance(it, Mooring):
        return f"mooring {it.action}"
    if isinstance(it, WeatherBlock):
        return "weather contingency"
    return it.kind


def _coords(p: Position | None, fmt: geo.CoordFormat) -> tuple[str, str]:
    if p is None:
        return "", ""
    return geo.format_lat(p.lat, fmt), geo.format_lon(p.lon, fmt)


def plan_of_day(
    schedule: Schedule,
    plan: Plan,
    day: date,
    lookahead_hours: float,
    coord_format: geo.CoordFormat,
    utc_offset_hours: float,
) -> list[PodRow]:
    """Rows for the local day plus lookahead.

    Parameters
    ----------
    schedule : Schedule
    plan : Plan
        The plan the schedule was computed from, for depths and work text.
    day : date
        Local calendar day.
    lookahead_hours : float
        Hours past the following local midnight to include.
    coord_format : {"dm", "decimal"}
    utc_offset_hours : float
        Local clock offset from UTC.
    """
    tz = timedelta(hours=utc_offset_hours)
    start = datetime(day.year, day.month, day.day, tzinfo=UTC) - tz
    end = start + timedelta(hours=24 + lookahead_hours)

    rows: list[PodRow] = []
    prev_depart: datetime | None = None
    for i, r in enumerate(schedule.rows):
        in_window = start <= r.arrive < end
        if in_window and r.distance_nm > 0 and prev_depart is not None:
            rows.append(
                PodRow(
                    time=prev_depart,
                    item_id=None,
                    label="→",
                    work=f"transit {r.distance_nm:.0f} nm",
                    lat="",
                    lon="",
                    depth="",
                    duration_hours=r.steam_hours,
                    transit=True,
                )
            )
        item = plan.item(r.item_id)
        busy_end = r.depart - timedelta(hours=r.idle_hours)
        if isinstance(item, Tow):
            if in_window:
                speed = plan.params.tow.speed_kn if item.tow_speed_kn is None else item.tow_speed_kn
                length = geo.distance_nm(item.start.lat, item.start.lon, item.end.lat, item.end.lon)
                lat, lon = _coords(item.start, coord_format)
                rows.append(
                    PodRow(
                        r.arrive,
                        r.item_id,
                        f"{r.name} start",
                        f"tow at {speed:.1f} kn, {length:.0f} nm",
                        lat,
                        lon,
                        "",
                        r.work_hours,
                        False,
                        item.note,
                    )
                )
            if start <= busy_end < end:
                lat, lon = _coords(item.end, coord_format)
                rows.append(
                    PodRow(
                        busy_end, r.item_id, f"{r.name} end", "recover", lat, lon, "", None, False
                    )
                )
        elif in_window:
            lat, lon = _coords(r.arrive_position, coord_format)
            depth = ""
            if isinstance(item, Station | Mooring) and item.depth is not None:
                depth = f"{item.depth:.0f} m"
            rows.append(
                PodRow(
                    r.arrive,
                    r.item_id,
                    r.name,
                    _work_text(plan, r.item_id),
                    lat,
                    lon,
                    depth,
                    r.work_hours,
                    False,
                    item.note,
                )
            )
        # a wait that only overlaps the window still shows, from the window start
        if r.idle_hours > 0 and busy_end < end and r.depart > start:
            t = max(busy_end, start)
            nxt = schedule.rows[i + 1].name if i + 1 < len(schedule.rows) else ""
            rows.append(
                PodRow(
                    time=t,
                    item_id=None,
                    label="free",
                    work=f"free time before {nxt}",
                    lat="",
                    lon="",
                    depth="",
                    duration_hours=(r.depart - t).total_seconds() / 3600.0,
                    transit=True,
                )
            )
        prev_depart = r.depart
    return rows
