import asyncio
import os
import shutil
import time

import pytest
from conftest import _track_dataset

from modcruise.layers import LayerRegistry, features_list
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
    copy = r.entry("sst").copy_path
    assert copy.is_file() and copy.parent == tmp_path / "cache" / "sst"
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
    e = r.entry("g")  # the tiles directory of the new stamp and the new copy, nothing older
    assert r.tile("g", "0", 5, 14, 12) is not None
    assert sorted(p.name for p in (tmp_path / "cache" / "g").iterdir()) == sorted(
        [e.stamp, e.copy_path.name]
    )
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
    assert r.entry("sst").copy_path.is_file()
    assert r.tile("sst", "2", 5, 14, 12) is not None
    bad = [e for e in r.listing()["layers"] if e["name"] in ("..", ".")]
    assert len(bad) == 2 and all(e["status"] == "error" for e in bad)


def test_preparing_is_visible_during_a_load(tmp_path, sst_file, monkeypatch):
    import modcruise.layers as layers_mod

    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    seen = []
    real_open = layers_mod.GridFile.open

    def slow_open(*a, **k):
        seen.append({e["name"]: e["status"] for e in r.listing()["layers"]})
        return real_open(*a, **k)

    monkeypatch.setattr(layers_mod.GridFile, "open", staticmethod(slow_open))
    r.scan()
    assert seen == [{"s": "preparing"}] and r.entry("s").status == "ready"


def test_file_vanishing_between_listing_and_stat_is_skipped(tmp_path, sst_file, monkeypatch):
    from pathlib import Path

    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    shutil.copyfile(sst_file, tmp_path / "layers" / "gone.nc")
    real_stat = Path.stat
    calls = {"n": 0}

    def flaky_stat(self, *a, **k):
        if self.name == "gone.nc":
            calls["n"] += 1
            if calls["n"] == 2:  # the first call is is_file(), the second the size stat
                raise FileNotFoundError(self)
        return real_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", flaky_stat)
    assert r.scan() is True and r.folder_ok is True
    assert [e["name"] for e in r.listing()["layers"]] == ["s"]


def test_tile_temp_name_is_per_thread(tmp_path):
    import threading

    from modcruise.layers import _tile_tmp

    names = [_tile_tmp(tmp_path / "3.png").name]  # this thread, then a worker alongside it
    t = threading.Thread(target=lambda: names.append(_tile_tmp(tmp_path / "3.png").name))
    t.start()
    t.join()
    assert len(set(names)) == 2 and all(n.endswith(".part") for n in names)


def test_restart_reuses_the_copy_and_a_sidecar_edit_does_not_recopy(tmp_path, sst_file):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    r.scan()
    copy = r.entry("s").copy_path
    assert copy.is_file()
    os.utime(copy, ns=(5, 5))
    r2, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    r2.scan()
    assert r2.entry("s").copy_path == copy and copy.stat().st_mtime_ns == 5
    (tmp_path / "layers" / "s.toml").write_text('cmap = "Blues_r"\n')
    old = r2.entry("s").stamp
    assert r2.scan() is True and r2.entry("s").stamp != old
    assert r2.entry("s").copy_path == copy and copy.stat().st_mtime_ns == 5
    assert r2.tile("s", "2", 5, 14, 12) is not None


def test_orphan_cache_dirs_are_pruned_on_scan(tmp_path, sst_file):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    (tmp_path / "cache" / "stale" / "1-2-none").mkdir(parents=True)
    r.scan()
    assert not (tmp_path / "cache" / "stale").exists()
    assert (tmp_path / "cache" / "s").is_dir()


def test_copy_false_opens_in_place(tmp_path, sst_file):
    r = LayerRegistry(
        tmp_path / "layers", tmp_path / "cache", LayersConfig(settle_s=0.0), copy=False
    )
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    r.scan(force=True)
    assert r.entry("s").status == "ready" and not (tmp_path / "cache").exists()


def test_features_entries_carry_a_stamp(tmp_path):
    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers" / "cable").mkdir(parents=True)
    (tmp_path / "layers" / "cable" / "manifest.toml").write_text('kind = "features"\n')
    r.scan()
    e = r.listing()["layers"][0]
    assert e["kind"] == "features" and isinstance(e["stamp"], str) and e["stamp"]


def _features_entry(tmp_path, manifest):
    d = tmp_path / "layers" / "cable"
    d.mkdir(parents=True)
    (d / "manifest.toml").write_text('kind = "features"\n' + manifest)
    return {e["name"]: e for e in features_list(tmp_path / "layers")}["cable"]


