# Layers

The layers folder holds files that show on the ship page and in the editor next to the plan: grid layers (netCDF fields on latitude and longitude), features layers (GeoJSON), and track layers (netCDF records along a time axis). Anyone aboard can publish by copying a file into the folder. The folder and how it is watched are set in the `[layers]` table of `cruise.toml`, see [config.md](config.md#layers).

## Grid layers

A netCDF field on latitude and longitude copied into the layers folder shows on the ship page and in the editor within about a minute: a colored overlay with a colorbar, a stepper through a time or level axis when the file has one, a value readout at the cursor, and a dashed footprint. The rows in the Layers block read top first, like the stack on the map, and the up and down buttons on a row move the grid above or below its neighbor. A new grid goes on top. The order is remembered per browser, like the visibility and the chosen time step. Nobody needs modcruise installed to publish. A file manager, `cp`, or a sync into the folder is enough. The folder may be a network mount.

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
  cable/manifest.toml      # a features layer
  mb-day3.nc               # a grid layer named mb-day3
  mb-day3.toml             # its optional sidecar
  sst-cmems.nc             # a grid layer with a time axis, no sidecar
```

The reader finds latitude and longitude by their attributes (`standard_name`, `axis`, `units`) and then by the names `lat`, `latitude`, `nav_lat` and `lon`, `longitude`, `nav_lon`, accepts longitudes in 0 to 360, and takes the first variable on both coordinates. Every further dimension becomes a stepper, defaulting to the last time step and the first level. Without a sidecar the colormap is viridis, the range the 2nd to 98th percentile of the default slice, the opacity 0.7, the title and unit from the variable's attributes. A file the reader cannot show is listed with the reason. Projected grids (UTM) are not read, so regrid to latitude and longitude first. The sidecar, every key optional:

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

The first argument is a cruise directory or the layers folder itself. The helper checks the file with the same reader before it lands in the folder and raises in the notebook when it would be listed as an error. `modcruise layers` reads the files in place and copies nothing. The server copies each settled file into `cache/layers/` and renders tiles from the copy, so overwriting a file in place is safe. A restart or a sidecar edit reuses the copy. A change is detected by file time and size: a rewrite with the same size in the same second is picked up on the next server start or by `modcruise layers`.

## Features layers

A directory in the layers folder with a `manifest.toml` and a `features.geojson` is a features layer: points, lines and polygons drawn on the ship page and in the editor, with a checkbox each in the layer bar. Without style keys a layer is a 1.5 px dashed line in light blue. The manifest sets the style of the whole layer, every key optional:

```toml
kind = "features"
title = "Cable"
color = "#ff00ff"   # any CSS color
width = 3           # line width in px, default 1.5
dash = false        # solid; true for the default dash [3, 2]; or a list of dash and gap lengths
opacity = 1.0       # 0 to 1, default 1
```

A feature's own simplestyle properties override the manifest for that feature: `stroke`, `stroke-width` and `stroke-opacity` for lines and outlines, `fill` and `fill-opacity` for polygons, and `marker-color` for points. A `label` property is drawn next to the feature. The dash is the same for every feature of a layer, since the map library takes no per-feature dash. A bad style key is drawn with the defaults and named in the page's error readout.

An edit of the manifest restyles the layer on open pages within a few seconds. Changes are detected by the manifest's file time, so after replacing `features.geojson` alone, `touch` the manifest to have the pages fetch it again.

## Track layers

A netCDF file with latitude, longitude and underway variables along one time dimension, copied into the layers folder, is drawn on both pages as a line colored by one variable. A file counts as a track when latitude and longitude are one-dimensional on the same time dimension. Any other file goes to the grid reader. The line is 5 px wide and drawn above the ship's own track. On the ship page the line is clipped to the page clock and refreshed every 5 s, so a replay draws only what the ship has sailed. In ship mode each track row shows the time and age of its newest drawn point, in amber once it is older than 15 min: the producer, the share, or the sensor has stopped. Every numeric variable on the time dimension becomes a choice in the Layers block. Points without a time or a position are dropped, and a variable's `valid_min`, `valid_max` and `valid_range` attributes turn out-of-range values into gaps. The line breaks where the time between points exceeds `gap_s` or a value is missing. A track that crosses the antimeridian is listed as an error.

```
layers/
  underway.nc              # a track layer named underway
  underway.toml            # its optional sidecar
  dy202-sbe38.nc           # a track layer without a sidecar
```

Each viewer chooses, per layer and per variable, and the browser remembers it:

- show: `all` points, the last `24 h`, or the last `6 h` (counted from the page clock on the ship page).
- range: `shown` takes the 2nd to 98th percentile of the points drawn, `near ship` the same for the last 3 hours (the field below the buttons changes this) ending at the newest drawn point, and `fixed` takes a typed minimum and maximum.
- colormap: `viridis`, `plasma`, `cividis`, `RdYlBu_r` or `coolwarm`, plus the sidecar's own colormap when it is another.

The 2nd to 98th percentile range ignores missing values (NaN, decoded fill values, values outside the valid range) and the extreme 2% at each end. Without a sidecar a variable starts in `shown` mode with viridis. Its default range is the 2nd to 98th percentile of the whole record. The rows order like the grid rows. The browser remembers the order. A file that cannot be opened at all is listed among the grid rows with its error. A track file with a bad sidecar shows in the track rows with the error.

A record longer than `max_track_points` (default 200,000) is thinned by averaging in time bins of the smallest whole number of minutes that gives at most that many bins. A week at 1 Hz (604,800 points) loads as 10,080 one-minute bins. The default range of a thinned file is taken over the bin means.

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

A table for a variable that is not in the file is an error. Without `vmin` and `vmax` the percentile range of the record applies.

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

`publish_track` and `modcruise publish track` check the file with the track reader before it lands in the folder and raise when it would be listed as an error. The command takes `--name`, `--title`, `--var` and `--gap-s`. Per-variable styles go in the `vars` argument, or in the sidecar by hand for a file copied with `cp`. `modcruise layers` lists tracks with their point count, time span and variables.

### Underway layer

`modcruise underway-layer` builds a track layer from the ship's [`underway`](https://github.com/gunnarvoet/underway) data and rewrites it every cycle. It runs as its own process beside `modcruise serve` and reads the cruise's data through the `underway` package, as the feed adapter `kind = "underway"` does.

```toml
[underway_layer]
name = "underway"            # layer name, the file layers/underway.nc
ship = "discovery"
cruise_id = "DY202"
local_dir = "underway-data"  # relative paths resolve against the cruise directory
mount_root = "/Volumes"
underway_src = "/path/to/underway/src"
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

A variable may be listed under one source only. An `[underway_layer.vars.<name>]` table for a variable not listed under any source is a config error. The producer rewrites `<name>.toml` every cycle, so styles for a produced layer go in `[underway_layer.vars.<name>]`. A hand edit of the sidecar is lost on the next cycle. Titles and units not given there come from the variable's attributes in the `underway` data.

```sh
uv run modcruise underway-layer JC2611          # cycle until Ctrl-C
uv run modcruise underway-layer JC2611 --once   # one cycle, exit 1 when nothing was written
```

Each cycle prints one line, `wrote underway: N points to <time> UTC (x.x s)` or `nothing written: <reason> (x.x s)`. A failed sync, an unreadable source, or a listed variable the source lacks is logged to stderr and the cycle continues with what it has. In port with the pump off the line breaks at the gap, and the file still has positions. A GPS or source name the ship does not have stops the command at start with the list of names available. The layers folder must exist. The producer never creates it, so with the share unmounted nothing lands on local disk under the mountpoint. Each cycle then reports `nothing written: layers folder <path> missing`, and `--once` exits 1.
