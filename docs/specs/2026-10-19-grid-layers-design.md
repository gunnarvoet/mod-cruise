# Grid layers: design

Date: 2026-10-19
Status: implemented 2026-10-19 on branch feature/grid-layers. Rulings that changed a
statement below. `publish_grid` writes `var` into the sidecar like any other given key, since
the server needs it to pick the variable. The ``layers`` event is published from the event
loop by `poll_once`, never from the scan thread. `PUT /api/layers/scratch` runs a scan after
writing, so the scratch layer is listed on the next read, while `GET /api/layers` never scans.
A broken features ``manifest.toml`` is listed with its error instead of aborting the scan.
The cache keeps one copy per file stamp beside the per-stamp tile directories, so a restart
or a sidecar edit reuses the copy. A global grid carrying both 0 and 360 keeps one column.
Issue #1 (2026-10-20): the draw order is per viewer, a list of names top first remembered in
the browser beside the visibility, with up and down buttons on each row; a new grid goes on
top, so with nothing remembered the order is the one described below.
Builds on: `docs/specs/2026-10-19-cruise-tool-design.md` (approved, "Layers" and "Accounts"),
`docs/specs/2026-10-19-shore-editor-design.md` and `docs/specs/2026-10-19-ship-mode-design.md`
(both implemented on `main`).

## Intent

The fourth unit of the cruise tool. Aboard, the user processes a day of multibeam on a laptop,
writes a netCDF with xarray, and syncs it to the server. Colleagues produce two-dimensional
fields on latitude and longitude, from reanalysis downloads to their own gridded products, and
copy them into a shared folder on the ship network. Each such file shows up on the ship page and
in the editor as a colored field within about a minute, with a colorbar, a stepper through its
time axis when it has one, and the value under the cursor. Nobody needs modcruise installed, a
login, or a Python session to publish.

The core design sketched publishing as HTTP calls against the server with a token. This design
replaces that with a drop folder, because the files arrive by sync and by copy. The Python helper
and the command line write a file and a sidecar into the folder.

Tracks, images, and drifting assets from the core design's layer list are not needed for the
Cook in November 2026 and wait for a cruise that needs them.

## Goals

- A netCDF copied into the layers folder appears on both pages within about a minute, read
  with the common coordinate conventions, with reasonable colors when nothing else is said.
- An optional sidecar file sets the variable, title, colormap, range, unit, opacity, and
  footprint.
- A time axis or a level axis in the file is stepped on the page, per layer, per viewer.
- A value readout at the cursor for every visible grid layer.
- `modcruise.publish_grid` and `modcruise publish grid` write a file and its sidecar.
- A file that cannot be shown is listed with the reason.
- The layers folder can be a directory on a network mount.

## Non-goals

- Track, image, and asset layers. Next time a cruise needs one.
- Publishing over HTTP and the publish token. The drop folder replaces them. The "Accounts"
  paragraph of the core design that promises a token is superseded.
- Merging a grid into the basemap, the contours, or the depth lookup. A multibeam grid is an
  overlay. The basemap is built from `[[bathymetry]]` in `cruise.toml` as before, and the
  user's own merged bathymetry product is made outside this tool.
- Grids in projected coordinates and curvilinear two-dimensional coordinates. The notebook
  regrids to latitude and longitude first. Such a file is listed with an error naming the
  coordinates found.
- A replay or animation across layers, or a shared time cursor. Each layer steps on its own.
- Colormap or range changes from the page. They live in the sidecar.
- Vector fields, arrows, streamlines.

## Anti-goals

Grid layers have failed when any of these holds.

- A file the reader cannot make sense of disappears silently. It has to be listed with the
  reason: no latitude coordinate found, variable not two-dimensional on latitude and longitude,
  coordinates projected, file unreadable.
- A global reanalysis dropped into the folder stalls the ship page or the editor while it is
  prepared.
