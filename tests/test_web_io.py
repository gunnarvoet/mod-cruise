from test_importer import MADEIRA_CSV


def test_import_csv_fills_depth(client):
    body = {"format": "csv", "as": "station", "content": MADEIRA_CSV}
    r = client.post("/api/import", json=body).json()
    assert len(r["items"]) == 2 and r["skipped"] == 0
    # the fixture grids cover lat/lon -5..5 only, so no depth here, and the note is kept
    assert r["items"][0]["note"] == "imported depth 2131 m"
    assert r["items"][0]["id"].startswith("obs-4-")


def test_import_text_fills_depth_and_grid(client):
    r = client.post(
        "/api/import", json={"format": "text", "as": "station", "content": "S9 1 1\nbad\n"}
    ).json()
    assert r["items"][0]["depth"] == 1100.0 and r["items"][0]["depth_grid"] == "fine"
    assert r["skipped"] == 1 and "bad" in r["messages"][0]


def test_import_kml_hazard(client, datadir):
    body = {"format": "kml", "as": "hazard", "content": (datadir / "cable_min.kml").read_text()}
    r = client.post("/api/import", json=body).json()
    assert [i["kind"] for i in r["items"]] == ["hazard"] and r["skipped"] == 2


def test_import_bad_format_is_422(client):
    r = client.post("/api/import", json={"format": "xlsx", "as": "station", "content": ""})
    assert r.status_code == 422


def test_export_csv_download(client):
    r = client.get("/api/export/csv", params={"coords": "dm"})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "TS01-v2.csv" in r.headers["content-disposition"]
    assert r.text.splitlines()[0].startswith("item_id,name,kind")
    assert "' N" in r.text


def test_export_other_formats(client):
    assert client.get("/api/export/nc").status_code == 200
    assert client.get("/api/export/geojson").json()["type"] == "FeatureCollection"
    assert "<kml" in client.get("/api/export/kml").text
    assert client.get("/api/export/xlsx").status_code == 404


def test_scratch_layer_round_trip(client):
    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [0, 0]},
                "properties": {"label": "alt A"},
            }
        ],
    }
    assert client.get("/api/layers").json()["layers"] == []
    assert client.put("/api/layers/scratch", json=fc).status_code == 200
    [entry] = client.get("/api/layers").json()["layers"]
    assert entry["stamp"]  # the manifest's modification time, so pages skip unchanged layers
    assert {k: v for k, v in entry.items() if k != "stamp"} == {
        "name": "scratch",
        "kind": "features",
        "title": "Scratch",
        "style": {},
    }
    assert client.get("/api/layers/scratch").json() == fc
    assert client.get("/api/layers/nope").status_code == 404


def test_colormaps_have_land_stop(client):
    stops = client.get("/api/colormaps").json()
    assert set(stops) == {"Blues_r", "Greys_r", "viridis", "cividis"}
    assert stops["Blues_r"][0][0] == -6000 and any(s[0] == 0.0 for s in stops["Blues_r"])


def test_pod_rows_and_notes(client):
    r = client.get("/api/pod", params={"day": "2027-03-01", "coords": "dm"}).json()
    assert r["header"]["version"] == 2 and r["header"]["ship"] == "RRS Test"
    assert r["rows"] and r["rows"][0]["time"].endswith("Z")
    assert any("' N" in row["lat"] for row in r["rows"])
    assert r["notes"] == ""
    client.put("/api/pod/notes", json={"day": "2027-03-01", "notes": "first light"})
    assert client.get("/api/pod", params={"day": "2027-03-01"}).json()["notes"] == "first light"


def test_pod_tex_download(client):
    client.put("/api/pod/notes", json={"day": "2027-03-01", "notes": "first light"})
    r = client.get("/api/pod.tex", params={"day": "2027-03-01", "coords": "dm"})
    assert r.status_code == 200
    assert 'filename="pod-' in r.headers["content-disposition"]
    assert r"\documentclass" in r.text and "RRS Test" in r.text
    assert r"\textbf{Notes:} first light" in r.text


def test_pod_page_served(client):
    r = client.get("/pod")
    assert r.status_code == 200 and "Plan of the day" in r.text


def test_export_unschedulable_plan_is_409(client):
    """A saved plan without a departing port cannot be scheduled: 409, not 500."""

    plan = client.get("/api/plan").json()

    plan["items"] = [it for it in plan["items"] if it["kind"] != "port"]

    r = client.post("/api/plan/save", json={"plan": plan, "message": "no ports"})

    assert r.status_code == 200

    r = client.get("/api/export/csv")

    assert r.status_code == 409

    assert "port" in r.json()["detail"].lower()
