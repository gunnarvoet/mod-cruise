# modcruise

Research cruise planning and execution. Pick stations, moorings, and towed sections on a map with
bathymetry, compute the schedule from a per-cruise time model, re-plan at sea when durations slip,
and serve a read-only map with the live ship position to everyone aboard. One application: the
shore plan is version one of the ship plan.

![The shipboard page during a cruise: plan items, route and ship over relief, contours and a
multibeam grid layer, with the ship track colored by an underway variable, and the schedule and
layer toggles in the strip below](docs/img/ship-page.png)

Status: library core, shore editor with basemap tiles, ship mode with position feeds, the live
projection, the read-only shipboard page, editor accounts, and grid and features layers with
publishing from Python. Changes in `HISTORY.md`, design in `docs/specs/`.

```sh
uv sync
uv run pytest
node --test tests/js/
```

## Example

```python
from datetime import UTC, datetime
from pathlib import Path

from modcruise import (
    Bathymetry,
    Cruise,
    CruiseConfig,
    Plan,
    Port,
    Position,
    Station,
    Tow,
    WorkBlock,
    export,
)

cfg = CruiseConfig(
    name="Test",
    ship="RRS Discovery",
    cruise_id="DY999",
    allowed_end=datetime(2027, 3, 14, 18, tzinfo=UTC),
)
c = Cruise.init(Path("DY999"), cfg)

plan = Plan(
    params=c.plan.params,
    items=[
        Port(
            id="p0",
            name="P",
            position=Position(lat=0, lon=0),
            depart=datetime(2027, 3, 1, 8, tzinfo=UTC),
        ),
        Station(
            id="s01", name="S01", position=Position(lat=1, lon=0), work=[WorkBlock(kind="ctd")]
        ),
        Station(
            id="s02", name="S02", position=Position(lat=2, lon=0), work=[WorkBlock(kind="ctd")]
        ),
        Tow(id="t1", name="T1", start=Position(lat=1, lon=0.5), end=Position(lat=1, lon=1)),
        Port(id="p1", name="P", position=Position(lat=0, lon=0)),
    ],
)

bathy = Bathymetry([Path.home() / "Data/bathymetry/smith_sandwell/SRTM15_V2.6.nc"])
plan = c.fill_depths(bathy, plan)
plan = c.save(plan, author="gv", message="first stations")

s = c.schedule()
for r in s.rows:
    print(f"{r.arrive:%m-%d %H:%M}  {r.name:5}  {r.distance_nm:6.1f} nm  {r.work_hours:5.2f} h")
print(s.end, s.margin_hours)

export.to_csv(s, Path("stations.csv"), coord_format="dm", plan=plan)
```

Plan of the day for the bridge, in degrees and decimal minutes:

```sh
uv run modcruise pod DY999 --day 2027-03-01 --coords dm
```

A tow gives a start row and an end row. A tow with the "gear towed" box unchecked (`towed =
false`) is a line the ship runs with nothing in the water. Its rows read "line at 7.0 kn, 3 nm"
and "end of line", and it has no deploy or recover time.

`--tex pod.tex` writes the same table, with the day's notes, as a LaTeX document for further
editing. Add `--notes` to include item notes. The LaTeX button on the plan-of-the-day page
downloads the same file. Every row has an `\itemnote{...}` line under it to edit, commented out
where the item has no note.

## Shore editor

The editor is a local web page over a cruise directory: schedule on the left, map in the middle,
item panel and parameters on the right. Edits recompute the schedule on every change. Save writes
a new plan version.

Bathymetry comes from a list of grids in `cruise.toml`, finest first. The first grid that has a
value at a point answers the depth lookup. The global grid fills the rest of the map.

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

Build the tiles once, then serve:

```sh
uv run modcruise basemap DY999
uv run modcruise serve DY999 --open
```

The build writes Terrain-RGB tiles to `basemap/terrain/` and keeps existing tiles unless
`--force`. Relief, hillshade, and contours are drawn in the browser from the tiles. The contour
interval and the colormap change in the layer panel without a rebuild.

The `plan` checkbox in the layer panel, and the `plan` chip on the ship page, hide the plan's
stations, moorings, tows, route and labels, leaving the basemap and the layers folder on the
map. The `route` and `labels` checkboxes keep their own state under it.