def test_features_style_from_the_manifest(tmp_path):
    e = _features_entry(tmp_path, 'color = "#ff00ff"\nwidth = 3\ndash = false\nopacity = 0.8\n')
    assert e["style"] == {"color": "#ff00ff", "width": 3.0, "dash": None, "opacity": 0.8}
    assert "error" not in e


def test_features_style_defaults_to_empty(tmp_path):
    assert _features_entry(tmp_path, "")["style"] == {}


def test_features_dash_pattern_and_true(tmp_path):
    assert _features_entry(tmp_path, "dash = [4, 2]\n")["style"] == {"dash": [4.0, 2.0]}
    (tmp_path / "layers" / "cable" / "manifest.toml").write_text('kind = "features"\ndash = true\n')
    e = {e["name"]: e for e in features_list(tmp_path / "layers")}["cable"]
    assert e["style"] == {"dash": [3.0, 2.0]}


@pytest.mark.parametrize(
    "manifest, word",
    [
        ("width = 0\n", "width"),
        ('width = "thick"\n', "width"),
        ("opacity = 1.5\n", "opacity"),
        ("color = 3\n", "color"),
        ('dash = "yes"\n', "dash"),
        ("dash = [4, -1]\n", "dash"),
        ("dash = []\n", "dash"),
    ],
)
def test_features_bad_style_is_listed_with_its_reason(tmp_path, manifest, word):
    e = _features_entry(tmp_path, manifest)
    assert e["kind"] == "features" and word in e["error"]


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


def test_tile_removed_under_a_reader_is_rendered_again(tmp_path, sst_file, monkeypatch):
    from pathlib import Path

    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    r.scan()
    first = r.tile("s", "2", 5, 14, 12)  # renders and writes the file
    assert first.startswith(b"\x89PNG")
    real, hits = Path.read_bytes, []

    def vanish(self):
        if self.suffix == ".png" and not hits:
            hits.append(self)
            raise FileNotFoundError(self)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", vanish)
    assert r.tile("s", "2", 5, 14, 12).startswith(b"\x89PNG") and len(hits) == 1


