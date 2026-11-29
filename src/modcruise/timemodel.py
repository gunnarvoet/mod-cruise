"""Work-time model for plan items.

All durations are in hours. The CTD cast model is piecewise: descent at the
descent speed down to the slow zone, the slow zone at the slow speed, and
the same on the way up with the slow zone optionally applied on ascent.
"""

from modcruise import geo
from modcruise.models import (
    CTDParams,
    Item,
    Mooring,
    Params,
    Port,
    Station,
    Tow,
    Waypoint,
    WeatherBlock,
    WorkBlock,
)


def cast_depth(block: WorkBlock, station_depth: float | None, p: CTDParams) -> float | None:
    """Resolve the cast depth of a CTD block.

    Parameters
    ----------
    block : WorkBlock
        The CTD block; its ``cast_depth`` wins when set.
    station_depth : float or None
        Water depth at the station in m, positive down.
    p : CTDParams
        Supplies ``bottom_altitude_m`` for a full-depth cast.

    Returns
    -------
    float or None
        Cast depth in m, or ``None`` when neither source is available.
    """
    if block.cast_depth is not None:
        return block.cast_depth
    if station_depth is None:
        return None
    return station_depth - p.bottom_altitude_m


def ctd_cast_hours(cast_depth: float, p: CTDParams, bottles: int | None = None) -> float:
    """Duration of one CTD cast in hours.

    .. math::

        t = t_\\mathrm{down} + t_\\mathrm{up} + n_b\\, t_b + t_\\mathrm{overhead}

    with the descent split at ``slow_zone_m`` above the cast depth.

    Parameters
    ----------
    cast_depth : float
        Cast depth in m.
    p : CTDParams
        Speeds, slow zone, bottle stop, and overhead.
    bottles : int, optional
        Number of bottle stops; defaults to ``p.bottles``.

    Examples
    --------
    >>> ctd_cast_hours(1000, CTDParams())
    1.2
    """
    n_bottles = p.bottles if bottles is None else bottles
    fast = max(cast_depth - p.slow_zone_m, 0.0)
    slow = cast_depth - fast
    down = fast / p.descent_m_per_min + slow / p.slow_m_per_min
    if p.slow_on_ascent:
        up = fast / p.ascent_m_per_min + slow / p.slow_m_per_min
    else:
        up = cast_depth / p.ascent_m_per_min
    minutes = down + up + n_bottles * p.bottle_stop_min + p.overhead_min
    return minutes / 60.0


def _block_hours(block: WorkBlock, station_depth: float | None, params: Params) -> float:
    if block.kind == "ctd":
        depth = cast_depth(block, station_depth, params.ctd)
        if depth is None:
            raise ValueError("CTD block has no cast depth and the station has no depth")
        if depth < 0:
            raise ValueError(f"cast depth is negative ({depth:.0f} m): depth above sea level")
        return ctd_cast_hours(depth, params.ctd, block.bottles)
    if block.kind == "micro":
        n = params.micro.profiles if block.profiles is None else block.profiles
        return n * params.micro.profile_min / 60.0
    if block.hours is None:
        raise ValueError("custom work block needs hours")
    return block.hours


def work_hours(item: Item, params: Params) -> float:
    """Total work time at an item in hours.

    Settle time is included for stations and moorings; ``extra_hours`` is
    included for every kind. Ports, waypoints, and hazards have no work.

    Raises
    ------
    ValueError
        For a CTD block with no resolvable cast depth or a negative one, and
        for a custom block without hours.
    """
    settle = params.settle_min / 60.0
    if isinstance(item, Station):
        hours = settle + sum(_block_hours(b, item.depth, params) for b in item.work)
    elif isinstance(item, Mooring):
        mp = params.mooring
        hours = settle + (mp.deploy_hours if item.action == "deploy" else mp.recover_hours)
    elif isinstance(item, Tow):
        speed = params.tow.speed_kn if item.tow_speed_kn is None else item.tow_speed_kn
        length = geo.distance_nm(item.start.lat, item.start.lon, item.end.lat, item.end.lon)
        hours = length / speed
        if item.towed:
            hours += params.tow.deploy_hours + params.tow.recover_hours
    elif isinstance(item, WeatherBlock):
        hours = item.hours
    elif isinstance(item, Port | Waypoint):
        hours = 0.0
    else:
        hours = 0.0
    return hours + item.extra_hours
