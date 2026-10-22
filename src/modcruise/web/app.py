"""The editor and ship server.

``create_app(cruise_dir)`` builds a FastAPI application over one cruise
directory. In ship mode the lifespan starts the position feed and the ship
page is served at the root; in solo mode the editor is.
"""

import asyncio
import contextlib
import html
import json
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from sse_starlette import EventSourceResponse

from modcruise import export, geo, importer, track
from modcruise.auth import Sessions, Users
from modcruise.basemap import colormap_stops
from modcruise.bathymetry import Bathymetry
from modcruise.cruise import Cruise, StaleVersionError, _write_toml
from modcruise.feed import make_feed
from modcruise.grid import NAME_RE
from modcruise.layers import LayerRegistry, entry_payload
from modcruise.models import Plan
from modcruise.pod import heading, plan_of_day, to_latex
from modcruise.schedule import ScheduleError
from modcruise.web.compute import compute_response, iso
from modcruise.web.live_state import LiveState, ReplayClock, WallClock, send_position

STATIC_DIR = Path(__file__).parent / "static"
AUTHOR = "editor"
"""Author recorded on saves in solo mode, which has no accounts."""
COOKIE = "modcruise_session"
SESSION_DAYS = 30
EXPORT_TYPES = {
    "csv": "text/csv",
    "nc": "application/x-netcdf",
    "geojson": "application/geo+json",
    "kml": "application/vnd.google-earth.kml+xml",
}
COLORMAPS = ("Blues_r", "Greys_r", "viridis", "cividis")


class SaveBody(BaseModel):
    plan: Plan
    message: str
    force: bool = False


class ImportBody(BaseModel):
    format: Literal["text", "csv", "kml", "geojson"]
    as_: Literal["station", "hazard"] = Field(default="station", alias="as")
    content: str


class NotesBody(BaseModel):
    day: date
    notes: str


class RestoreBody(BaseModel):
    version: int
    message: str


class PositionBody(BaseModel):
    lat: float
    lon: float


def _manifest(cruise: Cruise) -> dict | None:
    f = cruise.path / "basemap" / "manifest.toml"
    if not f.exists():
        return None
    with open(f, "rb") as fh:
        return tomllib.load(fh)


def _open_bathymetry(cruise: Cruise) -> Bathymetry | None:
    if not cruise.config.bathymetry:
        return None
    try:
        return cruise.bathymetry
    except FileNotFoundError as e:
        print(f"warning: {e}; depth lookups disabled", file=sys.stderr)
        return None


def _plan_dict(plan: Plan) -> dict:
    return plan.model_dump(mode="json")


def _page(name: str, cache: str = "no-cache") -> FileResponse:
    """A page from the static directory, revalidated on every load so a route's
    login check runs and a new deploy shows up without a hard reload."""
    path = STATIC_DIR / name
    if not path.is_file():
        raise HTTPException(404, f"{name} not found")
    return FileResponse(path, headers={"Cache-Control": cache})


