"""Sun elevation for the daylight check and the daylight band of the time budget.

Light means the sun stands above a threshold elevation, civil twilight
(-6 degrees) by default, so the window includes the first and last light
around sunrise and sunset.
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from astral import Observer
from astral import sun as _astral_sun

from modcruise import geo

STEP = timedelta(minutes=10)
"""Sampling step for light checks and the per-day light bands."""

BISECT = 5
"""Halvings of ``STEP`` that refine a crossing, to under 20 s."""

HORIZON = -0.833
"""Geometric elevation of the sun's center at sunrise and sunset: upper limb on the
horizon, with standard refraction."""

Where = Callable[[datetime], tuple[float, float]]
"""Ship position ``(lat, lon)`` at a time."""


def fixed(lat: float, lon: float) -> Where:
    """A position that does not move."""
    return lambda t: (lat, lon)


def elevation(lat: float, lon: float, t: datetime) -> float:
    """Sun elevation in degrees above the horizon, refraction included."""
    return float(_astral_sun.elevation(Observer(lat, lon), t))


def is_light(lat: float, lon: float, t: datetime, min_elevation: float) -> bool:
    return elevation(lat, lon, t) >= min_elevation


def dark_between(
    a: tuple[float, float],
    b: tuple[float, float],
    t0: datetime,
    t1: datetime,
    min_elevation: float,
) -> bool:
    """Whether the sun drops below the threshold anywhere from ``t0`` to ``t1``.

    The position moves along the great circle from ``a`` to ``b`` as
    ``(lat, lon)``, for tows; a station passes the same position twice.
    An inverted interval is checked from ``t1`` to ``t0``.
    """
    if t1 < t0:
        a, b, t0, t1 = b, a, t1, t0
    span = (t1 - t0).total_seconds()
    n = max(1, int(span // STEP.total_seconds()))
    for i in range(n + 1):
        f = i / n
        lat, lon = geo.intermediate(a[0], a[1], b[0], b[1], f)
        if not is_light(lat, lon, t0 + timedelta(seconds=f * span), min_elevation):
            return True
    return False


def _crossings(
    above: Callable[[float], bool],
) -> tuple[bool, list[tuple[float, bool]]]:
    """State at the start of the day and every change of ``above`` over the day.

    ``above`` takes a fraction of the day. Changes are found on the ``STEP``
    grid and refined by bisection; each is ``(fraction, new state)``.
    """
    n = int(timedelta(days=1) / STEP)
    first = prev = above(0.0)
    out: list[tuple[float, bool]] = []
    for i in range(1, n + 1):
        a, b = (i - 1) / n, i / n
        cur = above(b)
        if cur != prev:
            for _ in range(BISECT):
                mid = (a + b) / 2
                if above(mid) == cur:
                    b = mid
                else:
                    a = mid
            out.append(((a + b) / 2, cur))
        prev = cur
    return first, out


def light_bands(where: Where, day_start: datetime, min_elevation: float) -> list[list[float]]:
    """Fractions of the 24 h from ``day_start`` with the sun above the threshold.

    The sun is taken at ``where(t)``, so the bands follow a moving ship.
    Returns ``[from, to]`` pairs on a 0 to 1 scale; none in polar night,
    one ``[0, 1]`` in polar day.
    """

    def above(f: float) -> bool:
        t = day_start + timedelta(days=f)
        return is_light(*where(t), t, min_elevation)

    lit, changes = _crossings(above)
    bands: list[list[float]] = []
    start = 0.0 if lit else None
    for f, cur in changes:
        if cur:
            start = f
        elif start is not None:
            bands.append([start, f])
            start = None
    if start is not None:
        bands.append([start, 1.0])
    return bands


def rise_set(where: Where, day_start: datetime) -> dict[str, list[float]]:
    """Sunrise and sunset in the 24 h from ``day_start``, as fractions of the day.

    Crossings of ``HORIZON`` at ``where(t)``. Lists, since polar days have
    none and a day can hold two of one kind when the sun moves fast in
    longitude.
    """

    def above(f: float) -> bool:
        t = day_start + timedelta(days=f)
        lat, lon = where(t)
        return _astral_sun.elevation(Observer(lat, lon), t, with_refraction=False) >= HORIZON

    out: dict[str, list[float]] = {"rise": [], "set": []}
    for f, cur in _crossings(above)[1]:
        out["rise" if cur else "set"].append(f)
    return out
