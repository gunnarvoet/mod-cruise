# Ship mode: design

Date: 2026-10-19
Status: implemented 2026-10-19 on branch feature/ship-mode. Three rulings changed a statement
below. `python-multipart` is a new runtime dependency for the login form. The first port as
target shows a countdown to its departure instead of an ETA. The ship marker lives in `map.js`
as a symbol layer with two canvas-drawn images.
Builds on: `docs/specs/2026-10-19-cruise-tool-design.md` (approved) and
`docs/specs/2026-10-19-shore-editor-design.md` (implemented on `main`).

## Intent

The third unit of the cruise tool. The server runs on a laptop on the ship network with a live
ship position. Everyone aboard opens a read-only page with the map, the ship, the plan, and the
time to the next station. The chief scientist and one or two colleagues log in to the editor
and re-plan. The schedule everyone sees stays right without constant editing, because the
server projects the remaining plan from where the ship is and what time it is.

First use is the RRS James Cook in November 2026 near Madeira. The Cook's data system is
expected to resemble the Discovery's, with TechSAS netCDF files on a share. On the first day
aboard the user either adapts the `underway` package to the Cook or sets up a UDP NMEA stream,
so both feed kinds ship in this unit and the choice between them is a configuration line.

Layers (grids, tracks, images, publishing from Python) are the unit after this one.

## Goals

- A position feed from recorded data (replay), from the `underway` package, or from UDP NMEA,
  selected in `cruise.toml`, all producing the same record.
- The ship page at the root of the server, no login, with the map, the ship marker, the track,
  the saved plan, the status area, and the layer toggles, updating itself without reloads.
- A visible stale state when no fix has arrived for about a minute.
- A live projection of the remaining schedule from the ship position and the clock, with
  on-station detection, shown beside the saved plan's times. Nothing written.
- Editor accounts with hashed passwords, a login, and the author recorded on every save.
- The editor at sea: the ship and track on its map, place the selected item at the ship, and
  one-click fills for the inferred arrival and departure.
- A position log on disk with a netCDF export.
- Tested against a day of recorded Discovery DY202 positions.

## Non-goals

- Grid, track, image, and asset layers, the publishing API, publish tokens, and the
  `modcruise publish` command. Next unit.
- HTTP polling feed and drifting asset adapters. Added when a ship or project needs them.
- Writing actual times into the plan from the position log. Detection informs the projection
  and offers a fill in the editor. An editor's click writes the plan.
- Serving over TLS, user roles beyond editor, password reset flows. Ship LAN, a handful of
  known users.
- A second position source for comparison, or any smoothing or filtering of fixes beyond
  rejecting unparsable records.

## Anti-goals

Ship mode has failed when any of these holds.

- The ship marker sits still for ten minutes and nothing on the page says the feed is dead.
- The next-station countdown reads from a position that is twenty minutes old.
- The viewer's station times are the shore plan's times after the first late station, and
  nobody can tell they are stale.
- An inferred arrival is drawn like a measured one, so a viewer believes the ship is on
  station when it is holding off half a mile away.
- Choosing between the `underway` feed and UDP on the first day needs a code change.
- A colleague's save shows up as "editor" with no name.
- The position log loses a day because the server was restarted.

## Constraints

- Everything from the two earlier designs holds: Python server, plain JavaScript modules, no
  build step, assets vendored, no internet needed, coordinates in decimal degrees, times UTC,
  plan JSON format version 1.
- The ship page and the editor share `map.js`, which already takes an `editable` flag. The
  editor's re-planning actions exist: arrived and departed with "now" buttons, drop preview,
  restart from now, frozen rows.
- `compute_schedule` in `schedule.py` is pure and already handles actual times, frozen rows,
  and the anchor. The projection extends it instead of duplicating it.
- Recorded data for tests, verified 2026-10-19 on the data archive:
  `/mnt/mod-server/Madeira/Cruises/DY202/04_ship_data/Ship_Systems/Data/TechSAS/NetCDF/GPS/`
  holds one `*-position-POSMV_GPS.gps` file per day from 2025-10-24 to 2025-10-31, about
  5.2 MB each at one record per second, variables `lat`, `long`, `gndspeed` (knots),
  `gndcourse`, `heading`, `alt`. The `underway` TechSAS parser renames these to `lon`, `sog`
  (converted to m/s), `cog`, `heading`. Raw NMEA from the same cruise is under
  `TechSAS/NMEA/` by sentence source (`mvpos`, `mvgyr`, and others). The archive is read-only
  and reachable only on campus, so the test fixture is a subsampled copy in the repository.
