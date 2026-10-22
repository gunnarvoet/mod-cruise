# Track layers: design

Date: 2026-10-21
Status: implemented on branch feature/track-layers, 2026-10-21. Calls made without the user are marked "My call". Rulings during the build changed four statements below: the data route query is `?v=<stamp>`, not `?stamp=`; the route gzips itself and the app has no `GZipMiddleware`, so the SSE route is untouched; the producer takes variable titles and units from the dataset attributes, not from `underway.schema`; and `[underway_layer.vars.<name>]` tables (`title`, `unit`, `cmap`, `vmin`, `vmax`) were added, since the producer rewrites the sidecar every cycle. Not merged, not pushed.
Builds on: `docs/specs/2026-10-19-grid-layers-design.md` (implemented on `main`), `docs/specs/2026-10-19-ship-mode-design.md` (implemented on `main`).

## Intent

Underway on the Cook in November 2026, the user watches the ship page to find a front. The ship's underway system logs surface temperature from the thermosalinograph or a hull sensor, salinity, fluorescence, and the like. Today the page shows only where the ship went. A track layer shows a property along the track as a colored line, so a step in surface temperature appears on the map where the ship crossed it, next to the plan, the contours, and any satellite SST grid in the layers folder.

The data reaches the page through the layers folder, the same drop folder the grid layers use. A track layer is one netCDF file with time, latitude, longitude, and one or more variables. Anything can write it: a notebook through a Python helper, a colleague's script, or a small modcruise command that reads the ship's underway data through the user's `underway` package and rewrites the file every few minutes.

The grid-layers design set tracks aside as not needed for the Cook. The user asked for them on 2026-10-21.

## Goals

- A track file copied into the layers folder appears on both pages as a colored line, with a colorbar and a value readout, within about a minute.
- The viewer picks the variable, how much of the track is shown (all, last 24 h, last 6 h), the color range mode (shown, near ship, fixed), and the colormap. Changing any of these redraws at once, without a round trip to the server.
- A sidecar sets defaults per variable: title, unit, colormap, range.
- `modcruise.publish_track` and `modcruise publish track` write a track file and its sidecar.
- `modcruise underway-layer CRUISE` keeps a track file current from the ship's underway data while it runs.
- A track file the reader cannot show is listed with the reason.

## Non-goals

- Front detection, gradient overlays, or any derived product. The viewer reads fronts from the colors.
- A time series plot of the variable. The readout gives single values.
- Pulling underway variables into the position feed. The feed stays positions only.
- The `cook` ship entry in `underway`. It belongs in the `underway` repository and is needed before the cruise, but not by this design.
- Tracks across the antimeridian. Same rule as grids, and the Madeira cruise does not need them.
- Several tracks merged into one line, or vectors along the track (wind barbs, currents).

## Anti-goals

Track layers have failed when any of these holds.

- The track hides the plan or the ship. Stations, labels, and the ship icon draw above it.
- One spike from a bubble in the TSG, or a fill value, flattens the colors so a 0.2 °C front is invisible.
- The producer command crashes or stalls and takes the map, the feed, or the server with it.
- A file rewritten with new data keeps showing old data in a page that was already open.
- A half-written file from the producer or a sync is shown as garbage.
- A gap in the data (pump off in port, sensor down) is drawn as a straight colored line across the gap.

## Constraints

- Everything from the grid-layers design holds: Python server, plain JavaScript modules, no build step, assets vendored, no internet, decimal degrees, times UTC, no new runtime dependency, polling by file time and size, the folder may be a network mount.
- The grid registry in `src/modcruise/layers.py` already settles, copies, opens, stamps, prunes, and publishes the `layers` event. Track files go through the same registry.
- `src/modcruise/grid.py` raises `latitude and longitude share the dimension ...` for a file whose lat and lon are on one dimension. That is exactly the shape of a track file, so the registry decides the kind before the grid reader runs.
- MapLibre GL JS 6.15.0 (vendored). Data-driven `line-color` with an `interpolate` expression and `setPaintProperty` and `setFilter` are available, so the color range and the shown window change in the browser without new data.
- `underway` is imported only through `feed/underway_feed.py:import_underway`, from the `underway_src` path. The producer command uses the same import. `underway` stays undeclared.
- `[feed]` holds the position feed's settings, and keys of another kind only produce a warning at `serve` (`models.py` `unused_keys`). The producer gets its own config section so a `udp` position feed and an `underway` producer can be configured side by side without warnings.

## Decisions from the design conversation

The user's, made 2026-10-21.

