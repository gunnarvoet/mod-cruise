"""Geodesy and coordinate formatting.

Distances are in nautical miles, angles in degrees. Points passed to the
segment functions are ``(lat, lon)`` tuples.
"""

import math
import re
from typing import Literal

import numpy as np

EARTH_RADIUS_KM = 6371.0
KM_PER_NM = 1.852
NM_PER_DEG = 60.0

CoordFormat = Literal["dm", "decimal"]
Point = tuple[float, float]


def normalize_lon(lon: float) -> float:
    """Wrap a longitude into ``[-180, 180)``.

    Parameters
    ----------
    lon : float
        Longitude in degrees, any range.

    Returns
    -------
    float
        Longitude in ``[-180, 180)``; ``180`` maps to ``-180``. A value already
        in range is returned as is, so it keeps its exact decimal.
    """
    if -180.0 <= lon < 180.0:
        return lon
    return ((lon + 180.0) % 360.0) - 180.0


def normalize_lons(lons) -> np.ndarray:
    """`normalize_lon` over an array: a new float array in ``[-180, 180)``.

    Values already in range are copied as they are, so they keep their exact decimal;
    only the others are wrapped. One pass over a 86400-node axis instead of a Python
    call per node.
    """
    out = np.array(lons, dtype=float)
    wrap = (out < -180.0) | (out >= 180.0)
    out[wrap] = ((out[wrap] + 180.0) % 360.0) - 180.0
    return out


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points in nautical miles.

    Uses the haversine formula with an Earth radius of 6371.0 km.

    Parameters
    ----------
    lat1, lon1 : float
        First point in degrees.
    lat2, lon2 : float
        Second point in degrees.

    Returns
    -------
    float
        Distance in nautical miles.

    Examples
    --------
    >>> round(distance_nm(0, 0, 1, 0), 2)
    60.04
    """
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    km = 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))
    return km / KM_PER_NM


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial great-circle bearing from the first point to the second.

    Returns
    -------
    float
        Bearing in degrees clockwise from north, in ``[0, 360)``.
    """
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlam = math.radians(lon2 - lon1)
    x = math.sin(dlam) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlam)
    return math.degrees(math.atan2(x, y)) % 360.0


def destination(lat: float, lon: float, bearing_deg: float, distance_nm: float) -> Point:
    """Point reached from ``(lat, lon)`` along an initial bearing for a distance.

    Spherical Earth of radius 6371.0 km.

    Returns
    -------
    tuple of float
        ``(lat, lon)`` in degrees, longitude in ``[-180, 180)``.
    """
    delta = distance_nm * KM_PER_NM / EARTH_RADIUS_KM
    phi1 = math.radians(lat)
    lam1 = math.radians(lon)
    theta = math.radians(bearing_deg)
    phi2 = math.asin(
        math.sin(phi1) * math.cos(delta) + math.cos(phi1) * math.sin(delta) * math.cos(theta)
    )
    lam2 = lam1 + math.atan2(
        math.sin(theta) * math.sin(delta) * math.cos(phi1),
        math.cos(delta) - math.sin(phi1) * math.sin(phi2),
    )
    return math.degrees(phi2), normalize_lon(math.degrees(lam2))


def intermediate(lat1: float, lon1: float, lat2: float, lon2: float, fraction: float) -> Point:
    """Point a fraction of the way along the great circle from the first point to the second.

    Returns
    -------
    tuple of float
        ``(lat, lon)`` in degrees. Coincident end points return the first point.
    """
    phi1, lam1 = math.radians(lat1), math.radians(lon1)
    phi2, lam2 = math.radians(lat2), math.radians(lon2)
    a = math.sin((phi2 - phi1) / 2) ** 2
    a += math.cos(phi1) * math.cos(phi2) * math.sin((lam2 - lam1) / 2) ** 2
    delta = 2 * math.asin(math.sqrt(a))
    if delta == 0.0:
        return lat1, lon1
    wa = math.sin((1 - fraction) * delta) / math.sin(delta)
    wb = math.sin(fraction * delta) / math.sin(delta)
    x = wa * math.cos(phi1) * math.cos(lam1) + wb * math.cos(phi2) * math.cos(lam2)
    y = wa * math.cos(phi1) * math.sin(lam1) + wb * math.cos(phi2) * math.sin(lam2)
    z = wa * math.sin(phi1) + wb * math.sin(phi2)
    lat = math.degrees(math.atan2(z, math.hypot(x, y)))
    return lat, normalize_lon(math.degrees(math.atan2(y, x)))


def _format_dm(value: float, pos: str, neg: str, deg_width: int) -> str:
    hemi = pos if value >= 0 else neg
    value = abs(value)
    deg = int(value)
    minutes = (value - deg) * 60.0
    if round(minutes, 2) >= 60.0:
        deg += 1
        minutes = 0.0
    return f"{deg:0{deg_width}d}° {minutes:05.2f}' {hemi}"


