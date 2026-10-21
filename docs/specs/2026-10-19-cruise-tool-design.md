# Cruise planning and execution tool: design

Date: 2026-10-19
Status: draft for review

## Intent

One tool that covers a research cruise from station picking on shore to the live map on the ship.
Today the plan is a Python script that plots stations, and every move of a station means retyping
coordinates and re-running the plot. On the ship the same script is edited by hand and a table is
printed for the bridge. Nobody else aboard can see where the ship is relative to the plan without
asking.

The tool replaces this with a map you edit by dragging, a schedule that recomputes on every edit,
and a shipboard web page everyone aboard can open.

## One application

Planning and execution are one application. Adjusting the plan at sea is the same action as
planning on shore: move a station, change a duration, recompute the schedule. A separate planning
tool would either duplicate the map editor or leave the ship without one.

The application has two parts.

- A Python library holding the data model, the time model, the schedule, the readers and writers,
  and the layer publishing API. Usable from a notebook or script with no server running.
- A web application on top of the library. On shore it runs on the user's laptop in solo mode with
  no accounts. On the ship it runs on a laptop or server on the ship LAN with accounts for editors
  and anonymous read-only access for everyone else.

The shore plan is version one of the ship plan. Same files, same code, different configuration.

## Users

- Chief scientist (the user). Plans on shore, mostly alone. Edits the plan at sea.
- One or two more editors at sea, for example a watch lead. Named accounts.
- Everyone else aboard: science party and bridge. Read-only map in a browser. Their questions are
  where are we, how long to the next station, what are the next stations, are we near a surface
  front.
- The bridge also receives a printed plan of the day in degrees and decimal minutes.

## Goals

- Pick station, mooring, and towed-section positions on a map with bathymetry, by clicking and
  dragging. Zoom and pan must stay smooth with contours and a few raster layers on screen.
- Schedule recomputes on every edit: steaming time between port, stations, and working area, work
  time per item from the time model, arrival and departure times, margin to the allowed end.
- Export station lists with steaming times.
- Shipboard read-only map with live ship position, actual track, planned route, next stations,
  countdown and ETA.
- Toggleable layers. Adding a layer from Python on the ship, for example freshly processed
  multibeam bathymetry as a netCDF grid, must take a few lines and no map code.
- Drifting assets that report their own positions appear as a layer with a trail.
- Re-plan at sea when durations slip, with the consequence for the end date visible at once.
- Plan of the day printable for bridge and science team.
- Works with no internet connection.

## Non-goals

- No automatic station ordering or route optimization. The user orders the schedule.
- No ECDIS or navigation function. The bridge navigates with its own systems.
- No sea-ice, meteorology, or model product fetching. Those arrive as files the user publishes as
  layers.
- No real-time merge of concurrent edits. Last save wins, with a warning when the version on disk
  is newer than the one being saved.
- No phone app. The read-only page works in a phone browser, that is all.

## Anti-goals

The tool has failed, even if it runs, when any of these holds.

- Per-cruise setup takes more than an afternoon.
- Adding a layer needs more than a few lines of Python or a step outside Python.
- Zooming is sluggish, or the map stalls while a layer renders.
- A mistaken edit of the cruise parameters is hard to notice or hard to undo.
- The plan on screen and the plan the bridge holds disagree without anyone being able to tell.

## Constraints

- Python throughout the library and server. Managed with uv, src layout, uv_build backend, ruff,
  pytest.
- netCDF and xarray are the native data formats for grids, tracks, and exports.
- No internet at sea. Every browser asset is vendored. Bathymetry is rendered to tiles before the
  cruise.
- The ship position feed differs between ships: UDP broadcast, files on a share, or something to
  poll.
- The user does not want to make web front-end choices. Those are the builder's, within the
  responsiveness requirement.

## Data model

A cruise is a directory on disk. Everything in it is a plain file a Python user can open.

```
cruise-dir/
  cruise.toml        name, ship, time zone offset for display, position feed config, mode
  users.toml         editor accounts, hashed passwords (absent in solo mode)
  params.toml        cruise parameter set (see time model)
  plan/
    v0001.json ...   every saved plan version, immutable once written
    current          name of the current version
  layers/<name>/     one directory per published layer: manifest plus data or tiles
  track/             ship position log, append-only, plus a netCDF export on demand
  assets/<name>/     drifting asset position logs
  basemap/           bathymetry tiles rendered before the cruise
```

