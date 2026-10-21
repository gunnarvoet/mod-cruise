"""Import stations, moorings, and hazards from text, CSV, KML, and GeoJSON.

Every parser returns an :class:`ImportResult` with new, unsaved items. Positioned
items get their depth from the grids through :func:`apply_depths`.
"""

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Literal

from modcruise import geo
from modcruise.bathymetry import Bathymetry
from modcruise.models import Hazard, Item, Mooring, Position, Station, new_id

As = Literal["station", "hazard"]

LAT_COLUMNS = ("declat", "latitude", "lat")
LON_COLUMNS = ("declon", "longitude", "lon")
NAME_COLUMNS = ("name", "station")
DEPTH_COLUMNS = ("depth", "depth_m")
KML_NS = "{http://www.opengis.net/kml/2.2}"


@dataclass
class ImportResult:
    items: list[Item] = field(default_factory=list)
    skipped: int = 0
    messages: list[str] = field(default_factory=list)


def _skip(result: ImportResult, message: str) -> None:
    result.skipped += 1
    result.messages.append(message)


def _station(name: str, lat: float, lon: float, note: str = "") -> Station:
    return Station(id=new_id(name), name=name, position=Position(lat=lat, lon=lon), note=note)


def _mooring(name: str, lat: float, lon: float, note: str = "") -> Mooring:
    return Mooring(
        id=new_id(name),
        name=name,
        position=Position(lat=lat, lon=lon),
        action="deploy",
        mooring_id=name,
        note=note,
    )


def _depth_note(value: str) -> str:
    try:
        return f"imported depth {float(value):.0f} m"
    except ValueError:
        return ""


def _split_coords(rest: str) -> tuple[float, float]:
    """Split ``"35 12.4 N 28 40.1 W"`` or ``"-28.6683 35.2067"`` into lat and lon."""
    upper = rest.upper()
    if re.search(r"[NSEW]", upper):
        parts = re.findall(r".*?[NSEW]", upper)
    else:
        tokens = rest.split()
        if len(tokens) % 2:
            raise ValueError("odd number of coordinate tokens")
        half = len(tokens) // 2
        parts = [" ".join(tokens[:half]), " ".join(tokens[half:])]
    if len(parts) != 2:
        raise ValueError("expected two coordinates")
    return geo.parse_coord(parts[0]), geo.parse_coord(parts[1])


def parse_text(text: str) -> ImportResult:
    """One station per non-empty line: a name, then latitude and longitude in either format."""
    result = ImportResult()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        name, *tail = line.split(None, 1)  # any whitespace, so a pasted tab works
        rest = tail[0] if tail else ""
        try:
            lat, lon = _split_coords(rest)
        except ValueError as e:
            _skip(result, f"{line!r}: {e}")
            continue
        result.items.append(_station(name, lat, lon))
    return result


def _column(fields: list[str], candidates: tuple[str, ...]) -> str | None:
    lowered = {f.lower().strip(): f for f in fields}
    for c in candidates:
        if c in lowered:
            return lowered[c]
    return None


def parse_csv(text: str) -> ImportResult:
    """Stations or moorings from a CSV with a header.

    Latitude comes from the first of ``declat``, ``latitude``, ``lat`` present,
    longitude likewise; the name from ``name`` or ``station``. A ``type`` of
    ``mooring`` makes a mooring, anything else a station. ``depth`` or
    ``depth_m`` goes into the note.
    """
    result = ImportResult()
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    fields = reader.fieldnames or []
    lat_col, lon_col = _column(fields, LAT_COLUMNS), _column(fields, LON_COLUMNS)
    name_col = _column(fields, NAME_COLUMNS)
    if lat_col is None or lon_col is None or name_col is None:
        _skip(result, "header needs a name column and latitude and longitude columns")
        return result
    type_col, depth_col = _column(fields, ("type",)), _column(fields, DEPTH_COLUMNS)
    for n, row in enumerate(reader, start=2):
        if row[lat_col] is None or row[lon_col] is None:  # a short row
            _skip(result, f"line {n}: missing latitude or longitude")
            continue
        try:
            lat = geo.parse_coord(row[lat_col])
            lon = geo.parse_coord(row[lon_col])
        except (ValueError, TypeError) as e:
            _skip(result, f"line {n}: {e}")
            continue
        name = (row[name_col] or "").strip() or f"item {n}"
        note = _depth_note(row[depth_col]) if depth_col and row[depth_col] else ""
        kind = (row[type_col] or "").strip().lower() if type_col else ""
        make = _mooring if kind == "mooring" else _station
        result.items.append(make(name, lat, lon, note))
    return result


