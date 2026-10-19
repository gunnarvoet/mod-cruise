# modcruise

Research cruise planning and execution. Pick stations, moorings, and towed sections on a map with
bathymetry, compute the schedule from a per-cruise time model, re-plan at sea when durations slip,
and serve a read-only map with the live ship position to everyone aboard. One application: the
shore plan is version one of the ship plan.

Status: library core and shore editor with basemap tiles. Ship mode, position feeds, and the
read-only shipboard map follow. Design in `docs/specs/`.

```sh
uv sync
uv run pytest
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
and the map snapshot are under the plan version in the right column.