- A basin-scale field buries the plan. Stations, the route, the ship, the track, and the
  contours draw above every grid, and grids are translucent unless the sidecar says otherwise.
- One spike or a land-mask fill value flattens the colors so the field is invisible.
- A corrupt or half-copied file takes the server down or is shown as garbage.
- A file overwritten with new data keeps showing the old colors, on the server or in a page
  that was already open.

## Constraints

- Everything from the three earlier designs holds: Python server, plain JavaScript modules, no
  build step, assets vendored, no internet needed, coordinates in decimal degrees, times UTC.
- MapLibre GL JS 6.15.0 is vendored (`src/modcruise/web/static/vendor/VERSIONS`). Raster tile
  sources with `bounds` and `maxzoom`, `setTiles` on a raster source, and `raster-opacity`
  are available.
- The features layer convention stays: `layers/<name>/manifest.toml` plus `features.geojson`,
  listed by `GET /api/layers`, drawn by `setFeatureLayer` in `map.js`, with the editor's
  scratch layer written by `PUT /api/layers/scratch`. Grid files live beside those directories.
- The basemap tile writer in `basemap.py` already has the tile arithmetic (`tile_bounds`,
  `tiles_for_box`, `pixel_centers`), window reads from a latitude-longitude grid
  (`load_window`), and bilinear sampling (`sample`). The grid renderer reuses or generalizes
  them instead of writing a second copy.
- No new runtime dependency. xarray, netCDF4, numpy, matplotlib, and Pillow are already
  required.
- The layers folder may be a network mount. Filesystem change notifications are not relied
  on anywhere. Polling by file time and size is the only detection.
- The user's existing cruise tool runs on a laptop aboard. Rendering has to be cheap enough
  that one laptop serves a handful of viewers panning at once.

## Decisions from the design conversation

The user's, made 2026-10-19.

- Publishing is a drop folder. The user syncs a netCDF to the server laptop. Colleagues copy
  into a shared folder on the ship network. Whether the laptop shares its own folder or mounts
  one from the ship's system is decided aboard, so the folder location is a configuration
  line.
- Files are regular latitude-longitude grids from xarray in the common case, plus downloaded
  reanalysis in slightly different conventions.
- A time axis in the file is stepped on the page, for that layer alone. No overall replay.
- Tracks, images, and assets are not needed for the Cook and are left out.
- A multibeam grid is an overlay. Merging with the overall bathymetry does not happen in this
  application.
- The colorbar and the time stepper live in the Layers block of the side panel, one row per
  grid layer (mockup option A). The map stays clear apart from the value readout.
- A simple Python helper that writes the file and the sidecar. No HTTP path, no token.
- The anti-goals above, as proposed.

## Cruise configuration

```toml
[layers]
dir = "layers"            # relative to the cruise directory, or absolute, may be a mount
poll_s = 2.0              # how often the folder is checked
settle_s = 4.0            # a new or changed file is read once its size has held this long
cache_mb = 512            # total memory for grid slices held for rendering
max_steps = 200           # longest extra dimension accepted
```

`CruiseConfig` gains a `layers: LayersConfig` field with these defaults. The existing features
layers, the scratch layer, and the new grid files all live in `dir`. A relative `dir` resolves
against the cruise directory as `[feed] path` does.

## Files in the layers folder

```
layers/
  cable/manifest.toml          # a features layer, as today
  cable/features.geojson
  scratch/...                  # the editor's scratch layer, as today
  mb-day3.nc                   # a grid layer named mb-day3
  mb-day3.toml                 # its optional sidecar
  sst-cmems.nc                 # a grid layer with a time axis, no sidecar
```

A grid layer is one netCDF file `<name>.nc` directly in the folder. The layer name is the file
stem and must match `[A-Za-z0-9][A-Za-z0-9_.-]*`. A directory and a file with the same stem is
an error on the file. Overwriting the file re-reads it. Deleting the file removes the layer.
Files with other extensions are ignored.

