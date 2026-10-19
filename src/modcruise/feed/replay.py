"""Replay a recorded track at any speed, for tests and demonstrations."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from modcruise.feed import MS_TO_KN, PositionRecord


def _load(path: Path) -> list[PositionRecord]:
    if path.suffix.lower() == ".nc":
        return _load_netcdf(path)
    from modcruise.track import read_track

    return read_track(path)


def _load_netcdf(path: Path) -> list[PositionRecord]:
    """A netCDF with ``time``, ``lat``, ``lon`` and optional ``sog`` (m/s), ``cog``, ``heading``."""
    import numpy as np
    import xarray as xr

    with xr.open_dataset(path) as ds:
        ds = ds.load()
    n = ds.sizes["time"]
    times = ds["time"].values.astype("datetime64[us]").astype("int64")
    lat, lon = ds["lat"].values, ds["lon"].values

    def col(name, scale=1.0):
        if name not in ds:
            return [None] * n
        v = np.asarray(ds[name].values, dtype=float) * scale
        return [None if np.isnan(x) else float(x) for x in v]

    sog, cog, hdg = col("sog", MS_TO_KN), col("cog"), col("heading")
    out = []
    for i in range(n):
        t = datetime.fromtimestamp(times[i] / 1e6, tz=UTC)
        if np.isnan(lat[i]) or np.isnan(lon[i]):
            continue
        src = f"replay:{path.name}"
        rec = PositionRecord(t, float(lat[i]), float(lon[i]), sog[i], cog[i], hdg[i], None, src)
        out.append(rec)
    return out


async def replay(
    path: Path,
    speed: float = 1.0,
    start: datetime | None = None,
    loop: bool = False,
    sleep=asyncio.sleep,
) -> AsyncIterator[PositionRecord]:
    """Yield the recorded records with their recorded times, paced by ``speed``.

    Parameters
    ----------
    path : Path
        A track CSV in the position log format, or a netCDF file.
    speed : float
        Playback factor. The wait between records is the recorded gap over ``speed``.
    start : datetime, optional
        Records before this time are skipped.
    loop : bool
        Start over at the end instead of stopping.
    sleep : coroutine function
        Replaced in tests.
    """
    records = _load(Path(path))
    if start is not None:
        records = [r for r in records if r.time >= start]
    # Each pass of a loop is shifted by the file's span plus one gap, so record times
    # keep moving forward; the live state drops a time that is not newer.
    span = timedelta(0)
    if len(records) > 1:
        span = records[-1].time - records[0].time + (records[1].time - records[0].time)
    elif records:
        span = timedelta(seconds=1)
    offset = timedelta(0)
    while True:
        prev: datetime | None = None
        for rec in records:
            if prev is not None:
                gap = (rec.time - prev).total_seconds()
                if gap > 0:
                    await sleep(gap / speed)
            prev = rec.time
            yield rec if not offset else replace(rec, time=rec.time + offset)
        if not loop or not records:
            return
        offset += span