- Purpose: watching for fronts while underway.
- Source: from `underway` or through `layers/`. Either is enough.
- The color range is adjustable on the page. The interactive mockup with the show window (all, 24 h, 6 h), the three range modes (shown, near ship, fixed), the variable picker, the colormap picker, and the hover readout was approved ("looks cool").
- DY202 on the Discovery (Madeira, October 2025) is the test cruise, being very similar to the Cook cruise.
- The producer is its own command, run next to `serve`, never a task inside the server.
- The colored line draws above the ship's own yellow track.
- Build on a feature branch in a worktree while the user is away, with tests and browser checks. No merge to `main`.
- An `sbe38` source may be added to `underway`'s `discovery` entry, on a branch in the `underway` repository, not merged.

## Calls made in this document

The design conversation did not settle these. Each is marked "My call" where it appears.

- Both routes, layered: the layers folder is the interface, and the producer command is one writer of it.
- Per variable range and colormap state, remembered per browser.
- The page clips the track to the ship page's clock, so a replay on shore looks as it would have aboard.

## Findings from the DY202 data

Checked 2026-10-21 on `/mnt/mod-server/Madeira/Cruises/DY202/04_ship_data/Ship_Systems/Data/TechSAS/NetCDF/`.

- `TSG/*SBE45-SBE45.TSG`: 8 daily files, every one with `time` of length 0. The SBE45 did not log on DY202.
- `SBE38/*.SBE38`: about 99,000 records per full day, variable `surfacetemp`. Binned to 1 min with POSMV positions it gives 10,098 points from 2025-10-24 14:53 to 2025-10-31 15:10, 22.73 to 23.75 °C.
- `SURFMETV3/*Surf-SURFMET.SURFMETv3`: `fluo`, `trans`, flows. `fluo` sits between 0.0745 and 0.0757 all cruise, so it looks like a dead channel.
- `GPS/*position-Seapath330_GPS.gps` is empty. `GPS/*position-POSMV_GPS.gps` has the positions, and `underway`'s `discovery` entry already reads POSMV.
- `underway`'s TechSAS parser renames `temp_r` to `sst`, `salin` to `sss`, `temp_h` to `tsg_temperature`. `surfacetemp` passes through unrenamed. `underway`'s `discovery` entry has no `sbe38` source.
- `/home/gunnar/Projects/motive/data/cruises/cruise2` holds 20 days of Sikuliaq LDS data in `underway`'s local layout (`gps/raw`, `tsg/raw`, ...), with TSG that logged. It runs the producer offline through an existing `underway` ship entry.

## The track file

A track layer is one netCDF file `<name>.nc` in the layers folder, with:

- one dimension, the time dimension, found as a datetime64 coordinate, or `axis == "T"`, or named `time`.
- latitude and longitude as one-dimensional variables or coordinates on that dimension, found by the grid reader's attribute and name rules (`standard_name`, `units`, then `lat`, `latitude`, `nav_lat` and `lon`, `longitude`, `nav_lon`), searched in data variables as well as coordinates, since xarray writes a track's lat and lon either way.
- one or more numeric variables on that dimension. Each is a choosable variable. Variables on other dimensions are ignored. Non-numeric variables are ignored.

Times are sorted on read. Duplicate times keep the first. Points with NaN latitude or longitude are dropped. Longitudes are normalized to -180 to 180. A track crossing the antimeridian is an error. Nodata in a variable follows the grid reader: NaN, `_FillValue`, `missing_value`, outside `valid_range` or `valid_min` and `valid_max`.

Size: a file with more than `[layers] max_track_points` points (default 200,000) is thinned on read by bin-averaging in time to the coarsest whole-minute bin that fits. At 1-min bins a 6-week cruise is about 60,000 points and is never thinned. My call, so a colleague's 1 Hz file still loads.

Errors, each listed with the reason as grid errors are: no latitude or longitude, latitude and longitude not on the time dimension, no numeric variable, fewer than two points, antimeridian, unreadable file, bad sidecar key.

### Telling a track from a grid

The registry opens the dataset once and classifies it: latitude and longitude found (in coordinates or data variables), both one-dimensional, on the same dimension, and that dimension a time dimension (datetime64 coordinate, `axis == "T"`, or named `time`), makes a track. Everything else goes to the grid reader unchanged, so every current grid file and grid error behaves as before, including the `share the dimension` error for lat and lon on a non-time dimension (`tests/test_grid.py`, the `obs` case). My call, from the builder check. The classifier lives in a new `src/modcruise/trackfile.py` beside `grid.py`.

