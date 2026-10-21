"""Exports of a schedule: CSV, netCDF, GeoJSON, KML.

GeoJSON and KML coordinates are in ``lon, lat`` order.
"""

import csv
from datetime import UTC, datetime
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import xarray as xr

from modcruise import geo
from modcruise.models import Hazard, Mooring, Plan, Position, Station, Tow
from modcruise.schedule import Schedule

CSV_COLUMNS = [
    "item_id",
    "name",
    "kind",
    "lat",
    "lon",
    "depth_m",
    "distance_nm",
    "steam_hours",
    "idle_hours",
    "leg_free_hours",
    "arrive_utc",
    "work_hours",
    "depart_utc",
    "frozen",
    "warnings",
]


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _depth(plan: Plan, item_id: str) -> float | None:
    it = plan.item(item_id)
    return it.depth if isinstance(it, Station | Mooring) else None


def to_csv(
    schedule: Schedule,
    path: Path,
    coord_format: geo.CoordFormat = "decimal",
    plan: Plan | None = None,
) -> None:
    """Write one row per scheduled item.

    The ``depth_m`` column is filled from ``plan`` for stations and moorings
    when a plan is given, else left empty.
    """
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for r in schedule.rows:
            pos = r.arrive_position
            depth = _depth(plan, r.item_id) if plan is not None else None
            w.writerow(
                {
                    "item_id": r.item_id,
                    "name": r.name,
                    "kind": r.kind,
                    "lat": "" if pos is None else geo.format_lat(pos.lat, coord_format),
                    "lon": "" if pos is None else geo.format_lon(pos.lon, coord_format),
                    "depth_m": "" if depth is None else f"{depth:.0f}",
                    "distance_nm": f"{r.distance_nm:.2f}",
                    "steam_hours": f"{r.steam_hours:.3f}",
                    "idle_hours": f"{r.idle_hours:.3f}",
                    "leg_free_hours": f"{r.leg_free_hours:.3f}",
                    "arrive_utc": _iso(r.arrive),
                    "work_hours": f"{r.work_hours:.3f}",
                    "depart_utc": _iso(r.depart),
                    "frozen": str(r.frozen).lower(),
                    "warnings": ";".join(r.warnings),
                }
            )


def to_netcdf(schedule: Schedule, plan: Plan, path: Path) -> None:
    """Write the schedule as a dataset on dimension ``item``."""
    rows = schedule.rows
    n = len(rows)

    def _f(getter):
        return np.array([getter(r) for r in rows], dtype=float)

    lat = _f(lambda r: np.nan if r.arrive_position is None else r.arrive_position.lat)
    lon = _f(lambda r: np.nan if r.arrive_position is None else r.arrive_position.lon)
    depth = np.array(
        [np.nan if (d := _depth(plan, r.item_id)) is None else d for r in rows], dtype=float
    )
    ds = xr.Dataset(
        {
            "item_id": ("item", np.array([r.item_id for r in rows], dtype=str)),
            "name": ("item", np.array([r.name for r in rows], dtype=str)),
            "kind": ("item", np.array([r.kind for r in rows], dtype=str)),
            "lat": ("item", lat, {"units": "degrees_north"}),
            "lon": ("item", lon, {"units": "degrees_east"}),
            "depth_m": ("item", depth, {"units": "m", "positive": "down"}),
            "distance_nm": ("item", _f(lambda r: r.distance_nm), {"units": "nm"}),
            "steam_hours": ("item", _f(lambda r: r.steam_hours), {"units": "h"}),
            "idle_hours": ("item", _f(lambda r: r.idle_hours), {"units": "h"}),
            "leg_free_hours": ("item", _f(lambda r: r.leg_free_hours), {"units": "h"}),
            "arrive": (
                "item",
                np.array(
                    [
                        np.datetime64(r.arrive.astimezone(UTC).replace(tzinfo=None), "ns")
                        for r in rows
                    ]
                ),
            ),
            "work_hours": ("item", _f(lambda r: r.work_hours), {"units": "h"}),
            "depart": (
                "item",
                np.array(
                    [
                        np.datetime64(r.depart.astimezone(UTC).replace(tzinfo=None), "ns")
                        for r in rows
                    ]
                ),
            ),
            "frozen": ("item", np.array([r.frozen for r in rows], dtype=bool)),
        },
        coords={"item": np.arange(n)},
        attrs={
            "end": _iso(schedule.end),
            "margin_hours": np.nan if schedule.margin_hours is None else schedule.margin_hours,
        },
    )
    ds.to_netcdf(path)


def _coords(p: Position) -> list[float]:
    return [p.lon, p.lat]


def _route(schedule: Schedule) -> list[Position]:
    pts: list[Position] = []
    for r in schedule.rows:
        for p in (r.arrive_position, r.depart_position):
            if p is None:
                continue
            if pts and pts[-1] == p:
                continue
            pts.append(p)
    return pts


def to_geojson(schedule: Schedule, plan: Plan) -> dict:
    """Return a FeatureCollection of items, hazards, and the route."""
    by_id = {r.item_id: r for r in schedule.rows}
    features: list[dict] = []
    for it in plan.items:
        props: dict = {"id": it.id, "name": it.name, "kind": it.kind}
        r = by_id.get(it.id)
        if r is not None:
            props["arrive"] = _iso(r.arrive)
            props["depart"] = _iso(r.depart)
        if isinstance(it, Tow):
            geom = {"type": "LineString", "coordinates": [_coords(it.start), _coords(it.end)]}
        elif isinstance(it, Hazard):
            if len(it.points) == 1:
                geom = {"type": "Point", "coordinates": _coords(it.points[0])}
            else:
                geom = {"type": "LineString", "coordinates": [_coords(p) for p in it.points]}
        elif hasattr(it, "position"):
            geom = {"type": "Point", "coordinates": _coords(it.position)}
        else:
            continue
        features.append({"type": "Feature", "geometry": geom, "properties": props})
    features.append(
        {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [_coords(p) for p in _route(schedule)],
            },
            "properties": {"id": "route", "name": "route", "kind": "route"},
        }
    )
    return {"type": "FeatureCollection", "features": features}


def _kml_coords(points: list[Position]) -> str:
    return " ".join(f"{p.lon:.4f},{p.lat:.4f},0" for p in points)


def to_kml(schedule: Schedule, plan: Plan) -> str:
    """Return a KML document with one Placemark per feature of :func:`to_geojson`."""
    fc = to_geojson(schedule, plan)
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
    ]
    for f in fc["features"]:
        props = f["properties"]
        name = props["name"]
        if "arrive" in props:
            name = f"{name} {props['arrive']}"
        geom = f["geometry"]
        pts = [
            Position(lat=c[1], lon=c[0])
            for c in ([geom["coordinates"]] if geom["type"] == "Point" else geom["coordinates"])
        ]
        tag = "Point" if geom["type"] == "Point" else "LineString"
        parts.append(
            f"<Placemark><name>{escape(name)}</name>"
            f"<{tag}><coordinates>{_kml_coords(pts)}</coordinates></{tag}></Placemark>"
        )
    parts.append("</Document></kml>")
    return "\n".join(parts)
