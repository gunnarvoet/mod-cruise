# History

## 2026.12.1

Documentation and license release.

### Bug Fixes

-   `modcruise.__version__` reads the installed package version. It returned the stale string "0.1.0".

### Documentation

-   MIT license.
-   README with install, quickstart and time model sections. The full `cruise.toml` reference and the time model parameters with their defaults are in `docs/config.md`, the layers folder formats in `docs/layers.md`.

## 2026.12.0

After JC299 Madeira cruise.

### New Features

-   A `plan` toggle hides the plan's items, route and labels: a checkbox in the editor's layer bar and a chip on the ship page. With it off, the map shows the basemap and the layers folder alone, for example deployed instrument positions. The editor's `route` and `labels` checkboxes keep their state under it.
-   Time window on stations, moorings, tows and weather blocks (`start_time` and `end_time`, "start at" and "end at" in the item panel). A start time holds the work until then. A ship that gets there early waits at the item before, as for a fixed port arrival. An end time fixes the departure, and the item's length becomes the time left after arrival. The work hours are then a minimum: an item squeezed below them still ends on time and warns "short by 1.1 h before the end time". With both set the item has a fixed window. A recorded departure and the anchor both override an end time. Plans without the keys load unchanged.
-   The plan of the day lists an item already under way at the start of the day, from local midnight with the hours it has left. Its note begins with "under way since" and the arrival time.
-   A tow with `towed = false` (the "gear towed" checkbox in the item panel) is a line the ship runs with nothing in the water. It has no deploy or recover time. The plan of the day writes "line at 7.0 kn, 3 nm" and "end of line" in place of "tow" and "recover", and both pages call it a line. Plans without the key load as towed.
-   Features layer style: `color`, `width`, `dash` and `opacity` in `manifest.toml` for the whole layer, and simplestyle properties (`stroke`, `stroke-width`, `stroke-opacity`, `fill`, `fill-opacity`, `marker-color`) per feature. A manifest edit restyles open pages without a reload. A bad key is listed with its reason and drawn with the defaults.

### Bug Fixes

-   The editor's "plan of the day" link opens today while the schedule is running. It opened the first day of the cruise.
-   The editor draws the features layers of the layers folder, with a checkbox for each in the layer bar. Until now only the ship page showed them.
-   A shore cruise no longer shows "waiting for position feed" in the editor. There is no feed in solo mode, so the banner never cleared. In ship mode the editor's banner is a pill at the bottom of the map, clear of the toolbar.
-   The editor's layer panel starts below the map toolbar, which ran under it on narrower maps and hid the last buttons.

## 2026.10.0

First release.

### New Features

-   Library core: plan data model (ports, waypoints, stations with work blocks, moorings, tows, weather blocks, hazards), per-cruise time model for station work, schedule computation with actual times, an anchor, and the margin to the allowed cruise end, watch circle and hazard checks, and a cruise directory that saves every plan as a new version.
-   Bathymetry depth lookup from a list of grids in `cruise.toml`, finest first, with a global grid filling the rest. Isobath snap and bottom profiles from the same grids.
-   Exports to CSV, netCDF, GeoJSON and KML. Plan of the day for the bridge (`modcruise pod`) in decimal degrees or degrees and decimal minutes, with item notes, and as a LaTeX document (`--tex`).
-   Import of stations and hazards from plain text lists, CSV, KML and GeoJSON. Imported points get the grid depth.
-   Moon phase, daylight from sun elevation at the ship position, and a time budget of the schedule in hours steaming, working, settling, waiting on weather, and free.
-   Basemap: Terrain-RGB tiles built once from the configured grids (`modcruise basemap`). Relief, hillshade and contours are drawn in the browser, with the contour interval and colormap changed in the layer panel.
-   Shore editor (`modcruise serve`): schedule, map and item panels, recomputed on every edit, with undo and redo, drag rules, contour snap, multi-select, measure, place at distance, transect, scratch drawings, bottom profile, map snapshot, and a version list.
-   Ship mode: position feeds from NMEA over UDP (GGA, RMC, VTG, HDT, DPT), the `underway` package, or a replay of a recorded track. A position log in `track/`, exported to netCDF with `modcruise track export`.
-   Live projection of the remaining schedule from the ship position and the clock, with inferred departures, arrivals and tow ends. Inferred times are offered in the editor as one-click fills and never reach the plan file without a save.
-   Read-only ship page for everyone aboard: map, ship marker, track, saved plan, projected schedule, local ship time beside UTC, item info popups. The editor moves to `/edit` behind a login, with accounts managed by `modcruise user`.
-   Grid layers: a netCDF field on latitude and longitude dropped into the layers folder shows on the ship page and in the editor as a colored overlay with a colorbar, steppers through time or level axes, a value readout, and an optional sidecar for colormap, range and opacity. Layer order is set per viewer. `publish_grid` and `modcruise publish grid` check a grid with the same reader before copying it into the folder. `modcruise layers` lists the folder as the server sees it.
-   Features layers (lines and points from a manifest) on both pages.
-   Paths in `cruise.toml` expand `~` and environment variables.
-   `modcruise --version` prints the package version.

### Known Issues

-   Lines crossing the antimeridian are drawn around the world on the map (`map.js` draws in [-180, 180) as is). Not a problem for an Atlantic cruise. Revisit before a Pacific one.