### The sidecar

`<name>.toml`, every key optional.

```toml
title = "Underway"            # the layer title, default the file's `title` attribute, else the name
var = "sst"                   # the default variable, default the first in file order
gap_s = 300                   # a gap longer than this breaks the line, default 300

[vars.sst]
title = "Sea surface temperature"
unit = "°C"
cmap = "RdYlBu_r"             # any matplotlib colormap
vmin = 18.0                   # with both vmin and vmax the default range mode is "fixed"
vmax = 24.0

[vars.sss]
cmap = "viridis"
```

Per-variable defaults without a sidecar: the title is `long_name`, else the variable name. The unit is `units`. The colormap is `viridis`. Unknown keys and bad values are errors naming the key, as for grid sidecars. A `[vars.X]` table for a variable not in the file is an error, since it is almost certainly a typo.

## Registry and server

`LayerRegistry` keeps one entry per `.nc` file of either kind. A track entry has the same life as a grid entry (`preparing`, `ready`, `error`, settle, cache copy, stamp, prune, unreachable folder). After loading, the registry holds the track's arrays in memory (a few MB at most after thinning) and serves them from there. Whether `GridEntry` gains a `kind` or a sibling `TrackEntry` exists is the builder's call.

Routes:

- `GET /api/layers`: a track entry lists `kind: "track"`, `status`, `error`, `title`, `stamp`, `time_range` (first and last ISO time), `n` (points), `gap_s`, `default_var`, and `vars`, a list of `{name, title, unit, stops, vmin, vmax, fixed}`. `stops` comes from the sidecar's colormap. `vmin` and `vmax` are the sidecar's when given (`fixed: true`), else the 2nd and 98th percentiles of the whole record (`fixed: false`). The page uses them as the starting range.
- `GET /api/layers/{name}/track?stamp=...`: the data, columnar JSON: `{"t": [epoch seconds], "lat": [...], "lon": [...], "vars": {"sst": [...], ...}}`, null for nodata, rounded to 5 decimals for positions and 4 significant digits beyond the variable's 2nd to 98th percentile span for values. 404 for an unknown name or a grid layer. The stamp in the query makes the response cacheable for good. My call: the full record in one response, with gzip, is about 0.5 MB for 10,000 points and 3 MB for 60,000 points before gzip, small for a ship LAN once per rewrite. Adding `GZipMiddleware` to the app is part of the task unless the app already compresses.
- Colormap stops: each ready track entry in the listing has `cmaps`, a map from colormap name to stops (`gridtiles.grid_stops`, fractions 0 to 1) for the picker list below plus every sidecar colormap of the entry. The existing `/api/colormaps` route is not reused, since its stops are scaled to elevation. My call, from the builder check.
- Kind of rows: a file whose kind is not known yet (`preparing`, or unopenable) is listed with `kind: "grid"` as today and shows in the grid rows. Once classified, a track's `preparing` replacement and its `error` entries carry `kind: "track"` and show in the track rows. My call, from the builder check.
- The `layers` event fires on a track stamp change, as for grids. A page that has the track drawn refetches the data with the new stamp.

## Browser

A new module `src/modcruise/web/static/tracklayers.js`, shared by both pages, built like `gridlayers.js`: pure state and row data, the DOM only in a render function that takes the document, the map only through the handle. Node tests drive it.

### Per-viewer state

Remembered in the browser under `modcruise:tracks`, by layer name, with the same try/catch around storage as `gridlayers.js`:

- on or off
- the chosen variable
- the show window: `all`, `24`, `6` hours
- per variable: range mode (`shown`, `near`, `fixed`), the near-ship hours (default 3), the fixed `vmin` and `vmax`, and the colormap

My call: range and colormap per variable, since an SST range applied to salinity is meaningless.

### Range modes

- `shown`: the 2nd and 98th percentiles of the chosen variable over the points currently drawn (the show window, clipped to the page clock).
- `near`: the 2nd and 98th percentiles over the last N hours of drawn points, ending at the newest drawn point. Older track outside that range saturates at the colormap's ends. This is the front-hunting mode.
- `fixed`: typed `vmin` and `vmax`. Switching to `fixed` starts from the range currently on screen, as in the mockup. A sidecar with both `vmin` and `vmax` for the variable makes `fixed` the default with those values.

Percentiles skip nulls. With no value in the window the range falls back to the listing's `vmin` and `vmax`. With `vmin == vmax` the range widens by a small amount on both sides so the colors stay defined. The range recomputes when new data arrives, when the show window or mode changes, and every 5 s as the page clock moves (changed from once a minute after the user saw the line trail the ship in a 20x replay).

