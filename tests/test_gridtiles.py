import io

import numpy as np
import pytest
from matplotlib import colormaps
from PIL import Image

from modcruise.grid import GridInfo, Window
from modcruise.gridtiles import (
    TRANSPARENT_TILE,
    SliceCache,
    grid_stops,
    render_tile,
    tile_intersects,
    value_at,
)


def _window():
    """A 0 to 1 gradient west to east on an 11 by 11 degree box."""
    lat = np.arange(30.0, 41.0)
    lon = np.arange(-20.0, -9.0)
    z = np.tile(np.linspace(0, 1, lon.size, dtype=np.float32), (lat.size, 1))
    z[0:2, 0:2] = np.nan  # a nodata block in the south-west corner
    return Window(lat=lat, lon=lon, z=z, half_dlat=0.5, half_dlon=0.5)


def _info(**kw):
    base = dict(
        name="g",
        title="g",
        unit="",
        var="v",
        cmap="viridis",
        vmin=0.0,
        vmax=1.0,
        opacity=0.7,
        footprint=True,
        interp="linear",
        lat_name="lat",
        lon_name="lon",
        dims=[],
        bounds=(-20.5, 29.5, -9.5, 40.5),
        nlat=11,
        nlon=11,
        dlat=1.0,
        dlon=1.0,
        maxzoom=8,
    )
    return GridInfo(**(base | kw))


def test_tile_colors_follow_the_colormap():
    png = render_tile(_window(), 5, 14, 12, _info())  # z5 tile, lon -22.5..-11.25, lat 32..41
    img = np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))
    assert img.shape == (256, 256, 4)
    inside = img[128, 200]  # east of the west edge: opaque
    assert inside[3] == 255
    west = img[128, 10]  # west of -20.5: transparent
    assert west[3] == 0
    frac = (-22.5 + 200.5 / 256 * 11.25 + 20.0) / 10.0  # the gradient at that pixel center
    expected = (np.array(colormaps["viridis"](frac)[:3]) * 255).round()
    assert np.abs(inside[:3] - expected).max() <= 2


def test_tile_outside_bounds_is_the_transparent_constant():
    assert render_tile(_window(), 5, 0, 0, _info()) is TRANSPARENT_TILE
    assert not tile_intersects(5, 0, 0, _info().bounds)
    assert tile_intersects(5, 14, 12, _info().bounds)


def test_nodata_is_transparent_and_nearest_vs_linear():
    w = _window()
    assert value_at(w, 30.5, -19.5, "linear") is None  # every corner nodata
    assert value_at(w, 30.0, -20.0, "nearest") is None
    assert value_at(w, 35.0, -14.5, "linear") == pytest.approx(0.55)
    assert value_at(w, 35.0, -14.4, "nearest") == pytest.approx(0.6)
    assert value_at(w, 35.0, -8.0, "linear") is None  # outside
    png = render_tile(w, 5, 14, 12, _info(interp="nearest"))
    assert isinstance(png, bytes) and png is not TRANSPARENT_TILE


def test_cache_loads_once_under_concurrent_misses():
    import threading
    import time

    c = SliceCache(max_bytes=10 * _window().z.nbytes)
    loads = []

    def slow_load():
        loads.append(1)
        time.sleep(0.2)
        return _window()

    threads = [threading.Thread(target=lambda: c.get(("g", "s", 0), slow_load)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(loads) == 1


def test_grid_stops_and_cache():
    stops = grid_stops("viridis", 4)
    assert [s[0] for s in stops] == [0, 1 / 3, 2 / 3, 1] and stops[0][1] == "#440154"
    c = SliceCache(max_bytes=3 * _window().z.nbytes)
    loads = []
    for k in range(4):
        c.get(("g", "s", k), lambda k=k: (loads.append(k), _window())[1])
    assert loads == [0, 1, 2, 3] and c.bytes_used == 3 * _window().z.nbytes
    c.get(("g", "s", 3), lambda: pytest.fail("cached"))
    c.get(("g", "s", 0), lambda: loads.append(0) or _window())  # evicted, loads again
    assert loads[-1] == 0
    c.drop(("g", "s"))
    assert c.bytes_used == 0
    assert c.max_bytes == 3 * _window().z.nbytes


def test_nearest_wraps_on_a_global_window():
    lon = np.arange(-180.0, 180.0, 10.0)
    lat = np.arange(-10.0, 11.0, 10.0)
    z = np.tile(np.arange(lon.size, dtype=np.float32), (lat.size, 1))
    w = Window(lat=lat, lon=lon, z=z, half_dlat=5.0, half_dlon=5.0)
    assert value_at(w, 0.0, 176.0, "nearest") == pytest.approx(0.0)  # nearest node is -180
    assert value_at(w, 0.0, 179.9, "nearest") == pytest.approx(0.0)
    assert value_at(w, 0.0, 173.0, "nearest") == pytest.approx(35.0)
