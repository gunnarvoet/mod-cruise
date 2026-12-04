# modcruise

Research cruise planning and execution. Pick stations, moorings, and towed sections on a map with bathymetry, compute the schedule from a per-cruise time model, re-plan at sea when durations slip, and serve a read-only map with the live ship position to everyone aboard. One application: the shore plan is version one of the ship plan.

![The shipboard page during a cruise: plan items, route and ship over relief, contours and a multibeam grid layer, with the ship track colored by an underway variable, and the schedule and layer toggles in the strip below](docs/img/ship-page.png)

Everything runs on one laptop without internet access. The map library is bundled with the package, and the basemap tiles are built from your own bathymetry grids.

## Install

modcruise needs Python 3.12 or later and [uv](https://docs.astral.sh/uv/). It is not on PyPI.

```sh
uv tool install git+https://github.com/gunnarvoet/mod-cruise   # the modcruise command on your PATH
```

or from a checkout:

```sh
git clone https://github.com/gunnarvoet/mod-cruise
cd mod-cruise
uv sync
uv run modcruise --help
```

## Quickstart

1. Create a cruise directory:

   ```sh
   modcruise init DY999 --name "Test" --ship "RRS Discovery" --cruise-id DY999 \
       --allowed-end 2027-03-14T18:00Z
   ```

2. Add at least one bathymetry grid to `DY999/cruise.toml`, the global one last:

   ```toml
   [[bathymetry]]
   name = "srtm15"
   path = "/path/to/SRTM15_V2.6.nc"
   var = "z"
   global = true
   ```

3. Build the basemap tiles once: `modcruise basemap DY999`.
4. Open the editor with `modcruise serve DY999 --open`. Place the departure port with its departure time first, then stations, moorings and tows on the map, then save a plan version.
5. Print the schedule with `modcruise schedule DY999`, the plan of the day with `modcruise pod DY999 --day 2027-03-01`, and write files with `modcruise export DY999 --format csv --out stations.csv` (also `nc`, `geojson`, `kml`).

[docs/config.md](docs/config.md) lists every setting in `cruise.toml` and every time model parameter.

## Time model

The schedule steams between consecutive items along the great circle at the transit speed (10 kn by default) and adds the work time at each item. A CTD cast is timed from descent and ascent speeds, a slow zone near the bottom, bottle stops and a fixed overhead, so a 1000 m cast with the defaults takes 1.2 h. Moorings take fixed deploy or recover times. Tows take their length at the tow speed plus deploy and recover times. Every plan version stores its own copy of the parameters. They are edited in the parameters panel of the editor. Formulas and defaults are in [docs/config.md](docs/config.md#time-model).

## Shore editor

The editor is a local web page over a cruise directory: schedule on the left, map in the middle, item panel and parameters on the right. Edits recompute the schedule on every change. Save writes a new plan version.

Bathymetry comes from a list of grids in `cruise.toml`, finest first. The first grid that has a value at a point answers the depth lookup. The global grid fills the rest of the map. Relief, hillshade, and contours are drawn in the browser from the basemap tiles. The contour interval and the colormap change in the layer panel without a rebuild.

The `plan` checkbox in the layer panel, and the `plan` chip on the ship page, hide the plan's stations, moorings, tows, route and labels, leaving the basemap and the layers folder on the map. The `route` and `labels` checkboxes keep their own state under it.

Import takes a plain text list (one station per line: name, then latitude and longitude in decimal degrees or degrees and minutes with N, S, E, W), a CSV with name, lat, lon columns and optional type and depth columns, and KML or GeoJSON points as stations or lines as hazards. Imported points get the grid depth. A depth in the file goes into the note with the difference.

Keys in the editor:

| key | action |
| --- | --- |
| drag a selected item | move it, the schedule follows |
| shift-click | extend the selection |
| `s` while dragging | snap the drop to the nearest contour |
| `Delete` | delete the selected items |
| `Escape` | back to select mode |
| `Ctrl+Z`, `Ctrl+Shift+Z` | undo, redo |

Measure, transect, scratch drawings, and the bottom profile are modes on the map toolbar. The time budget and the import dialog open from the schedule footer. Exports, the plan of the day, and the map snapshot are under the plan version in the right column. The side columns of both pages are resized by dragging the map's edge next to them, and the width is remembered per browser.

## Plan of the day

Plan of the day for the bridge, in degrees and decimal minutes:

```sh
modcruise pod DY999 --day 2027-03-01 --coords dm
```

A tow gives a start row and an end row. A tow with the "gear towed" box unchecked (`towed = false`) is a line the ship runs with nothing in the water. Its rows read "line at 7.0 kn, 3 nm" and "end of line", and it has no deploy or recover time.

`--tex pod.tex` writes the same table, with the day's notes, as a LaTeX document for further editing. Add `--notes` to include item notes. The LaTeX button on the plan-of-the-day page downloads the same file. Every row has an `\itemnote{...}` line under it to edit, commented out where the item has no note.

## Ship mode

Aboard, the same server runs on a laptop on the ship network with a live position feed. The root page is the read-only ship page for everyone: map, ship marker, track, the saved plan, and the remaining schedule projected from where the ship is and what time it is. The editor moves to `/edit` behind a login.

Set `mode = "ship"` and a `[feed]` table in `cruise.toml` ([docs/config.md](docs/config.md#ship-mode)). The feed is NMEA over UDP, a replay of a recorded track, or the ship's data through the [`underway`](https://github.com/gunnarvoet/underway) package.

```sh
modcruise user add DY999 alice           # editor account, asks for the password twice
modcruise feed test DY999 --seconds 30   # print records from the configured feed
modcruise serve DY999 --host 0.0.0.0
modcruise track export DY999 track.nc    # the position log as netCDF
```

The projection infers, in memory only, when the ship left port, arrived at and left a station, passed a waypoint, or finished a tow. Inferred times are marked as such on both pages and are offered in the editor as one-click fills next to the "arrived now" and "departed now" buttons. Nothing reaches the plan file without an editor's click and a save.

A replay of recorded positions (`kind = "replay"`) runs the whole page in the recorded cruise's time, for testing on shore.

## Layers

Files copied into the cruise's layers folder show on the ship page and in the editor within about a minute, with no restart:

- grid layers: a netCDF field on latitude and longitude, such as a multibeam grid or satellite SST, with a colorbar and a stepper through a time or level axis
- features layers: GeoJSON points, lines and polygons, such as a cable route or an exclusion zone
- track layers: a netCDF record along a time axis, drawn as a line colored by one variable

Nobody needs modcruise installed to publish. A file manager, `cp`, or a sync into the folder is enough. From Python, `publish_grid` and `publish_track` check a file before it lands. Formats, sidecar styles and the underway producer are in [docs/layers.md](docs/layers.md).

## Python API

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

bathy = Bathymetry([Path("/path/to/SRTM15_V2.6.nc")])
plan = c.fill_depths(bathy, plan)
plan = c.save(plan, author="gv", message="first stations")

s = c.schedule()
for r in s.rows:
    print(f"{r.arrive:%m-%d %H:%M}  {r.name:5}  {r.distance_nm:6.1f} nm  {r.work_hours:5.2f} h")
print(s.end, s.margin_hours)

export.to_csv(s, Path("stations.csv"), coord_format="dm", plan=plan)
```

## Development

```sh
uv sync
uv run pytest
node --test tests/js/
```

Node is needed only for the browser-side tests. Changes are listed in [HISTORY.md](HISTORY.md). The design documents in [docs/specs/](docs/specs/) record the design at the time each feature was built and may differ from the current code in details.

## License

MIT, see [LICENSE](LICENSE).