### Colormap picker

The sidecar's colormap for the variable, or `viridis`, plus a fixed short list: `viridis`, `plasma`, `cividis`, `RdYlBu_r`, `coolwarm`. Stops come from the server's matplotlib, sampled as `grid_stops` does. My call on the list. A colorbar with the current `vmin`, unit, and `vmax` is drawn in the row, with the mode's label as in the mockup.

### Drawing

`map.js` gains `setTrackLayer(name, data | null, { before })` and `setTrackStyle(name, { var, vmin, vmax, stops, t0, t1 })`.

- The data becomes a GeoJSON source of short LineString segments between consecutive points, each with properties `t` (seconds, of the later point) and one property per variable. No segment spans a time gap longer than `gap_s` or a null in the chosen variable. Segments are split by variable at build time, or the null check goes into the filter. Builder's call.
- One line layer per track layer, `line-width` 5, round caps, `line-color` an `interpolate` expression over the chosen variable's property with the stops scaled to `vmin` and `vmax`. A range or colormap change is a `setPaintProperty`. A variable change is a `setPaintProperty` plus the filter. The show window and the clock clip are a `setFilter` on `t`.
- The track layers go directly above the ship's `track` layer, before `scratch-fill` in `map.js`. Today's order from the bottom there is route, track, scratch, then features (inserted before `lines`), the plan's lines and points, labels, the ship. Track layers therefore draw under feature layers and scratch drawings. My call, from the builder check. User's decision: the colored line covers the 2 px yellow ship track where data exist, and the yellow line still shows where the underway data has gaps. Two track layers stack in the order the rows give, with up and down buttons as for grids.
- Visibility goes through `setLayerVisible("track-<name>", visible)`. The prefix `track-` must not collide with the existing `track` group. The builder checks the group table in `setLayerVisible`.

### Clipping to the page clock

On the ship page, points later than `live.now()` are hidden. Aboard this changes nothing. In a replay of DY202 on shore the colored line grows with the replayed ship instead of showing the whole cruise at once. My call: it makes the shore test show what a watchstander would have seen. The editor has no ship clock in shore mode and draws everything. In ship mode the editor clips like the ship page.

### Rows and readout

The track rows sit in the Layers block below the grid rows, on both pages, in the same markup family as the grid rows: checkbox and title, variable select, show window buttons (all, 24 h, 6 h), range mode buttons (shown, near ship, fixed) with the hours input for `near` and the min and max inputs for `fixed`, colormap select, colorbar with ticks, and the up and down buttons. A `preparing` or `error` row shows as for grids. The editor puts them in its folded grid block, with the count on the fold including tracks.

Hovering within 8 px of a drawn track segment shows `title variable value unit, HH:MM UTC` in the same readout the grid values use. `queryRenderedFeatures` on the track layer gives the segment. No server request.

## Producer: `modcruise underway-layer`

```toml
[underway_layer]
name = "underway"                  # the layer: layers/underway.nc and underway.toml
ship = "discovery"                 # an underway ship key
cruise_id = "DY202"
local_dir = "$HOME/cruise/underway"
mount_root = "/mnt"
underway_src = "$HOME/Projects/python/underway/src"
gps = "gps"                        # the underway source for positions
interval_s = 300                   # rewrite cadence
bin_s = 60                         # bin width for every variable and the positions
gap_s = 300                        # written into the sidecar

[underway_layer.sources]           # underway source -> variables to take from it
tsg = ["sst", "sss"]
sbe38 = ["surfacetemp"]
```

`modcruise underway-layer CRUISE [--once]` loops every `interval_s`:

1. `cruise.sync(gps, *sources)` through `underway`, catching a sync failure and going on with what is on disk, as `underway_feed.poll` does.
2. `cruise.read(source)` for the GPS and each source, in worker threads. A source that fails to read is logged and skipped. A source whose listed variable is missing is logged once per variable and skipped.
3. Bin every source to `bin_s` (median for scalars, mean for position, positions unwrapped across the bin), join on the bin times, drop bins without a position.
4. Write `<name>.nc` with the `.part` rename and the sidecar (`title`, `gap_s`, and per variable `title` and `unit` from `underway.schema` when known) through `publish_track`. A failure to write is logged and the next cycle tries again.

