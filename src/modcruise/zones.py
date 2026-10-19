"""Watch circles around moorings and standoffs around hazards.

A zone is active over a range of plan indices. Mooring watch circles open
after the deploy item and close at the recover item. Hazards are active for
the whole cruise.
"""

from dataclasses import dataclass
from typing import Literal

from modcruise import geo
from modcruise.models import (
    Hazard,
    Item,
    Mooring,
    Plan,
    Position,
    Station,
    Tow,
    WeatherBlock,
    ZoneMode,
)

What = Literal["position", "tow", "leg"]


@dataclass
class Zone:
    source_id: str
    name: str
    center: Position | None
    line: list[Position] | None
    radius_nm: float
    mode: ZoneMode
    active_from: int
    active_to: int


@dataclass
class Violation:
    zone: Zone
    item_id: str
    what: What
    distance_nm: float
    mode: ZoneMode

    @property
    def key(self) -> str:
        """Stable identity of a violation across recomputations: zone, item, and what."""
        return f"{self.zone.source_id}:{self.item_id}:{self.what}"


def new_hard_violations(before: list[Violation], after: list[Violation]) -> list[Violation]:
    """Hard violations in ``after`` whose key is not in ``before``.

    An edit is refused only for the hard violations it introduces; ones that
    were already present stay as warnings and block nothing.
    """
    seen = {v.key for v in before}
    return [v for v in after if v.mode == "hard" and v.key not in seen]


def active_zones(plan: Plan) -> list[Zone]:
    """Zones with their active index ranges, in plan order."""
    items = plan.items
    n = len(items)
    zones: list[Zone] = []
    for i, it in enumerate(items):
        if isinstance(it, Mooring):
            radius = (
                plan.params.mooring.watch_radius_nm
                if it.watch_radius_nm is None
                else it.watch_radius_nm
            )
            mode = plan.params.mooring.zone_mode if it.zone_mode is None else it.zone_mode
            if it.action == "deploy":
                end = n
                for j in range(i + 1, n):
                    other = items[j]
                    if (
                        isinstance(other, Mooring)
                        and other.action == "recover"
                        and other.mooring_id == it.mooring_id
                    ):
                        end = j
                        break
                zones.append(Zone(it.id, it.name, it.position, None, radius, mode, i + 1, end))
            else:
                has_deploy = any(
                    isinstance(o, Mooring)
                    and o.action == "deploy"
                    and o.mooring_id == it.mooring_id
                    for o in items[:i]
                )
                if not has_deploy:
                    zones.append(Zone(it.id, it.name, it.position, None, radius, mode, 0, i))
        elif isinstance(it, Hazard):
            radius = plan.params.hazard.standoff_nm if it.standoff_nm is None else it.standoff_nm
            mode = plan.params.hazard.zone_mode if it.zone_mode is None else it.zone_mode
            if len(it.points) == 1:
                zones.append(Zone(it.id, it.name, it.points[0], None, radius, mode, 0, n))
            else:
                zones.append(Zone(it.id, it.name, None, list(it.points), radius, mode, 0, n))
    return zones


def _pt(p: Position) -> tuple[float, float]:
    return (p.lat, p.lon)


def _zone_point_distance(z: Zone, p: Position) -> float:
    if z.center is not None:
        return geo.distance_nm(z.center.lat, z.center.lon, p.lat, p.lon)
    assert z.line is not None
    return min(
        geo.point_segment_distance_nm(_pt(p), _pt(a), _pt(b))
        for a, b in zip(z.line[:-1], z.line[1:], strict=True)
    )


def _zone_segment_distance(z: Zone, a: Position, b: Position) -> float:
    if z.center is not None:
        return geo.point_segment_distance_nm(_pt(z.center), _pt(a), _pt(b))
    assert z.line is not None
    return min(
        geo.segment_segment_distance_nm(_pt(a), _pt(b), _pt(c), _pt(d))
        for c, d in zip(z.line[:-1], z.line[1:], strict=True)
    )


def _arrive_depart(it: Item) -> tuple[Position | None, Position | None]:
    if isinstance(it, Tow):
        return it.start, it.end
    if isinstance(it, Hazard | WeatherBlock):
        return None, None
    return it.position, it.position


def check_zones(plan: Plan) -> list[Violation]:
    """Find stations, tow lines, and route legs inside active zones.

    The route leg to an item starts at the previous geolocated item in plan
    order. The leg that starts at a zone's own mooring is not checked.
    """
    items = plan.items
    # previous geolocated item (index, depart position) for every index
    prev: list[tuple[int, Position] | None] = []
    last: tuple[int, Position] | None = None
    for k, it in enumerate(items):
        prev.append(last)
        _, depart = _arrive_depart(it)
        if depart is not None:
            last = (k, depart)

    out: list[Violation] = []
    for z in active_zones(plan):
        for k in range(z.active_from, z.active_to):
            it = items[k]
            arrive, _ = _arrive_depart(it)
            if arrive is None:
                continue
            if isinstance(it, Station | Mooring):
                d = _zone_point_distance(z, it.position)
                if d < z.radius_nm:
                    out.append(Violation(z, it.id, "position", d, z.mode))
            if isinstance(it, Tow):
                d = _zone_segment_distance(z, it.start, it.end)
                if d < z.radius_nm:
                    out.append(Violation(z, it.id, "tow", d, z.mode))
            p = prev[k]
            if p is not None and items[p[0]].id != z.source_id:
                d = _zone_segment_distance(z, p[1], arrive)
                if d < z.radius_nm:
                    out.append(Violation(z, it.id, "leg", d, z.mode))
    return out