### The reader

The reader opens the file with xarray and finds:

- Latitude: a one-dimensional coordinate with `standard_name == "latitude"`, or `axis == "Y"`,
  or units in `degrees_north`, `degree_north`, `degrees_N`, `degreeN`, or named `lat`,
  `latitude`, `nav_lat`, `y`. Longitude likewise with `longitude`, `X`, `degrees_east` and the
  like, and the names `lon`, `longitude`, `nav_lon`, `x`. Attributes win over names. Either
  axis may be ascending or descending. Longitudes in 0 to 360 are normalized to -180 to 180
  and the grid rolled so it is monotonic. A grid crossing the antimeridian after that is an
  error. My call: the Madeira cruise never sees one and the tile math stays simple.
- The variable: the sidecar's `var`, else the first data variable, in file order, whose
  dimensions include both coordinate dimensions. With several candidates the console prints
  their names. A file with none is an error.
- Extra dimensions: every dimension of the variable beyond latitude and longitude becomes a
  stepper. Their coordinate values are the labels, formatted as `YYYY-MM-DD HH:MM` for a
  datetime coordinate and as the number with the coordinate's units otherwise, the index when
  there is no coordinate. The default position is the last index for a time dimension
  (`axis == "T"`, datetime dtype, or named `time`) and the first index for every other
  dimension. Several extra dimensions are allowed, each with its own stepper. A dimension
  longer than `max_steps` is an error asking for a subset, so the labels can ship inline in
  the layer list and previous and next are the whole stepper. User's decision 2026-10-19:
  the files aboard have tens of steps, daily or six-hourly products for the cruise weeks.
- Nodata: NaN, the variable's `_FillValue` and `missing_value` after decoding, and anything
  outside `valid_range` or `valid_min` and `valid_max` when present.
- Title: the sidecar's `title`, else the variable's `long_name`, else the layer name. Unit:
  the sidecar's `unit`, else the variable's `units`, else empty.
- Range: the sidecar's `vmin` and `vmax`, else the 2nd and 98th percentiles of the default
  slice. One range for every slice of the layer, so colors are comparable across time.

Reading is lazy. The slice being rendered is loaded as a whole, as float32, through the
netCDF4 backend, and held for the next tile. A reanalysis file with a global grid and nine
time steps never sits in memory as a whole. Slices are kept in one cache across layers,
bounded by `[layers] cache_mb` and evicted least recently used, since viewers step
independently and several can be on different steps of one layer at once. A tile that spans
the whole grid at low zoom reads from the held slice, which is what makes the tile target
below reachable. My call, from the builder check.

### The sidecar

`<name>.toml`, every key optional.

```toml
title = "Multibeam day 3"
var = "depth"               # variable name in the file
cmap = "Blues_r"            # any matplotlib colormap name, "_r" reverses
vmin = -4500
vmax = -1500
unit = "m"
opacity = 1.0               # 0 to 1, default 0.7
footprint = false           # dashed outline of the data extent, default true
interp = "nearest"          # "nearest" or "linear", default "linear"
```

A sidecar without a matching `.nc` is ignored. A sidecar edited after the file was read is
re-read and the layer re-rendered. An unknown key or a bad value is listed as the layer's
error, with the key named, because a typo in `vmax` that silently falls back to the default
is the kind of silence the anti-goals forbid.

## The registry

One object, `GridRegistry` in `src/modcruise/layers.py`, owned by the app like `LiveState`.
It polls the folder every `poll_s`, keeps one entry per grid file, and publishes a `layers`
event through the same subscriber queues `LiveState` uses, so the per-connection manifest
watcher in `/api/events` is replaced by this one poller for every layer kind.

An entry has a `status`:

- `preparing`: the file was seen, its size has held for `settle_s`, and the reader is running
  in a worker thread (`asyncio.to_thread`). The page lists the layer with its name and a
  "preparing" mark and no toggle.