- The `underway` package is at `~/Projects/python/underway`, version 2026.10, with a Discovery
  `gps` source (`Cruise.sync("gps")`, `Cruise.read("gps")`) and a 20-record Discovery GPS
  fixture under `tests/data/discovery`. The adapter touches only `Cruise`, `sync`, `read`, and
  the core variable names.
- The ship LAN may have no DNS. Users reach the laptop by IP address and port.

## Decisions from the design conversation

The user's, made 2026-10-19.

- First day or two aboard, the user alone. Later, scientists on their laptops and the group's
  profiling console. The feed on the Cook is either `underway` adapted to the Cook or a UDP
  GPS stream, decided aboard. Both adapters are built now, with replay first for testing.
- A stale feed shows after about a minute: the ship marker goes hollow, the fix age under the
  position turns amber and counts up, and a banner across the top of the map names the gap
  and the time and source of the last fix. The countdown and ETA stop updating. No
  dead-reckoned ghost.
- Layers come after the map and the feed are solid.
- Mostly the user edits, with accounts for one or two colleagues. Accounts stay in this unit.
- A plan nobody updates goes stale fast. The viewer shows a live projection of the remaining
  schedule recomputed from the ship position and the clock, with on-station detection so a
  long station does not slide the projection later minute by minute. The projection writes
  nothing. The editor offers the inferred times as one-click fills.
- The mockup of the ship page in the column layout was accepted with these calls of mine
  unchanged: the ship page at the root without login and the editor behind a login, follow
  and fit-all buttons on the map, the current target being the first undone item of the saved
  plan, positions over the existing event stream, a per-viewer coordinate format beside the
  layout and theme switches, and layer toggles for the features layers plus the track.

The core design's call that there is no automatic arrival detection is superseded for the
projection only. The plan's actual times are still set by an editor and only by an editor.

## Cruise configuration additions

`cruise.toml` gains a feed section and a projection section. `CruiseConfig` gains the matching
fields with these defaults.

```toml
mode = "ship"

[feed]
kind = "replay"            # replay | underway | udp
log_interval_s = 10        # position log cadence
stale_after_s = 60         # fix age that switches the page to the stale state

# replay
path = "track/dy202-day3.csv"   # a track CSV (format below) or a netCDF with time, lat, lon
speed = 10.0                    # playback factor, 1.0 is real time
start = "2025-10-26T06:00:00Z"  # optional, first record to play
loop = false

# underway
ship = "discovery"
cruise_id = "DY202"
local_dir = "/home/gunnar/cruises/DY202"
mount_root = "/mnt"
source = "gps"
interval_s = 30
underway_src = "/home/gunnar/Projects/python/underway/src"   # optional, see Dependencies

# udp
host = "0.0.0.0"
port = 10110
sentences = ["GGA", "RMC", "VTG", "HDT", "DPT"]   # sentence types to use, others ignored

[projection]
on_station_radius_nm = 0.5     # within this of the current target
on_station_max_sog_kn = 1.0    # and slower than this
on_station_dwell_min = 5.0     # for at least this long
sog_floor_kn = 2.0             # below this the ETA uses the planned transit speed
interval_s = 60                # recompute cadence, plus on every plan save
```

Keys that belong to another kind are ignored with a warning on the console. Relative paths
resolve against the cruise directory. `mode = "solo"` ignores both sections and runs as today.

## Position feed

One module `modcruise/feed/` with a `PositionRecord` dataclass and one adapter per kind.

```python
@dataclass(frozen=True)
class PositionRecord:
    time: datetime          # from the source, UTC
    lat: float
    lon: float
    sog_kn: float | None
    cog: float | None
    heading: float | None
    depth_m: float | None
    source: str             # adapter kind, plus the sentence or file name where useful
```

Every adapter is an async iterator of `PositionRecord`. The server runs one feed task for the
life of the process, keeps the latest record and the wall-clock time it arrived, appends to the
position log, and publishes to the event stream. A record with a missing or unparsable
position is dropped with a log line. Speed over ground is stored in knots everywhere in
`modcruise`.

