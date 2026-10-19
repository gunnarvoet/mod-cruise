"""The editor server.

``create_app(cruise_dir)`` builds a FastAPI application over one cruise
directory. Solo mode only: a ``mode = "ship"`` configuration starts in solo
mode with a warning.
"""

import json
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from sse_starlette import EventSourceResponse

from modcruise import export, geo, importer
from modcruise.basemap import colormap_stops
from modcruise.bathymetry import Bathymetry
from modcruise.cruise import Cruise, StaleVersionError, _write_toml
from modcruise.models import Plan
from modcruise.pod import plan_of_day
from modcruise.schedule import ScheduleError
from modcruise.web.compute import compute_response, iso
from modcruise.web.events import watch_current

STATIC_DIR = Path(__file__).parent / "static"
AUTHOR = "editor"
"""Author recorded on saves until accounts exist."""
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


def create_app(cruise_dir: Path) -> FastAPI:
    """Build the application for one cruise directory."""
    cruise = Cruise.open(Path(cruise_dir))
    if cruise.config.mode == "ship":
        print("warning: ship mode not available, running solo", file=sys.stderr)
    bathy = _open_bathymetry(cruise)

    app = FastAPI(title="modcruise", docs_url=None, redoc_url=None)
    app.state.cruise = cruise
    app.state.bathy = bathy

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html")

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

    @app.post("/api/plan/save")
    def save(body: SaveBody):
        try:
            saved = cruise.save(body.plan, author=AUTHOR, message=body.message, force=body.force)
        except StaleVersionError:
            current = cruise._current_version()
            return JSONResponse(
                status_code=409,
                content={"detail": "newer version on disk", "current_version": current},
            )
        except ValidationError as e:
            raise HTTPException(422, str(e)) from None
        return _plan_dict(saved)

    @app.post("/api/plan/restore")
    def restore(body: RestoreBody):
        try:
            return _plan_dict(cruise.restore(body.version, author=AUTHOR, message=body.message))
        except FileNotFoundError:
            raise HTTPException(404, f"no version {body.version}") from None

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
    def import_items(body: ImportBody):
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

    layers_dir = cruise.path / "layers"

    @app.get("/api/layers")
    def list_layers():
        out = []
        for d in sorted(layers_dir.iterdir()) if layers_dir.is_dir() else []:
            m = d / "manifest.toml"
            if m.is_file():
                with open(m, "rb") as fh:
                    meta = tomllib.load(fh)
                out.append({"name": d.name, "kind": meta.get("kind"), "title": meta.get("title")})
        return out

    @app.get("/api/layers/{name}")
    def get_layer(name: str):
        f = layers_dir / name / "features.geojson"
        if not f.is_file():
            raise HTTPException(404, f"no layer {name}")
        return json.loads(f.read_text())

    @app.put("/api/layers/scratch")
    def put_scratch(fc: dict):
        d = layers_dir / "scratch"
        d.mkdir(parents=True, exist_ok=True)
        _write_toml({"kind": "features", "title": "Scratch"}, d / "manifest.toml")
        (d / "features.geojson").write_text(json.dumps(fc, indent=1))
        return {"ok": True}

    @app.get("/api/colormaps")
    def colormaps():
        return {name: colormap_stops(name) for name in COLORMAPS}

    pod_dir = cruise.path / "pod"

    @app.get("/api/pod")
    def get_pod(day: date, coords: geo.CoordFormat = "dm"):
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
            "notes": notes.read_text() if notes.is_file() else "",
        }

    @app.put("/api/pod/notes")
    def put_pod_notes(body: NotesBody):
        pod_dir.mkdir(parents=True, exist_ok=True)
        (pod_dir / f"notes-{body.day.isoformat()}.txt").write_text(body.notes)
        return {"ok": True}

    @app.get("/pod")
    def pod_page():
        return FileResponse(STATIC_DIR / "pod.html")

    @app.get("/api/events")
    async def events():
        async def gen():
            async for data in watch_current(cruise.path / "plan"):
                yield {"event": "version", "data": json.dumps(data)}

        return EventSourceResponse(gen())

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    basemap_dir = cruise.path / "basemap"
    if basemap_dir.is_dir():
        app.mount("/basemap", StaticFiles(directory=basemap_dir), name="basemap")
    return app
