# modcruise

Research cruise planning and execution. Pick stations, moorings, and towed sections on a map with
bathymetry, compute the schedule from a per-cruise time model, re-plan at sea when durations slip,
and serve a read-only map with the live ship position to everyone aboard. One application: the
shore plan is version one of the ship plan.

Status: library core. The web application, basemap tiles, position feeds, and layers follow.
Design in `docs/specs/`.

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

plan = c.plan.model_copy(
    update={
        "items": [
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
        ]
    }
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