- `ready`: the reader finished. The entry has the title, unit, colormap stops, range,
  opacity, footprint, bounds, extra dimensions with their labels and defaults, the maximum
  zoom worth rendering, and a stamp made from the file's and the sidecar's modification time
  and size.
- `error`: the reader raised. The entry has the message. The file is tried again when its
  stamp changes.

A file whose size is still changing stays unlisted until it settles. A file that disappears
removes the entry. A changed stamp runs the reader again and, on success, replaces the entry.
Until then the old entry keeps serving.

The server never opens a file in the drop folder for rendering. A settled file is copied to
`<cruise>/cache/layers/<name>/<stamp>/grid.nc` and the copy is opened. My call, from the
builder check: an overwrite with `cp` or a file manager truncates and rewrites the same file,
so an open handle on it reads garbage while the copy is in progress, and HDF5 file locking
is unreliable on SMB mounts. The copy makes "the old entry keeps serving" true and keeps the
mount out of every render. A day of multibeam at 3000 by 3000 cells is about 36 MB and copies
over the ship LAN in about a second, inside the first-tile target below.

A folder that cannot be listed, because the mount is gone or `stat` fails, is its own
condition and never looks like every file deleted. The entries and their caches are kept, the
tiles keep serving, and the list reports the folder unreachable with the time of the last
successful scan. The scan runs in a worker thread, since a `stat` on a dead mount can block
for tens of seconds and must not stall the feed or the event stream. My call, from the
builder check.

Rendered tiles are cached on disk beside the copy. A new stamp or a removed file prunes the
old directory. The builder decides the cache layout and whether an in-memory layer sits in
front of it.

## Rendering

Tiles are rendered on request, never ahead of time. The server opens the file once per
entry, and renders a tile by sampling the slice's window at the tile's pixel centers with the
sidecar's interpolation, mapping through the colormap and range, and writing an RGBA PNG with
nodata and out-of-bounds pixels transparent. A tile that lies wholly outside the grid's bounds
is a transparent PNG served without sampling. Rendering runs in the request's worker thread,
so the event loop and the feed never wait on it.

The maximum zoom of a layer is the zoom at which a tile pixel at the grid's latitude is finer
than the grid spacing, plus one. Beyond it MapLibre overzooms the last level, so a 20 m multibeam
grid at a 5 m view shows its cells as blocks. Below zoom 0 nothing exists.

Target on the user's laptop, checked in the plan: for a 3000 by 3000 cell grid, any tile in
under 100 ms once the file is open, and the first tiles on a page within 5 s of the file
settling. The one-minute requirement from the core design then holds with room to spare.

## Server

Routes added or changed. JSON unless stated.

- `GET /api/layers`: one object per layer of every kind. Features layers as today. Grid
  layers add `kind: "grid"`, `status`, `error`, `title`, `unit`, `stops` (the colormap as
  `[[fraction, "#rrggbb"], ...]`), `vmin`, `vmax`, `opacity`, `footprint` (a GeoJSON polygon
  of the data extent, or null), `bounds` (west, south, east, north), `dims` (a list of
  `{name, labels, default}`), `maxzoom`, and `stamp`.
- `GET /api/layers/{name}/{sel}/{z}/{x}/{y}.png`: a tile. `sel` is the extra-dimension
  indices in `dims` order joined by `-`, or `0` for a layer without extra dimensions. The
  response is `image/png` with a long `Cache-Control`. The page puts the stamp in the URL as a
  query parameter so a re-read never serves stale tiles. 404 for an unknown layer or a
  selection out of range.
- `GET /api/layers/value?lat=&lon=&sel=name:sel,name:sel`: the value of each named grid
  layer at a point for the given selections, `{name: value | null}`, with the layer's
  interpolation. Null outside the grid or on nodata. The page asks for every visible grid
  layer in one request, at most five times a second.
