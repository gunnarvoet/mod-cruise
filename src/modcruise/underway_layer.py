"""The ``underway-layer`` producer: underway variables on the ship track as a track layer.

Every ``interval_s`` seconds the producer syncs the GPS and the listed sources
through the user's ``underway`` package, reads their full records, bins positions
and variables to ``bin_s``, and writes the result with `publish_track`. It runs as
its own process, so a crash or a long first read never touches the server.

A sync failure, a source that fails to read, and a listed variable a source does
not have are logged and the cycle goes on with what it has. Nothing is written
when there is no GPS data, the layers folder is missing (an unmounted share), or
the write fails; the next cycle tries again. The folder is never created here, so
with the share unmounted nothing lands on local disk under the mountpoint.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from modcruise.feed.underway_feed import import_underway
from modcruise.models import UnderwayLayerConfig
from modcruise.publish import publish_track, resolve_layers_dir
from modcruise.trackfile import TrackInfo

log = logging.getLogger("modcruise.underway_layer")

POSITION_ATTRS = {
    "lat": {"long_name": "latitude", "units": "degrees_north"},
    "lon": {"long_name": "longitude", "units": "degrees_east"},
}


def _n(ds: xr.Dataset) -> int:
    return ds.sizes.get("time", 0) if "time" in ds.coords else 0


def _series(ds: xr.Dataset, name: str) -> pd.Series:
    s = pd.Series(
        np.asarray(ds[name].values, dtype=float), index=pd.DatetimeIndex(ds["time"].values)
    )
    return s[s.index.notna()]


def _resample(s: pd.Series, freq: pd.Timedelta):
    # bins counted from the epoch line up across sources for any bin width
    return s.resample(freq, origin="epoch")


def _positions(gps: xr.Dataset, freq: pd.Timedelta) -> tuple[pd.Series, pd.Series]:
    """Bin means of latitude and longitude, longitude averaged as a unit vector."""
    if _n(gps) == 0 or "lat" not in gps or "lon" not in gps:
        empty = pd.Series([], index=pd.DatetimeIndex([], dtype="datetime64[ns]"), dtype=float)
        return empty, empty
    lat, lon = _series(gps, "lat"), _series(gps, "lon")
    good = lat.notna() & lon.notna()
    lat, lon = lat[good], lon[good]
    rad = np.deg2rad(lon)
    s = _resample(np.sin(rad), freq).mean()
    c = _resample(np.cos(rad), freq).mean()
    # a bin across the antimeridian averages to about 180, not to 0
    lon_b = (np.rad2deg(np.arctan2(s, c)) + 180.0) % 360.0 - 180.0
    return _resample(lat, freq).mean(), lon_b


def _skip(src: str, name: str, why: str, warned: set | None) -> None:
    """Log a skipped variable, once per ``(src, name)`` when ``warned`` is kept."""
    if warned is not None:
        if (src, name) in warned:
            return
        warned.add((src, name))
    log.warning("%s: %s, skipped", src, why)


def _variable(
    src: str, ds: xr.Dataset, name: str, freq: pd.Timedelta, warned: set | None
) -> tuple | None:
    """The bin medians of one variable and its attributes, or None to skip it."""
    if _n(ds) == 0:
        # no record yet (pump off, new source): the column stays, all NaN
        return pd.Series([], index=pd.DatetimeIndex([], dtype="datetime64[ns]"), dtype=float), {}
    if name not in ds:
        _skip(src, name, f"no variable {name}", warned)
        return None
    if ds[name].dims != ("time",) or ds[name].dtype.kind not in "iuf":
        _skip(src, name, f"{name} is not numeric on time", warned)
        return None
    attrs = {k: ds[name].attrs[k] for k in ("long_name", "units") if k in ds[name].attrs}
    return _resample(_series(ds, name), freq).median(), attrs


def build_track(
    gps: xr.Dataset,
    sources: dict[str, xr.Dataset],
    variables: dict[str, list[str]],
    bin_s: float,
    warned: set | None = None,
) -> xr.Dataset:
    """Bin positions and variables to ``bin_s`` seconds and join them on the bin time.

    Parameters
    ----------
    gps : Dataset
        ``lat`` and ``lon`` on ``time``.
    sources : dict of Dataset
        Source name to its record on ``time``.
    variables : dict of list of str
        Source name to the variables taken from it. A source missing from
        ``sources`` is ignored.
    bin_s : float
        Bin width in seconds. Bins start at whole multiples of ``bin_s`` from the
        epoch and are labeled with their start.
    warned : set, optional
        ``(source, variable)`` pairs already warned about as skipped. A pair is
        logged once and added; without the set every skip is logged.

    Returns
    -------
    Dataset
        ``lat``, ``lon`` (bin means, longitude in [-180, 180)) and the variables
        (bin medians) on ``time``, only bins with a position. A source without any
        record gives an all-NaN variable; a listed variable a source with a record
        does not have is logged and left out. ``long_name`` and ``units`` are kept.
    """
    freq = pd.Timedelta(seconds=bin_s)
    lat, lon = _positions(gps, freq)
    columns = {"lat": lat, "lon": lon}
    attrs = dict(POSITION_ATTRS)
    for src, names in variables.items():
        if src not in sources:
            continue
        for name in names:
            got = _variable(src, sources[src], name, freq, warned)
            if got is not None:
                columns[name], attrs[name] = got
    frame = pd.concat(columns, axis=1, join="outer").dropna(subset=["lat", "lon"])
    t = frame.index.values.astype("datetime64[ns]")
    return xr.Dataset(
        {k: ("time", frame[k].to_numpy(dtype=float), attrs[k]) for k in frame.columns},
        coords={"time": t},
    )


def _sidecar_vars(cfg: UnderwayLayerConfig, ds: xr.Dataset) -> dict[str, dict]:
    """Per variable title and unit from the attributes, each config key over them."""
    out = {}
    for v in ds.data_vars:
        if v in ("lat", "lon"):
            continue
        style = {"title": ds[v].attrs.get("long_name"), "unit": ds[v].attrs.get("units")}
        if v in cfg.vars:
            style.update(cfg.vars[v].model_dump(exclude_none=True))
        out[str(v)] = style
    return out


def _cycle(
    cfg: UnderwayLayerConfig, cruise, layers_dir: Path, warned: set | None = None
) -> tuple[TrackInfo | None, str]:
    """One cycle; returns the written track or None, and the line to report.

    ``layers_dir`` is the layers folder itself, already resolved.
    """
    names = list(dict.fromkeys([cfg.gps, *cfg.sources]))
    try:
        cruise.sync(*names)
    except Exception as e:  # SyncError, OSError: keep going with what is on disk
        log.warning("underway sync failed: %s", e)
    if not layers_dir.is_dir():
        # an unmounted share: publish_track would make the folder on local disk
        return None, f"nothing written: layers folder {layers_dir} missing"
    data = {}
    for name in names:
        try:
            data[name] = cruise.read(name)
        except Exception as e:
            log.warning("%s: not read (%s)", name, e)
    gps = data.get(cfg.gps)
    if gps is None:
        return None, f"nothing written: no GPS, source {cfg.gps} not read"
    sources = {k: data[k] for k in cfg.sources if k in data}
    variables = {k: cfg.sources[k] for k in sources}
    ds = build_track(gps, sources, variables, cfg.bin_s, warned)
    if ds.sizes["time"] == 0:
        return None, f"nothing written: no GPS positions in {cfg.gps}"
    vars = _sidecar_vars(cfg, ds)
    try:
        info = publish_track(
            ds,
            layers_dir,
            cfg.name,
            title=f"Underway {cfg.cruise_id}",
            gap_s=cfg.gap_s,
            vars=vars,
        )
    except Exception as e:
        log.error("%s not written: %s", cfg.name, e)
        return None, f"nothing written: {e}"
    last = info.time_range[1]
    return info, f"wrote {info.name}: {info.n} points to {last:%Y-%m-%d %H:%M} UTC"


def cycle(
    cfg: UnderwayLayerConfig, cruise, layers_dir: Path, warned: set | None = None
) -> TrackInfo | None:
    """Sync, read, bin, and write the track layer once.

    Parameters
    ----------
    cfg : UnderwayLayerConfig
        The ``[underway_layer]`` section.
    cruise : underway.Cruise
        Anything with ``sync(*names)`` and ``read(name)``.
    layers_dir : Path
        The layers folder, or a cruise directory.
    warned : set, optional
        Skipped ``(source, variable)`` pairs already logged; see `build_track`.

    Returns
    -------
    TrackInfo or None
        None when there is no GPS data, the layers folder does not exist, or the
        write failed.
    """
    return _cycle(cfg, cruise, resolve_layers_dir(layers_dir), warned)[0]


def _print(line: str) -> None:
    print(line, flush=True)


async def run(
    cfg: UnderwayLayerConfig,
    layers_dir: Path,
    once: bool = False,
    sleep=asyncio.sleep,
    make_cruise: Callable[[UnderwayLayerConfig], object] | None = None,
    report: Callable[[str], None] = _print,
) -> TrackInfo | None:
    """Run cycles every ``interval_s`` seconds, or one with ``once``.

    Parameters
    ----------
    cfg : UnderwayLayerConfig
        The ``[underway_layer]`` section, paths already resolved.
    layers_dir : Path
        The layers folder, or a cruise directory.
    once : bool
        Run one cycle and return its result.
    sleep : coroutine function
        Waits between cycles; a test passes a fake.
    make_cruise : callable, optional
        Builds the cruise from ``cfg``; by default ``underway.Cruise`` imported
        through ``underway_src``.
    report : callable
        Gets one line per cycle: what was written or why nothing was, and the
        time the cycle took.

    Raises
    ------
    RuntimeError
        When ``underway`` cannot be imported.
    ValueError
        When the ship has no source of a configured name.
    """
    if make_cruise is None:
        underway = import_underway(cfg.underway_src, section="underway_layer")
        cruise = underway.Cruise(cfg.ship, cfg.cruise_id, cfg.local_dir, mount_root=cfg.mount_root)
    else:
        cruise = make_cruise(cfg)
    known = getattr(cruise, "sources", None)
    if known is not None:
        unknown = [n for n in dict.fromkeys([cfg.gps, *cfg.sources]) if n not in known]
        if unknown:
            raise ValueError(
                f"underway ship {cfg.ship} has no source {', '.join(unknown)}; "
                f"choose from {', '.join(sorted(known))}"
            )
    warned: set[tuple[str, str]] = set()  # a skipped variable is logged once per process
    folder = resolve_layers_dir(layers_dir)
    while True:
        t0 = time.monotonic()
        try:
            # the share copy and the parse block, so they run off the event loop
            info, line = await asyncio.to_thread(_cycle, cfg, cruise, folder, warned)
        except Exception as e:
            if once:
                raise
            # an odd dataset must not end the producer; the next cycle tries again
            log.exception("cycle failed")
            info, line = None, f"nothing written: {e}"
        report(f"{line} ({time.monotonic() - t0:.1f} s)")
        if once:
            return info
        await sleep(cfg.interval_s)
