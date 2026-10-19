"""The position log: one CSV per UTC day under ``track/``, plus GeoJSON and netCDF views.

Columns: ``time,lat,lon,sog_kn,cog,heading,depth_m,source``. Files are opened in
append mode on every write, so a restart continues the day's file.
"""

import csv
import logging
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from modcruise.feed import PositionRecord, iso_z

log = logging.getLogger("modcruise.track")

COLUMNS = ("time", "lat", "lon", "sog_kn", "cog", "heading", "depth_m", "source")


def day_file(track_dir: Path, t: datetime) -> Path:
    return Path(track_dir) / f"{iso_z(t)[:10]}.csv"


def append_record(track_dir: Path, rec: PositionRecord) -> Path:
    """Append one record to its UTC day file, writing the header when the file is new."""
    path = day_file(track_dir, rec.time)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    d = rec.to_dict()
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(COLUMNS)
        w.writerow(["" if d[c] is None else d[c] for c in COLUMNS])
    return path


def read_track(path: Path) -> list[PositionRecord]:
    """Read one track CSV, skipping rows that do not parse (a truncated line after a crash)."""
    out: list[PositionRecord] = []
    bad = 0
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            try:
                out.append(PositionRecord.from_dict(row))
            except (KeyError, TypeError, ValueError):
                bad += 1
    if bad:
        log.warning("%s: %d unreadable row(s) skipped", Path(path).name, bad)
    return out


_cache: dict[Path, tuple[tuple[int, int], list[PositionRecord]]] = {}
"""Parsed day files keyed by path, with the (mtime_ns, size) they were parsed at."""


def _read_cached(path: Path) -> list[PositionRecord]:
    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _cache.get(path)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    records = read_track(path)
    _cache[path] = (stamp, records)
    return records


def read_all(track_dir: Path, since: datetime | None = None) -> list[PositionRecord]:
    """Every record in the day files, in file order, from ``since`` on when given.

    Day files are parsed again only when their size or mtime changed, so a page
    load after weeks at sea re-reads today's file alone.
    """
    out: list[PositionRecord] = []
    track_dir = Path(track_dir)
    if not track_dir.is_dir():
        return out
    for p in sorted(track_dir.glob("????-??-??.csv")):
        if since is not None and p.stem < iso_z(since)[:10]:
            continue
        out.extend(r for r in _read_cached(p) if since is None or r.time >= since)
    return out


def to_geojson(records: list[PositionRecord], max_points: int = 5000) -> dict:
    """The track as a GeoJSON ``Feature``, decimated by a uniform stride beyond ``max_points``."""
    if len(records) < 2:
        return {
            "type": "Feature",
            "properties": {"count": len(records), "start": None, "end": None},
            "geometry": {"type": "MultiLineString", "coordinates": []},
        }
    stride = max(1, -(-len(records) // max_points))
    picked = records[::stride]
    if picked[-1] is not records[-1]:
        picked.append(records[-1])
    props = {"count": len(records), "start": iso_z(records[0].time), "end": iso_z(records[-1].time)}
    return {
        "type": "Feature",
        "properties": props,
        "geometry": {"type": "LineString", "coordinates": [[r.lon, r.lat] for r in picked]},
    }


def to_netcdf(records: Iterable[PositionRecord], path: Path) -> None:
    """Write the records as netCDF with ``time`` as the dimension."""
    import numpy as np
    import xarray as xr

    recs = list(records)

    def col(name):
        values = [getattr(r, name) for r in recs]
        return ("time", np.array([np.nan if v is None else v for v in values], dtype=float))

    ds = xr.Dataset(
        {
            "lat": col("lat"),
            "lon": col("lon"),
            "sog_kn": col("sog_kn"),
            "cog": col("cog"),
            "heading": col("heading"),
            "depth_m": col("depth_m"),
            "source": ("time", np.array([r.source for r in recs], dtype=str)),
        },
        coords={"time": np.array([np.datetime64(r.time.replace(tzinfo=None), "us") for r in recs])},
    )
    ds["lat"].attrs = {"units": "degrees_north"}
    ds["lon"].attrs = {"units": "degrees_east"}
    ds["sog_kn"].attrs = {"long_name": "speed over ground", "units": "knots"}
    ds["cog"].attrs = {"long_name": "course over ground", "units": "degrees true"}
    ds["heading"].attrs = {"units": "degrees true"}
    ds["depth_m"].attrs = {"long_name": "water depth", "units": "m", "positive": "down"}
    ds.to_netcdf(path)