A plan is an ordered list of items. Item kinds:

- port: start and end of the cruise, with departure time on the first.
- waypoint: a position with no work, for routing around something.
- station: a point with one or more work blocks. Work block types are CTD, microstructure, and
  custom (fixed duration with a label).
- mooring: a point with a deploy or recover block.
- tow: a line (start and end point, straight) with tow speed and deploy and recover blocks.
- weather block: a contingency of fixed duration, no position, placed anywhere in the order.

- hazard: an undersea cable, pipeline, or other fixed obstacle, as a line or a point, with a
  standoff distance. No work, no schedule entry. Present for the whole cruise.

Moorings have a watch-circle radius with a default in the parameters and a per-item override. A
mooring's watch circle is active from the actual departure of its deploy item to the actual
departure of its recover item, or for the whole cruise when the mooring is already in the water at
the start. Hazards are always active. Active watch circles and hazard standoffs are drawn on the
map in every view. Each circle and standoff is either soft or hard, set per item with a default in the parameters. A
soft one warns when a station, tow line, or route leg falls inside it and lets the edit stand. A
hard one refuses the edit and keeps the previous position.

Every item has a name, a priority (essential or optional), an optional daylight-only flag, an
optional extra time in hours, a free-text note, and the fields its kind needs. Geolocated items
have a water depth, filled from the base bathymetry when placed and editable by hand, with a flag
recording whether the value is from the grid or from the user.

At sea an item also has actual times: arrived and departed. An editor sets them with "arrived now"
and "departed now" buttons that take the time from the server clock, and can edit them by hand.
There is no automatic arrival detection from the position log (my call: geofencing needs tuning
per item kind and misfires at waypoints and during tows, and two button presses per station is
cheap). An item with an actual arrival and no departure is the current item. Its departure is
planned as actual arrival plus planned work. Items with an actual departure are frozen. The
schedule recomputes from the current item onward.

A CTD work block has a cast depth that defaults to water depth minus a bottom-altitude parameter
and can be set lower for a shallow cast. Item identifiers are stable across versions, so actual
times survive a revert to an earlier version.

The plan file is JSON. Exports: CSV station list with steaming legs, netCDF, GeoJSON, KML, and the
plan of the day as HTML for printing.

Coordinates are stored in decimal degrees. The user interface accepts and displays decimal degrees
and degrees with decimal minutes, chosen per view.

## Time model

Parameters live in `params.toml`, one set per cruise.

- transit speed, knots
- settle time on arrival at a station, minutes
- CTD: descent speed, ascent speed, slow-zone height above bottom, slow-zone speed, per-bottle stop
  time, number of bottles default, bottom altitude for a full-depth cast, fixed overhead per cast
  (deck work, deploy, recover)
- daylight: minimum sun elevation, -6 degrees (civil twilight) by default, used only for warnings
- mooring: deploy duration, recover duration, default watch-circle radius
- hazard: default standoff distance
- microstructure: time per profile, default profile count
- tow: default tow speed, deploy duration, recover duration
- plan of the day: lookahead hours past midnight, default 12

Work time per item:

- CTD cast: descent to the slow zone at descent speed, slow zone at slow speed, the same two
  segments up at ascent speed and slow speed, plus bottle stops, plus overhead. The slow zone applies
  on the way down. Whether it also applies on the way up is a parameter.
- Microstructure: profiles times time per profile, or a fixed block.
- Mooring: fixed block by type.
- Tow: length over tow speed, plus deploy and recover.
- Custom: the given duration.
- Settle time is added once per geolocated item.
- Extra time is added per item.

Transit between consecutive geolocated items is great-circle distance over transit speed. A tow
ends at its end point, and the next transit starts from there. Weather blocks add their duration
with no position.

The daylight-only flag never moves an item. The schedule warns when the sun at the item's
position drops below the minimum elevation at any time from arrival to departure, sampled every
10 min along a tow's track. The editor decides what to do (my call: an automatic delay to sunrise
would need a wait row in the schedule, and the editor usually reorders instead).

