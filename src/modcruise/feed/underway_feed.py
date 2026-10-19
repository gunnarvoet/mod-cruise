"""Position feed through the user's ``underway`` package.

Each cycle syncs the ship's GPS source, parses only the newest raw file through
the source's own parser (``underway.Cruise.read`` would concatenate every file
of the cruise), and yields the last record when its time is newer than the
last one yielded. This is the only module of ``modcruise`` that imports
``underway``. The package is not a declared dependency: ``underway_src`` names
its ``src`` directory and is inserted into ``sys.path`` before the import.
"""

import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

from modcruise.feed import MS_TO_KN, PositionRecord

log = logging.getLogger("modcruise.feed")


def import_underway(underway_src: Path | None):
    """Import ``underway``, inserting ``underway_src`` into ``sys.path`` first when given."""
    if underway_src is not None and str(underway_src) not in sys.path:
        sys.path.insert(0, str(underway_src))
    try:
        import underway
    except ImportError as e:
        raise RuntimeError(
            "underway not importable; set [feed] underway_src to the underway src directory "
            f"(tried: {underway_src or 'none'})"
        ) from e
    return underway


def _value(ds, name: str, i: int, scale: float = 1.0) -> float | None:
    if name not in ds:
        return None
    v = float(ds[name].values[i])
    return None if v != v else v * scale


async def poll(
    ship: str,
    cruise_id: str,
    local_dir: Path,
    mount_root: Path,
    source: str = "gps",
    interval_s: float = 30.0,
    stale_after_s: float = 60.0,
    underway_src: Path | None = None,
    sleep=asyncio.sleep,
    now=lambda: datetime.now(UTC),
) -> AsyncIterator[PositionRecord]:
    """Yield the newest GPS record from ``underway`` every ``interval_s`` seconds."""
    underway = import_underway(underway_src)
    cruise = underway.Cruise(ship, cruise_id, local_dir, mount_root=mount_root)
    src = cruise.sources[source]
    last_time: datetime | None = None
    first = True
    while True:
        # the share copy and the netCDF parse block, so they run off the event loop
        try:
            await asyncio.to_thread(cruise.sync, source)
        except Exception as e:  # SyncError, OSError: keep going with what is on disk
            log.warning("underway sync failed: %s", e)
        rec = await asyncio.to_thread(_newest, cruise, src, source)
        if first and rec is not None:
            age = (now() - rec.time).total_seconds()
            if age > stale_after_s:
                print(
                    f"warning: newest underway record is {age:.0f} s old, past stale_after_s",
                    file=sys.stderr,
                )
        first = False
        if rec is not None and (last_time is None or rec.time > last_time):
            last_time = rec.time
            yield rec
        await sleep(interval_s)


def _newest(cruise, src, source: str) -> PositionRecord | None:
    raw_dir = Path(cruise.path(source, "raw"))
    files = sorted(f for f in raw_dir.glob(src.pattern) if f.is_file())
    if not files:
        return None
    newest = files[-1]
    try:
        ds = src.parser([newest])
    except Exception as e:
        log.warning("%s: not parsed (%r)", newest.name, e)
        return None
    n = ds.sizes.get("time", 0)
    if n == 0 or "lat" not in ds or "lon" not in ds:
        return None
    i = n - 1
    t = ds["time"].values[i].astype("datetime64[us]").astype("int64")
    lat, lon = _value(ds, "lat", i), _value(ds, "lon", i)
    if lat is None or lon is None:
        return None
    return PositionRecord(
        time=datetime.fromtimestamp(int(t) / 1e6, tz=UTC),
        lat=lat,
        lon=lon,
        sog_kn=_value(ds, "sog", i, MS_TO_KN),
        cog=_value(ds, "cog", i),
        heading=_value(ds, "heading", i),
        depth_m=None,
        source=f"underway:{newest.name}",
    )
