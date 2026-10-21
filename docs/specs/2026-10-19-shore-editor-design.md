# Shore editor and basemap: design

Date: 2026-10-19
Status: implemented 2026-10-19 on branch feature/shore-editor
Issue #2 (2026-10-20): the schedule column and the panels column of the editor and the status
column of the ship page are resizable by a drag handle on the map's edge, the width remembered
per viewer in the browser (`columns.js`). Defaults fit the schedule and "Then" tables with
names as long as `MADEIRA_2500m_W mooring deploy`; a column is capped at a share of the
viewport so a phone keeps its map.
Builds on: `docs/specs/2026-10-19-cruise-tool-design.md` (approved) and the `modcruise` library
core on `main`.

## Intent

The second unit of the cruise tool: the web editor the chief scientist uses on the laptop, and the
basemap build that gives it bathymetry. After this unit the user can open a cruise directory,
see planned items on shaded bathymetry with contours, move them by dragging, watch the schedule
recompute, save versions, and print the plan of the day. Ship mode (position feed, accounts, live
layers) is the unit after this one and reuses the map code written here.

The session the editor serves starts from nothing or from a short text list of preliminary
positions and a write-up of the cruise aims. The user places points, reconsiders the science,
moves points, checks bottom depth, checks distance to other elements, picks points on an isobath
or at a set distance from something, and ends with a station list to send around.

## Goals

- Place, move, and delete every item kind of the library on a map with shaded relief and contours.
- Schedule, margin, zone checks, and warnings recompute on every edit without a visible pause.
- Depth under the cursor and under every placed item, with the grid that answered named.
- Import a preliminary list from pasted text, CSV, or KML. Import hazards from KML or GeoJSON.
- Save versions, view and compare versions, restore, and recover unsaved work after a crash.
- Build the basemap tile set from SRTM15+ and regional grids with one command.
- Print the plan of the day from the browser.
- Smooth zoom and pan with contours on screen at every zoom of the tile set.

## Non-goals

- Ship mode: position feed, ship marker, track, accounts, token publishing, the read-only page.
  The map module is written so that page can reuse it.
- Grid, track, image, and asset layers. The only layer kind this unit writes and draws is a
  features layer, used for the scratch drawings.
- Route optimization, automatic station ordering, automatic arrival detection.
- A tide model. The spring and neap indicator is astronomical only.
- Browser support beyond current Firefox, Chrome, and Safari on a laptop.

## Anti-goals

The editor has failed when any of these holds.

- A station moved because the user meant to pan, and nothing told them.
- A station on the shelf shows a depth from the coarse grid although multibeam covers it, and
  nothing says which grid answered.
- An hour of unsaved moves is lost when the tab closes or the laptop sleeps.
- A coordinate typed in degrees and minutes is read as something else, or the parser's reading is
  invisible until the export is wrong.
- Zooming stalls while contours render.
- Building the basemap for the Cook cruise takes more than one command and one coffee.

## Constraints

- Python throughout the server. Plain JavaScript modules in the browser, no build step, every
  asset vendored into the package. No internet needed after installation.
- All library rules from the first design hold: coordinates in decimal degrees, longitude in
  `[-180, 180)`, times UTC, plan JSON format version 1, params snapshotted per version.
- Cruise area for the first use is Madeira, roughly 32 to 33.4 N and 17.6 to 16 W. Mid and high
  latitudes up to about 80 degrees, no dateline, Web Mercator.
- The grids on hand for Madeira (verified 2026-10-19 under `~/Projects/madeira/data`):
  - three DY202 multibeam grids at 25, 50, and 100 m, variable `depth` positive down, coordinates
    `lat` and `lon`, NaN outside coverage;
  - the EMODnet grid `external/bathy/madeira_emodnet_bathy.nc`, about 115 m, variable `elevation`
    negative below sea level, coordinates `latitude` and `longitude`, NaN over the island;
  - SRTM15+ V2.6 at `~/Data/bathymetry/smith_sandwell/SRTM15_V2.6.nc`, variable `z`.
  The library's `Bathymetry` class today assumes `lat`, `lon`, and `z`. It reads none of the
  regional files as they are.
- The preliminary station list for the Cook cruise exists as a CSV with columns `name, type, lon,
  lat, depth_m, dist_cable_m` and as a KML of placemarks. The cable comes as a KML line.