The schedule starts at the departure time of the first port and lays items end to end. The result
per item is distance from the previous item, steaming time, arrival, work duration, departure. The
total ends at the arrival time at the last port, compared to the allowed end time from
`cruise.toml`.

Parameter edits in the web interface are locked by default. The editor unlocks, edits, and the
change is saved as a new plan version with the parameters snapshotted into it, so a plan version
always carries the parameters it was computed with. Reverting a version reverts the parameters.

## Re-planning at sea

When an item takes longer than planned, everything after it moves later. The margin to the allowed
end shows the overrun. The editor then reorders, shortens, or drops optional items by hand. The
tool never drops an item on its own.

Per item, a drop preview shows the new end time if that item were removed, without saving. Done
items are frozen. A "restart remaining from now" action sets the current item's departure to the
current time and recomputes everything after it.

Every save writes a new version with author, time, and a one-line message. Any version can be
viewed and restored.

## Shipboard map

A web page on the ship LAN, no login for viewing.

- Map with bathymetry, planned route as a dashed line, planned items with labels, actual ship
  track as a solid line, ship marker with speed over ground and heading.
- Done items greyed, current target highlighted.
- Status area: position, UTC time, countdown and ETA to the next item, the next several items with
  planned times, plan version and time of last save.
- The status area can be a column beside the map or a strip below it. The viewer switches between
  the two. Light and dark theme, switchable. Both choices remembered in the browser.
- Layer list with toggles. Layers come from the layers directory. No front is drawn; the SST layer
  answers the front question.
- The page updates itself without reloading: position every few seconds, plan and layers when they
  change.

ETA to the next item is my call: distance to go over the current speed over ground when the ship is
moving faster than a threshold, over the planned transit speed otherwise. The schedule itself always
uses the planned transit speed.

The editor view is the same map with editing enabled behind a login. It adds the schedule list, the
item panel, the parameter panel, the version list, and the export and print actions.

## Layers

A layer is a directory with a manifest naming its kind, title, legend, and style, plus its data.
Kinds:

- grid: a two-dimensional field on latitude and longitude from a netCDF file, rendered with a
  colormap and value range. Covers satellite SST, SSH, multibeam bathymetry, model fields.
- features: points, lines, and polygons as GeoJSON with per-feature style. Covers planned
  alternatives, survey boxes, EEZ lines, anything drawn.
- track: time-stamped positions with an optional variable to color by. Covers thermosalinograph and
  ADCP traces from shipboard data.
- image: a georeferenced image with corner coordinates. Covers a satellite image already rendered
  elsewhere.
- assets: the drifting asset logs, one layer per asset group, each asset as current position plus
  trail.

The publishing API is the main entry point from Python. Sketch, to be refined by the builder:

```python
from modcruise import Cruise

c = Cruise.connect("http://ship-laptop:8000", token=...)   # or Cruise.open("cruise-dir/") on shore
c.publish_grid(ds.bathy, name="mb-day3", title="Multibeam day 3", cmap="Blues_r", vmin=-4500, vmax=-1500)
c.publish_features(gdf_or_geojson, name="survey-box")
c.publish_track(ds_tsg, name="tsg", color_by="sst")
```

`publish_grid` accepts a regular latitude-longitude grid directly. A grid in projected coordinates
(for example UTM multibeam products) is reprojected inside `publish_grid` when the dataset carries a
coordinate reference system, so the caller never leaves Python. The builder picks the reprojection
dependency.

A grid layer must appear on the map within about a minute of publishing for a grid of the size of a
day of multibeam, and must not block the map while it is being prepared. The builder chooses how
grids are tiled. A command-line equivalent of each publish call exists for use from the shell.

Layers published in solo mode on shore ship with the cruise directory.

## Position feed

One adapter per feed kind, selected in `cruise.toml`, all producing the same position record of
time, latitude, longitude, speed over ground, heading, and depth where available.

