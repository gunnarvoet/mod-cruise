"""The ``modcruise`` command line."""

import argparse
import contextlib
import json
import sys
from datetime import UTC, date, datetime
from importlib.metadata import version
from pathlib import Path

from pydantic import ValidationError

from modcruise import export
from modcruise.cruise import Cruise, StaleVersionError
from modcruise.grid import GridError
from modcruise.models import CruiseConfig
from modcruise.pod import heading, plan_of_day, to_latex
from modcruise.schedule import ScheduleError


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="modcruise", description="Cruise planning and execution.")
    p.add_argument("--version", action="version", version=f"modcruise {version('modcruise')}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("init", help="create a cruise directory")
    s.add_argument("dir", type=Path)
    s.add_argument("--name", required=True)
    s.add_argument("--ship", required=True)
    s.add_argument("--cruise-id", required=True)
    s.add_argument("--utc-offset", type=float, default=0.0, help="local clock offset in hours")
    s.add_argument("--allowed-end", type=datetime.fromisoformat, default=None)

    s = sub.add_parser("schedule", help="print the schedule of the current plan")
    s.add_argument("dir", type=Path)

    s = sub.add_parser("export", help="export the current schedule")
    s.add_argument("dir", type=Path)
    s.add_argument("--format", choices=["csv", "nc", "geojson", "kml"], required=True)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--coords", choices=["dm", "decimal"], default="decimal")

    s = sub.add_parser("pod", help="print the plan of the day")
    s.add_argument("dir", type=Path)
    s.add_argument("--day", type=date.fromisoformat, required=True)
    s.add_argument("--coords", choices=["dm", "decimal"], default="dm")
    s.add_argument("--lookahead", type=float, default=None, help="hours past midnight")
    s.add_argument("--notes", action="store_true", help="print item notes under their rows")
    s.add_argument("--tex", type=Path, default=None, help="write a LaTeX document to this path")

    s = sub.add_parser("versions", help="list saved plan versions")
    s.add_argument("dir", type=Path)

    s = sub.add_parser("basemap", help="build the terrain tile set from the configured grids")
    s.add_argument("dir", type=Path)
    s.add_argument("--force", action="store_true", help="rewrite tiles that already exist")

    s = sub.add_parser("serve", help="run the editor server for a cruise directory")
    s.add_argument("dir", type=Path)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--open", action="store_true", help="open the editor in the browser")

    s = sub.add_parser("feed", help="the position feed")
    fsub = s.add_subparsers(dest="feed_command", required=True)
    f = fsub.add_parser("test", help="run the configured feed and print records")
    f.add_argument("dir", type=Path)
    f.add_argument("--seconds", type=float, default=30.0, help="how long to listen")

    s = sub.add_parser("user", help="editor accounts for ship mode")
    usub = s.add_subparsers(dest="user_command", required=True)
    u = usub.add_parser("add", help="add an account, asking for the password twice")
    u.add_argument("dir", type=Path)
    u.add_argument("name")
    u = usub.add_parser("remove", help="remove an account")
    u.add_argument("dir", type=Path)
    u.add_argument("name")
    u = usub.add_parser("list", help="list accounts")
    u.add_argument("dir", type=Path)

    s = sub.add_parser("track", help="the ship position log")
    tsub = s.add_subparsers(dest="track_command", required=True)
    t = tsub.add_parser("export", help="write the position log as netCDF")
    t.add_argument("dir", type=Path)
    t.add_argument("out", type=Path)

    s = sub.add_parser("publish", help="put a layer into the layers folder")
    psub = s.add_subparsers(dest="publish_command", required=True)
    g = psub.add_parser("grid", help="a netCDF grid on latitude and longitude, plus its sidecar")
    g.add_argument("dest", type=Path, help="a cruise directory or the layers folder")
    g.add_argument("file", type=Path)
    g.add_argument("--name", default=None, help="layer name, default the file stem")
    g.add_argument("--title")
    g.add_argument("--var", help="variable in the file")
    g.add_argument("--cmap", help="matplotlib colormap name")
    g.add_argument("--vmin", type=float)
    g.add_argument("--vmax", type=float)
    g.add_argument("--unit")
    g.add_argument("--opacity", type=float)
    g.add_argument("--no-footprint", action="store_true", help="no dashed outline on the map")
    g.add_argument("--interp", choices=["nearest", "linear"])

    g = psub.add_parser("track", help="a netCDF track on a time dimension, plus its sidecar")
    g.add_argument("dest", type=Path, help="a cruise directory or the layers folder")
    g.add_argument("file", type=Path)
    g.add_argument("--name", default=None, help="layer name, default the file stem")
    g.add_argument("--title")
    g.add_argument("--var", help="variable shown first")
    g.add_argument("--gap-s", type=float, help="gap in seconds that breaks the line")

    s = sub.add_parser(
        "underway-layer", help="write the underway track layer every interval_s seconds"
    )
    s.add_argument("dir", type=Path)
    s.add_argument("--once", action="store_true", help="run one cycle and exit")

    s = sub.add_parser("layers", help="list the layers folder as the server sees it")
    s.add_argument("dest", type=Path, help="a cruise directory or the layers folder")
    return p


def _fmt_time(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


def _cmd_init(a: argparse.Namespace) -> int:
    cfg = CruiseConfig(
        name=a.name,
        ship=a.ship,
        cruise_id=a.cruise_id,
        utc_offset_hours=a.utc_offset,
        allowed_end=a.allowed_end,
    )
    Cruise.init(a.dir, cfg)
    print(f"created {a.dir}")
    return 0


def _cmd_schedule(a: argparse.Namespace) -> int:
    c = Cruise.open(a.dir)
    s = c.schedule()
    print(
        f"{'arrive_utc':16} {'name':12} {'kind':8} {'dist_nm':>8} {'steam_h':>8} "
        f"{'idle_h':>7} {'work_h':>7} {'depart_utc':16} warnings"
    )
    for r in s.rows:
        print(
            f"{_fmt_time(r.arrive):16} {r.name:12} {r.kind:8} {r.distance_nm:8.1f} "
            f"{r.steam_hours:8.2f} {r.idle_hours:7.2f} {r.work_hours:7.2f} "
            f"{_fmt_time(r.depart):16} "
            f"{'; '.join(r.warnings)}"
        )
    print(f"end {_fmt_time(s.end)}")
    margin = "n/a" if s.margin_hours is None else f"{s.margin_hours:.1f}"
    print(f"margin_hours {margin}")
    return 0


def _cmd_export(a: argparse.Namespace) -> int:
    c = Cruise.open(a.dir)
    plan = c.plan
    s = c.schedule(plan)
    if a.format == "csv":
        export.to_csv(s, a.out, coord_format=a.coords, plan=plan)
    elif a.format == "nc":
        export.to_netcdf(s, plan, a.out)
    elif a.format == "geojson":
        a.out.write_text(json.dumps(export.to_geojson(s, plan), indent=2))
    else:
        a.out.write_text(export.to_kml(s, plan))
    print(f"wrote {a.out}")
    return 0


def _cmd_pod(a: argparse.Namespace) -> int:
    c = Cruise.open(a.dir)
    plan = c.plan
    lookahead = plan.params.pod.lookahead_hours if a.lookahead is None else a.lookahead
    rows = plan_of_day(
        c.schedule(plan), plan, a.day, lookahead, a.coords, c.config.utc_offset_hours
    )
    if a.tex is not None:
        title, meta = heading(
            a.day,
            c.config.ship,
            c.config.cruise_id,
            plan.meta.version if plan.meta else None,
            plan.meta.saved_at if plan.meta else None,
            c.config.utc_offset_hours,
        )
        notes = c.path / "pod" / f"notes-{a.day.isoformat()}.txt"
        day_notes = notes.read_text() if notes.is_file() else ""
        a.tex.write_text(to_latex(rows, title, meta, day_notes, item_notes=a.notes))
        print(f"wrote {a.tex}")
        return 0
    print(
        f"Plan of the day {a.day.isoformat()}  {c.config.ship}  {c.config.cruise_id}  "
        f"plan v{plan.meta.version if plan.meta else '?'}  times UTC  "
        f"local = UTC{c.config.utc_offset_hours:+g} h"
    )
    print(f"{'time':16} {'item':12} {'work':28} {'lat':14} {'lon':15} {'depth':8} {'dur_h':>6}")
    for r in rows:
        dur = "" if r.duration_hours is None else f"{r.duration_hours:.1f}"
        print(
            f"{_fmt_time(r.time):16} {r.label:12} {r.work:28} {r.lat:14} {r.lon:15} "
            f"{r.depth:8} {dur:>6}"
        )
        if a.notes and r.note:
            for line in r.note.splitlines():
                print(f"{'':16} {line}")
    return 0


def _cmd_versions(a: argparse.Namespace) -> int:
    c = Cruise.open(a.dir)
    for v in c.versions():
        print(f"v{v.version:04d}  {_fmt_time(v.saved_at)}  {v.author:10}  {v.message}")
    return 0


def _cmd_basemap(a: argparse.Namespace) -> int:
    from modcruise.basemap import build

    c = Cruise.open(a.dir)
    counts = build(c, force=a.force, log=lambda msg: print(msg, flush=True))
    print(f"wrote {sum(counts.values())} tiles to {a.dir / 'basemap' / 'terrain'}")
    return 0


def _serve_banner(config: CruiseConfig, host: str, port: int) -> list[str]:
    """The lines ``serve`` prints at start."""
    from modcruise.web.live_state import feed_label

    url = f"http://{host}:{port}/"
    if config.mode != "ship":
        return [f"modcruise editor at {url}"]
    lines = [f"ship mode: {feed_label(config.feed) or 'no feed'}, bind {host}:{port}"]
    if host in ("127.0.0.1", "localhost", "::1"):
        lines.append("warning: host is loopback, nobody else aboard can connect")
    if config.feed is not None:
        unused = config.feed.unused_keys(config.feed_keys)
        if unused:
            lines.append(f"warning: ignoring [feed] keys for another kind: {', '.join(unused)}")
    lines.append(f"ship page at {url}, editor at {url}edit")
    return lines


def _cmd_serve(a: argparse.Namespace) -> int:
    import webbrowser

    import uvicorn

    from modcruise.web.app import create_app

    app = create_app(a.dir)
    config = app.state.cruise.config
    for line in _serve_banner(config, a.host, a.port):
        print(line, flush=True)
    if a.open:
        url = f"http://{a.host}:{a.port}/"
        webbrowser.open(url + "edit" if config.mode == "ship" else url)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
    return 0


def _cmd_feed(a: argparse.Namespace) -> int:
    import asyncio

    from modcruise.feed import make_feed

    c = Cruise.open(a.dir)
    if c.config.feed is None:
        print("error: no [feed] section in cruise.toml", file=sys.stderr)
        return 1
    feed = make_feed(c.config.feed, c.path)

    async def run() -> None:
        async def consume() -> None:
            async for r in feed:
                hdg = "" if r.heading is None else f"{r.heading:.1f}"
                sog = "" if r.sog_kn is None else f"{r.sog_kn:.1f}"
                stamp = f"{r.time:%Y-%m-%dT%H:%M:%SZ} {r.lat:.5f} {r.lon:.5f}"
                print(f"{stamp} {sog:>5} {hdg:>5} {r.source}", flush=True)

        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(consume(), timeout=a.seconds)

    asyncio.run(run())
    return 0


def _cmd_track(a: argparse.Namespace) -> int:
    from modcruise.track import read_all, to_netcdf

    Cruise.open(a.dir)
    records = read_all(a.dir / "track")
    to_netcdf(records, a.out)
    print(f"wrote {len(records)} positions to {a.out}")
    return 0


def _cmd_user(a: argparse.Namespace) -> int:
    import getpass

    from modcruise.auth import Users

    Cruise.open(a.dir)
    users = Users(a.dir / "users.toml")
    if a.user_command == "list":
        for name in users.names():
            print(name)
        return 0
    if a.user_command == "remove":
        users.remove(a.name)
        print(f"removed {a.name}")
        return 0
    first = getpass.getpass(f"password for {a.name}: ")
    second = getpass.getpass("again: ")
    if first != second:
        print("error: passwords do not match", file=sys.stderr)
        return 1
    if not first:
        print("error: empty password", file=sys.stderr)
        return 1
    users.add(a.name, first)
    print(f"added {a.name} to {a.dir / 'users.toml'}")
    return 0


def _cmd_publish_track(a: argparse.Namespace) -> int:
    from modcruise.publish import publish_track_file

    info = publish_track_file(a.file, a.dest, a.name, title=a.title, var=a.var, gap_s=a.gap_s)
    first, last = (_fmt_time(t) for t in info.time_range)
    names = ", ".join(v.name for v in info.vars)
    print(f"published {info.name}: {info.title}, {info.n} points, {first} to {last}, vars {names}")
    return 0


def _cmd_publish(a: argparse.Namespace) -> int:
    from modcruise.publish import publish_file

    if a.publish_command == "track":
        return _cmd_publish_track(a)

    info = publish_file(
        a.file,
        a.dest,
        a.name,
        title=a.title,
        var=a.var,
        cmap=a.cmap,
        vmin=a.vmin,
        vmax=a.vmax,
        unit=a.unit,
        opacity=a.opacity,
        footprint=False if a.no_footprint else None,
        interp=a.interp,
    )
    dims = ", ".join(d.name for d in info.dims) or "none"
    print(f"published {info.name}: {info.title}, {info.nlat}x{info.nlon}, dims {dims}")
    return 0


def _cmd_layers(a: argparse.Namespace) -> int:
    from modcruise.layers import LayerRegistry
    from modcruise.models import LayersConfig
    from modcruise.publish import layers_dir_for

    # opened in place: a listing from the shell copies nothing over the mount
    folder = layers_dir_for(a.dest)
    r = LayerRegistry(folder, folder, LayersConfig(), copy=False)
    r.scan(force=True)
    listing = r.listing()
    if not listing["folder"]["ok"]:
        print("layers folder unreachable")
        return 1
    for e in listing["layers"]:
        status = e.get("status") or ""
        if e.get("kind") == "track" and status == "ready":
            first, last = (_fmt_time(datetime.fromisoformat(t)) for t in e["time_range"])
            names = ", ".join(v["name"] for v in e["vars"])
            print(
                f"{e['name']:20} {'track':9} {status:9} {e['n']} points  {first} to {last}  "
                f"vars {names}"
            )
            continue
        tail = f" · {e['error']}" if e.get("error") else ""
        print(
            f"{e['name']:20} {str(e.get('kind') or ''):9} {status:9} {e.get('title') or ''}{tail}"
        )
    return 0


def _cmd_underway_layer(a: argparse.Namespace) -> int:
    import asyncio
    import logging

    from modcruise import underway_layer

    c = Cruise.open(a.dir)
    cfg = c.config.underway_layer
    if cfg is None:
        print("error: no [underway_layer] section in cruise.toml", file=sys.stderr)
        return 1
    # relative paths resolve against the cruise directory
    paths = {"local_dir": cfg.local_dir, "underway_src": cfg.underway_src}
    cfg = cfg.model_copy(
        update={k: c.path / p for k, p in paths.items() if p is not None and not p.is_absolute()}
    )
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        info = asyncio.run(underway_layer.run(cfg, c.layers_dir, once=a.once))
    except KeyboardInterrupt:
        return 0
    except (RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0 if info is not None else 1


_COMMANDS = {
    "underway-layer": _cmd_underway_layer,
    "publish": _cmd_publish,
    "layers": _cmd_layers,
    "user": _cmd_user,
    "feed": _cmd_feed,
    "track": _cmd_track,
    "basemap": _cmd_basemap,
    "serve": _cmd_serve,
    "init": _cmd_init,
    "schedule": _cmd_schedule,
    "export": _cmd_export,
    "pod": _cmd_pod,
    "versions": _cmd_versions,
}


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    a = _parser().parse_args(argv)
    try:
        return _COMMANDS[a.command](a)
    except (
        ScheduleError,
        StaleVersionError,
        GridError,
        FileNotFoundError,
        FileExistsError,
        ValidationError,
    ) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
