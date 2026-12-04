# Configuration

A cruise directory holds two configuration files, both written by `modcruise init`:

```
DY999/
  cruise.toml      cruise settings: bathymetry, basemap, mode, feed, projection, layers
  params.toml      time model parameters as first written
  plan/vNNNN.json  plan versions, never overwritten
  plan/current     name of the current version
  layers/ track/ basemap/ cache/
```

Relative paths in `cruise.toml` resolve against the cruise directory.

## Cruise

```toml
name = "Test"
ship = "RRS Discovery"
cruise_id = "DY999"
utc_offset_hours = 0.0                  # local clock offset for the pages
allowed_end = 2027-03-14T18:00:00Z      # optional, latest arrival at the final port, the schedule reports the margin
mode = "solo"                           # solo | ship
```

## Bathymetry

A list of grids, finest first. The first grid that has a value at a point answers the depth lookup. The one grid marked `global` fills the rest of the map. At most one grid may be global.

```toml
[[bathymetry]]
name = "em710-25m"                      # reported with every depth taken from this grid
path = "/path/to/multibeam_25m.nc"
var = "depth"
positive_down = true                    # var is depth, positive downward

[[bathymetry]]
name = "emodnet"
path = "/path/to/regional_emodnet.nc"
var = "elevation"

[[bathymetry]]
name = "srtm15"
path = "/path/to/SRTM15_V2.6.nc"
var = "z"
global = true
```

## Basemap

```toml
[basemap]
box = [-17.6, -16.0, 32.0, 33.4]   # west, east, south, north. Default: regional grids plus 0.2 deg
max_zoom = 14                      # inside the box
global_max_zoom = 6
contour_interval_m = 200
thick_contours_m = [1000, 2000, 3000, 4000]
shore_contour_m = 100
colormap = "Blues_r"
```

`modcruise basemap DY999` writes Terrain-RGB tiles to `basemap/terrain/` and keeps existing tiles unless `--force`. Relief, hillshade, and contours are drawn in the browser from the tiles. The contour interval and the colormap change in the layer panel without a rebuild.

## Time model

The schedule steams between consecutive items along the great circle at `transit_speed_kn` and adds the work time at each item. Every plan version stores its own copy of the parameters, and the schedule uses that copy. Change them in the parameters panel of the editor and save. Editing `params.toml` after `init` changes no saved plan.

Work time per item kind:

- Station: `settle_min` plus the sum of its work blocks plus the item's `extra_hours`.
  - CTD block: descent at `descent_m_per_min` down to `slow_zone_m` above the cast depth, the slow zone at `slow_m_per_min`, ascent at `ascent_m_per_min` (through the slow zone at the slow speed when `slow_on_ascent`), one `bottle_stop_min` per bottle, and `overhead_min`. The cast depth is the block's own, else the station depth less `bottom_altitude_m`. A 1000 m cast with the defaults takes 1.2 h.
  - Microstructure block: `profiles` times `profile_min`.
  - Custom block: its own hours.
- Mooring: `settle_min` plus `deploy_hours` or `recover_hours`.
- Tow: line length at the tow speed (the item's own, else `tow.speed_kn`), plus `deploy_hours` and `recover_hours` when gear is towed.
- Weather block: its own hours.
- Port and waypoint: no work.

| parameter | default | |
| --- | --- | --- |
| `transit_speed_kn` | 10 | transit between items |
| `settle_min` | 15 | arrival at a station or mooring |
| `ctd.descent_m_per_min` | 60 | |
| `ctd.ascent_m_per_min` | 60 | |
| `ctd.slow_zone_m` | 200 | slow zone above the cast depth |
| `ctd.slow_m_per_min` | 20 | |
| `ctd.slow_on_ascent` | false | |
| `ctd.bottle_stop_min` | 1 | |
| `ctd.bottles` | 12 | per cast, a block may override |
| `ctd.bottom_altitude_m` | 10 | cast depth above the bottom |
| `ctd.overhead_min` | 20 | per cast |
| `mooring.deploy_hours` | 6 | |
| `mooring.recover_hours` | 5 | |
| `mooring.watch_radius_nm` | 1 | |
| `mooring.zone_mode` | soft | |
| `micro.profile_min` | 45 | |
| `micro.profiles` | 6 | per block, a block may override |
| `tow.speed_kn` | 4 | |
| `tow.deploy_hours` | 1 | |
| `tow.recover_hours` | 1 | |
| `hazard.standoff_nm` | 0.5 | |
| `hazard.zone_mode` | hard | |
| `daylight.min_sun_elevation_deg` | -6 | light means the sun above this elevation (-6 is civil twilight) |
| `pod.lookahead_hours` | 12 | plan of the day past midnight |

## Ship mode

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
#           underway_src = "/path/to/underway/src"

[projection]
on_station_radius_nm = 0.5   # within this of the target, slower than
on_station_max_sog_kn = 1.0  # this, for at least
on_station_dwell_min = 5.0   # this long: on station
sog_floor_kn = 2.0           # below this the ETA uses the planned transit speed
interval_s = 60.0            # seconds between recomputes of the projection
```

The `underway` feed and the [underway layer](layers.md#underway-layer) read the ship's data through the [`underway`](https://github.com/gunnarvoet/underway) package. The adapter imports it from the checkout at `underway_src`, so an edit to that checkout aboard takes effect on the next start without any install. The `udp` and `replay` feeds need nothing beyond modcruise.

## Layers

```toml
[layers]
dir = "layers"            # relative to the cruise directory, or absolute, may be a mount
poll_s = 2.0              # how often the folder is checked
settle_s = 4.0            # a new or changed file is read once its size has held this long
cache_mb = 512            # memory for grid slices held for rendering
max_steps = 200           # longest time or level axis accepted
max_track_points = 200000 # longer track records are averaged in time bins
```

The `[underway_layer]` table is described in [layers.md](layers.md#underway-layer).