- udp: listens on a port, parses NMEA sentences or a configurable line format.
- file: tails a file or watches a directory for new files, with a configurable column mapping.
- http: polls a URL at an interval, with a configurable field mapping.
- replay: replays a recorded log at any speed, for testing and demonstration.
- underway: uses the user's `underway` package (`~/Projects/python/underway`), which already
  syncs and parses GPS, met, TSG, and ADCP files from the Sikuliaq, Discovery, Armstrong, and
  Revelle into xarray datasets with common variable names (`lon`, `lat`, `sog`, `cog`, `heading`,
  `sst`, `sss`). The adapter calls `Cruise.sync("gps")` and `Cruise.read("gps")` on an interval and
  takes the last record. On ships served by `underway`, this is the default adapter. The same
  package feeds the track layers (TSG, ADCP) through `publish_track`.

  `underway` syncs and parses whole files, so this adapter polls at 30 to 60 seconds and reads
  only the newest raw file, which may need a small "latest record" helper added to `underway`.
  Where a ship broadcasts positions over UDP, the udp adapter is the live source and `underway`
  supplies the track layers. The adapter touches only `Cruise.sync`, `Cruise.read`, and the core
  variable names, with the `underway` version pinned. No other adapter imports `underway`.

The first adapter to build and test is `underway` against the Discovery TechSAS fixtures in
`underway/tests/data/discovery`, followed by `replay` and `file`. UDP and HTTP come when a ship
needs them.

Positions are logged at a configurable interval. The log exports to netCDF.

Drifting assets use the same adapter interface with a per-asset identifier. The first concrete
asset adapter is a file watcher for a directory of position files, since the delivery path for
asset positions differs per project. Others are added as needed.

## Plan of the day

An HTML page laid out for printing, with a coordinate format toggle. Covers the chosen day from
midnight to midnight plus the lookahead. Columns: time, item, work, latitude, longitude, depth,
duration. Transit legs appear as rows with distance and duration. A free-text notes field per day.
Header carries ship, cruise, plan version, save time, and the display time zone offset against UTC.
Times are in UTC with the local offset stated once in the header. Printing goes through the browser,
which also gives PDF.

## Bathymetry

Before the cruise, the user builds the base map from the SRTM15+ global grid (the user has
`SRTM15_V2.6.nc` and `SRTM15_V2.5.5.nc` under `~/Data/bathymetry/smith_sandwell/`, about 6.5 GB
each) and any regional multibeam grids, which arrive gridded on latitude and longitude in netCDF,
into a tile set in the basemap directory. One command does it. The tile set covers the globe at low zoom
from the global grid and a user-given regional box at high zoom from all grids (my call, to keep
the tile set small). The tile set includes a shaded color relief and contour lines at user-chosen
intervals. The depth lookup for placed items reads the same source
grids, with the finest grid covering the point taking precedence.

## Accounts

Ship mode has editor accounts in `users.toml` with hashed passwords, created with a command-line
tool. Viewing needs no login. Solo mode has no accounts and no login. A publish from Python in ship
mode authenticates with a token issued to an editor account.

## Technical choices made here

- Backend: Python, served by an ASGI server, with server-sent events for live updates. The builder
  picks the framework.
- Front end: a WebGL map library so zooming stays smooth with many contour lines and raster
  overlays. Plain JavaScript modules without a build step, all assets vendored into the package.
- Storage: files as laid out above. No database server. The builder may use SQLite for the
  position log if the append-only file proves slow, as long as the netCDF export stays.
- Package name `modcruise`, command `modcruise` with subcommands `serve`, `basemap`, `publish`,
  `user`, `export`.
- Deployment on the ship: `uv run modcruise serve cruise-dir/` on a laptop on the ship LAN. No
  containers required.

## Left to the builder

- Choice of web framework, map library version, tiling method for grids, and contour generation.
- Internal plan JSON schema, as long as the item kinds and fields above are represented.
- Exact layout and styling of the two shipboard layouts and the editor, following the wireframes in
  `.superpowers/brainstorm/` from the design session.
- Testing strategy. The time model and the schedule need unit tests with hand-computed cases.
  Adapters need tests against recorded samples.

## First target

The user sails on the Cook in November 2026. The ship's data system is expected to resemble the
Discovery's, with TechSAS netCDF files on a share, which the `underway` package already reads. The
build order follows from that deadline: library and time model, shore editor, basemap build,
shipboard map with the `underway` and `replay` adapters, layers, plan of the day, accounts.

## Map extent

Cruises are at mid and high latitudes, up to roughly 80°, with no crossing of 180° longitude. Web
Mercator is adequate. Polar projections and dateline wraparound are out of scope.
