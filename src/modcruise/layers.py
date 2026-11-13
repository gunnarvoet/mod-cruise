"""The layer registry: the drop folder polled, grid files copied and opened, tiles served.

One `LayerRegistry` per server. `scan` is one synchronous pass over the folder and
runs in a worker thread; `poll_once` wraps it and publishes the ``layers`` event on
the event loop, where the subscriber queues live. Entries are replaced by
assignment, never mutated, so a request on another thread sees the old or the
new one.
"""

import asyncio
import gzip
import json
import os
import shutil
import sys
import threading
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import xarray as xr

from modcruise.grid import NAME_RE, GridFile, load_sidecar, parse_sel
from modcruise.gridtiles import (
    TRANSPARENT_TILE,
    SliceCache,
    grid_stops,
    render_tile,
    tile_intersects,
    value_at,
)
from modcruise.models import LayersConfig
from modcruise.trackfile import TRACK_CMAPS, TrackFile, is_track, load_track_sidecar

Status = Literal["preparing", "ready", "error"]


@dataclass(frozen=True)
class GridEntry:
    """One grid file as the registry knows it."""

    name: str
    status: Status
    error: str | None
    stamp: str
    dir: Path
    """The cache directory of this stamp, holding the rendered tiles."""
    file: GridFile | None
    copy_path: Path | None = None
    """The netCDF the entry was opened from: the cache copy, or the dropped file itself."""
    kind: Literal["grid", "track"] = "grid"
    track: TrackFile | None = None
    cache: dict = field(default_factory=dict, compare=False, repr=False)
    """Serialized track data, filled on first request. Two racing requests may both fill a
    key; they store equal values, so the last write wins harmlessly."""


def entry_payload(e: GridEntry) -> dict:
    """The JSON object of a grid or track entry for the layer list."""
    if e.kind == "track" and e.status == "ready" and e.track is not None:
        return _track_payload(e)
    if e.status != "ready" or e.file is None:
        return {
            "name": e.name,
            "kind": e.kind,
            "status": e.status,
            "error": e.error,
            "title": e.name,
        }
    i = e.file.info
    w, s, east, n = i.bounds
    footprint = None
    if i.footprint:
        footprint = {
            "type": "Polygon",
            "coordinates": [[[w, s], [east, s], [east, n], [w, n], [w, s]]],
        }
    return {
        "name": e.name,
        "kind": "grid",
        "status": "ready",
        "error": None,
        "title": i.title,
        "unit": i.unit,
        "stops": grid_stops(i.cmap),
        "vmin": i.vmin,
        "vmax": i.vmax,
        "opacity": i.opacity,
        "interp": i.interp,
        "footprint": footprint,
        "bounds": list(i.bounds),
        "dims": [{"name": d.name, "labels": d.labels, "default": d.default} for d in i.dims],
        "maxzoom": i.maxzoom,
        "stamp": e.stamp,
    }


def _track_payload(e: GridEntry) -> dict:
    i = e.track.info
    cmaps = list(TRACK_CMAPS) + [v.cmap for v in i.vars if v.cmap not in TRACK_CMAPS]
    return {
        "name": e.name,
        "kind": "track",
        "status": "ready",
        "error": None,
        "title": i.title,
        "stamp": e.stamp,
        "time_range": [_iso(i.time_range[0]), _iso(i.time_range[1])],
        "n": i.n,
        "gap_s": i.gap_s,
        "default_var": i.default_var,
        "vars": [
            {
                "name": v.name,
                "title": v.title,
                "unit": v.unit,
                "stops": grid_stops(v.cmap),
                "vmin": v.vmin,
                "vmax": v.vmax,
                "fixed": v.fixed,
            }
            for v in i.vars
        ],
        "cmaps": {c: grid_stops(c) for c in dict.fromkeys(cmaps)},
    }


DEFAULT_DASH = [3.0, 2.0]