- **replay** reads a track CSV in the position log format below, or a netCDF file with `time`,
  `lat`, `lon` and optionally `sog`, `cog`, `heading` in the `underway` names (speed in m/s,
  converted). It sleeps the recorded interval divided by `speed` between records, starting at
  `start` when given, and stops at the end unless `loop`. Record times are the recorded times,
  so a replay of DY202 in 2026 shows 2025 timestamps and the projection uses the replay clock,
  see below.
- **underway** builds `underway.Cruise(ship, cruise_id, local_dir, mount_root)`, then every
  `interval_s` calls `sync("gps")` and `read("gps")` and yields the last record when its time
  is newer than the previous one. A sync or parse failure is logged and the loop continues.
  `underway` parses whole files, and a day file grows to 5 MB, so the adapter reads only the
  newest raw file. The builder adds a "latest record" path to `underway` if `read` on the full
  source proves too slow at 30 s cadence. This is the only module that imports `underway`.
- **udp** binds `host:port` and parses NMEA 0183 lines. GGA or RMC give time and position, RMC
  also speed and course, VTG speed and course, HDT heading, DPT depth (plus its offset to the
  waterline when positive, added 2026-10-20 after the review). A record is yielded on
  each position sentence with the latest values of the others. Checksums are verified when
  present. The NMEA date comes from RMC when available and from the system date otherwise. A
  `[feed] sentences` list restricts which types are read, since a ship broadcast may carry
  several receivers on one port.

A `modcruise feed test cruise-dir/ [--seconds 30]` command runs the configured adapter in the
foreground and prints records as they arrive, for the first hour on the ship.

### Clock

The projection and the fix age need "now". In ship mode "now" is the server's wall clock. In a
replay, "now" is the time of the latest replayed record plus the wall-clock seconds since it
arrived, so the page, the projection, and the fix age all run in the replayed cruise's time.
The server sends its "now" with every event, and the pages show that clock, so a laptop with a
wrong clock still shows the right time.

The fix age is `now` minus the record's own time, never the time since the record reached the
server. A TechSAS file that flushes minutes behind real time then shows as a stale fix, which is
what it is. The `position` event and `/api/live` give both the record time and the arrival
time, so the viewer can tell a dead feed from a lagging one. The `underway` adapter prints a
console warning at start when the newest record is already older than `stale_after_s`, since
the flush cadence of the Cook's TechSAS is unknown until the user is aboard. My call.

The editor's "arrived now", "departed now", and "restart from now" take their time from the
same server clock through `live.js`, in every mode. In solo mode `/api/live` reports the
server's wall clock with no record. Today these actions read the browser clock, which the core
design did not intend and which would put 2026 times into a 2025 replay. My call.

## Position log

`track/YYYY-MM-DD.csv`, one file per UTC day of the record time, header once per file, one row
per fix at `log_interval_s` cadence or slower when the feed is slower.

```
time,lat,lon,sog_kn,cog,heading,depth_m,source
2025-10-26T06:00:10Z,32.70012,-16.86501,9.8,284.5,285.0,,underway:20251026-000000-position-POSMV_GPS.gps
```

The file is opened in append mode on every write, so a restart loses nothing and a day file
written by an earlier run continues. Replay writes the log too, into the same layout, with the
replayed dates. A replay cruise directory used for testing is therefore disposable.

`modcruise track export cruise-dir/ out.nc` writes every logged position as netCDF with `time`
as the dimension and the column names as variables. `GET /api/track` serves the log for the map
as a GeoJSON LineString, decimated to at most 5000 points over the whole record, with
`?since=` for the tail.

## Live projection

A function `project(plan, ship, now, params, config)` in a new module `modcruise/live.py`,
returning a `Schedule` with one extra field per row, `projected: bool`, and a projection
summary.

Rules, applied in plan order:

- Rows with an actual departure are frozen, as in `compute_schedule`.
- The current target is the first row that is neither frozen nor inferred departed, skipping
  weather blocks without a position. Inferred departures live in the server's memory and are
  rebuilt at startup, see below. They never reach the plan file.
- The first port counts as departed once `now` is past its departure time and the ship is more
  than `on_station_radius_nm` from it, or, before that time, once the ship is more than five
  radii from it and faster than `on_station_max_sog_kn` (an early sailing, added 2026-10-20
  after the review). Without that rule the projection on departure day would count down
  toward the port the ship just left. My call.
