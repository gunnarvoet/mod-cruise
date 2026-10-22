import shutil

import pytest
from fastapi.testclient import TestClient

from modcruise.layers import LayerRegistry
from modcruise.models import LayersConfig
from modcruise.web.app import create_app


@pytest.fixture
def grid_client(cruise_dir, sst_file, mb_file):
    shutil.copyfile(sst_file, cruise_dir / "layers" / "sst.nc")
    shutil.copyfile(mb_file, cruise_dir / "layers" / "mb.nc")
    (cruise_dir / "layers" / "mb.toml").write_text(
        'title = "Multibeam"\ncmap = "Blues_r"\nvmin = -4500\nvmax = -1500\nopacity = 1.0\n'
    )
    (cruise_dir / "layers" / "bad.nc").write_bytes(b"junk")
    return TestClient(create_app(cruise_dir))


def test_list_mixed_kinds(grid_client):
    r = grid_client.get("/api/layers").json()
    assert r["folder"]["ok"] and r["folder"]["last_scan"].endswith("Z")
    by = {e["name"]: e for e in r["layers"]}
    assert by["bad"]["status"] == "error" and by["mb"]["opacity"] == 1.0
    assert by["mb"]["title"] == "Multibeam"
    assert by["sst"]["dims"][0]["labels"][2] == "2026-11-12 06:00"
    assert grid_client.get("/api/layers/mb").json()["kind"] == "grid"


def test_tile_and_bad_selection(grid_client):
    r = grid_client.get("/api/layers/sst/2/5/14/12.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert "immutable" in r.headers["cache-control"]
    assert grid_client.get("/api/layers/sst/7/5/14/12.png").status_code == 404
    assert grid_client.get("/api/layers/nope/0/5/14/12.png").status_code == 404
    assert grid_client.get("/api/layers/bad/0/0/0/0.png").status_code == 404


def test_tile_route_rejects_absurd_zoom(grid_client):
    assert grid_client.get("/api/layers/sst/2/2000/0/0.png").status_code == 404
    assert grid_client.get("/api/layers/sst/2/-1/0/0.png").status_code == 404


def test_values(grid_client):
    r = grid_client.get(
        "/api/layers/value", params={"lat": 33.0, "lon": -17.0, "sel": "sst:2,mb:0,bad:0"}
    ).json()
    assert r["sst"] == pytest.approx(18 + 1.5 + 0.2) and r["mb"] is None and r["bad"] is None
    r = grid_client.get("/api/layers/value", params={"lat": 32.15, "lon": -16.8, "sel": "mb:0"})
    assert r.json()["mb"] == pytest.approx(-1500 - 10000 * 0.15, abs=1.0)


def test_list_route_never_scans(grid_client):
    # a dead mount must not stall the list: the route reports the last scan only
    grid_client.app.state.registry.scan = lambda *a, **k: pytest.fail("the list route scanned")
    assert grid_client.get("/api/layers").json()["folder"]["ok"]


def test_layers_dir_setting_is_honored(cruise_dir, sst_file, tmp_path):
    share = tmp_path / "share"
    share.mkdir()
    shutil.copyfile(sst_file, share / "s.nc")
    toml = cruise_dir / "cruise.toml"  # init already wrote a [layers] table with the defaults
    toml.write_text(toml.read_text().replace('dir = "layers"', f'dir = "{share}"'))
    c = TestClient(create_app(cruise_dir))
    assert [e["name"] for e in c.get("/api/layers").json()["layers"]] == ["s"]


async def test_registry_events_reach_subscribers(fake_live, cruise_dir, sst_file):
    r = LayerRegistry(
        cruise_dir / "layers",
        cruise_dir / "cache",
        LayersConfig(settle_s=0.0),
        publish=fake_live.publish,
    )
    q = fake_live.subscribe()
    shutil.copyfile(sst_file, cruise_dir / "layers" / "s.nc")
    assert await r.poll_once() is True
    ev = q.get_nowait()
    assert ev["event"] == "layers" and ev["data"]["layers"][0]["name"] == "s"


def test_features_route_refuses_a_name_outside_the_layer_name_rule(cruise_dir):
    fc = '{"type": "FeatureCollection", "features": []}'
    hidden = cruise_dir / "layers" / ".hidden"
    hidden.mkdir(parents=True)
    (hidden / "features.geojson").write_text(fc)
    ok = cruise_dir / "layers" / "cable"
    ok.mkdir()
    (ok / "features.geojson").write_text(fc)
    client = TestClient(create_app(cruise_dir))
    assert client.get("/api/layers/cable").status_code == 200
    assert client.get("/api/layers/.hidden").status_code == 404


@pytest.fixture
def track_client(cruise_dir, sst_file, track_file):
    shutil.copyfile(sst_file, cruise_dir / "layers" / "sst.nc")
    shutil.copyfile(track_file, cruise_dir / "layers" / "ship.nc")
    return TestClient(create_app(cruise_dir))


def test_track_data_route(track_client):
    r = track_client.get("/api/layers/ship/track?v=x")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    d = r.json()
    assert set(d) == {"t", "lat", "lon", "vars"} and set(d["vars"]) == {"sst", "sss"}
    n = next(e for e in track_client.get("/api/layers").json()["layers"] if e["name"] == "ship")[
        "n"
    ]
    assert len(d["t"]) == len(d["lat"]) == len(d["lon"]) == n
    assert all(len(v) == n for v in d["vars"].values())


def test_track_data_gzip(track_client):
    r = track_client.get("/api/layers/ship/track", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.headers["vary"] == "Accept-Encoding"
    assert r.json()["t"]  # the client decodes the body
    plain = track_client.get("/api/layers/ship/track", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers
    assert plain.json() == r.json()


def test_track_data_404_for_grid_and_unknown(track_client):
    assert track_client.get("/api/layers/sst/track").status_code == 404
    assert track_client.get("/api/layers/nope/track").status_code == 404