## Decisions from the design conversation

These are the user's, made on 2026-10-19.

- The editor is its own page with three columns, schedule list left, map center, item and
  parameter panels right, as in the planner wireframe. The ship screen is a separate page later.
  Both share the map module.
- Map features wanted: transect builder, depth profile along a line, highlight of any isobath,
  group move and rotate, snap to contour while dragging, place at distance and bearing, measure
  tool, a scratch layer for alternatives.
- Session features wanted: undo and redo before save, version compare with ghosts on the map, a
  time budget summary with a day-by-day bar, a map snapshot as PNG, and a spring and neap
  indicator per scheduled item.
- The four anti-goals about accidental moves, wrong grid, lost edits, and coordinate mixups are
  requirements, each with the fix named below.
- Web framework, map library, and tiling are the builder's calls. Made below.

## Cruise configuration additions

`cruise.toml` gains a grid list and a basemap section. `CruiseConfig` gains the matching fields.

```toml
[[bathymetry]]
name = "em710-25m"
path = "/home/gunnar/Projects/madeira/data/cruises/dy202/mb/proc/dy202_em710_shelf_25m.nc"
var = "depth"
positive_down = true

[[bathymetry]]
name = "emodnet"
path = "/home/gunnar/Projects/madeira/data/external/bathy/madeira_emodnet_bathy.nc"
var = "elevation"

[[bathymetry]]
name = "srtm15"
path = "/home/gunnar/Data/bathymetry/smith_sandwell/SRTM15_V2.6.nc"
var = "z"
global = true

[basemap]
box = [-17.6, -16.0, 32.0, 33.4]   # west, east, south, north. Default: regional grids plus 0.2 deg
max_zoom = 14                      # inside the box
global_max_zoom = 6
contour_interval_m = 200
thick_contours_m = [1000, 2000, 3000, 4000]
shore_contour_m = 100
colormap = "Blues_r"
```

Grids are listed finest first. Exactly one grid is `global`. Relative paths resolve against the
cruise directory. Coordinate names are detected from `lat`, `latitude`, `y` and `lon`,
`longitude`, `x`. `positive_down` defaults to false. The contour and colormap defaults are the
ones the user's Madeira `Topo` class draws with.

`Bathymetry` is constructed from this list and gains `lookup(lat, lon)` returning the depth and
the name of the grid that answered. `fill_depths` writes that name into a new optional item field
`depth_grid` on `Station` and `Mooring`. Format version stays 1, since the field is optional.

## Basemap build

`modcruise basemap cruise-dir/ [--force]` writes one tile set to `basemap/`:

- `basemap/terrain/{z}/{x}/{y}.png`, Terrain-RGB encoded elevation (negative below sea level),
  256 by 256, Web Mercator. Zoom 0 to `global_max_zoom` for the whole globe from the global grid.
  Zoom `global_max_zoom + 1` to `max_zoom` for tiles that intersect the box, sampled from the
  grid stack with the finest covering grid winning per pixel and NaN filled from the next coarser
  grid, so the box has no holes.
- `basemap/manifest.toml` with the box, zoom range, grid names, contour defaults, colormap, and
  build time.

Existing tiles are kept unless `--force`. Progress prints tile counts per zoom. Rendering is numpy
sampling of each grid at the tile's pixel centers, bilinear between nodes, with PNG writing
through Pillow. The global grid is 6.5 GB and is read in windows, never whole.

Everything else is drawn in the browser from these tiles: color relief by elevation, hillshade,
contours at the configured interval with thick lines at the configured levels. The shore contour
and the highlighted isobath are computed on the server from the source grids for the current view,
since maplibre-contour draws multiples of an interval only. The user can change the contour
interval and the colormap in the layer panel without a rebuild. Land is elevation above zero and
gets a flat land color.

Sizing with the defaults for the Madeira box: about 5500 global tiles and about 6500 box tiles,
one PNG each, verified by the builder in the first task against the real grids.

## Server

FastAPI on uvicorn, started by `modcruise serve cruise-dir/ [--host 127.0.0.1] [--port 8000]
[--open]`. Solo mode only in this unit. A `cruise.toml` with `mode = "ship"` starts in solo mode
with a warning on the console.