- If the current target has an actual arrival set by an editor, that arrival stands. Its
  projected departure is the later of `arrival + work` and `now`, so a departure never sits in
  the past.
- Otherwise, when the ship has been within `on_station_radius_nm` of the target's arrival
  position with speed over ground under `on_station_max_sog_kn` for at least
  `on_station_dwell_min`, the target is on station. Its inferred arrival is the time the ship
  first met both conditions. Projected departure is the later of `arrival + work` and `now`.
  This applies to stations and moorings only. Tows and waypoints are never inferred on
  station, because the ship moves through them.
- A target that was on station is inferred departed when the ship is outside the radius with
  speed over ground above `on_station_max_sog_kn`. A waypoint is inferred passed when the ship
  comes within the radius. A tow is inferred done when the ship comes within the radius of its
  end point after having been within the radius of its start. The target then advances to the
  next row. A station the ship never stopped at stays the target, the distance to go grows,
  and the viewer shows it. Deciding that a station was skipped is the editor's job. My call,
  following the user's choice that the viewer stays right without clicks.
- Otherwise the ship is in transit to the target. Projected arrival is `now` plus the distance
  from the ship to the target over the speed over ground when that is at least
  `sog_floor_kn`, over the planned transit speed otherwise. Projected departure is arrival
  plus work.
- Every later row follows from the row before it with the planned transit speed and the
  planned work, exactly as `compute_schedule` does, including port departure times and the
  anchor.

The implementation reuses `compute_schedule` by giving it an optional start override, a
position and a time to begin the first undone row from, plus an optional inferred arrival for
that row. The builder decides whether that is a parameter of `compute_schedule` or a wrapper
that sets temporary actual times on a copy of the plan.

The projection summary holds the current target's id, the state (`transit`, `on_station`,
`arrived` for an editor-set arrival, `done` when every row is frozen), the inferred arrival
time and the time it was detected, the distance to go and the ETA, the inferred departures of
earlier rows, and for each remaining row its planned time from the saved plan and the delta in
hours between projected and planned arrival. The margin to the allowed end comes from the
projected schedule. Every inferred time is marked as inferred in the summary, and both pages
show the mark.

The server recomputes on every `projection.interval_s`, on every plan save, and when the
on-station state changes. In replay, time advances with the replay clock.

Detection keeps a cursor over the plan in the server's memory: the inferred arrivals and
departures so far, the current target, and the time the on-station conditions were first met
for it. At startup, and whenever a new plan version is saved, the cursor is rebuilt by running
the detector over the saved plan's actual times and the position log from the latest
editor-set actual time in the plan, else from the first port's departure, else from 48 hours
back (revised 2026-10-19 after review: a window of the current UTC day alone made a save after
midnight infer every arrival at 00:00). The log has a fix every `log_interval_s`, so a restart
loses nothing that the log holds. An editor's actual times always win over inferred ones, so a
save that marks a station departed by hand moves the cursor to match.

## Server

`modcruise serve` as today. In ship mode the console prints the bind address, the feed kind,
and a warning when the host is loopback, since nobody else aboard could connect. `--open` opens
the editor.

Routes added or changed. All JSON unless stated.

- `GET /` the ship page in ship mode, the editor in solo mode. `GET /ship` the ship page in
  both modes. `GET /edit` the editor in both modes. In ship mode `/edit` and every writing
  route require a session, see Accounts.
- `GET /api/live` the latest position record, the wall-clock age in seconds, `stale` as a
  boolean, the server's `now`, the projection summary with its rows, and the current plan
  version. The pages load this once and then follow the event stream.
- `GET /api/track?since=` the position log as GeoJSON, described above.
- `GET /api/events` gains three event kinds. `position` on every fix, at most once a second,
  with the record, age, and `now`. `projection` whenever the projection is recomputed.
  `layers` when a manifest under `layers/` changes, polled with the plan watcher. The
  `version` event stays.
- `POST /api/plan/save` and `POST /api/plan/restore` record the session's user name as the
  author in ship mode, and `editor` in solo mode as today.
- `GET /login` the login form. `POST /login` sets the session cookie or returns the form with
  an error. `POST /logout` clears it.

In solo mode the feed task does not start, `/api/live` returns a record of `null` with the
projection equal to the saved schedule, and the ship page shows the plan without a ship. This
lets the shore user open `/ship` to see what the ship page will look like.

Positions, projection, and the log are kept by one object, `LiveState`, owned by the app, so
the tests can drive it with a fake feed and a fake clock.