Import takes a plain text list (one station per line: name, then latitude and longitude in
decimal degrees or degrees and minutes with N, S, E, W), a CSV with name, lat, lon columns and
optional type and depth columns, and KML or GeoJSON points as stations or lines as hazards.
Imported points get the grid depth. A depth in the file goes into the note with the difference.

Keys in the editor:

| key | action |
| --- | --- |
| drag a selected item | move it, the schedule follows |
| shift-click | extend the selection |
| `s` while dragging | snap the drop to the nearest contour |
| `Delete` | delete the selected items |
| `Escape` | back to select mode |
| `Ctrl+Z`, `Ctrl+Shift+Z` | undo, redo |

Measure, transect, scratch drawings, and the bottom profile are modes on the map toolbar. The
time budget and the import dialog open from the schedule footer. Exports, the plan of the day,
and the map snapshot are under the plan version in the right column. The side columns of both
pages are resized by dragging the map's edge next to them, and the width is remembered per
browser.

## Ship mode

Aboard, the same server runs on a laptop on the ship network with a live position feed. The
root page is the read-only ship page for everyone: map, ship marker, track, the saved plan, and
the remaining schedule projected from where the ship is and what time it is. The editor moves to
`/edit` behind a login.

```toml
mode = "ship"

[feed]
kind = "udp"                 # replay | underway | udp
log_interval_s = 10          # position log cadence, files in track/
stale_after_s = 60           # fix age that turns the page amber
host = "0.0.0.0"             # udp: keep 0.0.0.0, a bound interface address misses broadcasts
port = 10110                 # NMEA GGA, RMC, VTG, HDT, DPT
# replay: path = "track/dy202-day3.csv", speed = 60, start = "2025-10-26T08:30:00Z"
# underway: ship = "discovery", cruise_id = "DY202", local_dir = "...", mount_root = "/mnt",
#           underway_src = "/home/gunnar/Projects/python/underway/src"

[projection]
on_station_radius_nm = 0.5   # within this of the target, slower than
on_station_max_sog_kn = 1.0  # this, for at least
on_station_dwell_min = 5.0   # this long: on station
sog_floor_kn = 2.0           # below this the ETA uses the planned transit speed
```

The `underway` adapter imports the `underway` package from `underway_src`, so an edit to that
checkout aboard takes effect on the next start without any install.

```sh
uv run modcruise user add JC2611 gunnar       # editor account, asks for the password twice
uv run modcruise feed test JC2611 --seconds 30  # print records from the configured feed
uv run modcruise serve JC2611 --host 0.0.0.0
uv run modcruise track export JC2611 track.nc  # the position log as netCDF
```

The projection infers, in memory only, when the ship left port, arrived at and left a station,
passed a waypoint, or finished a tow. Inferred times are marked as such on both pages and are
offered in the editor as one-click fills next to the "arrived now" and "departed now" buttons.
Nothing reaches the plan file without an editor's click and a save.

A replay of recorded positions (`kind = "replay"`) runs the whole page in the recorded cruise's
time, for testing on shore.

## Grid layers

A netCDF field on latitude and longitude copied into the layers folder shows on the ship page
and in the editor within about a minute: a colored overlay with a colorbar, a stepper through a
time or level axis when the file has one, a value readout at the cursor, and a dashed footprint.
The rows in the Layers block read top first, like the stack on the map, and the up and down
buttons on a row move the grid above or below its neighbor. A new grid goes on top. The order
is remembered per browser, like the visibility and the chosen time step.
Nobody needs modcruise installed to publish. A file manager, `cp`, or a sync into the folder is
enough. The folder may be a network mount.

```toml
[layers]
dir = "layers"       # relative to the cruise directory, or absolute, may be a mount
poll_s = 2.0         # how often the folder is checked
settle_s = 4.0       # a new or changed file is read once its size has held this long
cache_mb = 512       # memory for grid slices held for rendering
max_steps = 200      # longest time or level axis accepted
```

```
layers/
  cable/manifest.toml      # a features layer, as before
  mb-day3.nc               # a grid layer named mb-day3
  mb-day3.toml             # its optional sidecar
  sst-cmems.nc             # a grid layer with a time axis, no sidecar
```

The reader finds latitude and longitude by their attributes (`standard_name`, `axis`, `units`)
and then by the names `lat`, `latitude`, `nav_lat` and `lon`, `longitude`, `nav_lon`, accepts
longitudes in 0 to 360, and takes the first variable on both coordinates. Every further
dimension becomes a stepper, defaulting to the last time step and the first level. Without a
sidecar the colormap is viridis, the range the 2nd to 98th percentile of the default slice,
the opacity 0.7, the title and unit from the variable's attributes. A file the reader cannot
show is listed with the reason. Projected grids (UTM) are not read, so regrid to latitude and
longitude first. The sidecar, every key optional:

```toml
title = "Multibeam day 3"
var = "depth"               # variable in the file
cmap = "Blues_r"            # any matplotlib colormap, "_r" reverses
vmin = -4500
vmax = -1500
unit = "m"
opacity = 1.0               # default 0.7
footprint = false           # dashed outline of the extent, default true
interp = "nearest"          # or "linear", the default
```

From Python and the shell:

```python
from modcruise import publish_grid

publish_grid(
    ds.depth,
    "/mnt/share/layers",
    "mb-day3",
    title="Multibeam day 3",
    cmap="Blues_r",
    vmin=-4500,
    vmax=-1500,
    unit="m",
    opacity=1.0,
)
```

```sh
uv run modcruise publish grid JC2611 sst.nc --title "SST (CMEMS)"   # copies the file, writes the sidecar
uv run modcruise layers JC2611                                        # the folder as the server sees it
```

The first argument is a cruise directory or the layers folder itself. The helper checks the
file with the same reader before it lands in the folder and raises in the notebook when it
would be listed as an error. `modcruise layers` reads the files in place and copies nothing.
The server copies each settled file into `cache/layers/` and renders tiles from the copy, so
overwriting a file in place is safe. A restart or a sidecar edit reuses the copy. A change is
detected by file time and size: a rewrite with the same size in the same second is picked up
on the next server start or by `modcruise layers`.

## Features layers

A directory in the layers folder with a `manifest.toml` and a `features.geojson` is a features
layer: points, lines and polygons drawn on the ship page and in the editor, with a checkbox each
in the layer bar. Without style keys a layer is a 1.5 px dashed line in light blue. The
manifest sets the style of the whole layer, every key optional:

```toml
kind = "features"
title = "Cable"
color = "#ff00ff"   # any CSS color
width = 3           # line width in px, default 1.5
dash = false        # solid; true for the default dash [3, 2]; or a list of dash and gap lengths
opacity = 1.0       # 0 to 1, default 1
```

A feature's own simplestyle properties override the manifest for that feature: `stroke`,
`stroke-width` and `stroke-opacity` for lines and outlines, `fill` and `fill-opacity` for
polygons, and `marker-color` for points. A `label` property is drawn next to the feature. The
dash is the same for every feature of a layer, since the map library takes no per-feature
dash. A bad style key is drawn with the defaults and named in the page's error readout.

An edit of the manifest restyles the layer on open pages within a few seconds. Changes are
detected by the manifest's file time, so after replacing `features.geojson` alone, `touch` the
manifest to have the pages fetch it again.

## Track layers

A netCDF file with latitude, longitude and underway variables along one time dimension, copied
into the layers folder, is drawn on both pages as a line colored by one variable. A file counts
as a track when latitude and longitude are one-dimensional on the same time dimension. Any other
file goes to the grid reader. The line is 5 px wide and drawn above the ship's own track. On the
ship page the line is clipped to the page clock and refreshed every 5 s, so a replay draws
only what the ship has sailed. In ship mode each track row shows the time and age of its newest
drawn point, in amber once it is older than 15 min: the producer, the share, or the sensor has
stopped. Every numeric variable on the time dimension becomes a choice in
the Layers block. Points without a time or a position are dropped, and a variable's
`valid_min`, `valid_max` and `valid_range` attributes turn out-of-range values into gaps. The
line breaks where the time between points exceeds `gap_s` or a value is missing. A track that
crosses the antimeridian is listed as an error.

```
layers/
  underway.nc              # a track layer named underway
  underway.toml            # its optional sidecar
  dy202-sbe38.nc           # a track layer without a sidecar
```

Each viewer chooses, per layer and per variable, and the browser remembers it:

- show: `all` points, the last `24 h`, or the last `6 h` (counted from the page clock on the
  ship page).
- range: `shown` takes the 2nd to 98th percentile of the points drawn, `near ship` the same for
  the last 3 hours (the field below the buttons changes this) ending at the newest drawn point,
  and `fixed` takes a typed minimum and maximum.
- colormap: `viridis`, `plasma`, `cividis`, `RdYlBu_r` or `coolwarm`, plus the sidecar's own
  colormap when it is another.