Routes, all JSON unless stated:

- `GET /` the editor page. `GET /pod` the plan of the day page.
- `GET /api/cruise` config, basemap manifest, current version number, version list.
- `GET /api/plan` current plan with meta. `GET /api/plan/{version}` one version.
- `POST /api/compute` body is a plan. Returns schedule rows, end, margin, zone violations split
  into hard and soft, time budget, and the moon phase per row and per day. This is the one call
  the browser makes after every edit. Pure computation, nothing written. A plan that cannot be
  scheduled, for example one without a first port that has a departure time, returns an `error`
  string and empty rows with status 200, so the editor keeps working while the user adds the
  port.
- `POST /api/plan/save` body is plan, message, force. Returns the saved plan or 409 when the
  version on disk is newer, with the current version number in the body.
- `POST /api/plan/restore` body is version and message.
- `GET /api/depth?lat=&lon=` depth and grid name. `POST /api/depths` batch of positions.
- `GET /api/profile?lat1=&lon1=&lat2=&lon2=&n=` depths and grid names at `n` points along the
  great circle.
- `GET /api/snap?lat=&lon=&depth_m=&radius_nm=` the nearest point on that isobath within the
  radius, from the finest grid covering the point, computed with contourpy on a window of the
  grid. 404 when the isobath is not within the radius.
- `POST /api/import` body is `format` (text, csv, kml, geojson), `as` (station, hazard), and the
  content. Returns items with new ids, unsaved. Text accepts one item per line, name followed by
  latitude and longitude in either decimal degrees or degrees and decimal minutes with hemisphere
  letters, through `geo.parse_coord`. CSV takes a header with `name` and any of `lat`, `latitude`,
  `declat` and `lon`, `longitude`, `declon`, optional `depth` or `depth_m`, optional `type` where
  `mooring` maps to a mooring and anything else to a station. For KML and GeoJSON, `as` selects
  the geometry: `as=station` imports Point features only, `as=hazard` imports LineString features
  only, and the response reports the count of skipped features. The Madeira cable KML holds 85
  Point placemarks for course changes beside its one LineString, so an import that took every
  feature would be wrong on the first file the user opens. Imported positioned items get their
  depth from the grid stack with the grid name, like a dropped point. A depth column in the file
  goes into the item note together with its difference from the grid depth, so the file's number
  is kept and the depth stays live when the item moves. User's decision, 2026-10-19.
- `GET /api/export/{csv,nc,geojson,kml}` the current plan through the library exporters, as a
  download. `?coords=dm|decimal` for CSV.
- `GET /api/layers` features layers in `layers/`. `PUT /api/layers/scratch` writes
  `layers/scratch/manifest.toml` and `features.geojson`.
- `GET /api/pod?day=&coords=` plan of the day rows and the day's notes. `PUT /api/pod/notes`
  writes `pod/notes-YYYY-MM-DD.txt` in the cruise directory.
- `GET /api/events` server-sent events. One event kind in this unit, `version`, sent when
  `plan/current` changes on disk, polled once a second. The browser uses it to show that a newer
  version exists, for example after a save from a notebook.
- `GET /basemap/...` and `GET /static/...` files.

Moon phase comes from the `astral` package, phase in days since new moon for the date of each
row's arrival and for each day of the cruise. The response also gives days since the nearest
syzygy (new or full) so the client can draw spring and neap.

Grids stay open for the life of the server. Depth lookups take under a millisecond, so the
cursor readout polls the server, debounced to one request per 50 ms.

## Browser

MapLibre GL JS, vendored, with maplibre-contour, vendored, for contour lines from the terrain
tiles. Both BSD-3. MapLibre's `raster-dem` source with the Terrain-RGB encoding, a `color-relief`
layer for the shaded bathymetry, a `hillshade` layer over it, and the contour layers from
maplibre-contour. Items, route, zones, ghosts, scratch, and the transect preview are GeoJSON
sources with circle, line, fill, and symbol layers. No framework, no bundler. Modules under
`src/modcruise/web/static/`:

- `map.js` the map, the basemap layers, the item layers, and the interaction modes. Written so
  the ship page can import it with editing off.
- `state.js` the plan in memory, the undo and redo stacks, the dirty flag, and the draft in
  browser storage.