class _RevalidatedStatic(StaticFiles):
    """Static files the browser revalidates on every load, so it never runs stale JS."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _safe_next(value: str | None) -> str:
    """A relative path to return to after login; anything else goes to the editor."""
    if value and value.startswith("/") and not value.startswith("//"):
        return value
    return "/edit"


def _login_page(error: str = "", next_path: str = "/edit", status: int = 200) -> HTMLResponse:
    page = (STATIC_DIR / "login.html").read_text()
    page = page.replace("{error}", html.escape(error, quote=True))
    page = page.replace("{next}", html.escape(_safe_next(next_path), quote=True))
    return HTMLResponse(page, status_code=status)


def create_app(cruise_dir: Path) -> FastAPI:
    """Build the application for one cruise directory."""
    cruise = Cruise.open(Path(cruise_dir))
    ship_mode = cruise.config.mode == "ship"
    bathy = _open_bathymetry(cruise)
    feed_config = cruise.config.feed if ship_mode else None
    clock = (
        ReplayClock() if feed_config is not None and feed_config.kind == "replay" else WallClock()
    )
    # A factory, so a feed that fails at start (port taken, share not mounted) is retried.
    if feed_config is None:
        feed_factory = None
    else:
        make_feed(feed_config, cruise.path)  # a bad config still fails at serve start

        def feed_factory():
            return make_feed(feed_config, cruise.path)

    live = LiveState(cruise, cruise.config.projection, feed_config, clock, feed_factory)
    registry = LayerRegistry(
        cruise.layers_dir, cruise.cache_dir / "layers", cruise.config.layers, publish=live.publish
    )
    registry.scan(force=True)  # so a client without the lifespan sees the folder at once

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = [asyncio.create_task(live.run()), asyncio.create_task(registry.run())]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    app = FastAPI(title="modcruise", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.cruise = cruise
    app.state.bathy = bathy
    app.state.live = live
    app.state.registry = registry

    # accounts: ship mode only; solo mode has no login and records "editor"
    users = Users(cruise.path / "users.toml")
    sessions = Sessions(cruise.path / "session.key") if ship_mode else None

    def current_user(request: Request) -> str | None:
        if sessions is None:
            return AUTHOR
        token = request.cookies.get(COOKIE)
        if not token:
            return None
        parsed = sessions.parse(token, datetime.now(UTC))
        if parsed is None:
            return None
        name, issued = parsed
        # a removed account ends its sessions, and so does removing and re-adding one (the
        # password reset path): tokens from before the account was created are stale.
        # users.toml is a few lines, read per request.
        if name not in users.names():
            return None
        created = users.created(name)
        if created is not None and issued < created:
            return None
        return name

    def require_editor(request: Request) -> str:
        """The author name for a writing route. 401 for API calls without a session."""
        user = current_user(request)
        if user is None:
            raise HTTPException(401, "login required")
        return user

    @app.get("/")
    def index():
        return _page("ship.html" if ship_mode else "index.html")

    @app.get("/edit")
    def edit_page(request: Request):
        if current_user(request) is None:
            return RedirectResponse("/login?next=/edit", status_code=303)
        # no-store: after logout neither the cache nor the back button shows the editor
        return _page("index.html", cache="no-store")

    @app.get("/login")
    def login_form(next: str = "/edit"):
        return _login_page(next_path=next)

    @app.post("/login")
    def login(name: str = Form(""), password: str = Form(""), next: str = Form("/edit")):
        if sessions is None:
            return RedirectResponse(_safe_next(next), status_code=303)
        if not users.verify(name, password):
            return _login_page("wrong name or password", next, status=401)
        response = RedirectResponse(_safe_next(next), status_code=303)
        response.set_cookie(
            COOKIE,
            sessions.issue(name, datetime.now(UTC)),
            max_age=SESSION_DAYS * 86400,
            httponly=True,
            samesite="lax",
        )
        return response

    @app.post("/logout")
    def logout():
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(COOKIE)
        return response

    @app.get("/ship")
    def ship_page():
        return _page("ship.html")

    @app.get("/api/live")
    def get_live():
        return live.snapshot()

    @app.get("/api/track")
    def get_track(since: datetime | None = None):
        if since is not None and since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
        return track.to_geojson(track.read_all(cruise.path / "track", since=since))

    @app.get("/basemap/manifest.json")
    def manifest_json():
        m = _manifest(cruise)
        if m is None:
            raise HTTPException(404, "no basemap built")
        return jsonable_encoder(m)

    @app.get("/api/cruise")
    def get_cruise():
        return {
            "config": cruise.config.model_dump(mode="json", by_alias=True),
            "manifest": jsonable_encoder(_manifest(cruise)),
            "current_version": cruise._current_version(),
            "versions": [v.model_dump(mode="json") for v in cruise.versions()],
        }

    @app.get("/api/plan")
    def get_plan():
        return _plan_dict(cruise.plan)

    @app.get("/api/plan/{version}")
    def get_plan_version(version: int):
        try:
            return _plan_dict(cruise.load(version))
        except FileNotFoundError:
            raise HTTPException(404, f"no version {version}") from None

    @app.post("/api/compute")
    def compute(plan: Plan, drop: str | None = Query(default=None)):
        return compute_response(plan, cruise, drop=drop)

    # save and restore are async so they run on the event loop with the live state,
    # never on a worker thread beside it
    @app.post("/api/plan/save")
    async def save(body: SaveBody, author: str = Depends(require_editor)):
        try:
            saved = cruise.save(body.plan, author=author, message=body.message, force=body.force)
        except StaleVersionError:
            current = cruise._current_version()
            return JSONResponse(
                status_code=409,
                content={"detail": "newer version on disk", "current_version": current},
            )
        except ValidationError as e:
            raise HTTPException(422, str(e)) from None
        live.on_plan_changed()
        return _plan_dict(saved)

    @app.post("/api/plan/restore")
    async def restore(body: RestoreBody, author: str = Depends(require_editor)):
        try:
            restored = cruise.restore(body.version, author=author, message=body.message)
        except FileNotFoundError:
            raise HTTPException(404, f"no version {body.version}") from None
        live.on_plan_changed()
        return _plan_dict(restored)

    def _lookup(lat: float, lon: float) -> dict:
        hit = None if bathy is None else bathy.lookup(lat, lon)
        return {"depth": None, "grid": None} if hit is None else {"depth": hit[0], "grid": hit[1]}

    @app.get("/api/depth")
    def depth(lat: float, lon: float):
        return _lookup(lat, lon)

    @app.post("/api/depths")
    def depths(positions: list[PositionBody]):
        return [_lookup(p.lat, p.lon) for p in positions]

    @app.get("/api/profile")
    def profile(lat1: float, lon1: float, lat2: float, lon2: float, n: int = 200):
        if bathy is None:
            return []
        rows = bathy.profile(lat1, lon1, lat2, lon2, max(2, n))
        return [{"lat": a, "lon": b, "depth": d, "grid": g} for a, b, d, g in rows]

    @app.get("/api/snap")
    def snap(lat: float, lon: float, depth_m: float, radius_nm: float = 2.0):
        hit = None if bathy is None else bathy.snap(lat, lon, depth_m, radius_nm)
        if hit is None:
            raise HTTPException(404, f"no {depth_m:g} m isobath within {radius_nm:g} nm")
        return {"lat": hit[0], "lon": hit[1]}

    @app.get("/api/isobath")
    def isobath(depth_m: float, west: float, east: float, south: float, north: float):
        lines = [] if bathy is None else bathy.isobath(depth_m, west, east, south, north)
        return {
            "type": "Feature",
            "properties": {"depth_m": depth_m},
            "geometry": {
                "type": "MultiLineString",
                "coordinates": [[[float(x), float(y)] for x, y in line] for line in lines],
            },
        }

    @app.post("/api/import")
    def import_items(body: ImportBody, author: str = Depends(require_editor)):
        try:
            if body.format == "text":
                result = importer.parse_text(body.content)
            elif body.format == "csv":
                result = importer.parse_csv(body.content)
            elif body.format == "kml":
                result = importer.parse_kml(body.content, body.as_)
            else:
                result = importer.parse_geojson(body.content, body.as_)
        except (ET.ParseError, json.JSONDecodeError, ValueError) as e:
            raise HTTPException(422, f"cannot parse {body.format}: {e}") from None
        if bathy is not None:
            result = importer.apply_depths(result, bathy)
        return {
            "items": [it.model_dump(mode="json") for it in result.items],
            "skipped": result.skipped,
            "messages": result.messages,
        }

    @app.get("/api/export/{fmt}")
    def export_plan(fmt: str, coords: geo.CoordFormat = "decimal"):
        if fmt not in EXPORT_TYPES:
            raise HTTPException(404, f"no export format {fmt}")
        plan = cruise.plan
        try:
            schedule = cruise.schedule(plan)
        except ScheduleError as e:
            raise HTTPException(409, str(e)) from None
        version = plan.meta.version if plan.meta else 0
        filename = f"{cruise.config.cruise_id}-v{version}.{fmt}"
        headers = {"content-disposition": f'attachment; filename="{filename}"'}
        if fmt == "geojson":
            return JSONResponse(export.to_geojson(schedule, plan), headers=headers)
        if fmt == "kml":
            kml = export.to_kml(schedule, plan)
            return Response(kml, media_type=EXPORT_TYPES[fmt], headers=headers)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / filename
            if fmt == "csv":
                export.to_csv(schedule, path, coord_format=coords, plan=plan)
            else:
                export.to_netcdf(schedule, plan, path)
            data = path.read_bytes()
        return Response(data, media_type=EXPORT_TYPES[fmt], headers=headers)

    layers_dir = cruise.layers_dir

    @app.get("/api/layers")
    def list_layers():
        # The last scan's view only: a scan here would block on a dead mount or a
        # large copy, and the spec wants the folder reported unreachable instead.
        return registry.listing()

    @app.get("/api/layers/value")
    def layer_values(lat: float, lon: float, sel: str = ""):
        out: dict[str, float | None] = {}
        for item in filter(None, sel.split(",")):
            name, _, s = item.partition(":")
            out[name] = registry.value(name, s or "0", lat, lon)
        return out

    @app.get("/api/layers/{name}/track")
    def layer_track(name: str, request: Request):
        gz = "gzip" in request.headers.get("accept-encoding", "").lower()
        body = registry.track_body(name, gz)
        if body is None:
            raise HTTPException(404, f"no track layer {name}")
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "Vary": "Accept-Encoding",
        }
        if gz:
            headers["Content-Encoding"] = "gzip"
        return Response(body, media_type="application/json", headers=headers)

    @app.get("/api/layers/{name}/{sel}/{z}/{x}/{y}.png")
    def layer_tile(name: str, sel: str, z: int, x: int, y: int):
        if not (0 <= z <= 22 and 0 <= x < 2**z and 0 <= y < 2**z):
            raise HTTPException(404, f"no tile {z}/{x}/{y}")
        png = registry.tile(name, sel, z, x, y)
        if png is None:
            raise HTTPException(404, f"no tile {name}/{sel}/{z}/{x}/{y}")
        return Response(
            png,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @app.get("/api/layers/{name}")
    def get_layer(name: str):
        entry = registry.entry(name)
        if entry is not None:
            return entry_payload(entry)
        if not NAME_RE.match(name):
            # the layer name rule of the registry applies to the features path too
            raise HTTPException(404, f"no layer {name}")
        f = layers_dir / name / "features.geojson"
        if not f.is_file():
            raise HTTPException(404, f"no layer {name}")
        return json.loads(f.read_text())

    @app.put("/api/layers/scratch")
    def put_scratch(fc: dict, author: str = Depends(require_editor)):
        d = layers_dir / "scratch"
        d.mkdir(parents=True, exist_ok=True)
        _write_toml({"kind": "features", "title": "Scratch"}, d / "manifest.toml")
        (d / "features.geojson").write_text(json.dumps(fc, indent=1))
        registry.scan()  # the layer this process just wrote is listed on the next read
        return {"ok": True}

    @app.get("/api/colormaps")
    def colormaps():
        return {name: colormap_stops(name) for name in COLORMAPS}

    pod_dir = cruise.path / "pod"

    def _pod(day: date, coords: geo.CoordFormat):
        plan = cruise.plan
        try:
            schedule = cruise.schedule(plan)
            rows = plan_of_day(
                schedule,
                plan,
                day,
                plan.params.pod.lookahead_hours,
                coords,
                cruise.config.utc_offset_hours,
            )
        except ScheduleError as e:
            raise HTTPException(409, str(e)) from None
        notes = pod_dir / f"notes-{day.isoformat()}.txt"
        return plan, rows, notes.read_text() if notes.is_file() else ""

    @app.get("/api/pod")
    def get_pod(day: date, coords: geo.CoordFormat = "dm"):
        plan, rows, notes = _pod(day, coords)
        return {
            "header": {
                "ship": cruise.config.ship,
                "cruise_id": cruise.config.cruise_id,
                "name": cruise.config.name,
                "version": plan.meta.version if plan.meta else None,
                "saved_at": iso(plan.meta.saved_at) if plan.meta else None,
                "utc_offset_hours": cruise.config.utc_offset_hours,
                "day": day.isoformat(),
            },
            "rows": [{**asdict(r), "time": iso(r.time)} for r in rows],
            "notes": notes,
        }

    @app.get("/api/pod.tex")
    def get_pod_tex(day: date, coords: geo.CoordFormat = "dm", notes: bool = False):
        plan, rows, day_notes = _pod(day, coords)
        title, meta = heading(
            day,
            cruise.config.ship,
            cruise.config.cruise_id,
            plan.meta.version if plan.meta else None,
            plan.meta.saved_at if plan.meta else None,
            cruise.config.utc_offset_hours,
        )
        name = f"pod-{cruise.config.cruise_id}-{day.isoformat()}.tex"
        return Response(
            to_latex(rows, title, meta, day_notes, item_notes=notes),
            media_type="application/x-tex",
            headers={"content-disposition": f'attachment; filename="{name}"'},
        )

    @app.put("/api/pod/notes")
    def put_pod_notes(body: NotesBody, author: str = Depends(require_editor)):
        pod_dir.mkdir(parents=True, exist_ok=True)
        (pod_dir / f"notes-{body.day.isoformat()}.txt").write_text(body.notes)
        return {"ok": True}

    @app.get("/pod")
    def pod_page():
        return FileResponse(STATIC_DIR / "pod.html")

    @app.get("/api/events")
    async def events():
        async def gen():
            # version events come from the live state's single watcher; the first
            # message tells the client the version it connected at
            # layers events come from the registry's poller through the same queue
            queue = live.subscribe()
            queue.put_nowait({"event": "version", "data": {"current_version": live.plan_version}})
            last_position = None
            try:
                while True:
                    ev = await queue.get()
                    if ev["event"] == "position":
                        wall = asyncio.get_running_loop().time()
                        if not send_position(ev["data"], last_position, wall):
                            continue
                        last_position = wall
                    yield {"event": ev["event"], "data": json.dumps(jsonable_encoder(ev["data"]))}
            finally:
                live.unsubscribe(queue)

        return EventSourceResponse(gen())

    app.mount("/static", _RevalidatedStatic(directory=STATIC_DIR), name="static")
    basemap_dir = cruise.path / "basemap"
    if basemap_dir.is_dir():
        app.mount("/basemap", StaticFiles(directory=basemap_dir), name="basemap")
    return app