The 2nd to 98th percentile range ignores missing values (NaN, decoded fill values, values
outside the valid range) and the extreme 2% at each end. Without a sidecar a variable starts in
`shown` mode with viridis. Its default range is the 2nd to 98th percentile of the whole record.
The rows order like the grid rows. The browser remembers the order. A file that cannot be
opened at all is listed among the grid rows with its error. A track file with a bad sidecar
shows in the track rows with the error.

A record longer than `max_track_points` (default 200,000) is thinned by averaging in time bins
of the smallest whole number of minutes that gives at most that many bins. A week at 1 Hz
(604,800 points) loads as 10,080 one-minute bins. The default range of a thinned file is taken
over the bin means.

```toml
[layers]
max_track_points = 200000
```

The sidecar, every key optional:

```toml
title = "DY202 hull temperature"
var = "sst"                 # variable shown first
gap_s = 300                 # seconds between points that break the line, default 300

[vars.sst]                  # one table per variable, every key optional
title = "Hull temperature"  # default the variable's long_name, else its name
unit = "degC"               # default the variable's units attribute
cmap = "plasma"             # default viridis, any matplotlib colormap
vmin = 26                   # both vmin and vmax: the layer opens in fixed mode
vmax = 29
```

A table for a variable that is not in the file is an error. Without `vmin` and `vmax` the
percentile range of the record applies.

From Python and the shell:

```python
from modcruise import publish_track

publish_track(
    df,                       # a DataFrame with a DatetimeIndex and lat, lon columns, or a Dataset
    "/mnt/share/layers",
    "dy202-sbe38",
    title="DY202 hull temperature",
    var="sst",
    gap_s=300,
    vars={"sst": {"title": "Hull temperature", "unit": "degC", "cmap": "plasma"}},
)
```

```sh
uv run modcruise publish track JC2611 sst-track.nc --title "Hull temperature" --gap-s 300
```

`publish_track` and `modcruise publish track` check the file with the track reader before it
lands in the folder and raise when it would be listed as an error. The command takes `--name`,
`--title`, `--var` and `--gap-s`. Per-variable styles go in the `vars` argument, or in the
sidecar by hand for a file copied with `cp`. `modcruise layers` lists tracks with their point
count, time span and variables.

### Underway layer

`modcruise underway-layer` builds a track layer from the ship's `underway` data and rewrites it
every cycle. It runs as its own process beside `modcruise serve` and reads the cruise's
data through the `underway` package, as the feed adapter `kind = "underway"` does.

```toml
[underway_layer]
name = "underway"            # layer name, the file layers/underway.nc
ship = "discovery"
cruise_id = "DY202"
local_dir = "underway-data"  # relative paths resolve against the cruise directory
mount_root = "/Volumes"
underway_src = "/home/gunnar/Projects/python/underway/src"
gps = "gps"                  # underway source for the positions
interval_s = 300             # seconds between cycles
bin_s = 60                   # bin width of positions and variables
gap_s = 300                  # written to the sidecar

[underway_layer.sources]     # underway source = variables taken from it
tsg = ["sst", "sss"]
sbe38 = ["sst_hull"]

[underway_layer.vars.sst]    # optional styles, same keys as a sidecar [vars.<name>]
title = "Surface temperature"
unit = "degC"
cmap = "plasma"
```

A variable may be listed under one source only. An `[underway_layer.vars.<name>]` table for a
variable not listed under any source is a config error. The producer rewrites `<name>.toml` every
cycle, so styles for a produced layer go in `[underway_layer.vars.<name>]`. A hand edit of the
sidecar is lost on the next cycle. Titles and units not given there come from the variable's
attributes in the `underway` data.

```sh
uv run modcruise underway-layer JC2611          # cycle until Ctrl-C
uv run modcruise underway-layer JC2611 --once   # one cycle, exit 1 when nothing was written
```

Each cycle prints one line, `wrote underway: N points to <time> UTC (x.x s)` or
`nothing written: <reason> (x.x s)`. A failed sync, an unreadable source, or a listed variable
the source lacks is logged to stderr and the cycle continues with what it has. In port with the
pump off the line breaks at the gap, and the file still has positions. A GPS or source name the
ship does not have stops the command at start with the list of names available. The layers
folder must exist. The producer never creates it, so with the share unmounted nothing lands on
local disk under the mountpoint. Each cycle then reports
`nothing written: layers folder <path> missing`, and `--once` exits 1.