- `schedule.js` the left column. `panels.js` the right column. `importer.js` the import dialog.
- `geo.js` haversine distance, initial bearing, destination point, intermediate point, and the
  coordinate parser and formatters, mirroring `geo.py`. Tested with the node test runner against
  the same numbers as the Python tests.
- `app.js` wiring.

### Layout

Three columns. Left, the schedule list: one row per item in order with name, kind summary,
steaming hours, work hours, arrival, and warning marks, drag to reorder, click to select. Header
with the end time, the allowed end, and the margin, colored by sign. Footer with add buttons for
port, station, mooring, tow, waypoint, weather block, and hazard, the import button, the time
budget toggle, and the restart from now action.

Center, the map. A toolbar on the map with the modes select, add station, add mooring, draw tow,
draw hazard, measure, scratch draw, and transect. Ports are added from the schedule footer, and
the port panel has the departure datetime field, since a new cruise starts from an empty plan
and the schedule needs a first port with a departure time. A readout at the bottom left with cursor
position in both formats, depth, and grid name. A layer panel at the top right with toggles for
relief, hillshade, contours, zones, route, labels, scratch, and ghosts, the contour interval
field, the isobath highlight field, and the colormap select.

Right, the panel for the selected item with the fields its kind has, and below it the cruise
parameters behind a lock. The bottom of the right column holds save, versions, exports, snapshot,
and print.

The depth profile and the time budget open as a strip under the map, one at a time.

### Interaction rules

- Click selects. Only a selected item drags. Dragging anywhere else pans. After a drop the
  schedule row flashes and the undo stack grows. This is the fix for accidental moves.
- Shift-click extends the selection. Dragging a multi-selection moves all of it by the same
  offset in a local flat frame around the selection's centroid. A rotate handle at the centroid
  rotates the selection in that frame. Tow lines move as a whole. Their end points drag one at a
  time when the tow alone is selected.
- While dragging, the readout follows the cursor with depth and grid name. On drop the server's
  depth and grid name are written to the item with `depth_source = "grid"`. A hand-typed depth
  sets `depth_source = "user"` and is never overwritten by a later move until the user clears it.
  The item panel shows the grid name next to the depth. This is the fix for the wrong grid.
- Holding a key named in the toolbar while dragging snaps to the nearest contour drawn on screen,
  through the snap route with the contour's depth. The highlighted isobath counts as a contour.
- The transect dialog takes two end points, by click or typed, a count or a spacing in nautical
  miles, a name prefix, and a work block template. It previews the stations on the map and adds
  them on confirm.
- Place at distance: with one item selected, the panel accepts a distance and a bearing from
  another item chosen from a list, and moves the selected item there.
- Measure: two clicks give distance and bearing, drawn on the map until the next mode change. The
  item panel always shows distance and bearing from the previous positioned item.
- Depth profile: with a tow selected, or two items selected, the strip under the map draws the
  bottom along the great circle from the profile route, as an inline SVG with depth on the
  vertical axis and distance on the horizontal.
- Every edit calls the compute route and redraws. A hard zone violation that the edit introduced
  reverts the edit, shows the message on the item, and leaves the undo stack untouched. Hard
  violations already present before the edit stay as marks and block nothing, so a plan imported
  with stations inside a hazard standoff stays editable. The compute response gives each
  violation a stable key of zone id, item id, and leg for this comparison. Imports, restores, and
  draft recovery do not pass through this gate. Soft violations show on the row and as a warning
  mark on the map. The standoff distance and the soft or hard mode of each hazard and mooring are
  editable in the item panel, since OBS positions can sit close to a hazard line by
  design and the default standoff is 0.5 nm hard.
- Coordinate fields accept both formats and echo the parsed value in the other format under the
  field on every keystroke. An unparsable field shows red and is not applied. This is the fix for
  coordinate mixups.
- Undo and redo by keyboard and buttons, over plan snapshots. The stack clears on save, restore,
  and reload.
- The draft: after every edit the plan and the version it was loaded from go to browser storage
  under the cruise id. On open, when a draft exists for the current version, the editor offers to
  restore or discard it. When a newer version exists on disk, it still offers the draft and says
  which version it was based on. This is the fix for lost edits.
- Save asks for a message. On 409 it offers reload, which discards nothing because the draft
  stays, or force. The SSE version event shows a banner that a newer version exists.