`--once` runs one cycle and exits, for testing and for a cron entry. The producer is its own process (user's decision): the server never imports `underway` beyond the feed adapter, a crash or a long first read of a 6-week record never touches the map, and the user can run it on a different machine that writes to the shared layers folder.

The `underway.Cruise.read` call re-reads cached daily products and parses only changed raw files, so a cycle late in the cruise costs a few seconds. The builder confirms that on the motive data, and if it does not hold the producer keeps the binned record in memory and rereads only the newest day. Sources with `cache=False` (all TechSAS sources) parse every file every cycle. For 6 weeks of TechSAS files the builder measures this on DY202 and falls back to rereading only files newer than the last cycle if it takes longer than `interval_s / 4`.

Config placement: `CruiseConfig` gains an optional `underway_layer: UnderwayLayerConfig | None`. Relative paths and `$HOME` expand as for `[feed]`.

## Python and shell

```python
from modcruise import publish_track

publish_track(ds, "/mnt/share/layers", "underway", title="Underway",
              vars={"sst": {"cmap": "RdYlBu_r", "unit": "°C"}})
```

`publish_track(data, dest, name, *, title=None, var=None, gap_s=None, vars=None)` takes a `Dataset` on a time dimension, writes `<name>.nc.part`, runs the track reader on it, renames it into place, and writes the sidecar with only the given keys (removing an older sidecar when none is given), as `publish_grid` does. A pandas `DataFrame` with a datetime index and `lat` and `lon` columns is accepted and converted. My call, since a notebook aboard often has a DataFrame.

`modcruise publish track DEST FILE [--name N] [--title T] [--var V] [--gap-s S]` copies a track file into the folder with the same check. Per-variable styles go in the sidecar by hand. `modcruise layers DEST` lists track layers with kind, point count, time range, and variables.

## Testing

- Reader: synthetic datasets. Lat and lon as coordinates and as data variables, by attribute and by name, unsorted and duplicate times, NaN positions dropped, longitudes in 0 to 360, the antimeridian error, nodata from `_FillValue` and `valid_range`, thinning above `max_track_points`, every error message, the sidecar with `[vars.X]`, an unknown key, a `[vars.X]` for a missing variable.
- Classifier: every grid fixture in `tests/test_grid.py` still classifies as a grid and the file passes unchanged. A track classifies as a track. Lat and lon on one non-time dimension go to the grid reader and keep its error.
- Registry: a track appears, settles, is replaced by a rewrite (new stamp, old cache pruned), is removed, errors, and mixes with grids in one listing.
- Routes: the listing for a track, the data route with a stamp, 404 for a grid name and an unknown name, gzip on the data route.
- Producer: `underway` stubbed with a fake `Cruise` whose `read` returns synthetic datasets. Binning, the join on position, a source missing a variable, a sync failure, a read failure, a write failure, `--once`. One test with the real `underway` against a small copy of motive `cruise2` (one day of `gps` and `tsg`) is skipped when the `underway` source path is absent.
- `publish_track`: round trip from a Dataset and a DataFrame, the sidecar with only given keys, the `.part` rename, the raise on a bad dataset.
- JavaScript (node test runner): the state round trip through storage, percentiles in each range mode, the near window ending at the newest drawn point, the clip to a fake clock, the `vmin == vmax` widening, segment building across gaps and nulls, the `fixed` mode starting from the current range, a stamp change triggering a refetch.
- Browser, in the Selenium-driven Firefox window on elk: a DY202 track file built from the archive (SBE38 `surfacetemp` on POSMV positions at 1 min) with the DY202 replay feed. Check the rows, the colors in each range mode, the window buttons, the colormap switch, the readout, the clip following the replay clock, a rewrite of the file refreshing the open page, and an error row for a bad file, in both pages. Recorded in the plan ledger.
- Producer end to end on motive `cruise2` with `--once`, then the server picking up the written file.

## Dependencies

None added. pandas comes with xarray.

## Left to the builder

- `GridEntry` with a kind or a sibling entry type, and how `entry_payload` dispatches.
- How the shared coordinate finder is factored between `grid.py` and `trackfile.py`.
- The JSON number formatting of the data route.
- Segment building in the browser: one source per variable or one source with a filter on nulls.
- Whether the track rows share code with `renderGridRows` or live beside it.
- Task order. Suggested: the reader and classifier, the registry and routes, `publish_track` and the shell commands, `map.js` and `tracklayers.js`, the rows on both pages, the producer, the DY202 fixture and the browser checks.

## Open for the user

- A `cook` entry in `underway`, before the cruise. Out of this build.
- Merging `feature/track-layers` and the `underway` branch with the `sbe38` source.