def _number(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def feature_style(meta: dict) -> dict:
    """The layer-wide style keys of a features manifest, checked.

    ``color`` is a CSS color string, ``width`` the line width in px (> 0),
    ``opacity`` in 0 to 1, and ``dash`` false for a solid line, true for the
    default dash, or a list of positive dash and gap lengths in line widths. A
    solid line is ``dash: None`` in the result. Absent keys are left out, so the
    page applies its own defaults.

    Raises
    ------
    ValueError
        Naming the first bad key.
    """
    out: dict = {}
    if "color" in meta:
        if not isinstance(meta["color"], str) or not meta["color"]:
            raise ValueError('color must be a color string such as "#ff00ff"')
        out["color"] = meta["color"]
    if "width" in meta:
        if not _number(meta["width"]) or meta["width"] <= 0:
            raise ValueError("width must be a number above 0")
        out["width"] = float(meta["width"])
    if "dash" in meta:
        d = meta["dash"]
        if d is False:
            out["dash"] = None
        elif d is True:
            out["dash"] = list(DEFAULT_DASH)
        elif isinstance(d, list) and d and all(_number(x) and x > 0 for x in d):
            out["dash"] = [float(x) for x in d]
        else:
            raise ValueError("dash must be true, false, or a list of numbers above 0")
    if "opacity" in meta:
        if not _number(meta["opacity"]) or not 0 <= meta["opacity"] <= 1:
            raise ValueError("opacity must be a number from 0 to 1")
        out["opacity"] = float(meta["opacity"])
    return out


def features_list(layers_dir: Path) -> list[dict]:
    """The features layers: every directory with a ``manifest.toml``, in name order."""
    out = []
    if not layers_dir.is_dir():
        return out
    for d in sorted(layers_dir.iterdir()):
        m = d / "manifest.toml"
        if not d.is_dir() or not m.is_file():
            continue
        try:
            with open(m, "rb") as fh:
                meta = tomllib.load(fh)
        except (tomllib.TOMLDecodeError, OSError) as e:
            # a broken manifest is listed with its reason and never aborts the scan
            out.append(
                {
                    "name": d.name,
                    "kind": "features",
                    "title": d.name,
                    "error": f"{d.name}/manifest.toml: {e}",
                }
            )
            continue
        entry = {"name": d.name, "kind": meta.get("kind"), "title": meta.get("title")}
        try:
            entry["style"] = feature_style(meta)
        except ValueError as e:
            # drawn with the default style and listed with the reason
            entry["style"] = {}
            entry["error"] = f"{d.name}/manifest.toml: {e}"
        out.append(entry)
    return out


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tile_tmp(p: Path) -> Path:
    """A temporary name beside a tile, distinct per process and thread."""
    return p.with_suffix(f".{os.getpid()}-{threading.get_ident()}.part")


def _file_stamp(stamp: str) -> str:
    """The file's own part of an entry stamp: ``mtime_ns-size`` without the sidecar part."""
    return "-".join(stamp.split("-")[:2])


class LayerRegistry:
    """Entries for the grid files in the layers folder, with their tiles and values.

    Parameters
    ----------
    publish : callable, optional
        ``publish(event, data)`` called by `poll_once` on the event loop when the
        listing changed. `scan` never calls it.
    clock : callable
        Monotonic seconds, for the settle rule. Tests pass a fake.
    copy : bool
        Copy each settled file into the cache and open the copy (the server). With
        ``False`` the dropped file is opened in place and nothing is written to the
        cache, for a one-off listing from the shell.
    """

    def __init__(
        self,
        layers_dir: Path,
        cache_dir: Path,
        config: LayersConfig,
        publish: Callable[[str, dict], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        copy: bool = True,
    ) -> None:
        self.layers_dir = Path(layers_dir)
        self.cache_dir = Path(cache_dir)
        self.config = config
        self.publish = publish
        self.clock = clock
        self.copy = copy
        self.folder_ok = True
        self.last_scan: datetime | None = None
        self.slices = SliceCache(config.cache_mb * 2**20)
        self._entries: dict[str, GridEntry] = {}
        self._seen: dict[str, tuple[str, float]] = {}
        self._feature_stamps: tuple = ()
        self._features: list[dict] = []
        self._scan_lock = threading.Lock()  # the poller thread and a list request may overlap

    # scanning ---------------------------------------------------------------

    def _stamps(self) -> tuple[dict[str, tuple[str, Path, Path]], tuple, set[str]]:
        grids: dict[str, tuple[str, Path, Path]] = {}
        feats = []
        dirs: set[str] = set()
        for p in sorted(self.layers_dir.iterdir()):
            try:
                if p.is_dir():
                    dirs.add(p.name)
                    m = p / "manifest.toml"
                    if m.is_file():
                        feats.append((p.name, m.stat().st_mtime_ns))
                    continue
                if not p.is_file() or p.suffix != ".nc":
                    continue
                st = p.stat()
            except FileNotFoundError:
                continue  # deleted between the listing and the stat: gone next pass
            sidecar = p.with_suffix(".toml")
            try:
                sst = sidecar.stat()
                side = f"{sst.st_mtime_ns}-{sst.st_size}"
            except FileNotFoundError:
                side = "none"
            grids[p.stem] = (f"{st.st_mtime_ns}-{st.st_size}-{side}", p, sidecar)
        return grids, tuple(feats), dirs

    def _prune_orphans(self, grids: dict) -> None:
        """Cache directories of layers that are no longer in the folder."""
        if not self.copy or not self.cache_dir.is_dir():
            return
        for d in self.cache_dir.iterdir():
            if d.is_dir() and d.name not in grids and NAME_RE.match(d.name):
                shutil.rmtree(d, ignore_errors=True)

    def scan(self, force: bool = False) -> bool:
        """One pass over the folder. Returns whether the listing changed.

        A new or changed file is read once its stamp has held for ``settle_s``
        (at once with ``force``). A folder that cannot be listed keeps every entry.
        """
        with self._scan_lock:
            return self._scan(force)

    def _scan(self, force: bool) -> bool:
        now = self.clock()
        try:
            grids, feats, dirs = self._stamps()
        except OSError:
            changed = self.folder_ok
            self.folder_ok = False
            return changed
        changed = not self.folder_ok
        self.folder_ok = True
        self.last_scan = datetime.now(UTC)
        if feats != self._feature_stamps:
            self._feature_stamps = feats
            stamps = dict(feats)
            self._features = [
                {**f, "stamp": str(stamps.get(f["name"], ""))}
                for f in features_list(self.layers_dir)
            ]
            changed = True
        if not self._entries:
            self._prune_orphans(grids)  # the first pass after a start
        # The scan works on a copy and assigns it at the end, so listing() and the
        # request threads iterate a dict that never changes size under them.
        entries = dict(self._entries)
        loaded: list[tuple[str, str]] = []  # pruned once the new entries are published
        for name in list(entries):
            if name not in grids:
                del entries[name]
                self._remove(name)
                changed = True
        for name in list(self._seen):
            if name not in grids:
                del self._seen[name]
        for name, (stamp, path, sidecar) in grids.items():
            entry = entries.get(name)
            if entry is not None and entry.stamp == stamp:
                continue
            seen = self._seen.get(name)
            if seen is None or seen[0] != stamp:
                seen = (stamp, now)
                self._seen[name] = seen
            if not force and now - seen[1] < self.config.settle_s:
                continue
            if entry is None:
                # a new file shows as preparing while it is copied and opened
                preparing = GridEntry(name, "preparing", None, stamp, self.cache_dir, None)
                self._entries = {**entries, name: preparing}
            entries[name] = self._load(name, stamp, path, sidecar, shared=name in dirs)
            loaded.append((name, stamp))
            changed = True
        if changed:
            self._entries = entries
        for name, stamp in loaded:
            self._prune_stamps(name, stamp)
        return changed

    def _source(self, name: str, stamp: str, path: Path) -> Path:
        """The netCDF to open: the cache copy, made unless one of the right size exists."""
        if not self.copy:
            return path
        copy = self.cache_dir / name / f"{_file_stamp(stamp)}.nc"
        if copy.is_file() and copy.stat().st_size == path.stat().st_size:
            return copy
        copy.parent.mkdir(parents=True, exist_ok=True)
        part = copy.with_suffix(".nc.part")
        shutil.copyfile(path, part)
        os.replace(part, copy)
        return copy

    def _load(self, name: str, stamp: str, path: Path, sidecar: Path, shared: bool) -> GridEntry:
        """Copy, open, and check one file; the entry that replaces the old one."""
        if not NAME_RE.match(name):
            # never derive a cache path from a stem like ".." or "."
            msg = f"{name}: layer names use letters, digits, '_', '.', '-'"
            return GridEntry(name, "error", msg, stamp, self.cache_dir, None)
        d = self.cache_dir / name / stamp
        if shared:
            entry = GridEntry(
                name, "error", f"{name}: a directory and a file share this name", stamp, d, None
            )
        else:
            kind: Literal["grid", "track"] = "grid"
            try:
                src = self._source(name, stamp, path)
                try:
                    with xr.open_dataset(src) as ds:
                        if is_track(ds):
                            kind = "track"
                except Exception:  # noqa: BLE001
                    pass  # stays a grid: GridFile.open reports it in the layer list's form
                if kind == "track":
                    track = TrackFile.open(
                        src, name, load_track_sidecar(sidecar), self.config.max_track_points
                    )
                    entry = GridEntry(name, "ready", None, stamp, d, None, src, "track", track)
                else:
                    file = GridFile.open(src, name, load_sidecar(sidecar), self.config.max_steps)
                    entry = GridEntry(name, "ready", None, stamp, d, file, src)
            except Exception as e:  # noqa: BLE001 - one bad file never stops the scan
                entry = GridEntry(name, "error", str(e), stamp, d, None, kind=kind)
        self.slices.drop((name,))
        return entry

    def _prune_stamps(self, name: str, stamp: str) -> None:
        """Remove the other stamp directories and copies under ``cache/<name>/``.

        Called after the new entry is published: a tile request still rendering from
        the old entry would otherwise pass the current-entry check in `tile` and write
        its PNG into a directory this just removed.
        """
        if not NAME_RE.match(name):
            return  # a stem like ".." never names a cache path (its entry is an error)
        parent = self.cache_dir / name
        if not (self.copy and parent.is_dir()):
            return
        keep_file = f"{_file_stamp(stamp)}.nc"
        for other in parent.iterdir():
            if other.is_dir() and other.name != stamp:
                shutil.rmtree(other, ignore_errors=True)
            elif other.is_file() and other.name != keep_file:
                other.unlink(missing_ok=True)

    def _remove(self, name: str) -> None:
        self.slices.drop((name,))
        if NAME_RE.match(name):
            shutil.rmtree(self.cache_dir / name, ignore_errors=True)

    async def poll_once(self) -> bool:
        """Scan in a worker thread, then publish the listing on the loop if it changed."""
        changed = await asyncio.to_thread(self.scan)
        if changed and self.publish is not None:
            self.publish("layers", self.listing())
        return changed

    async def run(self) -> None:
        """Poll every ``poll_s`` for the life of the server."""
        while True:
            try:
                await self.poll_once()
            except Exception as e:  # noqa: BLE001 - a bad scan must not end the poller
                print(f"warning: layers scan failed: {e}", file=sys.stderr)
            await asyncio.sleep(self.config.poll_s)

    # reading ----------------------------------------------------------------

    def listing(self) -> dict:
        """The layer list of every kind plus the folder state."""
        layers = list(self._features) + [entry_payload(e) for e in self._entries.values()]
        layers.sort(key=lambda e: e["name"])
        return {
            "layers": layers,
            "folder": {"ok": self.folder_ok, "last_scan": _iso(self.last_scan)},
        }

    def entry(self, name: str) -> GridEntry | None:
        return self._entries.get(name)

    def _ready(self, name: str, sel: str) -> tuple[GridEntry, tuple[int, ...]] | None:
        e = self._entries.get(name)
        if e is None or e.status != "ready" or e.file is None:
            return None
        try:
            return e, parse_sel(sel, e.file.info)
        except ValueError:
            return None

    def _ready_track(self, name: str) -> GridEntry | None:
        e = self._entries.get(name)
        if e is None or e.status != "ready" or e.track is None:
            return None
        return e

    def track_data(self, name: str) -> dict | None:
        """The columnar data of a ready track, built on each call; ``None`` otherwise."""
        e = self._ready_track(name)
        return None if e is None else e.track.data()

    def track_body(self, name: str, compressed: bool) -> bytes | None:
        """The JSON body of `track_data`, gzipped or plain, kept on the entry.

        Only the bytes are kept: the list dict they are built from is several times
        larger and is dropped once encoded.
        """
        e = self._ready_track(name)
        if e is None:
            return None
        raw = e.cache.get("json")
        if raw is None:
            raw = e.cache["json"] = json.dumps(e.track.data(), separators=(",", ":")).encode()
        if not compressed:
            return raw
        zipped = e.cache.get("gzip")
        if zipped is None:
            zipped = e.cache["gzip"] = gzip.compress(raw, 6, mtime=0)
        return zipped

    def tile(self, name: str, sel: str, z: int, x: int, y: int) -> bytes | None:
        """The PNG tile, rendered on first request and kept on disk. ``None`` when unknown."""
        hit = self._ready(name, sel)
        if hit is None:
            return None
        e, s = hit
        info = e.file.info
        if not tile_intersects(z, x, y, info.bounds):
            return TRANSPARENT_TILE
        p = e.dir / "tiles" / sel / str(z) / str(x) / f"{y}.png"
        if p.is_file():
            try:
                return p.read_bytes()
            except OSError:
                pass  # removed under us (a cache sweep, a layer replaced): render it again
        window = self.slices.get((name, e.stamp, s), lambda: e.file.slice(s))
        png = render_tile(window, z, x, y, info)
        if self._entries.get(name) is not e:
            # replaced while rendering: a write would recreate the old stamp's directory
            # that _load just removed, so the tile goes to the client only
            return png
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = _tile_tmp(p)
            tmp.write_bytes(png)
            os.replace(tmp, p)
        except OSError:
            pass
        return png

    def value(self, name: str, sel: str, lat: float, lon: float) -> float | None:
        """The value of a ready layer at a point, ``None`` outside, on nodata, or unknown."""
        hit = self._ready(name, sel)
        if hit is None:
            return None
        e, s = hit
        window = self.slices.get((name, e.stamp, s), lambda: e.file.slice(s))
        return value_at(window, lat, lon, e.file.info.interp)
