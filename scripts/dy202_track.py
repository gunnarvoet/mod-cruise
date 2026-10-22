"""Build the DY202 SBE38 track layer from the MOD archive.

Reads the TechSAS POSMV GPS and SBE38 files directly, bins both to one minute,
and publishes ``surfacetemp`` on the position as a track layer. The archive is a
read-only mount; nothing is written there.

Usage: ``uv run scripts/dy202_track.py OUT_DIR_OR_CRUISE [--name dy202-sbe38]``
"""

import argparse
from pathlib import Path

import pandas as pd
import xarray as xr

from modcruise import publish_track

TECHSAS = Path(
    "/mnt/mod-server/Madeira/Cruises/DY202/04_ship_data/Ship_Systems/Data/TechSAS/NetCDF"
)


def load(pattern: str, names: dict[str, str]) -> pd.DataFrame:
    """Concatenate the files matching ``pattern`` into a frame on UTC naive time.

    ``names`` maps the column name to the variable name in the files. TechSAS time
    is in days since 1899-12-30.
    """
    frames = []
    for f in sorted(TECHSAS.glob(pattern)):
        with xr.open_dataset(f, decode_times=False) as ds:
            if ds.sizes.get("time", 0) == 0:
                continue
            t = pd.to_datetime(ds["time"].values, unit="D", origin=pd.Timestamp("1899-12-30"))
            frames.append(pd.DataFrame({k: ds[v].values for k, v in names.items()}, index=t))
    return pd.concat(frames).sort_index()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("dest", type=Path, help="a cruise directory or the layers folder")
    p.add_argument("--name", default="dy202-sbe38")
    a = p.parse_args()

    gps = load("GPS/*position-POSMV_GPS.gps", {"lat": "lat", "lon": "long"})
    sst = load("SBE38/*.SBE38", {"surfacetemp": "surfacetemp"})
    df = pd.concat([gps.resample("1min").mean(), sst.resample("1min").median()], axis=1)
    df = df.dropna(subset=["lat", "lon"])
    df.index.name = "time"
    ds = df.to_xarray()
    ds["surfacetemp"].attrs.update(long_name="hull temperature (SBE38)", units="°C")
    info = publish_track(ds, a.dest, a.name, title="DY202 hull temperature")
    first, last = (t.strftime("%Y-%m-%d %H:%M") for t in info.time_range)
    print(f"published {info.name}: {info.n} points, {first} to {last}")


if __name__ == "__main__":
    main()