def test_tile_render_after_a_replace_writes_nothing_into_the_old_stamp(
    tmp_path, sst_file, monkeypatch
):
    import dataclasses

    import modcruise.layers as layers_mod

    r, _ = _registry(tmp_path, lambda: 0.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    shutil.copyfile(sst_file, tmp_path / "layers" / "s.nc")
    r.scan()
    old = r.entry("s")
    real = layers_mod.render_tile

    def swap_then_render(*a, **k):
        # the layer is replaced while this request renders
        newer = dataclasses.replace(old, stamp="newer", dir=tmp_path / "cache" / "s" / "newer")
        r._entries = {**r._entries, "s": newer}
        return real(*a, **k)

    monkeypatch.setattr(layers_mod, "render_tile", swap_then_render)
    png = r.tile("s", "2", 5, 14, 12)
    assert png.startswith(b"\x89PNG")
    assert not (old.dir / "tiles").exists()


def test_old_stamp_is_pruned_only_after_the_new_entry_is_published(
    tmp_path, sst_file, mb_file, monkeypatch
):
    import modcruise.layers as layers_mod

    r, _ = _registry(tmp_path, lambda: 100.0, settle_s=0.0)
    (tmp_path / "layers").mkdir()
    dst = tmp_path / "layers" / "g.nc"
    shutil.copyfile(sst_file, dst)
    r.scan()
    old = r.entry("g").stamp
    assert r.tile("g", "2", 5, 14, 12) is not None
    seen = []
    real = layers_mod.shutil.rmtree

    def record(path, **kw):
        seen.append((path.name, r.entry("g").stamp))
        return real(path, **kw)

    monkeypatch.setattr(layers_mod.shutil, "rmtree", record)
    shutil.copyfile(mb_file, dst)
    os.utime(dst, ns=(1, 1))
    assert r.scan() is True
    new = r.entry("g").stamp
    assert new != old
    assert seen == [(old, new)]  # the old directory went after the entry already said `new`
    assert not (tmp_path / "cache" / "g" / old).exists()


# track layers --------------------------------------------------------------


def _drop(tmp_path, src, name="ship"):
    (tmp_path / "layers").mkdir(exist_ok=True)
    shutil.copyfile(src, tmp_path / "layers" / f"{name}.nc")


def test_track_file_becomes_ready_track(tmp_path, track_file):
    r, _ = _registry(tmp_path, lambda: 0.0)
    _drop(tmp_path, track_file)
    (tmp_path / "layers" / "ship.toml").write_text(
        'title = "Underway"\nvar = "sss"\n[vars.sst]\ncmap = "magma"\nvmin = 18\nvmax = 19\n'
    )
    assert r.scan(force=True) is True
    e = r.listing()["layers"][0]
    assert e["name"] == "ship" and e["kind"] == "track" and e["status"] == "ready"
    assert e["error"] is None and e["title"] == "Underway" and e["default_var"] == "sss"
    assert e["n"] == 180 and e["gap_s"] == 300
    assert e["time_range"] == ["2025-10-26T08:00:00Z", "2025-10-26T10:59:00Z"]
    by = {v["name"]: v for v in e["vars"]}
    assert by["sst"]["unit"] == "degC" and by["sst"]["fixed"] is True
    assert by["sst"]["vmin"] == 18 and by["sst"]["vmax"] == 19
    assert len(by["sst"]["stops"]) == 32 and by["sss"]["fixed"] is False
    assert {"viridis", "plasma", "cividis", "RdYlBu_r", "coolwarm", "magma"} == set(e["cmaps"])
    assert r.entry("ship").stamp == e["stamp"]


def test_track_rewrite_changes_stamp_and_data(tmp_path, track_file):
    r, _ = _registry(tmp_path, lambda: 0.0)
    _drop(tmp_path, track_file)
    r.scan(force=True)
    stamp = r.entry("ship").stamp
    assert len(r.track_data("ship")["t"]) == 180
    p = tmp_path / "layers" / "ship.nc"
    _track_dataset(n=240).to_netcdf(p)
    assert r.scan(force=True) is True
    assert r.entry("ship").stamp != stamp
    assert len(r.track_data("ship")["t"]) == 240
    assert r.listing()["layers"][0]["n"] == 240


def test_track_body_is_computed_once_per_entry(tmp_path, track_file):
    r, _ = _registry(tmp_path, lambda: 0.0)
    _drop(tmp_path, track_file)
    r.scan(force=True)
    assert r.track_body("ship", False) is r.track_body("ship", False)
    assert r.track_body("ship", True) is r.track_body("ship", True)
    assert r.track_data("nope") is None and r.track_body("nope", True) is None
    # the bodies are kept, the list dict they were built from is not
    assert set(r.entry("ship").cache) == {"json", "gzip"}


def test_track_removed(tmp_path, track_file):
    r, _ = _registry(tmp_path, lambda: 0.0)
    _drop(tmp_path, track_file)
    r.scan(force=True)
    (tmp_path / "layers" / "ship.nc").unlink()
    assert r.scan(force=True) is True
    assert r.listing()["layers"] == [] and r.track_data("ship") is None
    assert not (tmp_path / "cache" / "ship").exists()


def test_track_error_keeps_kind_track(tmp_path, track_file):
    r, _ = _registry(tmp_path, lambda: 0.0)
    _drop(tmp_path, track_file)
    (tmp_path / "layers" / "ship.toml").write_text("bogus = 1\n")
    r.scan(force=True)
    e = r.listing()["layers"][0]
    assert e["kind"] == "track" and e["status"] == "error" and e["error"]
    assert r.track_data("ship") is None


def test_unopenable_file_stays_grid(tmp_path):
    r, _ = _registry(tmp_path, lambda: 0.0)
    (tmp_path / "layers").mkdir()
    (tmp_path / "layers" / "junk.nc").write_bytes(b"junk")
    r.scan(force=True)
    e = r.listing()["layers"][0]
    assert e["kind"] == "grid" and e["status"] == "error"
    # the grid reader's own message: the name, then the first line of the cause
    assert e["error"].startswith("junk: ")
    assert "\n" not in e["error"] and len(e["error"]) <= len("junk: ") + 200


def test_listing_mixes_grids_and_tracks(tmp_path, sst_file, track_file):
    r, _ = _registry(tmp_path, lambda: 0.0)
    _drop(tmp_path, sst_file, "sst")
    _drop(tmp_path, track_file, "ship")
    r.scan(force=True)
    by = {e["name"]: e for e in r.listing()["layers"]}
    assert by["sst"]["kind"] == "grid" and by["ship"]["kind"] == "track"
    assert r.tile("ship", "0", 0, 0, 0) is None
    assert r.value("ship", "0", 30.0, -20.0) is None
    assert r.track_data("sst") is None
