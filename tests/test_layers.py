import asyncio
import os
import shutil
import time

from modcruise.layers import LayerRegistry
from modcruise.models import LayersConfig


def _registry(tmp_path, clock, **cfg):
    events = []
    r = LayerRegistry(
        tmp_path / "layers",
        tmp_path / "cache",
        LayersConfig(**cfg),
        publish=lambda k, d: events.append((k, d)),
        clock=clock,
    )
    return r, events


def test_file_appears_settles_and_is_ready(tmp_path, sst_file):
    t = [0.0]
    r, events = _registry(tmp_path, lambda: t[0], settle_s=4.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "sst.nc")
    assert r.scan() is False and r.listing()["layers"] == []  # seen, not settled
    t[0] = 5.0
    assert r.scan() is True
    e = r.listing()["layers"][0]
    assert e["name"] == "sst" and e["kind"] == "grid" and e["status"] == "ready"
    assert e["title"] == "Sea surface temperature" and e["dims"][0]["default"] == 2
    assert e["footprint"]["type"] == "Polygon" and len(e["stops"]) == 32
    assert (tmp_path / "cache" / "sst" / e["stamp"] / "grid.nc").is_file()
    assert events == []  # scan never publishes; poll_once does
    assert r.scan() is False  # nothing changed


def test_growing_file_waits(tmp_path, sst_file):
    t = [0.0]
    r, _ = _registry(tmp_path, lambda: t[0], settle_s=4.0)
    (tmp_path / "layers").mkdir()
    dst = tmp_path / "layers" / "sst.nc"
    dst.write_bytes(sst_file.read_bytes()[:1000])
    r.scan()
    t[0] = 3.0
    shutil.copyfile(sst_file, dst)
    r.scan()
    t[0] = 6.0
    assert r.scan() is False  # the stamp changed at 3.0, settles at 7.0
    t[0] = 8.0
    assert r.scan() is True and r.entry("sst").status == "ready"


def test_overwrite_prunes_and_delete_removes(tmp_path, sst_file, mb_file):
    r, events = _registry(tmp_path, lambda: 100.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    dst = tmp_path / "layers" / "g.nc"
    shutil.copyfile(sst_file, dst)
    r.scan()
    old = r.entry("g").stamp
    assert r.tile("g", "2", 5, 14, 12) is not None and (r.entry("g").dir / "tiles").is_dir()
    shutil.copyfile(mb_file, dst)
    os.utime(dst, ns=(1, 1))
    assert r.scan() is True and r.entry("g").stamp != old
    assert r.entry("g").file.info.var == "depth"
    assert [p.name for p in (tmp_path / "cache" / "g").iterdir()] == [r.entry("g").stamp]
    dst.unlink()
    assert r.scan() is True and r.entry("g") is None
    assert not (tmp_path / "cache" / "g").exists()


def test_corrupt_file_is_an_error_entry(tmp_path):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    (tmp_path / "layers" / "bad.nc").write_bytes(b"junk")
    r.scan()
    e = r.listing()["layers"][0]
    assert e["status"] == "error" and e["error"] and e["title"] == "bad"
    assert r.tile("bad", "0", 0, 0, 0) is None and r.value("bad", "0", 0, 0) is None


def test_sidecar_edit_rereads(tmp_path, sst_file):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    r.scan()
    (tmp_path / "layers" / "s.toml").write_text('cmap = "Blues_r"\nvmin = 10\nvmax = 30\n')
    assert r.scan() is True and r.entry("s").file.info.vmin == 10
    (tmp_path / "layers" / "s.toml").write_text("bogus = 1\n")
    os.utime(tmp_path / "layers" / "s.toml", ns=(2, 2))
    assert r.scan() is True and r.entry("s").status == "error"
    assert "bogus" in r.entry("s").error


def test_unreachable_folder_keeps_entries(tmp_path, sst_file):
    r, events = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    r.scan()
    shutil.rmtree(tmp_path / "layers")
    assert r.scan() is True and r.folder_ok is False
    assert r.listing()["layers"][0]["status"] == "ready"
    assert r.tile("s", "2", 5, 14, 12) is not None
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    assert r.scan() is True and r.folder_ok is True


def test_directory_and_file_share_a_name(tmp_path, sst_file):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers" / "scratch").mkdir(parents=True)
    (tmp_path / "layers" / "scratch" / "manifest.toml").write_text(
        'kind = "features"\ntitle = "Scratch"\n'
    )
    shutil.copyfile(sst_file, tmp_path / "layers" / "scratch.nc")
    r.scan()
    kinds = {(e["kind"], e.get("status")) for e in r.listing()["layers"]}
    assert kinds == {("features", None), ("grid", "error")}


def test_too_many_steps_and_cache_eviction(tmp_path, sst_file):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0, max_steps=2, cache_mb=16)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    r.scan()
    assert "more than 2" in r.entry("s").error
    assert r.slices.max_bytes == 16 * 2**20


def test_stamp_is_mtime_and_size(tmp_path, sst_file):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    dst = tmp_path / "layers" / "s.nc"
    shutil.copyfile(sst_file, dst)
    os.utime(dst, ns=(7, 7))
    r.scan()
    assert r.entry("s").stamp == f"7-{dst.stat().st_size}-none"


def test_broken_manifest_does_not_abort_the_scan(tmp_path, sst_file):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers" / "a-cable").mkdir(parents=True)
    (tmp_path / "layers" / "a-cable" / "manifest.toml").write_text("kind = [broken\n")
    shutil.copyfile(sst_file, tmp_path / "layers" / "sst.nc")
    assert r.scan() is True
    by = {e["name"]: e for e in r.listing()["layers"]}
    assert by["sst"]["status"] == "ready"
    assert by["a-cable"]["kind"] == "features" and "manifest.toml" in by["a-cable"]["error"]


def test_scan_swaps_the_entries_dict(tmp_path, sst_file):
    # listing() iterates the dict the scan thread may be mutating; a scan builds a new
    # dict and assigns it, so an iteration in another thread never sees it change size
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    before = r._entries
    assert r.scan() is True and r._entries is not before
    unchanged = r._entries
    assert r.scan() is False and r._entries is unchanged


def test_bad_stem_never_touches_the_cache(tmp_path, sst_file):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "sst.nc")
    r.scan()
    assert (tmp_path / "cache" / "sst").is_dir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "...nc")  # stem is ".."
    shutil.copyfile(sst_file, tmp_path / "layers" / "..nc")  # stem is "."
    assert r.scan() is True
    assert (tmp_path / "cache" / "sst" / r.entry("sst").stamp / "grid.nc").is_file()
    assert r.tile("sst", "2", 5, 14, 12) is not None
    bad = [e for e in r.listing()["layers"] if e["name"] in ("..", ".")]
    assert len(bad) == 2 and all(e["status"] == "error" for e in bad)


async def test_run_polls_and_publishes(tmp_path, sst_file):
    r, events = _registry(tmp_path, time.monotonic, settle_s=0.0, poll_s=0.05)
    (tmp_path / "layers").mkdir()
    task = asyncio.create_task(r.run())
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    for _ in range(40):
        await asyncio.sleep(0.05)
        if events:
            break
    task.cancel()
    assert events and events[0][1]["layers"][0]["name"] == "s"