- `GET /api/layers/{name}` stays for features layers. For a grid layer it returns the entry.
- `GET /api/events`: the `layers` event is sent by the registry whenever an entry appears,
  changes status, is replaced, or disappears, and whenever a features manifest changes. Its
  data is the `GET /api/layers` list.

Reading routes stay open in ship mode. There is no writing route for grids.

## Browser

A new module `src/modcruise/web/static/gridlayers.js` shared by both pages. It owns the
per-viewer state of the grid layers (visibility and the chosen index per extra dimension,
remembered in the browser by layer name beside the theme and layout), renders the layer rows,
and drives the map handle. It is pure enough for the node tests: the row rendering takes a
container, the map calls go through the handle.

`map.js` gains:

- `setGridLayer(name, entry | null)`: one raster source per grid layer with the tile URL
  template for the current selection, `bounds`, and `maxzoom`, and one raster layer with
  `raster-opacity` from the entry, inserted below the contours, so the order from the bottom
  is relief, hillshade, grids in list order, contours, zones, features, route, items, track,
  ship. Plus a line source and layer for the footprint, dashed, in a neutral color. Null
  removes all of it.
- `setGridSelection(name, sel)`: swaps the source's tiles with `setTiles` for the new
  selection.
- `setLayerVisible("grid-<name>", visible)` through the existing group table, covering the
  raster and the footprint.
- A `mousemove` hook the page uses for the readout, giving latitude and longitude.

### The rows

In the ship page's Layers block, below the chips for the track, the contours, and the
features layers, one row per grid layer:

- a checkbox and the title. A `preparing` layer shows its name with a "preparing" mark and
  no checkbox. An `error` layer shows its name, an error mark, and the message on a second
  line in the muted color.
- a colorbar drawn from the stops, the full row width, with `vmin`, the unit, and `vmax`
  under it.
- a stepper per extra dimension: a previous button, the current label, a next button, and
  `k of n` in the muted color. Steps wrap. The stepper is hidden when the layer is off.
- up and down buttons at the right edge, which swap the grid with its neighbor on the map
  and in the rows. The rows read top first. The top row's up button and the bottom row's
  down button are disabled.

The strip layout stacks the same rows in its toggles column. The editor gets the same rows in
a block under its layer checkbox bar, folded by default, with a count of ready grid layers on
the fold, because the bar is one line and a colorbar does not fit in it. My call on the
placement. The builder can move it within the map's margin as long as the markup is shared.

### The readout

The ship page shows a small readout at the cursor's side listing every visible grid layer as
`title value unit`, with a dash where the layer has no value. The editor already has a
`readout` element under the map for the depth and position. The grid values are appended to
it. The request is throttled and the last response wins. The readout disappears when the
cursor leaves the map.

### Events and reloads

A `layers` event re-renders the rows and calls `setGridLayer` for every entry whose stamp
changed, which refreshes the tiles through the new URL. A viewer who had the old field open
sees the new one without a reload, and a layer whose file was deleted disappears from the map
and the rows.

## Python and shell

```python
from modcruise import publish_grid

publish_grid(da, "/mnt/share/layers", name="mb-day3", title="Multibeam day 3",
             cmap="Blues_r", vmin=-4500, vmax=-1500, unit="m", opacity=1.0)
```