## Browser

Modules added under `src/modcruise/web/static/`:

- `ship.html` and `ship.js`: the ship page. Imports `map.js` with `editable: false`.
- `live.js`: the live client shared by both pages. Follows the event stream, keeps the latest
  record and projection, draws the ship marker, the track, and the stale banner on a map
  handle, and exposes the state to the page. The editor imports it too.
- `login.html`: the login form, server-rendered with the error text.

### Ship page

Two layouts, column and strip, switched by the viewer and remembered in the browser with the
theme and the coordinate format (degrees and decimal minutes, or decimal degrees). The column
layout matches the accepted mockup: map on the left with the layer toggles, follow and fit-all
buttons, and the scale. On the right, from the top:

- the clock in UTC from the server's `now`.
- position in the chosen format, speed over ground, heading, depth from the feed or, when the
  feed has none, the grid depth under the ship with the grid name, and the fix age.
- the current target with its name and work summary, the countdown and ETA, and distance to
  go, labeled `on station since HH:MM (inferred)` when detected or `arrived HH:MM` when set
  by an editor.
- the remaining items with their projected times, each with the lateness against the saved
  plan as `+1 h 40` in amber when later than planned, and the projected end against the
  allowed end with the margin. Items done by inference show their inferred departure with the
  inferred mark. Items done by an editor show the actual departure.
- layer toggles for the features layers in `layers/` and the track, and the view switches.
- the plan version, save time, and author, and the `edit` link.

The strip layout puts the same content in a row under a full-width map with the next item on
the left, the remaining items as a left-to-right list, and the toggles on the right, as the
core design's second wireframe shows.

Map content: the saved plan's items with done items gray and the current target highlighted,
the planned route dashed, the actual track solid, hazard standoffs and active watch circles,
the features layers, and the ship marker as a heading-up arrow with a speed and heading label.
Follow keeps the ship centered. Any pan or zoom by the viewer turns follow off until pressed
again. Fit-all frames the plan and the ship.

Stale state after `stale_after_s` without a fix: the marker turns hollow, the fix age line
turns amber and counts up, a banner across the top of the map reads
`no position for 4 min · last fix 14:32:07 UTC (underway)`, and the countdown and ETA freeze
with the projection from the last fix. The next fix clears all of it. A server that has never
received a fix shows `waiting for position feed (udp 10110)` in the banner.

The page shows the saved plan only. Unsaved edits in someone's editor are never visible here.
A `version` event reloads the plan and the projection.

### Editor at sea

The editor imports `live.js` and gains:

- the ship marker, the track, and the stale banner on its map, with a follow button in the
  toolbar, off by default.
- a `ship` button beside the coordinate fields of a positioned item that sets the item's
  position to the latest fix, through the normal edit path with undo and the depth lookup.
- in the item panel of any item with an inferred arrival or departure, a fill button next to
  `arrived now` and `departed now`, labeled with the inferred time. The buttons appear only
  when a detection exists and the field is empty. Clicking fills the field through the normal
  edit path. Nothing is written without a click and a save. A schedule-footer action
  `fill inferred times` fills every empty field that has an inference, for an editor catching
  up after a day of not clicking.
- the projection's lateness per row in the schedule list as a small amber delta, so the
  editor sees the same drift the viewers see.

Everything else in the editor stays as the shore design describes.

## Accounts

`users.toml` in the cruise directory, created and edited by the command line only.

```toml
[[users]]
name = "gunnar"
hash = "scrypt$n=16384,r=8,p=1$<salt b64>$<key b64>"
created = "2026-10-19T19:00:00Z"
```

- `modcruise user add cruise-dir/ <name>` prompts for the password twice and appends.
  `modcruise user remove cruise-dir/ <name>`, `modcruise user list cruise-dir/`. Passwords are
  hashed with `hashlib.scrypt` from the standard library, a random 16-byte salt per user.
- Sessions are a signed cookie: user name, issue time, and an HMAC-SHA256 over them with a
  secret in `session.key` beside `users.toml`, created with mode 600 on the first ship-mode
  start. Cookie `HttpOnly`, `SameSite=Lax`, 30 days. No server-side session store, so a server
  restart logs nobody out.