def _hazard(name: str, coords: list[tuple[float, float]]) -> Hazard:
    return Hazard(id=new_id(name), name=name, points=[Position(lat=a, lon=b) for a, b in coords])


def _take(result: ImportResult, as_: As, name: str, geom: str, coords: list) -> None:
    """Add a feature when its geometry matches ``as_``, else count it as skipped."""
    # a third value is an altitude (Google Earth, QGIS); only lon and lat are read
    if geom == "Point" and as_ == "station":
        lon, lat = coords[0][:2]
        result.items.append(_station(name, lat, lon))
    elif geom == "LineString" and as_ == "hazard":
        result.items.append(_hazard(name, [(c[1], c[0]) for c in coords]))
    else:
        _skip(result, f"{name}: {geom} not imported as {as_}")


def _kml_coords(text: str) -> list[tuple[float, float]]:
    out = []
    for token in text.split():
        lon, lat, *_ = token.split(",")
        out.append((float(lon), float(lat)))
    return out


def parse_kml(text: str, as_: As) -> ImportResult:
    """Point placemarks as stations or LineString placemarks as hazards."""
    result = ImportResult()
    root = ET.fromstring(text)
    for n, pm in enumerate(root.iter(f"{KML_NS}Placemark"), start=1):
        name_el = pm.find(f"{KML_NS}name")
        name = (name_el.text or "").strip() if name_el is not None else f"placemark {n}"
        for geom in ("Point", "LineString"):
            el = pm.find(f".//{KML_NS}{geom}/{KML_NS}coordinates")
            if el is not None:
                _take(result, as_, name, geom, _kml_coords(el.text or ""))
                break
        else:
            _skip(result, f"{name}: no Point or LineString")
    return result


def parse_geojson(text: str, as_: As) -> ImportResult:
    """Point features as stations or LineString features as hazards."""
    result = ImportResult()
    fc = json.loads(text)
    features = fc.get("features", [fc]) if fc.get("type") != "Feature" else [fc]
    for n, f in enumerate(features, start=1):
        geom = f.get("geometry") or {}
        name = str((f.get("properties") or {}).get("name") or f"feature {n}")
        coords = geom.get("coordinates", [])
        if geom.get("type") == "Point":
            coords = [coords]
        _take(result, as_, name, geom.get("type", "none"), coords)
    return result


def apply_depths(result: ImportResult, bathy: Bathymetry) -> ImportResult:
    """Fill grid depths and grid names into the result's stations and moorings.

    A note holding an imported depth gets the grid depth and the signed
    difference appended, so the file's number is kept.
    """
    items: list[Item] = []
    for it in result.items:
        if isinstance(it, Station | Mooring):
            hit = bathy.lookup(it.position.lat, it.position.lon)
            if hit is not None:
                depth, grid = hit
                note = it.note
                m = re.match(r"imported depth (-?\d+) m", note)
                if m:
                    note += f", grid {depth:.0f} m ({depth - float(m.group(1)):+.0f})"
                it = it.model_copy(
                    update={
                        "depth": depth,
                        "depth_source": "grid",
                        "depth_grid": grid,
                        "note": note,
                    }
                )
        items.append(it)
    return ImportResult(items=items, skipped=result.skipped, messages=list(result.messages))
