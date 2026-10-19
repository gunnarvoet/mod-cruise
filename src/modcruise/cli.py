"""The ``modcruise`` command line."""

import argparse
import contextlib
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic import ValidationError

from modcruise import export
from modcruise.cruise import Cruise, StaleVersionError
from modcruise.models import CruiseConfig
from modcruise.pod import plan_of_day
from modcruise.schedule import ScheduleError


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="modcruise", description="Cruise planning and execution.")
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
        f"{'work_h':>7} {'depart_utc':16} warnings"
    )
    for r in s.rows:
        print(
            f"{_fmt_time(r.arrive):16} {r.name:12} {r.kind:8} {r.distance_nm:8.1f} "
            f"{r.steam_hours:8.2f} {r.work_hours:7.2f} {_fmt_time(r.depart):16} "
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


_COMMANDS = {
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
        FileNotFoundError,
        FileExistsError,
        ValidationError,
    ) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