- In ship mode, `/edit`, `POST /api/plan/save`, `POST /api/plan/restore`, `PUT
  /api/layers/scratch`, `PUT /api/pod/notes`, and `POST /api/import` require a session. A page
  request without one redirects to `/login?next=/edit`. An API request without one returns
  401. Reading routes and the event stream stay open.
- Solo mode has no accounts and no login, as today. A `users.toml` in a solo cruise is ignored.
- The publish token for Python comes with the layers unit and will be issued to one of these
  accounts.

## Testing

- Feed: a replay test over the DY202 fixture checks record count, order, and the unit
  conversion. A UDP test sends GGA, RMC, VTG, HDT, and DPT lines, with and without checksums,
  to the adapter on an ephemeral port and checks the merged records. The `underway` adapter is
  tested against `underway/tests/data/discovery` through a `Cruise` with `local_dir` pointing
  at a temporary copy, with `sync` patched out, skipped when `underway` is not installed.
- Fixture: `tests/data/dy202-day3.csv`, the 2025-10-26 POSMV file subsampled to one record
  per 30 s, about 2900 rows, in the position log format, with the script that made it in
  `tests/data/make_dy202_fixture.py`. A second fixture, a small plan whose stations sit where
  the ship held position that day, so a replay of the fixture exercises on-station detection
  on real stops. The builder derives the stops from the fixture itself.
- Projection: unit tests with hand-computed cases in `tests/test_live.py`: transit with speed
  over ground above and below the floor, on-station detection meeting and failing each
  condition, dwell reset on a target change, editor-set arrival winning over detection, a
  frozen prefix, the past-departure clamp, the delta against planned times, a tow as the
  current target never inferred on station, the first port counting as departed, target
  advancement on inferred departure, a waypoint passed and a tow completed by proximity, a
  skipped station staying the target, and the cursor rebuilt from a position log with an
  editor's actual times winning.
- Server: `LiveState` driven by a fake feed and a fake clock. The `position` and `projection`
  events, `GET /api/live` in both modes, the fix age from the record time with a lagging feed
  going stale, the track route with `since`, the log file layout across a UTC midnight, the
  append on restart, and the netCDF export.
- Accounts: `user add`, `list`, `remove` round trip, a wrong password, a tampered cookie,
  the redirect for `/edit`, the 401 for a save, the author name on a save, and solo mode
  ignoring `users.toml`.
- JavaScript: `live.js` state handling with the node test runner, fed recorded events: stale
  switching at the threshold, clearing on the next fix, the fix age counter, the server clock
  used for the "now" actions, and follow turning off on a user pan.
- Browser: no automated test. The builder runs a replay of the DY202 fixture at 60x with the
  stops plan in the Selenium-driven Firefox window and checks the marker, the track, the stale
  banner after pausing the feed, the countdown, an inferred arrival appearing in the viewer
  and the editor, and the login redirect. Checks are recorded in the plan ledger as before.

## Dependencies

No new runtime dependencies for the server. NMEA parsing, scrypt, HMAC, and the UDP socket are
standard library. `underway` is not declared in `pyproject.toml`. The `underway` adapter imports it lazily, after
inserting `[feed] underway_src` into `sys.path` when that key is set. User's decision,
2026-10-19, revised the same day: the package is edited aboard with no internet, so an edit has
to take effect at once, and an editable path source for an optional extra was tested with uv
0.13.1 to break `uv sync` for the whole repo on any machine without the sibling checkout. The
`sys.path` key keeps the repo independent of the checkout. `underway` needs numpy, pandas,
xarray, and netCDF4, which this environment has. When the import fails, the adapter raises an
error naming the key and the path it tried.
Dev: `pytest-asyncio` for the feed and `LiveState` tests.

## Left to the builder

- Whether the projection is a parameter of `compute_schedule` or a wrapper over a modified
  plan copy. The tests above hold either way.
- Exact event payloads, the `LiveState` interface, and the throttle for `position` events.
- How `live.js` draws the ship marker and the track in MapLibre, and how the editor's
  `editable` map takes the extra sources without disturbing the drag rules.
- The strip layout's exact arrangement within the wireframe.
- The NMEA parser's tolerance: which malformed lines are dropped and which are repaired.
- The decimation method for the track route.
- Task order. Suggested: feed records and replay with the fixture, the log, `LiveState` and
  the events, the ship page without projection, the projection and its tests, the ship page
  with projection, the editor additions, accounts, then the udp and `underway` adapters, and
  the browser checks at the end.