- Versions: a list with number, author, time, message. Any version opens read-only in the same
  page with a banner, can be set as the compare version, and can be restored, which asks for a
  message. Compare draws the other version's items as grey ghosts and lists added, removed,
  moved with distance, reordered, and changed fields by item id.
- Time budget strip: hours steaming, working by item kind, settling, weather, and the end margin,
  plus a bar per UTC day with items as blocks, daylight shaded at the ship position as it moves
  through the day with lines at sunrise and sunset, and the moon phase glyph per day. Each schedule row shows the moon glyph with
  days since the nearest syzygy, with a tooltip that spring tide lags syzygy by a day or two
  depending on place.
- Arrived now and departed now buttons in the item panel set actual times from the server clock,
  editable by hand. Drop preview per row shows the end time without that item. Restart remaining
  from now sets the anchor on the current item. These exist in the editor because the editor at
  sea is the same page.
- Parameters are locked. Unlock, edit, and the schedule recomputes with the edited params. Save
  snapshots them into the version, as the library already does.
- Scratch drawings: points, lines, and polygons with a label, drawn in scratch mode, saved on
  every plan save and on an explicit save, into the scratch features layer, not versioned.
- Snapshot: the map canvas as PNG with labels, through MapLibre's canvas with
  `preserveDrawingBuffer`, downloaded as cruise id, version, and time.
- Light and dark theme, remembered in the browser.

### Plan of the day page

`/pod?day=YYYY-MM-DD&coords=dm` renders the library's rows as the wireframe shows. The header
has ship, cruise, version, save time, times UTC, and the local offset. Below it the table with
transit rows, then the notes field, saved on blur. A day picker and the coordinate toggle sit at
the top, hidden in print. Print CSS for A4 and letter. Printing and PDF go through the browser.

## Testing

- Python: pytest with FastAPI's test client against a cruise directory built in a temporary
  folder with a small synthetic grid stack, two fine grids with a NaN hole and a coarse grid.
  Routes compute, save with 409, restore, depth with grid name, profile, snap, import of each
  format with the Madeira CSV header, exports, pod notes, events.
- Basemap: tile encoding round trip, finest grid winning, NaN filled from the coarser grid, land
  positive from the synthetic global grid, tile indices for the box at zoom 7 and 14 against
  hand-computed values. One test marked slow against the real Madeira grids, skipped when the
  files are missing.
- JavaScript: node test runner for `geo.js` and `state.js`, same numbers as the Python tests for
  distance, bearing, destination, and parsing. Undo, redo, and draft round trip.
- Browser: no automated test. The builder checks smooth zoom with contours on at zoom 14 in the
  Madeira box and the drag rules by hand, and records what was checked in the plan.

## Dependencies

Added to the package: `fastapi`, `uvicorn`, `sse-starlette`, `astral`, `pillow`, `contourpy`,
`matplotlib` (for named colormaps only, at basemap build time). Dev: `httpx` for the test client.
Vendored under `src/modcruise/web/static/vendor/`: `maplibre-gl` and `maplibre-contour`, with
their licenses and the version written in a `VERSIONS` file. Versions on the registries on
2026-10-19: maplibre-gl 6.15.0, maplibre-contour 0.1.1, fastapi 0.148.0, uvicorn 0.54.0, astral
3.2, pillow 13.0.0, contourpy 1.4.0, matplotlib 3.11.2. The builder pins what uv resolves. The
`color-relief` layer needs MapLibre GL JS 5.6.0 or later.

## Left to the builder

- Order of tasks, with the basemap build and a contour performance check first, since a slow
  contour render changes the browser design. Fallback if maplibre-contour is too slow at zoom 14:
  contours precomputed at build time with contourpy into GeoJSON per zoom band in the box, with
  the live isobath still from the snap route's grid window.
- Tile sampling method, nearest or bilinear, and window size for the global grid.
- Exact schema of the compute response, the import response, and the SSE event.
- Ids for imported and new items. Stable, unique within the plan, readable.
- The colormap table shipped to the browser for the named colormaps.
- Keyboard shortcuts, the snap key, and the styling within the wireframe's look.
- How the ship page later shares `map.js`. An `editable` flag is enough, and nothing more is
  designed here.