def format_lat(lat: float, fmt: CoordFormat) -> str:
    """Format a latitude as degrees and decimal minutes or decimal degrees.

    Examples
    --------
    >>> format_lat(35.2067, "dm")
    "35° 12.40' N"
    >>> format_lat(35.2067, "decimal")
    '35.2067'
    """
    if fmt == "decimal":
        return f"{lat:.4f}"
    return _format_dm(lat, "N", "S", 2)


def format_lon(lon: float, fmt: CoordFormat) -> str:
    """Format a longitude as degrees and decimal minutes or decimal degrees.

    Degrees are zero-padded to three digits in the ``dm`` format.

    Examples
    --------
    >>> format_lon(-28.6683, "dm")
    "028° 40.10' W"
    """
    if fmt == "decimal":
        return f"{lon:.4f}"
    return _format_dm(lon, "E", "W", 3)


_HEMI = {"N": 1, "S": -1, "E": 1, "W": -1}


def parse_coord(text: str) -> float:
    """Parse a coordinate string to decimal degrees.

    Accepts decimal degrees (``"-28.6683"``), degrees and decimal minutes with
    an optional hemisphere letter (``"35 12.4 N"``, ``"35°12.4'N"``,
    ``"028 40.10 W"``), and decimal degrees with a hemisphere (``"28.5 S"``).

    Raises
    ------
    ValueError
        If the text is not a coordinate.
    """
    cleaned = re.sub(r"[°'′\"]", " ", text.strip().upper())
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*(\d+(?:\.\d+)?)?\s*([NSEW])?\s*", cleaned)
    if m is None:
        raise ValueError(f"not a coordinate: {text!r}")
    deg = float(m.group(1))
    minutes = float(m.group(2)) if m.group(2) is not None else 0.0
    if m.group(2) is not None:
        if not deg.is_integer():
            raise ValueError(f"fractional degrees with minutes: {text!r}")
        if not 0.0 <= minutes < 60.0:
            raise ValueError(f"minutes out of range: {text!r}")
    sign = -1.0 if m.group(1).startswith("-") else 1.0  # "-0 30" keeps its sign
    value = abs(deg) + minutes / 60.0
    if m.group(3) is not None:
        sign = sign * _HEMI[m.group(3)]
    return sign * value


def _wrap_dlon(d: float) -> float:
    """A longitude difference folded into [-180, 180), so 179.9 to -179.9 is 0.2, not -359.8."""
    return ((d + 180.0) % 360.0) - 180.0


def _mid_lon(a: float, b: float) -> float:
    """The longitude halfway from ``a`` to ``b`` along the short way round."""
    return normalize_lon(a + _wrap_dlon(b - a) / 2.0)


def _flat(points: list[Point], lat0: float, lon0: float) -> list[tuple[float, float]]:
    k = math.cos(math.radians(lat0)) * NM_PER_DEG
    return [(_wrap_dlon(lon - lon0) * k, (lat - lat0) * NM_PER_DEG) for lat, lon in points]


def _point_segment_xy(p, a, b) -> float:
    px, py = p
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 == 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _segments_cross(a, b, c, d) -> bool:
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    return (o1 * o2 < 0) and (o3 * o4 < 0)


def point_segment_distance_nm(p: Point, a: Point, b: Point) -> float:
    """Distance from a point to a segment, in nautical miles.

    Uses a local flat projection about the segment midpoint, adequate for
    distances of tens of nautical miles.

    Parameters
    ----------
    p, a, b : tuple of float
        ``(lat, lon)`` of the point and the segment ends.
    """
    lat0 = (a[0] + b[0]) / 2
    lon0 = _mid_lon(a[1], b[1])
    pp, aa, bb = _flat([p, a, b], lat0, lon0)
    return _point_segment_xy(pp, aa, bb)


def segment_segment_distance_nm(a: Point, b: Point, c: Point, d: Point) -> float:
    """Distance between segments ``ab`` and ``cd``, zero when they cross.

    Parameters
    ----------
    a, b, c, d : tuple of float
        ``(lat, lon)`` of the segment ends.
    """
    lat0 = (a[0] + b[0]) / 2
    lon0 = _mid_lon(a[1], b[1])
    aa, bb, cc, dd = _flat([a, b, c, d], lat0, lon0)
    # place d next to c, so a segment straddling the antipode of the frame stays in one piece
    k = math.cos(math.radians(lat0)) * NM_PER_DEG
    dd = (cc[0] + _wrap_dlon(d[1] - c[1]) * k, dd[1])
    if _segments_cross(aa, bb, cc, dd):
        return 0.0
    return min(
        _point_segment_xy(aa, cc, dd),
        _point_segment_xy(bb, cc, dd),
        _point_segment_xy(cc, aa, bb),
        _point_segment_xy(dd, aa, bb),
    )
