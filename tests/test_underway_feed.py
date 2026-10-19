import asyncio
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from modcruise.feed import make_feed
from modcruise.feed.underway_feed import poll
from modcruise.models import FeedConfig

UW = Path.home() / "Projects" / "python" / "underway"
HAVE_UW = (UW / "src" / "underway").is_dir()
FIX = UW / "tests" / "data" / "discovery"
needs_underway = pytest.mark.skipif(not HAVE_UW, reason="underway checkout not present")


async def _fake_sleep(s):
    pass


def _patched_cruise(tmp_path, monkeypatch):
    import underway

    raw = tmp_path / "gps" / "raw"
    raw.mkdir(parents=True)
    shutil.copy(FIX / "20251024-145312-position-POSMV_GPS.gps", raw)
    monkeypatch.setattr(underway.Cruise, "sync", lambda self, *a, **k: None)
    monkeypatch.setattr(
        underway.Cruise,
        "path",
        lambda self, name, kind=None, create=False: tmp_path / name / (kind or ""),
    )


@needs_underway
async def test_poll_yields_newest_record_once(tmp_path, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(UW / "src"))
    _patched_cruise(tmp_path, monkeypatch)
    cycles = []

    async def fake_sleep(s):
        cycles.append(s)
        await asyncio.sleep(0)  # yield to the loop, or the poll spins without a real sleep

    gen = poll(
        "discovery",
        "DY202",
        tmp_path,
        Path("/nonexistent"),
        sleep=fake_sleep,
        now=lambda: datetime(2025, 10, 24, 14, 54, tzinfo=UTC),
    )
    r1 = await gen.__anext__()
    assert r1.time.replace(microsecond=0) == datetime(2025, 10, 24, 14, 53, 31, tzinfo=UTC)
    assert r1.sog_kn == pytest.approx(0.1, abs=0.01)
    assert r1.source.endswith("POSMV_GPS.gps") and r1.source.startswith("underway:")
    nxt = asyncio.ensure_future(gen.__anext__())
    await asyncio.sleep(0.01)
    assert not nxt.done() and len(cycles) >= 1
    nxt.cancel()
    assert "past stale_after_s" not in capsys.readouterr().err


@needs_underway
async def test_poll_warns_when_newest_record_is_stale(tmp_path, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(UW / "src"))
    _patched_cruise(tmp_path, monkeypatch)
    gen = poll(
        "discovery",
        "DY202",
        tmp_path,
        Path("/nonexistent"),
        sleep=_fake_sleep,
        now=lambda: datetime(2025, 10, 24, 15, 54, tzinfo=UTC),
    )
    await gen.__anext__()
    assert "past stale_after_s" in capsys.readouterr().err


def test_make_feed_names_underway_src_when_import_fails(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "underway", None)
    cfg = FeedConfig(kind="underway", ship="discovery", cruise_id="x", local_dir="y")
    with pytest.raises(RuntimeError, match="underway_src"):
        make_feed(cfg, tmp_path)


async def test_poll_inserts_underway_src(tmp_path, monkeypatch):
    monkeypatch.delitem(sys.modules, "underway", raising=False)
    pkg = tmp_path / "fake_src" / "underway"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "class Cruise:\n"
        "    def __init__(self, *a, **k):\n"
        "        raise RuntimeError('fake underway reached')\n"
    )
    gen = poll("discovery", "X", tmp_path, Path("/nonexistent"), underway_src=tmp_path / "fake_src")
    with pytest.raises(RuntimeError, match="fake underway reached"):
        await gen.__anext__()
    sys.modules.pop("underway", None)
    sys.path.remove(str(tmp_path / "fake_src"))
