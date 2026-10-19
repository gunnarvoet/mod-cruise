from datetime import UTC, datetime

import numpy as np
import xarray as xr

from modcruise.feed import PositionRecord
from modcruise.feed.replay import replay


async def _no_sleep(s):
    pass


async def test_replay_plays_fixture_in_order(datadir):
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    recs = [r async for r in replay(datadir / "dy202-day3.csv", speed=60, sleep=fake_sleep)]
    assert len(recs) == 2880 and recs[0].time < recs[-1].time
    assert recs[0].time.isoformat().startswith("2025-10-26T00:00")
    assert abs(slept[1] - 0.5) < 0.05  # 30 s between records at 60x
    assert recs[0].source.startswith("techsas:")


async def test_replay_start(datadir):
    start = datetime(2025, 10, 26, 23, tzinfo=UTC)
    recs = [r async for r in replay(datadir / "dy202-day3.csv", start=start, sleep=_no_sleep)]
    assert 100 < len(recs) < 130 and recs[0].time.hour == 23


async def test_replay_loop_keeps_time_moving_forward(datadir):
    # a looping replay must not re-send older times, which the live state would drop
    start = datetime(2025, 10, 26, 23, 58, tzinfo=UTC)
    gen = replay(datadir / "dy202-day3.csv", start=start, loop=True, sleep=_no_sleep)
    recs = [await gen.__anext__() for _ in range(12)]
    times = [r.time for r in recs]
    assert times == sorted(times) and len(set(times)) == 12
    assert times[-1] > datetime(2025, 10, 27, tzinfo=UTC)
    await gen.aclose()


async def test_replay_netcdf_converts_sog(tmp_path):
    ds = xr.Dataset(
        {"sog": ("time", [5.0]), "heading": ("time", [90.0])},
        coords={
            "time": [np.datetime64("2025-10-26T00:00:00")],
            "lat": ("time", [32.0]),
            "lon": ("time", [-16.0]),
        },
    )
    ds.to_netcdf(tmp_path / "t.nc")
    recs = [r async for r in replay(tmp_path / "t.nc", sleep=_no_sleep)]
    assert abs(recs[0].sog_kn - 9.719) < 0.01 and recs[0].heading == 90.0
    assert recs[0].time == datetime(2025, 10, 26, tzinfo=UTC)


def test_record_round_trip():
    t = datetime(2025, 10, 26, tzinfo=UTC)
    r = PositionRecord(t, 32.0, -16.0, 9.8, 284.5, 285.0, None, "udp")
    assert PositionRecord.from_dict(r.to_dict()) == r
    assert r.to_dict()["time"] == "2025-10-26T00:00:00Z"