`publish_grid(da, dest, name, *, title=None, var=None, cmap=None, vmin=None, vmax=None,
unit=None, opacity=None, footprint=None, interp=None)` takes a `DataArray` or a `Dataset`
(with `var` naming the variable, else the reader's rule) and a destination. When `dest` holds
a `cruise.toml`, the file goes to that cruise's `[layers] dir`. Otherwise `dest` is the layers
folder itself. The netCDF is written to `<name>.nc.part` and renamed into place, so the server
never sees a half-written file, and the sidecar is written after it with only the keys that
were given. Overwriting an existing layer is allowed and is the normal way to update one. The
helper runs the reader on the written file before returning and raises with the reader's
message when it would be listed as an error, so the notebook learns about a missing latitude
coordinate at once.

`modcruise publish grid DEST FILE [--name N] [--title T] [--var V] [--cmap C] [--vmin A]
[--vmax B] [--unit U] [--opacity O] [--no-footprint] [--interp nearest|linear]` does the same
for a netCDF already on disk: copies the file into the folder with the `.part` rename, writes
the sidecar, runs the reader, and prints the entry or the error. `modcruise layers DEST`
prints the registry's view of the folder once, one line per layer with status and error, for
the shell aboard.

## Testing

- Reader: synthetic datasets built in the tests, no fixture files. Coordinates found by
  attribute and by name, descending latitude, longitudes in 0 to 360, a time axis with the
  default at the last step, a depth axis with the default at the first level, two extra
  dimensions, the variable chosen by `var` and by the first-candidate rule, nodata from
  `_FillValue` and `valid_range`, the percentile range ignoring a spike, and the errors: no
  latitude, projected `x` and `y` in meters, curvilinear two-dimensional coordinates, no
  candidate variable, unreadable file, bad sidecar key.
- Rendering: a gradient grid renders to a tile whose pixel colors match the colormap at
  known fractions, transparent outside the bounds and on nodata, a tile wholly outside is
  transparent without sampling, `maxzoom` from the grid spacing, nearest versus linear on a
  two-cell grid.
- Registry: a file appears and becomes `ready`, a growing file stays unlisted until it
  settles, an overwrite changes the stamp and prunes the old tiles, a deleted file removes
  the entry, a corrupt file is `error` and the server keeps serving, a sidecar edit re-reads,
  a `layers` event per change, a directory and a file with the same stem, the folder made
  unreachable keeping the entries and the tiles, an overwrite in place of the dropped file
  never disturbing the copy being served, a dimension longer than `max_steps`, the slice
  cache evicting under `cache_mb`.
- Routes: the list with mixed kinds, a tile, a tile for a bad selection, the value route
  inside, outside, and on nodata, the event stream carrying the registry's events, the
  `[layers] dir` setting on a mount-like temporary directory.
- Helper and shell: `publish_grid` round trip from a `DataArray` and from a `Dataset` with
  `var`, the sidecar holding only the given keys, the `.part` rename, the raise on a bad
  array, `modcruise publish grid` and `modcruise layers` through the CLI runner.
- JavaScript: `gridlayers.js` with the node test runner. Row rendering for the three
  statuses, the stepper wrapping, the remembered state round trip, a stamp change refreshing
  the tiles, a removed layer clearing the map.
- Browser: no automated test. The builder drops a synthetic SST file with a time axis and a
  synthetic multibeam swath into the scratch cruise, checks the rows, the colorbar, the
  stepper, the readout, the translucency over the contours, the footprint, an overwrite
  refreshing the tiles, and the error row for a file without a latitude coordinate, in the
  Selenium-driven Firefox window, in both pages. Checks are recorded in the plan ledger.

## Dependencies

None added. Dev: none added.

## Left to the builder

- How `load_window` and `sample` from `basemap.py` are generalized to a grid that is not
  bathymetry, or whether a small `grid.py` holds the shared window and sampling code.
- The tile cache layout on disk and any in-memory layer in front of it.
- The exact entry fields and the `sel` encoding beyond what the routes above fix.
- The footprint geometry: the bounding box, or the outline of the non-nodata cells, which is
  better for a swath and costlier. The bounding box is acceptable.
- How the ship page's chips and the new rows share the Layers block, and where the editor's
  folded block sits.
- Task order. Suggested: the reader and its tests, rendering and the value lookup, the
  registry and the events, the routes, `map.js` and `gridlayers.js`, the ship page rows,
  the editor block and the readout, the helper and the shell commands, the browser checks.
