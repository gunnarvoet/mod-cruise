"""Write the DY202 replay fixture: one TechSAS POSMV day file subsampled to every 30th record.

Usage::

    uv run python tests/data/make_dy202_fixture.py SRC.gps tests/data/dy202-day3.csv

The source for the committed fixture was
``/mnt/mod-server/Madeira/Cruises/DY202/04_ship_data/Ship_Systems/Data/TechSAS/NetCDF/GPS/20251026-000000-position-POSMV_GPS.gps``
(archive, read-only, campus only). TechSAS ``gndspeed`` is knots already and
``long`` is longitude.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import xarray as xr

from modcruise.feed import PositionRecord
from modcruise.track import append_record


def main(src: Path, out: Path, stride: int = 30) -> int:
    with xr.open_dataset(src) as ds:
        ds = ds.load()
    sub = ds.isel(time=slice(0, None, stride))
    if out.exists():
        out.unlink()
    tmp_dir = out.parent / f".{out.stem}-tmp"
    tmp_dir.mkdir(exist_ok=True)
    source = f"techsas:{src.name}"
    n = 0
    for i in range(sub.sizes["time"]):
        micros = int(sub.time.values[i].astype("datetime64[us]").astype("int64"))
        t = datetime.fromtimestamp(micros / 1e6, tz=UTC)
        rec = PositionRecord(
            t.replace(microsecond=0),
            round(float(sub.lat.values[i]), 6),
            round(float(sub["long"].values[i]), 6),
            round(float(sub.gndspeed.values[i]), 2),
            round(float(sub.gndcourse.values[i]), 1),
            round(float(sub.heading.values[i]), 1),
            None,
            source,
        )
        append_record(tmp_dir, rec)
        n += 1
    files = sorted(tmp_dir.glob("*.csv"))
    with open(out, "w") as fo:
        for k, f in enumerate(files):
            lines = f.read_text().splitlines(keepends=True)
            fo.writelines(lines if k == 0 else lines[1:])
            f.unlink()
    tmp_dir.rmdir()
    print(f"wrote {n} records to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
